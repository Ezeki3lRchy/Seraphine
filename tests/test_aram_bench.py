"""Isolated bench decisions, delayed swaps, and the Automation page controls."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.lol import aram_bench, champ_select
from app.lol.connector import LolClientConnector
from app.view.automation_interface import AutomationInterface
from app.view.main_window import MainWindow


def session(champion=5, bench=(1, 2, 3), queue=450, game=100, **fields):
    return {
        'gameId': game,
        'queueId': queue,
        'benchEnabled': True,
        'localPlayerCellId': 0,
        'myTeam': [{'cellId': 0, 'championId': champion, 'championPickIntent': 0}],
        'benchChampions': [{'championId': item, 'isPriority': False} for item in bench],
        'trades': [],
        'actions': [],
        'timer': {'phase': 'FINALIZATION', 'adjustedTimeLeftInPhase': 30_000},
        **fields,
    }


class BenchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for item, value in ((cfg.enableAramBenchSwap, True),
                            (cfg.aramBenchChampions, [2, 1, 3]),
                            (cfg.aramBenchSwapDelay, 3)):
            self.addCleanup(setattr, item, 'value', item.value)
            item.value = value
        self.delays = []

        async def sleep(seconds):
            gate = asyncio.Event()
            self.delays.append((seconds, gate))
            await gate.wait()

        self.enterContext(patch.object(aram_bench, 'asyncio', SimpleNamespace(
            sleep=sleep, create_task=asyncio.create_task, current_task=asyncio.current_task)))
        self.client = SimpleNamespace(
            getGameflowSessionQuietly=AsyncMock(return_value=None),
            getChampSelectSession=AsyncMock(return_value=session()),
            getBenchPickableChampions=AsyncMock(return_value=[1, 2, 3]),
            benchSwap=AsyncMock(return_value=True),
        )
        self.state = aram_bench.AramBenchSwap()
        self.addCleanup(self.state.stop)

    async def change(self, data):
        self.state.update(data, self.client)
        await asyncio.sleep(0)
        return self.state.task

    async def finish(self):
        _, gate = self.delays[-1]
        task = self.state.task
        self.assertIsNotNone(task)
        gate.set()
        await task

    async def test_disabled_and_unconfigured_make_no_requests(self):
        cfg.enableAramBenchSwap.value = False
        await self.change(session())
        cfg.enableAramBenchSwap.value = True
        cfg.aramBenchChampions.value = []
        await self.change(session())
        self.assertEqual(self.delays, [])
        self.client.getBenchPickableChampions.assert_not_awaited()
        self.client.benchSwap.assert_not_awaited()

    async def test_waits_once_and_uses_the_top_eligible_and_pickable_candidate(self):
        task = await self.change(session())
        for _ in range(5):
            self.assertIs(await self.change(session()), task)
        self.assertEqual([seconds for seconds, _ in self.delays], [3])
        self.client.getBenchPickableChampions.assert_not_awaited()
        self.client.getBenchPickableChampions.return_value = [True, 1, 3]
        await self.finish()
        self.client.benchSwap.assert_awaited_once_with(1)

    async def test_an_owned_high_priority_champion_is_never_downgraded(self):
        await self.change(session(champion=2))
        self.assertEqual(self.delays, [])
        self.client.benchSwap.assert_not_awaited()

    async def test_ignores_custom_other_modes_unconfirmed_identity_and_pre_lock(self):
        for data in (session(queue=420), session(queue='450'), session(isCustomGame=True),
                     session(benchEnabled=False), session(game=0), session(isSpectating=True),
                     session(timer={'phase': 'BAN_PICK', 'adjustedTimeLeftInPhase': 30_000}),
                     session(timer={'phase': 'FINALIZATION', 'adjustedTimeLeftInPhase': 3500})):
            with self.subTest(data=data):
                await self.change(data)
                self.assertEqual(self.delays, [])

    async def test_fresh_gameflow_is_required_if_the_queue_is_missing(self):
        for phase, game, queue in (('Lobby', 100, 450), ('ChampSelect', 101, 450), ('ChampSelect', 100, 420)):
            self.client.getGameflowSessionQuietly.return_value = {
                'phase': phase, 'gameData': {'gameId': game, 'queue': {'id': queue}}
            }
            await self.change(session(queue=None))
            await self.finish()
            self.client.getBenchPickableChampions.assert_not_awaited()
        self.client.getGameflowSessionQuietly.return_value = {
            'phase': 'ChampSelect', 'gameData': {'gameId': 100, 'queue': {'id': 2400}}
        }
        self.client.getChampSelectSession.return_value = session(queue=None)
        await self.change(session(queue=None))
        await self.finish()
        self.client.benchSwap.assert_awaited_once_with(2)

    async def test_preserves_manual_change_for_the_lobby_and_under_a_new_lobby_resumes(self):
        starting = await self.change(session())
        await self.change(session(champion=4))
        self.assertTrue(starting.cancelled())
        self.assertIsNone(await self.change(session(champion=5)))
        self.client.getChampSelectSession.return_value = session(game=101)
        self.assertIsNotNone(await self.change(session(game=101)))
        await self.finish()
        self.client.benchSwap.assert_awaited_once_with(2)

    async def test_bench_changes_restart_wait_and_trade_cancels(self):
        first = await self.change(session())
        second = await self.change(session(bench=(1, 3)))
        self.assertIsNot(first, second)
        self.assertTrue(first.cancelled())
        await self.change(session(bench=(1, 3), trades=[{'id': 7, 'state': 'RECEIVED'}]))
        self.assertTrue(second.cancelled())
        self.client.benchSwap.assert_not_awaited()

    async def test_selecting_a_new_bench_candidate_restarts_the_wait(self):
        first = await self.change(session(bench=(1, 3)))
        second = await self.change(session())
        self.assertTrue(first.cancelled())
        self.assertIsNot(second, first)
        self.assertEqual([seconds for seconds, _ in self.delays], [3, 3])
        await self.finish()
        self.client.benchSwap.assert_awaited_once_with(2)

    async def test_an_ally_hover_or_selection_is_excluded(self):
        data = session()
        data['myTeam'].append({'cellId': 1, 'championId': 1, 'championPickIntent': 2})
        self.client.getChampSelectSession.return_value = data
        await self.change(data)
        await self.finish()
        self.client.benchSwap.assert_awaited_once_with(3)

    async def test_fresh_selection_bench_hover_phase_and_identity_must_still_agree(self):
        baseline = session()
        for fresh in (session(champion=4), session(bench=(1, 3)),
                      session(trades=[{'state': 'SENT'}]),
                      session(game=101), session(queue=420),
                      session(timer={'phase': 'GAME_STARTING', 'adjustedTimeLeftInPhase': 30_000}),
                      session(timer={'phase': 'FINALIZATION', 'adjustedTimeLeftInPhase': 50})):
            with self.subTest(fresh=fresh):
                self.state.stop()
                self.state = aram_bench.AramBenchSwap()
                self.addCleanup(self.state.stop)
                self.client.getChampSelectSession.return_value = fresh
                await self.change(baseline)
                await self.finish()
                self.client.benchSwap.assert_not_awaited()

    async def test_disabling_or_changing_preferences_before_the_post_cancels(self):
        for item, changed in ((cfg.enableAramBenchSwap, False), (cfg.aramBenchSwapDelay, 8),
                              (cfg.aramBenchChampions, [3, 2, 1])):
            with self.subTest(item=item.name):
                original = item.value
                await self.change(session())
                try:
                    item.value = changed
                    await self.finish()
                    self.client.benchSwap.assert_not_awaited()
                finally:
                    item.value = original

    async def test_duplicate_events_after_post_wait_for_confirmation(self):
        self.client.getChampSelectSession.return_value = session(bench=(1, 3))
        initial = await self.change(session(bench=(1, 3)))
        release = asyncio.Event()

        async def post(champion):
            await release.wait()
            return True

        self.client.benchSwap.side_effect = post
        self.delays[-1][1].set()
        for _ in range(4):
            await asyncio.sleep(0)
        self.client.benchSwap.assert_awaited_once_with(1)
        self.assertIs(await self.change(session(bench=(1, 3))), initial)
        await self.change(session(champion=1, bench=(2, 3)))
        self.client.getChampSelectSession.return_value = session(champion=1, bench=(2, 3))
        release.set()
        await initial
        await asyncio.sleep(0)
        await self.finish()
        self.assertEqual([call.args for call in self.client.benchSwap.await_args_list], [(1,), (2,)])

    async def test_manual_change_during_post_wins(self):
        first = await self.change(session())
        release = asyncio.Event()

        async def post(champion):
            await release.wait()
            return True

        self.client.benchSwap.side_effect = post
        self.delays[-1][1].set()
        for _ in range(4):
            await asyncio.sleep(0)
        self.client.benchSwap.assert_awaited_once_with(2)
        await self.change(session(champion=4))
        release.set()
        await first
        self.assertTrue(self.state.manual)
        self.assertIsNone(await self.change(session(champion=4)))
        self.client.benchSwap.assert_awaited_once()

    async def test_refused_candidate_is_not_retried_on_later_duplicate_updates(self):
        self.client.getChampSelectSession.return_value = session(bench=(2,))
        self.client.benchSwap.return_value = False
        await self.change(session(bench=(2,)))
        await self.finish()
        self.assertIsNone(await self.change(session(bench=(2,))))
        self.client.benchSwap.assert_awaited_once_with(2)

    async def test_unknown_post_outcome_is_not_retried_or_followed_by_another_target(self):
        self.client.benchSwap.side_effect = OSError('connection interrupted')
        await self.change(session())
        await self.finish()
        self.assertIsNone(await self.change(session()))
        self.client.benchSwap.assert_awaited_once_with(2)

    async def test_gameflow_reset_discards_pending_decision(self):
        with patch.object(champ_select, 'connector', self.client):
            selection = champ_select.ChampionSelection()
            selection.updateAramBench(session())
            await asyncio.sleep(0)
            pending = selection.aramBench.task
            selection.reset()
            await asyncio.sleep(0)
            self.assertTrue(pending.cancelled())
            self.assertIsNone(selection.aramBench.task)
            self.client.benchSwap.assert_not_awaited()

    async def test_real_event_handler_schedules_the_bench_swap(self):
        selection = champ_select.ChampionSelection()
        self.addCleanup(selection.reset)
        no_op = AsyncMock()
        page = Mock(updateAllyIcon=no_op, updateEnemyIcon=no_op)
        window = SimpleNamespace(
            championSelection=selection, gameInfoInterface=page, _gameStatus='ChampSelect',
            _champSelectSeq=0, _champSelectShownSeq=0, _allyPairs={}, _allyGameInfoCache={},
            _MainWindow__namedAllies=Mock(),
            _MainWindow__refreshHiddenAllies=no_op, _MainWindow__refreshEnemies=Mock())
        data = session()
        with (patch.object(champ_select, 'connector', self.client),
              patch('app.view.main_window.autoTrade', new_callable=AsyncMock, return_value=False),
              patch('app.view.main_window.showOpggBuild', new_callable=AsyncMock, return_value=False)):
            await MainWindow._MainWindow__onChampSelectChanged(window, {'data': deepcopy(data)})
            await asyncio.sleep(0)
            self.delays[-1][1].set()
            await selection.aramBench.task
        self.client.benchSwap.assert_awaited_once_with(2)
        page.updateAllySummonersOrder.assert_called_once_with(data['myTeam'])


class BenchRequestTest(unittest.IsolatedAsyncioTestCase):
    async def test_204_succeeds_without_a_body_and_400_is_refused(self):
        response = AsyncMock()
        response.__aenter__.side_effect = [SimpleNamespace(status=204), SimpleNamespace(status=400)]
        request = AsyncMock(return_value=response)
        client = SimpleNamespace(_LolClientConnector__post=request)
        self.assertTrue(await LolClientConnector.benchSwap(client, 103))
        self.assertFalse(await LolClientConnector.benchSwap(client, 103))
        endpoint = '/lol-champ-select/v1/session/bench/swap/103'
        self.assertEqual([call.args for call in request.await_args_list], [(endpoint,), (endpoint,)])
        self.assertEqual(response.__aexit__.await_count, 2)

    async def test_bad_champion_id_is_refused_before_a_request(self):
        request = AsyncMock()
        client = SimpleNamespace(_LolClientConnector__post=request)
        for value in (0, True, '103'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                await LolClientConnector.benchSwap(client, value)
        request.assert_not_awaited()


class BenchSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.assertFalse(cfg.enableAramBenchSwap.defaultValue)
        for item in (cfg.enableAramBenchSwap, cfg.aramBenchChampions, cfg.aramBenchSwapDelay):
            self.addCleanup(setattr, item, 'value', item.value)
            item.value = item.defaultValue
        self.page = AutomationInterface()
        self.addCleanup(self.page.deleteLater)
        self.page.build()
        self.card = self.page.aramBenchSwapCard

    def test_controls_preserve_order_wait_and_clear(self):
        card = self.card
        self.assertIs(card.parent(), self.page.pickGroup)
        self.assertFalse(card.editorBuilt)
        self.assertFalse(card.switchButton.isEnabled())
        card.setChampions({1: ('First', QPixmap(28, 28)), 2: ('Second', QPixmap(28, 28))})
        card.setExpand(True)
        self.assertTrue(card.editorBuilt)
        self.assertEqual(card.delay.value(), 3)
        self.assertTrue(card.choose.isEnabled())
        card._savePreferences([2, 1, 2, 0])
        self.assertTrue(card.switchButton.isEnabled())
        self.assertEqual(cfg.get(cfg.aramBenchChampions), [2, 1])
        self.assertEqual(card.preferences.toolTip(), 'Second → First')
        card.switchButton.setChecked(True)
        card.delay.setValue(7)
        self.assertTrue(cfg.get(cfg.enableAramBenchSwap))
        self.assertEqual(cfg.get(cfg.aramBenchSwapDelay), 7)
        card.preferences.clearRequested.emit()
        self.assertEqual(cfg.get(cfg.aramBenchChampions), [])
        self.assertFalse(cfg.get(cfg.enableAramBenchSwap))
        self.assertFalse(card.switchButton.isEnabled())
