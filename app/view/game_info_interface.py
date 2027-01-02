import html
import asyncio
from collections import Counter
from typing import Dict

import shiboken6

from PySide6.QtCore import Qt, QRectF, QRect, QPointF, QEvent, QCoreApplication
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QFrame, QVBoxLayout,
                               QSizePolicy, QStackedWidget, QWidget)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QFont, QFontMetrics, QPixmap, QPen

from ..common.qfluentwidgets import (SmoothScrollArea, TransparentTogglePushButton,
                                     setCustomStyleSheet, isDarkTheme)

from app.common.style_sheet import StyleSheet
from app.common.config import cfg
from app.common.signals import signalBus
from app.components.profile_level_icon_widget import RoundLevelAvatar
from app.components.animation_frame import ColorAnimationFrame
from app.components.match_widgets import (TagPill, gameTags, itemTooltipHtml, rankEmblemPath,
                                          rankMiniPixmap, tierText, shortRankText, seasonRankTexts, peakTip)
from app.components.rating_text import matchRatingTip, recentTags, scoreLabel, scoreTip
from app.components.rich_tooltip import RichToolTip
from app.components.design_tokens import (deathsColor, palette, numberFont, textFont,
                                         resultColor, pillColor, kdaColor)
from app.components.scoreboard import drawTag, tagWidth, fitPills
from app.lol.tools import (parseSummonerOrder, summarizeGames, translatePositionKey,
                           needsScores, attachSummonerScores, playerInsights,
                           currentJunglers, jungleGames, loadJungleSamples, olderJungleGames)
from app.common.logger import logger
from app.common import perf_log
from app.lol.connector import connector
from app.lol import peak_rank, rank_history, saved_players
from app.lol.exceptions import RetryMaximumAttempts
from app.lol.ally_roles import isJungleSlotHidden, likelyJunglers
from app.lol.live_client import resolveChampionId
from app.lol.premade import premadeTeamMap
from app.lol.player_rating import recentRating
from app.lol.aram import AramBuff
from app.components.seraphine_interface import SeraphineInterface
from app.components.item_gold_panel import ItemGoldPanel
from .jungle_card import JungleSection


# 每名玩家一列 (Reveal / OP.GG 风格), 列宽下限; 五列放不下时整页横向滚动
# 默认窗口 (1440 x 810, 导航栏展开) 放得下五列
COLUMN_MIN_WIDTH = 225
# older games read for a champion that none of the listed games is on
OLDER_JUNGLE_GAMES = 5
# the running game corrects champions until then: later one can take the form of another
CHAMPION_CHECK_SECS = 90

# Akari's Team A, B, ... badge colors (light and dark themes).
PREMADE_COLORS = (
    ('#0f6f68', '#1f3fa6', '#5c6000', '#1a7a2a', '#8a4400', '#8a2a00', '#6a0d6a', '#a2133f'),
    ('#48e5db', '#628aff', '#d4de17', '#2eda3e', '#ff9f1c', '#da4e2e', '#bc2ebc', '#fa4e80'),
)


def _encounterKind(own, other):
    if not own or not other:
        return None
    ownLatest, ownTeams = own
    otherLatest, otherTeams = other
    if ownLatest == otherLatest and ownLatest in ownTeams and ownLatest in otherTeams:
        return 'ally' if ownTeams[ownLatest] == otherTeams[ownLatest] else 'enemy'
    return 'met' if ownTeams.keys() & otherTeams.keys() else None


