"""connector with the client closed: the icon getters over the static manager and the mirror.

The real connector object is used and no client is started. The mirror is FakeMirror of
tests/test_static_source.py and the static manager is built from the tables of
tests/fixtures/static_source/. Icons are written under a temporary working directory,
restored in cleanup. The start-up test runs the real start() and close() with the steps that
need a client replaced.
"""
import asyncio
import logging
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import aiohttp

from app.common.signals import signalBus
from app.lol import connector as connector_module
from app.lol import recording_match, static_source
from app.lol.connector import connector
from tests import LOG_RECORDS
from tests.test_connector_slots import _Manager
from tests.test_static_source import PNG, FakeMirror, fixtureManager, resetStaticSource

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (getter, its argument, the file it returns, the manager method that gives the asset path)
ICONS = (
    ("getChampionIcon", 115, "app/resource/game/champion icons/115.png", "getChampionIconPath"),
    ("getItemIcon", 1056, "app/resource/game/item icons/1056.png", "getItemIconPath"),
    ("getSummonerSpellIcon", 4, "app/resource/game/summoner spell icons/4.png",
     "getSummonerSpellIconPath"),
    ("getRuneIcon", 8229, "app/resource/game/rune icons/8229.png", "getRuneIconPath"),
    # the sub style of a scoreboard row is asked for as a rune
    ("getRuneIcon", 8400, "app/resource/game/rune icons/8400.png", "getRuneIconPath"),
    ("getProfileIcon", 523, "./app/resource/game/profile icons/523.jpg",
     "getSummonerProfileIconPath"),
    ("getAugmentIcon", 1205, "app/resource/game/augment icons/1205.png", "getAugmentsIconPath"),
)


def run(coro, seconds=10):
    """runs a test's coroutine to its end; the test fails when that takes more than `seconds`"""
    async def limited():
        task = asyncio.ensure_future(coro)
        _, waiting = await asyncio.wait({task}, timeout=seconds)
        if waiting:
            task.cancel()
            raise AssertionError(f"the test's coroutine did not end within {seconds} s")
        return task.result()

    return asyncio.run(limited())


class _Case(unittest.TestCase):
    """The connector as it is with the client closed and the static data loaded"""

    workingDirectory = "temporary"

    def setUp(self):
        saved = dict(connector.__dict__)
        self.addCleanup(self.restore, saved)
        resetStaticSource()
        self.addCleanup(resetStaticSource)
        self.mirror = FakeMirror().install(self)

        self.config = tempfile.mkdtemp(prefix="seraphine-offline-config-")
        self.addCleanup(shutil.rmtree, self.config, ignore_errors=True)
        patcher = mock.patch.object(static_source, "config_dir", lambda: self.config)
        patcher.start()
        self.addCleanup(patcher.stop)

        # built before the working directory changes: JsonManager opens a bundled file
        self.manager = fixtureManager()
        self.otherManager = fixtureManager()
        if self.workingDirectory == "temporary":
            cwd = os.getcwd()
            self.dir = tempfile.mkdtemp(prefix="seraphine-offline-icons-")
            self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
            os.chdir(self.dir)
            self.addCleanup(os.chdir, cwd)

        static_source.manager = self.manager
        connector.manager = self.manager
        connector.hasClientData = False

        self.popups = []
        slot = lambda name, exc: self.popups.append(name)  # noqa: E731
        signalBus.lcuApiExceptionRaised.connect(slot)
        self.addCleanup(signalBus.lcuApiExceptionRaised.disconnect, slot)

        seraphine = logging.getLogger("Seraphine")
        self.addCleanup(seraphine.setLevel, seraphine.level)
        seraphine.setLevel(logging.WARNING)
        del LOG_RECORDS[:]

    @staticmethod
    def restore(saved):
        connector.__dict__.clear()
        connector.__dict__.update(saved)

    def url(self, method, argument):
        return static_source.assetUrl(getattr(self.manager, method)(argument))


class BundledIconTest(_Case):
    workingDirectory = "repository"

    def test_id_zero_is_the_bundled_image_and_asks_nothing(self):
        self.assertEqual(os.path.abspath(os.getcwd()), ROOT)
        for getter, argument, path in (("getItemIcon", 0, "app/resource/images/item-0.png"),
                                       ("getRuneIcon", 0, "app/resource/images/rune-0.png"),
                                       ("getChampionIcon", 0, "app/resource/images/champion-0.png"),
                                       ("getChampionIcon", -1, "app/resource/images/champion-0.png")):
            with self.subTest(getter=getter, argument=argument):
                self.assertEqual(run(getattr(connector, getter)(argument)), path)
        self.assertEqual(self.mirror.requests, [])
        self.assertEqual(self.popups, [])


