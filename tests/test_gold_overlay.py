"""Real offscreen paints of the combined leaderboard, chart, and in-app panel."""
import asyncio
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtCore import QPoint, QRect, Qt, QTranslator
from PySide6.QtGui import QColor, QFontDatabase, QFontInfo, QFontMetrics, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from app.common.signals import signalBus
from app.components import gold_overlay as G
from app.components import gold_display as D, item_gold_panel as IP
from app.components.design_tokens import numberFont, palette, resultColor
from app.components.paint import drawText
from app.components.item_gold_panel import CONTENT_H, ItemGoldPanel, diffColor, diffText
from app.lol import live_client as L

I18N = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "app", "resource", "i18n")
FONT_DIR = r"C:\Windows\Fonts"
FONT_FILES = ("bahnschrift.ttf", "segoeui.ttf", "segoeuib.ttf", "msyh.ttc", "msyhbd.ttc",
              "malgun.ttf", "malgunbd.ttf", "YuGothR.ttc", "YuGothB.ttc")

# fonts the column widths were measured with; elsewhere (macOS: DIN Alternate / PingFang SC)
# verify relative geometry and number formatting independently of the font
MEASURED_NUMBER = {"Bahnschrift", "Segoe UI"}
MEASURED_TEXT = {"Segoe UI"}

_fontIds = []


def setUpModule():
    app = QApplication.instance() or QApplication([])
    if app.platformName() != "offscreen":
        raise unittest.SkipTest("overlay checks run with QT_QPA_PLATFORM=offscreen only")
    # the offscreen platform has no fonts of its own: load the ones the paint code asks for.
    # Registration is process-wide, so tearDownModule removes them again
    for name in FONT_FILES:
        path = os.path.join(FONT_DIR, name)
        if os.path.exists(path):
            fontId = QFontDatabase.addApplicationFont(path)
            if fontId >= 0:
                _fontIds.append(fontId)


def tearDownModule():
    while _fontIds:
        QFontDatabase.removeApplicationFont(_fontIds.pop())


def player(team, position, value, name):
    return {"team": team, "position": position, "riotId": name, "summonerName": name,
            "championName": "Annie", "items": [{"itemID": 1, "price": value}] if value else []}


def game(pairs, local=True):
    """allgamedata with one lane per (ally value, enemy value) pair, in LANES order; a None
    value leaves that side's player out (uneven teams)"""
    players = []
    for i, (a, e) in enumerate(pairs):
        if a is not None:
            players.append(player(L.ORDER, L.LANES[i], a, f"Ally{i}"))
        if e is not None:
            players.append(player(L.CHAOS, L.LANES[i], e, f"Enemy{i}"))
    data = {"allPlayers": players, "gameData": {"gameMode": "CLASSIC", "gameTime": 754.0}}
    if local:
        data["activePlayer"] = {"riotId": "Ally0", "currentGold": 300}
    return data


def summaryOf(pairs, local=True):
    return L.summarizeGameData(game(pairs, local))


# Inputs that previously drove the lane rows, including uneven teams.
INPUTS = {
    "mockup": [(3200, 2750), (2100, 2400), (2900, 2900), (500, 725), (1400, 1300)],
    "five_digits": [(12345, 9876)] * 5,
    "single_lane": [(500, 725)],
    "tiny_difference": [(1400, 1300)],
    "zero_difference": [(2900, 2900)],
    "big_ahead": [(28888, 500)],
    "big_behind": [(500, 28888)],
    "four_digit_minus": [(1000, 9888), (1111, 9999)],
    "missing_sides": [(3200, 2750), (2100, None), (None, 2900)],
}


class GoldOverlayTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance()
        cls.overlay = G.GoldOverlay()
        cls.panel = ItemGoldPanel()

    @classmethod
    def tearDownClass(cls):
        for widget in (cls.panel, cls.overlay):
            signalBus.liveGameDataChanged.disconnect(widget.setSummary)
            widget.setSummary(None)
            widget.close()
            widget.deleteLater()

    def summary(self, pairs, local=True):
        s = summaryOf(pairs, local)
        self.assertIsNotNone(s)
        return s

    def paint(self, summary):
        self.overlay.setSummary(summary)
        self.assertFalse(self.overlay.isVisible())
        image = QImage(self.overlay.size(), QImage.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        try:
            self.overlay.drawContent(p)  # raises here instead of being logged by paintEvent
        finally:
            p.end()
        return image

    def capture(self, summary, panelWidth=None, dark=True):
        """Capture actual draws, including layout and font fallback, without opening a window."""
        calls = []

        def record(p, rect, string, font, color, align=Qt.AlignLeft | Qt.AlignVCenter):
            calls.append((string, rect, font))
            drawText(p, rect, string, font, color, align)

        with patch.object(D, 'drawText', record), patch.object(IP, 'drawText', record):
            if panelWidth is None:
                image = self.paint(summary)
            else:
                content = self.panel.content
                content.resize(panelWidth, CONTENT_H)
                content.setSummary(summary)
                image = QImage(content.size(), QImage.Format_ARGB32_Premultiplied)
                image.fill(0)
                with QPainter(image) as p:
                    content._ItemGoldContent__draw(p, palette(dark))
        return image, calls

    def test_all_ten_rows_and_natural_height_without_lanes(self):
        for pairs in (INPUTS["single_lane"], INPUTS["mockup"], INPUTS["missing_sides"]):
            data = game(pairs)
            for p in data["allPlayers"]:
                p["position"] = ""
            summary = L.summarizeGameData(data)
            self.assertFalse(summary["hasLanes"])
            count = len(data['allPlayers'])
            image, calls = self.capture(summary)
            self.assertEqual(image.width(), G.WIDTH)
            self.assertEqual(image.height(), G.RANK_TOP + round(count * G.ROW_H) + G.BOTTOM)
            self.assertEqual(sum(s == "Annie" for s, _, _ in calls), count)
            self.assertIn(f"{count} players", [s for s, _, _ in calls])
        self.assertEqual(G.overlayHeight(summaryOf(INPUTS['mockup'])), 616)

    def test_every_price_in_rank_order_without_lane_differences(self):
        summary = self.summary(INPUTS['mockup'])
        expected = ['3,200', '2,900', '2,900', '2,750', '2,400', '2,100', '1,400', '1,300', '725', '500']
        for width in (None, 1000):
            image, calls = self.capture(summary, width)
            rows = [(s, r) for s, r, _ in calls if s in expected]
            self.assertEqual([s for s, _ in rows], expected)
            self.assertEqual([s for s, _, _ in calls].count("You"), 1)
            self.assertNotIn("+450", [s for s, _, _ in calls])
            self.assertFalse(any("TOP" in s for s, _, _ in calls))
            for i, (_, rect) in enumerate(rows):
                self.assertLessEqual(rect.right(), image.width())
                self.assertLessEqual(rect.bottom(), image.height())
                if width is not None and i == 5:
                    self.assertGreater(rect.x(), rows[0][1].x())
                    self.assertEqual(rect.y(), rows[0][1].y())
                elif i:
                    self.assertGreaterEqual(rect.y(), rows[i - 1][1].bottom())

    def test_rank_moves_with_item_purchase_and_you_follows(self):
        data = game([(500, 1000), (3500, 900)])
        before = L.summarizeGameData(data)
        data['allPlayers'][0]['items'].append({'price': 4000})
        after = L.summarizeGameData(data)
        for s, index in ((before, 3), (after, 0)):
            _, calls = self.capture(s)
            marker, = [r for text, r, _ in calls if text == "You"]
            self.assertAlmostEqual(marker.center().y(), G.RANK_TOP + (index + .5) * G.ROW_H, places=1)
            self.assertEqual(s['rankings'][index]['name'], 'Ally0')

    def test_spectator_labels_and_colour_mapping_follow_the_snapshot(self):
        for local in (True, False):
            s = self.summary([(3100, 4400)], local)
            image, calls = self.capture(s)
            texts = [t for t, _, _ in calls]
            self.assertEqual("You" in texts, local)
            self.assertIn("Allies ahead" if local else "Blue ahead", texts)
            self.assertIn("Enemies ahead" if local else "Red ahead", texts)
            self.assertIn("−1,300", texts)
            # First row is the opponent. Its value bar must match the negative candle.
            for i, enemy in enumerate((True, False)):
                y = int(G.RANK_TOP + (i + .5) * G.ROW_H)
                # These points stay inside both fills even with the widest name and badge.
                for x in (192, 200, 208):
                    color = image.pixelColor(x, y)
                    contrast = color.red() - color.blue()
                    self.assertGreater(contrast if enemy else -contrast, 60, (i, x, color.name()))

    def test_portraits_are_shared_and_missing_portraits_have_a_letter(self):
        s = self.summary([(3200, 2100)])
        self.overlay.icons.clear()
        _, calls = self.capture(s)
        self.assertEqual(sum(text == 'A' for text, _, _ in calls), 2)
        pixmap = QPixmap(64, 64)
        pixmap.fill(QColor('#00aa33'))
        signalBus.liveChampionIconLoaded.emit('Annie', pixmap)
        image, calls = self.capture(s)
        self.assertFalse(any(text == 'A' for text, _, _ in calls))
        self.assertEqual(image.pixelColor(57, int(G.RANK_TOP + G.ROW_H / 2)), QColor('#00aa33'))
        self.overlay.icons.clear()

    def test_icon_loader_retries_then_shares_one_portrait_for_all_rows(self):
        s = self.summary([(3200, 2100)] * 5)
        connector = Mock()
        connector.manager.champs = {1: 'Annie'}
        connector.getChampionIcon = AsyncMock(side_effect=['', 'app/resource/images/champion-0.png'])
        content = IP.ItemGoldContent()
        self.overlay.icons.clear()

        async def load():
            content.setSummary(s)
            content.setSummary(s)
            await asyncio.gather(*content._tasks)
            self.assertNotIn('Annie', self.overlay.icons)
            content.setSummary(s)
            await asyncio.gather(*content._tasks)
            content.setSummary(s)
            self.assertFalse(content._tasks)
            self.assertEqual(connector.getChampionIcon.await_count, 2)
            connector.getChampionIcon.assert_awaited_with(1)
            self.assertFalse(content.icons['Annie'].isNull())
            self.assertEqual(content.icons['Annie'].cacheKey(), self.overlay.icons['Annie'].cacheKey())

        try:
            with patch('app.lol.connector.connector', connector):
                asyncio.run(load())
        finally:
            self.overlay.icons.clear()
            content.deleteLater()

    def test_in_app_tooltips_belong_to_ranked_players(self):
        s = self.summary([(1000, 3200), (2900, None)])
        s['rankings'][0]['isDead'] = True
        self.capture(s, 960)
        tips = self.panel.content.tips
        self.assertEqual(len(tips), 4)
        self.assertIn("Your unspent gold: 300", tips[0][1])
        self.assertIn("Your team: 3,900", tips[0][1])
        self.assertIn("Enemy team: 3,200", tips[0][1])
        self.assertIn("Enemy0", tips[1][1])
        self.assertIn("is dead", tips[1][1])
        for i, (r, tip) in enumerate(tips[1:]):
            self.assertIn(s["rankings"][i]["name"], tip)
            for other, _ in tips[i + 2:]:
                self.assertFalse(r.intersects(other))

    def test_chart_draws_the_observed_wicks_without_inventing_history(self):
        s = self.summary([(3100, 3000)])
        s['gameTime'] = 1500
        s['candles'] = (
            L.GoldCandle(0, 10, 1000, -750, 90),
            L.GoldCandle(750, 40, 80, -450, -200),
            L.GoldCandle(1500, -100, 100, -100, 100),
        )
        with patch.object(D, '_drawCandle', wraps=D._drawCandle) as draw:
            _, calls = self.capture(s)
        centers = sorted({c.args[1] for c in draw.call_args_list})
        self.assertEqual(len(centers), 3)
        self.assertAlmostEqual(centers[1] - centers[0], centers[2] - centers[1])
        opening, high, low, close = draw.call_args_list[0].args[2]
        self.assertLess(high, close)
        self.assertLess(close, opening)
        self.assertLess(opening, low)
        texts = [t for t, _, _ in calls]
        for text in ("0:00", "5:00", "10:00", "15:00", "20:00", "25:00", "+100", "30s candles"):
            self.assertIn(text, texts)

    def test_zero_and_tiny_differences_stay_numeric(self):
        for a, b, expected in [(2900, 2900, "0"), (1400, 1300, "+100"), (1300, 1400, "−100")]:
            s = self.summary([(a, b)])
            _, calls = self.capture(s)
            self.assertIn(expected, [text for text, _, _ in calls])
            self.assertNotIn('Even', [text for text, _, _ in calls])
        ink = G.COLORS['ink']
        self.assertEqual(diffColor(0, ink), ink)
        self.assertEqual(diffColor(1, ink), resultColor("win"))
        self.assertEqual(diffColor(-1, ink), resultColor("lose"))
        self.assertEqual(diffText(0, True), "0")

    def test_exact_and_compact_gold_when_space_is_tight(self):
        font = numberFont(15, 600)
        for value, full, compact in [(12345, "12,345", "12.3k"), (123456, "123,456", "123.5k")]:
            self.assertEqual(D.goldText(value), full)
            self.assertEqual(D.goldText(value, True), compact)
            self.assertEqual(D.fitNumber(full, compact, font, D.textWidth(font, full)), full)
            self.assertEqual(D.fitNumber(full, compact, font, 1), compact)
        self.assertEqual(diffText(-28388, True), "−28.4k")
        self.assertEqual(diffText(25, True), "+25")
        _, calls = self.capture(self.summary(INPUTS['five_digits']))
        self.assertEqual([s for s, _, _ in calls].count('12,345'), 5)

    def test_all_languages_fit_and_keep_the_local_badge(self):
        for locale, badge in [("en_US", "You"), ("zh_CN", "我"), ("fr_FR", "Vous"),
                              ("ko_KR", "나"), ("ja_JP", "自分")]:
            translator = QTranslator()
            if locale != "en_US":
                self.assertTrue(translator.load("Seraphine." + locale, I18N))
                self.app.installTranslator(translator)
            try:
                for local in (True, False):
                    for width in (None, 835, 1100):
                        with self.subTest(locale=locale, local=local, width=width):
                            s = self.summary(INPUTS['mockup'], local)
                            s['rankings'][0]['championName'] = 'Nunu & Willump'
                            image, calls = self.capture(s, width)
                            self.assertEqual(sum(t == badge for t, _, _ in calls), int(local))
                            self.assertTrue(any('…' in t or 'Nunu & Willump' in t for t, _, _ in calls))
                            for text, rect, font in calls:
                                self.assertGreaterEqual(rect.left(), 0, text)
                                self.assertLessEqual(rect.right(), image.width() + 1, text)
                                if QFontInfo(font).family() in MEASURED_NUMBER | MEASURED_TEXT:
                                    metrics = QFontMetrics(font)
                                    self.assertLessEqual(metrics.horizontalAdvance(text), rect.width() + 1,
                                                         (text, rect))
                                    self.assertLessEqual(metrics.tightBoundingRect(text).height(),
                                                         rect.height() + 1, text)
            finally:
                if locale != "en_US":
                    self.app.removeTranslator(translator)

    def test_multiple_inputs_and_both_themes_draw_without_truncating_amounts(self):
        for label, pairs in INPUTS.items():
            for local in (True, False):
                for width, dark in ((None, True), (920, False), (1100, True)):
                    with self.subTest(label=label, local=local, width=width):
                        s = self.summary(pairs, local)
                        _, calls = self.capture(s, width, dark)
                        texts = [t for t, _, _ in calls]
                        for value in [v for pair in pairs for v in pair if v is not None]:
                            self.assertIn(D.goldText(value), texts)
                        self.assertTrue(diffText(s['diff']) in texts or diffText(s['diff'], True) in texts)
                        self.assertNotIn("Even", texts)
                        self.assertNotIn("—", texts)

    def test_chart_keeps_custom_team_colours_and_rounds_the_scale_up(self):
        custom = (QColor('#126833'), QColor('#840875'))
        with patch.object(D, 'resultColor', side_effect=custom):
            self.assertEqual(D.teamColors(G.COLORS), (custom[0].lighter(130), custom[1].lighter(135)))
        self.assertEqual(D._scale(0), 500)
        self.assertEqual(D._scale(2840), 3000)
        for value in (10, 501, 1100, 4999, 9999, 12600, 35000, 100001):
            self.assertGreaterEqual(D._scale(value), value)
        ticks = list(D._timeTicks(0, 43200, 165))
        self.assertEqual(ticks[-1], 43200)
        self.assertLessEqual(len(ticks), 5)

    def test_chart_handles_long_and_flat_games(self):
        h = L.GoldHistory()
        s = self.summary([(0, 0)] * 5)
        for i in range(240):
            s['gameTime'] = i * 30
            s['candles'] = h.sample(s)
        for width in (None, 835):
            _, calls = self.capture(s, width)
            self.assertIn('119:30', [text for text, _, _ in calls])
            self.assertTrue(all(rect.width() > 0 for _, rect, _ in calls))

    def test_fit_to_short_screen_keeps_the_entire_ranking(self):
        screen = Mock()
        screen.availableGeometry.return_value = QRect(0, 0, 860, 510)
        self.overlay.setSummary(self.summary(INPUTS['mockup']))
        with patch.object(G, 'QGuiApplication') as app:
            app.screenAt.return_value = screen
            app.primaryScreen.return_value = screen
            self.overlay._GoldOverlay__placeOnScreen(QPoint(850, 505))
        self.assertTrue(screen.availableGeometry().contains(self.overlay.frameGeometry()))
        self.assertEqual(self.overlay.height(), 510)
        self.assertAlmostEqual(self.overlay.width() / self.overlay.height(), 360 / 616, places=2)
        self.overlay.setSummary(None)
        self.assertFalse(self.overlay.isVisible())

    def test_saved_position_near_the_right_edge_stays_on_screen(self):
        from app.common.config import cfg
        area = QApplication.primaryScreen().availableGeometry()
        old = cfg.goldOverlayPos.value
        try:
            cfg.goldOverlayPos.value = [area.right() - 20, area.y() + 40]  # in memory only
            self.overlay.setSummary(self.summary(INPUTS["mockup"]))
            self.overlay._GoldOverlay__placeOnScreen()
            self.assertTrue(area.contains(self.overlay.frameGeometry()))
            self.assertEqual(self.overlay.x(), area.x() + area.width() - G.WIDTH)
        finally:
            cfg.goldOverlayPos.value = old

    def test_unlock_makes_the_overlay_clickable_again(self):
        # the lock is shared with the cooldown ledger, so it is toggled often: after an
        # unlock neither the attribute nor the window flag may keep the overlay
        # click-through (Qt adds WindowTransparentForInput to the flags while
        # WA_TransparentForMouseEvents is set)
        from PySide6.QtCore import Qt
        from app.common.config import cfg
        old = cfg.goldOverlayLocked.value
        try:
            for locked in (True, False, True, False):
                cfg.goldOverlayLocked.value = locked  # in memory only; emits valueChanged
                flags = self.overlay.windowFlags()
                self.assertEqual(bool(flags & Qt.WindowTransparentForInput), locked, locked)
                self.assertEqual(self.overlay.testAttribute(Qt.WA_TransparentForMouseEvents),
                                 locked, locked)
                self.assertTrue(flags & Qt.WindowDoesNotAcceptFocus, locked)
                self.assertTrue(flags & Qt.WindowStaysOnTopHint, locked)
                self.assertFalse(self.overlay.isVisible())  # offscreen: never on screen
        finally:
            cfg.goldOverlayLocked.value = old


if __name__ == "__main__":
    unittest.main()
