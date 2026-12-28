"""Decisions and websocket-to-HTTP checks against a stand-in LCU."""
import asyncio
import random
import unittest
from unittest import mock

import aiohttp

from app.common.config import cfg, Language
from app.common.signals import signalBus
from app.lol import automation as rules
from app.lol import automation_controller as ac
from app.lol.connector import connector, LcuWebSocket

SELF = {'puuid': 'self', 'summonerId': 101}
LEADER = {**SELF, 'isLeader': True}
LOBBY = {'members': [LEADER], 'invitations': [], 'canStartActivity': True}
SESSION = {'gameData': {'isCustomGame': False}, 'map': {'gameMode': 'ARAM'}}
SEARCH = {'searchState': 'Searching', 'isCurrentlyInQueue': True, 'timeInQueue': 22,
          'estimatedQueueTime': 20, 'lowPriorityData': {'penaltyTime': 2}, 'errors': []}
PARTY = {'eogPlayers': ['a'], 'leftPlayers': ['b'], 'readyPlayers': ['c', 'enemy']}
BALLOT = {'gameId': 99, 'honoredPlayers': [], 'votePool': {'votes': 5},
          'eligibleAllies': [{'puuid': p, 'botPlayer': p == 'bot'} for p in ('d', 'a', 'bot', 'b', 'c')],
          'eligibleOpponents': [{'puuid': p, 'botPlayer': p == 'computer'} for p in ('enemy', 'computer', 'e')]}
MESSAGE = {'type': 'chat', 'fromSummonerId': 102, 'isHistorical': False, 'body': 'hello', 'id': 'm'}
ROOM = {'type': 'championSelect', 'id': 'lol-champ-select-1@conference.local'}
CHAMP = {'benchEnabled': True, 'localPlayerCellId': 0, 'myTeam': [{'cellId': 0, 'team': 1}]}
QUEUE = '/lol-lobby/v2/lobby/matchmaking/search'
PLAY = '/lol-lobby/v2/play-again'
realSleep = asyncio.sleep


