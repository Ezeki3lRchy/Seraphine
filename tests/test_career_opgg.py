"""The Career page showing a player from OP.GG while no client is connected.

The real CareerInterface is built offscreen (never shown unless a test sends it a show event)
and its real load, parse and paint code runs. No test makes a network request: OP.GG is
FakeOpgg (tests/test_opgg_source.py) answering from tests/fixtures/opgg_source/, the static
data is the tables of tests/fixtures/static_source/, and every module that could ask the
client gets RaisingConnector, whose manager and icon getters work and whose every other use is
recorded and raises.

Other test modules use RaisingConnector and OpggPageCase from here.
"""
import asyncio
import datetime
import logging
import os
import re
import shutil
import tempfile
import time
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QApplication, QLabel

from app.components import career_widgets
from app.components.career_widgets import CareerGameRow
from app.lol import (avg_rank, connector as connector_module, opgg_source, opscore, peak_rank,
                     rank_history, saved_players, season_stats, static_source, tools)
from app.lol.static_source import StaticDataError
from app.view import career_interface, search_interface
from tests import LOG_RECORDS
from tests.layout_case import LayoutTestCase
from tests.test_opgg_source import (ARENA, NAME, PLAYER, REGION, REMAKE, REMAKE_ID, SECOND, SOLO,
                                    SOLO_ID, TAG, FakeOpgg, changed, fixtureText, playerTexts,
                                    resetOpggSource)
from tests.test_static_source import fixtureManager

ICON = "app/resource/images/champion-0.png"
# the fixture games were played in December 2026: the tests fix "now" and the season start
NOW = datetime.datetime(2026, 12, 20, 12).timestamp()
SEASON_START = datetime.datetime(2026, 1, 1).timestamp() * 1000
FIRST_HINT = ("The League client is not connected.\n"
              "Search for a player as name#tag to see their rank and recent games from OP.GG.\n"
              "OP.GG has no data for Chinese servers.")
RETRY_HINT = ("Could not download the item and champion data. "
              "Check the network connection, then press Retry.")
ACCOUNT = {'gameName': NAME, 'tagLine': TAG, 'region': REGION, 'puuid': 'client-puuid-one'}
# seconds a test may wait: for its whole coroutine, and for one state of the page
RUN_LIMIT = 60
WAIT_LIMIT = 20


def run(coro):
    """asyncio.run with a time limit: a coroutine that never finishes fails the test"""
    async def limited():
        task = asyncio.ensure_future(coro)
        _, pending = await asyncio.wait({task}, timeout=RUN_LIMIT)
        if pending:
            task.cancel()
            raise AssertionError(f"the test's coroutine did not finish within {RUN_LIMIT} s")
        return task.result()

    return asyncio.run(limited())


async def waitUntil(done, what):
    """Gives the event loop turns until done() is true; fails the test after WAIT_LIMIT s"""
    deadline = time.monotonic() + WAIT_LIMIT
    while not done():
        if time.monotonic() > deadline:
            raise AssertionError(f"waited {WAIT_LIMIT} s for: {what}")
        await asyncio.sleep(0)


def detailPuuid(name, fixture="opgg_detail.txt"):
    """the OP.GG puuid of a player of a full game fixture"""
    return re.search(r'Summoner\("([^"]+)","%s"' % re.escape(name), fixtureText(fixture)).group(1)


class _Refused:
    """What RaisingConnector gives for a name it does not serve: any use of it raises"""

    def __init__(self, name, requests):
        self._name = name
        self._requests = requests

    def _refuse(self, *args, **kwargs):
        self._requests.append(self._name)
        raise AssertionError(f"request to the client: {self._name}")

    __call__ = __getitem__ = _refuse

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        self._refuse()


class RaisingConnector:
    """
    Stands for the connector while no client is connected. The manager (the static one,
    once adopted) and the icon getters work; every other use is a data request: it is
    recorded in `requests` and raises.

    iconGate:    an asyncio.Event the icon getters wait on (None: they answer at once)
    iconFailure: an exception the icon getters raise
    icons:       the number of icons asked for
    """
    hasClientData = False

    def __init__(self):
        self.manager = None
        self.requests = []
        self.iconGate = None
        self.iconFailure = None
        self.icons = 0

    def adoptStaticManager(self):
        self.manager = static_source.manager

    async def _icon(self, *args, **kwargs):
        self.icons += 1
        if self.iconGate is not None:
            await self.iconGate.wait()
        if self.iconFailure is not None:
            raise self.iconFailure
        return ICON

    getProfileIcon = getChampionIcon = getSummonerSpellIcon = _icon
    getRuneIcon = getItemIcon = getAugmentIcon = _icon

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        return _Refused(name, self.requests)


class OpggPageCase(unittest.TestCase):
    """A Career page with no client: OP.GG and the static data are fakes, the client raises"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def setUp(self):
        resetOpggSource()
        self.addCleanup(resetOpggSource)
        self.opgg = FakeOpgg().install(self)

        self.addCleanup(setattr, static_source, 'manager', static_source.manager)
        static_source.manager = fixtureManager()
        self.ensureLoaded = self.patch(static_source, 'ensureLoaded', mock.AsyncMock())

        self.connector = RaisingConnector()
        for module in (career_interface, search_interface, tools, opscore, career_widgets,
                       connector_module):
            self.patch(module, 'connector', self.connector)

        # the three files an OP.GG page must never write
        self.stores = tempfile.mkdtemp(prefix='seraphine-career-opgg-')
        self.addCleanup(shutil.rmtree, self.stores, ignore_errors=True)
        self.patch(rank_history, 'storePath', os.path.join(self.stores, 'rank_history.json'))
        self.patch(saved_players, 'storePath', os.path.join(self.stores, 'saved_players.json'))
        self.patch(avg_rank, 'rankStorePath', os.path.join(self.stores, 'game_avg_ranks.json'))

        self.patch(season_stats, 'seasonStart', lambda now=None: SEASON_START)
        self.patch(career_interface, 'time', types.SimpleNamespace(time=lambda: NOW))
        self.account = self.patch(opgg_source, 'rememberedAccount', mock.Mock(return_value=None))
        self.bars = self.patch(career_interface, 'InfoBar', mock.Mock())
        self.detailBars = self.patch(search_interface, 'InfoBar', mock.Mock())
        self.browser = self.patch(career_interface, 'QDesktopServices', mock.Mock())

        self.page = career_interface.CareerInterface()
        self.addCleanup(self.page.deleteLater)
        # the default log level (ERROR) drops the warning lines these tests read
        seraphine = logging.getLogger("Seraphine")
        self.addCleanup(seraphine.setLevel, seraphine.level)
        seraphine.setLevel(logging.WARNING)
        del LOG_RECORDS[:]

    # ---- helpers

    def load(self, playerId=PLAYER, **kwargs):
        return run(self.page.updateInterface(puuid=playerId, **kwargs))

    async def settle(self):
        """lets the page's own tasks (season view icons, an expanding row) finish"""
        page = self.page
        tasks = [t for t in (page.playStyleIconTask, *page.championIconTasks, page.detailTask)
                 if t is not None and not t.done()]
        if tasks:
            await asyncio.gather(*tasks)

    def rows(self):
        layout = self.page.gameInfoLayout
        widgets = [layout.itemAt(i).widget() for i in range(layout.count())]
        return [w for w in widgets if isinstance(w, CareerGameRow)]

    def listTexts(self):
        layout = self.page.gameInfoLayout
        widgets = [layout.itemAt(i).widget() for i in range(layout.count())]
        return [w.text() for w in widgets if isinstance(w, QLabel)]

    def bar(self, kind='error', bars=None):
        """(title, content) of the one bar of that kind"""
        call, = getattr(bars or self.bars, kind).call_args_list
        return call.args[:2]

    def assertNoBar(self):
        self.assertEqual(self.bars.method_calls, [])

    def assertHint(self, text, retry):
        page = self.page
        self.assertFalse(page.hintPage.isHidden())
        self.assertEqual(page.hintLabel.text(), text)
        self.assertEqual(page.retryButton.isHidden(), not retry)
        # everything the ring page hides, and the ring
        for widget in (page.progressRing, page.name, page.icon, page.refreshButton,
                       page.backToMeButton, page.saveButton, page.viewSwitch,
                       page.gameInfoArea, page.sourceLabel, page.opggButton):
            self.assertTrue(widget.isHidden())

    def assertPagePainted(self, name=NAME):
        page = self.page
        self.assertTrue(page.hintPage.isHidden())
        self.assertTrue(page.progressRing.isHidden())
        self.assertFalse(page.name.isHidden())
        self.assertEqual(page.name.text(), name)

    def assertNoClientRequest(self):
        self.assertEqual(self.connector.requests, [])

    def assertNoStoreWritten(self):
        self.assertEqual(os.listdir(self.stores), [])


