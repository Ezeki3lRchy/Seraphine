"""One automation session per LCU websocket. No work survives a disconnect.

Ported from League Akari (MIT, Copyright (c) 2026 Hanxven)
"""

import asyncio
import random
import re
from urllib.parse import unquote

from PySide6.QtCore import QObject

from app.common.config import cfg
from app.common.logger import logger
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


class TaiwanSide(QObject):
    """The English messages are identical but TW2 uses traditional Chinese."""
    def text(self, team):
        if team == 1:
            return self.tr("Your team is in 🟦blue (↙️ left bottom)")
        return self.tr("Your team is in 🟥red (↗️ right top)")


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
        self.replied = set()
        self.sentRoom = None
        self.honoredGame = None
        self.playKey = None
        self.playTask = None
        self.status = None
        self.searchTask = None
        self.penalty = 0
        self.stopping = False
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
        for uri in needed - self.active:
            self.snapshots[uri] = self._spawn(self._load(uri))
        self.active = needed
        self._evaluate()
        if CHAT not in needed:
            self.rooms.clear()
            self.deletedRooms.clear()

    async def _load(self, uri):
        data = await self.client.automationSnapshot(uri)
        # A websocket event can supersede a slow initial GET.
        if self.snapshots.get(uri) is not asyncio.current_task():
            return
        del self.snapshots[uri]
        if uri == CHAT:
            for room in data or ():
                if room['type'] not in self.rooms and room['id'] not in self.deletedRooms:
                    self._room(room)
            self.deletedRooms.clear()
        else:
            self._update(uri, data)
        self._evaluate()

    def onEvent(self, event):
        """Run in receive order, before any slower UI callbacks. Never log chat payloads."""
        uri = event['uri']
        data = None if event['eventType'] == 'Delete' else event['data']
        if uri == SEQUENCE:
            if cfg.autoPlayAgain.value and data and data.get('name') == 'missions-celebration':
                self._spawn(self.client.completeMissions(), lambda: cfg.autoPlayAgain.value)
        elif uri in self.active and uri != CHAT:
            if uri in self.snapshots:
                self.snapshots.pop(uri).cancel()
            self._update(uri, data)
            self._evaluate()
        elif cfg.autoReply.value and (match := MESSAGE.fullmatch(uri)):
            key = tuple(map(unquote, match.groups()))
            if key not in self.replied:
                reply = self._reply(data)
                if reply:
                    self.replied.add(key)
                    self._spawn(self.client.sendChat(key[0], reply), lambda: self._reply(data) == reply)
        elif CHAT in self.active and (match := ROOM.fullmatch(uri)):
            if data:
                self._room(data)
            else:
                if CHAT in self.snapshots:
                    self.deletedRooms.add(unquote(match[1]))
                for kind, room in list(self.rooms.items()):
                    if room == unquote(match[1]):
                        del self.rooms[kind]
            self._evaluate()

    def _reply(self, data):
        if cfg.autoReply.value:
            return automation.awayReply(data, self.state.get(SUMMONER), self.state.get(ME), cfg.autoReplyText.value)

    def _room(self, room):
        kind = room['type']
        if kind == 'customGame' or (kind == 'championSelect' and 'lol-champ-select' in room['id']):
            self.rooms[kind] = room['id']

    def _update(self, uri, data):
        if uri == SEARCH:
            if data and not self.state.get(SEARCH):
                self.penalty = data['lowPriorityData']['penaltyTime']
        self.state[uri] = data

    def _evaluate(self):
        # A write may still be waiting for a request slot when its conditions change.
        for task, valid in self.tasks.items():
            if valid and not valid():
                task.cancel()
        phase = self.state.get(PHASE)
        ballot = self.state.get(BALLOT)
        if cfg.autoHonor.value and automation.shouldHonor(ballot, self.honoredGame):
            self.honoredGame = ballot['gameId']
            self._spawn(self._honor(ballot))

        key = phase if cfg.autoPlayAgain.value and BALLOT in self.state else None
        delay = automation.playDelay(key, ballot)
        if key != self.playKey or delay is None:
            self.cancelPlayAgain()
            # Opening a ballot cancels this phase's timer. Closing it does not
            # restart PreEndOfGame. EndOfGame may have arrived before the close.
            self.playKey = None if key == 'EndOfGame' and delay is None else key
            if delay is not None:
                self.playTask = self._spawn(self._playAgain(delay))

        search = self.state.get(SEARCH)
        if not self._stopSearch():
            self.stopping = False
        elif not self.stopping:
            self.stopping = True
            self._spawn(self.client.cancelSearch(), self._stopSearch)

        status = 'unavailable'
        if (cfg.autoMatchmaking.value and phase == 'Lobby'
                and {LOBBY, SESSION, SEARCH, SUMMONER} <= self.state.keys()):
            status = automation.activityStatus(self.state[LOBBY], self.state[SESSION], self.state[SUMMONER],
                                               search, cfg.matchmakingMinimumMembers.value,
                                               cfg.matchmakingIgnoreInvitees.value)
        if status != self.status:
            self.status = status
            if self.searchTask and not self.searchTask.done():
                self.searchTask.cancel()
                self._notice(self._cancelText(status))
            self.searchTask = None
            if status == 'can-start-activity':
                self.searchTask = self._spawn(self._search(cfg.matchmakingDelay.value))

        room = self.rooms.get('championSelect')
        if room and room != self.sentRoom and (self.client.server or ME in self.state):
            team = self._side(room)
            if team:
                self.sentRoom = room
                visible = cfg.aramVisibleToTeam.value
                message = automation.sideMessage(self._sideText(team), visible)
                self._spawn(self.client.sendChat(room, *message),
                            lambda: self._side(room) == team and cfg.aramVisibleToTeam.value == visible)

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
        for puuid in automation.honorTargets(self.state[BALLOT], party, random.sample):
            # Check after acquiring the request slot, before counting this vote as ours.
            def claimVote(target=puuid):
                if not stillOpen() or self.state[BALLOT]['votePool']['votes'] <= 0:
                    return False
                submitted.add(target)
                return True

            await self.client.honor(puuid, claimVote)
            if puuid not in submitted:
                return
        await self.client.finishBallot(stillOpen)

    def cancelPlayAgain(self):
        if self.playTask and self.playTask is not asyncio.current_task():
            self.playTask.cancel()
            self.playTask = None

    async def _playAgain(self, delay):
        await asyncio.sleep(delay)
        await self.client.playAgain()

    async def _search(self, delay):
        for seconds in range(delay, 0, -1):
            self._notice(self.tr("Auto matchmaking in {seconds} seconds").format(seconds=seconds))
            await asyncio.sleep(1)
        await self.client.startSearch()

    def _notice(self, text):
        room = self.rooms.get('customGame')
        if room:
            self._spawn(self.client.sendChat(room, '[Seraphine] ' + text, 'celebration'))

    def _cancelText(self, status):
        if status == 'waiting-for-invitees':
            return self.tr("Auto matchmaking canceled, waiting for invitees")
        if status == 'not-the-leader':
            return self.tr("Auto matchmaking canceled, you are not the room leader")
        if status == 'waiting-for-penalty-time':
            return self.tr("Auto matchmaking canceled, waiting for penalty timer")
        return self.tr("Auto matchmaking canceled")

    def _sideText(self, team):
        if (self.client.server or (self.state.get(ME) or {}).get('platformId') or '').upper() == 'TW2':
            return TaiwanSide().text(team)
        if team == 1:
            return self.tr("Your team is in 🟦blue (↙️ left bottom)")
        return self.tr("Your team is in 🟥red (↗️ right top)")
