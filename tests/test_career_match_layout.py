"""Career and Saved players on a page narrower than the smallest window gives them."""
from itertools import combinations
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from app.common.signals import signalBus
from app.common.style_sheet import StyleSheet
from app.components.career_widgets import CareerGameRow, RecentSummaryCard
from app.components.design_tokens import textFont
from app.components.match_detail_widgets import TABLE_MIN_W
from app.lol import saved_players
from app.view.career_interface import CareerInterface, TeammatesFlyOut
from app.view.saved_players_interface import SavedPlayersInterface
from app.view.search_interface import SummonerInfoBar
from tests.layout_case import PAGE_WIDTH, LayoutTestCase

ICON = 'app/resource/images/champion-0.png'


class CareerLayoutTest(LayoutTestCase):
    def test_late_roster_never_covers_items_or_stats(self):
        game = dict(gameId=1, queueId=420, name='Ranked Solo/Duo', win=True,
                    championIcon=ICON, spell1Icon=ICON, spell2Icon=ICON, champLevel=18,
                    itemIcons=[ICON] * 7, itemIds=list(range(1, 8)), durationSecs=1800,
                    timeStamp=1, kills=19, deaths=12, assists=22, kp=1.0, cs=300, gold=15555,
                    laning={'mine': 61, 'theirs': 39},
                    avgRank={'tier': 'GRANDMASTER', 'division': '', 'source': 'opgg'})
        row = CareerGameRow(game, '0')
        row.resize(PAGE_WIDTH - 65, row.HEIGHT)
        self.show(row)
        self.assertFalse(row.playerRects)
        game.update(scoreRank=1, scorePlayers=10, opScore=9.7, badge='MVP',
                    participants=[dict(name='W' * 16, puuid=str(i), teamId=100 if i < 5 else 200,
                                       championIcon=ICON) for i in range(10)])
        row.refreshDetail()
        for width in (TABLE_MIN_W, PAGE_WIDTH - 65, 975, 1033, 1034, 1040, 1275, PAGE_WIDTH - 65):
            with self.subTest(width=width):
                row.resize(width, row.HEIGHT)
                row.grab()
                self.assertEqual(len(row.playerRects), 10)
                self.assertEqual(len(row.itemRects), 7)
                self.assertFalse(row.scoreRect.isEmpty())
                self.assertTrue(all(r.width() > 22 for r, _ in row.playerRects))
                cells = [rect for rect, _ in row.itemRects + row.playerRects] + [row.scoreRect]
                for rect in cells:
                    self.assertTrue(row.rect().contains(rect), rect)
                    self.assertFalse(rect.intersects(row.expandRect()), rect)
                    for stats in (row.statsRect, row.laningRect, row.avgRankRect):
                        self.assertFalse(rect.intersects(stats), (rect, stats))
                for a, b in combinations(cells, 2):
                    self.assertFalse(a.intersects(b), (a, b))

    def test_the_button_at_the_right_end_opens_the_match(self):
        game = dict(gameId=7, queueId=420, name='Ranked Solo/Duo', win=True, championIcon=ICON,
                    spell1Icon=ICON, spell2Icon=ICON, champLevel=18, itemIcons=[ICON] * 7,
                    durationSecs=1800, timeStamp=1, kills=1, deaths=1, assists=1)
        row = CareerGameRow(game, '0')
        self.show(row, 965)
        button = row.expandRect()
        self.assertEqual((button.width(), button.height()), (40, row.height()))
        self.assertEqual(button.right(), row.rect().right())
        QTest.mouseMove(row, button.center())
        self.app.processEvents()
        self.assertTrue(row.expandHover)
        self.assertEqual(row.cursor().shape(), Qt.PointingHandCursor)
        opened = []
        signalBus.careerGameBarClicked.connect(opened.append)
        self.addCleanup(signalBus.careerGameBarClicked.disconnect, opened.append)
        QTest.mouseClick(row, Qt.LeftButton, pos=button.center())
        self.assertEqual(opened, ['7'])
        QTest.mouseMove(row, QPoint(300, 50))
        self.app.processEvents()
        self.assertFalse(row.expandHover)
        self.assertEqual(row.cursor().shape(), Qt.ArrowCursor)
        QTest.mouseMove(row, button.center())
        self.app.processEvents()
        before = row.grab().toImage()
        self.app.sendEvent(row, QEvent(QEvent.Leave))
        self.assertFalse(row.expandHover)
        self.assertNotEqual(row.grab().toImage(), before)

    def test_activity_reserves_space_for_translated_half_day_labels(self):
        self.enterContext(self.translated("fr_FR"))
        card = RecentSummaryCard()
        card.resize(PAGE_WIDTH - 65, card.HEIGHT)
        card.updateGames([])
        self.show(card)
        card.grab()
        self.assertEqual(len(card.hourRects), 24)
        label = card.tr('PM')
        self.assertNotEqual(label, 'PM')
        self.assertGreater(card.hourRects[12][0].left(), 132 + QFontMetrics(textFont(12)).horizontalAdvance(label))
        self.assertTrue(card.rect().contains(card.dayRects[-1][0]))

    def test_long_private_name_fits_without_shortening_copied_id(self):
        page = CareerInterface()
        page.resize(PAGE_WIDTH, 778)
        name = 'W' * 16
        page.name.setText(name + '🔒')
        page.showTagLine = True
        page.tagLineLabel.setText('# NA1')
        page.setLoadingPageEnabled(False)
        self.show(page)
        self.assertLessEqual(page.width(), PAGE_WIDTH)
        self.assertIn(name, page.name.toolTip())
        self.assertEqual(page.getSummonerName(), name + '#NA1')

    def test_arena_player_name_and_lock_stay_on_one_line(self):
        player = dict(championIcon=ICON, summonerName='W' * 16, isPublic=False,
                      isCurrent=False, puuid='player', champLevel=18, rankInfo=False,
                      spell1Icon=ICON, spell2Icon=ICON, itemIcons=[ICON] * 7,
                      kills=12, deaths=5, assists=19, cs=123, gold=10000, demage=19000)
        row = SummonerInfoBar(player)
        StyleSheet.CAREER_INTERFACE.apply(row)
        row.resize(PAGE_WIDTH - 65, row.height())
        self.show(row)
        self.assertLessEqual(row.width(), PAGE_WIDTH - 65)
        self.assertFalse(row.summonerName.wordWrap())
        self.assertTrue(QLabel.text(row.summonerName).endswith('🔒'))
        self.assertIn(player['summonerName'], row.summonerName.toolTip())

    def test_recent_teammate_name_leaves_room_for_total(self):
        view = TeammatesFlyOut()
        StyleSheet.CAREER_INTERFACE.apply(view)
        player = dict(name='W' * 16, tagLine='NA1', total=20, wins=11, losses=9,
                      icon=ICON, puuid='test')
        view.updateSummoners({'summoners': [player]})
        view.setLoadingPageEnabled(False)
        self.show(view)
        row = view.infopageVBoxLayout.itemAt(0).widget()
        self.assertLess(row.name.geometry().right(), row.totalTitle.x())
        self.assertIn(player['name'] + '#NA1', row.name.toolTip())

    def test_long_saved_player_and_note_do_not_hide_other_rows_actions(self):
        entry = dict(name='W' * 16 + '#NA123', note='W' * saved_players.MAX_NOTE,
                     puuid='long', unreachable=True)
        other = dict(name='B#NA1', puuid='short')
        with patch.object(saved_players, 'entries', return_value=[entry, other]):
            page = SavedPlayersInterface()
            page.resize(PAGE_WIDTH, 440)
            self.show(page)
            for width in (PAGE_WIDTH, 1400, PAGE_WIDTH):
                page.resize(width, 440)
                self.app.processEvents()
                viewport = page.scrollArea.viewport()
                self.assertEqual(page.scrollWidget.width(), viewport.width())
                for row in page.rows():
                    end = row.removeButton.mapTo(viewport, QPoint(row.removeButton.width(), 0))
                    self.assertLessEqual(end.x(), viewport.width())
                    self.assertLess(row.nameLabel.geometry().right(), row.noteButton.x())
            page.rows()[0].noteButton.click()
            self.assertEqual(page.rows()[0].noteEdit.text(), entry['note'])
            page.rows()[0].commitNote()
