import asyncio
import os
import stat
import time

from PySide6.QtCore import Qt, Signal, QEvent, QSize
from PySide6.QtWidgets import (QWidget, QLabel, QVBoxLayout, QHBoxLayout, QGridLayout,
                             QFrame, QSpacerItem, QSizePolicy)
from qasync import asyncSlot

from app.common import game_settings, platform
from app.common.config import cfg
from app.common.icons import Icon
from app.common.logger import logger
from app.common.qfluentwidgets import (SettingCardGroup, SwitchSettingCard, ExpandLayout,
                                       SegmentedWidget,
                                       SettingCard, LineEdit, PlainTextEdit, PushButton, RangeSettingCard,
                                       setCustomStyleSheet, ComboBox, SwitchButton, ConfigItem,
                                       qconfig, IndicatorPosition, InfoBar, InfoBarPosition,
                                       ExpandGroupSettingCard, TransparentToolButton,
                                       FluentIcon, Flyout, FlyoutAnimationType, MessageBox, ToolTipFilter,
                                       ToolTipPosition, MessageBoxBase, SubtitleLabel, BodyLabel)
from app.common.style_sheet import StyleSheet
from app.components.champion_icon_widget import RoundIcon
from app.components.elided_text import ElidedText
from app.components.message_box import MultiChampionSelectMsgBox
from app.components.multi_champion_select import ChampionSelectFlyout, SplashesFlyout
from app.components.seraphine_interface import SeraphineInterface
from app.components.setting_cards import DeferredEditorCard, SettingSpinBox
from app.lol.batch import fetchIndexed
from app.lol.connector import connector
from app.lol.exceptions import SummonerNotFound, SummonerNotInGame
from app.lol.tools import fixLCUWindowViaExe

TAG = "AuxiliaryInterface"


class AuxiliaryInterface(SeraphineInterface):

    def __init__(self, parent=None):
        super().__init__(parent)

        self.scrollWidget = QWidget()
        self.expandLayout = ExpandLayout(self.scrollWidget)

        self.titleLabel = QLabel(self.tr("Auxiliary Functions"), self)

        self.tabs = SegmentedWidget(self)
        self._connected = True
        self._champions = None
        self._loaded = set()
        self._sections = {}
        for key, label, title, build in (
            ("bp", self.tr("Ban / Pick"), self.tr("Ready check and champion select"), self._buildPick),
            ("game", self.tr("Game"), self.tr("Matchmaking and post-game"), self._buildGame),
            ("panels", self.tr("Overlays"), self.tr("In-game panels"), self._buildPanels),
            ("profile", self.tr("Profile"), self.tr("Profile and chat"), self._buildProfile),
            ("client", self.tr("Client"), self.tr("Game settings and client tools"), self._buildClient),
        ):
            group = SettingCardGroup(title, self.scrollWidget)
            group.hide()
            self.expandLayout.addWidget(group)
            self._sections[key] = (group, build)
            self.tabs.addItem(key, label)

        self.bpGroup = self._sections["bp"][0]
        self.gameGroup = self._sections["game"][0]
        self.panelGroup = self._sections["panels"][0]
        self.profileGroup = self._sections["profile"][0]
        self.clientGroup = self._sections["client"][0]
        # MainWindow updates this card as soon as the client connects.
        self.lockConfigCard = LockConfigCard(
            self.tr("Lock config"),
            self.tr("Make your game config unchangeable"),
            self.clientGroup)
        self.titleLabel.setObjectName("titleLabel")
        self.scrollWidget.setObjectName("scrollWidget")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setViewportMargins(0, 132, 0, 20)
        self.expandLayout.setSpacing(0)
        self.expandLayout.setContentsMargins(36, 0, 36, 0)
        self.setWidget(self.scrollWidget)
        self.setWidgetResizable(True)
        StyleSheet.AUXILIARY_INTERFACE.apply(self)
        self.titleLabel.move(36, 18)
        self.tabs.move(36, 74)
        self.tabs.adjustSize()
        self.tabs.currentItemChanged.connect(self._selectSection)
        self.tabs.setCurrentItem("bp")
        if not self._loaded:
            self._selectSection("bp")

    def _selectSection(self, key):
        group, build = self._sections[key]
        if key not in self._loaded:
            build()
            self._loaded.add(key)
            self.setClientConnected(self._connected)
        for other, _ in self._sections.values():
            other.setVisible(other is group)
        self.expandLayout.invalidate()
        self.scrollWidget.updateGeometry()
        self.verticalScrollBar().setValue(0)

    def _buildPick(self):
        self.aramTeamSideCard = AramTeamSideCard(self.bpGroup)
        self.autoAcceptMatchingCard = AutoAcceptMatchingCard(
            self.tr("Auto accept"),
            self.tr(
                "Accept a match after the delay you choose"),
            cfg.enableAutoAcceptMatching, cfg.autoAcceptMatchingDelay,
            self.bpGroup,
            hideConfigItem=cfg.hideClientOnReadyCheck if platform.IS_WINDOWS else None)
        self.autoAcceptSwapingCard = AutoAcceptSwapingCard(
            self.tr("Auto accept swaps"),
            self.tr(
                "Accept pick order swaps or champion trades during champion select"),
            cfg.autoAcceptCeilSwap, cfg.autoAcceptChampTrade,
            self.bpGroup)
        self.autoSelectChampionCard = AutoSelectChampionCard(
            self.tr("Auto select champion"),
            self.tr("Pick your preferred champion when your turn starts"),
            cfg.enableAutoSelectChampion,
            cfg.autoSelectChampion,
            cfg.autoSelectChampionTop,
            cfg.autoSelectChampionJug,
            cfg.autoSelectChampionMid,
            cfg.autoSelectChampionBot,
            cfg.autoSelectChampionSup,
            cfg.enableAutoSelectTimeoutCompleted,
            self.bpGroup)
        self.autoBanChampionsCard = AutoBanChampionCard(
            self.tr("Auto ban champion"),
            self.tr("Ban your preferred champion when the ban phase starts"),
            cfg.enableAutoBanChampion,
            cfg.autoBanChampion,
            cfg.autoBanChampionTop,
            cfg.autoBanChampionJug,
            cfg.autoBanChampionMid,
            cfg.autoBanChampionBot,
            cfg.autoBanChampionSup,
            cfg.pretentBan,
            cfg.autoBanDelay,
            cfg.enableEmptyBan,
            self.bpGroup)
        self.bpGroup.addSettingCard(self.autoAcceptMatchingCard)
        self.bpGroup.addSettingCard(self.autoAcceptSwapingCard)
        self.bpGroup.addSettingCard(self.autoSelectChampionCard)
        self.bpGroup.addSettingCard(self.autoBanChampionsCard)
        self.bpGroup.addSettingCard(self.aramTeamSideCard)

    def _buildGame(self):

        self.createPracticeLobbyCard = CreatePracticeLobbyCard(
            self.tr("Create 5v5 practice lobby"),
            self.tr("Only bots can be added to the lobby"),
            self.gameGroup)
        # 自动接受对局
        self.autoReconnectCard = SwitchSettingCard(
            Icon.CONNECTION,
            self.tr("Auto reconnect"),
            self.tr("Automatically reconnect when disconnected"),
            cfg.enableAutoReconnect, self.gameGroup)
        self.autoHonorCard = SwitchSettingCard(
            Icon.TROPHY, self.tr("Auto honor"),
            self.tr("Use all honor votes after a match, prioritizing your party"),
            cfg.autoHonor, self.gameGroup)
        self.autoPlayAgainCard = SwitchSettingCard(
            Icon.ARROWREPEAT, self.tr("Auto play again"),
            self.tr("Return to the lobby after a match. Honor voting may require auto honor."),
            cfg.autoPlayAgain, self.gameGroup)
        self.autoMatchmakingCard = AutoMatchmakingCard(self.gameGroup)
        self.spectateCard = SpectateCard(
            self.tr("Spectate"),
            self.tr("Spectate live game of summoner in the same environment"),
            self.gameGroup
        )
        self.gameGroup.addSettingCard(self.autoReconnectCard)
        self.gameGroup.addSettingCard(self.autoHonorCard)
        self.gameGroup.addSettingCard(self.autoPlayAgainCard)
        self.gameGroup.addSettingCard(self.autoMatchmakingCard)
        self.gameGroup.addSettingCard(self.createPracticeLobbyCard)
        self.gameGroup.addSettingCard(self.spectateCard)

    def _buildPanels(self):
        self.goldOverlayCard = SwitchSettingCard(
            Icon.DESKTOPRIGHT, self.tr("Item value overlay"),
            self.tr("Show the team lead over time and rank all players by item value "
                    "in borderless or windowed mode"),
            cfg.enableGoldOverlay)
        self.goldOverlayOpacityCard = RangeSettingCard(
            cfg.goldOverlayOpacity, Icon.BLUR, self.tr("Item value overlay opacity"),
            self.tr("Opacity of the item value overlay, in percent"))
        self.goldOverlayLockCard = SwitchSettingCard(
            Icon.LOCK, self.tr("Lock item value overlay"),
            self.tr("Lock the overlay's position and let clicks pass through it to the game"),
            cfg.goldOverlayLocked)
        self.cooldownLedgerCard = SwitchSettingCard(
            FluentIcon.STOP_WATCH, self.tr("Cooldown ledger"),
            self.tr("On Summoner's Rift, shows one row per enemy. Click an ability, "
                    "summoner spell or item you see used to time its usual cooldown.\n"
                    "You start every timer yourself; nothing is detected. Times are approximate: "
                    "they use the level and items you last saw."),
            cfg.enableCooldownLedger)
        # two explicit lines (a setting card's description does not wrap): one line taller,
        # measured with the card's stylesheet font
        ledgerText = self.cooldownLedgerCard.contentLabel
        ledgerText.ensurePolished()
        self.cooldownLedgerCard.setFixedHeight(
            self.cooldownLedgerCard.height() + ledgerText.fontMetrics().lineSpacing())
        self.cooldownLedgerScaleCard = RangeSettingCard(
            cfg.cooldownLedgerScale, FluentIcon.ZOOM, self.tr("Cooldown ledger size"),
            self.tr("Size of the cooldown ledger panel, in percent of its normal size"))
        self.panelGroup.addSettingCard(self.goldOverlayCard)
        self.panelGroup.addSettingCard(self.goldOverlayOpacityCard)
        self.panelGroup.addSettingCard(self.goldOverlayLockCard)
        self.panelGroup.addSettingCard(self.cooldownLedgerCard)
        self.panelGroup.addSettingCard(self.cooldownLedgerScaleCard)

    def _buildProfile(self):
        self.onlineStatusCard = OnlineStatusCard(
            title=self.tr("Online status"),
            content=self.tr("Set your profile online status"),
            parent=self.profileGroup)
        self.profileBackgroundCard = ProfileBackgroundCard(
            self.tr("Profile background"),
            self.tr("Set your profile background skin"), self.profileGroup)
        self.profileTierCard = ProfileTierCard(
            self.tr("Profile tier"),
            self.tr("Set your tier showed in your profile card"),
            self.profileGroup)
        self.onlineAvailabilityCard = OnlineAvailabilityCard(
            self.tr("Online Availability"),
            self.tr("Set your online Availability"), self.profileGroup)
        self.autoReplyCard = AutoReplyCard(self.profileGroup)
        self.removeTokensCard = RemoveTokensCard(
            self.tr("Remove challenge tokens"),
            self.tr("Remove all challenge tokens from your profile"),
            self.profileGroup)
        self.removePrestigeCrestCard = RemovePrestigeCrestCard(
            self.tr("Remove prestige crest"),
            self.tr(
                "Remove prestige crest from your profile icon (need your summoner level >= 525)"),
            self.profileGroup)
        if self._champions is not None:
            self.profileBackgroundCard.champions = self._champions
        self.profileGroup.addSettingCard(self.onlineStatusCard)
        self.profileGroup.addSettingCard(self.profileBackgroundCard)
        self.profileGroup.addSettingCard(self.profileTierCard)
        self.profileGroup.addSettingCard(self.onlineAvailabilityCard)
        self.profileGroup.addSettingCard(self.autoReplyCard)
        self.profileGroup.addSettingCard(self.removeTokensCard)
        self.profileGroup.addSettingCard(self.removePrestigeCrestCard)

    def _buildClient(self):
        self.gameSettingsBackupCard = GameSettingsBackupCard(
            self.tr("Game settings backups"),
            self.tr("Save the game's settings (key bindings, smart cast, graphics, sound) and "
                    "put them back later, e.g. after switching accounts"),
            self.lockConfigCard.settingsPath, self.clientGroup)
        self.fixDpiCard = FixClientDpiCard(
            self.tr("Fix client window"),
            self.tr(
                "Fix incorrect client window size caused by DirectX 9 (need UAC)"),
            self.clientGroup
        )
        self.restartClientCard = RestartClientCard(
            self.tr("Restart client"),
            self.tr("Restart the LOL client without re queuing"),
            self.clientGroup
        )
        self.clientGroup.addSettingCard(self.lockConfigCard)
        self.clientGroup.addSettingCard(self.gameSettingsBackupCard)
        self.clientGroup.addSettingCard(self.fixDpiCard)
        self.clientGroup.addSettingCard(self.restartClientCard)

    def setClientConnected(self, connected):
        # Overlays and backups remain available even without a running League client.
        self._connected = connected
        for widget in (self.profileGroup, self.bpGroup, self.gameGroup, self.lockConfigCard):
            widget.setEnabled(connected)
        if "client" in self._loaded:
            self.fixDpiCard.setEnabled(connected)
            self.restartClientCard.setEnabled(connected)

    async def initChampionList(self):
        names = connector.manager.getChampions()
        icons, = await fetchIndexed((connector.getChampionIcon, (i for i in names if i != -1)))
        champions = {i: [names[i], icon] for i, icon in icons.items()}
        self._champions = champions
        await self.autoSelectChampionCard.initChampionList(champions)
        await self.autoBanChampionsCard.initChampionList(champions)
        if "profile" in self._loaded:
            await self.profileBackgroundCard.initChampionList(champions)
        return champions