class GameInfoInterface(SeraphineInterface):
    """
    对局信息页 (组队 / 选人 / 游戏中): 己方 / 敌方各一页, 每名玩家一列,
    自上而下为 段位卡 -> 近期概况 -> 近期对局 -> 近期英雄
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        self.isAram = False
        self.vBoxLayout = QVBoxLayout(self)
        self.buttonsLayout = QHBoxLayout()

        self.allyButton = TransparentTogglePushButton(self.tr("Ally"))
        self.enemyButton = TransparentTogglePushButton(self.tr("Enemy"))

        self.stackedWidget = QStackedWidget()
        # live item gold (hidden unless a game is running), above the player columns
        self.goldPanel = ItemGoldPanel()
        self.allyView = TeamColumnsView()
        self.enemyView = TeamColumnsView(enemy=True)
        signalBus.liveGameDataChanged.connect(self._syncJungleSide)
        signalBus.liveGameDataChanged.connect(self._syncChampions)
        self.allyScrollArea = SmoothScrollArea()
        self.enemyScrollArea = SmoothScrollArea()

        # 保存召唤师的英雄信息
        # {summonerId: championId}
        self.allyChampions = {}
        # 敌方同上 (选人阶段能看到敌方身份时才有)
        self.enemyChampions = {}

        # 保存召唤师楼层的顺序，列表中为 summonerId
        self.allyOrder = []

        self.queueId = 0

        # 正在后台补评分的战绩列表, 避免逐个显示时重复请求
        self._scoring = set()
        self._liveGroups = {}
        signalBus.savedPlayersChanged.connect(self.__refreshPlayerTags)
        signalBus.savedPlayerNoteChanged.connect(self.__refreshPlayerTags)

        # jungle pathing: per-game samples by key (puuid, the past games read), so champ select
        # and the game share one load and a player with new games is read again; the loads in
        # flight by key (cancelled by clear() / cancelJungleLoads())
        self._jungleSamples = {}
        self._jungleTasks = {}
        # {puuid: {gameId: sample}}: another set of games of a player asks only for its new ones
        self._jungleRows = {}
        # {puuid: older jungle games}, for a champion the listed games do not have
        self._olderGames = {}
        self._olderTasks = {}
        # the icons being changed to the champions of the running game
        self._championTasks = set()

        self.__initWidget()
        self.__initLayout()

        StyleSheet.GAME_INFO_INTERFACE.apply(self)
        # a client found without a server name (macOS) gives its platform id later
        signalBus.clientPlatformReady.connect(self.__onPlatformReady)

    def __initWidget(self):
        self.allyButton.setChecked(True)
        self.allyButton.clicked.connect(self.__onAllyButtonClicked)
        self.enemyButton.clicked.connect(self.__onEnemyButtonClicked)
        self.__setButtonsVisible(False)

        for scrollArea, view in ((self.allyScrollArea, self.allyView),
                                 (self.enemyScrollArea, self.enemyView)):
            scrollArea.setObjectName("gamesScrollArea")
            view.setObjectName("gamesScrollWidget")
            scrollArea.setWidget(view)
            scrollArea.setWidgetResizable(True)
            self.stackedWidget.addWidget(scrollArea)

        self.stackedWidget.setObjectName("summonersGamesView")
        self.stackedWidget.setCurrentIndex(0)

        light, dark = "rgba(0, 0, 0, 0.073)", "rgba(255, 255, 255, 0.053)"
        qss = '''
            TransparentTogglePushButton,
            TransparentTogglePushButton:hover,
            TransparentTogglePushButton:disabled {{
                border: 1px solid {};
                font: 14px 'Segoe UI', 'Microsoft YaHei';
            }}

            TransparentTogglePushButton:checked,
            TransparentTogglePushButton:checked:hover {{
                border: none;
            }}
        '''
        for button in (self.allyButton, self.enemyButton):
            button.setFixedWidth(120)
            setCustomStyleSheet(button, qss.format(light), qss.format(dark))

    def __initLayout(self):
        self.buttonsLayout.setContentsMargins(0, 0, 0, 0)
        self.buttonsLayout.addWidget(self.allyButton)
        self.buttonsLayout.addWidget(self.enemyButton)
        self.buttonsLayout.addStretch()

        self.vBoxLayout.setContentsMargins(30, 32, 30, 30)
        self.vBoxLayout.setSpacing(12)
        self.vBoxLayout.addLayout(self.buttonsLayout)
        self.vBoxLayout.addWidget(self.goldPanel)
        self.vBoxLayout.addWidget(self.stackedWidget)

    def __setButtonsVisible(self, visible):
        for button in (self.allyButton, self.enemyButton):
            button.setVisible(visible)
            button.setEnabled(visible)

    def __onAllyButtonClicked(self):
        if self.allyButton.isChecked():
            self.enemyButton.setChecked(False)
            self.stackedWidget.setCurrentIndex(0)
        else:
            self.allyButton.setChecked(True)

    def __onEnemyButtonClicked(self):
        if self.enemyButton.isChecked():
            self.allyButton.setChecked(False)
            self.stackedWidget.setCurrentIndex(1)
        else:
            self.enemyButton.setChecked(True)

    def updateAllySummonersOrder(self, team: list):
        if len(self.allyOrder) == 0:
            return

        order = parseSummonerOrder(team)

        if order != self.allyOrder and len(order) == len(self.allyOrder):
            self.setAllyOrder(order)

    def setAllyOrder(self, order: list):
        """按 summonerId 列表重排己方各列 (选人楼层 / 游戏内分路)"""
        self.allyView.updateOrder(order)
        self.allyOrder = order

    def updateAllySummoners(self, info):
        if not info or len(info['summoners']) > 5:
            return

        self.isAram = info.get("isAram", False)

        self.allyChampions = info['champions']
        self.allyOrder = info['order']

        self.allyView.updateSummoners(info['summoners'], self.isAram, info.get('isLobby', False))
        self.__refreshPlayerTags()
        perf_log.shown(type(self).__name__, 'ally-columns', len(self.allyView.items))
        self.__fillScoresLater(self.allyView, info['summoners'])
        self.__fillSeasonRanksLater(self.allyView)
        self.__fillJungleLater(self.allyView)

        self.allyButton.setVisible(True)
        self.enemyButton.setVisible(True)
        self.allyButton.setEnabled(True)

    def updateEnemySummoners(self, info):
        if not info or len(info['summoners']) > 5:
            return

        self.enemyChampions = dict(info.get('champions') or {})
        self.enemyView.updateSummoners(info['summoners'], isLobby=info.get('isLobby', False))
        self.__refreshPlayerTags()
        perf_log.shown(type(self).__name__, 'enemy-columns', len(self.enemyView.items))
        self.__fillScoresLater(self.enemyView, info['summoners'])
        self.__fillSeasonRanksLater(self.enemyView)
        self.__fillJungleLater(self.enemyView)

        self.allyButton.setVisible(True)
        self.enemyButton.setVisible(True)
        self.enemyButton.setEnabled(True)

    async def updateAllyIcon(self, team):
        """The champions of the newest session (see updateJunglers), of ``team`` without one"""
        await self.__updateIcons(self.allyView, team)

    async def updateEnemyIcon(self, team):
        """选人阶段敌方选了 / 换了英雄 (只对能看到身份、已显示的敌方生效)"""
        await self.__updateIcons(self.enemyView, team)

    async def __updateIcons(self, view, team):
        # a newer session can arrive during an icon download: start again with it
        drawn = None
        while drawn is not (newest := team if view.team is None else view.team):
            drawn = newest
            await self.__drawChampions(view, newest)

    async def __drawChampions(self, view, team):
        for new in team:
            if view.team is not None and view.team is not team:
                return
            champions = self.allyChampions if view is self.allyView else self.enemyChampions
            if not new.get('championId') or not new.get('summonerId'):
                continue

            summonerId = new['summonerId']
            column = view.items.get(summonerId)
            orig = champions.get(summonerId)

            if not column or orig == None:
                continue

            newChampionId = new['championId']

            # What the column shows, kept apart from `champions` (the newest request, and a
            # map that a reload can replace): until its first update it shows the champion it
            # was built with. Decide on the pick in flight, else on what is drawn
            if not hasattr(column, 'drawnChampionId'):
                column.drawnChampionId = orig
            newest = getattr(column, 'pendingChampionId', None) or column.drawnChampionId

            if newest != newChampionId and newChampionId:  # 若新头像是 0, 那就也不更新
                # Record the newest request before the await: a slower icon of an earlier
                # pick (A -> B -> C, B slower than C) must not overwrite the newer one
                champions[summonerId] = newChampionId
                column.pendingChampionId = newChampionId
                try:
                    icon = await connector.getChampionIcon(newChampionId)
                except BaseException:
                    # back to what is drawn, so the next event retries any other pick
                    if champions.get(summonerId) == newChampionId:
                        champions[summonerId] = column.drawnChampionId
                    if column.pendingChampionId == newChampionId:
                        column.pendingChampionId = None
                    raise

                # A newer pick was requested meanwhile, or the view rebuilt / cleared its
                # columns during the await
                if column.pendingChampionId != newChampionId:
                    continue
                column.pendingChampionId = None
                if champions.get(summonerId) != newChampionId:
                    continue
                if view.items.get(summonerId) is not column or not shiboken6.isValid(column):
                    continue

                aramInfo = AramBuff.getInfoByChampionId(newChampionId) \
                    if self.isAram else None
                column.updateChampion(newChampionId, icon, aramInfo)
                column.drawnChampionId = newChampionId

    def __fillScoresLater(self, view, summoners):
        """
        面板先按基础战绩显示; 近期对局的 MVP / SVP / 名次 / 参团率 每局要一个完整对局请求,
        放到后台补齐, 补完重画当前这一队 (期间面板被刷新也没关系: 对局字典是共享的)
        """
        # A new game can load a fresh history for the same player while the old
        # one is still being scored. Only shared rows share the pending work.
        pending = [s for s in summoners
                   if s and needsScores(s) and id(s.get('gamesInfo')) not in self._scoring]
        if not pending:
            return

        histories = {id(s.get('gamesInfo')) for s in pending}
        self._scoring |= histories

        async def fill():
            try:
                await attachSummonerScores(pending)
            except Exception as e:
                logger.error(f"fill scores failed: {type(e).__name__}, "
                             f"status={getattr(e, 'status', None)}", "GameInfoInterface")
                return
            finally:
                self._scoring -= histories
            view.refreshScores()
            self.__refreshPlayerTags()
            perf_log.shown(type(self).__name__,
                           'ally-scores' if view is self.allyView else 'enemy-scores',
                           len(pending))

        asyncio.ensure_future(fill())

    def __onPlatformReady(self):
        for view in (self.allyView, self.enemyView):
            self.__fillSeasonRanksLater(view)

    def __fillSeasonRanksLater(self, view):
        """The client names a player's peak and last-season rank; OP.GG has their LP. Once per column"""
        for column in view.items.values():
            riotId = column.info.get('name'), column.info.get('tagLine')
            if column.seasonRanksTask is None and peak_rank.lookup(riotId):
                column.seasonRanksTask = asyncio.ensure_future(self.__loadSeasonRanks(column, riotId))

    async def __loadSeasonRanks(self, column, riotId):
        ranks = await peak_rank.fetchRanks(riotId)
        if ranks and shiboken6.isValid(column):
            column.header.setSeasonRanks(ranks)

    def resetPlayerTags(self, ally=(), enemy=()):
        """Retained cards only count if they belong to the new session."""
        self._liveGroups = {}
        for view, team in ((self.allyView, ally), (self.enemyView, enemy)):
            for column in view.items.values():
                column.tagsActive = False
            for member in team:
                column = self.__columnOf(view, member)
                if column:
                    column.tagsActive = True
                    column.inLobby = False
                party = member.get('teamParticipantId')
                if party and member.get('puuid'):
                    self._liveGroups.setdefault(party, []).append(member['puuid'])
        self.__refreshPlayerTags()

    def __refreshPlayerTags(self):
        # Always read the current columns, even when an old score load finishes.
        sides = []
        games = []
        columns = []
        for view in (self.allyView, self.enemyView):
            side = []
            for column in view.items.values():
                if column.tagsActive:
                    columns.append(column)
                    if not column.inLobby:
                        side.append(column.info['puuid'])
                        games.extend(column.gamesInfo)
                else:
                    column.header.setPlayerTags(None, '')
                    column.header.setEncounter(None)
            sides.append(side)
        if columns:
            groups = premadeTeamMap(sides, games, self._liveGroups.values())
            notes = {entry['puuid']: entry.get('note', '').strip() for entry in saved_players.entries()}
            mine = next((column for column in columns if column.info.get('isSelf')), None)
            for column in columns:
                puuid = column.info['puuid']
                note = '' if column.info.get('isSelf') else notes.get(puuid, '')
                column.header.setPlayerTags(None if column.inLobby else groups.get(puuid), note)
                comparable = (mine and mine.inLobby == column.inLobby and
                              not column.info.get('isSelf') and mine.info['puuid'] != puuid)
                column.header.setEncounter(_encounterKind(mine.info.get('encounters'),
                                                          column.info.get('encounters')) if comparable else None)
        for view in (self.allyView, self.enemyView):
            view.syncRatingHeights()

    def _syncJungleSide(self, summary):
        """Starting Seraphine during a game skips champion select. Reuse the known local side."""
        if not summary or not summary.get('localKnown'):
            return
        side = {'ORDER': 'blue', 'CHAOS': 'red'}.get(summary.get('team'))
        if side is not None and self.allyView.blueSide != (side == 'blue'):
            self.setJungleSide(side)
            for view in (self.allyView, self.enemyView):
                for column in view.items.values():
                    if column.jungleSamples:
                        column.setJungleSamples(column.jungleSamples)

    def _syncChampions(self, summary):
        """
        The running game knows who plays which champion, the client's list from the loading
        screen can be older
        """
        if not summary or summary['gameTime'] >= CHAMPION_CHECK_SECS:
            return
        rows = summary['allyPlayers'] + summary['enemyPlayers']
        names = Counter(row['name'] for row in rows)
        played = {row['name']: row['championName'] for row in rows if names[row['name']] == 1}
        champions = getattr(connector.manager, 'champs', {})
        for view in (self.allyView, self.enemyView):
            team, changed = [], False
            for slot in view.team or ():
                column = self.__columnOf(view, slot)
                championId = None if column is None else resolveChampionId(played.get(column.info['name']), champions)
                if championId is not None:
                    shown = slot.get('championId'), column.header.championId
                    if any(champions.get(other) != champions[championId] for other in shown):
                        logger.warning(f"champions {shown} of the client are {championId} in the game",
                                       "GameInfoInterface")
                        slot, changed = {**slot, 'championId': championId}, True
                team.append(slot)
            if changed:
                self.updateJunglers(view, team)
                task = asyncio.ensure_future(self.__redrawChampions(view, team))
                self._championTasks.add(task)
                task.add_done_callback(self._championTasks.discard)

    async def __redrawChampions(self, view, team):
        try:
            await self.__updateIcons(view, team)
        except (Exception, RetryMaximumAttempts) as e:  # the next update tries again
            logger.warning(f"champion icons of the running game failed: {type(e).__name__}", "GameInfoInterface")

    def setJungleSide(self, side):
        """Use the side the client supplied, independent of the ally/enemy tab order."""
        self.allyView.blueSide = side == 'blue' if side in ('blue', 'red') else None
        self.enemyView.blueSide = side == 'red' if side in ('blue', 'red') else None

    def __fillJungleLater(self, view):
        """Use the initial parsed role only until a current team snapshot is available."""
        guesses = self.__guessJunglers(view) if view is self.allyView and view.team else {}
        for column in view.items.values():
            info = column.info
            guess = guesses.get(info.get('puuid'))
            if view.jungleRoles is not None:
                byPuuid = view.jungleRoles.get(info.get('puuid'))
                info['isJungler'] = guess is not None or (
                    byPuuid if byPuuid is not None
                    else view.jungleRoles.get(info.get('summonerId'), False))
            column.setJungleGuess(guess)
            if info.get('isJungler'):
                self.__fillJungle(column)
            else:
                column.hideJungle()

    @staticmethod
    def __mayShowJungle(column):
        return column.tagsActive and bool(column.info.get('isPublic') or column.info.get('isSelf'))

    def __guessJunglers(self, view):
        """Ranked champion select names no ally for the jungle slot. Their recent games tell who it may be."""
        columns = {column.info['puuid']: column for column in view.items.values()
                   if column.tagsActive and not column.inLobby}
        guesses = likelyJunglers(view.team, [column.info for column in columns.values()])
        best = max(guesses, key=lambda puuid: guesses[puuid].chance, default=None)
        if best is not None and not self.__mayShowJungle(columns[best]):
            return {}   # a card on someone less likely alone would mislead
        if isJungleSlotHidden(view.team):
            # A report being read stays open when the guess moves to another player.
            for puuid, column in columns.items():
                card = column.jungleSection
                if card.dialog is not None and card.guess is not None and puuid not in view.jungleRoles:
                    guesses.setdefault(puuid, card.guess)
        return guesses

    def __fillJungle(self, column):
        if not self.__mayShowJungle(column):
            column.hideJungle()
            return
        puuid = column.info['puuid']
        games = jungleGames(column.info.get('gamesInfo') or [])
        champion = self.__championOf(column)
        if champion and all(game['championId'] != champion for game in games):
            older = self._olderGames.get(puuid)
            if older is None:
                # routes of other champions wait until it is known that this one has none
                if column.jungleKey != (puuid, None):
                    column.jungleKey = (puuid, None)
                    column.jungleSamples = None
                    column.jungleSection.loading()
                if puuid not in self._olderTasks:
                    self._olderTasks[puuid] = asyncio.ensure_future(self.__searchOlder(puuid))
                return
            listed = {game['gameId'] for game in games}
            games = games + [game for game in older if game['championId'] == champion
                             and game['gameId'] not in listed][:OLDER_JUNGLE_GAMES]
        key = (puuid, tuple((game['source'], game['gameId']) for game in games))
        if column.jungleKey != key or (key not in self._jungleSamples and key not in self._jungleTasks):
            column.jungleKey = key
            column.jungleSamples = None
            column.jungleSection.loading()
        if key in self._jungleSamples:
            column.setJungleSamples(self._jungleSamples[key])
        elif key not in self._jungleTasks:
            for other in [other for other in self._jungleTasks if other[0] == puuid]:
                self._jungleTasks.pop(other).cancel()   # the champion picked before, or an older history
            self._jungleTasks[key] = asyncio.ensure_future(self.__loadJungle(key, games, champion))

    def __championOf(self, column):
        """What this player picked last. The header shows it once the icon is there."""
        view = self.enemyView if column in self.enemyView.items.values() else self.allyView
        for slot in view.team or ():
            if slot.get('championId') and self.__columnOf(view, slot) is column:
                return slot['championId']
        return column.jungleChampion()

    async def __searchOlder(self, puuid):
        try:
            games = await olderJungleGames(puuid)
        except Exception as e:
            logger.error(f"older jungle games failed: {type(e).__name__}", "GameInfoInterface")
            games = []
        del self._olderTasks[puuid]
        self._olderGames[puuid] = games
        for view in (self.allyView, self.enemyView):
            for column in view.items.values():
                if column.jungleKey == (puuid, None) and shiboken6.isValid(column):
                    self.__fillJungle(column)

    async def __loadJungle(self, key, games, champion):
        task = asyncio.current_task()
        known = self._jungleRows.setdefault(key[0], {})

        def collect(samples):
            known.update({sample['gameId']: sample for sample in samples})
            return [known[game['gameId']] for game in games if game['gameId'] in known]

        def show(samples):
            if self._jungleTasks.get(key) is task:
                self.__showJungle(key, collect(samples))

        try:
            samples = await loadJungleSamples([game for game in games if game['gameId'] not in known],
                                              key[0], show, champion)
            if self._jungleTasks.get(key) is not task:
                return  # The old connection completed despite cancellation.
        except Exception as e:
            logger.error(f"jungle pathing failed: {type(e).__name__}", "GameInfoInterface")
            if self._jungleTasks.get(key) is not task:
                return
            samples = []
        finally:
            if self._jungleTasks.get(key) is task:
                del self._jungleTasks[key]

        self._jungleSamples[key] = samples = collect(samples)
        self.__showJungle(key, samples)

    def __showJungle(self, key, samples):
        for view in (self.allyView, self.enemyView):
            for column in view.items.values():
                if column.jungleKey == key and column.info.get('isJungler') \
                        and shiboken6.isValid(column):
                    column.setJungleSamples(samples)

    def updateJunglers(self, view, team):
        """Replace the complete roster, including slots whose identities disappeared.

        A player column may arrive before or after this session. Remember both client
        identifiers, but do not let an old identifier revive a missing player.
        """
        view.jungleRoles = {}
        view.team = team
        for item, role in zip(team, currentJunglers(team), strict=True):
            for key in (item.get('summonerId'), item.get('puuid')):
                if key:
                    view.jungleRoles[key] = role
        self.__fillJungleLater(view)

    @staticmethod
    def __columnOf(view, item):
        summonerId = item.get('summonerId')
        if summonerId and summonerId in view.items:
            return view.items[summonerId]
        puuid = item.get('puuid')
        if not puuid:
            return None
        return next((column for column in view.items.values()
                     if column.info.get('puuid') == puuid), None)

    def resetJungleRoles(self):
        """A new champ select or game: the roles recorded for the last one no longer hold"""
        retained = set()
        for view in (self.allyView, self.enemyView):
            view.jungleRoles = view.team = None
            for column in view.items.values():
                if column.tagsActive:
                    retained.add(column.info['puuid'])
                else:
                    column.hideJungle()
        # Share successful loads from champion select with game start. An unavailable
        # timeline can be retried once at the transition, never on every roster update.
        self._jungleSamples = {key: rows for key, rows in self._jungleSamples.items()
                               if key[0] in retained and (rows or not key[1])}
        self._olderGames = {puuid: games for puuid, games in self._olderGames.items() if puuid in retained}
        self._jungleRows = {puuid: rows for puuid, rows in self._jungleRows.items() if puuid in retained}
        for key in list(self._jungleTasks):
            if key[0] not in retained:
                self._jungleTasks.pop(key).cancel()
        for puuid in list(self._olderTasks):
            if puuid not in retained:
                self._olderTasks.pop(puuid).cancel()

    def cancelJungleLoads(self):
        """Cancel the loads in flight and drop the samples (the client went away, or a new page)"""
        for task in (*self._jungleTasks.values(), *self._olderTasks.values()):
            task.cancel()
        self._jungleTasks = {}
        self._jungleSamples = {}
        self._olderTasks = {}
        self._olderGames = {}
        self._jungleRows = {}
        self.setJungleSide(None)
        for view in (self.allyView, self.enemyView):
            for column in view.items.values():
                column.hideJungle()

    def clearAlly(self):
        self.allyChampions = {}
        self.allyOrder = []
        self.allyView.clear()
        self.__refreshPlayerTags()

    def clearEnemy(self):
        """Empty the enemy side (e.g. the other custom-lobby team left) and go back to ally"""
        self.enemyChampions = {}
        self.enemyView.clear()
        self.__refreshPlayerTags()

        if self.enemyButton.isChecked():
            self.allyButton.click()
        self.enemyButton.setEnabled(False)

    def clear(self):
        self._liveGroups = {}
        self.clearAlly()
        self.cancelJungleLoads()

        self.isAram = False
        self.enemyChampions = {}
        self.enemyView.clear()

        self.allyButton.click()
        self.__setButtonsVisible(False)

    # 进入游戏时标记预组队颜色
    def updateTeamColor(self, allyColor, enemyColor):
        self.allyView.updateColor(allyColor)
        self.enemyView.updateColor(enemyColor)


