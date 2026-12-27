"""League's in-game settings on this computer: reading, changing and locking the game's
files, saved copies of them, and settings files from elsewhere ("Game settings" page).

The game keeps its settings in three files of its ``Config`` folder:

- ``PersistedSettings.json``: the settings that belong to the account. The client replaces
  it with the account's copy from Riot's servers when a player logs in;
- ``game.cfg`` and ``input.ini``: most of the same values, and the settings that exist only
  on this computer (window mode, graphics quality, frame rate).

How they are handled here:

- a change edits single values in the text (``game_settings_files``), so unknown keys,
  order, spacing and line ends stay; an account setting goes to ``PersistedSettings.json``
  and to the other file where that one has it too, any other setting to ``game.cfg``;
- before every write the three files are saved as an automatic copy, then each one is
  written to a temporary file in the same folder and put in place in one step. When one of
  them fails, the ones already replaced get their old content back;
- nothing is written while the game runs: it writes its settings back when it ends;
- the lock makes all three files read-only. A write keeps the lock state of each file;
- a copy (``<config>/game_settings/<name>.json``) and an exported file have one format, see
  ``pack``. Copies of older versions, plain ``PersistedSettings.json`` files, still work.

No Qt; paths and the game check are passed in, so the tests use temp folders.
"""
import json
import os
import re
import stat
import time
from collections import namedtuple
from contextlib import suppress
from dataclasses import dataclass, field

import psutil

from app.common import platform
from app.common.game_settings_catalog import (GAME, INPUT, NOT_IMPORTED, NUMBER, OPTIONS,
                                              isAccountSetting)
from app.common.game_settings_files import (dropIniLines, editIni, editPersisted, iniValues,
                                            persistedValues)

PERSISTED, GAME_CFG, INPUT_INI = platform.GAME_SETTINGS_FILES
FILES = platform.GAME_SETTINGS_FILES
_INI = {GAME: GAME_CFG, INPUT: INPUT_INI}

DIR_NAME = "game_settings"
EXT = ".json"
FORMAT, FORMAT_VERSION = "seraphine-game-settings", 1

# automatic copies start with "_", which a name typed by the user cannot
AUTO_PREFIX = "_auto-"
AUTO_KEPT = 10
MAX_NAME = 60
MAX_BYTES = 4 * 1024 * 1024  # the real files are about 100 KB together
MAX_COPY_BYTES = 20 * MAX_BYTES  # three files, and JSON makes some characters longer
# a plain .cfg / .ini file must have this many settings of the game to be taken for one
MIN_KNOWN = 3

GAME_PROCESSES = ("League of Legends.exe", "League of Legends", "LeagueofLegends")

LOCKED, PARTLY_LOCKED, UNLOCKED, MISSING = "locked", "partly", "unlocked", "missing"

_RESERVED = {"CON", "PRN", "AUX", "NUL",
             *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


class GameSettingsError(Exception):
    """``reason``: 'missing' (no settings files, or no such copy), 'invalid' (a file that is
    broken, or an unusable name), 'unrelated' (a readable file that holds no settings of the
    game), 'exists', 'game-running', 'denied' (no permission, or in use by another program),
    'half-written' (a write failed and could not be undone), 'io'. ``cause``: the type of the
    system's error, for the log."""

    def __init__(self, reason, cause=""):
        super().__init__(reason)
        self.reason = reason
        self.cause = cause


def _ioError(error):
    reason = ("missing" if isinstance(error, FileNotFoundError)
              else "denied" if isinstance(error, PermissionError) else "io")
    return GameSettingsError(reason, type(error).__name__)


def _read(path, limit=MAX_BYTES):
    """The exact text of a file; bytes that are not UTF-8 survive a round trip."""
    try:
        with open(path, "rb") as f:
            data = f.read(limit + 1)
    except OSError as e:
        raise _ioError(e) from None
    if len(data) > limit:
        raise GameSettingsError("unrelated")
    return data.decode("utf-8", "surrogateescape")


def _encode(text):
    try:
        return text.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:  # half of a character, which only a damaged copy holds
        raise GameSettingsError("invalid") from None


# ------------------------------------------------------------------- the game's files

@dataclass
class Settings:
    """What the game's files hold now. ``values``: the account file first, then what only
    the other two have."""
    folder: str
    texts: dict = field(default_factory=dict)      # file name -> text, existing files only
    values: dict = field(default_factory=dict)     # Key -> value
    persisted: dict = field(default_factory=dict)  # the values of each file
    ini: dict = field(default_factory=dict)

    def canChange(self, key):
        """Whether one of the files takes this setting."""
        return _INI[key.file] in self.texts or (PERSISTED in self.texts and self._isPersisted(key))

    def _isPersisted(self, key):
        return isAccountSetting(key) or key in self.persisted

    def edited(self, changes):
        """``{file name: new text}`` for ``changes`` (``{Key: value}``)."""
        byFile = {name: {} for name in FILES}
        for key, value in changes.items():
            if not self.canChange(key):
                raise GameSettingsError("missing")
            iniName = _INI[key.file]
            inPersisted = PERSISTED in self.texts and self._isPersisted(key)
            if inPersisted:
                byFile[PERSISTED][key] = value
            if iniName in self.texts and (key in self.ini or not inPersisted):
                byFile[iniName][key] = value

        texts = {name: (editPersisted if name == PERSISTED else editIni)(self.texts[name], part)
                 for name, part in byFile.items() if part}
        return {name: text for name, text in texts.items() if text != self.texts[name]}


def fromTexts(texts, folder=""):
    """The ``Settings`` of exact file texts; GameSettingsError('invalid') on a broken one."""
    settings = Settings(folder, dict(texts))
    if PERSISTED in texts:
        try:
            settings.persisted = persistedValues(texts[PERSISTED])
        except ValueError:
            raise GameSettingsError("invalid") from None
    for file, name in _INI.items():
        if name in texts:
            settings.ini.update(iniValues(texts[name], file))
    settings.values = {**settings.ini, **settings.persisted}
    return settings


def readTexts(folder):
    """``{file name: text}`` of the files in the game's ``Config`` folder, damaged ones too."""
    texts = {os.path.basename(path): _read(path) for path in _existing(folder)}
    if not texts:
        raise GameSettingsError("missing")
    return texts


def load(folder):
    """The settings in the game's ``Config`` folder."""
    return fromTexts(readTexts(folder), folder)


def isGameRunning():
    try:
        return any(process.info.get('name') in GAME_PROCESSES
                   for process in psutil.process_iter(['name']))
    except (psutil.Error, OSError) as e:
        raise GameSettingsError("io", type(e).__name__) from None


def checkGameNotRunning(gameRunning=None):
    if (gameRunning or isGameRunning)():
        raise GameSettingsError("game-running")


def _replace(path, data, newMode=0o644):
    """Put ``data`` in place of the file in one step; its permissions stay. ``newMode``: the
    permissions of a file that does not exist yet."""
    path = os.path.realpath(path)
    exists = os.path.exists(path)
    mode = stat.S_IMODE(os.stat(path).st_mode) if exists else newMode
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        # Windows does not replace a read-only file
        if exists:
            os.chmod(path, mode | stat.S_IWUSR)
        try:
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        except OSError:
            if exists:
                os.chmod(path, mode)
            raise
    finally:
        if os.path.exists(tmp):
            os.chmod(tmp, mode | stat.S_IWUSR)
            os.remove(tmp)


def writeTexts(settings, texts):
    """Write ``{file name: text}`` over the files of ``settings``, all or nothing. A file that
    is not there yet is locked when the others are."""
    new = {name: _encode(text) for name, text in texts.items()}
    old = {name: _encode(settings.texts[name]) for name in texts if name in settings.texts}
    newMode = 0o444 if lockState(settings.folder) == LOCKED else 0o644
    done = []
    try:
        for name, data in new.items():
            _replace(os.path.join(settings.folder, name), data, newMode)
            done.append(name)
    except OSError as e:
        try:
            for name in done:
                path = os.path.join(settings.folder, name)
                if name in old:
                    _replace(path, old[name])
                else:
                    os.chmod(path, 0o644)
                    os.remove(path)
        except OSError as undo:
            raise GameSettingsError("half-written", type(undo).__name__) from None
        raise _ioError(e) from None


def save(folder, changes, root=None, gameRunning=None, current=None):
    """Write ``changes`` (``{Key: value}``) to the game's files, after an automatic copy of
    them (``current``: their texts, when the client holds newer values). False when the files
    hold these values already."""
    checkGameNotRunning(gameRunning)
    settings = load(folder)
    texts = settings.edited(changes)
    if not texts:
        return False
    saveAutoCopy(current or settings.texts, root)
    writeTexts(settings, texts)
    return True


# --------------------------------------------------------------------------- the lock

def _existing(folder):
    paths = [os.path.join(folder, name) for name in FILES] if folder else []
    return [path for path in paths if os.path.isfile(path)]


def _isReadOnly(path):
    return not stat.S_IMODE(os.stat(path).st_mode) & stat.S_IWUSR


def lockState(folder):
    """LOCKED when every file is read-only, PARTLY_LOCKED when some are."""
    try:
        states = {_isReadOnly(path) for path in _existing(folder)}
    except OSError as e:
        raise _ioError(e) from None
    if not states:
        return MISSING
    if len(states) == 2:
        return PARTLY_LOCKED
    return LOCKED if states == {True} else UNLOCKED


def isAccountFileLocked(folder):
    """Whether the client cannot write ``PersistedSettings.json``."""
    path = os.path.join(folder, PERSISTED)
    try:
        return os.path.isfile(path) and _isReadOnly(path)
    except OSError as e:
        raise _ioError(e) from None


def setLocked(folder, locked):
    """Make every settings file read-only or writable. After a failure the files are as they
    were, or ``lockState`` tells what is left."""
    paths = _existing(folder)
    if not paths:
        raise GameSettingsError("missing")
    done = []
    try:
        for path in paths:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            os.chmod(path, mode & ~stat.S_IWUSR if locked else mode | stat.S_IWUSR)
            done.append((path, mode))
    except OSError as e:
        for path, mode in done:
            with suppress(OSError):
                os.chmod(path, mode)
        raise _ioError(e) from None


# ---------------------------------------------------------- copies and exported files

def pack(texts, now=None):
    """The content of a copy: the exact text of each file, with a format mark."""
    return json.dumps({"format": FORMAT, "version": FORMAT_VERSION,
                       "created": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
                       "files": {name: texts[name] for name in FILES if name in texts}},
                      indent=1)


def _isPersonal(section, name):
    # the name of the microphone, and ids the phone game leaves in game.cfg
    return section == "Mobile" or (section, name) == ("Voice", "InputDevice")


def packForExport(texts, now=None):
    """``pack`` for a file that may be given to other people."""
    return pack({name: text if name == PERSISTED else dropIniLines(text, _isPersonal)
                 for name, text in texts.items()}, now)


def unpack(text):
    """``{file name: text}`` of a copy, an exported file, a plain ``PersistedSettings.json``
    or a plain ``game.cfg`` / ``input.ini``."""
    if "\x00" in text or not text.strip("\ufeff \t\r\n"):
        raise GameSettingsError("unrelated")

    if text.lstrip("\ufeff \t\r\n")[0] in "{[":
        try:
            data = json.loads(text.removeprefix("\ufeff"))
        except RecursionError:
            raise GameSettingsError("unrelated") from None
        except ValueError:
            if text.lstrip("\ufeff \t\r\n")[0] == "{":
                raise GameSettingsError("invalid") from None
            data = None  # "[Section]" also starts with a bracket
        if isinstance(data, dict) and data.get("format") == FORMAT:
            files = data.get("files")
            if data.get("version") != FORMAT_VERSION or not isinstance(files, dict):
                raise GameSettingsError("invalid")
            texts = {name: files[name] for name in FILES if name in files}
            if not texts or not all(isinstance(text, str) for text in texts.values()):
                raise GameSettingsError("invalid")
            return texts
        if isinstance(data, dict) and "files" in data:
            return {PERSISTED: text}
        if data is not None:
            raise GameSettingsError("unrelated")

    values = iniValues(text)
    if sum(key in OPTIONS for key in values) < MIN_KNOWN:
        raise GameSettingsError("unrelated")
    return {_INI[next(iter(values)).file]: text}


def copyDir(root=None):
    return os.path.join(root or platform.config_dir(), DIR_NAME)


def cleanName(name):
    """A file-name-safe name for a copy, or GameSettingsError('invalid')."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name or "")).strip()
    name = name.lstrip("_. ")[:MAX_NAME].rstrip(". ")
    if not name:
        raise GameSettingsError("invalid")
    stem, dot, rest = name.partition(".")
    if stem.rstrip().upper() in _RESERVED:
        name = f"{stem.rstrip()}_{dot}{rest}"
    return name


def defaultName(now=None):
    return time.strftime("%Y-%m-%d %H.%M", time.localtime(now))


def listCopies(root=None):
    """``[{'name', 'path', 'time', 'auto'}]``: the user's copies, then the automatic ones,
    each newest first."""
    folder = copyDir(root)
    if not os.path.isdir(folder):
        return []

    copies = []
    try:
        for entry in os.scandir(folder):
            stem, ext = os.path.splitext(entry.name)
            if ext.lower() == EXT and entry.is_file():
                copies.append({'name': stem, 'path': entry.path, 'time': entry.stat().st_mtime,
                               'auto': stem.startswith("_")})
    except OSError as e:
        raise _ioError(e) from None

    copies.sort(key=lambda c: (c['auto'], -c['time'], c['name'].lower()))
    return copies


def writeNew(path, text):
    """Write a file of the app's own (a copy or an export) through a temporary file."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        try:
            with open(tmp, "wb") as f:
                f.write(_encode(text))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    except FileNotFoundError as e:  # the folder is gone; no file of the game is missing
        raise GameSettingsError("io", type(e).__name__) from None
    except OSError as e:
        raise _ioError(e) from None


def saveCopy(texts, name, root=None, overwrite=False):
    """Save ``{file name: text}`` as a copy; returns the name used."""
    name = cleanName(name)
    path = os.path.join(copyDir(root), name + EXT)
    if os.path.exists(path) and not overwrite:
        raise GameSettingsError("exists")
    _makeCopyDir(root)
    writeNew(path, pack(texts))
    return name


def _makeCopyDir(root):
    try:
        os.makedirs(copyDir(root), exist_ok=True)
    except OSError as e:
        raise _ioError(e) from None


def saveAutoCopy(texts, root=None, now=None):
    """Save the texts of the game's files before a write, unless the newest automatic copy holds
    the same texts; the ``AUTO_KEPT`` newest ones are kept."""
    autos = [c for c in listCopies(root) if c['name'].startswith(AUTO_PREFIX)]
    if autos and _sameTexts(autos[0]['path'], texts):
        return
    _makeCopyDir(root)

    base = AUTO_PREFIX + time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    name, n = base, 1
    while os.path.exists(os.path.join(copyDir(root), name + EXT)):
        n += 1
        name = f"{base}-{n}"
    writeNew(os.path.join(copyDir(root), name + EXT), pack(texts))

    for old in autos[AUTO_KEPT - 1:]:
        # one that cannot be deleted now is tried again after the next copy
        with suppress(GameSettingsError):
            deleteCopy(old['name'], root)


def _sameTexts(path, texts):
    try:
        return unpack(_read(path, MAX_COPY_BYTES)) == texts
    except GameSettingsError:
        return False  # a damaged copy says nothing about the files


def readCopy(name, root=None):
    """``{file name: text}`` of a copy."""
    return unpack(_read(os.path.join(copyDir(root), name + EXT), MAX_COPY_BYTES))


def deleteCopy(name, root=None):
    try:
        os.remove(os.path.join(copyDir(root), name + EXT))
    except OSError as e:
        raise _ioError(e) from None


def restoreCopy(folder, name, root=None, gameRunning=None, current=None):
    """Put the files back exactly as they were in a copy, also over damaged or missing ones,
    after an automatic copy of the current ones (``current`` as in ``save``). A file that the
    copy does not hold stays."""
    checkGameNotRunning(gameRunning)
    settings = Settings(folder, readTexts(folder))
    texts = readCopy(name, root)
    fromTexts(texts)  # a damaged copy is refused
    texts = {file: text for file, text in texts.items() if text != settings.texts.get(file)}
    if not texts:
        if current and current != settings.texts:  # the client's newer values go away
            saveAutoCopy(current, root)
        return False
    saveAutoCopy(current or settings.texts, root)
    writeTexts(settings, texts)
    return True


# ---------------------------------------------------------------- importing settings

Change = namedtuple("Change", "key old new")  # old: None when the files do not have it


@dataclass
class Preview:
    """What importing a file would do. The counts are settings the import leaves alone."""
    changes: list
    same: int = 0
    refused: int = 0   # a value the setting cannot have
    unknown: int = 0   # a setting neither the app nor the game's files know


def readImport(path):
    """The values of a settings file from elsewhere, checked to be one."""
    return valuesToImport(unpack(_read(path)))


def valuesToImport(texts):
    values = fromTexts(texts).values
    if not any(key in OPTIONS for key in values):
        raise GameSettingsError("unrelated")
    return values


def _isPlain(value):
    return len(value) <= 500 and not re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", value)


def _isLike(value, old):
    """Whether ``value`` can stand where ``old`` does, for a setting the app does not know."""
    return bool(re.fullmatch(NUMBER, value)) or not re.fullmatch(NUMBER, old)


def preview(settings, values):
    """Compare ``values`` (from ``readImport``) with the current settings. Settings the file
    does not have stay as they are."""
    result = Preview([])
    for key, new in values.items():
        if key in NOT_IMPORTED or _isPersonal(key.section, key.name):
            continue
        old, option = settings.values.get(key), OPTIONS.get(key)
        if option is None and old is None or not settings.canChange(key):
            result.unknown += 1
            continue
        if option is not None:
            new = option.normal(new)
        elif not _isLike(new, old):
            new = None
        if new is None or not _isPlain(new):
            result.refused += 1
        elif old == new or option is not None and old is not None and option.same(old, new):
            result.same += 1
        else:
            result.changes.append(Change(key, old, new))
    return result
