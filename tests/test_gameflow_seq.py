"""MainWindow.__onGameStatusChanged: each gameflow event runs as its own task, so an older,
slower event (champ select loading its side / session, a game start loading its session)
can finish after a newer one. Only the newest may commit isGaming, the title, the live
poller and the champ select start.

The real handler, __onChampionSelectBegin, __champSelectQueueId and __onGameStart run on
a fake self; only the connector, the parsers and the widgets are replaced. No window is
built and no request is made.
"""
import asyncio
import os
import unittest
from types import MethodType, SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class FakeConnector:
    def __init__(self):
        self.gates = {}
        self.calls = []
        self.queueId = 420

    async def gate(self, name):
        self.calls.append(name)
        gate = self.gates.get(name)
        if gate is not None:
            await gate.wait()

    async def getMapSide(self):
        await self.gate('getMapSide')
        return 'blue'

    async def getChampSelectSession(self):
        await self.gate('getChampSelectSession')
        return {'queueId': 420, 'myTeam': [], 'theirTeam': []}

    async def probeReady(self):
        self.calls.append('probeReady')
        return True

    async def getGameflowSession(self):
        await self.gate('getGameflowSession')
        return {'gameData': {'queue': {'id': self.queueId}, 'teamOne': [], 'teamTwo': []}}