class OfflineIconTest(_Case):
    def test_the_connector_has_no_client_state(self):
        self.assertEqual((connector.semaphore, connector.iconSemaphore, connector.lcuSess),
                         (None, None, None))
        self.assertFalse(connector.hasClientData)

    def test_a_missing_icon_is_downloaded_from_the_mirror(self):
        calls = list(connector.callStack)
        for getter, argument, path, method in ICONS:
            with self.subTest(getter=getter, argument=argument):
                del self.mirror.requests[:]
                self.assertEqual(run(getattr(connector, getter)(argument)), path)

                self.assertEqual(self.mirror.requests, [self.url(method, argument)])
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), PNG)
                self.assertFalse(os.path.exists(path + ".part"))
        self.assertEqual(self.mirror.proxies, [None] * len(ICONS))
        self.assertEqual(self.mirror.closed, self.mirror.sessions)
        self.assertEqual(self.popups, [])
        # no client request was recorded
        self.assertEqual(list(connector.callStack), calls)

    def test_an_icon_on_disk_is_returned_without_a_request(self):
        for getter, argument, path, _ in ICONS:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(b"saved before")
        for getter, argument, path, _ in ICONS:
            with self.subTest(getter=getter, argument=argument):
                self.assertEqual(run(getattr(connector, getter)(argument)), path)
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), b"saved before")
        self.assertEqual(self.mirror.requests, [])

    def test_an_empty_file_counts_as_missing(self):
        getter, argument, path, method = ICONS[0]
        os.makedirs(os.path.dirname(path))
        open(path, "wb").close()

        self.assertEqual(run(connector.getChampionIcon(argument)), path)
        self.assertEqual(self.mirror.requests, [self.url(method, argument)])
        self.assertEqual(os.path.getsize(path), len(PNG))

    def test_an_answer_other_than_200_returns_the_path_and_writes_nothing(self):
        getter, argument, path, method = ICONS[0]
        self.mirror.failure = {"icon": 404}

        self.assertEqual(run(connector.getChampionIcon(argument)), path)
        self.assertFalse(os.path.exists(path))
        self.assertEqual([line for line in LOG_RECORDS if "icon download" in line], [
            "WARNING - [StaticSource] icon download answered 404, nothing written"])
        self.assertEqual(self.popups, [])
        # the next call downloads again
        self.mirror.failure = {}
        self.assertEqual(run(connector.getChampionIcon(argument)), path)
        self.assertEqual(os.path.getsize(path), len(PNG))
        self.assertEqual(len(self.mirror.requests), 2)

    def test_a_mirror_that_cannot_be_reached_raises_static_data_error(self):
        self.mirror.failure = {"icon": aiohttp.ClientConnectionError("secret text")}
        with self.assertRaises(static_source.StaticDataError) as raised:
            run(connector.getItemIcon(1056))
        self.assertEqual(str(raised.exception), "ClientConnectionError")
        self.assertEqual(self.popups, [])
        self.assertEqual(len(self.mirror.requests), 1)

    def test_rows_that_ask_for_one_icon_at_the_same_time_share_one_download(self):
        async def go():
            return await asyncio.gather(*(connector.getChampionIcon(115) for _ in range(5)),
                                        connector.getItemIcon(1056))

        self.assertEqual(run(go()), ["app/resource/game/champion icons/115.png"] * 5
                         + ["app/resource/game/item icons/1056.png"])
        self.assertEqual(len(self.mirror.requests), 2)
        self.assertEqual((self.mirror.sessions, self.mirror.closed), (1, 1))

    def test_an_item_the_tables_do_not_know_gets_the_placeholder_image(self):
        logging.getLogger("Seraphine").setLevel(logging.CRITICAL)
        self.assertEqual(run(connector.getItemIcon(999999)),
                         "app/resource/game/item icons/999999.png")
        self.assertEqual(self.mirror.requests, [
            static_source.BASE + "default/assets/items/icons2d/gp_ui_placeholder.png"])

    def test_a_splash_is_not_served_by_the_mirror(self):
        skin = {"skinId": 115000, "splashPath": "/lol-game-data/assets/splash/115000.jpg",
                "uncenteredSplashPath": "/lol-game-data/assets/uncentered/115000.jpg"}
        with self.assertRaises(ReferenceError):
            run(connector.getChampionSplashes(skin, True))
        self.assertEqual(self.mirror.requests, [])
        self.assertEqual(self.popups, [])

    def test_without_static_data_a_getter_ends_in_the_quiet_reference_error(self):
        static_source.manager = None
        connector.manager = None
        self.assertNoMirror()

    def test_a_manager_that_is_not_the_static_one_does_not_use_the_mirror(self):
        # a manager some other code put there, with and without loaded static data
        connector.manager = self.otherManager
        self.assertNoMirror()
        static_source.manager = None
        self.assertNoMirror()

    def test_with_client_data_the_mirror_is_not_used(self):
        connector.hasClientData = True
        self.assertNoMirror()

    def assertNoMirror(self):
        for getter, argument, path, _ in ICONS:
            with self.subTest(getter=getter):
                with self.assertRaises(ReferenceError):
                    run(getattr(connector, getter)(argument))
                self.assertFalse(os.path.exists(path))
        self.assertEqual(self.mirror.requests, [])
        self.assertEqual(self.popups, [])


