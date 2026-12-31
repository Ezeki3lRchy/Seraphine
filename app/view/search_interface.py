import re
import traceback
from asyncio import CancelledError

import pyperclip
from qasync import asyncSlot
import asyncio
from PySide6.QtWidgets import (QVBoxLayout, QHBoxLayout, QFrame,
                             QSpacerItem, QSizePolicy, QLabel, QWidget)
from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QPixmap, QColor, QPainter, QFontMetrics

from ..common.logger import logger
from ..common.qfluentwidgets import (ToolButton, InfoBar, ComboBox,
                                     InfoBarPosition, ToolTipFilter, ToolTipPosition,
                                     isDarkTheme, FlyoutViewBase, Flyout, Theme,
                                     IndeterminateProgressRing, TransparentPushButton)

from app.common.style_sheet import ColorChangeable
from app.common.icons import Icon
from app.common.config import cfg
from app.common.signals import signalBus
from app.common import perf_log
from app.components.champion_icon_widget import RoundIcon, RoundedLabel
from app.components.elided_text import ElidedText
from app.components.match_widgets import ItemIcon
from app.components.match_detail_widgets import DetailTeamTable, TeamCompareBar, teamMaxima
from app.components.match_build_widgets import DetailModeBar, MatchBuildView
from app.components.match_graph_widgets import MatchGraphView
from app.components.design_tokens import palette, numberFont, textFont
from app.components.scoreboard import (drawText, runsWidth,
                                       drawResultCard, stripeColor,
                                       resultType, durationText)
from app.components.search_line_edit import SearchLineEdit
from app.components.summoner_name_button import SummonerName
from app.components.color_label import ColorLabel, DeathsLabel
from app.lol.connector import connector
from app.lol import opgg_source, static_source
from app.lol.tools import fillDetailRanks, parseGameDetailData, loadGameBuildData


TAG = "SearchInterface"


