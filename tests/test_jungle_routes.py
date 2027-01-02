"""Linked filters and the difference between a position, a takedown and a team objective."""
import unittest

from app.lol.jungle import jungleSample
from app.lol.jungle_routes import RouteHistory, phaseOf, objectiveMedian, firstDragonRecord


def sample(gameId=1, champion=64, blue=True, start=(7760, 4010), third=(2900, 11150),
           fights=(), objectives=(), gaps=(), minutes=14):
    pid = 2 if blue else 7
    team = 100 if blue else 200
    frames = []
    for minute in range(minutes + 1):
        xy = {1: start, 2: (6950, 5400), 3: third, 4: (2300, 12600),
              5: (570, 550), 6: (9700, 4350), 8: (7400, 7300),
              9: (4950, 10400)}.get(minute, (4900 + minute * 240, 9750 - minute * 300))
        pf = {}
        if xy and minute not in gaps:
            pf[str(pid)] = {'position': dict(zip(('x', 'y'), xy))}
        frames.append({'timestamp': minute * 60_000, 'participantFrames': pf, 'events': []})
    for t, pos, assist in fights:
        e = {'type': 'CHAMPION_KILL', 'timestamp': round(1000*t),
             'killerId': pid + 1 if assist else pid, 'assistingParticipantIds': [pid] if assist else []}
        if pos is not None:
            e['position'] = dict(zip(('x', 'y'), pos))
        frames[-1]['events'].append(e)
    for t, kind, ours in objectives:
        frames[-1]['events'].append({'type': 'ELITE_MONSTER_KILL', 'timestamp': t*1000,
                                     'monsterType': kind, 'killerId': pid + 1 if ours else 9 if blue else 3,
                                     'killerTeamId': team if ours else 300 - team})
    return {'gameId': gameId, 'shortTime': '12/25', 'championId': champion,
            'sample': jungleSample(frames, pid, team)}


def history():
    return [
        sample(41, fights=[(198, (1800, 13000), True), (212, (1750, 13000), False)],
               objectives=[(374, 'DRAGON', True), (516, 'HORDE', True), (960, 'RIFTHERALD', True),
                           (1457, 'BARON_NASHOR', True)]),
        sample(38, 254, objectives=[(355, 'DRAGON', False), (505, 'HORDE', True), (728, 'DRAGON', True)]),
        sample(35, third=(12500, 2200), fights=[(206, (13000, 2600), False)],
               objectives=[(343, 'DRAGON', True), (974, 'RIFTHERALD', True)]),
        sample(30, 5, third=(7400, 7600), gaps=(4,), fights=[(163, (7350, 7650), True), (300, (12500, 2200), False)]),
        sample(26, third=(7060, 10870), objectives=[(410, 'DRAGON', True)]),
        sample(24, 254, start=(3830, 7880), third=(10900, 3500)),
        sample(20, 5, start=(7850, 9420), third=(1700, 12500)),
        sample(19, 254, False, start=(10990, 7000)),
        sample(18, 5, False, start=(14400, 14400), gaps=(3,)),
    ]


