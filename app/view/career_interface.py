import asyncio
import time
from html import escape
from qasync import asyncSlot
import pyperclip
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QVBoxLayout, QSpacerItem,
                             QSizePolicy, QTableWidgetItem, QHeaderView,
                             QWidget, QFrame, QStackedWidget)
from PySide6.QtCore import Qt, Signal, QTimer, QSignalBlocker, QUrl
from PySide6.QtGui import QFont, QPainter, QDesktopServices
from ..common.qfluentwidgets import (TableWidget, PushButton,
                                     SmoothScrollArea, ToolTipFilter, setCustomStyleSheet,
                                     ToolTipPosition, ToolButton, IndeterminateProgressRing,
                                     Flyout, FlyoutViewBase, FlyoutAnimationType, InfoBar,
                                     InfoBarPosition, SegmentedWidget, FluentIcon, setFont,
                                     HyperlinkButton)

from app.components.career_widgets import (RankCard, RecentSummaryCard, CareerGameRow,
                                            CareerRowPaintCache, tierText, timeAgo)
from app.components.elided_text import ElidedText
from app.components.history_filters import AdvancedHistoryDialog, HistoryFilters
from app.lol.exceptions import RetryMaximumAttempts, SummonerGamesNotFound
from app.lol.history_filter import (AdvancedHistoryFilter, BOT_PUUID, HistoryFilter, HistoryGroup,
                                    historyParticipants, matchesAdvancedHistory,
                                    matchesHistory)
from app.components.performance_widget import PerformancePanel
from app.components.play_style_widget import PlayStyleView
from app.components.champion_stats_widget import ChampionStatsView
from app.lol import season_stats, play_style, champion_stats
from app.components.champion_icon_widget import RoundIcon
from app.components.profile_level_icon_widget import RoundLevelAvatar
from app.components.summoner_name_button import SummonerName
from app.components.tier_graph_widget import TierGraphCard
from app.components.save_star_button import SaveStarButton
from app.lol import accounts, opgg_source, peak_rank, rank_history, saved_players, saved_ranks, static_source
from app.lol.laning import attachLaningScores
from app.lol.avg_rank import attachAverageRanks
from app.components.color_label import ColorLabel
from app.components.animation_frame import ColorAnimationFrame
from app.common.style_sheet import StyleSheet
from app.common.icons import Icon
from app.common.signals import signalBus
from app.common.config import cfg
from app.common.logger import logger
from app.common import perf_log
from app.lol.connector import connector
from app.view.search_interface import SearchInterface, GameDetailView
from app.view.recording_button import attachRecordings
from app.lol.tools import (parseGamesDataConcurrently, parseGames, parseSummonerData, attachCareerDetails,
                           getRecentTeammates, parseDetailRankInfo, parseListedGames)
from ..components.seraphine_interface import SeraphineInterface

TAG = "CareerInterface"
# games asked from OP.GG's match list for a page (opgg_source.fetchPlayer takes 5 to 20)
OPGG_LIST_LIMIT = 20
HISTORY_PAGE_SIZE = 10
HISTORY_SEARCH_PAGE_LIMIT = 12
HISTORY_SEARCH_TIMEOUT = 90


class NameLabel(QLabel):
    def setText(self, text):
        super().setText(text)
        self.setToolTip(f"<qt>{escape(text)}</qt>" if text else "")

    def text(self) -> str:
        return super().text().replace("🔒", '')

    def paintEvent(self, event):
        # The copy button needs the original name. Only shorten what is painted,
        # keeping the lock at the end of a private player's name.
        rect = self.contentsRect()
        text = super().text()
        short = self.fontMetrics().elidedText(text, Qt.ElideMiddle, rect.width())
        if short == text:
            return super().paintEvent(event)
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(rect, self.alignment(), short)
        painter.end()


class TagLineLabel(QLabel):
    def text(self) -> str:
        return super().text().replace(" ", '')


