"""What the Career page paints for a player from OP.GG, and what a client page keeps.

- A badge that a full game gave to a row stays while the same player is shown.
- The season views use the listed games played since the season start; the match list
  shows every listed game.
- The Tier graph card is left out on an OP.GG page without a linked client puuid.
- The summary card and the Performance panel are left out on an OP.GG page whose list
  request failed, and shown by the next paint that has a list.
- The Champions view tooltips of an OP.GG page name what OP.GG gives.
- An Arena row of a client page still opens, with the game asked from the client.

Built on OpggPageCase (tests/test_career_opgg.py): OP.GG and the static data are fakes, a
request to the client raises unless a test puts a client stand-in in its place, and no test
makes a network request.
"""
import asyncio
import os
import re
import sys
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.components import career_widgets, paint, performance_widget
from app.lol import (champion_stats, opgg_source, peak_rank, rank_history, saved_players,
                     season_stats, static_source, tools)
from app.view import career_interface, search_interface
from tests.test_career_opgg import ICON, NOW, OpggPageCase, detailPuuid, run
from tests.test_opgg_source import (NAME, PLAYER, REGION, SECOND, SOLO, TAG, changed,
                                    fixtureText, playerTexts)

# the fixture game seen from the page of its best loser: the list gives this player the
# 10th place of the game, the full game gives the SVP badge
VIEWER = "opgg:na:Player Four#TEST"
RANKED_GAMES = 571 + 561  # wins and losses of the fixture player's Solo/Duo rank


class KeptBadgeTest(OpggPageCase):
    """a badge found by loading a full game stays while the same player is shown"""

    def setUp(self):
        super().setUp()
        self.viewerTexts = playerTexts("Player Four", detailPuuid("Player Four"))
        self.opgg.add(REGION, "Player Four", TAG, *self.viewerTexts)
        self.load(VIEWER)
        self.assertBadge(None)
        self.expand(SOLO)
        self.assertBadge('SVP')

    def expand(self, gameId):
        async def go():
            self.page.toggleMatch(gameId)
            await self.page.detailTask

        run(go())

    def assertBadge(self, badge, svp=None):
        """
        the row of the fixture game, and the counts of the summary card and of the Play style
        view's Recent score tile; the other row has none
        """
        first, second = self.rows()
        self.assertEqual((first.gameId, second.gameId), (SOLO, SECOND))
        self.assertEqual(first.game['badge'], badge)
        self.assertEqual(first.tags, [(badge or "10th", mock.ANY)])
        self.assertIsNone(second.game['badge'])
        counts = (int(badge == 'MVP'), int(badge == 'SVP'))
        summary = self.page.summaryCard.summary
        self.assertEqual((summary['mvp'], summary['svp']), counts)
        recent = self.page.playStyleView.profile()['recent']
        self.assertEqual((recent['mvp'], recent['svp']), counts)

    def test_the_refresh_button_keeps_it(self):
        page = self.page
        asked = len(self.opgg.calls)
        run(page.refresh.__wrapped__(page, force=True))
        # the profile and the list were asked again, the full game was not
        self.assertEqual(len(self.opgg.calls), asked + 2)
        self.assertEqual(self.opgg.tools().count(opgg_source.DETAIL_TOOL), 1)
        self.assertIsNone(page.detailPanel)
        self.assertBadge('SVP')
        # and again
        run(page.refresh.__wrapped__(page, force=True))
        self.assertBadge('SVP')

    def test_a_reload_of_the_same_player_keeps_it(self):
        self.load(VIEWER)
        self.assertBadge('SVP')
        run(self.page.refresh.__wrapped__(self.page))
        self.assertBadge('SVP')

    def test_the_same_player_under_another_spelling_keeps_it(self):
        self.load("opgg:na:player four#test")
        self.assertEqual(self.page.puuid, VIEWER)
        self.assertBadge('SVP')

    def test_a_filter_change_keeps_it(self):
        page = self.page
        page.queueFilter.setCurrentItem('420')
        page.historyFilters.changed.emit()
        row, = self.rows()
        self.assertEqual((row.gameId, row.game['badge'], row.tags),
                         (SOLO, 'SVP', [("SVP", mock.ANY)]))
        page.queueFilter.setCurrentItem('0')
        page.historyFilters.changed.emit()
        self.assertBadge('SVP')

    def test_a_failed_refresh_keeps_it_and_so_does_the_next_one(self):
        page = self.page
        self.opgg.failure['all'] = 500
        run(page.refresh.__wrapped__(page, force=True))
        self.assertEqual(self.bar()[0], "OP.GG request failed")
        self.assertBadge('SVP')
        del self.opgg.failure['all']
        run(page.refresh.__wrapped__(page, force=True))
        self.assertBadge('SVP')

    def test_a_badge_the_list_gives_is_not_replaced_by_the_kept_one(self):
        _, matches = self.viewerTexts
        self.opgg.add(REGION, "Player Four", TAG, matches=changed(
            matches, ('"LOSE",3.04,10,', '"WIN",3.04,1,')))
        run(self.page.refresh.__wrapped__(self.page, force=True))
        self.assertBadge('MVP')

    def test_opening_another_player_drops_it(self):
        page = self.page
        # the same game is on the other player's list, where the list gives the 10th place
        self.load(PLAYER)
        self.assertEqual(page.puuid, PLAYER)
        self.assertBadge(None)
        self.assertEqual(page._opggBadges, {})
        self.load(VIEWER)
        self.assertEqual(page.puuid, VIEWER)
        self.assertBadge(None)

    def test_the_offline_home_drops_it(self):
        self.page.showOfflineHome()
        self.assertEqual(self.page._opggBadges, {})
        self.load(VIEWER)
        self.assertBadge(None)