class GameflowSeqTest(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        from app.view import main_window as mw
        self.mw = mw
        self.conn = FakeConnector()
        self.careerGate = None
        MW = mw.MainWindow

        async def noop(*args, **kwargs):
            return None

        async def careerRefresh():
            if self.careerGate is not None:
                await self.careerGate.wait()

        fake = SimpleNamespace(
            tr=lambda text: text,
            isGaming=False,
            currentSummoner={'summonerId': 1, 'puuid': 'p'},
            _gameStatus=None, _gameStatusSeq=0, _gameEntry=mw._GameEntry(),
            _champSelectEpoch=0, _champSelectReady=False, _champSelectQueueId=None, _champSelectSeq=0,
            _allyGameInfoCache={}, _allySlots=[], _allyPairs={}, _allyIconTasks=set(), _revealParticipantCount=0, _lastRevealRefresh=0.0,
            _enemyGameInfoCache={}, _enemyKey=None, _lobbyGameInfoCache={'stale': 1},
            _lobbyEnemyShown=False,
            championSelection=mock.Mock(),
            opggWindow=mock.Mock(),
            gameInfoInterface=mock.Mock(allyChampions=[], allyOrder=[], updateAllyIcon=mock.AsyncMock()),
            mediaInterface=object(), stackedWidget=mock.Mock(),
            careerInterface=SimpleNamespace(refresh=careerRefresh),
            _lobbyRefreshTimer=mock.Mock(),
            setWindowTitle=mock.Mock(),
            checkAndSwitchTo=mock.Mock(),
            _MainWindow__syncUpdaterGameStatus=mock.Mock(),
            _MainWindow__onGameEnd=noop,
            _MainWindow__onMatchMade=noop,
            _MainWindow__onReconnect=noop,
            _MainWindow__dropLobbyEnemies=mock.Mock(),
            _MainWindow__refreshEnemies=mock.Mock())
        fake._MainWindow__onChampionSelectBegin = \
            lambda: MW._MainWindow__onChampionSelectBegin(fake)
        fake._MainWindow__champSelectQueueId = \
            lambda session: MW._MainWindow__champSelectQueueId(fake, session)
        fake._MainWindow__onGameStart = \
            lambda *args: MW._MainWindow__onGameStart(fake, *args)
        for name in ('namedAllies', 'showAllies', 'drawAllyChampions', 'autoShowGameInfo'):
            name = '_MainWindow__' + name
            setattr(fake, name, MethodType(getattr(MW, name), fake))
        self.fake = fake

        self.parsedWith = []

        async def parsed(*args, **kwargs):
            self.parsedWith.append(kwargs)
            return {'summoners': []}

        self.poller = mock.Mock()
        for target, value in (('connector', self.conn),
                              ('liveClientPoller', self.poller),
                              ('parseAllyGameInfo', parsed),
                              ('parseGameInfoByGameflowSession', parsed),
                              ('getAllyOrderByGameRole', lambda *a: None),
                              ('getTeamColor', lambda *a: (None, None))):
            patcher = mock.patch.object(mw, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # autoShowOpgg / enableOpggOnTop on: a stale champ select would show it
        patcher = mock.patch.object(mw.cfg, 'get', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def event(self, status):
        # the real @asyncSlot: returns the task it scheduled
        return self.mw.MainWindow._MainWindow__onGameStatusChanged(self.fake, status)

    def title(self):
        return self.fake.setWindowTitle.call_args.args[0]

    async def settle(self):
        for _ in range(10):
            await asyncio.sleep(0)

    async def test_route_card_reuses_the_map_side_from_champion_select(self):
        await self.event('ChampSelect')
        self.fake.gameInfoInterface.setJungleSide.assert_called_once_with('blue')
        self.assertEqual(self.conn.calls.count('getMapSide'), 1)

    async def test_partial_and_final_champ_select_results_leave_media_open(self):
        self.fake.stackedWidget.currentWidget.return_value = self.fake.mediaInterface
        partial = {'summoners': [{'puuid': 'p2'}]}
        final = {'summoners': [{'puuid': 'p2'}, {'puuid': 'p3'}]}

        async def parse(*args, onPartial, **kwargs):
            onPartial(partial)
            return final

        with mock.patch.object(self.mw, 'parseAllyGameInfo', parse):
            await self.event('Matchmaking')
            await self.event('ReadyCheck')
            await self.event('ChampSelect')
        self.assertEqual(self.fake.gameInfoInterface.updateAllySummoners.call_args_list,
                         [mock.call(partial), mock.call(final)])
        self.assertTrue(self.fake._champSelectReady)
        self.fake.checkAndSwitchTo.assert_not_called()

    async def test_game_entry_respects_media_opened_while_rosters_load(self):
        session = self.fullSession()
        self.conn.getGameflowSession = mock.AsyncMock(return_value=session)
        self.fake.stackedWidget.currentWidget.return_value = self.fake.careerInterface
        entered, release = asyncio.Event(), asyncio.Event()

        async def parse(session, summonerId, side, **kwargs):
            if side == 'enemy':
                entered.set()
                await release.wait()
            return {'summoners': [side]}

        with (mock.patch.object(self.mw, 'parseGameInfoByGameflowSession', parse),
              mock.patch.object(self.mw, 'snapshotGame', new_callable=mock.AsyncMock)):
            start = self.event('GameStart')
            await asyncio.wait_for(entered.wait(), 10)
            self.fake.stackedWidget.currentWidget.return_value = self.fake.mediaInterface
            release.set()
            await start
            await self.event('InProgress')
        self.fake.gameInfoInterface.updateAllySummoners.assert_called_once_with({'summoners': ['ally']})
        self.fake.gameInfoInterface.updateEnemySummoners.assert_called_once_with({'summoners': ['enemy']})
        self.poller.start.assert_called_once()
        self.assertTrue(self.fake.isGaming)
        self.fake.checkAndSwitchTo.assert_not_called()

    async def test_champion_select_hands_its_first_team_to_the_route_cards(self):
        page = self.fake.gameInfoInterface
        await self.event('ChampSelect')
        self.assertEqual(page.updateJunglers.mock_calls[0], mock.call(page.allyView, []))
        self.assertIn('probeReady', self.conn.calls)

    async def test_every_champion_select_ties_the_hidden_slots_to_their_players_anew(self):
        self.fake._allyPairs = last = {'code': 'p'}
        await self.event('ChampSelect')
        self.assertIsNot(self.fake._allyPairs, last)
        self.assertEqual(self.fake._allyPairs, {})
        self.assertIs(self.parsedWith[0]['pairs'], self.fake._allyPairs)

    async def test_a_newer_champion_select_event_wins_over_the_first_session(self):
        self.conn.gates['getChampSelectSession'] = asyncio.Event()
        champSelect = self.event('ChampSelect')
        await self.settle()
        self.fake._champSelectSeq += 1
        self.fake._allySlots = newer = [{'cellId': 1, 'summonerId': 1}]
        self.conn.gates['getChampSelectSession'].set()
        await champSelect
        self.assertEqual([call.args[1] for call in self.fake.gameInfoInterface.updateJunglers.mock_calls], [newer])

    async def test_a_first_session_without_a_team_still_opens_the_build_window(self):
        self.conn.getChampSelectSession = mock.AsyncMock(return_value={'errorCode': 'RPC_ERROR', 'httpStatus': 404})
        await self.event('ChampSelect')
        self.fake.opggWindow.show.assert_called()

    async def test_game_start_shows_the_champions_ranked_champion_select_hid(self):
        session = self.fullSession()
        page = self.fake.gameInfoInterface
        self.conn.getGameflowSession = mock.AsyncMock(return_value=session)
        page.allyChampions = dict.fromkeys(range(5))
        await self.event('GameStart')
        await self.settle()
        page.updateAllyIcon.assert_awaited_once_with(
            [player | {'spellIds': None} for player in session['gameData']['teamOne']])

    async def test_a_dodge_stops_the_champion_drawing_and_a_loading_game_does_not(self):
        never = asyncio.Event()

        async def draw(team):
            await never.wait()

        self.fake.gameInfoInterface.updateAllyIcon = draw
        await self.event('ChampSelect')
        await self.settle()
        self.assertEqual(len(self.fake._allyIconTasks), 1)
        await self.event('Lobby')
        await self.settle()
        self.assertFalse(self.fake._allyIconTasks)

        self.conn.getGameflowSession = mock.AsyncMock(return_value=self.fullSession())
        self.fake.gameInfoInterface.allyChampions = dict.fromkeys(range(5))
        await self.event('ChampSelect')
        await self.event('GameStart')
        await self.settle()
        self.assertEqual(len(self.fake._allyIconTasks), 1)
        await self.event('InProgress')
        await self.settle()
        self.assertEqual(len(self.fake._allyIconTasks), 1)
        for task in self.fake._allyIconTasks:
            task.cancel()

    async def test_slow_or_failing_ally_icons_do_not_hold_back_the_enemies(self):
        never = asyncio.Event()

        async def slow(team):
            await never.wait()

        async def failing(team):
            raise OSError('private text')

        page = self.fake.gameInfoInterface
        page.allyChampions = dict.fromkeys(range(5))
        for icons in (slow, failing):
            with self.subTest(icons=icons.__name__):
                self.conn.getGameflowSession = mock.AsyncMock(return_value=self.fullSession())
                page.updateAllyIcon = icons
                page.updateEnemySummoners.reset_mock()
                await self.event('None')
                await asyncio.wait_for(self.event('GameStart'), 20)
                await self.settle()
                page.updateEnemySummoners.assert_called()
                self.assertTrue(self.fake.isGaming)
        never.set()
        await self.settle()

    async def test_dodge_while_the_side_loads(self):
        self.conn.gates['getMapSide'] = asyncio.Event()
        champSelect = self.event('ChampSelect')
        await self.settle()

        await self.event('Lobby')
        self.assertEqual(self.title(), 'Seraphine - Lobby')

        self.conn.gates['getMapSide'].set()
        await champSelect
        self.assertEqual(self.title(), 'Seraphine - Lobby')
        self.assertFalse(self.fake.isGaming)
        # the stale champ select never started: no session, no op.gg window, not ready
        self.assertNotIn('getChampSelectSession', self.conn.calls)
        self.fake.opggWindow.show.assert_not_called()
        self.assertFalse(self.fake._champSelectReady)

    async def test_automation_starts_over_when_champ_select_ends(self):
        # not when it begins: a session event may have started a ban before this event
        reset = self.fake.championSelection.reset
        await self.event('ReadyCheck')
        reset.reset_mock()
        await self.event('ChampSelect')
        await self.event(None)  # the phase could not be read
        reset.assert_not_called()

        self.careerGate = asyncio.Event()
        dodge = self.event('Lobby')
        await self.settle()
        reset.assert_called_once_with()  # at once, not after the career page
        self.careerGate.set()
        await dodge
        reset.assert_called_once_with()

    async def test_game_start_is_not_delayed_and_not_undone_by_champ_select(self):
        self.conn.queueId = 1700  # Arena: __onGameStart returns before painting
        self.conn.gates['getChampSelectSession'] = asyncio.Event()
        champSelect = self.event('ChampSelect')
        await self.settle()
        self.assertIn('getChampSelectSession', self.conn.calls)

        await self.event('GameStart')  # finishes while champ select still loads
        self.assertTrue(self.fake.isGaming)
        self.assertEqual(self.title(), 'Seraphine - Gaming')

        self.poller.stop.reset_mock()
        self.conn.gates['getChampSelectSession'].set()
        await champSelect
        self.assertTrue(self.fake.isGaming)
        self.assertEqual(self.title(), 'Seraphine - Gaming')
        self.poller.stop.assert_not_called()
        self.fake.opggWindow.setStaysOnTopEnabled.assert_any_call(False)
        self.assertNotIn(mock.call(True),
                         self.fake.opggWindow.setStaysOnTopEnabled.call_args_list)
        self.fake.opggWindow.show.assert_not_called()
        self.fake._MainWindow__refreshEnemies.assert_not_called()
        self.assertFalse(self.fake._champSelectReady)

    async def test_stale_game_start_does_not_start_the_poller(self):
        self.conn.gates['getGameflowSession'] = asyncio.Event()
        gameStart = self.event('GameStart')
        await self.settle()

        await self.event('None')
        self.assertEqual(self.title(), 'Seraphine - Home')

        self.conn.gates['getGameflowSession'].set()
        await gameStart
        self.assertFalse(self.fake.isGaming)
        self.assertEqual(self.title(), 'Seraphine - Home')
        self.poller.start.assert_not_called()

    def fullSession(self):
        players = [{'summonerId': i, 'puuid': f'p{i}', 'championId': i} for i in range(1, 11)]
        return {'gameData': {'gameId': 41, 'queue': {'id': 420},
                             'teamOne': players[:5], 'teamTwo': players[5:]}}

    async def test_consecutive_playing_phases_share_the_pending_session_and_rosters(self):
        gate = asyncio.Event()
        calls = []
        session = self.fullSession()

        async def fetch():
            await gate.wait()
            return session

        async def parse(session, summonerId, side, useSGP, onPartial):
            calls.append(side)
            return {'summoners': []}

        self.conn.getGameflowSession = mock.AsyncMock(side_effect=fetch)
        with (mock.patch.object(self.mw, 'parseGameInfoByGameflowSession', parse),
              mock.patch.object(self.mw, 'snapshotGame', new_callable=mock.AsyncMock) as snapshot,
              mock.patch.object(self.mw, 'signalBus') as bus):
            start = self.event('GameStart')
            await self.settle()
            playing = self.event('InProgress')
            await self.settle()
            self.assertEqual(self.fake._MainWindow__syncUpdaterGameStatus.call_args_list,
                             [mock.call('GameStart'), mock.call('InProgress')])
            self.assertEqual(bus.recordingContext.emit.call_args_list,
                             [mock.call('GameStart', None), mock.call('InProgress', None)])
            gate.set()
            await asyncio.gather(start, playing)
            await self.settle()
            self.conn.getGameflowSession.assert_awaited_once()
            self.assertEqual(calls, ['ally', 'enemy'])
            snapshot.assert_awaited_once_with(session)
            self.poller.start.assert_called_once()
            self.fake.checkAndSwitchTo.assert_called_once_with(self.fake.gameInfoInterface)
            bus.recordingContext.emit.assert_called_with('InProgress', session)
            self.assertTrue(self.fake.isGaming)
            self.assertEqual(self.title(), 'Seraphine - Gaming')

    async def test_in_progress_joins_a_slow_enemy_load_and_preserves_the_result(self):
        self.conn.getGameflowSession = mock.AsyncMock(return_value=self.fullSession())
        self.fake.gameInfoInterface.allyChampions = dict.fromkeys(range(5))
        gate = asyncio.Event()
        entered = asyncio.Event()
        info = {'summoners': [{'puuid': 'p6'}]}

        async def parse(*args, **kwargs):
            entered.set()
            await gate.wait()
            kwargs['onPartial'](info)
            return info

        with mock.patch.object(self.mw, 'parseGameInfoByGameflowSession', side_effect=parse) as load:
            start = self.event('GameStart')
            await asyncio.wait_for(entered.wait(), 20)
            playing = self.event('InProgress')
            await self.settle()
            gate.set()
            await asyncio.gather(start, playing)
            load.assert_awaited_once()
            self.fake.gameInfoInterface.updateEnemySummoners.assert_called_with(info)
            self.fake.checkAndSwitchTo.assert_called_once()
            self.assertTrue(self.fake.isGaming)

    async def test_repeated_phases_and_reconnect(self):
        self.conn.getGameflowSession = mock.AsyncMock(return_value=self.fullSession())
        for phase in ('GameStart', 'GameStart', 'InProgress', 'InProgress'):
            await self.event(phase)
        self.conn.getGameflowSession.assert_awaited_once()
        await self.event('Reconnect')
        self.assertFalse(self.fake.isGaming)
        await self.event('InProgress')
        self.assertEqual(self.conn.getGameflowSession.await_count, 2)
        await self.event('GameStart')
        self.assertEqual(self.conn.getGameflowSession.await_count, 3)

    async def test_initial_incomplete_session_is_checked_again_on_in_progress(self):
        early = self.fullSession()
        early['gameData']['teamOne'] = []
        self.conn.getGameflowSession = mock.AsyncMock(side_effect=[early, self.fullSession()])
        with mock.patch.object(self.mw, 'parseGameInfoByGameflowSession', new_callable=mock.AsyncMock) as parse:
            await self.event('GameStart')
            parse.assert_not_awaited()
        await self.event('InProgress')
        await self.event('InProgress')
        self.assertEqual(self.conn.getGameflowSession.await_count, 2)
        self.assertEqual(len(self.fake.gameInfoInterface.resetPlayerTags.call_args.args[0]), 5)

    async def test_a_small_custom_lobby_does_not_need_five_players_on_each_team(self):
        session = self.fullSession()
        session['gameData'].update(queue={'id': 3120}, teamOne=session['gameData']['teamOne'][:2],
                                   teamTwo=session['gameData']['teamTwo'][:1])
        self.conn.getGameflowSession = mock.AsyncMock(return_value=session)
        await self.event('GameStart')
        await self.event('InProgress')
        self.conn.getGameflowSession.assert_awaited_once()
        self.fake.checkAndSwitchTo.assert_called_once()

    async def test_obs_checks_an_ambiguous_loading_mode_without_reloading_the_team(self):
        from app.lol import recordings
        from app.lol.auto_recording import AutoRecording

        early = self.fullSession()
        early['gameData']['queue'] = {'id': 0}
        self.fake.currentSummoner = early['gameData']['teamOne'][0]
        self.conn.getGameflowSession = mock.AsyncMock(return_value=early)
        service = recordings.RecordingService(lambda: self.fake.currentSummoner, mock.Mock())
        self.addAsyncCleanup(service.aclose)
        control = service._auto = AutoRecording(service.notify)
        control.observed('idle')
        late = {'gameData': {'gameId': 41, 'queue': {'gameMode': 'PRACTICETOOL'}}}
        with (mock.patch.object(self.mw, 'signalBus') as bus,
              mock.patch.object(recordings.connector, 'getGameflowSessionQuietly',
                                new=mock.AsyncMock(return_value=late)) as refresh,
              mock.patch.object(self.mw, 'snapshotGame', new_callable=mock.AsyncMock)):
            bus.recordingContext.emit.side_effect = service.context
            await self.event('GameStart')
            self.assertIsNotNone(service.timeline.match)
            self.assertIsNone(control.take(False))
            await self.event('InProgress')
            if service._probe:
                await service._probe
            await self.event('InProgress')
            self.assertIsNone(control.take(False))
            refresh.assert_awaited_once_with()
            self.conn.getGameflowSession.assert_awaited_once()
            self.fake.checkAndSwitchTo.assert_called_once()

    async def test_cancel_one_notification_does_not_cancel_the_other_waiter(self):
        gate = asyncio.Event()

        async def fetch():
            await gate.wait()
            return self.fullSession()

        self.conn.getGameflowSession = mock.AsyncMock(side_effect=fetch)
        start = self.event('GameStart')
        await self.settle()
        playing = self.event('InProgress')
        await self.settle()
        start.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await start
        gate.set()
        await playing
        self.conn.getGameflowSession.assert_awaited_once()
        self.poller.start.assert_called_once()
        self.assertTrue(self.fake.isGaming)

    async def test_failed_start_does_not_block_the_next_phase(self):
        self.conn.getGameflowSession = mock.AsyncMock(side_effect=[TimeoutError(), self.fullSession()])
        with self.assertRaises(TimeoutError):
            await self.mw.MainWindow._MainWindow__onGameStatusChanged.__wrapped__(self.fake, 'GameStart')
        await self.event('InProgress')
        self.assertTrue(self.fake.isGaming)
        self.assertEqual(self.conn.getGameflowSession.await_count, 2)
        self.poller.start.assert_called_once()

    async def test_in_progress_recovers_a_partial_or_failed_pending_start_once(self):
        few = self.fullSession()
        few['gameData']['teamTwo'] = few['gameData']['teamTwo'][:1]
        missing_id = self.fullSession()
        del missing_id['gameData']['gameId']
        unknown = self.fullSession()
        unknown['gameData']['teamTwo'][0] = {}
        no_champion = self.fullSession()
        no_champion['gameData']['teamTwo'][1]['championId'] = 0
        for initial in (few, missing_id, unknown, no_champion, TimeoutError(), self.mw.RetryMaximumAttempts()):
            with self.subTest(initial=initial):
                await self.event('None')
                gate = asyncio.Event()
                complete = self.fullSession()
                first = True

                async def fetch():
                    nonlocal first
                    if first:
                        first = False
                        await gate.wait()
                        if isinstance(initial, BaseException):
                            raise initial
                        return initial
                    return complete

                self.conn.getGameflowSession = mock.AsyncMock(side_effect=fetch)
                with mock.patch.object(self.mw, 'snapshotGame', new_callable=mock.AsyncMock) as snapshot:
                    handler = self.mw.MainWindow._MainWindow__onGameStatusChanged.__wrapped__
                    start = asyncio.create_task(handler(self.fake, 'GameStart'))
                    await self.settle()
                    playing = asyncio.create_task(handler(self.fake, 'InProgress'))
                    await self.settle()
                    gate.set()
                    await asyncio.gather(start, playing)
                    await self.event('InProgress')
                    self.assertEqual(self.conn.getGameflowSession.await_count, 2)
                    snapshot.assert_awaited_once_with(complete)
                    self.assertTrue(self.fake.isGaming)

    async def test_leaving_during_a_shared_load_cancels_the_fetch_and_allows_reentry(self):
        gate = asyncio.Event()
        cancelled = asyncio.Event()

        async def fetch():
            try:
                await gate.wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
            return self.fullSession()

        self.conn.getGameflowSession = mock.AsyncMock(side_effect=fetch)
        start = self.event('GameStart')
        await self.settle()
        playing = self.event('InProgress')
        await self.settle()
        await self.event('Reconnect')
        await self.settle()
        self.assertTrue(cancelled.is_set())
        await asyncio.gather(start, playing)
        self.poller.start.assert_not_called()
        gate.set()
        await self.event('InProgress')
        self.assertTrue(self.fake.isGaming)
        self.poller.start.assert_called_once()

    async def test_late_roster_cannot_restore_player_tags_after_game_end(self):
        self.conn.getGameflowSession = mock.AsyncMock(return_value=self.fullSession())
        for delayed in ('ally', 'enemy'):
            with self.subTest(delayed=delayed):
                gate = asyncio.Event()
                started = asyncio.Event()

                async def load(session, summonerId, side, useSGP, onPartial):
                    if side == delayed:
                        started.set()
                        await gate.wait()
                    info = {'summoners': [{'puuid': 'previous'}]}
                    onPartial(info)
                    return info

                with mock.patch.object(self.mw, 'parseGameInfoByGameflowSession', load):
                    game = self.event('GameStart')
                    await asyncio.wait_for(started.wait(), 20)
                    await self.event('None')
                    page = self.fake.gameInfoInterface
                    page.reset_mock()
                    self.fake.checkAndSwitchTo.reset_mock()
                    gate.set()
                    await game
                    page.updateAllySummoners.assert_not_called()
                    page.updateEnemySummoners.assert_not_called()
                    page.updateTeamColor.assert_not_called()
                    self.fake.checkAndSwitchTo.assert_not_called()

    async def test_lobby_setup_survives_matchmaking_but_not_champ_select(self):
        self.careerGate = asyncio.Event()
        lobby = self.event('Lobby')
        await self.settle()
        await self.event('Matchmaking')
        self.careerGate.set()
        await lobby
        # still a lobby phase: the party is refreshed as before
        self.assertEqual(self.fake._lobbyGameInfoCache, {})
        self.fake._lobbyRefreshTimer.start.assert_called_once()
        self.assertEqual(self.title(), 'Seraphine - Match making')

        self.fake._lobbyGameInfoCache = {'kept': 1}
        self.fake._lobbyRefreshTimer.reset_mock()
        self.fake._MainWindow__dropLobbyEnemies.reset_mock()
        self.careerGate = asyncio.Event()
        lobby = self.event('Lobby')
        await self.settle()
        await self.event('ChampSelect')
        self.careerGate.set()
        await lobby
        # champ select owns the page now: its enemy side is not dropped
        self.fake._MainWindow__dropLobbyEnemies.assert_not_called()
        self.fake._lobbyRefreshTimer.start.assert_not_called()
        self.assertEqual(self.fake._lobbyGameInfoCache, {'kept': 1})
        self.assertEqual(self.title(), 'Seraphine - Selecting Champions - Blue Team')

    async def test_newest_event_alone_commits_normally(self):
        await self.event('ChampSelect')
        self.assertEqual(self.title(), 'Seraphine - Selecting Champions - Blue Team')
        self.assertTrue(self.fake._champSelectReady)
        self.fake.opggWindow.setStaysOnTopEnabled.assert_called_with(True)
        await self.event('GameStart')
        self.assertTrue(self.fake.isGaming)
        self.poller.start.assert_called_once()


class ClientStartTest(unittest.IsolatedAsyncioTestCase):
    """__onLolClientStarted on a fake self: a failure midway goes back to the not-connected
    state and lets the listener retry; the initial status replay yields to a live event"""

    def setUp(self):
        from app.view import main_window as mw
        self.mw = mw
        MW = mw.MainWindow

        async def noop(*args, **kwargs):
            return None

        self.ended = mock.AsyncMock()
        self.statusChanged = mock.AsyncMock()
        self.startConnector = mock.AsyncMock(return_value=True)
        self.aliasGate = asyncio.Event()
        self.aliasGate.set()

        fake = SimpleNamespace(
            _gameStatusSeq=0, _clientStartFailures={},
            # read by the real __onGameStatusChanged (test_failing_status_replay_...)
            tr=lambda text: text, _gameStatus=None, _gameEntry=mw._GameEntry(),
            _champSelectReady=False, _champSelectEpoch=0, _allyIconTasks=set(), championSelection=mock.Mock(),
            CLIENT_START_RETRIES=MW.CLIENT_START_RETRIES, CLIENT_START_RETRY_DELAY=0,
            backgroundUpdater=mock.Mock(),
            processListener=SimpleNamespace(runningPid=77),
            checkAndSwitchTo=mock.Mock(),
            careerInterface=mock.Mock(),
            startInterface=mock.Mock(),
            automationInterface=mock.Mock(),
            clientToolsInterface=mock.Mock(),
            _MainWindow__initChampionList=noop,
            gameSettingsInterface=mock.Mock(),
            opggWindow=SimpleNamespace(initWindow=noop, setHomeInterfaceEnabled=mock.Mock()),
            _MainWindow__startConnector=self.startConnector,
            _MainWindow__changeCareerToCurrentSummoner=noop,
            _MainWindow__updateAvatarIconName=noop,
            _MainWindow__syncUpdaterGameStatus=mock.Mock(),
            _MainWindow__setLolInstallFolder=mock.Mock(),
            _MainWindow__unlockInterface=mock.Mock(),
            _MainWindow__onLolClientEnded=self.ended,
            _MainWindow__onGameStatusChanged=self.statusChanged)
        for name in ('_MainWindow__startClientSession', '_MainWindow__onClientStartFailed'):
            real = getattr(MW, name, None)
            if real is not None:
                setattr(fake, name, (lambda real: lambda *a: real(fake, *a))(real))
        self.fake = fake

        async def alias():
            await self.aliasGate.wait()

        conn = SimpleNamespace(getInstallFolder=mock.AsyncMock(return_value='C:/LoL'),
                               getGameStatus=mock.AsyncMock(return_value='ChampSelect'))
        self.conn = conn
        for target, value in (('connector', conn),
                              ('opgg', SimpleNamespace(start=noop)),
                              ('ChampionAlias', SimpleNamespace(checkAndUpdate=alias))):
            patcher = mock.patch.object(mw, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # the slot's failure goes to sys.excepthook (qasync): collect it instead
        self.hooked = []
        patcher = mock.patch('sys.excepthook', lambda *a: self.hooked.append(a[0]))
        patcher.start()
        self.addCleanup(patcher.stop)

    def started(self, pid=77):
        return self.mw.MainWindow._MainWindow__onLolClientStarted(self.fake, pid)

    async def test_failure_midway_restores_not_connected_and_retries(self):
        self.startConnector.side_effect = KeyError('summonerId')
        task = self.started()
        with self.assertRaises(KeyError):
            await task  # still raised: it goes through the error policy
        self.ended.assert_awaited_once()  # loading page / lock / connector reset
        self.fake._MainWindow__unlockInterface.assert_not_called()
        await asyncio.sleep(0.01)
        self.assertEqual(self.fake.processListener.runningPid, 0)  # detected again
        self.assertEqual(self.hooked, [KeyError])

    async def test_retries_are_bounded(self):
        self.startConnector.side_effect = KeyError('summonerId')
        for _ in range(self.fake.CLIENT_START_RETRIES + 1):
            self.fake.processListener.runningPid = 77
            with self.assertRaises(KeyError):
                await self.started()
            await asyncio.sleep(0.01)
        # the last failure leaves the pid set: a client restart / close still works
        self.assertEqual(self.fake.processListener.runningPid, 77)

    async def test_retry_does_not_touch_a_changed_client(self):
        self.startConnector.side_effect = KeyError('summonerId')
        with self.assertRaises(KeyError):
            await self.started()
        self.fake.processListener.runningPid = 88  # changed meanwhile
        await asyncio.sleep(0.01)
        self.assertEqual(self.fake.processListener.runningPid, 88)

    async def test_failing_status_replay_keeps_the_session(self):
        # Connected while in champ select; the real handler fails (a session request
        # that raises): one report through the policy, no teardown, no retry
        MW = self.mw.MainWindow
        self.fake._MainWindow__onGameStatusChanged =             lambda status: MW._MainWindow__onGameStatusChanged(self.fake, status)
        self.conn.getMapSide = mock.AsyncMock(side_effect=KeyError('side'))

        await self.started()  # the slot itself does not fail
        await asyncio.sleep(0.01)
        self.conn.getMapSide.assert_awaited_once()  # the replay ran
        self.ended.assert_not_awaited()
        self.fake._MainWindow__unlockInterface.assert_called_once()
        self.fake.startInterface.hideLoadingPage.assert_called_once()
        self.assertEqual(self.fake.processListener.runningPid, 77)  # no retry scheduled
        self.assertEqual(self.fake._clientStartFailures, {})
        self.assertEqual(self.hooked, [KeyError])  # reported once

        # exactly what the same failure of a live gameflow event reports
        self.hooked.clear()
        task = MW._MainWindow__onGameStatusChanged(self.fake, 'ChampSelect')
        with self.assertRaises(KeyError):
            await task
        await asyncio.sleep(0)
        self.assertEqual(self.hooked, [KeyError])

    async def test_a_restarted_client_gets_its_own_retries(self):
        self.startConnector.side_effect = KeyError('summonerId')
        for _ in range(self.fake.CLIENT_START_RETRIES + 1):  # pid 77 used them all up
            self.fake.processListener.runningPid = 77
            with self.assertRaises(KeyError):
                await self.started(77)
            await asyncio.sleep(0.01)
        self.assertEqual(self.fake.processListener.runningPid, 77)

        self.fake.processListener.runningPid = 88  # the user restarted the client
        with self.assertRaises(KeyError):
            await self.started(88)
        await asyncio.sleep(0.01)
        self.assertEqual(self.fake.processListener.runningPid, 0)  # retried

    async def test_success_replays_the_fetched_status(self):
        await self.started()
        self.statusChanged.assert_awaited_once_with('ChampSelect')
        self.fake._MainWindow__unlockInterface.assert_called_once()
        self.ended.assert_not_awaited()

    async def test_a_slow_avatar_does_not_hold_back_the_client_controls(self):
        self.aliasGate.clear()
        entered, release = asyncio.Event(), asyncio.Event()

        async def avatar():
            entered.set()
            await release.wait()

        self.fake._MainWindow__updateAvatarIconName = avatar
        task = self.started()
        try:
            await asyncio.wait_for(entered.wait(), 10)
            self.fake.startInterface.hideLoadingPage.assert_called_once()
            self.fake._MainWindow__unlockInterface.assert_called_once()
            self.fake._MainWindow__syncUpdaterGameStatus.assert_called_once_with('ChampSelect')
            self.fake._gameStatusSeq += 1
        finally:
            self.aliasGate.set()
            release.set()
            await task
        self.statusChanged.assert_not_awaited()

    async def test_initial_game_phase_does_not_wait_for_the_avatar(self):
        fetching, release = asyncio.Event(), asyncio.Event()

        async def avatar():
            fetching.set()
            await release.wait()

        self.fake._MainWindow__updateAvatarIconName = avatar
        task = self.started()
        try:
            await asyncio.wait_for(fetching.wait(), 10)
            for _ in range(10):
                await asyncio.sleep(0)
            self.statusChanged.assert_awaited_once_with('ChampSelect')
        finally:
            release.set()
            await task

    async def test_cancelled_startup_drains_the_avatar_load(self):
        fetching, stopped = asyncio.Event(), asyncio.Event()

        async def avatar():
            fetching.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()

        self.fake._MainWindow__updateAvatarIconName = avatar
        self.aliasGate.clear()
        task = self.started()
        await asyncio.wait_for(fetching.wait(), 10)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(stopped.is_set())
        self.statusChanged.assert_not_awaited()

    async def test_previous_accounts_avatar_cannot_replace_the_current_one(self):
        self.fake.currentSummoner = {'profileIconId': 17, 'gameName': 'Old'}
        self.fake.avatarWidget = mock.Mock()
        self.conn.server = 'NA1'

        async def icon(_):
            self.fake.currentSummoner = {'profileIconId': 1, 'gameName': 'Current'}
            return 'app/resource/images/game.png'

        self.conn.getProfileIcon = icon
        await self.mw.MainWindow._MainWindow__updateAvatarIconName(self.fake)
        self.fake.avatarWidget.repaint.assert_not_called()

    async def test_failed_login_avatar_does_not_touch_a_now_private_sidebar(self):
        self.fake.currentSummoner = {'profileIconId': 17, 'gameName': 'Old'}
        self.fake.avatarWidget = mock.Mock()
        with mock.patch.object(self.mw.cfg, 'get', return_value=False) as privacy:
            async def delayed_failure(_):
                privacy.return_value = True
                raise OSError("icon unavailable")

            self.conn.getProfileIcon = delayed_failure
            await self.mw.MainWindow._MainWindow__updateAvatarIconName(self.fake)
        self.fake.avatarWidget.setToolTip.assert_not_called()
        self.fake.avatarWidget.repaint.assert_not_called()

    async def test_only_a_confirmed_idle_answer_qualifies_for_an_invitation(self):
        from app.lol.connector import connector

        self.conn.getGameStatus = connector.getGameStatus
        self.fake._MainWindow__onGameStatusChanged = lambda status: (
            self.mw.MainWindow._MainWindow__onGameStatusChanged(self.fake, status))
        self.fake._MainWindow__onGameEnd = mock.AsyncMock()
        self.fake.opggWindow.setStaysOnTopEnabled = mock.Mock()
        self.fake.setWindowTitle = mock.Mock()
        self.enterContext(mock.patch.object(self.mw, 'liveClientPoller'))
        for code, body, expected in ((200, '"None"', 'None'), (503, '"InProgress"', None),
                                     (200, '{"errorCode":"RPC_ERROR"}', None)):
            with self.subTest(code=code, body=body):
                response = mock.Mock(status=code, text=mock.AsyncMock(return_value=body))
                self.fake._MainWindow__syncUpdaterGameStatus.reset_mock()
                self.fake._MainWindow__onGameEnd.reset_mock()
                with mock.patch.object(connector, '_LolClientConnector__get',
                                       mock.AsyncMock(return_value=response)) as get:
                    await self.started()
                get.assert_awaited_once_with('/lol-gameflow/v1/gameflow-phase')
                self.assertEqual(self.fake._gameStatus, expected)
                self.assertFalse(self.fake.isGaming)
                self.fake._MainWindow__onGameEnd.assert_awaited_once()
                self.assertEqual(self.fake._MainWindow__syncUpdaterGameStatus.call_args_list,
                                 [mock.call('None'), mock.call('None')])
                self.assertEqual(self.hooked, [])

    async def test_initial_phase_before_unlock_preserves_unknown_and_idle(self):
        announced = []

        def receive(phase):
            announced.append((phase, self.fake._MainWindow__unlockInterface.called))

        self.mw.signalBus.initialGameStatus.connect(receive)
        self.addCleanup(self.mw.signalBus.initialGameStatus.disconnect, receive)
        for phase in (None, 'None', 'InProgress'):
            self.fake._MainWindow__unlockInterface.reset_mock()
            self.conn.getGameStatus.return_value = phase
            await self.started()
        self.assertEqual(announced, [(None, False), ('None', False), ('InProgress', False)])

    async def test_live_phase_during_startup_wins_over_an_unavailable_phase(self):
        self.conn.getGameStatus.return_value = None
        self.aliasGate.clear()
        task = self.started()
        for _ in range(20):
            if self.fake._MainWindow__unlockInterface.called:
                break
            await asyncio.sleep(0)
        self.fake._MainWindow__unlockInterface.assert_called_once()
        self.fake._gameStatusSeq += 1
        self.fake._gameStatus = 'InProgress'
        self.aliasGate.set()
        await task
        self.statusChanged.assert_not_awaited()
        self.assertEqual(self.fake._gameStatus, 'InProgress')

    async def test_live_game_during_install_folder_read_wins_over_earlier_lobby(self):
        ready, release = asyncio.Event(), asyncio.Event()
        announced = []
        self.mw.signalBus.initialGameStatus.connect(announced.append)
        self.addCleanup(self.mw.signalBus.initialGameStatus.disconnect, announced.append)

        async def status(*, fallback):
            self.assertIsNone(fallback)
            ready.set()
            return 'Lobby'

        async def folder():
            await release.wait()
            return 'C:/LoL'

        self.conn.getGameStatus.side_effect = status
        self.conn.getInstallFolder.side_effect = folder
        start = self.started()
        await asyncio.wait_for(ready.wait(), 20)
        self.fake._gameStatusSeq += 1
        self.fake._gameStatus = 'InProgress'
        release.set()
        await start
        self.assertEqual(announced, [])
        self.fake._MainWindow__syncUpdaterGameStatus.assert_not_called()
        self.statusChanged.assert_not_awaited()
        self.fake._MainWindow__unlockInterface.assert_called_once()

    async def test_live_event_during_the_download_wins_over_the_replay(self):
        self.aliasGate.clear()
        task = self.started()
        for _ in range(20):
            await asyncio.sleep(0)
        self.fake._gameStatusSeq += 1  # a websocket GameStart was handled meanwhile
        self.aliasGate.set()
        await task
        self.statusChanged.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