class StartTest(_Case):
    """the real start() and close() with the steps that need a client replaced"""

    def test_a_getter_called_while_the_client_data_loads_uses_the_static_manager(self):
        client = _Manager()
        seen = {}

        async def nothing(*args, **kwargs):
            return None

        async def initManager():
            # start() has made the request slots; the client's tables are not there yet
            seen["slots"] = connector.semaphore is not None and connector.iconSemaphore is not None
            seen["state"] = connector.hasClientData, connector.manager is self.manager
            seen["path"] = await connector.getChampionIcon(115)
            seen["requests"] = list(self.mirror.requests)
            connector.manager = client

        download = mock.AsyncMock()
        patches = [
            mock.patch.object(connector_module, "getPortTokenServer",
                              return_value=(4321, "token", "NA1")),
            mock.patch.object(connector, "_LolClientConnector__initSessions", nothing),
            mock.patch.object(connector, "_LolClientConnector__initPlatformInfo", lambda: None),
            mock.patch.object(connector, "_LolClientConnector__initManager", initManager),
            mock.patch.object(connector, "_LolClientConnector__initFolder", lambda: None),
            mock.patch.object(connector, "_LolClientConnector__runListener", nothing),
            mock.patch.object(connector, "_LolClientConnector__initRuneStyle", nothing),
            mock.patch.object(connector, "_LolClientConnector__downloadIcon", download),
        ]

        async def go():
            for patcher in patches:
                patcher.start()
            try:
                await connector.start(4321)
                started = connector.hasClientData, connector.manager is client
                # with the client's tables in place a missing icon is asked from the client
                missing = await connector.getItemIcon(1056)
                await connector.close()
                return started, missing
            finally:
                for patcher in reversed(patches):
                    patcher.stop()

        started, missing = run(go())

        self.assertEqual(seen["slots"], True)
        self.assertEqual(seen["state"], (False, True))
        self.assertEqual(seen["path"], "app/resource/game/champion icons/115.png")
        self.assertEqual(seen["requests"], [static_source.BASE + "default/v1/champion-icons/115.png"])
        with open(seen["path"], "rb") as f:
            self.assertEqual(f.read(), PNG)

        self.assertEqual(started, (True, True))
        self.assertEqual(missing, "app/resource/game/item icons/1056.png")
        download.assert_awaited_once_with(client.getItemIconPath(1056), missing)
        self.assertEqual(len(self.mirror.requests), 1)

        # close() goes back to the static manager, so a page shown without a client still works
        self.assertEqual((connector.hasClientData, connector.manager is self.manager,
                          connector.semaphore), (False, True, None))
        self.assertEqual(self.popups, [])

    def test_a_connector_that_never_loaded_static_data_resets_to_no_manager(self):
        static_source.manager = None

        async def go():
            await connector.close()

        run(go())
        self.assertEqual((connector.manager, connector.hasClientData), (None, False))


