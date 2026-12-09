"""connector: the request slots of retry's lanes (cfg.separateSlots) and the icon downloads,
driven through the real connector.start() / close() against the fake game client of
tests/test_connector_requests.py (stdlib http.server on 127.0.0.1). Patched: the discovery of
the client's port / token, the https base URL (pointed at the fake client over http), the
start-up steps that need a real client (game data tables, listener, and rune styles unless a
test gives the game data's rune styles), and the icon path lookups of the manager (a stub
with the client's asset paths).

Determinism: no test waits on the wall clock. History requests are held by the fake client on
its gate; "does not wait" means the call finishes while the gate is still closed, "waits"
means it has neither finished nor reached the client after the loop ran every task as far as
it can. Icons are written under a temporary working directory, restored in cleanup.
"""
import asyncio
import base64
import logging
import os
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import aiohttp

from app.common import perf_log
from app.common.config import cfg
from app.lol import connector as connector_module
from app.lol import tools
from app.lol.connector import connector, isReported
from tests import LOG_RECORDS
from tests.test_connector_requests import LCU_TOKEN, _ConnectorCase, _Handler, ok

_real_sleep = asyncio.sleep  # the helpers below must not use the patched sleep

HISTORY_REQUESTS = 40
GAME = {"gameId": 1, "participants": [{"participantId": 1}]}
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
CUT = "image/x-cut"  # content type the handler below answers with a body cut short

ICON_FOLDERS = ("champion icons", "item icons", "profile icons", "rune icons",
                "summoner spell icons", "augment icons", "splashes")


class _Manager:
    """The icon path lookups of JsonManager, as the client's asset paths, and the rune styles
    and names __initRuneStyle reads"""

    def __init__(self, perks=None):
        self.perks = perks

    def getRuneName(self, runeId):
        return f"rune {runeId}"

    def getRuneDesc(self, runeId):
        return ""

    def getRuneIconPath(self, runeId):
        return f"/lol-game-data/assets/v1/perk-images/{runeId}.png"

    def getSummonerProfileIconPath(self, iconId):
        return f"/lol-game-data/assets/v1/profile-icons/{iconId}.jpg"

    def getItemIconPath(self, iconId):
        return f"/lol-game-data/assets/ASSETS/Items/Icons2D/{iconId}.png"

    def getAugmentsIconPath(self, augmentId):
        return f"/lol-game-data/assets/ASSETS/UX/Cherry/Augments/{augmentId}.png"

    def getSummonerSpellIconPath(self, spellId):
        return f"/lol-game-data/assets/data/spells/icons2d/{spellId}.png"

    def getChampionIconPath(self, championId):
        return f"/lol-game-data/assets/v1/champion-icons/{championId}.png"


SKIN = {"skinId": 103001, "splashPath": "/lol-game-data/assets/splash/103001.jpg",
        "uncenteredSplashPath": "/lol-game-data/assets/uncentered/103001.jpg"}

# (name, call, client path, local file) of every icon getter
ICON_CALLS = (
    ("getRuneIcon", lambda: connector.getRuneIcon(8112),
     "/lol-game-data/assets/v1/perk-images/8112.png", "app/resource/game/rune icons/8112.png"),
    ("getProfileIcon", lambda: connector.getProfileIcon(29),
     "/lol-game-data/assets/v1/profile-icons/29.jpg", "./app/resource/game/profile icons/29.jpg"),
    ("getItemIcon", lambda: connector.getItemIcon(3031),
     "/lol-game-data/assets/ASSETS/Items/Icons2D/3031.png",
     "app/resource/game/item icons/3031.png"),
    ("getAugmentIcon", lambda: connector.getAugmentIcon(77),
     "/lol-game-data/assets/ASSETS/UX/Cherry/Augments/77.png",
     "app/resource/game/augment icons/77.png"),
    ("getChampionSplashes", lambda: connector.getChampionSplashes(SKIN, True),
     "/lol-game-data/assets/splash/103001.jpg", "app/resource/game/splashes/103001_centered.jpg"),
    ("getSummonerSpellIcon", lambda: connector.getSummonerSpellIcon(4),
     "/lol-game-data/assets/data/spells/icons2d/4.png",
     "app/resource/game/summoner spell icons/4.png"),
    ("getChampionIcon", lambda: connector.getChampionIcon(103),
     "/lol-game-data/assets/v1/champion-icons/103.png",
     "app/resource/game/champion icons/103.png"),
)
CHAMPION_ICON = ICON_CALLS[-1]

