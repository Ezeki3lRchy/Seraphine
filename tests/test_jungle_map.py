import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QEvent, QPoint
from PySide6.QtGui import QColor, QHelpEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QToolTip

from app.components.jungle_map import JungleMap


def marker(x, y, key=None, kind='pin', label=''):
    return {'x': x, 'y': y, 'key': key, 'kind': kind, 'label': label, 'tip': f'Marker {key}'}


class JungleMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def map(self, width=340, height=340, *, compact=False):
        widget = JungleMap(compact=compact)
        widget.resize(width, height)
        widget.show()
        self.addCleanup(widget.close)
        return widget

    def test_world_y_axis_and_rectangular_canvas(self):
        widget = self.map(400, 320)
        widget.setRoutes([], [marker(3750, 11250, 0), marker(11250, 3750, 1)])
        a, b = widget.findChildren(QAbstractButton)
        self.assertEqual(a.geometry().center(), QPoint(119, 79))
        self.assertEqual(b.geometry().center(), QPoint(279, 239))

    def test_overlapping_markers_are_clickable_and_keyboard_accessible(self):
        widget = self.map(310, 310)
        markers = [marker(7000, 7000, 1, label='01'),
                   marker(7000, 7000, 2, 'dragon'),
                   marker(7000, 7000, 3, 'kill')]
        widget.setRoutes([], markers, active=2)
        buttons = widget.findChildren(QAbstractButton)
        self.assertEqual([button.accessibleName() for button in buttons], ['Marker 1', 'Marker 2', 'Marker 3'])
        for i, button in enumerate(buttons):
            self.assertTrue(widget.rect().contains(button.geometry()))
            for other in buttons[:i]:
                self.assertFalse(button.geometry().intersects(other.geometry()))
        spy = QSignalSpy(widget.selected)
        QTest.mouseClick(buttons[1], Qt.MouseButton.LeftButton)
        QTest.keyClick(buttons[0], Qt.Key.Key_Return)
        QTest.keyClick(buttons[2], Qt.Key.Key_Space)
        self.assertEqual([spy.at(i)[0] for i in range(spy.count())], [2, 1, 3])

        widget.setRoutes([], [markers[2]], active=3)
        self.assertFalse(buttons[0].isVisible())
        self.assertFalse(buttons[1].isVisible())
        self.assertTrue(buttons[2].isVisible())
        widget.resize(330, 330)
        self.assertTrue(widget.rect().contains(buttons[2].geometry()))

    def test_dense_cluster_stays_inside_the_map_and_avoids_overlaps(self):
        widget = self.map(310, 310)
        widget.setRoutes([], [marker(13000, 13000, key, label=str(key)) for key in range(28)])
        rects = [child.geometry() for child in widget.findChildren(QAbstractButton)]
        for i, rect in enumerate(rects):
            self.assertTrue(widget.rect().contains(rect))
            self.assertTrue(all(not rect.intersects(other) for other in rects[:i]))

    def test_static_start_label_is_available_at_its_map_position(self):
        widget = self.map()
        start = marker(7500, 7500, kind='start', label='Red Buff')
        start['tip'] = '01:00 · Around Red Buff'
        widget.setRoutes([], [start])
        hit = QPoint(170, 170)
        screen = widget.mapToGlobal(hit)
        with patch.object(QToolTip, 'showText') as show:
            QApplication.sendEvent(widget, QHelpEvent(QEvent.Type.ToolTip, hit, screen))
            show.assert_called_once_with(screen, start['tip'], widget)

    def test_gap_and_invalid_coordinates_never_connect_a_route(self):
        widget = self.map()
        empty = widget.grab().toImage()
        left, right = (4000, 7500), (11000, 7500)
        for missing in (None, (float('nan'), 0), (15500, 0), (0,)):
            with self.subTest(missing=missing):
                widget.setRoutes([[left, missing, right]], [marker(None, 7500, 10)])
                self.assertEqual(widget.grab().toImage(), empty)
                self.assertEqual(widget.findChildren(QAbstractButton), [])
        widget.setRoutes([[left, right]], [])
        self.assertNotEqual(widget.grab().toImage(), empty)

    def test_compact_marker_colors_and_mouse_passthrough(self):
        widget = self.map(70, 70, compact=True)
        empty = widget.grab().toImage()
        widget.setRoutes([[(3500, 4400), (7500, 8500)]],
                         [marker(7500, 7500, 7, 'start', 'ignored')])
        painted = widget.grab()
        self.assertNotEqual(painted.toImage(), empty)
        center = round(35 * painted.devicePixelRatio())
        self.assertEqual(painted.toImage().pixelColor(center, center), QColor('#ffcb75'))
        self.assertTrue(widget.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertEqual(widget.findChildren(QAbstractButton), [])
