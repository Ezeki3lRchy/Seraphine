"""Opt-in recording. Exercise the real OBS WebSocket, match transitions and disk paths offscreen."""
import asyncio
from contextlib import closing
import sqlite3
import unittest
from unittest.mock import AsyncMock, Mock, patch

from app.lol import auto_recording as auto, recordings as rec
from app.lol.recording_match import Match
from tests.test_recording_match import session
from tests.test_recordings import RecordingFixture


class RecordingPolicyTest(unittest.TestCase):
    def setUp(self):
        self.match = Match('NA1', 121, 'player')
        self.next_match = Match('NA1', 122, 'player')
        self.notify = Mock()
        self.control = auto.AutoRecording(self.notify)
        self.loop = self.enterContext(patch.object(asyncio, 'get_running_loop')).return_value
        self.control.observed('idle')

    def start(self):
        c = self.control
        c.game('GameStart', self.match)
        self.assertEqual(c.take(False), 'StartRecord')
        c.observed('starting')
        c.observed('start')
        c.reply('StartRecord', True)

    def test_only_one_five_second_timer_across_end_phases(self):
        self.start()
        c = self.control
        for phase in ('PreEndOfGame', 'WaitingForStats', 'EndOfGame', 'Lobby', 'None'):
            c.game(phase, None)
        self.loop.call_later.assert_called_once_with(5, c._finish)
        self.assertFalse(c.ready.is_set())
        self.loop.call_later.call_args.args[1]()
        self.assertTrue(c.ready.is_set())
        self.assertEqual(c.take(True), 'StopRecord')
        self.assertIsNone(c.take(True))

    def test_reconnect_cancels_pending_end_and_status_recheck(self):
        self.start()
        c = self.control
        c.game('EndOfGame', None)
        timer = self.loop.call_later.return_value
        c.game('Reconnect', self.match)
        timer.cancel.assert_called_once()
        c.game('InProgress', self.match)
        self.assertFalse(c.ready.is_set())
        c.game('Lobby', None)
        self.loop.call_later.call_args.args[1]()
        self.assertTrue(c.ready.is_set())
        c.game('InProgress', self.match)
        self.assertIsNone(c.take(True))

    def test_automatic_stop_arriving_in_the_next_game_does_not_suppress_it(self):
        self.start()
        c = self.control
        c.game('EndOfGame', None)
        self.loop.call_later.call_args.args[1]()
        self.assertEqual(c.take(True), 'StopRecord')
        c.game('GameStart', self.next_match)
        c.observed('stopping')
        c.observed('stop')
        c.reply('StopRecord', True)
        self.assertEqual(c.take(False), 'StartRecord')

    def test_manual_stop_only_suppresses_the_same_match_even_without_a_lobby(self):
        self.start()
        c = self.control
        c.observed('stop')
        c.game('', None)
        c.game('InProgress', self.match)
        self.assertIsNone(c.take(False))
        c.game('', None)
        c.game('InProgress', self.next_match)
        self.assertEqual(c.take(False), 'StartRecord')

    def test_manual_stop_before_roster_is_resolved(self):
        c = self.control
        c.game('GameStart', None)
        c.observed('start')
        c.observed('stop')
        c.game('InProgress', self.match)
        self.assertIsNone(c.take(False))
        c.game('InProgress', self.next_match)
        self.assertEqual(c.take(False), 'StartRecord')

    def test_already_recording_or_stopped_at_status_check(self):
        c = self.control
        c.game('InProgress', self.match)
        self.assertIsNone(c.take(True))
        c.game('EndOfGame', None)
        self.loop.call_later.assert_not_called()
        c.observed('stop')
        c.game('GameStart', self.next_match)
        self.assertEqual(c.take(False), 'StartRecord')
        c.observed('start')
        c.reply('StartRecord', True)
        c.game('Lobby', None)
        self.loop.call_later.call_args.args[1]()
        self.assertIsNone(c.take(False))

    def test_loss_of_obs_connection_revokes_automatic_stop(self):
        self.start()
        c = self.control
        c.game('WaitingForStats', None)
        c.disconnected()
        self.notify.assert_called_once_with('autoDetached', '')
        self.loop.call_later.return_value.cancel.assert_called_once()
        c.observed('active')
        c.game('EndOfGame', None)
        self.assertIsNone(c.take(True))

    def test_no_alert_while_connecting_then_one_for_unavailable_obs(self):
        c = auto.AutoRecording(self.notify)
        c.game('GameStart', self.match)
        self.notify.assert_not_called()
        c.disconnected()
        c.game('InProgress', self.match)
        c.disconnected()
        self.notify.assert_called_once_with('autoUnavailable', '')
        c.observed('idle')
        self.assertEqual(c.take(False), 'StartRecord')

    def test_unconfirmed_start_does_not_claim_later_manual_recording(self):
        c = self.control
        c.game('GameStart', self.match)
        self.assertEqual(c.take(False), 'StartRecord')
        c.reply('StartRecord', True)
        self.loop.call_later.call_args.args[1]()
        self.notify.assert_called_once_with('autoStartFailed', '')
        c.observed('start')
        c.game('EndOfGame', None)
        self.assertEqual(self.loop.call_later.call_count, 1)
        self.assertIsNone(c.take(True))

    def test_missing_transition_can_recover_on_the_next_match(self):
        for missing in ('start', 'stop'):
            with self.subTest(missing=missing):
                c = self.control = auto.AutoRecording(self.notify)
                c.observed('idle')
                if missing == 'start':
                    c.game('GameStart', self.match)
                    self.assertEqual(c.take(False), 'StartRecord')
                    c.observed('starting')
                    c.reply('StartRecord', True)
                else:
                    self.start()
                    c.game('EndOfGame', None)
                    self.loop.call_later.call_args.args[1]()
                    self.assertEqual(c.take(True), 'StopRecord')
                    c.observed('stopping')
                    c.reply('StopRecord', True)
                self.loop.call_later.call_args.args[1]()
                self.assertFalse(c.ready.is_set())
                c.game('GameStart', self.next_match)
                self.assertEqual(c.take(False), 'StartRecord')

    def test_pauses_and_file_splits_do_not_transfer_control(self):
        self.start()
        c = self.control
        for kind in ('pause', 'resume', 'split', 'pause'):
            c.observed(kind)
        c.game('EndOfGame', None)
        self.loop.call_later.call_args.args[1]()
        self.assertEqual(c.take(True), 'StopRecord')

    def test_stop_failure_never_retries_against_another_recording(self):
        self.start()
        c = self.control
        c.game('EndOfGame', None)
        self.loop.call_later.call_args.args[1]()
        self.assertEqual(c.take(True), 'StopRecord')
        c.reply('StopRecord', True)
        self.loop.call_later.call_args.args[1]()
        self.notify.assert_called_once_with('autoStopFailed', '')
        c.game('Lobby', None)
        self.assertIsNone(c.take(True))


