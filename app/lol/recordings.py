"""Link manual and opt-in automatic OBS recordings to verified local games."""
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from pathlib import Path
import sqlite3
from threading import Event
import time

from app.common.config import cfg
from app.common.logger import logger
from app.common.signals import signalBus
from . import obs_client, obs_setup
from .auto_recording import AutoRecording
from .connector import connector
from .recording_events import CaptureClock
from .recording_library import Recording, RecordingLibrary, valid_folder
from .recording_match import account_key, candidate, identify, practice_tool, result_for, spectator_or_replay
from .recording_retention import CleanupRequest


_PLAYING = {'GameStart', 'InProgress', 'Reconnect'}
_READY = {'None', 'Lobby', 'EndOfGame', 'WaitingForStats', 'WaitingForStatus', 'PreEndOfGame',
          'Matchmaking', 'ReadyCheck'}
_SETTLE_SECONDS = 2
_RETRY_SECONDS = (3, 6, 12, 24, 45, 60, 120, 180)
_LOCK_RETRIES = (0.2, 0.6, 1.5, 3)
_MAX_AGE = 24 * 3600


class Timeline:
    """Combine ordered OBS notifications with already-resolved gameflow snapshots."""

    def __init__(self):
        self.phase = ''
        self.match = None
        self.reset()

    def reset(self):
        # Losing OBS continuity invalidates the capture, never the current LCU game.
        self.started = None
        self.clock = None
        self.matches = []
        self.incomplete = False
        self.part = ''
        self.split = False

    def game(self, phase, match=None, *, changed=False):
        # A gap in gameflow, even between games, can hide another whole match.
        unresolved = self.phase in _PLAYING and phase not in _PLAYING and not self.match
        if self.started is not None and (not phase or unresolved or changed):
            self.incomplete = True
        if changed or phase not in _PLAYING or (phase == 'GameStart' and self.phase != 'GameStart'):
            self.match = None
        self.phase = phase
        if phase in _PLAYING and match:
            self.match = match
            if self.started is not None and match not in self.matches:
                self.matches.append(match)

        if self.clock is not None:
            self.clock.transition(self.match, time.monotonic())

    def event(self, kind, path, now, instant=None):
        if instant is None:
            instant = time.monotonic()
        if kind in ('pause', 'resume'):
            if self.clock is not None:
                self.clock.pause(kind == 'pause', instant)
        elif kind == 'idle':
            self.reset()
        elif kind in ('active', 'start'):
            already_active = self.started is not None
            self.reset()
            self.started = now
            self.part = path
            self.incomplete = already_active or kind == 'active'
            if not self.incomplete:
                self.clock = CaptureClock(instant)
                self.clock.transition(self.match, instant)
            if self.match:
                self.matches.append(self.match)
        elif kind in ('split', 'stop', 'remux'):
            # After a split OBS may still report the initial path on stop.
            previous = self.part if kind == 'split' or self.split else path
            if not self.split and kind != 'split' and self.part and Path(self.part) != Path(path):
                self.reset()
                return None
            missing = self.phase in _PLAYING and self.match is None
            rec = None
            if self.started is not None and previous:
                rec = Recording(Path(previous), self.started, now, tuple(self.matches),
                                self.incomplete or missing or kind == 'split', kind == 'remux',
                                tracks=self.clock.freeze() if self.clock else ())
            self.reset()
            # Never infer an unreported path for the first segment.
            if kind == 'split':
                self.started = now
                self.part = path
                self.split = True
                self.incomplete = True
                if self.match:
                    self.matches.append(self.match)
            return rec
        return None


