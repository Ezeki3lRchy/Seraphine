"""Saving League's in-game settings with the client open and closed (app/lol/game_options.py),
against a stand-in client on temp folders."""
import asyncio
import json
import os
import unittest
from unittest import mock

import aiohttp

from app.common import game_settings as gs
from app.common.game_settings_catalog import GAME, INPUT, OPTIONS, Key
from app.common.game_settings_files import editPersisted, persistedValues
from app.lol import game_options
from app.lol.connector import connector as realConnector
from tests.game_settings_fixture import GAME_CFG, PERSISTED, TEXTS, Folders, notRunning

SPEED = Key(GAME, "General", "GameMouseSpeed")
SCALE = Key(GAME, "HUD", "MinimapScale")
STAMPS = Key(GAME, "HUD", "ShowTimestamps")
GAMMA = Key(GAME, "Accessibility", "ColorGamma")    # the client's interface leaves it out
SHADOW = Key(GAME, "Performance", "ShadowQuality")  # only in game.cfg
SHOP = Key(INPUT, "GameEvents", "evtOpenShop")
SMART = Key(INPUT, "Quickbinds", "evtCastSpell1smart")

NO_FILE_WRITTEN = "the client could not write its file"


class Client:
    """Holds the account's settings like the League client: all of them in ``memory``, some
    of them, typed, behind its interface."""

    def __init__(self, path):
        self.path = path
        self.calls = []
        self.ready = True
        self.fails = {}  # method -> exception
        self.takes = True
        self.data = {
            "game": {"General": {"GameMouseSpeed": 10},
                     "HUD": {"MinimapScale": 1.7999999523162842, "ShowTimestamps": False}},
            "input": {"GameEvents": {"evtOpenShop": "[p]"},
                      "Quickbinds": {"evtCastSpell1smart": False}}}
        self.memory = self.file()

    def file(self):
        with open(self.path, encoding="utf-8", newline="") as f:
            return persistedValues(f.read())

    def _call(self, name, *args):
        self.calls.append((name, *args))
        if name in self.fails:
            raise self.fails[name]

    async def getGameOptions(self):
        self._call("get")
        return json.loads(json.dumps(self.data)) if self.ready else None

    async def patchGameOptions(self, kind, data):
        self._call("patch", kind, data)
        for section, values in data.items():
            for name, value in values.items():
                assert type(value) is type(self.data[kind][section][name]), (name, value)
                if self.takes:
                    self.data[kind][section][name] = value

    async def reloadGameOptions(self):
        self._call("reload")
        self.memory = self.file()
        for key, text in self.memory.items():
            section = self.data[key.file].get(key.section, {})
            if key.name in section:
                section[key.name] = game_options._typed(text, section[key.name])

    async def saveGameOptions(self):
        self._call("save")
        for kind, sections in self.data.items():
            for section, values in sections.items():
                for name, value in values.items():
                    self.memory[Key(kind, section, name)] = game_options._text(value)
        with open(self.path, encoding="utf-8", newline="") as f:
            text = f.read()
        try:
            with open(self.path, "w", encoding="utf-8", newline="") as f:
                f.write(editPersisted(text, self.memory))
        except PermissionError:
            self.calls.append(NO_FILE_WRITTEN)

    def sent(self):
        return [call for call in self.calls if call != ("get",)]


