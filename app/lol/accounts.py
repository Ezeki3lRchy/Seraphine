"""
The League accounts the user saved in Seraphine, to switch between them with one click.

    accounts.json (in the same folder as config.json):
    {"version": 1, "accounts": [{"id": "<32 hex digits>", "puuid": ..., "name": "gameName",
                                 "tag": "tagLine", "icon": 4567, "rank": ["GOLD", "II"],
                                 "lastUsed": 1730000000, "login": "<encrypted>"}, ...]}
    accounts/<id>.bin: the sign-in the Riot Client saved for that account, encrypted

- `login` is the user name and the password, or None. Windows encrypts it, and the file in
  accounts/, for the current Windows user (platform.protect): a copy of the folder is of no
  use on another PC or to another Windows user.
- `puuid` is None until the account has signed in once. `name`, `tag`, `icon` and `rank` are
  a display cache.
- Never log an entry, a login, a session or an exception that could hold one.
Data module: no view layer, no client. The switch (account_switch.py) uses it from a worker
thread, hence the lock.
"""
import base64
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field

from app.common import platform

MAX_ACCOUNTS = 20
MAX_USERNAME = 128
MAX_PASSWORD = 256

_ID = re.compile(r"[0-9a-f]{32}")


class AccountError(Exception):
    """`code`: "full", "empty", "same-name" (of the login), "same-account" (the puuid belongs to
    another entry), "locked" (this Windows user cannot decrypt it)"""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Login:
    username: str = field(repr=False)
    password: str = field(repr=False)


def _seal(data: bytes, entry_id):
    return platform.protect(data, entry_id)


def _unseal(data: bytes, entry_id):
    try:
        return platform.unprotect(data, entry_id)
    except OSError:
        # the original error stays out: nothing about the data may reach a log
        raise AccountError("locked") from None


