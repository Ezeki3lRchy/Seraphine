"""Akari's premade inference on the parsed team rosters used by game info."""
import unittest

from app.lol.premade import (calculateTogetherTimes, mergeOverlappingSets, premadeTeamMap,
                             removeSubsets)


def games(players, start=1, count=5):
    return [{'gameId': i, 'premadeTeams': {100: list(players)}} for i in range(start, start + count)]


class PremadeTest(unittest.TestCase):
    def test_five_games_required(self):
        sides = [['a', 'b', 'c'], []]
        history = games('abx')
        self.assertEqual(premadeTeamMap(sides, history[:4]), {})
        self.assertEqual(premadeTeamMap(sides, history), {'a': 'A', 'b': 'A'})

    def test_same_games_in_both_histories_count_once(self):
        history = games('ab', count=4)
        copies = [dict(game, gameId=str(game['gameId'])) for game in history]
        self.assertEqual(premadeTeamMap([['a', 'b'], []], history + copies), {})

    def test_missing_rosters_or_single_player_do_not_supply_fifth_game(self):
        history = games('ab', count=4) + [{'gameId': 5}, {'gameId': 6, 'premadeTeams': {}},
                                          {'gameId': 7, 'premadeTeams': {100: ['a'], 200: ['b']}}]
        self.assertEqual(premadeTeamMap([['a', 'b'], []], history), {})

    def test_both_teams_count_even_with_identical_game_ids(self):
        history = [{'gameId': i, 'premadeTeams': {200: ['c', 'd'], 100: ['a', 'b']}}
                   for i in range(5)]
        self.assertEqual(premadeTeamMap([['a', 'b'], ['c', 'd']], history),
                         {'a': 'A', 'b': 'A', 'c': 'B', 'd': 'B'})
        self.assertEqual(premadeTeamMap([['a', 'b'], []], history), {'a': 'A', 'b': 'A'})
        # A pair seen under different team IDs for one game still gets one game.
        repeated = history[:4] + [{'gameId': '3', 'premadeTeams': {200: ['a', 'b']}}]
        self.assertEqual(premadeTeamMap([['a', 'b'], []], repeated), {})

    def test_same_match_set_keeps_superset(self):
        self.assertEqual(list(calculateTogetherTimes(games('abc'), ['a', 'b', 'c'])),
                         [set('abc')])

    def test_arena_roster_does_not_supply_a_fifth_game(self):
        history = games('ab')
        history[-1]['gameMode'] = 'CHERRY'
        self.assertEqual(premadeTeamMap([['a', 'b'], []], history), {})

    def test_remove_subsets_and_equal_groups(self):
        self.assertEqual(removeSubsets(['ab', 'de', 'abc', 'ed', 'bc']), [set('de'), set('abc')])

    def test_merge_overlaps_including_bridge(self):
        self.assertEqual(mergeOverlappingSets(['ab', 'ef', 'cd', 'bc']),
                         [set('abcd'), set('ef')])
        history = games('ab') + games('bc', start=6)
        self.assertEqual(premadeTeamMap([['a', 'b', 'c'], []], history), dict.fromkeys('abc', 'A'))

    def test_both_sides_and_cross_side_rejection_after_merging(self):
        sides = [['a', 'b'], ['c', 'd']]
        history = games('ab') + games('cd', start=6)
        self.assertEqual(premadeTeamMap(sides, history), {'a': 'A', 'b': 'A', 'c': 'B', 'd': 'B'})
        self.assertEqual(premadeTeamMap(sides, history + games('bc', start=11)), {})

    def test_live_parties_take_priority_over_conflicting_inferences(self):
        sides = [['a', 'b', 'c'], ['d', 'e']]
        live = [['a', 'b'], ['d', 'e']]
        expected = {'a': 'A', 'b': 'A', 'd': 'B', 'e': 'B'}
        for roster in ('bc', 'abc', 'abd', 'abde', 'ab'):
            with self.subTest(roster=roster):
                self.assertEqual(premadeTeamMap(sides, games(roster), live), expected)
        self.assertEqual(premadeTeamMap(sides, games('de'), live[:1]), expected)

    def test_live_party_member_cannot_merge_away_an_independent_duo(self):
        sides = [list('abcd'), []]
        live = [['a', 'b']]
        expected = {'a': 'A', 'b': 'A', 'c': 'B', 'd': 'B'}
        history = games('cd') + games('bc', start=6)
        self.assertEqual(premadeTeamMap(sides, history, live), expected)
        self.assertEqual(premadeTeamMap(sides, games('bcd'), live), expected)