class GameDetailView(QFrame):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.vBoxLayout = QVBoxLayout(self)
        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.titleBar = GameTitleBar()
        self.scrollLayout = QVBoxLayout()
        self.detailTeam1 = DetailTeamTable()
        self.compareBar = TeamCompareBar()
        self.detailTeam2 = DetailTeamTable()

        self.modeBar = DetailModeBar()
        self.buildView = MatchBuildView()
        self.graphView = MatchGraphView()
        self.detailMode = 0
        self.game = None
        self.buildGameId = None
        self.buildTask = None

        self.vBoxLayout.addWidget(self.titleBar)
        self.vBoxLayout.addWidget(self.modeBar)
        self.modeBar.setVisible(False)
        self.modeBar.modeChanged.connect(self.__onDetailModeChanged)
        self.modeBar.playerSelected.connect(self.buildView.showPlayer)

        self.scrollLayout.setContentsMargins(0, 0, 0, 0)
        self.scrollLayout.addWidget(self.detailTeam1)
        self.scrollLayout.addWidget(self.compareBar)
        self.scrollLayout.addWidget(self.detailTeam2)
        self.scrollLayout.addWidget(self.buildView)
        self.buildView.setVisible(False)
        self.scrollLayout.addWidget(self.graphView)
        self.graphView.setVisible(False)
        self.vBoxLayout.addLayout(self.scrollLayout)
        self.detailTeam1.setVisible(False)
        self.compareBar.setVisible(False)
        self.detailTeam2.setVisible(False)

        self.loading = IndeterminateProgressRing(self)
        self.loading.setFixedSize(32, 32)
        self.vBoxLayout.insertWidget(0, self.loading, alignment=Qt.AlignCenter)
        self.titleBar.hide()
        self.closed = False
        # True for a game shown from OP.GG (its gameId is an OP.GG game id)
        self.fromOpgg = False

    async def loadMatch(self, gameId, puuid):
        perf_log.look('click', type(self).__name__)
        self.fromOpgg = opgg_source.isGameId(gameId)
        if self.fromOpgg:
            # the game data is loaded again when it was deleted while the page was shown
            # (Settings "Delete cache"); the icons of the game need it
            await static_source.ensureLoaded()
            connector.adoptStaticManager()
            raw = await opgg_source.fetchDetail(gameId, puuid)
        else:
            raw = connector.gameDetails.get(str(gameId))
            if raw is None:
                raw = await connector.getGameDetailByGameId(gameId)
        if self.closed:
            return
        game = await parseGameDetailData(puuid, raw, overview=True)
        if self.closed:
            return
        if self.fromOpgg:
            if game is None:
                raise opgg_source.OpggError('NoViewer')
            self.__markOpggGame(game, raw['opggScores'])
            if raw.get('otherMode'):
                # a mode Seraphine does not know: the title says what the game's row says
                game['modeName'] = self.tr("Other mode")
        self.loading.deleteLater()
        self.titleBar.show()
        self.updateGame(game)
        perf_log.shown(type(self).__name__, 'match-detail')
        if self.fromOpgg:
            # no rank is requested for the ten players of an OP.GG game
            return
        try:
            await fillDetailRanks(game, self._refreshRanks)
        except Exception as exc:
            logger.warning(f"detail ranks unavailable: {type(exc).__name__}", TAG)

    def __markOpggGame(self, game, opggScores):
        """
        Marks the ten players of a parsed OP.GG game, for the score tooltip and the wards
        column. Scores and score ranks are OP.GG's: when its scores do not cover the game
        (a remake has none) the parsed ones come from Seraphine's formula and are removed
        """
        players = [s for team in game['teams'].values() for s in team['summoners']]
        scored = bool(opggScores) and all(s['participantId'] in opggScores for s in players)
        for summoner in players:
            summoner['source'] = 'opgg'
            if not scored:
                for key in ('score', 'opScore', 'scoreRank', 'badge'):
                    summoner[key] = None

    def _refreshRanks(self):
        if not self.closed:
            for table in (self.detailTeam1, self.detailTeam2):
                for row in table.rows:
                    row.refreshRank()

    def cancelLoad(self):
        self.closed = True
        self.buildGameId = None
        if self.buildTask:
            self.buildTask.cancel()

    def updateGame(self, game):
        if not game:
            InfoBar.error(self.tr("Get game infomation failed"),
                          self.tr("Could not load this game from OP.GG.") if self.fromOpgg
                          else self.tr("The server returned abnormal content."),
                          orient=Qt.Vertical,
                          duration=5000,
                          position=InfoBarPosition.BOTTOM_RIGHT,
                          parent=self.window())

            return

        isCherry = game["queueId"] == 1700
        self.titleBar.updateTitleBar(game)

        team1 = game["teams"][100]
        team2 = game["teams"][200]

        # 普通两队对局: OP.GG 风格详情表; 斗魂竞技场: 原来的 8 队视图
        for w in (self.detailTeam1, self.compareBar, self.detailTeam2):
            w.setVisible(not isCherry)
        if not isCherry:
            maxDealt, maxTaken = teamMaxima((team1, team2))
            secs = game.get('durationSecs') or 0
            self.detailTeam1.updateTeam(team1, self.tr("Blue team"), maxDealt, maxTaken, secs)
            self.detailTeam2.updateTeam(team2, self.tr("Red team"), maxDealt, maxTaken, secs)
            self.compareBar.setTeams(team1, team2)

        if isCherry:
            places = [self.tr("1st"), self.tr("2nd"), self.tr("3rd"), self.tr("4th"),
                      self.tr("5th"), self.tr("6th"), self.tr("7th"), self.tr("8th")]
            for index, place in enumerate(places, 1):
                team = game["teams"][index * 100]
                view = TeamView()
                view.updateTeam(team, True, place)
                view.updateSummoners(team["summoners"])
                self.scrollLayout.addWidget(view)

        self.game = game
        # Build and Graphs need the client's timeline: an OP.GG game shows the scoreboard alone
        self.modeBar.setVisible(not isCherry and not self.fromOpgg)
        if not isCherry:
            self.modeBar.setPlayers(team1["summoners"], team2["summoners"])
            self.modeBar.setMode(self.detailMode)

            def label(name, team):
                result = self.tr("Victory") if team.get('win') == 'Win' else self.tr("Defeat")
                return f"{name} · {result}"

            self.graphView.setPlayers(team1["summoners"], team2["summoners"],
                                      (label(self.tr("Blue team"), team1),
                                       label(self.tr("Red team"), team2)),
                                      self.modeBar.selected)
        self.__applyDetailMode()

    def __onDetailModeChanged(self, mode):
        self.detailMode = mode
        self.__applyDetailMode()

    def __applyDetailMode(self):
        game = self.game
        twoTeams = bool(game) and game["queueId"] != 1700
        build = twoTeams and self.detailMode == 1
        graphs = twoTeams and self.detailMode == 2

        for w in (self.detailTeam1, self.compareBar, self.detailTeam2):
            w.setVisible(twoTeams and not build and not graphs)
        self.buildView.setVisible(build)
        self.graphView.setVisible(graphs)

        # 出装与图表用同一份数据 (时间线), 每局只加载一次
        if (build or graphs) and self.buildGameId != game['gameId']:
            self.buildGameId = game['gameId']
            self.buildView.setLoading()
            self.graphView.setLoading()
            # 持有 task 引用, 防止被回收
            self.buildTask = asyncio.ensure_future(
                self.__loadBuild(game['gameId'], self.buildView, self.graphView))

    async def __loadBuild(self, gameId, view, graphView):
        try:
            data = await loadGameBuildData(gameId)
        except CancelledError:
            raise
        except Exception:
            logger.warning(f"load build data failed, gameId={gameId}: "
                           f"{traceback.format_exc()}", TAG)
            data = None

        if self.closed or self.buildGameId != gameId:
            return

        view.setData(data, self.modeBar.selected)
        graphView.setData(data)


