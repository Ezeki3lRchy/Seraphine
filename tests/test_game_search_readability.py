"""Check the main window's match text at its narrow layouts."""
from unittest.mock import patch

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter

from app.view import game_info_interface as game_info, search_interface as search
from tests.layout_case import LOCALES, PAGE_WIDTH, LayoutTestCase
from tests.test_premade_cards import player


class TextPainter(QPainter):
    def drawText(self, *args):
        font = self.font()
        if len(args) == 2 and isinstance(args[0], QPointF) and args[1]:
            position, text = args
            self.spans.append((text, font.pixelSize(), position.x(),
                               position.x() + self.fontMetrics().horizontalAdvance(text)))
        elif len(args) == 3 and isinstance(args[2], str) and args[2]:
            target, flags, text = args
            target = QRectF(target)
            width = self.fontMetrics().horizontalAdvance(text)
            x = target.right() - width if flags & Qt.AlignRight else target.x()
            self.spans.append((text, font.pixelSize(), x, x + width))
        return super().drawText(*args)


class MatchReadabilityTest(LayoutTestCase):
    def capture(self, widget, module):
        with patch.object(module, "QPainter", TextPainter), patch.object(TextPainter, "spans", [], create=True):
            self.assertFalse(widget.grab().isNull())
            return TextPainter.spans

    def test_match_columns_use_readable_fonts_for_levels_spans_and_labels(self):
        match = dict(gameId=1, win=True, remake=False, name="Ranked Solo/Duo",
                     queueId=420, championId=1, kills=12, deaths=4, assists=9, kp=.60, cs=250,
                     shortTime="12/21", durationSecs=1855, itemIcons=[])
        page = game_info.GameInfoInterface()
        page.allyView.updateSummoners([player(1, [match])])
        self.show(page, 1280 - 48)
        column = page.allyView.items[1]
        self.assertEqual(column.gamesTitle.font().pixelSize(), 14)
        self.assertEqual(column.championsTitle.font().pixelSize(), 14)

        for widget, strings in ((column.header, ("Level: 30", "Unranked")),
                                (column.gameRows[0], ("5.25 KDA", "60%", "250 CS"))):
            with self.subTest(widget=type(widget).__name__):
                widget._cacheKey = None
                spans = self.capture(widget, game_info)
                for label in strings:
                    self.assertTrue(any(label in text and size == 14 for text, size, _, _ in spans), spans)

    def test_match_title_keeps_14_px_metadata_left_of_the_game_id(self):
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                bar = search.GameTitleBar()
                self.addCleanup(bar.deleteLater)
                self.addCleanup(bar.close)
                match = dict(gameId=1234567890, queueId=420, remake=False, win=True,
                             modeName="Ranked Solo/Duo", mapName="Summoner's Rift",
                             durationSecs=1855, gameCreation="2026/12/16 13:58")
                bar.updateTitleBar(match)
                bar.resize(PAGE_WIDTH, bar.HEIGHT)
                bar.show()
                self.app.processEvents()
                spans = self.capture(bar, search)
                by_text = {text: (size, left, right) for text, size, left, right in spans}
                labels = (bar.tr("Game ID"), str(bar.gameId), match["mapName"], match["gameCreation"],
                          bar.tr("Duration") + "  ", bar.tr("Played") + "  ")
                for label in labels:
                    self.assertIn(label, by_text)
                    self.assertEqual(by_text[label][0], 14)

                bar.updateTitleBar(dict(match, modeName="W" * 100, mapName="M" * 100))
                spans = self.capture(bar, search)
                id_left = min(left for text, _, left, _ in spans if text in labels[:2])
                names = [(text, size, right) for text, size, _, right in spans
                         if text.lstrip().startswith(("W" * 5, "M" * 5))]
                self.assertEqual(len(names), 2, spans)
                for text, size, right in names:
                    self.assertTrue(text.endswith("…"), spans)
                    self.assertEqual(size, 14)
                    self.assertLessEqual(right, id_left - 24)
