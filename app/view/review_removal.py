"""Explicit, non-blocking confirmation for one recording and all its linked games."""
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout

from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, CheckBox, PushButton, SubtitleLabel,
                                       isDarkTheme, setCustomStyleSheet)


def _focus_ring(widget):
    style = ('QCheckBox {border: 2px solid transparent; padding: 2px; border-radius: 4px;}'
             'QPushButton:focus, QCheckBox:focus {border: 2px solid %s;}')
    setCustomStyleSheet(widget, style % '#126dad', style % '#7acbff')


class RemovalDialog(QDialog):
    def __init__(self, removal, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(self.tr("Delete recording?"))
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(490)
        background, field, text = ('#27272a', '#343438', '#f3f5f8') if isDarkTheme() else (
            '#f7f8fa', '#ffffff', '#1e2731')
        focus = '#7acbff' if isDarkTheme() else '#126dad'
        self.setStyleSheet(f'QDialog {{background: {background};}}'
                           f'QPlainTextEdit {{background: {field}; color: {text}; padding: 4px;'
                           'border: 2px solid transparent; border-radius: 5px;}'
                           f'QPlainTextEdit:focus {{border-color: {focus};}}')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 22)
        layout.setSpacing(12)
        layout.addWidget(SubtitleLabel(self.windowTitle()))
        scope = BodyLabel(self.tr(
            "This permanently deletes the library entry, notes, clips, favorites, markers and game links for this recording."))
        scope.setWordWrap(True)
        layout.addWidget(scope)
        description = scope.text()
        if len(removal.matches) > 1:
            games = self.tr("This affects all %1 linked games.").replace('%1', str(len(removal.matches)))
            description += ' ' + games
            layout.addWidget(BodyLabel(games))
        self.setAccessibleDescription(description)

        # The entire path remains selectable, including long names and literal markup.
        self.path = QPlainTextEdit()
        self.path.setAccessibleName(self.tr("Original video"))
        self.path.setPlainText(str(removal.item.clip.path))
        self.path.setReadOnly(True)
        self.path.setTabChangesFocus(True)
        self.path.setFixedHeight(self.path.fontMetrics().lineSpacing() * 3 + 28)
        layout.addWidget(self.path)
        self.trash = CheckBox(self.tr("Also move the original video to the Recycle Bin") if sys.platform == 'win32'
                              else self.tr("Also move the original video to the Trash"))
        self.trash.setEnabled(removal.can_trash)
        _focus_ring(self.trash)
        layout.addWidget(self.trash)
        hint = CaptionLabel(self.tr("The original video is kept unless you select this option.") if removal.can_trash
                            else self.tr("The original video cannot be moved to the system trash. Only library data can be deleted."))
        hint.setWordWrap(True)
        self.trash.setAccessibleDescription(hint.text())
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel = PushButton(self.tr("Cancel"))
        self.cancel.setDefault(True)
        self.cancel.clicked.connect(self.reject)
        self.delete = PushButton(self.tr("Delete"))
        self.delete.setAutoDefault(False)
        self.delete.clicked.connect(self.accept)
        for button in (self.cancel, self.delete):
            button.setMinimumWidth(100)
            _focus_ring(button)
            buttons.addWidget(button)
        layout.addSpacing(4)
        layout.addLayout(buttons)
        self.cancel.setFocus()