class CareerInterface(SeraphineInterface):
    gameInfoBarClicked = Signal(str)
    iconLevelExpChanged = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.loginSummonerPuuid = None
        self.puuid = None
        self.showTagLine = False
        self.recentTeammatesInfo = None

        self.vBoxLayout = QVBoxLayout(self)
        self.IconNameHBoxLayout = QHBoxLayout()
        self.nameLevelVLayout = QVBoxLayout()
        self.icon = RoundLevelAvatar('app/resource/images/champion-0.png',
                                     0,
                                     1,
                                     parent=self)
        self.name = NameLabel(self.tr("Connecting..."))
        # self.serviceLabel = QLabel()
        self.tagLineLabel = TagLineLabel()
        self.copyButton = ToolButton(Icon.COPY)
        self.saveButton = SaveStarButton()
        self.nameButtonLayout = QHBoxLayout()
        self.nameTagLineLayout = QVBoxLayout()
        self.subtitleLayout = QHBoxLayout()

        self.buttonsLayout = QVBoxLayout()
        self.backToMeButton = PushButton(self.tr("Back to me"))
        self.refreshButton = PushButton(self.tr("Refresh"))
        self.searchBar = SearchInterface()
        self.detailRow = self.detailPanel = self.detailTask = None
        self.moreButton = PushButton(self.tr("Load more"))
        self.moreButton.clicked.connect(self.loadMore)
        self.historyOffset = 0
        self.historyReady = False
        self._historyHasMore = False
        self._advancedDialog = None
        self._historySearchTask = None
        self._historySearchTarget = None
        self._historySearchState = ''
        self._historySearchPages = 0
        self._historySearchNow = None

        self.tableLayout = QHBoxLayout()
        self.rankInfo = None
        self.rankTable = TableWidget(self)

        # OP.GG 风格: 单双 / 灵活段位卡 + 近期对局概况, 与战绩一起在滚动区里
        self.rankCardsLayout = QHBoxLayout()
        self.soloCard = RankCard(self.tr("Ranked Solo/Duo"))
        self.flexCard = RankCard(self.tr("Ranked Flex"))
        # 5 人排位 (LCU: RANKED_PREMADE_5x5), 有数据才显示, 放在第二行
        self.fivesRankLayout = QHBoxLayout()
        self.fivesCard = RankCard(self.tr("Ranked 5s"))
        self.tierGraphCard = TierGraphCard()
        self.summaryCard = RecentSummaryCard()
        self._rowPaintCache = CareerRowPaintCache()
        # 近期 vs 本赛季 (赛季样本在页面显示后后台翻页拉取)
        self.performancePanel = PerformancePanel()
        # Overview (everything above) / Play style (season sample statistics); the choice
        # is kept when another summoner is opened
        self.viewSwitch = SegmentedWidget()
        self.careerMode = 'overview'
        self.playStyleView = PlayStyleView()
        self.playStyleArea = SmoothScrollArea()
        self.playStyleContent = QWidget()
        self.playStyleLayout = QVBoxLayout(self.playStyleContent)
        # Champions (per-champion season rows with lane matchups, same sample)
        self.championsView = ChampionStatsView()
        self.championsArea = SmoothScrollArea()
        self.championsContent = QWidget()
        self.championsLayout = QVBoxLayout(self.championsContent)
        self.seasonTask = None
        self.playStyleIconTask = None
        self.championIconTasks = []
        self.championIconIds = set()  # icons loaded or in flight for this summoner
        self.laningTask = None
        self.avgRankTask = None
        self.peakRankTask = None
        self._seasonRanks = (None, {})  # (puuid, OP.GG season ranks by queue), kept over a refresh
        self._seasonRanksOf = None      # the arguments of the shown client page's __updatePeakRanks
        self.teammatesTask = None
        self.detailsTask = None  # second stage: full game per row, then the tasks above
        # Bumped by every updateInterface call; only the newest load may paint
        self._loadSeq = 0
        # With no client: a text in the place of the page (the first hint, or the static
        # data failure with its Retry button), and under the header of a player shown from
        # OP.GG the source line with the link to the player's OP.GG page
        self.hintPage = QWidget()
        self.hintLayout = QVBoxLayout(self.hintPage)
        self.hintLabel = QLabel()
        self.retryButton = PushButton(self.tr("Retry"))
        self.sourceLayout = QHBoxLayout()
        self.sourceLabel = QLabel()
        self.opggButton = HyperlinkButton("", self.tr("Open on OP.GG"))
        # of the OP.GG page shown: region, web page, OP.GG's update time and list notes
        self._opgg = None
        # {gameId: 'MVP' | 'SVP'}: the badges that full games gave to rows of the OP.GG
        # player shown, kept while that player stays on the page
        self._opggBadges = {}
        self._retryLoad = None  # (OP.GG id, force) the Retry button loads again
        # _loadSeq at showOfflineHome() while the remembered account was not loaded yet
        self._homeSeq = None
        self.scrollContent = QWidget()
        self.scrollContentLayout = QVBoxLayout(self.scrollContent)

        self.recentInfoHLayout = QHBoxLayout()
        self.recent20GamesLabel = QLabel(
            self.tr('Recent matches') + " " + self.tr('(Last') + " None " +
            self.tr('games)'))
        self.winsLabel = ColorLabel(self.tr("Wins:") + " None", 'win')
        self.lossesLabel = ColorLabel(self.tr("Losses:") + " None", 'lose')
        self.kdaLabel = QLabel(self.tr("KDA:") + " None / None / None" + self.tr("(") + "0" + self.tr(")"))
        self.championsCard = ChampionsCard()
        self.recentTeamButton = PushButton(self.tr("Recent teammates"))
        self.queueFilter = SegmentedWidget()
        self.historyFilters = HistoryFilters(self.queueFilter)
        self._seasonGames = {}
        self._playerNameTimes = {}
        self.moreDetailsTask = None
        self._pagingTask = None
        self.recentTeammatesFlyout: Flyout = None

        self.gameInfoAreaLayout = QHBoxLayout()
        self.gameInfoArea = SmoothScrollArea()
        self.gameInfoLayout = QVBoxLayout()
        self.gameInfoWidget = QWidget()

        self.progressRing = IndeterminateProgressRing()

        self.games = {}

        self.loadGamesTask = None

        self.__initWidget()
        self.__initLayout()
        self.__connectSignalToSlot()

    def __initWidget(self):
        # self.serviceLabel.setAlignment(Qt.AlignRight)
        # self.serviceLabel.setObjectName("tagLineLabel")
        # self.serviceLabel.setContentsMargins(0, 0, 5, 0)

        self.tagLineLabel.setVisible(False)
        self.tagLineLabel.setAlignment(Qt.AlignCenter)

        self.copyButton.setFixedSize(26, 26)
        self.copyButton.setEnabled(False)
        self.copyButton.setToolTip(self.tr("Copy summoner name to ClipBoard"))
        self.copyButton.installEventFilter(
            ToolTipFilter(self.copyButton, 500, ToolTipPosition.TOP))
        self.saveButton.setFixedSize(26, 26)

        self.name.setObjectName("name")
        self.name.setAlignment(Qt.AlignCenter)
        self.name.setTextFormat(Qt.PlainText)
        self.name.setMinimumWidth(64)
        self.tagLineLabel.setObjectName("tagLineLabel")
        self.nameLevelVLayout.setObjectName("nameLevelVLayout")

        self.recent20GamesLabel.setObjectName('rencent20GamesLabel')
        self.winsLabel.setObjectName('winsLabel')
        self.lossesLabel.setObjectName('lossesLabel')

        self.kdaLabel.setObjectName('kdaLabel')
        self.recentInfoHLayout.setObjectName("recentInfoHLayout")
        self.gameInfoArea.setObjectName('gameInfoArea')
        self.gameInfoWidget.setObjectName("gameInfoWidget")
        self.scrollContent.setObjectName("gameInfoWidget")
        self.soloCard.setObjectName("careerCard")
        self.flexCard.setObjectName("careerCard")
        self.fivesCard.setObjectName("careerCard")
        self.fivesCard.hide()
        self.summaryCard.setObjectName("careerCard")

        self.backToMeButton.setEnabled(False)

        self.hintLabel.setObjectName("hintLabel")
        self.hintLabel.setAlignment(Qt.AlignCenter)
        self.hintLabel.setWordWrap(True)
        self.hintLabel.setTextFormat(Qt.PlainText)
        self.sourceLabel.setObjectName("secondaryLabel")
        self.sourceLabel.setTextFormat(Qt.PlainText)
        self.opggButton.setToolTip(self.tr(
            "Opens this player's OP.GG page in your browser. "
            "Press Update there, then press Refresh here."))
        self.opggButton.installEventFilter(
            ToolTipFilter(self.opggButton, 500, ToolTipPosition.BOTTOM))

        self.viewSwitch.addItem('overview', self.tr("Overview"),
                                lambda: self.__setCareerMode('overview'), FluentIcon.HOME)
        self.viewSwitch.addItem('playStyle', self.tr("Play style"),
                                lambda: self.__setCareerMode('playStyle'), FluentIcon.PIE_SINGLE)
        self.viewSwitch.addItem('champions', self.tr("Champions"),
                                lambda: self.__setCareerMode('champions'), FluentIcon.PEOPLE)
        self.viewSwitch.setCurrentItem('overview')
        # a bigger, bolder switch than the default so the second view is not missed
        for item in self.viewSwitch.items.values():
            setFont(item, 14, QFont.DemiBold)
            item.setMinimumWidth(150)
            item.setFixedHeight(38)
        self.playStyleArea.setObjectName('gameInfoArea')
        self.playStyleContent.setObjectName("gameInfoWidget")
        self.championsArea.setObjectName('gameInfoArea')
        self.championsContent.setObjectName("gameInfoWidget")

        self.recentTeamButton.setEnabled(True)

        self.rankTable.setRowCount(2)
        self.rankTable.setColumnCount(9)
        self.rankTable.verticalHeader().hide()
        self.rankTable.setWordWrap(False)
        self.rankTable.setHorizontalHeaderLabels([
            self.tr('Game Type'),
            self.tr('Total'),
            self.tr('Win Rate'),
            self.tr('Wins'),
            self.tr('Losses'),
            self.tr('Tier'),
            self.tr('LP'),
            self.tr("Highest tier"),
            self.tr("Previous end tier"),
        ])

        self.rankInfo = [[
            self.tr('Ranked Solo'),
        ], [
            self.tr('Ranked Flex'),
        ]]

        for key, label in [
            ('0', self.tr('All')), ('420', self.tr("Solo/Duo")),
            ('440', self.tr("Flex")), ('430', self.tr('Normal')),
            ('450', self.tr("ARAM")), ('2400', self.tr("ARAM: Mayhem")),
            ('1700', self.tr("Arena")),
        ]:
            self.queueFilter.addItem(key, label)
            button = self.queueFilter.items[key]
            setFont(button, 14, QFont.DemiBold)
            css = "SegmentedItem { padding: 0 6px; }"
            setCustomStyleSheet(button, css, css)
            button.setFixedSize(button.fontMetrics().horizontalAdvance(label) + 22, 34)
        self.queueFilter.setCurrentItem('0')
        self.queueFilter.currentItemChanged.connect(self.__historyFilterChanged)
        self.historyFilters.changed.connect(self.__historyFilterChanged)
        self.historyFilters.advancedRequested.connect(self.__openAdvancedHistory)
        self.historyFilters.stopRequested.connect(self.__stopHistorySearch)
        self.winsLabel.setToolTip(
            self.tr("Remakes or Customs do not count in statistics"))
        self.winsLabel.installEventFilter(
            ToolTipFilter(self.winsLabel, 500, ToolTipPosition.TOP))
        self.lossesLabel.setToolTip(
            self.tr("Remakes or Customs do not count in statistics"))
        self.lossesLabel.installEventFilter(
            ToolTipFilter(self.lossesLabel, 500, ToolTipPosition.TOP))
        self.kdaLabel.setToolTip(
            self.tr("Remakes or Customs do not count in statistics"))
        self.kdaLabel.installEventFilter(
            ToolTipFilter(self.kdaLabel, 500, ToolTipPosition.TOP))

        self.__updateTable()

        StyleSheet.CAREER_INTERFACE.apply(self)
        self.initTableStyle()

    def __initLayout(self):
        self.subtitleLayout.setContentsMargins(0, 0, 0, 0)
        # self.subtitleLayout.addWidget(self.serviceLabel)
        self.subtitleLayout.addWidget(self.tagLineLabel)

        self.nameTagLineLayout.setContentsMargins(0, 0, 0, 0)
        self.nameTagLineLayout.addWidget(self.name)
        self.nameTagLineLayout.addLayout(self.subtitleLayout)
        self.nameTagLineLayout.setSpacing(0)

        self.nameButtonLayout.setContentsMargins(0, 0, 0, 0)
        self.nameButtonLayout.addLayout(self.nameTagLineLayout)
        self.nameButtonLayout.addSpacing(5)
        self.nameButtonLayout.addWidget(self.copyButton)
        self.nameButtonLayout.addWidget(self.saveButton)

        self.nameLevelVLayout.addSpacerItem(
            QSpacerItem(1, 25, QSizePolicy.Minimum, QSizePolicy.Fixed))
        self.nameLevelVLayout.addLayout(self.nameButtonLayout)
        # self.nameLevelVLayout.addWidget(self.level, alignment=Qt.AlignCenter)
        self.nameLevelVLayout.addSpacerItem(
            QSpacerItem(1, 25, QSizePolicy.Minimum, QSizePolicy.Fixed))

        self.recentInfoHLayout.setSpacing(15)
        self.recentInfoHLayout.addWidget(self.recent20GamesLabel,
                                         alignment=Qt.AlignCenter)
        self.recentInfoHLayout.addWidget(self.winsLabel,
                                         alignment=Qt.AlignCenter)
        self.recentInfoHLayout.addWidget(self.lossesLabel,
                                         alignment=Qt.AlignCenter)
        self.recentInfoHLayout.addWidget(self.kdaLabel,
                                         alignment=Qt.AlignCenter)
        self.recentInfoHLayout.addSpacerItem(
            QSpacerItem(1, 1, QSizePolicy.Expanding, QSizePolicy.Minimum))
        self.recentInfoHLayout.addWidget(
            self.championsCard, alignment=Qt.AlignCenter)
        self.recentInfoHLayout.addWidget(
            self.recentTeamButton, alignment=Qt.AlignCenter)
        self.recentTeamButton.setFixedHeight(33)

        self.IconNameHBoxLayout.addSpacing(
            self.backToMeButton.sizeHint().width())
        self.IconNameHBoxLayout.addItem(
            QSpacerItem(1, 1, QSizePolicy.Expanding, QSizePolicy.Minimum))
        self.IconNameHBoxLayout.addWidget(self.icon)
        self.IconNameHBoxLayout.addSpacing(20)
        self.IconNameHBoxLayout.addLayout(self.nameLevelVLayout)
        self.IconNameHBoxLayout.addItem(
            QSpacerItem(1, 1, QSizePolicy.Expanding, QSizePolicy.Minimum))

        self.buttonsLayout.addWidget(self.backToMeButton)
        self.buttonsLayout.addWidget(self.refreshButton)
        self.IconNameHBoxLayout.addLayout(self.buttonsLayout)

        self.gameInfoWidget.setLayout(self.gameInfoLayout)
        self.gameInfoLayout.setContentsMargins(0, 0, 0, 0)

        self.rankCardsLayout.setContentsMargins(0, 0, 0, 0)
        self.rankCardsLayout.setSpacing(12)
        self.rankCardsLayout.addWidget(self.soloCard)
        self.rankCardsLayout.addWidget(self.flexCard)
        self.fivesRankLayout.setContentsMargins(0, 0, 0, 0)
        self.fivesRankLayout.setSpacing(12)
        self.fivesRankLayout.addWidget(self.fivesCard, 1)
        self.fivesRankLayout.addStretch(1)

        self.scrollContentLayout.setContentsMargins(0, 0, 0, 0)
        self.scrollContentLayout.setSpacing(10)
        self.scrollContentLayout.addLayout(self.rankCardsLayout)
        self.scrollContentLayout.addLayout(self.fivesRankLayout)
        self.scrollContentLayout.addWidget(self.tierGraphCard)
        self.scrollContentLayout.addWidget(self.summaryCard)
        self.scrollContentLayout.addWidget(self.performancePanel)
        self.scrollContentLayout.addLayout(self.recentInfoHLayout)
        self.scrollContentLayout.addWidget(self.historyFilters)
        self.scrollContentLayout.addWidget(self.gameInfoWidget, stretch=1)
        self.scrollContentLayout.addWidget(self.moreButton)

        self.gameInfoArea.setWidget(self.scrollContent)
        self.gameInfoArea.setWidgetResizable(True)
        self.gameInfoArea.setViewportMargins(0, 0, 5, 0)

        self.vBoxLayout.addWidget(self.progressRing, alignment=Qt.AlignCenter)

        self.hintLayout.setContentsMargins(0, 0, 0, 0)
        self.hintLayout.setSpacing(16)
        self.hintLayout.addStretch(1)
        self.hintLayout.addWidget(self.hintLabel)
        self.hintLayout.addWidget(self.retryButton, alignment=Qt.AlignCenter)
        self.hintLayout.addStretch(1)
        self.vBoxLayout.addWidget(self.hintPage)

        self.sourceLayout.setContentsMargins(0, 0, 0, 0)
        self.sourceLayout.setSpacing(6)
        self.sourceLayout.addStretch(1)
        self.sourceLayout.addWidget(self.sourceLabel)
        self.sourceLayout.addWidget(self.opggButton)
        self.sourceLayout.addStretch(1)

        self.playStyleLayout.setContentsMargins(0, 0, 0, 0)
        self.playStyleLayout.addWidget(self.playStyleView)
        self.playStyleLayout.addStretch(1)
        self.playStyleArea.setWidget(self.playStyleContent)
        self.playStyleArea.setWidgetResizable(True)
        self.playStyleArea.setViewportMargins(0, 0, 5, 0)

        self.championsLayout.setContentsMargins(0, 0, 0, 0)
        self.championsLayout.addWidget(self.championsView)
        self.championsLayout.addStretch(1)
        self.championsArea.setWidget(self.championsContent)
        self.championsArea.setWidgetResizable(True)
        self.championsArea.setViewportMargins(0, 0, 5, 0)

        self.vBoxLayout.insertWidget(0, self.searchBar)
        self.vBoxLayout.addLayout(self.IconNameHBoxLayout)
        self.vBoxLayout.addLayout(self.sourceLayout)
        self.vBoxLayout.addSpacing(12)
        self.vBoxLayout.addWidget(self.viewSwitch, alignment=Qt.AlignLeft)
        self.vBoxLayout.addSpacing(10)
        self.vBoxLayout.addWidget(self.gameInfoArea)
        self.vBoxLayout.addWidget(self.playStyleArea)
        self.vBoxLayout.addWidget(self.championsArea)
        self.vBoxLayout.addSpacing(10)

        self.vBoxLayout.setContentsMargins(30, 32, 30, 20)

        self.setLoadingPageEnabled(True)

    def setLoadingPageEnabled(self, enable):
        if enable:
            self.historyReady = False
            self.__closeAdvancedHistory()
            self.__resetHistorySearch()
            self.historyFilters.closePopups()
        self.gameInfoArea.delegate.vScrollBar.resetValue(0)
        self.gameInfoArea.verticalScrollBar().setSliderPosition(0)

        self.icon.setVisible(not enable)
        self.name.setVisible(not enable)
        self.copyButton.setVisible(not enable)
        self.saveButton.setVisible(not enable)
        self.refreshButton.setVisible(not enable)
        self.backToMeButton.setVisible(not enable)
        # 段位表 / 胜负 / KDA / 常用英雄 已由段位卡与概况卡取代
        self.rankTable.setVisible(False)
        self.championsCard.setVisible(False)
        self.winsLabel.setVisible(False)
        self.lossesLabel.setVisible(False)
        self.kdaLabel.setVisible(False)
        self.recent20GamesLabel.setVisible(not enable)
        self.historyFilters.setVisible(not enable)
        self.historyFilters.advanced.setEnabled(self.historyReady)
        # recent teammates need the full games of all rows, which an OP.GG page does not load
        self.recentTeamButton.setVisible(not enable and not self.isOpggPage())
        self.gameInfoArea.setVisible(not enable and self.careerMode == 'overview')
        self.playStyleArea.setVisible(not enable and self.careerMode == 'playStyle')
        self.championsArea.setVisible(not enable and self.careerMode == 'champions')
        self.viewSwitch.setVisible(not enable)
        self.tagLineLabel.setVisible(not enable and self.showTagLine)

        self.progressRing.setVisible(enable)
        self.hintPage.setVisible(False)
        self.sourceLabel.setVisible(not enable and self.isOpggPage())
        self.opggButton.setVisible(not enable and self.isOpggPage())

    def isOpggPage(self):
        """True while the page shows a player from OP.GG (its puuid is an OP.GG player id)"""
        return opgg_source.isPlayerId(self.puuid)

    def __firstHint(self):
        return self.tr(
            "The League client is not connected.\n"
            "Search for a player as name#tag to see their rank and recent games from OP.GG.\n"
            "OP.GG has no data for Chinese servers.")

    def __listFailedText(self):
        """the list request of an OP.GG page failed: the line of the list area and the season views"""
        return self.tr("Could not load the matches from OP.GG.")

    def __skippedText(self, count):
        """listed games of an OP.GG page could not be shown: the line of the list area and the season views"""
        return self.tr("Could not show %1 of the listed games.").replace("%1", str(count))

    def __showHint(self, text, retry):
        """A text in the place of the page: everything the ring page hides, and the ring"""
        self.setLoadingPageEnabled(True)
        self.progressRing.setVisible(False)
        self.hintLabel.setText(text)
        self.retryButton.setVisible(retry)
        self.hintPage.setVisible(True)

    def __cancelBackgroundTasks(self):
        for task in (self.detailsTask, self.moreDetailsTask, self.teammatesTask, self.laningTask, self.avgRankTask,
                     self.peakRankTask, self.seasonTask, self.playStyleIconTask, *self.championIconTasks):
            if task:
                task.cancel()
        self.detailsTask = self.moreDetailsTask = self.teammatesTask = self.laningTask = self.seasonTask = None
        self.avgRankTask = self.peakRankTask = self.playStyleIconTask = None
        self.championIconTasks = []
        self.championIconIds = set()

    def __clearPage(self):
        """No player is shown any more: stops the page's background work and forgets the player"""
        self.closeMatch()
        self.__closeAdvancedHistory()
        self.__resetHistorySearch()
        self.__cancelBackgroundTasks()
        self._pagingTask = None
        self.recentTeammatesInfo = None
        self.puuid = None
        self.games = {}
        self._opgg = None
        self._opggBadges = {}
        self.saveButton.setPlayer(None)

    def showOfflineHome(self):
        """
        The page with no client connected and nobody opened: the first hint in the place of
        the page. Makes no request; the remembered account is loaded the first time the
        page is shown afterwards (showEvent)
        """
        self._loadSeq += 1
        self.__clearPage()
        self._retryLoad = None
        self.__showHint(self.__firstHint(), retry=False)
        self._homeSeq = self._loadSeq

    def showClientLoading(self):
        """
        The page while a client that just started has not loaded its first player: the ring
        in the place of the page and nobody shown. Makes no request; a running load paints
        nothing, and the remembered account is not loaded when the page is shown
        """
        self._loadSeq += 1
        self.__clearPage()
        self._retryLoad = None
        self._homeSeq = None
        self.setLoadingPageEnabled(True)

    def showEvent(self, e):
        super().showEvent(e)
        # the age of OP.GG's data is counted from now
        self.__updateSourceLine()
        if self._homeSeq is None:
            return
        homeSeq, self._homeSeq = self._homeSeq, None
        # a load since showOfflineHome(): the user already searched or opened someone.
        # A client that has loaded its data shows the signed-in player on this page
        if homeSeq == self._loadSeq and not connector.hasClientData and opgg_source.rememberedAccount():
            self.__loadHome(homeSeq)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.__closeAdvancedHistory()
        self.__stopHistorySearch()
        self._rowPaintCache.clear()
        self.summaryCard.clearPaintCache()

    @asyncSlot()
    async def __loadHome(self, homeSeq):
        # this task starts after the show event: a player whose opening showed the page
        # has taken the next load number by then, and is the one to load
        if homeSeq == self._loadSeq:
            await self.__openRememberedAccount()

    async def __openRememberedAccount(self):
        """Opens the remembered account's OP.GG page; nothing happens without one"""
        account = opgg_source.rememberedAccount()
        if account is None:
            return
        playerId = opgg_source.playerId(account['region'], account['gameName'], account['tagLine'])
        opgg_source.linkClientPuuid(playerId, account['puuid'])
        await self.updateInterface(puuid=playerId)

    def __isRememberedPage(self):
        """True when the OP.GG page shown is the remembered account's"""
        account = opgg_source.rememberedAccount()
        if account is None:
            return False
        if opgg_source.clientPuuidOf(self.puuid) == account['puuid']:
            return True
        return self.__isAccount(self.puuid, account)

    def __isAccount(self, playerId, account):
        """True when the OP.GG id has the account's region, name and tag (in any case)"""
        region, gameName, tagLine = opgg_source.parsePlayerId(playerId)
        return (region, gameName.casefold(), tagLine.casefold()) == (
            account['region'], account['gameName'].casefold(), account['tagLine'].casefold())

    def __updateSourceLine(self):
        opgg = self._opgg
        if opgg is None:
            return
        if opgg['updatedAt'] is None:
            text = self.tr("Data from OP.GG (%1)")
        else:
            text = self.tr("Data from OP.GG (%1), last updated there %2").replace(
                "%2", timeAgo(opgg['updatedAt']))
        self.sourceLabel.setText(text.replace("%1", opgg['region'].upper()))

    def __openOnOpgg(self):
        """Opens the player's OP.GG page in the browser; the next load asks OP.GG again"""
        QDesktopServices.openUrl(QUrl(self._opgg['url']))
        opgg_source.forget(self.puuid)

    @asyncSlot()
    async def __retry(self):
        playerId, force = self._retryLoad
        await self.updateInterface(puuid=playerId, force=force)

    def __setCareerMode(self, mode):
        self.careerMode = mode
        self.gameInfoArea.setVisible(mode == 'overview')
        self.playStyleArea.setVisible(mode == 'playStyle')
        self.championsArea.setVisible(mode == 'champions')

    def __updateTable(self):
        for i, line in enumerate(self.rankInfo):
            for j, data in enumerate(line):
                item = QTableWidgetItem(data)
                item.setTextAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.rankTable.setItem(i, j, item)

        self.rankTable.resizeColumnsToContents()
        self.rankTable.resizeRowsToContents()
        # self.table.setFixedWidth(self.table.viewportSizeHint().width())
        self.rankTable.setFixedHeight(
            self.rankTable.viewportSizeHint().height() + 4)
        self.rankTable.horizontalHeader().setSectionResizeMode(
            QHeaderView.Stretch)

    def initTableStyle(self):
        light = '''
            QHeaderView::section:horizontal {
                border: none;
                border-bottom: 1px solid rgba(0, 0, 0, 0.095);
            }

            QTableView {
                border: 1px solid rgba(0, 0, 0, 0.095); 
                border-radius: 6px;
                background: rgba(255, 255, 255, 0.667);
            }
        '''

        dark = '''
            QHeaderView::section:horizontal {
                border: none;
                border-bottom: 1px solid rgb(35, 35, 35);
            }

            QTableView {
                border: 1px solid rgb(35, 35, 35); 
                border-radius: 6px;
                background: rgba(255, 255, 255, 0.051);
            }
        '''

        setCustomStyleSheet(self.rankTable, light, dark)

    def __connectSignalToSlot(self):
        self.backToMeButton.clicked.connect(self.__changeToCurrentSummoner)
        self.refreshButton.clicked.connect(lambda: self.refresh(force=True))
        self.retryButton.clicked.connect(lambda: self.__retry())
        self.opggButton.clicked.connect(lambda: self.__openOnOpgg())
        self.copyButton.clicked.connect(
            lambda: pyperclip.copy(self.getSummonerName()))

        self.recentTeamButton.clicked.connect(
            self.__onRecentTeammatesButtonClicked)
        self.championsView.opponentsWanted.connect(self.__onChampionExpanded)
        signalBus.lolClientEnded.connect(self.__onLolClientEnded)
        signalBus.clientPlatformReady.connect(self.__loadPeakRanks)

    async def updateNameIconExp(self, info):
        if self.isOpggPage() or not self.isLoginSummoner():
            return

        name = info.get("gameName") or info['displayName']
        name = name if info['privacy'] == 'PUBLIC' else f"{name}🔒"
        icon = await connector.getProfileIcon(info['profileIconId'])
        level = info['summonerLevel']
        xpSinceLastLevel = info['xpSinceLastLevel']
        xpUntilNextLevel = info['xpUntilNextLevel']

        self.name.setText(name)
        levelStr = str(level) if level != -1 else "None"
        self.icon.updateIcon(icon, xpSinceLastLevel,
                             xpUntilNextLevel, levelStr)

        self.repaint()

    @asyncSlot()
    async def __changeToCurrentSummoner(self):
        # the path is chosen before the ring is shown: with no client session and no
        # client data the remembered account is opened from OP.GG
        if self.loginSummonerPuuid is None and not connector.hasClientData:
            await self.__openRememberedAccount()
            return
        self.setLoadingPageEnabled(True)
        summoner = await connector.getCurrentSummoner()
        if await self.updateInterface(summoner=summoner):
            self.setLoadingPageEnabled(False)

    @asyncSlot()
    async def refresh(self, *, force=False):
        """`force` (the Refresh button): an OP.GG page asks OP.GG again without cached answers"""
        if self.puuid:
            key = self.queueFilter.currentRouteKey()
            if await self.updateInterface(puuid=self.puuid, force=force):
                self.queueFilter.setCurrentItem(key)

    async def updateInterface(self, puuid=None, summoner=None, force=False):
        '''
        通过 `puuid` 或 `summoner` 更新界面

        An OP.GG player id as `puuid` opens that player from OP.GG (`force`: without
        cached answers). A failed OP.GG lookup is shown as a bar or a hint and not raised.

        Returns False when a newer call superseded this one (it then leaves the page,
        the loading state and the background tasks to the newer call), True otherwise.
        '''

        # 不能同时为空
        assert summoner or puuid
        perf_log.look('load', type(self).__name__)

        # Loads can overlap (e.g. A is slow, then B is opened): only the newest paints
        self.closeMatch()
        self._loadSeq += 1
        seq = self._loadSeq

        self.setLoadingPageEnabled(True)
        self.recentTeammatesInfo = None
        if self.teammatesTask:  # 否则上一位的结果可能在加载期间写回 recentTeammatesInfo
            self.teammatesTask.cancel()
            self.teammatesTask = None

        if self.recentTeammatesFlyout:
            self.recentTeammatesFlyout.close()
            self.recentTeammatesFlyout = None

        try:
            if summoner is None and isinstance(puuid, str) and puuid.startswith(opgg_source.PREFIX):
                return await self.__loadOpggPlayer(puuid, seq, force)

            if summoner is None:
                summoner = await connector.getSummonerByPuuid(puuid)
                if seq != self._loadSeq:
                    return False

            if 'errorCode' in summoner:
                # a saved player this client cannot find (another server, or deleted);
                # other errors (a client still starting) say nothing about the player
                if puuid and summoner.get('httpStatus') == 404 \
                        and saved_players.markUnreachable(puuid):
                    signalBus.savedPlayersChanged.emit()
                InfoBar.error(self.tr("Get summoner infomation error"),
                              self.tr("The server returned abnormal content."),
                              orient=Qt.Vertical,
                              position=InfoBarPosition.BOTTOM_RIGHT,
                              duration=5000,
                              parent=self.window())

                self.setLoadingPageEnabled(False)
                return True

            self.loadGamesTask = asyncio.create_task(
                connector.getSummonerGamesByPuuid(summoner['puuid'], 0, cfg.get(cfg.careerGamesNumber) - 1))
            rankTask = asyncio.create_task(
                connector.getRankedStatsByPuuid(summoner['puuid']))

            info = await parseSummonerData(summoner, rankTask, self.loadGamesTask)
            if seq != self._loadSeq:
                return False
            await self.repaintInterface(info)
            return True
        except BaseException:
            # CancelledError included: nothing else would take the spinner down (the
            # refresh / back buttons are hidden while loading); a superseded call leaves
            # the loading page to the newer one
            if seq == self._loadSeq:
                self.setLoadingPageEnabled(False)
            raise

    async def __loadOpggPlayer(self, playerId, seq, force):
        """
        The OP.GG branch of updateInterface: static data, then the profile and the match
        list from OP.GG, then the same painting as a client page. A failed lookup ends here
        as a hint or a bar, shown only while this load is the newest, and is not raised
        """
        parsed = opgg_source.parsePlayerId(playerId)
        if parsed is None:
            raise ValueError("not an OP.GG player id")
        region, gameName, tagLine = parsed
        try:
            await static_source.ensureLoaded()
            if seq != self._loadSeq:
                return False
            connector.adoptStaticManager()
            data = await opgg_source.fetchPlayer(region, gameName, tagLine,
                                                 limit=OPGG_LIST_LIMIT, force=force)
            if seq != self._loadSeq:
                return False
            info = await self.__parseOpggPlayer(playerId, data)
            if seq != self._loadSeq:
                return False
            await self.repaintInterface(info)
            return True
        except static_source.StaticDataError as e:
            if seq != self._loadSeq:
                return False
            logger.warning(f"static data unavailable: {type(e).__name__}", TAG)
            self.__clearPage()
            self._retryLoad = (playerId, force)
            self.__showHint(self.tr("Could not download the item and champion data. "
                                    "Check the network connection, then press Retry."), retry=True)
            return True
        except opgg_source.PlayerNotFound:
            if seq != self._loadSeq:
                return False
            self.__showOpggFailure(
                self.tr("Summoner not found"),
                self.tr("OP.GG has no %1 in %2. The player may have changed their Riot ID.")
                .replace("%2", region.upper()).replace("%1", f"{gameName}#{tagLine}"))
            return True
        except opgg_source.OpggError as e:
            if seq != self._loadSeq:
                return False
            logger.warning(f"OP.GG player unavailable: {type(e).__name__}", TAG)
            if self.puuid:
                self.__showOpggFailure(
                    self.tr("OP.GG request failed"),
                    self.tr("Could not load this player from OP.GG. "
                            "Check the network connection, then press Refresh."))
            else:
                # nobody is shown, so the page has no Refresh button: the hint gets the
                # Retry button, which runs this load again
                self._retryLoad = (playerId, force)
                self.__showOpggFailure(
                    self.tr("OP.GG request failed"),
                    self.tr("Could not load this player from OP.GG. "
                            "Check the network connection, then press Retry."), retry=True)
            return True

    def __showOpggFailure(self, title, content, retry=False):
        """
        A failed OP.GG lookup: a bar; the page shown before stays, else the first hint
        (`retry`: with the Retry button)
        """
        InfoBar.error(title, content, orient=Qt.Vertical, position=InfoBarPosition.BOTTOM_RIGHT,
                      duration=5000, parent=self.window())
        if self.puuid:
            self.setLoadingPageEnabled(False)
        else:
            self.__showHint(self.__firstHint(), retry=retry)

    async def __parseOpggPlayer(self, playerId, data):
        """
        opgg_source.fetchPlayer's result -> what repaintInterface paints: the keys of
        tools.parseSummonerData plus 'opgg' (what only an OP.GG page shows)
        """
        summoner = data['summoner']
        puuid = summoner['puuid']
        # a client puuid linked to the id that was asked for also belongs to the id built
        # from the profile's own spelling of the name
        linked = opgg_source.clientPuuidOf(playerId)
        if linked and puuid != playerId:
            opgg_source.linkClientPuuid(puuid, linked)
        if opgg_source.clientPuuidOf(puuid) is None:
            # the remembered account is the signed-in player of the last client session,
            # whatever way its page is opened: it gets the saved client puuid
            account = opgg_source.rememberedAccount()
            if account is not None and self.__isAccount(puuid, account):
                opgg_source.linkClientPuuid(puuid, account['puuid'])

        icon = await connector.getProfileIcon(summoner['profileIconId'])
        listed = data['games']
        games, season, skipped, capped = {}, [], data['skipped'], False
        if listed is not None:
            games = {"gameCount": listed["gameCount"], "wins": 0, "losses": 0,
                     "kills": 0, "deaths": 0, "assists": 0, "games": []}
            rows, bad = await parseListedGames(listed["games"])
            skipped += bad
            # the same player painted again: a row keeps the badge its full game gave,
            # where the list gives none
            kept = self._opggBadges if puuid == self.puuid else {}
            for row in rows:
                row.update(data['rows'][row['gameId']])
                if row.get('badge') is None and row['gameId'] in kept:
                    row['badge'] = kept[row['gameId']]
                if row.get('otherMode'):
                    row['name'] = self.tr("Other mode")
                if time.time() - row["timeStamp"] / 1000 > 60 * 60 * 24 * 365:
                    continue
                if not row["remake"] and row["queueId"] != 0:
                    games["kills"] += row["kills"]
                    games["deaths"] += row["deaths"]
                    games["assists"] += row["assists"]
                    games["wins" if row["win"] else "losses"] += 1
                games["games"].append(row)

            shown = {row['gameId'] for row in games['games']}
            stats = [opgg_source.seasonStats(game, data['rows'][game['gameId']])
                     for game in listed["games"] if game['gameId'] in shown]
            start = season_stats.seasonStart()
            season = season_stats.filterSeason([game for game in stats if game], start)
            # The sample can miss season games only when OP.GG's list came back full (the
            # listed games that could not be converted count) and its oldest game was
            # played since the season start: a shorter list is all OP.GG has, and a list
            # that reaches back before the season start holds every listed season game
            stamps = [game['gameCreation'] for game in listed["games"]]
            capped = (len(stamps) + data['skipped'] >= OPGG_LIST_LIMIT
                      and bool(stamps) and min(stamps) >= start)

        return {
            'name': summoner['gameName'],
            'icon': icon,
            'iconId': summoner['profileIconId'],
            'level': summoner['summonerLevel'],
            'xpSinceLastLevel': summoner['xpSinceLastLevel'],
            'xpUntilNextLevel': summoner['xpUntilNextLevel'],
            'puuid': puuid,
            'rankInfo': data['rank'],
            'games': games,
            'isPublic': True,
            'tagLine': summoner['tagLine'],
            'opgg': {'region': data['region'], 'url': data['url'], 'updatedAt': data['updatedAt'],
                     'skipped': skipped, 'listFailed': listed is None, 'season': season,
                     'capped': capped},
        }

    async def repaintInterface(self, info):
        # set for a player shown from OP.GG (see __parseOpggPlayer), None for a client page
        opgg = info.get('opgg')
        name = info['name'] if info['isPublic'] else f"{info['name']}🔒"
        icon = info['icon']
        level = info['level']
        xpSinceLastLevel = info['xpSinceLastLevel']
        xpUntilNextLevel = info['xpUntilNextLevel']
        puuid = info['puuid']
        rankInfo = info['rankInfo']
        games = info['games']

        # self.serviceLabel.setText(SERVERS_NAME.get(
        #     connector.server) or connector.server)
        # subset = SERVERS_SUBSET.get(connector.server)
        # if subset:
        #     self.serviceLabel.setToolTip(" ".join(subset))
        #     self.serviceLabel.installEventFilter(
        #         ToolTipFilter(self.serviceLabel, 500, ToolTipPosition.BOTTOM))

        if len(info['tagLine']):
            self.showTagLine = True
            self.tagLineLabel.setText(f"# {info['tagLine']}")
        else:
            self.showTagLine = False
            self.tagLineLabel.setText("")

        levelStr = str(level) if level != -1 else "None"
        self.icon.updateIcon(icon, xpSinceLastLevel,
                             xpUntilNextLevel, levelStr)
        self.name.setText(name)

        if puuid != self.puuid:
            with QSignalBlocker(self.historyFilters):
                self.historyFilters.clear()
            self._seasonGames.clear()
            self._opggBadges = {}
        else:
            # Keep known positions, including those from individual ranked summaries.
            self._seasonGames = {g['gameId']: {'position': g['junglePosition']}
                                 for g in self.games.get('games', []) if g.get('junglePosition')}
        self.puuid = puuid
        self._opgg = opgg

        if 'queueMap' in rankInfo:
            self.rankInfo = parseDetailRankInfo(rankInfo)
            self.copyButton.setEnabled(True)
        else:
            self.rankInfo = [[
                self.tr('Ranked Solo'),
            ], [
                self.tr('Ranked Flex'),
            ]]
            self.copyButton.setEnabled(False)

        if not opgg and not self.isLoginSummoner():
            for i in range(0, 2):
                for j in [1, 2, 4]:
                    self.rankInfo[i][j] = '--'

        self.__updateTable()

        queueMap = rankInfo.get('queueMap') or {}
        # the stored rank history and the saved entry belong to a client puuid: a player
        # shown from OP.GG has one only when it was linked (opgg_source.linkClientPuuid)
        clientPuuid = opgg_source.clientPuuidOf(puuid) if opgg else puuid
        if not opgg:
            rank_history.record(puuid, queueMap)

        riotId = f"{info['name']}#{info['tagLine']}" if info['tagLine'] else info['name']
        # None = the rank request failed (keeps the saved rank)
        rank = saved_ranks.soloRank(queueMap) if 'queueMap' in rankInfo else None
        self.saveButton.setPlayer(clientPuuid, riotId, info['iconId'], rank, needsClient=bool(opgg),
                                  region=opgg_source.parsePlayerId(puuid)[0] if opgg else None)
        if not opgg and saved_players.refresh(puuid, riotId, info['iconId'], rank):
            signalBus.savedPlayersChanged.emit()
        try:
            if not opgg and accounts.store.refresh(puuid, info['name'], info['tagLine'],
                                                   info['iconId'], rank):
                signalBus.accountsChanged.emit()
        except OSError as e:  # the list then shows the older name, icon and rank
            logger.warning(f"account list not updated: {type(e).__name__}", TAG)
        self.tierGraphCard.setPuuid(clientPuuid)
        # the graph draws the rank history stored under a client puuid, and an OP.GG page
        # stores none: without a linked client puuid the card is left out
        self.tierGraphCard.setVisible(clientPuuid is not None)
        self.__updateRankCards(queueMap)

        fives = queueMap.get('RANKED_PREMADE_5x5') or {}
        self.fivesCard.updateRank(peak_rank.withLp(fives))
        self.fivesCard.setVisible(bool(tierText(fives.get('tier'), fives.get('division'))
                                       or fives.get('wins') or fives.get('losses')))

        self.queueFilter.blockSignals(True)
        self.queueFilter.setCurrentItem('0')
        self.queueFilter.blockSignals(False)
        self.games = games
        self.__resetHistorySearch()
        self._pagingTask = None
        self.historyOffset = cfg.get(cfg.careerGamesNumber)
        self._historyHasMore = bool(not opgg and games.get('games'))
        self.__syncHistoryPagination()
        self.moreButton.setEnabled(True)
        # after a failed list request of an OP.GG page the recent games are not known: the
        # summary card and the Performance panel, which would count 0 games, are left out
        listKnown = not (opgg and opgg['listFailed'])
        self.summaryCard.setVisible(listKnown)
        self.performancePanel.setVisible(listKnown)

        filters = self.historyFilters
        filters.closePopups()
        manager = getattr(connector, 'manager', None)
        champs = getattr(manager, 'champs', None) or {}
        filters.champions.setOptions({key: name for key, name in sorted(champs.items(), key=lambda c: c[1])
                                      if key != -1})
        filters.players.setOptions({})
        # the player filter needs the full games of all rows, which an OP.GG page does not load
        filters.players.setVisible(not opgg)
        self._playerNameTimes.clear()
        filters.positions.setVisible(bool(filters.positions.selected))
        self.__addFilterOptions(games.get('games', []))
        self.__updateGameInfo()

        if opgg:
            # "Back to me" opens the remembered account's OP.GG page
            self.backToMeButton.setEnabled(
                opgg_source.rememberedAccount() is not None and not self.__isRememberedPage())
        else:
            self.backToMeButton.setEnabled(not self.isLoginSummoner())

        if 'champions' in info:
            self.championsCard.updateChampions(info['champions'])

        self.setLoadingPageEnabled(False)
        self.__updateSourceLine()
        perf_log.shown(type(self).__name__, 'opgg-match-list' if opgg else 'match-list',
                       len((games or {}).get('games') or []))

        # 换人 / 刷新: 上一位召唤师的后台任务 (完整对局 / 近期队友 / 对线得分 / 赛季样本) 不再需要
        self.__cancelBackgroundTasks()
        # the previous summoner's second stage can finish while this one loads and write its
        # teammates here; this summoner's arrive with its own second stage
        self.recentTeammatesInfo = None

        self._seasonRanksOf = (puuid, queueMap, (info['name'], info['tagLine'])) if queueMap and not opgg else None
        self.__loadPeakRanks()

        recent = season_stats.aggregate((self.games or {}).get('games'))
        self.performancePanel.setRecent(recent)
        self.playStyleArea.delegate.vScrollBar.resetValue(0)
        self.championsArea.delegate.vScrollBar.resetValue(0)
        if not recent:
            self.playStyleView.setEmpty()
            self.championsView.setEmpty('opgg' if opgg else '')
        else:
            self.playStyleView.setLoading(self.games['games'])
            self.championsView.setLoading()

        if opgg:
            self.__showOpggSeason(puuid, rankInfo, opgg)
        elif self.games:
            self.detailsTask = asyncio.create_task(
                self.__updateGameDetails(puuid, rankInfo, list(self.games.get('games', [])),
                                         (info.get('name'), info.get('tagLine'))))
        # Error paths also hide the spinner, sometimes with the previous profile still painted.
        self.historyReady = bool(games.get('games'))
        self.historyFilters.advanced.setEnabled(self.historyReady)

    def __showOpggSeason(self, puuid, rankInfo, opgg):
        """
        Season views of an OP.GG page, from the listed games of this season alone (no
        request); the season column of the Performance panel uses the rank's win and loss
        counts. `opgg`: the 'opgg' entry of __parseOpggPlayer's result
        """
        games = opgg['season']
        self.performancePanel.setSeason(season_stats.rankedSeasonFallback(rankInfo), 'ranked')
        if season_stats.aggregate(games) is None:
            # after a failed list request, or with a listed game that could not be shown, it
            # is not known whether the player has season games: both views say what the list
            # area says
            notice = None
            if opgg['listFailed']:
                notice = self.__listFailedText()
            elif opgg['skipped']:
                notice = self.__skippedText(opgg['skipped'])
            self.playStyleView.setEmpty(notice)
            if games:
                # season games are listed and every one of them is a remake: the Champions
                # view gets them as its sample and says that it counts none of them
                self.championsView.setSample(games, 'opgg', opgg['capped'],
                                             connector.manager.champs)
            else:
                self.championsView.setEmpty('opgg', notice)
            return
        manager = connector.manager
        self.playStyleView.setSample(games, 'opgg', opgg['capped'], manager.champRoles,
                                     self.games['games'], manager.champs)
        self.championsView.setSample(games, 'opgg', opgg['capped'], manager.champs)
        self.playStyleIconTask = asyncio.create_task(self.__loadPlayStyleIcons(puuid, games))
        self.__loadChampionIconIds(champion_stats.championIds(self.championsView.profiles))

    def __updateRankCards(self, queueMap):
        ranks = self._seasonRanks[1] if self._seasonRanks[0] == self.puuid else {}
        for card, queue in ((self.soloCard, 'RANKED_SOLO_5x5'), (self.flexCard, 'RANKED_FLEX_SR')):
            # an OP.GG page has the LP already, and its puuid is none of the store's
            points = () if self._opgg else rank_history.history(self.puuid, queue)
            card.updateRank(peak_rank.withLp(queueMap.get(queue), ranks.get(queue), points))

    def __loadPeakRanks(self):
        """Also called when a client found without a server name (macOS) gives its platform id after the page loaded"""
        if self._seasonRanksOf and self._seasonRanksOf[0] == self.puuid:
            self.peakRankTask = asyncio.create_task(self.__updatePeakRanks(*self._seasonRanksOf))

    async def __updatePeakRanks(self, puuid, queueMap, riotId):
        """段位卡先画出来, OP.GG 的赛季段位到了再补上 LP"""
        ranks = await peak_rank.fetchRanks(riotId)
        if ranks and puuid == self.puuid:
            self._seasonRanks = (puuid, ranks)
            self.__updateRankCards(queueMap)

    async def __updateGameDetails(self, puuid, rankInfo, games, riotId=None):
        """
        第二阶段: 战绩行显示后逐局拉完整对局, 补上徽章 / 评分 / 参团率与右侧 10 名玩家, 补完一局
        就刷新那一行; 全部补完后再起近期队友 / 对线得分 / 平均段位 / 赛季样本 (它们要用这些结果)
        """
        # at most connector.maxRefCnt rows waiting: a summoner opened next does not queue
        # behind twenty of this one's requests
        try:
            details = await attachCareerDetails(games, puuid, self.__onHistoryDetail, limit=connector.maxRefCnt)
        except Exception as e:
            # the stages below still run (they fetch what they miss), so no loading state stays
            logger.warning(f"career game details failed: {type(e).__name__}", TAG)
            details = None
        if puuid != self.puuid:
            return
        perf_log.shown(type(self).__name__, 'rows-complete', len(games))

        self.summaryCard.updateGames(self.summaryCard.games)  # kill participation
        recent = season_stats.aggregate(games)
        self.performancePanel.setRecent(recent)

        self.teammatesTask = asyncio.create_task(self.__updateRecentTeammates(puuid, games, details))
        self.laningTask = asyncio.create_task(self.__updateLaningScores(puuid, games))
        self.avgRankTask = asyncio.create_task(
            self.__updateAverageRanks(puuid, games, riotId))
        if recent:
            self.seasonTask = asyncio.create_task(
                self.__updateSeasonPerformance(puuid, rankInfo, games))

    def __gameRow(self, gameId):
        for i in range(self.gameInfoLayout.count()):
            row = self.gameInfoLayout.itemAt(i).widget()
            if isinstance(row, CareerGameRow) and row.gameId == gameId:
                return row
        return None

    async def __updateSeasonPerformance(self, puuid, rankInfo, recentGames):
        """赛季样本: 战绩翻页 (至多 season_stats.SEASON_CAP 局); 取不到用排位胜负兜底胜率"""
        try:
            games, source, info = await season_stats.fetchSeasonGames(puuid)
        except Exception:
            games, source, info = None, '', {}
        if puuid != self.puuid:
            return
        if source in ('sgp', 'match') and games:
            # Only SGP supplies teamPosition. LCU season statistics infer lanes from player order.
            self._seasonGames = {g['gameId']: g for g in games}
            self.__addFilterOptions(self.games['games'])
            self.summaryCard.updateGames(self.summaryCard.games)
            self.__refreshActiveFilters()
        # only the newest games: the cap was reached or a later page failed
        capped = bool(info.get('capped') or info.get('partial'))

        season = season_stats.aggregate(games)
        if season is None:
            self.performancePanel.setSeason(season_stats.rankedSeasonFallback(rankInfo), 'ranked')
            self.playStyleView.setEmpty()
            self.championsView.setEmpty()
            perf_log.shown(type(self).__name__, 'season', 0)
            return

        self.performancePanel.setSeason(season, source, capped)
        # Play style re-aggregates the same sample (no extra history requests)
        manager = getattr(connector, 'manager', None)
        self.playStyleView.setSample(games, source, capped,
                                     getattr(manager, 'champRoles', None) or {}, recentGames,
                                     getattr(manager, 'champs', None))
        self.championsView.setSample(games, source, capped, getattr(manager, 'champs', None))
        perf_log.shown(type(self).__name__, 'season', len(games))
        # icons in their own task so they never delay the kill participation fill below
        self.playStyleIconTask = asyncio.create_task(self.__loadPlayStyleIcons(puuid, games))
        self.__loadChampionIconIds(champion_stats.championIds(self.championsView.profiles))

        if source == 'lcu':
            # LCU 战绩列表没有全队击杀: 近期参团率 + 少量补拉完整对局
            try:
                await season_stats.fillLcuKp(games, recentGames, puuid)
            except Exception as e:
                logger.warning(f"kill participation fill failed: {type(e).__name__}", TAG)
                return
            if puuid == self.puuid:
                self.performancePanel.setSeason(season_stats.aggregate(games), source, capped)
                self.playStyleView.setSample(games, source, capped)
                self.championsView.setSample(games, source, capped)

    async def __loadPlayStyleIcons(self, puuid, games):
        try:
            icons = await play_style.championIcons(play_style.topChampionIds(games))
        except Exception as e:
            logger.warning(f"play style icons failed: {type(e).__name__}", TAG)
            return
        if puuid == self.puuid:
            self.playStyleView.setChampionIcons(icons)

    async def __loadChampionIcons(self, puuid, championIds):
        """Champions view icons: its rows up front, a row's lane opponents when expanded"""
        try:
            icons = await play_style.championIcons(championIds)
        except Exception as e:
            logger.warning(f"champion view icons failed: {type(e).__name__}", TAG)
            return
        if puuid == self.puuid:
            self.championsView.setChampionIcons(icons)

    def __loadChampionIconIds(self, championIds):
        """one task per batch; ids already loaded or in flight are not asked for again"""
        self.championIconTasks = [t for t in self.championIconTasks if not t.done()]
        ids = [cid for cid in championIds if cid not in self.championIconIds]
        if ids:
            self.championIconIds.update(ids)
            self.championIconTasks.append(
                asyncio.create_task(self.__loadChampionIcons(self.puuid, ids)))

    def __onChampionExpanded(self, championId):
        self.__loadChampionIconIds(
            champion_stats.opponentIds(self.championsView.profiles, championId))

    def __onLolClientEnded(self):
        """Stop pending work when the League client closes."""
        self.__closeAdvancedHistory()
        self.__stopHistorySearch()
        self._historyHasMore = False
        self.__syncHistoryPagination()
        self.historyFilters.closePopups()
        self.closeMatch()
        self._loadSeq += 1
        self._pagingTask = None
        if any(task and not task.done() for task in (self.detailsTask, self.seasonTask)):
            # stop the loading states instead of leaving them spinning
            self.performancePanel.setSeason(None)
            self.playStyleView.setEmpty()
            self.championsView.setEmpty()
        for task in (self.detailsTask, self.moreDetailsTask, self.seasonTask, self.playStyleIconTask,
                     *self.championIconTasks):
            if task:
                task.cancel()
        self.detailsTask = self.moreDetailsTask = self.seasonTask = self.playStyleIconTask = None
        self.championIconTasks = []
        self.championIconIds = set()

    async def __updateLaningScores(self, puuid, games):
        """Refresh each lane score and update the tags after loading timelines."""
        def onGame(game):
            if puuid != self.puuid:
                return
            row = self.__gameRow(game['gameId'])
            if row:
                row.refreshLaning()

        try:
            await attachLaningScores(games, puuid, onGame)
        except Exception as e:
            logger.warning(f"laning scores failed: {type(e).__name__}", TAG)
        if puuid == self.puuid:
            rated = {id(game) for game in games if 'earlyDeathsWithEnemyJunglerInvolved' in (game or {})}
            if rated and any(id(game) in rated for game in self.summaryCard.games):
                self.summaryCard.updateGames(self.summaryCard.games)

    async def __updateAverageRanks(self, puuid, games, riotId=None):
        """战绩行显示后逐局补上对局平均段位 (OP.GG / 开局时的记录 / 当前段位估算), 补上一局就刷新那一行"""
        def onGame(game):
            if puuid != self.puuid:
                return
            for i in range(self.gameInfoLayout.count()):
                row = self.gameInfoLayout.itemAt(i).widget()
                if isinstance(row, CareerGameRow) and row.gameId == game['gameId']:
                    row.refreshAvgRank()

        try:
            await attachAverageRanks(games, onGame, riotId)
        except Exception as e:
            logger.warning(f"average ranks failed: {type(e).__name__}", TAG)
        else:
            if puuid == self.puuid:
                perf_log.shown(type(self).__name__, 'avg-ranks', len(games))

    def showOverview(self):
        self.viewSwitch.setCurrentItem('overview')
        self.__setCareerMode('overview')

    def __openAdvancedHistory(self):
        if not self.historyReady or self._advancedDialog is not None:
            return
        filters = self.historyFilters
        dialog = AdvancedHistoryDialog(filters.advancedQuery, filters.champions.options,
                                       filters.positions.options, self._historyHasMore, self.window())
        if self._historySearchTarget is not None:
            dialog.count.setValue(self._historySearchTarget)
        self._advancedDialog = dialog
        dialog.finished.connect(lambda result: self.__applyAdvancedHistory(dialog, result))
        dialog.open()

    def __closeAdvancedHistory(self):
        if self._advancedDialog is not None:
            dialog, self._advancedDialog = self._advancedDialog, None
            dialog.reject()

    def __applyAdvancedHistory(self, dialog, result):
        if dialog is not self._advancedDialog:
            return
        self._advancedDialog = None
        if result != QDialog.Accepted:
            return
        self.__resetHistorySearch()
        options, requireAll = dialog.query()
        groups = tuple(group for fields in options if (group := HistoryGroup(**fields)).hasConditions)
        self.historyFilters.setAdvancedQuery(AdvancedHistoryFilter(groups, requireAll) if groups else None)
        self._historySearchTarget = dialog.target
        if dialog.target is not None:
            self._historySearchState = 'searching'
            self._historySearchNow = int(time.time() * 1000)
            self._historySearchTask = asyncio.create_task(self.__collectHistory())
        self.__syncHistoryPagination()
        self.__updateGameInfo()

    def __syncHistoryPagination(self):
        self.moreButton.setVisible(self._historyHasMore and self._historySearchTarget is None)

    def __cancelHistoryTask(self):
        task, self._historySearchTask = self._historySearchTask, None
        if task is not None:
            if self._pagingTask is task:
                self._pagingTask = None
                self.moreButton.setEnabled(True)
            task.cancel()

    def __resetHistorySearch(self):
        self.__cancelHistoryTask()
        self._historySearchTarget = self._historySearchNow = None
        self._historySearchState = ''
        self._historySearchPages = 0
        self.historyFilters.setSearchStatus('', False)
        self.__syncHistoryPagination()

    def __stopHistorySearch(self):
        if self._historySearchTask is not None:
            self.__cancelHistoryTask()
            self._historySearchState = 'stopped'
            self.__updateGameInfo(background=True)

    def __historyFilterChanged(self):
        self.__resetHistorySearch()
        self.__updateGameInfo()

    async def __fetchHistoryPage(self, history, puuid, current):
        offset = self.historyOffset
        page = await connector.getSummonerGamesByPuuidSlowly(puuid, offset, offset + HISTORY_PAGE_SIZE - 1)
        if not current():
            return None
        seen = {g['gameId'] for g in history['games']}
        fresh = []
        for game in page['games']:
            if game['gameId'] not in seen:
                seen.add(game['gameId'])
                fresh.append(game)
        rows = await parseGamesDataConcurrently(fresh) if fresh else []
        return (len(page['games']), rows) if current() else None

    def __appendHistoryPage(self, history, count, rows, *, background=False):
        self.historyOffset += count
        history['games'].extend(rows)
        self.__addFilterOptions(rows)
        self.__updateGameInfo(background=background)

    async def __findHistoryPages(self, history, puuid, current):
        if self.isOpggPage():
            return 'loaded'
        filters = self.historyFilters
        groups = filters.advancedQuery.groups if filters.advancedQuery else ()
        needsPosition = filters.positions.selected or any(group.positions for group in groups)
        if needsPosition or filters.champions.selected or filters.players.selected or any(
                group.enemyChampions for group in groups):
            # The ordinary initial/detail pass may still fill the selected positions or rosters.
            # Stop only this wait when the user cancels the search.
            for dependency in (self.detailsTask, self.moreDetailsTask):
                if dependency is not None and not dependency.cancelled():
                    await asyncio.shield(dependency)
                if not current():
                    return ''
            if needsPosition and self.seasonTask is not None and not self.seasonTask.cancelled():
                await asyncio.shield(self.seasonTask)

        while current():
            games, _, _ = self.__filteredHistory()
            if len(games) >= self._historySearchTarget:
                return 'found'
            if not self._historyHasMore:
                return 'exhausted'
            if self._historySearchPages >= HISTORY_SEARCH_PAGE_LIMIT:
                return 'limited'
            page = await self.__fetchHistoryPage(history, puuid, current)
            if page is None:
                return ''
            count, rows = page
            if not rows:
                self._historyHasMore = False
                self.__syncHistoryPagination()
                return 'exhausted'
            # Commit a whole page only after details so stopping here can safely retry its offset.
            await attachCareerDetails(rows, puuid, limit=connector.maxRefCnt)
            if not current():
                return ''
            self._historySearchPages += 1
            self.__appendHistoryPage(history, count, rows, background=True)
        return ''

    async def __collectHistory(self):
        task = asyncio.current_task()
        if task is not self._historySearchTask:
            return
        history, puuid = self.games, self.puuid

        def current():
            return self._historySearchTask is task and self.games is history

        status = ''
        try:
            async with asyncio.timeout(HISTORY_SEARCH_TIMEOUT):
                if self._pagingTask is not None:
                    # A manual page can be in flight when Find matches is clicked.
                    # Waiting keeps its offset/rows and leaves it running if this search stops.
                    await asyncio.shield(self._pagingTask)
                    if not current():
                        return
                self._pagingTask = task
                self.moreButton.setEnabled(False)
                status = await self.__findHistoryPages(history, puuid, current)
        except asyncio.TimeoutError:
            status = 'timedOut'
        except (Exception, RetryMaximumAttempts, SummonerGamesNotFound) as e:
            logger.warning(f"advanced history search failed: {type(e).__name__}", TAG)
            status = 'failed'
        except asyncio.CancelledError:
            status = 'stopped'
            raise
        finally:
            if current():
                self._historySearchTask = None
                if self._pagingTask is task:
                    self._pagingTask = None
                    self.moreButton.setEnabled(True)
                self._historySearchState = status
                self.__updateGameInfo(background=True)

    @asyncSlot()
    async def loadMore(self):
        # OP.GG lists at most the games already shown
        if self._pagingTask is not None or self.isOpggPage() or self._historySearchTarget is not None:
            return
        history, puuid = self.games, self.puuid
        task = self._pagingTask = asyncio.current_task()

        def current():
            # A failed player lookup changes _loadSeq but leaves this history on screen.
            return self.games is history and self._pagingTask is task

        self.moreButton.setEnabled(False)
        try:
            page = await self.__fetchHistoryPage(history, puuid, current)
            if page is None:
                return
            count, rows = page
            self._historyHasMore = bool(rows)
            self.__syncHistoryPagination()
            if rows:
                self.__appendHistoryPage(history, count, rows)
                self.moreDetailsTask = asyncio.create_task(
                    attachCareerDetails(rows, puuid, self.__onHistoryDetail, limit=connector.maxRefCnt))
                await self.moreDetailsTask
                if current():
                    self.summaryCard.updateGames(self.summaryCard.games)
        finally:
            if current():
                self._pagingTask = None
                self.moreButton.setEnabled(True)

    def closeMatch(self):
        if self.detailTask:
            self.detailTask.cancel()
        if self.detailPanel:
            self.detailPanel.cancelLoad()
            self.gameInfoLayout.removeWidget(self.detailPanel)
            self.detailPanel.hide()
            self.detailPanel.deleteLater()
        if self.detailRow:
            self.detailRow.expanded = False
            self.detailRow.update()
        self.detailRow = self.detailPanel = self.detailTask = None

    def toggleMatch(self, gameId):
        row = next((w for i in range(self.gameInfoLayout.count())
                    if isinstance(w := self.gameInfoLayout.itemAt(i).widget(), CareerGameRow)
                    and str(w.gameId) == str(gameId)), None)
        if row is not None and self.isOpggPage() and row.game['queueId'] in opgg_source.ARENA_QUEUES:
            InfoBar.warning(self.tr("No Arena details"),
                            self.tr("OP.GG does not provide the details of Arena games."),
                            orient=Qt.Vertical, position=InfoBarPosition.BOTTOM_RIGHT,
                            duration=5000, parent=self.window())
            return
        closing = row is self.detailRow and row is not None
        self.closeMatch()
        if closing:
            return
        # A game linked from Game Information may be older than the initial list.
        self.detailRow = row
        if row:
            row.expanded = True
            row.update()
        panel = self.detailPanel = GameDetailView()
        if cfg.get(cfg.obsEnabled) and self.puuid and self.puuid == self.loginSummonerPuuid:
            attachRecordings(panel.titleBar, gameId, self.puuid)
        index = self.gameInfoLayout.indexOf(row) + 1 if row else 0
        self.gameInfoLayout.insertWidget(index, panel)
        if not row:
            close = PushButton(self.tr("Close"))
            close.clicked.connect(self.closeMatch)
            panel.vBoxLayout.insertWidget(0, close, alignment=Qt.AlignRight)
        # Replacing an expanded game above this row changes its position.
        def reveal():
            if self.detailPanel is panel:
                self.gameInfoArea.ensureWidgetVisible(row or panel, 0, 90)
        QTimer.singleShot(0, self, reveal)
        self.detailTask = asyncio.create_task(self.__loadMatch(panel, gameId, self.puuid))

    async def __loadMatch(self, panel, gameId, puuid):
        try:
            await panel.loadMatch(gameId, puuid)
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            if panel is self.detailPanel:
                logger.warning(f"match detail failed: {type(exc).__name__}", "CareerInterface")
                panel.updateGame(None)
                self.detailTask = None
                self.closeMatch()
            return
        if panel is self.detailPanel and panel.fromOpgg:
            self.__setOpggBadge(panel.game)

    def __setOpggBadge(self, game):
        """
        The full game of the expanded OP.GG row arrived: the row gets its badge from it, and
        the summary card and the Play style view count their badges again
        """
        row = self.detailRow
        badge = next(s.get('badge') for team in game['teams'].values()
                     for s in team['summoners'] if s['isCurrent'])
        if row is None or row.game.get('badge') == badge:
            return
        row.game['badge'] = badge
        if badge is not None:
            self._opggBadges[row.game['gameId']] = badge
        row.refreshDetail()
        self.summaryCard.updateGames(self.summaryCard.games)
        self.playStyleView.refreshRecent()

    def __addFilterOptions(self, games):
        players = self.historyFilters.players
        for game in games:
            game['puuid'] = self.puuid
            season = self._seasonGames.get(game['gameId'], {})
            if season.get('position'):
                game['junglePosition'] = season['position']
            if game.get('junglePosition') in self.historyFilters.positions.options:
                self.historyFilters.positions.show()
            if not historyParticipants(game) and season.get('filterParticipants'):
                game['filterParticipants'] = season['filterParticipants']
            for player in historyParticipants(game):
                key, name = player['puuid'], player['name']
                if key and key != BOT_PUUID and name:
                    # Details can arrive out of order. Clear only resets selections.
                    if game['timeStamp'] < self._playerNameTimes.get(key, 0):
                        continue
                    self._playerNameTimes[key] = game['timeStamp']
                    tag = player.get('tagLine')
                    players.addOption(key, f"{name}#{tag}" if tag else name)

    def __onHistoryDetail(self, game):
        if not any(loaded is game for loaded in self.games.get('games', [])):
            return
        self.__addFilterOptions([game])
        row = self.__gameRow(game['gameId'])
        if row:
            row.refreshDetail()
        self.__refreshActiveFilters()

    def __refreshActiveFilters(self):
        filters = self.historyFilters
        if (filters.champions.selected or filters.players.selected or filters.positions.selected
                or filters.advancedQuery or self._historySearchTarget is not None):
            self.__updateGameInfo(background=True)

    def __filteredHistory(self):
        filters = self.historyFilters
        state = HistoryFilter(
            winLoss=filters.result.currentData(), timeRange=filters.timeRange.currentData(),
            championIds=frozenset(filters.champions.selected), summonerPuuids=frozenset(filters.players.selected),
            positions=frozenset(filters.positions.selected) if not filters.positions.isHidden() else frozenset(),
            cleanSamples=filters.clean.isChecked())
        now = self._historySearchNow if self._historySearchNow is not None else int(time.time() * 1000)
        key = self.queueFilter.currentRouteKey()
        queues = {'430': (400, 430, 490), '1700': (1700, 1710)}
        queueIds = queues.get(key, (int(key),)) if key != '0' else ()
        query = filters.advancedQuery
        useAdvanced = query is not None or self._historySearchTarget is not None
        games, unknown, seen = [], 0, set()
        for game in self.games.get('games', []):
            if queueIds and game['queueId'] not in queueIds:
                continue
            if not matchesHistory(game, state, now):
                continue
            if useAdvanced:
                gameId = game['gameId']
                if gameId in seen:
                    continue
                seen.add(gameId)
                match = matchesAdvancedHistory(game, query) if query is not None else True
                if match is None:
                    unknown += 1
                if match is not True:
                    continue
            games.append(game)
        return games, unknown, state

    def __updateHistoryStatus(self, games, unknown):
        target = self._historySearchTarget
        state = self._historySearchState
        text = ''
        if target is not None:
            if state == 'searching':
                text = self.tr("Searching… %1 of %2 matches · %3 pages checked")
            elif state == 'loaded':
                text = self.tr("Found %1 of %2 matches in the loaded history.")
            elif state == 'exhausted':
                text = self.tr("No more history from this source. Found %1 of %2 matches.")
            elif state == 'limited':
                text = self.tr("Search limit reached. Found %1 of %2 matches.")
            elif state == 'stopped':
                text = self.tr("Search stopped. Found %1 of %2 matches.")
            elif state == 'timedOut':
                text = self.tr("Search timed out. Found %1 of %2 matches.")
            elif state == 'failed':
                text = self.tr("Unable to load more history. Found %1 of %2 matches.")
            else:
                text = self.tr("Found %1 of %2 matches.")
            text = text.replace('%1', str(min(len(games), target))).replace('%2', str(target)).replace(
                '%3', str(self._historySearchPages))
        if unknown:
            text += (' ' if text else '') + self.tr("Matches skipped due to unavailable filter data: %1.").replace(
                '%1', str(unknown))
        self.historyFilters.setSearchStatus(text, state == 'searching')

    def __updateGameInfo(self, *, background=False):
        games, unknown, state = self.__filteredHistory()
        self.__updateHistoryStatus(games, unknown)
        if self._historySearchTarget is not None:
            games = games[:self._historySearchTarget]
        hitGames, kills, deaths, assists, wins, losses = parseGames(games)

        if background and hitGames == self.summaryCard.games:
            return
        # A late roster can add matches while another row is expanded.
        visible = {game['gameId'] for game in hitGames}
        if not background or (self.detailRow and self.detailRow.gameId not in visible):
            self.closeMatch()
        rows = {}
        while self.gameInfoLayout.count():
            widget = self.gameInfoLayout.takeAt(0).widget()
            if background and isinstance(widget, CareerGameRow) and widget.gameId in visible:
                rows[widget.gameId] = widget
            elif widget and widget is not self.detailPanel:
                if isinstance(widget, CareerGameRow):
                    self._rowPaintCache.discard(widget)
                widget.deleteLater()

        if self.detailPanel and not self.detailRow:
            self.gameInfoLayout.addWidget(self.detailPanel)
        for game in hitGames:
            bar = rows.get(game['gameId']) or CareerGameRow(game, self.puuid,
                                                           paintCache=self._rowPaintCache)
            self.gameInfoLayout.addWidget(bar)
            if bar is self.detailRow:
                self.gameInfoLayout.addWidget(self.detailPanel)
            self.gameInfoLayout.addSpacing(5)

        self.summaryCard.updateGames(hitGames)

        opgg = self._opgg
        if opgg and opgg['listFailed']:
            # the number of recent games is not known after a failed list request
            self.recent20GamesLabel.setText(self.tr('Recent matches'))
        else:
            self.recent20GamesLabel.setText(
                self.tr('Recent matches') + " " + self.tr('(Last') + f" {len(hitGames)} " +
                self.tr('games)')
            )
        self.winsLabel.setText(self.tr('Wins:') + f" {wins}")
        self.lossesLabel.setText(self.tr('Losses:') + f" {losses}")
        kda = self.tr('KDA:') + f" {kills} / {deaths} / {assists}"
        kda += self.tr("(")
        kda += f"{(kills + assists) / (1 if deaths == 0 else deaths):.1f}"
        kda += self.tr(")")
        self.kdaLabel.setText(kda)

        if not hitGames:
            noFilters = state == HistoryFilter() and self.historyFilters.advancedQuery is None
            if opgg and opgg['listFailed']:
                text = self.__listFailedText()
            elif opgg and self.queueFilter.currentRouteKey() == '0' and noFilters:
                # with a listed game that could not be shown, the line below alone says so
                text = "" if opgg['skipped'] else self.tr("OP.GG has no recent matches for this player.")
            else:
                text = self.tr("No matches in this mode") if noFilters else self.tr("No matches fit these filters")
            if text:
                self.gameInfoLayout.addWidget(QLabel(text), alignment=Qt.AlignCenter)
        if opgg and opgg['skipped']:
            skipped = QLabel(self.__skippedText(opgg['skipped']))
            skipped.setObjectName("secondaryLabel")
            self.gameInfoLayout.addWidget(skipped, alignment=Qt.AlignCenter)
        self.gameInfoLayout.addSpacerItem(
            QSpacerItem(1, 1, QSizePolicy.Minimum, QSizePolicy.Expanding))

    def setLoginSummonerPuuid(self, name):
        self.loginSummonerPuuid = name

    def getSummonerName(self):
        if self.showTagLine:
            res = f'{self.name.text()}{self.tagLineLabel.text()}'
        else:
            res = self.name.text()

        return res

    def isLoginSummoner(self):
        return self.loginSummonerPuuid == None or self.loginSummonerPuuid == self.puuid

    def __onRecentTeammatesButtonClicked(self):
        view = TeammatesFlyOut()

        if self.recentTeammatesInfo:
            view.setLoadingPageEnabled(False)
            view.updateSummoners(self.recentTeammatesInfo)

        self.recentTeammatesFlyout = Flyout.make(
            view, self.recentTeamButton, self, FlyoutAnimationType.DROP_DOWN)
        self.recentTeammatesFlyout.closed.connect(
            self.__resetRecentTeammatesFlyout)

    def __resetRecentTeammatesFlyout(self):
        self.recentTeammatesFlyout = None

    async def __updateRecentTeammates(self, puuid, games, details):
        info = await getRecentTeammates(games, puuid, details, onGame=self.__onHistoryDetail)
        if puuid != self.puuid:
            return
        self.recentTeammatesInfo = info

        if self.recentTeammatesFlyout:
            self.recentTeammatesFlyout.close()
            self.__onRecentTeammatesButtonClicked()


