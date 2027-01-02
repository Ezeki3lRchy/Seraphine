import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from app.lol import tools
from app.lol.opgg import OpggDataParser


def match():
    identities, players = [], []
    for i, puuid in enumerate(['a', 'b', '00000000-0000-0000-0000-000000000000'], 1):
        identities.append(dict(participantId=i, player=dict(puuid=puuid, gameName=puuid)))
        stats = dict(kills=1, deaths=0, assists=0, goldEarned=100, totalMinionsKilled=5,
                     neutralMinionsKilled=0, champLevel=1, totalDamageDealtToChampions=100,
                     gameEndedInEarlySurrender=False, win=True, perk0=10, perkSubStyle=20)
        stats.update({f'item{n}': key for n, key in enumerate([3, 2, 3, 0, 0, 0, 1])})
        players.append(dict(participantId=i, teamId=100, championId=i, spell1Id=4, spell2Id=7, stats=stats))
    team = dict(teamId=100, win=True, bans=[dict(championId=5)], baronKills=0, dragonKills=0,
                riftHeraldKills=0, hordeKills=0, towerKills=0, inhibitorKills=0)
    return dict(gameId=1, gameCreation=1000000000000, gameDuration=600, queueId=420, mapId=11,
                teams=[team], participantIdentities=identities, participants=players[::-1])


class DetailLoading(unittest.IsolatedAsyncioTestCase):
    async def test_overview_does_not_wait_for_profiles_or_ranks(self):
        async def icon(key):
            return key

        async def rank(key):
            return {"queueMap": {"RANKED_SOLO_5x5": {"tier": "GOLD", "division": "I"}}}

        with patch.object(tools, "connector") as api, patch.object(tools, "lcuDetailPlayers", return_value=[]):
            api.getItemIcon = api.getChampionIcon = api.getRuneIcon = api.getSummonerSpellIcon = icon
            detail = await tools.parseGameDetailData("a", match(), overview=True)
            api.getSummonerByPuuid.assert_not_called()
            api.getRankedStatsByPuuidQuietly.assert_not_called()
            rows = detail["teams"][100]["summoners"]
            self.assertFalse(any(s["rankInfo"] for s in rows))
            self.assertEqual([s["kills"] for s in rows], [1, 1, 1])
            api.getRankedStatsByPuuidQuietly = rank
            refreshes = []
            await tools.fillDetailRanks(detail, lambda: refreshes.append(True))
            self.assertEqual(refreshes, [True])
            self.assertEqual([s["tierKey"] for s in rows], ["GOLD", "GOLD", ""])

    async def test_history_and_rank_can_finish_in_either_order(self):
        async def profile(key):
            return dict(puuid="p", id=1, gameName="Player", level=1, expPoints=0, expToNextLevel=1,
                        summonerLevel=1, xpSinceLastLevel=0, xpUntilNextLevel=1, privacy="PUBLIC")

        async def empty(key):
            return {}

        async def rank(key):
            await historyStarted.wait()
            raise tools.SummonerRankInfoNotFound()

        async def history(key, start, end):
            historyStarted.set()
            return {"games": []}

        for fetch in (tools.parseSummonerGameInfo, tools.getSummonerGamesInfoViaSGP):
            historyStarted = asyncio.Event()
            with self.subTest(fetch=fetch.__name__), patch.object(tools, "connector") as api:
                api.getSummonerById = api.getSummonerByPuuidViaSGP = profile
                api.getChampionIcon = api.getChampionMasteryQuietly = empty
                api.getRankedStatsByPuuid = api.getRankedStatsByPuuidViaSGP = rank
                api.getSummonerGamesByPuuid = api.getSummonerGamesByPuuidViaSGP = history
                api.probeReady = AsyncMock(return_value=False)
                result = await asyncio.wait_for(fetch(dict(puuid="p", summonerId=1), None, 1), timeout=20)
                self.assertEqual(result["gamesInfo"], [])
                self.assertEqual(result["name"], "Player")

    async def test_tier_icons_shared_across_champions_and_counters(self):
        data = [dict(id=i, positions=[dict(name="TOP", stats=dict(tier_data=dict(rank=3-i)),
                     counters=[dict(champion_id=1), dict(champion_id=3)])]) for i in (1, 2)]
        calls = []

        async def icon(key):
            calls.append(key)
            return f"{key}.png"

        with patch("app.lol.opgg.connector") as api:
            api.getChampionIcon = icon
            rows = (await OpggDataParser.parseRankedTierList({"data": data}))["TOP"]
        self.assertCountEqual(calls, [1, 2, 3])
        self.assertEqual([row['icon'] for row in rows], ["2.png", "1.png"])
        self.assertEqual([c['icon'] for c in rows[0]['counters']], ["1.png", "3.png"])

    async def test_parallel_requests_preserve_rows_slots_and_privacy(self):
        active = peak = 0
        profiles, items = [], []

        async def fetch(key):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            active -= 1
            if key == 20:
                raise ValueError
            return key

        async def profile(key):
            profiles.append(key)
            return {'privacy': 'PUBLIC' if await fetch(key) == 'a' else 'PRIVATE'}

        async def rank(key):
            self.assertIn(key, ['a', 'b'])
            await fetch(key)

        async def item(key):
            items.append(key)
            return await fetch(key)

        with patch.object(tools, 'connector') as api, patch.object(tools, 'lcuDetailPlayers', return_value=[]):
            api.getSummonerByPuuid = profile
            api.getRankedStatsByPuuidQuietly = rank
            api.getItemIcon = item
            api.getChampionIcon = api.getRuneIcon = api.getSummonerSpellIcon = fetch
            detail = await tools.parseGameDetailData('a', match())
        rows = detail['teams'][100]['summoners']
        self.assertGreater(peak, 1)
        self.assertLessEqual(peak, 8)
        self.assertCountEqual(profiles, ['a', 'b'])
        self.assertCountEqual(items, [0, 1, 2, 3])
        self.assertEqual([r['championIcon'] for r in rows], [1, 2, 3])
        self.assertEqual([r['isPublic'] for r in rows], [True, False, True])
        self.assertEqual(rows[0]['itemIcons'], [3, 2, 3, 0, 0, 0, 1])
        self.assertIsNone(rows[0]['subStyleIcon'])

    async def test_failure_stops_remaining_requests(self):
        pending = set()

        async def fetch(key):
            if key == 'a':
                raise RuntimeError
            pending.add(key)
            try:
                await asyncio.Event().wait()
            finally:
                pending.discard(key)

        with patch.object(tools, 'connector') as api:
            api.getSummonerByPuuid = api.getRankedStatsByPuuidQuietly = fetch
            api.getChampionIcon = api.getRuneIcon = api.getSummonerSpellIcon = api.getItemIcon = fetch
            with self.assertRaises(RuntimeError):
                await tools._detailResources(match())
        self.assertFalse(pending)
