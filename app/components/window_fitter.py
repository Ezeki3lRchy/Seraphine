from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QTimer
from PySide6.QtGui import QGuiApplication

from app.common.config import cfg
from app.common.qfluentwidgets import NavigationTreeWidget
from app.common.window_size import fittingSize


class SidebarFitter(QObject):
    """Keep all routes visible when the taskbar leaves less than the 720 px preset."""

    def __init__(self, panel):
        super().__init__(panel)
        panel.installEventFilter(self)
        self._fit(panel)

    def eventFilter(self, panel, event):
        # Fluent restores each row to 36 px when the sidebar opens or collapses.
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest):
            self._fit(panel)
        return False

    @staticmethod
    def _fit(panel):
        height = 33 if panel.height() < 720 else 36
        for item in panel.items.values():
            row = item.widget
            if isinstance(row, NavigationTreeWidget) and row.height() != height:
                row.setFixedHeight(height)
                row.itemWidget.setFixedHeight(height)


class WindowFitter(QObject):
    """
    Gives a shown window the size chosen in the settings, or the largest smaller one that its
    screen holds: when a size is picked on the settings card, and after the window reaches another
    screen or the screen's area changes. A move to another screen is a drag, so the fit waits for
    it to rest
    """

    REST_MS = 400

    def __init__(self, window, card):
        super().__init__(window)
        self.window = window
        self.card = card
        card.comboBox.activated.connect(self.__pick)
        self.restTimer = QTimer(self, singleShot=True, interval=self.REST_MS)
        self.restTimer.timeout.connect(self.fit)
        handle = window.windowHandle()
        handle.screenChanged.connect(self.__later)
        handle.xChanged.connect(self.__moved)
        handle.yChanged.connect(self.__moved)
        app = QGuiApplication.instance()
        for screen in app.screens():
            self.__watch(screen)
        app.screenAdded.connect(self.__watch)

    def __pick(self, index):
        # also the size that the card shows already: a small screen may keep the window below the saved one
        cfg.set(cfg.windowSize, self.card.comboBox.itemData(index))
        self.fit()

    def __watch(self, screen):
        screen.availableGeometryChanged.connect(self.__later)

    def __later(self, *_):
        self.restTimer.start()

    def __moved(self, *_):
        if self.restTimer.isActive():
            self.restTimer.start()

    def fit(self):
        """around the same centre, inside the screen's area; a window that fits stays where it is"""
        area = self.window.screen().availableGeometry()
        size = fittingSize(cfg.get(cfg.windowSize), area.size())
        if size != self.window.size():
            frame = QRect(QPoint(), size)
            frame.moveCenter(self.window.geometry().center())
            frame.moveRight(min(frame.right(), area.right()))
            frame.moveBottom(min(frame.bottom(), area.bottom()))
            frame.moveLeft(max(frame.left(), area.left()))
            frame.moveTop(max(frame.top(), area.top()))
            self.window.setFixedSize(size)
            self.window.move(frame.topLeft())
        self.card.refresh()
