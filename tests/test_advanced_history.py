"""Advanced Career groups and collection using offscreen widgets and canned responses."""
import asyncio
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from app.components.history_filters import AdvancedHistoryDialog, ADVANCED_HISTORY_MAX_GROUPS
from app.lol.connector import connector
from app.lol.exceptions import SummonerGamesNotFound
from app.lol.history_filter import (AdvancedHistoryFilter, HistoryGroup, matchesAdvancedHistory,
                                    sgpHistoryParticipants)
from app.lol.tools import parseGameData
from app.view import career_interface
from tests.test_career_details import ICON, PUUID, NetworkTestCase, fullGame, listGame, settle


def criterionResult(row, *groups, allGroups=False):
    return matchesAdvancedHistory(row, AdvancedHistoryFilter(groups, allGroups))


class GroupTests(unittest.TestCase):
    def setUp(self):
        self.win = HistoryGroup(winLoss='win')
        self.mid = HistoryGroup(positions=frozenset({'MIDDLE'}))
        self.excludeTeemo = HistoryGroup(exclude=True, enemyChampions=frozenset({17}))
        self.row = dict(queueId=420, gameType='MATCHED_GAME', endOfGameResult='GameComplete',
                        durationSecs=1800, teamId=100, win=True, remake=False, championId=17,
                        junglePosition='JUNGLE')

    def test_group_union_intersection_and_global_exclusion(self):
        roster = fullGame(1000)['participants']
        row = dict(self.row, participants=roster)
        self.assertTrue(criterionResult(row, self.win, self.mid, self.excludeTeemo))
        self.assertFalse(criterionResult(row, self.win, self.mid, self.excludeTeemo, allGroups=True))
        roster[-1]['championId'] = 17
        self.assertFalse(criterionResult(row, self.win, self.mid, self.excludeTeemo))

    def test_differentiates_subject_ally_and_enemy_champions(self):
        roster = fullGame(1000)['participants']
        roster[0]['championId'] = 17
        row = dict(self.row, participants=roster)
        own = HistoryGroup(playedChampions=frozenset({17}))
        enemy = HistoryGroup(enemyChampions=frozenset({17}))
        self.assertTrue(criterionResult(row, own))
        self.assertFalse(criterionResult(row, enemy))
        roster[-2]['championId'] = 17
        self.assertTrue(criterionResult(row, enemy))
        self.assertTrue(criterionResult(row, HistoryGroup(enemyChampions=frozenset({17, 45}))))
        self.assertFalse(criterionResult(dict(row, teamId=200), HistoryGroup(enemyChampions=frozenset({6}))))

    def test_missing_data_does_not_admit_excluded_rows(self):
        absentPosition = dict(self.row, junglePosition=None)
        self.assertIsNone(criterionResult(absentPosition, self.mid))
        self.assertTrue(criterionResult(absentPosition, self.mid, self.win))
        self.assertIsNone(criterionResult(absentPosition, self.mid, self.win, allGroups=True))
        self.assertIsNone(criterionResult(self.row, self.win, self.excludeTeemo))
        self.assertIsNone(criterionResult(self.row, self.excludeTeemo))
        self.assertFalse(criterionResult(dict(self.row, win=False), self.win, self.excludeTeemo))

    def test_sgp_fallback_supports_enemy_presence_and_complete_absence(self):
        enemy = HistoryGroup(enemyChampions=frozenset({17}))
        roster = fullGame(1000)['participants']
        row = dict(self.row, participants=roster[:1], filterParticipants=sgpHistoryParticipants(roster))
        self.assertFalse(criterionResult(row, enemy))
        roster[-1]['championId'] = 17
        row['filterParticipants'] = sgpHistoryParticipants(roster)
        self.assertTrue(criterionResult(row, enemy))
        self.assertIsNone(criterionResult(dict(row, queueId=1700), enemy))

    def test_incomplete_roster_can_prove_presence_only(self):
        partial = dict(self.row, participants=[{'championId': 17, 'teamId': 200}])
        self.assertTrue(criterionResult(partial, HistoryGroup(enemyChampions=frozenset({17}))))
        self.assertIsNone(criterionResult(partial, HistoryGroup(enemyChampions=frozenset({45}))))
        self.assertIsNone(criterionResult(partial, HistoryGroup(exclude=True, enemyChampions=frozenset({45}))))

    def test_clean_remakes_and_blank_groups(self):
        remake = dict(self.row, remake=True)
        self.assertTrue(criterionResult(remake, HistoryGroup(), HistoryGroup(exclude=True)))
        self.assertFalse(criterionResult(remake, self.win))
        self.assertFalse(criterionResult(remake, HistoryGroup(cleanSamples=True)))
        self.assertTrue(criterionResult(self.row, HistoryGroup(cleanSamples=True)))
        self.assertFalse(criterionResult(dict(self.row, durationSecs=599), HistoryGroup(cleanSamples=True)))


