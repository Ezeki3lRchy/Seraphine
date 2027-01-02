"""Ratings, priority tags, hover details, and privacy on the five-column Game Information page."""
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QHelpEvent

from app.components.rating_text import matchRatingTip, recentTags, scoreLabel, scoreTip
from app.view import game_info_interface as gi
from tests.layout_case import LOCALES, LayoutTestCase
from tests.test_game_info_layout import TextPainter
from tests.test_premade_cards import player, team


def ratingGame(gameId=1):
    # The aggregate would earn 6.79 from these components after recalculating KDA and wins.
    return dict(gameId=gameId, championId=1, gameType='MATCHED_GAME', queueId=420,
                win=True, remake=False, kills=1, deaths=2, assists=2, scoreRank=5, scorePlayers=10,
                name='Ranked Solo/Duo', shortTime='12/21', durationSecs=1855, itemIcons=[],
                rating={
                    'total': 6.79,
                    'count': 1,
                    'parts': {'kda': 0, 'win': 1, 'damage': 1.70, 'taken': .85, 'heal': .62,
                              'cs': .88, 'gold': .62, 'kp': .72, 'vision': .40},
                    'metrics': {'kills': 1, 'deaths': 2, 'assists': 2, 'csPerMinute': 7.2,
                                'damageShare': .26, 'takenShare': .23, 'goldShare': .14, 'vision': 18,
                                'missingPings': 3, 'damageGoldEfficiency': 1.82, 'solo': 2,
                                'killDamageEfficiency': .60},
                    'tags': [{'kind': 'damage', 'value': 25000, 'scope': 'game', 'share': .26}],
                })