class RouteHistoryTest(unittest.TestCase):
    def test_current_side_then_champion_and_explicit_other_picks(self):
        h = RouteHistory(history(), 64, True)
        self.assertEqual((h.blue, h.champion, h.camp), (True, 64, 'red'))
        self.assertEqual([g.number for g in h.games], [1, 3, 5])
        h.pickSide(False)
        # The red side has one named opening and one unknown. There is no clear leader.
        self.assertEqual((h.blue, h.champion, h.camp), (False, None, None))
        self.assertEqual([g.number for g in h.games], [8, 9])
        h.pickChampion(5)
        self.assertEqual(h.camp, 'unknown')
        self.assertEqual(h.current.zone(1), 'base')
        self.assertEqual(h.current.zone(3), 'missing')
        h.pickSide(True)
        self.assertEqual(h.champion, 5)
        h.pickCamp('invade:raptors')
        self.assertEqual(h.current.gameId, 20)
        self.assertIsNone(h.area)

    def test_the_champion_played_now_comes_before_todays_side(self):
        rows = [sample(1, 254, False), sample(2, 64, True), sample(3, 5, False), sample(4, 64, True)]
        h = RouteHistory(rows, 64, False)
        self.assertEqual((h.blue, h.champion, h.missing), (True, 64, None))
        self.assertEqual([g.gameId for g in h.games], [2, 4])
        h.pickSide(False)   # today's side stays one click away
        self.assertEqual([g.gameId for g in h.games], [1, 3])
        h = RouteHistory([*rows, sample(5, 64, False)], 64, False)
        self.assertEqual((h.blue, [g.gameId for g in h.games]), (False, [5]))
        # none on this champion: today's side decides, and the champion is named as missing
        h = RouteHistory(rows, 11, False)
        self.assertEqual((h.blue, h.champion, h.missing), (False, None, 11))
        self.assertIsNone(RouteHistory(rows, 0, False).missing)

    def test_opening_zone_and_resources_follow_the_same_games(self):
        h = RouteHistory(history(), 0, True)
        self.assertEqual(h.camps, {'red': 5, 'blue': 1, 'invade:raptors': 1})
        self.assertEqual([g.number for g in h.at('top')], [1, 2, 5])
        self.assertEqual([g.number for g in h.at('top') if g.foughtIn(3)], [1])
        h.pickArea('top')
        self.assertEqual([g.gameId for g in h.games], [41, 38, 26])
        self.assertEqual(firstDragonRecord(h.games), (2, 3))
        self.assertEqual(objectiveMedian(h.games, 'dragon'), (410, 3))
        self.assertEqual(objectiveMedian(h.games, 'grub'), (511, 2))
        self.assertEqual([g.firstObjective() for g in h.games], ['dragon', 'grub', 'dragon'])
        h.pickGame(5)
        self.assertEqual(h.current.gameId, 26)
        h.pickMinute(4)
        self.assertIsNone(h.area)
        self.assertEqual([g.number for g in h.at('missing')], [4])
        h.pickArea('missing')
        self.assertEqual(h.current.number, 4)
        h.pickCamp(None)
        self.assertIsNone(h.area)
        self.assertEqual(len(h.games), 7)

    def test_side_fallback_does_not_erase_the_selected_champion(self):
        h = RouteHistory(history(), 64, True)
        h.pickSide(False)
        self.assertIsNone(h.champion)
        h.pickSide(True)
        self.assertEqual(h.champion, 64)
        h.pickChampion(None)
        h.pickSide(False)
        h.pickSide(True)
        self.assertIsNone(h.champion)

    def test_outside_the_map_is_a_missing_sample_in_all_views(self):
        for coord in [(-10, 14995), (15200, 9000)]:
            g = RouteHistory([sample(third=coord, fights=[(144, coord, True)])]).current
            self.assertEqual(g.zone(3), 'missing')
            self.assertIsNone(g.path(1, 3)[2])
            self.assertIsNone(g.fights[0].xy)
            self.assertFalse(g.foughtIn(3))

    def test_no_game_selection_can_leak_across_filters(self):
        h = RouteHistory(history(), 999, False)
        self.assertIsNone(h.champion)
        h.pickGame(1)
        self.assertEqual(h.current.number, 8)
        h.pickSide(True)
        h.pickArea('bot')
        self.assertEqual(h.current.number, 3)
        h.pickChampion(254)
        self.assertEqual(h.current.number, 2)
        self.assertIsNone(h.area)
        # No match on the requested side. Still allow inspecting the available history.
        h = RouteHistory(history()[:1], 64, False)
        self.assertTrue(h.blue)
        self.assertFalse(h.hasSide(False))

    def test_missing_and_base_points_are_breaks_and_never_infer_a_camp(self):
        h = RouteHistory([sample(start=(7500, 7500), gaps=(3,))], 0, True)
        self.assertEqual(h.camps, {'unknown': 1})
        g = h.current
        self.assertIsNone(g.path(1, 6)[2])
        self.assertIsNone(g.path(1, 6)[4])
        self.assertEqual(g.zone(5), 'base')
        self.assertEqual(g.zone(3), 'missing')
        self.assertEqual(firstDragonRecord(h.games), (0, 0))
        self.assertEqual(objectiveMedian(h.games, 'grub'), (None, 0))
        self.assertIsNone(g.firstObjective())

    def test_events_preserve_time_kind_and_location_without_faking_positions(self):
        timings = [(240, (2400, 12000), False), (240.125, (2400, 12100), True), (300, None, True)]
        g = RouteHistory([sample(fights=timings, objectives=[
            (500, 'HORDE', True), (503, 'HORDE', True), (830, 'DRAGON', True),
            (975, 'RIFTHERALD', True), (1801, 'BARON_NASHOR', True)])], 0, None).current
        self.assertEqual([phaseOf(t) for t in (240, 240.125, 480, 480.125, 840)], [0, 1, 1, 2, 2])
        self.assertEqual([e.kind for e in g.log(0) if e.seconds == 240], ['position', 'kill'])
        self.assertEqual([e.kind for e in g.log(1) if e.seconds == 300], ['position', 'assist'])
        self.assertEqual([e.seconds for e in g.log(1) if e.kind == 'assist'], [240.125, 300])
        self.assertIsNone(next(e for e in g.log(1) if e.seconds == 300 and e.kind == 'assist').xy)
        self.assertEqual([e.kind for e in g.milestones()], ['kill', 'grub', 'dragon', 'herald'])
        self.assertEqual([e.seconds for e in g.milestones()], [240, 500, 830, 975])
        self.assertEqual(g.firstObjective(), 'grub')
        self.assertTrue(g.foughtIn(4))
        self.assertFalse(g.foughtIn(5))
