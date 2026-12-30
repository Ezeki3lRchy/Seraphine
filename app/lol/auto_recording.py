"""Opt-in OBS recording for confirmed player matches. All callbacks run on the Qt event loop."""
import asyncio


_POST_ROLL = 5
_CONFIRM_TIMEOUT = 5
_PLAY = {'GameStart', 'InProgress'}
_FINISHED = {'PreEndOfGame', 'WaitingForStats', 'EndOfGame', 'Lobby', 'None',
             'Matchmaking', 'ReadyCheck', 'ChampSelect'}


class AutoRecording:
    """One OBS connection at a time. Only an acknowledged, observed start can authorize a stop."""

    def __init__(self, notify, handled=None):
        self.notify = notify
        self.ready = asyncio.Event()
        self.handled = handled
        self._phase = ''
        self._match = None
        self._unresolved_stop = False
        self._warned = None
        self._state = 'connecting'
        self._pending = None
        self._accepted = False
        self._owned = False
        self._stop_for_practice = False
        self._started_for = None
        self.finished_match = None
        self._stopped_early = None
        self._confirmation = None
        self._post_roll = None
        self._due = False

    def game(self, phase, match, *, practice=False):
        self._phase = phase
        self._match = match if phase in _PLAY or phase == 'Reconnect' else None
        if phase in _PLAY or phase == 'Reconnect':
            self._cancel_stop()
            # The mode may arrive while OBS is accepting a start. Only stop an
            # output we own, once both the reply and the start event confirm it.
            if practice and (self._owned or self._pending == 'StartRecord'):
                self._stop_for_practice = True
        elif phase in _FINISHED:
            self._unresolved_stop = False
            if (self._owned or self._pending == 'StartRecord') and not self._post_roll and not self._due:
                self._post_roll = asyncio.get_running_loop().call_later(_POST_ROLL, self._finish)
        if self._match:
            busy = self._state in ('active', 'starting', 'stopping') and self._pending != 'StopRecord'
            if practice or self._unresolved_stop or (busy and not self._stop_for_practice):
                self.handled = self._match
                self._unresolved_stop = False
            elif self._state is None:
                self._unavailable()
        self._update()

    def _unavailable(self):
        if self._match and self.handled != self._match and self._warned != self._match:
            self._warned = self._match
            self.notify('autoUnavailable', '')

    def _finish(self):
        self._post_roll = None
        self._due = True
        self._update()

    def _cancel_stop(self):
        if self._post_roll:
            self._post_roll.cancel()
            self._post_roll = None
        self._due = False

    def _clear_request(self):
        if self._confirmation:
            self._confirmation.cancel()
            self._confirmation = None
        self._pending = None
        self._accepted = False

    def _release(self):
        self._clear_request()
        self._cancel_stop()
        self._owned = False
        self._stop_for_practice = False
        self._started_for = None

    def disconnected(self, *, warn=True):
        # After a socket gap even an active output could be a new manual recording.
        lost = self._owned or self._pending
        self._release()
        self.finished_match = self._stopped_early = None
        self._state = None
        self.ready.clear()
        if lost and warn:
            self.notify('autoDetached', '')
        elif warn:
            self._unavailable()

    def observed(self, kind):
        """Run on receipt, including events interleaved with OBS request replies."""
        auto_stop = self._pending == 'StopRecord' and kind in ('stop', 'stopping')
        # STOPPED can arrive before the StopRecord reply, including when a
        # manual hotkey won the race. Wait for both before granting retention.
        match = (self._started_for if kind == 'stop' and auto_stop
                 and self._owned and not self._stop_for_practice else None)
        self.finished_match = match if self._accepted else None
        self._stopped_early = None if self._accepted else match
        if kind in ('stop', 'stopping'):
            # Once identified, suppress only this match, even if gameflow misses the lobby.
            if not auto_stop and not self._match and (self._phase in _PLAY or self._phase == 'Reconnect'):
                self._unresolved_stop = True
            self._state = 'idle' if kind == 'stop' else 'stopping'
            if kind == 'stop' or not auto_stop:
                self._release()
        elif kind in ('start', 'active'):
            if kind == 'start' and self._pending == 'StartRecord' and self._state in ('idle', 'starting'):
                if self._accepted:
                    self._confirm_start()
            else:
                self._release()
            self._state = 'active'
        elif kind == 'starting':
            if self._state == 'active':
                self._release()
            self._state = 'starting'
        elif kind == 'idle':
            self._state = 'idle'
        else:
            return
        if self._match and kind != 'idle' and not auto_stop:
            self.handled = self._match
        self._update()

    def _wanted(self):
        if self._pending:
            return None
        if self._owned and (self._due or self._stop_for_practice) and self._state == 'active':
            return 'StopRecord'
        if self._state == 'idle' and self._phase in _PLAY and self._match and self._match != self.handled:
            return 'StartRecord'
        return None

    def _update(self):
        if self._wanted():
            self.ready.set()
        else:
            self.ready.clear()

    def take(self, active):
        """Recheck intent after the status read. A hotkey or phase change may have won."""
        self.ready.clear()
        command = self._wanted()
        if not command:
            return None
        if command == 'StartRecord':
            self.handled = self._match
        if active != (command == 'StopRecord'):
            self._release()
            self._state = 'active' if active else 'idle'
            return None
        self.finished_match = self._stopped_early = None
        self._pending = command
        if command == 'StartRecord':
            self._started_for = self._match
        return command

    def reply(self, command, success):
        # The single socket handles one request at a time. Intervening events
        # and disconnects clear the early stop, so a later reply cannot revive it.
        if command == 'StopRecord' and self._stopped_early is not None:
            self.finished_match = self._stopped_early if success else None
            self._stopped_early = None
            return
        if self._pending != command:
            return
        if not success:
            self._failed()
            return
        self._accepted = True
        if command == 'StartRecord' and self._state == 'active':
            self._confirm_start()
            self._update()
        else:
            # A successful request means OBS accepted it, not that the output changed.
            self._confirmation = asyncio.get_running_loop().call_later(_CONFIRM_TIMEOUT, self._failed)

    def _confirm_start(self):
        self._clear_request()
        self._owned = True

    def _failed(self):
        state = 'autoStartFailed' if self._pending == 'StartRecord' else 'autoStopFailed'
        self._release()
        # STARTING or STOPPING may have been the final event on a failed output.
        # A later match must be able to check OBS again without inheriting ownership.
        self._state = 'idle'
        self._update()
        self.notify(state, '')