class RecordingService:
    """All state transitions on the Qt loop; no timer while connected and idle."""

    def __init__(self, summoner, notify):
        self.summoner = summoner
        self.notify = notify
        self.timeline = Timeline()
        self.idle = False
        self._tasks = set()
        self._current = None
        self._cancel_move = Event()
        self._cancel_cleanup = Event()
        self._wake = asyncio.Event()
        self._drained_for = None
        self._revision = 0
        self._candidate = None
        self._practice_match = None
        self._practice_without_id = False
        self._awaiting_mode = False
        self._probe = None
        self._roster_checked = False
        self._lookup = None
        self._flow_task = None
        self._auto = None
        self._handled_match = None
        self._early_unknown = False

    def _watch_gameflow(self, task):
        if task is self._flow_task:
            return
        if self._flow_task is not None:
            self._flow_task.remove_done_callback(self._gameflow_ended)
        self._flow_task = task
        if task is not None:
            task.add_done_callback(self._gameflow_ended)

    def _gameflow_ended(self, task):
        # A lost gameflow socket can outlive the process watcher's last PID change.
        if self._flow_task is task:
            self.context('', None)

    def account_changed(self):
        """An in-place profile switch invalidates ownership, even with the same PID."""
        self._stop_probe()
        self._candidate = None
        self._practice_match = None
        self._practice_without_id = False
        self._awaiting_mode = False
        self._early_unknown = False
        self._roster_checked = False
        self.timeline.reset()
        self.timeline.game(self.timeline.phase, changed=True)
        if self._auto:
            self._auto.game('', None)
        self._pause_work()
        self._drained_for = None
        if self._tasks and self.timeline.phase in _READY:
            self._wake.set()

    def _remember_game(self, session, expected):
        # The mode and the roster can arrive separately. Retain a confirmed
        # Practice Tool ID through reconnects, even if a later snapshot omits the mode.
        practice = practice_tool(session)
        if practice is None and self._practice_without_id:
            practice = True
        if practice and expected is not None:
            self._practice_match = expected
        self._practice_without_id = practice is True and expected is None
        if practice is not None or expected == self._practice_match:
            self._awaiting_mode = False
        elif expected != self._candidate:
            self._awaiting_mode = True
        self._candidate = expected

    def _in_practice(self):
        return self._practice_without_id or (self._candidate is not None and self._candidate == self._practice_match)

    def _sync_auto(self):
        if self._auto:
            match = None if self._awaiting_mode else self.timeline.match
            self._auto.game(self.timeline.phase, match, practice=self._in_practice())

    def context(self, phase, session):
        listener = connector.listener
        stream = listener.task if phase and listener is not None else None
        if stream is not None and stream.done():
            # Disregard callbacks queued by a connection that has already ended.
            phase, session, stream = '', None, None
        self._watch_gameflow(stream)
        if phase not in _PLAYING or phase == 'GameStart' and self.timeline.phase != phase:
            self._candidate = None
            if phase:  # a lost connection can still return to the same practice game
                self._practice_without_id = False
            self._awaiting_mode = False
            self._early_unknown = phase == 'GameStart'
            self._roster_checked = False
            self._stop_probe()
        elif phase == 'Reconnect':
            self._stop_probe()
        match = None
        changed = False
        if session is not None and phase in _PLAYING:
            expected = None
            try:
                player = self.summoner()
                match = identify(session, player)
                expected = match or candidate(session, player)
            except (AttributeError, TypeError, ValueError) as exc:
                logger.warning(f"recording gameflow: {type(exc).__name__}", "OBS")
            # An explicit newer snapshot supersedes an older roster even when
            # it contains only a game ID or switches us to spectator mode.
            changed = self._candidate is not None and expected != self._candidate
            if expected is None or self._candidate != expected:
                self._stop_probe()
            self._early_unknown = phase == 'GameStart' and not expected and not spectator_or_replay(session)
            if expected != self._candidate:
                self._roster_checked = False
            self._remember_game(session, expected)
            if match and not self._awaiting_mode:
                self._stop_probe()
        self.timeline.game(phase, match, changed=changed)
        self._sync_auto()
        self._check_roster()
        if phase not in _READY:
            self._pause_work()
        if self._tasks and phase in _READY:
            self._wake.set()

    def _pause_work(self):
        self._cancel_move.set()
        self._cancel_cleanup.set()
        if self._lookup is not None:
            self._lookup.cancel()

    def _stop_probe(self):
        if self._probe is not None:
            self._probe.cancel()
            self._probe = None
            self._roster_checked = False

    def _check_roster(self):
        # GameStart sometimes has a game ID before the local player appears.
        # A complete roster with an ambiguous mode can also be reused by the
        # main window at InProgress. Share the same one-shot check before arming.
        if self._roster_checked or self._probe is not None or self.timeline.phase != 'InProgress':
            return
        automatic = self._auto is not None and not self._in_practice()
        if self.timeline.match and not (automatic and self._awaiting_mode):
            return
        if self.timeline.started is None and not automatic:
            return
        if not (self._candidate or (self._auto and self._early_unknown)):
            return
        self._probe = asyncio.create_task(self._confirm_roster(self._candidate))
        self._roster_checked = True
        self._tasks.add(self._probe)
        self._probe.add_done_callback(self._tasks.discard)

    async def _confirm_roster(self, expected):
        try:
            session = await asyncio.wait_for(connector.getGameflowSessionQuietly(), 3)
            if self._probe is not asyncio.current_task() or self.timeline.phase != 'InProgress':
                return
            player = self.summoner()
            match = identify(session, player)
            found = match or candidate(session, player)
            if found and (found == expected or (expected is None and self._early_unknown and self._auto)):
                self._remember_game(session, found)
                self._early_unknown = False
                if match:
                    self.timeline.game('InProgress', match)
                self._sync_auto()
        except Exception as exc:
            logger.warning(f"recording roster: {type(exc).__name__}", "OBS")
        finally:
            if self._probe is asyncio.current_task():
                self._probe = None
                # Never treat a timeout or another ID-only answer as permission
                # to record. A later gameflow snapshot can still resolve the mode.
                if (self._auto and self._awaiting_mode and self.timeline.match
                        and self.timeline.started is None and self.timeline.phase == 'InProgress'
                        and self.timeline.match != self._auto.handled):
                    self.notify('autoModeUnknown', '')

    def configure(self, password=''):
        self._cancel(reconfigure=True)
        if not cfg.get(cfg.obsEnabled):
            self.notify('off', '')
            return
        local = cfg.get(cfg.obsUseLocalSettings) is True
        folder = cfg.get(cfg.obsFolder)
        if not local and (not isinstance(folder, str) or not folder):
            self.notify('folder', '')
            return
        self._wake = asyncio.Event()
        self.notify('connecting', '')
        if cfg.get(cfg.obsAutoRecord) is True:
            self._auto = AutoRecording(self.notify, self._handled_match)
            self._sync_auto()
        task = asyncio.ensure_future(self._run(tuple(self._tasks), None if local else Path(folder),
                                               cfg.get(cfg.obsPort), password, cfg.get(cfg.obsRename)))
        self._current = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        if self._auto:
            self._check_roster()

    def _cancel(self, *, reconfigure=False):
        if self._auto:
            self._handled_match = self._auto.handled
            self._auto.disconnected(warn=reconfigure)
            self._auto = None
        self._revision += 1
        self._stop_probe()
        self._pause_work()
        if self._current is not None:
            self._current.cancel()
            self._current = None
        self.timeline.reset()
        self.idle = False

    async def aclose(self):
        self._watch_gameflow(None)
        self._cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _run(self, previous, folder, port, password, rename):
        try:
            if previous:
                # In-flight disk operations must finish before the new worker can claim the same row.
                await asyncio.shield(asyncio.gather(*previous, return_exceptions=True))
            if folder is not None and not await asyncio.to_thread(valid_folder, folder):
                self.notify('folder', '')
                return
            async with AsyncExitStack() as stack:
                await self._listen(stack, folder, port, password, rename)
        except Exception as exc:
            logger.warning(f"recording service: {type(exc).__name__}", "OBS")
            self.notify('error', '')

    @asynccontextmanager
    async def _library(self, folder, rename):
        library = RecordingLibrary(folder)
        inbox = asyncio.Queue(maxsize=128)
        writer = asyncio.create_task(self._index(library, rename, inbox))
        worker = asyncio.create_task(self._worker(library, rename))
        try:
            yield library, inbox
        finally:
            # Stop renames immediately, then drain the stops already received.
            worker.cancel()
            try:
                await asyncio.wait_for(self._drain(inbox, writer), 8)
            except asyncio.TimeoutError:
                logger.warning("recording index did not drain before shutdown", "OBS")
                writer.cancel()
            await asyncio.gather(writer, worker, return_exceptions=True)

    @staticmethod
    async def _drain(inbox, writer):
        await inbox.put(None)
        await writer

    def sample(self, data, before, after):
        clock = self.timeline.clock
        match = self.timeline.match
        if clock is None or self.timeline.incomplete or not match:
            return
        player = self.summoner()
        if (isinstance(player, dict) and account_key(player.get('puuid')) == match.account
                and (connector.server or '').upper() == match.server):
            clock.sample(data, player, before, after)

    def _capture(self, kind, path):
        # The websocket can receive a whole second recording during a profile
        # lookup. Freeze its game and timestamps at receipt, not at dequeue.
        if self._flow_task is not None and self._flow_task.done():
            self.context('', None)
        if kind in ('pause', 'resume'):
            self.timeline.event(kind, path, time.time())
            return self._revision, None
        self._revision += 1
        self.idle = False
        self._pause_work()
        recording = self.timeline.event(kind, path, time.time())
        if kind in ('start', 'active'):
            self._check_roster()
        return self._revision, recording

    async def _listen(self, stack, folder, port, password, rename):
        control = self._auto
        local = folder is None
        if not local:
            library, inbox = await stack.enter_async_context(self._library(folder, rename))
        delay = 1
        while True:
            captured = {}

            def capture(kind, path):
                revision, rec = self._capture(kind, path)
                if rec is not None:
                    captured[revision] = asyncio.create_task(_observe(library, rec))
                return revision

            try:
                # A disabled or missing local profile can fail before a socket exists.
                # The recording policy must still learn about that disconnect.
                stream = None
                try:
                    if local:
                        connection = await asyncio.to_thread(obs_setup.read_connection)
                        port, password = connection.port, connection.password
                    stream = obs_client.events(port, password, capture=capture, control=control, discover=local)
                    async for kind, payload in stream:
                        if kind == 'directory':
                            detected = await self._directory(payload, port)
                            if folder != detected:
                                await stack.aclose()
                                folder = detected
                                library, inbox = await stack.enter_async_context(self._library(folder, rename))
                            continue
                        revision = payload
                        delay = 1
                        if kind == 'ended':
                            continue
                        if revision in captured:
                            await inbox.put((revision, captured[revision], kind))
                            del captured[revision]
                        elif revision == self._revision:
                            if kind == 'idle':
                                self._drained_for = None
                                self._ready('idle')
                            elif kind in ('active', 'start'):
                                self.notify('recording', '')
                            elif kind in ('stop', 'remux'):
                                self._ready('uncertain')
                finally:
                    if control:
                        control.disconnected(warn=control is self._auto)
                    # An unanswered profile request must never discard later stops.
                    # Their remux settings are unknown, so only link those files.
                    for revision, observed in captured.items():
                        await inbox.put((revision, observed, 'remux'))
                    if stream is not None:
                        await stream.aclose()
            except obs_setup.SetupError as exc:
                self.notify(exc.code, '')
                return
            except obs_client.ObsAuthError:
                self.notify('localAuth' if local else 'auth', '')
                return
            except Exception as exc:
                if delay == 1:
                    logger.warning(f"OBS connection: {type(exc).__name__}", "OBS")
            self._revision += 1
            self._pause_work()
            self.idle = False
            self.timeline.reset()
            self.notify('waitObs' if local else 'disconnected', '')
            await asyncio.sleep(delay)
            delay = min(30, delay * 2)

    async def _directory(self, value, port):
        # Never trust a previous folder or infer one from a recording event.
        folder = Path(value) if isinstance(value, str) and value else None
        try:
            if folder is None or not await asyncio.to_thread(valid_folder, folder):
                raise obs_setup.SetupError('directory')
        except (OSError, RuntimeError, ValueError):
            raise obs_setup.SetupError('directory') from None
        previous = cfg.get(cfg.obsFolder), cfg.get(cfg.obsPort)
        if previous != (str(folder), port):
            cfg.set(cfg.obsFolder, str(folder), save=False)
            cfg.set(cfg.obsPort, port, save=False)
            try:
                cfg.save()
            except OSError:
                cfg.set(cfg.obsFolder, previous[0], save=False)
                cfg.set(cfg.obsPort, previous[1], save=False)
                raise obs_setup.SetupError('saveError') from None
            signalBus.obsDirectoryChanged.emit()
        return folder

    def _ready(self, state, name=''):
        self.idle = True
        self.notify(state, name)
        self._wake.set()

    def _confirmed(self, revision, recording):
        # Capture freezes timestamps immediately. Only the later indexing step
        # has seen both the OBS reply and the stop event for this revision.
        match = self._auto.finished_match if revision == self._revision and self._auto else None
        return replace(recording, automatic=match is not None and recording.matches == (match,))

    async def _index(self, library, rename, inbox):
        # A locked database must not delay observing the next start or stop.
        while True:
            item = await inbox.get()
            if item is None:
                return
            revision, observed, kind = item
            name = ''
            rec = None
            try:
                rec = await observed
                if rec is None:
                    state = 'folder'
                else:
                    name = rec.path.name
                    if kind == 'remux':
                        rec = replace(rec, remux=True, automatic=False)
                    elif kind == 'stop':
                        rec = self._confirmed(revision, rec)
                    state = await _retry_disk(library.remember, rec, rename, retry_access=True)
                    if state in ('linked', 'remux'):
                        for match in rec.matches:
                            signalBus.recordingLinksChanged.emit(match)
                if state == 'waiting':
                    self._drained_for = None
            except Exception as exc:
                logger.warning(f"recording index: {type(exc).__name__}", "OBS")
                state = 'error'
            if kind != 'split' and revision == self._revision:
                self._ready(state, name)
                if (kind == 'stop' and rec and rec.automatic and state in ('linked', 'waiting')
                        and self._auto is not None and self.timeline.started is None):
                    match, = rec.matches
                    if self._account() == (match.account, match.server):
                        self._cancel_cleanup = Event()
                        signalBus.recordingRetentionRequested.emit(
                            CleanupRequest(library.folder, match, rec.stamp, self._cancel_cleanup))
            elif self.idle and state == 'waiting':
                self._wake.set()

    def _account(self):
        if not self.idle or self.timeline.phase not in _READY:
            return None
        player = self.summoner()
        if not isinstance(player, dict):
            return None
        account = account_key(player.get('puuid'))
        if account:
            return account, (connector.server or '').upper()
        return None

    async def _worker(self, library, rename):
        """Wake at a stop or a client transition. Only retry while a result is pending."""
        attempts = {}
        queue_failures = 0
        delay = None
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            delay = None
            identity = self._account()
            if not identity or self._drained_for == identity:
                continue
            changed = set()
            try:
                jobs = await _retry_disk(library.pending, *identity, changed)
                if attempts:
                    attempts = {job.id: attempts[job.id] for job in jobs if job.id in attempts}
                # A retry may already have verified this match for a different clip.
                results = {job.match: job.result for job in jobs if job.result}
                deferred = False
                for job in jobs:
                    if self._account() != identity:
                        break
                    age = time.time() - job.stopped
                    if not job.blocked and (not rename or age > _MAX_AGE or age < -3):
                        await _retry_disk(library.keep, job)
                        changed.add(job.match)
                        attempts.pop(job.id, None)
                        self.notify('linked', '')
                        continue
                    attempt, due = attempts.get(job.id, (0, job.stopped + _SETTLE_SECONDS))
                    if due <= time.time():
                        if job.blocked:
                            state = 'busy'
                            self.notify(state, '')
                        else:
                            state = await self._finish(library, job, results, identity)
                        if state == 'paused':
                            break
                        if state in ('saved', 'linked'):
                            changed.add(job.match)
                        if state in ('error', 'folder'):
                            deferred = True
                        if state not in ('waiting', 'busy'):
                            attempts.pop(job.id, None)
                            continue
                        if attempt == len(_RETRY_SECONDS):
                            if job.blocked:
                                # Retain the recovery plan and try on the next
                                # client transition without starting another timer.
                                deferred = True
                            else:
                                await _retry_disk(library.keep, job)
                                changed.add(job.match)
                                self.notify('linked', '')
                            attempts.pop(job.id, None)
                            continue
                        due = time.time() + _RETRY_SECONDS[attempt]
                        attempts[job.id] = attempt + 1, due
                    remaining = max(0.05, due - time.time())
                    delay = remaining if delay is None else min(delay, remaining)
                else:
                    # Avoid opening SQLite on every lobby/matchmaking notification.
                    if delay is None and not deferred and not self._wake.is_set():
                        self._drained_for = identity
            except Exception as exc:
                if _database_busy(exc) and queue_failures < len(_RETRY_SECONDS):
                    # A long lock should not require another game or app restart.
                    delay = _RETRY_SECONDS[queue_failures]
                    queue_failures += 1
                else:
                    delay = None
                    logger.warning(f"recording queue: {type(exc).__name__}", "OBS")
                    self.notify('error', '')
            else:
                queue_failures = 0
            finally:
                # Refresh one open panel once per game, even for a batch of clips.
                for match in changed:
                    signalBus.recordingLinksChanged.emit(match)

    async def _finish(self, library, job, results, identity):
        try:
            if job.match not in results:
                self._lookup = asyncio.create_task(result_for(job.match))
                try:
                    results[job.match] = await asyncio.wait_for(self._lookup, 10)
                except asyncio.TimeoutError:
                    # All clips from this game share the same failed attempt.
                    results[job.match] = None
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
                    return 'paused'
                finally:
                    self._lookup = None
            if self._account() != identity:
                return 'paused'
            result = results[job.match]
            if not result:
                return 'waiting'
            self._cancel_move = Event()
            state, name = await _retry_disk(library.finish, job, result, self._cancel_move)
        except PermissionError:
            state, name = 'busy', ''
        except sqlite3.OperationalError:
            # A failed SQL transaction does not mean the queue was drained.
            raise
        except Exception as exc:
            logger.warning(f"recording rename: {type(exc).__name__}", "OBS")
            state, name = 'error', ''
        # A pause only defers work. Never leak it to the settings card or
        # replace the status of a new recording or account with an old result.
        if state != 'paused' and self._account() == identity:
            self.notify(state, name)
        return state


