"""Backups of the game's own settings file, ``PersistedSettings.json`` ("Game settings
backups" card on the Auxiliary page, next to "Lock config").

The file holds the in-game settings: key bindings (the shop key too), smart cast,
graphics, sound, interface. The client replaces it with the logged-in account's copy
from Riot's servers, so every account switch changes them; "Lock config" makes the file
read-only to stop that, and this module saves copies of it and puts one back.

- A backup is ``<config>/game_settings/<name>.json``, a byte copy of a file that parses
  as a JSON object (anything else is refused, both ways).
- An import first saves the current file as the automatic backup ``AUTO_NAME`` (so the
  last import can be undone by importing that one), then replaces the file through a
  temporary file in the same folder. A locked (read-only) file is unlocked for the
  write and locked again, so the lock state never changes.
- Nothing is imported while the game runs: it writes its settings back when it ends.

No Qt; paths and the game check are passed in, so the tests use temp folders.
"""
import json
import os
import re
import stat
import time

import psutil

from app.common import platform

DIR_NAME = "game_settings"
EXT = ".json"
# file name of the automatic backup made by each import; user names cannot start with "_"
AUTO_NAME = "_before-import"
MAX_NAME = 60

GAME_PROCESSES = ("League of Legends.exe", "League of Legends")

_RESERVED = {"CON", "PRN", "AUX", "NUL",
             *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


class GameSettingsError(Exception):
    """``reason``: 'missing' (no settings file / no such backup), 'invalid' (not a
    settings file, or an unusable name), 'exists', 'game-running', 'io'."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def backupDir(root=None):
    return os.path.join(root or platform.config_dir(), DIR_NAME)


def cleanName(name):
    """A file-name-safe backup name, or GameSettingsError('invalid')."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name or "")).strip()
    name = name.lstrip("_. ")[:MAX_NAME].rstrip(". ")
    if not name:
        raise GameSettingsError("invalid")
    if name.split(".")[0].upper() in _RESERVED:
        name += "_"

    return name


def readSettings(path):
    """The file's bytes, after checking it is a JSON object."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        raise GameSettingsError("missing") from None
    except OSError:
        raise GameSettingsError("io") from None

    try:
        parsed = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        raise GameSettingsError("invalid") from None
    if not isinstance(parsed, dict):
        raise GameSettingsError("invalid")

    return data


def listBackups(root=None):
    """``[{'name', 'path', 'time', 'auto'}]``, the automatic backup first, then newest
    first."""
    folder = backupDir(root)
    try:
        names = os.listdir(folder)
    except OSError:
        return []

    backups = []
    for fileName in names:
        stem, ext = os.path.splitext(fileName)
        path = os.path.join(folder, fileName)
        if ext.lower() != EXT or not os.path.isfile(path):
            continue
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        backups.append({'name': stem, 'path': path, 'time': mtime,
                        'auto': stem == AUTO_NAME})

    backups.sort(key=lambda b: (not b['auto'], -b['time'], b['name'].lower()))
    return backups


def _write(path, data):
    """Replace ``path`` with ``data`` through a temporary file in the same folder."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise GameSettingsError("io") from None


def saveBackup(settingsPath, name, root=None, overwrite=False):
    """Copy the settings file to a backup; returns the name used."""
    if not settingsPath:
        raise GameSettingsError("missing")

    name = cleanName(name)
    data = readSettings(settingsPath)

    folder = backupDir(root)
    path = os.path.join(folder, name + EXT)
    if os.path.exists(path) and not overwrite:
        raise GameSettingsError("exists")

    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        raise GameSettingsError("io") from None
    _write(path, data)

    return name


def deleteBackup(name, root=None):
    try:
        os.remove(os.path.join(backupDir(root), name + EXT))
    except FileNotFoundError:
        raise GameSettingsError("missing") from None
    except OSError:
        raise GameSettingsError("io") from None


def isLocked(path):
    return not stat.S_IMODE(os.lstat(path).st_mode) & stat.S_IWRITE


def isGameRunning():
    try:
        for process in psutil.process_iter(['name']):
            if process.info.get('name') in GAME_PROCESSES:
                return True
    except (psutil.Error, OSError):
        return False

    return False


def importBackup(name, settingsPath, root=None, gameRunning=None):
    """Replace the settings file with a backup. The current file is saved as the
    automatic backup first; the lock state is kept. Returns True when the file was
    locked (and still is)."""
    if not settingsPath or not os.path.isfile(settingsPath):
        raise GameSettingsError("missing")
    if (gameRunning or isGameRunning)():
        raise GameSettingsError("game-running")

    data = readSettings(os.path.join(backupDir(root), name + EXT))

    # the current file, so this import can be undone (a broken current file is not kept)
    try:
        current = readSettings(settingsPath)
    except GameSettingsError as e:
        if e.reason == "io":
            raise
    else:
        try:
            os.makedirs(backupDir(root), exist_ok=True)
        except OSError:
            raise GameSettingsError("io") from None
        _write(os.path.join(backupDir(root), AUTO_NAME + EXT), current)

    locked = isLocked(settingsPath)
    try:
        if locked:
            os.chmod(settingsPath, 0o666)
        _write(settingsPath, data)
    except OSError:
        raise GameSettingsError("io") from None
    finally:
        if locked:
            try:
                os.chmod(settingsPath, 0o444)
            except OSError:
                pass

    return locked


def defaultName(now=None):
    return time.strftime("%Y-%m-%d %H.%M", time.localtime(now))
