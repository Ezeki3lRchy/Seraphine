"""Historical jungle timeline loading with incomplete LCU and SGP responses."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from app.lol import tools


def entry(gameId, source='lcu', participantId=2, teamId=100, shortTime='12-22'):
    return {'gameId': gameId, 'source': source, 'participantId': participantId,
            'teamId': teamId, 'championId': 64, 'shortTime': shortTime}


class JungleDataTest(unittest.IsolatedAsyncioTestCase):
    async def test_malformed_response_and_request_failure_leave_other_samples_in_order(self):
        asked = []

        async def lcu(gameId):
            asked.append(('lcu', gameId))
            if gameId == 3:
                raise RuntimeError('transient timeline failure')
            return {
                1: {'frames': [
                    {'timestamp': 60_048, 'participantFrames': {
                        '2': {'position': {'x': 7760, 'y': 4010}},
                    }},
                ]},
                2: {'frames': {'timestamp': 60_000}},
                4: {'frames': [None, 0, {}, {'participantFrames': []}]},
                5: {'frames': []},
            }[gameId]

        async def sgp(gameId):
            asked.append(('sgp', gameId))
            return {'frames': [
                {'timestamp': 600_000, 'events': [None, {'type': 'ELITE_MONSTER_KILL',
                                                       'monsterType': 'DRAGON', 'killerId': 7,
                                                       'timestamp': 592_375}]},
            ]}

        inputs = [entry(1), entry(2), entry(3), None, entry(4), entry(5),
                  entry(6, 'sgp', 7, 0, shortTime=None), entry(7, 'opgg'),
                  entry(8, participantId=None)]
        with (patch.object(tools.connector, 'isInTencent', lambda: True),
              patch.object(tools.connector, 'getGameTimelineQuietly', lcu),
              patch.object(tools.connector, 'getGameTimelineViaSgpQuietly', sgp)):
            samples = await tools.loadJungleSamples(inputs, 'me')

        self.assertCountEqual(asked, [('lcu', i) for i in range(1, 6)] + [('sgp', 6)])
        self.assertEqual([sample['gameId'] for sample in samples], [1, 6])
        self.assertEqual([sample['shortTime'] for sample in samples], ['12-22', ''])
        first, second = (sample['sample'] for sample in samples)
        self.assertTrue(first['isBlue'])
        self.assertEqual(first['jungle']['startCamp'], {'camp': 'red', 'side': 'blue'})
        self.assertFalse(second['isBlue'])
        self.assertEqual(second['objectives']['firstDragonTime'], 592.375)
        self.assertTrue(second['objectives']['gotFirstDragon'])

    async def test_cancellation_reaches_all_timeline_requests(self):
        pending = asyncio.Event()
        started, completed = [], []

        async def fetch(gameId):
            started.append(gameId)
            if len(started) == 2:
                pending.set()
            try:
                await asyncio.Future()
            finally:
                completed.append(gameId)

        with (patch.object(tools.connector, 'probeReady', AsyncMock(return_value=False)),
              patch.object(tools.connector, 'getGameTimelineQuietly', fetch)):
            task = asyncio.create_task(tools.loadJungleSamples([entry(1), entry(2)], 'me'))
            await asyncio.wait_for(pending.wait(), timeout=1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertCountEqual(completed, [1, 2])


def serverTimeline(gameId, me=7):
    """A timeline of the match server: other participant ids than the client's, with their puuids."""
    x, y = (7760, 4010) if gameId % 2 else (6970, 5460)
    return {'participants': [{'participantId': 2, 'puuid': 'other'}, {'participantId': me, 'puuid': 'me'}],
            'frames': [{'timestamp': 60_000, 'participantFrames': {
                '2': {'position': {'x': 1, 'y': 1}}, str(me): {'position': {'x': x, 'y': y}}}}]}