class AutomationCard(DeferredEditorCard):
    def __init__(self, icon, title, content, configItem, parent):
        super().__init__(icon, title, content, parent)
        self.switchButton = self.makeSwitch(configItem)
        self.addWidget(self.switchButton)

    @staticmethod
    def makeSwitch(item):
        button = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)
        button.setChecked(cfg.get(item))
        button.checkedChanged.connect(lambda checked: cfg.set(item, checked))
        item.valueChanged.connect(button.setChecked)
        return button


class AramTeamSideCard(AutomationCard):
    def __init__(self, parent):
        super().__init__(Icon.COMMENT, self.tr("ARAM team side message"),
                         self.tr("Show blue or red side in champion select for ARAM and ARAM: Mayhem"),
                         cfg.autoSendARAMTeamSide, parent)

    def _buildEditor(self):
        self.visibleSwitch = self.makeSwitch(cfg.aramVisibleToTeam)
        self.addGroup(Icon.EYES, self.tr("Visible to team"),
                      self.tr("Send the message to teammates too"), self.visibleSwitch)


class AutoReplyCard(AutomationCard):
    def __init__(self, parent):
        super().__init__(Icon.COMMENT, self.tr("Auto reply"),
                         self.tr("Reply to chat messages only when your status is Away"),
                         cfg.autoReply, parent)

    def _buildEditor(self):
        self.replyText = PlainTextEdit()
        self.replyText.setFixedSize(340, 84)
        self.replyText.setPlainText(cfg.get(cfg.autoReplyText))
        self.replyText.setPlaceholderText(self.tr("Enter a reply"))
        self.replyText.installEventFilter(self)
        self.saveButton = PushButton(self.tr("Save"))
        self.saveButton.clicked.connect(self.saveReply)
        self.saveButton.setEnabled(False)
        self.replyText.textChanged.connect(
            lambda: self.saveButton.setEnabled(self.replyText.toPlainText() != cfg.get(cfg.autoReplyText)))
        editor = QWidget()
        layout = QHBoxLayout(editor)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.replyText)
        layout.addWidget(self.saveButton)
        row = self.addGroup(Icon.TEXTEDIT, self.tr("Reply text"), "", editor)
        row.setMinimumHeight(row.sizeHint().height())

    def eventFilter(self, obj, event):
        if self.editorBuilt and event.type() == QEvent.FocusOut and obj is self.replyText:
            self.saveReply()
        return super().eventFilter(obj, event)

    def saveReply(self):
        cfg.set(cfg.autoReplyText, self.replyText.toPlainText())
        self.saveButton.setEnabled(False)


class AutoMatchmakingCard(AutomationCard):
    def __init__(self, parent):
        super().__init__(Icon.SEARCH, self.tr("Auto matchmaking"),
                         self.tr("Start matchmaking automatically when available"),
                         cfg.autoMatchmaking, parent)

    def _buildEditor(self):
        self.minimumMembers = self.makeSpinBox(cfg.matchmakingMinimumMembers)
        self.delay = self.makeSpinBox(cfg.matchmakingDelay)
        self.ignoreInvitees = self.makeSwitch(cfg.matchmakingIgnoreInvitees)
        self.strategy = ComboBox()
        self.strategy.addItem(self.tr("Never"), userData="never")
        self.strategy.addItem(self.tr("Fixed duration"), userData="fixed-duration")
        self.strategy.addItem(self.tr("Estimated queue time"), userData="estimated-duration")
        self.strategy.setCurrentIndex(self.strategy.findData(cfg.get(cfg.rematchStrategy)))
        self.fixedDuration = self.makeSpinBox(cfg.rematchFixedDuration)
        self.fixedDuration.setEnabled(self.strategy.currentData() == "fixed-duration")
        self.strategy.currentIndexChanged.connect(self.onStrategyChanged)

        self.addGroup(Icon.PERSON, self.tr("Minimum party size"), "", self.minimumMembers)
        self.addGroup(FluentIcon.STOP_WATCH, self.tr("Delay before matchmaking (seconds)"), "", self.delay)
        self.addGroup(Icon.PERSONAVAILABLE, self.tr("Start without waiting for invitees"), "", self.ignoreInvitees)
        self.addGroup(Icon.EXIT, self.tr("Stop matchmaking automatically"),
                      self.tr("With auto matchmaking on, the search will restart."), self.strategy)
        self.addGroup(FluentIcon.STOP_WATCH, self.tr("Fixed duration (seconds)"), "", self.fixedDuration)

    @staticmethod
    def makeSpinBox(item):
        box = SettingSpinBox()
        box.setRange(*item.range)
        box.setValue(cfg.get(item))
        box.setMinimumWidth(190)
        box.valueChanged.connect(lambda value: cfg.set(item, value))
        return box

    def onStrategyChanged(self):
        strategy = self.strategy.currentData()
        self.fixedDuration.setEnabled(strategy == "fixed-duration")
        cfg.set(cfg.rematchStrategy, strategy)


class OnlineStatusCard(DeferredEditorCard):
    def __init__(self, title, content, parent=None):
        super().__init__(Icon.COMMENT, title, content, parent)

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QHBoxLayout(self.inputWidget)
        self.statusLabel = QLabel(
            self.tr("Online status you want to change to:"))
        self.lineEdit = LineEdit()

        self.buttonWidget = QWidget()
        self.buttonLayout = QHBoxLayout(self.buttonWidget)
        self.pushButton = PushButton(self.tr("Apply"), self)

        self.__initLayout()
        self.__initWidget()

    def __initLayout(self):
        self.inputLayout.setSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(
            self.statusLabel, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(self.lineEdit, alignment=Qt.AlignRight)
        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.buttonLayout.setContentsMargins(48, 18, 44, 18)
        self.buttonLayout.addWidget(self.pushButton, 0, Qt.AlignRight)
        self.buttonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.buttonWidget)

    def __initWidget(self):
        self.lineEdit.setMinimumWidth(250)
        self.lineEdit.setPlaceholderText(self.tr("Please input your status"))

        self.pushButton.setMinimumWidth(100)
        self.pushButton.clicked.connect(self.__onPushButtonClicked)

    @asyncSlot()
    async def __onPushButtonClicked(self):
        msg = self.lineEdit.text()
        await connector.setOnlineStatus(msg)

    def clear(self):
        self.lineEdit.clear()