class Decisions(unittest.TestCase):
    def test_honor(self):
        self.assertTrue(rules.shouldHonor(BALLOT, None))
        for ballot in (None, {}, dict(BALLOT, gameId=0), dict(BALLOT, votePool={'votes': 0}),
                       dict(BALLOT, honoredPlayers=[{'recipientPuuid': 'd'}])):
            self.assertFalse(rules.shouldHonor(ballot, None))
        self.assertFalse(rules.shouldHonor(BALLOT, 99))
        self.assertEqual(rules.honorTargets(BALLOT, PARTY, random.sample), list('abcde'))
        two = rules.honorTargets(dict(BALLOT, votePool={'votes': 2}), PARTY, random.Random(17).sample)
        self.assertEqual(len(set(two)), 2)
        self.assertTrue(set(two) <= set('abc'))

    def test_return(self):
        for phase, delay in [('WaitingForStats', 10), ('PreEndOfGame', 3.25), ('EndOfGame', 1.575)]:
            self.assertEqual(rules.playDelay(phase, None), delay)
            self.assertIsNone(rules.playDelay(phase, BALLOT))
        for phase in ('Lobby', 'Matchmaking', 'InProgress', 'None', 'ChampSelect'):
            self.assertIsNone(rules.playDelay(phase, None))

    def test_matchmaking(self):
        def status(lobby=LOBBY, session=SESSION, me=SELF, search=None, minimum=1, ignore=False):
            return rules.activityStatus(lobby, session, me, search, minimum, ignore)
        self.assertEqual(status(), 'can-start-activity')
        self.assertEqual(status(None), 'unavailable')
        self.assertEqual(status(me={'puuid': 'another'}), 'unavailable')
        self.assertEqual(status(session={'gameData': {'isCustomGame': True}}), 'unavailable')
        self.assertEqual(status(dict(LOBBY, members=[dict(LEADER, isLeader=False)])), 'not-the-leader')
        self.assertEqual(status(dict(LOBBY, canStartActivity=False)), 'cannot-start-activity')
        self.assertEqual(status(search=SEARCH), 'cannot-start-activity')
        self.assertEqual(status(search=dict(SEARCH, errors=[{'penaltyTimeRemaining': 1}])),
                         'waiting-for-penalty-time')
        pending = dict(LOBBY, invitations=[{'state': 'Pending'}])
        self.assertEqual(status(pending), 'waiting-for-invitees')
        self.assertEqual(status(pending, ignore=True), 'can-start-activity')
        self.assertEqual(status(minimum=2), 'insufficient-members')

    def test_stop_search(self):
        for strategy in ('estimated-duration', 'fixed-duration'):
            self.assertTrue(rules.stopSearch(SEARCH, 2, strategy, 20))
            self.assertFalse(rules.stopSearch(SEARCH, 3, strategy, 20))
            for search in (None, dict(SEARCH, searchState='Found'), dict(SEARCH, isCurrentlyInQueue=False)):
                self.assertFalse(rules.stopSearch(search, 0, strategy, 20))
        self.assertFalse(rules.stopSearch(SEARCH, 0, 'never', 1))

    def test_reply(self):
        away = {'availability': 'away'}
        self.assertEqual(rules.awayReply(MESSAGE, SELF, away, 'later'), 'later')
        for me in (None, {'availability': 'chat'}, {'availability': 'offline'}):
            self.assertIsNone(rules.awayReply(MESSAGE, SELF, me, 'later'))
        for data in (None, dict(MESSAGE, fromSummonerId=101), dict(MESSAGE, type='groupchat'),
                     dict(MESSAGE, isHistorical=True), dict(MESSAGE, type='celebration')):
            self.assertIsNone(rules.awayReply(data, SELF, away, 'later'))
        self.assertIsNone(rules.awayReply(MESSAGE, None, away, 'later'))
        self.assertIsNone(rules.awayReply(MESSAGE, SELF, away, ''))

    def test_aram(self):
        self.assertEqual(rules.aramSide(SESSION, CHAMP, 'room'), 1)
        self.assertIsNone(rules.aramSide(SESSION, CHAMP, None))
        self.assertIsNone(rules.aramSide({'map': {'gameMode': 'CLASSIC'}}, CHAMP, 'room'))
        for champ in (None, dict(CHAMP, benchEnabled=False), dict(CHAMP, localPlayerCellId=1),
                      dict(CHAMP, myTeam=[{'cellId': 0, 'team': 100}])):
            self.assertIsNone(rules.aramSide(SESSION, champ, 'room'))


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.resources = {ac.PHASE: 'None', ac.SUMMONER: SELF, ac.SESSION: SESSION, ac.CHAT: [],
                          ac.ME: {'availability': 'away', 'platformId': 'NA1'},
                          '/lol-lobby/v2/party/eog-status': PARTY}
        self.posts = []
        self.deletes = []
        self.timers = []

        async def get(path, **kwargs):
            data = self.resources.get(path)
            return mock.Mock(status=404 if data is None else 200, json=mock.AsyncMock(return_value=data),
                             read=mock.AsyncMock())

        async def post(path, json, **kwargs):
            self.posts.append((path, json))
            return mock.Mock(read=mock.AsyncMock())

        async def delete(path, **kwargs):
            self.deletes.append(path)
            return mock.Mock(read=mock.AsyncMock())

        async def sleep(seconds):
            if not seconds:
                return await realSleep(0)
            gate = asyncio.Event()
            self.timers.append((seconds, gate))
            await gate.wait()

        self.http = mock.Mock(get=mock.AsyncMock(side_effect=get), post=post, delete=delete)
        self.enterContext(mock.patch.object(connector, 'lcuSess', self.http))
        self.enterContext(mock.patch.object(connector, 'stateSemaphore', asyncio.Semaphore(1)))
        self.enterContext(mock.patch.object(connector, 'semaphore', asyncio.Semaphore(1)))
        self.enterContext(mock.patch.object(connector, 'server', None))
        self.enterContext(mock.patch.object(connector, 'listener', None))
        self.enterContext(mock.patch.object(ac.asyncio, 'sleep', sleep))
        self.enterContext(mock.patch.object(LcuWebSocket, 'start', mock.AsyncMock()))
        await connector._LolClientConnector__runListener()
        self.socket = connector.listener
        self.controller = self.socket.automation
        for item in (*self.controller.settings, cfg.autoReplyText, cfg.aramVisibleToTeam, cfg.matchmakingDelay):
            self.addCleanup(setattr, item, 'value', item.value)
            item.value = item.defaultValue
        self.controller.start()
        self.addAsyncCleanup(self.controller.close)

    async def flush(self):
        for _ in range(5):
            await realSleep(0)

    def event(self, uri, data, kind='Update'):
        self.socket.matchUri({'uri': uri, 'data': data, 'eventType': kind})

    async def test_idle(self):
        self.assertNotIn('OnJsonApiEvent', self.socket.events)
        self.assertEqual(len(set(self.socket.events)), len(self.socket.events))
        self.event(ac.BALLOT, BALLOT)
        self.event(ac.PHASE, 'EndOfGame')
        self.event(ac.SEQUENCE, {'name': 'missions-celebration'})
        self.event(ac.CHAT + '/friend/messages/m', MESSAGE)
        await self.flush()
        self.http.get.assert_not_awaited()
        self.assertEqual((self.posts, self.timers, self.deletes), ([], [], []))

    async def test_ballot_on_connection_and_echo(self):
        self.resources[ac.BALLOT + '/'] = BALLOT
        cfg.autoHonor.value = True
        await self.flush()
        self.event(ac.BALLOT, BALLOT)
        await self.flush()
        self.assertEqual(self.posts, [('/lol-honor/v1/honor', {'honorType': 'HEART', 'recipientPuuid': p})
                                      for p in 'abcde'] + [('/lol-honor/v1/ballot', None)])

    async def test_ballot_closed_during_party_lookup(self):
        cfg.autoHonor.value = True
        self.event(ac.BALLOT, BALLOT, 'Create')
        self.event(ac.BALLOT, BALLOT, 'Delete')
        await self.flush()
        self.assertEqual(self.posts, [])

    async def test_play_again_and_manual_return(self):
        cfg.autoPlayAgain.value = True
        self.event(ac.PHASE, 'WaitingForStats')
        await self.flush()
        self.assertEqual(self.timers[-1][0], 10)
        self.event(ac.PHASE, 'PreEndOfGame')
        self.event(ac.SEQUENCE, {'name': 'missions-celebration'})
        await self.flush()
        self.assertEqual(self.timers[-1][0], 3.25)
        self.event(ac.BALLOT, BALLOT, 'Create')
        for _, gate in self.timers:
            gate.set()
        await self.flush()
        self.assertEqual(self.posts, [('/lol-pre-end-of-game/v1/complete/missions-celebration', None)])
        self.event(ac.BALLOT, None, 'Delete')
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        self.assertEqual(self.timers[-1][0], 1.575)
        self.timers[-1][1].set()
        await self.flush()
        self.assertEqual(self.posts[-1], (PLAY, None))
        self.event(ac.PHASE, 'Lobby')
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        await connector.playAgain()
        self.timers[-1][1].set()
        await self.flush()
        self.assertEqual(self.posts.count((PLAY, None)), 2)

    async def test_countdown_cancel_start_and_stop(self):
        self.resources.update({ac.LOBBY: LOBBY, ac.PHASE: 'Lobby',
                               ac.CHAT: [{'type': 'customGame', 'id': 'party'}]})
        cfg.matchmakingDelay.value = 1
        cfg.autoMatchmaking.value = True
        await self.flush()
        self.assertEqual(self.posts[-1][1]['body'], '[Seraphine] Auto matchmaking in 1 seconds')
        self.event(ac.LOBBY, dict(LOBBY, invitations=[{'state': 'Pending'}]))
        self.timers[-1][1].set()
        await self.flush()
        self.assertIn('waiting for invitees', self.posts[-1][1]['body'])
        self.assertNotIn((QUEUE, None), self.posts)
        self.event(ac.LOBBY, LOBBY)
        await self.flush()
        self.timers[-1][1].set()
        await self.flush()
        self.assertEqual(self.posts.count((QUEUE, None)), 1)
        cfg.rematchStrategy.value = 'estimated-duration'
        self.event(ac.SEARCH, dict(SEARCH, timeInQueue=21))
        await self.flush()
        self.assertFalse(self.deletes)
        self.event(ac.SEARCH, dict(SEARCH, lowPriorityData={'penaltyTime': 0}))
        self.event(ac.SEARCH, SEARCH)
        await self.flush()
        self.assertEqual(self.deletes, [QUEUE])

    async def test_turning_off_cancels_tasks(self):
        cfg.autoPlayAgain.value = True
        cfg.autoMatchmaking.value = True
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        cfg.autoPlayAgain.value = False
        self.event(ac.LOBBY, LOBBY)
        self.event(ac.PHASE, 'Lobby')
        await self.flush()
        cfg.autoMatchmaking.value = False
        self.assertEqual(len(self.timers), 2)
        for _, gate in self.timers:
            gate.set()
        await self.flush()
        self.assertEqual(self.posts, [])

    async def test_chat_reply_once_while_away(self):
        cfg.autoReply.value = True
        cfg.autoReplyText.value = 'later'
        await self.flush()
        path = ac.CHAT + '/friend%40chat/messages/'
        self.event(path + 'm', MESSAGE, 'Create')
        self.event(path + 'm', MESSAGE)
        self.event(path + 'n', dict(MESSAGE, fromSummonerId=101))
        await self.flush()
        self.event(ac.ME, {'availability': 'chat'})
        self.event(path + 'o', MESSAGE)
        await self.flush()
        self.assertEqual(self.posts, [(ac.CHAT + '/friend%40chat/messages',
                                       {'body': 'later', 'fromPid': '', 'fromSummonerId': 0,
                                        'id': 'friend@chat', 'isHistorical': False, 'timestamp': '', 'type': 'chat'})])

    async def test_late_aram_room_and_visibility(self):
        cfg.autoSendARAMTeamSide.value = True
        self.event(ac.PHASE, 'ChampSelect')
        self.event(ac.CHAMP, CHAMP)
        await self.flush()
        self.assertFalse(self.posts)
        for team, side in [(1, '🟦blue (↙️ left bottom)'), (2, '🟥red (↗️ right top)')]:
            for visible in (False, True):
                cfg.aramVisibleToTeam.value = visible
                room = dict(ROOM, id=ROOM['id'] + str(len(self.posts)))
                self.event(ac.SESSION, {'map': {'gameMode': 'ARAM' if team == 1 else 'KIWI'}})
                self.event(ac.CHAMP, dict(CHAMP, myTeam=[{'cellId': 0, 'team': team}]))
                self.event(ac.CHAT + '/' + room['id'], room, 'Create')
                self.event(ac.CHAT + '/' + room['id'], room)
                await self.flush()
                body = self.posts[-1][1]
                self.assertEqual(body['type'], 'chat' if visible else 'celebration')
                self.assertEqual(body['body'], ('' if visible else '[Seraphine] ') + 'Your team is in ' + side)
        self.assertEqual(len(self.posts), 4)

    async def test_blocked_request_slot_rechecks_phase_availability_and_ballot(self):
        cfg.autoHonor.value = True
        cfg.autoReply.value = True
        cfg.autoReplyText.value = 'later'
        cfg.autoMatchmaking.value = True
        cfg.matchmakingDelay.value = 0
        await self.flush()
        async with connector.stateSemaphore:
            self.event(ac.BALLOT, BALLOT)
            self.event(ac.LOBBY, LOBBY)
            self.event(ac.PHASE, 'Lobby')
            self.event(ac.CHAT + '/friend/messages/m', MESSAGE, 'Create')
            await self.flush()
            self.event(ac.PHASE, 'ChampSelect')
            self.event(ac.ME, {'availability': 'chat'})
            self.event(ac.BALLOT, dict(BALLOT, votePool={'votes': 0},
                                       honoredPlayers=[{'honorType': 'HEART', 'recipientPuuid': 'a'}]))
        await self.flush()
        self.assertFalse(self.posts)

    async def test_manual_vote_before_honor_post(self):
        cfg.autoHonor.value = True
        await self.flush()
        with mock.patch.object(connector, 'getEogStatus', mock.AsyncMock(return_value=PARTY)):
            async with connector.stateSemaphore:
                self.event(ac.BALLOT, BALLOT)
                await self.flush()
                self.event(ac.BALLOT, dict(BALLOT, honoredPlayers=[{'honorType': 'HEART', 'recipientPuuid': 'a'}]))
            await self.flush()
        self.assertFalse(self.posts)

    async def test_recent_room_wins_over_late_snapshot(self):
        self.resources[ac.CHAT] = [dict(ROOM, id='lol-champ-select-old')]
        self.resources[ac.ME] = {'platformId': 'TW2'}
        self.addCleanup(setattr, cfg.language, 'value', cfg.language.value)
        cfg.language.value = Language.CHINESE_SIMPLIFIED
        cfg.autoSendARAMTeamSide.value = True
        self.event(ac.PHASE, 'ChampSelect')
        self.event(ac.CHAMP, CHAMP)
        self.event(ac.SESSION, SESSION)
        self.event(ac.CHAT + '/' + ROOM['id'], ROOM, 'Create')
        await self.flush()
        self.assertEqual(self.posts[0][1]['body'], '[Seraphine] 本局遊戲你的隊伍位於 🟦藍色方 (↙️ 左下側)')
        self.assertEqual([data['id'] for path, data in self.posts], [ROOM['id']])

    async def test_disconnect_abandons_timer(self):
        cfg.autoPlayAgain.value = True
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        await self.controller.close()
        self.timers[-1][1].set()
        await self.flush()
        self.assertFalse(self.posts)
        self.assertFalse(self.controller.tasks)
        self.controller.start()

    async def test_one_reply_per_conversation_per_away_period(self):
        cfg.autoReply.value = True
        cfg.autoReplyText.value = 'later'
        await self.flush()
        path = ac.CHAT + '/a/messages/'
        self.event(path + '1', MESSAGE)
        self.event(path + '2', MESSAGE)
        self.event(ac.CHAT + '/b/messages/1', MESSAGE)
        await self.flush()
        self.event(ac.ME, {'availability': 'away'})
        self.event(path + '3', MESSAGE)
        await self.flush()
        self.assertCountEqual([data['id'] for _, data in self.posts], ['a', 'b'])
        self.event(ac.ME, {'availability': 'chat'})
        self.event(ac.ME, {'availability': 'away'})
        self.event(path + '1', MESSAGE)
        await self.flush()
        self.assertEqual(len(self.posts), 2)
        self.event(path + '4', MESSAGE)
        await self.flush()
        self.assertEqual([data['id'] for _, data in self.posts][-1], 'a')
        self.assertEqual(len(self.posts), 3)

    async def test_message_history_bounded_and_failure_retryable(self):
        cfg.autoReply.value = True
        cfg.autoReplyText.value = 'later'
        await self.flush()
        path = ac.CHAT + '/a/messages/'
        with mock.patch.object(self.http, 'post', side_effect=ConnectionRefusedError):
            self.event(path + 'first', MESSAGE)
            await self.flush()
        self.event(path + 'first', MESSAGE)
        await self.flush()
        self.assertEqual(len(self.posts), 1)
        for i in range(300):
            self.event(ac.ME, {'availability': 'chat'})
            self.event(ac.ME, {'availability': 'away'})
            self.event(path + str(i), MESSAGE)
            await self.flush()
        self.assertEqual(len(self.posts), 301)
        self.assertLessEqual(len(self.controller.replied), 256)

    async def test_manual_retry_and_error_reporting_auto_single_attempt(self):
        errors = []
        def record(name, error):
            errors.append((name, type(error)))
        signalBus.lcuApiExceptionRaised.connect(record)
        self.addCleanup(signalBus.lcuApiExceptionRaised.disconnect, record)
        response = mock.Mock(read=mock.AsyncMock(return_value=b'ok'))
        with mock.patch.object(self.http, 'post', side_effect=[ConnectionRefusedError(), response]) as post:
            self.assertEqual(await connector.playAgain(), b'ok')
            self.assertEqual(post.await_count, 2)
        self.assertFalse(errors)
        cfg.autoPlayAgain.value = True
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        with mock.patch.object(self.http, 'post', side_effect=ConnectionRefusedError) as post:
            with self.assertRaises(ConnectionRefusedError):
                await connector.playAgain()
            self.assertEqual(post.await_count, 5)
            self.timers[-1][1].set()
            await self.flush()
            self.assertEqual(post.await_count, 6)
        self.assertEqual(errors, [('playAgain', ConnectionRefusedError)])

    async def test_ballot_snapshot_recovers_after_timeout(self):
        get = self.http.get.side_effect
        attempts = []
        async def flaky(path, **kwargs):
            if path == ac.BALLOT + '/':
                attempts.append(path)
                if len(attempts) == 1:
                    raise TimeoutError()
            return await get(path, **kwargs)
        self.http.get.side_effect = flaky
        self.resources[ac.PHASE] = 'EndOfGame'
        cfg.autoPlayAgain.value = True
        await self.flush()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(self.timers[-1][0], 1.575)

    async def test_persistent_snapshot_error_reported_and_refreshed(self):
        get = self.http.get.side_effect
        attempts = []
        async def failing(path, **kwargs):
            if path == ac.SEARCH:
                attempts.append(path)
                raise TimeoutError('private')
            return await get(path, **kwargs)
        self.http.get.side_effect = failing
        self.resources[ac.LOBBY] = LOBBY
        with mock.patch.object(ac.logger, 'error') as log:
            cfg.autoMatchmaking.value = True
            await self.flush()
            self.assertEqual(len(attempts), 3)
            self.assertNotIn(ac.SEARCH, self.controller.snapshots)
            self.assertIn('TimeoutError', str(log.call_args))
            self.assertNotIn('private', str(log.call_args))
        self.http.get.side_effect = get
        self.event(ac.PHASE, 'Lobby')
        await self.flush()
        self.assertIn(ac.SEARCH, self.controller.state)
        self.assertTrue(self.timers)

    async def test_honor_retries_lookup_but_never_replays_submitted_vote(self):
        cfg.autoHonor.value = True
        await self.flush()
        with mock.patch.object(connector, 'getEogStatus', side_effect=[TimeoutError(), PARTY]) as lookup:
            self.event(ac.BALLOT, BALLOT)
            self.event(ac.BALLOT, BALLOT)
            await self.flush()
            self.assertEqual(lookup.await_count, 1)
            self.assertFalse(self.posts)
            self.event(ac.BALLOT, BALLOT)
            await self.flush()
            self.assertEqual(lookup.await_count, 2)
            self.assertEqual(len(self.posts), 6)
        with mock.patch.object(self.http, 'post', side_effect=TimeoutError) as post:
            for _ in range(2):
                self.event(ac.BALLOT, dict(BALLOT, gameId=100))
                await self.flush()
            self.assertEqual(post.await_count, 1)

    async def test_failed_stop_retries_on_next_search_only(self):
        cfg.autoMatchmaking.value = True
        cfg.rematchStrategy.value = 'fixed-duration'
        await self.flush()
        with mock.patch.object(connector, 'cancelSearch', side_effect=[TimeoutError(), None]) as cancel:
            self.event(ac.SEARCH, SEARCH)
            self.event(ac.SEARCH, SEARCH)
            await self.flush()
            self.assertEqual(cancel.await_count, 1)
            self.event(ac.LOBBY, LOBBY)
            await self.flush()
            self.assertEqual(cancel.await_count, 1)
            for elapsed in (23, 24, 25):
                self.event(ac.SEARCH, dict(SEARCH, timeInQueue=elapsed))
                await self.flush()
            self.assertEqual(cancel.await_count, 2)

    def partyLobby(self, delay):
        self.resources.update({ac.LOBBY: LOBBY, ac.PHASE: 'Lobby',
                               ac.CHAT: [{'type': 'customGame', 'id': 'party'}]})
        cfg.matchmakingDelay.value = delay
        cfg.autoMatchmaking.value = True

    async def test_queue_event_before_start_response_is_not_cancellation(self):
        post = self.http.post
        async def start(path, **kwargs):
            if path == QUEUE:
                self.event(ac.SEARCH, SEARCH)
                await realSleep(0)
            return await post(path, **kwargs)
        self.http.post = start
        self.partyLobby(0)
        await self.flush()
        self.assertEqual(self.posts, [(QUEUE, None)])

    async def test_queued_side_replaced_when_visibility_changes(self):
        cfg.autoSendARAMTeamSide.value = True
        await self.flush()
        async with connector.stateSemaphore:
            self.event(ac.PHASE, 'ChampSelect')
            self.event(ac.CHAMP, CHAMP)
            self.event(ac.CHAT + '/' + ROOM['id'], ROOM)
            await self.flush()
            cfg.aramVisibleToTeam.value = True
        await self.flush()
        self.event(ac.CHAMP, CHAMP)
        await self.flush()
        self.assertEqual([data['type'] for _, data in self.posts], ['chat'])

    async def test_failed_side_can_retry_on_new_update(self):
        cfg.autoSendARAMTeamSide.value = True
        await self.flush()
        self.event(ac.PHASE, 'ChampSelect')
        self.event(ac.CHAMP, CHAMP)
        with mock.patch.object(self.http, 'post', side_effect=ConnectionRefusedError):
            self.event(ac.CHAT + '/' + ROOM['id'], ROOM)
            await self.flush()
        self.event(ac.CHAMP, CHAMP)
        await self.flush()
        self.assertEqual(len(self.posts), 1)

    async def test_stale_countdown_notices_do_not_escape(self):
        self.partyLobby(2)
        self.resources[ac.PHASE] = 'None'
        await self.flush()
        async with connector.stateSemaphore:
            self.event(ac.PHASE, 'Lobby')
            await self.flush()
            self.timers[-1][1].set()
            await self.flush()
            cfg.autoMatchmaking.value = False
        await self.flush()
        self.assertFalse(any('matchmaking in' in data['body'] for _, data in self.posts))

    async def test_mission_expiry_retry_and_duplicate(self):
        cfg.autoPlayAgain.value = True
        await self.flush()
        mission = {'name': 'missions-celebration'}
        self.event(ac.PHASE, 'PreEndOfGame')
        async with connector.stateSemaphore:
            self.event(ac.SEQUENCE, mission)
            await self.flush()
            self.event(ac.SEQUENCE, None, 'Delete')
            self.event(ac.PHASE, 'Lobby')
        await self.flush()
        self.assertFalse(self.posts)
        self.event(ac.PHASE, 'PreEndOfGame')
        with mock.patch.object(self.http, 'post', side_effect=TimeoutError):
            self.event(ac.SEQUENCE, mission)
            await self.flush()
        self.event(ac.SEQUENCE, mission)
        self.event(ac.SEQUENCE, mission)
        await self.flush()
        self.event(ac.SEQUENCE, mission)
        await self.flush()
        self.assertEqual(len(self.posts), 1)

    async def test_tw2_red_literal_only_in_chinese(self):
        self.addCleanup(setattr, cfg.language, 'value', cfg.language.value)
        connector.server = 'TW2'
        cfg.language.value = Language.CHINESE_SIMPLIFIED
        self.assertEqual(self.controller._sideText(2), '本局遊戲你的隊伍位於 🟥紅色方 (↗️ 右上側)')
        cfg.language.value = Language.ENGLISH
        self.assertEqual(self.controller._sideText(2), 'Your team is in 🟥red (↗️ right top)')

    async def test_superseded_countdown_tick_is_dropped_before_start(self):
        self.partyLobby(2)
        self.resources[ac.PHASE] = 'None'
        await self.flush()
        async with connector.stateSemaphore:
            self.event(ac.PHASE, 'Lobby')
            await self.flush()
            self.timers[-1][1].set()
            await self.flush()
        await self.flush()
        self.assertEqual([data['body'] for _, data in self.posts], ['[Seraphine] Auto matchmaking in 1 seconds'])

    async def test_queued_notices_expire_with_party_room(self):
        self.partyLobby(1)
        self.resources[ac.PHASE] = 'None'
        await self.flush()
        async with connector.stateSemaphore:
            self.event(ac.PHASE, 'Lobby')
            await self.flush()
            self.event(ac.CHAT + '/party', None, 'Delete')
        await self.flush()
        self.assertFalse(self.posts)

    async def test_phase_change_alone_invalidates_queued_mission(self):
        cfg.autoPlayAgain.value = True
        await self.flush()
        async with connector.stateSemaphore:
            self.event(ac.PHASE, 'PreEndOfGame')
            self.event(ac.SEQUENCE, {'name': 'missions-celebration'})
            await self.flush()
            self.event(ac.PHASE, 'Lobby')
        await self.flush()
        self.assertFalse(self.posts)

    async def test_reply_text_change_after_dispatch_cannot_send_twice(self):
        cfg.autoReply.value = True
        cfg.autoReplyText.value = 'later'
        await self.flush()
        sent = []
        finish = asyncio.Event()
        async def hold(path, json, **kwargs):
            sent.append(json['body'])
            await finish.wait()
            return mock.Mock(read=mock.AsyncMock())
        self.http.post = hold
        path = ac.CHAT + '/a/messages/'
        self.event(path + 'first', MESSAGE)
        await self.flush()
        cfg.autoReplyText.value = 'away'
        self.event(path + 'next', MESSAGE)
        await self.flush()
        finish.set()
        await self.flush()
        self.assertEqual(sent, ['later'])

    async def test_manual_return_while_automatic_timer_expires(self):
        cfg.autoPlayAgain.value = True
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        finish = asyncio.Event()
        async def hold(path, **kwargs):
            await finish.wait()
            return mock.Mock(read=mock.AsyncMock())
        self.http.post = mock.AsyncMock(side_effect=hold)
        manual = asyncio.create_task(connector.playAgain())
        await self.flush()
        self.timers[-1][1].set()
        await self.flush()
        finish.set()
        await manual
        await self.flush()
        self.assertEqual(self.http.post.await_count, 1)

    async def test_leaving_lobby_drops_queued_party_messages(self):
        self.partyLobby(1)
        self.resources[ac.PHASE] = 'None'
        await self.flush()
        async with connector.stateSemaphore:
            self.event(ac.PHASE, 'Lobby')
            await self.flush()
            self.event(ac.PHASE, 'ChampSelect')
        await self.flush()
        self.assertFalse(self.posts)

    async def test_manual_return_joins_automatic_post_already_in_flight(self):
        cfg.autoPlayAgain.value = True
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        finish = asyncio.Event()
        async def hold(path, **kwargs):
            await finish.wait()
            return mock.Mock(read=mock.AsyncMock(return_value=b'ok'))
        self.http.post = mock.AsyncMock(side_effect=hold)
        self.timers[-1][1].set()
        await self.flush()
        manual = asyncio.create_task(connector.playAgain())
        await self.flush()
        finish.set()
        self.assertEqual(await manual, b'ok')
        self.assertEqual(self.http.post.await_count, 1)

    def captureErrors(self):
        errors = []

        def record(api, error):
            errors.append((api, error))

        signalBus.lcuApiExceptionRaised.connect(record)
        self.addCleanup(signalBus.lcuApiExceptionRaised.disconnect, record)
        return errors

    async def test_side_retries_explicit_http_rejection_on_champ_update(self):
        cfg.autoSendARAMTeamSide.value = True
        cfg.aramVisibleToTeam.value = True
        await self.flush()
        self.event(ac.PHASE, 'ChampSelect')
        self.event(ac.CHAMP, CHAMP)
        for status in (404, 429):
            with self.subTest(status=status):
                room = dict(ROOM, id=f'lol-champ-select-{status}@conference.local')
                rejected = mock.Mock(status=status)
                rejected.raise_for_status.side_effect = aiohttp.ClientResponseError(mock.Mock(), (), status=status)
                accepted = mock.Mock(status=200, read=mock.AsyncMock(return_value=b'ok'))
                with mock.patch.object(self.http, 'post', side_effect=[rejected, accepted]) as post:
                    self.event(ac.CHAT + '/' + room['id'], room, 'Create')
                    await self.flush()
                    post.assert_awaited_once()
                    rejected.raise_for_status.assert_called_once()
                    self.event(ac.CHAMP, CHAMP)
                    await self.flush()
                    accepted.read.assert_awaited_once()
                    self.event(ac.CHAMP, CHAMP)
                    await self.flush()
                    self.assertEqual(post.await_count, 2)
                    self.assertEqual(post.await_args_list[0], post.await_args_list[1])

    async def test_side_accepted_before_broken_response_body(self):
        cfg.autoSendARAMTeamSide.value = True
        cfg.aramVisibleToTeam.value = True
        await self.flush()
        self.event(ac.PHASE, 'ChampSelect')
        self.event(ac.CHAMP, CHAMP)
        response = mock.Mock(status=200, read=mock.AsyncMock(side_effect=aiohttp.ClientPayloadError))
        with mock.patch.object(self.http, 'post', return_value=response) as post:
            self.event(ac.CHAT + '/' + ROOM['id'], ROOM, 'Create')
            await self.flush()
            for _ in range(3):
                self.event(ac.CHAMP, CHAMP)
                await self.flush()
            self.assertEqual(post.await_count, 1)
            self.assertEqual(post.await_args.kwargs['json']['type'], 'chat')

    async def test_side_ambiguous_timeout_does_not_replay(self):
        cfg.autoSendARAMTeamSide.value = True
        await self.flush()
        self.event(ac.PHASE, 'ChampSelect')
        self.event(ac.CHAMP, CHAMP)
        with mock.patch.object(self.http, 'post', side_effect=TimeoutError) as post:
            self.event(ac.CHAT + '/' + ROOM['id'], ROOM)
            await self.flush()
            self.event(ac.CHAMP, CHAMP)
            await self.flush()
            self.assertEqual(post.await_count, 1)

    async def test_manual_http_failure_preserves_return_timer(self):
        errors = self.captureErrors()
        cfg.autoPlayAgain.value = True
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        failure = aiohttp.ClientResponseError(mock.Mock(), (), status=503)
        response = mock.Mock(status=503, read=mock.AsyncMock(return_value=b'error'))
        response.raise_for_status.side_effect = failure
        with mock.patch.object(self.http, 'post', return_value=response) as post:
            with self.assertRaises(aiohttp.ClientResponseError):
                await connector.playAgain()
            self.assertEqual(post.await_count, 5)
        self.assertEqual(errors, [('playAgain', failure)])
        self.timers[-1][1].set()
        await self.flush()
        self.assertEqual(self.posts, [(PLAY, None)])

    async def test_failed_pre_end_return_preserves_end_of_game_attempt(self):
        cfg.autoPlayAgain.value = True
        self.event(ac.PHASE, 'PreEndOfGame')
        await self.flush()
        release = asyncio.Event()
        post = self.http.post
        attempts = []

        async def refuseFirst(path, **kwargs):
            attempts.append((path, self.controller.state[ac.PHASE]))
            if len(attempts) == 1:
                await release.wait()
                raise ConnectionRefusedError()
            return await post(path, **kwargs)

        self.http.post = refuseFirst
        self.timers[-1][1].set()
        await self.flush()
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        self.assertEqual(attempts, [(PLAY, 'PreEndOfGame')])
        release.set()
        await self.flush()
        self.assertEqual([delay for delay, _ in self.timers], [3.25, 1.575])
        self.timers[-1][1].set()
        await self.flush()
        self.assertEqual(attempts, [(PLAY, 'PreEndOfGame'), (PLAY, 'EndOfGame')])
        self.assertEqual(self.posts, [(PLAY, None)])

    async def test_successful_pre_end_return_suppresses_waiting_end_of_game_attempt(self):
        cfg.autoPlayAgain.value = True
        self.event(ac.PHASE, 'PreEndOfGame')
        await self.flush()
        release = asyncio.Event()

        async def held(path, **kwargs):
            await release.wait()
            return mock.Mock(read=mock.AsyncMock(return_value=b'ok'))

        self.http.post = mock.AsyncMock(side_effect=held)
        self.timers[-1][1].set()
        await self.flush()
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        self.timers[-1][1].set()
        await self.flush()
        self.http.post.assert_awaited_once()
        release.set()
        await self.flush()
        self.http.post.assert_awaited_once()

    async def test_lobby_before_automatic_response_does_not_repost(self):
        cfg.autoPlayAgain.value = True
        self.event(ac.PHASE, 'EndOfGame')
        await self.flush()
        release = asyncio.Event()

        async def held(path, **kwargs):
            self.posts.append((path, self.controller.state[ac.PHASE]))
            await release.wait()
            return mock.Mock(read=mock.AsyncMock(return_value=b'ok'))

        self.http.post = held
        self.timers[-1][1].set()
        await self.flush()
        manual = asyncio.create_task(connector.playAgain())
        await self.flush()
        self.event(ac.PHASE, 'Lobby')
        await self.flush()
        release.set()
        await asyncio.wait_for(manual, 20)
        self.assertEqual(self.posts, [(PLAY, 'EndOfGame')])

    async def test_refused_reply_allows_next_message_in_same_room(self):
        cfg.autoReply.value = True
        cfg.autoReplyText.value = 'later'
        await self.flush()
        path = ac.CHAT + '/friend/messages/'
        with mock.patch.object(self.http, 'post', side_effect=ConnectionRefusedError) as post:
            self.event(path + '1', MESSAGE, 'Create')
            await self.flush()
            post.assert_awaited_once()
        for index in ('2', '3'):
            self.event(path + index, dict(MESSAGE, id=index), 'Create')
            await self.flush()
        self.assertEqual([body['id'] for _, body in self.posts], ['friend'])

    async def test_first_vote_refused_can_retry(self):
        cfg.autoHonor.value = True
        await self.flush()
        refusal = aiohttp.ClientConnectorError(mock.Mock(), ConnectionRefusedError())
        with mock.patch.object(self.http, 'post', side_effect=refusal) as post:
            self.event(ac.BALLOT, BALLOT)
            await self.flush()
            post.assert_awaited_once()
            self.assertEqual(post.await_args.args[0], '/lol-honor/v1/honor')
        self.event(ac.BALLOT, BALLOT)
        await self.flush()
        self.assertEqual([body['recipientPuuid'] for _, body in self.posts if body], list('abcde'))
        self.assertEqual(self.posts[-1], ('/lol-honor/v1/ballot', None))

    async def test_later_vote_refusal_cannot_replay_first_vote(self):
        cfg.autoHonor.value = True
        await self.flush()
        accepted = mock.Mock(status=200, read=mock.AsyncMock())
        with mock.patch.object(self.http, 'post', side_effect=[accepted, ConnectionRefusedError()]) as post:
            self.event(ac.BALLOT, BALLOT)
            await self.flush()
            self.assertEqual(post.await_count, 2)
        self.event(ac.BALLOT, BALLOT)
        await self.flush()
        self.assertFalse(self.posts)

    async def test_search_refusal_notifies_and_retries_on_fresh_lobby(self):
        errors = self.captureErrors()
        failure = ConnectionRefusedError()
        with mock.patch.object(self.http, 'post', side_effect=failure) as post:
            self.partyLobby(0)
            await self.flush()
            self.event(ac.SESSION, SESSION)
            await self.flush()
            post.assert_awaited_once()
            self.assertEqual(post.await_args.args[0], QUEUE)
        self.assertEqual(errors, [('startSearch', failure)])
        for _ in range(3):
            self.event(ac.LOBBY, LOBBY)
            await self.flush()
        self.assertEqual(self.posts, [(QUEUE, None)])

    async def test_search_timeout_notifies_without_replaying(self):
        errors = self.captureErrors()
        failure = TimeoutError()
        with mock.patch.object(self.http, 'post', side_effect=failure) as post:
            self.partyLobby(0)
            await self.flush()
            self.event(ac.LOBBY, LOBBY)
            await self.flush()
            post.assert_awaited_once()
        self.assertEqual(errors, [('startSearch', failure)])

    async def test_mission_before_first_phase_snapshot(self):
        self.resources[ac.PHASE] = 'PreEndOfGame'
        get = self.http.get.side_effect
        started, release = asyncio.Event(), asyncio.Event()

        async def delayedPhase(path, **kwargs):
            if path == ac.PHASE:
                started.set()
                await release.wait()
            return await get(path, **kwargs)

        self.http.get.side_effect = delayedPhase
        cfg.autoPlayAgain.value = True
        await asyncio.wait_for(started.wait(), 20)
        self.event(ac.SEQUENCE, {'name': 'missions-celebration'})
        await self.flush()
        self.assertFalse(self.posts)
        release.set()
        await self.flush()
        self.assertEqual(self.posts, [('/lol-pre-end-of-game/v1/complete/missions-celebration', None)])

    async def test_deleted_conversation_drops_only_its_queued_reply(self):
        cfg.autoReply.value = True
        cfg.autoReplyText.value = 'later'
        await self.flush()
        async with connector.stateSemaphore:
            for room in ('old%40chat', 'other'):
                self.event(ac.CHAT + '/' + room + '/messages/m', MESSAGE, 'Create')
            await self.flush()
            self.event(ac.CHAT + '/old%40chat', None, 'Delete')
        await self.flush()
        self.assertEqual([body['id'] for _, body in self.posts], ['other'])

    async def test_replacement_party_gets_full_countdown(self):
        self.resources.update({ac.PHASE: 'Lobby', ac.LOBBY: dict(LOBBY, partyId='A')})
        cfg.matchmakingDelay.value = 2
        cfg.autoMatchmaking.value = True
        await self.flush()
        self.timers[-1][1].set()
        await self.flush()
        async with connector.stateSemaphore:
            self.timers[-1][1].set()
            await self.flush()
            self.event(ac.LOBBY, dict(LOBBY, partyId='B'))
        await self.flush()
        self.assertFalse(self.posts)
        self.assertEqual(len(self.timers), 3)
        self.timers[-1][1].set()
        await self.flush()
        self.event(ac.LOBBY, dict(LOBBY, partyId='B'))
        self.assertFalse(self.posts)
        self.timers[-1][1].set()
        await self.flush()
        self.assertEqual(self.posts, [(QUEUE, None)])