class SeasonStartTest(OpggPageCase):
    """the season views take the listed games since the season start; the list shows all"""

    def stamps(self):
        """start times in ms of the two fixture games, the older one first"""
        self.load()
        newer, older = (row.game['timeStamp'] for row in self.rows())
        self.assertLess(older, newer)
        return older, newer

    def reload(self, seasonStart):
        self.patch(season_stats, 'seasonStart', lambda now=None: seasonStart)
        asked = len(self.opgg.calls)
        self.assertIs(self.load(), True)
        self.assertEqual(len(self.opgg.calls), asked)  # the answers come from the cache

    def assertBothRowsListed(self):
        page = self.page
        self.assertEqual([row.gameId for row in self.rows()], [SOLO, SECOND])
        self.assertEqual(page.recent20GamesLabel.text(), "Recent matches (Last 2 games)")
        self.assertEqual(self.listTexts(), [])
        self.assertEqual(page.performancePanel.recent['games'], 2)
        self.assertEqual(page.summaryCard.summary['games'], 2)
        # the season column of the Performance panel comes from the rank's wins and losses
        self.assertEqual(page.performancePanel.seasonSource, 'ranked')
        self.assertEqual(page.performancePanel.season['games'], RANKED_GAMES)
        self.assertNoBar()
        self.assertNoClientRequest()

    def test_a_season_start_between_the_two_games_leaves_the_older_one_out(self):
        older, newer = self.stamps()
        self.reload((older + newer) / 2)
        page = self.page
        self.assertBothRowsListed()
        self.assertEqual([game['gameId'] for game in page._opgg['season']], [SOLO])
        for view in (page.playStyleView, page.championsView):
            self.assertEqual((view.source, view.capped, view.state), ('opgg', False, 'ready'))
            self.assertEqual([game['gameId'] for game in view.games], [SOLO])
        self.assertEqual(page.championsView.profiles[None]['total']['games'], 1)

    def test_a_game_that_started_at_the_season_start_is_in(self):
        older, _ = self.stamps()
        self.reload(older)
        self.assertBothRowsListed()
        for view in (self.page.playStyleView, self.page.championsView):
            self.assertEqual([game['gameId'] for game in view.games], [SOLO, SECOND])

    def test_a_season_start_after_both_games_empties_both_season_views(self):
        _, newer = self.stamps()
        self.reload(newer + 1)
        page = self.page
        self.assertBothRowsListed()
        self.assertEqual(page._opgg['season'], [])
        for view in (page.playStyleView, page.championsView):
            self.assertEqual((view.state, list(view.games)), ('empty', []))
        self.assertIsNone(page.playStyleIconTask)
        self.assertEqual(page.championIconTasks, [])