class PaintTest(LayoutTestCase, OpggPageCase):

    def test_an_opgg_page_is_loaded_painted_and_expanded_without_the_client(self):
        page = self.page

        async def go():
            result = await page.updateInterface(puuid=PLAYER)
            await self.settle()
            page.toggleMatch(SOLO)
            await self.settle()
            return result

        self.assertIs(run(go()), True)
        self.assertNoClientRequest()
        self.assertNoStoreWritten()
        self.assertNoBar()
        self.assertEqual(self.detailBars.method_calls, [])
        self.assertEqual([line for line in LOG_RECORDS if 'WARNING' in line or 'ERROR' in line], [])
        # the game data is made sure of for the page and for the expanded game
        self.assertEqual(self.ensureLoaded.await_args_list, [mock.call(), mock.call()])
        self.assertIs(self.connector.manager, static_source.manager)

        # header: the profile's name, tag, icon and level
        self.assertTrue(page.isOpggPage())
        self.assertEqual(page.puuid, PLAYER)
        self.assertPagePainted()
        self.assertEqual(page.tagLineLabel.text(), "#TEST")
        self.assertEqual(page.getSummonerName(), "Player One#TEST")
        self.assertEqual(page.icon.progressRing.arcText, "798")
        self.assertEqual(page.icon.iconPath, ICON)

        # rank cards: tier, division, LP, wins, losses, the peak with its LP, last season
        solo, flex = page.soloCard.entry, page.flexCard.entry
        self.assertEqual((solo['tier'], solo['division'], solo['leaguePoints']), ('DIAMOND', 'I', 63))
        self.assertEqual((solo['wins'], solo['losses']), (571, 561))
        self.assertEqual((solo['highestTier'], solo['highestLp']), ('GRANDMASTER', 828))
        self.assertEqual((solo['previousSeasonEndTier'], solo['previousSeasonEndDivision']),
                         ('DIAMOND', 'I'))
        self.assertEqual((flex['tier'], flex['previousSeasonEndTier']), ('', 'EMERALD'))
        self.assertTrue(page.fivesCard.isHidden())

        # match list: the two listed games with what the list gives
        first, second = self.rows()
        self.assertEqual([first.gameId, second.gameId], [SOLO, SECOND])
        game = first.game
        self.assertEqual((game['name'], game['queueId'], game['championId']),
                         ("Ranked Solo/Duo", 420, 115))
        self.assertEqual((game['win'], game['remake']), (False, False))
        self.assertEqual((game['kills'], game['deaths'], game['assists']), (3, 9, 2))
        self.assertEqual((game['source'], game['junglePosition']), ('opgg', 'BOTTOM'))
        self.assertEqual(game['avgRank'], {'tier': 'MASTER', 'division': '', 'source': 'opgg'})
        self.assertEqual((first.opScore, first.kpValue), (3.04, "31%"))
        self.assertEqual(first.tags, [("10th", mock.ANY)])
        self.assertEqual((second.game['name'], second.opScore, second.kpValue),
                         ("Ranked Flex", 6.72, "45%"))
        self.assertEqual(page.recent20GamesLabel.text(), "Recent matches (Last 2 games)")
        self.assertEqual(self.listTexts(), [])
        self.assertTrue(page.historyReady)

        # what a client page has and an OP.GG page does not
        self.assertTrue(page.moreButton.isHidden())
        self.assertTrue(page.recentTeamButton.isHidden())
        self.assertTrue(page.historyFilters.players.isHidden())
        self.assertFalse(page.historyFilters.isHidden())
        for task in (page.detailsTask, page.teammatesTask, page.laningTask, page.avgRankTask,
                     page.peakRankTask, page.seasonTask):
            self.assertIsNone(task)

        # season views: the listed games of this season, the rank's wins and losses; a list
        # of two games is all OP.GG has, so the sample is not capped
        self.assertEqual(page.performancePanel.recent['games'], 2)
        self.assertEqual(page.performancePanel.seasonSource, 'ranked')
        self.assertEqual(page.performancePanel.season['games'], 571 + 561)
        for view in (page.playStyleView, page.championsView):
            self.assertEqual((view.source, view.capped, len(view.games), view.state),
                             ('opgg', False, 2, 'ready'))
        self.assertEqual({game['gameId'] for game in page.playStyleView.games}, {SOLO, SECOND})

        # the expanded ranked game: the two-team scoreboard with OP.GG's ten scores
        panel = page.detailPanel
        self.assertIs(page.detailRow, first)
        self.assertTrue(panel.fromOpgg)
        self.assertEqual(self.opgg.tools().count(opgg_source.DETAIL_TOOL), 1)
        players = [row.s for table in (panel.detailTeam1, panel.detailTeam2) for row in table.rows]
        self.assertEqual([p['summonerName'] for p in players],
                         ["Player Two", "Player Four", "Player Five", "Player One", "Player Three",
                          "Player Six", "Player Eight", "Player Nine", "Player Ten", "Player Seven"])
        self.assertEqual([p['score'] for p in players],
                         [3.77, 4.79, 3.29, 3.04, 4.36, 5.21, 7.65, 8.89, 7.87, 7.55])
        self.assertEqual([p['scoreRank'] for p in players], [8, 6, 9, 10, 7, 5, 3, 1, 2, 4])
        self.assertEqual([p['badge'] for p in players],
                         [None, 'SVP', None, None, None, None, None, 'MVP', None, None])
        self.assertEqual({p['source'] for p in players}, {'opgg'})
        self.assertEqual([p['isCurrent'] for p in players].index(True), 3)
        self.assertTrue(panel.modeBar.isHidden())
        self.assertFalse(panel.detailTeam1.isHidden())
        self.assertTrue(panel.titleBar.copyGameIdButton.isHidden())
        self.assertFalse(panel.titleBar.showGameId)

    def test_the_source_line_and_the_link_to_opgg(self):
        self.load()
        page = self.page
        updated = career_widgets.timeAgo(1798096463000)
        self.assertEqual(page.sourceLabel.text(),
                         f"Data from OP.GG (NA), last updated there {updated}")
        self.assertFalse(page.sourceLabel.isHidden())
        self.assertFalse(page.opggButton.isHidden())
        self.assertEqual(page.opggButton.text(), "Open on OP.GG")
        self.assertEqual(page.opggButton.toolTip(),
                         "Opens this player's OP.GG page in your browser. "
                         "Press Update there, then press Refresh here.")

        # the web page opens and the cached profile and list are dropped
        asked = len(self.opgg.calls)
        page.opggButton.click()
        url, = self.browser.openUrl.call_args.args
        self.assertEqual(bytes(url.toEncoded()).decode(),
                         "https://op.gg/lol/summoners/na/Player%20One-TEST")
        run(page.refresh.__wrapped__(page))
        self.assertEqual(len(self.opgg.calls), asked + 2)

    def test_the_source_line_without_an_update_time(self):
        fetchPlayer = opgg_source.fetchPlayer

        async def withoutTime(*args, **kwargs):
            return dict(await fetchPlayer(*args, **kwargs), updatedAt=None)

        self.patch(opgg_source, 'fetchPlayer', withoutTime)
        self.load()
        self.assertEqual(self.page.sourceLabel.text(), "Data from OP.GG (NA)")

    def test_the_age_text_is_rebuilt_each_time_the_page_is_shown(self):
        self.load()
        with mock.patch.object(career_interface, 'timeAgo', return_value="9 days ago"):
            QApplication.sendEvent(self.page, QShowEvent())
        self.assertEqual(self.page.sourceLabel.text(),
                         "Data from OP.GG (NA), last updated there 9 days ago")

    def test_row_tooltips_name_opgg_and_leave_out_formula_and_vision(self):
        self.load()
        row = self.rows()[0]
        self.assertEqual(row.scoreTip,
                         "OP.GG score: 3.0  (#10 / 10)\n"
                         "MVP: best score on the winning team, SVP: best on the losing team")
        self.assertEqual(row.statsTip.split("\n")[0], "Damage: " + f"{row.game['damage']:,}")
        for tip in (row.scoreTip, row.statsTip):
            self.assertNotIn("Seraphine", tip)
            self.assertNotIn("Vision", tip)
            self.assertNotIn("0-10 rating", tip)

    def test_a_best_score_row_has_its_badge_from_the_list(self):
        for result, badge in (('"LOSE",3.04,10,', 'SVP'), ('"WIN",3.04,10,', 'MVP')):
            with self.subTest(badge=badge):
                resetOpggSource()
                self.opgg.add(REGION, NAME, TAG, matches=changed(
                    fixtureText("opgg_matches.txt"), ('"LOSE",3.04,10,', result[:-3] + '1,')))
                self.load()
                self.assertEqual(self.rows()[0].tags, [(badge, mock.ANY)])

    def test_load_more_stays_hidden_after_a_filter_change_and_asks_nothing(self):
        self.load()
        page = self.page
        page.queueFilter.setCurrentItem('420')
        page.historyFilters.changed.emit()
        self.assertEqual([row.gameId for row in self.rows()], [SOLO])
        self.assertTrue(page.moreButton.isHidden())
        run(page.loadMore.__wrapped__(page))
        self.assertNoClientRequest()
        # a mode without games keeps the text of a client page
        page.queueFilter.setCurrentItem('450')
        self.assertEqual(self.listTexts(), ["No matches in this mode"])

    def test_an_empty_list(self):
        self.opgg.add(REGION, NAME, TAG, matches=fixtureText("opgg_matches_empty.txt"))
        self.load()
        self.assertPagePainted()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.listTexts(), ["OP.GG has no recent matches for this player."])
        self.assertFalse(self.page.historyReady)
        self.assertEqual(self.page.playStyleView.state, 'empty')
        self.assertEqual(self.page.performancePanel.season['games'], 571 + 561)
        self.assertNoBar()

    def test_a_failed_list_paints_the_rank_cards_and_says_so(self):
        self.opgg.failure[opgg_source.MATCHES_TOOL] = 500
        self.assertIs(self.load(), True)
        self.assertPagePainted()
        self.assertEqual(self.page.soloCard.entry['leaguePoints'], 63)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.listTexts(), ["Could not load the matches from OP.GG."])
        # the season views say the same in the place of their empty state
        self.assertEqual(self.page.playStyleView.notice, "Could not load the matches from OP.GG.")
        self.assertEqual(self.page.championsView.emptyTexts(),
                         ("Could not load the matches from OP.GG.", None))
        # also with a filter set
        self.page.queueFilter.setCurrentItem('420')
        self.assertEqual(self.listTexts(), ["Could not load the matches from OP.GG."])
        self.assertNoBar()
        self.assertNoClientRequest()

    def test_a_game_that_cannot_be_parsed_is_left_out_and_counted(self):
        parse = tools.parseGameData

        async def parseOrFail(game):
            if game['gameId'] == SECOND:
                raise KeyError('secret')
            return await parse(game)

        self.patch(tools, 'parseGameData', parseOrFail)
        self.load()
        self.assertEqual([row.gameId for row in self.rows()], [SOLO])
        self.assertEqual(self.listTexts(), ["Could not show 1 of the listed games."])
        self.assertEqual(self.page.recent20GamesLabel.text(), "Recent matches (Last 1 games)")
        lines = [line for line in LOG_RECORDS if "left out" in line]
        self.assertEqual(len(lines), 1)
        self.assertIn("KeyError", lines[0])
        self.assertNotIn("secret", lines[0])

    def test_a_game_that_cannot_be_converted_is_counted_too(self):
        fetchPlayer = opgg_source.fetchPlayer

        async def oneSkipped(*args, **kwargs):
            return dict(await fetchPlayer(*args, **kwargs), skipped=2)

        self.patch(opgg_source, 'fetchPlayer', oneSkipped)
        self.load()
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.listTexts(), ["Could not show 2 of the listed games."])

    def test_an_unknown_mode_is_other_mode_and_not_in_the_sums(self):
        self.opgg.add(REGION, NAME, TAG, matches=changed(
            fixtureText("opgg_matches.txt"), ('"FLEXRANKED"', '"A_NEW_MODE"')))
        self.load()
        first, second = self.rows()
        self.assertEqual(second.game['name'], "Other mode")
        self.assertEqual(second.modeText, "Other mode")
        self.assertEqual(first.game['name'], "Ranked Solo/Duo")
        games = self.page.games
        self.assertEqual((games['wins'], games['losses'], games['kills']), (0, 1, 3))

    def test_the_milestone_of_the_performance_log(self):
        shown = self.patch(career_interface.perf_log, 'shown', mock.Mock())
        self.load()
        self.assertEqual(shown.call_args_list,
                         [mock.call('CareerInterface', 'opgg-match-list', 2)])

    def test_a_profile_event_of_the_client_does_not_touch_an_opgg_page(self):
        self.load()
        run(self.page.updateNameIconExp({'gameName': 'Somebody'}))
        self.assertEqual(self.page.name.text(), NAME)