class TeamView(QFrame, ColorChangeable):
    def __init__(self, parent=None):
        # PySide6 rejects parent= keyword in this MI context; pass positionally.
        QFrame.__init__(self, parent)
        ColorChangeable.__init__(self, type=None)

        self.vBoxLayout = QVBoxLayout(self)
        self.titleBarWidget = QWidget()
        self.titleBarLayout = QHBoxLayout(self.titleBarWidget)
        self.summonersLayout = QVBoxLayout()

        self.teamResultLabel = ColorLabel()
        self.towerIconLabel = RoundedLabel(radius=0, borderWidth=0)
        self.towerKillsLabel = QLabel()
        self.inhibitorIconLabel = RoundedLabel(radius=0, borderWidth=0)
        self.inhibitorKillsLabel = QLabel()
        self.baronIconLabel = RoundedLabel(radius=0, borderWidth=0)
        self.baronKillsLabel = QLabel()
        self.dragonIconLabel = RoundedLabel(radius=0, borderWidth=0)
        self.dragonKillsLabel = QLabel()
        self.riftHeraldIconLabel = RoundedLabel(radius=0, borderWidth=0)
        self.riftHeraldKillsLabel = QLabel()

        self.bansButton = TransparentPushButton(self.tr("Bans"))
        self.csIconLabel = RoundedLabel(radius=0, borderWidth=0)
        self.goldIconLabel = RoundedLabel(radius=0, borderWidth=0)
        self.dmgIconLabel = QLabel()

        self.kills = QLabel()
        self.slash1 = QLabel()
        self.deaths = DeathsLabel()
        self.slash2 = QLabel()
        self.assists = QLabel()

        self.isToolTipInit = False

        self.bansFlyOut = None
        self.bansInfo = None

        self.__initWidget()
        self.__initLayout()

        cfg.themeChanged.connect(self.__updateIconColor)

    def __initWidget(self):
        self.titleBarWidget.setObjectName("titleBarWidget")

        self.teamResultLabel.setObjectName("teamResult")
        self.towerIconLabel.setFixedSize(22, 22)
        self.inhibitorIconLabel.setFixedSize(18, 18)
        self.baronIconLabel.setFixedSize(17, 17)
        self.dragonIconLabel.setFixedSize(18, 18)
        self.riftHeraldIconLabel.setFixedSize(18, 18)

        self.bansButton.setVisible(False)

        self.kills.setFixedWidth(23)
        self.kills.setAlignment(Qt.AlignCenter)
        self.deaths.setFixedWidth(23)
        self.deaths.setAlignment(Qt.AlignCenter)
        self.assists.setFixedWidth(23)
        self.assists.setAlignment(Qt.AlignCenter)
        self.slash1.setFixedWidth(10)
        self.slash1.setAlignment(Qt.AlignCenter)
        self.slash2.setFixedWidth(10)
        self.slash2.setAlignment(Qt.AlignCenter)

        self.csIconLabel.setFixedSize(18, 18)
        self.goldIconLabel.setFixedSize(18, 18)
        self.dmgIconLabel.setFixedWidth(70)
        self.dmgIconLabel.setAlignment(Qt.AlignCenter)

        self.csIconLabel.setVisible(False)
        self.goldIconLabel.setVisible(False)

        self.dmgIconLabel.setObjectName("dmgIconLabel")
        self.bansButton.clicked.connect(self.__onBansButtonClicked)

    def __initToolTip(self):
        self.towerIconLabel.setToolTip(self.tr("Tower destroyed"))
        self.towerIconLabel.setAlignment(Qt.AlignCenter)
        self.inhibitorIconLabel.setToolTip(self.tr("Inhibitor destroyed"))
        self.inhibitorIconLabel.setAlignment(Qt.AlignCenter)
        self.baronIconLabel.setToolTip(self.tr("Baron Nashor killed"))
        self.baronIconLabel.setAlignment(Qt.AlignCenter)
        self.dragonIconLabel.setToolTip(self.tr("Dragon killed"))
        self.dragonIconLabel.setAlignment(Qt.AlignCenter)
        self.riftHeraldIconLabel.setToolTip(
            self.tr("Rift Herald / Horde killed"))
        self.riftHeraldIconLabel.setAlignment(Qt.AlignCenter)

        self.towerIconLabel.installEventFilter(ToolTipFilter(
            self.towerIconLabel, 500, ToolTipPosition.TOP))
        self.inhibitorIconLabel.installEventFilter(ToolTipFilter(
            self.inhibitorIconLabel, 500, ToolTipPosition.TOP))
        self.baronIconLabel.installEventFilter(ToolTipFilter(
            self.baronIconLabel, 500, ToolTipPosition.TOP))
        self.dragonIconLabel.installEventFilter(ToolTipFilter(
            self.dragonIconLabel, 500, ToolTipPosition.TOP))
        self.riftHeraldIconLabel.installEventFilter(ToolTipFilter(
            self.riftHeraldIconLabel, 500, ToolTipPosition.TOP))

        self.towerKillsLabel.setToolTip(self.tr("Tower destroyed"))
        self.inhibitorKillsLabel.setToolTip(self.tr("Inhibitor destroyed"))
        self.baronKillsLabel.setToolTip(self.tr("Baron Nashor killed"))
        self.dragonKillsLabel.setToolTip(self.tr("Dragon killed"))
        self.riftHeraldKillsLabel.setToolTip(
            self.tr("Rift Herald / Horde killed"))

        self.towerKillsLabel.installEventFilter(ToolTipFilter(
            self.towerKillsLabel, 500, ToolTipPosition.TOP))
        self.inhibitorKillsLabel.installEventFilter(ToolTipFilter(
            self.inhibitorKillsLabel, 500, ToolTipPosition.TOP))
        self.baronKillsLabel.installEventFilter(ToolTipFilter(
            self.baronKillsLabel, 500, ToolTipPosition.TOP))
        self.dragonKillsLabel.installEventFilter(ToolTipFilter(
            self.dragonKillsLabel, 500, ToolTipPosition.TOP))
        self.riftHeraldKillsLabel.installEventFilter(ToolTipFilter(
            self.riftHeraldKillsLabel, 500, ToolTipPosition.TOP))

        self.csIconLabel.setToolTip(self.tr("Minions killed"))
        self.goldIconLabel.setToolTip(self.tr("Gold earned"))
        self.dmgIconLabel.setToolTip(self.tr("Damage dealed to champions"))
        self.csIconLabel.installEventFilter(ToolTipFilter(
            self.csIconLabel, 500, ToolTipPosition.TOP))
        self.goldIconLabel.installEventFilter(ToolTipFilter(
            self.goldIconLabel, 500, ToolTipPosition.TOP))
        self.dmgIconLabel.installEventFilter(ToolTipFilter(
            self.dmgIconLabel, 500, ToolTipPosition.TOP))

    def __initLayout(self):
        self.teamResultLabel.setFixedHeight(49)
        self.teamResultLabel.setFixedWidth(60)

        self.titleBarLayout.setContentsMargins(7, 0, 1, 0)
        self.titleBarLayout.setSpacing(0)
        self.titleBarLayout.addWidget(self.teamResultLabel)
        self.titleBarLayout.addSpacing(18)
        self.titleBarLayout.addWidget(self.towerIconLabel)
        self.titleBarLayout.addWidget(self.towerKillsLabel)
        self.titleBarLayout.addSpacing(18)
        self.titleBarLayout.addWidget(self.inhibitorIconLabel)
        self.titleBarLayout.addSpacing(5)
        self.titleBarLayout.addWidget(self.inhibitorKillsLabel)
        self.titleBarLayout.addSpacing(18)
        self.titleBarLayout.addWidget(self.baronIconLabel)
        self.titleBarLayout.addSpacing(5)
        self.titleBarLayout.addWidget(self.baronKillsLabel)
        self.titleBarLayout.addSpacing(18)
        self.titleBarLayout.addWidget(self.dragonIconLabel)
        self.titleBarLayout.addSpacing(5)
        self.titleBarLayout.addWidget(self.dragonKillsLabel)
        self.titleBarLayout.addSpacing(18)
        self.titleBarLayout.addWidget(self.riftHeraldIconLabel)
        self.titleBarLayout.addSpacing(5)
        self.titleBarLayout.addWidget(self.riftHeraldKillsLabel)
        self.titleBarLayout.addSpacerItem(QSpacerItem(
            1, 1, QSizePolicy.Expanding, QSizePolicy.Minimum))
        self.titleBarLayout.addWidget(self.bansButton)
        self.titleBarLayout.addSpacing(63)
        self.titleBarLayout.addWidget(self.kills)
        self.titleBarLayout.addSpacing(1)
        self.titleBarLayout.addWidget(self.slash1)
        self.titleBarLayout.addSpacing(1)
        self.titleBarLayout.addWidget(self.deaths)
        self.titleBarLayout.addSpacing(1)
        self.titleBarLayout.addWidget(self.slash2)
        self.titleBarLayout.addSpacing(1)
        self.titleBarLayout.addWidget(self.assists)
        self.titleBarLayout.addSpacing(21)
        self.titleBarLayout.addWidget(self.csIconLabel)
        self.titleBarLayout.addSpacing(43)
        self.titleBarLayout.addWidget(self.goldIconLabel)
        self.titleBarLayout.addSpacing(28)
        self.titleBarLayout.addWidget(self.dmgIconLabel)
        self.titleBarLayout.addSpacing(7)

        self.summonersLayout.setContentsMargins(2, 4, 2, 2)
        self.summonersLayout.setSpacing(4)

        self.vBoxLayout.setContentsMargins(0, 0, 0, 4)
        self.vBoxLayout.setSpacing(0)
        self.vBoxLayout.addWidget(self.titleBarWidget)
        self.vBoxLayout.addSpacing(8)
        self.vBoxLayout.addLayout(self.summonersLayout)

    def updateTeam(self, team, isCherry, result):
        if not self.isToolTipInit:
            self.isToolTipInit = True
            self.__initToolTip()

        win = team['win']
        baronIcon = team['baronIcon']
        baronKills = team['baronKills']
        dragonIcon = team['dragonIcon']
        dragonKills = team['dragonKills']
        riftHeraldIcon = team['riftHeraldIcon']
        riftHeraldKills = team['riftHeraldKills']
        hordeKills = team['hordeKills']
        inhibitorIcon = team['inhibitorIcon']
        inhibitorKills = team['inhibitorKills']
        towerIcon = team['towerIcon']
        towerKills = team['towerKills']
        kills = team['kills']
        deaths = team['deaths']
        assists = team['assists']
        bans = team['bans']

        if isCherry:
            self.teamResultLabel.setText(result)
        elif win == "Win":
            self.teamResultLabel.setText(self.tr("Winner"))
            self.teamResultLabel.setType('win')
            self.setType('win')
        else:
            self.teamResultLabel.setText(self.tr("Loser"))
            self.teamResultLabel.setType('lose')
            self.setType('lose')

        self.towerKillsLabel.setText(str(towerKills))
        self.inhibitorKillsLabel.setText(str(inhibitorKills))
        self.baronKillsLabel.setText(str(baronKills))
        self.dragonKillsLabel.setText(str(dragonKills))
        self.riftHeraldKillsLabel.setText(f"{riftHeraldKills} / {hordeKills}")

        self.towerIconLabel.setPicture(towerIcon)
        self.inhibitorIconLabel.setPicture(inhibitorIcon)
        self.baronIconLabel.setPicture(baronIcon)
        self.dragonIconLabel.setPicture(dragonIcon)
        self.riftHeraldIconLabel.setPicture(riftHeraldIcon)

        self.dmgIconLabel.setText("DMG")

        color = "white" if isDarkTheme() else "black"
        self.goldIconLabel.setPicture(f"app/resource/images/Gold_{color}.png")
        self.csIconLabel.setPicture(f"app/resource/images/Minions_{color}.png")

        if len(bans) != 0:
            self.bansButton.setVisible(True)
            self.bansInfo = bans

            if self.bansFlyOut:
                self.bansFlyOut.close()
        else:
            self.bansButton.setVisible(False)
            self.bansInfo = None

        self.csIconLabel.setVisible(True)
        self.goldIconLabel.setVisible(True)

        self.kills.setText(f"{kills}")
        self.deaths.setText(f"{deaths}")
        self.assists.setText(f"{assists}")
        self.slash1.setText("/")
        self.slash2.setText("/")

    def updateSummoners(self, summoners):
        while self.summonersLayout.count():
            item = self.summonersLayout.takeAt(0)
            if item is not None and item.widget():
                item.widget().deleteLater()

        for summoner in summoners:
            infoBar = SummonerInfoBar(summoner)

            self.summonersLayout.addWidget(infoBar, stretch=1)

        if len(summoners) != 5:
            self.summonersLayout.addStretch(5 - len(summoners))
            spacing = self.summonersLayout.spacing()
            self.summonersLayout.addSpacing(spacing * (5 - len(summoners)))

    def __updateIconColor(self, theme: Theme):
        color = "white" if theme == Theme.DARK else "black"
        self.goldIconLabel.setPicture(f"app/resource/images/Gold_{color}.png")
        self.csIconLabel.setPicture(f"app/resource/images/Minions_{color}.png")

    def __onBansButtonClicked(self):
        flyout = BansFlyoutView(self.bansInfo)
        self.bansFlyOut = Flyout.make(flyout, self.bansButton, self)

    def setColor(self, c1, c2, c3, c4):
        # self.setStyleSheet(
        #     f"TeamView {{border-color: {c4.name(QColor.HexArgb)};}}")

        self.titleBarWidget.setStyleSheet(f"""
            #titleBarWidget {{
                background-color: {c1.name(QColor.HexArgb)};
            }}
        """)

        return


