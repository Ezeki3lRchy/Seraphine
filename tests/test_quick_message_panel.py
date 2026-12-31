"""The real offscreen panel accepts only a deliberate row click."""
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtTest import QTest

from app.common.qfluentwidgets import Theme, qconfig, setTheme
from app.components.quick_message_panel import QuickMessagePanel
from tests.layout_case import LayoutTestCase, LOCALES


class PanelTest(LayoutTestCase):
    def panel(self, lines=('Wait', '准备打龙', 'A & B <3'), preview=False):
        p = QuickMessagePanel(lines, preview=preview)
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(p.deleteLater)
        self.addCleanup(p.close)
        p.setStatus('Preview only')
        with patch('app.components.quick_message_panel.platform.set_window_no_activate') as native:
            p.present()
            self.app.processEvents()
            native.assert_called_once()
        return p

    def test_mouse_selection_keeps_panel_open_and_no_focus(self):
        p = self.panel()
        flags = p.windowFlags()
        self.assertTrue(flags & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(flags & Qt.WindowStaysOnTopHint)
        self.assertFalse(flags & Qt.WindowTransparentForInput)
        self.assertTrue(p.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertTrue(p.testAttribute(Qt.WA_MacAlwaysShowToolWindow))
        picked = []
        p.selected.connect(picked.append)
        self.assertEqual(p.rows[2].accessibleName(), 'A & B <3')
        for i in (2, 2, 0):
            QTest.mouseClick(p.rows[i], Qt.LeftButton)
        self.assertEqual(picked, [2, 2, 0])
        self.assertTrue(p.isVisible())
        QTest.mouseClick(p.dismiss, Qt.LeftButton)
        self.assertFalse(p.isVisible())

    def test_drag_modifiers_and_keyboard_do_not_post(self):
        p = self.panel()
        picked = []
        p.selected.connect(picked.append)
        row = p.rows[0]
        self.assertEqual(row.focusPolicy(), Qt.NoFocus)
        QTest.mouseMove(row, QPoint(10, 10))
        QTest.mousePress(row, Qt.LeftButton, pos=QPoint(15, 14))
        QTest.mouseMove(row, QPoint(65, 14))
        QTest.mouseRelease(row, Qt.LeftButton, pos=QPoint(15, 14))
        QTest.mouseClick(row, Qt.RightButton)
        QTest.mouseClick(row, Qt.LeftButton, Qt.ShiftModifier)
        QTest.keyClick(row, Qt.Key_Space)
        QTest.keyClick(row, Qt.Key_Return)
        self.assertFalse(picked)
        QTest.mouseClick(row, Qt.LeftButton)
        self.assertEqual(picked, [0])

    def test_second_press_in_a_double_click_requires_its_own_release(self):
        p = self.panel()
        picked = []
        p.selected.connect(picked.append)
        row = p.rows[0]
        QTest.mouseClick(row, Qt.LeftButton)
        QTest.mouseDClick(row, Qt.LeftButton)
        self.assertEqual(picked, [0])
        QTest.mouseRelease(row, Qt.LeftButton)
        self.assertEqual(picked, [0, 0])
        QTest.mouseRelease(row, Qt.LeftButton)
        self.assertEqual(picked, [0, 0])

    def test_disabled_and_lost_visibility_consume_no_click(self):
        p = self.panel()
        picked = []
        p.selected.connect(picked.append)
        row = p.rows[1]
        p.setStatus('Waiting for a player', busy=True)
        QTest.mouseClick(row, Qt.LeftButton)
        QTest.mousePress(row, Qt.LeftButton)
        p.setStatus('Ready')
        QTest.mouseRelease(row, Qt.LeftButton)
        QTest.mousePress(row, Qt.LeftButton)
        p.setStatus('No player', busy=True)
        p.setStatus('Ready')
        QTest.mouseRelease(row, Qt.LeftButton)
        QTest.mousePress(row, Qt.LeftButton)
        p.hide()
        p.present()
        QTest.mouseRelease(row, Qt.LeftButton)
        self.assertFalse(picked)
        QTest.mouseClick(row, Qt.LeftButton)
        self.assertEqual(picked, [1])

    def test_scrollable_long_lines_and_position_on_small_negative_monitor(self):
        p = self.panel(('a' * 240, '等' * 80, '😀' * 60) * 4)
        bounds = QRect(-800, 100, 800, 520)
        p.fit(bounds)
        self.app.processEvents()
        self.assertLessEqual(p.height(), bounds.height())
        self.assertGreater(p.scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(p.scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreater(p.rows[0].height(), 60)
        for point in (bounds.topLeft() - QPoint(150, 80), bounds.bottomRight(), bounds.center()):
            self.assertTrue(bounds.contains(QRect(p.clamped(point, bounds), p.size())))
        p.scroll.ensureWidgetVisible(p.rows[-1])
        self.app.processEvents()
        self.assertTrue(p.rows[-1].visibleRegion().boundingRect().height() > 40)

    def test_dark_light_and_preview_across_languages(self):
        self.addCleanup(setTheme, qconfig.themeMode.value, save=False)
        for code in LOCALES:
            with self.translated(code):
                p = self.panel(preview=True)
                for theme in (Theme.LIGHT, Theme.DARK):
                    with self.subTest(code=code, theme=theme):
                        setTheme(theme, save=False)
                        self.app.processEvents()
                        img = p.grab().toImage()
                        self.assertEqual(img.pixelColor(10, 28).lightness() < 128, theme == Theme.DARK)
                        self.assertLessEqual(p.title.sizeHint().width(), p.title.width())
                        self.assertEqual(p.scroll.horizontalScrollBar().maximum(), 0)
                p.close()
