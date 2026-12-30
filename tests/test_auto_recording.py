"""Opt-in recording. Exercise the real OBS WebSocket, match transitions and disk paths offscreen."""
import asyncio
from contextlib import closing
import heapq
from itertools import count
import sqlite3
from threading import Event
from types import SimpleNamespace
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

    def test_practice_never_requests_obs_or_warns_if_unavailable(self):
        c = self.control
        c.disconnected()
        c.game('GameStart', self.match, practice=True)
        c.game('InProgress', self.match, practice=True)
        c.disconnected()
        self.notify.assert_not_called()
        c.observed('idle')
        self.assertFalse(c.ready.is_set())
        self.assertIsNone(c.take(False))
        c.game('InProgress', self.next_match)
        self.assertEqual(c.take(False), 'StartRecord')

    def test_late_practice_stop_survives_partial_reconnect_but_not_new_manual_output(self):
        self.start()
        c = self.control
        c.game('InProgress', self.match, practice=True)
        c.game('Reconnect', None)
        c.game('InProgress', None)
        self.assertTrue(c.ready.is_set())
        c.observed('stop')
        c.observed('start')
        self.assertIsNone(c.take(True))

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
                if missing == 'start':
                    self.notify.assert_called_with('autoStartPending', '')
                    self.loop.call_later.call_args.args[1]()
                    self.notify.assert_called_with('autoStartFailed', '')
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


class RecordingClock:
    def __init__(self):
        self.now = 0
        self.timers = []
        self.serial = count()

    def call_later(self, delay, callback):
        cancelled = Event()
        heapq.heappush(self.timers, (self.now + delay, next(self.serial), callback, cancelled))
        return SimpleNamespace(cancel=cancelled.set)

    def advance(self, seconds):
        deadline = self.now + seconds
        while self.timers and self.timers[0][0] <= deadline:
            self.now, _, callback, cancelled = heapq.heappop(self.timers)
            if not cancelled.is_set():
                callback()
        self.now = deadline