class BansFlyoutView(FlyoutViewBase):
    def __init__(self, bans, parent=None):
        super().__init__(parent)
        self.hBoxLayout = QHBoxLayout(self)

        for champion in bans:
            icon = RoundIcon(champion, 25, 0, 3)
            self.hBoxLayout.addWidget(icon)


class SummonerInfoBar(QFrame):
    def __init__(self, summoner, parent=None):
        super().__init__(parent)
        # self._pressedBackgroundColor = self._hoverBackgroundColor

        self.setFixedHeight(39)

        self.hBoxLayout = QHBoxLayout(self)
        self.runeIcon = RoundedLabel(radius=0, borderWidth=0)

        self.spellsLayout = QHBoxLayout()

        self.spell1Icon = RoundedLabel(radius=0, borderWidth=1)
        self.spell2Icon = RoundedLabel(radius=0, borderWidth=1)

        self.levelLabel = QLabel()
        self.championIconLabel = RoundIcon(summoner["championIcon"], 25, 0, 3)
        self.summonerName = SummonerName(
            summoner["summonerName"], isPublic=summoner["isPublic"])

        self.rankIcon = RoundedLabel(radius=0, borderWidth=0)

        self.itemsLayout = QHBoxLayout()
        self.items = []

        self.kills = QLabel()
        self.slash1 = QLabel("/")
        self.deaths = DeathsLabel()
        self.slash2 = QLabel("/")
        self.assists = QLabel()

        self.csLabel = QLabel()
        self.goldLabel = QLabel()
        self.demageLabel = QLabel()

        self.__initWidget(summoner)
        self.__initLayout()

        self.summonerName.clicked.connect(
            lambda: signalBus.toCareerInterface.emit(summoner["puuid"]))

    def __initWidget(self, summoner):
        self.isCurrent = summoner["isCurrent"]
        if self.isCurrent:
            self.setObjectName("currentSummonerWidget")
            self.setProperty("current", True)

        self.summonerName.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self.summonerName.setWordWrap(False)
        # SummonerName.text() strips the privacy lock from the displayed name.
        self.nameText = ElidedText(self.summonerName, QLabel.text(self.summonerName))

        self.runeIcon.setPicture(QPixmap(summoner["runeIcon"]) if summoner.get("runeIcon") else QPixmap())
        self.runeIcon.setFixedSize(23, 23)
        self.spell1Icon.setFixedSize(18, 18)
        self.spell1Icon.setPicture(summoner["spell1Icon"])
        self.spell2Icon.setFixedSize(18, 18)
        self.spell2Icon.setPicture(summoner["spell2Icon"])

        self.levelLabel.setText(str(summoner["champLevel"]))
        self.levelLabel.setObjectName("levelLabel")
        self.levelLabel.setAlignment(Qt.AlignCenter)
        self.levelLabel.setFixedWidth(20)

        self.items = []
        itemIds = summoner.get('itemIds') or [0] * len(summoner['itemIcons'])
        for icon, itemId in zip(summoner['itemIcons'], itemIds):
            # 悬浮显示物品详情
            self.items.append(ItemIcon(icon, itemId, 23, radius=0, borderWidth=2))

        if summoner["rankInfo"]:
            if summoner['rankIcon'] != None and summoner['rankIcon'] != '':
                self.rankIcon.setPicture(summoner["rankIcon"])
                self.rankIcon.setFixedSize(30, 30)

                tier, divison, lp = summoner["tier"], summoner["division"], summoner["lp"]
                if tier != "":
                    self.rankIcon.setToolTip(f"{tier} {divison} {lp}")
                else:
                    self.rankIcon.setToolTip(self.tr("Unranked"))

                self.rankIcon.installEventFilter(
                    ToolTipFilter(self.rankIcon, 0, ToolTipPosition.TOP))
            else:
                self.rankIcon.setText(str(summoner['lp']))
                self.rankIcon.setFixedWidth(40)
                self.rankIcon.setAlignment(Qt.AlignCenter)

        self.kills.setText(f"{summoner['kills']}")
        self.kills.setFixedWidth(20)
        self.kills.setAlignment(Qt.AlignCenter)
        self.deaths.setText(f"{summoner['deaths']}")
        self.deaths.setFixedWidth(20)
        self.deaths.setAlignment(Qt.AlignCenter)
        self.assists.setText(f"{summoner['assists']}")
        self.assists.setFixedWidth(20)
        self.assists.setAlignment(Qt.AlignCenter)

        self.slash1.setFixedWidth(10)
        self.slash1.setAlignment(Qt.AlignCenter)
        self.slash2.setFixedWidth(10)
        self.slash2.setAlignment(Qt.AlignCenter)

        self.csLabel.setText(str(summoner["cs"]))
        self.csLabel.setAlignment(Qt.AlignCenter)
        self.csLabel.setFixedWidth(50)

        self.goldLabel.setText(str(summoner["gold"]))
        self.goldLabel.setAlignment(Qt.AlignCenter)
        self.goldLabel.setFixedWidth(60)

        self.demageLabel.setText(str(summoner["demage"]))
        self.demageLabel.setAlignment(Qt.AlignCenter)
        self.demageLabel.setFixedWidth(70)

    def __initLayout(self):
        self.spellsLayout.setContentsMargins(0, 0, 0, 0)
        self.spellsLayout.setSpacing(0)
        self.spellsLayout.addWidget(self.spell1Icon)
        self.spellsLayout.addWidget(self.spell2Icon)

        self.itemsLayout.setSpacing(0)
        self.spellsLayout.setContentsMargins(0, 0, 0, 0)

        for icon in self.items:
            self.itemsLayout.addWidget(icon)

        self.hBoxLayout.setContentsMargins(8, 0, 6, 2)
        self.hBoxLayout.addWidget(self.runeIcon)
        self.hBoxLayout.addLayout(self.spellsLayout)
        self.hBoxLayout.addWidget(self.levelLabel)
        self.hBoxLayout.addWidget(self.championIconLabel)
        self.hBoxLayout.addWidget(self.summonerName, 1, Qt.AlignVCenter)
        self.hBoxLayout.addSpacing(4)
        self.hBoxLayout.addSpacerItem(QSpacerItem(
            1, 1, QSizePolicy.Minimum, QSizePolicy.Minimum))
        self.hBoxLayout.addSpacing(5)
        self.hBoxLayout.addWidget(self.rankIcon)
        self.hBoxLayout.addSpacing(5)
        self.hBoxLayout.addLayout(self.itemsLayout)
        self.hBoxLayout.addSpacing(22)
        self.hBoxLayout.addWidget(self.kills)
        self.hBoxLayout.addSpacing(-5)
        self.hBoxLayout.addWidget(self.slash1)
        self.hBoxLayout.addSpacing(-5)
        self.hBoxLayout.addWidget(self.deaths)
        self.hBoxLayout.addSpacing(-5)
        self.hBoxLayout.addWidget(self.slash2)
        self.hBoxLayout.addSpacing(-5)
        self.hBoxLayout.addWidget(self.assists)
        self.hBoxLayout.addSpacing(5)
        self.hBoxLayout.addWidget(self.csLabel)
        self.hBoxLayout.addWidget(self.goldLabel)
        self.hBoxLayout.addWidget(self.demageLabel)