class AutoRecordingTest(RecordingFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.cfg.obsAutoRecord = True
        self.enterContext(patch.object(auto, '_POST_ROLL', 0.06))
        self.commands = asyncio.Queue()
        self.hold_status = False

    async def _request(self, ws, req):
        name = req['requestType']
        if name in ('StartRecord', 'StopRecord') or (name == 'GetRecordStatus' and self.hold_status):
            self.commands.put_nowait(req)
        else:
            await super()._request(ws, req)

    async def _command(self, name):
        request = await asyncio.wait_for(self.commands.get(), 20)
        self.assertEqual(request['requestType'], name)
        self.assertNotIn('requestData', request)
        return request

    async def _reply(self, request, *, ok=True, data=None):
        packet = {'requestId': request['requestId'], 'requestType': request['requestType'],
                  'requestStatus': {'result': ok, 'code': 100 if ok else 500}}
        if data is not None:
            packet['responseData'] = data
        await self.ws.send_json({'op': 7, 'd': packet})

    async def _start(self, *, event_first=False):
        command = await self._command('StartRecord')
        if event_first:
            await self._hotkey(expect_start=False)
        await self._reply(command)  # Real StartRecord success has no responseData.
        if not event_first:
            await self._hotkey(expect_start=False)
        await self._expect('recording')

    async def _quiet(self):
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(self.commands.get(), 0.14)

    async def test_loading_to_end_uses_normal_rename_and_one_match_link(self):
        await self._connect()
        self.service.context('ChampSelect', session())
        self.assertEqual(self.requests, ['GetRecordStatus'])
        self.service.context('GameStart', session())
        await self._start()
        self.service.context('InProgress', session())
        self.service.context('InProgress', None)
        self.service.context('WaitingForStats', None)
        self.service.context('EndOfGame', None)
        stop = await self._command('StopRecord')
        original = self._video()
        await self._hotkey(original)
        await self._reply(stop, data={'outputPath': str(original)})
        await self._expect('waiting')
        renamed = await self._expect('saved')
        self.assertFalse(original.exists())
        self.assertEqual((self.folder / renamed).read_bytes(), b'unchanged-original')
        self.lookup.assert_awaited_once_with(121)
        with closing(sqlite3.connect(self.library.db)) as db:
            self.assertEqual(db.execute('SELECT game_id FROM recording_matches').fetchall(), [(121,)])
        self.assertEqual(self.requests, ['GetRecordStatus', 'GetRecordStatus', 'StartRecord',
                                         'GetRecordStatus', 'StopRecord', 'GetProfileParameter'])

    async def test_spectator_replay_and_unconfirmed_roster_never_start(self):
        await self._connect()
        for extra in ({'isSpectator': True}, {'isReplay': True}, {'isSpectating': True}):
            self.service.context('GameStart', dict(session(), **extra))
            self.service.context('InProgress', None)
            self._lobby()
        self.service.context('GameStart', {'gameData': {'gameId': 121}})
        with patch.object(rec.connector, 'getGameflowSessionQuietly', new=AsyncMock(return_value=session(122))):
            self.service.context('InProgress', None)
            await self.service._probe
        self._lobby()
        await self._quiet()
        self.assertEqual(self.requests, ['GetRecordStatus'])

    async def test_early_incomplete_roster_gets_one_automatic_refresh(self):
        await self._connect()
        self.service.context('GameStart', {'gameData': {'gameId': 121, 'teamOne': []}})
        with patch.object(rec.connector, 'getGameflowSessionQuietly', new=AsyncMock(return_value=session())) as retry:
            self.service.context('InProgress', None)
            await self._start()
            self.service.context('InProgress', None)
        retry.assert_awaited_once_with()
        self.assertEqual(self.requests.count('StartRecord'), 1)

    async def test_game_id_missing_at_load_can_be_confirmed_in_game(self):
        await self._connect()
        self.service.context('GameStart', {'gameData': {}})
        with patch.object(rec.connector, 'getGameflowSessionQuietly', new=AsyncMock(return_value=session())) as retry:
            self.service.context('InProgress', None)
            await self._start()
            self.service.context('InProgress', None)
        retry.assert_awaited_once_with()
        self.assertEqual(self.service.timeline.match.game_id, 121)

    async def test_new_spectator_snapshot_invalidates_pending_unknown_game(self):
        await self._connect()
        self.service.context('GameStart', {'gameData': {}})
        entered = asyncio.Event()

        async def slow():
            entered.set()
            await asyncio.Event().wait()

        with patch.object(rec.connector, 'getGameflowSessionQuietly', side_effect=slow):
            self.service.context('InProgress', None)
            await asyncio.wait_for(entered.wait(), 20)
            probe = self.service._probe
            self.service.context('InProgress', dict(session(), isSpectator=True))
            with self.assertRaises(asyncio.CancelledError):
                await probe
        await self._quiet()
        self.assertEqual(self.requests, ['GetRecordStatus'])

    async def test_enabling_in_a_confirmed_match_checks_obs_first(self):
        self._game()
        await self._connect()
        await self._start()
        self.assertFalse(self.states.qsize())
        self.assertEqual(self.requests, ['GetRecordStatus', 'GetRecordStatus', 'StartRecord'])

    async def test_manual_recording_at_connection_is_never_stopped(self):
        self.active = True
        await self._connect()
        self._game()
        self._lobby()
        await self._quiet()
        self.assertEqual(self.requests, ['GetRecordStatus'])

    async def test_paused_manual_recording_at_recheck_is_never_taken_over(self):
        await self._connect()
        self.hold_status = True
        self._game()
        status = await self._command('GetRecordStatus')
        await self._reply(status, data={'outputActive': False, 'outputPaused': True})
        await self._quiet()
        self.service.context('EndOfGame', None)
        await self._quiet()
        self.assertEqual(self.requests, ['GetRecordStatus', 'GetRecordStatus'])

    async def test_manual_start_during_arming_status_read(self):
        await self._connect()
        self.hold_status = True
        self._game()
        status = await self._command('GetRecordStatus')
        await self._hotkey(expect_start=False)
        await self._reply(status, data={'outputActive': False})
        await self._expect('recording')
        self._lobby()
        await self._quiet()

    async def test_new_phase_before_preflight_cancels_start(self):
        await self._connect()
        self.hold_status = True
        self._game()
        status = await self._command('GetRecordStatus')
        self._lobby()
        await self._reply(status, data={'outputActive': False})
        await self._quiet()
        self.assertFalse(self.library.db.exists())

    async def test_manual_stop_during_match_holds_until_next_match(self):
        await self._connect()
        self._game()
        await self._start(event_first=True)
        await self._hotkey(self._video())
        await self._expect('waiting')
        self.service.context('Reconnect', None)
        self.service.context('InProgress', session())
        await self._quiet()
        self._lobby()
        await self._expect('saved')
        self._game(122)
        await self._start()
        self.assertEqual(self.requests.count('StartRecord'), 2)
        self.assertNotIn('StopRecord', self.requests)

    async def test_manual_restart_during_stop_preflight_is_never_stopped(self):
        await self._connect()
        self._game()
        await self._start()
        self.hold_status = True
        self._lobby()
        status = await self._command('GetRecordStatus')
        await self._hotkey(self._video())
        await self._hotkey(expect_start=False)
        await self._reply(status, data={'outputActive': True})
        await self._expect('recording')
        self.service.context('EndOfGame', None)
        await self._quiet()
        self.assertNotIn('StopRecord', self.requests)

    async def test_disconnect_and_reconnect_do_not_terminate_the_match(self):
        await self._connect()
        self._game()
        await self._start(event_first=True)
        self.service.context('', None)
        self.service.context('Reconnect', None)
        self.service.context('InProgress', session())
        await self._quiet()
        self._lobby()
        command = await self._command('StopRecord')
        await self._reply(command, data={'outputPath': 'ignored.mkv'})
        await self._hotkey(self._video())
        await self._expect('uncertain')
        self.assertEqual(self.requests.count('StartRecord'), 1)
        self.assertEqual(self.requests.count('StopRecord'), 1)

    async def test_failed_start_cannot_own_adjacent_manual_event(self):
        await self._connect()
        self._game()
        request = await self._command('StartRecord')
        await self._hotkey(expect_start=False)
        await self._reply(request, ok=False)
        await self._expect('autoStartFailed')
        await self._expect('recording')
        self._lobby()
        await self._quiet()

    async def test_missing_status_code_does_not_authorize_an_automatic_stop(self):
        await self._connect()
        self._game()
        request = await self._command('StartRecord')
        await self.ws.send_json({'op': 7, 'd': dict(request, requestStatus={'result': True})})
        await self._expect('autoStartFailed')
        await self._hotkey()
        self._lobby()
        await self._quiet()

    async def test_obs_gap_does_not_transfer_stop_rights_or_retry_same_game(self):
        await self._connect()
        self._game()
        await self._start()
        await self.ws.close()
        await self._expect('autoDetached')
        await self._expect('disconnected')
        await self._expect('recording')
        self._lobby()
        await self._quiet()
        self.assertEqual(self.connections, 2)
        self.assertNotIn('StopRecord', self.requests)
        self.assertEqual(self.requests.count('StartRecord'), 1)

    async def test_manual_stop_cannot_be_undone_by_saving_settings(self):
        await self._connect()
        self._game()
        await self._start()
        await self._hotkey(self._video())
        await self._expect('waiting')
        await self._connect()
        self.service.context('InProgress', session())
        await self._quiet()
        self.assertEqual(self.requests.count('StartRecord'), 1)

    async def test_stop_rejection_is_visible_and_does_not_loop(self):
        await self._connect()
        self._game()
        await self._start()
        self._lobby()
        await self._reply(await self._command('StopRecord'), ok=False)
        await self._expect('autoStopFailed')
        self.service.context('EndOfGame', None)
        await self._quiet()

    async def test_disabling_during_grace_period_leaves_control_to_user(self):
        await self._connect()
        self._game()
        await self._start()
        self._lobby()
        self.cfg.obsEnabled = False
        self.service.configure()
        await self._expect('autoDetached')
        await self._expect('off')
        await self._quiet()
        self.assertNotIn('StopRecord', self.requests)
        await self.service.aclose()
        self.assertFalse(self.service._tasks)
