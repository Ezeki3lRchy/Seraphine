"""One automation session per LCU websocket. No work survives a disconnect.

Ported from League Akari (MIT, Copyright (c) 2026 Hanxven)
"""

import asyncio
import random
import re
from collections import deque
from urllib.parse import unquote

import aiohttp
from PySide6.QtCore import QObject

from app.common.config import cfg, isChineseText
from app.common.logger import logger
from app.common.signals import signalBus
from app.lol import automation

PHASE = '/lol-gameflow/v1/gameflow-phase'
SESSION = '/lol-gameflow/v1/session'
CHAMP = '/lol-champ-select/v1/session'
BALLOT = '/lol-honor-v2/v1/ballot'
SEQUENCE = '/lol-pre-end-of-game/v1/currentSequenceEvent'
LOBBY = '/lol-lobby/v2/lobby'
SEARCH = '/lol-matchmaking/v1/search'
SUMMONER = '/lol-summoner/v1/current-summoner'
ME = '/lol-chat/v1/me'
CHAT = '/lol-chat/v1/conversations'
TOPICS = (PHASE, SESSION, CHAMP, BALLOT, SEQUENCE, LOBBY, SEARCH, SUMMONER, ME, CHAT)
MESSAGE = re.compile(CHAT + r'/([^/]+)/messages/([^/]+)')
ROOM = re.compile(CHAT + r'/([^/]+)')


