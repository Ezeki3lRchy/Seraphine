"""
The Riot Client on this PC (Windows): who is signed in, closing and starting it, and the file in
which it keeps the sign-in of "Stay signed in". Used by account_switch.py on a worker thread;
every call blocks.

Its local interface (https://127.0.0.1:<port>, named in its lockfile) is the one its own windows
use. What is known about it and about the file comes from the code of open source account
switchers, which their authors checked against Riot Client 143 and 144 (December 2026).

The file holds tokens that sign in without a password. Never log it, a part of it, or an answer
of the interface; log lines carry exception type names only.
"""
import base64
import http.client
import json
import os
import re
import ssl
import time
import uuid
from pathlib import Path

import psutil

from app.common import client_launch, platform
from app.common.logger import logger
from app.common.util import getPortTokenServerByPidViaPsutil

TAG = "RiotClient"

CLIENT_WINDOWS = ("Riot Client.exe", "RiotClientUx.exe")  # the processes that own its windows
CLIENT_PROCESSES = ("RiotClientServices.exe", *CLIENT_WINDOWS, "RiotClientUxRender.exe")
LEAGUE_PROCESSES = ("LeagueClient.exe", "LeagueClientUx.exe", "LeagueClientUxRender.exe")
GAME_PROCESSES = ("League of Legends.exe", "VALORANT.exe", "VALORANT-Win64-Shipping.exe", "LoR.exe")
# leaving these phases ends a game for others or costs the player a penalty
BUSY_PHASES = ("ReadyCheck", "ChampSelect", "GameStart", "InProgress", "Reconnect")

# answers of RiotClient.signIn()
STARTING = "starting"    # not running, or not ready to say
SIGNED_IN = "signed in"
SIGNED_OUT = "signed out"

REQUEST_TIMEOUT = 3
QUIT_TIMEOUT = 10   # the client writes its renewed tokens while it closes
KILL_TIMEOUT = 5
LEAGUE_ANSWERS = 3  # requests to a League client that does not answer
FILE_TIMEOUT = 2    # another program (a virus scan) can hold the file for a moment


class RiotClientError(Exception):
    """`code`: "missing" (not installed), "silent" (League does not say whether it may be closed),
    "close" (it does not close), "file" (its sign-in file cannot be read or written), "start"
    (Windows does not start it)"""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _request(port, user, password, method, path):
    """(status, JSON value or None) from a client's local interface, None without an answer."""
    # the client signs its own certificate, and the connection never leaves this PC
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    connection = http.client.HTTPSConnection("127.0.0.1", port, timeout=REQUEST_TIMEOUT,
                                             context=context)
    try:
        token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        connection.request(method, path, headers={"Authorization": f"Basic {token}",
                                                  "Accept": "application/json"})
        response = connection.getresponse()
        body = response.read()
    except (OSError, http.client.HTTPException):
        return None
    finally:
        connection.close()
    try:
        return response.status, json.loads(body)
    except ValueError:
        return response.status, None


def running(names):
    """The running processes with one of these names."""
    wanted = {name.lower() for name in names}
    return [process for process in psutil.process_iter(["name"])
            if (process.info["name"] or "").lower() in wanted]


def isPuuid(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


# ---- the sign-in file ----

def _indent(line):
    return len(line) - len(line.lstrip(b" "))


def _block(lines, key, start, end):
    """(first, last + 1) of the block `key:` whose lines are the children of lines[start:end], or
    None. The client writes one key per line and indents what belongs to it."""
    filled = [i for i in range(start, end) if lines[i].strip()]
    if not filled:
        return None
    level = _indent(lines[filled[0]])
    for i in filled:
        if _indent(lines[i]) == level and lines[i].strip().startswith(key + b":"):
            last = next((j for j in filled if j > i and _indent(lines[j]) <= level), end)
            return i, last
    return None


def _signInBlock(lines):
    """((psl), (psl: authorization:)) as line ranges, None where missing"""
    psl = _block(lines, b"psl", 0, len(lines))
    return psl, psl and _block(lines, b"authorization", psl[0] + 1, psl[1])


def withoutSignIn(data: bytes):
    """The file without the saved sign-in, so that the client starts with its login page. The rest
    stays byte for byte: it also names this PC, and without that Riot asks for a code."""
    lines = data.splitlines(keepends=True)
    psl, authorization = _signInBlock(lines)
    if authorization is None:
        return data
    first, last = authorization
    others = [line for line in lines[psl[0] + 1:first] + lines[last:psl[1]] if line.strip()]
    if not others:
        first, last = psl
    return b"".join(lines[:first] + lines[last:])


def signInOwner(data: bytes):
    """The puuid of the account whose sign-in the file holds, or None. It is read from the
    ID token (a JWT) and only decides which account's copy the file goes to."""
    lines = data.splitlines(keepends=True)
    _, authorization = _signInBlock(lines)
    if authorization is None:
        return None
    match = re.search(rb"^\s+id_token:\s*[\"']?[\w-]+\.([\w-]+)\.", b"".join(
        lines[authorization[0]:authorization[1]]), re.MULTILINE)
    if match is None:
        return None
    payload = match[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + b"=" * (-len(payload) % 4)))
    except ValueError:
        return None
    subject = claims.get("sub") if isinstance(claims, dict) else None
    return subject if isPuuid(subject) else None


