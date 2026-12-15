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

    def test_last_team_in_numeric_order_wins_before_filtering_to_visible_players(self):
        history = [{'gameId': i, 'premadeTeams': {200: ['c', 'd'], 100: ['a', 'b']}}
                   for i in range(5)]
        self.assertEqual(premadeTeamMap([['a', 'b'], ['c', 'd']], history), {'c': 'A', 'd': 'A'})
        self.assertEqual(premadeTeamMap([['a', 'b'], []], history), {})

    def test_same_match_set_keeps_superset(self):
        self.assertEqual(list(calculateTogetherTimes(games('abc'), ['a', 'b', 'c'])),
                         [set('abc')])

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

    def test_live_parties_first_unless_contained_in_larger_group(self):
        sides = [['a', 'b', 'c'], ['d', 'e']]
        live = [['a', 'b'], ['d', 'e']]
        self.assertEqual(premadeTeamMap(sides, [], live), {'a': 'A', 'b': 'A', 'd': 'B', 'e': 'B'})
        self.assertEqual(premadeTeamMap(sides, games('abc'), live),
                         {'a': 'B', 'b': 'B', 'c': 'B', 'd': 'A', 'e': 'A'})
