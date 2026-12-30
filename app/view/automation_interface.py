
from PySide6.QtCore import Qt, Signal, QEvent, QSize
from PySide6.QtWidgets import (QWidget, QLabel, QHBoxLayout, QGridLayout,
                             QFrame, QSpacerItem, QSizePolicy)

from app.common import platform
from app.common.config import cfg
from app.common.icons import Icon
from app.common.qfluentwidgets import (SwitchSettingCard, PlainTextEdit, PushButton,
                                       setCustomStyleSheet, ComboBox, SwitchButton, ConfigItem,
                                       qconfig, IndicatorPosition, TransparentToolButton,
                                       FluentIcon, ToolTipFilter, ToolTipPosition, BodyLabel)
from app.components.card_page import CardPage
from app.components.champion_icon_widget import RoundIcon
from app.components.message_box import MultiChampionSelectMsgBox
from app.components.setting_cards import DeferredEditorCard, SettingSpinBox
from app.lol.aram_bench import championPreferences
from app.lol.batch import fetchIndexed
from app.lol.connector import connector


class AutomationInterface(CardPage):
    """What Seraphine does by itself around a game."""

    def __init__(self, parent=None):
        super().__init__(self.tr("Automation"), parent)

    def _build(self):
        self.autoAcceptMatchingCard = AutoAcceptMatchingCard(
            self.tr("Auto accept"),
            self.tr(
                "Accept a match after the delay you choose"),
            cfg.enableAutoAcceptMatching, cfg.autoAcceptMatchingDelay, self,
            hideConfigItem=cfg.hideClientOnReadyCheck if platform.IS_WINDOWS else None)
        self.autoAcceptSwapingCard = AutoAcceptSwapingCard(
            self.tr("Auto accept swaps"),
            self.tr(
                "Accept pick order swaps or champion trades during champion select"),
            cfg.autoAcceptCeilSwap, cfg.autoAcceptChampTrade, self)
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
            cfg.enableAutoSelectTimeoutCompleted, self)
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
            cfg.enableEmptyBan, self)
        self.aramTeamSideCard = AramTeamSideCard(self)
        self.aramBenchSwapCard = AramBenchSwapCard(self)
        self.pickGroup = self.addGroup(
            self.tr("Ready check and champion select"),
            self.autoAcceptMatchingCard, self.autoAcceptSwapingCard, self.autoSelectChampionCard,
            self.autoBanChampionsCard, self.aramBenchSwapCard, self.aramTeamSideCard)

        self.autoMatchmakingCard = AutoMatchmakingCard(self)
        self.autoReconnectCard = SwitchSettingCard(
            Icon.CONNECTION,
            self.tr("Auto reconnect"),
            self.tr("Automatically reconnect when disconnected"),
            cfg.enableAutoReconnect)
        self.autoHonorCard = SwitchSettingCard(
            Icon.TROPHY, self.tr("Auto honor"),
            self.tr("Use all honor votes after a match, prioritizing your party"),
            cfg.autoHonor)
        self.autoPlayAgainCard = SwitchSettingCard(
            Icon.ARROWREPEAT, self.tr("Auto play again"),
            self.tr("Return to the lobby after a match. Honor voting may require auto honor."),
            cfg.autoPlayAgain)
        self.gameGroup = self.addGroup(
            self.tr("Matchmaking and post-game"),
            self.autoMatchmakingCard, self.autoReconnectCard, self.autoHonorCard, self.autoPlayAgainCard)

        self.autoReplyCard = AutoReplyCard(self)
        self.chatGroup = self.addGroup(self.tr("Chat"), self.autoReplyCard)

    async def initChampionList(self):
        self.build()  # the two cards also repair champion lists saved by old versions
        names = connector.manager.getChampions()
        icons, = await fetchIndexed((connector.getChampionIcon, (i for i in names if i != -1)))
        champions = {i: [names[i], icon] for i, icon in icons.items()}
        await self.autoSelectChampionCard.initChampionList(champions)
        await self.autoBanChampionsCard.initChampionList(champions)
        self.aramBenchSwapCard.setChampions(champions)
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


class AramBenchSwapCard(AutomationCard):
    def __init__(self, parent):
        super().__init__(Icon.ARROWREPEAT, self.tr("Auto swap from the ARAM bench"),
                         self.tr("Swap only for a higher-priority champion after your first pick"),
                         cfg.enableAramBenchSwap, parent)
        self.champions = {}
        cfg.aramBenchChampions.valueChanged.connect(self._refresh)
        self._refresh()

    def _buildEditor(self):
        self.preferences = ChampionsCard()
        self.choose = PushButton(self.tr("Choose champions"))
        self.choose.clicked.connect(self._choose)
        self.preferences.clearRequested.connect(self._savePreferences)
        controls = QWidget(self.view)
        layout = QHBoxLayout(controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.preferences)
        layout.addWidget(self.choose)
        label = self.tr("Highest priority first. Drag to reorder in the champion picker.")
        row = self.addGroup(Icon.PERSON, self.tr("Preferred champions"), label, controls)
        row.contentLabel.setWordWrap(True)
        row.contentLabel.setFixedWidth(190)
        row.contentLabel.ensurePolished()
        row.contentLabel.setMinimumHeight(row.contentLabel.heightForWidth(190))
        row.setMinimumHeight(row.sizeHint().height())
        self.delay = SettingSpinBox()
        self.delay.setRange(*cfg.aramBenchSwapDelay.range)
        self.delay.setValue(cfg.get(cfg.aramBenchSwapDelay))
        self.delay.setMinimumWidth(150)
        self.delay.valueChanged.connect(lambda seconds: cfg.set(cfg.aramBenchSwapDelay, seconds))
        cfg.aramBenchSwapDelay.valueChanged.connect(self.delay.setValue)
        self.addGroup(FluentIcon.STOP_WATCH, self.tr("Bench swap delay (seconds)"), "", self.delay)
        self._refreshEditor()

    def setChampions(self, champions):
        self.champions = champions
        self._refresh()

    def _refresh(self, *_):
        self.switchButton.setEnabled(bool(championPreferences(cfg.get(cfg.aramBenchChampions))))
        if self.editorBuilt:
            self._refreshEditor()

    def _refreshEditor(self):
        ids = [champion for champion in championPreferences(cfg.get(cfg.aramBenchChampions))
               if champion in self.champions]
        self.preferences.updateChampions([self.champions[champion][1] for champion in ids])
        names = " → ".join(self.champions[champion][0] for champion in ids) if ids else ""
        self.preferences.setToolTip(names)
        self.preferences.setAccessibleName(self.tr("Preferred champions") + (" — " + names if names else ""))
        self.choose.setEnabled(bool(self.champions))

    def _choose(self):
        selected = [champion for champion in championPreferences(cfg.get(cfg.aramBenchChampions))
                    if champion in self.champions]
        picker = MultiChampionSelectMsgBox(self.champions, selected, self.window())
        picker.completed.connect(self._savePreferences)
        picker.exec()

    def _savePreferences(self, champions=None):
        ordered = list(championPreferences(champions))
        if not ordered:
            cfg.set(cfg.enableAramBenchSwap, False)
        cfg.set(cfg.aramBenchChampions, ordered)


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
