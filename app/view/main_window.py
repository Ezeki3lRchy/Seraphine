import os
import sys
import time
import webbrowser
from pathlib import Path

import pyperclip

import asyncio
from qasync import asyncClose, asyncSlot, asyncWrap
from PySide6.QtCore import Qt, Signal, QSize, QTimer, QRect, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QGuiApplication
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QWidget, QHBoxLayout

from app.common.qfluentwidgets import (NavigationItemPosition, InfoBar, InfoBarPosition, Action,
                                       FluentWindow, SplashScreen, MessageBox, SmoothScrollArea,
                                       ToolTipFilter, FluentIcon, ToolTipPosition, SystemThemeListener, qconfig, PushButton,
                                       PrimaryPushButton)
from qfluentwidgets.common.style_sheet import updateStyleSheet

from app.view.start_interface import StartInterface
from app.view.setting_interface import SettingInterface
from app.view.career_interface import CareerInterface
from app.view.star_invitation import StarInvitation
from app.view.saved_players_interface import SavedPlayersInterface
from app.view.media_interface import MediaInterface
from app.view.game_info_interface import GameInfoInterface
from app.view.automation_interface import AutomationInterface
from app.view.overlays_interface import OverlaysInterface
from app.view.quick_messages import QuickMessages
from app.view.game_settings_interface import GameSettingsInterface
from app.view.client_tools_interface import ClientToolsInterface
from app.view.obs_settings import ObsPage
from app.view.obs_launcher import ObsLauncher
from app.view.opgg_window import OpggWindow
from app.common.client_launch import find_riot_league
from app.common.util import github, getLoLPathByRegistry, getLoLPathByScan, checkUpdateOutcome
from app.common import platform
from app.common import autostart
from app.components.avatar_widget import NavigationAvatarWidget
from app.components.temp_system_tray_menu import TmpSystemTrayMenu
from app.components.window_fitter import SidebarFitter, WindowFitter
from app.common.icons import Icon
from app.common.config import cfg, VERSION, BETA, GITHUB_URL
from app.common.logger import logger
from app.common.signals import signalBus
from app.common import error_policy
from app.common import perf_log
from app.common.error_policy import ErrorPolicy
from app.components.message_box import (UpdateMessageBox, NoticeMessageBox,
                                        WaitingForLolMessageBox, ExceptionMessageBox,
                                        ChangeDpiMessageBox, isPackaged)
from app.common.update_stage import (BackgroundUpdater, GAME_PHASES, stagedUpdateAsync,
                                     stagedFor, applyStagedUpdate, markerApplicable,
                                     isNewer, hasDigest, installWritable, releaseVersion)
from app.common.update_progress import Throttle, progressPayload, progressText
from app.common import update_schedule
from app.common.window_size import WINDOW_SIZES, fittingSize
from app.lol.exceptions import (SummonerGamesNotFound, RetryMaximumAttempts,
                                SummonerNotFound, SummonerNotInGame, SummonerRankInfoNotFound)
from app.lol.listener import (LolProcessExistenceListener, StoppableThread)
from app.lol.connector import connector, errorSummary, isReported
from app.lol.tools import (parseAllyGameInfo, parseLobbyGameInfo, parseGameInfoByGameflowSession,
                           getAllyOrderByGameRole, getTeamColor, autoBan, autoPick,
                           autoComplete, autoSwap, autoTrade, ChampionSelection,
                           SERVERS_NAME, SERVERS_SUBSET, showOpggBuild, autoShow,
                           parseEnemyChampSelectInfo, visibleEnemies,
                           lobbyHistoryQueueFilter, splitCustomLobbyTeams, withSessionSpells,
                           separateTeams)
from app.lol.champions import ChampionAlias
from app.lol.chat_reveal import revealSlots
from app.lol.opgg import opgg
from app.lol import opgg_source, saved_players
from app.lol.live_client import liveClientPoller
from app.lol.recordings import RecordingService
from app.lol.avg_rank import snapshotGame
from app.common.client_focus import ClientFocusKeeper
from app.components.gold_overlay import GoldOverlay
from app.components.ledger_panel import LedgerPanel
from app.lol.ledger_data import LedgerDatabase, LedgerDataError

import threading

TAG = "MainWindow"

# Gameflow phases in which the lobby page may be (re)painted: the party is still the
# lobby while queueing; from champ select on its own flows own the game info page
LOBBY_REFRESH_STATUSES = ('Lobby', 'Matchmaking', 'ReadyCheck')
PLAYING_PHASES = ('GameStart', 'InProgress')
FIVE_PLAYER_QUEUES = (400, 420, 430, 440, 450, 490)


class _GameEntry:
    """Share one roster load across the two notifications for entering a game."""

    def __init__(self):
        self.task = None
        self.phase = None

    def reset(self):
        task, self.task = self.task, None
        if task is not None and not task.done():
            task.cancel()

    async def load(self, start, phase, current):
        async def begin():
            owner = asyncio.current_task()
            try:
                return await start(lambda: self.task is owner)
            except BaseException:
                if self.task is owner:
                    self.task = None  # the next notification can retry
                raise

        # Only an InProgress that joined an early GameStart can retry. The
        # replacement belongs to InProgress, so it can never retry itself.
        while True:
            if self.task is None:
                self.phase = phase
                self.task = asyncio.create_task(begin())
            task = self.task
            joinedEarlyStart = self.phase == 'GameStart' and phase == 'InProgress'
            try:
                incomplete = await asyncio.shield(task)
            except asyncio.CancelledError:
                if current() or not task.cancelled():
                    raise
                return
            except (Exception, RetryMaximumAttempts, SummonerNotFound, SummonerNotInGame,
                    SummonerGamesNotFound, SummonerRankInfoNotFound):
                if not current():
                    return
                if not joinedEarlyStart:
                    raise
                incomplete = True
            if not (incomplete and joinedEarlyStart and current()):
                return
            self.reset()


def itemFullPrice(itemId):
    """Full gold price of an item from the client's items.json (priceTotal), or None before
    the connector has loaded it or for an unknown id; the live item value falls back to the
    game's own (combine-cost) price then"""
    manager = getattr(connector, 'manager', None)
    info = manager.getItemInfo(itemId) if manager is not None else None
    return info.get('priceTotal') if info else None


liveClientPoller.fullPrice = itemFullPrice


