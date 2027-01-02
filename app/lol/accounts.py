"""
The League accounts the user saved in Seraphine, to switch between them with one click.

    accounts.json (in the same folder as config.json):
    {"version": 1, "accounts": [{"id": "<32 hex digits>", "puuid": ..., "name": "gameName",
                                 "tag": "tagLine", "icon": 4567, "rank": ["GOLD", "II", 45],
                                 "lastUsed": 1730000000, "login": "<encrypted>"}, ...]}
    accounts/<id>.bin: the sign-in the Riot Client saved for that account, encrypted

- `login` is the user name and the password, or None. Windows encrypts it, and the file in
  accounts/, for the current Windows user (platform.protect): a copy of the folder is of no
  use on another PC or to another Windows user.
- `puuid` is None until the account has signed in once. `name`, `tag`, `icon` and `rank` are
  a display cache.
- Never log an entry, a login, a session or an exception that could hold one.
Data module: no view layer, no client. The switch (account_switch.py) uses it from a worker
thread, hence the lock. Every call reads the file anew: a second Seraphine may have changed it.
"""
import base64
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from app.common import platform

MAX_ACCOUNTS = 20
MAX_USERNAME = 128
MAX_PASSWORD = 256
FILE_TIMEOUT = 0.5  # a virus scan or a second Seraphine can hold a file for a moment

_ID = re.compile(r"[0-9a-f]{32}")
# an entry that has not signed in yet
_NOBODY = {"puuid": None, "name": "", "tag": "", "icon": None, "rank": None, "lastUsed": 0}


class AccountError(Exception):
    """`code`: "gone" (no such entry), "full", "empty", "same-name" (of the login), "same-account"
    (the puuid belongs to another entry), "locked" (this Windows user cannot decrypt it)"""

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


def _patiently(action):
    deadline = time.monotonic() + FILE_TIMEOUT
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def _login(account):
    if not account.get("login"):
        return None
    try:
        sealed = base64.b64decode(account["login"], validate=True)
    except (ValueError, TypeError):
        raise AccountError("locked") from None
    username, password = json.loads(_unseal(sealed, account["id"]))
    return Login(username, password)


def _isNamed(account, username):
    """Whether the login saved for `account` has this user name"""
    try:
        login = _login(account)
    except AccountError:
        return False
    return login is not None and login.username.casefold() == username.casefold()


def displayUsername(entry):
    """Fallback label for an entry already read by entries(). Never retain the Login."""
    try:
        login = _login(entry)
    except AccountError:
        return ""
    return login.username if login else ""


class AccountStore:
    """Every method can raise OSError when a file cannot be read or written."""

    def __init__(self, folder=None):
        folder = Path(folder or platform.config_dir())
        self._path = folder / "accounts.json"
        self._sessions = folder / "accounts"
        self._lock = threading.RLock()

    # ---- file ----

    def _load(self):
        try:
            # another OSError (locked, no permission) is raised: the file may be fine
            data = json.loads(_patiently(self._path.read_bytes))
        except FileNotFoundError:
            return []
        except ValueError:
            data = None
        accounts = data.get("accounts") if isinstance(data, dict) else None
        if not isinstance(accounts, list):
            # Corrupt file: keep it under a new backup name and start empty
            backup = self._path.with_name(f"{self._path.name}.{int(time.time())}.bak")
            _patiently(lambda: os.replace(self._path, backup))
            return []
        return [a for a in accounts if isinstance(a, dict)
                and isinstance(a.get("id"), str) and _ID.fullmatch(a["id"])]

    def _write(self, path, data: bytes):
        temporary = path.with_name(path.name + ".tmp")

        def write():
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                temporary.write_bytes(data)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)

        _patiently(write)

    def _save(self, accounts):
        self._write(self._path, json.dumps({"version": 1, "accounts": accounts},
                                           ensure_ascii=False).encode("utf-8"))

    def _change(self, entry_id, **values):
        accounts = self._load()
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
        """All accounts in the order they were added"""
        with self._lock:
            return self._load()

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
            self._save([*accounts, {"id": entry_id, **_NOBODY, "puuid": puuid, "name": name,
                                    "tag": tag, "login": sealed}])
            return entry_id

    def remove(self, entry_id):
        """Nothing of the account stays. That includes the backups of a damaged list and a
        sign-in that no entry of the list owns. The entry goes last: while one of the files is
        held, it can be removed again."""
        with self._lock:
            before = self._load()
            accounts = [a for a in before if a["id"] != entry_id]
            if len(accounts) == len(before):  # nothing is deleted: the list may just be damaged
                raise AccountError("gone")
            owned = {self._sessionPath(a["id"]) for a in accounts}
            for path in (*self._path.parent.glob(f"{self._path.name}.*.bak"),
                         *(set(self._sessions.glob("*")) - owned)):
                if path.is_file():
                    _patiently(partial(path.unlink, missing_ok=True))
            self._save(accounts)

    # ---- login ----

    def _sealLogin(self, entry_id, login):
        username = login.username.strip()
        if not username or not login.password:
            raise AccountError("empty")
        for account in self._load():
            if account["id"] != entry_id and _isNamed(account, username):
                raise AccountError("same-name")
        plain = json.dumps([username, login.password]).encode("utf-8")
        return base64.b64encode(_seal(plain, entry_id)).decode("ascii")

    def login(self, entry_id):
        """The Login, or None when none is saved. AccountError "locked" when this Windows user
        cannot decrypt it (the folder came from another PC)."""
        account = self.find(entry_id)
        return _login(account) if account else None

    def setLogin(self, entry_id, login):
        """Another user name than the saved one is another account: who the entry was, and the
        sign-in saved for it, are forgotten."""
        with self._lock:
            account = self.find(entry_id)
            if account is None:
                raise AccountError("gone")
            values = {"login": self._sealLogin(entry_id, login)}
            if account.get("login") and not _isNamed(account, login.username.strip()):
                self.dropSession(entry_id)  # first: it must never outlive who it belongs to
                values.update(_NOBODY)
            self._change(entry_id, **values)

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
        `rank` is the Solo/Duo (tier, division, lp), () for unranked. True when something changed."""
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
        return self._sessions / f"{entry_id}.bin"

    def hasSession(self, entry_id):
        return self._sessionPath(entry_id).is_file()

    def session(self, entry_id):
        """The file's bytes, or None when there is none this Windows user can read."""
        try:
            return _unseal(_patiently(self._sessionPath(entry_id).read_bytes), entry_id)
        except (FileNotFoundError, AccountError):
            return None

    def saveSession(self, entry_id, data: bytes):
        with self._lock:
            if self.find(entry_id) is not None:
                self._write(self._sessionPath(entry_id), _seal(data, entry_id))

    def dropSession(self, entry_id):
        _patiently(partial(self._sessionPath(entry_id).unlink, missing_ok=True))


store = AccountStore()
