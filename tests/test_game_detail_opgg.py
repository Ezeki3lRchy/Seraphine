"""The match detail of a game shown from OP.GG, the widgets it is built from, and the star
button's rule for a player that cannot be saved without the client.

No test makes a network request and none needs a client: see tests/test_career_opgg.py for
the fakes (OP.GG answers from fixtures, a connector that raises on any data request).
"""
import math
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QFontMetricsF, QHelpEvent
from PySide6.QtWidgets import QApplication

from app.components import career_widgets, match_detail_widgets
from app.components.save_star_button import SaveStarButton
from app.lol import opgg_source, saved_players, tools
from app.lol.opgg_source import OpggError
from app.view import search_interface
from tests.test_career_opgg import OpggPageCase
from tests.test_opgg_source import (NAME, PLAYER, REGION, SECOND, SOLO, SOLO_ID, TAG, changed,
                                    fixtureText)
from tests.test_search_offline import run


class DetailCase(OpggPageCase):

    def setUp(self):
        super().setUp()
        self.connector.adoptStaticManager()
        self.ranks = self.patch(search_interface, 'fillDetailRanks', mock.AsyncMock())
        self.build = self.patch(search_interface, 'loadGameBuildData', mock.AsyncMock())
        self.view = search_interface.GameDetailView()
        self.addCleanup(self.view.deleteLater)

    def listed(self):
        """the fixture player's games are listed, as after the Career page loaded them"""
        return run(opgg_source.fetchPlayer(REGION, NAME, TAG))

    def players(self):
        return [row for table in (self.view.detailTeam1, self.view.detailTeam2)
                for row in table.rows]

    def drawn(self, widget, module):
        """the texts `widget` paints through `module`.drawText"""
        texts = []
        real = module.drawText

        def spy(painter, rect, text, *args, **kwargs):
            texts.append(text)
            return real(painter, rect, text, *args, **kwargs)

        with mock.patch.object(module, 'drawText', spy):
            widget.resize(900, widget.height())
            widget.grab()
        return texts

    def scoreTip(self, row):
        row.resize(900, row.height())
        row.grab()
        shown = []
        tip = mock.Mock(showText=lambda pos, text, *args: shown.append(text))
        with mock.patch.object(match_detail_widgets, 'RichToolTip', tip):
            point = row.scoreRect.center()
            point = QPoint(int(point.x()), int(point.y()))
            QApplication.sendEvent(row, QHelpEvent(QEvent.ToolTip, point, row.mapToGlobal(point)))
        return shown


class OpggGameTest(DetailCase):

    def test_the_full_game_comes_from_opgg_with_its_ten_scores(self):
        self.listed()
        run(self.view.loadMatch(SOLO, PLAYER))
        view = self.view

        self.assertTrue(view.fromOpgg)
        self.assertEqual(self.opgg.tools().count(opgg_source.DETAIL_TOOL), 1)
        self.assertEqual(view.game['gameId'], SOLO)
        rows = self.players()
        self.assertEqual(len(rows), 10)
        self.assertEqual([row.s['score'] for row in rows],
                         [3.77, 4.79, 3.29, 3.04, 4.36, 5.21, 7.65, 8.89, 7.87, 7.55])
        self.assertEqual([row.s['opScore'] for row in rows],
                         [3.8, 4.8, 3.3, 3.0, 4.4, 5.2, 7.7, 8.9, 7.9, 7.5])
        self.assertEqual([row.s['scoreRank'] for row in rows], [8, 6, 9, 10, 7, 5, 3, 1, 2, 4])
        self.assertEqual({row.s['source'] for row in rows}, {'opgg'})

        # no rank of the ten players, no client game, no model score, no build data
        self.ranks.assert_not_called()
        self.build.assert_not_called()
        self.assertNoClientRequest()

        # the scoreboard alone: no Build and Graphs tabs, no game id, nothing to copy
        self.assertTrue(view.modeBar.isHidden())
        self.assertFalse(view.detailTeam1.isHidden())
        self.assertFalse(view.detailTeam2.isHidden())
        self.assertTrue(view.buildView.isHidden())
        self.assertTrue(view.graphView.isHidden())
        self.assertTrue(view.titleBar.copyGameIdButton.isHidden())
        texts = self.drawn(view.titleBar, search_interface)
        self.assertNotIn("Game ID", texts)
        self.assertNotIn(SOLO, texts)

    def test_the_score_tooltip_names_opgg_alone(self):
        self.listed()
        run(self.view.loadMatch(SOLO, PLAYER))
        best = self.players()[7]
        self.assertEqual(self.scoreTip(best), ["OP.GG score: 8.9  (#1)"])

    def test_the_wards_column_shows_control_wards_and_wards_placed(self):
        self.listed()
        run(self.view.loadMatch(SOLO, PLAYER))
        support = self.players()[9]
        self.assertEqual((support.s['controlWards'], support.s['wardsPlaced']), (10, 38))
        texts = self.drawn(support, match_detail_widgets)
        self.assertIn("10", texts)
        self.assertIn("38", texts)
        self.assertFalse([text for text in texts if " / " in text and text.startswith("38")])

    def test_a_game_that_was_not_listed_raises_and_the_bar_names_opgg(self):
        self.listed()
        self.opgg.failure[opgg_source.DETAIL_TOOL] = 500
        with self.assertRaises(OpggError):
            run(self.view.loadMatch(SECOND, PLAYER))
        self.view.updateGame(None)
        self.assertEqual(self.bar(bars=self.detailBars), (
            "Get game infomation failed", "Could not load this game from OP.GG."))
        self.assertNoClientRequest()

    def test_scores_that_do_not_cover_the_game_are_not_replaced_by_the_formula(self):
        self.listed()
        fetchDetail = opgg_source.fetchDetail

        async def partly(gameId, viewerId):
            raw = await fetchDetail(gameId, viewerId)
            raw['opggScores'] = {1: 5.0}
            return raw

        self.patch(opgg_source, 'fetchDetail', partly)
        run(self.view.loadMatch(SOLO, PLAYER))
        for row in self.players():
            self.assertEqual((row.s['score'], row.s['opScore'], row.s['scoreRank'], row.s['badge']),
                             (None, None, None, None))
        self.assertEqual(self.scoreTip(self.players()[0]), [])

    def test_a_game_of_a_known_mode_keeps_the_name_of_its_mode(self):
        self.listed()
        run(self.view.loadMatch(SOLO, PLAYER))
        self.assertEqual(self.view.titleBar.game['modeName'], "Ranked Solo/Duo")

    def test_a_game_of_an_unknown_mode_is_titled_other_mode(self):
        # OP.GG names a game type Seraphine does not know
        self.opgg.details[SOLO_ID] = changed(
            fixtureText("opgg_detail.txt"),
            ('"SUMMONERS_RIFT","SOLORANKED"', '"SUMMONERS_RIFT","SOMETHING_NEW"'))
        self.listed()
        run(self.view.loadMatch(SOLO, PLAYER))
        # the words the game's row shows, on the game the title bar draws
        self.assertEqual(self.view.game['modeName'], "Other mode")
        self.assertIs(self.view.titleBar.game, self.view.game)
        self.assertEqual(len(self.players()), 10)