# (name, call, client paths) of every call on the 'state' lane
STATE_CALLS = (
    ("getReadyCheckStatus", lambda: connector.getReadyCheckStatus(),
     ("/lol-matchmaking/v1/ready-check",)),
    ("acceptMatchMaking", lambda: connector.acceptMatchMaking(),
     ("/lol-matchmaking/v1/ready-check/accept",)),
    ("getChampSelectSession", lambda: connector.getChampSelectSession(),
     ("/lol-champ-select/v1/session",)),
    ("getGameflowSession", lambda: connector.getGameflowSession(),
     ("/lol-gameflow/v1/session",)),
    ("getMapSide", lambda: connector.getMapSide(),
     ("/lol-champ-select/v1/pin-drop-notification",)),
    ("getCurrentChampion", lambda: connector.getCurrentChampion(),
     ("/lol-champ-select/v1/current-champion",)),
    ("selectChampion", lambda: connector.selectChampion(3, 10, completed=True),
     ("/lol-champ-select/v1/session/actions/3",)),
    ("banChampion", lambda: connector.banChampion(4, 11, completed=True),
     ("/lol-champ-select/v1/session/actions/4",)),
    ("emptyBan", lambda: connector.emptyBan(5),
     ("/lol-champ-select/v1/session/actions/5",)),
    ("acceptTrade", lambda: connector.acceptTrade(6),
     ("/lol-champ-select/v1/session/trades/6/accept",
      "/lol-champ-select/v1/ongoing-trade/6/clear")),
    ("acceptSwap", lambda: connector.acceptSwap(7),
     ("/lol-champ-select/v1/session/swaps/7/accept",
      "/lol-champ-select/v1/ongoing-swap/7/clear")),
    ("reroll", lambda: connector.reroll(),
     ("/lol-champ-select/v1/session/my-selection/reroll",)),
    ("createRunePage", lambda: connector.createRunePage("Test", 8000, 8100, [1, 2, 3]),
     ("/lol-perks/v1/pages",)),
    ("setOnlineAvailability", lambda: connector.setOnlineAvailability("chat"),
     ("/lol-chat/v1/me",)),
    ("showClientUx", lambda: connector.showClientUx(),
     ("/riotclient/ux-show",)),
)
SELECT_PATH = "/lol-champ-select/v1/session/actions/3"


def gamePath(gameId):
    return f"/lol-match-history/v1/games/{gameId}"


class _CutHandler(_Handler):
    """The fake client's handler; an answer of content type CUT announces more bytes than
    it sends and closes the connection, so reading the body fails"""

    def _reply(self, status, raw, ctype):
        if ctype != CUT:
            return super()._reply(status, raw, ctype)
        self.send_response(status)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(raw) + 1000))
        self.end_headers()
        self.wfile.write(raw)
        self.close_connection = True


