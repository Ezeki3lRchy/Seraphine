"""Outside China a player's recent games come from Riot's match server, the client answers what it cannot."""
import asyncio
import unittest
from unittest import mock

from app.lol import tools

ME = 1


def serverGame(gameId, queueId=420, enemies=(), allies=()):
    def seat(puuid, summonerId, teamId):
        return {'puuid': puuid, 'summonerId': summonerId, 'teamId': teamId, 'win': True, 'profileIcon': 1,
                'teamEarlySurrendered': False, 'championId': 64}
    return {'json': {'gameId': gameId, 'queueId': queueId, 'participants': [
        seat('p', 7, 100), *(seat(f'p{i}', i, 100) for i in allies), *(seat(f'p{i}', i, 200) for i in enemies)]}}


class MatchServerHistoryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.privacy = 'PUBLIC'
        self.queueFilter = None
        self.server = mock.AsyncMock(return_value=[serverGame(2), serverGame(1)])
        self.client = mock.AsyncMock(return_value={'games': [{'gameId': 9, 'queueId': 420}]})
        self.ready = mock.AsyncMock(return_value=True)
        self.byId = mock.AsyncMock(side_effect=self.profile)

        async def row(game, puuid=None):
            return {'gameId': (game.get('json') or game)['gameId'], 'source': 'sgp' if puuid else 'lcu'}

        api = {'getSummonerById': self.byId, 'getChampionIcon': mock.AsyncMock(return_value=''),
               'getChampionMasteryQuietly': mock.AsyncMock(return_value={}),
               'getRankedStatsByPuuid': mock.AsyncMock(return_value={}), 'probeReady': self.ready,
               'getMatchHistoryViaSgpQuietly': self.server, 'getSummonerGamesByPuuid': self.client,
               'manager': mock.Mock(champs={64: 'Lee Sin'})}
        for name, value in api.items():
            self.enterContext(mock.patch.object(tools.connector, name, value, create=name == 'manager'))
        for name, value in {'parseGamesDataFromSGP': row, 'parseGameData': row,
                            'parseGames': lambda games: (games, 0, 0, 0, 0, 0)}.items():
            self.enterContext(mock.patch.object(tools, name, value))

    def profile(self, _=None):
        return {'puuid': 'p', 'gameName': 'n', 'tagLine': 't', 'summonerLevel': 1, 'xpSinceLastLevel': 0,
                'xpUntilNextLevel': 1, 'privacy': self.privacy, 'summonerId': 7}

    async def load(self, **item):
        return await tools.parseSummonerGameInfo({'puuid': 'p', 'summonerId': 7} | item, self.queueFilter, ME)

    def sources(self, player):
        return [(row['gameId'], row['source']) for row in player['gamesInfo']]

    async def test_the_match_server_answers_and_the_client_is_not_asked(self):
        for seats, fate in (({}, None), ({'allies': [ME]}, 'ally'), ({'enemies': [ME]}, 'enemy')):
            with self.subTest(fate=fate):
                self.server.return_value = [serverGame(2, **seats), serverGame(1, enemies=[ME])]
                player = await self.load()
                self.assertEqual(self.sources(player), [(2, 'sgp'), (1, 'sgp')])
                self.assertEqual((player['fateFlag'], player['recentlyChampionName']), (fate, 'Lee Sin'))
        self.client.assert_not_awaited()
        self.server.assert_awaited_with('p', 0, 15, tools.HISTORY_WAIT_SECS)

    async def test_a_last_game_without_player_ids_keeps_the_history(self):
        game = serverGame(2, allies=[ME])
        for seat in game['json']['participants']:
            del seat['summonerId']
        self.server.return_value = [game]
        player = await self.load()
        self.assertEqual(self.sources(player), [(2, 'sgp')])
        self.assertEqual((player['fateFlag'], player['recentlyChampionName']), (None, ''))

    async def test_the_client_answers_what_the_match_server_cannot(self):
        broken = [{'json': {'queueId': 420}}]
        for answer in (None, broken):
            with self.subTest(answer=answer):
                self.server.return_value = answer
                player = await self.load()
                self.assertEqual(self.sources(player), [(9, 'lcu')])
                self.assertEqual((player['fateFlag'], player['recentlyChampionName']), (None, ''))

    async def test_an_unreachable_match_server_is_not_asked(self):
        self.ready.return_value = False
        self.assertEqual(self.sources(await self.load()), [(9, 'lcu')])
        self.server.assert_not_awaited()

    async def test_a_private_player_shows_what_the_client_shows(self):
        self.privacy = 'PRIVATE'
        self.assertEqual(self.sources(await self.load()), [(9, 'lcu')])
        self.server.assert_not_awaited()
        # my own games are mine to see
        with mock.patch(f'{__name__}.ME', 7):
            self.assertEqual(self.sources(await self.load()), [(2, 'sgp'), (1, 'sgp')])

    async def test_a_player_without_games_is_not_asked_for_twice(self):
        self.server.return_value = []
        self.assertEqual((await self.load())['gamesInfo'], [])
        self.client.assert_not_awaited()

    async def test_the_queue_filter_pages_back_without_gaps(self):
        self.queueFilter = 420
        history = [serverGame(i, queueId=420 if i % 3 == 0 else 450) for i in range(60, 0, -1)]

        async def page(puuid, begin, count, seconds):
            return history[begin:begin + count]

        self.server.side_effect = page
        player = await self.load()
        self.assertEqual(self.sources(player), [(i, 'sgp') for i in range(60, 27, -3)])

    async def test_cancelling_a_load_cancels_the_request(self):
        started = asyncio.Event()

        async def silent(*args):
            started.set()
            await asyncio.Future()

        self.server.side_effect = silent
        load = asyncio.ensure_future(self.load())
        await asyncio.wait_for(started.wait(), 20)
        load.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await load
        self.client.assert_not_awaited()

    async def test_a_revealed_player_is_looked_up_once(self):
        byPuuid = mock.AsyncMock(side_effect=self.profile)
        item = {'puuid': 'p', 'summonerId': 0, 'revealed': True}
        with mock.patch.object(tools.connector, 'getSummonerByPuuid', byPuuid):
            await tools.fillRevealedSummonerIds([item])
            player = await tools.parseSummonerGameInfo(item, None, ME)
        self.assertEqual((player['summonerId'], player['name']), (7, 'n'))
        byPuuid.assert_awaited_once_with('p')
        self.byId.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
