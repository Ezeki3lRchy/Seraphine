"""Local OBS recording preferences and connection status."""
import asyncio
from html import escape
from pathlib import Path

from PySide6.QtCore import QDir, Qt, Signal
from PySide6.QtWidgets import QFileDialog, QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from app.common import platform
from app.common.config import cfg
from app.common.logger import logger
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, CheckBox, ExpandGroupSettingCard,
                                       FluentIcon, InfoBar, InfoBarIcon, InfoBarPosition, LineEdit,
                                       MessageBoxBase, PrimaryPushButton, PushButton, SmoothScrollArea, SubtitleLabel,
                                       TitleLabel)
from app.common.signals import signalBus
from app.components.setting_cards import SettingSpinBox
from app.lol import obs_setup
from app.view.review_widgets import tool


class ObsPage(QWidget):
    """The OBS card on a page of the media library. The card is there from the start: it also shows
    the messages about a recording while another page is open."""
    goBack = Signal()

    def __init__(self, launcher=None):
        super().__init__()
        self.card = ObsSettingsCard()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        header = QHBoxLayout()
        self.back = tool(FluentIcon.LEFT_ARROW, self.tr("Back to library"), self.goBack.emit)
        header.addWidget(self.back)
        header.addWidget(TitleLabel(self.tr("OBS settings")), 1)
        if launcher is not None:
            if platform.IS_WINDOWS:
                self.chooseProgram = PushButton(FluentIcon.FOLDER, self.tr("Choose OBS program"))
                self.chooseProgram.clicked.connect(launcher.choose)
                launcher.enabledChanged.connect(self.chooseProgram.setEnabled)
                header.addWidget(self.chooseProgram)
            self.start = PrimaryPushButton(FluentIcon.VIDEO, launcher.text())
            self.start.clicked.connect(launcher.trigger)
            launcher.enabledChanged.connect(self.start.setEnabled)
            header.addWidget(self.start)
            self.startViaSteam = PushButton(FluentIcon.GAME, launcher.viaSteam.text())
            self.startViaSteam.clicked.connect(launcher.viaSteam.trigger)
            launcher.viaSteam.enabledChanged.connect(self.startViaSteam.setEnabled)
            header.addWidget(self.startViaSteam)
        layout.addLayout(header)

        area = SmoothScrollArea()
        area.setStyleSheet("QScrollArea, #obsView {border: none; background: transparent}")
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("obsView")
        cards = QVBoxLayout(content)
        # a message at the bottom of the window covers no button once the page is scrolled
        cards.setContentsMargins(0, 0, 16, 140)
        cards.addWidget(self.card)
        cards.addStretch(1)
        area.setWidget(content)
        layout.addWidget(area, 1)

    def showEvent(self, event):
        super().showEvent(event)
        self.card.setExpand(True)


