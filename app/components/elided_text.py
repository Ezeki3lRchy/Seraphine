"""Keep one line of plain text within the space left by its neighbours."""
from html import escape

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QSizePolicy, QStyle

from app.common.qfluentwidgets import ComboBox


class ElidedComboBox(ComboBox):
    """May become narrower than its text, which stays whole in the menu and in currentText."""

    def setText(self, text):
        # The button treats & as a mnemonic. Keep the menu and currentText raw.
        super().setText(text.replace("&", "&&"))
        self.setToolTip(f"<qt>{escape(text)}</qt>" if text else "")

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(min(hint.width(), 160))
        return hint

    def initStyleOption(self, option):
        super().initStyleOption(option)
        # Elide only what Qt paints, using the space inside the button's padding.
        width = self.style().subElementRect(QStyle.SE_PushButtonContents, option, self).width()
        text = option.text.replace("&&", "&")
        option.text = option.fontMetrics.elidedText(text, Qt.ElideMiddle, width).replace("&", "&&")


class ElidedText(QObject):
    """Attach to a label with layout stretch and keep the original for resizing."""

    def __init__(self, label, text="", mode=Qt.ElideMiddle):
        super().__init__(label)
        self.mode = mode
        label.setTextFormat(Qt.PlainText)
        label.setSizePolicy(QSizePolicy.Ignored, label.sizePolicy().verticalPolicy())
        self.setText(text)
        label.installEventFilter(self)

    def setText(self, text):
        self.fullText = text
        label = self.parent()
        label.setAccessibleName(text)
        label.setToolTip(f"<qt>{escape(text)}</qt>" if text else "")
        self._fit()

    def _fit(self):
        label = self.parent()
        text = self.fullText
        if label.isVisible():
            width = max(0, label.contentsRect().width() - 2 * label.margin())
            text = label.fontMetrics().elidedText(text, self.mode, width)
        label.setText(text)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.FontChange):
            self._fit()
        return False