class ProfileBackgroundCard(DeferredEditorCard):

    def __init__(self, title, content, parent):
        super().__init__(Icon.VIDEO_PERSON, title, content, parent)

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QGridLayout(self.inputWidget)

        self.championLabel = QLabel(self.tr("Champion's name: "))
        self.championButton = PushButton(self.tr("Select champion"), self)

        self.skinLabel = QLabel(self.tr("Skin's name: "))
        self.skinButton = PushButton(self.tr("Select Skin"), self)

        self.buttonWidget = QWidget(self.view)
        self.buttonLayout = QHBoxLayout(self.buttonWidget)
        self.pushButton = PushButton(self.tr("Apply"))

        self.completer = None

        self.chosenSkinId = None
        self.skins = None

        self.__initLayout()
        self.__initWidget()

    def __initLayout(self):
        self.inputLayout.setVerticalSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(
            self.championLabel, 0, 0, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(
            self.championButton, 0, 1, alignment=Qt.AlignRight)

        self.inputLayout.addWidget(
            self.skinLabel, 1, 0, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(
            self.skinButton, 1, 1, alignment=Qt.AlignRight)

        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.buttonLayout.setContentsMargins(48, 18, 44, 18)
        self.buttonLayout.addWidget(self.pushButton, 0, Qt.AlignRight)
        self.buttonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.buttonWidget)

    def __initWidget(self):
        self.championButton.setMinimumWidth(100)
        self.championButton.clicked.connect(self.__onSelectButtonClicked)

        self.skinButton.setMinimumWidth(100)
        self.skinButton.setEnabled(False)
        self.skinButton.clicked.connect(self.__onSkinButtonClicked)

        self.pushButton.setMinimumWidth(100)
        self.pushButton.setEnabled(False)
        self.pushButton.clicked.connect(self.__onApplyButtonClicked)

    def __onSelectButtonClicked(self):
        view = ChampionSelectFlyout(self.champions)
        view.championSelected.connect(self.__onChampionSelected)

        self.w = Flyout.make(view, self.championButton,
                             self, FlyoutAnimationType.SLIDE_RIGHT, True)

    def __onSkinButtonClicked(self):
        view = SplashesFlyout(self.skins, self.chosenSkinId)
        view.skinWidget.selectedChanged.connect(self.__onSkinSelectedChanged)

        Flyout.make(view, self.skinButton, self,
                    FlyoutAnimationType.SLIDE_RIGHT, True)

    def __onSkinSelectedChanged(self, skinId, name):
        self.chosenSkinId = skinId
        self.skinLabel.setText(self.tr("Skin's name: ") + name)

    async def initChampionList(self, champions: dict = None):
        if champions:
            self.champions = champions
        else:
            self.champions = {
                i: [name, await connector.getChampionIcon(i)]
                for i, name in connector.manager.getChampions().items()
                if i != -1
            }

        return self.champions

    def __onChampionSelected(self, championId):
        self.w.fadeOut()
        self.championLabel.setText(self.tr(
            "Champion's name: ") + connector.manager.getChampionNameById(championId))
        self.skinLabel.setText(self.tr("Skin's name: "))
        self.chosenSkinId = None

        name = self.champions[championId][0]
        self.skins = connector.manager.getSkinListByChampionName(name)

        self.skinButton.clicked.emit()

        self.skinButton.setEnabled(True)
        self.pushButton.setEnabled(True)

    @asyncSlot()
    async def __onApplyButtonClicked(self):
        contentId = connector.manager.getSkinAugments(self.chosenSkinId)

        if contentId == None:
            await connector.setProfileBackground(self.chosenSkinId)
            return

        self.skinId = self.chosenSkinId
        self.contentId = contentId

        msg = MessageBox(
            self.tr("This skin has a Signed Version"),
            self.tr("Setting to the signed version will restart the client."),
            self.window())

        msg.accepted.connect(self.__onMsgBoxYesButtonClicked)
        msg.rejected.connect(self.__onMsgBoxNoButtonClicked)

        msg.yesButton.setText(self.tr("Signed Version"))
        msg.cancelButton.setText(self.tr("Unsigned Version"))

        msg.exec()

        InfoBar.success(title=self.tr("Apply"), content=self.tr("Successfully"),
                        orient=Qt.Vertical, isClosable=True,
                        position=InfoBarPosition.TOP_RIGHT, duration=5000,
                        parent=self.window().auxiliaryFuncInterface)

    @asyncSlot()
    async def __onMsgBoxYesButtonClicked(self):
        await connector.setProfileBackground(self.skinId)
        await connector.setProfileBackgroundAugments(self.contentId)
        await connector.restartClient()

    @asyncSlot()
    async def __onMsgBoxNoButtonClicked(self):
        await connector.setProfileBackground(self.skinId)


class ProfileTierCard(DeferredEditorCard):

    def __init__(self, title, content, parent):
        super().__init__(Icon.CERTIFICATE, title, content, parent)

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QGridLayout(self.inputWidget)

        self.rankModeLabel = QLabel(self.tr("Game mode:"))
        self.rankModeBox = ComboBox()
        self.tierLabel = QLabel(self.tr("Tier:"))
        self.tierBox = ComboBox()
        self.divisionLabel = QLabel(self.tr("Division:"))
        self.divisionBox = ComboBox()

        self.buttonWidget = QWidget(self.view)
        self.buttonLayout = QHBoxLayout(self.buttonWidget)
        self.pushButton = PushButton(self.tr("Apply"))

        self.__initLayout()
        self.__initWidget()

    def __initLayout(self):
        self.inputLayout.setVerticalSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(
            self.rankModeLabel, 0, 0, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(
            self.rankModeBox, 0, 1, alignment=Qt.AlignRight)

        self.inputLayout.addWidget(
            self.tierLabel, 1, 0, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(
            self.tierBox, 1, 1, alignment=Qt.AlignRight)

        self.inputLayout.addWidget(
            self.divisionLabel, 2, 0, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(
            self.divisionBox, 2, 1, alignment=Qt.AlignRight)

        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.buttonLayout.setContentsMargins(48, 18, 44, 18)
        self.buttonLayout.addWidget(self.pushButton, 0, Qt.AlignRight)
        self.buttonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.buttonWidget)

    def __initWidget(self):
        self.rankModeBox.addItems([
            self.tr("Teamfight Tactics"),
            self.tr("Ranked solo"),
            self.tr("Ranked flex")
        ])
        self.tierBox.addItems([
            self.tr('Na'),
            self.tr('Iron'),
            self.tr('Bronze'),
            self.tr('Silver'),
            self.tr('Gold'),
            self.tr('Platinum'),
            self.tr('Emerald'),
            self.tr('Diamond'),
            self.tr('Master'),
            self.tr('Grandmaster'),
            self.tr('Challenger')
        ])
        self.divisionBox.addItems(['I', 'II', 'III', 'IV'])

        self.rankModeBox.setPlaceholderText(self.tr("Please select game mode"))
        self.tierBox.setPlaceholderText(self.tr("Please select Tier"))
        self.divisionBox.setPlaceholderText(self.tr("Please select Division"))

        self.pushButton.setEnabled(False)

        self.rankModeBox.setMinimumWidth(250)
        self.tierBox.setMinimumWidth(250)
        self.divisionBox.setMinimumWidth(250)
        self.pushButton.setMinimumWidth(100)

        self.rankModeBox.currentTextChanged.connect(
            self.__onRankModeTextChanged)
        self.tierBox.currentTextChanged.connect(self.__onTierTextChanged)
        self.divisionBox.currentTextChanged.connect(
            self.__setPushButtonAvailability)
        self.pushButton.clicked.connect(self.__onPushButtonClicked)

    def clear(self):
        self.rankModeBox.setCurrentIndex(0)
        self.tierBox.setCurrentIndex(0)
        self.divisionBox.setCurrentIndex(0)

        self.rankModeBox.setPlaceholderText(self.tr("Game mode"))
        self.tierBox.setPlaceholderText(self.tr("Tier"))
        self.divisionBox.setPlaceholderText(self.tr("Division"))

    def __onRankModeTextChanged(self):
        currentText = self.tierBox.currentText()
        self.tierBox.clear()
        if self.rankModeBox.currentIndex() == 0:
            self.tierBox.addItems([
                self.tr('Na'),
                self.tr('Iron'),
                self.tr('Bronze'),
                self.tr('Silver'),
                self.tr('Gold'),
                self.tr('Platinum'),
                self.tr('Diamond'),
                self.tr('Master'),
                self.tr('Grandmaster'),
                self.tr('Challenger')
            ])

            if currentText != self.tr('Emerald'):
                self.tierBox.setCurrentText(currentText)
            else:
                self.tierBox.setPlaceholderText(self.tr("Tier"))
        else:
            self.tierBox.addItems([
                self.tr('Na'),
                self.tr('Iron'),
                self.tr('Bronze'),
                self.tr('Silver'),
                self.tr('Gold'),
                self.tr('Platinum'),
                self.tr('Emerald'),
                self.tr('Diamond'),
                self.tr('Master'),
                self.tr('Grandmaster'),
                self.tr('Challenger')
            ])

            self.tierBox.setCurrentText(currentText)

        self.__setPushButtonAvailability()

    def __onTierTextChanged(self):
        currentTier = self.tierBox.currentText()
        currentDivision = self.divisionBox.currentText()
        self.divisionBox.clear()
        if currentTier in [
            self.tr("Na"),
            self.tr('Master'),
            self.tr('Grandmaster'),
            self.tr('Challenger')
        ]:
            self.divisionBox.addItems(['--'])
            self.divisionBox.setCurrentText('--')
        else:
            self.divisionBox.addItems(['I', 'II', 'III', 'IV'])
            if currentDivision != '--':
                self.divisionBox.setCurrentText(currentDivision)
            else:
                self.divisionBox.setPlaceholderText(self.tr("Division"))

        self.__setPushButtonAvailability()

    def __setPushButtonAvailability(self):
        rankMode = self.rankModeBox.currentText()
        tier = self.tierBox.currentText()
        division = self.divisionBox.currentText()

        enable = rankMode != '' and tier != '' and division != ''
        self.pushButton.setEnabled(enable)

    @asyncSlot()
    async def __onPushButtonClicked(self):
        queue = {
            self.tr("Teamfight Tactics"): "RANKED_TFT",
            self.tr("Ranked solo"): "RANKED_SOLO_5x5",
            self.tr("Ranked flex"): 'RANKED_FLEX_SR'
        }[self.rankModeBox.currentText()]

        tier = {
            self.tr('Na'): 'UNRANKED',
            self.tr('Iron'): 'IRON',
            self.tr('Bronze'): 'BRONZE',
            self.tr('Silver'): 'SILVER',
            self.tr('Gold'): 'GOLD',
            self.tr('Platinum'): 'PLATINUM',
            self.tr('Emerald'): 'EMERALD',
            self.tr('Diamond'): 'DIAMOND',
            self.tr('Master'): 'MASTER',
            self.tr('Grandmaster'): 'GRANDMASTER',
            self.tr('Challenger'): 'CHALLENGER'
        }[self.tierBox.currentText()]

        currentDivision = self.divisionBox.currentText()
        division = currentDivision if currentDivision != '--' else "NA"

        await connector.setTierShowed(queue, tier, division)


class OnlineAvailabilityCard(DeferredEditorCard):

    def __init__(self, title, content, parent):
        super().__init__(Icon.PERSONAVAILABLE, title, content, parent)

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QHBoxLayout(self.inputWidget)

        self.availabilityLabel = QLabel(
            self.tr("Your online availability will be shown:"))
        self.comboBox = ComboBox()

        self.buttonWidget = QWidget(self.view)
        self.buttonLayout = QHBoxLayout(self.buttonWidget)
        self.pushButton = PushButton(self.tr("Apply"))

        self.__initLayout()
        self.__initWidget()

    def __initWidget(self):
        self.comboBox.setMinimumWidth(130)
        self.pushButton.setMinimumWidth(100)

        self.comboBox.addItems(
            [self.tr("chat"),
             self.tr("away"),
             self.tr("offline")])

        self.comboBox.setPlaceholderText(self.tr("Availability"))
        self.pushButton.setEnabled(False)

        self.comboBox.currentTextChanged.connect(self.__onComboBoxTextChanged)
        self.pushButton.clicked.connect(self.__onPushButttonClicked)

    def __initLayout(self):
        self.inputLayout.setSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(
            self.availabilityLabel, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(self.comboBox, alignment=Qt.AlignRight)
        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.buttonLayout.setContentsMargins(48, 18, 44, 18)
        self.buttonLayout.addWidget(self.pushButton, 0, Qt.AlignRight)
        self.buttonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.buttonWidget)

    def clear(self):
        self.comboBox.setPlaceholderText(self.tr("Availability"))
        self.comboBox.setCurrentIndex(0)

    @asyncSlot()
    async def __onPushButttonClicked(self):
        availability = {
            self.tr("chat"): "chat",
            self.tr("away"): "away",
            self.tr("offline"): "offline"
        }[self.comboBox.currentText()]

        await connector.setOnlineAvailability(availability)

    def __onComboBoxTextChanged(self):
        if self.comboBox.currentIndex == -1:
            return

        self.pushButton.setEnabled(True)


class RemoveTokensCard(SettingCard):

    def __init__(self, title, content, parent):
        super().__init__(Icon.STAROFF, title, content, parent)
        self.pushButton = PushButton(self.tr("Remove"))
        self.pushButton.setMinimumWidth(100)

        self.hBoxLayout.addWidget(self.pushButton)
        self.hBoxLayout.addSpacing(16)

        self.pushButton.clicked.connect(self.__onButtonClicked)

    @asyncSlot()
    async def __onButtonClicked(self):
        await connector.removeTokens()


class RemovePrestigeCrestCard(SettingCard):

    def __init__(self, title, content, parent):
        super().__init__(Icon.CIRCLELINE, title, content, parent)
        self.pushButton = PushButton(self.tr("Remove"))
        self.pushButton.setMinimumWidth(100)

        self.hBoxLayout.addWidget(self.pushButton)
        self.hBoxLayout.addSpacing(16)

        self.pushButton.clicked.connect(self.__onButtonClicked)

    @asyncSlot()
    async def __onButtonClicked(self):
        await connector.removePrestigeCrest()


class FixClientDpiCard(SettingCard):

    def __init__(self, title, content, parent):
        super().__init__(Icon.SCALEFIT, title, content, parent)
        self.pushButton = PushButton(self.tr("Fix"))
        self.pushButton.setMinimumWidth(100)

        self.hBoxLayout.addWidget(self.pushButton)
        self.hBoxLayout.addSpacing(16)

        self.pushButton.clicked.connect(self.__onButtonClicked)

    @asyncSlot()
    async def __onButtonClicked(self):
        await fixLCUWindowViaExe()


class RestartClientCard(SettingCard):

    def __init__(self, title, content, parent):
        super().__init__(Icon.ARROWREPEAT, title, content, parent)
        self.pushButton = PushButton(self.tr("Restart"))
        self.pushButton.setMinimumWidth(100)

        self.hBoxLayout.addWidget(self.pushButton)
        self.hBoxLayout.addSpacing(16)

        self.pushButton.clicked.connect(self.__onButtonClicked)

    @asyncSlot()
    async def __onButtonClicked(self):
        await connector.restartClient()


class CreatePracticeLobbyCard(DeferredEditorCard):

    def __init__(self, title, content, parent):
        super().__init__(Icon.TEXTEDIT, title, content, parent)

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QVBoxLayout(self.inputWidget)

        self.nameLayout = QHBoxLayout()
        self.nameLabel = QLabel(self.tr("Lobby's name: (cannot be empty)"))
        self.nameLineEdit = LineEdit()

        self.passwordLayout = QHBoxLayout()
        self.passwordLabel = QLabel(
            self.tr("Password: (password will NOT be set if it's empty)"))
        self.passwordLineEdit = LineEdit()

        self.pushButtonWidget = QWidget(self.view)
        self.pushButtonLayout = QHBoxLayout(self.pushButtonWidget)

        self.pushButton = PushButton(self.tr("Create"))

        self.__initLayout()
        self.__initWidget()

    def __initLayout(self):
        self.inputLayout.setSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.nameLayout.setContentsMargins(0, 0, 0, 0)
        self.nameLayout.addWidget(self.nameLabel, alignment=Qt.AlignLeft)
        self.nameLayout.addWidget(self.nameLineEdit, alignment=Qt.AlignRight)

        self.passwordLayout.setContentsMargins(0, 0, 0, 0)
        self.passwordLayout.addWidget(
            self.passwordLabel, alignment=Qt.AlignLeft)
        self.passwordLayout.addWidget(
            self.passwordLineEdit, alignment=Qt.AlignRight)

        self.inputLayout.addLayout(self.nameLayout)
        self.inputLayout.addLayout(self.passwordLayout)
        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.pushButtonLayout.setContentsMargins(48, 18, 44, 18)
        self.pushButtonLayout.addWidget(self.pushButton, 0, Qt.AlignRight)
        self.pushButtonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.pushButtonWidget)

    def __initWidget(self):
        self.nameLineEdit.setMinimumWidth(250)
        self.nameLineEdit.setClearButtonEnabled(True)
        self.nameLineEdit.setPlaceholderText(
            self.tr("Please input lobby's name"))

        self.passwordLineEdit.setMinimumWidth(250)
        self.passwordLineEdit.setClearButtonEnabled(True)
        self.passwordLineEdit.setPlaceholderText(
            self.tr("Please input password"))

        self.pushButton.setMinimumWidth(100)
        self.pushButton.setEnabled(False)

        self.nameLineEdit.textChanged.connect(self.__onNameLineEditTextChanged)
        self.pushButton.clicked.connect(self.__onPushButtonClicked)

    def clear(self):
        self.nameLineEdit.clear()
        self.passwordLineEdit.clear()

    def __onNameLineEditTextChanged(self):
        enable = self.nameLineEdit.text() != ""
        self.pushButton.setEnabled(enable)

    @asyncSlot()
    async def __onPushButtonClicked(self):
        name = self.nameLineEdit.text()
        password = self.passwordLineEdit.text()

        await connector.create5v5PracticeLobby(name, password)


class SpectateCard(DeferredEditorCard):
    def __init__(self, title, content=None, parent=None):
        super().__init__(Icon.EYES, title, content, parent)

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QGridLayout(self.inputWidget)

        self.summonerNameLabel = QLabel(
            self.tr("Summoner's name you want to spectate:"))
        self.lineEdit = LineEdit()

        self.spectateTypeLabel = QLabel(self.tr("Method:"))
        self.spectateTypeComboBox = ComboBox()

        self.buttonWidget = QWidget(self.view)
        self.buttonLayout = QHBoxLayout(self.buttonWidget)
        self.button = PushButton(self.tr("Spectate"))

        self.__initLayout()
        self.__initWidget()

    def __initLayout(self):
        self.inputLayout.setVerticalSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(
            self.summonerNameLabel, 0, 0, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(
            self.lineEdit, 0, 1, alignment=Qt.AlignRight)
        self.inputLayout.addWidget(
            self.spectateTypeLabel, 1, 0, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(
            self.spectateTypeComboBox, 1, 1, alignment=Qt.AlignRight)

        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.buttonLayout.setContentsMargins(48, 18, 44, 18)
        self.buttonLayout.addWidget(self.button, 0, Qt.AlignRight)
        self.buttonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.buttonWidget)

    def __initWidget(self):
        self.lineEdit.setPlaceholderText(
            self.tr("Please input summoner's name"))
        self.lineEdit.setMinimumWidth(250)
        self.lineEdit.setClearButtonEnabled(True)

        self.button.setMinimumWidth(100)
        self.button.setEnabled(False)

        self.spectateTypeComboBox.addItem("LCU API", userData="LCU")
        self.spectateTypeComboBox.addItem(self.tr("CMD"), userData="CMD")
        self.spectateTypeComboBox.setMinimumWidth(100)

        self.lineEdit.textChanged.connect(self.__onLineEditTextChanged)
        self.button.clicked.connect(self.__onButtonClicked)

    def __onLineEditTextChanged(self):
        enable = self.lineEdit.text() != ""
        self.button.setEnabled(enable)

    @asyncSlot()
    async def __onButtonClicked(self):
        def info(type, title, content):
            f = InfoBar.error if type == 'error' else InfoBar.success

            f(title=title, content=content, orient=Qt.Vertical, isClosable=True,
              position=InfoBarPosition.TOP_RIGHT, duration=5000,
              parent=self.window().auxiliaryFuncInterface)

        try:
            text = self.lineEdit.text()
            text = text.replace('\u2066', '').replace('\u2069', '')

            if self.spectateTypeComboBox.currentData() == 'LCU':
                await connector.spectate(text)
            elif not await connector.spectateDirectly(text):
                detail = (self.tr("Check the League of Legends folder in Settings or try the LCU API.")
                          if connector.canSpectateDirectly() else
                          self.tr("CMD is unavailable on this connection. Select LCU API and try again."))
                info('error', self.tr("Could not start spectator mode"), detail)
                return

        except SummonerNotFound:
            info('error', self.tr("Summoner not found"),
                 self.tr("Please check the summoner's name and retry"))
        except SummonerNotInGame:
            info('error', self.tr("Summoner isn't in game"), "")
        else:
            info('success', self.tr("Spectate successfully"),
                 self.tr("Please wait"), )


class AutoAcceptMatchingCard(DeferredEditorCard):
    def __init__(self, title, content, enableConfigItem: ConfigItem = None,
                 delayConfigItem: ConfigItem = None, parent=None,
                 hideConfigItem: ConfigItem = None):
        super().__init__(Icon.CIRCLEMARK, title, content, parent)

        self.statusLabel = BodyLabel(self)

        # Optional row (Windows): minimize the client again when a found match brings it
        # to the front (app/common/client_focus.py). None = no row
        self.hideConfigItem = hideConfigItem
        self.hideWidget = None
        self.hideSwitch = None
        self.enableConfigItem = enableConfigItem
        self.delayConfigItem = delayConfigItem
        self.addWidget(self.statusLabel)
        self.__setStatusLableText(cfg.get(delayConfigItem), cfg.get(enableConfigItem))

    def _buildEditor(self):
        self.inputWidget = QWidget(self.view)
        self.inputLayout = QHBoxLayout(self.inputWidget)

        self.secondsLabel = QLabel(self.tr("Delay seconds after match made:"))
        self.lineEdit = SettingSpinBox()

        self.switchButtonWidget = QWidget(self.view)
        self.switchButtonLayout = QHBoxLayout(self.switchButtonWidget)

        self.switchButton = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)

        self.__initLayout()
        self.__initWidget()

    def __initLayout(self):
        self.inputLayout.setSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(self.secondsLabel, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(self.lineEdit, alignment=Qt.AlignRight)
        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.switchButtonLayout.setContentsMargins(48, 18, 44, 18)
        self.switchButtonLayout.addWidget(self.switchButton, 0, Qt.AlignRight)
        self.switchButtonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)

        if self.hideConfigItem is not None:
            self.hideWidget = QWidget(self.view)
            hideLayout = QHBoxLayout(self.hideWidget)
            hideLayout.setSpacing(19)
            hideLayout.setContentsMargins(48, 18, 44, 18)
            self.hideLabel = QLabel(self.tr(
                "Minimize the client again when a found match brings it to the front "
                "(it shows for a moment):"))
            self.hideSwitch = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)
            hideLayout.addWidget(self.hideLabel, alignment=Qt.AlignLeft)
            hideLayout.addWidget(self.hideSwitch, alignment=Qt.AlignRight)
            hideLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)
            self.addGroupWidget(self.hideWidget)

        self.addGroupWidget(self.switchButtonWidget)

    def __initWidget(self):
        if self.hideSwitch is not None:
            self.hideSwitch.setChecked(cfg.get(self.hideConfigItem))
            self.hideSwitch.checkedChanged.connect(
                lambda checked: qconfig.set(self.hideConfigItem, checked))

        self.lineEdit.setRange(0, 11)
        self.lineEdit.setValue(cfg.get(self.delayConfigItem))
        self.lineEdit.setSingleStep(1)
        self.lineEdit.setMinimumWidth(250)

        self.switchButton.setChecked(cfg.get(self.enableConfigItem))

        self.lineEdit.valueChanged.connect(self.__onLineEditValueChanged)
        self.switchButton.checkedChanged.connect(
            self.__onSwitchButtonCheckedChanged)

        value, isChecked = self.lineEdit.value(), self.switchButton.isChecked()
        self.__setStatusLableText(value, isChecked)

    def setValue(self, delay: int, isChecked: bool):
        qconfig.set(self.delayConfigItem, delay)
        qconfig.set(self.enableConfigItem, isChecked)

        self.__setStatusLableText(delay, isChecked)

    def __onSwitchButtonCheckedChanged(self, isChecked: bool):
        self.setValue(self.lineEdit.value(), isChecked)

    def __onLineEditValueChanged(self, value):
        self.setValue(value, self.switchButton.isChecked())

    def __setStatusLableText(self, delay, isChecked):
        if isChecked:
            self.statusLabel.setText(self.tr("Enabled, delay: ") + str(delay) +
                                     self.tr(" seconds"))
        else:
            self.statusLabel.setText(self.tr("Disabled"))