def clientStandIn():
    """the connector of a connected client, for the first stage of a Career page"""
    async def getSummonerByPuuid(puuid):
        return {'puuid': puuid, 'gameName': 'Client Player', 'tagLine': 'C1',
                'profileIconId': 1, 'summonerLevel': 30, 'xpSinceLastLevel': 0,
                'xpUntilNextLevel': 1, 'privacy': 'PUBLIC'}

    return types.SimpleNamespace(
        manager=None, maxRefCnt=2, hasClientData=True, gameDetails={},
        adoptStaticManager=mock.Mock(),
        getSummonerByPuuid=getSummonerByPuuid,
        getSummonerGamesByPuuid=mock.AsyncMock(return_value={'gameCount': 0, 'games': []}),
        getRankedStatsByPuuid=mock.AsyncMock(return_value={}),
        getProfileIcon=mock.AsyncMock(return_value=ICON))


class ClientCase(OpggPageCase):
    """OpggPageCase with a client stand-in that a test can put in the connector's place"""

    def setUp(self):
        super().setUp()
        self.client = clientStandIn()
        self.patch(rank_history, 'record', mock.Mock())
        self.patch(rank_history, 'history', mock.Mock(return_value=[]))
        self.patch(saved_players, 'refresh', mock.Mock(return_value=False))
        self.patch(peak_rank, 'fetchHighs', mock.AsyncMock(return_value=None))

    def useClient(self):
        self.client.manager = static_source.manager
        for module in (career_interface, tools):
            self.patch(module, 'connector', self.client)

    async def backgroundDone(self):
        """the second stage of a client page ran to its end"""
        page = self.page
        await asyncio.gather(*(t for t in (page.peakRankTask, page.detailsTask) if t))
        await asyncio.gather(*(t for t in (page.teammatesTask, page.laningTask,
                                           page.avgRankTask, page.seasonTask) if t))


class TierGraphCardTest(ClientCase):
    """the card is left out only on an OP.GG page without a linked client puuid"""

    def test_a_client_page_after_an_opgg_page_shows_the_card_again(self):
        page = self.page
        self.load()
        self.assertIsNone(opgg_source.clientPuuidOf(PLAYER))
        self.assertTrue(page.tierGraphCard.isHidden())
        self.assertIsNone(page.tierGraphCard.puuid)

        self.useClient()

        async def go():
            result = await page.updateInterface(puuid='client-puuid')
            await self.backgroundDone()
            return result

        self.assertIs(run(go()), True)
        self.assertFalse(page.isOpggPage())
        self.assertFalse(page.tierGraphCard.isHidden())
        self.assertEqual(page.tierGraphCard.puuid, 'client-puuid')

    def test_a_linked_opgg_page_shows_it_and_the_next_unlinked_one_does_not(self):
        page = self.page
        self.opgg.add(REGION, "Player Two", TAG, *playerTexts("Player Two", "fixturePuuidOther"))
        opgg_source.linkClientPuuid(PLAYER, 'client-puuid-one')
        self.load()
        self.assertFalse(page.tierGraphCard.isHidden())
        self.assertEqual(page.tierGraphCard.puuid, 'client-puuid-one')
        self.load("opgg:na:Player Two#TEST")
        self.assertTrue(page.tierGraphCard.isHidden())
        self.assertIsNone(page.tierGraphCard.puuid)
        self.assertEqual(page.tierGraphCard.histories, {})


