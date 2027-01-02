"""parseAllyGameInfo with a per-draft cache (hidden teammates join the champ-select
chat room one by one; MainWindow re-parses as the participant list grows).

Only the network-facing dependencies are replaced: the Riot Client participant
list, the summoner lookups and the per-summoner history fetch. The reveal merge,
summonerId fill and cache reuse run for real.
"""
import asyncio
import unittest
from unittest import mock
from uuid import UUID, uuid5

from app.lol import tools
from app.lol.chat_reveal import SEEN_KEY
from app.lol.connector import connector

ME = "me-puuid"


def slot(cellId, puuid="", summonerId=0, hidden=True):
    return {"cellId": cellId, "puuid": puuid, "summonerId": summonerId,
            "assignedPosition": "top", "championId": 0, "selectedPosition": "top",
            "nameVisibilityType": "HIDDEN" if hidden else "VISIBLE",
            "playerType": "PLAYER"}


def participant(puuid):
    return {"puuid": puuid, "game_name": f"n-{puuid}", "game_tag": "NA1",
            "cid": "room@lol-champ-select.na1.pvp.net"}


class AllyRevealRefreshTest(unittest.TestCase):

    def setUp(self):
        self._orig = (connector.getChampSelectChatParticipants,
                      connector.getSummonerByPuuid, connector.isInTencent,
                      connector.getChampionIcon, tools.parseSummonerGameInfo)
        self.fetched = []
        self.participants = []

        async def participants():
            return list(self.participants)

        async def byPuuid(puuid):
            return {"summonerId": abs(hash(puuid)) % 10**6 + 1}

        async def icon(championId):
            return f"icon-{championId}"

        async def fetch(item, queueId, currentSummonerId):
            if item.get("nameVisibilityType") == "HIDDEN" or not item.get("summonerId"):
                return None
            self.fetched.append(item["puuid"])
            return {"puuid": item["puuid"], "summonerId": item["summonerId"],
                    "championId": item.get("championId") or 0, "icon": "x",
                    "cellId": item["cellId"], "selectedPosition": None}

        connector.getChampSelectChatParticipants = participants
        connector.getSummonerByPuuid = byPuuid
        connector.isInTencent = lambda: False
        connector.getChampionIcon = icon
        tools.parseSummonerGameInfo = fetch

    def tearDown(self):
        (connector.getChampSelectChatParticipants, connector.getSummonerByPuuid,
         connector.isInTencent, connector.getChampionIcon,
         tools.parseSummonerGameInfo) = self._orig

    def parse(self, session, cache):
        return asyncio.run(tools.parseAllyGameInfo(
            session, 1, useSGP=False, currentPuuid=ME, cache=cache))

    def test_late_joiners_are_added_and_only_they_are_fetched(self):
        session = {"myTeam": [slot(5), slot(6), slot(7), slot(8),
                              slot(9, ME, 1, hidden=False)]}
        cache = {}

        self.participants = [participant(p) for p in (ME, "h1", "h2")]
        first = self.parse(session, cache)
        self.assertEqual(len(first["summoners"]), 3)
        self.assertEqual(sorted(self.fetched), sorted([ME, "h1", "h2"]))

        self.fetched.clear()
        self.participants = [participant(p) for p in (ME, "h1", "h2", "h3", "h4")]
        second = self.parse(session, cache)
        self.assertEqual(len(second["summoners"]), 5)
        self.assertEqual(sorted(self.fetched), ["h3", "h4"])
        self.assertEqual({s["puuid"] for s in second["summoners"]},
                         {ME, "h1", "h2", "h3", "h4"})

    def encodedTeam(self):
        """four hidden slots with their players' encoded ids; the second one jungles on champion 64"""
        players = [str(uuid5(UUID(int=0), name)) for name in "abcd"]
        team = [slot(i) | {"obfuscatedPuuid": str(UUID(int=UUID(puuid).int ^ SEEN_KEY)),
                           "assignedPosition": position, "selectedPosition": None, "championId": championId}
                for i, (puuid, position, championId) in enumerate(
                    zip(players, ("top", "jungle", "middle", "bottom"), (1, 64, 3, 4), strict=True))]
        return players, {"myTeam": [*team, slot(4, ME, 1, hidden=False)]}

    def test_each_teammate_gets_the_champion_and_role_of_the_own_slot(self):
        players, session = self.encodedTeam()
        # the order of the room says nothing about the slots
        self.participants = [participant(p) for p in (players[3], ME, players[1], players[0], players[2])]
        pairs = {}
        team = asyncio.run(tools.parseAllyGameInfo(session, 1, currentPuuid=ME, pairs=pairs))["summoners"]
        self.assertEqual([(s["puuid"], s["championId"], s["cellId"]) for s in team],
                         [(players[0], 1, 0), (players[1], 64, 1), (players[2], 3, 2), (players[3], 4, 3), (ME, 0, 4)])
        self.assertEqual(list(pairs.values()), players)
        # the routes wait for the jungler, so that player goes before the other three
        self.assertEqual([puuid for puuid in self.fetched if puuid != ME][0], players[1])
        self.assertEqual(session["myTeam"][0]["puuid"], "")

    def test_the_chat_room_is_read_again_until_it_names_somebody(self):
        players, session = self.encodedTeam()
        waited = []

        async def sleep(seconds):
            waited.append(seconds)
            self.participants = [participant(p) for p in (ME, players[2])[:len(waited)]]

        # one teammate in the room is enough to name all four, also those who are not there yet
        with mock.patch.object(connector, "rcSess", object()), mock.patch.object(tools.asyncio, "sleep", sleep):
            team = self.parse(session, {})["summoners"]
        self.assertEqual(waited, list(tools.CHAT_ROOM_WAITS[:2]))
        self.assertEqual(sorted(s["puuid"] for s in team), sorted([*players, ME]))

    def test_hidden_slots_that_carry_their_puuid_wait_for_nothing(self):
        players, session = self.encodedTeam()
        for item, puuid in zip(session["myTeam"], players, strict=False):
            item |= {"puuid": puuid, "obfuscatedPuuid": ""}
        self.participants = [participant(p) for p in (*players, ME)]
        sleep = mock.AsyncMock()
        with mock.patch.object(connector, "rcSess", object()), mock.patch.object(tools.asyncio, "sleep", sleep):
            team = self.parse(session, {})["summoners"]
        sleep.assert_not_awaited()
        self.assertEqual([s["puuid"] for s in team], [*players, ME])

    def test_an_empty_chat_room_ends_the_wait(self):
        sleep = mock.AsyncMock()
        with mock.patch.object(connector, "rcSess", object()), mock.patch.object(tools.asyncio, "sleep", sleep):
            team = self.parse(self.encodedTeam()[1], {})["summoners"]
        self.assertEqual(sleep.await_count, len(tools.CHAT_ROOM_WAITS))
        self.assertEqual([s["puuid"] for s in team], [ME])

    def test_cached_summoner_picks_up_new_champion(self):
        session = {"myTeam": [slot(9, ME, 1, hidden=False)]}
        cache = {}
        self.parse(session, cache)

        session["myTeam"][0]["championId"] = 17
        again = self.parse(session, cache)
        self.assertEqual(again["summoners"][0]["championId"], 17)
        self.assertEqual(again["summoners"][0]["icon"], "icon-17")
        self.assertEqual(cache[ME]["championId"], 0)


if __name__ == "__main__":
    unittest.main()
