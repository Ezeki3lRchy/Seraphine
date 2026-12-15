"""Team rosters from existing game-info requests, without live client access."""
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.lol import tools
from tests.test_career_details import NetworkTestCase, PUUID, fullGame, listGame


class PremadeDataTest(NetworkTestCase):
    def test_arena_opponents_with_same_team_id_are_excluded_from_both_sources(self):
        for queue in (1700, 1710, 1750):
            lcu = fullGame(1, queue)
            sgp = {'queueId': queue, 'gameMode': 'CHERRY', 'participants': []}
            for i, subteam in ((3, 8), (9, 5)):
                lcu['participants'][i-1]['teamId'] = 200
                lcu['participants'][i-1]['stats']['playerSubteamId'] = subteam
                sgp['participants'].append({'puuid': f'p{i}', 'participantId': i,
                                            'teamId': 200, 'playerSubteamId': subteam})
            for source, game in [('lcu', lcu), ('sgp', sgp)]:
                with self.subTest(queue=queue, source=source):
                    self.assertEqual(tools._premadeTeams(game), {})

    def test_current_player_identified_with_either_history_source(self):
        item = {'puuid': PUUID, 'summonerId': 123}
        lcu = dict(item, summonerLevel=30, xpSinceLastLevel=0, xpUntilNextLevel=1, privacy='PUBLIC')
        sgp = dict(id=123, level=30, expPoints=0, expToNextLevel=1, privacy='PUBLIC')
        with patch.multiple(tools.connector,
                            getChampionMasteryQuietly=AsyncMock(return_value={}),
                            getSummonerById=AsyncMock(return_value=lcu),
                            getRankedStatsByPuuid=AsyncMock(return_value={}),
                            getSummonerGamesByPuuid=AsyncMock(return_value={'games': []}),
                            getSummonerByPuuidViaSGP=AsyncMock(return_value=sgp),
                            getRankedStatsByPuuidViaSGP=AsyncMock(return_value={}),
                            getSummonerGamesByPuuidViaSGP=AsyncMock(return_value={'games': []})):
            for fetch in (tools.parseSummonerGameInfo, tools.getSummonerGamesInfoViaSGP):
                with self.subTest(fetch=fetch.__name__):
                    self.assertTrue(asyncio.run(fetch(item, None, 123))['isSelf'])
                    self.assertFalse(asyncio.run(fetch(item, None, 456))['isSelf'])

    def test_lcu_single_player_list_reuses_score_details_once(self):
        games = self.parsed(2)
        self.assertEqual(self.net.started, [])
        self.assertEqual(games[0]['premadeTeams'], {})
        self.net.failing.add(games[1]['gameId'])
        players = [{'puuid': PUUID, 'gamesInfo': games}]
        asyncio.run(tools.attachSummonerScores(players))
        asyncio.run(tools.attachSummonerScores(players))
        self.assertCountEqual(self.net.started, [g['gameId'] for g in games])
        self.assertEqual(games[0]['premadeTeams'], {
            100: [PUUID, 'p2', 'p3', 'p4', 'p5'], 200: ['p6', 'p7', 'p8', 'p9', 'p10']})
        self.assertEqual(games[1]['premadeTeams'], {})

    def test_lcu_joins_by_participant_id_and_ignores_unknown_players(self):
        raw = listGame(0)
        detail = fullGame(raw['gameId'])
        raw['participants'].extend(detail['participants'][1:])
        raw['participantIdentities'] = detail['participantIdentities'][::-1]
        del raw['participantIdentities'][0]['player']['puuid']
        del raw['participants'][1]['teamId']
        raw['participantIdentities'].pop(1)
        game = asyncio.run(tools.parseGameData(raw))
        self.assertEqual(game['premadeTeams'], {
            100: [PUUID, 'p3', 'p4', 'p5'], 200: ['p6', 'p7', 'p8']})
        self.assertEqual(self.net.started, [])

    def test_sgp_uses_summary_players_without_detail_requests(self):
        fixture = Path(__file__).parent / 'fixtures' / 'sgp_match_history.json'
        raw = json.loads(fixture.read_text(encoding='utf-8'))['games'][0]
        # The compact fixture leaves out icons and items required by the row parser.
        for p in raw['json']['participants']:
            p.update(spell1Id=4, spell2Id=14, perks={'styles': [{'selections': [{'perk': 0}]}]},
                     **{f'item{i}': 0 for i in range(7)})
        game = asyncio.run(tools.parseGamesDataFromSGP(raw, PUUID))
        self.assertEqual(game['premadeTeams'], {
            100: ['puuid-0', 'puuid-1', 'puuid-2', PUUID, 'puuid-4'],
            200: ['puuid-5', 'puuid-6', 'puuid-7', 'puuid-8', 'puuid-9']})
        self.assertFalse(tools.needsScores({'gamesInfo': [game]}))
        self.assertEqual(self.net.started, [])