def overviewTexts(page):
    """
    Every text the cards of the Overview draw in one repaint of the scroll area's content
    (rank cards, summary card, Performance panel, game rows); a hidden card draws nothing
    """
    texts, errors = [], []
    real = paint.drawText

    def record(p, rect, string, *args, **kwargs):
        texts.append(string)
        return real(p, rect, string, *args, **kwargs)

    # these two keep their last painting: without it each draws its texts when it is painted
    page.summaryCard._cacheKey = page.performancePanel._cacheKey = None
    # a Python error inside a paint event is printed, not raised: collect it
    with mock.patch.object(paint, 'drawText', record), \
            mock.patch.object(career_widgets, 'drawText', record), \
            mock.patch.object(performance_widget, 'drawText', record), \
            mock.patch.object(sys, 'excepthook', lambda *args: errors.append(args[1])), \
            mock.patch.object(sys, 'unraisablehook', lambda hook: errors.append(hook.exc_value)):
        page.scrollContent.grab()
    if errors:
        raise errors[0]
    return texts


class FailedListCardsTest(ClientCase):
    """
    After a failed list request the number of recent games is not known: the summary card
    and the Performance panel, which would count 0 games, are left out until a paint has a
    list. A page where OP.GG lists no game and a client page show both
    """

    LIST_FAILED = "Could not load the matches from OP.GG."
    SEASON = " vs season %d ranked games" % RANKED_GAMES

    def failList(self):
        self.opgg.failure[opgg_source.MATCHES_TOOL] = 500

    def refresh(self):
        run(self.page.refresh.__wrapped__(self.page, force=True))

    def loadClientPage(self, puuid='client-puuid'):
        async def go():
            result = await self.page.updateInterface(puuid=puuid)
            await self.backgroundDone()
            return result

        self.assertIs(run(go()), True)

    def counts(self, texts):
        """the lines of the two cards that count the recent games"""
        return [text for text in texts if re.match(r"(Last|Recent) \d+ games", text)]

    def assertCardsLeftOut(self):
        page = self.page
        self.assertEqual(self.listTexts(), [self.LIST_FAILED])
        texts = overviewTexts(page)
        self.assertEqual(self.counts(texts), [])
        self.assertNotIn("Performance", texts)
        for card in (page.summaryCard, page.performancePanel):
            self.assertTrue(card.isHidden())
            self.assertFalse(card.isVisibleTo(page.scrollContent))
        # the cards that are known are painted
        self.assertIn("Ranked Solo/Duo", texts)
        self.assertFalse(page.soloCard.isHidden())

    def assertCardsShown(self, games, record, season=SEASON):
        """both cards are painted and count `games` recent games"""
        page = self.page
        texts = overviewTexts(page)
        self.assertEqual(self.counts(texts),
                         [f"Last {games} games   {record}", f"Recent {games} games{season}"])
        self.assertIn("Performance", texts)
        for card in (page.summaryCard, page.performancePanel):
            self.assertFalse(card.isHidden())
            self.assertTrue(card.isVisibleTo(page.scrollContent))
        self.assertNotIn(self.LIST_FAILED, self.listTexts())

    def test_a_failed_list_leaves_out_the_summary_card_and_the_performance_panel(self):
        self.failList()
        self.assertIs(self.load(), True)
        self.assertPagePainted()
        self.assertEqual(self.rows(), [])
        self.assertCardsLeftOut()
        # the two season views keep their line
        self.assertEqual(self.page.playStyleView.notice, self.LIST_FAILED)
        self.assertEqual(self.page.championsView.emptyTexts(), (self.LIST_FAILED, None))
        # a filter change paints the list area again and shows neither card
        self.page.queueFilter.setCurrentItem('420')
        self.page.historyFilters.changed.emit()
        self.assertCardsLeftOut()
        self.assertNoBar()
        self.assertNoClientRequest()

    def test_a_refresh_that_brings_the_list_shows_both_again(self):
        self.failList()
        self.load()
        self.assertCardsLeftOut()

        del self.opgg.failure[opgg_source.MATCHES_TOOL]
        self.refresh()

        self.assertEqual([row.gameId for row in self.rows()], [SOLO, SECOND])
        self.assertCardsShown(2, "0W 2L")

    def test_a_list_that_fails_on_a_refresh_takes_both_away(self):
        self.load()
        self.assertCardsShown(2, "0W 2L")

        self.failList()
        self.refresh()

        self.assertEqual(self.rows(), [])
        self.assertCardsLeftOut()

    def test_a_page_where_opgg_lists_no_game_keeps_both(self):
        """OP.GG answered with an empty list: 0 recent games is true"""
        self.opgg.add(REGION, NAME, TAG, matches=fixtureText("opgg_matches_empty.txt"))
        self.load()
        self.assertEqual(self.listTexts(), ["OP.GG has no recent matches for this player."])
        self.assertCardsShown(0, "0W 0L")
        # also right after a failed list
        self.failList()
        self.refresh()
        self.assertCardsLeftOut()
        del self.opgg.failure[opgg_source.MATCHES_TOOL]
        self.refresh()
        self.assertEqual(self.listTexts(), ["OP.GG has no recent matches for this player."])
        self.assertCardsShown(0, "0W 0L")

    def test_another_opgg_player_with_a_list_shows_both_again(self):
        self.opgg.add(REGION, "Player Two", TAG, *playerTexts("Player Two", "fixturePuuidOther"))
        self.failList()
        self.load()
        self.assertCardsLeftOut()

        del self.opgg.failure[opgg_source.MATCHES_TOOL]
        self.load("opgg:na:Player Two#TEST")

        self.assertEqual(self.page.puuid, "opgg:na:Player Two#TEST")
        self.assertCardsShown(2, "0W 2L")

    def test_a_load_that_paints_no_page_leaves_both_as_they_are(self):
        """a failed profile request shows a bar and the page shown before"""
        self.failList()
        self.load()
        self.opgg.failure['all'] = 500
        self.refresh()
        self.assertEqual(self.bar()[0], "OP.GG request failed")
        self.assertCardsLeftOut()

        self.opgg.failure.clear()
        self.refresh()
        self.assertCardsShown(2, "0W 2L")
        self.opgg.failure['all'] = 500
        self.refresh()
        self.assertCardsShown(2, "0W 2L")

    def test_the_first_hint_then_a_page_with_a_list_shows_both_again(self):
        self.failList()
        self.load()
        self.assertCardsLeftOut()
        self.page.showOfflineHome()
        del self.opgg.failure[opgg_source.MATCHES_TOOL]
        self.load()
        self.assertCardsShown(2, "0W 2L")

    def clientPageAfterTheFailedList(self, clientStart):
        page = self.page
        self.failList()
        self.load()
        self.assertCardsLeftOut()

        if clientStart:
            # what MainWindow does when a client starts, before the client's first load
            page.showClientLoading()
            self.assertFalse(page.progressRing.isHidden())
        self.useClient()
        self.loadClientPage()

        self.assertFalse(page.isOpggPage())
        self.assertEqual(page.name.text(), "Client Player")
        # the client's list is empty: a client page counts 0 games in both cards and in the
        # line above the list
        self.assertEqual(self.listTexts(), ["No matches in this mode"])
        self.assertEqual(page.recent20GamesLabel.text(), "Recent matches (Last 0 games)")
        self.assertCardsShown(0, "0W 0L", season="")
        # a failed client lookup leaves that page as it is
        self.client.getSummonerByPuuid = mock.AsyncMock(return_value={'errorCode': 'x'})
        self.assertIs(self.load('another-client-puuid'), True)
        self.assertEqual(page.puuid, 'client-puuid')
        self.assertCardsShown(0, "0W 0L", season="")

    def test_a_client_page_after_the_failed_list_shows_both_again(self):
        self.clientPageAfterTheFailedList(clientStart=False)

    def test_the_first_page_of_a_client_that_started_after_the_failed_list_shows_both_again(self):
        self.clientPageAfterTheFailedList(clientStart=True)

    def test_a_client_page_shows_both_without_an_opgg_page_before(self):
        self.useClient()
        self.loadClientPage()
        self.assertEqual(self.listTexts(), ["No matches in this mode"])
        self.assertEqual(self.page.recent20GamesLabel.text(), "Recent matches (Last 0 games)")
        self.assertCardsShown(0, "0W 0L", season="")
        self.assertEqual(self.opgg.calls, [])


