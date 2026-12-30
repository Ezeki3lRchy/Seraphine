"""connector.getPlatformIdQuietly: the platform id a client reports for its own server,
read for a client that was found without a server name (macOS lockfile).

Driven against the fake game client of tests/test_connector_requests.py (a local
http.server); no real client is asked and no request leaves the machine."""
import asyncio
import logging
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import aiohttp

from app.common.logger import logger
from app.common.signals import signalBus
from app.lol.connector import connector
from tests import LOG_RECORDS
from tests.test_connector_requests import NOT_FOUND, _ConnectorCase, ok

ME = "/lol-chat/v1/me"


class PlatformIdTest(_ConnectorCase):

    def setUp(self):
        super().setUp()
        # warning lines are written, so that a test for "nothing logged" can fail
        level = logger.logger.level
        logger.logger.setLevel(logging.WARNING)
        self.addCleanup(logger.logger.setLevel, level)
        connector.server = None
        connector.clientPlatformId = None

    def asked(self):
        """how often the client was asked for its chat identity"""
        return self.fake.paths().count(ME)

    def test_the_first_answer_is_kept_and_the_client_is_asked_once(self):
        self.fake.plan[ME] = [ok({"platformId": "EUW1", "gameName": "Player One"})]
        announced = []

        def ready():
            announced.append(connector.clientPlatformId)

        signalBus.clientPlatformReady.connect(ready)
        self.addCleanup(signalBus.clientPlatformReady.disconnect, ready)

        async def twice():
            return await connector.getPlatformIdQuietly(), await connector.getPlatformIdQuietly()

        res, exc = self.run_async(twice)
        self.assertIsNone(exc)
        self.assertEqual(res, ("EUW1", "EUW1"))
        self.assertEqual(connector.clientPlatformId, "EUW1")
        self.assertEqual(announced, ["EUW1"])
        self.assertEqual(self.asked(), 1)
        # quiet: no retry, no error popup, no entry in the request log, no log line
        self.assertEqual((self.delays, self.errors, self.entries(), LOG_RECORDS), ([], [], [], []))
        # the match server lookup keeps its own fields
        self.assertEqual((connector.platformId, connector.matchSgpHost, connector.server),
                         (None, None, None))

    def test_a_client_that_has_no_platform_id_yet_gives_none_and_logs_nothing(self):
        # the first seconds after a client start: an empty id, no id, the chat not there
        # yet, an empty answer; then the id
        self.fake.plan[ME] = [ok({"platformId": ""}), ok({"gameName": "Player One"}), NOT_FOUND,
                              ok(None), ok({"platformId": 7}), ok({"platformId": "NA1"})]

        async def often():
            return [await connector.getPlatformIdQuietly() for _ in range(7)]

        res, exc = self.run_async(often)
        self.assertIsNone(exc)
        self.assertEqual(res, [None, None, None, None, None, "NA1", "NA1"])
        self.assertEqual(self.asked(), 6)
        self.assertEqual((self.delays, self.errors, self.entries(), LOG_RECORDS), ([], [], [], []))

    def test_a_failed_request_gives_none_and_one_warning_with_the_error_type(self):
        self.fake.plan[ME] = ["drop"]
        res, exc = self.run_async(connector.getPlatformIdQuietly)
        self.assertEqual((res, exc), (None, None))
        self.assertIsNone(connector.clientPlatformId)
        self.assertEqual(LOG_RECORDS, [
            "WARNING - [Connector] platform id lookup failed: ServerDisconnectedError"])
        self.assertEqual((self.delays, self.errors, self.entries()), ([], [], []))

    def test_without_a_client_nothing_is_asked(self):
        res, exc = self.run_async(connector.getPlatformIdQuietly, session=False)
        self.assertEqual((res, exc), (None, None))
        self.assertEqual((self.asked(), LOG_RECORDS), (0, []))

    def test_an_answer_that_arrives_after_the_client_session_ended_is_not_kept(self):
        self.fake.plan[ME] = [("hold", 200, {"platformId": "EUW1"})]

        async def go():
            first = connector.lcuSess
            lookup = asyncio.ensure_future(connector.getPlatformIdQuietly())
            await self.until(lambda: self.fake.in_flight == 1, "the request reaches the client")
            # the session ends and the next client's session takes its place
            connector.lcuSess = aiohttp.ClientSession(base_url=self.fake.url)
            self.fake.gate.set()
            try:
                return await lookup
            finally:
                await first.close()

        res, exc = self.run_async(go)
        self.assertEqual((res, exc), (None, None))
        self.assertIsNone(connector.clientPlatformId)
        self.assertEqual(LOG_RECORDS, [])

    def test_the_end_of_the_client_session_forgets_the_platform_id(self):
        self.fake.plan[ME] = [ok({"platformId": "EUW1"})]

        async def go():
            kept = await connector.getPlatformIdQuietly()
            await connector.close()
            return kept, connector.clientPlatformId, await connector.getPlatformIdQuietly()

        res, exc = self.run_async(go)
        self.assertIsNone(exc)
        self.assertEqual(res, ("EUW1", None, None))
        self.assertEqual(self.asked(), 1)


if __name__ == "__main__":
    unittest.main()