class TeamColumnsView(QFrame):
    """一队至多 5 列, 每名玩家一列"""

    def __init__(self, parent=None, *, enemy=False):
        super().__init__(parent)
        self._enemy = enemy
        cfg.streamPrivacy.valueChanged.connect(self._syncStreamPrivacy)

        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.hBoxLayout.setSpacing(0)
        self.items: Dict[int, PlayerColumn] = {}
        self.blueSide = None
        # None means no team snapshot yet. An empty dict means no visible players.
        self.jungleRoles = None
        self.team = None    # that snapshot

    def __relayout(self, columns):
        while self.hBoxLayout.count():
            self.hBoxLayout.takeAt(0)

        for i, column in enumerate(columns):
            self.hBoxLayout.addWidget(column, stretch=1)
            column.setProperty("isLast", i == len(columns) - 1)
            column.style().polish(column)

        # 不足 5 人时空出位置, 列宽与满员时一致
        if len(columns) < 5:
            self.hBoxLayout.addStretch(5 - len(columns))

    def updateSummoners(self, summoners, isAram=False, isLobby=False):
        # 加载中会按 "到一个人显示一个" 多次调用: 同一个玩家数据对象的列直接复用, 不重建
        previous = self.items
        self.items = {}

        columns = []
        for summoner in summoners:
            if not summoner:
                continue

            column = previous.pop(summoner["summonerId"], None)
            if column is None or column.info is not summoner:
                if column is not None:
                    column.hideJungle()
                    column.deleteLater()

                aramInfo = None
                if isAram and summoner["championId"]:
                    aramInfo = AramBuff.getInfoByChampionId(summoner["championId"])

                column = PlayerColumn(summoner, aramInfo, self)

            column.tagsActive = True
            column.inLobby = isLobby
            self.items[summoner["summonerId"]] = column
            columns.append(column)

        for column in previous.values():
            column.hideJungle()
            column.deleteLater()

        self._syncStreamPrivacy(cfg.get(cfg.streamPrivacy))
        self.__relayout(columns)

    def _syncStreamPrivacy(self, enabled):
        for index, column in enumerate(self.items.values(), 1):
            alias = None
            if enabled:
                if column.info.get('isSelf'):
                    alias = self.tr("You")
                else:
                    label = self.tr("Enemy %1") if self._enemy else self.tr("Ally %1")
                    alias = label.replace("%1", str(index))
            column.setStreamAlias(alias)
        self.syncRatingHeights()

    def syncRatingHeights(self):
        headers = [column.header for column in self.items.values()]
        height = PlayerHeader.HEIGHT if any(h.hasRatingSection() for h in headers) else PlayerHeader.BASE_HEIGHT
        for header in headers:
            if header.height() != height:
                header.setFixedHeight(height)

    def updateOrder(self, order):
        if not all(i in self.items for i in order):
            return

        self.__relayout([self.items[i] for i in order])

    def updateColor(self, colors):
        for summonerId, color in colors.items():
            column = self.items.get(summonerId)
            if column:
                column.updateTeamColor(color)

    def refreshScores(self):
        """近期对局的评分补齐后重画 (只重画, 不重建列, 选人中的英雄 / 顺序变化都保留)"""
        for column in self.items.values():
            column.refreshScores()
        self.syncRatingHeights()

    def clear(self):
        while self.hBoxLayout.count():
            item = self.hBoxLayout.takeAt(0)
            if item is not None and item.widget():
                item.widget().hideJungle()
                item.widget().deleteLater()

        self.items = {}
        self.jungleRoles = self.team = None