class ChampionsTooltipTest(OpggPageCase):
    """the Champions view of an OP.GG page names what OP.GG gives"""

    def test_the_column_tooltips_of_an_opgg_page(self):
        self.load()
        view = self.page.championsView
        self.assertEqual((view.source, view.state), ('opgg', 'ready'))
        self.assertEqual([key for key, _, _ in view.columns(1600)],
                         ['champion', 'games', 'winRate', 'kda', 'kp', 'score', 'damage', 'cs',
                          'gold'])
        small = champion_stats.MIN_GAMES
        sort = ("\nClick to sort. Sorting by this column lists champions with fewer than "
                f"{small} games after the others.")
        self.assertEqual(view.columnTip('score'),
                         "Average OP.GG score of the listed games." + sort)
        self.assertEqual(view.columnTip('champion'),
                         "Champions played this season, most played first. Champions with "
                         f"fewer than {small} games are faded.\nClick to sort by name.")
        self.assertEqual(view.columnTip('damage'),
                         "Damage to champions per minute. Summoner's Rift games only." + sort)
        # the scores averaged are OP.GG's scores of the two listed games
        total = view.profiles[None]['total']
        self.assertEqual(total['scoreGames'], 2)
        self.assertAlmostEqual(total['score'], (3.04 + 6.72) / 2)
        self.assertEqual((total['damageShareGames'], total['visionGames'],
                          total['laneLeadGames'], total['multiGames']), (0, 0, 0, 0))
        for champ in view.profiles[None]['champions']:
            self.assertEqual(champ['matchups'], [])


