"""Hit testing and layout of the actual teammate canvas, without a live client."""
from itertools import combinations
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.components.teammate_map import TeammateMap
from tests.test_saved_players_page import destroy


class TeammateMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.canvas = TeammateMap()
        self.addCleanup(destroy, self.canvas)
        self.canvas.resize(630, 365)
        self.canvas.show()
        self.players, self.pairs = [], []
        self.canvas.playerSelected.connect(self.players.append)
        self.canvas.pairSelected.connect(lambda a, b: self.pairs.append((a, b)))
        self.names = {key: name for key, name in zip('abcd', ['Mira', 'June', 'Koi', 'Sol'])}
        self.weights = {('a', 'c'): 12, ('b', 'c'): 9, ('a', 'd'): 3}
        self.canvas.setGraph(self.names, {'a', 'b', 'd'}, self.weights, 'a', 'c')
        self.app.processEvents()

    def test_each_point_label_and_count_is_a_target(self):
        canvas = self.canvas
        self.assertEqual(set(canvas.labels), set(self.names))
        self.assertEqual(set(canvas.numbers), set(self.weights))
        for key in self.names:
            QTest.mouseClick(canvas, Qt.LeftButton, pos=canvas.points[key].toPoint())
            QTest.mouseClick(canvas, Qt.LeftButton, pos=canvas.labels[key][0].center().toPoint())
            self.assertEqual(self.players[-2:], [key, key])
        for pair, box in canvas.numbers.items():
            QTest.mouseClick(canvas, Qt.LeftButton, pos=box.center().toPoint())
            self.assertEqual(self.pairs[-1], pair)
        self.assertEqual(len(self.players), 8)
        self.assertEqual(len(self.pairs), 3)

    def test_line_and_keyboard_work_and_drag_does_not_select(self):
        canvas = self.canvas
        a, b = (canvas.points[k].toPoint() for k in 'ac')
        QTest.mousePress(canvas, Qt.LeftButton, pos=a)
        QTest.mouseRelease(canvas, Qt.LeftButton, pos=b)
        QTest.mouseClick(canvas, Qt.RightButton, pos=a)
        self.assertFalse(self.players or self.pairs)
        point = canvas._lines['a', 'c'].pointAt(.3)
        QTest.mouseClick(canvas, Qt.LeftButton, pos=point.toPoint())
        self.assertEqual(self.pairs, [('a', 'c')])
        QTest.keyClick(canvas, Qt.Key_Right)
        QTest.keyClick(canvas, Qt.Key_Return)
        self.assertEqual(len(self.players), 1)
        self.assertNotEqual(self.players[0], 'a')

    def test_selected_pairs_and_metric_changes_do_not_move_accounts(self):
        before = dict(self.canvas.points)
        old = self.canvas.grab().toImage()
        self.canvas.setGraph(self.names, {'a', 'b', 'd'}, {p: 1 for p in self.weights}, 'b', 'c')
        self.assertEqual(before, self.canvas.points)
        self.assertNotEqual(old, self.canvas.grab().toImage())

    def test_dense_and_long_names_stay_inside_the_map_without_label_overlap(self):
        names = {str(i): '队友 Long name with a tag #' + str(i) for i in range(12)}
        weights = {p: 2 + i for i, p in enumerate(list(combinations(sorted(names), 2))[:16])}
        for width, height in [(640, 365), (400, 260), (245, 185)]:
            with self.subTest(size=(width, height)):
                self.canvas.resize(width, height)
                self.canvas.setGraph(names, {'0'}, weights, '0', '1')
                self.app.processEvents()
                self.assertFalse(self.canvas.grab().isNull())
                boxes = [box for box, _ in self.canvas.labels.values()] + list(self.canvas.numbers.values())
                self.assertTrue(boxes)
                for rect in boxes:
                    self.assertTrue(self.canvas.rect().contains(rect.toAlignedRect()))
                for first, second in combinations(boxes, 2):
                    self.assertFalse(first.intersects(second))