class AccountStore:

    def __init__(self, folder=None):
        folder = folder or platform.config_dir()
        self._path = os.path.join(folder, "accounts.json")
        self._sessions = os.path.join(folder, "accounts")
        self._lock = threading.RLock()
        self._accounts = None

    # ---- file ----

    def _load(self):
        if self._accounts is not None:
            return self._accounts
        data = None
        exists = os.path.exists(self._path)
        if exists:
            # an OSError (locked, no permission) is raised: the file may be fine
            with open(self._path, encoding="utf-8") as f:
                try:
                    data = json.load(f)
                except ValueError:
                    pass
        accounts = data.get("accounts") if isinstance(data, dict) else None
        if not isinstance(accounts, list):
            if exists:
                # Corrupt file: keep it under a new backup name and start empty
                os.replace(self._path, f"{self._path}.{int(time.time())}.bak")
            accounts = []
        self._accounts = [a for a in accounts if isinstance(a, dict)
                          and isinstance(a.get("id"), str) and _ID.fullmatch(a["id"])]
        return self._accounts

    def _write(self, path, data: bytes):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "wb") as f:
            f.write(data)
        os.replace(path + ".tmp", path)

    def _save(self, accounts):
        """The file first: what is in memory never runs ahead of what is on disk."""
        self._write(self._path, json.dumps({"version": 1, "accounts": accounts},
                                           ensure_ascii=False).encode("utf-8"))
        self._accounts = accounts

    def _change(self, entry_id, **values):
        accounts = [dict(a) for a in self._load()]
        for account in accounts:
            if account["id"] == entry_id:
                if all(account.get(key) == value for key, value in values.items()):
                    return False
                account.update(values)
                self._save(accounts)
                return True
        return False

    # ---- list ----

    def entries(self):
        """All accounts in the order they were added (copies)"""
        with self._lock:
            return [dict(a) for a in self._load()]

    def find(self, entry_id):
        return next((a for a in self.entries() if a["id"] == entry_id), None)

    def findByPuuid(self, puuid):
        return next((a for a in self.entries() if puuid and a.get("puuid") == puuid), None)

    def add(self, login: Login = None, puuid=None, name="", tag=""):
        """Returns the new entry's id. An account needs a login or the puuid it signed in with."""
        with self._lock:
            accounts = self._load()
            if len(accounts) >= MAX_ACCOUNTS:
                raise AccountError("full")
            if login is None and not puuid:
                raise AccountError("empty")
            if self.findByPuuid(puuid) is not None:
                raise AccountError("same-account")
            entry_id = uuid.uuid4().hex
            sealed = self._sealLogin(entry_id, login) if login else None
            self._save([*accounts, {"id": entry_id, "puuid": puuid, "name": name, "tag": tag,
                                    "icon": None, "rank": None, "lastUsed": 0, "login": sealed}])
            return entry_id

    def remove(self, entry_id):
        with self._lock:
            self.dropSession(entry_id)
            self._save([a for a in self._load() if a["id"] != entry_id])

    # ---- login ----

    def _sealLogin(self, entry_id, login):
        username = login.username.strip()
        if not username or not login.password:
            raise AccountError("empty")
        for account in self._load():
            if account["id"] != entry_id and self._sameName(account["id"], username):
                raise AccountError("same-name")
        plain = json.dumps([username, login.password]).encode("utf-8")
        return base64.b64encode(_seal(plain, entry_id)).decode("ascii")

    def _sameName(self, entry_id, username):
        try:
            login = self.login(entry_id)
        except AccountError:
            return False
        return login is not None and login.username.casefold() == username.casefold()

    def login(self, entry_id):
        """The Login, or None when none is saved. AccountError "locked" when this Windows user
        cannot decrypt it (the folder came from another PC)."""
        account = self.find(entry_id)
        if account is None or not account.get("login"):
            return None
        try:
            sealed = base64.b64decode(account["login"], validate=True)
        except (ValueError, TypeError):
            raise AccountError("locked") from None
        username, password = json.loads(_unseal(sealed, entry_id))
        return Login(username, password)

    def setLogin(self, entry_id, login):
        """`login` None removes the saved user name and password."""
        with self._lock:
            self._change(entry_id, login=self._sealLogin(entry_id, login) if login else None)

    # ---- who it is ----

    def identify(self, entry_id, puuid, name="", tag=""):
        """The account signed in for the first time, or once more."""
        with self._lock:
            other = self.findByPuuid(puuid)
            if other is not None and other["id"] != entry_id:
                raise AccountError("same-account")
            values = {"puuid": puuid}
            if name:
                values.update(name=name, tag=tag)
            return self._change(entry_id, **values)

    def refresh(self, puuid, name=None, tag=None, icon=None, rank=None):
        """Update what the list shows; a value of None is not known and keeps the old one.
        `rank` is the Solo/Duo (tier, division), () for unranked. True when something changed."""
        with self._lock:
            account = self.findByPuuid(puuid)
            if account is None:
                return False
            values = {"name": name, "tag": tag, "icon": icon,
                      "rank": None if rank is None else list(rank)}
            return self._change(account["id"],
                                **{k: v for k, v in values.items() if v is not None})

    def used(self, entry_id, now=None):
        with self._lock:
            self._change(entry_id, lastUsed=int(time.time() if now is None else now))

    # ---- the Riot Client's saved sign-in ----

    def _sessionPath(self, entry_id):
        if not _ID.fullmatch(entry_id):
            raise ValueError("not an account id")
        return os.path.join(self._sessions, entry_id + ".bin")

    def hasSession(self, entry_id):
        return os.path.isfile(self._sessionPath(entry_id))

    def session(self, entry_id):
        """The file's bytes, or None when there is none this Windows user can read."""
        try:
            with open(self._sessionPath(entry_id), "rb") as f:
                return _unseal(f.read(), entry_id)
        except (FileNotFoundError, AccountError):
            return None

    def saveSession(self, entry_id, data: bytes):
        with self._lock:
            if self.find(entry_id) is not None:
                self._write(self._sessionPath(entry_id), _seal(data, entry_id))

    def dropSession(self, entry_id):
        try:
            os.remove(self._sessionPath(entry_id))
        except FileNotFoundError:
            pass


store = AccountStore()