class ObsSettingsCard(ExpandGroupSettingCard):
    def __init__(self, parent=None):
        self._messages = {
            'off': self.tr("Off. Link recordings to matches while using your usual OBS hotkeys."),
            'folder': self.tr("Choose the local folder where OBS saves recordings."),
            'connecting': self.tr("Connecting to OBS on this computer…"),
            'disconnected': self.tr("OBS unavailable. Check the server and port. Retrying…"),
            'auth': self.tr("Enter the OBS WebSocket password and connect again."),
            'setup': self.tr("Checking local OBS settings…"),
            'missing': self.tr("Open OBS once, exit it, then try setup again."),
            'invalid': self.tr("Could not read OBS settings. Use manual setup."),
            'running': self.tr("Exit OBS completely, then try setup again."),
            'disabled': self.tr("WebSocket is off in OBS. Run setup again to enable it."),
            'unsafe': self.tr("Set a WebSocket password and enable authentication in OBS first."),
            'write': self.tr("Could not back up or update OBS settings. Check write access."),
            'enabledUnsaved': self.tr("WebSocket is on, but Seraphine could not save the connection."),
            'waitObs': self.tr("Waiting for OBS. Start OBS to connect automatically."),
            'directory': self.tr("Check the recording folder in OBS, then reconnect."),
            'localAuth': self.tr("OBS rejected its saved password. Check OBS or use manual setup."),
            'idle': self.tr("Connected. Waiting for a recording."),
            'recording': self.tr("OBS is recording."),
            'autoModeUnknown': self.tr("Game mode unknown. Waiting to auto-record. You can start recording manually in OBS."),
            'autoUnavailable': self.tr("OBS is not connected. Check the server and password."),
            'autoStartPending': self.tr("OBS is still starting the recording. Waiting for confirmation…"),
            'autoStartFailed': self.tr("Recording start unconfirmed. Check OBS or use your hotkey."),
            'autoStopFailed': self.tr("Recording stop unconfirmed. Check OBS and stop manually if needed."),
            'autoDetached': self.tr("Automatic stop is no longer available. Check your recording in OBS."),
            'waiting': self.tr("Waiting for match results."),
            'saved': self.tr("Renamed"),
            'linked': self.tr("Linked"),
            'uncertain': self.tr("Could not confirm a single match. Kept the original name."),
            'busy': self.tr("Recording file is still in use."),
            'remux': self.tr("Linked without renaming. OBS may be remuxing the recording."),
            'error': self.tr("Could not process the recording. Check the folder and permissions."),
            'saveError': self.tr("Could not save settings. Check write access to the configuration folder."),
            'offUnsaved': self.tr("Disabled for this session. Could not save settings."),
        }
        super().__init__(FluentIcon.MOVIE, self.tr("OBS recordings"), self._messages['off'], parent)
        self.card.contentLabel.setTextFormat(Qt.PlainText)
        form = QWidget(self.view)
        grid = QGridLayout(form)
        grid.setContentsMargins(48, 16, 44, 18)
        grid.setSpacing(12)
        grid.setColumnStretch(1, 1)
        self.setupButton = PushButton()
        self.guide = CaptionLabel()
        self.guide.setWordWrap(True)
        grid.addWidget(self.setupButton, 0, 0)
        grid.addWidget(self.guide, 0, 1, 1, 2)
        self.tipsButton = PushButton(self.tr("Recording tips"))
        self.tipsHint = CaptionLabel(self.tr("Check the video encoder to keep your game smooth."))
        self.tipsHint.setWordWrap(True)
        grid.addWidget(self.tipsButton, 1, 0)
        grid.addWidget(self.tipsHint, 1, 1, 1, 2)

        self.port = SettingSpinBox()
        self.port.setRange(*cfg.obsPort.range)
        self.port.setValue(cfg.get(cfg.obsPort))
        self.password = LineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.folder = LineEdit()
        self.folder.setReadOnly(True)
        self.folder.setText(cfg.get(cfg.obsFolder))
        self.browse = PushButton(self.tr("Choose folder"))
        self.rename = CheckBox(self.tr("Rename with champion, result and KDA"))
        self.rename.setChecked(cfg.get(cfg.obsRename))
        self.autoRecord = CheckBox(self.tr("Auto-record matches"))
        self.autoRecord.setChecked(cfg.get(cfg.obsAutoRecord))
        self.autoHint = CaptionLabel(self.tr(
            "Skips Practice Tool. Stops 5 seconds after the match. "
            "If you stop manually, recording stays off for this match."))
        self.autoHint.setWordWrap(True)
        for row, (name, field) in enumerate(((self.tr("Port"), self.port),
                                             (self.tr("Password"), self.password),
                                             (self.tr("Recording folder"), self.folder)), start=2):
            label = BodyLabel(name)
            label.setBuddy(field)
            grid.addWidget(label, row, 0)
            grid.addWidget(field, row, 1)
        grid.addWidget(self.browse, 4, 2)
        grid.addWidget(self.autoRecord, 5, 0, 1, 3)
        grid.addWidget(self.autoHint, 6, 0, 1, 3)
        grid.addWidget(self.rename, 7, 0, 1, 3)

        self.disableButton = PushButton(self.tr("Disable"))
        self.applyButton = PrimaryPushButton(self.tr("Save and connect"))
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self.disableButton)
        actions.addWidget(self.applyButton)
        grid.addLayout(actions, 8, 0, 1, 3)
        self.addGroupWidget(form)

        self._setupTask = None
        self._tipsBar = None
        self._setMode(cfg.get(cfg.obsEnabled) and cfg.get(cfg.obsUseLocalSettings))
        self.setupButton.clicked.connect(self._chooseMode)
        self.tipsButton.clicked.connect(self._showTips)
        self.browse.clicked.connect(self._chooseFolder)
        self.disableButton.clicked.connect(self._disable)
        self.applyButton.clicked.connect(self._apply)
        signalBus.obsStatusChanged.connect(self._showStatus)
        signalBus.obsDirectoryChanged.connect(self._syncFields)
        self._showStatus('connecting' if cfg.get(cfg.obsEnabled) else 'off', '')

    def _adjustViewSize(self):
        super()._adjustViewSize()
        # the card is as tall as this hint, the form with its wrapped lines is often lower
        self.view.setMinimumHeight(self.viewLayout.sizeHint().height())

    def _setMode(self, local):
        self._local = local
        self.setupButton.setText(self.tr("Manual setup") if local else self.tr("Set up OBS"))
        self.guide.setText(self.tr("Each connection uses the port, password and recording folder from OBS.")
                           if local else self.tr("Use your OBS settings automatically or enter them below."))
        self.password.setPlaceholderText(self.tr("From OBS") if local else self.tr("For this session only"))
        self.folder.setPlaceholderText(self.tr("From OBS") if local else
                                       self.tr("Only files directly in this folder are linked"))
        for widget in (self.port, self.password, self.browse):
            widget.setEnabled(not local)
        if local:
            self.password.clear()
            self._syncFields()

    def _syncFields(self):
        if self._local:
            self.port.setValue(cfg.get(cfg.obsPort))
            self.folder.setText(cfg.get(cfg.obsFolder))

    def _chooseMode(self):
        if self._local:
            self._setMode(False)
            return
        box = MessageBoxBase(self.window())
        box.widget.setFixedWidth(460)
        box.viewLayout.addWidget(SubtitleLabel(self.tr("Set up OBS")))
        explanation = BodyLabel(self.tr(
            "Allow Seraphine to read the local OBS password and recording folder on each connection? "
            "If WebSocket is off, Seraphine will back up the settings and enable it. "
            "Other devices on your network may then reach OBS. Disabling the link leaves WebSocket on."))
        explanation.setWordWrap(True)
        box.viewLayout.addWidget(explanation)
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.yesButton.setText(self.tr("Set up OBS"))
        box.accepted.connect(self._startSetup)
        box.open()

    def _startSetup(self):
        if self._setupTask is None:
            self.view.setEnabled(False)
            self._showStatus('setup', '')
            self._setupTask = asyncio.create_task(self._setup())

    async def _setup(self):
        try:
            connection = await asyncio.to_thread(obs_setup.enable_server)
            if self._save(True, connection.port, cfg.get(cfg.obsFolder)):
                self._setMode(True)
                signalBus.obsSettingsChanged.emit('')
                if connection.changed:
                    self._showStatus('waitObs', '')
            elif connection.changed:
                self._showStatus('enabledUnsaved', '')
        except obs_setup.SetupError as exc:
            self._showStatus(exc.code, '')
        finally:
            self._setupTask = None
            self.view.setEnabled(True)

    def _showStatus(self, state, detail):
        self.disableButton.setEnabled(cfg.get(cfg.obsEnabled))
        if state == 'disabled':
            self._setMode(False)
        message = self._messages[state]
        if detail and state in ('saved', 'linked'):
            name = self.card.contentLabel.fontMetrics().elidedText(detail, Qt.ElideMiddle, 400)
            message += ' · ' + name
            self.card.contentLabel.setToolTip(escape(detail))
        else:
            self.card.contentLabel.setToolTip('')
        self.card.setContent(message)
        if state == 'autoStartPending':
            InfoBar.info(self.tr("OBS recordings"), message, duration=4000, orient=Qt.Vertical,
                         parent=self.window(), position=InfoBarPosition.BOTTOM_RIGHT)
        elif state in ('autoUnavailable', 'autoModeUnknown', 'autoStartFailed', 'autoStopFailed', 'autoDetached'):
            InfoBar.warning(self.tr("OBS recordings"), message, duration=8000, orient=Qt.Vertical,
                            parent=self.window(), position=InfoBarPosition.BOTTOM_RIGHT)
        if state in ('idle', 'recording'):
            self._remindTips()

    def _remindTips(self):
        """Once OBS is connected, stay visible until the player closes the reminder or opens the tips."""
        if self._tipsBar is not None or cfg.get(cfg.obsTipsSeen):
            return
        bar = InfoBar(
            InfoBarIcon.WARNING, self.tr("Check your OBS recording settings"),
            self.tr("The wrong video encoder can make your game stutter while OBS records."),
            duration=-1, orient=Qt.Vertical, parent=self.window(), position=InfoBarPosition.BOTTOM_RIGHT)
        button = PushButton(self.tr("Recording tips"), bar)
        button.clicked.connect(self._showTips)
        bar.addWidget(button)
        bar.closedSignal.connect(self._tipsSeen)
        self._tipsBar = bar
        # Its position is set from its height on show, so the button has to be there already.
        bar.show()

    def _tipsSeen(self):
        self._tipsBar = None
        if cfg.get(cfg.obsTipsSeen):
            return
        cfg.set(cfg.obsTipsSeen, True, save=False)
        try:
            cfg.save()
        except OSError as exc:
            logger.warning(f"recording tips: {type(exc).__name__}", "OBS")

    def _showTips(self):
        if self._tipsBar is not None:
            self._tipsBar.close()
        else:
            self._tipsSeen()
        box = MessageBoxBase(self.window())
        box.widget.setFixedWidth(500)
        box.viewLayout.addWidget(SubtitleLabel(self.tr("Keep your game smooth while recording")))
        for text in (
            self.tr("In OBS, open Settings → Output and find Video Encoder for recording. "
                    "Choose the one that matches your graphics card:"),
            self.tr("NVIDIA: NVENC\nAMD: AMD\nIntel graphics only: QSV (QuickSync)\nMac: Apple"),
            self.tr("Avoid x264. It runs on the CPU and can slow down your game."),
            self.tr("If recording is set to Same as stream or Use stream encoder, "
                    "change the encoder in the streaming settings."),
            self.tr("If the game still stutters, lower the output resolution or FPS in Settings → Video."),
        ):
            label = BodyLabel(text)
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            box.viewLayout.addWidget(label)
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.yesButton.setText(self.tr("Got it"))
        box.hideCancelButton()
        box.open()

    def _chooseFolder(self):
        dialog = QFileDialog(self, self.tr("Recording folder"), self.folder.text())
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setFileMode(QFileDialog.Directory)
        dialog.setOption(QFileDialog.ShowDirsOnly)
        dialog.fileSelected.connect(self._setFolder)
        dialog.open()

    def _setFolder(self, folder):
        self.folder.setText(QDir.toNativeSeparators(folder))

    def _apply(self):
        folder = self.folder.text()
        if not self._local and (not Path(folder).is_absolute() or QDir.fromNativeSeparators(folder).startswith('//')):
            self._showStatus('folder', '')
            return
        if self._save(self._local, self.port.value(), folder):
            signalBus.obsSettingsChanged.emit('' if self._local else self.password.text())

    def _save(self, local, port, folder):
        changes = [(cfg.obsPort, port), (cfg.obsFolder, folder), (cfg.obsUseLocalSettings, local),
                   (cfg.obsRename, self.rename.isChecked()), (cfg.obsAutoRecord, self.autoRecord.isChecked()),
                   (cfg.obsEnabled, True)]
        previous = [(item, cfg.get(item)) for item, _ in changes]
        for item, value in changes:
            cfg.set(item, value, save=False)
        try:
            cfg.save()
        except OSError:
            for item, value in previous:
                cfg.set(item, value, save=False)
            self._showStatus('saveError', '')
            return False
        self._showStatus('connecting', '')
        return True

    def _disable(self):
        self.password.clear()
        # Stop watching even when the preferences file is read-only.
        cfg.set(cfg.obsEnabled, False, save=False)
        cfg.set(cfg.obsUseLocalSettings, False, save=False)
        self._setMode(False)
        self._showStatus('off', '')
        signalBus.obsSettingsChanged.emit('')
        try:
            cfg.save()
        except OSError:
            self._showStatus('offUnsaved', '')