class TagTest(DetailCase):
    """the #tag after a player's name on the scoreboard, in the scoreboard's own font"""

    def tagDrawn(self, row, tag):
        """(the text drawn for the tag, the width of its box, its font) of `row` with `tag`"""
        row.s['tagLine'] = tag
        row._cacheKey = None
        calls = []
        real = match_detail_widgets.drawText

        def spy(painter, rect, text, font, *args, **kwargs):
            calls.append((text, rect.width(), font))
            return real(painter, rect, text, font, *args, **kwargs)

        with mock.patch.object(match_detail_widgets, 'drawText', spy):
            row.resize(900, row.height())
            row.grab()
        (text, width, font), = [call for call in calls if call[0].startswith('#')]
        return text, width, font

    def test_a_short_tag_is_drawn_whole_in_a_box_as_wide_as_its_text(self):
        """the box is the tag's real width rounded up to the next whole pixel, at most 56"""
        self.listed()
        run(self.view.loadMatch(SOLO, PLAYER))
        row = self.players()[0]
        whole = []
        for tag in ('NA1', 'NA2', 'EUW', 'KR1', 'LoL', 'TEST', '00000', 'FURRY'):
            with self.subTest(tag=tag):
                text, width, font = self.tagDrawn(row, tag)
                real = QFontMetricsF(font).horizontalAdvance('#' + tag)
                if math.ceil(real) > 56:
                    # the fonts of this platform make the tag wider than the limit
                    self.assertEqual(width, 56)
                    self.assertTrue(text.startswith('#') and text.endswith('\u2026'), text)
                    continue
                self.assertEqual(text, '#' + tag)
                self.assertEqual(width, math.ceil(real))
                whole.append(tag)
        # the shortest tags fit the limit with any font the tests run with
        self.assertIn('NA1', whole)

    def test_a_tag_wider_than_the_limit_is_still_cut(self):
        self.listed()
        run(self.view.loadMatch(SOLO, PLAYER))
        text, width, font = self.tagDrawn(self.players()[0], 'W' * 12)
        self.assertGreater(QFontMetricsF(font).horizontalAdvance('#' + 'W' * 12), 56)
        self.assertEqual(width, 56)
        self.assertTrue(text.startswith('#W') and text.endswith('\u2026'), text)
        self.assertLessEqual(QFontMetricsF(font).horizontalAdvance(text), 56)


