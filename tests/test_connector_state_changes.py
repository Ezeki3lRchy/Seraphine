"""connector: friend request, the retry decorator, and replays of state-changing calls.

Drives the real methods against a real local HTTP server (stdlib http.server)
bound to 127.0.0.1 on an ephemeral port.
"""
import asyncio
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import aiohttp

from app.common.signals import signalBus
from app.lol import connector as connector_module
from app.lol.connector import connector, isReported, retry
from app.lol.exceptions import SummonerGamesNotFound, SummonerNotFound


class _Handler(BaseHTTPRequestHandler):
    # path -> list of planned answers, consumed one per request; "drop" closes the
    # connection after reading the request, without answering; "hold" does so once `gate`
    # is set
    plan = {}
    seen = []
    gate = threading.Event()

    def log_message(self, *args):
        pass

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        body = json.loads(raw) if raw else None
        _Handler.seen.append((self.command, self.path, body))

        answers = _Handler.plan.get(self.path.split("?")[0]) or [(404, {"errorCode": "NOT_FOUND"})]
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if answer == "hold":
            _Handler.gate.wait(10)
        if answer in ("drop", "hold"):
            self.close_connection = True
            return

        status, payload = answer
        data = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(status)
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle


class _LcuTestCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _Handler.plan = {}
        _Handler.seen = []

    def _run(self, make_coro):
        """Runs make_coro() with an LCU session pointed at the fake server; returns
        (result, exception) so the exception never leaves the event loop."""
        async def go():
            connector.semaphore = connector.stateSemaphore = connector.iconSemaphore = asyncio.Semaphore(4)
            connector.lcuSess = aiohttp.ClientSession(base_url=f"http://127.0.0.1:{self.port}")
            try:
                return await make_coro(), None
            except BaseException as e:  # incl. the app's own BaseException subclasses
                return None, e
            finally:
                await connector.lcuSess.close()
                connector.lcuSess = None
                connector.semaphore = connector.stateSemaphore = connector.iconSemaphore = None

        return asyncio.run(go())


class FriendRequestTest(_LcuTestCase):

    def test_known_name_sends_the_request(self):
        _Handler.plan = {
            "/lol-summoner/v1/summoners": [(200, {"summonerId": 42, "puuid": "test-puuid"})],
            "/lol-chat/v1/friend-requests": [(204, None)],
        }
        _, exc = self._run(lambda: connector.sendFriendRequest("Tester#TEST"))

        self.assertIsNone(exc)
        posts = [s for s in _Handler.seen if s[0] == "POST"]
        self.assertEqual(posts, [("POST", "/lol-chat/v1/friend-requests", {"name": "Tester#TEST"})])
        self.assertEqual(_Handler.seen[0][0], "GET")

    def test_unknown_name_raises_summoner_not_found_without_posting(self):
        _Handler.plan = {
            "/lol-summoner/v1/summoners": [(404, {"errorCode": "RPC_ERROR", "httpStatus": 404})],
        }
        _, exc = self._run(lambda: connector.sendFriendRequest("Nobody#NONE"))

        self.assertIsInstance(exc, SummonerNotFound)
        self.assertEqual([s[0] for s in _Handler.seen], ["GET"])  # looked up once, not retried


class RetryDecoratorTest(_LcuTestCase):

    def _raiser(self, exc_type):
        calls = []

        @retry()
        async def failing():
            calls.append(1)
            raise exc_type()

        return failing, calls

    def test_interpreter_exits_propagate_on_first_attempt(self):
        for exc_type in (KeyboardInterrupt, SystemExit, GeneratorExit):
            with self.subTest(exc_type=exc_type.__name__):
                failing, calls = self._raiser(exc_type)
                _, exc = self._run(failing)
                self.assertIsInstance(exc, exc_type)
                self.assertEqual(len(calls), 1)

    def test_cancelled_error_is_re_raised_at_once(self):
        failing, calls = self._raiser(asyncio.CancelledError)
        _, exc = self._run(failing)
        self.assertIsInstance(exc, asyncio.CancelledError)
        self.assertEqual(len(calls), 1)

    def test_app_base_exception_subclass_is_still_retried(self):
        failing, calls = self._raiser(SummonerGamesNotFound)
        _, exc = self._run(failing)
        self.assertIsInstance(exc, SummonerGamesNotFound)
        self.assertEqual(len(calls), 5)