class HistorySearchTests(NetworkTestCase, unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    async def asyncSetUp(self):
        self.view = career_interface.CareerInterface()
        self.addCleanup(self.view.deleteLater)
        self.enterContext(mock.patch.object(connector.manager, 'champs', {1: 'Annie', 10: 'Kayle'}))
        self.enterContext(mock.patch.object(career_interface, 'getRecentTeammates',
                                            mock.AsyncMock(return_value={'puuid': PUUID, 'summoners': []})))
        self.enterContext(mock.patch.object(career_interface, 'attachLaningScores', mock.AsyncMock()))
        self.enterContext(mock.patch.object(career_interface, 'attachAverageRanks', mock.AsyncMock()))
        self.enterContext(mock.patch.object(career_interface.season_stats, 'fetchSeasonGames',
                                            mock.AsyncMock(return_value=(None, '', {}))))
        self.enterContext(mock.patch.object(AdvancedHistoryDialog, 'open'))
        self.fetch = self.enterContext(mock.patch.object(connector, 'getSummonerGamesByPuuidSlowly',
                                                         mock.AsyncMock(return_value={'games': []})))
        await self.paint()

    async def paint(self, who=PUUID, indexes=(0, 1)):
        rows = [await parseGameData(listGame(i)) for i in indexes]
        await self.view.repaintInterface({
            'puuid': who, 'name': 'Test', 'isPublic': True, 'tagLine': 'T', 'icon': ICON, 'iconId': 1,
            'level': 30, 'xpSinceLastLevel': 0, 'xpUntilNextLevel': 1, 'rankInfo': {}, 'games': {'games': rows},
        })
        await self.view.detailsTask
        await self.view.seasonTask

    def dialog(self):
        self.view.historyFilters.advanced.click()
        dialog = self.view._advancedDialog
        self.assertIsNotNone(dialog)
        return dialog

    def search(self, count, *, onlyWins=False, opponent=0):
        dialog = self.dialog()
        if onlyWins:
            dialog.editors[0].result.setCurrentIndex(1)
        if opponent:
            # Picker selection mechanics already have independent offscreen tests.
            dialog.editors[0].enemies.selected.add(opponent)
        dialog.count.setValue(count)
        dialog.find.click()
        task = self.view._historySearchTask
        self.assertIsNotNone(task)
        return task

    def results(self):
        return [row['gameId'] for row in self.view.summaryCard.games]

    def status(self):
        return self.view.historyFilters.searchStatus.text()

    async def test_real_filter_dialog_apply_and_reset(self):
        dialog = self.dialog()
        dialog.editors[0].result.setCurrentIndex(1)
        dialog.addGroup.click()
        dialog.editors[1].kind.setCurrentIndex(1)
        dialog.editors[1].played.selected.add(1)
        dialog.apply.click()
        self.assertEqual(self.results(), [])
        self.assertEqual(len(self.view.historyFilters.advancedQuery.groups), 2)
        self.fetch.assert_not_awaited()
        self.view.historyFilters.reset.click()
        self.assertEqual(self.results(), [1000, 1001])
        self.assertIsNone(self.view.historyFilters.advancedQuery)

    async def test_group_limit_and_cancel_do_not_change_query(self):
        dialog = self.dialog()
        for _ in range(ADVANCED_HISTORY_MAX_GROUPS):
            dialog.addGroup.click()
        self.assertEqual(len(dialog.editors), ADVANCED_HISTORY_MAX_GROUPS)
        dialog._removeGroup(dialog.editors[0])
        self.assertTrue(dialog.addGroup.isEnabled())
        dialog.editors[0].result.setCurrentIndex(1)
        dialog.cancel.click()
        self.assertEqual(self.results(), [1000, 1001])
        self.assertIsNone(self.view.historyFilters.advancedQuery)

    async def test_search_collects_distinct_rows_and_stops_at_requested_count(self):
        self.fetch.side_effect = [
            {'games': [listGame(i) for i in (1, 2, 2, 3)]},
            {'games': [listGame(i) for i in (3, 4, 6)]},
        ]
        offset = self.view.historyOffset
        await self.search(3, onlyWins=True, opponent=10)
        self.assertEqual(self.results(), [1000, 1002, 1004])
        self.assertEqual(self.fetch.await_args_list, [
            mock.call(PUUID, offset, offset + 9), mock.call(PUUID, offset + 4, offset + 13)])
        self.assertEqual([row['gameId'] for row in self.view.games['games']], [1000, 1001, 1002, 1003, 1004, 1006])
        self.assertEqual(self.view.historyOffset, offset + 7)
        self.assertEqual(self.status(), "Found 3 of 3 matches.")
        self.assertTrue(self.view.moreButton.isHidden())

    async def test_provider_repeat_finishes_without_advancing_or_duplicating(self):
        self.fetch.return_value = {'games': [listGame(1), listGame(0)]}
        offset = self.view.historyOffset
        await self.search(3)
        self.fetch.assert_awaited_once()
        self.assertEqual(self.results(), [1000, 1001])
        self.assertEqual(self.view.historyOffset, offset)
        self.assertIn("No more history from this source", self.status())

    async def test_search_limit_leaves_completed_pages_for_a_later_search(self):
        self.fetch.side_effect = [{'games': [listGame(i)]} for i in (2, 3, 4)]
        with mock.patch.object(career_interface, 'HISTORY_SEARCH_PAGE_LIMIT', 2):
            await self.search(5)
        self.assertIn("Search limit reached", self.status())
        self.assertEqual(self.results(), [1000, 1001, 1002, 1003])
        await self.search(5)
        self.assertEqual(self.results(), [1000, 1001, 1002, 1003, 1004])

    async def test_search_waits_for_a_manual_page_and_reuses_its_offset(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def page(*args):
            if self.fetch.await_count == 1:
                entered.set()
                await release.wait()
                return {'games': [listGame(2)]}
            return {'games': [listGame(3)]}

        self.fetch.side_effect = page
        offset = self.view.historyOffset
        manual = asyncio.create_task(self.view.loadMore.__wrapped__(self.view))
        await entered.wait()
        search = self.search(4)
        await settle()
        self.fetch.assert_awaited_once()
        release.set()
        await asyncio.gather(manual, search)
        self.assertEqual(self.results(), [1000, 1001, 1002, 1003])
        self.assertEqual(self.fetch.await_args_list,
                         [mock.call(PUUID, offset, offset + 9), mock.call(PUUID, offset + 1, offset + 10)])

    async def test_position_search_waits_for_existing_season_metadata(self):
        async def season():
            self.view.games['games'][1]['junglePosition'] = 'JUNGLE'

        self.view.seasonTask = asyncio.create_task(season())
        dialog = self.dialog()
        dialog.editors[0].positions.selected.add('JUNGLE')
        dialog.count.setValue(1)
        dialog.find.click()
        await self.view._historySearchTask
        self.fetch.assert_not_awaited()
        self.assertEqual(self.results(), [1001])
        self.assertIn("unavailable filter data: 1", self.status())

    async def test_stop_keeps_completed_pages_and_drops_a_late_response(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def latePage(*args):
            if self.fetch.await_count == 1:
                return {'games': [listGame(2)]}
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                await release.wait()
            return {'games': [listGame(3)]}

        self.fetch.side_effect = latePage
        start = self.view.historyOffset
        task = self.search(5)
        await entered.wait()
        self.assertIn("3 of 5 matches", self.status())
        self.view.historyFilters.stopSearch.click()
        self.assertIn("Search stopped", self.status())
        release.set()
        await task
        self.assertEqual(self.results(), [1000, 1001, 1002])
        self.assertEqual(self.view.historyOffset, start + 1)

    async def test_changing_basic_filter_cancels_an_unfinished_page(self):
        self.fetch.return_value = {'games': [listGame(2)]}
        self.net.gates[1002] = asyncio.Event()
        start = self.view.historyOffset
        task = self.search(3)
        await settle()
        self.assertIn(1002, self.net.started)
        self.view.historyFilters.result.setCurrentIndex(1)
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.results(), [1000])
        self.assertEqual(self.view.historyOffset, start)
        self.assertEqual(self.status(), '')
        self.assertFalse(self.view.moreButton.isHidden())

    async def test_switching_player_discards_criteria_and_late_provider_work(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def latePage(*args):
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                await release.wait()
            return {'games': [listGame(9)]}

        self.fetch.side_effect = latePage
        task = self.search(3, onlyWins=True)
        await entered.wait()
        self.view.setLoadingPageEnabled(True)
        await self.paint('second-player', indexes=(1, 3))
        release.set()
        await task
        self.assertEqual(self.results(), [1001, 1003])
        self.assertEqual(self.view.puuid, 'second-player')
        self.assertIsNone(self.view.historyFilters.advancedQuery)
        self.assertEqual(self.status(), '')

    async def test_opgg_loaded_results_never_page_or_guess_missing_rosters(self):
        self.view.puuid = career_interface.opgg_source.playerId('na', 'Test', 'T')
        self.view._opgg = {'listFailed': False, 'skipped': 0}
        self.view._historyHasMore = False
        for row in self.view.games['games']:
            row.pop('participants', None)
        await self.search(3, opponent=10)
        self.fetch.assert_not_awaited()
        self.assertEqual(self.results(), [])
        self.assertIn("loaded history", self.status())
        self.assertIn("unavailable filter data: 2", self.status())

    async def test_fetch_failure_is_visible_and_retryable(self):
        self.fetch.side_effect = SummonerGamesNotFound
        await self.search(3)
        self.assertIn("Unable to load more history", self.status())
        self.assertEqual(self.results(), [1000, 1001])
        self.fetch.side_effect = None
        self.fetch.return_value = {'games': [listGame(2)]}
        await self.search(3)
        self.assertEqual(self.results(), [1000, 1001, 1002])

    async def test_timeout_is_visible_and_leaves_initial_results(self):
        async def hold(*args):
            await asyncio.Event().wait()
        self.fetch.side_effect = hold
        with mock.patch.object(career_interface, 'HISTORY_SEARCH_TIMEOUT', 0.01):
            await self.search(3)
        self.assertIn("Search timed out", self.status())
        self.assertEqual(self.results(), [1000, 1001])
