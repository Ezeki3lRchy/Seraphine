"""Exercise real Game Information paints at the five-column minimum width."""
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter

from app.common.window_size import DEFAULT_WINDOW_SIZE
from app.view import game_info_interface as gi
from tests.layout_case import LOCALES, LayoutTestCase
from tests import test_premade_cards as cards
from tests.test_premade_cards import player


class TextPainter(QPainter):
    """Record the occupied horizontal span without replacing the actual paint."""

    def drawText(self, *args):
        if len(args) == 3 and isinstance(args[2], str) and args[2]:
            rect, flags, text = args
            bounds = QRectF(rect)
            width = self.fontMetrics().horizontalAdvance(text)
            if flags & Qt.AlignRight:
                bounds.setLeft(bounds.right() - width)
            elif flags & Qt.AlignHCenter:
                bounds.setLeft(bounds.center().x() - width / 2)
            bounds.setWidth(width)
            self.spans.append((text, bounds))
        return super().drawText(*args)


class GameInfoLayoutTest(LayoutTestCase):
    def test_five_players_fit_without_sideways_scrolling(self):
        # (window width, navigation width): the default and larger windows with the navigation
        # expanded, the smallest one with the navigation collapsed
        for window, navigation in ((DEFAULT_WINDOW_SIZE.width(), 250), (1600, 250), (1920, 250), (1280, 48)):
            with self.subTest(window=window, navigation=navigation):
                page = gi.GameInfoInterface()
                page.updateAllySummoners(cards.team(*(player(i) for i in range(1, 6))))
                self.show(page, window - navigation)
                area = page.allyScrollArea
                self.assertEqual(len(page.allyView.items), 5)
                self.assertGreaterEqual(area.viewport().width(), 5 * gi.COLUMN_MIN_WIDTH)
                self.assertEqual(area.horizontalScrollBar().maximum(), 0)

    def capture(self, widget, width):
        widget.resize(width, widget.height())
        with patch.object(gi, "QPainter", TextPainter), patch.object(TextPainter, "spans", [], create=True):
            image = widget.grab()
            self.assertFalse(image.isNull())
            return TextPainter.spans

    def test_level_survives_picks_notes_and_long_tags(self):
        for tag, team, note in (("", None, ""), ("12345", "A", "Plays mid lane"), ("LONG" * 8, None, "duo")):
            with self.subTest(tag=tag):
                info = dict(player(1), level=1876, tagLine=tag, championId=1,
                            mastery={1: {"level": 112, "points": 300000}, 3: {"level": 7, "points": 11000}})
                header = gi.PlayerHeader(info)
                self.addCleanup(header.deleteLater)
                header.setPlayerTags(team, note)
                for pick, mastery in ((1, "M112"), (0, None), (2, None), (3, "M7")):
                    if pick != 1:
                        header.updateChampion(pick, info["icon"])
                    spans = self.capture(header, gi.COLUMN_MIN_WIDTH - 17)
                    levels = [rect for text, rect in spans if "1876" in text]
                    self.assertEqual(len(levels), 1, spans)
                    level = levels[0]
                    self.assertTrue(header.rect().contains(level.toAlignedRect()))
                    self.assertFalse(level.intersects(QRectF(header.nameRect)))
                    self.assertFalse(level.intersects(QRectF(header.avatar.geometry())))
                    self.assertEqual(header.masteryPill.isHidden(), mastery is None)
                    if mastery:
                        self.assertEqual(header.masteryPill.text(), mastery)
                        self.assertFalse(level.intersects(QRectF(header.masteryPill.geometry())))
                    self.assertFalse(any(level.intersects(rect) for text, rect in spans if "1876" not in text))

    def test_long_private_name_and_champion_leave_the_lock_and_win_rate_visible(self):
        games = [dict(gameId=i, championId=1, kills=12, deaths=0, assists=13, win=True) for i in range(11)]
        info = dict(player(1, games), name="W" * 16, isPublic=False, championId=1)
        champion = "ツイステッド・フェイト"
        with patch.object(gi.connector, "manager", SimpleNamespace(champs={1: champion}), create=True):
            header = gi.PlayerHeader(info)
            self.addCleanup(header.deleteLater)
            spans = self.capture(header, gi.COLUMN_MIN_WIDTH - 17)
            self.assertTrue(any(t.endswith("🔒") for t, _ in spans))
            self.assertTrue(any(t == "100%" for t, _ in spans))
            self.assertTrue(any(champion in t for _, t in header.tips))
            self.assertTrue(all(r.right() <= header.width() for _, r in spans), spans)

            stat = gi.ChampionStatRow(header.summary["currentChampion"], {"level": 112, "points": 300000})
            self.addCleanup(stat.deleteLater)
            spans = self.capture(stat, gi.COLUMN_MIN_WIDTH - 17)
            self.assertTrue({"275.00", "11G", "100%", "M112"} <= {t for t, _ in spans})
            for i, (text, rect) in enumerate(spans):
                for other, bounds in spans[:i]:
                    self.assertFalse(rect.intersects(bounds), (text, other, rect, bounds))

    def test_every_rank_keeps_its_lp_in_the_narrowest_column(self):
        rank = dict(tierKey="GRANDMASTER", division="", lp=1034, wins=321, losses=300, highestTier="GRANDMASTER",
                    highestDivision="NA", previousTier="GRANDMASTER", previousDivision="NA")
        for peak, points in (({"high": ("GRANDMASTER", "", 1234)}, "1234 LP"), ({}, "1034+ LP"),
                             ({"high": ("DIAMOND", "I", 62)}, "1034+ LP")):
            for locale in LOCALES:
                with self.subTest(locale=locale, peak=peak), self.translated(locale):
                    header = gi.PlayerHeader(dict(player(1), rankInfo={"solo": rank, "flex": dict(rank, lp=1111)}))
                    self.addCleanup(header.deleteLater)
                    header.setSeasonRanks({"RANKED_SOLO_5x5": {**peak, "since": None, "last": ("GRANDMASTER", "", 1222)}})
                    for width in (gi.COLUMN_MIN_WIDTH - 17, 420):
                        spans = self.capture(header, width)
                        lps = [text.strip() for text, _ in spans if "LP" in text]
                        self.assertEqual(len(lps), 4, spans)
                        for text, end in zip(lps, ("1034 LP", points, "1222 LP", "1111 LP")):
                            self.assertTrue(text.endswith(end), (text, end))
                        self.assertTrue(all(r.right() <= width - header.PAD + 1 for t, r in spans if "LP" in t), spans)
                        for i, (text, rect) in enumerate(spans):
                            for other, bounds in spans[:i]:
                                self.assertFalse(rect.intersects(bounds), (text, other, rect, bounds))

    def test_narrow_recent_game_reserves_space_for_items_and_scores(self):
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                row = gi.GameRow(dict(gameId=1, win=True, remake=False, name="极地大乱斗：海克斯大乱斗",
                                      queueId=450, kills=18, deaths=12, assists=27, kp=1.0, cs=356,
                                      durationSecs=2100, shortTime="12/21", multiKill=3, badge="MVP",
                                      itemIcons=["app/resource/images/gold.png"] * 7))
                self.addCleanup(row.deleteLater)
                spans = self.capture(row, gi.COLUMN_MIN_WIDTH - 17)
                self.assertEqual(len(row.itemRects), 7)
                self.assertTrue(any("100%" in text for text, _ in spans), spans)
                self.assertTrue(any("356" in text for text, _ in spans), spans)
                for i, (text, rect) in enumerate(spans):
                    self.assertFalse(any(rect.intersects(QRectF(item)) for item, _ in row.itemRects), text)
                    for other, bounds in spans[:i]:
                        self.assertFalse(rect.intersects(bounds), (text, other, rect, bounds))