class AutoAcceptSwapingCard(DeferredEditorCard):
    def __init__(self, title, content, enableCeilSwapItem: ConfigItem = None,
                 enableChampSwapItem: ConfigItem = None, parent=None):
        super().__init__(Icon.TEXTCHECK, title, content, parent)

        self.statusLabel = BodyLabel(self)
        self.enableCeilSwapItem = enableCeilSwapItem
        self.enableChampSwapItem = enableChampSwapItem
        self.addWidget(self.statusLabel)
        self.__setStatusLableText()

    def _buildEditor(self):
        self.switchButtonWidget = QWidget(self.view)
        self.switchButtonLayout = QGridLayout(self.switchButtonWidget)

        self.label1 = QLabel(self.tr("Enable auto accept cail swap request:"))
        self.label2 = QLabel(
            self.tr("Enable auto accept champion trade request:"))

        self.switchButton1 = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)
        self.switchButton2 = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)

        self.__initLayout()
        self.__initWidget()

    def __initLayout(self):
        self.switchButtonLayout.setVerticalSpacing(19)
        self.switchButtonLayout.addWidget(self.label1, 0, 0, Qt.AlignLeft)
        self.switchButtonLayout.addWidget(
            self.switchButton1, 0, 1, Qt.AlignRight)
        self.switchButtonLayout.addWidget(
            self.label2, 1, 0, Qt.AlignLeft)
        self.switchButtonLayout.addWidget(
            self.switchButton2, 1, 1, Qt.AlignRight)

        self.switchButtonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)
        self.switchButtonLayout.setContentsMargins(48, 24, 44, 28)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.switchButtonWidget)

    def __initWidget(self):
        ceilSwap = cfg.get(cfg.autoAcceptCeilSwap)
        champTrade = cfg.get(cfg.autoAcceptChampTrade)

        self.switchButton1.setChecked(ceilSwap)
        self.switchButton2.setChecked(champTrade)

        self.__setStatusLableText()

        self.switchButton1.checkedChanged.connect(
            self.__onSwichButton1CheckedChanged)
        self.switchButton2.checkedChanged.connect(
            self.__onSwichButton2CheckedChanged)

    def __onSwichButton1CheckedChanged(self, isChecked: bool):
        cfg.set(cfg.autoAcceptCeilSwap, isChecked)
        self.__setStatusLableText()

    def __onSwichButton2CheckedChanged(self, isChecked: bool):
        cfg.set(cfg.autoAcceptChampTrade, isChecked)
        self.__setStatusLableText()

    def __setStatusLableText(self):
        ceilSwap = cfg.get(cfg.autoAcceptCeilSwap)
        champTrade = cfg.get(cfg.autoAcceptChampTrade)

        if any([ceilSwap, champTrade]):
            self.statusLabel.setText(self.tr("Enabled"))
        else:
            self.statusLabel.setText(self.tr("Disabled"))


