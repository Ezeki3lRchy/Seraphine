"""Match panel labels at the minimum detail width."""
from unittest.mock import patch

from PySide6.QtGui import QFontMetrics

from app.components import match_build_widgets as build
from app.components import match_detail_widgets as detail
from app.components import match_graph_widgets as graph
from tests.layout_case import LOCALES, PAGE_WIDTH, LayoutTestCase


class MatchReadabilityTest(LayoutTestCase):
    def test_full_kda_and_participation_fit_the_smallest_table_column(self):
        row = detail.DetailPlayerRow({
            'summonerName': 'AnExamplePlayerWithALongName', 'tagLine': 'NA1',
            'kills': 120, 'deaths': 123, 'assists': 138, 'kp': 1,
        }, 1, 1, 2600)
        row.resize(detail.TABLE_MIN_W, row.HEIGHT)
        with patch.object(detail, 'drawRuns', wraps=detail.drawRuns) as draw:
            self.assertFalse(row.grab().isNull())

        x, width = detail.columns(row.width())['kda']
        self.assertEqual(draw.call_count, 2)
        strings = []
        for call in draw.call_args_list:
            _, left, _, _, runs = call.args
            self.assertGreaterEqual(left, x)
            self.assertLessEqual(left + detail.runsWidth(runs), x + width)
            for text, font, _ in runs:
                self.assertGreaterEqual(font.pixelSize(), 14)
                strings.append(text)
        self.assertIn(" (100%)", strings)
        self.assertIn("2.10:1", strings)
        self.assertLess(row.nameRect.right(), detail.columns(row.width())['score'][0])

    def test_the_lp_of_every_rank_is_drawn_whole(self):
        ranks = (('GRANDMASTER', 'NA', 1234), ('CHALLENGER', 'NA', 2259), ('PLATINUM', 'III', 100),
                 ('DIAMOND', 'II', 0))
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                for tier, division, lp in ranks:
                    row = detail.DetailPlayerRow({
                        'summonerName': 'Example', 'tagLine': 'NA1', 'kills': 1, 'deaths': 2, 'assists': 3,
                        'tierKey': tier, 'division': division, 'lp': lp}, 1, 1, 1800)
                    for width in (detail.TABLE_MIN_W, PAGE_WIDTH - 65, 1275):
                        row.resize(width, row.HEIGHT)
                        with patch.object(detail, 'drawText', wraps=detail.drawText) as draw:
                            row.grab()
                        (rect, text, font), = [call.args[1:4] for call in draw.call_args_list
                                               if call.args[2].endswith(' LP')]
                        self.assertTrue(text.endswith(f" {lp} LP") or text == f"{lp} LP", text)
                        self.assertLessEqual(QFontMetrics(font).horizontalAdvance(text), rect.width(), text)
                        self.assertLessEqual(rect.right(), detail.columns(width)['score'][0])
                        full = f"{detail.tierText(tier, division)} {lp} LP"
                        if QFontMetrics(font).horizontalAdvance(full) < rect.width() - 2:
                            self.assertEqual(text, full)

    def test_localized_build_tabs_and_graph_controls_fit(self):
        players = [{'participantId': pid, 'summonerName': 'Example'}
                   for pid in range(1, 11)]
        teams = players[:5], players[5:]
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                bar = build.DetailModeBar()
                bar.resize(detail.TABLE_MIN_W, bar.HEIGHT)
                bar.setPlayers(*teams)
                bar.setMode(1)
                self.assertLess(bar.modeRects()[-1].right(), bar.playerRects()[0][1].left())
                self.assertFalse(bar.grab().isNull())

                plot = graph.GraphCard()
                plot.resize(detail.TABLE_MIN_W, plot.height())
                plot.setPlayers(*teams, ('Blue team', 'Red team'), 1)
                plot.setSeries({'minutes': [0, 10], 'metrics': ['gold', 'xp', 'cs', 'damage'],
                                'series': {1: {'gold': [500, 4200]}}})
                self.assertLessEqual(plot.metricRects()[-1][1].right(), plot.width() - build.PAD)
                with patch.object(graph, 'drawText', wraps=graph.drawText) as draw:
                    self.assertFalse(plot.grab().isNull())
                _, rect, label, font, *_ = next(call.args for call in draw.call_args_list
                                                if call.args[2] == '10m')
                self.assertEqual(font.pixelSize(), 14)
                self.assertLessEqual(QFontMetrics(font).horizontalAdvance(label), rect.width())