class AdoptTest(_Case):
    # ensureLoaded() builds a JsonManager, which opens a bundled file; no icon is written
    workingDirectory = "repository"

    def setUp(self):
        super().setUp()
        static_source.manager = None
        connector.manager = None

    def test_the_static_manager_is_taken_while_no_client_data_is_loaded(self):
        async def go():
            await static_source.ensureLoaded()
            connector.adoptStaticManager()

        run(go())
        self.assertIsNotNone(static_source.manager)
        self.assertIs(connector.manager, static_source.manager)
        self.assertFalse(connector.hasClientData)
        self.assertEqual(connector.manager.champs[115], "Ziggs")

    def test_a_load_that_ends_after_the_client_connected_leaves_the_client_manager(self):
        client = _Manager()

        async def go():
            self.mirror.gate = asyncio.Event()
            load = asyncio.ensure_future(static_source.ensureLoaded())
            for _ in range(5):
                await asyncio.sleep(0)
            # the client connects while the tables are still on their way
            connector.manager = client
            connector.hasClientData = True
            self.mirror.gate.set()
            await load
            connector.adoptStaticManager()

        run(go())
        self.assertIsNotNone(static_source.manager)
        self.assertIs(connector.manager, client)
        self.assertTrue(connector.hasClientData)

    def test_cleared_static_data_is_dropped_by_the_next_adopt(self):
        async def go():
            await static_source.ensureLoaded()
            connector.adoptStaticManager()

        run(go())
        requests = len(self.mirror.requests)
        static_source.clearCache()
        # the connector still holds the cleared manager, which is not the static one
        self.assertIsNotNone(connector.manager)
        with self.assertRaises(ReferenceError):
            run(connector.getChampionIcon(115))
        self.assertEqual(len(self.mirror.requests), requests)
        connector.adoptStaticManager()
        self.assertIsNone(connector.manager)


class RecordingMatchTest(_Case):
    def test_a_static_manager_is_not_a_connected_client(self):
        match = types.SimpleNamespace(server="NA1", game_id=5123456789)
        connector.server = "NA1"
        local = mock.AsyncMock(return_value=None)
        remote = mock.AsyncMock(return_value=None)

        with mock.patch.object(connector, "getGameDetailByGameIdQuietly", local), \
                mock.patch.object(connector, "getGameSummaryViaSgpQuietly", remote):
            self.assertIsNone(run(recording_match.result_for(match)))
            self.assertEqual((local.await_count, remote.await_count), (0, 0))

            connector.hasClientData = True
            self.assertIsNone(run(recording_match.result_for(match)))
            self.assertEqual((local.await_count, remote.await_count), (1, 1))

    def test_a_client_that_ends_during_the_lookup_gives_no_result(self):
        # A client found through its lockfile has no server name, so the match has none and
        # the server check passes after the client ended. The connector then holds the
        # static manager, which could name the champion and the queue: only hasClientData
        # says that the client is gone
        puuid = "local-player-puuid"
        match = recording_match.Match("", 5123456789, recording_match.account_key(puuid))
        game = {"gameId": match.game_id, "queueId": 420, "gameDuration": 1970,
                "participantIdentities": [{"participantId": 7, "player": {"puuid": puuid}}],
                "participants": [{"participantId": 7, "championId": 115, "stats": {
                    "win": True, "kills": 10, "deaths": 2, "assists": 9}}]}
        remote = mock.AsyncMock(return_value=None)

        def connected():
            connector.server = None
            connector.manager = self.otherManager
            connector.hasClientData = True

        async def ended(gameId):
            # what the connector's reset leaves behind
            connector.hasClientData = False
            connector.manager = static_source.manager
            return game

        with mock.patch.object(recording_match, "isChineseText", return_value=False), \
                mock.patch.object(connector, "getGameSummaryViaSgpQuietly", remote):
            # the client stays: this game gives a result
            connected()
            local = mock.AsyncMock(return_value=game)
            with mock.patch.object(connector, "getGameDetailByGameIdQuietly", local):
                result = run(recording_match.result_for(match))
            self.assertEqual((result["champion"], result["kda"], result["duration"]),
                             ("Ziggs", [10, 2, 9], 1970))

            connected()
            local = mock.AsyncMock(side_effect=ended)
            with mock.patch.object(connector, "getGameDetailByGameIdQuietly", local):
                self.assertIsNone(run(recording_match.result_for(match)))
            self.assertIs(connector.manager, static_source.manager)
            self.assertIsNotNone(connector.manager)
            self.assertEqual((local.await_count, remote.await_count), (1, 0))


if __name__ == "__main__":
    unittest.main()