class DodgeCard(SettingCard):
    def __init__(self, title, content, parent):
        super().__init__(Icon.EXIT, title, content, parent)
        self.pushButton = PushButton(self.tr("Dodge"))
        self.pushButton.setMinimumWidth(100)
        self.pushButton.setEnabled(False)

        self.hBoxLayout.addWidget(self.pushButton)
        self.hBoxLayout.addSpacing(16)

        self.pushButton.clicked.connect(self.__onDodgeButtonClicked)

    @asyncSlot()
    async def __onDodgeButtonClicked(self):
        # connector.dodge is a coroutine. The old code started it in a bare
        # threading.Thread that has no event loop, so the coroutine was created
        # and immediately dropped — the dodge request never fired (silently
        # broken feature). Await it on the qasync loop instead.
        await connector.dodge()


class LockConfigCard(SettingCard):
    def __init__(self, title, content, parent):
        super().__init__(Icon.LOCK, title, content, parent)

        self.switchButton = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)

        self.hBoxLayout.addWidget(self.switchButton)
        self.hBoxLayout.addSpacing(16)

        self.switchButton.checkedChanged.connect(self.__onCheckedChanged)

        # install folder of the connected client, set by loadNowMode
        self.lolFolder = None

    def settingsPath(self):
        """The game's PersistedSettings.json (CN, Riot or macOS layout), or ""."""
        folder = self.lolFolder
        if not folder:
            folders = cfg.get(cfg.lolFolder)
            folder = folders[0] if folders else None

        return platform.game_settings_path(folder)

    def __setCheckedSilently(self, checked: bool):
        self.switchButton.checkedChanged.disconnect(self.__onCheckedChanged)
        self.switchButton.setChecked(checked)
        self.switchButton.checkedChanged.connect(self.__onCheckedChanged)

    def loadNowMode(self, lolFolder=None):
        """Show the file's current state; called each time a client connects.

        `lolFolder` is the connected client's install folder (default: the
        first configured one).
        """
        self.lolFolder = lolFolder or None
        path = self.settingsPath()

        if not path:
            self.__setCheckedSilently(False)
            self.switchButton.setEnabled(False)

            return

        try:
            currentMode = stat.S_IMODE(os.lstat(path).st_mode)
        except OSError:
            self.__setCheckedSilently(False)
            self.switchButton.setEnabled(False)
            return

        self.__setCheckedSilently(currentMode == 0o444)
        self.switchButton.setEnabled(True)

    def __onCheckedChanged(self, isChecked: bool):
        if not self.setConfigFileReadOnlyEnabled(isChecked):
            InfoBar.error(
                title=self.tr("Error"),
                content=self.tr("Failed to set file permissions"),
                orient=Qt.Vertical,
                isClosable=True,
                position=InfoBarPosition.BOTTOM_RIGHT,
                duration=5000,
                parent=self.window(),
            )

            self.__setCheckedSilently(not isChecked)

    def setConfigFileReadOnlyEnabled(self, enable):
        path = self.settingsPath()

        if not path:
            return False

        mode = 0o444 if enable else 0o666
        try:
            os.chmod(path, mode)
            currentMode = stat.S_IMODE(os.lstat(path).st_mode)

            if currentMode != mode:
                return False
        except:
            self.switchButton.setEnabled(False)
            return False

        return True


class BackupNameMessageBox(MessageBoxBase):
    """Asks for the name of a new game settings backup."""

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(self.tr("Back up game settings"), self)
        self.lineEdit = LineEdit(self)
        self.lineEdit.setText(name)
        self.lineEdit.setPlaceholderText(self.tr("Backup name"))
        self.lineEdit.setClearButtonEnabled(True)
        self.lineEdit.setMinimumWidth(320)

        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.lineEdit)
        self.yesButton.setText(self.tr("Save"))
        self.cancelButton.setText(self.tr("Cancel"))

        self.lineEdit.textChanged.connect(
            lambda text: self.yesButton.setEnabled(bool(text.strip())))

    def name(self):
        return self.lineEdit.text().strip()


class GameSettingsBackupRow(QWidget):
    importClicked = Signal(str)
    deleteClicked = Signal(str)

    def __init__(self, backup, label, parent=None):
        super().__init__(parent)
        self.name = backup['name']

        self.hBoxLayout = QHBoxLayout(self)
        self.nameLabel = BodyLabel()
        self.nameText = ElidedText(self.nameLabel, label)
        self.timeLabel = BodyLabel(time.strftime("%Y-%m-%d %H:%M", time.localtime(backup['time'])))
        self.importButton = PushButton(self.tr("Import"))
        self.deleteButton = TransparentToolButton(FluentIcon.DELETE)
        self.deleteButton.setToolTip(self.tr("Delete"))
        self.deleteButton.installEventFilter(
            ToolTipFilter(self.deleteButton, 500, ToolTipPosition.TOP))

        self.hBoxLayout.setContentsMargins(48, 10, 44, 10)
        self.hBoxLayout.addWidget(self.nameLabel, 1)
        self.hBoxLayout.addWidget(self.timeLabel)
        self.hBoxLayout.addSpacing(16)
        self.hBoxLayout.addWidget(self.importButton)
        self.hBoxLayout.addWidget(self.deleteButton)

        self.importButton.clicked.connect(lambda: self.importClicked.emit(self.name))
        self.deleteButton.clicked.connect(lambda: self.deleteClicked.emit(self.name))