class TeammatesFlyOut(FlyoutViewBase):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.vBoxLayout = QVBoxLayout(self)
        self.stackedWidget = QStackedWidget()

        self.loadingPageWidget = QWidget()
        self.infoPageWidget = QWidget()

        self.loadingVBoxLayout = QVBoxLayout(self.loadingPageWidget)
        self.infopageVBoxLayout = QVBoxLayout(self.infoPageWidget)

        self.processRing = IndeterminateProgressRing()

        self.__initLayout()

    def __initLayout(self):
        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.loadingVBoxLayout.addWidget(
            self.processRing, alignment=Qt.AlignCenter)

        self.vBoxLayout.addWidget(self.stackedWidget)

        self.stackedWidget.addWidget(self.loadingPageWidget)
        self.stackedWidget.addWidget(self.infoPageWidget)

        self.stackedWidget.setFixedHeight(352)
        self.stackedWidget.setFixedWidth(490)

    def clear(self):
        while self.infopageVBoxLayout.count():
            item = self.infopageVBoxLayout.takeAt(0)
            if item is not None and item.widget():
                item.widget().deleteLater()

    def updateSummoners(self, info):
        for summoner in info['summoners']:
            infoBar = TeammateInfoBar(summoner)
            self.infopageVBoxLayout.addWidget(infoBar, stretch=1)

        length = len(info['summoners'])
        spacing = self.infopageVBoxLayout.spacing()

        if length < 5:
            self.infopageVBoxLayout.addStretch(5 - length)
            self.infopageVBoxLayout.addSpacing(spacing * (5 - length))

    def setLoadingPageEnabled(self, enable):
        index = 0 if enable else 1
        self.stackedWidget.setCurrentIndex(index)