class ClientGameTest(DetailCase):
    """a game of a connected client is loaded from the client"""

    def setUp(self):
        super().setUp()
        raw = run(self.clientGame())
        self.client = mock.Mock(gameDetails={},
                                getGameDetailByGameId=mock.AsyncMock(return_value=raw))
        self.patch(search_interface, 'connector', self.client)
        self.model = self.patch(tools.opscoreModel, 'scoresForLcuDetail',
                                mock.AsyncMock(return_value=None))

    async def clientGame(self):
        """the fixture's full game as the client would answer it"""
        await opgg_source.fetchPlayer(REGION, NAME, TAG)
        raw = dict(await opgg_source.fetchDetail(SOLO, PLAYER))
        del raw['opggScores']
        raw['gameId'] = 4242
        return raw

    def test_a_client_game_asks_the_client_and_keeps_tabs_id_and_ranks(self):
        asked = len(self.opgg.calls)
        run(self.view.loadMatch(4242, PLAYER))
        view = self.view

        self.assertFalse(view.fromOpgg)
        self.client.getGameDetailByGameId.assert_awaited_once_with(4242)
        self.assertEqual(len(self.opgg.calls), asked)
        self.model.assert_awaited_once()
        self.ranks.assert_awaited_once()
        self.assertFalse(view.modeBar.isHidden())
        self.assertFalse(view.titleBar.copyGameIdButton.isHidden())
        texts = self.drawn(view.titleBar, search_interface)
        self.assertIn("Game ID", texts)
        self.assertIn("4242", texts)

        rows = self.players()
        self.assertNotIn('source', rows[0].s)
        tip, = self.scoreTip(rows[7])
        self.assertTrue(tip.startswith("Seraphine score: "))
        self.assertIn("MVP: best on the winning team", tip)
        self.assertIn("38 / 0", self.drawn(rows[9], match_detail_widgets))

    def test_a_failed_client_game_keeps_its_bar_text(self):
        self.view.updateGame(None)
        self.assertEqual(self.bar(bars=self.detailBars), (
            "Get game infomation failed", "The server returned abnormal content."))


class RowTooltipTest(OpggPageCase):

    def row(self, **fields):
        game = dict(self.rows()[0].game, **fields)
        row = career_widgets.CareerGameRow(game, PLAYER)
        self.addCleanup(row.deleteLater)
        return row

    def test_a_client_row_keeps_formula_sentence_and_vision_line(self):
        self.load()
        row = self.row(source='lcu', visionScore=17)
        lines = row.scoreTip.split("\n")
        self.assertEqual(lines[0], "Seraphine score: 3.0  (#10 / 10)")
        self.assertTrue(lines[1].startswith("0-10 rating of kill participation"))
        self.assertEqual(lines[2], "MVP: best score on the winning team, SVP: best on the losing team")
        self.assertEqual(row.statsTip.split("\n")[1], "Vision: 17")

    def test_an_opgg_row_names_opgg_and_has_no_vision_line(self):
        self.load()
        row = self.row()
        self.assertEqual(row.scoreTip.split("\n"), [
            "OP.GG score: 3.0  (#10 / 10)",
            "MVP: best score on the winning team, SVP: best on the losing team"])
        self.assertEqual(row.statsTip.split("\n"),
                         ["Damage: " + f"{row.game['damage']:,}"] + row.scoreTip.split("\n"))


class StarButtonTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        patcher = mock.patch.object(saved_players, 'isSaved', return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.star = SaveStarButton()
        self.addCleanup(self.star.deleteLater)
        self.filter = next(child for child in self.star.children()
                           if type(child).__name__ == 'StarToolTipFilter')
        self.addCleanup(self.filter.hideToolTip)

    def hover(self):
        """the mouse enters the button: True when its tooltip is about to be shown"""
        self.filter.hideToolTip()
        QApplication.sendEvent(self.star, QEvent(QEvent.Enter))
        return self.filter.timer.isActive()

    def test_a_player_that_needs_the_client_disables_the_star_and_says_why(self):
        self.star.setPlayer(None, "Player One#TEST", 523, ('DIAMOND', 'I'), needsClient=True)
        self.assertFalse(self.star.isEnabled())
        self.assertEqual(self.star.toolTip(), "Start the LoL client to save this player.")
        self.assertTrue(self.hover())

    def test_a_disabled_star_without_that_reason_shows_no_tooltip(self):
        self.star.setPlayer(None)
        self.assertFalse(self.star.isEnabled())
        self.assertEqual(self.star.toolTip(), "Save player")
        self.assertFalse(self.hover())

    def test_a_linked_player_is_saved_as_any_other(self):
        self.star.setPlayer('client-puuid', "Player One#TEST", 523, (), needsClient=True)
        self.assertTrue(self.star.isEnabled())
        self.assertFalse(self.star.needsClient)
        self.assertEqual(self.star.toolTip(), "Save player")
        self.assertTrue(self.hover())

    def test_the_reason_goes_away_with_the_next_player(self):
        self.star.setPlayer(None, needsClient=True)
        self.star.setPlayer(None)
        self.assertEqual(self.star.toolTip(), "Save player")
        self.assertFalse(self.hover())


if __name__ == "__main__":
    unittest.main()
