"""The recording over the whole screen, with the player's controls above it."""
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from app.common.qfluentwidgets import isDarkTheme


class FullScreen(QWidget):
    """
    Holds the player's video surface and its controls until `finish`; the player takes both back first.

    The controls are in a window of their own. The system draws the video in a native window, and a
    widget of this window above it makes the video black (seen on Windows and macOS).
    """
    closing = Signal()
    IDLE = 2.5  # seconds without a pointer move or a key until the controls hide
    WIDTH, MARGIN = 1100, 28

    def __init__(self, surface, controls, screen):
        super().__init__(None, Qt.Window)
        self.setObjectName('reviewScreen')
        # Closed when the main window hides to the tray, it must not end the application
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet('#reviewScreen { background: black; }')
        self.bar = QWidget(self, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus)
        self.bar.setAttribute(Qt.WA_ShowWithoutActivating)
        self.bar.setAttribute(Qt.WA_StyledBackground)
        self.bar.setObjectName('reviewBar')
        self.bar.setStyleSheet('#reviewBar { background: %s; }' % ('#232428' if isDarkTheme() else '#f4f6f9'))
        inside = QVBoxLayout(self.bar)
        inside.setContentsMargins(16, 6, 16, 10)
        inside.addWidget(controls)
        self._pointer = QCursor.pos()
        self._used = time.monotonic()
        # Polled: the native video window reports no move of the pointer without a pressed button
        self._watch = QTimer(self)
        self._watch.setInterval(150)
        self._watch.timeout.connect(self._look)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(surface)  # native: this window gets its first size here
        self.setGeometry(screen.geometry())

    def start(self):
        self.showFullScreen()
        self.activateWindow()
        self._watch.start()
        self.reveal()

    def finish(self):
        self._watch.stop()
        self.bar.hide()
        self.close()
        self.deleteLater()

    def closeEvent(self, event):
        self.closing.emit()
        super().closeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def _place(self):
        area = self.geometry()
        width = min(self.WIDTH, area.width() - 2 * self.MARGIN)
        height = self.bar.sizeHint().height()
        self.bar.setGeometry(area.left() + (area.width() - width) // 2,
                             area.bottom() + 1 - self.MARGIN - height, width, height)

    def reveal(self):
        self._used = time.monotonic()
        if not self.bar.isVisible():
            self.unsetCursor()
            self._place()
            self.bar.show()
            self.bar.raise_()

    def _look(self):
        pointer = QCursor.pos()
        moved, self._pointer = pointer != self._pointer, pointer
        # Another window can be in front, and the pointer can move on another screen
        if moved and (QApplication.activePopupWidget() is not None
                      or QApplication.topLevelAt(pointer) in (self, self.bar)):
            self.reveal()
        elif (self.bar.isVisible() and time.monotonic() - self._used > self.IDLE
                and not self.bar.geometry().contains(pointer) and QApplication.activePopupWidget() is None
                and QApplication.mouseButtons() == Qt.NoButton):
            self.bar.hide()
            self.setCursor(Qt.BlankCursor)