class GameSettingsBackupCard(ExpandGroupSettingCard):
    """Backups of the game's PersistedSettings.json (``app/common/game_settings.py``).

    ``settingsPath`` returns the file's path ("" when it is not found): the lock card's
    lookup, so both cards act on the same file."""

    def __init__(self, title, content, settingsPath, parent=None, root=None):
        super().__init__(Icon.COPY, title, content, parent)
        self.settingsPath = settingsPath
        self.root = root  # backups folder's parent; None = the config dir

        self.backupButton = PushButton(self.tr("Back up now"))
        self.backupButton.setMinimumWidth(100)
        self.addWidget(self.backupButton)
        # A translated description can need two lines beside the backup button.
        # Give the label space to wrap and centre the title and description as a pair.
        header = self.card
        header.contentLabel.setWordWrap(True)
        header.hBoxLayout.setStretchFactor(header.vBoxLayout, 4)
        header.hBoxLayout.setAlignment(Qt.Alignment())
        header.vBoxLayout.setAlignment(Qt.Alignment())
        header.vBoxLayout.setAlignment(header.contentLabel, Qt.Alignment())
        header.vBoxLayout.insertStretch(0)
        header.vBoxLayout.addStretch()

        self.emptyWidget = QWidget(self.view)
        emptyLayout = QHBoxLayout(self.emptyWidget)
        emptyLayout.setContentsMargins(48, 14, 44, 14)
        self.emptyLabel = BodyLabel(self.tr(
            "No backups yet. Imports only work while the game is not running; the "
            "settings you had before an import are kept as \"Before last import\"."))
        self.emptyLabel.setWordWrap(True)
        emptyLayout.addWidget(self.emptyLabel)

        self.rows = []
        self.backupButton.clicked.connect(self.__onBackupClicked)
        self.refresh()

    def autoLabel(self):
        return self.tr("Before last import")

    def refresh(self):
        for row in self.rows:
            self.removeGroupWidget(row)
            row.deleteLater()
        self.rows = []
        if self.emptyWidget in self.widgets:
            self.removeGroupWidget(self.emptyWidget)

        backups = game_settings.listBackups(self.root)
        if not backups:
            self.emptyWidget.show()
            self.addGroupWidget(self.emptyWidget)
            return

        self.emptyWidget.hide()
        for backup in backups:
            label = self.autoLabel() if backup['auto'] else backup['name']
            row = GameSettingsBackupRow(backup, label)
            row.importClicked.connect(self.__onImportClicked)
            row.deleteClicked.connect(self.__onDeleteClicked)
            self.rows.append(row)
            self.addGroupWidget(row)

    # dialogs, replaced in the tests
    def askName(self, default):
        box = BackupNameMessageBox(default, self.window())
        return box.name() if box.exec() else None

    def confirm(self, title, content):
        box = MessageBox(title, content, self.window())
        return bool(box.exec())

    def showError(self, title, content):
        InfoBar.error(title=title, content=content, orient=Qt.Vertical, isClosable=True,
                      position=InfoBarPosition.BOTTOM_RIGHT, duration=5000,
                      parent=self.window())

    def showSuccess(self, title, content=""):
        InfoBar.success(title=title, content=content, orient=Qt.Vertical, isClosable=True,
                        position=InfoBarPosition.BOTTOM_RIGHT, duration=3000,
                        parent=self.window())

    def errorText(self, reason):
        return {
            'missing': self.tr("The game's settings file was not found. Set the client "
                               "path in Settings, or start the client once."),
            'invalid': self.tr("This is not a game settings file."),
            'game-running': self.tr("Close the game first: it saves its own settings "
                                    "when it ends."),
            'io': self.tr("The file could not be read or written."),
        }.get(reason, reason)

    def __label(self, name):
        return self.autoLabel() if name == game_settings.AUTO_NAME else name

    def __onBackupClicked(self):
        path = self.settingsPath()
        if not path:
            self.showError(self.tr("Backup failed"), self.errorText('missing'))
            return

        name = self.askName(game_settings.defaultName())
        if not name:
            return

        try:
            try:
                name = game_settings.saveBackup(path, name, self.root)
            except game_settings.GameSettingsError as e:
                if e.reason != 'exists':
                    raise
                if not self.confirm(
                        self.tr("Replace backup?"),
                        self.tr("A backup named \"{0}\" already exists. Replace it?").format(
                            game_settings.cleanName(name))):
                    return
                name = game_settings.saveBackup(path, name, self.root, overwrite=True)
        except game_settings.GameSettingsError as e:
            self.showError(self.tr("Backup failed"), self.errorText(e.reason))
            return

        logger.info("game settings backed up", TAG)
        self.refresh()
        self.setExpand(True)
        self.showSuccess(self.tr("Game settings saved as \"{0}\"").format(name))

    def __onImportClicked(self, name):
        path = self.settingsPath()
        if not path:
            self.showError(self.tr("Import failed"), self.errorText('missing'))
            return

        if not self.confirm(
                self.tr("Import game settings?"),
                self.tr("The game's current settings will be replaced by \"{0}\". They "
                        "are kept as \"{1}\", so this can be undone.").format(
                    self.__label(name), self.autoLabel())):
            return

        try:
            locked = game_settings.importBackup(name, path, self.root)
        except game_settings.GameSettingsError as e:
            self.showError(self.tr("Import failed"), self.errorText(e.reason))
            return

        logger.info(f"game settings imported, locked: {locked}", TAG)
        self.refresh()
        self.showSuccess(
            self.tr("Game settings imported"),
            self.tr("The file stays locked.") if locked else self.tr(
                "Turn on \"Lock config\" to keep them when you switch accounts."))

    def __onDeleteClicked(self, name):
        if not self.confirm(self.tr("Delete backup?"),
                            self.tr("\"{0}\" will be deleted.").format(self.__label(name))):
            return

        try:
            game_settings.deleteBackup(name, self.root)
        except game_settings.GameSettingsError as e:
            self.showError(self.tr("Delete failed"), self.errorText(e.reason))
        self.refresh()


class FriendRequestCard(ExpandGroupSettingCard):
    def __init__(self, title, content=None, parent=None):
        super().__init__(Icon.EYES, title, content, parent)

        self.inputWidget = QWidget(self.view)
        self.inputLayout = QHBoxLayout(self.inputWidget)

        self.summonerNameLabel = QLabel(
            self.tr("Summoners's name you want to send friend request to:"))
        self.lineEdit = LineEdit()

        self.buttonWidget = QWidget(self.view)
        self.buttonLayout = QHBoxLayout(self.buttonWidget)
        self.button = PushButton(self.tr("Send"))

        self.__initLayout()
        self.__initWidget()

    def __initLayout(self):
        self.inputLayout.setSpacing(19)
        self.inputLayout.setAlignment(Qt.AlignTop)
        self.inputLayout.setContentsMargins(48, 18, 44, 18)

        self.inputLayout.addWidget(
            self.summonerNameLabel, alignment=Qt.AlignLeft)
        self.inputLayout.addWidget(self.lineEdit, alignment=Qt.AlignRight)
        self.inputLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.buttonLayout.setContentsMargins(48, 18, 44, 18)
        self.buttonLayout.addWidget(self.button, 0, Qt.AlignRight)
        self.buttonLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.addGroupWidget(self.inputWidget)
        self.addGroupWidget(self.buttonWidget)

    def __initWidget(self):
        self.lineEdit.setPlaceholderText(
            self.tr("Please input summoner's name"))
        self.lineEdit.setMinimumWidth(250)
        self.lineEdit.setClearButtonEnabled(True)

        self.button.setMinimumWidth(100)
        self.button.setEnabled(False)

        self.lineEdit.textChanged.connect(self.__onLineEditTextChanged)
        self.button.clicked.connect(self.__onButtonClicked)

    def __onLineEditTextChanged(self):
        enable = self.lineEdit.text() != ""
        self.button.setEnabled(enable)

    @asyncSlot()
    async def __onButtonClicked(self):
        def info(type, title, content=None):
            f = InfoBar.error if type == 'error' else InfoBar.success

            f(title=title, content=content, orient=Qt.Vertical, isClosable=True,
              position=InfoBarPosition.TOP_RIGHT, duration=5000,
              parent=self.window().auxiliaryFuncInterface)

        try:
            await connector.sendFriendRequest(self.lineEdit.text())
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # the app's own exceptions (app/lol/exceptions.py) subclass BaseException
            logger.warning(
                f"send friend request failed: {type(e).__name__}, status={getattr(e, 'status', None)}", TAG)
            info('error', self.tr("Summoner not found"),
                 self.tr("Please check the summoner's name and retry"))
        else:
            info('success', self.tr("Send friend request successfully"))