CURRENT = "/lol-perks/v1/currentpage"
PAGES = "/lol-perks/v1/pages"
OLD_PAGE = {"id": 7, "name": "My page", "isDeletable": True, "primaryStyleId": 8200,
            "subStyleId": 8300, "selectedPerkIds": [4, 5, 6], "current": True}
OLD_BODY = {"name": "My page", "primaryStyleId": 8200, "subStyleId": 8300,
            "selectedPerkIds": [4, 5, 6], "current": True}
NEW_BODY = {"name": "Test", "primaryStyleId": 8000, "subStyleId": 8100,
            "selectedPerkIds": [1, 2, 3], "current": True}
MADE = (200, {"id": 8})
FULL = (400, {"errorCode": "RPC_ERROR", "httpStatus": 400, "message": "Max pages reached"})
GET_OLD = ("GET", CURRENT, None)
POST_NEW = ("POST", PAGES, NEW_BODY)
POST_OLD = ("POST", PAGES, OLD_BODY)
DELETE_OLD = ("DELETE", f"{PAGES}/7", None)


class SetRunePageTest(_LcuTestCase):

    def setUp(self):
        super().setUp()
        self.notices = []
        slot = lambda name, exc: self.notices.append((name, exc))  # noqa: E731
        signalBus.lcuApiExceptionRaised.connect(slot)
        self.addCleanup(signalBus.lcuApiExceptionRaised.disconnect, slot)

    def setPage(self, create, delete=((204, None),), current=(200, OLD_PAGE)):
        """setRunePage against the planned answers; returns the exception"""
        _Handler.plan = {CURRENT: [current], PAGES: list(create), f"{PAGES}/7": list(delete)}
        return self._run(lambda: connector.setRunePage("Test", 8000, 8100, [1, 2, 3]))[1]

    def assertRefused(self, exc, step, status):
        self.assertIsInstance(exc, connector_module.RunePageError)
        self.assertEqual(str(exc), f"{step} rune page: HTTP {status}")
        self.assertEqual(exc.status, status)
        self.assertEqual(self.notices, [("setRunePage", exc)])
        self.assertTrue(isReported(exc))

    def test_old_page_is_deleted_after_the_new_one_was_created(self):
        self.assertIsNone(self.setPage([MADE]))
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW, DELETE_OLD])

    def test_no_current_page_only_creates(self):
        self.assertIsNone(self.setPage([MADE], current=(404, {"httpStatus": 404})))
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW])

    def test_page_that_cannot_be_deleted_is_kept(self):
        self.assertIsNone(self.setPage([MADE], current=(200, {**OLD_PAGE, "isDeletable": False})))
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW])

    def test_old_page_makes_room_when_every_slot_is_used(self):
        self.assertIsNone(self.setPage([FULL, MADE]))
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW, DELETE_OLD, POST_NEW])
        self.assertEqual(self.notices, [])

    def test_old_page_is_restored_when_the_new_one_is_refused_twice(self):
        exc = self.setPage([FULL, (500, None), MADE])
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW, DELETE_OLD, POST_NEW, POST_OLD])
        self.assertRefused(exc, "create", 500)

    def test_old_page_is_restored_when_the_second_create_is_dropped(self):
        exc = self.setPage([FULL, "drop", MADE])
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW, DELETE_OLD, POST_NEW, POST_OLD])
        self.assertIsInstance(exc, aiohttp.ServerDisconnectedError)

    def test_old_page_is_restored_when_the_second_create_is_cancelled(self):
        _Handler.plan = {CURRENT: [(200, OLD_PAGE)], PAGES: [FULL, "hold", MADE],
                         f"{PAGES}/7": [(204, None)]}
        self.addCleanup(_Handler.gate.clear)
        self.addCleanup(_Handler.gate.set)

        async def cancelled():
            task = asyncio.ensure_future(connector.setRunePage("Test", 8000, 8100, [1, 2, 3]))
            for _ in range(500):
                if len(_Handler.seen) == 4:
                    break
                await asyncio.sleep(0.01)
            task.cancel()
            await task

        _, exc = self._run(cancelled)

        self.assertIsInstance(exc, asyncio.CancelledError)
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW, DELETE_OLD, POST_NEW, POST_OLD])
        self.assertEqual(self.notices, [])

    def test_failed_restore_still_raises_the_failure_of_the_new_page(self):
        exc = self.setPage([FULL, (500, None), (503, None)])
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW, DELETE_OLD, POST_NEW, POST_OLD])
        self.assertRefused(exc, "create", 500)

    def test_refused_delete_changes_nothing_else(self):
        exc = self.setPage([FULL], delete=[(403, None)])
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW, DELETE_OLD])
        self.assertRefused(exc, "delete", 403)

    def test_old_page_is_restored_when_the_delete_gets_no_answer(self):
        exc = self.setPage([FULL, MADE], delete=["drop"])
        self.assertEqual(_Handler.seen[:3], [GET_OLD, POST_NEW, DELETE_OLD])
        self.assertEqual([s for s in _Handler.seen if s[0] == "POST"], [POST_NEW, POST_OLD])
        self.assertIsInstance(exc, aiohttp.ServerDisconnectedError)

    def test_delete_sent_twice_by_aiohttp_counts_as_deleted(self):
        self.assertIsNone(self.setPage([FULL, MADE], delete=["drop", (404, None)]))
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW, DELETE_OLD, DELETE_OLD, POST_NEW])

    def test_first_create_is_not_replayed_and_deletes_nothing_when_dropped(self):
        # the client got the POST, then the connection drops before an answer
        exc = self.setPage(["drop", MADE])
        self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW])
        self.assertIsInstance(exc, aiohttp.ServerDisconnectedError)
        self.assertEqual(self.notices, [("setRunePage", exc)])

    def test_first_create_answered_with_a_server_error_deletes_nothing(self):
        for status in (500, 503):
            with self.subTest(status=status):
                _Handler.seen = []
                self.notices = []
                exc = self.setPage([(status, None)])
                self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW])
                self.assertRefused(exc, "create", status)

    def test_refusal_without_a_deletable_page_raises(self):
        for current in ((200, {**OLD_PAGE, "isDeletable": False}), (404, None)):
            with self.subTest(current=current):
                _Handler.seen = []
                self.notices = []
                exc = self.setPage([FULL], current=current)
                self.assertEqual(_Handler.seen, [GET_OLD, POST_NEW])
                self.assertRefused(exc, "create", 400)

    def test_failed_delete_after_the_create_is_one_warning(self):
        for delete in ((500, None), "drop"):
            with self.subTest(delete=delete), \
                    mock.patch.object(connector_module.logger, "warning") as warning:
                self.assertIsNone(self.setPage([MADE], delete=[delete]))
                self.assertEqual(warning.call_count, 1)
        self.assertEqual(self.notices, [])


class StateChangeReplayTest(_LcuTestCase):

    def test_reroll_is_not_replayed_after_the_request_was_sent(self):
        path = "/lol-champ-select/v1/session/my-selection/reroll"
        _Handler.plan = {path: ["drop", (200, {})]}
        _, exc = self._run(connector.reroll)

        self.assertIsNotNone(exc)
        self.assertEqual([s[:2] for s in _Handler.seen], [("POST", path)])

    def test_select_champion_is_still_retried(self):
        path = "/lol-champ-select/v1/session/actions/7"
        _Handler.plan = {path: ["drop", (204, None)]}
        _, exc = self._run(lambda: connector.selectChampion(7, 103, completed=True))

        self.assertIsNone(exc)
        self.assertEqual([s[:2] for s in _Handler.seen], [("PATCH", path), ("PATCH", path)])

    def test_accept_ready_check_is_still_retried(self):
        path = "/lol-matchmaking/v1/ready-check/accept"
        _Handler.plan = {path: ["drop", (204, None)]}
        _, exc = self._run(connector.acceptMatchMaking)

        self.assertIsNone(exc)
        self.assertEqual([s[:2] for s in _Handler.seen], [("POST", path), ("POST", path)])


if __name__ == "__main__":
    unittest.main()
