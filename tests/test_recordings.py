"""OBS hotkey to filesystem via the real transport, gameflow adapter and SQLite."""
import asyncio
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from app.common.config import cfg
from app.common.signals import signalBus
from app.lol import recording_library as lib, recordings as rec
from app.lol.recording_match import Match
from tests.test_recording_match import SUMMONER, detail, session


class TimelineTest(unittest.TestCase):
    def setUp(self):
        self.flow = rec.Timeline()
        self.game = Match('KR', 42, 'test')

    def test_start_before_game_and_reconnect(self):
        self.flow.event('start', '', 10)
        self.flow.game('GameStart')
        self.flow.game('GameStart', self.game)
        self.flow.game('InProgress')
        self.flow.game('Reconnect')
        self.flow.game('InProgress', self.game)
        self.flow.game('EndOfGame')
        result = self.flow.event('stop', 'file.mkv', 20)
        self.assertEqual(result.matches, (self.game,))
        self.assertFalse(result.incomplete)
        self.assertIsNone(self.flow.event('stop', 'file.mkv', 21))

    def test_unknown_second_game_or_client_disconnect_marks_incomplete(self):
        for phase in ('', 'GameStart'):
            self.flow.game('InProgress', self.game)
            self.flow.event('start', '', 10)
            self.flow.game(phase)
            self.flow.game('Lobby')
            self.assertTrue(self.flow.event('stop', 'file.mkv', 20).incomplete)

    def test_partial_session_is_not_promoted_by_duplicate_start(self):
        self.flow.game('InProgress', self.game)
        self.flow.event('active', '', 10)
        self.flow.event('start', '', 11)
        self.assertTrue(self.flow.event('stop', 'file.mkv', 20).incomplete)

    def test_client_gap_between_games_prevents_single_game_assumption(self):
        self.flow.game('InProgress', self.game)
        self.flow.event('start', '', 10)
        self.flow.game('Lobby')
        self.flow.game('')
        self.flow.game('Lobby')
        self.assertTrue(self.flow.event('stop', 'file.mkv', 20).incomplete)

    def test_new_file_path_is_never_used_for_previous_part(self):
        self.flow.game('InProgress', self.game)
        self.flow.event('start', '', 10)
        self.assertIsNone(self.flow.event('split', 'second.mkv', 20))
        second = self.flow.event('split', 'third.mkv', 30)
        self.assertEqual((second.path.name, second.started, second.stopped), ('second.mkv', 20, 30))
        self.assertTrue(second.incomplete)
        self.assertTrue(self.flow.event('stop', 'third.mkv', 40).incomplete)

    def test_explicit_start_path_and_stale_stop_after_split(self):
        self.flow.game('InProgress', self.game)
        self.flow.event('start', 'first.mkv', 10)
        first = self.flow.event('split', 'second.mkv', 20)
        self.assertEqual(first.path.name, 'first.mkv')
        self.assertTrue(first.incomplete)
        last = self.flow.event('stop', 'first.mkv', 30)
        self.assertEqual(last.path.name, 'second.mkv')
        self.assertTrue(last.incomplete)
        self.flow.event('start', 'new.mkv', 40)
        self.assertIsNone(self.flow.event('stop', 'unexpected.mkv', 50))