class StarAndGraphTest(OpggPageCase):

    def test_without_a_linked_client_puuid_the_star_is_disabled_and_says_why(self):
        history = self.patch(rank_history, 'history', mock.Mock(return_value=[]))
        self.load()
        star = self.page.saveButton
        self.assertFalse(star.isEnabled())
        self.assertFalse(star.isHidden())
        self.assertIsNone(star.puuid)
        self.assertEqual(star.toolTip(), "Start the LoL client to save this player.")
        self.assertIsNone(self.page.tierGraphCard.puuid)
        self.assertEqual(self.page.tierGraphCard.histories, {})
        history.assert_not_called()
        # no rank history can be drawn for this player: the card is left out
        self.assertTrue(self.page.tierGraphCard.isHidden())

    def test_with_a_linked_client_puuid_star_and_graph_use_that_puuid(self):
        points = [(1, 'GOLD', 'I', 10)]
        history = self.patch(rank_history, 'history', mock.Mock(return_value=points))
        record = self.patch(rank_history, 'record', mock.Mock())
        refresh = self.patch(saved_players, 'refresh', mock.Mock())
        opgg_source.linkClientPuuid(PLAYER, 'client-puuid-one')
        self.load()
        star = self.page.saveButton
        self.assertTrue(star.isEnabled())
        self.assertEqual((star.puuid, star.name, star.iconId, star.rank),
                         ('client-puuid-one', "Player One#TEST", 523, ('DIAMOND', 'I', 63)))
        self.assertEqual(star.toolTip(), "Save player")
        self.assertEqual(self.page.tierGraphCard.puuid, 'client-puuid-one')
        self.assertFalse(self.page.tierGraphCard.isHidden())
        self.assertEqual({call.args[0] for call in history.call_args_list}, {'client-puuid-one'})
        self.assertEqual(list(self.page.tierGraphCard.histories.values())[0], points)
        # nothing is recorded or refreshed from an OP.GG page
        record.assert_not_called()
        refresh.assert_not_called()
        self.assertNoStoreWritten()

    def test_a_link_made_under_another_spelling_reaches_the_painted_id(self):
        self.patch(rank_history, 'history', mock.Mock(return_value=[]))
        asked = "opgg:na:player one#test"
        opgg_source.linkClientPuuid(asked, 'client-puuid-one')
        self.load(asked)
        self.assertEqual(self.page.puuid, PLAYER)
        self.assertEqual(self.page.saveButton.puuid, 'client-puuid-one')