class SlowRecordingPolicyTest(unittest.TestCase):
    def setUp(self):
        self.clock = RecordingClock()
        self.enterContext(patch.object(asyncio, 'get_running_loop', return_value=self.clock))
        self.enterContext(patch.object(auto, 'monotonic', side_effect=lambda: self.clock.now))
        self.match = Match('NA1', 121, 'player')
        self.next_match = Match('NA1', 122, 'player')
        self.notify = Mock()
        self.control = auto.AutoRecording(self.notify)
        self.control.observed('idle')

    def request(self):
        self.control.game('GameStart', self.match)
        self.assertEqual(self.control.take(False), 'StartRecord')
        self.assertIsNone(self.control.take(False))

    def test_waiting_over_five_seconds_does_not_lose_an_attributable_start(self):
        self.request()
        self.control.observed('starting')
        self.control.reply('StartRecord', True)
        self.clock.advance(5)
        self.notify.assert_called_once_with('autoStartPending', '')
        self.assertIsNone(self.control.take(False))
        self.clock.advance(20)
        self.control.observed('start')
        self.control.game('EndOfGame', None)
        self.clock.advance(5)
        self.assertEqual(self.control.take(True), 'StopRecord')
        self.control.reply('StopRecord', True)
        self.control.observed('stop')
        self.assertEqual(self.control.finished_match, self.match)
        self.clock.advance(30)
        self.notify.assert_called_once()

    def test_ack_before_starting_allows_a_six_second_confirmation(self):
        self.request()
        self.control.reply('StartRecord', True)
        self.clock.advance(2)
        self.control.observed('starting')
        self.clock.advance(4)
        self.control.observed('start')
        self.control.game('EndOfGame', None)
        self.clock.advance(5)
        self.assertEqual(self.control.take(True), 'StopRecord')

    def test_confirmation_after_the_post_roll_can_finish_the_original_attempt(self):
        self.request()
        self.control.observed('starting')
        self.control.reply('StartRecord', True)
        self.clock.advance(1)
        self.control.game('EndOfGame', None)
        self.clock.advance(5)
        self.assertIsNone(self.control.take(False))
        self.control.observed('start')
        self.assertEqual(self.control.take(True), 'StopRecord')

    def test_expiry_is_bounded_and_a_later_event_is_manual(self):
        self.request()
        self.control.observed('starting')
        self.control.reply('StartRecord', True)
        self.clock.advance(30)
        self.assertEqual([call.args for call in self.notify.call_args_list],
                         [('autoStartPending', ''), ('autoStartFailed', '')])
        self.control.game('InProgress', self.match)
        self.assertIsNone(self.control.take(False))
        self.control.observed('start')
        self.control.game('EndOfGame', None)
        self.clock.advance(5)
        self.assertIsNone(self.control.take(True))

    def test_deadline_still_applies_if_the_event_loop_could_not_run_the_timer(self):
        self.request()
        self.control.observed('starting')
        self.control.reply('StartRecord', True)
        self.clock.now = 31
        self.control.observed('start')
        self.control.game('EndOfGame', None)
        self.assertIsNone(self.control.take(True))
        self.notify.assert_called_once_with('autoStartFailed', '')

    def test_late_starting_state_is_not_evidence_for_a_slow_attempt(self):
        self.request()
        self.control.reply('StartRecord', True)
        self.clock.now = 6
        self.control.observed('starting')
        self.control.observed('start')
        self.control.game('EndOfGame', None)
        self.assertIsNone(self.control.take(True))
        self.notify.assert_called_once_with('autoStartFailed', '')

    def test_gameflow_gap_during_or_after_late_confirmation_revokes_stop(self):
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed):
                self.control = auto.AutoRecording(self.notify)
                self.control.observed('idle')
                self.request()
                self.control.observed('starting')
                self.control.reply('StartRecord', True)
                self.clock.advance(6)
                if confirmed:
                    self.control.observed('start')
                self.control.game('', None)
                self.control.game('Reconnect', self.match)
                if not confirmed:
                    self.control.observed('start')
                self.control.game('EndOfGame', None)
                self.clock.advance(5)
                self.assertIsNone(self.control.take(True))
                self.notify.assert_called_with('autoDetached', '')

    def test_manual_stop_and_restart_after_pending_is_not_an_automatic_recording(self):
        self.request()
        self.control.observed('starting')
        self.control.reply('StartRecord', True)
        self.clock.advance(5)
        self.control.observed('stopping')
        self.control.observed('stop')
        self.control.observed('starting')
        self.control.observed('start')
        self.control.game('EndOfGame', None)
        self.clock.advance(5)
        self.assertIsNone(self.control.take(True))
        self.notify.assert_called_with('autoDetached', '')

    def test_duplicate_start_after_late_confirmation_revokes_stop(self):
        self.request()
        self.control.observed('starting')
        self.control.reply('StartRecord', True)
        self.clock.advance(6)
        self.control.observed('start')
        self.control.observed('start')
        self.control.game('EndOfGame', None)
        self.clock.advance(5)
        self.assertIsNone(self.control.take(True))
        self.notify.assert_called_with('autoDetached', '')

    def test_two_starting_events_invalidate_the_attempt_before_its_reply(self):
        self.request()
        self.control.observed('starting')
        self.control.observed('starting')
        self.control.observed('start')
        self.control.reply('StartRecord', True)
        self.control.game('EndOfGame', None)
        self.clock.advance(5)
        self.assertIsNone(self.control.take(True))
        self.notify.assert_called_once_with('autoDetached', '')

    def test_new_match_cannot_inherit_pending_start(self):
        self.request()
        self.control.observed('starting')
        self.control.reply('StartRecord', True)
        self.clock.advance(5)
        self.control.game('GameStart', self.next_match)
        self.assertIsNone(self.control.take(False))
        self.control.observed('start')
        self.control.game('EndOfGame', None)
        self.clock.advance(5)
        self.assertIsNone(self.control.take(True))
        self.notify.assert_called_with('autoDetached', '')

    def test_active_snapshot_does_not_complete_pending_start(self):
        self.request()
        self.control.observed('starting')
        self.control.reply('StartRecord', True)
        self.clock.advance(5)
        self.control.observed('active')
        self.control.game('EndOfGame', None)
        self.clock.advance(5)
        self.assertIsNone(self.control.take(True))
        self.notify.assert_called_with('autoDetached', '')

    def test_practice_discovered_during_late_wait_revokes_pending_start(self):
        self.request()
        self.control.observed('starting')
        self.control.reply('StartRecord', True)
        self.clock.advance(5)
        self.control.game('InProgress', self.match, practice=True)
        self.control.observed('start')
        self.control.game('EndOfGame', None)
        self.clock.advance(5)
        self.assertIsNone(self.control.take(True))


