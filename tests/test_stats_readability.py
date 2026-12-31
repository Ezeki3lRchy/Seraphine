"""Regular statistics text stays readable in the narrow views."""
from unittest.mock import patch

from PySide6.QtCore import QPoint
from PySide6.QtGui import QFontMetrics

from app.components import champion_stats_widget, play_style_widget
from app.view.opgg_tier_interface import TierInterface
from tests.layout_case import LayoutTestCase, LOCALES, PAGE_WIDTH
from tests.test_champion_stats import g as championGame
from tests.test_play_style import g as playStyleGame


class StatsReadabilityTest(LayoutTestCase):
    def test_tier_rate_headers_leave_room_for_the_champion_name(self):
        name = "Miss Fortune"
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                page = TierInterface()
                table = page.tierList
                table.updateList([dict(name=name, championId=21, icon=None, tier=2, rank=1,
                                       winRate=.5, pickRate=.25, banRate=.02)])
                self.show(page, 618)
                header, row = table.titleBar, table.items[0]
                row.grab()
                self.assertEqual(row.nameLabel.text(), name)
                self.assertEqual(row.nameLabel.font().pixelSize(), 14)
                self.assertGreaterEqual(header.countersLabel.width(),
                                        header.countersLabel.sizeHint().width())
                self.assertEqual(header.countersLabel.width(), row.countersLabel.width())
                for column in ("winRateLabel", "pickRateLabel", "banRateLabel"):
                    button, value = getattr(header, column), getattr(row, column)
                    header._ListTitleBar__setSelected(button)
                    self.app.processEvents()
                    self.assertEqual(button.font().pixelSize(), 14)
                    self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())
                    self.assertEqual(button.width(), value.width())
                    self.assertLessEqual(abs(button.mapTo(page, QPoint()).x()
                                             - value.mapTo(page, QPoint()).x()), 1)

    def test_rate_titles_and_help_fit_with_partial_stats(self):
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                view = play_style_widget.PlayStyleView()
                view.setSample([playStyleGame(kp=.7, damageShare=.25, vision=None)], "match")
                self.show(view)
                for width in (PAGE_WIDTH, 940):
                    view.resize(width, view.height())
                    self.app.processEvents()
                    with patch.object(play_style_widget, "drawText",
                                      wraps=play_style_widget.drawText) as draw:
                        view._cacheKey = None
                        view.grab()
                    rectangles = dict(view.sections(width)[0])["rates"]
                    keys = view.rateKeys(view.profile())
                    self.assertIn("damageShare", keys)
                    for key, tile in zip(keys, rectangles):
                        title, hasHelp = view.rateHeadings()[key]
                        label, = [args[1] for args, _ in draw.call_args_list if args[2] == title]
                        self.assertTrue(tile.contains(label), (title, tile, label))
                        if hasHelp:
                            tipIndex, _, icon = next(item for item in view._helpIcons
                                                     if view._tileRects[item[1]] == tile)
                            self.assertGreater(icon.left(), label.right(), title)
                            self.assertTrue(tile.contains(icon), (title, tile, icon))
                            hitArea, tip, isHelp = view.tips[tipIndex]
                            self.assertTrue(hitArea.contains(icon.toRect()))
                            self.assertTrue(isHelp and tip)

    def test_career_statistics_paint_regular_labels_at_fourteen_pixels(self):
        with self.translated("fr_FR"):
            champs = champion_stats_widget.ChampionStatsView()
            champs.setSample([championGame(1, opp=2)], "match", names={1: "Garen", 2: "Poppy"})
            champs.toggleExpanded(1)
            play = play_style_widget.PlayStyleView()
            play.setSample([playStyleGame()], "match")
            for module, widget, labels in (
                (champion_stats_widget, champs, (champs.columnTitle("champion"), "Poppy")),
                (play_style_widget, play, (play.tr("Win rate"), play.tr("Games"),
                                          play.tr("By weekday"))),
            ):
                with self.subTest(view=type(widget).__name__):
                    widget.resize(PAGE_WIDTH, widget.height())
                    self.show(widget)
                    with patch.object(module, "drawText", wraps=module.drawText) as draw:
                        widget._cacheKey = None
                        widget.grab()
                    for label in labels:
                        draws = [args for args, _ in draw.call_args_list if args[2] == label]
                        self.assertTrue(draws, label)
                        for _, rect, text, font, *_ in draws:
                            self.assertEqual(font.pixelSize(), 14, label)
                            self.assertLessEqual(QFontMetrics(font).horizontalAdvance(text),
                                                 rect.width() + 1, label)