class FailureTest(OpggPageCase):

    def test_missing_static_data_shows_the_retry_hint_and_no_bar(self):
        self.ensureLoaded.side_effect = StaticDataError('ClientConnectorError')
        self.assertIs(self.load(), True)
        self.assertHint(RETRY_HINT, retry=True)
        self.assertNoBar()
        self.assertEqual(self.opgg.calls, [])
        self.assertFalse(self.page.isOpggPage())

        # Retry runs the same load again
        self.ensureLoaded.side_effect = None

        async def retry():
            self.page.retryButton.click()
            await asyncio.sleep(0)
            await waitUntil(self.page.progressRing.isHidden, "the retried load to end")

        run(retry())
        self.assertPagePainted()
        self.assertEqual(self.page.puuid, PLAYER)

    def test_a_forced_load_is_retried_forced(self):
        self.load()
        asked = len(self.opgg.calls)
        self.ensureLoaded.side_effect = StaticDataError('TimeoutError')
        self.load(force=True)
        self.assertHint(RETRY_HINT, retry=True)
        self.ensureLoaded.side_effect = None
        run(self.page._CareerInterface__retry.__wrapped__(self.page))
        self.assertPagePainted()
        self.assertEqual(len(self.opgg.calls), asked + 2)

    def test_an_icon_that_cannot_be_downloaded_shows_the_retry_hint(self):
        self.connector.iconFailure = StaticDataError('TimeoutError')
        self.assertIs(self.load(), True)
        self.assertHint(RETRY_HINT, retry=True)
        self.assertNoBar()
        self.assertEqual([line for line in LOG_RECORDS if "left out" in line], [])

    def test_the_retry_hint_replaces_the_page_shown_before(self):
        self.load()
        self.ensureLoaded.side_effect = StaticDataError('TimeoutError')
        self.load("opgg:na:Player Two#TEST")
        self.assertHint(RETRY_HINT, retry=True)
        self.assertIsNone(self.page.puuid)
        self.assertEqual(self.page.games, {})

    def test_an_unknown_player_with_nothing_shown_gets_the_bar_and_the_first_hint(self):
        self.assertIs(self.load("opgg:euw:No Body#0000"), True)
        self.assertEqual(self.bar(), (
            "Summoner not found",
            "OP.GG has no No Body#0000 in EUW. The player may have changed their Riot ID."))
        self.assertHint(FIRST_HINT, retry=False)
        self.assertIsNone(self.page._retryLoad)
        self.assertNoClientRequest()

    def test_an_unknown_player_leaves_the_page_shown_before(self):
        self.load()
        self.assertIs(self.load("opgg:na:No Body#0000"), True)
        self.assertEqual(self.bar()[0], "Summoner not found")
        self.assertPagePainted()
        self.assertEqual(self.page.puuid, PLAYER)
        self.assertFalse(self.page.sourceLabel.isHidden())
        self.assertEqual(len(self.rows()), 2)

    def test_a_failed_profile_request_with_nothing_shown_gets_the_bar_and_retry(self):
        self.opgg.failure[opgg_source.PROFILE_TOOL] = 503
        self.assertIs(self.load(), True)
        self.assertEqual(self.bar(), (
            "OP.GG request failed",
            "Could not load this player from OP.GG. "
            "Check the network connection, then press Retry."))
        self.assertHint(FIRST_HINT, retry=True)
        self.assertFalse(self.page.isOpggPage())
        for line in LOG_RECORDS:
            self.assertNotIn("Player", line)

        # Retry runs the same load again
        del self.opgg.failure[opgg_source.PROFILE_TOOL]

        async def retry():
            self.page.retryButton.click()
            await asyncio.sleep(0)
            await waitUntil(self.page.isOpggPage, "the retried load to paint")

        run(retry())
        self.assertPagePainted()
        self.assertEqual(self.page.puuid, PLAYER)
        self.assertEqual(self.opgg.tools().count(opgg_source.PROFILE_TOOL), 2)
        self.assertNoClientRequest()

    def test_a_failed_forced_first_load_is_retried_forced(self):
        # the answers are in the cache, so only a forced load asks OP.GG again
        self.load()
        self.page.showOfflineHome()
        self.opgg.failure['all'] = 500
        self.load(force=True)
        self.assertHint(FIRST_HINT, retry=True)
        self.assertEqual(self.page._retryLoad, (PLAYER, True))
        del self.opgg.failure['all']
        asked = len(self.opgg.calls)
        run(self.page._CareerInterface__retry.__wrapped__(self.page))
        self.assertPagePainted()
        self.assertEqual(len(self.opgg.calls), asked + 2)

    def test_the_offline_home_takes_the_retry_button_of_a_failed_load_away(self):
        self.opgg.failure['all'] = 500
        self.load()
        self.assertHint(FIRST_HINT, retry=True)
        self.page.showOfflineHome()
        self.assertHint(FIRST_HINT, retry=False)
        self.assertIsNone(self.page._retryLoad)

    def test_an_unknown_player_after_a_failed_load_takes_the_retry_button_away(self):
        self.opgg.failure['all'] = 500
        self.load()
        self.assertHint(FIRST_HINT, retry=True)
        del self.opgg.failure['all']
        self.bars.reset_mock()
        self.load("opgg:na:No Body#0000")
        self.assertEqual(self.bar()[0], "Summoner not found")
        self.assertHint(FIRST_HINT, retry=False)

    def test_a_failed_refresh_leaves_the_page(self):
        self.load()
        self.opgg.failure['all'] = 500
        run(self.page.refresh.__wrapped__(self.page, force=True))
        self.assertEqual(self.bar(), (
            "OP.GG request failed",
            "Could not load this player from OP.GG. "
            "Check the network connection, then press Refresh."))
        self.assertPagePainted()
        self.assertEqual(len(self.rows()), 2)
        # the page shown has its Refresh button: nothing is kept for a Retry button
        self.assertFalse(self.page.refreshButton.isHidden())
        self.assertIsNone(self.page._retryLoad)

    def test_a_cancelled_load_takes_the_ring_down_and_stays_cancelled(self):
        async def go():
            self.opgg.gate = asyncio.Event()
            task = asyncio.ensure_future(self.page.updateInterface(puuid=PLAYER))
            await asyncio.sleep(0.01)
            self.assertFalse(self.page.progressRing.isHidden())
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        run(go())
        self.assertTrue(self.page.progressRing.isHidden())
        self.assertNoBar()

    def test_an_unexpected_error_is_raised(self):
        self.patch(opgg_source, 'fetchPlayer', mock.AsyncMock(side_effect=ZeroDivisionError()))
        with self.assertRaises(ZeroDivisionError):
            self.load()
        self.assertTrue(self.page.progressRing.isHidden())

    def test_a_text_that_is_no_player_id_never_reaches_the_client(self):
        with self.assertRaises(ValueError):
            self.load("opgg:na:no tag")
        self.assertNoClientRequest()