class RiotClient:

    def __init__(self, folder=None):
        local = os.environ.get("LOCALAPPDATA")
        self.folder = Path(folder or os.path.join(local or "", "Riot Games", "Riot Client"))
        self.signInFile = self.folder / "Data" / "RiotGamesPrivateSettings.yaml"

    # ---- its local interface ----

    def _ask(self, method, path):
        try:
            text = (self.folder / "Config" / "lockfile").read_text(encoding="utf-8")
            _, _, port, password, _ = text.strip().split(":")
            port = int(port)
        except (OSError, ValueError):
            return None  # not running, or just starting
        return _request(port, "riot", password, method, path)

    def _read(self, path):
        answer = self._ask("GET", path)
        return answer[1] if answer and answer[0] == 200 and isinstance(answer[1], dict) else {}

    def signIn(self):
        kind = self._read("/rso-auth/v1/session").get("type")
        if not isinstance(kind, str) or not kind.strip():
            return STARTING
        return SIGNED_IN if kind.strip().lower() == "authenticated" else SIGNED_OUT

    def account(self):
        """(puuid, name, tag) of the signed-in account; None and "" for what it does not say"""
        puuid = self._read("/riot-client-auth/v1/userinfo").get("sub")
        if not isPuuid(puuid):  # client 144 can leave it out there
            puuid = self._read("/rso-auth/v1/authorization").get("subject")
        alias = self._read("/player-account/aliases/v1/active")
        name, tag = (alias.get(key) if isinstance(alias.get(key), str) else ""
                     for key in ("game_name", "tag_line"))
        return (puuid if isPuuid(puuid) else None), name.strip(), tag.strip()

    # ---- processes ----

    def executable(self):
        path = client_launch.find_riot_client()
        if path is None:
            raise RiotClientError("missing")
        return path

    def isGameRunning(self):
        return bool(running(GAME_PROCESSES))

    def isLeagueRunning(self):
        return bool(running(("LeagueClient.exe",)))

    def _askLeague(self, method, path):
        """The answer of every League client that runs, None for one that gives none"""
        answers = []
        for process in running(("LeagueClientUx.exe",)):
            try:
                port, token, _ = getPortTokenServerByPidViaPsutil(process.pid)
            except psutil.NoSuchProcess:
                continue
            except psutil.Error:
                port = token = None
            answers.append(_request(int(port), "riot", token, method, path)
                           if port and token else None)
        return answers

    def isBusy(self, wait):
        """A game runs, or a League client is in a phase that must not be left. `wait` as in
        close()."""
        if self.isGameRunning():
            return True
        for _ in range(LEAGUE_ANSWERS):
            answers = self._askLeague("GET", "/lol-gameflow/v1/gameflow-phase")
            if any(answer and answer[1] in BUSY_PHASES for answer in answers):
                return True
            if None not in answers:
                return False
            wait(1)
        raise RiotClientError("silent")

    def close(self, wait):
        """Close League and the Riot Client; returns when no process of theirs is left.
        `wait(seconds)` sleeps, and raises when the user stops the switch."""
        names = CLIENT_PROCESSES + LEAGUE_PROCESSES
        if not running(names):
            return
        self._askLeague("POST", "/process-control/v1/process/quit")
        self._ask("POST", "/process-control/v1/process/quit")
        deadline = time.monotonic() + QUIT_TIMEOUT
        while running(names) and time.monotonic() < deadline:
            wait(0.25)
        deadline = time.monotonic() + KILL_TIMEOUT
        reason = None
        while left := running(names):
            if time.monotonic() >= deadline:
                logger.warning(f"processes not ended: {reason}", TAG)
                raise RiotClientError("close")
            for process in left:
                try:
                    process.terminate()
                except psutil.Error as e:
                    reason = type(e).__name__
            wait(0.25)

    def start(self, exe):
        try:
            client_launch.start_riot_client(exe)
        except OSError as e:
            logger.error(f"Riot Client not started: {type(e).__name__}", TAG)
            raise RiotClientError("start") from None

    def openLeague(self, exe):
        answer = self._ask(
            "POST", "/product-launcher/v1/products/league_of_legends/patchlines/live")
        if answer is None or answer[0] >= 300:
            self.start(exe)

    def windows(self, exe):
        """The windows of the installed Riot Client: a program elsewhere on the disk that only has
        the same name is left out, because a password is about to be written into one."""
        folder = exe.parent.resolve()  # Windows names a process without junctions
        pids = set()
        for process in running(CLIENT_WINDOWS):
            try:
                if Path(process.exe()).is_relative_to(folder):
                    pids.add(process.pid)
            except psutil.Error:
                continue
        return platform.windows_of(pids) if pids else []

    # ---- the sign-in file, only while the client is closed ----

    def _patiently(self, action):
        deadline = time.monotonic() + FILE_TIMEOUT
        while True:
            try:
                return action()
            except FileNotFoundError:
                raise
            except OSError as e:
                if time.monotonic() >= deadline:
                    logger.error(f"sign-in file: {type(e).__name__}", TAG)
                    raise RiotClientError("file") from None
                time.sleep(0.1)

    def readSignIn(self):
        """The file's bytes, or None when there is no file"""
        try:
            return self._patiently(self.signInFile.read_bytes)
        except FileNotFoundError:
            return None

    def writeSignIn(self, data: bytes):
        def write():
            self.signInFile.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.signInFile.with_name(self.signInFile.name + ".seraphine")
            try:
                temporary.write_bytes(data)
                os.replace(temporary, self.signInFile)
            finally:
                temporary.unlink(missing_ok=True)

        self._patiently(write)
