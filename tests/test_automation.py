"""Decisions and websocket-to-HTTP checks against a stand-in LCU."""
import asyncio
import random
import unittest
from unittest import mock

from app.common.config import cfg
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
            gate = asyncio.Event()
            self.timers.append((seconds, gate))
            await gate.wait()

        self.http = mock.Mock(get=mock.AsyncMock(side_effect=get), post=post, delete=delete)
        self.enterContext(mock.patch.object(connector, 'lcuSess', self.http))
        self.enterContext(mock.patch.object(connector, 'stateSemaphore', asyncio.Semaphore(1)))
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
        for path in ac.TOPICS:
            self.assertIn('OnJsonApiEvent' + path.replace('/', '_'), self.socket.events)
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
        with mock.patch.object(ac.TaiwanSide, 'text', return_value='blue TW') as tw:
            cfg.autoSendARAMTeamSide.value = True
            self.event(ac.PHASE, 'ChampSelect')
            self.event(ac.CHAMP, CHAMP)
            self.event(ac.SESSION, SESSION)
            self.event(ac.CHAT + '/' + ROOM['id'], ROOM, 'Create')
            await self.flush()
            tw.assert_called_once_with(1)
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