class LoadOrderTest(OpggPageCase):
    """only the newest load paints, whatever the two sources are"""

    def setUp(self):
        super().setUp()
        self.painted = []
        repaint = self.page.repaintInterface

        async def spyRepaint(info):
            self.painted.append(info['puuid'])
            await repaint(info)

        self.patch(self.page, 'repaintInterface', spyRepaint)
        self.client = types.SimpleNamespace(
            manager=static_source.manager, maxRefCnt=2,
            gate=None,
            getSummonerGamesByPuuid=mock.AsyncMock(return_value={'gameCount': 0, 'games': []}),
            getRankedStatsByPuuid=mock.AsyncMock(return_value={}),
            getProfileIcon=mock.AsyncMock(return_value=ICON))

        async def getSummonerByPuuid(puuid):
            if self.client.gate is not None:
                await self.client.gate.wait()
            return {'puuid': puuid, 'gameName': 'Client Player', 'tagLine': 'C1',
                    'profileIconId': 1, 'summonerLevel': 30, 'xpSinceLastLevel': 0,
                    'xpUntilNextLevel': 1, 'privacy': 'PUBLIC'}

        self.client.getSummonerByPuuid = getSummonerByPuuid
        self.patch(rank_history, 'record', mock.Mock())
        self.patch(saved_players, 'refresh', mock.Mock(return_value=False))

    def useClient(self):
        for module in (career_interface, tools):
            self.patch(module, 'connector', self.client)
        self.client.adoptStaticManager = mock.Mock()

    def gates(self):
        """(name, a way to hold an OP.GG load there, the event that lets it go on)"""
        held = asyncio.Event()

        async def waitStatic():
            await held.wait()

        def atStatic():
            self.ensureLoaded.side_effect = waitStatic

        def atOpgg():
            self.opgg.gate = held

        def atIcons():
            self.connector.iconGate = held

        return held, {'static data': atStatic, 'OP.GG': atOpgg, 'icons': atIcons}

    def test_an_opgg_load_superseded_by_another_opgg_load_paints_nothing(self):
        other = "opgg:na:Player Two#TEST"
        self.opgg.add(REGION, "Player Two", TAG, *playerTexts("Player Two", "fixturePuuidOther"))
        for name in ('static data', 'OP.GG', 'icons'):
            with self.subTest(held_at=name):
                resetOpggSource()
                del self.painted[:]
                self.ensureLoaded.side_effect = None
                self.opgg.gate = self.connector.iconGate = None

                async def go():
                    held, hold = self.gates()
                    hold[name]()
                    slow = asyncio.ensure_future(self.page.updateInterface(puuid=PLAYER))
                    await asyncio.sleep(0.01)
                    # the newer load is not held
                    self.ensureLoaded.side_effect = None
                    self.opgg.gate = self.connector.iconGate = None
                    if name == 'icons':
                        self.connector.iconGate = None
                    newer = await self.page.updateInterface(puuid=other)
                    ringOff = self.page.progressRing.isHidden()
                    # the newer page's own icon tasks end before the old load goes on
                    await self.settle()
                    asked = len(self.opgg.calls), self.connector.icons
                    held.set()
                    return await slow, newer, ringOff, asked

                slow, newer, ringOff, asked = run(go())
                self.assertEqual((slow, newer, ringOff), (False, True, True))
                if name != 'icons':
                    # the old load stops where it waited: nothing more is asked for it
                    self.assertEqual((len(self.opgg.calls), self.connector.icons), asked)
                self.assertEqual(self.painted, [other])
                self.assertEqual(self.page.puuid, other)
                self.assertEqual(self.page.name.text(), "Player Two")
                self.assertTrue(self.page.progressRing.isHidden())

    def test_a_slow_opgg_load_then_a_client_load(self):
        async def go():
            self.opgg.gate = asyncio.Event()
            slow = asyncio.ensure_future(self.page.updateInterface(puuid=PLAYER))
            await asyncio.sleep(0.01)
            self.useClient()
            newer = await self.page.updateInterface(puuid='client-puuid')
            self.opgg.gate.set()
            return await slow, newer

        self.assertEqual(run(go()), (False, True))
        self.assertEqual(self.painted, ['client-puuid'])
        self.assertFalse(self.page.isOpggPage())
        self.assertEqual(self.page.name.text(), "Client Player")
        self.assertTrue(self.page.sourceLabel.isHidden())
        self.assertTrue(self.page.opggButton.isHidden())
        self.assertTrue(self.page.progressRing.isHidden())
        self.assertFalse(self.page.recentTeamButton.isHidden())
        self.assertFalse(self.page.historyFilters.players.isHidden())

    def test_a_client_page_replaces_an_opgg_page(self):
        self.patch(rank_history, 'history', mock.Mock(return_value=[]))
        self.patch(peak_rank, 'fetchRanks', mock.AsyncMock(return_value=None))
        self.load()
        self.useClient()
        self.assertIs(self.load('client-puuid'), True)
        page = self.page
        self.assertEqual(self.painted, [PLAYER, 'client-puuid'])
        self.assertFalse(page.isOpggPage())
        self.assertTrue(page.sourceLabel.isHidden())
        self.assertTrue(page.opggButton.isHidden())
        self.assertFalse(page.recentTeamButton.isHidden())
        self.assertFalse(page.historyFilters.players.isHidden())
        self.assertEqual((page.saveButton.puuid, page.saveButton.toolTip()),
                         ('client-puuid', "Save player"))
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.listTexts(), ["No matches in this mode"])
        # a failed client lookup leaves that page as it is
        self.client.getSummonerByPuuid = mock.AsyncMock(return_value={'errorCode': 'x'})
        self.assertIs(self.load('another-client-puuid'), True)
        self.assertTrue(page.sourceLabel.isHidden())
        self.assertEqual(page.puuid, 'client-puuid')

    def test_a_slow_client_load_then_an_opgg_load(self):
        async def go():
            self.client.gate = asyncio.Event()
            self.useClient()
            slow = asyncio.ensure_future(self.page.updateInterface(puuid='client-puuid'))
            await asyncio.sleep(0.01)
            for module in (career_interface, tools):
                self.patch(module, 'connector', self.connector)
            newer = await self.page.updateInterface(puuid=PLAYER)
            self.client.gate.set()
            return await slow, newer

        self.assertEqual(run(go()), (False, True))
        self.assertEqual(self.painted, [PLAYER])
        self.assertTrue(self.page.isOpggPage())
        self.assertPagePainted()
        self.assertFalse(self.page.sourceLabel.isHidden())

    def test_a_superseded_load_that_fails_shows_nothing(self):
        failures = {
            'unknown player': lambda: self.opgg.profiles.clear(),
            'request failed': lambda: self.opgg.failure.update(all=500),
            'static data': lambda: setattr(self.ensureLoaded, 'side_effect',
                                           StaticDataError('TimeoutError')),
        }
        for name, fail in failures.items():
            with self.subTest(failure=name):
                resetOpggSource()
                self.opgg = FakeOpgg().install(self)
                self.ensureLoaded.side_effect = None
                self.bars.reset_mock()

                async def go():
                    held = asyncio.Event()
                    if name == 'static data':
                        async def failLater():
                            await held.wait()
                            raise StaticDataError('TimeoutError')
                        self.ensureLoaded.side_effect = failLater
                    else:
                        fail()
                        self.opgg.gate = held
                    slow = asyncio.ensure_future(self.page.updateInterface(puuid=PLAYER))
                    await asyncio.sleep(0.01)
                    self.page.showOfflineHome()
                    held.set()
                    return await slow

                self.assertIs(run(go()), False)
                self.assertNoBar()
                self.assertHint(FIRST_HINT, retry=False)


