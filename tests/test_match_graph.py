"""Match-detail "Graphs" view (app.components.match_graph_widgets): axis helpers, the
selection / color-slot rules and the end-label layout."""
import unittest

from PySide6.QtCore import QRectF

from app.components import match_graph_widgets as mg


class HelpersTest(unittest.TestCase):

    def test_compact_number(self):
        self.assertEqual(mg.compactNumber(222), "222")
        self.assertEqual(mg.compactNumber(1000), "1K")
        self.assertEqual(mg.compactNumber(9030), "9K")
        self.assertEqual(mg.compactNumber(16052), "16.1K")

    def test_nice_ticks(self):
        self.assertEqual(mg.niceTicks(222), ([0, 100, 200, 300], 300))
        self.assertEqual(mg.niceTicks(16052), ([0, 5000, 10000, 15000, 20000], 20000))
        self.assertEqual(mg.niceTicks(0), ([0, 1], 1))
        ticks, top = mg.niceTicks(3)
        self.assertEqual(top, 3)
        self.assertTrue(all(float(t).is_integer() for t in ticks))

    def test_clock_text(self):
        self.assertEqual(mg.clockText(0), "0:00")
        self.assertEqual(mg.clockText(21.3021), "21:18")
        self.assertEqual(mg.clockText(1.9999), "2:00")


class GraphCardTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def card(self, current=9):
        card = mg.GraphCard()
        team = [{'participantId': i, 'championIcon': '', 'summonerName': f'p{i}'}
                for i in range(1, 6)]
        enemy = [{'participantId': i, 'championIcon': '', 'summonerName': f'p{i}'}
                 for i in range(6, 11)]
        card.setPlayers(team, enemy, ("Blue", "Red"), current)
        return card

    def test_current_player_starts_selected_in_the_first_slot(self):
        self.assertEqual(self.card().slots, {9: 0})
        self.assertEqual(self.card(None).slots, {})

    def test_colors_follow_the_champion(self):
        card = self.card()
        card.toggle(1)
        card.toggle(6)
        self.assertEqual(card.slots, {9: 0, 1: 1, 6: 2})
        card.toggle(1)              # free slot 1; nobody else repaints
        self.assertEqual(card.slots, {9: 0, 6: 2})
        card.toggle(3)              # takes the free slot
        self.assertEqual(card.slots, {9: 0, 6: 2, 3: 1})

    def test_a_fourth_pick_replaces_the_oldest_other_pick(self):
        card = self.card()
        card.toggle(1)
        card.toggle(6)
        card.toggle(8)
        self.assertEqual(card.slots, {9: 0, 6: 2, 8: 1})

    def test_the_current_player_can_be_dropped(self):
        card = self.card()
        card.toggle(9)
        self.assertEqual(card.slots, {})
        for pid in (1, 2, 3, 4):
            card.toggle(pid)
        self.assertEqual(card.slots, {2: 1, 3: 2, 4: 0})

    def test_unknown_metric_falls_back_to_gold(self):
        card = self.card()
        card.metricKey = 'damage'
        card.setSeries({'minutes': [0, 1], 'metrics': ['gold', 'xp', 'cs'], 'series': {}})
        self.assertEqual(card.metricKey, 'gold')

    def test_end_labels_are_spread_and_stay_inside_the_plot(self):
        card = self.card()
        plot = QRectF(0, 100, 500, 200)
        centers = card.endLabelCenters(plot, [(1, 150), (2, 152), (3, 151)])
        ys = sorted(centers.values())
        self.assertTrue(all(b - a >= card.LABEL_SEP for a, b in zip(ys, ys[1:])))
        # order by the line ends is kept
        self.assertLess(centers[1], centers[3])
        self.assertLess(centers[3], centers[2])

        centers = card.endLabelCenters(plot, [(1, 299), (2, 300)])
        self.assertLessEqual(max(centers.values()), plot.bottom() - card.END_ICON / 2)
        self.assertGreaterEqual(min(centers.values()), plot.top() + card.END_ICON / 2)


class EventHelpersTest(unittest.TestCase):

    def test_pack_levels(self):
        self.assertEqual(mg.packLevels([0, 30, 60], 20, 3), [0, 0, 0])
        self.assertEqual(mg.packLevels([0, 5, 10, 40], 20, 3), [0, 1, 2, 0])
        # more crowded than the levels allow: overlap on the level whose last marker is leftmost
        self.assertEqual(mg.packLevels([0, 1, 2, 3], 20, 2), [0, 1, 0, 1])
        self.assertEqual(mg.packLevels([], 20, 2), [])

    def test_team_gold_diff_interpolates(self):
        series = {'minutes': [0, 1, 2], 'series': {
            1: {'gold': [500, 1000, 2000]}, 6: {'gold': [500, 500, 1000]}}}
        self.assertEqual(mg.teamGoldDiff(series, [1], [6], 0), 0)
        self.assertEqual(mg.teamGoldDiff(series, [1], [6], 1.5), 750)   # 1500 - 750
        self.assertEqual(mg.teamGoldDiff(series, [1], [6], 9), 1000)
        self.assertEqual(mg.teamGoldDiff(series, [1, 2], [6], 1), 500)   # 2 has no data
        self.assertIsNone(mg.teamGoldDiff(None, [1], [6], 1))


class EventCardTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    EVENTS = [
        {'kind': 'kill', 'minute': 2.0, 'killer': 1, 'victim': 6, 'assists': []},
        {'kind': 'kill', 'minute': 2.05, 'killer': 7, 'victim': 1, 'assists': [8]},
        {'kind': 'kill', 'minute': 3.0, 'killer': 2, 'victim': 9, 'assists': [1]},
        {'kind': 'kill', 'minute': 4.0, 'killer': 0, 'victim': 3, 'assists': []},
        {'kind': 'monster', 'minute': 5.0, 'killer': 7, 'team': None, 'monster': 'DRAGON',
         'subType': None},
        {'kind': 'building', 'minute': 6.0, 'killer': 0, 'team': 100,
         'building': 'TOWER_BUILDING'},
    ]
    SERIES = {'minutes': [0, 10], 'metrics': ['gold'], 'series': {
        **{i: {'gold': [500, 3000]} for i in range(1, 6)},
        **{i: {'gold': [500, 2000]} for i in range(6, 11)}}}

    @staticmethod
    def teams(enemyName='<e{0}>'):
        team = [{'participantId': i, 'championIcon': '', 'summonerName': f'p{i}'}
                for i in range(1, 6)]
        enemy = [{'participantId': i, 'championIcon': '', 'summonerName': enemyName.format(i)}
                 for i in range(6, 11)]
        return team, enemy

    def card(self, current=1):
        card = mg.EventCard()
        card.setPlayers(*self.teams(), current)
        card.setData(self.EVENTS, self.SERIES)
        card.resize(900, card.height())
        return card

    def test_player_row_shows_kills_deaths_and_assists_of_the_focus(self):
        markers = [m for m in self.card().markers() if m[0] == 'player']
        self.assertEqual([m[3] for m in markers], [('kill', 6), ('death', 7), ('assist', 9)])
        # the kill and the death three seconds apart are stacked, not drawn on top of each other
        self.assertNotEqual(markers[0][1].top(), markers[1][1].top())

    def test_no_player_row_without_a_focus(self):
        card = self.card(current=None)
        self.assertEqual([key for key, _, _ in card.rows()], ['kills', 'objectives'])
        self.assertFalse([m for m in card.markers() if m[0] == 'player'])
        self.assertLess(card.height(), self.card().height())

    def test_focus_follows_the_graph_selection(self):
        view = mg.MatchGraphView()
        view.setPlayers(*self.teams("p{0}"), ("Blue", "Red"), 1)
        view.setData({'series': self.SERIES, 'events': self.EVENTS})
        view.graphCard.toggle(7)
        self.assertEqual(view.eventCard.focus, 7)
        view.graphCard.toggle(7)
        self.assertEqual(view.eventCard.focus, 1)
        view.graphCard.toggle(1)       # nothing selected: back to the current player
        self.assertEqual(view.eventCard.focus, 1)
        self.assertFalse(view.eventCard.isHidden())

    def test_sides(self):
        card = self.card()
        teams = {(m[2]['kind'], m[2]['minute']): m[3] for m in card.markers() if m[0] != 'player'}
        self.assertEqual(teams[('kill', 4.0)], 200)        # an executed blue player counts for red
        self.assertEqual(teams[('monster', 5.0)], 200)     # dragon by red's participant 7
        self.assertEqual(teams[('building', 6.0)], 100)

    def test_tooltips(self):
        card = self.card()
        kill = card.tooltip(self.EVENTS[1])
        self.assertIn("2:03", kill)
        self.assertIn("&lt;e7&gt; killed p1", kill)          # names are escaped
        self.assertIn("&lt;e8&gt;", kill)
        self.assertIn("Blue team +1K", kill)                 # 5 x 1000 x 2.05 / 10 = 1025
        self.assertIn("p3 was executed", card.tooltip(self.EVENTS[3]))
        unknown = dict(self.EVENTS[3], killer=-1)
        self.assertIn("p3 was killed", card.tooltip(unknown))
        odd = {'kind': 'monster', 'minute': 1, 'killer': 0, 'team': 100, 'monster': '<B>',
               'subType': None}
        self.assertIn("&lt;B&gt;", card.tooltip(odd))
        self.assertIn("Dragon · Red team · &lt;e7&gt;", card.tooltip(self.EVENTS[4]))
        self.assertIn("Tower destroyed · Blue team", card.tooltip(self.EVENTS[5]))

    def test_hidden_without_events(self):
        view = mg.MatchGraphView()
        view.setData({'series': self.SERIES, 'events': []})
        self.assertTrue(view.eventCard.isHidden())


if __name__ == '__main__':
    unittest.main()