class MatchServerTimelineTest(unittest.IsolatedAsyncioTestCase):
    def patched(self, server, client, ready=True):
        self.client = AsyncMock(side_effect=client)
        self.server = AsyncMock(side_effect=server)
        self.detail = AsyncMock(return_value={'participantIdentities': [
            {'participantId': 1, 'player': {'puuid': 'other'}}, {'participantId': 2, 'player': {'puuid': 'me'}}]})
        for name, value in (('probeReady', AsyncMock(return_value=ready)),
                            ('getGameDetailByGameIdQuietly', self.detail),
                            ('getGameTimelineQuietly', self.client),
                            ('getGameTimelineViaSgpQuietly', self.server)):
            patcher = patch.object(tools.connector, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_client_rows_ask_the_match_server_and_find_the_player_by_puuid(self):
        self.patched(serverTimeline, None)
        samples = await tools.loadJungleSamples([entry(1), entry(2)], 'me')
        self.assertEqual([s['sample']['jungle']['startCamp']['camp'] for s in samples], ['red', 'raptors'])
        self.client.assert_not_awaited()

    async def test_the_client_answers_what_the_match_server_cannot(self):
        def server(gameId):
            if gameId == 1:
                return None
            if gameId == 2:
                return serverTimeline(gameId) | {'participants': []}  # no seat for the player
            return serverTimeline(gameId)

        self.patched(server, lambda gameId: {'frames': serverTimeline(gameId, 2)['frames']})
        samples = await tools.loadJungleSamples([entry(1), entry(2), entry(3)], 'me')
        self.assertEqual([s['gameId'] for s in samples], [1, 2, 3])
        self.assertEqual([call.args[0] for call in self.client.await_args_list], [1, 2])

    async def test_match_server_rows_also_get_the_answer_of_the_client(self):
        def server(gameId):
            return serverTimeline(gameId) if gameId == 1 else None

        self.patched(server, lambda gameId: {'frames': serverTimeline(gameId, 2)['frames']})
        rows = [entry(i, 'sgp', participantId=7) for i in (1, 2, 3)]
        samples = await tools.loadJungleSamples(rows, 'me')
        self.assertEqual([s['sample']['jungle']['startCamp']['camp'] for s in samples], ['red', 'raptors', 'red'])
        self.assertEqual([call.args[0] for call in self.detail.await_args_list], [2, 3])
        # without the player's id in the client's game there is nothing to read
        self.detail.return_value = None
        self.assertEqual([s['gameId'] for s in await tools.loadJungleSamples(rows, 'me')], [1])

    async def test_an_unreachable_match_server_is_never_asked(self):
        self.patched(None, lambda gameId: {'frames': serverTimeline(gameId, 2)['frames']}, ready=False)
        self.assertEqual(len(await tools.loadJungleSamples([entry(1), entry(2)], 'me')), 2)
        self.server.assert_not_awaited()

    async def test_a_silent_match_server_is_left_after_one_wait(self):
        async def silent(gameId):
            await asyncio.Future()

        self.patched(silent, lambda gameId: {'frames': serverTimeline(gameId, 2)['frames']})
        for source in ('lcu', 'sgp'):
            with self.subTest(source=source), patch.object(tools, 'TIMELINE_WAIT_SECS', .01):
                self.server.reset_mock()
                samples = await asyncio.wait_for(
                    tools.loadJungleSamples([entry(i, source) for i in range(1, 12)], 'me'), 20)
                self.assertEqual(len(samples), 11)
                self.assertEqual(self.server.await_count, tools.TIMELINES_AT_ONCE)

    async def test_games_are_shown_while_others_still_load(self):
        gate = asyncio.Event()

        async def server(gameId):
            if gameId == 2:
                await gate.wait()
            return serverTimeline(gameId)

        self.patched(server, None)
        shown = []

        def partial(samples):
            shown.append([s['gameId'] for s in samples])
            gate.set()

        samples = await asyncio.wait_for(
            tools.loadJungleSamples([entry(i) for i in range(1, 5)], 'me', partial), 20)
        self.assertEqual(shown, [[1, 3, 4]])
        self.assertEqual([s['gameId'] for s in samples], [1, 2, 3, 4])

    async def test_games_on_the_champion_played_now_load_first_and_show_first(self):
        gate, asked, shown = asyncio.Event(), [], []

        async def server(gameId):
            asked.append(gameId)
            if gameId == 9:
                await gate.wait()
            return serverTimeline(gameId)

        self.patched(server, None)
        games = [entry(i) for i in range(1, 9)] + [dict(entry(9), championId=5)]
        load = asyncio.create_task(tools.loadJungleSamples(
            games, 'me', lambda samples: shown.append([s['gameId'] for s in samples]), 5))
        while len(asked) < 9:
            await asyncio.sleep(0)
        for _ in range(20):
            await asyncio.sleep(0)
        self.assertEqual((asked[0], shown), (9, []))    # the other games are in and stay back
        gate.set()
        self.assertEqual([s['gameId'] for s in await asyncio.wait_for(load, 20)], list(range(1, 10)))
        self.assertTrue(shown and all(9 in ids for ids in shown))


class OlderJungleGamesTest(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def game(gameId, championId=64, position='JUNGLE', puuid='me', **fields):
        def seat(puuid, participantId, **fields):
            return {'puuid': puuid, 'participantId': participantId, 'teamId': 100, 'championId': 1,
                    'spell1Id': 4, 'spell2Id': 14, 'teamPosition': 'TOP', 'gameEndedInEarlySurrender': False} | fields
        return {'json': {'gameId': gameId, 'gameCreation': 1_790_000_000_000, 'queueId': 420, 'mapId': 11,
                         'gameType': 'MATCHED_GAME', 'endOfGameResult': 'GameComplete', 'participants': [
                             seat('other', 1), seat(puuid, 7, championId=championId, teamPosition=position)]} | fields}

    async def load(self, pages, ready=True):
        self.page = AsyncMock(side_effect=lambda puuid, start, count, seconds: pages.get(start))
        with (patch.object(tools.connector, 'probeReady', AsyncMock(return_value=ready)),
              patch.object(tools.connector, 'getMatchHistoryViaSgpQuietly', self.page)):
            return await tools.olderJungleGames('me')

    async def test_the_jungle_games_among_the_last_hundred(self):
        game = self.game
        rows = await self.load({
            0: [game(1), game(2, 5), game(3, position='TOP'), game(4, queueId=450, mapId=12)],
            25: None,                                   # no answer: the other pages still count
            # a game that moved on to the next page, one without this player, one without data
            50: [game(2, 5), game(6, puuid='else'), {'json': None}],
            75: [game(8, 254)]})
        self.assertEqual([call.args[:3] for call in self.page.await_args_list],
                         [('me', start, 25) for start in (0, 25, 50, 75)])
        self.assertEqual([(row['gameId'], row['championId']) for row in rows], [(1, 64), (2, 5), (8, 254)])
        # a row is all that the timelines need
        with (patch.object(tools.connector, 'isInTencent', lambda: False),
              patch.object(tools.connector, 'probeReady', AsyncMock(return_value=True)),
              patch.object(tools.connector, 'getGameTimelineViaSgpQuietly', AsyncMock(side_effect=serverTimeline))):
            samples = await tools.loadJungleSamples(rows, 'me')
        self.assertEqual([s['gameId'] for s in samples], [1, 2, 8])

    async def test_without_the_match_server_nothing_is_searched(self):
        self.assertEqual(await self.load({0: [self.game(1)]}, ready=False), [])
        self.page.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