def arenaListGame(gameId):
    """one entry of the client's match list for an Arena game (the player's own participant)"""
    stats = {'champLevel': 18, 'kills': 9, 'deaths': 4, 'assists': 6,
             **{f'item{i}': 0 for i in range(7)}, 'perk0': 0,
             'totalMinionsKilled': 0, 'neutralMinionsKilled': 0, 'goldEarned': 12000,
             'totalDamageDealtToChampions': 30000, 'totalDamageTaken': 25000,
             'visionScore': 0, 'largestMultiKill': 2, 'gameEndedInEarlySurrender': False,
             'win': True, 'subteamPlacement': 2}
    return {'gameId': gameId, 'gameCreation': int(NOW * 1000) - 3600_000, 'gameDuration': 1200,
            'queueId': 1700, 'mapId': 30, 'gameMode': 'CHERRY', 'gameType': 'MATCHED_GAME',
            'participants': [{'participantId': 1, 'teamId': 100, 'championId': 115,
                              'spell1Id': 4, 'spell2Id': 14, 'stats': stats,
                              'timeline': {'lane': 'NONE', 'role': 'NONE'}}]}


def arenaFullGame(gameId):
    """a parsed full Arena game (tools.parseGameDetailData): eight teams, the player's second"""
    def team():
        return {'win': 'Fail', 'bans': [], 'kills': 0, 'deaths': 0, 'assists': 0, 'gold': 0,
                'summoners': [], 'baronIcon': ICON, 'baronKills': 0, 'dragonIcon': ICON,
                'dragonKills': 0, 'riftHeraldIcon': ICON, 'riftHeraldKills': 0, 'hordeKills': 0,
                'inhibitorIcon': ICON, 'inhibitorKills': 0, 'towerIcon': ICON, 'towerKills': 0}

    return {'gameId': gameId, 'mapIcon': ICON, 'gameCreation': "2026/12/20 11:00",
            'gameDuration': "20:00", 'durationSecs': 1200, 'modeName': "Arena",
            'mapName': "Rings of Wrath", 'queueId': 1700, 'win': True, 'cherryResult': 2,
            'remake': False, 'teams': {place * 100: team() for place in range(1, 9)}}


