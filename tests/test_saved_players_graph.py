"""The Saved players tab, real Qt selection/painting, and a fake client with a temp store."""
import asyncio
from datetime import datetime
from itertools import combinations
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.common.signals import signalBus
from app.lol import saved_players as sp, teammate_samples as samples
from app.lol.connector import connector
from app.lol.teammate_graph import Roster, buildGraph
from app.view.saved_players_interface import SavedPlayersInterface
from app.view.teammate_graph_panel import TogetherChart, visibleNetwork
from tests.test_career_details import fullGame, listGame, PUUID
from tests.test_saved_players_page import destroy


def when(day):
    return int(datetime(2026, 12, day, 18).timestamp() * 1000)


def sample(owner, *others, server='NA1', day=20, count=2):
    players = {key: f'{key}#NA' for key in (owner, *others)}
    return samples.Sample(server, int(time.time()), tuple(
        Roster(str(i + 1), when(day + i), players) for i in range(count)))


class SampleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.patch(sp, 'storePath', os.path.join(folder.name, 'saved_players.json'))
        self.patch(connector, 'hasClientData', True)
        self.patch(connector, 'server', 'NA1')
        self.patch(connector, 'clientPlatformId', None)
        sp.add('mira', 'Mira#NA', None)

    def patch(self, target, name, value):
        change = mock.patch.object(target, name, value)
        self.addCleanup(change.stop)
        return change.start()

    def test_remove_clears_only_that_saved_accounts_history(self):
        sp.add('koi', 'Koi#NA', None)
        for owner in ('mira', 'koi'):
            samples.saveSample(sp.find(owner), sample(owner, 'lumi'))
        loaded, failed = samples.readSamples(sp.entries())
        self.assertFalse(failed)
        self.assertEqual(set(loaded), {'mira', 'koi'})
        self.assertLessEqual(len(loaded['mira'].rosters), samples.MAX_MATCHES)
        sp.remove('mira')
        self.assertFalse(sp.teammatePath('mira').exists())
        self.assertTrue(sp.teammatePath('koi').exists())
        sp.add('mira', 'Renamed#NA', None)
        self.assertEqual(set(samples.readSamples(sp.entries())[0]), {'koi'})

    def test_damaged_or_mismatched_history_does_not_discard_good_ones(self):
        sp.add('koi', 'Koi#NA', None)
        for owner in ('mira', 'koi'):
            samples.saveSample(sp.find(owner), sample(owner, 'lumi'))
        path = sp.teammatePath('koi')
        content = json.loads(path.read_text(encoding='utf-8'))
        for invalid in ('{', '[]', json.dumps(dict(content, owner='mira')),
                        json.dumps(dict(content, rosters=[{'corrupt': True}]))):
            path.write_text(invalid, encoding='utf-8')
            loaded, failed = samples.readSamples(sp.entries())
            self.assertEqual(set(loaded), {'mira'})
            self.assertEqual(failed, {'koi'})

    def test_failed_replacement_preserves_the_last_good_sample(self):
        good = sample('mira', 'koi')
        samples.saveSample(sp.find('mira'), good)
        with mock.patch.object(os, 'replace', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                samples.saveSample(sp.find('mira'), sample('mira', 'other'))
        self.assertEqual(samples.readSamples(sp.entries())[0]['mira'], good)
        self.assertFalse(sp.teammatePath('mira').with_suffix('.tmp').exists())

    def test_servers_and_old_saved_entries(self):
        self.assertEqual(sp.find('mira')['server'], 'NA1')
        self.assertFalse(samples.onServer(sp.find('mira'), 'EUW1'))
        self.assertTrue(samples.onServer({'region': 'na'}, 'NA1'))
        self.assertFalse(samples.onServer({'region': 'na'}, 'EUW1'))
        self.assertFalse(samples.onServer({'region': ''}, 'HN1', sample('mira', 'a', server='HN2')))
        self.assertTrue(samples.onServer({}, 'NA1'))
        samples.saveSample(sp.find('mira'), sample('mira', 'koi'))
        connector.server = 'EUW1'
        sp.refresh('mira', 'Mira#EU', None, None)
        self.assertEqual(samples.readSamples(sp.entries()), ({}, set()))

    def test_sample_is_not_reused_for_another_server(self):
        previous = sample('mira', 'koi')
        fetch = self.patch(samples, 'fetchRosters', mock.AsyncMock(return_value=None))
        self.assertIsNone(asyncio.run(samples.fetchSample('mira', 'EUW1', previous)))
        fetch.assert_awaited_once_with('mira', {}, limit=20)
        fetch.return_value = ([], True)
        self.assertIsNone(asyncio.run(samples.fetchSample('mira', 'NA1', previous)))
        self.assertEqual(set(fetch.await_args.args[1]), {'1', '2'})

    def test_visible_graph_preserves_selected_rare_peer_and_full_rankings(self):
        rosters = []
        for i in range(20):
            players = {'one': 'Same#1', str(i + 1): f'Same#{i + 2}'}
            rosters.extend(Roster(str(i * 2 + j + 1), when(20 + j), players) for j in range(2))
        graph = buildGraph(rosters, {'one': 'Same#1'})
        names, weights = visibleNetwork(graph, 'one', '20', True)
        self.assertEqual((len(names), len(weights)), (12, 11))
        self.assertEqual(names['one'], 'Same#1')
        self.assertEqual(names['20'], 'Same#21')
        self.assertEqual(len(graph.peers('one')), 20)
        self.assertIn(('20', 'one'), weights)

    def test_dense_view_prioritizes_direct_links_without_orphan_markers(self):
        ids = [f'player{i}' for i in range(12)]
        rosters = []
        for i, (a, b) in enumerate(combinations(ids, 2)):
            for j in range(2):
                rosters.append(Roster(f'g{i}-{j}', when(20 + j), {a: a, b: b}))
        graph = buildGraph(rosters, dict(zip(ids, ids)))
        names, edges = visibleNetwork(graph, ids[0], ids[-1], True)
        self.assertEqual(len(graph.edges), 66)
        self.assertLessEqual(len(edges), 16)
        self.assertEqual({p for pair in edges for p in pair}, set(names))
        self.assertEqual(sum(ids[0] in pair for pair in edges), 11)

    def test_sample_freshness_never_hides_missing_games(self):
        with mock.patch.object(time, 'time', return_value=10000):
            self.assertTrue(samples.Sample('NA1', 9999, ()).fresh())
            self.assertFalse(samples.Sample('NA1', 9999, (), partial=True).fresh())
            self.assertFalse(samples.Sample('NA1', 10000 - samples.FRESH_SECONDS, ()).fresh())
            self.assertFalse(samples.Sample('NA1', 10001, ()).fresh())


class GraphPageTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.patch(sp, 'storePath', os.path.join(folder.name, 'saved_players.json'))
        self.patch(connector, 'hasClientData', True)
        self.patch(connector, 'server', 'NA1')
        self.patch(connector, 'clientPlatformId', None)
        self.patch(connector, 'lcuSess', object())
        self.history = self.patch(connector, 'getSummonerGamesByPuuidQuietly', mock.AsyncMock(
            return_value=[listGame(i) for i in range(3)]))
        self.details = self.patch(connector, 'getGameDetailByGameIdQuietly', mock.AsyncMock(side_effect=fullGame))
        sp.add(PUUID, 'Mira#NA', None)
        self.page = SavedPlayersInterface()
        self.addCleanup(destroy, self.page)
        self.page.setClientConnected(True)
        self.page._phaseChanged('Lobby')
        self.page.resize(920, 610)

    def patch(self, target, name, value):
        change = mock.patch.object(target, name, value)
        self.addCleanup(change.stop)
        return change.start()

    async def showGraph(self):
        self.page.show()
        self.app.processEvents()
        self.page.viewSwitch.setCurrentItem('graph')
        self.app.processEvents()
        graph = self.page.graph
        if graph.task is not None:
            await asyncio.wait_for(graph.task, 5)
        self.app.processEvents()
        return graph

    async def test_list_is_default_and_first_open_loads_then_reuses_same_games(self):
        self.page.show()
        self.app.processEvents()
        self.assertIsNone(self.page.graph)
        self.history.assert_not_called()
        panel = await self.showGraph()
        self.assertTrue(panel.canvas.isVisible())
        self.assertTrue(panel.details.isVisible())
        self.assertEqual(panel.graph.gameCount, 3)
        for widget in (panel.status, panel.legend, panel.evidence, panel.table, panel.gamesButton):
            self.assertEqual(widget.font().pixelSize(), 14, widget.objectName())
        self.assertEqual(panel.table.rowCount(), 4)
        self.assertEqual(panel.player, PUUID)
        self.assertEqual(panel.nameText.fullText, 'Mira#NA  ★')
        self.assertEqual(sum(n for n, _ in panel.chart.bars), 3)
        self.assertEqual(self.details.await_count, 3)
        self.history.assert_awaited_once_with(PUUID, 0, 19)
        self.assertFalse(self.page.grab().isNull())
        self.page.viewSwitch.setCurrentItem('list')
        self.assertTrue(self.page.scrollArea.isVisible())
        self.assertTrue(self.page.filterEdit.isVisible())
        await self.showGraph()
        self.history.assert_awaited_once()
        panel.refreshButton.click()
        await panel.task
        self.assertEqual(self.history.await_count, 2)
        self.assertEqual(self.details.await_count, 3)

    async def test_offline_and_unavailable_histories_never_erase_matches(self):
        samples.saveSample(sp.find(PUUID), sample(PUUID, 'Kai'))
        self.page.setClientConnected(False)
        panel = await self.showGraph()
        self.assertEqual(panel.table.rowCount(), 1)
        self.assertFalse(panel.refreshButton.isEnabled())
        self.assertFalse(panel.careerButton.isVisible())
        self.history.assert_not_called()
        self.assertIn('Offline', panel.statusText.fullText)
        self.history.return_value = None
        self.page.setClientConnected(True)
        self.page._phaseChanged('Lobby')
        await panel.task
        panel.refreshButton.click()
        await panel.task
        self.assertEqual(panel.graph.gameCount, 2)
        self.assertIn('incomplete', panel.statusText.fullText)
        self.assertEqual(set(panel.graph.peers(PUUID)), {'Kai'})

    async def test_stop_or_hide_cancels_work_before_the_first_result(self):
        started = asyncio.Event()

        async def hang(*args):
            started.set()
            await asyncio.Future()

        self.history.side_effect = hang
        self.page.show()
        self.page.viewSwitch.setCurrentItem('graph')
        panel = self.page.graph
        await asyncio.wait_for(started.wait(), 3)
        task = panel.task
        panel.refreshButton.click()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(sp.teammatePath(PUUID).exists())
        self.assertIn('stopped', panel.statusText.fullText)
        started.clear()
        panel.refreshButton.click()
        await asyncio.wait_for(started.wait(), 3)
        task = panel.task
        self.page.viewSwitch.setCurrentItem('list')
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIsNone(panel.task)

    async def test_switching_session_cannot_write_a_stale_response(self):
        async def switch(*args):
            connector.lcuSess = object()
            return [listGame(1), listGame(2)]

        self.history.side_effect = switch
        await self.showGraph()
        self.assertFalse(sp.teammatePath(PUUID).exists())

    async def test_unavailable_summoner_does_not_prevent_checking_the_next_one(self):
        sp.add('invisible', 'Unavailable#1', None)
        self.history.side_effect = [None, [listGame(0), listGame(1)]]
        panel = await self.showGraph()
        self.assertEqual(self.history.await_count, 2)
        self.assertIn('incomplete', panel.statusText.fullText)
        self.assertFalse(sp.teammatePath('invisible').exists())
        self.assertTrue(sp.teammatePath(PUUID).exists())
        self.assertEqual(panel.player, PUUID)
        self.assertEqual(panel.graph.gameCount, 2)

    async def test_missing_names_stay_distinct_without_exposing_identifiers(self):
        players = {PUUID: 'Mira', 'unknown-id-one': '', 'unknown-id-two': ''}
        matches = tuple(Roster(str(i), when(20 + i), players) for i in (1, 2))
        samples.saveSample(sp.find(PUUID), samples.Sample('NA1', int(time.time()), matches))
        panel = await self.showGraph()
        labels = {panel.table.item(i, 0).text() for i in range(panel.table.rowCount())}
        self.assertEqual(labels, {'Player 1', 'Player 2'})
        self.assertNotIn('unknown-id', panel.canvas.accessibleName())

    async def test_stopping_keeps_the_first_complete_player_for_offline_use(self):
        sp.add('first', 'First#NA', None)
        waiting = asyncio.Event()

        async def fetch(owner, *args):
            if owner == 'first':
                return sample('first', 'friend')
            waiting.set()
            await asyncio.Future()

        self.patch(samples, 'fetchSample', fetch)
        self.page.show()
        self.page.viewSwitch.setCurrentItem('graph')
        await asyncio.wait_for(waiting.wait(), 4)
        panel = self.page.graph
        task = panel.task
        panel.refreshButton.click()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(panel.graph.gameCount, 2)
        self.assertTrue(sp.teammatePath('first').exists())
        self.assertFalse(sp.teammatePath(PUUID).exists())
        self.page.viewSwitch.setCurrentItem('list')
        self.assertIsNone(panel.graph)
        self.assertEqual(panel.samples, {})
        self.page.setClientConnected(False)
        await self.showGraph()
        self.assertEqual(panel.graph.peers('first'), ['friend'])

    async def test_wait_for_current_session_phase_before_loading(self):
        self.page.setClientConnected(False)
        self.page.setClientConnected(True)
        panel = await self.showGraph()
        self.history.assert_not_called()
        self.assertFalse(panel.refreshButton.isEnabled())
        signalBus.initialGameStatus.emit(None)
        signalBus.recordingContext.emit('None', None)
        await asyncio.sleep(0)
        self.assertTrue(self.page.graphBusy)
        self.assertIsNone(panel.task)
        signalBus.gameStatusChanged.emit('InProgress')
        self.history.assert_not_called()
        signalBus.gameStatusChanged.emit('Lobby')
        await panel.task
        self.history.assert_awaited_once()

    async def test_late_platform_id_resumes_only_a_visible_graph(self):
        connector.server = None
        signalBus.clientPlatformReady.emit()
        self.assertIsNone(self.page.graph)
        panel = await self.showGraph()
        self.history.assert_not_called()
        connector.clientPlatformId = 'NA1'
        signalBus.clientPlatformReady.emit()
        await panel.task
        self.history.assert_awaited_once()
        self.assertEqual(panel.graph.gameCount, 3)
        self.page.viewSwitch.setCurrentItem('list')
        signalBus.clientPlatformReady.emit()
        self.assertIsNone(panel.task)

    async def test_gameplay_pauses_before_open_and_cancels_active_queries(self):
        signalBus.initialGameStatus.emit('ChampSelect')
        panel = await self.showGraph()
        self.history.assert_not_called()
        self.assertFalse(panel.refreshButton.isEnabled())
        started = asyncio.Event()

        async def fetch(*args):
            started.set()
            await asyncio.Future()

        self.history.side_effect = fetch
        signalBus.gameStatusChanged.emit('Lobby')
        await asyncio.wait_for(started.wait(), 3)
        task = panel.task
        signalBus.gameStatusChanged.emit('GameStart')
        with self.assertRaises(asyncio.CancelledError):
            await task
        await panel.task
        self.assertFalse(panel.refreshButton.isEnabled())
        self.assertEqual(self.history.await_count, 1)

    async def test_removing_a_player_while_loading_cannot_restore_it(self):
        started = asyncio.Event()

        async def hang(*args):
            started.set()
            await asyncio.Future()

        self.history.side_effect = hang
        self.page.show()
        self.page.viewSwitch.setCurrentItem('graph')
        await asyncio.wait_for(started.wait(), 3)
        task = self.page.graph.task
        sp.remove(PUUID)
        signalBus.savedPlayersChanged.emit()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIn('Save a player', self.page.graph.empty.text())
        self.assertFalse(sp.teammatePath(PUUID).exists())

    async def test_shared_teammate_does_not_claim_a_trio(self):
        sp.add('June', 'June#NA', None)
        for owner in (PUUID, 'June'):
            games = tuple(Roster(f'{owner}-{i}', when(20+i), {owner: owner, 'Koi': 'Koi#1'}) for i in range(2))
            samples.saveSample(sp.find(owner), samples.Sample('NA1', int(time.time()), games))
        panel = await self.showGraph()
        panel.canvas.playerSelected.emit('Koi')
        self.assertEqual((panel.player, panel.table.rowCount()), ('Koi', 2))
        self.assertEqual(panel.playerBox.currentData(), 'Koi')
        self.assertIn('0 of these 4', panel.evidence.text())
        panel.canvas.pairSelected.emit('Koi', PUUID)
        self.assertEqual(panel.mate, PUUID)
        panel.playerBox.setCurrentIndex(panel.playerBox.findData('June'))
        self.assertEqual(panel.player, 'June')
        opened = []
        signalBus.toCareerInterface.connect(opened.append)
        try:
            panel.careerButton.click()
            self.assertEqual(opened, ['June'])
        finally:
            signalBus.toCareerInterface.disconnect(opened.append)

    async def test_repeat_teammates_visible_even_if_each_saved_player_met_them_once(self):
        sp.add('June', 'June#NA', None)
        for owner in (PUUID, 'June'):
            game = Roster(f'{owner}-one', when(20), {owner: owner, 'Kai': 'Kai#1', 'Ray': 'Ray#1'})
            samples.saveSample(sp.find(owner), samples.Sample('NA1', int(time.time()), (game,)))
        panel = await self.showGraph()
        self.assertEqual({panel.player, panel.mate}, {'Kai', 'Ray'})
        self.assertEqual(panel.graph.gameCount, 2)
        self.assertTrue(panel.canvas.isVisible())
        panel.playerBox.setCurrentIndex(panel.playerBox.findData('June'))
        self.assertTrue(panel.empty.isVisible())
        panel.playerBox.setCurrentIndex(panel.playerBox.findData('Kai'))
        self.assertEqual((panel.player, panel.mate), ('Kai', 'Ray'))

    async def test_switch_metric_and_select_peer_keeps_correct_chart_and_counts(self):
        rosters = [Roster(str(i + 1), when(21), {PUUID: 'Mira', 'v': 'Vale'}) for i in range(5)]
        rosters += [Roster(str(10+i), when(22+i), {PUUID: 'Mira', 's': 'Sol'}) for i in range(3)]
        samples.saveSample(sp.find(PUUID), samples.Sample('NA1', int(time.time()), tuple(rosters)))
        panel = await self.showGraph()
        self.assertEqual(panel.mate, 'v')
        self.assertEqual(panel.chart.bars[0][0], 5)
        panel.daysButton.click()
        self.assertEqual(panel.table.item(0, 0).data(Qt.UserRole), 's')
        self.assertEqual(panel.mate, 'v')
        panel.table.setCurrentCell(0, 1)
        self.assertEqual(panel.mate, 's')
        self.assertEqual([n for n, _ in panel.chart.bars], [0, 1, 1, 1])
        self.assertEqual(panel.pairCount.text(), '3 matches · 3 days')

    async def test_server_switch_keeps_identical_game_numbers_separate(self):
        samples.saveSample(sp.find(PUUID), sample(PUUID, 'Koi'))
        connector.server = 'EUW1'
        sp.add('eu', 'Europe#EU', None)
        samples.saveSample(sp.find('eu'), sample('eu', 'Kai', server='EUW1'))
        panel = await self.showGraph()
        self.assertEqual(panel.server, 'EUW1')
        self.assertEqual(panel.player, 'eu')
        self.assertEqual(panel.graph.gameCount, 2)
        panel.serverBox.setCurrentIndex(panel.serverBox.findData('NA1'))
        self.assertEqual(panel.player, PUUID)
        self.assertEqual(panel.graph.gameCount, 2)
        self.assertFalse(panel.refreshButton.isEnabled())
        self.history.assert_not_called()

    async def test_chart_preserves_long_intervals_and_total(self):
        widget = TogetherChart()
        self.addCleanup(destroy, widget)
        widget.setTimes([when(1), when(1), when(31)], when(1), when(31))
        self.assertLessEqual(len(widget.bars), 10)
        self.assertEqual(sum(n for n, _ in widget.bars), 3)
        self.assertEqual(widget.bars[0][0], 2)
        self.assertEqual(widget.bars[-1][0], 1)