class PlayerColumn(QFrame):
    """单名玩家的一列"""

    def __init__(self, info: dict, aramInfo=None, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(COLUMN_MIN_WIDTH)

        self.info = info
        self.gamesInfo = [g for g in info.get('gamesInfo') or [] if g]
        self.mastery = info.get('mastery') or {}

        self.vBoxLayout = QVBoxLayout(self)
        self.header = PlayerHeader(info, aramInfo, self)
        self.jungleSection = JungleSection(self)
        self.jungleSection.hide()
        self.jungleSamples = None
        # the samples this column waits for, see GameInfoInterface.__fillJungle
        self.jungleKey = None
        # champion of the slot this player is thought to hold, while the client names none
        self.jungleChampionId = 0
        self.seasonRanksTask = None     # see GameInfoInterface.__fillSeasonRanksLater

        self.gamesTitle = QLabel(self.tr("Recent games"))
        self.gamesTitle.setObjectName("sectionTitle")
        self.gameRows = []
        for game in self.gamesInfo:
            row = GameRow(game, self)
            row.clicked.connect(lambda gid=row.gameId: self._openGame(gid))
            self.gameRows.append(row)

        self.championsTitle = QLabel(self.tr("Recent champions"))
        self.championsTitle.setObjectName("sectionTitle")
        summary = summarizeGames(self.gamesInfo, limit=5)
        self.championRows = [ChampionStatRow(item, self.mastery.get(item['championId']))
                             for item in summary['topChampions']]

        self.__initLayout()

    def __initLayout(self):
        self.vBoxLayout.setContentsMargins(8, 4, 8, 8)
        self.vBoxLayout.setSpacing(6)
        self.vBoxLayout.addWidget(self.header)
        self.vBoxLayout.addWidget(self.jungleSection)

        if self.gameRows:
            self.vBoxLayout.addSpacing(4)
            self.vBoxLayout.addWidget(self.gamesTitle)
            for row in self.gameRows:
                self.vBoxLayout.addWidget(row)

        if self.championRows:
            self.vBoxLayout.addSpacing(4)
            self.vBoxLayout.addWidget(self.championsTitle)
            for row in self.championRows:
                self.vBoxLayout.addWidget(row)

        self.vBoxLayout.addStretch()

    def _openGame(self, gameId):
        if not cfg.get(cfg.streamPrivacy):
            signalBus.gameInfoBarClicked.emit(self.info['puuid'], self.header.nameWithTag(), str(gameId))

    def updateChampion(self, championId, icon, aramInfo=None):
        self.header.updateChampion(championId, icon, aramInfo)
        if self.jungleSamples is not None:
            self.setJungleSamples(self.jungleSamples)

    def setStreamAlias(self, alias):
        self.header.setStreamAlias(alias)
        # An open report and its cached title must follow the same privacy setting.
        name = self.header.nameWithTag()
        if self.jungleSection.samples is not None and self.jungleSection.player != name:
            self.jungleSection.dismiss()
            self.jungleSection.player = name
            self.setJungleSamples(self.jungleSamples)

    def hideJungle(self):
        self.jungleKey = self.jungleSamples = None
        self.jungleChampionId = 0
        self.jungleSection.clear()

    def setJungleGuess(self, guess):
        self.jungleSection.setGuess(guess)
        if guess is not None and guess.championId != self.jungleChampionId:
            self.jungleChampionId = guess.championId
            if self.jungleSamples is not None:
                self.setJungleSamples(self.jungleSamples)

    def jungleChampion(self):
        champions = self.header.championId, self.jungleChampionId
        # a guess follows its slot, which a trade changes before the header knows
        return (champions[1] or champions[0]) if self.jungleSection.guess else (champions[0] or champions[1])

    def setJungleSamples(self, samples):
        self.jungleSamples = samples
        self.jungleSection.setSamples(samples, self.jungleChampion(),
                                      getattr(connector.manager, 'champs', {}),
                                      self.header.nameWithTag(), getattr(self.parent(), 'blueSide', None))
        self.jungleSection.show()

    def updateTeamColor(self, team):
        self.header.updateTeamColor(team)

    def refreshScores(self):
        self.header.refreshScores()
        for row in self.gameRows:
            row.refreshScores()


def winRateColor(winRate):
    if winRate >= 60:
        return QColor(240, 111, 0)
    elif winRate >= 50:
        return QColor(0, 163, 80)
    elif winRate < 45:
        return QColor(191, 36, 42)

    return None


def colorSpan(text, color=None, bold=False):
    """富文本片段; 富文本里的颜色不受主题 QSS 的 QLabel color 影响"""
    style = []
    if color is not None:
        style.append(f"color: {color.name()}")
    if bold:
        style.append("font-weight: bold")

    if not style:
        return text

    return f"<span style='{'; '.join(style)}'>{text}</span>"


def winRateText(wins, losses):
    total = wins + losses
    if not total:
        return "--"

    winRate = round(wins / total * 100)
    return f"{colorSpan(f'{winRate}%', winRateColor(winRate), bold=True)} ({wins}W {losses}L)"


def shortModeName(game):
    """短模式名: 单双 / 灵活区分开, 其余模式名过长时截断 (完整名在悬浮提示里)"""
    queueId = game.get('queueId')
    if queueId == 420:
        return QCoreApplication.translate("GameRow", "Solo")
    if queueId == 440:
        return QCoreApplication.translate("GameRow", "Flex")

    name = (game.get('name') or "").replace("排位赛 ", "")
    if not name:
        # 新 / 限时模式在队列表里可能没有名字, 退回 gameMode 或队列号
        gameMode = game.get('gameMode')
        name = gameMode.title() if gameMode else \
            QCoreApplication.translate("GameRow", "Queue %1").replace("%1", str(queueId))

    # 卡片上位置有限: "ARAM: Mayhem" 取冒号后, "Normal (Draft Pick)" 取第一个词
    if ':' in name:
        name = name.split(':', 1)[1].strip()
    name = name.split(' (')[0]

    return name if len(name) <= 8 else name[:7] + "…"


def shortNumber(n):
    if n >= 1000000:
        return f"{n / 1000000:.2f}M"
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def fitRuns(runs, maxWidth, *, elideFirst=False):
    """
    runs: [(text, font, color, group)]; group 为假是必显示的段, 为真 (True 或组号) 的段
    放不下时整组一起丢 (先丢组号最大 / 最靠后的组, 标签和数值不会只剩一半),
    仍放不下时截短最后一段，或截短开头的英雄名，保留末尾的场次和胜率。
    """
    def width(rs):
        return sum(QFontMetrics(f).horizontalAdvance(t) for t, f, _, _ in rs)

    runs = list(runs)
    dropped = False
    while width(runs) > maxWidth and any(r[3] for r in runs):
        groups = [(int(r[3]), i) for i, r in enumerate(runs) if r[3]]
        group = max(groups)[0]
        last = max(i for g, i in groups if g == group)
        runs = [r for i, r in enumerate(runs)
                if not (r[3] and int(r[3]) == group and (group > 1 or i == last))]
        dropped = True

    if runs and width(runs) > maxWidth:
        index = 0 if elideFirst else -1
        text, font, color, optional = runs[index]
        room = maxWidth - width(runs[1:] if elideFirst else runs[:-1])
        runs[index] = (QFontMetrics(font).elidedText(text, Qt.ElideRight, max(int(room), 0)),
                       font, color, optional)
        dropped = True

    return runs, dropped


def paintRuns(p, x, y, h, runs):
    for text, font, color, _ in runs:
        p.setFont(font)
        p.setPen(color)
        p.drawText(QRectF(x, y, 2000, h), Qt.AlignLeft | Qt.AlignVCenter, text)
        x += QFontMetrics(font).horizontalAdvance(text)
    return x


class ComposedCardMixin:
    """
    给自绘的 ColorAnimationFrame 子类用: 背景 (含悬浮动画色) + 描边 + 内容合成一张缓存图,
    每帧只贴这一张. 背景色只在悬浮动画时变化, 那几帧才重新合成.

    同时不再用样式表画边框: ColorAnimationFrame.setColor 原本每次都 setStyleSheet,
    让 Qt 的样式表引擎在每次重绘时为每一行画一遍边框, 滚动时代价很高.
    子类需实现 _contentPixmap() 返回内容图 (透明底), 并在重画内容时递增 self._contentVersion.
    """

    RADIUS = 6

    def setColor(self, c1, c2, c3, c4):
        self.normalBackgroundColor = c1
        self.hoverBackgroundColor = c2
        self.pressedBackgroundColor = c3
        self._borderColor = c4
        self._composedKey = None
        try:
            self._updateBackgroundColor()
        except Exception as e:
            logger.warning(f"card background update failed: {type(e).__name__}", "GameInfoInterface")
            return

    def _composed(self):
        content = self._contentPixmap()
        bg = self.backgroundColor
        border = getattr(self, '_borderColor', None) or QColor(0, 0, 0, 0)
        # 内容版本号由子类在重画内容时递增 (QPixmap.cacheKey 在这里不可靠, 实测每次都变)
        key = (bg.rgba(), border.rgba(), getattr(self, '_contentVersion', 0))
        if key == getattr(self, '_composedKey', None):
            return self._composedPixmap

        dpr = self.devicePixelRatioF()
        out = QPixmap(content.size())
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.transparent)

        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0, 0, self.width(), self.height()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(border, 1))
        p.setBrush(bg)
        p.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
        p.drawPixmap(0, 0, content)
        p.end()

        self._composedPixmap, self._composedKey = out, key
        return out

    def paintEvent(self, e):
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._composed())
        painter.end()


