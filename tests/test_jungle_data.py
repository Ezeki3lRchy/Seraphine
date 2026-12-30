"""Historical jungle timeline loading with incomplete LCU and SGP responses."""
import asyncio
import unittest
from unittest.mock import patch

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
        with (patch.object(tools.connector, 'getGameTimelineQuietly', lcu),
              patch.object(tools.connector, 'getGameTimelineViaSgpQuietly', sgp)):
            samples = await tools.loadJungleSamples(inputs)

        self.assertEqual(asked, [('lcu', i) for i in range(1, 6)] + [('sgp', 6)])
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

        with patch.object(tools.connector, 'getGameTimelineQuietly', fetch):
            task = asyncio.create_task(tools.loadJungleSamples([entry(1), entry(2)]))
            await asyncio.wait_for(pending.wait(), timeout=1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertCountEqual(completed, [1, 2])