class MainWindow(FluentWindow):
    mainWindowHide = Signal(bool)
    showUpdateMessageBox = Signal(dict)
    periodicUpdateFound = Signal(dict)
    showNoticeMessageBox = Signal(str)
    checkUpdateFailed = Signal()
    showUpToDateInfo = Signal()
    fetchNoticeFailed = Signal()
    # Routes exceptHook's dialog to the GUI thread (see exceptHook / __onShowExceptionMessageBox).
    showExceptionMessageBox = Signal(str)
    # Same routing for the non-fatal outcomes: (error_policy action, reason, text)
    showExceptionNotice = Signal(str, str, str)
    # Seraphine ends, the window does not go to the tray
    closing = Signal()

    def __init__(self):
        super().__init__()

        logger.critical(f"Seraphine started, version: {BETA or VERSION}", TAG)

        self.__initConfig()
        self.__initWindow()
        self.__initSystemTray()

        # "跟随系统" 时, Windows 切换深浅色后即时跟随 (不必重启)
        self.themeListener = SystemThemeListener(self)
        self.themeListener.systemThemeChanged.connect(self.__onSystemThemeChanged)
        self.themeListener.start()

        # create sub interface
        self.startInterface = StartInterface(self)
        self.careerInterface = CareerInterface(self)
        self.searchInterface = self.careerInterface.searchBar
        self.savedPlayersInterface = SavedPlayersInterface(self)
        self.mediaInterface = MediaInterface(self, ObsPage(self.startObsAction))
        self.gameInfoInterface = GameInfoInterface(self)
        self.automationInterface = AutomationInterface(self)
        self.quickMessages = QuickMessages(self)
        self.closing.connect(self.quickMessages.close)
        self.overlaysInterface = OverlaysInterface(self, quickMessages=self.quickMessages)
        self.gameSettingsInterface = GameSettingsInterface(self)
        self.clientToolsInterface = ClientToolsInterface(self)
        self.settingInterface = SettingInterface(self)

        logger.critical("Seraphine interfaces initialized", TAG)

        # create listener
        self.isClientProcessRunning = False
        # number of the newest request to open a player with no client (see __offlinePlayerId)
        self._offlineOpenSeq = 0
        # the task that asks a client found without a server name for its platform id
        # (see __rememberAccountByPlatformId), None when there is none
        self._accountLookup = None
        # pid -> consecutive failed start-ups of that client (see __onClientStartFailed)
        self._clientStartFailures = {}
        self.processListener = LolProcessExistenceListener(self)
        self.startInterface.accountPanel.leagueOpened.connect(self.processListener.requestScan)
        self.checkUpdateThread = StoppableThread(
            target=self.checkUpdate, parent=self)
        self.manualCheckThread = None
        self.manualCheckBusy = False
        self.updateBoxOpen = False
        self.checkUpdateLock = threading.Lock()
        # hourly check while the app runs (app/common/update_schedule.py)
        self.periodicCheckThread = None
        self.updateCheckTimer = QTimer(self)
        self.updateCheckTimer.setInterval(update_schedule.INTERVAL_MS)
        self.updateCheckTimer.timeout.connect(self.__onUpdateCheckTimer)
        # Background download + "ready, restart now" prompt (UI thread only)
        self.backgroundUpdater = BackgroundUpdater(
            self.__onUpdateReady, onStarting=self.__onUpdateStaging,
            onProgress=self.__onBackgroundProgress, resumable=True)
        self._updateProgressThrottle = Throttle()
        # closable bar showing a background download; closing it does not cancel
        self._updateProgressBar = None
        self._updateProgressDismissed = None  # version whose bar the user closed
        self._lastReadyMarker = None  # last update offered as ready (card's restart)
        self._updateReadyBar = None
        self._updateReadyMarker = None
        self._updateReadyButton = None  # (button, its normal text)
        self._applyingUpdate = False
        self.checkNoticeThread = StoppableThread(
            target=lambda: self.checkNotice(False), parent=self)

        logger.critical("Seraphine listerners started", TAG)

        self.currentSummoner = None

        self.recordings = RecordingService(lambda: self.currentSummoner, signalBus.obsStatusChanged.emit)
        signalBus.obsSettingsChanged.connect(self.recordings.configure)
        signalBus.recordingContext.connect(self.recordings.context)
        liveClientPoller.onSample = self.recordings.sample
        self.recordings.configure()

        self.isGaming = False
        self.isTrayExit = False
        self.championSelection = ChampionSelection()
        self.closing.connect(self.championSelection.reset)
        for item in (cfg.enableAramBenchSwap, cfg.aramBenchChampions, cfg.aramBenchSwapDelay):
            item.valueChanged.connect(self.__onAramBenchSettingsChanged)

        self.lastTipsTime = time.time()
        self.lastTipsType = None

        self.__initInterface()
        self.__initNavigation()
        self.__initStarInvitation()
        # The listener can report an absent client on its very first poll.
        self.__conncetSignalToSlot()
        self.__initListener()
        perf_log.start(self)

        self.splashScreen.finish()

        self.opggWindow = OpggWindow()
        self.goldOverlay = GoldOverlay()
        self._ledgerTasks = set()
        self.ledgerDb, self.ledgerPanel = self.__createLedger()

        logger.critical("Seraphine initialized", TAG)
        # From here an uncaught exception no longer ends the session (see exceptHook)
        self.errorPolicy.finishStartup()

        QTimer.singleShot(0, self.__offerStagedUpdate)

        # "Launch at startup": an entry left behind by a moved install follows it
        autostart.repair()

        self.__silentStart()

    def __initStarInvitation(self):
        if cfg.get(cfg.starInvitationSeen):
            return
        page = self.careerInterface
        invitation = StarInvitation(page, self.__canInvite)
        page.vBoxLayout.addWidget(invitation)
        self.showNoticeMessageBox.connect(invitation.dismiss)
        self.showUpdateMessageBox.connect(invitation.dismiss)
        self.periodicUpdateFound.connect(invitation.dismiss)

    def __canInvite(self):
        page = self.careerInterface
        return (self.isClientProcessRunning and page.historyReady
                and page.detailPanel is None and self._gameStatus in ('None', 'Lobby') and not self.isGaming
                and not self.checkUpdateThread.isRunning() and not self.checkNoticeThread.isRunning()
                and not self.updateBoxOpen and not self.manualCheckBusy and self.periodicCheckThread is None
                and not self.backgroundUpdater.isBusy() and not self._applyingUpdate
                and self._updateProgressBar is None and self._updateReadyBar is None
                and not any(bar.isVisible() for bar in self.findChildren(InfoBar)))

    def __createLedger(self):
        """The cooldown ledger's database (bundled baseline + cache + the user's priorities,
        files only: no request at start-up) and its panel, which shows itself only while
        cfg.enableCooldownLedger is on. (None, None) when the baseline cannot be read"""
        try:
            db = LedgerDatabase().load()
        except LedgerDataError as e:
            logger.error(f"ledger db unavailable ({type(e).__name__}); no cooldown ledger", TAG)
            return None, None
        except Exception as e:  # start-up: the error policy is not armed yet
            logger.error(f"ledger db failed ({type(e).__name__}); no cooldown ledger", TAG)
            return None, None
        try:
            logger.info(f"ledger db: baseline {db.baselinePatch}, cache {db.cachePatch or 'none'}, "
                        f"{len(db.data['champions'])} champions", TAG)
            panel = LedgerPanel(db, spellIcon=connector.getSummonerSpellIcon,
                                itemIcon=connector.getItemIcon,
                                runeIcon=connector.getRuneIcon,
                                spellKnown=lambda i: i in connector.manager.spells)
            panel.enemiesSeen.connect(self.__onLedgerEnemiesSeen)
        except Exception as e:
            logger.error(f"ledger panel failed ({type(e).__name__}); no cooldown ledger", TAG)
            return None, None
        return db, panel

    def __onLedgerEnemiesSeen(self, enemies):
        """A game's enemies passed the panel's gate: fetch the skill priorities the cache
        lacks from OP.GG (GET only, the app's OP.GG session) in a background task; the panel
        keeps using the baseline / cache meanwhile and picks the result up on its next use"""
        if self.ledgerDb is None or not cfg.get(cfg.enableCooldownLedger):
            return
        session = opgg.session
        if session is None or session.closed:  # no client session: try in a later game
            return
        task = asyncio.ensure_future(self.ledgerDb.refresh(opgg.getChampionBuildData, enemies))
        self._ledgerTasks.add(task)
        task.add_done_callback(self._ledgerTasks.discard)

    async def __cancelLedgerRefresh(self):
        """Stop ledger refreshes on disconnect or shutdown.
        A shared OP.GG fetch continues while another caller is waiting for it.
        """
        tasks = list(self._ledgerTasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def __closeLedger(self):
        """Shutdown: a running refresh is cancelled, the panel stops following the live data
        and the settings"""
        await self.__cancelLedgerRefresh()
        if self.ledgerPanel is not None:
            self.ledgerPanel.disconnectSources()
            self.ledgerPanel.close()

    def __initConfig(self):
        saved = cfg.get(cfg.lolFolder)
        folders = [saved] if isinstance(saved, str) else saved
        if not isinstance(folders, list):
            folders = []
        # Old configs sometimes stored the empty path as the current directory.
        folders = [p for p in folders if isinstance(p, str) and p.strip()
                   and Path(p) != Path.cwd()]
        if not folders:
            path = getLoLPathByScan() if platform.IS_MACOS else getLoLPathByRegistry()
            # An uninstalled CN client may leave its registry key behind.
            if platform.IS_WINDOWS and (not path or not os.path.isfile(Path(path) / "Client.exe")):
                path = find_riot_league()
            if path:
                folders = [path]
        if folders != saved:
            cfg.set(cfg.lolFolder, folders)

    def __initInterface(self):
        self.__lockInterface()

        self.startInterface.setObjectName("startInterface")
        self.startInterface.accountPanel.gameSettingsRequested.connect(
            lambda: self.checkAndSwitchTo(self.gameSettingsInterface))
        self.careerInterface.setObjectName("careerInterface")
        self.savedPlayersInterface.setObjectName("savedPlayersInterface")
        self.mediaInterface.setObjectName("mediaInterface")
        self.gameInfoInterface.setObjectName("gameInfoInterface")
        self.automationInterface.setObjectName("automationInterface")
        self.overlaysInterface.setObjectName("overlaysInterface")
        self.gameSettingsInterface.setObjectName("gameSettingsInterface")
        self.clientToolsInterface.setObjectName("clientToolsInterface")
        self.settingInterface.setObjectName("settingInterface")

    def __initNavigation(self):
        pos = NavigationItemPosition.SCROLL

        self.navigationInterface.addSeparator(NavigationItemPosition.TOP)

        self.navigationInterface.addItemHeader(self.tr("Players and matches"), pos)
        self.addSubInterface(
            self.startInterface, Icon.HOME, self.tr("Start"), pos)
        self.addSubInterface(
            self.careerInterface, Icon.PERSON, self.tr("Career"), pos)
        self.navigationInterface.addItem(
            routeKey='playerSearch', icon=Icon.SEARCH, text=self.tr("Search"),
            onClick=self.__focusSearch, selectable=False, position=pos, tooltip=self.tr("Search"))
        self.addSubInterface(
            self.savedPlayersInterface, Icon.STAR, self.tr("Saved players"), pos)

        self.navigationInterface.addSeparator(pos)
        self.navigationInterface.addItemHeader(self.tr("Match tools"), pos)
        self.addSubInterface(
            self.gameInfoInterface, Icon.GAME, self.tr("Game Information"), pos)
        messages = self.tr("Quick messages")
        shortcut = self.navigationInterface.addItem(
            routeKey='quickMessages', icon=FluentIcon.CHAT, text=messages, tooltip=messages,
            onClick=self.quickMessages.edit, selectable=False, position=pos)
        shortcut.setAccessibleName(messages)
        self.addSubInterface(
            self.overlaysInterface, Icon.DUALSCREEN, self.tr("Overlays"), pos)
        self.addSubInterface(
            self.automationInterface, FluentIcon.ROBOT, self.tr("Automation"), pos)

        self.navigationInterface.addSeparator(pos)
        self.navigationInterface.addItemHeader(self.tr("Recordings and tools"), pos)
        self.addSubInterface(
            self.mediaInterface, FluentIcon.LIBRARY, self.tr("Media library"), pos)
        self.addSubInterface(
            self.gameSettingsInterface, Icon.SLIDERS,
            self.tr("Game settings"), pos)
        self.addSubInterface(
            self.clientToolsInterface, Icon.WRENCH, self.tr("Client tools"), pos)

        pos = NavigationItemPosition.BOTTOM
        self.navigationInterface.addSeparator(pos)

        for key, action in (('startOBS', self.startObsAction), ('startOBSSteam', self.startObsAction.viaSteam)):
            button = self.navigationInterface.addItem(
                routeKey=key, icon=action.fluentIcon, text=action.text(), onClick=action.trigger,
                selectable=False, position=pos, tooltip=action.text())
            action.enabledChanged.connect(button.setEnabled)

        self.navigationInterface.addItem(
            routeKey='Opgg',
            icon=QIcon("app/resource/images/opgg.svg"),
            text="OP.GG",
            onClick=self.showOpggWindow,
            selectable=False,
            position=pos,
            tooltip="OP.GG"
        )

        self.navigationInterface.addItem(
            routeKey='Notice',
            icon=Icon.ALERT,
            text=self.tr("Notice"),
            onClick=lambda: threading.Thread(
                target=lambda: self.checkNotice(True)).start(),
            selectable=False,
            position=pos,
            tooltip=self.tr("Notice"),
        )

        self.navigationInterface.addSeparator(pos)

        self.avatarWidget = NavigationAvatarWidget(
            avatar="app/resource/images/game.png", name=self.tr("Start LOL"))
        self.navigationInterface.addWidget(
            routeKey="avatar",
            widget=self.avatarWidget,
            onClick=self.__onAvatarWidgetClicked,
            position=pos,
        )
        self._avatarTip = ToolTipFilter(self.avatarWidget, 0, ToolTipPosition.TOP)
        self.avatarWidget.installEventFilter(self._avatarTip)
        cfg.streamPrivacy.valueChanged.connect(self.__onStreamPrivacyChanged)

        self.addSubInterface(
            self.settingInterface, FluentIcon.SETTING,
            self.tr("Settings"), pos,
        )

        # set the maximum width
        self.navigationInterface.setExpandWidth(250)
        expandedWidth = WINDOW_SIZES[0].width()
        self.navigationInterface.setMinimumExpandWidth(expandedWidth)
        if self.width() >= expandedWidth:
            self.navigationInterface.expand(useAni=False)

        # every item is in sight on a 1280 x 720 screen with a taskbar
        panel = self.navigationInterface.panel
        for layout in (panel.topLayout, panel.scrollLayout, panel.bottomLayout):
            layout.setSpacing(0 if platform.IS_MACOS else 1)
        self.sidebarFitter = SidebarFitter(panel)

    def __conncetSignalToSlot(self):
        # From listener:
        signalBus.tasklistNotFound.connect(self.__showWaitingMessageBox)
        signalBus.lolClientStarted.connect(self.__onLolClientStarted)
        signalBus.lolClientEnded.connect(self.__onLolClientEnded)
        signalBus.lolClientChanged.connect(self.__onLolClientChanged)
        signalBus.lolClientAbsent.connect(self.__onLolClientAbsent)
        signalBus.terminateListeners.connect(self.__terminateListeners)

        # From connector
        signalBus.currentSummonerProfileChanged.connect(
            self.__onCurrentSummonerProfileChanged)
        signalBus.reviewRequested.connect(self.__openReview)
        signalBus.gameStatusChanged.connect(
            self.__onGameStatusChanged)
        # Auto accept: minimizes the client again when a ready check brings it to the
        # front. Its own slot, so it acts at once and not after the handler's awaits
        self.clientFocus = ClientFocusKeeper(self.__showClientAgain, self)
        signalBus.gameStatusChanged.connect(self.clientFocus.onPhase)
        signalBus.champSelectChanged.connect(
            self.__onChampSelectChanged)

        # 组队大厅成员战绩: puuid 缓存 (只查新成员) + 防抖 (合并连续成员变动)
        self._lobbyGameInfoCache = {}
        # 缓存里的战绩是按哪个队列过滤的 (见 historyQueueFilter); 大厅换模式后要重查
        self._lobbyQueueFilter = None
        # The enemy side shows the other team of a custom lobby (cleared when it empties)
        self._lobbyEnemyShown = False
        # Bumped by every lobby refresh; only the newest refresh may paint
        self._lobbyRefreshSeq = 0
        # None means unknown, while the string 'None' is the confirmed idle phase.
        self._gameStatus = None
        # Bumped by every __onGameStatusChanged: events run as concurrent tasks, and after
        # an await only the newest may commit isGaming / the title / the champ select start
        self._gameStatusSeq = 0
        self._gameEntry = _GameEntry()
        # 这次选人的队列, 己方 / 敌方战绩都按它过滤
        self._champSelectQueueId = None

        # 选人阶段揭示隐藏队友: 队友是陆续进入选人聊天房的, 开局那一次只能拿到一部分,
        # 之后在选人事件里节流地重读名单, 名单变长就用缓存重新解析 (只为新队友发请求)
        self._allyGameInfoCache = {}
        # myTeam of the newest champ-select session, and which player holds each hidden slot
        # of it ({obfuscatedPuuid: puuid}, see chat_reveal.pairHiddenSlots)
        self._allySlots = []
        self._allyPairs = {}
        self._allyIconTasks = set()
        self._champSelectEpoch = 0
        self._champSelectReady = False
        # Champ-select session events run as concurrent tasks too: the number of the newest
        # one, and of the newest one shown on the Game Information page
        self._champSelectSeq = 0
        self._champSelectShownSeq = 0
        self._revealRefreshing = False
        self._lastRevealRefresh = 0.0
        self._revealParticipantCount = 0

        # 选人阶段的敌方战绩: 只有能看到敌方身份的模式 (自定义 / 锦标赛征召等) 才有;
        # 排位里敌方被隐藏, 仍在进游戏 (GameStart) 后查
        self._enemyGameInfoCache = {}
        self._enemyKey = None
        self._enemyLoading = False
        self._lobbyRefreshTimer = QTimer(self)
        self._lobbyRefreshTimer.setSingleShot(True)
        self._lobbyRefreshTimer.setInterval(800)
        self._lobbyRefreshTimer.timeout.connect(self.__doLobbyRefresh)
        signalBus.lobbyChanged.connect(self.__onLobbyChanged)

        signalBus.lcuApiExceptionRaised.connect(
            self.__onShowLcuConnectError)
        signalBus.getCmdlineError.connect(
            self.__showNeedAdminMessageBox)

        # From career_interface
        signalBus.careerGameBarClicked.connect(self.careerInterface.toggleMatch)

        # From game_info_interface
        signalBus.gameInfoBarClicked.connect(self.__onGameInfoBarClicked)

        # From search_interface and gameinfo_interface
        signalBus.toCareerInterface.connect(self.__switchToCareerInterface)

        # From setting_interface
        self.settingInterface.careerGamesApplied.connect(
            self.__refreshCareerInterface)
        self.settingInterface.micaChanged.connect(
            self.__cascadeSetMicaEffect)
        self.windowFitter = WindowFitter(self, self.settingInterface.windowSizeCard)

        # From main_window
        self.showUpdateMessageBox.connect(self.__onUpdateAvailable)
        self.periodicUpdateFound.connect(self.__onPeriodicUpdateFound)
        self.showNoticeMessageBox.connect(self.__onShowNoticeMessageBox)
        self.checkUpdateFailed.connect(self.__onCheckUpdateFailed)
        self.showUpToDateInfo.connect(self.__onShowUpToDateInfo)
        signalBus.checkUpdateRequested.connect(self.__onCheckUpdateRequested)
        signalBus.checkUpdateFinished.connect(self.__onManualCheckFinished)
        signalBus.updateProgressChanged.connect(self.__onUpdateProgressChanged)
        signalBus.restartToUpdateRequested.connect(self.__onRestartToUpdateRequested)
        self.fetchNoticeFailed.connect(self.__onFetchNoticeFailed)
        self.showExceptionMessageBox.connect(self.__onShowExceptionMessageBox)
        self.showExceptionNotice.connect(self.__onShowExceptionNotice)
        self.stackedWidget.currentChanged.connect(
            self.__onCurrentStackedChanged)
        self.mainWindowHide.connect(self.__onWindowHide)

    def __initWindow(self):
        # The chosen size may belong to a larger monitor or a lower display scale.
        desktop = QGuiApplication.primaryScreen().availableGeometry()
        self.setFixedSize(fittingSize(cfg.get(cfg.windowSize), desktop.size()))
        # Only the sizes of the settings page: no dragged edge, no maximizing
        self.setResizeEnabled(False)
        self.titleBar.setDoubleClickEnabled(False)
        self.titleBar.maxBtn.hide()
        self.setWindowIcon(QIcon("app/resource/images/logo.png"))
        self.setWindowTitle("Seraphine")

        self.titleBar.titleLabel.setStyleSheet(
            "QLabel {font: 14px 'Segoe UI', 'Microsoft YaHei';}")

        if platform.IS_MACOS:
            # macOS: use native top-left traffic lights instead of the Fluent
            # top-right min/max/close buttons. The frameless base
            # (MacFramelessWindowBase) draws the real system buttons; we hide the
            # Fluent custom button group and let the native ones show. Their
            # position is set top-left via the systemTitleBarRect override below.
            self.titleBar.minBtn.hide()
            self.titleBar.closeBtn.hide()
            self.setSystemTitleBarButtonVisible(True)

            # Inset the icon/title so they clear the native traffic lights, which
            # occupy x in [8, 83] (systemTitleBarRect origin 8 + width 75). Without
            # this the logo and title would render on top of the buttons.
            self.titleBar.hBoxLayout.insertSpacing(0, 92)

            # The navigation rail's return/menu buttons sit at the very top of the
            # panel (y~5), so the back button collides with the traffic lights too.
            # Push the nav top-section below the title bar (48px) so it clears them.
            panel = self.navigationInterface.panel
            panel.vBoxLayout.setContentsMargins(0, self.titleBar.height(), 0, 1)
            panel.vBoxLayout.setSpacing(0)
        else:
            self.titleBar.hBoxLayout.insertSpacing(0, 10)
            # Without its maximize style Windows does not snap the window to a screen edge
            self.windowEffect.disableMaximizeButton(self.winId())

        self.setMicaEffectEnabled(cfg.get(cfg.micaEnabled))

        self.splashScreen = SplashScreen(self.windowIcon(), self)
        self.splashScreen.setIconSize(QSize(106, 106))
        self.splashScreen.titleBar.maxBtn.hide()
        self.splashScreen.titleBar.setDoubleClickEnabled(False)
        self.splashScreen.raise_()

        self.move(desktop.x() + (desktop.width() - self.width()) // 2,
                  desktop.y() + (desktop.height() - self.height()) // 2)

        self.show()

        QApplication.processEvents()

        self.oldHook = sys.excepthook
        # connector's @retry marks the exception it already showed as "LCU request error"
        self.errorPolicy = ErrorPolicy(alreadyReported=isReported)
        sys.excepthook = self.exceptHook

    def systemTitleBarRect(self, size: QSize) -> QRect:
        """ macOS-only: place the native traffic lights top-left.

        The Fluent base returns ``QRect(size.width() - 75, ...)`` (top-right) for
        the system button area. On macOS we override it to the top-left corner so
        the native min/max/close buttons render where macOS users expect them.
        Only invoked by MacFramelessWindowBase when the system buttons are visible
        (macOS); the Windows path never calls this, so it is left unchanged there.
        """
        if platform.IS_MACOS:
            return QRect(8, 0 if self.isFullScreen() else 8, 75, size.height())

        return super().systemTitleBarRect(size)

    @asyncSlot(str, BaseException)
    async def __onShowLcuConnectError(self, api, obj):
        # 同类错误限制弹出频率(1.5秒每次)
        if time.time() - self.lastTipsTime < 1.5 and self.lastTipsType is type(obj):
            return
        else:
            self.lastTipsTime = time.time()
            self.lastTipsType = type(obj)

        if type(obj) in [SummonerGamesNotFound, SummonerRankInfoNotFound]:
            msg = self.tr(
                "The server returned abnormal content, which may be under maintenance.")
        elif type(obj) is RetryMaximumAttempts:
            msg = self.tr("Exceeded maximum retry attempts.")
        elif type(obj) in [SummonerNotFound, SummonerNotInGame]:
            return
        else:
            # not repr(obj): an aiohttp error's repr carries the request headers (token)
            msg = errorSummary(obj)

        InfoBar.error(
            self.tr("LCU request error"),
            self.tr("Connect API") + f" {api}: {msg}",
            duration=5000,
            orient=Qt.Vertical,
            parent=self,
            position=InfoBarPosition.BOTTOM_RIGHT
        )

    def __onWindowHide(self, hide):
        """

        @param hide: True -> 隐藏, False -> 显示
        @return:
        """
        if hide:
            self.hide()
        else:
            self.showNormal()
            self.activateWindow()

    def checkUpdate(self):
        if not cfg.get(cfg.enableCheckUpdate):
            return

        try:
            with self.checkUpdateLock:
                releasesInfo = github.checkUpdate()
        except:
            self.checkUpdateFailed.emit()
            return

        if releasesInfo:
            self.showUpdateMessageBox.emit(releasesInfo)

    def __onCheckUpdateRequested(self):
        # Manual check ignores enableCheckUpdate. The busy flag lives on the UI
        # thread; an ignored request keeps the button disabled until the running
        # check emits checkUpdateFinished, which re-enables it.
        if self.manualCheckBusy:
            return

        self.manualCheckBusy = True
        thread = StoppableThread(target=self.manualCheckUpdate, parent=self)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(
            lambda t=thread: self.__onManualThreadFinished(t))
        self.manualCheckThread = thread
        thread.start()

    def __onUpdateCheckTimer(self):
        periodicBusy = self.periodicCheckThread is not None
        if not update_schedule.shouldCheck(
                cfg.get(cfg.enableCheckUpdate), cfg.get(cfg.autoDownloadUpdate), isPackaged(),
                self.backgroundUpdater.gaming,
                periodicBusy or self.manualCheckBusy or self.updateBoxOpen
                or self.backgroundUpdater.isBusy()):
            return

        thread = StoppableThread(target=self.periodicCheckUpdate, parent=self)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(lambda t=thread: self.__onPeriodicThreadFinished(t))
        self.periodicCheckThread = thread
        thread.start()

    def __onPeriodicThreadFinished(self, thread):
        if self.periodicCheckThread is thread:
            self.periodicCheckThread = None

    def periodicCheckUpdate(self):
        # worker thread; a failure is only logged (the next check is an hour later)
        try:
            status, info = checkUpdateOutcome(lock=self.checkUpdateLock, lockTimeout=15)
            if status == "update":
                self.periodicUpdateFound.emit(info)
        except Exception as e:
            logger.exception("periodic update check crashed", e, TAG)

    def __onPeriodicUpdateFound(self, info):
        if not update_schedule.shouldOffer(self.__backgroundUpdateEligible(info),
                                           stagedFor(info) is not None,
                                           self.backgroundUpdater.isBusy()):
            return

        logger.info(f"periodic update check: {releaseVersion(info)} available", TAG)
        self.__onUpdateAvailable(info)

    def __onManualThreadFinished(self, thread):
        if self.manualCheckThread is thread:
            self.manualCheckThread = None

    def __onManualCheckFinished(self):
        self.manualCheckBusy = False

    def manualCheckUpdate(self):
        try:
            # Serialise with the start-up check so GitHub is not hit concurrently
            status, info = checkUpdateOutcome(
                lock=self.checkUpdateLock, lockTimeout=15)

            if status == "update":
                self.showUpdateMessageBox.emit(info)
            elif status == "latest":
                self.showUpToDateInfo.emit()
            else:
                self.checkUpdateFailed.emit()
        except Exception as e:
            logger.exception("manual update check crashed", e, TAG)
            self.checkUpdateFailed.emit()
        finally:
            signalBus.checkUpdateFinished.emit()

    def checkNotice(self, triggerByUser):
        try:
            noticeInfo = github.getNotice()
            sha = noticeInfo['sha']
            content = noticeInfo['content']
        except:
            self.fetchNoticeFailed.emit()
            return

        # 如果是开启软件时，并且该公告曾经已经展示过，就直接 return 了
        if not triggerByUser and sha == cfg.get(cfg.lastNoticeSha):
            return

        cfg.set(cfg.lastNoticeSha, sha)
        self.showNoticeMessageBox.emit(content)

    def __onCheckUpdateFailed(self):
        InfoBar.warning(
            self.tr("Check Update Failed"),
            self.tr(
                "Failed to check for updates, possibly unable to connect to Github."),
            duration=5000,
            orient=Qt.Vertical,
            parent=self,
            position=InfoBarPosition.BOTTOM_RIGHT
        )

    def __onShowUpToDateInfo(self):
        # nothing newer: the settings card shows its normal text again
        signalBus.updateProgressChanged.emit(progressPayload('idle', BETA or VERSION))
        InfoBar.success(
            self.tr("Up to Date"),
            self.tr("You are using the latest version ({}).").format(
                BETA or VERSION),
            duration=5000,
            orient=Qt.Vertical,
            parent=self,
            position=InfoBarPosition.BOTTOM_RIGHT
        )

    def __onFetchNoticeFailed(self):
        InfoBar.warning(
            self.tr("Fetch notice Failed"),
            self.tr(
                "Failed to fetch notice, possibly unable to connect to Github."),
            duration=5000,
            orient=Qt.Vertical,
            parent=self,
            position=InfoBarPosition.BOTTOM_RIGHT
        )

    def __onShowUpdateMessageBox(self, info):
        # exec() runs a nested event loop; don't open a second dialog from it
        if self.updateBoxOpen:
            return

        self.updateBoxOpen = True
        try:
            msgBox = UpdateMessageBox(info, self.window())
            msgBox.exec()
        finally:
            self.updateBoxOpen = False

    def __backgroundUpdateEligible(self, info):
        # Silent path only for a strictly newer release with a sha256 digest, in a
        # packaged build that can write its install dir; everything else -> dialog
        return bool(cfg.get(cfg.autoDownloadUpdate) and isPackaged()
                    and not info.get("forbidden") and isNewer(info, VERSION)
                    and hasDigest(info) and installWritable())

    def __onUpdateAvailable(self, info):
        if not self.__backgroundUpdateEligible(info):
            self.__onShowUpdateMessageBox(info)
            return

        # An earlier restore could not be completed (restore-failed/8): every run
        # would stop the same way, so keep pointing at the manual download (the
        # same bar as at start-up) instead of offering this release as ready
        # (only for a release not newer than the failed one; a newer one gets a run)
        from app.common.update_stage import failedRepair
        blocked = failedRepair(releaseVersion(info))
        if blocked is not None:
            self.backgroundUpdater.notifyReady(blocked)
            return

        # A manual "Check now" says something while the download runs / waits: the
        # progress bar, shown again even if it was closed before
        if self.manualCheckBusy and stagedFor(info) is None:
            version = releaseVersion(info)
            self._updateProgressDismissed = None
            state = 'downloading' if self.backgroundUpdater.gaming is False else 'waiting'
            self.__showUpdateProgressBar(version, progressText(state, version), state)

        self.backgroundUpdater.offer(info)

    @asyncSlot()
    async def __offerStagedUpdate(self):
        # Start-up: an update staged by an earlier run (or one whose updater run
        # failed) is offered at once. Clean-up of stale data runs off the UI thread.
        if not isPackaged():
            return
        try:
            marker = await stagedUpdateAsync(VERSION)
        except Exception as e:
            logger.exception("reading staged update failed", e, TAG)
            return
        # switch off: keep a ready stage for the dialog to reuse and offer nothing,
        # but always say when the last update run did not complete
        if marker and (cfg.get(cfg.autoDownloadUpdate) or marker.get("lastResult")):
            self.backgroundUpdater.notifyReady(marker)

    def __onLolClientAbsent(self):
        # The listener emits this only at startup, with no client and no game.
        # Reuse that check instead of running another tasklist on the Qt thread.
        if not self.isClientProcessRunning:
            self.__syncUpdaterGameStatus(None)
            if cfg.get(cfg.enableStartLolWithApp) and not self.processListener.runningPid:
                self.startInterface.startClient()

    def __onUpdateStaging(self, info):
        if stagedFor(info) is not None:
            return  # already staged: no download, the ready bar follows
        # A different release is about to replace the stage: the old bar is stale
        if self._updateReadyBar is not None:
            self.__closeUpdateReadyBar()
        version = releaseVersion(info)
        self.__showUpdateProgressBar(version, progressText('downloading', version))

    def __onBackgroundProgress(self, state, version, cur, total, kind):
        # BackgroundUpdater.onProgress: at most a few UI updates per second
        if not self._updateProgressThrottle.allow(state, version, cur, total):
            return
        reason = self.backgroundUpdater.lastError if state == 'failed' else None
        signalBus.updateProgressChanged.emit(
            progressPayload(state, version, cur, total, kind, reason, source='background'))

    def __showUpdateProgressBar(self, version, text, state='downloading'):
        title = self.tr("Update paused") if state == 'waiting' else self.tr("Downloading update")
        bar = self._updateProgressBar
        if bar is not None:
            bar.updateVersion = version  # what closing it dismisses
            # InfoBar has no setters: title / content are re-wrapped by its
            # protected _adjustText (the bar may already be deleted by Qt)
            bar.title, bar.content = title, text
            try:
                bar._adjustText()
            except RuntimeError:
                self._updateProgressBar = None
            return
        if self._updateProgressDismissed == version:
            return
        bar = InfoBar.info(
            title,
            text,
            duration=-1,
            orient=Qt.Vertical,
            isClosable=True,
            parent=self,
            position=InfoBarPosition.BOTTOM_RIGHT
        )
        bar.updateVersion = version
        bar.closedSignal.connect(lambda b=bar: self.__onUpdateProgressBarClosed(b))
        self._updateProgressBar = bar

    def __onUpdateProgressBarClosed(self, bar):
        # closed by the user (a programmatic close clears the reference first):
        # the download goes on; the bar is not shown again for this version
        if self._updateProgressBar is bar:
            self._updateProgressBar = None
            self._updateProgressDismissed = bar.updateVersion

    def __closeUpdateProgressBar(self):
        bar, self._updateProgressBar = self._updateProgressBar, None
        if bar is not None:
            try:
                bar.close()
            except RuntimeError:  # already deleted
                pass

    def __onUpdateProgressChanged(self, payload):
        # only the background download has a bar (the dialog shows its own progress)
        if payload.get('source') != 'background':
            return
        state, version = payload['state'], payload['version']
        if state == 'ready':
            self.__closeUpdateProgressBar()  # the ready bar takes over
            return
        text = progressText(state, version, payload['cur'], payload['total'],
                            payload['kind'], payload.get('reason'))
        if state == 'failed':
            self.__closeUpdateProgressBar()
            InfoBar.warning(
                self.tr("Update failed"),
                text,
                duration=8000,
                orient=Qt.Vertical,
                parent=self,
                position=InfoBarPosition.BOTTOM_RIGHT
            )
            return
        if self._updateProgressBar is not None:
            self.__showUpdateProgressBar(version, text, state)

    def __onRestartToUpdateRequested(self):
        # the settings card's "Restart to update": the ready bar's restart, also
        # after that bar was closed with "Later"
        from app.common.update_stage import repairBlocks
        marker = self._lastReadyMarker
        gaming = self.backgroundUpdater.gaming
        if marker and repairBlocks(marker.get('lastResult'), marker.get('version')):
            # a repair that keeps failing is never restarted into: the manual download
            self._lastReadyMarker = None
            signalBus.updateProgressChanged.emit(progressPayload('idle', ''))
            self.__onUpdateReady(marker)
            return
        if gaming is not False:
            InfoBar.info(
                self.tr("Update ready"),
                self.tr("Restart after the game to finish updating.") if gaming
                else self.tr("Restart once the client is ready to finish updating."),
                duration=5000,
                orient=Qt.Vertical,
                parent=self,
                position=InfoBarPosition.BOTTOM_RIGHT
            )
            return
        if not marker or not markerApplicable(marker):
            self._lastReadyMarker = None
            self.__showUpdateError(self.tr(
                "This update is no longer available; please check for updates again."))
            signalBus.updateProgressChanged.emit(progressPayload('idle', ''))
            return
        self.__restartToUpdate(marker)

    def __onUpdateReady(self, marker):
        version = marker.get("version", "")
        if self._updateReadyBar is not None:
            if self._updateReadyMarker == marker:
                return
            self._updateReadyBar.close()

        result = marker.get("lastResult") or {}
        logPath = os.path.join(platform.config_dir(), "updater.log")
        from app.common.update_stage import repairBlocks
        if repairBlocks(result, version):
            # even finishing the earlier rollback failed, or the package twice did not match
            # the install (failed:9, nothing changed): no retry, download by hand
            # (a release newer than the failed one gets the Retry bar below instead)
            bar = InfoBar.error(
                self.tr("Update did not complete"),
                (self.tr("This update does not match your install and could not be applied. "
                         "Please download the latest release manually. See the log: {}")
                 if result.get('status') == 'failed:9' else
                 self.tr("Seraphine could not repair a failed update. Please download the "
                         "latest release manually. See the log: {}")).format(logPath),
                duration=-1,
                orient=Qt.Vertical,
                isClosable=True,
                parent=self,
                position=InfoBarPosition.BOTTOM_RIGHT
            )
            self._lastReadyMarker = None  # nothing to restart into
            downloadButton = PrimaryPushButton(self.tr("Download"), bar)
            downloadButton.clicked.connect(
                lambda: webbrowser.open(GITHUB_URL + "/releases/latest"))
            bar.addWidget(downloadButton)
            bar.closedSignal.connect(lambda b=bar: self.__onUpdateReadyBarClosed(b))
            self._updateReadyBar = bar
            self._updateReadyMarker = marker
            self._updateReadyButton = None
            return

        if result:
            # the failed run may be for an earlier release than the one staged now
            # (a newer release staged after an unfinished restore keeps its result)
            version = result.get("version") or version
            if result.get("status") == "restore-failed":
                content = self.tr("Updating to v{} failed and could not be fully rolled "
                                  "back. See the log: {}").format(version, logPath)
            else:
                content = self.tr("Updating to v{} failed; the previous version was "
                                  "kept. See the log: {}").format(version, logPath)
            bar = InfoBar.warning(
                self.tr("Update did not complete"),
                content,
                duration=-1,
                orient=Qt.Vertical,
                isClosable=True,
                parent=self,
                position=InfoBarPosition.BOTTOM_RIGHT
            )
            restartText = self.tr("Retry")
        else:
            bar = InfoBar.success(
                self.tr("Update ready"),
                self.tr("Seraphine v{} is ready. Restart to finish updating.").format(version),
                duration=-1,
                orient=Qt.Vertical,
                isClosable=True,
                parent=self,
                position=InfoBarPosition.BOTTOM_RIGHT
            )
            restartText = self.tr("Restart now")

        buttons = QWidget(bar)
        layout = QHBoxLayout(buttons)
        layout.setContentsMargins(0, 0, 0, 0)
        restartButton = PrimaryPushButton(restartText, buttons)
        laterButton = PushButton(self.tr("Later"), buttons)
        layout.addWidget(restartButton)
        layout.addWidget(laterButton)
        layout.addStretch(1)
        bar.addWidget(buttons)

        restartButton.clicked.connect(lambda: self.__restartToUpdate(marker))
        laterButton.clicked.connect(bar.close)
        bar.closedSignal.connect(lambda b=bar: self.__onUpdateReadyBarClosed(b))

        self._updateReadyBar = bar
        self._updateReadyMarker = marker
        self._lastReadyMarker = marker
        self._updateReadyButton = (restartButton, restartText)

    def __onUpdateReadyBarClosed(self, bar):
        if self._updateReadyBar is bar:
            self._updateReadyBar = None
            self._updateReadyMarker = None
            self._updateReadyButton = None

    def __setRestartButtonBusy(self, busy):
        # the bar's button shows "Starting the updater..." and is disabled meanwhile
        if not self._updateReadyButton:
            return
        button, text = self._updateReadyButton
        try:
            button.setEnabled(not busy)
            button.setText(self.tr("Starting the updater...") if busy else text)
        except RuntimeError:  # the bar was already deleted
            self._updateReadyButton = None

    def __syncUpdaterGameStatus(self, status):
        # A game is starting: hide the restart prompt until it ends (the updater
        # holds it and offers it again), and pause any download
        if status in GAME_PHASES and self._updateReadyBar is not None:
            marker = self._updateReadyMarker
            bar, self._updateReadyBar, self._updateReadyMarker = \
                self._updateReadyBar, None, None
            bar.close()
            self.backgroundUpdater.heldMarker = marker
        self.backgroundUpdater.setGameStatus(status)

    def __showUpdateError(self, content):
        InfoBar.error(
            self.tr("Update failed"),
            content,
            duration=8000,
            orient=Qt.Vertical,
            parent=self,
            position=InfoBarPosition.BOTTOM_RIGHT
        )

    def __closeUpdateReadyBar(self):
        if self._updateReadyBar is not None:
            bar, self._updateReadyBar, self._updateReadyMarker = \
                self._updateReadyBar, None, None
            self._updateReadyButton = None
            bar.close()

    @asyncSlot()
    async def __restartToUpdate(self, marker):
        # "Restart now" and "Retry": one apply at a time (set before any await)
        if self._applyingUpdate:
            return
        self._applyingUpdate = True
        busy = started = False
        try:
            # Only apply exactly what the bar was created for, with nothing in flight
            if self.backgroundUpdater.isBusy():
                self.__showUpdateError(self.tr(
                    "An update is still being downloaded; you will be asked again when it is ready."))
                self.__closeUpdateReadyBar()
                return
            if not markerApplicable(marker):
                self.__showUpdateError(self.tr(
                    "This update is no longer available; please check for updates again."))
                self.__closeUpdateReadyBar()
                return

            self.__setRestartButtonBusy(True)
            busy = True
            try:
                started = await applyStagedUpdate(marker)
            except Exception as e:
                logger.exception("starting the updater failed", e, TAG)
                started = False

            if not started:
                self.__showUpdateError(self.tr("Could not start the updater. See the log: {}").format(
                    os.path.join(platform.config_dir(), "updater.log")))
                return

            # Same final step as the update dialog: stop the QThreads, then exit
            signalBus.terminateListeners.emit()
            sys.exit()
        finally:
            # also on cancellation (CancelledError is not an Exception)
            if busy and not started:
                self.__setRestartButtonBusy(False)
            self._applyingUpdate = False

    def __onShowNoticeMessageBox(self, msg):
        msgBox = NoticeMessageBox(msg, self.window())
        msgBox.exec()

    def __showWaitingMessageBox(self):
        msgBox = WaitingForLolMessageBox(self.window())

        if not msgBox.exec():
            signalBus.terminateListeners.emit()
            sys.exit()

    def __showNeedAdminMessageBox(self):
        msgBox = MessageBox(self.tr("Get cmdline error"), self.tr(
            "Try running Seraphine as an administrator"), self.window())
        msgBox.cancelButton.setVisible(False)
        msgBox.exec()

        signalBus.terminateListeners.emit()
        sys.exit()

    def __initSystemTray(self):
        self.trayIcon = QSystemTrayIcon(self)
        self.trayIcon.setToolTip("Seraphine")
        self.trayIcon.installEventFilter(ToolTipFilter(self.trayIcon))

        self.trayIcon.setIcon(QIcon("app/resource/images/logo.png"))

        careerAction = Action(Icon.PERSON, self.tr("Career"), self)
        searchAction = Action(Icon.SEARCH, self.tr("Search"), self)
        gameInfoAction = Action(Icon.GAME, self.tr("Game Information"), self)
        self.startObsAction = ObsLauncher(self)
        self.closing.connect(self.startObsAction.stop)
        settingsAction = Action(Icon.SETTING, self.tr("Settings"), self)
        quitAction = Action(Icon.EXIT, self.tr('Quit'), self)

        def showAndSwitch(interface):
            self.show()
            self.checkAndSwitchTo(interface)

        def quit():
            self.isTrayExit = True
            self.close()
            # Qt ends the app with its last visible window, and this one may be in the tray
            QApplication.exit()

        careerAction.triggered.connect(
            lambda: showAndSwitch(self.careerInterface))
        searchAction.triggered.connect(self.__focusSearch)
        gameInfoAction.triggered.connect(
            lambda: showAndSwitch(self.gameInfoInterface))
        settingsAction.triggered.connect(
            lambda: showAndSwitch(self.settingInterface))
        quitAction.triggered.connect(quit)

        # qfluentwidgets fork's RoundMenu.__init__ signature is (title="",
        # parent=None); pass parent by keyword so the MainWindow isn't taken as
        # the title (would TypeError in setTitle). Was positional in the old dep.
        self.trayMenu = TmpSystemTrayMenu(parent=self)
        # Menu items are measured once, so use the displayed font for long translations.
        self.trayMenu.view.ensurePolished()

        self.trayMenu.addAction(careerAction)
        self.trayMenu.addAction(searchAction)
        self.trayMenu.addAction(gameInfoAction)
        self.trayMenu.addAction(self.startObsAction)
        self.trayMenu.addAction(self.startObsAction.viaSteam)
        self.trayMenu.addSeparator()
        self.trayMenu.addAction(settingsAction)
        self.trayMenu.addAction(quitAction)

        self.trayIcon.setContextMenu(self.trayMenu)
        # 双击事件
        self.trayIcon.activated.connect(lambda reason: self.show(
        ) if reason == QSystemTrayIcon.DoubleClick else None)
        self.trayIcon.show()

    def show(self):
        self.activateWindow()
        self.setWindowState(self.windowState() & ~
                            Qt.WindowMinimized | Qt.WindowActive)
        self.showNormal()

    def showPreviousExit(self, session):
        details = self.tr("Previous session started at %1.").replace('%1', session.started)
        privacy = self.tr("This summary stays on this device.")
        bar = InfoBar.warning(
            self.tr("Seraphine did not exit normally last time"),
            f"Seraphine {session.version} · {session.platform}\n{details}\n{privacy}",
            orient=Qt.Vertical, isClosable=True, duration=-1,
            position=InfoBarPosition.BOTTOM_RIGHT, parent=self,
        )
        button = PushButton(self.tr("Open log folder"))

        def openLogs():
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(logger.directory)):
                button.setText(self.tr("Could not open the log folder"))

        button.clicked.connect(openLogs)
        bar.addWidget(button)

    def __initListener(self):
        self.processListener.start()
        self.checkUpdateThread.start()
        self.updateCheckTimer.start()
        self.checkNoticeThread.start()
        # self.minimizeThread.start()  # 该功能不再支持 -- By Hpero4

    # a client found without a server name is asked for its platform id up to this many
    # times, this many seconds apart: it has none for the first seconds after its start
    PLATFORM_ID_TRIES = 10
    PLATFORM_ID_RETRY_DELAY = 3

    async def __changeCareerToCurrentSummoner(self):
        # at most one platform id lookup runs: the one of this sign-in
        await self.__cancelAccountLookup()
        summoner = await connector.getCurrentSummoner()
        self.currentSummoner = summoner
        signalBus.recordingOwnerChanged.emit(summoner)
        self.careerInterface.setLoginSummonerPuuid(summoner['puuid'])
        # with no client the Career page opens this account from OP.GG (saved only on a
        # server OP.GG covers)
        if connector.server:
            opgg_source.rememberAccount(summoner, connector.server)
        else:
            # found through its lockfile (macOS), which names no server: the client is asked
            self._accountLookup = asyncio.create_task(
                self.__rememberAccountByPlatformId(summoner))

        asyncio.create_task(self.careerInterface.updateInterface(
            summoner=summoner))

    async def __rememberAccountByPlatformId(self, summoner):
        """
        Remembers the signed-in account of a client that was found without a server name:
        asks the client for its platform id up to PLATFORM_ID_TRIES times,
        PLATFORM_ID_RETRY_DELAY seconds apart, and saves the account with the first answer.
        Saves nothing when the client gives none in that time. It asks nothing more once
        that player is no longer the signed-in one (the client ended), and the next
        sign-in and the shutdown cancel it
        """
        for attempt in range(self.PLATFORM_ID_TRIES):
            if attempt:
                await asyncio.sleep(self.PLATFORM_ID_RETRY_DELAY)
            current = self.currentSummoner
            if not current or current.get('puuid') != summoner['puuid']:
                return
            platformId = await connector.getPlatformIdQuietly()
            if platformId:
                opgg_source.rememberAccount(summoner, platformId)
                return

    async def __cancelAccountLookup(self):
        """Stops the platform id lookup of the signed-in account and waits for its end"""
        task, self._accountLookup = self._accountLookup, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    # a client whose start-up sequence failed is retried this many times, this many
    # seconds apart (the process listener re-detects it once runningPid is reset)
    CLIENT_START_RETRIES = 3
    CLIENT_START_RETRY_DELAY = 5

    @asyncSlot(int)
    async def __onLolClientStarted(self, pid):
        # Only the start-up steps (up to the unlock) are guarded: a failure after that,
        # e.g. in the status replay, is an ordinary failure of a connected session
        try:
            started = await self.__startClientSession(pid)
        except asyncio.CancelledError:
            raise
        except BaseException:  # the app's own exceptions (app/lol/exceptions.py) subclass BaseException
            await self.__onClientStartFailed(pid)
            raise  # still reaches the error policy (notice + log)

        self._clientStartFailures.pop(pid, None)
        if started is None:
            return

        championsInit, status, statusSeq = started

        async def replay():
            await championsInit
            # A websocket event during the download is newer than the original status.
            if self._gameStatusSeq != statusSeq:
                return
            try:
                await self.__onGameStatusChanged(status)
            except asyncio.CancelledError:
                raise
            except BaseException:  # the asyncSlot already reported the error, keep the session
                pass

        # A cold sidebar icon must not hold up a ready check or champion select.
        # Keep both operations owned by this slot, including on cancellation.
        await asyncio.gather(replay(), self.__updateAvatarIconName())

    async def __onClientStartFailed(self, pid):
        """
        The start-up sequence raised midway: the loading page / locked interface would stay
        up with nothing retrying. Go back to the consistent not-connected state (the same
        teardown as a client that ended) rather than unlocking a half-started session
        (no summoner, no game status). Then let the process listener detect the client
        again, a few times; after that a client restart (new pid) or close still works.
        """
        # per client: a restarted client (new pid) gets its own retries
        failures = self._clientStartFailures[pid] = self._clientStartFailures.get(pid, 0) + 1
        logger.error(f"client start-up failed (attempt {failures})", TAG)

        try:
            await self.__onLolClientEnded()
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # the app's own exceptions (app/lol/exceptions.py) subclass BaseException
            logger.error(f"client start-up failed: teardown failed: {type(e).__name__}", TAG)

        if failures > self.CLIENT_START_RETRIES:
            return

        def retry():
            # still the client that failed (not ended / changed meanwhile): detect it again
            if self.processListener.runningPid == pid:
                self.processListener.runningPid = 0

        asyncio.get_running_loop().call_later(self.CLIENT_START_RETRY_DELAY, retry)

    async def __startClientSession(self, pid):
        """
        The start-up steps, up to unlocking the interface. Returns None when the connector
        did not start (the listener retries), else what __onLolClientStarted finishes with:
        (championsInit, status, statusSeq)
        """
        logger.info(f"League of Legends client started: {pid}", TAG)
        # game state unknown until fetched below: no update download / prompt meanwhile
        self.backgroundUpdater.setGameStatusUnknown()
        res = await self.__startConnector(pid)
        if not res:
            return None

        await opgg.start()
        # the Career page shows its ring, and no OP.GG page and no hint, until the
        # signed-in player is loaded
        self.careerInterface.showClientLoading()
        self.checkAndSwitchTo(self.careerInterface)
        self.isClientProcessRunning = True

        await self.__changeCareerToCurrentSummoner()

        self.startInterface.hideLoadingPage()

        # A live phase can arrive after the status read but before the folder read finishes.
        statusSeq = self._gameStatusSeq
        folder, status = await asyncio.gather(connector.getInstallFolder(),
                                              connector.getGameStatus(fallback=None))
        if self._gameStatusSeq == statusSeq:
            signalBus.initialGameStatus.emit(status)
            self.__syncUpdaterGameStatus('None' if status is None else status)

        self.__setLolInstallFolder(folder)

        asyncio.create_task(self.__initChampionList())

        # the connected client's own folder: cfg.lolFolder[0] may be another install
        self.gameSettingsInterface.setClient(folder)

        asyncio.create_task(self.opggWindow.initWindow())
        self.opggWindow.setHomeInterfaceEnabled(False)

        # ---- 240413 ---- By Hpero4
        # 如果你希望 self.__onGameStatusChanged(status) 和 self.__unlockInterface() 并行执行, 可以这样使用:
        #     t = self.__onGameStatusChanged(status)
        #     self.__unlockInterface()
        #     await t
        #
        # 如果你希望等待 self.__onGameStatusChanged(status) 返回之后再执行 self.__unlockInterface() 可以这样使用:
        #     await self.__onGameStatusChanged(status)
        #     self.__unlockInterface()
        #
        # 而不是直接调用:
        #     self.__onGameStatusChanged(status)
        #     self.__unlockInterface()
        #
        # 此外 self.__onGameStatusChanged(status) 本身不是一个常规的异步函数, 它是使用 asyncSlot 装饰的槽函数,
        #   内部封装了task的新建过程, 并且会被立即加入到 QEventLoop 等待执行, 并返回一个Task实例;
        #
        # 如果 func a 是一个常规异步函数, func b 是一个常规的同步函数, 你应该这样使用它:
        #     t = asyncio.create_task(a())
        #     b()
        #     await t
        #
        # 项目中还有其他异步函数使用了await进行了额外的等待, 亦或是直接调用异步函数而没有使用await保证竞态的情况,
        # 这可能导致性能或是其他不可预期的问题, 这是只是一个例子;
        # ---- 240413 ---- By Hpero4

        self.__unlockInterface()
        return asyncio.create_task(ChampionAlias.checkAndUpdate()), status, statusSeq

    async def __startConnector(self, pid):
        try:
            await connector.start(pid)
            return True
        except RetryMaximumAttempts:
            # 若超出最大尝试次数, 则认为 lcu 未就绪 (如大区排队中),
            # 捕获到该异常时不抛出, 等待下一个 emit
            await connector.close()

            if self.processListener.isRunning():
                self.processListener.runningPid = 0
            else:
                signalBus.tasklistNotFound.emit()

            return False

    @asyncSlot(int)
    async def __onLolClientChanged(self, pid):
        logger.critical(f"League of Legends client changed: {pid}", TAG)
        await self.__onLolClientEnded()
        self.processListener.runningPid = pid
        await self.__onLolClientStarted(pid)

    @asyncSlot()
    async def __onLolClientEnded(self):
        logger.critical("League of Legends client ended", TAG)
        signalBus.recordingContext.emit('', None)
        self.isGaming = False  # A replacement client may start directly in InProgress.

        # Invalidate all roster callbacks before dropping player tags.
        self._gameStatusSeq += 1
        self._gameEntry.reset()
        self._champSelectEpoch += 1
        for task in self._allyIconTasks:
            task.cancel()
        self.championSelection.reset()
        self._lobbyRefreshSeq += 1
        self._gameStatus = None
        self._lobbyRefreshTimer.stop()
        liveClientPoller.stop()
        self.clientFocus.onPhase('None')  # stops its sampling
        self.gameInfoInterface.cancelJungleLoads()
        self.gameInfoInterface.resetPlayerTags()
        await connector.close()
        await self.__cancelLedgerRefresh()  # before its OP.GG session closes
        await opgg.close()

        self.isClientProcessRunning = False
        self.currentSummoner = None
        signalBus.recordingOwnerChanged.emit(None)
        self.careerInterface.setLoginSummonerPuuid(None)
        # no client, no game: a paused update download may resume
        self.__syncUpdaterGameStatus(None)

        await self.__updateAvatarIconName()

        self.startInterface.showLoadingPage()
        self.careerInterface.setLoadingPageEnabled(True)
        self.opggWindow.setHomeInterfaceEnabled(True)

        self.setWindowTitle("Seraphine")

        self.checkAndSwitchTo(self.startInterface)
        self.__lockInterface()

    def __privateAvatar(self):
        self.avatarWidget.setToolTip("")
        self._avatarTip.hideToolTip()
        self.avatarWidget.avatar = QImage("app/resource/images/game.png").scaled(
            24, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.avatarWidget.name = self.tr("League account") if self.currentSummoner else self.tr("Start LOL")
        self.avatarWidget.repaint()

    def __onStreamPrivacyChanged(self, enabled):
        if enabled:
            self.__privateAvatar()
        else:
            asyncio.ensure_future(self.__updateAvatarIconName())

    async def __updateAvatarIconName(self):
        if cfg.get(cfg.streamPrivacy):
            self.__privateAvatar()
            return
        summoner = self.currentSummoner
        if summoner:
            try:
                icon = await connector.getProfileIcon(summoner['profileIconId'])
                if cfg.get(cfg.streamPrivacy) or summoner is not self.currentSummoner:
                    return
                name = summoner.get("gameName") or summoner['displayName']

                server = SERVERS_NAME.get(connector.server) or connector.server
                name += self.tr(" (") + server + self.tr(")")

                subset = SERVERS_SUBSET.get(connector.server)
                self.avatarWidget.setToolTip(self.tr(", ").join(subset) if subset else "")

            except asyncio.CancelledError:
                raise
            except BaseException as e:  # the app's own exceptions (app/lol/exceptions.py) subclass BaseException
                # the type only: an aiohttp error's repr carries the request headers
                if cfg.get(cfg.streamPrivacy) or summoner is not self.currentSummoner:
                    return
                logger.warning(f"avatar: profile icon / name failed: {type(e).__name__}", TAG)
                icon = "app/resource/images/game.png"
                name = self.tr("Start LOL")
                self.avatarWidget.setToolTip("")
        else:
            icon = "app/resource/images/game.png"
            name = self.tr("Start LOL")
            self.avatarWidget.setToolTip("")

        if cfg.get(cfg.streamPrivacy) or summoner is not self.currentSummoner:
            return
        self.avatarWidget.avatar = QImage(icon).scaled(
            24, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.avatarWidget.name = name

        self.avatarWidget.repaint()

    def __setLolInstallFolder(self, folder: str):
        if not folder:
            return
        path = Path(folder)
        if platform.IS_WINDOWS and path.name.lower() == "leagueclient":
            tcls = path.parent / "TCLS"
            if os.path.isfile(tcls / "Client.exe"):
                path = tcls
        current = cfg.get(cfg.lolFolder)
        if all(Path(item) != path for item in current):
            cfg.set(cfg.lolFolder, [*current, path.as_posix()])

    @asyncSlot(dict)
    async def __onCurrentSummonerProfileChanged(self, data: dict):
        previous = self.currentSummoner
        self.currentSummoner = data
        if previous and previous.get('puuid') != data.get('puuid'):
            self.recordings.account_changed()
        signalBus.recordingOwnerChanged.emit(data)
        self.careerInterface.setLoginSummonerPuuid(data.get('puuid'))

        await asyncio.gather(self.__updateAvatarIconName(),
                             self.careerInterface.updateNameIconExp(data))

        logger.debug(f"Update Summoner Info : {data}", TAG)

    def __onAvatarWidgetClicked(self):
        if not self.isClientProcessRunning:
            self.startInterface.startClient()
        elif not cfg.get(cfg.streamPrivacy):
            self.careerInterface.backToMeButton.clicked.emit()
            self.checkAndSwitchTo(self.careerInterface)

    def __openReview(self, match):
        if self.mediaInterface.openMatch(match):
            self.checkAndSwitchTo(self.mediaInterface)

    def checkAndSwitchTo(self, interface):
        index = self.stackedWidget.indexOf(interface)

        if not self.stackedWidget.currentIndex() == index:
            self.navigationInterface.widget(interface.objectName()).click()

    def __autoShowGameInfo(self):
        # The user may have opened a recording while a roster was loading.
        # Check the selected page at each update, including partial results.
        if self.stackedWidget.currentWidget() is not self.mediaInterface:
            self.checkAndSwitchTo(self.gameInfoInterface)

    def __unlockInterface(self):
        self.searchInterface.setClientConnected(True)
        self.automationInterface.setClientConnected(True)
        self.clientToolsInterface.setClientConnected(True)
        self.savedPlayersInterface.setClientConnected(True)

    def __lockInterface(self):
        # no client: the search bar looks players up on OP.GG and the Career page shows
        # its offline home. Neither makes a request here
        self.searchInterface.setClientConnected(False)
        self.careerInterface.showOfflineHome()
        self.automationInterface.setClientConnected(False)
        self.clientToolsInterface.setClientConnected(False)
        self.gameSettingsInterface.setClient("")
        self.savedPlayersInterface.setClientConnected(False)

    def __onSystemThemeChanged(self):
        # 监听线程已把 qconfig.theme 切到新的系统主题; 这里重新套用样式表, 并让自绘控件
        # (战绩行 / 段位卡等按主题缓存的内容) 重画
        updateStyleSheet(lazy=True)
        qconfig.themeChangedFinished.emit()
        for window in (self, self.opggWindow):
            for widget in [window] + window.findChildren(QWidget):
                widget.update()

    def __terminateListeners(self):
        self.startInterface.accountPanel.stop()
        self.themeListener.terminate()
        self.processListener.terminate()
        self.checkUpdateThread.terminate()
        self.updateCheckTimer.stop()
        for thread in (self.manualCheckThread, self.periodicCheckThread):
            if thread is None:
                continue
            try:
                thread.terminate()
            except RuntimeError:  # already deleted after finishing
                pass
        self.checkNoticeThread.terminate()

    @asyncClose
    async def closeEvent(self, a0) -> None:
        # 首次点击 关闭 按钮
        if cfg.get(cfg.enableCloseToTray) is None and not self.isTrayExit:
            msgBox = MessageBox(
                self.tr("Do you wish to exit?"),
                self.tr(
                    "Choose action for close button (you can modify it at any time in the settings page)"),
                self
            )

            msgBox.yesButton.setText(self.tr('Minimize'))
            msgBox.cancelButton.setText(self.tr('Exit'))
            self.update()

            # inside this task the other ones would stop, and the end below waits for them
            answer = await asyncWrap(msgBox.exec)
            if not self.isTrayExit:  # Quit ends the question too
                cfg.set(cfg.enableCloseToTray, answer)

        if not cfg.get(cfg.enableCloseToTray) or self.isTrayExit:
            self.closing.emit()
            self._gameEntry.reset()
            self.__terminateListeners()
            self.opggWindow.close()
            signalBus.obsSettingsChanged.disconnect(self.recordings.configure)
            signalBus.recordingContext.disconnect(self.recordings.context)
            liveClientPoller.onSample = None
            await self.mediaInterface.aclose()
            await self.recordings.aclose()
            await liveClientPoller.aclose()
            self.goldOverlay.close()
            await self.__closeLedger()
            await self.__cancelAccountLookup()

            return super().closeEvent(a0)
        else:
            a0.ignore()
            self.hide()

    def __silentStart(self):
        if not cfg.get(cfg.enableSilent):
            return

        QTimer.singleShot(0, self.hide)

    def __focusSearch(self):
        self.show()
        self.checkAndSwitchTo(self.careerInterface)
        self.searchInterface.searchLineEdit.setFocus()
        self.searchInterface.searchLineEdit.selectAll()

    def __showOfflineBar(self, show, title, content):
        show(title=title, content=content, orient=Qt.Vertical, duration=5000,
             position=InfoBarPosition.BOTTOM_RIGHT, parent=self)

    async def __offlinePlayerId(self, puuid):
        """
        No client is connected: the OP.GG player id to open for a request to open `puuid`,
        or None when nothing is to be opened (a bar then says why, where one is due).

        An OP.GG player id is opened as it is. A client puuid is opened through its saved
        entry: OP.GG is asked for the entry's name and tag in the entry's region, else in
        the remembered account's region, and the puuid is linked to the id built from the
        profile's own name and tag. The answer is dropped when a newer request was made
        or a client connected meanwhile
        """
        self._offlineOpenSeq += 1
        seq = self._offlineOpenSeq
        if puuid.startswith(opgg_source.PREFIX):
            return puuid if opgg_source.isPlayerId(puuid) else None

        entry = saved_players.find(puuid)
        if entry is None:
            self.__showOfflineBar(InfoBar.warning, self.tr("LoL client not connected"),
                                  self.tr("Start the LoL client to open this player."))
            return None

        gameName, _, tagLine = (entry.get('name') or '').rpartition('#')
        if 'region' in entry:
            # '' marks a player saved on a server OP.GG does not cover
            region = entry['region'] if entry['region'] in opgg_source.LOOKUP_REGIONS else ''
        else:
            account = opgg_source.rememberedAccount()
            region = account['region'] if account else ''
        if not gameName or not tagLine or not region:
            self.__showOfflineBar(
                InfoBar.warning, self.tr("LoL client not connected"),
                self.tr("Start the LoL client to open a saved player's career."))
            return None

        try:
            profile = await opgg_source.fetchProfile(region, gameName, tagLine)
        except opgg_source.PlayerNotFound:
            if seq == self._offlineOpenSeq and not self.isClientProcessRunning:
                self.__showOfflineBar(
                    InfoBar.error, self.tr("Summoner not found"),
                    self.tr("OP.GG has no %1 in %2. Start the LoL client to open this player.")
                    .replace("%2", region.upper()).replace("%1", entry['name']))
            return None
        except opgg_source.OpggError:
            if seq == self._offlineOpenSeq and not self.isClientProcessRunning:
                self.__showOfflineBar(InfoBar.error, self.tr("OP.GG request failed"),
                                      self.tr("Check the network connection and try again."))
            return None
        if seq != self._offlineOpenSeq or self.isClientProcessRunning:
            return None

        playerId = opgg_source.playerId(region, profile['game_name'], profile['tagline'])
        opgg_source.linkClientPuuid(playerId, puuid)
        return playerId

    @asyncSlot(str)
    async def __switchToCareerInterface(self, puuid):
        if puuid == '00000000-0000-0000-0000-000000000000':
            return

        if self.isClientProcessRunning:
            # OP.GG pages are opened only while no client is connected
            if puuid.startswith(opgg_source.PREFIX):
                return
        else:
            puuid = await self.__offlinePlayerId(puuid)
            if puuid is None:
                return

        try:
            self.careerInterface.w.close()
        except:
            pass

        self.checkAndSwitchTo(self.careerInterface)
        self.careerInterface.showOverview()
        await self.careerInterface.updateInterface(puuid=puuid)

    @asyncSlot(str)
    async def __onGameStatusChanged(self, status):
        # Each event is its own task (asyncSlot) and branches await: an older, slower one
        # (champ select loading) may finish after a newer one (a dodge back to Lobby).
        # After an await only the newest event may commit state (see current()).
        self._gameStatusSeq += 1
        seq = self._gameStatusSeq
        previous = self._gameStatus
        self._gameStatus = status
        # Keep the existing idle fallback for game handlers, but don't use it to invite the player.
        if status is None:
            status = 'None'
        perf_log.phase(status)

        def current():
            return seq == self._gameStatusSeq

        # first, before any await: a starting game must pause the update download
        self.__syncUpdaterGameStatus(status)
        signalBus.recordingContext.emit(status, None)
        if status not in PLAYING_PHASES or (status == 'GameStart' and previous == 'InProgress'):
            self._gameEntry.reset()
        title = None
        isGaming = False

        # 离开选人后不再补揭示隐藏队友 (见 __refreshHiddenAllies), 也作废这次选人里
        # 还在加载的队友 / 敌方结果 (进游戏后由 __onGameStart 重新绘制)
        if status != 'ChampSelect':
            self._champSelectReady = False
            self._champSelectEpoch += 1
            if previous == 'ChampSelect':   # a game that starts draws its champions itself
                for task in self._allyIconTasks:
                    task.cancel()
            # When a champ select ends, not when one begins: its first session events can come
            # before this event (Seraphine started in the middle of one), and a reset then
            # would drop the automatic ban or lock-in they started. An unreadable phase
            # (None) says nothing about it either
            if self._gameStatus is not None:
                self.championSelection.reset()

        if status == 'None':
            title = self.tr("Home")
            await self.__onGameEnd()
        elif status == 'ChampSelect':
            title = self.tr("Selecting Champions")

            # 在标题添加所处队伍
            side = await connector.getMapSide()
            if side:
                if side == 'blue':
                    mapSide = self.tr("Blue Team")
                else:
                    mapSide = self.tr("Red Team")

                title = title + " - " + mapSide

            # Left champ select while the side loaded: starting it now would re-open the
            # epoch the newer event closed (and show the op.gg window after a dodge)
            if not current():
                return

            self.gameInfoInterface.setJungleSide(side)
            await self.__onChampionSelectBegin()
        elif status in PLAYING_PHASES:
            title = self.tr("Gaming")
            await self._gameEntry.load(self.__onGameStart, status, current)
            isGaming = True
        elif status == 'WaitingForStatus':
            title = self.tr("Waiting for status")
        elif status == 'EndOfGame':
            title = self.tr("End of game")
        elif status == 'Lobby':
            title = self.tr("Lobby")
            await self.__onGameEnd()
            await self.careerInterface.refresh()

            # The lobby setup belongs to the lobby phase, not to this event: it still holds
            # after Lobby -> Matchmaking / ReadyCheck, but not once champ select or the game
            # began during the career refresh (dropping enemies would clear their page)
            if self._gameStatus in LOBBY_REFRESH_STATUSES:
                # 进入大厅: 重置缓存, 触发 (防抖) 刷新车队成员战绩
                self._lobbyGameInfoCache = {}
                # A new lobby phase: a custom lobby's other team from before must not linger
                # (the refresh below repaints it if this is still that custom lobby)
                self.__dropLobbyEnemies()
                self._lobbyRefreshTimer.start()

        elif status == 'ReadyCheck':
            title = self.tr("Ready check")
            await self.__onMatchMade()
        elif status == 'Matchmaking':
            title = self.tr("Match making")
            await self.__onGameEnd()
        elif status == "Reconnect":  # 等待重连
            title = self.tr("Waiting reconnect")
            await self.__onReconnect()

        # A newer event owns isGaming, the live poller, op.gg on-top and the title
        if not current():
            return

        self.isGaming = isGaming
        if not isGaming:
            liveClientPoller.stop()  # also hides the item value panel / overlay

        if status != 'ChampSelect':
            self.opggWindow.setStaysOnTopEnabled(False)

        if title != None:
            self.setWindowTitle("Seraphine - " + title)

    async def __onMatchMade(self):
        if not cfg.get(cfg.enableAutoAcceptMatching):
            return

        async def accept():
            timeDelay = cfg.get(cfg.autoAcceptMatchingDelay)
            await asyncio.sleep(timeDelay)
            try:
                status = await connector.getReadyCheckStatus()

                if status.get("errorCode"):
                    return

                if not status['playerResponse'] == 'Declined':
                    await connector.acceptMatchMaking()
            except BaseException as e:
                # not accepted: a client hidden for this ready check must come back,
                # so the match can be accepted by hand
                if not isinstance(e, asyncio.CancelledError):
                    self.clientFocus.acceptFailed()
                raise

        asyncio.create_task(accept())

    def __showClientAgain(self):
        asyncio.create_task(connector.showClientUx())

    async def __onReconnect(self):
        if not cfg.get(cfg.enableAutoReconnect):
            return

        async def reconnect():
            while await connector.getGameStatus() == "Reconnect":
                # 掉线立刻重连会无效
                await asyncio.sleep(.3)
                await connector.reconnect()

        asyncio.create_task(reconnect())

    def __onLobbyChanged(self, event):
        # 大厅成员变动: 防抖触发刷新 (仅查询新成员)
        self._lobbyRefreshTimer.start()

    @asyncSlot()
    async def __doLobbyRefresh(self):
        # Refreshes can overlap (the debounce does not serialise them): only the newest paints
        self._lobbyRefreshSeq += 1
        seq = self._lobbyRefreshSeq

        def current():
            # newest refresh, and still in a lobby phase (not champ select / in game)
            return seq == self._lobbyRefreshSeq and self._gameStatus in LOBBY_REFRESH_STATUSES

        if self.isGaming or not current():
            return

        try:
            lobby = await connector.getLobby()
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # the app's own exceptions (app/lol/exceptions.py) subclass BaseException
            logger.warning(
                f"lobby refresh: getLobby failed: {type(e).__name__}, status={getattr(e, 'status', None)}", TAG)
            return

        if not isinstance(lobby, dict) or not current():
            return

        members = lobby.get('members') or []

        # 有几个显示几个 (含单人); 仅当完全无成员/不在大厅时切回生涯页
        if not members:
            # Left the lobby: its other team must not linger into a later champ select
            self.__dropLobbyEnemies()
            if self.stackedWidget.currentWidget() is self.gameInfoInterface:
                self.switchTo(self.careerInterface)
            return

        try:
            currentSummonerId = self.currentSummoner['summonerId']
        except (TypeError, KeyError):
            return

        # 大厅换了模式 (单双 -> 灵活 ...): 已缓存的战绩是按旧队列过滤的, 全部重查
        queueFilter = lobbyHistoryQueueFilter(lobby)
        if queueFilter != self._lobbyQueueFilter:
            self._lobbyQueueFilter = queueFilter
            self._lobbyGameInfoCache = {}

        teams = splitCustomLobbyTeams(lobby, currentSummonerId,
                                      self.currentSummoner.get('puuid'))
        if teams is not None:
            await self.__refreshCustomLobby(lobby, currentSummonerId, *teams, current=current)
            return

        # No longer a custom lobby: drop the other team it showed
        self.__dropLobbyEnemies()

        def showAlly(info):
            if current():
                self.gameInfoInterface.updateAllySummoners(info)

        info = await parseLobbyGameInfo(
            lobby, currentSummonerId, useSGP=True,
            cache=self._lobbyGameInfoCache,
            onPartial=showAlly)

        if not current():
            return

        self.gameInfoInterface.updateAllySummoners(info)
        perf_log.shown(type(self.gameInfoInterface).__name__, 'lobby-members',
                       len(info['summoners']))
        self.__autoShowGameInfo()

    def __dropLobbyEnemies(self):
        """Clear the enemy side if (and only if) it shows a custom lobby's other team"""
        if self._lobbyEnemyShown:
            self._lobbyEnemyShown = False
            self.gameInfoInterface.clearEnemy()

    async def __refreshCustomLobby(self, lobby, currentSummonerId, allyMembers, enemyMembers,
                                   current):
        """
        Custom lobby: load both teams already in the lobby (own team = ally). Both sides
        share the puuid cache, so only newly joined players are fetched and a player who
        switches teams is not fetched again; an emptied enemy side is cleared.
        @param current: () -> bool, False once a newer refresh or a non-lobby phase began
        """
        epoch = self._champSelectEpoch

        def live():
            # a newer refresh, champ select or the game took over meanwhile: they own the page
            return current() and epoch == self._champSelectEpoch and not self.isGaming

        def showAlly(info):
            if live():
                self.gameInfoInterface.updateAllySummoners(info)

        def showEnemy(info):
            if live():
                self._lobbyEnemyShown = True
                self.gameInfoInterface.updateEnemySummoners(info)

        allyInfo, enemyInfo = await asyncio.gather(
            parseLobbyGameInfo(lobby, currentSummonerId, useSGP=True,
                               cache=self._lobbyGameInfoCache, onPartial=showAlly,
                               members=allyMembers),
            parseLobbyGameInfo(lobby, currentSummonerId, useSGP=True,
                               cache=self._lobbyGameInfoCache, onPartial=showEnemy,
                               members=enemyMembers))

        if not live():
            return

        showAlly(allyInfo)
        if enemyInfo['summoners']:
            showEnemy(enemyInfo)
        else:
            # only clear lobby-loaded cards, never a previous game's reserved enemies
            self.__dropLobbyEnemies()
        perf_log.shown(type(self.gameInfoInterface).__name__, 'lobby-members',
                       len(allyInfo['summoners']) + len(enemyInfo['summoners']))

        self.__autoShowGameInfo()

    # 进入英雄选择界面时触发
    async def __onChampionSelectBegin(self):
        self.gameInfoInterface.resetPlayerTags()
        self.gameInfoInterface.resetJungleRoles()

        self._allyPairs = {}
        self._champSelectEpoch += 1
        self._champSelectReady = False
        self._allyGameInfoCache = {}
        self._revealParticipantCount = 0
        self._lastRevealRefresh = time.monotonic()
        self._enemyGameInfoCache = {}
        self._enemyKey = None
        epoch = self._champSelectEpoch
        selectSeq = self._champSelectSeq

        # ahead of the match history requests: the jungle routes wait for it
        self._matchServerTask = asyncio.ensure_future(connector.probeReady())
        session = await connector.getChampSelectSession()
        queueId = await self.__champSelectQueueId(session)
        # left this champ select meanwhile (dodge / game start bumped the epoch): its
        # queue, enemies and op.gg window belong to the newer state
        if epoch != self._champSelectEpoch:
            return

        self._champSelectQueueId = queueId
        if self._champSelectSeq == selectSeq:
            if cfg.enableAramBenchSwap.value is True:
                self.championSelection.updateAramBench(session)
            self._allySlots = session.get('myTeam') or []
            self.gameInfoInterface.updateJunglers(self.gameInfoInterface.allyView, self.__namedAllies())
        self.__refreshEnemies(session)

        if cfg.get(cfg.autoShowOpgg):
            self.opggWindow.show()

            if cfg.get(cfg.enableOpggOnTop):
                self.opggWindow.setStaysOnTopEnabled(True)

        currentSummonerId = self.currentSummoner['summonerId']

        def showPartial(info):
            # 每到一个队友先显示 (冷启动时一个人要两秒多); 已离开这次选人则不再刷新
            if epoch == self._champSelectEpoch:
                self.__showAllies(info)
                self.__autoShowGameInfo()

        info = await parseAllyGameInfo(session, currentSummonerId, useSGP=True,
                                       pairs=self._allyPairs,
                                       currentPuuid=self.currentSummoner.get('puuid'),
                                       cache=self._allyGameInfoCache,
                                       onPartial=showPartial,
                                       queueId=self._champSelectQueueId)
        if epoch != self._champSelectEpoch:
            return

        self.__showAllies(info)
        self._champSelectReady = True

        self.__autoShowGameInfo()
        perf_log.probeAllies(connector, info, self.currentSummoner)

    def __namedAllies(self):
        """The newest session's slots, each hidden one with its player once the two are tied"""
        return revealSlots(self._allySlots, self._allyPairs, self._allyGameInfoCache)

    def __showAllies(self, info):
        """Columns are loaded from the session of their start. Picks made since then belong on them too."""
        team = self.__namedAllies()
        self.gameInfoInterface.updateJunglers(self.gameInfoInterface.allyView, team)
        self.gameInfoInterface.updateAllySummoners(info)
        self.__drawAllyChampions(team)

    def __drawAllyChampions(self, team):
        """In the background: nothing waits for the champion icons"""
        async def draw():
            try:
                await self.gameInfoInterface.updateAllyIcon(team)
            except Exception as e:
                logger.warning(f"ally champion icons failed: {type(e).__name__}", TAG)

        task = asyncio.ensure_future(draw())
        self._allyIconTasks.add(task)
        task.add_done_callback(self._allyIconTasks.discard)

    async def __champSelectQueueId(self, session):
        """这次选人的队列: 选人 session 里有就用, 没有再问 gameflow; 都拿不到返回 None (不过滤)"""
        queueId = session.get('queueId') if isinstance(session, dict) else None
        if queueId:
            return queueId

        try:
            gameflow = await connector.getGameflowSession()
            return gameflow['gameData']['queue']['id']
        except Exception:
            return None

    async def __refreshHiddenAllies(self, session):
        """
        选人中仍有队友没显示时, 节流 (2s) 重读 Riot Client 选人聊天房名单;
        名单比上次长就重新解析己方 (缓存命中的队友不再请求), 直到 5 人齐全
        """
        if not cfg.get(cfg.revealHiddenTeammates) or not self._champSelectReady:
            return

        if self._revealRefreshing:
            return

        myTeam = session.get('myTeam') or []
        if len(self.gameInfoInterface.allyOrder) >= len(myTeam):
            return

        now = time.monotonic()
        if now - self._lastRevealRefresh < 2:
            return

        self._lastRevealRefresh = now
        self._revealRefreshing = True
        epoch = self._champSelectEpoch

        try:
            participants = await connector.getChampSelectChatParticipants()
            if len(participants) <= self._revealParticipantCount:
                return

            self._revealParticipantCount = len(participants)

            info = await parseAllyGameInfo(
                session, self.currentSummoner['summonerId'], useSGP=True,
                currentPuuid=self.currentSummoner.get('puuid'),
                cache=self._allyGameInfoCache, pairs=self._allyPairs,
                queueId=self._champSelectQueueId)

            # 解析期间可能已离开这次选人 (秒退 / 进游戏), 结果作废
            if epoch != self._champSelectEpoch or not self._champSelectReady:
                return

            if len(info['summoners']) > len(self.gameInfoInterface.allyOrder):
                self.__showAllies(info)
        except Exception as e:
            logger.error(f"reveal-hidden: refresh failed: {errorSummary(e)}", TAG)
        finally:
            self._revealRefreshing = False

    def __onAramBenchSettingsChanged(self, _):
        state = self.championSelection.aramBench
        if not state.posting:
            state.stop()

    # 英雄选择时，英雄改变 / 楼层改变时触发
    @asyncSlot(dict)
    async def __onChampSelectChanged(self, data):
        data = data['data']
        self._champSelectSeq += 1
        seq = self._champSelectSeq
        if cfg.enableAramBenchSwap.value is True and self._gameStatus == 'ChampSelect':
            self.championSelection.updateAramBench(data)

        # Smite picked or dropped: the jungle sections follow. Before any await, so the
        # sessions are applied in the order they came (an older one cannot finish last)
        self._allySlots = data['myTeam']
        self.gameInfoInterface.updateJunglers(self.gameInfoInterface.allyView, self.__namedAllies())
        self.gameInfoInterface.updateJunglers(self.gameInfoInterface.enemyView,
                                              data.get('theirTeam') or [])

        phase = {
            'PLANNING': [autoShow],
            'BAN_PICK': [autoBan, autoPick, autoComplete, autoSwap, showOpggBuild],
            'FINALIZATION': [autoTrade, showOpggBuild],
        }

        for func in phase.get(data['timer']['phase'], []):
            if await func(data, self.championSelection):
                break

        # An event that waited (the ban delay, an icon download) ends after newer ones: the
        # page already shows a newer session
        if seq < self._champSelectShownSeq:
            return

        # 更新头像
        team = revealSlots(data['myTeam'], self._allyPairs, self._allyGameInfoCache)
        await self.gameInfoInterface.updateAllyIcon(team)
        if seq < self._champSelectShownSeq:
            return
        self._champSelectShownSeq = seq

        # 更新楼层顺序
        self.gameInfoInterface.updateAllySummonersOrder(team)

        # 后进入聊天房的隐藏队友
        await self.__refreshHiddenAllies(data)

        # 能看到身份的敌方: 加载战绩, 跟随其选的英雄
        self.__refreshEnemies(data)
        await self.gameInfoInterface.updateEnemyIcon(data.get('theirTeam') or [])

    def __refreshEnemies(self, session):
        """
        选人阶段, 敌方身份可见时 (自定义 / 锦标赛征召等; 排位里 Riot 隐藏敌方) 在后台加载
        敌方战绩, 每到一个人先显示; 可见的敌方变化时再加载一次 (已加载的走缓存)
        """
        enemies = visibleEnemies(session)
        if not enemies or self._enemyLoading or not self.currentSummoner:
            return

        key = frozenset(m.get('puuid') or m.get('summonerId') for m in enemies)
        if key == self._enemyKey:
            return

        self._enemyKey = key
        self._enemyLoading = True
        epoch = self._champSelectEpoch

        def show(info):
            if epoch == self._champSelectEpoch:
                self.gameInfoInterface.updateEnemySummoners(info)

        async def load():
            try:
                info = await parseEnemyChampSelectInfo(
                    session, self.currentSummoner['summonerId'], useSGP=True,
                    cache=self._enemyGameInfoCache, onPartial=show,
                    queueId=self._champSelectQueueId)
                show(info)
            except Exception as e:
                logger.error(f"load enemies in champ select failed: {errorSummary(e)}", TAG)
            finally:
                self._enemyLoading = False

        asyncio.ensure_future(load())

    # 进入游戏后触发
    async def __onGameStart(self, current):
        """
        The load owns both playing phases until another game or phase takes over.
        Return True when an early roster needs another look at InProgress.
        """
        # From here the enemy side belongs to the game, not to the lobby
        self._lobbyEnemyShown = False
        session = await connector.getGameflowSession()
        if not current():
            return

        # Who jungles: the in-game positions and spells of this session, recorded before any
        # further await, so a newer game start (which makes current() False here) wins
        gameData = session['gameData']
        queueId = gameData['queue']['id']
        currentSummonerId = self.currentSummoner['summonerId']
        ally, enemy = separateTeams(gameData, currentSummonerId)
        # Early gameflow snapshots can precede the ID or the full team list.
        # Custom lobbies may have fewer than five players per side.
        incomplete = (not gameData.get('gameId') or not enemy
                      or not any(p.get('summonerId') == currentSummonerId for p in ally)
                      or any(not (p.get('summonerId') or p.get('puuid')) for p in ally + enemy)
                      or (queueId in FIVE_PLAYER_QUEUES and min(len(ally), len(enemy)) < 5))
        earlyRoster = incomplete and self._gameEntry.phase == 'GameStart'
        if earlyRoster and self._gameStatus == 'InProgress':
            return True  # the newer snapshot can already replace this one
        signalBus.recordingContext.emit(self._gameStatus, session)
        skipRoster = queueId in (1700, 1090, 1100, 1110, 1130, 1160)  # Arena and TFT
        if not skipRoster and queueId != 1710:
            liveClientPoller.start()
        if earlyRoster:
            # Do not hold up the InProgress refresh with work on a partial team.
            return True

        self.gameInfoInterface.resetPlayerTags(ally, enemy)
        self.gameInfoInterface.resetJungleRoles()
        self.gameInfoInterface.updateJunglers(self.gameInfoInterface.allyView,
                                              withSessionSpells(gameData, ally))
        self.gameInfoInterface.updateJunglers(self.gameInfoInterface.enemyView,
                                              withSessionSpells(gameData, enemy))

        # 记下开局时双方的段位 (生涯页的对局平均段位用); 自己吞掉所有失败
        if not incomplete:
            self._rankSnapshotTask = asyncio.ensure_future(snapshotGame(session))

        if skipRoster:
            return

        # Late partial and final results must not restore a previous game's
        # cards, notes or groups after a clear or a new session.
        def showAlly(info):
            if current():
                self.gameInfoInterface.updateAllySummoners(info)

        def showEnemy(info):
            if current():
                self.gameInfoInterface.updateEnemySummoners(info)

        # 如果是进游戏后开的软件，需要先把友方信息更新上去
        async def paintAllySummonersInfo():
            # TODO 自定义时, 若队伍成员<5, 会触发重新加载导致性能浪费
            if self.gameInfoInterface.allyChampions and len(self.gameInfoInterface.allyChampions) >= 5:
                # Champion select may not have said who plays which champion
                self.__drawAllyChampions(ally)
                return

            info = await parseGameInfoByGameflowSession(
                session, currentSummonerId, "ally", useSGP=True,
                onPartial=showAlly)

            showAlly(info)

        # 将敌方的召唤师基本信息绘制上去
        async def paintEnemySummonersInfo():
            info = await parseGameInfoByGameflowSession(
                session, currentSummonerId, 'enemy', useSGP=True,
                onPartial=showEnemy)

            # 这个 info 是已经按照游戏位置排序过的了（若排位）
            showEnemy(info)

        # 更新己方召唤师楼层顺序至角色顺序
        async def sortAllySummonersByGameRole():
            if not current():
                return
            order = getAllyOrderByGameRole(session, currentSummonerId)
            if order == None:
                return

            interface = self.gameInfoInterface

            if order == interface.allyOrder or len(order) != len(interface.allyOrder):
                return

            interface.setAllyOrder(order)

        # 绘制提示组队的颜色
        async def paintTeamColor():
            ally, enemy = getTeamColor(session, currentSummonerId)
            self.gameInfoInterface.updateTeamColor(ally, enemy)

        await paintAllySummonersInfo()
        if not current():
            return
        await asyncio.gather(paintEnemySummonersInfo(),
                             sortAllySummonersByGameRole())
        if not current():
            return
        await paintTeamColor()

        self.__autoShowGameInfo()
        return incomplete

    async def __onGameEnd(self):
        if not cfg.get(cfg.enableReserveGameinfo):
            self.gameInfoInterface.clear()

    def __checkWindowSize(self):
        if (dpi := self.devicePixelRatioF()) == 1.0:
            return

        w, h = platform.get_system_metrics(0), platform.get_system_metrics(1)
        size: QSize = self.size() * dpi

        if size.width() < w and size.height() < h:
            return

        for scale in [2.0, 1.75, 1.5, 1.25, 1]:
            if scale * self.width() < w and scale * self.height() < h:
                cfg.set(cfg.dpiScale, scale)
                break

        self.splashScreen.finish()
        msg = ChangeDpiMessageBox(self.window())
        msg.exec()

    @asyncSlot(str, str, str)
    async def __onGameInfoBarClicked(self, puuid, name, gameId):
        if cfg.get(cfg.streamPrivacy):
            return
        # the id the Career page is asked for; with no client it is an OP.GG player id,
        # and the game is opened only when the page shows exactly the player asked for
        player = puuid
        if self.isClientProcessRunning:
            if puuid.startswith(opgg_source.PREFIX):
                return
        else:
            player = await self.__offlinePlayerId(puuid)
            if player is None:
                return

        if cfg.get(cfg.streamPrivacy):
            return
        self.checkAndSwitchTo(self.careerInterface)
        page = self.careerInterface
        page.showOverview()
        if await page.updateInterface(puuid=player) and page.puuid == puuid:
            page.historyFilters.clear()
            page.toggleMatch(gameId)

    def showOpggWindow(self):
        self.opggWindow.show()
        self.opggWindow.showNormal()

        self.opggWindow.raise_()

    @asyncSlot()
    async def __refreshCareerInterface(self):
        if self.isClientProcessRunning:
            self.careerInterface.refreshButton.click()

    @asyncSlot()
    async def __cascadeSetMicaEffect(self):
        isMicaEnabled = cfg.get(cfg.micaEnabled)
        self.setMicaEffectEnabled(isMicaEnabled)
        self.opggWindow.setMicaEffectEnabled(isMicaEnabled)

    async def __initChampionList(self):
        champions = await self.automationInterface.initChampionList()
        await self.clientToolsInterface.initChampionList(champions)

    def exceptHook(self, ty, value, tb):
        # What happens is decided by error_policy (fatal only before start-up finished)
        decision = self.errorPolicy.decide(ty, value, tb)

        if decision.action == error_policy.SILENT:
            return  # counted; written with the next one-line entry

        if decision.action == error_policy.BRIEF:
            # error level: the default log level (40) drops warnings
            logger.error(f"Exception ({decision.reason}): {decision.text}", "Crash")
            return

        content = decision.text

        # Let the default hook print to stderr (thread-safe).
        self.oldHook(ty, value, tb)

        if decision.action != error_policy.FATAL:
            # same GUI-thread routing as the dialog below
            self.showExceptionNotice.emit(decision.action, decision.reason, content)
            return

        # sys.excepthook may fire on a worker thread — most often the
        # LolProcessExistenceListener QThread. Building ExceptionMessageBox (a
        # top-level window) off the GUI thread makes AppKit raise an NSException and
        # SIGABRT the whole process on macOS ("Seraphine quit unexpectedly"), turning
        # a loggable error into a hard crash. Route the dialog + shutdown to the main
        # thread: this signal is delivered directly when we're already on the GUI
        # thread, and as a queued (main-thread) call when emitted from a worker thread.
        self.showExceptionMessageBox.emit(content)

    def __logExceptionDiagnostics(self, content):
        logger.error(f"Exception occurred:\n{content}", "Crash")

        for call in connector.callStack:
            logger.error(call, "Crash")

        logger.error(str(self.searchInterface), "Crash")
        logger.error(str(self.gameInfoInterface), "Crash")
        logger.error(str(self.careerInterface), "Crash")
        logger.error(str(self.automationInterface), "Crash")
        logger.error(str(self.settingInterface), "Crash")

    def __onShowExceptionNotice(self, action, reason, content):
        if action == error_policy.EXIT:
            # KeyboardInterrupt / SystemExit: end the process as before, without the dialog
            logger.error(f"Exception occurred:\n{content}", "Crash")
            signalBus.terminateListeners.emit()
            logger.error("Exit on interrupt", "Crash")
            sys.exit(1)

        if action != error_policy.NOTIFY:
            # a notice is already open, or the user was told already: log only
            logger.error(f"Exception occurred ({reason}), not shown:\n{content}", "Crash")
            return

        self.__logExceptionDiagnostics(content)

        details = f"Seraphine ver.{BETA or VERSION}\n{'-'*5}\n{content}"
        bar = InfoBar.error(
            self.tr('Exception occurred 😥'),
            self.tr("Seraphine is still running. Details are in the log."),
            orient=Qt.Vertical,
            isClosable=True,
            duration=15000,
            position=InfoBarPosition.BOTTOM_RIGHT,
            parent=self,
        )
        # For bug reports, like the fatal dialog's "Copy to clipboard"; no modal dialog,
        # so nothing blocks the user
        copyButton = PushButton(self.tr("Copy details"))

        def copy():
            pyperclip.copy(details)
            copyButton.setText(self.tr("Copied"))
            copyButton.setEnabled(False)

        copyButton.clicked.connect(copy)
        bar.addWidget(copyButton)
        bar.closedSignal.connect(self.errorPolicy.noticeClosed)

    def __onShowExceptionMessageBox(self, content):
        self.__logExceptionDiagnostics(content)

        title = self.tr('Exception occurred 😥')
        content = f"Seraphine ver.{BETA or VERSION}\n{'-'*5}\n{content}"

        w = ExceptionMessageBox(title, content, self.window())

        if w.exec():
            pyperclip.copy(content)

        signalBus.terminateListeners.emit()
        logger.error("Abnormal exit", "Crash")
        sys.exit(1)

    def __onCurrentStackedChanged(self, index):
        widget: SmoothScrollArea = self.stackedWidget.view.currentWidget()
        widget.delegate.vScrollBar.resetValue(0)