class PlayerCardRatingsTest(LayoutTestCase):
    def paint(self, header):
        with patch.object(gi, 'QPainter', TextPainter), patch.object(TextPainter, 'spans', [], create=True):
            header._cacheKey = None
            self.assertFalse(header.grab().isNull())
            return TextPainter.spans

    def tooltipAt(self, widget, point):
        with patch.object(gi.RichToolTip, 'showText') as tip:
            event = QHelpEvent(QEvent.ToolTip, point, widget.mapToGlobal(point))
            self.assertTrue(QCoreApplication.sendEvent(widget, event))
            tip.assert_called_once()
            return tip.call_args.args[1]

    def test_priority_tags_and_rating_fit_with_five_columns(self):
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                info = [dict(player(i, [ratingGame()]), isSelf=i == 1, encounters=(100, {100: 100}))
                        for i in range(1, 6)]
                page = gi.GameInfoInterface()
                page.updateAllySummoners(team(*info))
                self.show(page, 1440 - 250)
                self.assertEqual(page.allyScrollArea.horizontalScrollBar().maximum(), 0)
                headers = [column.header for column in page.allyView.items.values()]
                self.assertEqual({header.height() for header in headers}, {gi.PlayerHeader.HEIGHT})
                for header in headers:
                    spans = self.paint(header)
                    score, *_, overflow = (text for text, rect in spans if rect.top() >= 256)
                    self.assertEqual(score, scoreLabel(header.rating))
                    self.assertIn('6.79', score)
                    self.assertNotIn('/', score)
                    self.assertTrue(overflow.startswith('+'))
                    visible = {text for text, _ in spans}
                    labels = [label for label, _ in recentTags(header.rating)]
                    self.assertTrue(set(labels[:5]) <= visible, spans)
                    self.assertEqual(header.tr('Last teammate') in visible, not header.info['isSelf'])
                    cardTips = [(rect, tip) for rect, tip in header.tips if rect.top() >= 256]
                    for i, (rect, tip) in enumerate(cardTips):
                        self.assertTrue(header.rect().contains(rect))
                        self.assertFalse(any(rect.intersects(other) for other, _ in cardTips[:i]), tip)
                    self.assertEqual(self.tooltipAt(header, cardTips[0][0].center()), scoreTip(header.rating))
                    additional = self.tooltipAt(header, cardTips[-1][0].center())
                    for label, tip in recentTags(header.rating)[-int(overflow[1:]):]:
                        self.assertIn(label, additional)
                        for line in tip.splitlines():
                            self.assertIn(line, additional)

    def test_ratings_refresh_from_latest_matches_and_leave_missing_tags_absent(self):
        game = ratingGame()
        sample = game.pop('rating')
        header = gi.PlayerHeader(player(1, [game]))
        header.resize(gi.COLUMN_MIN_WIDTH - 16, header.height())
        self.addCleanup(header.deleteLater)
        self.assertFalse(scoreLabel(header.rating))
        self.assertFalse(any(rect.top() >= 256 for _, rect in self.paint(header)))

        sample['metrics'].pop('missingPings')
        game['rating'] = sample
        header.refreshScores()
        texts = {text for text, _ in self.paint(header)}
        self.assertIn(scoreLabel(header.rating), texts)
        self.assertFalse(any(tag['kind'] == 'missingPings' for tag in header.rating['tags']))
        with patch.object(gi, 'recentRating', side_effect=AssertionError('painting recalculates ratings')):
            self.paint(header)

    def test_relation_is_hidden_in_streamer_mode_and_stats_remain(self):
        own = dict(player(1), isSelf=True, encounters=(24, {24: 100}))
        info = dict(player(2, [ratingGame()]), name='Private name', encounters=(24, {24: 200}),
                    recentlyChampionName='Private champion')
        page = gi.GameInfoInterface()
        page.updateAllySummoners(team(own))
        page.updateEnemySummoners(team(info))
        self.show(page, 1190)
        header = page.enemyView.items[2].header
        self.assertIn('Last opponent', {text for text, _ in self.paint(header)})
        header.setStreamAlias('Enemy 1')
        self.assertEqual(header.tips, [])
        texts = {text for text, _ in self.paint(header)}
        self.assertIn(scoreLabel(header.rating), texts)
        self.assertNotIn('Last opponent', texts)
        aggregate = ' '.join(tip for _, tip in header.tips)
        self.assertNotIn('opposite teams', aggregate)
        self.assertNotIn('Private name', aggregate)
        self.assertNotIn('Private champion', aggregate)

    def test_encounters_require_both_active_players_and_compare_their_newest_matches(self):
        page = gi.GameInfoInterface()
        self.show(page, 1190)
        own = dict(player(1), isSelf=True, encounters=(25, {25: 100, 24: 100}))
        rival = dict(player(2), fateFlag='ally', encounters=(24, {24: 200}))
        fresh = dict(player(3), encounters=(25, {25: 200}))
        same = dict(player(4), encounters=(25, {25: 100}))
        page.updateEnemySummoners(team(rival, fresh, same))
        labels = {'Met before', 'Last opponent', 'Last teammate'}

        def shown(card):
            return labels & {t for t, _ in self.paint(card)}

        enemies = page.enemyView.items
        self.assertTrue(all(not shown(c.header) for c in enemies.values()))
        self.assertEqual({c.header.height() for c in enemies.values()}, {gi.PlayerHeader.BASE_HEIGHT})
        page.updateAllySummoners(team(own))
        self.assertEqual(shown(enemies[2].header), {'Met before'})
        self.assertEqual(shown(enemies[3].header), {'Last opponent'})
        self.assertEqual(shown(enemies[4].header), {'Last teammate'})
        self.assertFalse(shown(page.allyView.items[1].header))
        self.assertEqual({c.header.height() for c in enemies.values()}, {gi.PlayerHeader.HEIGHT})

        page.resetPlayerTags([own], [fresh])
        self.assertFalse(shown(enemies[2].header))
        self.assertEqual(shown(enemies[3].header), {'Last opponent'})
        page.clearAlly()
        self.assertTrue(all(not shown(c.header) for c in enemies.values()))
        self.assertEqual({c.header.height() for c in enemies.values()}, {gi.PlayerHeader.BASE_HEIGHT})

    def test_lobby_compares_players_from_the_same_lobby_only(self):
        page = gi.GameInfoInterface()
        self.show(page, 1190)
        own = dict(player(1), isSelf=True, encounters=(25, {25: 100}))
        friend = dict(player(2), encounters=(25, {25: 100}))
        page.updateEnemySummoners(team(friend))
        page.updateAllySummoners(dict(team(own, friend), isLobby=True))
        ally = page.allyView.items[2].header
        stale = page.enemyView.items[2].header
        self.assertIn('Last teammate', {t for t, _ in self.paint(ally)})
        self.assertNotIn('Last teammate', {t for t, _ in self.paint(stale)})

    def test_zero_rating_remains_visible_and_long_tags_are_shown_in_hover(self):
        game = ratingGame()
        game['win'] = False
        sample = game['rating']
        sample['total'] = 0
        sample['parts'] = dict.fromkeys(sample['parts'], 0)
        sample['metrics'] = {'kills': 0, 'deaths': 1, 'assists': 0}
        header = gi.PlayerHeader(player(1, [game]))
        self.addCleanup(header.deleteLater)
        header.resize(gi.COLUMN_MIN_WIDTH - 16, header.height())
        labels = ['補刀統計' * 25 + f' {i}' for i in range(12)]
        with patch.object(gi, 'recentTags', return_value=[(label, label) for label in labels]):
            spans = self.paint(header)
        self.assertIn('Score 0.00', {text for text, _ in spans})
        added = [(text, rect) for text, rect in spans if rect.top() >= 256]
        self.assertTrue(all(header.rect().contains(rect.toAlignedRect()) for _, rect in added), added)
        self.assertLess(len(added), len(labels))
        overflowRect, _ = header.tips[-1]
        hidden = int(added[-1][0][1:])
        self.assertEqual(self.tooltipAt(header, overflowRect.center()), '\n'.join(labels[-hidden:]))

    def test_match_hover_keeps_the_match_score_and_adds_rating_details(self):
        game = dict(ratingGame(), opScore=7.2)
        row = gi.GameRow(game)
        self.addCleanup(row.deleteLater)
        self.assertIn('Match score: 7.2  (#5 / 10)', row.rowTip)
        self.assertIn(matchRatingTip(game['rating']), row.rowTip)
        self.assertNotIn('Akari', row.rowTip)
        self.assertNotIn('Seraphine score', row.rowTip)
        game['rating'] = None
        row.refreshScores()
        self.assertNotIn(matchRatingTip(ratingGame()['rating']), row.rowTip)
