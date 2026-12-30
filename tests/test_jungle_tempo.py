"""Offscreen interaction and paint checks for the resource tempo tab."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from app.lol.jungle_routes import RouteHistory
from app.view.jungle_tempo import JungleTempo
from tests.layout_case import LayoutTestCase
from tests.test_jungle_routes import history, sample


class JungleTempoTest(LayoutTestCase):
    def setUp(self):
        self.history = RouteHistory(history(), blue=True)
        self.names = {64: "Lee Sin", 254: "Vi", 5: "Xin Zhao"}
        self.tab = JungleTempo()
        self.addCleanup(self.tab.deleteLater)
        self.addCleanup(self.tab.close)
        self.refresh()

    def refresh(self):
        self.tab.setHistory(self.history, self.names)

    def test_compares_only_the_selected_group_and_keeps_global_numbers(self):
        self.assertEqual([row.game.number for row in self.tab._rows], [1, 2, 3, 4, 5])
        self.history.pickArea('top')
        self.refresh()
        self.assertEqual([row.game.number for row in self.tab._rows], [1, 2, 5])
        self.assertIn("Dragon · 2 games", self.tab._counts.text().replace("\u00a0", " "))
        self.assertIn("Grubs · 1 game", self.tab._counts.text().replace("\u00a0", " "))
        self.assertEqual(self.tab._dragon.text(), "6:50 · 3 games")
        self.assertEqual(self.tab._grubs.text(), "8:31 · 2 games")

    def test_rows_emit_global_number_and_preserve_focus_on_refresh(self):
        self.history.pickArea('top')
        self.refresh()
        picks = []

        def pick(number):
            picks.append(number)
            self.history.pickGame(number)
            self.refresh()

        self.tab.gamePicked.connect(pick)
        self.tab.resize(730, 400)
        self.tab.show()
        self.app.processEvents()
        row = self.tab._rows[2]
        row.setFocus()
        QTest.keyClick(row, Qt.Key_Return)
        self.assertEqual(picks, [5])
        self.assertIs(row, self.tab._rows[2])
        self.assertTrue(row.hasFocus())
        self.assertTrue(row.isChecked())
        self.assertFalse(self.tab._rows[0].isChecked())
        self.assertTrue(self.tab._match.text().startswith("#5"))
        QTest.mouseClick(self.tab._rows[0], Qt.LeftButton)
        self.assertEqual(picks, [5, 1])
        self.assertTrue(self.tab._rows[0].isChecked())

    def test_receives_the_original_event_and_keeps_later_times_visible(self):
        self.history.pickGame(1)
        self.refresh()
        emitted = []
        self.tab.eventPicked.connect(emitted.append)
        events = self.history.current.milestones()
        self.assertEqual([e.kind for e in events], ['assist', 'dragon', 'grub', 'herald', 'baron'])
        early = [item for item in self.tab._details if isinstance(item, QPushButton)]
        late = [item.text() for item in self.tab._details if not isinstance(item, QPushButton)]
        self.assertEqual(len(early), 3)
        early[1].click()
        self.assertIs(emitted[0], events[1])
        self.assertIn("6:14", early[1].accessibleName())
        self.assertTrue(any("16:00" in s for s in late))
        self.assertTrue(any("24:17" in s for s in late))

    def test_missing_resources_have_no_time_and_can_open_the_route(self):
        self.history = RouteHistory([sample()], blue=True)
        self.refresh()
        self.assertEqual(self.tab._dragon.text(), "No record")
        self.assertEqual(self.tab._grubs.text(), "No record")
        self.assertEqual(self.tab._rows[0].accessibleDescription(), "No record")
        called = []
        self.tab.routePicked.connect(lambda: called.append(True))
        self.tab._route.click()
        self.assertEqual(called, [True])

    def test_wide_legend_can_wrap_in_a_narrow_tab(self):
        # Reproduce the wide fallback metrics of the offscreen Windows runner
        # on hosts where the default font fits on a single line.
        font = QFont(self.tab.font())
        font.setPixelSize(16)
        font.setLetterSpacing(QFont.AbsoluteSpacing, 5)
        self.tab.setFont(font)
        self.tab.resize(690, 400)
        self.tab.show()
        self.app.processEvents()
        self.assertEqual(self.tab.width(), 690)
        self.assertEqual(self.tab.height(), 400)
        legend = self.tab._legend
        self.assertGreaterEqual(legend.height(), legend.heightForWidth(legend.width()))
        for key in ("First&nbsp;takedown", "Dragon", "Grubs", "Herald", "Baron"):
            self.assertIn(key, legend.text())
        self.assertEqual(self.tab._scroll.horizontalScrollBar().maximum(), 0)
        self.assertFalse(self.tab.grab().isNull())

    def test_narrow_render_and_scroll_to_many_public_matches(self):
        self.history = RouteHistory([sample(gameId=i, objectives=[(322, 'DRAGON', True)])
                                     for i in range(1, 12)], blue=True)
        self.refresh()
        self.tab.resize(690, 348)
        self.tab.show()
        self.app.processEvents()
        self.assertEqual(self.tab.width(), 690)
        self.assertEqual(self.tab.height(), 348)
        self.assertGreater(self.tab._scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(self.tab._scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(self.tab._axis.rowWidth, self.tab._rows[-1].width())
        axisTop = self.tab._axis.y()
        self.assertFalse(self.tab.grab().isNull())
        self.history.pickGame(11)
        self.refresh()
        self.assertGreater(self.tab._scroll.verticalScrollBar().value(), 0)
        self.assertTrue(self.tab._rows[-1].isChecked())
        self.assertEqual(self.tab._axis.y(), axisTop)