class GameTitleBar(QFrame):
    """
    对局详情标题 (记分表风格), 自绘:

        ▌[地图]  Defeat  Ranked Solo/Duo                              Game ID
        ▌        Summoner's Rift   Duration 32m 39s   Played 2026/10/19 06:53   5662847234  [复制]

    胜负用左侧实色边条 + 浅色底 + 结果色大字; 其余信息为 "灰色标签 + 墨色数值", 不用点号串起来.
    """

    HEIGHT = 72
    MAP = 44

    def __init__(self, type: str = None, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        # search_interface.qss 里旧的底色 / 边框改由 paintEvent 自绘 (控件自己的样式表优先)
        self.setStyleSheet("GameTitleBar { border: none; background: transparent; }")

        self.titleBarLayout = QHBoxLayout(self)
        self.copyGameIdButton = ToolButton(Icon.COPY)
        self.gameId = None
        # False for a game shown from OP.GG: it has no client game id to show or copy
        self.showGameId = True
        self.game = None
        self.mapPixmap = QPixmap()
        self.resultText = ""
        self.type = type or 'lose'

        self.remake = None
        self.win = None

        self.__initWidget()
        self.__initLayout()
        self.__connectSignalToSlot()

    def __initWidget(self):
        self.copyGameIdButton.setVisible(False)
        self.copyGameIdButton.setFixedSize(34, 34)
        self.copyGameIdButton.setToolTip(self.tr("Copy game ID"))
        self.copyGameIdButton.installEventFilter(ToolTipFilter(
            self.copyGameIdButton, 500, ToolTipPosition.LEFT))

    def __initLayout(self):
        self.titleBarLayout.setContentsMargins(0, 0, 16, 0)
        self.titleBarLayout.addStretch(1)
        self.titleBarLayout.addWidget(self.copyGameIdButton)

    def updateTitleBar(self, game):
        isCherry = game["queueId"] == 1700

        self.remake = game['remake']
        self.win = game['win']
        self.type = resultType(game['win'], game['remake'])

        result = {'remake': self.tr("Remake"), 'win': self.tr("Victory"),
                  'lose': self.tr("Defeat")}[self.type]

        if isCherry:
            cherryResult = game["cherryResult"]
            if cherryResult == 1:
                result = self.tr("1st")
            elif cherryResult == 2:
                result = self.tr("2nd")
            elif cherryResult == 3:
                result = self.tr("3rd")
            elif cherryResult == 4:
                result = self.tr("4rd")
            elif cherryResult == 5:
                result = self.tr("5rd")
            elif cherryResult == 6:
                result = self.tr("6rd")
            elif cherryResult == 7:
                result = self.tr("7rd")
            else:
                result = self.tr("8th")

        self.gameId = game['gameId']
        self.game = game
        self.resultText = result
        self.mapPixmap = QPixmap(game['mapIcon']) if game.get('mapIcon') else QPixmap()

        self.showGameId = not opgg_source.isGameId(self.gameId)
        self.copyGameIdButton.setVisible(self.showGameId)
        self.update()

    def paintEvent(self, e):
        if not self.game:
            return

        game, pal = self.game, palette()
        ink, muted = pal['ink'], pal['muted']
        w, h = self.width(), self.HEIGHT

        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                         | QPainter.TextAntialiasing)
        drawResultCard(p, self.rect(), self.type, pal)

        x = 18
        if not self.mapPixmap.isNull():
            p.drawPixmap(QRectF(x, (h - self.MAP) / 2, self.MAP, self.MAP).toRect(),
                         self.mapPixmap)
        x += self.MAP + 14

        # 右侧: 对局 ID (复制按钮左边)
        button = self.copyGameIdButton
        right = (button.x() if button.isVisible() else w) - 12
        if self.showGameId:
            idFont = numberFont(14, 400)
            idLabelFont = textFont(14)
            idText = str(self.gameId)
            idLabel = self.tr("Game ID")
            idW = max(QFontMetrics(idFont).horizontalAdvance(idText),
                      QFontMetrics(idLabelFont).horizontalAdvance(idLabel))
            drawText(p, QRectF(right - idW, 14, idW, 18), idLabel, idLabelFont, muted,
                     Qt.AlignRight | Qt.AlignVCenter)
            drawText(p, QRectF(right - idW, 34, idW, 22), idText, idFont, ink,
                     Qt.AlignRight | Qt.AlignVCenter)
            right -= idW + 24

        # 第一行: 结果 (结果色) + 模式; 同一基线
        def baselineRuns(x, baseline, runs):
            for string, font, color in runs:
                p.setFont(font)
                p.setPen(color)
                p.drawText(QPointF(x, baseline), string)
                x += QFontMetrics(font).horizontalAdvance(string)
            return x

        resultFont, modeFont = textFont(20, True), textFont(14, True)
        modeRoom = max(0, right - x - QFontMetrics(resultFont).horizontalAdvance(self.resultText))
        mode = QFontMetrics(modeFont).elidedText("   " + game['modeName'], Qt.ElideRight, modeRoom)
        baselineRuns(x, 35, ((self.resultText, resultFont, stripeColor(self.type, pal)),
                             (mode, modeFont, ink)))

        # 第二行: 地图 / 时长 / 开始时间, 放不下就从后往前省略
        labelFont, valueFont = textFont(14), numberFont(14, 400)
        mapName = QFontMetrics(labelFont).elidedText(game['mapName'], Qt.ElideRight, max(0, right - x))
        segments = [[(mapName, labelFont, ink)]]
        duration = durationText(game.get('durationSecs') or 0) or game.get('gameDuration', '')
        if duration:
            segments.append([(self.tr("Duration") + "  ", labelFont, muted), (duration, valueFont, ink)])
        segments.append([(self.tr("Played") + "  ", labelFont, muted), (game['gameCreation'], valueFont, ink)])
        gap = 22
        while len(segments) > 1 and \
                sum(runsWidth(s) for s in segments) + gap * (len(segments) - 1) > right - x:
            segments.pop()
        for runs in segments:
            x = baselineRuns(x, 57, runs) + gap

        p.end()

    def __connectSignalToSlot(self):
        self.copyGameIdButton.clicked.connect(
            lambda: pyperclip.copy(self.gameId))