class AutoSelectChampionCard(DeferredEditorCard):
    def __init__(self, title, content=None,
                 enableConfigItem: ConfigItem = None,
                 championsConfigItem: ConfigItem = None,
                 topChampionsConfigItem: ConfigItem = None,
                 jugChampionsConfigItem: ConfigItem = None,
                 midChampionsConfigItem: ConfigItem = None,
                 botChampionsConfigItem: ConfigItem = None,
                 supChampionsConfigItem: ConfigItem = None,
                 enableTimeoutCompleteCfgItem: ConfigItem = None,
                 parent=None):
        super().__init__(Icon.CHECK, title, content, parent)

        self.champions = {}

        self.enableConfigItem = enableConfigItem
        self.defaultChampionsConfigItem = championsConfigItem
        self.topChampionsConfigItem = topChampionsConfigItem
        self.jugChampionsConfigItem = jugChampionsConfigItem
        self.midChampionsConfigItem = midChampionsConfigItem
        self.botChampionsConfigItem = botChampionsConfigItem
        self.supChampionsConfigItem = supChampionsConfigItem
        self.enableTimeoutCompleteCfgItem = enableTimeoutCompleteCfgItem

        self.statusLabel = BodyLabel()
        self.addWidget(self.statusLabel)
        checked = qconfig.get(self.enableConfigItem)
        self.statusLabel.setText(self.tr("Enabled") if checked else self.tr("Disabled"))

    def _buildEditor(self):
        self.defaultCfgWidget = QWidget(self.view)
        self.defaultCfgLayout = QGridLayout(self.defaultCfgWidget)
        self.defaultHintLabel = QLabel(self.tr("Default Configurations"))
        self.helpLayout = QHBoxLayout()
        self.helpButotn = TransparentToolButton(Icon.QUESTION_CIRCLE)

        self.defaultLabel = QLabel(self.tr("Default champions: "))
        self.defaultChampions = ChampionsCard()
        self.defaultSelectButton = PushButton(self.tr("Choose"))

        self.rankCfgWidget = QWidget(self.view)
        self.rankCfgLayout = QGridLayout(self.rankCfgWidget)
        self.rankLabel = QLabel(self.tr("Rank Configurations"))

        self.topLabel = QLabel(self.tr("Top: "))
        self.jugLabel = QLabel(self.tr("Juggle: "))
        self.midLabel = QLabel(self.tr("Mid: "))
        self.botLabel = QLabel(self.tr("Bottom: "))
        self.supLabel = QLabel(self.tr("Support: "))
        self.topChampions = ChampionsCard()
        self.jugChampions = ChampionsCard()
        self.midChampions = ChampionsCard()
        self.botChampions = ChampionsCard()
        self.supChampions = ChampionsCard()
        self.topSelectButton = PushButton(self.tr("Choose"))
        self.jugSelectButton = PushButton(self.tr("Choose"))
        self.midSelectButton = PushButton(self.tr("Choose"))
        self.botSelectButton = PushButton(self.tr("Choose"))
        self.supSelectButton = PushButton(self.tr("Choose"))

        self.buttonsWidget = QWidget(self.view)
        self.buttonsLayout = QGridLayout(self.buttonsWidget)
        self.enableLabel = QLabel(self.tr("Enable:"))
        self.enableSwitchButton = SwitchButton(
            indicatorPos=IndicatorPosition.RIGHT)
        self.enableTimeoutCompleteLabel = QLabel(
            self.tr("Completed before timeout:"))
        self.enableTimeoutSwtichButton = SwitchButton(
            indicatorPos=IndicatorPosition.RIGHT)
        self.resetButton = PushButton(self.tr("Reset"))

        self.__initWidget()
        self.__initLayout()
        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            card = getattr(self, f"{ty}Champions")
            card.clearRequested.connect(lambda t=ty: self.__onChampionsChanged([], t))
        self._refreshChampions()

    def __initWidget(self):
        self.defaultHintLabel.setStyleSheet("font: bold")
        self.rankLabel.setStyleSheet("font: bold")

        self.helpButotn.setFixedSize(QSize(26, 26))
        self.helpButotn.setIconSize(QSize(16, 16))

        self.helpButotn.setToolTip(self.tr(
            "Default settings must be set.\n\nIf champions set by lane are not available, default settings will be used."))
        self.helpButotn.installEventFilter(ToolTipFilter(
            self.helpButotn, 0, ToolTipPosition.RIGHT))

        # 逻辑是，必须要设置默认，才能设置具体分路和启动功能
        selected = qconfig.get(self.defaultChampionsConfigItem) != []
        checked = qconfig.get(self.enableConfigItem)
        timeoutChecked = qconfig.get(self.enableTimeoutCompleteCfgItem)

        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            button: PushButton = getattr(self, f"{ty}SelectButton")
            button.setMinimumWidth(100)
            button.clicked.connect(lambda _, t=ty: self.__onButtonClicked(t))

            if ty != 'default':
                button.setEnabled(selected)

        self.enableSwitchButton.checkedChanged.connect(
            self.__onEnableSelectChanged)
        self.enableSwitchButton.setEnabled(selected)
        self.enableSwitchButton.setChecked(checked)

        self.enableTimeoutSwtichButton.checkedChanged.connect(
            self.__onEnableTimeoutCompleteChanged)
        self.enableTimeoutSwtichButton.setEnabled(checked)
        self.enableTimeoutSwtichButton.setChecked(timeoutChecked)

        self.resetButton.clicked.connect(self.__onResetButtonClicked)
        self.resetButton.setMinimumWidth(100)

        self.__updateStatusLabel()

    def __initLayout(self):
        self.defaultCfgLayout.setVerticalSpacing(19)
        self.defaultCfgLayout.setContentsMargins(48, 18, 44, 18)
        self.defaultCfgLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.helpLayout.setContentsMargins(0, 0, 0, 0)
        self.helpLayout.setSpacing(10)
        self.helpLayout.addWidget(self.defaultHintLabel)
        self.helpLayout.addWidget(self.helpButotn)

        self.defaultCfgLayout.addLayout(
            self.helpLayout, 0, 0, Qt.AlignLeft)

        self.defaultCfgLayout.addWidget(
            self.defaultLabel, 1, 0, Qt.AlignLeft)
        self.defaultCfgLayout.addWidget(
            self.defaultChampions, 1, 1, Qt.AlignHCenter)
        self.defaultCfgLayout.addWidget(
            self.defaultSelectButton, 1, 2, Qt.AlignRight)

        self.rankCfgLayout.setVerticalSpacing(19)
        self.rankCfgLayout.setContentsMargins(48, 18, 44, 18)
        self.rankCfgLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.rankCfgLayout.addWidget(self.rankLabel, 0, 0, Qt.AlignLeft)

        for i, ty in enumerate(['top', 'jug', 'mid', 'bot', 'sup']):
            label = getattr(self, f"{ty}Label")
            champions = getattr(self, f"{ty}Champions")
            button = getattr(self, f"{ty}SelectButton")

            self.rankCfgLayout.addWidget(label, i + 1, 0, Qt.AlignLeft)
            self.rankCfgLayout.addWidget(champions, i + 1, 1, Qt.AlignHCenter)
            self.rankCfgLayout.addWidget(button, i + 1, 2, Qt.AlignRight)

        self.buttonsLayout.setVerticalSpacing(19)
        self.buttonsLayout.setContentsMargins(48, 18, 44, 18)
        self.buttonsLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.buttonsLayout.addWidget(
            self.enableLabel, 0, 0, Qt.AlignLeft)
        self.buttonsLayout.addWidget(
            self.enableSwitchButton, 0, 1, Qt.AlignRight)
        self.buttonsLayout.addWidget(
            self.enableTimeoutCompleteLabel, 1, 0, Qt.AlignLeft)
        self.buttonsLayout.addWidget(
            self.enableTimeoutSwtichButton, 1, 1, Qt.AlignRight)
        self.buttonsLayout.addWidget(
            self.resetButton, 2, 1, Qt.AlignRight)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)

        self.addGroupWidget(self.defaultCfgWidget)
        self.addGroupWidget(self.rankCfgWidget)
        self.addGroupWidget(self.buttonsWidget)

    async def initChampionList(self, champions: dict = None):
        if champions:
            self.champions = champions
        else:
            self.champions = {
                i: [name, await connector.getChampionIcon(i)]
                for i, name in connector.manager.getChampions().items()
                if i != -1
            }

        # Preserve migration of older, string-based settings even if the editor stays closed.
        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            configItem = getattr(self, f"{ty}ChampionsConfigItem")
            selected = qconfig.get(configItem)
            if not (type(selected) is list and all(type(s) is int for s in selected)):
                qconfig.set(configItem, [])
        if self.editorBuilt:
            self._refreshChampions()
        return self.champions

    def _refreshChampions(self):
        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            card = getattr(self, f"{ty}Champions")
            selected = qconfig.get(getattr(self, f"{ty}ChampionsConfigItem"))
            if isinstance(selected, list):
                card.updateChampions([self.champions[i][1] for i in selected
                                      if isinstance(i, int) and i in self.champions])

    def __onButtonClicked(self, type: str):
        configItem: ConfigItem = getattr(self, f"{type}ChampionsConfigItem")
        selected = qconfig.get(configItem)

        box = MultiChampionSelectMsgBox(
            self.champions, selected, self.window())
        box.completed.connect(
            lambda champions, t=type: self.__onChampionsChanged(champions, t))
        box.exec()

    def __onChampionsChanged(self, champions: list, type: str):
        configItem = getattr(self, f"{type}ChampionsConfigItem")
        qconfig.set(configItem, champions)

        card: ChampionsCard = getattr(self, f"{type}Champions")
        card.updateChampions(
            [self.champions[id][1] for id in champions])

        if type != 'default':
            return

        if len(champions) == 0:
            self.enableSwitchButton.setChecked(False)
            self.enableSwitchButton.setEnabled(False)
            self.enableTimeoutSwtichButton.setChecked(False)
            self.enableTimeoutSwtichButton.setEnabled(False)
            buttonEnable = False
        else:
            self.enableSwitchButton.setEnabled(True)
            buttonEnable = True

        for ty in ['top', 'jug', 'mid', 'bot', 'sup']:
            button: PushButton = getattr(self, f"{ty}SelectButton")
            button.setEnabled(buttonEnable)

    def __onEnableSelectChanged(self, checked):
        qconfig.set(self.enableConfigItem, checked)

        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            button: PushButton = getattr(self, f"{ty}SelectButton")
            button.setEnabled(not checked)

        self.enableTimeoutSwtichButton.setEnabled(checked)

        if not checked:
            self.enableTimeoutSwtichButton.setChecked(False)

        self.__updateStatusLabel()

    def __onEnableTimeoutCompleteChanged(self, checked):
        qconfig.set(self.enableTimeoutCompleteCfgItem, checked)

    def __updateStatusLabel(self):
        checked = self.enableSwitchButton.isChecked()

        text = self.tr("Enabled") if checked else self.tr("Disabled")
        self.statusLabel.setText(text)

    def __onResetButtonClicked(self):
        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            self.__onChampionsChanged([], ty)


