"""Career derives early-death tags from its existing lane timelines."""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from app.lol import laning
from app.lol.player_rating import recentRating
from app.view import career_interface


METRIC = 'earlyDeathsWithEnemyJunglerInvolved'


def game():
    players = [
        {'participantId': i, 'teamId': 100 if i <= 5 else 200, 'puuid': f'p{i}',
         'spellIds': (4, 11 if i in (2, 7) else 14)}
        for i in range(1, 11)
    ]
    return {'gameId': 1, 'participants': players, 'queueId': 420, 'mapId': 11,
            'gameType': 'MATCHED_GAME', 'gameMode': 'CLASSIC', 'durationSecs': 1800,
            'win': True}


def timeline():
    return {'frames': [{
        'timestamp': minute * 60_000, 'events': [],
        'participantFrames': {str(i): {'totalGold': 100, 'xp': 50} for i in range(1, 11)}
    } for minute in range(16)]}


def kill(victim, killer, timestamp, **fields):
    return dict(type='CHAMPION_KILL', victimId=victim, killerId=killer, timestamp=timestamp,
                **fields)


class LaneRatingTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.timeline = AsyncMock(return_value=timeline())
        self.connector = SimpleNamespace(lcuSess=Mock(), getGameTimelineQuietly=self.timeline,
                                         getGameSummaryViaSgpQuietly=AsyncMock())
        self.enterContext(patch.object(laning, 'connector', self.connector))
        for attr, value in (('_semaphore', None), ('_snapshots', {}), ('_snapshotSession', None),
                            ('_positions', {})):
            self.enterContext(patch.object(laning, attr, value))

    async def test_kill_and_assist_at_the_limit_reuse_the_same_lane_timeline(self):
        frames = self.timeline.return_value['frames']
        frames[4]['events'] = [kill(3, 7, 200_000), kill(3, 8, 220_000)]
        frames[-1]['events'] = [kill(3, 8, 900_000, assistingParticipantIds=[7]),
                                kill(3, 7, 900_001), kill(4, 7, 890_000)]
        first, second = game(), game()
        await laning.attachLaningScores([first], 'p3')
        await laning.attachLaningScores([second], 'p4')
        self.timeline.assert_awaited_once_with(1)
        self.connector.getGameSummaryViaSgpQuietly.assert_not_called()
        self.assertEqual(first['laning'], {'mine': 50, 'theirs': 50, 'position': 'MIDDLE'})
        self.assertEqual((first[METRIC], second[METRIC]), (2, 1))
        result = recentRating([first])
        self.assertIn('easyGank', {tag['kind'] for tag in result['tags']})

    async def test_known_zero_and_proven_seat_positions(self):
        row = game()
        # Seat seven has Smite, but available position data identifies seat nine.
        row['participants'][8]['teamPosition'] = 'JUNGLE'
        self.timeline.return_value['frames'][5]['events'] = [kill(3, 7, 280_000)]
        await laning.attachLaningScores([row], 'p3')
        self.assertEqual(row[METRIC], 0)

    async def test_skips_unmatched_aborted_remade_or_jungling_games(self):
        for changes, owner in (({'gameType': 'CUSTOM_GAME'}, 'p3'),
                               ({'endOfGameResult': 'Abort_Unexpected'}, 'p3'),
                               ({'remake': True}, 'p3'), ({'mapId': 12}, 'p3'),
                               ({}, 'p2')):
            with self.subTest(changes=changes, owner=owner):
                row = game() | changes
                await laning.attachLaningScores([row], owner)
                self.assertNotIn(METRIC, row)

    async def test_incomplete_timeline_cannot_supply_a_zero(self):
        cases = [
            lambda frames: frames.pop(8),
            lambda frames: frames.pop(),
            lambda frames: frames[3].pop('events'),
            lambda frames: frames[8].update(events=[kill(3, 7, None)]),
        ]
        for mangle in cases:
            with self.subTest(mutation=mangle):
                self.timeline.return_value = timeline()
                mangle(self.timeline.return_value['frames'])
                laning._snapshots.clear()
                row = game()
                await laning.attachLaningScores([row], 'p3')
                self.assertNotIn(METRIC, row)
                self.assertIn('laning', row)

    async def test_cache_isolated_to_the_connection(self):
        row = game()
        self.timeline.return_value['frames'][5]['events'] = [kill(3, 7, 280_000)]
        await laning.attachLaningScores([row], 'p3')
        self.assertEqual(row[METRIC], 1)
        self.connector.lcuSess = Mock()
        self.timeline.return_value = timeline()
        row = game()
        await laning.attachLaningScores([row], 'p3')
        self.assertEqual(row[METRIC], 0)
        self.assertEqual(self.timeline.await_count, 2)

    async def test_timeline_from_a_disconnected_client_is_ignored(self):
        async def fetch(gameId):
            self.connector.lcuSess = Mock()
            return timeline()

        self.timeline.side_effect = fetch
        row = game()
        await laning.attachLaningScores([row], 'p3')
        self.assertNotIn(METRIC, row)
        self.assertNotIn('laning', row)
        self.assertEqual(laning._snapshots, {})


class CareerRatingTimelineTest(IsolatedAsyncioTestCase):
    async def test_refresh_only_when_new_data_is_in_the_current_summary(self):
        shown, filtered = game(), game() | {'gameId': 2}
        view = SimpleNamespace(puuid='p3', summaryCard=Mock(games=[shown]))
        update = career_interface.CareerInterface._CareerInterface__updateLaningScores

        async def fill(rows, puuid, onGame):
            for row in rows:
                row[METRIC] = 0

        with patch.object(career_interface, 'attachLaningScores', fill):
            await update(view, 'p3', [filtered])
            view.summaryCard.updateGames.assert_not_called()
            await update(view, 'p4', [shown])
            view.summaryCard.updateGames.assert_not_called()
            await update(view, 'p3', [shown, filtered])
            view.summaryCard.updateGames.assert_called_once_with([shown])