class TeammateInfoBar(ColorAnimationFrame):
    # closed = Signal()

    def __init__(self, summoner, parent=None):
        super().__init__(type='default', parent=parent)
        self._pressedBackgroundColor = self._hoverBackgroundColor

        self.hBoxLayout = QHBoxLayout(self)

        self.icon = RoundIcon(summoner['icon'], 40, 4, 4)
        self.name = SummonerName(summoner['name'] or '?', tagLine=summoner.get('tagLine'))
        self.name.setWordWrap(False)
        self.nameText = ElidedText(self.name, summoner['name'] or '?', Qt.ElideRight)
        if summoner.get('tagLine'):
            fullName = f"{self.nameText.fullText}#{summoner['tagLine']}"
            self.name.setToolTip(f"<qt>{escape(fullName)}</qt>")

        self.totalTitle = QLabel(self.tr("Total: "))
        self.totalLabel = QLabel(str(summoner["total"]))
        self.winsTitle = QLabel(self.tr("Wins: "))
        self.winsLabel = ColorLabel(str(summoner['wins']), 'win')
        self.lossesTitle = QLabel(self.tr("Losses: "))
        self.lossesLabel = ColorLabel(str(summoner['losses']), 'lose')

        self.__initWidget()
        self.__initLayout()

        self.setFixedHeight(62)

        self.name.clicked.connect(
            lambda: signalBus.toCareerInterface.emit(summoner['puuid']))

    def __initWidget(self):
        for label in (self.totalLabel, self.winsLabel, self.lossesLabel):
            label.setMinimumWidth(24)

        self.totalLabel.setObjectName('totalLabel')
        self.winsLabel.setObjectName("winsLabel")
        self.lossesLabel.setObjectName("lossesLabel")

        self.totalTitle.setAlignment(Qt.AlignCenter)
        self.totalLabel.setAlignment(Qt.AlignCenter)
        self.winsTitle.setAlignment(Qt.AlignCenter)
        self.winsLabel.setAlignment(Qt.AlignCenter)
        self.lossesTitle.setAlignment(Qt.AlignCenter)
        self.lossesLabel.setAlignment(Qt.AlignCenter)

    def __initLayout(self):
        self.hBoxLayout.addWidget(self.icon)
        self.hBoxLayout.addWidget(self.name, 1)
        self.hBoxLayout.addWidget(self.totalTitle)
        self.hBoxLayout.addWidget(self.totalLabel)
        self.hBoxLayout.addWidget(self.winsTitle)
        self.hBoxLayout.addWidget(self.winsLabel)
        self.hBoxLayout.addWidget(self.lossesTitle)
        self.hBoxLayout.addWidget(self.lossesLabel)


class ChampionsCard(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(0, 0, 0, 0)

        self.setFixedHeight(33)

    def updateChampions(self, champions):
        self.clear()

        for champion in champions:
            icon = RoundIcon(champion['icon'], 28, 2, 2)

            toolTip = self.tr("Total: ") + str(champion['total']) + "   "
            toolTip += self.tr("Wins: ") + str(champion['wins']) + "   "
            toolTip += self.tr("Losses: ") + str(champion['losses']) + "   "
            toolTip += self.tr("Win Rate: ")
            toolTip += ("100" if champion['losses'] == 0 else "{:.2f}".format(
                champion['wins'] * 100 / (champion['wins'] + champion['losses']))) + "%"
            icon.setToolTip(toolTip)
            icon.installEventFilter(
                ToolTipFilter(icon, 0, ToolTipPosition.TOP))

            self.hBoxLayout.addWidget(icon, alignment=Qt.AlignCenter)

    def clear(self):
        while self.hBoxLayout.count():
            item = self.hBoxLayout.takeAt(0)
            if item is not None and item.widget():
                item.widget().deleteLater()
