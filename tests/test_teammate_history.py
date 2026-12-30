import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from app.lol import teammate_history as history
from app.lol.teammate_graph import Roster


OWNER = "puuid-me"
BOT = "00000000-0000-0000-0000-000000000000"
NOW = 1_780_000_000_000


def listed(gameId, *, queue=430):
    return {
        "gameId": gameId, "gameCreation": NOW - gameId * 1000,
        "queueId": queue, "gameMode": "CLASSIC", "gameType": "MATCHED_GAME",
        "participants": [{"participantId": 1, "teamId": 100, "stats": {}}],
    }


def detail(gameId, owner=OWNER):
    names = [owner, "ally", "ally-2", "ally-3", "ally-4",
             "opponent", "opponent-2", "opponent-3", "opponent-4", "opponent-5"]
    participants = [
        {"participantId": pid, "teamId": 100 if pid <= 5 else 200, "stats": {}}
        for pid in range(1, 11)
    ]
    identities = [
        {"participantId": pid, "player": {"puuid": name, "gameName": name, "tagLine": "TAG"}}
        for pid, name in enumerate(names, 1)
    ]
    return {"gameId": gameId, "participants": participants, "participantIdentities": identities}


class TeammateHistoryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        matches = patch.object(history.connector, "getSummonerGamesByPuuidQuietly", new_callable=AsyncMock)
        details = patch.object(history.connector, "getGameDetailByGameIdQuietly", new_callable=AsyncMock)
        self.matches = self.enterContext(matches)
        self.details = self.enterContext(details)

    async def testUnreachableAndEmptyHistoryAreDistinct(self):
        self.matches.side_effect = [None, []]
        self.assertIsNone(await history.fetchRosters(OWNER, {}))
        self.assertEqual(await history.fetchRosters(OWNER, {}), ([], False))
        self.details.assert_not_called()

    async def testUsesFullRowsAndRetainsValidKnownRowsWhenDetailFails(self):
        cached = Roster("3", NOW - 3000, {OWNER: OWNER, "ally": "ally"})
        outside = Roster("9", NOW - 9000, {OWNER: OWNER, "ally": "ally"})
        self.matches.return_value = [listed(3), listed(2), listed(1) | detail(1)]
        self.details.return_value = None
        rosters, partial = await history.fetchRosters(OWNER, {"3": cached, "9": outside}, limit=3)
        self.matches.assert_awaited_once_with(OWNER, 0, 2)
        self.details.assert_awaited_once_with(2)
        self.assertEqual([roster.gameId for roster in rosters], ["1", "3"])
        self.assertIs(rosters[1], cached)
        self.assertNotIn("opponent", rosters[0].players)
        self.assertTrue(partial)

    async def testDetailUsesListMetadataWithoutChangingConnectorCache(self):
        self.matches.return_value = [listed(1)]
        response = detail("1")
        self.details.return_value = response
        rosters, partial = await history.fetchRosters(OWNER, {})
        self.assertEqual([(r.gameId, r.timestamp) for r in rosters], [("1", NOW - 1000)])
        self.assertFalse(partial)
        self.assertNotIn("gameCreation", response)
        self.assertNotIn("queueId", response)

    async def testShortFivePlayerListIsCompletedBeforeCounting(self):
        short = listed(1) | detail(1)
        short["participants"] = short["participants"][:2]
        short["participantIdentities"] = short["participantIdentities"][:2]
        self.matches.return_value = [short]
        self.details.return_value = detail(1)
        rosters, partial = await history.fetchRosters(OWNER, {})
        self.details.assert_awaited_once_with(1)
        self.assertFalse(partial)
        self.assertEqual(len(rosters[0].players), 5)

    async def testIncompleteSideIsFlaggedAndRecheckedOnRefresh(self):
        incomplete = listed(1) | detail(1)
        del incomplete["participantIdentities"][2]["player"]["puuid"]
        self.matches.return_value = [incomplete]
        self.details.return_value = incomplete
        rosters, partial = await history.fetchRosters(OWNER, {})
        self.assertTrue(partial)
        self.assertEqual(len(rosters[0].players), 4)
        self.details.return_value = detail(1)
        completed, partial = await history.fetchRosters(OWNER, {"1": rosters[0]})
        self.assertEqual(self.details.await_count, 2)
        self.assertFalse(partial)
        self.assertEqual(len(completed[0].players), 5)

    async def testUnknownOpponentDoesNotInvalidateACompleteTeam(self):
        full = listed(1) | detail(1)
        del full["participantIdentities"][-1]["player"]["puuid"]
        self.matches.return_value = [full]
        rosters, partial = await history.fetchRosters(OWNER, {})
        self.assertFalse(partial)
        self.assertEqual(len(rosters[0].players), 5)
        self.details.assert_not_awaited()

    async def testExcludesBotsRemakesAndArenaWithoutMarkingPartial(self):
        remake = listed(3)
        remake["participants"][0]["stats"]["gameEndedInEarlySurrender"] = True
        botDetail = detail(5)
        botDetail["participantIdentities"][-1]["player"]["puuid"] = BOT
        self.matches.return_value = [listed(1, queue=1700), listed(2, queue=880), remake,
                                     listed(4) | {"gameMode": "CHERRY"}, listed(5), listed(6, queue=1750),
                                     listed(7) | {"gameType": "CUSTOM_GAME"}]
        self.details.return_value = botDetail
        self.assertEqual(await history.fetchRosters(OWNER, {}), ([], False))
        self.details.assert_awaited_once_with(5)

    async def testRejectsWrongGameWrongOwnerAndStaleAnchor(self):
        self.matches.return_value = [listed(1), listed(2), listed(3)]
        self.details.side_effect = lambda gameId: {
            1: detail(4),
            2: detail(2, owner="somebody-else"),
            3: detail(3) | {"gameCreation": NOW - 9000},
        }[gameId]
        stale = Roster("1", NOW - 4000, {OWNER: OWNER, "ally": "ally"})
        self.assertEqual(await history.fetchRosters(OWNER, {"1": stale}), ([], True))
        self.assertEqual(self.details.await_count, 3)

    async def testMalformedDetailKeepsOtherGames(self):
        self.matches.return_value = [listed(1), listed(2) | detail(2)]
        self.details.return_value = detail(1) | {"participants": [None]}
        rosters, partial = await history.fetchRosters(OWNER, {})
        self.assertEqual([roster.gameId for roster in rosters], ["2"])
        self.assertTrue(partial)

    async def testUnexpectedExceptionCancelsOtherDetailWorker(self):
        self.matches.return_value = [listed(gameId) for gameId in range(1, 6)]
        secondStarted = asyncio.Event()
        secondCancelled = asyncio.Event()

        async def request(gameId):
            if gameId == 1:
                await secondStarted.wait()
                raise RuntimeError("programming error")
            secondStarted.set()
            try:
                await asyncio.Future()
            finally:
                secondCancelled.set()

        self.details.side_effect = request
        with self.assertRaisesRegex(RuntimeError, "programming error"):
            await asyncio.wait_for(history.fetchRosters(OWNER, {}), timeout=1)
        self.assertTrue(secondCancelled.is_set())
        self.assertEqual(self.details.await_count, 2)

    async def testCancellationReleasesAtMostTwoDetails(self):
        self.matches.return_value = [listed(gameId) for gameId in range(1, 6)]
        twoStarted = asyncio.Event()
        active = set()

        async def blocked(gameId):
            active.add(gameId)
            if len(active) == 2:
                twoStarted.set()
            try:
                await asyncio.Future()
            finally:
                active.remove(gameId)

        self.details.side_effect = blocked
        task = asyncio.create_task(history.fetchRosters(OWNER, {}))
        try:
            await asyncio.wait_for(twoStarted.wait(), timeout=1)
            self.assertEqual(self.details.await_count, 2)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(active, set())
        self.assertEqual(self.details.await_count, 2)
