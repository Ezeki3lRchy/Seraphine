"""Exercise the real route card and linked screens without starting the League client."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import shiboken6
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QPushButton, QWidget

from app.view import game_info_interface as info
from app.view.jungle_card import JungleSection
from app.view.jungle_dialog import JungleDialog
from app.lol.jungle_routes import RouteHistory
from tests.layout_case import LayoutTestCase, LOCALES
from tests.test_jungle_routes import history, sample
from tests.test_premade_cards import player, team
from tests.test_jungle_loading import pastGame, timeline


NAMES = {64: 'Lee Sin', 5: 'Xin Zhao', 254: 'Vi'}


class JungleDialogTest(LayoutTestCase):
    def open(self, samples=None):
        card = JungleSection()
        card.setSamples(samples or history(), 0, NAMES, "Sera<3#NA1", True)
        card.resize(208, card.height())
        self.show(card)
        with patch('app.lol.tools.connector.getGameTimelineQuietly') as request:
            QTest.mouseClick(card, Qt.LeftButton, pos=QPoint(26, 44))
            self.app.processEvents()
            self.assertIsNotNone(card.dialog)
            self.assertTrue(card.dialog.isVisible())
            self.assertFalse(card.dialog.isModal())
            self.assertFalse(request.called)
        self.card = card
        self.d = card.dialog
        return self.d

    def test_card_and_report_say_when_the_champion_played_now_has_no_game(self):
        card = JungleSection()
        card.setSamples(history(), 11, NAMES | {11: 'Master Yi'}, 'Enemy', False)
        card.resize(info.COLUMN_MIN_WIDTH - 16, card.height())
        self.show(card)
        self.assertEqual((card.lines[1], card.compactScope),
                         ("No Master Yi · others: 2 games", "No Master Yi · others: 2"))
        self.assertIn("No routes of a past Master Yi jungle game were found", card.toolTip())
        card.click()
        d = card.dialog
        self.assertEqual(d.champions.currentText(), "No Master Yi · others: 2")
        d.champions.setCurrentIndex(d.champions.findData(254))
        self.assertEqual(d.champions.currentText(), "Vi · 1")
        # with a game on that champion the other side is shown instead, and nothing is missing
        card.setSamples(history(), 64, NAMES, 'Enemy', False)
        self.assertEqual(card.lines[1], "Lee Sin · 3 games")
        self.assertNotIn("were found", card.toolTip())
        card.click()
        self.assertEqual(card.dialog.champions.currentText(), "Lee Sin · 3")
        self.assertTrue(card.dialog.sides[True].isChecked())

    def test_five_real_columns_share_one_timeline_load_through_all_tabs(self):
        page = info.GameInfoInterface()
        page.setJungleSide("red")
        games = [dict(pastGame(101 + i), kills=4, deaths=1, assists=6, win=True,
                      durationSecs=1333, cs=166, scoreChecked=True, shortTime='12/25',
                      remake=False, icon='', name='Draft') for i in range(5)]
        lineup = team(*(dict(player(i, games if i == 2 else []), isPublic=True, isJungler=i == 2)
                        for i in range(1, 6)))
        self.show(page, 1440 - 250)
        fetch = AsyncMock(return_value=timeline(2, 7760, 4010))

        async def run():
            page.updateEnemySummoners(lineup)
            await asyncio.gather(*page._jungleTasks.values())
            page.enemyButton.click()
            self.app.processEvents()
            card = page.enemyView.items[2].jungleSection
            self.assertEqual(len(page.enemyView.items), 5)
            self.assertTrue(card.isVisible())
            self.assertGreaterEqual(card.width(), info.COLUMN_MIN_WIDTH - 18)
            self.assertEqual(page.enemyScrollArea.horizontalScrollBar().maximum(), 0)
            self.assertEqual(len(card.history.games), 5)
            self.assertFalse(page.grab().isNull())
            card.click()
            self.assertIsNotNone(card.dialog)
            for b in card.dialog.tabs:
                b.click()
                self.app.processEvents()
            page.updateJunglers(page.enemyView, [{'puuid': 'p2', 'selectedPosition': 'JUNGLE'}])
            self.assertEqual(fetch.await_count, 5)
            self.assertEqual(page._jungleTasks, {})
            page.clear()
            self.assertIsNone(card.dialog)

        with (patch.object(info.connector, 'getGameTimelineQuietly', fetch),
              patch.object(info.connector, 'manager', SimpleNamespace(champs=NAMES), create=True)):
            asyncio.run(run())

    def test_one_nonblocking_dialog_from_any_part_of_card_and_reopen_after_escape(self):
        d = self.open()
        self.assertEqual(d.history.current.gameId, 41)
        self.assertEqual(d.player.fullText, "Sera<3#NA1")
        self.card.click()
        self.assertIs(self.card.dialog, d)
        QTest.keyClick(d, Qt.Key_Escape)
        self.assertIsNone(self.card.dialog)
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(shiboken6.isValid(d))
        QTest.keyClick(self.card, Qt.Key_Return)
        self.assertIsNotNone(self.card.dialog)
        self.card.clear()
        self.assertIsNone(self.card.dialog)

    def test_hiding_the_owner_dismisses_only_the_dialog(self):
        owner = QWidget()
        owner.resize(800, 600)
        card = JungleSection(owner)
        card.setGeometry(10, 10, 208, 96)
        card.setSamples(history(), 0, NAMES, 'Player')
        self.show(owner)
        card.click()
        self.assertTrue(card.dialog.isVisible())
        owner.hide()
        self.app.processEvents()
        self.assertIsNone(card.dialog)
        self.assertTrue(card.history.games)
        owner.show()
        card.click()
        self.assertTrue(card.dialog.isVisible())
        card.dismiss()

    def test_pick_champion_camp_minute_and_game_with_arrow_keys(self):
        d = self.open()
        QTest.keyClick(d.openings.later, Qt.Key_Down)
        self.assertEqual(d.history.minute, 5)
        QTest.keyClick(d.champions, Qt.Key_Down)
        self.assertEqual(d.history.champion, 64)
        d.tabs[1].click()
        QTest.keyClick(d.games, Qt.Key_Down)
        self.assertEqual(d.history.current.number, 3)
        QTest.keyClick(d.camps, Qt.Key_Home)
        self.assertIsNone(d.history.camp)
        QTest.keyClick(d.champions, Qt.Key_Home)
        self.assertIsNone(d.history.champion)

    def test_map_to_game_log_and_back_uses_stable_numbers(self):
        d = self.open()
        h = d.history
        b = next(b for b in d.map.findChildren(QAbstractButton) if b.text() == '3')
        QTest.mouseClick(b, Qt.LeftButton)
        self.app.processEvents()
        self.assertEqual((d.tab, h.current.number, h.current.gameId), (d.SINGLE, 3, 35))
        self.assertEqual(d.games.currentData(), 3)
        self.assertEqual(d.minute.value(), 3)
        # Clicking a numbered pin now chooses a minute, not another game.
        b = next(b for b in d.map.findChildren(QAbstractButton) if b.text() == '2')
        QTest.keyClick(b, Qt.Key_Return)
        self.assertEqual((d.minute.value(), h.current.number), (2, 3))
        d.next.click()
        self.assertEqual(d.minute.value(), 3)
        d.minute.setValue(14)
        self.assertFalse(d.next.isEnabled())
        self.assertEqual(d.phase, 2)
        d.log.periods[0].click()
        self.assertEqual(d.minute.value(), 1)
        self.assertFalse(d.back.isEnabled())
        d.games.setCurrentIndex(d.games.findData(4))
        d.minute.setValue(4)
        self.assertEqual(d._selected.area, 'missing')
        self.assertEqual(h.current.gameId, 30)
        self.assertTrue(d.log.rows[-1].isChecked())
        self.assertFalse(any(b.isVisible() and b.text() == '4' for b in d.map.findChildren(QAbstractButton)))
        d.tabs[d.OPENING].click()
        self.assertEqual(h.minute, 3)
        self.assertEqual(h.current.number, 4)

    def test_position_to_resources_and_back_to_exact_event(self):
        d = self.open()
        d.openings.zoneButtons['top'].click()
        self.assertEqual([g.number for g in d.history.games], [1, 2, 5])
        d.tabs[d.TEMPO].click()
        self.app.processEvents()
        self.assertIn('2/3', d.note.text())
        self.assertEqual([r.game.number for r in d.tempo._rows], [1, 2, 5])
        self.assertEqual(d.tempo._dragon.text(), '6:50 · 3 games')
        d.tempo._rows[1].click()
        self.assertEqual(d.history.current.number, 2)
        d.tempo._rows[0].click()
        b = next(b for b in d.tempo._details if '6:14' in b.text())
        b.click()
        self.assertEqual((d.tab, d.phase), (d.SINGLE, 1))
        self.assertEqual((d._selected.kind, d._selected.seconds), ('dragon', 374))
        self.assertTrue(d.area.isVisible())
        self.assertEqual(d.games.count(), 3)
        d.back.click()
        self.assertEqual((d._selected.kind, d._selected.seconds), ('position', 360))
        d.area.click()
        self.assertEqual(d.games.count(), 5)
        d.camps.setCurrentIndex(d.camps.findData(None))
        self.assertEqual(d.games.count(), 7)
        d.sides[False].click()
        self.assertEqual(d.games.count(), 2)
        d.champions.setCurrentIndex(d.champions.findData(5))
        self.assertEqual(d.history.current.number, 9)
        self.assertEqual(d.history.camp, 'unknown')
        self.assertEqual(d.games.count(), 1)
        self.assertIn('Small sample', d.count.text())
        self.assertEqual(d._selected.area, 'missing')
        self.assertIsNone(self.card.history.area)
        self.assertEqual(len(self.card.history.games), 5)

    def test_sample_and_fights_in_same_second_remain_separately_selectable(self):
        d = self.open([sample(fights=[(180, (1500, 13000), True), (180, (12000, 2000), False)])])
        d.openings.review.click()
        entries = [(i, e.kind) for i, e in enumerate(d.entries) if e.seconds == 180]
        self.assertEqual([k for _, k in entries], ['position', 'assist', 'kill'])
        for index, kind in entries:
            d.log.rows[index].click()
            self.assertEqual(d._selected.kind, kind)
            self.assertEqual([i for i, b in enumerate(d.log.rows) if b.isChecked()], [index])
        self.assertFalse(d.sides[False].isEnabled())

    def test_later_positions_change_cohort_without_changing_champion(self):
        d = self.open()
        d.champions.setCurrentIndex(d.champions.findData(64))
        d.openings.zoneButtons['top'].click()
        self.assertEqual(len(d.history.games), 2)
        d.openings.later.setCurrentIndex(d.openings.later.findData(9))
        self.assertIsNone(d.history.area)
        self.assertEqual((d.history.minute, d.history.champion), (9, 64))
        self.assertEqual(len(d.history.games), 3)
        d.openings.timeButtons[4].click()
        self.assertEqual(d.openings.later.currentIndex(), -1)
        self.assertEqual(d.history.minute, 4)
        d.openings.review.click()
        self.assertEqual(d.minute.value(), 4)

    def test_narrow_objectives_tab_inside_the_styled_dialog(self):
        d = self.open([sample(gameId=i, objectives=[(322, 'DRAGON', True)]) for i in range(1, 12)])
        d.tabs[d.TEMPO].click()
        margins = d.layout().contentsMargins()
        d.resize(690 + margins.left() + margins.right(), 630)
        self.app.processEvents()
        self.assertEqual(d.tempo.width(), 690)
        self.assertEqual(d.tempo._scroll.horizontalScrollBar().maximum(), 0)
        legend = d.tempo._legend
        self.assertGreaterEqual(legend.height(), legend.heightForWidth(legend.width()))
        self.assertFalse(d.tempo.grab().isNull())

    def test_five_locales_fit_the_minimum_game_window_with_long_names(self):
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                d = JungleDialog(RouteHistory(history(), 0, True), {64: 'W'*66}, 'Player_'*18)
                d.resize(844, 630)
                d.setAttribute(Qt.WA_DeleteOnClose, False)
                self.show(d)
                for tab in (0, 1, 2):
                    d.tabs[tab].click()
                    self.app.processEvents()
                    self.assertLessEqual(d.width(), 860)
                    self.assertLessEqual(d.height(), 660)
                    self.assertFalse(d.grab().isNull())
                    if tab == 0:
                        self.assertEqual(d.openings.zones.horizontalScrollBar().maximum(), 0)
                        self.assertEqual(d.openings.camps.horizontalScrollBar().maximum(), 0)
                    if tab == 1:
                        self.assertEqual(d.log.scroll.horizontalScrollBar().maximum(), 0)
                    for w in d.findChildren(QPushButton):
                        if w.isVisible() and w.objectName().startswith('route'):
                            self.assertTrue(d.rect().contains(w.mapTo(d, w.rect().center())), w.text())
                d.close()