class PlayerHeader(ComposedCardMixin, ColorAnimationFrame):
    """
    一列顶部的玩家卡片, 整卡自绘, 固定高度 (每行一个固定槽位, 没数据就空着),
    这样同一队 5 列的卡片一样高, 下面的近期对局逐行对齐.

        [头像]   名字
        [熟练度] 账号等级  #tag
        [徽章]  Diamond II  55 LP
                455W ▬▬▬▬▬▭▭ 463L   50%
        Peak  Master 412 LP
        Last season  Diamond I 62 LP
        Flex  Diamond I 75 LP  55%
        Recent  KDA 2.27  40%  4W 6L
        (★ Main champion) (↓ 3L streak)  1 remake  2 MVP  2 SVP   BOT 6
        Pick Ahri  M45 210k  2G 50% 3.4 KDA
        Score 6.79                 Last teammate
        CS/m 7.2    Dmg 26%    Taken 23%
    """

    BASE_HEIGHT = 254
    HEIGHT = 354
    PAD = 10
    AVATAR = 56

    def __init__(self, info: dict, aramInfo=None, parent=None):
        super().__init__(type='default', parent=parent)
        self._pressedBackgroundColor = self._hoverBackgroundColor
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setMouseTracking(True)

        self.info = info
        self.gamesInfo = [g for g in info.get('gamesInfo') or [] if g]
        self.mastery = info.get('mastery') or {}
        self.championId = info.get('championId') or 0
        self.summary = summarizeGames(self.gamesInfo, self.championId)
        self.rating = recentRating(self.gamesInfo, isJungler=bool(self.info.get('isJungler')))

        self.avatar = RoundLevelAvatar(info['icon'],
                                       info['xpSinceLastLevel'],
                                       info['xpUntilNextLevel'],
                                       self.AVATAR, aramInfo=aramInfo)
        self.avatar.setParent(self)
        self.avatar.move(self.PAD, self.PAD)

        # 头像下沿只放英雄熟练度，账号等级和玩家名一起绘制
        self.masteryPill = TagPill("", "#3b4a6b", 10, self)
        self.masteryPill.setVisible(False)

        solo, flex = info['rankInfo']['solo'], info['rankInfo']['flex']
        self.solo, self.flex = solo, flex
        self.setSeasonRanks({})
        self.soloEmblem = QPixmap(rankEmblemPath(solo.get('tierKey'))) \
            if tierText(solo.get('tierKey'), solo.get('division')) else QPixmap()
        self.flexEmblem = rankMiniPixmap(flex.get('tierKey')) \
            if tierText(flex.get('tierKey'), flex.get('division')) else QPixmap()

        self.nameRect = QRect()
        self._streamAlias = None
        self._encounter = None
        self.premadeTeam = None
        self.savedNote = ''
        self.tips = []          # [(QRect, text)]
        self._cache = None
        self._cacheKey = None

        self.__updateMasteryPill()

    # ---------------- 对外 ----------------

    def nameWithTag(self):
        if self._streamAlias is not None:
            return self._streamAlias
        tag = self.info.get('tagLine')
        return f"{self.info['name']}#{tag}" if tag else self.info['name']

    def setStreamAlias(self, alias):
        if alias == self._streamAlias:
            return
        self._streamAlias = alias
        self.setAccessibleName(alias or "")
        self.setCursor(Qt.ArrowCursor)
        self.tips.clear()
        RichToolTip.hideText()
        self._syncAvatarPrivacy()
        self._cacheKey = None
        self.update()

    def _syncAvatarPrivacy(self):
        private = self._streamAlias is not None
        self.avatar.setVisible(not private or bool(self.championId))
        self.avatar.progressRing.setVisible(not private)

    def updateChampion(self, championId, icon, aramInfo=None):
        self.avatar.updateIcon(icon)
        self.avatar.updateAramInfo(aramInfo)

        self.championId = championId
        self._syncAvatarPrivacy()
        self.summary = summarizeGames(self.gamesInfo, championId)
        self._cacheKey = None
        self.__updateMasteryPill()
        self.update()

    def updateTeamColor(self, team):
        if team in [0, 1]:
            self.setType(f"team{team+1}")

    def setPlayerTags(self, team, note):
        if (team, note) != (self.premadeTeam, self.savedNote):
            self.premadeTeam, self.savedNote = team, note
            self._cacheKey = None
            self.update()

    def setEncounter(self, kind):
        if kind != self._encounter:
            self._encounter = kind
            self.tips.clear()
            RichToolTip.hideText()
            self._cacheKey = None
            self.update()

    def hasRatingSection(self):
        shownEncounter = self._encounter and self._streamAlias is None
        return bool(shownEncounter or (self.rating and
                    (self.rating['total'] is not None or self.rating['tags'])))

    def setSeasonRanks(self, ranks):
        """ranks: OP.GG's season ranks by queue (peak_rank.fetchRanks), {} while there are none"""
        self.season = peak_rank.ofPlayer(self.solo, ranks.get('RANKED_SOLO_5x5'),
                                         rank_history.history(self.info['puuid']))
        self._cacheKey = None
        self.update()

    def refreshScores(self):
        """Refresh the rating, tags and badges after complete games arrive."""
        self.summary = summarizeGames(self.gamesInfo, self.championId)
        self.rating = recentRating(self.gamesInfo, isJungler=bool(self.info.get('isJungler')))
        self._cacheKey = None
        self.update()

    # ---------------- 交互 ----------------

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            for rect, text in self.tips:
                if rect.contains(e.pos()) and text:
                    RichToolTip.showText(e.globalPos(), text, self, rect)
                    return True
            RichToolTip.hideText()
            e.ignore()
            return True
        return super().event(e)

    def mouseMoveEvent(self, e):
        clickable = self._streamAlias is None and self.nameRect.contains(e.position().toPoint())
        self.setCursor(Qt.PointingHandCursor if clickable else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._streamAlias is None and self.nameRect.contains(e.position().toPoint()):
            signalBus.toCareerInterface.emit(self.info['puuid'])
            e.accept()
            return
        super().mouseReleaseEvent(e)

    # ---------------- 绘制 ----------------

    def __updateMasteryPill(self):
        mastery = self.mastery.get(self.championId) if self.championId else None
        if not mastery:
            self.masteryPill.setVisible(False)
            return

        self.masteryPill.setText(f"M{mastery['level']}")
        self.masteryPill.setToolTip(
            self.tr("Mastery %1, %2 pts").replace("%1", str(mastery['level']))
            .replace("%2", f"{mastery['points']:,}"))
        self.masteryPill.adjustSize()
        self.masteryPill.move(self.PAD + (self.AVATAR - self.masteryPill.width()) // 2,
                              self.PAD + self.AVATAR - self.masteryPill.height() + 2)
        self.masteryPill.setVisible(True)
        self.masteryPill.raise_()

    def _contentPixmap(self):
        return self.__content()

    def __drawRating(self, p, pal, dark, tips):
        pad, right = self.PAD, self.width() - self.PAD
        room = right - pad
        if room <= 12 or self.height() == self.BASE_HEIGHT:
            return

        height, gap = 20, 5
        font, bold = textFont(14), textFont(14, True)
        metrics = QFontMetrics(font)

        def width(text):
            return min(metrics.horizontalAdvance(text) + 12, room)

        def chip(rect, label, tip, *, selected=False, fill=True):
            chipFont = bold if selected else font
            chipMetrics = QFontMetrics(chipFont)
            budget = rect.width() - (12 if fill else 0)
            shown = (label if chipMetrics.horizontalAdvance(label) <= budget else
                     chipMetrics.elidedText(label, Qt.ElideRight, budget))
            fg = QColor('#d8f5fc' if dark else '#164956') if selected else pal['ink']
            if fill:
                p.setPen(Qt.NoPen)
                p.setBrush(pal['hairline'])
                p.drawRoundedRect(rect, 4, 4)
            p.setPen(fg)
            p.setFont(chipFont)
            p.drawText(rect, Qt.AlignCenter, shown)
            tips.append((rect, tip or label))

        tags = recentTags(self.rating)
        relation = None
        if self._streamAlias is None:
            fate = self._encounter
            if fate == 'ally':
                relation = (self.tr("Last teammate"),
                            self.tr("You played on the same team in the most recent match."))
            elif fate == 'enemy':
                relation = (self.tr("Last opponent"),
                            self.tr("You played on opposite teams in the most recent match."))
            elif fate == 'met':
                relation = (self.tr("Met before"), self.tr("You have played in a match with this player."))

        x, y = pad, 256
        score = scoreLabel(self.rating)
        if score:
            scoreWidth = min(QFontMetrics(bold).horizontalAdvance(score), room)
            chip(QRect(x, y, scoreWidth, height), score, scoreTip(self.rating), selected=True, fill=False)
            x += scoreWidth + gap
        if relation:
            relationWidth = metrics.horizontalAdvance(relation[0])
            if x + relationWidth <= right:
                relationX = right - relationWidth if score else x
                chip(QRect(relationX, y, relationWidth, height), *relation, fill=False)
            else:
                tags = [relation, *tags]
        if not tags:
            return

        placed = []
        x, y = pad, 280
        for label, tip in tags:
            size = width(label)
            if x + size > right:
                x, y = pad, y + height + 2
            if y + height > self.HEIGHT - pad:
                break
            rect = QRect(x, y, size, height)
            placed.append((rect, label, tip))
            x += size + gap

        hidden = len(tags) - len(placed)
        if hidden:
            # Use the remaining space for a count and the evidence behind the hidden tags.
            overflowY = placed[-1][0].y()
            while placed and placed[-1][0].y() == overflowY:
                end = placed[-1][0].x() + placed[-1][0].width() + gap
                if end + width(f'+{hidden}') <= right:
                    break
                placed.pop()
                hidden += 1
            overflow = f'+{hidden}'
            shownWidth = width(overflow)
            details = [label if tip == label else f"{label}  ·  {tip.replace(chr(10), '  ·  ')}"
                       for label, tip in tags[-hidden:]]
            placed.append((QRect(right - shownWidth, overflowY, shownWidth, height),
                           overflow, "\n".join(details)))
        for rect, label, tip in placed:
            chip(rect, label, tip)

    def __content(self):
        dark = isDarkTheme()
        pal = palette(dark)
        dpr = self.devicePixelRatioF()
        winC, loseC = resultColor('win'), resultColor('lose')
        key = (self.width(), self.height(), dpr, dark, winC.rgba(), loseC.rgba(), self.championId)
        if key == self._cacheKey:
            return self._cache

        ink, muted = pal['ink'], pal['muted']
        out = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.transparent)

        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                         | QPainter.TextAntialiasing)

        w, pad = self.width(), self.PAD
        tips = []
        info, solo, flex, summary = self.info, self.solo, self.flex, self.summary

        def line(x, y, h, runs, tip=None, *, short=None, elideFirst=False):
            """short: the runs with a shorter rank name, drawn when `runs` do not all fit; what still
            does not fit is cut from their first text, never from the LP"""
            fitted, dropped = fitRuns(runs, w - pad - x, elideFirst=elideFirst)
            if dropped and short:
                fitted, _ = fitRuns(short, w - pad - x, elideFirst=True)
            end = paintRuns(p, x, y, h, fitted)
            if dropped:
                full = "".join(r[0] for r in runs).strip()
                tip = f"{tip}\n{full}" if tip else full
            if tip:
                tips.append((QRect(int(x), int(y), int(w - pad - x), int(h)), tip))
            return end

        # 名字 (预组队上一局的队友 / 对手着色) + tag
        private = self._streamAlias is not None
        savedNote = "" if private else self.savedNote
        fate = None if private else info.get("fateFlag")
        nameColor = QColor("#bf242a") if fate == "enemy" else \
            QColor("#057748") if fate == "ally" else ink
        nx = pad + self.AVATAR + 10
        nameY = 7 if self.premadeTeam or savedNote else 14
        lock = "" if private or info.get("isPublic", True) else " 🔒"
        nameFont = textFont(15, True)
        metrics = QFontMetrics(nameFont)
        displayName = self._streamAlias if private else info['name']
        name = metrics.elidedText(displayName, Qt.ElideRight, w - pad - nx - metrics.horizontalAdvance(lock)) + lock
        p.setFont(nameFont)
        p.setPen(nameColor)
        p.drawText(QRectF(nx, nameY, w - pad - nx, 22), Qt.AlignLeft | Qt.AlignVCenter, name)
        self.nameRect = QRect(nx, nameY, metrics.horizontalAdvance(name) + 2, 22)
        nameTip = self.nameWithTag()
        if not private and info.get("recentlyChampionName"):
            nameTip += "\n" + str(info["recentlyChampionName"])
        tips.append((self.nameRect, nameTip))
        if not private:
            level = QCoreApplication.translate("GameRow", "Level: %1").replace("%1", str(info["level"]))
            identity = [(level, textFont(14, True), ink, False)]
            if info.get('tagLine'):
                identity.append((f"  #{info['tagLine']}", textFont(14), muted, False))
            line(nx, nameY + 22, 18, identity)

        if self.premadeTeam or savedNote:
            x = nx
            font = textFont(11, True)
            metrics = QFontMetrics(font)

            def badge(label, background, foreground, tip):
                nonlocal x
                text = metrics.elidedText(label, Qt.ElideRight, w - pad - x - 10)
                rect = QRect(x, 49, metrics.horizontalAdvance(text) + 10, 18)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(background))
                p.drawRoundedRect(rect, 4, 4)
                p.setPen(QColor(foreground))
                p.setFont(font)
                p.drawText(rect, Qt.AlignCenter, text)
                tips.append((rect, tip))
                x = rect.right() + 5

            if self.premadeTeam:
                team = self.premadeTeam
                color = PREMADE_COLORS[dark][ord(team) - ord('A')]
                badge(self.tr("Team %1").replace("%1", team), color,
                      'black' if dark and team not in 'FG' else 'white',
                      self.tr("Premade team %1").replace("%1", team))
            if savedNote:
                badge(savedNote, '#49914d', 'white', f"<span>{html.escape(savedNote)}</span>")

        # 单双排: 徽章 + 段位 + 胜点
        y = 74
        if not self.soloEmblem.isNull():
            p.drawPixmap(QRectF(pad - 4, y - 4, 44, 44).toRect(), self.soloEmblem)
        tx = pad + 44
        tier = tierText(solo.get('tierKey'), solo.get('division'))
        if tier:
            lp = solo.get('lp')
            points = (f"  {lp} LP" if lp not in ("", None) else "", numberFont(14, 400), muted, False)
            line(tx, y, 22, [(tier, numberFont(16), ink, False), points], self.tr("Ranked Solo / Duo"),
                 short=[(shortRankText(solo['tierKey'], solo.get('division')), numberFont(16), ink, False), points])
        else:
            line(tx, y, 22, [(self.tr("Unranked"), textFont(14, True), muted, False)],
                 self.tr("Ranked Solo / Duo"))

        # 赛季胜负条 (其他玩家 LCU 常把负场给 0, 那时只写胜场)
        y = 98
        wins, losses = solo.get('wins', 0), solo.get('losses', 0)
        if losses:
            rate = wins / (wins + losses)
            rateText = f"{round(rate * 100)}%"
            rateFont = numberFont(14)
            rateW = QFontMetrics(rateFont).horizontalAdvance(rateText)
            bar = QRectF(tx, y + 2, max(w - pad - tx - rateW - 8, 40), 16)
            path = QPainterPath()
            path.addRoundedRect(bar, 4, 4)
            p.save()
            p.setClipPath(path)
            p.fillRect(bar, loseC)
            p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * rate, bar.height()), winC)
            p.restore()
            small = numberFont(11)
            p.setFont(small)
            p.setPen(QColor(255, 255, 255))
            p.drawText(bar.adjusted(5, 0, -5, 0), Qt.AlignLeft | Qt.AlignVCenter, f"{wins}W")
            p.drawText(bar.adjusted(5, 0, -5, 0), Qt.AlignRight | Qt.AlignVCenter, f"{losses}L")
            p.setFont(rateFont)
            p.setPen(winRateColor(round(rate * 100)) or ink)
            p.drawText(QRectF(w - pad - rateW, y, rateW, 20), Qt.AlignRight | Qt.AlignVCenter,
                       rateText)
        elif wins:
            line(tx, y, 20, [(f"{wins}W", numberFont(14), ink, False),
                             ("  " + self.tr("this season"), textFont(14), muted, True)])

        # 赛季最高 / 上赛季: 各占一行, 放不下时缩写段位名 (胜点不省略)
        peak, last = seasonRankTexts(self.season)
        for y, label, (value, short), tip in ((119, self.tr("Peak"), peak, peakTip(self.season)),
                                              (137, self.tr("Last season"), last, "")):
            if value:
                name = (label + "  ", textFont(14), muted, False)
                line(pad, y, 18, [name, (value, textFont(14, True), ink, False)], tip,
                     short=[name, (short, textFont(14, True), ink, False)])

        # 灵活组排
        y = 162
        fx = pad
        if not self.flexEmblem.isNull():
            p.drawPixmap(QRectF(pad, y + 1, 18, 18).toRect(), self.flexEmblem)
            fx += 22
        flexTier = tierText(flex.get('tierKey'), flex.get('division'))
        label = (self.tr("Flex") + "  ", textFont(14), muted, False)
        if flexTier:
            lp, fw, fl = flex.get('lp'), flex.get('wins', 0), flex.get('losses', 0)
            points = f" {lp} LP" if lp not in ("", None) else ""
            rate = []
            if fl:
                fr = round(fw / (fw + fl) * 100)
                rate = [(f"  {fr}%", numberFont(14), winRateColor(fr) or ink, True)]
            elif fw:
                rate = [(f"  {fw}W", numberFont(14, 400), muted, True)]
            runs, short = ([label, (name + points, textFont(14, True), ink, False)] + rate
                           for name in (flexTier, shortRankText(flex['tierKey'], flex.get('division'))))
        else:
            runs, short = [label, (self.tr("Unranked"), textFont(14), muted, False)], None
        line(fx, y, 20, runs, self.tr("Ranked Flex"), short=short)

        # 分隔线
        p.setPen(QPen(pal['hairline'], 1))
        p.drawLine(QPointF(pad, 187.5), QPointF(w - pad, 187.5))

        # 近期: KDA + 胜率
        y = 193
        k, d, a = info['kda']
        kda = (k + a) / max(d, 1)
        rw, rl = info.get('wins', 0), info.get('losses', 0)
        runs = [(self.tr("Recent") + "  ", textFont(14), muted, False),
                (f"{kda:.2f}", numberFont(14), kdaColor(kda) or ink, False),
                (" KDA", textFont(14), muted, False)]
        if rw + rl:
            rr = round(rw / (rw + rl) * 100)
            runs += [(f"   {rr}%", numberFont(14), winRateColor(rr) or ink, False),
                     (f"  {rw}W {rl}L", numberFont(14, 400), muted, True)]
        line(pad, y, 18, runs, self.tr("Recent games (remakes excluded)"))

        # 标记: Insights 胶囊 (绝活, 连胜 / 连败), 之后是重开 / MVP / SVP 次数, 常用分路的文字.
        # 放不下时从最不重要的一端丢 (先文字, 再胶囊), 悬浮整行列出被省略的内容
        y = 213
        pillH, pillFont, gap = 18, textFont(14, True), 4
        pills = []      # [[文字, 窄卡片上的短文字, 图标, 底色, 悬浮提示]]
        for insight in playerInsights(summary, self.mastery, self.championId):
            fill = pillColor(winC) if insight['tone'] == 'good' else pillColor(loseC, muted=True)
            if insight['kind'] == 'main':
                fill = pillColor(pal['gold'])
                label = self.tr("Main champion")
                reasons = [label]
                if insight['byMastery']:
                    reasons.append(self.tr("Highest mastery: %1 pts")
                                   .replace("%1", f"{insight['points']:,}"))
                if insight['byShare']:
                    reasons.append(self.tr("%1 of the last %2 games")
                                   .replace("%1", str(insight['games']))
                                   .replace("%2", str(insight['total'])))
                pills.append([label, self.tr("Main"), 'star', fill, "\n".join(reasons)])
            else:
                n, win = str(insight['count']), insight['result'] == 'win'
                label = (self.tr("%1W streak") if win else self.tr("%1L streak")).replace("%1", n)
                tip = (self.tr("Won the last %1 games") if win
                       else self.tr("Lost the last %1 games")).replace("%1", n)
                pills.append([label, label, 'up' if win else 'down', fill, tip])

        texts = fitPills([(pl[0], pl[1]) for pl in pills], w - 2 * pad,
                         lambda i, t: tagWidth(t, pillFont, pillH, pills[i][2]), gap)
        shown = [[t] + pl[1:] for t, pl in zip(texts, pills)]

        x = pad
        for label, _, icon, fill, tip in shown:
            pw = tagWidth(label, pillFont, pillH, icon)
            rect = QRectF(x, y, pw, pillH)
            drawTag(p, rect, label, fill, pillFont, pal, icon)
            tips.append((rect.toRect(), tip))
            x += pw + gap
        if shown:
            x += 2

        items = []
        if info.get('remakes', 0):
            items.append((self.tr("%1 remake").replace("%1", str(info['remakes'])),
                          textFont(14), muted))
        if summary['mvp']:
            items.append((f"{summary['mvp']} MVP", textFont(14, True), pal['gold']))
        if summary['svp']:
            items.append((f"{summary['svp']} SVP", textFont(14, True), QColor('#8e6bd8')))
        for position, count in summary['positions'][:2]:
            items.append((f"{translatePositionKey(position)} {count}", textFont(14), muted))
        fitted, _ = fitRuns([(("   " if i else "") + t, f, c, True)
                             for i, (t, f, c) in enumerate(items)], w - pad - x)
        paintRuns(p, x, y, 18, fitted)

        hidden = [pl[0] for pl in pills[len(shown):]] + [t for t, _, _ in items[len(fitted):]]
        if hidden:
            tips.append((QRect(pad, y, w - 2 * pad, 18), "\n".join(hidden)))

        # 当前所选英雄: 熟练度 + 近期战绩
        y = 233
        if self.championId:
            champ = connector.manager.champs.get(self.championId, "") \
                if getattr(connector, 'manager', None) else ""
            runs = [(self.tr("Pick") + (f" {champ}" if champ else ""), textFont(14), muted, False)]
            mastery = self.mastery.get(self.championId)
            if mastery:
                runs.append((f"  M{mastery['level']} {shortNumber(mastery['points'])}",
                             numberFont(14), pal['gold'], True))
            current = summary['currentChampion']
            if current:
                games = current['wins'] + current['losses']
                cr = round(current['wins'] / games * 100) if games else 0
                runs += [("  " + self.tr("%1G").replace("%1", str(current['games'])) + " ",
                          numberFont(14, 400), muted, False),
                         (f"{cr}%", numberFont(14), winRateColor(cr) or ink, False),
                         (f"  {current['kda']:.1f} KDA", numberFont(14, 400), muted, True)]
            else:
                runs.append(("  " + self.tr("no recent games"), textFont(14), muted, False))
            line(pad, y, 18, runs, elideFirst=True)

        self.__drawRating(p, pal, dark, tips)
        p.end()

        self.tips = tips
        self._cache, self._cacheKey = out, key
        self._contentVersion = getattr(self, '_contentVersion', 0) + 1
        return out