class AutoBanChampionCard(DeferredEditorCard):
    def __init__(self, title, content=None,
                 enableConfigItem: ConfigItem = None,
                 championsConfigItem: ConfigItem = None,
                 topChampionsConfigItem: ConfigItem = None,
                 jugChampionsConfigItem: ConfigItem = None,
                 midChampionsConfigItem: ConfigItem = None,
                 botChampionsConfigItem: ConfigItem = None,
                 supChampionsConfigItem: ConfigItem = None,
                 friendlyConfigItem: ConfigItem = None,
                 delayTimeConfigItem: ConfigItem = None,
                 emptyBanConfigItem: ConfigItem = None, parent=None):
        super().__init__(Icon.SQUARECROSS, title, content, parent)

        self.champions = {}

        self.enableConfigItem = enableConfigItem
        self.defaultChampionsConfigItem = championsConfigItem
        self.topChampionsConfigItem = topChampionsConfigItem
        self.jugChampionsConfigItem = jugChampionsConfigItem
        self.midChampionsConfigItem = midChampionsConfigItem
        self.botChampionsConfigItem = botChampionsConfigItem
        self.supChampionsConfigItem = supChampionsConfigItem

        self.friendlyConfigItem = friendlyConfigItem
        self.delayTimeConfigItem = delayTimeConfigItem
        self.emptyBanConfigItem = emptyBanConfigItem

        self.statusLabel = BodyLabel()
        self.addWidget(self.statusLabel)
        checked = qconfig.get(self.enableConfigItem) or qconfig.get(self.emptyBanConfigItem)
        self.statusLabel.setText(self.tr("Enabled") if checked else self.tr("Disabled"))

    def _buildEditor(self):
        self.defaultCfgWidget = QWidget(self.view)
        self.defaultCfgLayout = QGridLayout(self.defaultCfgWidget)
        self.defaultHintLabel = QLabel(self.tr("Default Configurations"))
        self.helpLayout = QHBoxLayout()
        self.helpButotn = TransparentToolButton(Icon.QUESTION_CIRCLE)

        self.defaultLabel = QLabel(self.tr("Default champions: "))
        self.defaultChampions = ChampionsCard()
        self.defaultSelectButton = PushButton(self.tr("Choose"))

        self.rankCfgWidget = QWidget(self.view)
        self.rankCfgLayout = QGridLayout(self.rankCfgWidget)
        self.rankLabel = QLabel(self.tr("Rank Configurations"))

        self.topLabel = QLabel(self.tr("Top: "))
        self.jugLabel = QLabel(self.tr("Juggle: "))
        self.midLabel = QLabel(self.tr("Mid: "))
        self.botLabel = QLabel(self.tr("Bottom: "))
        self.supLabel = QLabel(self.tr("Support: "))
        self.topChampions = ChampionsCard()
        self.jugChampions = ChampionsCard()
        self.midChampions = ChampionsCard()
        self.botChampions = ChampionsCard()
        self.supChampions = ChampionsCard()
        self.topSelectButton = PushButton(self.tr("Choose"))
        self.jugSelectButton = PushButton(self.tr("Choose"))
        self.midSelectButton = PushButton(self.tr("Choose"))
        self.botSelectButton = PushButton(self.tr("Choose"))
        self.supSelectButton = PushButton(self.tr("Choose"))

        self.buttonsCfgWidget = QWidget(self.view)
        self.buttonsCfgLayout = QGridLayout(self.buttonsCfgWidget)
        self.delayLabel = QLabel(self.tr("Ban after a delay of seconds:"))
        self.delaySpinBox = SettingSpinBox()
        self.enableLabel = QLabel(self.tr("Enable:"))
        self.enableSwitchButton = SwitchButton(
            indicatorPos=IndicatorPosition.RIGHT)
        self.friendlyLabel = QLabel(
            self.tr("Prevent banning champions picked by teammates:"))
        self.friendlySwitchButton = SwitchButton(
            indicatorPos=IndicatorPosition.RIGHT)
        self.emptyBanLabel = QLabel(
            self.tr("Empty ban (ban no champion):"))
        self.emptyBanSwitchButton = SwitchButton(
            indicatorPos=IndicatorPosition.RIGHT)

        self.resetButton = PushButton(self.tr("Reset"))

        self.__initWidget()
        self.__initLayout()
        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            card = getattr(self, f"{ty}Champions")
            card.clearRequested.connect(lambda t=ty: self.__onChampionsChanged([], t))
        self._refreshChampions()

    def __initWidget(self):
        self.defaultHintLabel.setStyleSheet("font: bold")
        self.rankLabel.setStyleSheet("font: bold")

        haveDefault = qconfig.get(self.defaultChampionsConfigItem) != []
        enabled = qconfig.get(self.enableConfigItem)
        delayTime = qconfig.get(self.delayTimeConfigItem)
        friendlyEnabled = qconfig.get(self.friendlyConfigItem)

        self.helpButotn.setFixedSize(QSize(26, 26))
        self.helpButotn.setIconSize(QSize(16, 16))

        self.helpButotn.setToolTip(self.tr(
            "Default settings must be set.\n\nIf champions set by lane are not available, default settings will be used."))
        self.helpButotn.installEventFilter(ToolTipFilter(
            self.helpButotn, 0, ToolTipPosition.RIGHT))

        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            button: PushButton = getattr(self, f"{ty}SelectButton")
            button.setMinimumWidth(100)
            button.clicked.connect(lambda _, t=ty: self.__onButtonClicked(t))

            if ty != 'default':
                button.setEnabled(haveDefault)

        self.enableSwitchButton.checkedChanged.connect(
            self.__onEnableSwitchButtonClicked)
        self.delaySpinBox.valueChanged.connect(
            self.__onDelaySpinBoxValueChanged)
        self.friendlySwitchButton.checkedChanged.connect(
            self.__onFriendlySwitchButtonClicked)
        self.emptyBanSwitchButton.checkedChanged.connect(
            self.__onEmptyBanSwitchButtonClicked)
        self.resetButton.clicked.connect(self.__onResetButtonClicked)

        self.delaySpinBox.setMinimumWidth(250)
        self.delaySpinBox.setSingleStep(1)
        self.delaySpinBox.setRange(0, 25)
        self.delaySpinBox.setEnabled(haveDefault and not enabled)
        self.delaySpinBox.setValue(delayTime)
        self.enableSwitchButton.setEnabled(haveDefault)
        self.enableSwitchButton.setChecked(enabled)
        self.friendlySwitchButton.setEnabled(enabled)
        self.friendlySwitchButton.setChecked(friendlyEnabled)
        self.emptyBanSwitchButton.setChecked(qconfig.get(self.emptyBanConfigItem))
        self.resetButton.setMinimumWidth(100)

        self.__updateStatusLabel()
        self.__fixStyleSheetOfSpinBox()

    def __initLayout(self):
        self.defaultCfgLayout.setVerticalSpacing(19)
        self.defaultCfgLayout.setContentsMargins(48, 18, 44, 18)
        self.defaultCfgLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.helpLayout.setContentsMargins(0, 0, 0, 0)
        self.helpLayout.setSpacing(10)
        self.helpLayout.addWidget(self.defaultHintLabel)
        self.helpLayout.addWidget(self.helpButotn)

        self.defaultCfgLayout.addLayout(
            self.helpLayout, 0, 0, Qt.AlignLeft)

        self.defaultCfgLayout.addWidget(
            self.defaultLabel, 1, 0, Qt.AlignLeft)
        self.defaultCfgLayout.addWidget(
            self.defaultChampions, 1, 1, Qt.AlignHCenter)
        self.defaultCfgLayout.addWidget(
            self.defaultSelectButton, 1, 2, Qt.AlignRight)

        self.rankCfgLayout.setVerticalSpacing(19)
        self.rankCfgLayout.setContentsMargins(48, 18, 44, 18)
        self.rankCfgLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.rankCfgLayout.addWidget(self.rankLabel, 0, 0, Qt.AlignLeft)

        for i, ty in enumerate(['top', 'jug', 'mid', 'bot', 'sup']):
            label = getattr(self, f"{ty}Label")
            champions = getattr(self, f"{ty}Champions")
            button = getattr(self, f"{ty}SelectButton")

            self.rankCfgLayout.addWidget(label, i + 1, 0, Qt.AlignLeft)
            self.rankCfgLayout.addWidget(champions, i + 1, 1, Qt.AlignHCenter)
            self.rankCfgLayout.addWidget(button, i + 1, 2, Qt.AlignRight)

        self.buttonsCfgLayout.setVerticalSpacing(19)
        self.buttonsCfgLayout.setContentsMargins(48, 18, 44, 18)
        self.buttonsCfgLayout.setSizeConstraint(QHBoxLayout.SetMinimumSize)

        self.buttonsCfgLayout.addWidget(
            self.delayLabel, 0, 0, Qt.AlignLeft)
        self.buttonsCfgLayout.addWidget(
            self.delaySpinBox, 0, 1, Qt.AlignRight)
        self.buttonsCfgLayout.addWidget(
            self.enableLabel, 1, 0, Qt.AlignLeft)
        self.buttonsCfgLayout.addWidget(
            self.enableSwitchButton, 1, 1, Qt.AlignRight)
        self.buttonsCfgLayout.addWidget(
            self.friendlyLabel, 2, 0, Qt.AlignLeft)
        self.buttonsCfgLayout.addWidget(
            self.friendlySwitchButton, 2, 1, Qt.AlignRight)
        self.buttonsCfgLayout.addWidget(
            self.emptyBanLabel, 3, 0, Qt.AlignLeft)
        self.buttonsCfgLayout.addWidget(
            self.emptyBanSwitchButton, 3, 1, Qt.AlignRight)
        self.buttonsCfgLayout.addWidget(
            self.resetButton, 4, 1, Qt.AlignRight)

        self.viewLayout.setSpacing(0)
        self.viewLayout.setContentsMargins(0, 0, 0, 0)

        self.addGroupWidget(self.defaultCfgWidget)
        self.addGroupWidget(self.rankCfgWidget)
        self.addGroupWidget(self.buttonsCfgWidget)

    async def initChampionList(self, champions: dict = None):
        if champions:
            self.champions = champions
        else:
            self.champions = {
                i: [name, await connector.getChampionIcon(i)]
                for i, name in connector.manager.getChampions().items()
                if i != -1
            }

        # Preserve migration of older, string-based settings even if the editor stays closed.
        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            configItem = getattr(self, f"{ty}ChampionsConfigItem")
            selected = qconfig.get(configItem)
            if not (type(selected) is list and all(type(s) is int for s in selected)):
                qconfig.set(configItem, [])
        if self.editorBuilt:
            self._refreshChampions()
        return self.champions

    def _refreshChampions(self):
        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            card = getattr(self, f"{ty}Champions")
            selected = qconfig.get(getattr(self, f"{ty}ChampionsConfigItem"))
            if isinstance(selected, list):
                card.updateChampions([self.champions[i][1] for i in selected
                                      if isinstance(i, int) and i in self.champions])

    def __onButtonClicked(self, type: str):
        configItem: ConfigItem = getattr(self, f"{type}ChampionsConfigItem")
        selected = qconfig.get(configItem)

        box = MultiChampionSelectMsgBox(
            self.champions, selected, self.window())
        box.completed.connect(
            lambda champions, t=type: self.__onChampionsChanged(champions, t))
        box.exec()

    def __onChampionsChanged(self, champions: list, type: str):
        configItem = getattr(self, f"{type}ChampionsConfigItem")
        qconfig.set(configItem, champions)

        card: ChampionsCard = getattr(self, f"{type}Champions")
        card.updateChampions(
            [self.champions[id][1] for id in champions])

        if type != 'default':
            return

        if len(champions) == 0:
            self.enableSwitchButton.setChecked(False)
            self.enableSwitchButton.setEnabled(False)
            self.friendlySwitchButton.setChecked(False)
            self.friendlySwitchButton.setEnabled(False)
            self.delaySpinBox.setEnabled(False)
            buttonEnable = False
        else:
            self.enableSwitchButton.setEnabled(True)
            self.delaySpinBox.setEnabled(True)
            buttonEnable = True

        for ty in ['top', 'jug', 'mid', 'bot', 'sup']:
            button: PushButton = getattr(self, f"{ty}SelectButton")
            button.setEnabled(buttonEnable)

    def __onEnableSwitchButtonClicked(self, checked):
        qconfig.set(self.enableConfigItem, checked)

        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            button: PushButton = getattr(self, f"{ty}SelectButton")
            button.setEnabled(not checked)

        self.friendlySwitchButton.setEnabled(checked)
        self.delaySpinBox.setEnabled(not checked)

        if not checked:
            self.friendlySwitchButton.setChecked(False)

        self.__updateStatusLabel()

    def __onDelaySpinBoxValueChanged(self, value):
        qconfig.set(self.delayTimeConfigItem, value)

    def __onFriendlySwitchButtonClicked(self, checked):
        qconfig.set(self.friendlyConfigItem, checked)

    def __onEmptyBanSwitchButtonClicked(self, checked):
        qconfig.set(self.emptyBanConfigItem, checked)
        self.__updateStatusLabel()

    def __onResetButtonClicked(self):
        for ty in ['default', 'top', 'jug', 'mid', 'bot', 'sup']:
            self.__onChampionsChanged([], ty)

        self.delaySpinBox.setValue(0)

    def __updateStatusLabel(self):
        # 空 ban 是独立功能：即便按英雄自动 ban 关闭，开启空 ban 时仍会在轮到自己时
        # 跳过禁用。后端判定为 (not isAutoBan and not isEmptyBan) 才算关闭，
        # 故状态标签也需同时考虑两个开关，避免“已开空 ban 却显示 Disabled”。
        checked = (self.enableSwitchButton.isChecked()
                   or self.emptyBanSwitchButton.isChecked())

        text = self.tr("Enabled") if checked else self.tr("Disabled")
        self.statusLabel.setText(text)

    def __fixStyleSheetOfSpinBox(self):
        # 这玩意在深色 + Enabled 为 False 的时候看起来怪怪的，手动改一下
        light = """
            SpinBox:disabled {
                color: rgba(0, 0, 0, 150);
                background-color: rgba(249, 249, 249, 0.3);
                border: 1px solid rgba(0, 0, 0, 13);
                border-bottom: 1px solid rgba(0, 0, 0, 13);
            }
        """

        dark = """
            SpinBox:disabled {    
                color: rgba(255, 255, 255, 150);
                background-color: rgba(255, 255, 255, 0.0419);
                border: 1px solid rgba(255, 255, 255, 0.0698);
            }
        """

        setCustomStyleSheet(self.delaySpinBox, light, dark)


class ChampionsCard(QFrame):
    clearRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(2, 0, 4, 0)
        self.hBoxLayout.setAlignment(Qt.AlignCenter)

        self.iconLayout = QHBoxLayout()
        self.iconLayout.setContentsMargins(6, 6, 0, 6)
        self.clearButton = TransparentToolButton(FluentIcon.CLOSE)
        self.clearButton.setFixedSize(28, 28)
        self.clearButton.setIconSize(QSize(15, 15))
        self.clearButton.setVisible(False)
        self.clearButton.clicked.connect(self.clearRequested)

        self.hBoxLayout.addLayout(self.iconLayout)
        self.hBoxLayout.addItem(QSpacerItem(
            0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed))
        self.hBoxLayout.addWidget(self.clearButton, alignment=Qt.AlignVCenter)

        self.setFixedWidth(250)
        self.setFixedHeight(42)

    def updateChampions(self, champions):
        self.clear()

        for icon in champions:
            icon = RoundIcon(icon, 28, 2, 2)
            self.iconLayout.addWidget(icon, alignment=Qt.AlignVCenter)

    def clear(self):
        while self.iconLayout.count():
            item = self.iconLayout.takeAt(0)
            if item is not None and item.widget():
                item.widget().deleteLater()

    def enterEvent(self, a0: QEvent) -> None:
        self.clearButton.setVisible(True)
        return super().enterEvent(a0)

    def leaveEvent(self, a0: QEvent) -> None:
        self.clearButton.setVisible(False)
        return super().leaveEvent(a0)