class AutomationController(QObject):
    def __init__(self, client):
        super().__init__()
        self.client = client
        self.state = {}
        self.active = set()
        self.tasks = {}
        self.snapshots = {}
        self.rooms = {}
        self.deletedRooms = set()
        self.replied = deque(maxlen=256)
        self.awayRooms = set()
        self.pending = {}
        self.mission = None
        self.missionDone = False
        self.countdown = None
        self.submittedGame = None
        self.sentRoom = None
        self.honoredGame = None
        self.returnLock = asyncio.Lock()
        self.playKey = None
        self.playTask = None
        self.returning = None
        self.status = None
        self.partyId = None
        self.retrySearch = False
        self.searchAttempt = None
        self.searchTask = None
        self.penalty = 0
        self.stopped = False
        self.stopOptions = None
        self.settings = (cfg.autoHonor, cfg.autoPlayAgain, cfg.autoMatchmaking,
                         cfg.matchmakingMinimumMembers, cfg.matchmakingIgnoreInvitees,
                         cfg.rematchStrategy, cfg.rematchFixedDuration, cfg.autoReply,
                         cfg.autoReplyText, cfg.autoSendARAMTeamSide, cfg.aramVisibleToTeam)

    def start(self):
        for setting in self.settings:
            setting.valueChanged.connect(self.configure)
        self.configure()

    async def close(self):
        for setting in self.settings:
            setting.valueChanged.disconnect(self.configure)
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def _spawn(self, coro, valid=None):
        task = asyncio.create_task(coro)
        self.tasks[task] = valid
        task.add_done_callback(self._finished)
        return task

    def _once(self, key, operation, valid):
        """Coalesce duplicate events while pending. Only the operation records success."""
        previous = self.pending.get(key)
        if previous and not previous.done() and not previous.cancelling():
            return
        task = self._spawn(operation(), valid)
        self.pending[key] = task

        def release(done):
            if self.pending.get(key) is done:
                del self.pending[key]

        task.add_done_callback(release)

    def _finished(self, task):
        del self.tasks[task]
        if not task.cancelled() and (error := task.exception()):
            logger.warning(f"Automation request failed: {type(error).__name__}", "Automation")

    def configure(self):
        needed = set()
        if cfg.autoHonor.value or cfg.autoPlayAgain.value:
            needed.add(BALLOT)
        if cfg.autoPlayAgain.value:
            needed.add(PHASE)
        if cfg.autoMatchmaking.value:
            needed.update((LOBBY, SUMMONER, SESSION, SEARCH, CHAT, PHASE))
        if cfg.rematchStrategy.value != 'never':
            needed.add(SEARCH)
        if cfg.autoReply.value:
            needed.update((ME, SUMMONER))
        if cfg.autoSendARAMTeamSide.value:
            needed.update((SESSION, CHAMP, CHAT, ME, PHASE))
        for uri in self.active - needed:
            self.state.pop(uri, None)
            if uri in self.snapshots:
                self.snapshots.pop(uri).cancel()
        self.active = needed
        self._refreshMissing()
        self._evaluate()
        if CHAT not in needed:
            self.rooms.clear()
            self.deletedRooms.clear()

    def _refreshMissing(self):
        for uri in self.active - self.state.keys() - self.snapshots.keys():
            self.snapshots[uri] = self._spawn(self._load(uri))

    async def _load(self, uri):
        try:
            for attempt in range(3):
                try:
                    data = await self.client.automationSnapshot(uri)
                    break
                except (aiohttp.ClientError, OSError) as error:
                    if attempt == 2:
                        logger.error(f"Automation snapshot failed: {type(error).__name__}", "Automation")
                        signalBus.lcuApiExceptionRaised.emit(uri, error)
                        return
                    await asyncio.sleep(0)
            # A websocket event can supersede a slow initial GET.
            if self.snapshots.get(uri) is not asyncio.current_task():
                return
        finally:
            if self.snapshots.get(uri) is asyncio.current_task():
                del self.snapshots[uri]
        if uri == CHAT:
            self.state[CHAT] = True
            for room in data or ():
                if room['type'] not in self.rooms and room['id'] not in self.deletedRooms:
                    self._room(room)
            self.deletedRooms.clear()
        else:
            self._update(uri, data)
        self._evaluate(searchChanged=uri == SEARCH)

    def onEvent(self, event):
        """Run in receive order, before any slower UI callbacks. Never log chat payloads."""
        uri = event['uri']
        data = None if event['eventType'] == 'Delete' else event['data']
        if uri == ME and uri not in self.active:
            # A user can turn replies off and back on within one away period.
            if not data or data.get('availability') != 'away':
                self.awayRooms = set()
        elif uri == PHASE and uri not in self.active:
            self._refreshMissing()
        elif uri == SEQUENCE:
            name = data and data.get('name')
            if name != self.mission:
                self.mission = name
                self.missionDone = False
            self._cancelStale()
            if cfg.autoPlayAgain.value and name == 'missions-celebration' and not self.missionDone:
                self._once(SEQUENCE, self._completeMission,
                           lambda: cfg.autoPlayAgain.value and self.mission == name)
        elif uri in self.active and uri != CHAT:
            if uri in self.snapshots:
                self.snapshots.pop(uri).cancel()
            self._update(uri, data)
            if uri in (PHASE, LOBBY):
                self._refreshMissing()
            self._evaluate(searchChanged=uri == SEARCH, lobbyChanged=uri == LOBBY)
        elif cfg.autoReply.value and (match := MESSAGE.fullmatch(uri)):
            key = tuple(map(unquote, match.groups()))
            room = key[0]
            if room not in self.awayRooms and key not in self.replied:
                reply = self._reply(data)
                if reply:
                    self._once(('reply', room), lambda: self._sendReply(key, reply),
                               lambda: self._reply(data) == reply)
        elif (CHAT in self.active or cfg.autoReply.value) and (match := ROOM.fullmatch(uri)):
            roomId = unquote(match[1])
            if event['eventType'] == 'Delete':
                replyTask = self.pending.get(('reply', roomId))
                if replyTask:
                    replyTask.cancel()
            if CHAT in self.active:
                if data:
                    self._room(data)
                else:
                    if CHAT in self.snapshots:
                        self.deletedRooms.add(roomId)
                    for kind, room in list(self.rooms.items()):
                        if room == roomId:
                            del self.rooms[kind]
                self._evaluate()

    async def _completeMission(self):
        await self.client.completeMissions()
        self.missionDone = True

    async def _sendReply(self, key, text):
        def submitted():
            # A change of text after dispatch cannot retract the old reply.
            period = self.awayRooms
            self.replied.append(key)
            period.add(key[0])
            self.pending.pop(('reply', key[0]))
            self.tasks[asyncio.current_task()] = None

            def refused():
                period.discard(key[0])
                if key in self.replied:
                    self.replied.remove(key)

            return refused

        await self.client.sendChat(key[0], text, onSubmit=submitted)

    def _reply(self, data):
        if cfg.autoReply.value:
            return automation.awayReply(data, self.state.get(SUMMONER), self.state.get(ME), cfg.autoReplyText.value)

    def _room(self, room):
        kind = room['type']
        if kind == 'customGame' or (kind == 'championSelect' and 'lol-champ-select' in room['id']):
            self.rooms[kind] = room['id']

    def _update(self, uri, data):
        if uri == SEARCH and data and not self.state.get(SEARCH):
            self.penalty = data['lowPriorityData']['penaltyTime']
        if uri == ME and (not data or data.get('availability') != 'away'):
            self.awayRooms = set()
        if uri == PHASE and PHASE in self.state and self.state[PHASE] != data:
            self.mission = None
            self.missionDone = False
        self.state[uri] = data

    def _cancelStale(self):
        # A write may still be waiting for a request slot when its conditions change.
        for task, valid in self.tasks.items():
            if valid and not valid():
                task.cancel()

    def _evaluate(self, searchChanged=False, lobbyChanged=False):
        self._cancelStale()
        phase = self.state.get(PHASE)
        ballot = self.state.get(BALLOT)
        if (cfg.autoHonor.value and automation.shouldHonor(ballot, self.honoredGame)
                and ballot['gameId'] != self.submittedGame):
            self._once(BALLOT, lambda: self._honor(ballot),
                       lambda: cfg.autoHonor.value and (self.state.get(BALLOT) or {}).get('gameId') == ballot['gameId'])

        key = phase if cfg.autoPlayAgain.value and BALLOT in self.state else None
        delay = automation.playDelay(key, ballot)
        if phase == 'Lobby' and self.returning:
            # The client confirmed the return. Stop waiting for its HTTP response.
            self.returning.cancel()
        if key != self.playKey or delay is None:
            self.cancelPlayAgain()
            # Opening a ballot cancels this phase's timer. Closing it does not
            # restart PreEndOfGame. EndOfGame may have arrived before the close.
            self.playKey = None if key == 'EndOfGame' and delay is None else key
            if delay is not None:
                self.playTask = self._spawn(self._playAgain(delay))

        search = self.state.get(SEARCH)
        options = (cfg.rematchStrategy.value, cfg.rematchFixedDuration.value)
        if not self._stopSearch():
            self.stopped = False
            self.stopOptions = None
        elif not self.stopped and (searchChanged or options != self.stopOptions):
            self.stopOptions = options
            self._once(SEARCH, self._cancelSearch, self._stopSearch)

        status = 'unavailable'
        if (cfg.autoMatchmaking.value and phase == 'Lobby'
                and {LOBBY, SESSION, SEARCH, SUMMONER} <= self.state.keys()):
            status = automation.activityStatus(self.state[LOBBY], self.state[SESSION], self.state[SUMMONER],
                                               search, cfg.matchmakingMinimumMembers.value,
                                               cfg.matchmakingIgnoreInvitees.value)
        partyId = (self.state.get(LOBBY) or {}).get('partyId')
        replaced = status == self.status == 'can-start-activity' and partyId != self.partyId
        if status != self.status or replaced or (self.retrySearch and lobbyChanged):
            self.status = status
            self.partyId = partyId
            self.retrySearch = False
            self.searchAttempt = None
            if self.searchTask and not self.searchTask.done():
                self.searchTask.cancel()
                if (self.countdown and not replaced and phase == 'Lobby'
                        and not (search and search['isCurrentlyInQueue'])):
                    self._notice(self._cancelText(status))
            self.searchTask = None
            self.countdown = None
            self._cancelStale()
            if status == 'can-start-activity':
                self.searchTask = self._spawn(self._search(cfg.matchmakingDelay.value))

        room = self.rooms.get('championSelect')
        if room and room != self.sentRoom and (self.client.server or ME in self.state):
            team = self._side(room)
            if team:
                visible = cfg.aramVisibleToTeam.value
                self._once(('side', room), lambda: self._sendSide(room, team, visible),
                           lambda: self._side(room) == team and cfg.aramVisibleToTeam.value == visible)

    async def _sendSide(self, room, team, visible):
        message = automation.sideMessage(self._sideText(team), visible)

        def refused():
            if self.sentRoom == room:
                self.sentRoom = None

        def submitted():
            # Visibility changes can replace queued messages, never replay a dispatched one.
            self.tasks[asyncio.current_task()] = None
            self.sentRoom = room
            return refused

        try:
            await self.client.sendChat(room, *message, onSubmit=submitted)
        except aiohttp.ClientResponseError as error:
            if 400 <= error.status < 600:
                refused()
            raise

    async def _cancelSearch(self):
        await self.client.cancelSearch()
        self.stopped = True

    def _side(self, room):
        if (cfg.autoSendARAMTeamSide.value and self.state.get(PHASE) == 'ChampSelect'
                and room == self.rooms.get('championSelect')):
            return automation.aramSide(self.state.get(SESSION), self.state.get(CHAMP), room)

    def _stopSearch(self):
        return automation.stopSearch(self.state.get(SEARCH), self.penalty, cfg.rematchStrategy.value,
                                     cfg.rematchFixedDuration.value)

    async def _honor(self, ballot):
        party = await self.client.getEogStatus()
        submitted = set()

        def stillOpen():
            current = self.state.get(BALLOT)
            return (cfg.autoHonor.value and current and current.get('gameId') == ballot['gameId']
                    and all(p['recipientPuuid'] in submitted for p in current['honoredPlayers']))

        if not stillOpen():
            return

        def canVote():
            return stillOpen() and self.state[BALLOT]['votePool']['votes'] > 0

        for puuid in automation.honorTargets(self.state[BALLOT], party, random.sample):
            def claimVote(target=puuid):
                self.submittedGame = ballot['gameId']
                submitted.add(target)

                def refused():
                    submitted.remove(target)
                    if not submitted and self.submittedGame == ballot['gameId']:
                        self.submittedGame = None

                return refused

            await self.client.honor(puuid, canVote, claimVote)
            if puuid not in submitted:
                return
        if stillOpen():
            await self.client.finishBallot(stillOpen)
            self.honoredGame = ballot['gameId']

    def cancelPlayAgain(self):
        if self.playTask and self.playTask is not asyncio.current_task():
            self.playTask.cancel()
            self.playTask = None

    def inPostGame(self):
        return self.state.get(PHASE) in automation.PLAY_DELAYS

    async def _playAgain(self, delay):
        def submitted():
            self.returning = asyncio.current_task()
            self.playTask = None

        await asyncio.sleep(delay)
        async with self.returnLock:
            try:
                result = await self.client.autoPlayAgain(submitted)
                # A later phase may have started its timer while this POST held
                # the lock. Only success makes that next attempt unnecessary.
                self.cancelPlayAgain()
                return result
            finally:
                self.returning = None

    async def _search(self, delay):
        for seconds in range(delay, 0, -1):
            self.countdown = object()
            self._cancelStale()
            self._notice(self.tr("Auto matchmaking in {seconds} seconds").format(seconds=seconds), self.countdown)
            await asyncio.sleep(1)
        self.countdown = None
        self._cancelStale()
        try:
            await self.client.startSearch(self._searchSubmitted)
        except Exception as error:
            signalBus.lcuApiExceptionRaised.emit('startSearch', error)
            raise

    def _searchSubmitted(self):
        # Once the POST starts, an in-queue event may precede the HTTP response.
        self.searchTask = None
        attempt = self.searchAttempt = object()

        def refused():
            if self.searchAttempt is attempt:
                self.retrySearch = True

        return refused

    def _notice(self, text, tick=None):
        room = self.rooms.get('customGame')
        phase = self.state.get(PHASE)
        status = self.status
        if room:
            self._spawn(self.client.sendChat(room, '[Seraphine] ' + text, 'celebration'),
                        lambda: self.rooms.get('customGame') == room and self.state.get(PHASE) == phase
                        and self.status == status and self.countdown is tick)

    def _cancelText(self, status):
        if status == 'waiting-for-invitees':
            return self.tr("Auto matchmaking canceled, waiting for invitees")
        if status == 'not-the-leader':
            return self.tr("Auto matchmaking canceled, you are not the room leader")
        if status == 'waiting-for-penalty-time':
            return self.tr("Auto matchmaking canceled, waiting for penalty timer")
        return self.tr("Auto matchmaking canceled")

    def _sideText(self, team):
        server = self.client.server or (self.state.get(ME) or {}).get('platformId')
        if isChineseText() and (server or '').upper() == 'TW2':
            if team == 1:
                return "本局遊戲你的隊伍位於 🟦藍色方 (↙️ 左下側)"
            return "本局遊戲你的隊伍位於 🟥紅色方 (↗️ 右上側)"
        if team == 1:
            return self.tr("Your team is in 🟦blue (↙️ left bottom)")
        return self.tr("Your team is in 🟥red (↗️ right top)")