class SearchInterface(QWidget):
    """
    Player lookup embedded in the Career header. A new search bar is in the connected
    state: the client looks the player up. In the offline state (setClientConnected) the
    region box is shown and OP.GG is asked for the Riot ID in that region.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.searchLineEdit = SearchLineEdit()
        self.searchLineEdit.setClearButtonEnabled(True)
        self.searchLineEdit.setPlaceholderText(self.tr("Please input summoner name"))
        # the OP.GG region of an offline lookup, as upper-case codes
        self.regionBox = ComboBox()
        self.regionBox.setPlaceholderText(self.tr("Region"))
        self.regionBox.addItems([region.upper() for region in opgg_source.LOOKUP_REGIONS])
        self.regionBox.setCurrentIndex(-1)
        self.regionBox.setMaxVisibleItems(9)
        # a minimum, not a fixed width: the box keeps its place when the code changes
        self.regionBox.setMinimumWidth(100)
        self.regionBox.setVisible(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.searchLineEdit)
        layout.addWidget(self.regionBox)
        self.searchLineEdit.returnPressed.connect(self.onSearchButtonClicked)
        self.searchLineEdit.searchButton.clicked.connect(self.onSearchButtonClicked)
        self.clientConnected = True
        # number of the newest search; an answer to an older one is dropped
        self._request = 0
        signalBus.toCareerInterface.connect(self.__onOpenRequested)
        signalBus.gameInfoBarClicked.connect(self.__onOpenRequested)

    def __onOpenRequested(self, *args):
        """
        A player is asked for somewhere in the app. With no client, a search that still
        waits for OP.GG opens nothing afterwards: the user's newest request is the one
        shown
        """
        if not self.clientConnected:
            self._request += 1

    def setClientConnected(self, connected):
        """
        Connected: the client looks players up. Not connected: OP.GG does, in the region
        box's region. Every call makes a pending search stale. Only a change to the
        offline state clears the text and puts the region box on the remembered account's
        region, else on the region of the last lookup, else on no region
        """
        self._request += 1
        if connected == self.clientConnected:
            return
        self.clientConnected = connected
        self.regionBox.setVisible(not connected)
        if connected:
            self.searchLineEdit.setPlaceholderText(self.tr("Please input summoner name"))
            return

        self.searchLineEdit.clear()
        self.searchLineEdit.setPlaceholderText(self.tr("Riot ID as name#tag"))
        account = opgg_source.rememberedAccount()
        region = account['region'] if account else opgg_source.lastLookupRegion()
        self.regionBox.setCurrentIndex(
            -1 if region is None else self.regionBox.findText(region.upper()))

    def __showSummonerNotFoundMsg(self):
        InfoBar.error(
            title=self.tr("Summoner not found"),
            content=self.tr("Please check the summoner's name and retry"),
            orient=Qt.Vertical,
            duration=5000,
            position=InfoBarPosition.BOTTOM_RIGHT,
            parent=self.window()
        )

    def __showBar(self, show, title, content):
        show(title=title, content=content, orient=Qt.Vertical, duration=5000,
             position=InfoBarPosition.BOTTOM_RIGHT, parent=self.window())

    async def __searchOpgg(self, name, request):
        """
        No client: asks OP.GG for the profile of the Riot ID `name` in the region box's
        region and opens that player's OP.GG page. A failure is shown only while this is
        still the newest search
        """
        # one Enter press with the history dropdown open calls the search twice in a row
        # (the field's returnPressed, then the button's click): the first call gives way
        # here and ends, so one press shows one bar and asks OP.GG once
        await asyncio.sleep(0)
        if request != self._request:
            return
        gameName, _, tagLine = name.rpartition('#')
        gameName, tagLine = gameName.strip(), tagLine.strip()
        if not gameName or not tagLine:
            self.__showBar(InfoBar.warning, self.tr("Tag needed"),
                           self.tr("Type the Riot ID as name#tag, for example Name#NA1."))
            return
        region = self.regionBox.currentText().lower()
        if not region:
            self.__showBar(
                InfoBar.warning, self.tr("Region needed"),
                self.tr("Choose the player's region in the box next to the search field."))
            return

        try:
            profile = await opgg_source.fetchProfile(region, gameName, tagLine)
        except opgg_source.PlayerNotFound:
            if request == self._request:
                self.__showBar(
                    InfoBar.error, self.tr("Summoner not found"),
                    self.tr("OP.GG has no %1 in %2. Check the name, the tag and the region.")
                    .replace("%2", region.upper()).replace("%1", name))
            return
        except opgg_source.OpggError:
            if request == self._request:
                self.__showBar(InfoBar.error, self.tr("OP.GG request failed"),
                               self.tr("Check the network connection and try again."))
            return
        if request != self._request:
            return

        opgg_source.setLastLookupRegion(region)
        self.__addSearchHistory(name)
        signalBus.toCareerInterface.emit(
            opgg_source.playerId(region, profile['game_name'], profile['tagline']))

    @asyncSlot()
    async def onSearchButtonClicked(self):
        name = self.searchLineEdit.text().strip()
        if not name:
            return
        self._request += 1
        request = self._request
        if not self.clientConnected:
            await self.__searchOpgg(name, request)
            return
        if re.fullmatch(r"\S+-\S+-\S+-\S+-\S+", name) and '#' not in name:
            summoner = await connector.getSummonerByPuuid(name)
        else:
            summoner = await connector.getSummonerByName(name)
        if request != self._request:
            return
        if not summoner or not summoner.get('puuid'):
            self.__showSummonerNotFoundMsg()
            return
        self.__addSearchHistory(name)
        signalBus.toCareerInterface.emit(summoner['puuid'])

    def __addSearchHistory(self, name):
        history: list = cfg.get(cfg.searchHistory).split(',')

        if name in history:
            history.remove(name)

        history.insert(0, name)
        cfg.set(cfg.searchHistory, ",".join(
            [t for t in history if t][:10]), True)