class OfflineHomeTest(OpggPageCase):

    def show(self):
        QApplication.sendEvent(self.page, QShowEvent())

    def test_the_offline_home_makes_no_request_and_shows_the_first_hint(self):
        self.load()
        page = self.page
        tasks = [page.playStyleIconTask, *page.championIconTasks]
        asked = len(self.opgg.calls)
        seq = page._loadSeq
        self.ensureLoaded.reset_mock()

        page.showOfflineHome()

        self.assertHint(FIRST_HINT, retry=False)
        self.assertEqual(len(self.opgg.calls), asked)
        self.ensureLoaded.assert_not_called()
        self.assertNoClientRequest()
        self.assertIsNone(page.puuid)
        self.assertEqual(page.games, {})
        self.assertIsNone(page.saveButton.puuid)
        self.assertFalse(page.saveButton.isEnabled())
        self.assertEqual(page._loadSeq, seq + 1)
        self.assertFalse(page.isOpggPage())
        self.assertFalse(page.historyReady)
        for task in (page.playStyleIconTask, page.detailTask, *page.championIconTasks):
            self.assertIsNone(task)
        self.assertTrue(all(task.done() or task.cancelling() for task in tasks if task))

    def test_a_new_page_is_not_the_home_until_it_is_told(self):
        self.account.return_value = dict(ACCOUNT)

        async def go():
            self.show()
            await asyncio.sleep(0.01)

        run(go())
        self.assertEqual(self.opgg.calls, [])
        self.assertFalse(self.page.progressRing.isHidden())

    def test_the_loading_page_hides_the_hint(self):
        self.page.showOfflineHome()
        self.page.setLoadingPageEnabled(True)
        self.assertTrue(self.page.hintPage.isHidden())
        self.assertFalse(self.page.progressRing.isHidden())

    def test_the_hint_page_closes_open_pickers_as_the_ring_page_does(self):
        self.load()
        close = self.patch(self.page.historyFilters, 'closePopups', mock.Mock())
        self.page.showOfflineHome()
        close.assert_called()

    def test_the_first_show_loads_the_remembered_account(self):
        self.patch(rank_history, 'history', mock.Mock(return_value=[]))
        self.account.return_value = dict(ACCOUNT)
        page = self.page
        page.showOfflineHome()
        self.assertEqual(self.opgg.calls, [])

        async def go():
            self.show()
            await asyncio.sleep(0)
            ring = page.progressRing.isHidden()
            await waitUntil(page.isOpggPage, "the remembered account's page")
            await self.settle()
            return ring

        self.assertIs(run(go()), False)
        self.assertPagePainted()
        self.assertEqual(page.puuid, PLAYER)
        # the saved client puuid is linked to the account's OP.GG id
        self.assertEqual(opgg_source.clientPuuidOf(PLAYER), 'client-puuid-one')
        self.assertEqual(page.saveButton.puuid, 'client-puuid-one')
        self.assertFalse(page.backToMeButton.isEnabled())

        # only the first show loads
        asked = len(self.opgg.calls)
        resetOpggSource()

        async def again():
            self.show()
            await asyncio.sleep(0.01)

        run(again())
        self.assertEqual(len(self.opgg.calls), asked)

    def test_the_first_show_without_a_remembered_account_keeps_the_hint(self):
        self.page.showOfflineHome()

        async def go():
            self.show()
            await asyncio.sleep(0.01)

        run(go())
        self.assertHint(FIRST_HINT, retry=False)
        self.assertEqual(self.opgg.calls, [])

    def test_the_home_load_is_skipped_after_the_user_opened_someone(self):
        self.account.return_value = dict(ACCOUNT)
        other = "opgg:na:Player Two#TEST"
        self.opgg.add(REGION, "Player Two", TAG, *playerTexts("Player Two", "fixturePuuidOther"))
        self.page.showOfflineHome()
        self.load(other)
        asked = len(self.opgg.calls)

        async def go():
            self.show()
            await asyncio.sleep(0.01)

        run(go())
        self.assertEqual(len(self.opgg.calls), asked)
        self.assertEqual(self.page.puuid, other)

    def test_a_failed_search_also_counts_as_the_user_acting(self):
        self.account.return_value = dict(ACCOUNT)
        self.page.showOfflineHome()
        self.load("opgg:na:No Body#0000")
        self.assertHint(FIRST_HINT, retry=False)
        asked = len(self.opgg.calls)

        async def go():
            self.show()
            await asyncio.sleep(0.01)

        run(go())
        self.assertEqual(len(self.opgg.calls), asked)