class _SlotsCase(_ConnectorCase):

    def setUp(self):
        super().setUp()
        self.fake.server.RequestHandlerClass = type("Handler", (_CutHandler,), {"fake": self.fake})

        cwd = os.getcwd()
        self.dir = tempfile.mkdtemp(prefix="seraphine-slots-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        os.chdir(self.dir)
        self.addCleanup(os.chdir, cwd)
        for folder in ICON_FOLDERS:
            os.makedirs(os.path.join("app", "resource", "game", folder))

        saved = cfg.separateSlots.value
        self.addCleanup(setattr, cfg.separateSlots, "value", saved)

    def run_started(self, scenario, separate, watchdog=30, perks=None):
        """Runs scenario() on a connector started by the real start() (history slot: one
        request, cfg.separateSlots = `separate`) against the fake client, then close().
        Given `perks` (the rune styles of the game data), start() also runs the real
        __initRuneStyle, whose rune icon downloads go to the fake client.
        Returns (result, exception), except that a failed check inside the scenario fails
        the test; the semaphores made by perf_log.semaphore are recorded in self.made as
        (value, object)"""
        cfg.separateSlots.value = separate
        real = aiohttp.ClientSession
        url = self.fake.url
        self.made = []
        made_by_log = perf_log.semaphore

        def factory(*args, base_url=None, **kw):
            return real(*args, base_url=url, **kw)

        def semaphore(value):
            made = made_by_log(value)
            self.made.append((value, made))
            return made

        async def nothing(*args, **kwargs):
            return None

        async def initManager():
            connector.manager = _Manager(perks)

        async def go():
            patches = [
                mock.patch.object(connector_module, "getPortTokenServer",
                                  return_value=(self.fake.port, LCU_TOKEN, None)),
                mock.patch.object(connector_module, "getRiotClientPortToken",
                                  return_value=(None, None)),
                mock.patch.object(connector_module.perf_log, "semaphore", semaphore),
                mock.patch.object(aiohttp, "ClientSession", factory),
                mock.patch.object(connector, "_LolClientConnector__initManager", initManager),
                mock.patch.object(connector, "_LolClientConnector__initFolder", lambda: None),
                mock.patch.object(connector, "_LolClientConnector__runListener", nothing),
            ]
            if perks is None:
                patches.append(
                    mock.patch.object(connector, "_LolClientConnector__initRuneStyle", nothing))
            for p in patches:
                p.start()
            task = None
            try:
                connector.maxRefCnt = 1
                await connector.start(4321)
                task = asyncio.ensure_future(scenario())
                done, _ = await asyncio.wait({task}, timeout=watchdog)
                if not done:
                    self.fail(f"the scenario did not finish within {watchdog}s")
                try:
                    return task.result(), None
                except AssertionError:
                    raise  # a check inside the scenario failed: the test fails with its message
                except BaseException as e:
                    return None, e
            finally:
                if task is not None and not task.done():
                    task.cancel()
                self.fake.gate.set()
                await connector.close()
                for p in reversed(patches):
                    p.stop()

        return asyncio.run(go())

    async def within(self, coro, what, timeout=10):
        """Awaits coro under a watchdog; fails the test with `what` on expiry"""
        try:
            return await asyncio.wait_for(coro, timeout)
        except asyncio.TimeoutError:
            self.fail(f"timed out after {timeout}s: {what}")

    async def settle(self):
        """Lets every task run as far as it can"""
        for _ in range(50):
            await _real_sleep(0)

    async def hold_history(self):
        """Starts HISTORY_REQUESTS full-game requests the client holds; returns their tasks
        once the first one is at the client"""
        for gameId in range(1, HISTORY_REQUESTS + 1):
            self.fake.plan[gamePath(gameId)] = [("hold", 200, GAME)]
        tasks = [asyncio.ensure_future(connector.getGameDetailByGameId(gameId))
                 for gameId in range(1, HISTORY_REQUESTS + 1)]
        await self.until(lambda: self.fake.in_flight == 1, "the first history request held")
        await self.settle()
        return tasks

    def history_seen(self):
        return [p for p in self.fake.paths() if p.startswith("/lol-match-history/")]

    def plan_state_and_icons(self):
        for _, _, paths in STATE_CALLS:
            for path in paths:
                self.fake.plan[path] = [ok({"mapSide": "blue"})]
        for _, _, path, _ in ICON_CALLS:
            self.fake.plan[path] = [("raw", 200, PNG, "image/png")]


class SeparateSlotsOnTest(_SlotsCase):

    def test_start_makes_two_more_one_slot_semaphores_of_the_log_class(self):
        async def scenario():
            return connector.semaphore, connector.stateSemaphore, connector.iconSemaphore

        (history, state, icon), exc = self.run_started(scenario, separate=True)

        self.assertIsNone(exc)
        self.assertEqual(len({id(history), id(state), id(icon)}), 3)
        self.assertEqual(self.made, [(1, history), (1, state), (1, icon)])

    def test_state_calls_and_icons_do_not_wait_for_queued_history(self):
        self.plan_state_and_icons()

        async def scenario():
            history = await self.hold_history()
            results = {}
            for name, call, _ in STATE_CALLS:
                results[name] = await self.within(call(), f"{name} while history is held")
            for name, call, _, _ in ICON_CALLS:
                results[name] = await self.within(call(), f"{name} while history is held")
            waiting = sum(not t.done() for t in history)
            seen = list(self.history_seen())
            self.fake.gate.set()
            games = await asyncio.gather(*history)
            return results, waiting, seen, games

        (results, waiting, seen, games), exc = self.run_started(scenario, separate=True)

        self.assertIsNone(exc)
        self.assertEqual(self.errors, [])
        # every call finished while all 40 history requests were still waiting, one of them
        # at the client
        self.assertEqual(waiting, HISTORY_REQUESTS)
        self.assertEqual(seen, [gamePath(1)])
        self.assertEqual(results["selectChampion"], b'{"mapSide": "blue"}')
        self.assertEqual(results["getMapSide"], "blue")
        for name, _, path, local in ICON_CALLS:
            with self.subTest(icon=name):
                self.assertEqual(results[name], local)
                with open(local, "rb") as f:
                    self.assertEqual(f.read(), PNG)
                self.assertFalse(os.path.exists(local + ".part"))
        self.assertEqual(games, [GAME] * HISTORY_REQUESTS)
        self.assertEqual(self.fake.max_in_flight, 1)

    def test_close_clears_the_three_slots_and_calls_then_fail_quietly(self):
        async def scenario():
            await connector.close()
            slots = (connector.semaphore, connector.stateSemaphore, connector.iconSemaphore)
            outcomes = []
            for call in (lambda: connector.getGameDetailByGameId(1),
                         lambda: connector.selectChampion(3, 10),
                         lambda: connector.getChampionIcon(103)):
                try:
                    await call()
                    outcomes.append(None)
                except BaseException as e:
                    outcomes.append(e)
            return slots, outcomes

        (slots, outcomes), exc = self.run_started(scenario, separate=True)

        self.assertIsNone(exc)
        self.assertEqual(slots, (None, None, None))
        for e in outcomes:
            self.assertIsInstance(e, ReferenceError)
            self.assertTrue(isReported(e))
        self.assertEqual(self.errors, [])
        self.assertEqual(self.fake.seen, [])
        self.assertEqual(self.delays, [])  # not retried

    def test_close_during_a_state_request_ends_it_quietly_without_retry(self):
        self.fake.plan[SELECT_PATH] = [("hold", 200, {})]

        async def scenario():
            task = asyncio.ensure_future(connector.selectChampion(3, 10))
            await self.until(lambda: self.fake.in_flight == 1, "the pick held by the client")
            await connector.close()
            try:
                return await task
            finally:
                self.fake.gate.set()

        _, exc = self.run_started(scenario, separate=True)

        self.assertIsInstance(exc, ReferenceError)
        self.assertEqual(self.errors, [])
        self.assertEqual(self.fake.paths(), [SELECT_PATH])


class SeparateSlotsOffTest(_SlotsCase):

    def test_the_three_slots_are_one_semaphore(self):
        async def scenario():
            return connector.semaphore, connector.stateSemaphore, connector.iconSemaphore

        (history, state, icon), exc = self.run_started(scenario, separate=False)

        self.assertIsNone(exc)
        self.assertIsNotNone(history)
        self.assertIs(state, history)
        self.assertIs(icon, history)
        self.assertEqual(self.made, [(1, history)])

    def test_select_champion_waits_behind_the_queued_history(self):
        self.fake.plan[SELECT_PATH] = [ok({})]

        async def scenario():
            history = await self.hold_history()
            pick = asyncio.ensure_future(connector.selectChampion(3, 10))
            await self.settle()
            waited = not pick.done() and SELECT_PATH not in self.fake.paths()
            self.fake.gate.set()
            await asyncio.gather(*history)
            return waited, await self.within(pick, "the pick after the history")

        (waited, picked), exc = self.run_started(scenario, separate=False)

        self.assertIsNone(exc)
        self.assertTrue(waited)
        self.assertEqual(picked, b"{}")
        # in arrival order: the pick reached the client after every history request
        self.assertEqual(self.fake.paths().index(SELECT_PATH), HISTORY_REQUESTS)


class IconDownloadTest(_SlotsCase):
    """__downloadIcon, through getChampionIcon (each getter's write is checked above), and its
    error answers through connector.start()'s rune icons and parseSummonerData's profile icon"""

    def setUp(self):
        super().setUp()
        _, self.call, self.path, self.local = CHAMPION_ICON

    def assertNothingWritten(self):
        self.assertFalse(os.path.exists(self.local))
        self.assertFalse(os.path.exists(self.local + ".part"))

    def test_a_body_cut_short_leaves_no_file_and_the_next_call_downloads_again(self):
        self.fake.plan[self.path] = [("raw", 200, PNG[:100], CUT)] * 5 + [
            ("raw", 200, PNG, "image/png")]

        async def scenario():
            try:
                await self.call()
            except aiohttp.ClientPayloadError:
                pass
            else:
                self.fail("a body cut short was taken as the icon")
            self.assertNothingWritten()
            return await self.call()

        res, exc = self.run_started(scenario, separate=True)

        self.assertIsNone(exc)
        self.assertEqual(res, self.local)
        with open(self.local, "rb") as f:
            self.assertEqual(f.read(), PNG)
        self.assertFalse(os.path.exists(self.local + ".part"))
        # five failed attempts, one popup, then the download of the next call
        self.assertEqual(self.fake.paths(), [self.path] * 6)
        self.assertEqual([n for n, _ in self.errors], ["getChampionIcon"])

    def iconWarnings(self):
        """The app log's icon download lines; the log level is lowered to WARNING for the
        test (the default, ERROR, drops them)"""
        return [r for r in LOG_RECORDS if "icon download" in r]

    def logWarnings(self):
        seraphine = logging.getLogger("Seraphine")
        self.addCleanup(seraphine.setLevel, seraphine.level)
        seraphine.setLevel(logging.WARNING)

    def assertQuietWarning(self, *texts):
        """One warning line per answer, holding `texts` and neither path nor token"""
        lines = self.iconWarnings()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("WARNING", lines[0])
        basic = base64.b64encode(f"riot:{LCU_TOKEN}".encode()).decode()
        for text in texts:
            self.assertIn(text, lines[0])
        for secret in (self.path, os.path.basename(self.local), LCU_TOKEN, basic):
            self.assertNotIn(secret, lines[0])

    def test_an_error_answer_or_empty_body_writes_nothing_and_the_next_call_downloads_again(self):
        # both switches off: one request, no retry, no popup, the path returned as for a
        # downloaded icon (the widget shows a blank icon)
        for answer, texts in (
                (("json", 404, {"errorCode": "RPC_ERROR", "httpStatus": 404}), ("404",)),
                (("raw", 200, b"", "image/png"), ("200", "empty body"))):
            with self.subTest(status=answer[1]):
                self.logWarnings()
                for done in (LOG_RECORDS, self.errors, self.delays, self.fake.seen):
                    del done[:]
                self.fake.plan[self.path] = [answer, ("raw", 200, PNG, "image/png")]

                async def scenario():
                    first = await self.call()
                    self.assertNothingWritten()
                    self.assertQuietWarning(*texts)
                    return first, await self.call()

                (first, second), exc = self.run_started(scenario, separate=False)

                self.assertIsNone(exc)
                self.assertEqual((first, second), (self.local, self.local))
                with open(self.local, "rb") as f:
                    self.assertEqual(f.read(), PNG)
                os.remove(self.local)
                self.assertEqual(self.fake.paths(), [self.path] * 2)
                self.assertEqual(self.errors, [])
                self.assertEqual(self.delays, [])  # not retried
                self.assertEqual(len(self.iconWarnings()), 1)

    def test_start_completes_with_a_rune_icon_answering_404(self):
        perks = {"styles": [{"id": 8000, "name": "Precision", "slots": [{"perks": [8005, 8008]}]}]}
        for runeId in (8000, 8005):
            self.fake.plan[f"/lol-game-data/assets/v1/perk-images/{runeId}.png"] = [
                ("raw", 200, PNG, "image/png")]
        missing = "/lol-game-data/assets/v1/perk-images/8008.png"
        self.fake.plan[missing] = [("json", 404, {"errorCode": "RPC_ERROR", "httpStatus": 404})]

        async def scenario():
            return connector.manager.perkStyles

        styles, exc = self.run_started(scenario, separate=False, perks=perks)

        self.assertIsNone(exc)
        local = "app/resource/game/rune icons/8008.png"
        self.assertEqual([(p["runeId"], p["icon"]) for p in styles[8000]["slots"][0]],
                         [(8005, "app/resource/game/rune icons/8005.png"), (8008, local)])
        self.assertFalse(os.path.exists(local))
        self.assertFalse(os.path.exists(local + ".part"))
        self.assertEqual(self.fake.paths().count(missing), 1)
        self.assertEqual(self.errors, [])

    def test_a_career_page_loads_with_a_profile_icon_answering_404(self):
        _, _, path, local = ICON_CALLS[1]
        self.fake.plan[path] = [("json", 404, {"errorCode": "RPC_ERROR", "httpStatus": 404})]
        summoner = {"profileIconId": 29, "summonerLevel": 30, "xpSinceLastLevel": 0,
                    "xpUntilNextLevel": 1, "gameName": "n", "puuid": "p",
                    "privacy": "PUBLIC", "tagLine": "t"}

        async def rank():
            return {}

        async def games():
            return {"gameCount": 0, "games": []}

        async def scenario():
            return await tools.parseSummonerData(
                summoner, asyncio.ensure_future(rank()), asyncio.ensure_future(games()))

        data, exc = self.run_started(scenario, separate=False)

        self.assertIsNone(exc)
        self.assertEqual(data["icon"], local)
        self.assertFalse(os.path.exists(local))
        self.assertEqual(self.fake.paths(), [path])
        self.assertEqual(self.errors, [])

    def test_a_failed_write_removes_the_part_file(self):
        self.fake.plan[self.path] = [("raw", 200, PNG, "image/png")]
        renames = []

        def failing_replace(src, dst):
            renames.append((src, dst))
            self.assertTrue(os.path.exists(src))  # the whole body was written first
            raise OSError("disk full")

        with mock.patch.object(connector_module.os, "replace", failing_replace):
            _, exc = self.run_started(self.call, separate=True)

        self.assertIsInstance(exc, OSError)
        self.assertEqual(renames, [(self.local + ".part", self.local)] * 5)
        self.assertNothingWritten()

    def test_a_cached_icon_is_not_downloaded_again(self):
        self.fake.plan[self.path] = [("raw", 200, PNG, "image/png")]

        async def scenario():
            return await self.call(), await self.call()

        (first, second), exc = self.run_started(scenario, separate=True)

        self.assertIsNone(exc)
        self.assertEqual((first, second), (self.local, self.local))
        self.assertEqual(self.fake.paths(), [self.path])


if __name__ == "__main__":
    unittest.main()