class BufferedHotkeyTest(unittest.IsolatedAsyncioTestCase):
    async def test_manual_restart_queued_just_after_status_reply_prevents_stop(self):
        from app.lol import obs_client

        c = auto.AutoRecording(Mock())
        c.observed('idle')
        c.game('InProgress', Match('NA1', 121, 'player'))
        self.assertEqual(c.take(False), 'StartRecord')
        c.observed('starting')
        with patch.object(auto, 'monotonic', return_value=1):
            c.reply('StartRecord', True)
        with patch.object(auto, 'monotonic', return_value=26):
            c.observed('start')
        with patch.object(auto, '_POST_ROLL', 0):
            c.game('EndOfGame', None)
        await asyncio.wait_for(c.ready.wait(), 2)

        # The status reply belongs to the old recording. OBS has already
        # queued its stop and a hotkey start by the time we read the reply.
        frames = asyncio.Queue()
        commands = []

        async def send(packet):
            request = packet['d']
            commands.append(request['requestType'])
            frames.put_nowait((7, dict(request, requestStatus={'result': True, 'code': 100},
                                       responseData={'outputActive': True})))
            if request['requestType'] == 'GetRecordStatus':
                for state in ('STOPPED', 'STARTING', 'STARTED'):
                    event = {'outputState': 'OBS_WEBSOCKET_OUTPUT_' + state, 'outputPath': 'match.mkv'}
                    frames.put_nowait((5, {'eventType': 'RecordStateChanged', 'eventData': event}))

        def enqueue(kind, _path):
            c.observed(kind)

        ws = SimpleNamespace(send_json=send)
        with patch.object(obs_client, '_receive', lambda _ws: frames.get()):
            await obs_client._event_or_command(ws, enqueue, count(), c)
        self.assertEqual(commands, ['GetRecordStatus'])
        self.assertFalse(c.ready.is_set())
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

    async def _starting(self):
        await self.ws.send_json({'op': 5, 'd': {'eventType': 'RecordStateChanged',
                                                'eventData': {'outputState': 'OBS_WEBSOCKET_OUTPUT_STARTING'}}})

    async def test_slow_start_keeps_original_match_and_is_indexed_as_automatic(self):
        self.enterContext(patch.object(auto, '_CONFIRM_TIMEOUT', 0.05))
        self.enterContext(patch.object(auto, '_LATE_START_LIMIT', 2))
        await self._connect()
        self._game()
        request = await self._command('StartRecord')
        await self._starting()
        await self._reply(request)
        await self._expect('autoStartPending')
        await self._hotkey()
        self._lobby()
        stop = await self._command('StopRecord')
        original = self._video()
        await self._hotkey(original)
        await self._reply(stop, data={'outputPath': str(original)})
        await self._expect('waiting')
        await self._expect('saved')
        with closing(sqlite3.connect(self.library.db)) as db:
            self.assertEqual(db.execute('SELECT game_id FROM recording_matches').fetchall(), [(121,)])
            self.assertEqual(db.execute('SELECT count(*) FROM recording_automatic').fetchone()[0], 1)
        self.assertEqual(self.requests.count('StartRecord'), 1)
        self.assertEqual(self.requests.count('StopRecord'), 1)

    async def test_late_start_after_obs_reconnect_is_left_to_the_player(self):
        self.enterContext(patch.object(auto, '_CONFIRM_TIMEOUT', 0.05))
        self.enterContext(patch.object(auto, '_LATE_START_LIMIT', 2))
        await self._connect()
        self._game()
        request = await self._command('StartRecord')
        await self._reply(request)
        await self._starting()
        await self._expect('autoStartPending')
        await self.ws.close()
        await self._expect('autoDetached')
        await self._expect('disconnected')
        await self._expect('idle')
        await self._hotkey()
        self._lobby()
        await self._quiet()
        self.assertEqual(self.connections, 2)
        self.assertEqual(self.requests.count('StartRecord'), 1)
        self.assertNotIn('StopRecord', self.requests)

    async def test_disabling_while_waiting_for_a_late_start_leaves_obs_alone(self):
        self.enterContext(patch.object(auto, '_CONFIRM_TIMEOUT', 0.05))
        self.enterContext(patch.object(auto, '_LATE_START_LIMIT', 2))
        await self._connect()
        self._game()
        request = await self._command('StartRecord')
        await self._starting()
        await self._reply(request)
        await self._expect('autoStartPending')
        self.cfg.obsAutoRecord = False
        self.service.configure()
        await self._expect('autoDetached')
        await self._expect('connecting')
        await self._expect('idle')
        await self._hotkey()
        self._lobby()
        await self._quiet()
        self.assertEqual(self.requests.count('StartRecord'), 1)
        self.assertNotIn('StopRecord', self.requests)

    async def test_wrong_start_reply_does_not_authorize_stop(self):
        await self._connect()
        self._game()
        request = await self._command('StartRecord')
        await self._starting()
        await self._reply(dict(request, requestId='stale-request'))
        await self._expect('autoDetached')
        await self._expect('disconnected')
        await self._expect('idle')
        await self._hotkey()
        self._lobby()
        await self._quiet()
        self.assertEqual(self.requests.count('StartRecord'), 1)
        self.assertNotIn('StopRecord', self.requests)

    async def test_loading_to_end_uses_normal_rename_and_one_match_link(self):
        await self._connect()
        self.service.context('ChampSelect', session())
        self.assertEqual(self.requests, ['GetRecordStatus'])
        ranked = session()
        ranked['gameData']['queue'] = {'id': 420}
        self.service.context('GameStart', ranked)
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
            self.assertEqual(db.execute('SELECT count(*) FROM recording_automatic').fetchone()[0], 1)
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

    async def test_practice_stays_off_through_reconnect_and_next_match_starts(self):
        await self._connect()
        practice = session()
        practice['gameData']['queue'] = {'id': 3140}
        self.service.context('GameStart', practice)
        await self._quiet()
        self.service.context('InProgress', None)
        self.service.context('Reconnect', None)
        self.service.context('InProgress', session())
        await self._quiet()
        self.assertEqual(self.requests, ['GetRecordStatus'])
        self.assertFalse(self.library.db.exists())
        ranked = session(122)
        ranked['gameData']['queue'] = {'id': 420}
        self.service.context('GameStart', ranked)
        await self._start()
        self.assertEqual(self.requests.count('StartRecord'), 1)

    async def test_training_detected_before_enabling_does_not_take_over_hotkeys(self):
        practice = dict(session(), map={'gameMode': 'PRACTICETOOL'})
        practice['gameData'].update(queue={'id': 0}, isCustomGame=True)
        self.service.context('InProgress', practice)
        await self._connect()
        await self._quiet()
        self.assertEqual(self.requests, ['GetRecordStatus'])
        await self._hotkey()
        self.assertEqual(self.service.timeline.match.game_id, 121)
        self._lobby()
        await self._quiet()
        self.assertNotIn('StopRecord', self.requests)
        await self._hotkey(self._video())
        await self._expect('waiting')
        await self._expect('saved')
        self.lookup.assert_awaited_once_with(121)

    async def test_known_practice_with_partial_roster_needs_no_automatic_probe(self):
        await self._connect()
        for game_id, data in ((121, {'gameId': 121}), (122, {})):
            data['queue'] = {'gameMode': 'PRACTICETOOL'}
            self.service.context('GameStart', {'gameData': data})
            with patch.object(rec.connector, 'getGameflowSessionQuietly', return_value=session(game_id)) as read:
                self.service.context('InProgress', None)
                await self._quiet()
                read.assert_not_awaited()
            self.service.context('InProgress', session(game_id))
            await self._quiet()
            self._lobby()
        self.assertEqual(self.requests, ['GetRecordStatus'])

    async def test_practice_detected_by_roster_refresh_is_skipped(self):
        await self._connect()
        self.service.context('GameStart', {'gameData': {'gameId': 121}})
        practice = session()
        practice['gameData']['queue'] = {'gameMode': 'PRACTICETOOL'}
        with patch.object(rec.connector, 'getGameflowSessionQuietly', new=AsyncMock(return_value=practice)):
            self.service.context('InProgress', None)
            await self.service._probe
        await self._quiet()
        self.assertEqual(self.requests, ['GetRecordStatus'])
        self.assertEqual(self.service.timeline.match.game_id, 121)

    async def test_refresh_can_confirm_practice_before_local_player_appears(self):
        await self._connect()
        self.service.context('GameStart', {'gameData': {'gameId': 121}})
        partial = {'gameData': {'gameId': 121, 'queue': {'id': 3140}}}
        with patch.object(rec.connector, 'getGameflowSessionQuietly', new=AsyncMock(return_value=partial)):
            self.service.context('InProgress', None)
            await self.service._probe
        self.assertIsNone(self.service.timeline.match)
        self.service.context('InProgress', session())
        await self._quiet()
        self.assertEqual(self.requests, ['GetRecordStatus'])
        self.assertEqual(self.service.timeline.match.game_id, 121)

    async def test_unresolved_custom_queue_at_in_progress_is_checked_once(self):
        await self._connect()
        ambiguous = session()
        ambiguous['gameData']['queue'] = {'id': 0}
        normal = dict(ambiguous, map={'gameMode': 'CLASSIC'})
        entered, release = asyncio.Event(), asyncio.Event()

        async def read_mode():
            entered.set()
            await release.wait()
            return normal

        with patch.object(rec.connector, 'getGameflowSessionQuietly', side_effect=read_mode) as read:
            self.service.context('GameStart', None)
            self.service.context('InProgress', None)
            self.service.context('InProgress', ambiguous)
            await asyncio.wait_for(entered.wait(), 20)
            probe = self.service._probe
            self.service.context('InProgress', ambiguous)
            self.assertIs(self.service._probe, probe)
            release.set()
            await self._start()
            self.service.context('InProgress', None)
            read.assert_awaited_once_with()
        self.assertEqual(self.requests.count('StartRecord'), 1)

    async def test_failed_or_inconclusive_mode_check_waits_for_explicit_evidence(self):
        await self._connect()
        for game_id, answer in ((121, None), (122, {'gameData': {'gameId': 122}})):
            ambiguous = session(game_id)
            ambiguous['gameData']['queue'] = {'id': 0}
            self.service.context('GameStart', ambiguous)
            with patch.object(rec.connector, 'getGameflowSessionQuietly', return_value=answer) as read:
                self.service.context('InProgress', None)
                await self.service._probe
                self.service.context('InProgress', ambiguous)
                await self._quiet()
                read.assert_awaited_once_with()
            self.assertEqual(self.states.qsize(), 1)
            await self._expect('autoModeUnknown')
            if game_id == 121:
                self.service.context('InProgress', dict(ambiguous, map={'gameMode': 'PRACTICETOOL'}))
                await self._quiet()
                self._lobby()
            else:
                self.service.context('InProgress', dict(ambiguous, map={'gameMode': 'CLASSIC'}))
                await self._start()
        self.assertEqual(self.requests, ['GetRecordStatus', 'GetRecordStatus', 'StartRecord'])

    async def test_unbound_practice_survives_a_connection_gap_but_not_a_ranked_queue(self):
        await self._connect()
        early = {'gameData': {'queue': {'id': 3140}}}
        self.service.context('GameStart', early)
        self.service.context('', None)
        self.service.context('Reconnect', None)
        self.service.context('InProgress', session())
        await self._quiet()
        self.service.context('GameStart', early)
        ranked = session(122)
        ranked['gameData']['queue'] = {'id': 420}
        self.service.context('InProgress', ranked)
        await self._start()
        self.assertEqual(self.requests.count('StartRecord'), 1)

    async def test_practice_discovered_during_obs_status_check_cancels_start(self):
        await self._connect()
        self.hold_status = True
        self._game()
        status = await self._command('GetRecordStatus')
        self.service.context('InProgress', dict(session(), map={'gameMode': 'PRACTICETOOL'}))
        await self._reply(status, data={'outputActive': False})
        await self._quiet()
        self.assertNotIn('StartRecord', self.requests)

    async def test_practice_discovered_after_start_request_stops_only_confirmed_automatic_output(self):
        await self._connect()
        self._game()
        start = await self._command('StartRecord')
        self.service.context('InProgress', dict(session(), map={'gameMode': 'PRACTICETOOL'}))
        await self._reply(start)
        await self._quiet()
        await self._hotkey()
        stop = await self._command('StopRecord')
        await self._reply(stop, data={'outputPath': 'ignored.mkv'})
        await self._hotkey(self._video())
        await self._expect('waiting')
        self.service.context('InProgress', session())
        await self._quiet()
        self.assertEqual(self.requests.count('StartRecord'), 1)

    async def test_early_incomplete_roster_gets_one_automatic_refresh(self):
        await self._connect()
        self.service.context('GameStart', {'gameData': {'gameId': 121, 'teamOne': [], 'queue': {'id': 420}}})
        with patch.object(rec.connector, 'getGameflowSessionQuietly', new=AsyncMock(return_value=session())) as retry:
            self.service.context('InProgress', None)
            await self._start()
            self.service.context('InProgress', None)
        retry.assert_awaited_once_with()
        self.assertEqual(self.requests.count('StartRecord'), 1)

    async def test_game_id_missing_at_load_can_be_confirmed_in_game(self):
        await self._connect()
        self.service.context('GameStart', {'gameData': {}})
        aram = session()
        aram['gameData']['queue'] = {'id': 450}
        with patch.object(rec.connector, 'getGameflowSessionQuietly', return_value=aram) as retry:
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

    async def test_manual_stop_racing_a_rejected_stop_command_never_grants_cleanup(self):
        await self._connect()
        self._game()
        await self._start()
        self._lobby()
        command = await self._command('StopRecord')
        await self._hotkey(self._video())
        await self._reply(command, ok=False)
        await self._expect('waiting')
        with closing(sqlite3.connect(self.library.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM recording_automatic').fetchone()[0], 0)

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
