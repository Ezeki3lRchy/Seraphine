"""Preview a folder's storage limit before turning on automatic cleanup."""
from threading import Event

from PySide6.QtCore import QLocale, Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout

from app.components.setting_cards import SettingSpinBox
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, PrimaryPushButton, PushButton, SubtitleLabel,
                                       setCustomStyleSheet)
from app.lol.recording_retention import DEFAULT_GIB, GIB, MAX_GIB


def video_size(value):
    return QLocale().formattedDataSize(value, 1, QLocale.DataSizeIecFormat)


class RetentionDialog(QDialog):
    previewRequested = Signal(int)
    saveRequested = Signal(int)

    def __init__(self, folder, limit, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setWindowTitle(self.tr("Storage cleanup"))
        self.setMinimumWidth(500)
        setCustomStyleSheet(self, 'QDialog {background: #f7f8fa;}', 'QDialog {background: #27272a;}')
        self._enabled = limit > 0
        self.cancelled = Event()
        self._saving = False
        self.previewed = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 22)
        layout.setSpacing(12)
        layout.addWidget(SubtitleLabel(self.windowTitle()))
        title = BodyLabel(str(folder))
        title.setTextFormat(Qt.PlainText)
        title.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        title.setWordWrap(True)
        layout.addWidget(title)
        self.hint = BodyLabel(self.tr(
            "After an automatic OBS recording finishes, old eligible videos can move to the system trash. "
            "The limit covers indexed videos in this folder. It does not measure free disk space."))
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        exclusions = CaptionLabel(self.tr(
            "Keeps the newest automatic recording, manual or imported videos, recordings from other profiles, and videos with saved review work."))
        exclusions.setWordWrap(True)
        layout.addWidget(exclusions)

        controls = QHBoxLayout()
        label = BodyLabel(self.tr("Storage limit"))
        controls.addWidget(label)
        self.size = SettingSpinBox()
        self.size.setMinimumWidth(184)
        self.size.setRange(1, MAX_GIB)
        self.size.setSuffix(" GiB")
        self.size.setValue(max(1, limit // GIB) if limit else DEFAULT_GIB)
        self.size.setAccessibleName(label.text())
        label.setBuddy(self.size)
        controls.addWidget(self.size)
        controls.addStretch(1)
        self.preview = PushButton(self.tr("Preview"))
        self.preview.clicked.connect(lambda: self.previewRequested.emit(self.size.value()))
        controls.addWidget(self.preview)
        layout.addLayout(controls)

        self.status = BodyLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.files = QPlainTextEdit()
        self.files.setReadOnly(True)
        self.files.setTabChangesFocus(True)
        self.files.setAccessibleName(self.tr("Videos selected for cleanup"))
        self.files.setFixedHeight(self.files.fontMetrics().lineSpacing() * 4 + 20)
        setCustomStyleSheet(self.files, 'QPlainTextEdit {background: #ffffff; color: #1e2731;}',
                            'QPlainTextEdit {background: #343438; color: #f3f5f8;}')
        layout.addWidget(self.files)
        self.size.valueChanged.connect(self._edited)

        actions = QHBoxLayout()
        self.disable = PushButton(self.tr("Turn off"))
        self.disable.setAutoDefault(False)
        self.disable.setVisible(self._enabled)
        self.disable.clicked.connect(lambda: self.saveRequested.emit(0))
        actions.addWidget(self.disable)
        actions.addStretch(1)
        self.closeButton = PushButton(self.tr("Cancel"))
        self.closeButton.setDefault(True)
        self.closeButton.clicked.connect(self.reject)
        actions.addWidget(self.closeButton)
        self.save = PrimaryPushButton(self.tr("Save limit") if self._enabled else self.tr("Enable automatic cleanup"))
        self.save.setAutoDefault(False)
        self.save.clicked.connect(lambda: self.saveRequested.emit(self.size.value()))
        actions.addWidget(self.save)
        layout.addLayout(actions)
        self._edited()
        self.closeButton.setFocus()

    def saving(self, busy):
        self._saving = busy
        for control in (self.size, self.preview, self.save, self.disable, self.closeButton):
            control.setEnabled(not busy)
        if busy:
            self.status.setText(self.tr("Saving storage settings…"))
        else:
            self._edited()

    def reject(self):
        if not self._saving:
            super().reject()

    def invalidate(self):
        self.cancelled.set()
        super().reject()

    def _edited(self, *_):
        self.previewed = None
        self.save.setEnabled(False)
        self.files.clear()
        self.files.hide()
        self.status.setText(self.tr("Automatic cleanup is on. Preview the new limit before saving.") if self._enabled
                            else self.tr("Automatic cleanup is off. Preview the limit before enabling it."))

    def accepts_limit(self, limit):
        return self._enabled if limit == 0 else self.previewed is not None and limit == self.previewed.limit

    def show_preview(self, preview):
        if preview.limit != self.size.value() * GIB:
            return
        self.previewed = preview
        self.save.setEnabled(True)
        report = (self.tr("%1 indexed videos use %2. Moving %3 videos would leave %4 in the library.")
                  .replace('%1', str(preview.count)).replace('%2', video_size(preview.total))
                  .replace('%3', str(len(preview.candidates))).replace('%4', video_size(preview.projected)))
        if preview.projected > preview.limit:
            report += ' ' + self.tr("Protected or unverified videos keep the library above this limit.")
        self.status.setText(report)
        self.files.setPlainText('\n'.join(f'{candidate.item.clip.path.name}  ·  {video_size(candidate.size)}'
                                          for candidate in preview.candidates))
        self.files.setVisible(bool(preview.candidates))
