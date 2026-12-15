import unittest

from app.lol.history_filter import HistoryFilter, matchesHistory


NOW = 1_800_000_000_000


def game(**changes):
    """Career row after parsing an LCU summary and attaching its full match."""
    return {
        'source': 'lcu', 'gameType': 'MATCHED_GAME', 'queueId': 420, 'durationSecs': 600,
        'timeStamp': NOW - 3_600_000, 'endOfGameResult': 'GameComplete',
        'win': True, 'remake': False, 'championId': 103, 'junglePosition': None,
        'participants': [
            {'puuid': 'self', 'teamId': 100, 'championId': 103},
            {'puuid': 'ally', 'teamId': 100, 'championId': 17},
            {'puuid': 'enemy', 'teamId': 200, 'championId': 64},
        ],
        **changes,
    }


class HistoryFilterTests(unittest.TestCase):
    def test_defaults_keep_everything(self):
        self.assertTrue(matchesHistory(game(remake=True, durationSecs=90, queueId=0), HistoryFilter(), NOW))

    def test_result(self):
        for row, result in [
            (game(), 'win'), (game(win=False), 'loss'),
            (game(teamEarlySurrendered=True), 'win'),
            (game(endOfGameResult='Abort_Unexpected'), 'win'),
            (game(endOfGameResult='Abort_Unexpected', win=False), 'loss'),
            (game(win=False, remake=True, teamEarlySurrendered=True), None),
        ]:
            for choice in ('win', 'loss'):
                with self.subTest(row=row, choice=choice):
                    self.assertEqual(matchesHistory(row, HistoryFilter(winLoss=choice), NOW), choice == result)

    def test_creation_time_inclusive_rolling_windows(self):
        for key, hours in [
            ('last3Hours', 3), ('last12Hours', 12), ('last24Hours', 24),
            ('last3Days', 72), ('last7Days', 168), ('last30Days', 720),
        ]:
            with self.subTest(key=key):
                state = HistoryFilter(timeRange=key)
                start = NOW - hours * 3_600_000
                self.assertTrue(matchesHistory(game(timeStamp=start), state, NOW))
                self.assertFalse(matchesHistory(game(timeStamp=start - 1), state, NOW))
                self.assertTrue(matchesHistory(game(timeStamp=NOW), state, NOW))
                self.assertFalse(matchesHistory(game(timeStamp=NOW + 1), state, NOW))

    def test_any_selected_sgp_position(self):
        state = HistoryFilter(positions=frozenset({'TOP', 'JUNGLE'}))
        for position, expected in [('JUNGLE', True), ('TOP', True), ('UTILITY', False), ('', False)]:
            row = game(source='sgp', junglePosition=position)
            self.assertEqual(matchesHistory(row, state, NOW), expected)
        self.assertFalse(matchesHistory(game(positionKey='TOP'), state, NOW))

    def test_all_selected_champions_on_either_team(self):
        state = HistoryFilter(championIds=frozenset({17, 64}))
        self.assertTrue(matchesHistory(game(), state, NOW))
        self.assertFalse(matchesHistory(game(participants=game()['participants'][:2]), state, NOW))
        row = game()
        del row['participants']
        self.assertFalse(matchesHistory(row, state, NOW))
        self.assertTrue(matchesHistory(row, HistoryFilter(championIds=frozenset({103})), NOW))

    def test_all_selected_players_on_either_team(self):
        state = HistoryFilter(summonerPuuids=frozenset({'ally', 'enemy'}))
        self.assertTrue(matchesHistory(game(), state, NOW))
        self.assertFalse(matchesHistory(game(participants=game()['participants'][:2]), state, NOW))
        self.assertFalse(matchesHistory(game(participants=[]), state, NOW))

    def test_bot_id_cannot_match_played_with(self):
        bot = '00000000-0000-0000-0000-000000000000'
        row = game(participants=[{'puuid': bot, 'championId': 18}])
        self.assertFalse(matchesHistory(row, HistoryFilter(summonerPuuids={bot}), NOW))

    def test_clean_samples_excludes_doom_bots(self):
        for queue in (4210, 4220, 4240, 4250, 4260):
            with self.subTest(queue=queue):
                self.assertFalse(matchesHistory(game(queueId=queue), HistoryFilter(cleanSamples=True), NOW))

    def test_clean_samples(self):
        state = HistoryFilter(cleanSamples=True)
        self.assertTrue(matchesHistory(game(durationSecs=600), state, NOW))
        for changes in [
            {'remake': True}, {'endOfGameResult': 'Abort_TooFewPlayers'}, {'queueId': 830},
            {'durationSecs': 540}, {'durationSecs': 599}, {'gameType': 'CUSTOM_GAME'},
        ]:
            with self.subTest(changes=changes):
                self.assertFalse(matchesHistory(game(**changes), state, NOW))

    def test_conditions_combine(self):
        state = HistoryFilter(winLoss='loss', cleanSamples=True)
        self.assertTrue(matchesHistory(game(win=False), state, NOW))
        self.assertFalse(matchesHistory(game(win=True), state, NOW))
        self.assertFalse(matchesHistory(game(win=False, queueId=830), state, NOW))
