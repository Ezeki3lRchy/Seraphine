"""The fixed window sizes: which one a screen gets, what is saved, and the settings card."""
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QVBoxLayout, QWidget

from app.common.config import Config, cfg
from app.common.window_size import DEFAULT_WINDOW_SIZE, WINDOW_SIZES, fittingSize
from app.components.setting_cards import WindowSizeSettingCard
from app.components.window_fitter import WindowFitter
from tests.layout_case import LOCALES, LayoutTestCase

SMALLEST, MEDIUM, LARGE, LARGEST = WINDOW_SIZES
BIG = QRect(0, 0, 2560, 1392)


class Window(QWidget):
    """without a frame, like the main window, on a screen with the given available area"""

    def __init__(self, area):
        super().__init__(None, Qt.FramelessWindowHint)
        self.area = area

    def screen(self):
        return Mock(availableGeometry=lambda: QRect(self.area))


class WindowSizeTest(LayoutTestCase):
    def test_every_size_is_16_9_and_the_default_is_one_of_them(self):
        for size in WINDOW_SIZES:
            self.assertEqual(size.width() * 9, size.height() * 16)
        self.assertIn(DEFAULT_WINDOW_SIZE, WINDOW_SIZES)
        self.assertEqual(sorted(WINDOW_SIZES, key=QSize.width), list(WINDOW_SIZES))

    def test_a_screen_gets_the_wanted_size_or_the_largest_smaller_one_it_holds(self):
        for area, wanted, given in (
                (QSize(2560, 1392), LARGEST, LARGEST), (QSize(2560, 1392), SMALLEST, SMALLEST),
                (QSize(1920, 1080), LARGEST, LARGEST), (QSize(1920, 1032), LARGEST, LARGE),
                (QSize(1536, 816), LARGEST, MEDIUM), (QSize(1366, 728), MEDIUM, SMALLEST),
                (QSize(1280, 672), LARGE, QSize(1280, 672)), (QSize(1024, 728), MEDIUM, QSize(1024, 720))):
            with self.subTest(area=area, wanted=wanted):
                self.assertEqual(fittingSize(wanted, area), given)

    def test_saved_sizes(self):
        item = Config.windowSize
        self.addCleanup(setattr, item, 'value', item.value)
        for size in WINDOW_SIZES:
            item.value = size
            saved = item.serialize()
            # the format of the versions before: an older Seraphine still reads the file
            self.assertEqual(saved, f"{size.width()}, {size.height()}")
            item.value = DEFAULT_WINDOW_SIZE
            item.deserializeFrom(saved)
            self.assertEqual(item.value, size)
        item.deserializeFrom("1134, 826")
        self.assertEqual(item.value, DEFAULT_WINDOW_SIZE)

    def choose(self, size):
        self.addCleanup(cfg.set, cfg.windowSize, cfg.get(cfg.windowSize), save=False)
        cfg.set(cfg.windowSize, size, save=False)

    def window(self, area, size=DEFAULT_WINDOW_SIZE):
        window = Window(area)
        window.setFixedSize(size)
        window.move(area.topLeft())
        window.card = WindowSizeSettingCard("Window size", "")
        QVBoxLayout(window).addWidget(window.card)
        self.enterContext(patch.object(window.card, 'window', return_value=window))
        self.show(window)
        window.fitter = WindowFitter(window, window.card)
        return window

    def pick(self, window, index):
        # what a click on an entry of the drop-down menu calls
        window.card.comboBox._onItemClicked(index)

    def test_the_card_shows_the_window_and_greys_out_what_the_screen_cannot_hold(self):
        saved = cfg.get(cfg.windowSize)
        for area, size, enabled in ((QSize(1920, 1032), LARGE, [True, True, True, False]),
                                    (QSize(1280, 672), QSize(1280, 672), [True, False, False, False])):
            with self.subTest(area=area):
                box = self.window(QRect(0, 0, area.width(), area.height()), size).card.comboBox
                self.assertEqual([item.isEnabled for item in box.items], enabled)
                self.assertEqual(box.currentText(), "1600 × 900" if size == LARGE else "1280 × 720")
                self.assertEqual(cfg.get(cfg.windowSize), saved)

    def test_a_size_picked_on_the_card_is_saved_and_applied_at_once(self):
        self.choose(MEDIUM)
        window = self.window(BIG)
        self.pick(window, 2)
        self.assertEqual(cfg.get(cfg.windowSize), LARGE)
        self.assertEqual(window.size(), LARGE)

    def test_the_saved_size_can_be_picked_where_the_window_has_a_smaller_one(self):
        self.choose(LARGEST)
        window = self.window(QRect(0, 0, 1920, 1032), LARGE)
        self.assertEqual(window.card.comboBox.currentText(), "1600 × 900")
        window.area = BIG
        window.card.refresh()
        self.pick(window, 3)
        self.assertEqual(window.size(), LARGEST)
        self.assertEqual(window.card.comboBox.currentText(), "1920 × 1080")

    def test_the_size_that_a_small_screen_shows_can_be_picked_for_good(self):
        self.choose(LARGEST)
        window = self.window(QRect(0, 0, 1366, 728), SMALLEST)
        self.pick(window, 0)
        self.assertEqual(cfg.get(cfg.windowSize), SMALLEST)
        window.area = BIG
        window.fitter.fit()
        self.assertEqual(window.size(), SMALLEST)

    def test_a_new_size_keeps_the_centre_and_stays_on_the_screen(self):
        area = QRect(100, 40, 1920, 1040)
        for start, size, expected in (
                (QRect(400, 200, 1280, 720), MEDIUM, QRect(320, 155, 1440, 810)),
                (QRect(740, 360, 1280, 720), LARGE, QRect(420, 180, 1600, 900)),
                (QRect(100, 40, 1280, 720), MEDIUM, QRect(100, 40, 1440, 810)),
                (QRect(100, 40, 1280, 720), LARGEST, QRect(100, 40, 1600, 900))):
            with self.subTest(start=start, size=size):
                self.choose(size)
                window = self.window(area, start.size())
                window.move(start.topLeft())
                window.fitter.fit()
                self.assertEqual(window.geometry(), expected)
                self.assertTrue(area.contains(window.geometry()))

    def test_another_screen_gets_a_size_that_fits_once_the_window_rests(self):
        self.choose(LARGE)
        window = self.window(BIG, LARGE)
        window.move(300, 200)
        self.app.processEvents()
        timer = window.fitter.restTimer
        self.assertFalse(timer.isActive())  # an ordinary move changes nothing
        timer.setInterval(5000)
        timer.setTimerType(Qt.PreciseTimer)  # a coarse one rounds the waits below
        for area, size, enabled in ((QRect(0, 0, 1280, 672), QSize(1280, 672), [True, False, False, False]),
                                    (QRect(0, 0, 1536, 816), MEDIUM, [True, True, False, False]),
                                    (BIG, LARGE, [True, True, True, True])):
            with self.subTest(area=area):
                window.area = area
                handle = window.windowHandle()
                if area == BIG:
                    handle.screen().availableGeometryChanged.emit(area)
                else:
                    handle.screenChanged.emit(handle.screen())
                self.assertTrue(timer.isActive())
                self.assertNotEqual(window.size(), size)  # not in the middle of the drag
                for x, y in ((10, 0), (0, 10)):
                    QTest.qWait(30)
                    waited = timer.remainingTime()
                    window.move(window.x() + x, window.y() + y)
                    self.app.processEvents()
                    self.assertGreater(timer.remainingTime(), waited)  # the drag goes on: wait again
                timer.stop()
                timer.timeout.emit()
                self.assertEqual(window.size(), size)
                self.assertTrue(area.contains(window.geometry()))
                self.assertEqual([item.isEnabled for item in window.card.comboBox.items], enabled)
                self.assertEqual(cfg.get(cfg.windowSize), LARGE)

    def test_a_window_that_fits_stays_where_it_is(self):
        self.choose(MEDIUM)
        window = self.window(BIG)
        window.move(-200, 30)
        window.fitter.fit()
        self.assertEqual(window.pos(), QPoint(-200, 30))

    def test_the_texts_are_translated(self):
        from app.view.setting_interface import SettingInterface
        for code in LOCALES[1:]:
            with self.subTest(language=code), self.translated(code):
                page = SettingInterface()
                self.addCleanup(page.deleteLater)
                page.tabs.setCurrentItem('appearance')
                card = page.windowSizeCard
                self.assertNotEqual(card.titleLabel.text(), "Window size")
                self.assertNotIn("Every size", card.contentLabel.text())