class GameRow(ComposedCardMixin, ColorAnimationFrame):
    """
    近期一局 (OP.GG 风格), 整行自绘:

        [英雄]  K / D / A              KP 55%
                2.83 KDA        305 CS (8.1)
        [物品 x 7]                     Solo
        [Double kill] [MVP]      10/19 · 27m

    对局信息页一次有 5 x 11 行; 用子控件拼时整页约 1300 个控件, 滚动每帧都要逐个重绘
    (实测约 50ms / 帧, 明显卡顿). 现在每行只有一个控件, 内容画进缓存图, 滚动时只贴图;
    物品详情靠鼠标位置命中物品格子后弹出.
    """

    HEIGHT = 92
    MARGIN = 8
    ICON = 34
    ITEM = 20

    def __init__(self, game, parent=None):
        if game['remake']:
            type = 'remake'
        elif game['win']:
            type = 'win'
        else:
            type = 'lose'

        super().__init__(type=type, parent=parent)
        self._pressedBackgroundColor = self._hoverBackgroundColor
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setMinimumWidth(196)

        self.game = game
        self.gameId = game['gameId']
        self.remake = game['remake']

        self.championPixmap = QPixmap(game['championIcon']) \
            if game.get('championIcon') else QPixmap()
        itemIds = game.get('itemIds') or [0] * len(game.get('itemIcons', []))
        self.items = [(QPixmap(icon) if icon else QPixmap(), itemId)
                      for icon, itemId in zip(game.get('itemIcons', []), itemIds)]
        self.kda = (game['kills'] + game['assists']) / max(game['deaths'], 1)

        secs = game.get('durationSecs') or 0
        minutes = secs / 60
        cs = game.get('cs', 0)
        self.csTotal = self.tr("%1 CS").replace("%1", str(cs))
        self.csText = self.csTotal + (f" ({cs / minutes:.1f})" if minutes >= 1 else "")
        self.modeText = shortModeName(game)
        self.dateText = game['shortTime'] + (
            " · " + self.tr("%1m").replace("%1", str(int(minutes))) if secs else "")

        self.itemRects = []

        self._cache = None
        self._cacheKey = None
        self.__scoreFields()

    def __scoreFields(self):
        """标签 / 参团率 / 评分说明: 依赖后补的评分 (见 GameInfoInterface.__fillScoresLater)"""
        game = self.game
        self.tags = gameTags(game)
        kp = game.get('kp')
        self.kpValue = f"{round(kp * 100)}%" if kp is not None else ""
        self.kpText = self.tr("KP %1").replace("%1", self.kpValue) if self.kpValue else ""
        self.rowTip = self.__rowTip(game)

    def refreshScores(self):
        self.__scoreFields()
        self._cacheKey = None
        self.update()

    def __rowTip(self, game):
        tips = [game['name'], game.get('time', '')]
        if game.get('position'):
            tips.append(self.tr("Position: %1").replace("%1", str(game['position'])))
        if game.get('duration'):
            tips.append(self.tr("Duration: %1").replace("%1", str(game['duration'])))
        if game.get('champLevel'):
            tips.append(self.tr("Level: %1").replace("%1", str(game['champLevel'])))
        tips.extend([self.kpText, self.csText])
        tips.append(self.tr("Damage: %1").replace("%1", shortNumber(game.get('damage', 0))))
        tips.append(self.tr("Gold: %1").replace("%1", shortNumber(game.get('gold', 0))))
        tips.append(self.tr("Vision: %1").replace("%1", str(game.get('visionScore', 0))))
        if game.get('scoreRank'):
            score = "" if game.get('opScore') is None else f"{game['opScore']:.1f}  "
            tips.append(self.tr("Match score: %1").replace(
                "%1", score + f"(#{game['scoreRank']} / {game['scorePlayers']})"))
            tips.append(self.tr(
                "MVP: best score on the winning team, SVP: best on the losing team"))
        if not game.get('remake'):
            tips.append(matchRatingTip(game.get('rating')))
        return "\n".join(t for t in tips if t)

    def event(self, e):
        # 悬浮提示: 指在物品格子上显示物品详情, 其余位置显示本局概要
        if e.type() == QEvent.ToolTip:
            pos = e.pos()
            for rect, itemId in self.itemRects:
                if rect.contains(pos):
                    html = itemTooltipHtml(itemId)
                    if html:
                        RichToolTip.showText(e.globalPos(), html, self, rect)
                        return True
            RichToolTip.showText(e.globalPos(), self.rowTip, self, self.rect())
            return True

        return super().event(e)

    def _contentPixmap(self):
        return self.__content()

    @staticmethod
    def __font(size, bold=False):
        font = QFont(['Segoe UI', 'Microsoft YaHei'])
        font.setPixelSize(size)
        font.setBold(bold)
        return font

    def __content(self):
        dark = isDarkTheme()
        deaths = deathsColor()
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, dark, deaths.rgba())
        if key == self._cacheKey:
            return self._cache

        fg = QColor(255, 255, 255) if dark else QColor(0, 0, 0)
        sub = QColor(255, 255, 255, 153) if dark else QColor(0, 0, 0, 153)

        out = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.transparent)

        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                         | QPainter.TextAntialiasing)

        m, w = self.MARGIN, self.width()

        # 左侧的数字、物品和标签都可能变宽，右侧只用这一行剩余的空间。
        def rightText(left, y, height, text, *shorter):
            room = max(0, w - m - left - 4)
            metrics = p.fontMetrics()
            for candidate in (text, *shorter):
                if metrics.horizontalAdvance(candidate) <= room:
                    break
            else:
                candidate = metrics.elidedText(text, Qt.ElideRight, room)
            p.drawText(QRectF(w - m - room, y, room, height), Qt.AlignRight | Qt.AlignVCenter, candidate)

        # 英雄头像: 圆形, 金色描边 (同 RoundIcon(..., 34, 2, 2))
        iconRect = QRectF(m, 6, self.ICON, self.ICON)
        if not self.championPixmap.isNull():
            src = self.championPixmap.copy(2, 2, self.championPixmap.width() - 4,
                                           self.championPixmap.height() - 4)
            p.save()
            clip = QPainterPath()
            clip.addEllipse(iconRect)
            p.setClipPath(clip)
            p.drawPixmap(iconRect.toRect(), src)
            p.restore()
            p.setPen(QPen(QColor(120, 90, 40), 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(iconRect)

        # K / D / A + KDA
        x = m + self.ICON + 8
        bold15 = self.__font(15, True)
        regular15 = self.__font(15)
        for text, font, color in ((str(self.game['kills']), bold15, fg),
                                  (" / ", regular15, sub),
                                  (str(self.game['deaths']), bold15, deaths),
                                  (" / ", regular15, sub),
                                  (str(self.game['assists']), bold15, fg)):
            p.setFont(font)
            p.setPen(color)
            p.drawText(QRectF(x, 6, 200, 20), Qt.AlignLeft | Qt.AlignVCenter, text)
            x += QFontMetrics(font).horizontalAdvance(text)

        p.setFont(self.__font(14))
        p.setPen(fg)
        rightText(x, 6, 20, self.kpText, f"KP {self.kpValue}", self.kpValue)

        ratioColor = (None if self.remake else kdaColor(self.kda)) or sub
        ratio = f"{self.kda:.2f} KDA"
        x = m + self.ICON + 8
        p.setFont(self.__font(14))
        p.setPen(ratioColor)
        p.drawText(QRectF(x, 26, 120, 18), Qt.AlignLeft | Qt.AlignVCenter, ratio)
        p.setPen(sub)
        rightText(x + p.fontMetrics().horizontalAdvance(ratio), 26, 18, self.csText, self.csTotal)

        # 物品
        self.itemRects = []
        y = 6 + self.ICON + 4
        for i, (pixmap, itemId) in enumerate(self.items):
            rect = QRectF(m + i * (self.ITEM + 1), y, self.ITEM, self.ITEM)
            if not pixmap.isNull():
                p.save()
                clip = QPainterPath()
                clip.addRoundedRect(rect, 3, 3)
                p.setClipPath(clip)
                p.drawPixmap(rect.toRect(), pixmap)
                p.restore()
            self.itemRects.append((rect.toRect(), itemId))

        p.setFont(self.__font(14))
        p.setPen(sub)
        itemsEnd = self.itemRects[-1][0].right() + 1 if self.itemRects else m
        rightText(itemsEnd, y, self.ITEM, self.modeText)

        # 标签胶囊 + 日期
        y += self.ITEM + 4
        x = m
        pillFont = self.__font(11, True)
        p.setFont(pillFont)
        metrics = QFontMetrics(pillFont)
        for text, color in self.tags:
            rect = QRectF(x, y, metrics.horizontalAdvance(text) + 14, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(rect, 8, 8)
            p.setPen(QColor(255, 255, 255))
            p.drawText(rect, Qt.AlignCenter, text)
            x += rect.width() + 4

        p.setFont(self.__font(14))
        p.setPen(sub)
        rightText(x - 4, y, 18, self.dateText, self.game['shortTime'])

        p.end()

        self._cache, self._cacheKey = out, key
        self._contentVersion = getattr(self, '_contentVersion', 0) + 1
        return out


class ChampionStatRow(QWidget):
    """近期英雄一行 (自绘): 头像 | KDA | 场次 | 胜率 | 熟练度"""

    HEIGHT = 30

    def __init__(self, item, mastery=None, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.item = item
        self.mastery = mastery
        self.icon = QPixmap(item['icon']) if item.get('icon') else QPixmap()

        name = connector.manager.champs.get(item['championId'], "") \
            if getattr(connector, 'manager', None) else ""
        tip = f"{name}  {item['wins']}W {item['losses']}L, {item['kda']:.2f} KDA".strip()
        if mastery:
            tip += "\n" + self.tr("Mastery %1, %2 pts").replace(
                "%1", str(mastery['level'])).replace("%2", f"{mastery['points']:,}")
        self.setToolTip(tip)

    def paintEvent(self, e):
        # 内容缓存成图, 滚动时只贴图 (按宽度 / 缩放比 / 主题重画)
        dpr = self.devicePixelRatioF()
        key = (self.width(), dpr, isDarkTheme())
        if key != getattr(self, '_cacheKey', None):
            self._cache, self._cacheKey = self.__render(dpr), key

        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._cache)
        painter.end()

    def __render(self, dpr):
        pal = palette()
        item = self.item
        out = QPixmap(round(self.width() * dpr), round(self.HEIGHT * dpr))
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.transparent)

        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                         | QPainter.TextAntialiasing)
        h, w = self.HEIGHT, self.width()

        icon = QRectF(4, (h - 24) / 2, 24, 24)
        if not self.icon.isNull():
            p.save()
            clip = QPainterPath()
            clip.addEllipse(icon)
            p.setClipPath(clip)
            p.drawPixmap(icon.toRect(), self.icon)
            p.restore()
        p.setPen(QPen(pal['gold'], 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(icon.adjusted(0.75, 0.75, -0.75, -0.75))

        games = item['wins'] + item['losses']
        rate = round(item['wins'] / games * 100) if games else 0
        right = w - 4
        if self.mastery:
            p.setFont(numberFont(14, 400))
            p.setPen(pal['gold'])
            p.drawText(QRectF(right - 40, 0, 40, h), Qt.AlignRight | Qt.AlignVCenter,
                       f"M{self.mastery['level']}")
        right -= 46
        p.setFont(numberFont(14))
        p.setPen(winRateColor(rate) or pal['ink'])
        p.drawText(QRectF(right - 44, 0, 44, h), Qt.AlignRight | Qt.AlignVCenter, f"{rate}%")
        right -= 42
        count = f"{item['games']}G"
        p.setFont(numberFont(14, 400))
        p.setPen(pal['muted'])
        p.drawText(QRectF(right - 36, 0, 36, h), Qt.AlignRight | Qt.AlignVCenter, count)

        # Leave the game count intact even for large deathless KDA values.
        room = right - p.fontMetrics().horizontalAdvance(count) - 6 - 36
        runs = [(f"{item['kda']:.2f}", numberFont(14), kdaColor(item['kda']) or pal['ink'], False),
                (" KDA", textFont(14), pal['muted'], True)]
        fitted, _ = fitRuns(runs, room)
        paintRuns(p, 36, 0, h, fitted)
        p.end()
        return out
