"""Dialogs of the "Game settings" page: the name of a copy, and what an import would change."""
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QGridLayout, QVBoxLayout, QWidget

from app.common import game_settings
from app.common import game_settings_catalog as catalog
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, CheckBox, LineEdit,
                                       MessageBoxBase, SmoothScrollArea, SubtitleLabel)
from app.components.game_setting_rows import optionText, valueText


def pageTitle(page):
    """The name of a page of ``game_settings_catalog``, and of what is on none of them."""
    return {
        "hotkeys": QCoreApplication.translate("GameSettingsInterface", "Hotkeys"),
        "game": QCoreApplication.translate("GameSettingsInterface", "Game"),
        "camera": QCoreApplication.translate("GameSettingsInterface", "Camera"),
        "interface": QCoreApplication.translate("GameSettingsInterface", "Interface"),
        "sound": QCoreApplication.translate("GameSettingsInterface", "Sound"),
        "video": QCoreApplication.translate("GameSettingsInterface", "Video"),
        catalog.OTHER: QCoreApplication.translate("GameSettingsInterface", "Other"),
    }[page]


class CopyNameBox(MessageBoxBase):

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(self.tr("Save a copy"), self)
        self.lineEdit = LineEdit(self)
        self.lineEdit.setText(name)
        self.lineEdit.setPlaceholderText(self.tr("Name"))
        self.lineEdit.setClearButtonEnabled(True)
        self.lineEdit.setMinimumWidth(320)
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.lineEdit)
        self.yesButton.setText(self.tr("Save"))
        self.cancelButton.setText(self.tr("Cancel"))
        self.lineEdit.textChanged.connect(self._checkName)

    def _checkName(self, text):
        try:
            game_settings.cleanName(text)
        except game_settings.GameSettingsError:
            self.yesButton.setEnabled(False)
        else:
            self.yesButton.setEnabled(True)

    def name(self):
        return self.lineEdit.text().strip()


class ImportBox(MessageBoxBase):
    """Shows the changes of a ``game_settings.Preview``, page by page; the user picks the
    pages to take over."""

    def __init__(self, source, preview, parent=None):
        super().__init__(parent)
        self.preview = preview
        self.boxes = {}  # page -> CheckBox

        self.titleLabel = SubtitleLabel(self.tr("Use these settings?"), self)
        self.sourceLabel = BodyLabel(source, self)
        self.sourceLabel.setWordWrap(True)
        self.scrollArea = SmoothScrollArea(self)
        self.scrollArea.setObjectName("importChanges")
        self.scrollArea.setStyleSheet(
            "#importChanges, #importView {border: none; background: transparent;}")
        self.scrollArea.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scrollArea.setWidgetResizable(True)
        self.scrollArea.setFixedSize(660, 330)
        self._fill()
        self.noteLabel = CaptionLabel(self._note(), self)
        self.noteLabel.setWordWrap(True)

        for widget in (self.titleLabel, self.sourceLabel, self.scrollArea, self.noteLabel):
            self.viewLayout.addWidget(widget)
        self.yesButton.setText(self.tr("Use"))
        self.cancelButton.setText(self.tr("Cancel"))

    def _fill(self):
        view = QWidget()
        view.setObjectName("importView")
        layout = QVBoxLayout(view)
        layout.setContentsMargins(0, 0, 14, 0)
        for page in (*catalog.PAGES, catalog.OTHER):
            changes = [c for c in self.preview.changes if catalog.pageOf(c.key) == page]
            if not changes:
                continue
            box = CheckBox(f"{pageTitle(page)} ({len(changes)})", view)
            box.setChecked(True)
            box.stateChanged.connect(self._checked)
            self.boxes[page] = box
            layout.addWidget(box)

            table = QWidget(view)
            grid = QGridLayout(table)
            grid.setContentsMargins(29, 0, 0, 10)
            grid.setHorizontalSpacing(16)
            grid.setColumnStretch(0, 5)
            grid.setColumnStretch(1, 3)
            grid.setColumnStretch(2, 3)
            for row, change in enumerate(changes):
                for column, text in enumerate((
                        optionText(change.key), valueText(change.key, change.old),
                        "→ " + valueText(change.key, change.new))):
                    label = CaptionLabel(table)
                    label.setTextFormat(Qt.PlainText)
                    label.setWordWrap(True)
                    label.setText(text)
                    grid.addWidget(label, row, column, Qt.AlignTop)
            layout.addWidget(table)
        layout.addStretch(1)
        self.scrollArea.setWidget(view)

    def _note(self):
        notes = [self.tr("Settings that are not in the file stay as they are.")]
        if self.preview.refused:
            notes.append(self.tr("Left out because the value is not valid: {0}.").format(
                self.preview.refused))
        if self.preview.unknown:
            notes.append(self.tr("Left out because your game does not have them: {0}.").format(
                self.preview.unknown))
        return " ".join(notes)

    def _checked(self):
        self.yesButton.setEnabled(any(box.isChecked() for box in self.boxes.values()))

    def changes(self):
        """``{Key: value}`` of the pages that are ticked."""
        return {c.key: c.new for c in self.preview.changes
                if self.boxes[catalog.pageOf(c.key)].isChecked()}