async def _observe(library, recording):
    try:
        return await _disk(library.observe, recording)
    except PermissionError:
        # A later stat cannot prove that this was the file at STOPPED.
        return await _retry_disk(library.observe, replace(recording, incomplete=True), retry_access=True)


async def playable_clips(folder, match, clip_id=None):
    """Give an in-flight index commit a short chance to finish before playback."""
    return await _retry_disk(RecordingLibrary(folder).clips, match, clip_id, delays=(0.1, 0.25))


def _database_busy(exc):
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    code = getattr(exc, 'sqlite_errorcode', 0) & 255
    return code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or str(exc) in (
        'database is locked', 'database table is locked')


async def _retry_disk(operation, *args, retry_access=False, delays=None):
    """Retry transient locks only. Read-only databases and invalid paths surface immediately."""
    if delays is None:
        delays = _LOCK_RETRIES
    for delay in (*delays, None):
        try:
            return await _disk(operation, *args)
        except sqlite3.OperationalError as exc:
            if delay is None or not _database_busy(exc):
                raise
        except PermissionError:
            if not retry_access or delay is None:
                raise
        await asyncio.sleep(delay)


async def _disk(operation, *args):
    """asyncio cancellation cannot stop a disk operation already running in a thread."""
    task = asyncio.create_task(asyncio.to_thread(operation, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise
