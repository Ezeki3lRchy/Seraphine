"""Reads and saves League's in-game settings with the client open or closed ("Game settings"
page). The files are handled by ``app/common/game_settings.py``.

Client closed: only the files count. The client replaces the account's settings in them at the
next login, unless they are locked.

Client open: it holds the account's settings too, and writes them over the files.

- Files not locked: the client's values are the current ones. A save writes the files, has the
  client read them again, which also covers the settings its interface does not know, sends the
  changed ones the way its own settings page does, has it save, and checks the result.
- Files locked: the files are what the game uses, so their values are the current ones. A save
  writes them and sends only the changed settings to the client; it is not told to read the
  files again, because that would replace all of the account's settings with the locked ones.
"""
import asyncio
import re
from dataclasses import dataclass, field

import aiohttp

from app.common import game_settings
from app.common.game_settings_catalog import NUMBER, OPTIONS, Key
from app.common.logger import logger
from app.lol.connector import errorSummary

TAG = "GameOptions"

# what a closed, hung or refusing client raises (ReferenceError: closed, see needLcu)
CLIENT_ERRORS = (aiohttp.ClientError, asyncio.TimeoutError, OSError, ReferenceError)
CLIENT_TIMEOUT = 10      # seconds for one exchange with the client
# the client may write its files a moment after its answer: the changes must be there twice
TAKEN_CHECKS, TAKEN_WAIT = 6, .4

SAVED = "saved"                    # files and client
SAVED_FILES = "saved-files"        # the client is closed or still loading
CLIENT_REFUSED = "client-refused"  # saved in the files, but the client did not take it
UNCHANGED = "unchanged"


@dataclass
class Options:
    settings: game_settings.Settings
    free: bool                                  # the client can write its files
    client: dict = field(default_factory=dict)  # Key -> typed value; empty: no client to use
    values: dict = field(default_factory=dict)  # Key -> text, what the page shows
    silent: bool = False                        # a client is there but did not answer

    def unwritten(self):
        """The values that the client has not written to its files yet."""
        files = self.settings.values
        return {key: value for key, value in self.values.items()
                if not _same(key, files.get(key), value)
                and (key in files or key in OPTIONS and self.settings.canChange(key))}

    def texts(self):
        """The texts of the files, with the current values in them."""
        return {**self.settings.texts, **self.settings.edited(self.unwritten())}


def _text(value):
    """A client value as the files write it; None for a type the files do not have."""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value) if isinstance(value, (int, str)) else None


def _typed(text, like):
    """A value of the files as the client sends it, ``like`` being its value now; None when the
    text is no such value. JSON may give a fraction as a whole number, so 1 can become 0.5."""
    if isinstance(like, bool):
        return {"0": False, "1": True}.get(text)
    if isinstance(like, (int, float)):
        if not re.fullmatch(NUMBER, text) or len(text) > 30:
            return None
        number = float(text)
        return int(number) if isinstance(like, int) and number.is_integer() else number
    return text


def _same(key, a, b):
    if a == b or a is None or b is None:
        return a == b
    if key in OPTIONS:
        return OPTIONS[key].same(a, b)
    # the client's numbers have more digits than the files
    return bool(re.fullmatch(NUMBER, a) and re.fullmatch(NUMBER, b)
                and abs(float(a) - float(b)) < 1e-4)


def _flat(answer):
    """``{Key: typed value}`` of ``connector.getGameOptions()``."""
    return {Key(kind, section, name): value
            for kind, sections in answer.items() if isinstance(sections, dict)
            for section, values in sections.items() if isinstance(values, dict)
            for name, value in values.items() if _text(value) is not None}


async def _readClient(connector):
    """The client's values: empty without a client or while it is loading them, None when it
    does not answer."""
    if connector is None:
        return {}
    try:
        answer = await asyncio.wait_for(connector.getGameOptions(), CLIENT_TIMEOUT)
    except CLIENT_ERRORS as e:
        logger.warning(f"in-game settings not read from the client: {errorSummary(e)}", TAG)
        return {} if isinstance(e, ReferenceError) else None
    return _flat(answer) if answer else {}


async def load(folder, connector=None, damaged=False):
    """The current ``Options``. ``connector``: None while no client is connected. ``damaged``:
    files that cannot be read as settings are let through, without their values."""
    try:
        settings = await asyncio.to_thread(game_settings.load, folder)
    except game_settings.GameSettingsError as e:
        if not damaged or e.reason != "invalid":
            raise
        settings = game_settings.Settings(
            folder, await asyncio.to_thread(game_settings.readTexts, folder))
    free = not game_settings.isAccountFileLocked(folder)
    client = await _readClient(connector)

    values = dict(settings.values)
    if free and client and values:
        for key, value in client.items():
            if not _same(key, values.get(key), _text(value)):
                values[key] = _text(value)
    return Options(settings, free, client or {}, values, client is None)


async def save(folder, changes, connector=None, root=None, gameRunning=None, restore=None):
    """Save ``changes`` (``{Key: text}``) and return what became of them: SAVED, SAVED_FILES,
    CLIENT_REFUSED or UNCHANGED. ``restore``: the name of a copy whose exact files are put back;
    ``changes`` is then worked out here."""
    await asyncio.to_thread(game_settings.checkGameNotRunning, gameRunning)
    current = await load(folder, connector, damaged=restore is not None)

    if restore is None:
        changes = {key: value for key, value in changes.items()
                   if not _same(key, current.values.get(key), value)}
        if not changes:
            return UNCHANGED
        # the client reads the files again: what it had not written yet must not be lost
        await asyncio.to_thread(game_settings.save, folder, {**current.unwritten(), **changes},
                                root, gameRunning, current.texts())
    else:
        written = await asyncio.to_thread(game_settings.restoreCopy, folder, restore, root,
                                          gameRunning, current.texts())
        files = (await asyncio.to_thread(game_settings.load, folder)).values
        changes = {key: value for key, value in files.items()
                   if not _same(key, current.values.get(key), value)}
        if not changes and not written:
            return UNCHANGED

    if not current.client:
        return CLIENT_REFUSED if current.silent else SAVED_FILES
    try:
        await asyncio.wait_for(_tellClient(connector, current, changes), CLIENT_TIMEOUT)
        taken = await asyncio.wait_for(_wasTaken(folder, connector, changes), CLIENT_TIMEOUT)
    except CLIENT_ERRORS as e:
        logger.warning(f"in-game settings not taken by the client: {errorSummary(e)}", TAG)
        return CLIENT_REFUSED
    return SAVED if taken else CLIENT_REFUSED


async def setLocked(folder, locked, connector=None, root=None, gameRunning=None):
    """Unlock the files, or lock them with the values that count now."""
    if locked:
        unwritten = (await load(folder, connector)).unwritten()
        if unwritten:
            await asyncio.to_thread(game_settings.save, folder, unwritten, root, gameRunning)
    await asyncio.to_thread(game_settings.setLocked, folder, locked)


async def _tellClient(connector, current, changes):
    if current.free:
        await connector.reloadGameOptions()
    await _send(connector, current.client, changes)
    await connector.saveGameOptions()


async def _send(connector, client, changes):
    data = {}
    for key, value in changes.items():
        typed = _typed(value, client[key]) if key in client else None
        if typed is not None:  # what is left out here is missed by _wasTaken
            data.setdefault(key.file, {}).setdefault(key.section, {})[key.name] = typed
    for kind, sections in data.items():
        await connector.patchGameOptions(kind, sections)


async def _wasTaken(folder, connector, changes):
    """Whether the client and the files hold ``changes`` after the client saved."""
    seen = False
    for attempt in range(TAKEN_CHECKS):
        if attempt:
            await asyncio.sleep(TAKEN_WAIT)
        client = await _readClient(connector)
        try:
            files = (await asyncio.to_thread(game_settings.load, folder)).values
        except game_settings.GameSettingsError:
            continue  # the client is writing the file
        before, seen = seen, bool(client) and all(
            _same(key, files.get(key), value)
            and (key not in client or _same(key, _text(client[key]), value))
            for key, value in changes.items())
        if before and seen:
            return True
    return False
