from itertools import combinations
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QFontMetrics, QHelpEvent

from app.components import career_widgets, match_detail_widgets
from app.components.rating_text import matchTags, scoreLabel
from app.lol.player_rating import rateMatch, recentRating
from tests.layout_case import LOCALES, PAGE_WIDTH, LayoutTestCase


ICON = 'app/resource/images/champion-0.png'


def ratedRow():
    players = []
    for pid in range(1, 11):
        players.append(dict(participantId=pid, teamId=100 if pid <= 5 else 200,
                            win=pid <= 5, kills=pid, deaths=pid % 4, assists=7,
                            totalDamageDealtToChampions=2400 * pid, totalDamageTaken=2000 * pid,
                            totalHeal=1200 * pid, goldEarned=800 * pid, visionScore=5 * pid,
                            neutralMinionsKilled=10, totalMinionsKilled=20 * pid, enemyMissingPings=pid,
                            largestMultiKill=3 if pid == 5 else 0, tripleKills=int(pid == 5),
                            doubleKills=int(pid == 5), quadraKills=0, pentaKills=0))
    match = dict(queueId=420, mapId=11, gameDuration=1800, gameType='MATCHED_GAME', participants=players)
    rating = rateMatch(match)[5]
    roster = [dict(teamId=p['teamId'], name=f"Example Player {p['participantId']}",
                   championIcon=ICON, puuid=str(p['participantId'])) for p in players]
    return dict(gameId=101, gameType='MATCHED_GAME', mapId=11, queueId=420,
                name='Ranked Solo/Duo', timeStamp=1700000000000, durationSecs=1800,
                championId=1, championIcon=ICON, spell1Icon=ICON, spell2Icon=ICON,
                itemIds=[1] * 7, itemIcons=[ICON] * 7, champLevel=18, win=True, kills=5,
                deaths=1, assists=7, kp=.8, multiKill=3, badge='MVP', opScore=8.2,
                scoreRank=1, scorePlayers=10, cs=110, gold=4000, damage=12000,
                visionScore=25, participants=roster, rating=rating)


class CareerRatingsTest(LayoutTestCase):
    def hover(self, widget, rect, module):
        pos = rect.center()
        with patch.object(module.RichToolTip, 'showText') as show:
            self.app.sendEvent(widget, QHelpEvent(QEvent.ToolTip, pos, widget.mapToGlobal(pos)))
            return show.call_args.args[1] if show.called else ''

    def test_recent_ratings_appear_on_refresh_and_fit_all_locales(self):
        row = ratedRow()
        rows = [dict(row, gameId=gameId) for gameId in range(5)]
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                card = career_widgets.RecentSummaryCard()
                self.show(card, PAGE_WIDTH)
                card.updateGames(rows)
                card.grab()
                expected = scoreLabel(recentRating(rows))
                self.assertTrue(expected)
                self.assertEqual(card.ratingLabel, expected)
                self.assertNotIn('Akari', expected)
                self.assertGreater(card.height(), card.HEIGHT)
                self.assertGreater(len(card.ratingTips), 3)
                targets = [rect for rect, _ in card.ratingTips]
                for target in targets:
                    self.assertTrue(card.rect().contains(target), target)
                    self.assertGreater(target.top(), card.FORM_Y + card.TILE)
                for a, b in combinations(targets, 2):
                    self.assertFalse(a.intersects(b))
                self.assertTrue(self.hover(card, targets[0], career_widgets))

                card.updateGames([])
                card.grab()
                self.assertFalse(card.ratingLabel or card.ratingTips)
                self.assertEqual(card.height(), card.HEIGHT)

    def test_match_rating_preserves_award_and_keeps_tags_out_of_other_columns(self):
        game = ratedRow()
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                row = career_widgets.CareerGameRow(game, '5')
                self.show(row)
                for width in (match_detail_widgets.TABLE_MIN_W, PAGE_WIDTH, 1184):
                    row.resize(width, row.HEIGHT)
                    row.grab()
                    self.assertEqual(row.opScore, 8.2)
                    self.assertIn('8.2', self.hover(row, row.scoreRect, career_widgets))
                    labels = [label for label, _ in matchTags(game['rating'])]
                    self.assertTrue(labels, locale)
                    self.assertTrue(row.ratingTagTips, (locale, width))
                    exclusions = [row.scoreRect, row.infoRect, row.statsRect, row.expandRect()]
                    exclusions += [rect for rect, _ in row.itemRects + row.playerRects]
                    for target, tip in row.ratingTagTips:
                        self.assertTrue(row.rect().contains(target), target)
                        self.assertFalse(any(target.intersects(rect) for rect in exclusions))
                        self.assertEqual(self.hover(row, target, career_widgets), tip)

                game['remake'] = True
                row.refreshDetail()
                row.grab()
                self.assertFalse(row.ratingTagTips or row.ratingTags)
                game['remake'] = False

    def test_detail_score_cell_explains_rating_without_requiring_legacy_rank(self):
        game = ratedRow()
        player = {**game, 'summonerName': 'Example Player'}
        for rank in (None, 1):
            with self.subTest(rank=rank):
                row = match_detail_widgets.DetailPlayerRow(dict(player, scoreRank=rank), 12000, 10000, 1800)
                self.show(row, match_detail_widgets.TABLE_MIN_W)
                row.grab()
                self.assertEqual(row.height(), row.HEIGHT)
                self.assertFalse(row.scoreRect.isEmpty())
                tip = self.hover(row, row.scoreRect, match_detail_widgets)
                self.assertTrue(row.ratingTip)
                self.assertIn(row.ratingTip, tip)
                if rank:
                    self.assertIn('8.2', tip)

    def test_match_does_not_repeat_a_multikill_already_in_its_rating_tags(self):
        data = ratedRow()
        label = QCoreApplication.translate("GameTags", "Triple kill")
        row = career_widgets.CareerGameRow(data, '5')
        row.resize(1184, row.HEIGHT)
        with patch.object(career_widgets, 'drawText', wraps=career_widgets.drawText) as text, \
                patch.object(career_widgets, 'drawTag', wraps=career_widgets.drawTag) as tag:
            row.grab()
        labels = [call.args[2] for painter in (text, tag) for call in painter.call_args_list]
        self.assertEqual(labels.count(label), 1)

    def test_translated_newest_caption_fits_above_rating_tags(self):
        self.enterContext(self.translated("fr_FR"))
        card = career_widgets.RecentSummaryCard()
        card.updateGames([ratedRow()])
        self.show(card, PAGE_WIDTH)
        with patch.object(career_widgets, 'drawText', wraps=career_widgets.drawText) as text:
            card.clearPaintCache()
            card.grab()
        caption = card.tr("Newest first")
        rect, font = next((call.args[1], call.args[3]) for call in text.call_args_list if call.args[2] == caption)
        self.assertGreaterEqual(rect.width(), QFontMetrics(font).horizontalAdvance(caption))