class ButtonsTest(OpggPageCase):

    def click(self, button, done):
        async def go():
            button.click()
            await asyncio.sleep(0)
            await waitUntil(done, "the load the button started")
            await self.settle()

        run(go())

    def test_back_to_me_is_disabled_without_a_remembered_account(self):
        self.load()
        self.assertFalse(self.page.backToMeButton.isEnabled())
        self.assertFalse(self.page.backToMeButton.isHidden())

    def test_back_to_me_is_disabled_on_the_remembered_accounts_page(self):
        self.account.return_value = dict(ACCOUNT, gameName="player one", tagLine="test")
        self.load()
        self.assertFalse(self.page.backToMeButton.isEnabled())

    def test_back_to_me_opens_the_remembered_account_from_opgg(self):
        self.patch(rank_history, 'history', mock.Mock(return_value=[]))
        other = "opgg:na:Player Two#TEST"
        self.opgg.add(REGION, "Player Two", TAG, *playerTexts("Player Two", "fixturePuuidOther"))
        self.account.return_value = dict(ACCOUNT)
        self.load(other)
        page = self.page
        self.assertTrue(page.backToMeButton.isEnabled())

        self.click(page.backToMeButton, lambda: page.puuid == PLAYER)

        self.assertPagePainted()
        self.assertEqual(page.saveButton.puuid, 'client-puuid-one')
        self.assertFalse(page.backToMeButton.isEnabled())
        self.assertNoClientRequest()

    def test_back_to_me_without_an_account_does_nothing(self):
        self.load()
        seq = self.page._loadSeq
        run(self.page._CareerInterface__changeToCurrentSummoner.__wrapped__(self.page))
        self.assertEqual(self.page._loadSeq, seq)
        self.assertTrue(self.page.progressRing.isHidden())
        self.assertNoClientRequest()

    def test_back_to_me_with_a_client_session_asks_the_client(self):
        summoner = {'errorCode': 'x'}
        client = types.SimpleNamespace(getCurrentSummoner=mock.AsyncMock(return_value=summoner))
        self.patch(career_interface, 'connector', client)
        self.page.setLoginSummonerPuuid('client-puuid-one')
        run(self.page._CareerInterface__changeToCurrentSummoner.__wrapped__(self.page))
        client.getCurrentSummoner.assert_awaited_once_with()
        self.assertEqual(self.opgg.calls, [])
        self.assertEqual(self.bar()[0], "Get summoner infomation error")

    def test_the_refresh_button_asks_opgg_again_and_a_plain_refresh_does_not(self):
        self.load()
        page = self.page
        asked = len(self.opgg.calls)
        page.queueFilter.setCurrentItem('420')

        run(page.refresh.__wrapped__(page))
        self.assertEqual(len(self.opgg.calls), asked)
        self.assertEqual(page.queueFilter.currentRouteKey(), '420')

        seq = page._loadSeq
        self.click(page.refreshButton, lambda: page._loadSeq > seq and page.progressRing.isHidden())
        self.assertEqual(len(self.opgg.calls), asked + 2)
        self.assertPagePainted()