class OptionsTest(Folders, unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        super().setUp()
        self.client = Client(self.path(PERSISTED))
        self.enterContext(mock.patch.object(game_options, "TAKEN_WAIT", 0))

    async def save(self, changes, client=None, **kwargs):
        kwargs.setdefault("gameRunning", notRunning)
        return await game_options.save(self.folder, changes, client, self.root, **kwargs)

    def values(self):
        return gs.load(self.folder).values

    async def test_client_closed(self):
        self.assertEqual(await self.save({SPEED: "14", SHADOW: "4"}), game_options.SAVED_FILES)
        self.assertEqual((self.values()[SPEED], self.values()[SHADOW]), ("14", "4"))
        self.assertEqual(await self.save({SPEED: "14"}), game_options.UNCHANGED)

    async def test_client_open(self):
        changes = {SPEED: "14", SCALE: "0.5000", STAMPS: "1", SHOP: "[b]", SMART: "1",
                   GAMMA: "0.4000", SHADOW: "4"}
        self.assertEqual(await self.save(changes, self.client), game_options.SAVED)
        self.assertEqual(self.client.sent(), [
            ("reload",),
            ("patch", "game", {"General": {"GameMouseSpeed": 14},
                               "HUD": {"MinimapScale": .5, "ShowTimestamps": True}}),
            ("patch", "input", {"GameEvents": {"evtOpenShop": "[b]"},
                                "Quickbinds": {"evtCastSpell1smart": True}}),
            ("save",)])
        self.assertEqual({key: self.values()[key] for key in changes}, changes)
        self.assertEqual(self.read("game.cfg"), GAME_CFG.replace("Speed=10", "Speed=14").replace(
            "Scale=1.8000", "Scale=0.5000").replace("Quality=2", "Quality=4"))

    async def test_what_was_changed_in_the_client_is_shown_and_kept(self):
        # changed on the client's own settings page, and not in its file yet
        self.client.data["game"]["HUD"]["ShowTimestamps"] = True
        options = await game_options.load(self.folder, self.client)
        self.assertEqual((options.values[STAMPS], options.settings.values[STAMPS]), ("1", "0"))
        self.assertEqual(options.values[SCALE], "1.8000")
        self.assertEqual(await self.save({SPEED: "14"}, self.client), game_options.SAVED)
        self.assertIs(self.client.data["game"]["HUD"]["ShowTimestamps"], True)
        self.assertEqual(self.values()[STAMPS], "1")

    async def test_locked_files_stay_locked_and_are_not_taken_by_the_account(self):
        gs.setLocked(self.folder, True)
        self.client.data["game"]["HUD"]["ShowTimestamps"] = True
        self.client.data["game"]["HUD"]["MinimapScale"] = 0.25
        options = await game_options.load(self.folder, self.client)
        self.assertEqual((options.free, options.values[STAMPS]), (False, "0"))
        self.assertEqual(await self.save({SPEED: "14", GAMMA: "0.4000"}, self.client),
                         game_options.SAVED)
        self.assertEqual(self.client.sent(), [
            ("patch", "game", {"General": {"GameMouseSpeed": 14}}), ("save",), NO_FILE_WRITTEN])
        self.assertEqual((self.values()[SPEED], self.values()[GAMMA], self.values()[SCALE]),
                         ("14", "0.4000", "1.8000"))
        self.assertEqual(gs.lockState(self.folder), gs.LOCKED)

    async def test_client_still_loading(self):
        self.client.ready = False
        self.assertEqual(await self.save({SPEED: "14"}, self.client), game_options.SAVED_FILES)
        self.assertEqual(self.client.sent(), [])
        self.assertEqual(self.values()[SPEED], "14")

    async def test_client_closed_or_failing_on_the_way(self):
        for error in (ReferenceError(), aiohttp.ClientError(), asyncio.TimeoutError(),
                      ConnectionResetError()):
            # without a client the files are all there is; one that is silent can overwrite them
            gone = isinstance(error, ReferenceError)
            for method, result in (("get", game_options.SAVED_FILES if gone
                                    else game_options.CLIENT_REFUSED),
                                   ("reload", game_options.CLIENT_REFUSED),
                                   ("patch", game_options.CLIENT_REFUSED),
                                   ("save", game_options.CLIENT_REFUSED)):
                with self.subTest(error=error, method=method):
                    for name, text in TEXTS.items():
                        self.write(name, text)
                    client = Client(self.path(PERSISTED))
                    client.fails = {method: error}
                    with mock.patch.object(game_options.logger, "warning") as warning:
                        self.assertEqual(await self.save({SPEED: "14"}, client), result)
                    warning.assert_called()
                    self.assertEqual(self.values()[SPEED], "14")

    async def test_client_that_answers_but_keeps_its_values(self):
        self.client.takes = False
        self.client.reloadGameOptions = mock.AsyncMock()
        self.assertEqual(await self.save({SPEED: "14"}, self.client), game_options.CLIENT_REFUSED)

    async def test_client_that_never_answers(self):
        self.client.getGameOptions = lambda: asyncio.sleep(60)
        with mock.patch.object(game_options, "CLIENT_TIMEOUT", .01), \
                mock.patch.object(game_options.logger, "warning"):
            options = await game_options.load(self.folder, self.client)
        self.assertEqual((options.client, options.values[SPEED]), ({}, "10"))
        self.assertTrue(options.silent)

    async def test_client_that_hangs_after_the_save(self):
        real, calls = self.client.getGameOptions, []

        async def get():
            calls.append(1)
            if len(calls) > 1:
                await asyncio.sleep(60)
            return await real()

        self.client.getGameOptions = get
        with mock.patch.object(game_options, "CLIENT_TIMEOUT", .05), \
                mock.patch.object(game_options.logger, "warning"):
            self.assertEqual(await self.save({SPEED: "14"}, self.client), game_options.CLIENT_REFUSED)
        self.assertLessEqual(len(calls), 3)  # one limit for all the looks together

    async def test_client_that_writes_its_old_values_a_moment_later(self):
        old = self.read(PERSISTED)
        real, calls = self.client.getGameOptions, []

        async def get():
            calls.append(1)
            if len(calls) == 3:  # after the first good look at client and files
                self.write(PERSISTED, old)
            return await real()

        self.client.getGameOptions = get
        self.assertEqual(await self.save({SPEED: "14"}, self.client), game_options.CLIENT_REFUSED)

    async def test_a_client_that_never_writes_its_file_is_noticed(self):
        # it takes the change, but the file goes back
        async def save():
            self.write(PERSISTED, TEXTS[PERSISTED])

        self.client.saveGameOptions = save
        self.assertEqual(await self.save({SPEED: "14"}, self.client), game_options.CLIENT_REFUSED)

    async def test_only_the_account_file_decides_whether_the_client_can_write(self):
        self.client.data["game"]["General"]["GameMouseSpeed"] = 16
        for name, speed in (("game.cfg", "16"), (PERSISTED, "10")):
            os.chmod(self.path(name), 0o444)
            options = await game_options.load(self.folder, self.client)
            self.assertEqual((options.free, options.values[SPEED]), (speed == "16", speed))
            os.chmod(self.path(name), 0o644)

    async def test_copies_hold_what_the_client_has(self):
        cursor = Key(GAME, "HUD", "ShowSpellCosts")
        self.client.data["game"]["General"]["GameMouseSpeed"] = 16   # not in the file yet
        self.client.data["game"]["HUD"]["ShowSpellCosts"] = True     # in none of the files
        self.client.data["game"]["HUD"]["OfALaterPatch"] = 1         # and not known either
        self.assertIn(cursor, OPTIONS)
        texts = (await game_options.load(self.folder, self.client)).texts()
        values = gs.fromTexts(texts).values
        self.assertEqual((values[SPEED], values[cursor]), ("16", "1"))
        self.assertNotIn(Key(GAME, "HUD", "OfALaterPatch"), values)

        gs.saveCopy(TEXTS, "mine", self.root)
        await self.save({SPEED: "14"}, self.client)
        auto = [c["name"] for c in gs.listCopies(self.root) if c["auto"]]
        self.assertEqual(gs.fromTexts(gs.readCopy(auto[0], self.root)).values[SPEED], "16")
        self.client.data["game"]["General"]["GameMouseSpeed"] = 17
        await self.save(None, self.client, restore="mine")
        speeds = {gs.fromTexts(gs.readCopy(c["name"], self.root)).values[SPEED]
                  for c in gs.listCopies(self.root) if c["auto"]}
        self.assertEqual(speeds, {"16", "17"})

    async def test_restore_of_the_files_as_they_are_keeps_what_the_client_had(self):
        gs.saveCopy(TEXTS, "mine", self.root)
        self.client.data["game"]["General"]["GameMouseSpeed"] = 16
        self.assertEqual(await self.save(None, self.client, restore="mine"), game_options.SAVED)
        self.assertEqual(self.client.data["game"]["General"]["GameMouseSpeed"], 10)
        [auto] = [c for c in gs.listCopies(self.root) if c["auto"]]
        self.assertEqual(gs.fromTexts(gs.readCopy(auto["name"], self.root)).values[SPEED], "16")
        # nothing goes away: no further copy
        for client in (None, self.client):
            self.assertEqual(await self.save(None, client, restore="mine"), game_options.UNCHANGED)
        self.assertEqual([c for c in gs.listCopies(self.root) if c["auto"]], [auto])

    async def test_restore_over_a_damaged_file(self):
        gs.saveCopy(TEXTS, "mine", self.root)
        for client, result in ((None, game_options.SAVED_FILES), (self.client, game_options.SAVED)):
            self.write(PERSISTED, "{ broken")
            self.client.data["game"]["General"]["GameMouseSpeed"] = 16
            with self.assertRaises(gs.GameSettingsError):
                await self.save({SPEED: "14"}, client)
            self.assertEqual(await self.save(None, client, restore="mine"), result)
            self.assertEqual(gs.load(self.folder).values, gs.fromTexts(TEXTS).values)
        self.assertEqual(self.client.data["game"]["General"]["GameMouseSpeed"], 10)

    async def test_the_lock_takes_the_clients_values_first(self):
        self.client.data["game"]["General"]["GameMouseSpeed"] = 16
        with self.assertRaises(gs.GameSettingsError):
            await game_options.setLocked(self.folder, True, self.client, self.root, lambda: True)
        self.assertEqual((self.texts(), gs.lockState(self.folder)), (TEXTS, gs.UNLOCKED))
        await game_options.setLocked(self.folder, True, self.client, self.root, notRunning)
        self.assertEqual((self.values()[SPEED], gs.lockState(self.folder)), ("16", gs.LOCKED))
        # unlocking changes no value, also while a game runs
        self.client.data["game"]["General"]["GameMouseSpeed"] = 3
        await game_options.setLocked(self.folder, False, self.client, self.root, lambda: True)
        self.assertEqual((self.values()[SPEED], gs.lockState(self.folder)), ("16", gs.UNLOCKED))

    async def test_a_value_the_client_cannot_have_is_not_sent(self):
        self.client.data["game"]["General"]["GameMouseSpeed"] = True  # a type the text does not fit
        self.client.reloadGameOptions = mock.AsyncMock()
        self.assertEqual(await self.save({SPEED: "14"}, self.client), game_options.CLIENT_REFUSED)
        self.assertNotIn("patch", [call[0] for call in self.client.calls])

    def test_typed(self):
        for text, like, value in (
                ("1", False, True), ("0", True, False), ("2", True, None), ("", False, None),
                ("14", 10, 14), ("14.0000", 10, 14), ("0.5000", 1, .5), ("0.5", 1.0, .5),
                ("1", .5, 1.0), ("x", 1, None), ("x", .5, None), ("", 1, None), ("nan", .5, None),
                ("9" * 400, 1, None), ("9" * 400, .5, None), ("[q]", "[w]", "[q]")):
            with self.subTest(text=text[:20], like=like):
                typed = game_options._typed(text, like)
                self.assertEqual((typed, type(typed)), (value, type(value)))

    def test_numbers_of_settings_the_app_does_not_know(self):
        key = Key(GAME, "Later", "Scale")
        self.assertTrue(game_options._same(key, "0.123456", "0.1235"))
        self.assertTrue(game_options._same(key, "1", "1.0000"))
        for a, b in (("0.12", "0.13"), ("1", "x"), ("x", "y"), (None, "1")):
            self.assertFalse(game_options._same(key, a, b))

    async def test_refused_while_the_game_runs(self):
        for restore in (None, "x"):
            with self.assertRaises(gs.GameSettingsError) as caught:
                await self.save({SPEED: "14"}, self.client, gameRunning=lambda: True, restore=restore)
            self.assertEqual(caught.exception.reason, "game-running")
        self.assertEqual((self.client.calls, self.texts()), ([], TEXTS))

    async def test_a_failed_write_never_reaches_the_client(self):
        with mock.patch.object(gs.os, "replace", side_effect=PermissionError(13, "in use")), \
                self.assertRaises(gs.GameSettingsError):
            await self.save({SPEED: "14"}, self.client)
        self.assertEqual((self.client.sent(), self.texts()), ([], TEXTS))

    async def test_restore(self):
        for locked in (False, True):
            for client in (None, self.client):
                with self.subTest(locked=locked, client=client):
                    gs.saveCopy(gs.load(self.folder).texts, "before", self.root, overwrite=True)
                    before = self.texts()
                    gs.setLocked(self.folder, locked)
                    speed = self.values()[SPEED]
                    await self.save({SPEED: "3", SHOP: "[x]", SHADOW: "0"}, client)
                    self.assertNotEqual(self.texts(), before)
                    result = await self.save(None, client, restore="before")
                    self.assertEqual(result, game_options.SAVED if client
                                     else game_options.SAVED_FILES)
                    self.assertEqual(self.texts(), before)
                    if client:
                        self.assertEqual(client.data["game"]["General"]["GameMouseSpeed"], int(speed))
                    self.assertEqual(await self.save(None, client, restore="before"),
                                     game_options.UNCHANGED)
                    gs.setLocked(self.folder, False)


class RequestsTest(unittest.IsolatedAsyncioTestCase):
    """What the connector sends."""

    async def asyncSetUp(self):
        self.requests, self.status = [], 200
        self.answers = {"/lol-game-settings/v1/ready": True,
                        "/lol-game-settings/v1/game-settings": {"HUD": {"MinimapScale": 1.0}},
                        "/lol-game-settings/v1/input-settings": {"GameEvents": {"evtOpenShop": "[p]"}}}

        def request(method):
            async def send(path, json=None, **kwargs):
                self.requests.append((method, path, json))
                answer = self.answers.get(path)
                response = mock.Mock(
                    status=404 if method == "get" and answer is None else self.status,
                    json=mock.AsyncMock(return_value=answer), read=mock.AsyncMock())
                if self.status >= 400:
                    response.raise_for_status.side_effect = aiohttp.ClientError()
                return response
            return send

        session = mock.Mock(**{m: request(m) for m in ("get", "post", "patch")})
        self.enterContext(mock.patch.object(realConnector, "lcuSess", session))
        self.enterContext(mock.patch.object(realConnector, "stateSemaphore", asyncio.Semaphore(1)))

    async def test_requests(self):
        self.assertEqual(await realConnector.getGameOptions(), {
            "game": {"HUD": {"MinimapScale": 1.0}}, "input": {"GameEvents": {"evtOpenShop": "[p]"}}})
        self.requests.clear()
        await realConnector.reloadGameOptions()
        await realConnector.patchGameOptions("game", {"HUD": {"MinimapScale": 2.0}})
        await realConnector.saveGameOptions()
        self.assertEqual(self.requests, [
            ("post", "/lol-game-settings/v1/reload-post-game", None),
            ("patch", "/lol-settings/v2/account/GamePreferences/game-settings",
             {"schemaVersion": 1, "data": {"HUD": {"MinimapScale": 2.0}}}),
            ("post", "/lol-game-settings/v1/save", None)])

    async def test_not_ready(self):
        for answer in (False, None):  # None: a client without this resource
            self.answers["/lol-game-settings/v1/ready"] = answer
            self.assertIsNone(await realConnector.getGameOptions())

    async def test_errors_are_raised(self):
        self.status = 500
        for call in (realConnector.getGameOptions(), realConnector.saveGameOptions(),
                     realConnector.reloadGameOptions(), realConnector.patchGameOptions("game", {})):
            with self.assertRaises(aiohttp.ClientError):
                await call

    async def test_closed_client(self):
        calls = (realConnector.getGameOptions, realConnector.saveGameOptions,
                 realConnector.reloadGameOptions, lambda: realConnector.patchGameOptions("game", {}))
        session = aiohttp.ClientSession()
        await session.close()
        # after close(), in the middle of it, and with a session that closed on the way
        for semaphore, sess in ((None, None), (None, realConnector.lcuSess),
                                (asyncio.Semaphore(1), session)):
            with mock.patch.object(realConnector, "lcuSess", sess), \
                    mock.patch.object(realConnector, "stateSemaphore", semaphore):
                for call in calls:
                    with self.assertRaises(ReferenceError):
                        await call()

    async def test_an_error_of_the_app_is_not_taken_for_a_closed_client(self):
        realConnector.lcuSess.closed = False
        realConnector.lcuSess.post = mock.AsyncMock(side_effect=TypeError("a bug"))
        with self.assertRaises(TypeError):
            await realConnector.saveGameOptions()


if __name__ == "__main__":
    unittest.main()
