"""Local OBS recording preferences and connection status."""
from html import escape
from pathlib import Path

from PySide6.QtCore import QDir, Qt
from PySide6.QtWidgets import QFileDialog, QGridLayout, QHBoxLayout, QLineEdit, QWidget

from app.common.config import cfg
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, CheckBox, ExpandGroupSettingCard,
                                       FluentIcon, InfoBar, InfoBarPosition, LineEdit,
                                       PrimaryPushButton, PushButton, SpinBox)
from app.common.signals import signalBus


class _PortBox(SpinBox):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Qt 6.12 can shrink the editor to one pixel when this card expands.
        # Restore the Fluent inset and leave room for both step buttons.
        editor = self.lineEdit()
        if editor.width() < editor.fontMetrics().horizontalAdvance(str(self.maximum())) + 4:
            editor.setGeometry(self.rect().adjusted(11, 1, -81, -1))


class ObsSettingsCard(ExpandGroupSettingCard):
    def __init__(self, parent=None):
        self._messages = {
            'off': self.tr("Off. Link recordings to matches while using your usual OBS hotkeys."),
            'folder': self.tr("Choose the local folder where OBS saves recordings."),
            'connecting': self.tr("Connecting to OBS on this computer…"),
            'disconnected': self.tr("OBS unavailable. Check the server and port. Retrying…"),
            'auth': self.tr("Enter the OBS WebSocket password and connect again."),
            'idle': self.tr("Connected. Waiting for a recording."),
            'recording': self.tr("OBS is recording."),
            'autoUnavailable': self.tr("OBS is not connected. Check the server and password."),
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
        guide = CaptionLabel(self.tr("In OBS, enable the server under Tools > WebSocket Server Settings."))
        grid.addWidget(guide, 0, 0, 1, 3)

        self.port = _PortBox()
        self.port.setRange(*cfg.obsPort.range)
        self.port.setValue(cfg.get(cfg.obsPort))
        self.password = LineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText(self.tr("For this session only"))
        self.folder = LineEdit()
        self.folder.setReadOnly(True)
        self.folder.setText(cfg.get(cfg.obsFolder))
        self.folder.setPlaceholderText(self.tr("Only files directly in this folder are linked"))
        self.browse = PushButton(self.tr("Choose folder"))
        self.rename = CheckBox(self.tr("Rename with champion, result and KDA"))
        self.rename.setChecked(cfg.get(cfg.obsRename))
        self.autoRecord = CheckBox(self.tr("Auto-record matches"))
        self.autoRecord.setChecked(cfg.get(cfg.obsAutoRecord))
        self.autoHint = CaptionLabel(self.tr(
            "Stops 5 seconds after the match. If you stop manually, recording stays off for this match."))
        self.autoHint.setWordWrap(True)
        for row, (name, field) in enumerate(((self.tr("Port"), self.port),
                                             (self.tr("Password"), self.password),
                                             (self.tr("Recording folder"), self.folder)), start=1):
            label = BodyLabel(name)
            label.setBuddy(field)
            grid.addWidget(label, row, 0)
            grid.addWidget(field, row, 1)
        grid.addWidget(self.browse, 3, 2)
        grid.addWidget(self.autoRecord, 4, 0, 1, 3)
        grid.addWidget(self.autoHint, 5, 0, 1, 3)
        grid.addWidget(self.rename, 6, 0, 1, 3)

        self.disableButton = PushButton(self.tr("Disable"))
        self.applyButton = PrimaryPushButton(self.tr("Save and connect"))
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self.disableButton)
        actions.addWidget(self.applyButton)
        grid.addLayout(actions, 7, 0, 1, 3)
        self.addGroupWidget(form)

        self.browse.clicked.connect(self._chooseFolder)
        self.disableButton.clicked.connect(self._disable)
        self.applyButton.clicked.connect(self._apply)
        signalBus.obsStatusChanged.connect(self._showStatus)
        self._showStatus('connecting' if cfg.get(cfg.obsEnabled) else 'off', '')

    def _showStatus(self, state, detail):
        self.disableButton.setEnabled(cfg.get(cfg.obsEnabled))
        message = self._messages[state]
        if detail and state in ('saved', 'linked'):
            name = self.card.contentLabel.fontMetrics().elidedText(detail, Qt.ElideMiddle, 400)
            message += ' · ' + name
            self.card.contentLabel.setToolTip(escape(detail))
        else:
            self.card.contentLabel.setToolTip('')
        self.card.setContent(message)
        if state in ('autoUnavailable', 'autoStartFailed', 'autoStopFailed', 'autoDetached'):
            InfoBar.warning(self.tr("OBS recordings"), message, duration=8000, orient=Qt.Vertical,
                            parent=self.window(), position=InfoBarPosition.BOTTOM_RIGHT)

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
        if not Path(folder).is_absolute() or QDir.fromNativeSeparators(folder).startswith('//'):
            self._showStatus('folder', '')
            return
        changes = [(cfg.obsPort, self.port.value()), (cfg.obsFolder, folder),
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
            return
        self._showStatus('connecting', '')
        signalBus.obsSettingsChanged.emit(self.password.text())

    def _disable(self):
        self.password.clear()
        # Stop watching even when the preferences file is read-only.
        cfg.set(cfg.obsEnabled, False, save=False)
        self._showStatus('off', '')
        signalBus.obsSettingsChanged.emit('')
        try:
            cfg.save()
        except OSError:
            self._showStatus('offUnsaved', '')