class ClientArenaRowTest(ClientCase):
    """an Arena row of a client page opens its details: the bar "No Arena details" is OP.GG's"""

    GAME_ID = 7001

    def setUp(self):
        super().setUp()
        self.useClient()
        self.client.getChampionIcon = self.client.getSummonerSpellIcon = \
            self.client.getItemIcon = self.client.getRuneIcon = mock.AsyncMock(return_value=ICON)

        async def parse(summoner, rankTask, gamesTask):
            await rankTask
            await gamesTask
            row = await tools.parseGameData(arenaListGame(self.GAME_ID))
            games = {'gameCount': 1, 'wins': 1, 'losses': 0, 'kills': 9, 'deaths': 4,
                     'assists': 6, 'games': [row]}
            return {'name': 'Client Player', 'isPublic': True, 'tagLine': 'C1', 'icon': ICON,
                    'iconId': 1, 'level': 30, 'xpSinceLastLevel': 0, 'xpUntilNextLevel': 1,
                    'puuid': summoner['puuid'], 'rankInfo': {}, 'games': games, 'champions': []}

        self.patch(career_interface, 'parseSummonerData', parse)
        # the second stage of a client page asks nothing in this test
        self.patch(career_interface, 'attachCareerDetails', mock.AsyncMock(return_value={}))
        self.patch(career_interface, 'getRecentTeammates',
                   mock.AsyncMock(return_value={'puuid': 'client-puuid', 'summoners': []}))
        self.patch(career_interface, 'attachLaningScores', mock.AsyncMock())
        self.patch(career_interface, 'attachAverageRanks', mock.AsyncMock())
        self.patch(season_stats, 'fetchSeasonGames', mock.AsyncMock(return_value=(None, '', {})))

        self.raw = {'gameId': self.GAME_ID, 'queueId': 1700}
        self.detailClient = types.SimpleNamespace(
            gameDetails={}, getGameDetailByGameId=mock.AsyncMock(return_value=self.raw))
        self.patch(search_interface, 'connector', self.detailClient)
        self.game = arenaFullGame(self.GAME_ID)
        self.parseDetail = self.patch(search_interface, 'parseGameDetailData',
                                      mock.AsyncMock(return_value=self.game))

    def test_toggle_match_opens_the_panel_and_asks_the_client(self):
        page = self.page

        async def go():
            self.assertIs(await page.updateInterface(puuid='client-puuid'), True)
            await self.backgroundDone()
            row, = self.rows()
            self.assertEqual((row.gameId, row.game['queueId']), (self.GAME_ID, 1700))
            self.assertIn(row.game['queueId'], opgg_source.ARENA_QUEUES)
            self.assertFalse(page.isOpggPage())

            page.toggleMatch(self.GAME_ID)

            panel = page.detailPanel
            self.assertIsNotNone(panel)
            self.assertIs(page.detailRow, row)
            self.assertTrue(row.expanded)
            layout = page.gameInfoLayout
            self.assertEqual(layout.indexOf(panel), layout.indexOf(row) + 1)
            await page.detailTask
            return panel

        panel = run(go())
        # the game was asked from the client and shown as the eight-team view
        self.detailClient.getGameDetailByGameId.assert_awaited_once_with(self.GAME_ID)
        self.parseDetail.assert_awaited_once_with('client-puuid', self.raw, overview=True)
        self.assertIs(page.detailPanel, panel)
        self.assertFalse(panel.fromOpgg)
        self.assertIs(panel.game, self.game)
        teams = [panel.scrollLayout.itemAt(i).widget() for i in range(panel.scrollLayout.count())]
        self.assertEqual(sum(isinstance(w, search_interface.TeamView) for w in teams), 8)
        # no bar of any kind, nothing asked from OP.GG
        self.bars.warning.assert_not_called()
        self.assertNoBar()
        self.assertEqual(self.detailBars.method_calls, [])
        self.assertEqual(self.opgg.calls, [])
        self.ensureLoaded.assert_not_called()
        self.assertNoClientRequest()


if __name__ == "__main__":
    unittest.main()