class ExpandTest(OpggPageCase):

    def expand(self, gameId):
        async def go():
            self.page.toggleMatch(gameId)
            task = self.page.detailTask
            if task is not None:
                await task

        run(go())

    def test_an_arena_game_is_not_expanded(self):
        self.opgg.add(REGION, NAME, TAG, matches=fixtureText("opgg_matches_arena.txt"))
        self.load()
        self.assertEqual([row.gameId for row in self.rows()], list(ARENA))
        asked = len(self.opgg.calls)

        self.expand(ARENA[0])

        self.assertEqual(self.bar('warning'), (
            "No Arena details", "OP.GG does not provide the details of Arena games."))
        self.assertIsNone(self.page.detailPanel)
        self.assertIsNone(self.page.detailRow)
        self.assertFalse(self.rows()[0].expanded)
        self.assertEqual(len(self.opgg.calls), asked)
        self.assertNoClientRequest()

    def test_an_arena_click_leaves_another_expanded_game_open(self):
        arena = fixtureText("opgg_matches_arena.txt")
        both = fixtureText("opgg_matches.txt")
        start, end = arena.index('GameHistory("'), both.index('GameHistory("')
        self.opgg.add(REGION, NAME, TAG, matches=both[:end] + arena[start:arena.index('),GameHistory("') + 2]
                      + both[end:])
        self.load()
        self.assertEqual([row.gameId for row in self.rows()], [ARENA[0], SOLO, SECOND])
        self.expand(SOLO)
        panel = self.page.detailPanel
        self.expand(ARENA[0])
        self.assertIs(self.page.detailPanel, panel)
        self.assertEqual(self.bar('warning')[0], "No Arena details")

    def test_a_game_that_cannot_be_loaded_closes_the_panel_with_a_bar(self):
        self.load()
        self.opgg.failure[opgg_source.DETAIL_TOOL] = 500
        self.expand(SOLO)
        self.assertEqual(self.bar(bars=self.detailBars), (
            "Get game infomation failed", "Could not load this game from OP.GG."))
        self.assertIsNone(self.page.detailPanel)
        self.assertIsNone(self.page.detailRow)
        self.assertFalse(self.rows()[0].expanded)
        self.assertNoClientRequest()

    def test_the_full_game_is_asked_once_per_game(self):
        self.load()
        self.expand(SOLO)
        self.expand(SOLO)      # closes it
        self.assertIsNone(self.page.detailPanel)
        self.expand(SOLO)
        self.assertEqual(self.opgg.tools().count(opgg_source.DETAIL_TOOL), 1)

    def test_the_row_gets_its_badge_when_the_full_game_arrived(self):
        # the fixture game seen from the page of its best loser
        viewer = "opgg:na:Player Four#TEST"
        self.opgg.add(REGION, "Player Four", TAG,
                      *playerTexts("Player Four", detailPuuid("Player Four")))
        self.load(viewer)
        row = self.rows()[0]
        self.assertEqual(row.tags, [("10th", mock.ANY)])
        self.assertEqual(self.page.summaryCard.summary['svp'], 0)
        self.assertEqual(self.page.playStyleView.profile()['recent']['svp'], 0)

        self.expand(SOLO)

        # the row, the summary card and the Play style view's tile count it together
        self.assertEqual(row.game['badge'], 'SVP')
        self.assertEqual(row.tags, [("SVP", mock.ANY)])
        self.assertEqual(self.page.summaryCard.summary['svp'], 1)
        self.assertEqual(self.page.playStyleView.profile()['recent']['svp'], 1)
        # the other row keeps what the list gave
        self.assertIsNone(self.rows()[1].game['badge'])

    def test_a_remake_shows_the_scoreboard_without_scores(self):
        viewer = "opgg:na:Player Eleven#TEST"
        profile, matches = playerTexts(
            "Player Eleven", detailPuuid("Player Eleven", "opgg_detail_remake.txt"))
        self.opgg.add(REGION, "Player Eleven", TAG, profile, changed(
            matches, (SOLO_ID, REMAKE_ID), ('"LOSE",3.04,10,', '"UNKNOWN",0,0,')))
        self.load(viewer)
        row = self.rows()[0]
        self.assertEqual((row.gameId, row.resultType, row.opScore, row.tags),
                         (REMAKE, 'remake', None, []))

        self.expand(REMAKE)

        panel = self.page.detailPanel
        players = [r.s for table in (panel.detailTeam1, panel.detailTeam2) for r in table.rows]
        self.assertEqual(len(players), 10)
        for player in players:
            self.assertEqual((player['score'], player['opScore'], player['scoreRank'],
                              player['badge'], player['source']), (None, None, None, None, 'opgg'))
        self.assertIsNone(row.game['badge'])
        self.assertNoClientRequest()

    def test_a_click_on_a_player_of_the_scoreboard_opens_that_players_opgg_page(self):
        from app.common.signals import signalBus
        opened = []
        signalBus.toCareerInterface.connect(opened.append)
        self.addCleanup(signalBus.toCareerInterface.disconnect, opened.append)
        self.load()
        self.expand(SOLO)
        row = self.page.detailPanel.detailTeam2.rows[2]
        row.resize(900, row.height())
        row.grab()
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        point = QPointF(row.nameRect.center())
        QApplication.sendEvent(row, QMouseEvent(
            QEvent.MouseButtonRelease, point, row.mapToGlobal(point), Qt.LeftButton,
            Qt.NoButton, Qt.NoModifier))
        self.assertEqual(opened, ["opgg:na:Player Nine#TEST"])


class ClientPageTest(OpggPageCase):
    """the requests a page of a connected client sends to the client"""

    def test_the_first_stage_requests_of_a_client_page(self):
        calls = []

        def answer(name, value):
            async def request(*args):
                calls.append((name, *args))
                return value
            return request

        queueMap = {'RANKED_SOLO_5x5': {
            'tier': 'GOLD', 'division': 'II', 'leaguePoints': 40, 'wins': 10, 'losses': 8,
            'highestTier': 'GOLD', 'highestDivision': 'I', 'previousSeasonEndTier': '',
            'previousSeasonEndDivision': ''}}
        queueMap['RANKED_FLEX_SR'] = dict(queueMap['RANKED_SOLO_5x5'], tier='', division='')
        client = types.SimpleNamespace(
            manager=static_source.manager, maxRefCnt=2,
            getSummonerByPuuid=answer('getSummonerByPuuid', {
                'puuid': 'client-puuid', 'gameName': 'Client Player', 'tagLine': 'C1',
                'profileIconId': 7, 'summonerLevel': 30, 'xpSinceLastLevel': 0,
                'xpUntilNextLevel': 1, 'privacy': 'PUBLIC'}),
            getSummonerGamesByPuuid=answer('getSummonerGamesByPuuid',
                                           {'gameCount': 0, 'games': []}),
            getRankedStatsByPuuid=answer('getRankedStatsByPuuid', {'queueMap': queueMap}),
            getProfileIcon=answer('getProfileIcon', ICON))
        for module in (career_interface, tools):
            self.patch(module, 'connector', client)
        record = self.patch(rank_history, 'record', mock.Mock())
        self.patch(rank_history, 'history', mock.Mock(return_value=[]))
        refresh = self.patch(saved_players, 'refresh', mock.Mock(return_value=False))
        highs = self.patch(peak_rank, 'fetchRanks', mock.AsyncMock(return_value=None))
        self.patch(career_interface, 'attachAverageRanks', mock.AsyncMock())
        self.patch(career_interface, 'attachLaningScores', mock.AsyncMock())
        shown = self.patch(career_interface.perf_log, 'shown', mock.Mock())
        page = self.page

        async def go():
            result = await page.updateInterface(puuid='client-puuid')
            await asyncio.gather(page.peakRankTask, page.detailsTask)
            await asyncio.gather(*(t for t in (page.teammatesTask, page.laningTask,
                                               page.avgRankTask) if t))
            return result

        self.assertIs(run(go()), True)
        number = career_interface.cfg.get(career_interface.cfg.careerGamesNumber)
        self.assertEqual(sorted(calls), sorted([
            ('getSummonerByPuuid', 'client-puuid'),
            ('getSummonerGamesByPuuid', 'client-puuid', 0, number - 1),
            ('getRankedStatsByPuuid', 'client-puuid'),
            ('getProfileIcon', 7)]))
        record.assert_called_once_with('client-puuid', queueMap)
        refresh.assert_called_once_with('client-puuid', "Client Player#C1", 7, ('GOLD', 'II', 40))
        highs.assert_awaited_once_with(("Client Player", "C1"))
        self.assertEqual(shown.call_args_list[0], mock.call('CareerInterface', 'match-list', 0))
        # nothing of the OP.GG path ran
        self.assertEqual(self.opgg.calls, [])
        self.ensureLoaded.assert_not_called()
        self.assertFalse(page.isOpggPage())
        self.assertEqual((page.saveButton.puuid, page.saveButton.isEnabled()),
                         ('client-puuid', True))
        self.assertEqual(page.saveButton.toolTip(), "Save player")
        self.assertEqual(page.tierGraphCard.puuid, 'client-puuid')
        self.assertTrue(page.sourceLabel.isHidden())
        self.assertTrue(page.opggButton.isHidden())
        self.assertFalse(page.recentTeamButton.isHidden())
        self.assertFalse(page.historyFilters.players.isHidden())
        self.assertEqual(self.listTexts(), ["No matches in this mode"])


if __name__ == "__main__":
    unittest.main()