class RecordingFixture(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        # The profile and reconnect cases import the actual main window module.
        # Older PySide versions require a QApplication for clean shutdown.
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication(['obs-test', '-platform', 'offscreen'])
        assert cls.app.platformName() == 'offscreen'

    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / 'Game videos'
        self.folder.mkdir()
        self.enterContext(patch.object(lib, 'config_dir', return_value=str(self.root)))
        self.library = lib.RecordingLibrary(self.folder)
        self.remux = 'false'
        self.active = False
        self.requests = []
        self.profile_requested = asyncio.Event()
        self.allow_profile = asyncio.Event()
        self.allow_profile.set()
        self.states = asyncio.Queue()
        self.connections = 0
        self.require_auth = False
        app = web.Application()
        app.router.add_get('/', self._obs)
        server = TestServer(app, host='127.0.0.1')
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.cfg = self.enterContext(patch.object(rec, 'cfg'))
        self.cfg.get.side_effect = lambda item: item
        self.cfg.obsEnabled = True
        self.cfg.obsUseLocalSettings = False
        self.cfg.obsAutoRecord = False
        self.cfg.obsFolder = str(self.folder)
        self.cfg.obsRename = True
        self.cfg.obsPort = server.port
        self.enterContext(patch.object(rec, '_SETTLE_SECONDS', 0.02))
        self.enterContext(patch.object(rec, '_RETRY_SECONDS', (0.03, 0.04)))
        self.enterContext(patch.object(rec.connector, 'server', 'NA1'))
        self.enterContext(patch.object(rec.connector, 'hasClientData', True))
        manager = self.enterContext(patch.object(rec.connector, 'manager'))
        manager.getChampionNameById.return_value = '亚索'
        manager.getNameMapByQueueId.return_value = {'name': '单双排'}
        self.lookup = self.enterContext(patch.object(rec.connector, 'getGameDetailByGameIdQuietly',
                                                     new=AsyncMock(return_value=detail())))
        self.sgp = self.enterContext(patch.object(rec.connector, 'getGameSummaryViaSgpQuietly',
                                                  new=AsyncMock(return_value=None)))
        self.player = SUMMONER
        self.service = rec.RecordingService(lambda: self.player,
                                            lambda state, name: self.states.put_nowait((state, name)))
        signalBus.recordingContext.connect(self.service.context)
        self.addCleanup(signalBus.recordingContext.disconnect, self.service.context)
        self.addAsyncCleanup(self.service.aclose)

    async def _obs(self, request):
        self.connections += 1
        ws = self.ws = web.WebSocketResponse(protocols=('obswebsocket.json',))
        await ws.prepare(request)
        hello = {'rpcVersion': 1}
        if self.require_auth:
            hello['authentication'] = {'salt': 'salt', 'challenge': 'challenge'}
        await ws.send_json({'op': 0, 'd': hello})
        async for message in ws:
            packet = message.json()
            if packet['op'] == 1:
                if ('authentication' in hello and packet['d'].get('authentication') !=
                        'zTM5ki6L2vVvBQiTG9ckH1Lh64AbnCf6XZ226UmnkIA='):
                    await ws.close(code=4009)
                    break
                await ws.send_json({'op': 2, 'd': {'negotiatedRpcVersion': 1}})
                continue
            req = packet['d']
            self.requests.append(req['requestType'])
            await self._request(ws, req)
        return ws

    async def _request(self, ws, req):
        name = req['requestType']
        if name == 'GetProfileParameter':
            self.profile_requested.set()
            await self.allow_profile.wait()
            if ws.closed:
                return
        response = {'GetRecordStatus': {'outputActive': self.active},
                    'GetProfileParameter': {'parameterValue': self.remux}}[name]
        await ws.send_json({'op': 7, 'd': {'requestId': req['requestId'], 'requestType': name,
                            'requestStatus': {'result': True, 'code': 100}, 'responseData': response}})

    async def _expect(self, code):
        state, name = await asyncio.wait_for(self.states.get(), 20)
        self.assertEqual(state, code)
        return name

    async def _connect(self):
        self.service.configure('session-only-password')
        await self._expect('connecting')
        await self._expect('recording' if self.active else 'idle')

    async def _hotkey(self, path=None, *, expect_start=True):
        self.active = path is None
        state = 'STARTED' if self.active else 'STOPPED'
        await self.ws.send_json({'op': 5, 'd': {'eventType': 'RecordStateChanged',
                                'eventData': {'outputState': 'OBS_WEBSOCKET_OUTPUT_' + state,
                                              'outputPath': str(path) if path else None}}})
        if self.active and expect_start:
            await self._expect('recording')

    def _video(self, name='obs_01473.mkv'):
        path = self.folder / name
        path.write_bytes(b'unchanged-original')
        return path

    def _game(self, game_id=121):
        signalBus.recordingContext.emit('GameStart', None)
        ranked = session(game_id)
        ranked['gameData']['queue'] = {'id': 420}
        signalBus.recordingContext.emit('InProgress', ranked)

    def _lobby(self):
        signalBus.recordingContext.emit('Lobby', None)

    def _states(self):
        with closing(sqlite3.connect(self.library.db)) as db:
            return db.execute('SELECT state, source, target FROM recordings ORDER BY id').fetchall()

    def _window(self):
        window = Mock(currentSummoner=self.player, recordings=self.service, isGaming=True,
                      _gameStatusSeq=15, _champSelectEpoch=4, _allyIconTasks=set(), _lobbyRefreshSeq=7, _gameStatus='InProgress')
        window.tr.side_effect = lambda text: text
        window._MainWindow__updateAvatarIconName = AsyncMock()
        window._MainWindow__cancelLedgerRefresh = AsyncMock()
        window.careerInterface.updateNameIconExp = AsyncMock()
        self.service.summoner = lambda: window.currentSummoner
        return window


class LocalSettingsTest(RecordingFixture):
    """Automatic setup through a real loopback handshake, isolated preferences and file index."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.require_auth = True
        self.enterContext(patch.object(rec, 'cfg', cfg))
        self.enterContext(patch.object(cfg, 'file', self.root / 'seraphine.json'))
        for item, value in ((cfg.obsEnabled, True), (cfg.obsUseLocalSettings, True), (cfg.obsAutoRecord, False),
                            (cfg.obsRename, False), (cfg.obsPort, 4455), (cfg.obsFolder, '')):
            self.addCleanup(cfg.set, item, cfg.get(item), save=False)
            cfg.set(item, value, save=False)
        self.settings = self.root / 'obs.json'
        self.enterContext(patch.object(rec.obs_setup, '_config_path', return_value=self.settings))
        self.enterContext(patch.object(rec.obs_setup, '_require_closed'))
        self.settings.write_text(json.dumps(dict(first_load=False, server_enabled=False, auth_required=True,
                                                server_port=self.cfg.obsPort, server_password='password')))
        self.directory = str(self.folder)
        self.code = 100

    async def _request(self, ws, req):
        if req['requestType'] != 'GetRecordDirectory':
            return await super()._request(ws, req)
        await ws.send_json({'op': 7, 'd': {**req, 'requestStatus': {'result': self.code == 100, 'code': self.code},
                                            'responseData': {'recordDirectory': self.directory}}})
        self.code = 100

    async def test_first_setup_then_read_only_reconnect_with_new_directory(self):
        self.assertTrue(rec.obs_setup.enable_server().changed)
        original = self.settings.read_bytes()
        self.service.configure()
        await self._expect('connecting')
        await self._expect('idle')
        self.assertEqual(self.requests, ['GetRecordDirectory', 'GetRecordStatus'])
        self.assertEqual(cfg.get(cfg.obsFolder), str(self.folder))
        self.assertEqual(cfg.get(cfg.obsPort), self.cfg.obsPort)
        self.assertNotIn('password', cfg.file.read_text(encoding='utf-8').lower())
        self._game()
        await self._hotkey()
        await self._hotkey(self._video('first.mkv'))
        await self._expect('linked')
        self.folder = self.root / '录像'
        self.folder.mkdir()
        self.directory = str(self.folder)
        await self.ws.close()
        await self._expect('waitObs')
        await self._expect('idle')
        self.assertEqual(cfg.get(cfg.obsFolder), self.directory)
        await self._hotkey()
        await self._hotkey(self._video('second.mkv'))
        await self._expect('linked')
        self.assertEqual([row[1] for row in self._states()], ['first.mkv', 'second.mkv'])
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertEqual(len(list(self.root.glob('*.bak'))), 1)

    async def test_missing_expected_challenge_cannot_change_the_library(self):
        rec.obs_setup.enable_server()
        self.require_auth = False
        self.service.configure()
        await self._expect('connecting')
        await self._expect('localAuth')
        self.assertEqual(self.requests, [])
        self.assertEqual(cfg.get(cfg.obsFolder), '')
        self.assertFalse(cfg.file.exists())

    async def test_existing_server_without_auth_still_works_when_configured_that_way(self):
        settings = json.loads(self.settings.read_bytes())
        self.settings.write_text(json.dumps({**settings, 'auth_required': False, 'server_enabled': True}))
        self.require_auth = False
        self.service.configure()
        await self._expect('connecting')
        await self._expect('idle')
        self.assertEqual(cfg.get(cfg.obsFolder), str(self.folder))

    async def test_server_not_ready_at_launch_is_retried(self):
        rec.obs_setup.enable_server()
        self.code = 207
        self.service.configure()
        await self._expect('connecting')
        await self._expect('waitObs')
        await self._expect('idle')
        self.assertEqual(self.requests, ['GetRecordDirectory', 'GetRecordDirectory', 'GetRecordStatus'])

    async def test_never_enables_or_reads_settings_after_disable(self):
        self.service.configure()
        await self._expect('connecting')
        await self._expect('disabled')
        self.assertFalse(json.loads(self.settings.read_bytes())['server_enabled'])
        cfg.set(cfg.obsEnabled, False, save=False)
        with patch.object(rec.obs_setup, 'read_connection') as read:
            self.service.configure()
            await self._expect('off')
            read.assert_not_called()
        self.assertEqual(self.connections, 0)

    async def test_disabled_profile_warns_once_if_already_in_a_game(self):
        cfg.set(cfg.obsAutoRecord, True, save=False)
        self._game()
        self.service.configure()
        await self._expect('connecting')
        await self._expect('autoUnavailable')
        await self._expect('disabled')
        self._game()
        self.assertTrue(self.states.empty())
        self.assertEqual(self.connections, 0)
        self.assertEqual(self.requests, [])

    async def test_profile_missing_before_a_game_still_warns_on_game_start(self):
        cfg.set(cfg.obsAutoRecord, True, save=False)
        self.settings.unlink()
        self.service.configure()
        await self._expect('connecting')
        await self._expect('missing')
        self._game()
        await self._expect('autoUnavailable')
        self.assertTrue(self.states.empty())
        self.assertEqual(self.connections, 0)
        self.assertEqual(self.requests, [])

    async def test_bad_directory_or_failed_save_cannot_start_recording(self):
        rec.obs_setup.enable_server()
        cfg.set(cfg.obsFolder, str(self.root), save=False)
        cfg.set(cfg.obsAutoRecord, True, save=False)
        self._game()
        for self.directory in (None, 5, '', 'relative', '//server/share/recordings', str(self.folder / 'missing')):
            with self.subTest(directory=self.directory):
                self.service.configure()
                await self._expect('connecting')
                await self._expect('autoUnavailable')
                await self._expect('directory')
                self.assertEqual(cfg.get(cfg.obsFolder), str(self.root))
        self.directory = str(self.folder)
        with patch.object(cfg, 'file', self.root):
            self.service.configure()
            await self._expect('connecting')
            await self._expect('autoUnavailable')
            await self._expect('saveError')
        self.assertEqual(cfg.get(cfg.obsFolder), str(self.root))
        self.assertEqual(cfg.get(cfg.obsPort), 4455)
        self.assertEqual(set(self.requests), {'GetRecordDirectory'})
        self.assertFalse(self.library.db.exists())


class HotkeyTest(RecordingFixture):
    async def test_account_switch_without_disconnect_cannot_reuse_old_match(self):
        from app.view.main_window import MainWindow

        self.cfg.obsRename = False
        await self._connect()
        window = self._window()
        self._game()
        change = MainWindow._MainWindow__onCurrentSummonerProfileChanged
        await change(window, dict(SUMMONER, profileIconId=42))
        await self._hotkey()
        await self._hotkey(self._video('first.mkv'))
        await self._expect('linked')
        await change(window, {'puuid': 'someone-else'})
        await self._hotkey()
        await self._hotkey(self._video('second.mkv'))
        await self._expect('uncertain')
        self.assertEqual(self._states(), [('linked', 'first.mkv', None)])
        self.lookup.assert_not_called()

    async def test_account_switch_fences_a_move_already_in_a_thread(self):
        from app.view.main_window import MainWindow

        window = self._window()
        await self._connect()
        self._game()
        await self._hotkey()
        source = self._video()
        await self._hotkey(source)
        await self._expect('waiting')
        entered, completed = asyncio.Event(), asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()
        finish = lib.RecordingLibrary.finish

        def hold(*args):
            loop.call_soon_threadsafe(entered.set)
            release.wait(timeout=30)
            try:
                return finish(*args)
            finally:
                loop.call_soon_threadsafe(completed.set)

        change = MainWindow._MainWindow__onCurrentSummonerProfileChanged
        with patch.object(lib.RecordingLibrary, 'finish', hold):
            try:
                self._lobby()
                await asyncio.wait_for(entered.wait(), 20)
                await change(window, {'puuid': 'someone-else'})
            finally:
                release.set()
            await asyncio.wait_for(completed.wait(), 20)
        self.assertTrue(source.exists())
        self.assertEqual(self._states()[0][0], 'waiting')
        await change(window, SUMMONER)
        target = await self._expect('saved')
        self.assertEqual(self._states(), [('saved', source.name, target)])
        self.lookup.assert_awaited_once_with(121)

    async def test_client_teardown_before_reconnecting_straight_into_a_game(self):
        from app.view import main_window as mw

        window = self._window()
        window._gameEntry = mw._GameEntry()
        await self._connect()
        self._game()
        before = window._gameStatusSeq
        at_close = []

        async def closing():
            at_close.append((window.isGaming, window._gameStatusSeq, self.service.timeline.match))

        with patch.object(mw, 'liveClientPoller'), patch.object(mw.opgg, 'close', new=AsyncMock()), \
                patch.object(mw.connector, 'close', side_effect=closing):
            await mw.MainWindow._MainWindow__onLolClientEnded(window)
        self.assertEqual(at_close, [(False, before + 1, None)])
        window.currentSummoner = SUMMONER

        async def snapshot(current):
            self.assertTrue(current())
            signalBus.recordingContext.emit('InProgress', session(122))

        window._MainWindow__onGameStart = AsyncMock(side_effect=snapshot)
        await mw.MainWindow._MainWindow__onGameStatusChanged(window, 'InProgress')
        window._MainWindow__onGameStart.assert_awaited_once()
        self.assertEqual(self.service.timeline.match.game_id, 122)
        self.assertTrue(window.isGaming)

    async def test_closed_gameflow_socket_cannot_link_a_later_recording_to_stale_game(self):
        from aiohttp import WSMsgType
        from app.lol.connector import LcuWebSocket

        self.cfg.obsRename = False
        await self._connect()
        listener = LcuWebSocket(1, 'test')
        self.enterContext(patch.object(rec.connector, 'listener', listener))
        release = asyncio.Event()

        async def close_frame():
            await release.wait()
            return Mock(type=WSMsgType.CLOSED)

        client = AsyncMock()
        client.ws_connect.return_value.receive.side_effect = close_frame
        with patch('aiohttp.ClientSession', return_value=client):
            await listener.start()
            self.addAsyncCleanup(listener.close)
            self._game()
            self.assertEqual(self.service.timeline.match.game_id, 121)
            release.set()
            await asyncio.wait_for(listener.task, 20)
        client.close.assert_awaited_once()
        self.assertIsNone(self.service.timeline.match)
        self.service.context('InProgress', session())  # Late callback from the closed connection.
        await self._hotkey()
        await self._hotkey(self._video())
        await self._expect('uncertain')
        self.assertFalse(self.library.db.exists())

    async def test_start_midgame_stop_before_results_and_retry(self):
        await self._connect()
        self._game()
        await self._hotkey()
        source = self._video()
        await self._hotkey(source)
        await self._expect('waiting')
        await asyncio.sleep(0.06)
        self.lookup.assert_not_called()
        self.lookup.side_effect = [None, detail()]
        self._lobby()
        target = await self._expect('saved')
        self.assertIn('亚索 10-2-9 32m50s', target)
        self.assertFalse(source.exists())
        self.assertEqual((self.folder / target).read_bytes(), b'unchanged-original')
        self.assertEqual(self.requests, ['GetRecordStatus', 'GetProfileParameter'])
        self.assertEqual(self.lookup.await_count, 2)
        self.sgp.assert_awaited_once_with(121)
        self.assertEqual(self._states(), [('saved', source.name, target)])
        for secret in (b'session-only-password', b'local-puuid'):
            self.assertNotIn(secret, self.library.db.read_bytes())

    async def test_pause_adjusts_only_clock_and_multi_game_links_require_each_clock(self):
        from tests.test_recording_events import live, event
        from app.lol.recording_match import account_key
        import time

        # The Windows monotonic clock can coalesce short sleeps into the same tick.
        # Drive recording time independently of asyncio and real file modification dates.
        now = 100.0
        self.enterContext(patch.object(rec, 'time', Mock(monotonic=lambda: now, time=time.time)))
        await self._connect()
        await self._hotkey()
        self._game()
        now += 4
        self.service.sample(live(4, event(4, VictimName='Local')), now, now)
        clock = self.service.timeline.clock

        for state in ('PAUSED', 'RESUMED'):
            now += 2
            await self.ws.send_json({'op': 5, 'd': {'eventType': 'RecordStateChanged',
                                     'eventData': {'outputState': 'OBS_WEBSOCKET_OUTPUT_' + state}}})
            async with asyncio.timeout(20):
                while (clock.paused is not None) != (state == 'PAUSED'):
                    await asyncio.sleep(0.001)
        self.assertTrue(self.states.empty())
        self._lobby()
        now += 25
        self._game(122)
        self.service.sample(live(0, event(0, 'GameStart')), now, now)
        self._lobby()
        path = self._video()
        await self._hotkey(path)
        await self._expect('linked')
        self.lookup.assert_not_called()
        self.assertEqual(self.requests, ['GetRecordStatus', 'GetProfileParameter'])
        self.assertEqual(self._states(), [('linked', path.name, None)])
        for game in (121, 122):
            match = Match('NA1', game, account_key(SUMMONER['puuid']))
            self.assertEqual(self.library.clips(match)[0].path, path)
        with closing(self.library._open()) as db:
            tracks = db.execute('SELECT * FROM recording_tracks ORDER BY game_id').fetchall()
            self.assertEqual(tracks[0]['markers'], '[[4000, 4000, "death"]]')
            self.assertEqual(tracks[1]['markers'], '[[31000, 0, "start"]]')
        self.assertNotIn(b'Local#NA1', self.library.db.read_bytes())

    async def test_multi_match_inside_single_file_never_renamed(self):
        await self._connect()
        await self._hotkey()
        self._game()
        self._lobby()
        self._game(122)
        self._lobby()
        path = self._video()
        await self._hotkey(path)
        await self._expect('uncertain')
        self.assertEqual(self._states(), [('uncertain', path.name, None)])
        self.lookup.assert_not_called()
        self.assertTrue(path.exists())

    async def test_early_empty_roster_recovers_once_only_while_recording(self):
        await self._connect()
        lane = 'stateSemaphore' if hasattr(rec.connector, 'stateSemaphore') else 'semaphore'
        self.enterContext(patch.object(rec.connector, lane, asyncio.Semaphore(1)))
        read = self.enterContext(patch.object(rec.connector, '_LolClientConnector__get', new=AsyncMock()))
        read.return_value.status = 200
        read.return_value.json = AsyncMock(return_value=session())
        self.service.context('GameStart', {'gameData': {'gameId': 121, 'teamOne': []}})
        self.service.context('InProgress', None)
        await asyncio.sleep(0)
        read.assert_not_called()
        await self._hotkey()

        async def resolved():
            while self.service.timeline.match is None:
                await asyncio.sleep(0.005)

        await asyncio.wait_for(resolved(), 20)
        self.service.context('InProgress', None)
        await self._hotkey(self._video())
        await self._expect('waiting')
        self._lobby()
        await self._expect('saved')
        read.assert_awaited_once_with('/lol-gameflow/v1/session')
        self.lookup.assert_awaited_once_with(121)

    async def test_roster_refresh_does_not_claim_newer_game_or_spectator(self):
        await self._connect()
        probe = self.enterContext(patch.object(rec.connector, 'getGameflowSessionQuietly',
                                               new=AsyncMock(return_value=session(122))))
        await self._hotkey()
        self.service.context('GameStart', dict(session(), isSpectator=True))
        self.service.context('InProgress', None)
        await asyncio.sleep(0)
        probe.assert_not_called()
        self._lobby()
        self.service.context('GameStart', {'gameData': {'gameId': 121}})
        self.service.context('InProgress', None)
        await self.service._probe
        self.service.context('InProgress', None)
        self.assertIsNone(self.service.timeline.match)
        self._lobby()
        await self._hotkey(self._video())
        await self._expect('uncertain')
        probe.assert_awaited_once()
        self.lookup.assert_not_called()
        self.assertFalse(self.library.db.exists())

    async def test_game_end_cancels_incomplete_roster_refresh(self):
        await self._connect()
        entered = asyncio.Event()

        async def slow():
            entered.set()
            await asyncio.Event().wait()

        self.enterContext(patch.object(rec.connector, 'getGameflowSessionQuietly', side_effect=slow))
        await self._hotkey()
        self.service.context('GameStart', {'gameData': {'gameId': 121}})
        self.service.context('InProgress', None)
        await asyncio.wait_for(entered.wait(), 20)
        task = self.service._probe
        self._lobby()
        self._game(122)
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 20)
        self.assertEqual(self.service.timeline.match.game_id, 122)
        await self._hotkey(self._video())
        await self._expect('uncertain')
        self.lookup.assert_not_called()

    async def test_newer_spectator_snapshot_invalidates_a_pending_roster(self):
        await self._connect()
        entered, release = asyncio.Event(), asyncio.Event()

        async def late_roster():
            entered.set()
            await release.wait()
            return session()

        self.enterContext(patch.object(rec.connector, 'getGameflowSessionQuietly', side_effect=late_roster))
        await self._hotkey()
        self.service.context('InProgress', {'gameData': {'gameId': 121}})
        await asyncio.wait_for(entered.wait(), 20)
        probe = self.service._probe
        self.service.context('InProgress', dict(session(), isSpectator=True))
        release.set()
        await asyncio.gather(probe, return_exceptions=True)
        self.assertIsNone(self.service.timeline.match)
        self._lobby()
        await self._hotkey(self._video())
        await self._expect('uncertain')
        self.lookup.assert_not_called()
        self.assertFalse(self.library.db.exists())

    async def test_different_incomplete_session_cannot_reuse_the_previous_game(self):
        await self._connect()
        self._game()
        await self._hotkey()
        probe = self.enterContext(patch.object(rec.connector, 'getGameflowSessionQuietly',
                                               new=AsyncMock(return_value=session(122))))
        self.service.context('InProgress', {'gameData': {'gameId': 122}})
        if self.service._probe:
            await self.service._probe
        self._lobby()
        source = self._video()
        await self._hotkey(source)
        await self._expect('uncertain')
        self.assertTrue(source.exists())
        self.lookup.assert_not_called()
        probe.assert_awaited_once()
        with closing(sqlite3.connect(self.library.db)) as db:
            self.assertEqual(db.execute('SELECT game_id FROM recording_matches ORDER BY game_id').fetchall(),
                             [(121,), (122,)])

    async def test_next_game_during_profile_read_cannot_claim_finished_video(self):
        await self._connect()
        self._lobby()
        await self._hotkey()
        self.allow_profile.clear()
        path = self._video()
        await self._hotkey(path)
        await asyncio.wait_for(self.profile_requested.wait(), 20)
        self._game()
        self.allow_profile.set()
        await self._expect('uncertain')
        self.assertFalse(self.library.db.exists())
        self.assertTrue(path.exists())

    async def test_complete_second_video_during_profile_read_belongs_to_its_actual_game(self):
        await self._connect()
        self._lobby()
        await self._hotkey()
        self.allow_profile.clear()
        await self._hotkey(self._video('first.mkv'))
        await asyncio.wait_for(self.profile_requested.wait(), 20)
        self._game()
        arrived = asyncio.Event()
        event = rec.obs_client._event

        def observe(data):
            result = event(data)
            if result and result[0] == 'stop':
                arrived.set()
            return result

        try:
            with patch.object(rec.obs_client, '_event', side_effect=observe):
                await self._hotkey(expect_start=False)
                await self._hotkey(self._video('second.mkv'))
                await asyncio.wait_for(arrived.wait(), 20)
            self._lobby()
            self._game(122)
        finally:
            self.allow_profile.set()

        async def indexed():
            while (await self.states.get())[0] != 'waiting':
                pass

        await asyncio.wait_for(indexed(), 20)
        with closing(sqlite3.connect(self.library.db)) as db:
            self.assertEqual(db.execute('SELECT game_id FROM recording_matches').fetchall(), [(121,)])
        self._lobby()
        await self._expect('saved')
        self.lookup.assert_awaited_once_with(121)

    async def test_locked_index_cannot_delay_the_next_start_or_lose_a_video(self):
        await self._connect()
        self._game()
        await self._hotkey()
        self.library.db.parent.mkdir()
        blocked = asyncio.Event()
        loop = asyncio.get_running_loop()
        remember = lib.RecordingLibrary.remember

        def register(library, recording, rename):
            try:
                return remember(library, recording, rename)
            except sqlite3.OperationalError:
                loop.call_soon_threadsafe(blocked.set)
                raise

        def open_db(library):
            db = sqlite3.connect(library.db, timeout=0.02)
            db.row_factory = sqlite3.Row
            return db

        with closing(sqlite3.connect(self.library.db)) as locker, \
                patch.object(lib.RecordingLibrary, 'remember', register), \
                patch.object(lib.RecordingLibrary, '_open', open_db):
            locker.execute('BEGIN EXCLUSIVE')
            await self._hotkey(self._video('first.mkv'))
            await asyncio.wait_for(blocked.wait(), 20)
            await self._hotkey()
            locker.rollback()
            await self._hotkey(self._video('second.mkv'))
            await self._expect('waiting')
            self._lobby()
            await self._expect('saved')
            await self._expect('saved')
        self.assertEqual([r[:2] for r in self._states()], [('saved', 'first.mkv'), ('saved', 'second.mkv')])
        self.lookup.assert_awaited_once_with(121)

    async def test_transient_sqlite_locks_on_pending_and_finish_do_not_mark_queue_empty(self):
        await self._connect()
        self._game()
        await self._hotkey()
        await self._hotkey(self._video())
        await self._expect('waiting')

        def fail_once(method):
            failed = False

            def attempt(*args):
                nonlocal failed
                if not failed:
                    failed = True
                    raise sqlite3.OperationalError('database is locked')
                return method(*args)
            return attempt

        cls = lib.RecordingLibrary
        with patch.object(cls, 'pending', fail_once(cls.pending)), patch.object(cls, 'finish', fail_once(cls.finish)):
            self._lobby()
            await self._expect('saved')
        self.lookup.assert_awaited_once_with(121)

    async def test_queue_resumes_after_the_short_database_retry_window(self):
        await self._connect()
        self._game()
        await self._hotkey()
        source = self._video()
        await self._hotkey(source)
        await self._expect('waiting')
        self.enterContext(patch.object(rec, '_LOCK_RETRIES', (0.01,)))
        self.enterContext(patch.object(rec, '_SETTLE_SECONDS', 0))
        pending = lib.RecordingLibrary.pending
        calls = 0

        def locked(*args):
            nonlocal calls
            calls += 1
            if calls <= 2:
                raise sqlite3.OperationalError('database is locked')
            return pending(*args)

        with patch.object(lib.RecordingLibrary, 'pending', locked):
            self._lobby()
            target = await self._expect('saved')
            self.assertEqual(calls, 3)
        self.assertEqual(self._states(), [('saved', source.name, target)])
        self.lookup.assert_awaited_once_with(121)

    async def test_locked_crash_recovery_target_does_not_block_another_recording(self):
        await self._recover_locked_target()

    async def test_recovery_after_last_retry_resumes_at_next_lobby(self):
        self.enterContext(patch.object(rec, '_RETRY_SECONDS', ()))
        await self._recover_locked_target(reenter=True)

    async def _recover_locked_target(self, reenter=False):
        from tests.test_recording_library import RESULT

        await self._connect()
        self._game()
        self.enterContext(patch.object(rec, '_SETTLE_SECONDS', 0))
        for name in ('healthy.mkv', 'recover.mkv'):
            await self._hotkey()
            await self._hotkey(self._video(name))
            await self._expect('waiting')
        match = self.service.timeline.match
        job = self.library.pending(match.account, match.server)[0]
        move = lib._move_exclusive

        def interrupt(source, target):
            move(source, target)
            raise RuntimeError('power loss after rename')

        with patch.object(lib, '_move_exclusive', interrupt), self.assertRaises(RuntimeError):
            self.library.finish(job, RESULT)
        locked = self.folder / self._states()[1][2]
        self.assertTrue(locked.exists())
        stamp = lib._stamp
        release = threading.Event()

        def guard(path):
            if path == locked and not release.is_set():
                raise PermissionError
            return stamp(path)

        async def recovered():
            while self._states()[1][0] != 'saved':
                await asyncio.sleep(0.01)

        with patch.object(lib, '_stamp', guard):
            self._lobby()
            await self._expect('busy')
            healthy = await self._expect('saved')
            self.assertEqual(self._states()[0], ('saved', 'healthy.mkv', healthy))
            if reenter:
                self.assertIsNone(self.service._drained_for)
            release.set()
            if reenter:
                self._lobby()
            await asyncio.wait_for(recovered(), 20)
        self.assertEqual(self._states()[1], ('saved', 'recover.mkv', locked.name))
        self.assertEqual(len(self.library.clips(match)), 2)

    async def test_profile_disconnect_preserves_all_observed_stops_and_drain_on_exit(self):
        await self._connect()
        self._game()
        self.allow_profile.clear()
        observed = asyncio.Event()
        loop = asyncio.get_running_loop()
        read = lib.RecordingLibrary.observe

        def capture(library, recording):
            result = read(library, recording)
            if recording.path.name == 'second.mkv':
                loop.call_soon_threadsafe(observed.set)
            return result

        try:
            with patch.object(lib.RecordingLibrary, 'observe', capture):
                await self._hotkey()
                await self._hotkey(self._video('first.mkv'))
                await asyncio.wait_for(self.profile_requested.wait(), 20)
                await self._hotkey(expect_start=False)
                await self._hotkey(self._video('second.mkv'))
                await asyncio.wait_for(observed.wait(), 20)
                await asyncio.wait_for(self.ws.close(), 20)
                await self._expect('disconnected')
        finally:
            self.allow_profile.set()
        await self.service.aclose()
        self.assertEqual(self._states(), [('remux', 'first.mkv', None), ('remux', 'second.mkv', None)])
        self.lookup.assert_not_called()

    async def test_database_lock_then_source_replacement_never_claims_new_video(self):
        await self._connect()
        self._game()
        await self._hotkey()
        source = self._video()
        remember = lib.RecordingLibrary.remember
        first = True

        def register(library, recording, rename):
            nonlocal first
            if first:
                first = False
                source.rename(self.folder / 'original.mkv')
                source.write_bytes(b'other video')
                raise sqlite3.OperationalError('database is locked')
            return remember(library, recording, rename)

        with patch.object(lib.RecordingLibrary, 'remember', register):
            await self._hotkey(source)
            await self._expect('uncertain')
        self._lobby()
        self.assertFalse(self.library.db.exists())
        self.assertEqual(source.read_bytes(), b'other video')
        self.lookup.assert_not_called()

    async def test_shutdown_drains_a_stop_already_retrying_the_index(self):
        await self._connect()
        self._game()
        await self._hotkey()
        source = self._video()
        remember = lib.RecordingLibrary.remember
        busy = asyncio.Event()
        loop = asyncio.get_running_loop()

        def register(library, recording, rename):
            if not busy.is_set():
                loop.call_soon_threadsafe(busy.set)
                raise sqlite3.OperationalError('database is locked')
            return remember(library, recording, rename)

        with patch.object(lib.RecordingLibrary, 'remember', register):
            await self._hotkey(source)
            await asyncio.wait_for(busy.wait(), 20)
            await asyncio.wait_for(self.service.aclose(), 20)
        self.assertTrue(source.exists())
        self.assertEqual(self._states(), [('waiting', source.name, None)])
        self.assertTrue(self.states.empty())
        self.lookup.assert_not_called()

    async def test_no_initial_file_identity_prevents_automatic_rename(self):
        await self._connect()
        self._game()
        await self._hotkey()
        path = self._video()
        self._lobby()
        stamp = lib._stamp
        blocked = True

        def first_stat(source):
            nonlocal blocked
            if blocked:
                blocked = False
                raise PermissionError
            return stamp(source)

        with patch.object(lib, '_stamp', side_effect=first_stat):
            await self._hotkey(path)
            await self._expect('uncertain')
        self.assertEqual(self._states(), [('uncertain', path.name, None)])
        self.assertTrue(path.exists())
        self.lookup.assert_not_called()

    async def test_busy_file_reuses_verified_result(self):
        await self._connect()
        self._game()
        await self._hotkey()
        self._lobby()
        path = self._video()
        move = lib._move_exclusive
        busy = True

        def locked(source, target):
            if busy:
                raise PermissionError
            move(source, target)

        with patch.object(lib, '_move_exclusive', side_effect=locked):
            await self._hotkey(path)
            await self._expect('waiting')
            await self._expect('busy')
            busy = False
            name = await self._expect('saved')
        self.lookup.assert_awaited_once_with(121)
        self.assertEqual(self._states(), [('saved', path.name, name)])

    async def test_new_game_pauses_move_and_resumes_without_an_unknown_ui_state(self):
        await self._connect()
        self._game()
        await self._hotkey()
        self._lobby()
        source = self._video()
        entered = asyncio.Event()
        resume = threading.Event()
        paused = asyncio.Event()
        loop = asyncio.get_running_loop()
        finish = lib.RecordingLibrary.finish

        def hold(library, job, result, cancelled):
            loop.call_soon_threadsafe(entered.set)
            resume.wait(timeout=30)
            answer = finish(library, job, result, cancelled)
            if answer[0] == 'paused':
                loop.call_soon_threadsafe(paused.set)
            return answer

        with patch.object(lib.RecordingLibrary, 'finish', hold):
            try:
                await self._hotkey(source)
                await self._expect('waiting')
                await asyncio.wait_for(entered.wait(), 20)
                self._game(122)
            finally:
                resume.set()
            await asyncio.wait_for(paused.wait(), 20)
        self.assertTrue(source.exists())
        self._lobby()
        name = await self._expect('saved')
        self.lookup.assert_awaited_once_with(121)
        self.assertEqual(self._states(), [('saved', source.name, name)])

    async def test_interrupted_recording_remains_link_only_after_reconnect(self):
        await self._connect()
        self._game()
        await self._hotkey()
        source = self._video()
        await self.ws.close()
        await self._expect('disconnected')
        await self._expect('recording')
        self.assertEqual(self.connections, 2)
        self._lobby()
        await self._hotkey(source)
        await self._expect('uncertain')
        self.assertTrue(source.exists())
        self.lookup.assert_not_called()
        self.assertEqual(self._states(), [('uncertain', source.name, None)])

    async def test_empty_queue_is_not_reopened_on_repeated_client_updates(self):
        async def drained():
            while self.service._drained_for is None or self.service._wake.is_set():
                await asyncio.sleep(0.005)

        with patch.object(lib.RecordingLibrary, 'pending', autospec=True, return_value=[]) as pending:
            await self._connect()
            self._lobby()
            await asyncio.wait_for(drained(), 20)
            for phase in ('Matchmaking', 'ReadyCheck', 'Lobby') * 10:
                self.service.context(phase, None)
                await asyncio.wait_for(drained(), 20)
            self.assertEqual(pending.call_count, 1)
            self.player = {'puuid': 'different-account'}
            self._lobby()
            await asyncio.wait_for(drained(), 20)
            self.assertEqual(pending.call_count, 2)
        self.assertEqual(self.requests, ['GetRecordStatus'])
        self.lookup.assert_not_called()

    async def test_disable_before_filesystem_move_fences_running_thread(self):
        await self._connect()
        self._game()
        await self._hotkey()
        self._lobby()
        source = self._video()
        entered = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()
        stamp = lib._stamp
        visits = 0

        def delay_last_check(path):
            nonlocal visits
            visits += 1
            if visits == 4:
                loop.call_soon_threadsafe(entered.set)
                release.wait(timeout=30)
            return stamp(path)

        with patch.object(lib, '_stamp', side_effect=delay_last_check):
            try:
                await self._hotkey(source)
                await self._expect('waiting')
                await asyncio.wait_for(entered.wait(), 20)
                self.cfg.obsEnabled = False
                self.service.configure()
                await self._expect('off')
            finally:
                release.set()
            await asyncio.wait_for(self.service.aclose(), 20)
        self.assertTrue(source.exists())
        self.assertEqual(self._states()[0][0], 'waiting')
        self.assertTrue(self.states.empty())

    async def test_already_recording_and_remux_keep_original(self):
        self.active = True
        await self._connect()
        self._game()
        await self._hotkey(self._video('early.mkv'))
        await self._expect('uncertain')
        self.remux = 'true'
        await self._hotkey()
        self._lobby()
        await self._hotkey(self._video('remux.mkv'))
        await self._expect('remux')
        self.assertEqual(self._states(), [('uncertain', 'early.mkv', None), ('remux', 'remux.mkv', None)])
        self.lookup.assert_not_called()

    async def test_no_game_or_outside_folder_never_touched(self):
        await self._connect()
        self._lobby()
        await self._hotkey()
        path = self._video()
        await self._hotkey(path)
        await self._expect('uncertain')
        self._game()
        await self._hotkey()
        other = self.root / 'other.mkv'
        other.write_bytes(b'other')
        await self._hotkey(other)
        await self._expect('folder')
        self.assertTrue(other.exists() and path.exists())
        self.assertFalse(self.library.db.exists())
        self.lookup.assert_not_called()

    async def test_resume_stopped_video_after_restart_only_with_same_account(self):
        await self._connect()
        self._game()
        await self._hotkey()
        source = self._video()
        await self._hotkey(source)
        await self._expect('waiting')
        await self.service.aclose()
        self.player = {'puuid': 'someone-else'}
        restored = rec.RecordingService(lambda: self.player, self.service.notify)
        self.addAsyncCleanup(restored.aclose)
        restored.configure()
        restored.context('Lobby', None)
        await self._expect('connecting')
        await self._expect('idle')
        await asyncio.sleep(0.1)
        self.lookup.assert_not_called()
        self.assertTrue(source.exists())
        self.player = SUMMONER
        restored.context('Lobby', None)
        target = await self._expect('saved')
        self.assertEqual(self._states(), [('saved', source.name, target)])

    async def test_disabling_while_lookup_in_flight_keeps_source(self):
        await self._connect()
        self._game()
        await self._hotkey()
        self._lobby()
        gate = asyncio.Event()
        started = asyncio.Event()

        async def lookup(_):
            started.set()
            await gate.wait()
            return detail()

        self.lookup.side_effect = lookup
        source = self._video()
        await self._hotkey(source)
        await self._expect('waiting')
        await asyncio.wait_for(started.wait(), 20)
        self.cfg.obsEnabled = False
        self.service.configure()
        await self._expect('off')
        gate.set()
        await self.service.aclose()
        self.assertTrue(source.exists())
        self.assertFalse(self.service._tasks)
        self.assertTrue(self.states.empty())

    async def test_disabled_no_network_database_or_worker(self):
        self.cfg.obsEnabled = False
        self.service.configure()
        await self._expect('off')
        self._game()
        self._lobby()
        self.assertFalse(self.service._tasks)
        self.assertFalse(self.library.db.exists())
        self.assertEqual(self.connections, 0)

    async def test_match_history_absent_stops_retrying(self):
        await self._connect()
        self.lookup.return_value = None
        self._game()
        await self._hotkey()
        self._lobby()
        path = self._video()
        await self._hotkey(path)
        await self._expect('waiting')
        await self._expect('linked')
        self.assertEqual(self.lookup.await_count, 3)
        self.assertTrue(path.exists())
        self.assertEqual(self._states(), [('linked', path.name, None)])

    async def test_timeout_is_shared_by_all_clips_of_the_same_match(self):
        updates = []
        changed = updates.append
        signalBus.recordingLinksChanged.connect(changed)
        self.addCleanup(signalBus.recordingLinksChanged.disconnect, changed)
        self.enterContext(patch.object(rec, '_SETTLE_SECONDS', 0))
        self.enterContext(patch.object(rec, '_RETRY_SECONDS', ()))
        self.lookup.side_effect = asyncio.TimeoutError
        await self._connect()
        self._game()
        for index in range(6):
            await self._hotkey()
            await self._hotkey(self._video(f'clip-{index}.mkv'))
            await self._expect('waiting')
        self.lookup.assert_not_called()
        self._lobby()
        for _ in range(6):
            await self._expect('linked')
        self.lookup.assert_awaited_once_with(121)
        self.assertEqual([row[0] for row in self._states()], ['linked'] * 6)
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0].game_id, 121)

    async def test_remux_and_unrenamed_stops_refresh_only_the_linked_game(self):
        updates = []
        changed = updates.append
        signalBus.recordingLinksChanged.connect(changed)
        self.addCleanup(signalBus.recordingLinksChanged.disconnect, changed)
        self.cfg.obsRename = False
        await self._connect()
        self._game()
        await self._hotkey()
        await self._hotkey(self._video('first.mkv'))
        await self._expect('linked')
        self._lobby()
        self._game(122)
        self.remux = 'true'
        await self._hotkey()
        await self._hotkey(self._video('second.mkv'))
        await self._expect('remux')
        self.assertEqual([m.game_id for m in updates], [121, 122])
        self.lookup.assert_not_called()

    async def test_next_game_cancels_slow_lookup_before_fallback_and_resumes_in_lobby(self):
        await self._connect()
        self._game()
        await self._hotkey()
        source = self._video()
        await self._hotkey(source)
        await self._expect('waiting')
        started, finished = asyncio.Event(), asyncio.Event()

        async def slow(_):
            try:
                started.set()
                await asyncio.Event().wait()
            finally:
                finished.set()

        self.lookup.side_effect = slow
        self._lobby()
        await asyncio.wait_for(started.wait(), 20)
        self._game(122)
        await asyncio.wait_for(finished.wait(), 20)
        self.sgp.assert_not_called()
        self.assertTrue(source.exists())
        self.assertTrue(self.states.empty())
        self.lookup.side_effect = None
        self._lobby()
        target = await self._expect('saved')
        self.assertEqual(self._states(), [('saved', source.name, target)])
        self.assertEqual(self.lookup.await_count, 2)
        self.sgp.assert_not_called()
