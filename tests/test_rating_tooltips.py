"""Verify the full rating tooltip fits on supported small screens."""
from unittest.mock import patch

from PySide6.QtCore import QRect

from app.components.rating_text import matchRatingTip, matchTags
from app.components import rich_tooltip
from app.components.rich_tooltip import RichToolTip
from app.lol.player_rating import rateMatch
from app.view.game_info_interface import GameRow
from tests.layout_case import LOCALES, LayoutTestCase
from tests.test_player_card_ratings import ratingGame
from tests.test_player_rating import game, maxed


def leaderRating():
    match = maxed(game())
    for participant in match['participants']:
        participant.update(damageDealtToTurrets=1, totalDamageShieldedOnTeammates=1,
                           timeCCingOthers=1)
    match['participants'][0].update(
        kills=30, totalDamageDealtToChampions=100000, totalDamageTaken=60000, totalHeal=55000,
        goldEarned=25000, damageDealtToTurrets=15000, totalDamageShieldedOnTeammates=10000,
        timeCCingOthers=110, pentaKills=1, quadraKills=2, tripleKills=4, doubleKills=7,
        challenges={'soloKills': 2, 'maxCsAdvantageOnLaneOpponent': 40,
                    'knockEnemyIntoTeamAndKill': 6, 'killsNearEnemyTurret': 6,
                    'killsUnderOwnTurret': 5})
    match['participants'][5]['timeCCingOthers'] = 120
    return rateMatch(match)[1]


class RatingTooltipTest(LayoutTestCase):
    def test_full_game_row_tooltip_fits_on_small_screens_in_each_language(self):
        rating = leaderRating()
        self.assertEqual(len(rating['tags']), 20)
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                gameData = dict(ratingGame(), rating=rating, opScore=8.9, time='2027-01-02 06:35',
                                position='Support', duration='30m 55s', champLevel=18, kp=.88, cs=360)
                row = GameRow(gameData)
                self.addCleanup(row.deleteLater)
                tip = RichToolTip()
                self.addCleanup(tip.deleteLater)
                self.addCleanup(tip._hide)
                for available in (QRect(0, 0, 1280, 650), QRect(-1486, -50, 1536, 810)):
                    with self.subTest(available=available), patch.object(rich_tooltip, 'QGuiApplication') as gui:
                        gui.screenAt.return_value.availableGeometry.return_value = available
                        tip._show(available.bottomRight(), row.rowTip, row, row.rect(), 1000)
                        self.assertTrue(available.contains(tip.geometry()), tip.geometry())
                        self.assertLessEqual(tip.height(), available.height())
                        self.assertLessEqual(tip.width(), available.width())
                        for pos in (available.topLeft(), available.center(), available.bottomRight()):
                            tip._place(pos, available)
                            self.assertTrue(available.contains(tip.geometry()), tip.geometry())
                rendered = tip.doc.toPlainText().replace('\xa0', ' ').replace('\u2060', '')
                lines = self.visibleLines(tip.doc)
                for tag, (label, details) in zip(rating['tags'], matchTags(rating), strict=True):
                    if not tag['scope']:
                        self.assertTrue(any(label in line for line in lines), label)
                        continue
                    scope, value, *shares = details.split('  ·  ')
                    self.assertIn(scope, rendered)
                    self.assertTrue(any(value.replace('  ', ' ') in line for line in lines), value)
                    for share in shares:
                        self.assertIn(share, rendered)
                self.assertIn('8.9', rendered)
                self.assertIn('2027-01-02 06:35', rendered)

    @staticmethod
    def visibleLines(doc):
        block = doc.begin()
        lines = []
        while block.isValid():
            layout = block.layout()
            for index in range(layout.lineCount()):
                line = layout.lineAt(index)
                start = line.textStart()
                end = start + line.textLength()
                lines.append(block.text()[start:end].replace('\xa0', ' ').replace('\u2060', ''))
            block = block.next()
        return lines

    def test_missing_rating_keeps_match_hover_and_ordinary_tooltip_width(self):
        self.assertEqual(matchRatingTip(None), '')
        self.assertEqual(matchRatingTip({'total': None, 'tags': []}), '')
        row = GameRow(dict(ratingGame(), rating=None, opScore=8.9))
        self.addCleanup(row.deleteLater)
        tip = RichToolTip()
        self.addCleanup(tip.deleteLater)
        tip._text = row.rowTip
        tip._layoutText()
        ordinary = tip.size()
        tip._layoutText(QRect(0, 0, 1280, 650))
        self.assertEqual(tip.size(), ordinary)
        self.assertIn('8.9', tip.doc.toPlainText())
