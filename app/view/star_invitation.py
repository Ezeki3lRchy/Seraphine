"""A one-time footer on the loaded Career overview, outside the match list."""
from PySide6.QtCore import QEvent, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout

from app.common.config import GITHUB_URL, cfg
from app.common.icons import Icon
from app.common.logger import logger
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, FluentIcon, IconWidget, InfoBar, PushButton,
                                       SimpleCardWidget, TransparentPushButton, setCustomStyleSheet)
from app.common.signals import signalBus


class StarInvitation(SimpleCardWidget):
    def __init__(self, page, ready):
        super().__init__(page)
        self._overview = page.gameInfoArea
        self._ready = ready
        self._shown = False
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(15_000)
        self._delay.timeout.connect(self._offer)
        self.hide()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 10, 14, 10)
        layout.setSpacing(12)
        icon = IconWidget(Icon.STAR)
        icon.setFixedSize(22, 22)
        layout.addWidget(icon)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = BodyLabel(self.tr("Enjoying Seraphine?"))
        self.caption = CaptionLabel(self.tr("You can give it a Star on GitHub."))
        for label in (self.title, self.caption):
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            text.addWidget(label)
        layout.addLayout(text, 1)
        self.decline = TransparentPushButton(self.tr("No thanks"))
        self.decline.clicked.connect(self.dismiss)
        self.openButton = PushButton(FluentIcon.GITHUB, self.tr("Open GitHub"))
        self.openButton.setToolTip(GITHUB_URL)
        self.openButton.clicked.connect(self._open)
        for button in (self.decline, self.openButton):
            style = 'QPushButton:focus {border: 2px solid %s; border-radius: 5px;}'
            setCustomStyleSheet(button, style % '#126dad', style % '#7acbff')
            layout.addWidget(button)

        # Career can open automatically. Only actual browsing can start the delay.
        self._overview.installEventFilter(self)
        self._overview.viewport().installEventFilter(self)
        self.window().installEventFilter(self)
        page.historyFilters.changed.connect(self._browse)
        page.moreButton.clicked.connect(self._browse)
        signalBus.careerGameBarClicked.connect(self._browse, Qt.QueuedConnection)
        signalBus.recordingContext.connect(self.dismiss)
        signalBus.updateProgressChanged.connect(self.dismiss)

    def eventFilter(self, obj, event):
        # SimpleCardWidget filters its own events, including construction and hide.
        if obj is self:
            return super().eventFilter(obj, event)
        kind = event.type()
        if kind == QEvent.Wheel and obj is self._overview.viewport():
            self._browse()
        elif kind in (QEvent.Hide, QEvent.WindowDeactivate):
            self.dismiss()
        elif kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.dismiss()
        elif kind == QEvent.ChildPolished and isinstance(event.child(), InfoBar):
            self.dismiss()
        return super().eventFilter(obj, event)

    def _eligible(self):
        window = self.window()
        return (not self._shown and self._overview.isVisible() and window.isActiveWindow()
                and not window.isMinimized() and not QApplication.activeModalWidget()
                and not QApplication.activePopupWidget() and self._ready())

    def _browse(self):
        if not self._delay.isActive() and self._eligible():
            self._delay.start()

    def _offer(self):
        if not self._eligible():
            return
        # Persist before displaying so ignoring the invitation also counts, across upgrades.
        if cfg.get(cfg.starInvitationSeen):
            self.deleteLater()
            return
        try:
            cfg.set(cfg.starInvitationSeen, True)
        except Exception as exc:
            logger.warning(f"Star invitation: {type(exc).__name__}", "Career")
            self.deleteLater()
            return
        self._shown = True
        self.show()

    def dismiss(self):
        self._delay.stop()
        if self._shown:
            self.hide()
            self.deleteLater()

    def _open(self):
        if not self.isVisible() or not self.openButton.isEnabled():
            return
        self.openButton.setEnabled(False)
        try:
            opened = QDesktopServices.openUrl(QUrl(GITHUB_URL))
        except Exception as exc:
            logger.warning(f"Open GitHub: {type(exc).__name__}", "Career")
            opened = False
        if opened:
            self.dismiss()
            return
        self.title.setText(self.tr("Could not open GitHub. Copy this link instead."))
        self.caption.setText(GITHUB_URL)
        self.caption.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.openButton.hide()
        self.decline.setText(self.tr("Close"))
