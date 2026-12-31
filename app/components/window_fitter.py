from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QTimer
from PySide6.QtGui import QGuiApplication

from app.common.config import cfg
from app.common.qfluentwidgets import NavigationItemHeader, NavigationTreeWidget, setFont
from app.common.window_size import DEFAULT_WINDOW_SIZE, fittingSize


class SidebarFitter(QObject):
    """Keep all routes visible when the taskbar leaves less than the 720 px preset."""

    def __init__(self, panel):
        super().__init__(panel)
        self.headers = panel.findChildren(NavigationItemHeader)
        for header in self.headers:
            setFont(header, 14)
        self.rows = [item.widget for item in panel.items.values() if isinstance(item.widget, NavigationTreeWidget)]
        panel.installEventFilter(self)
        panel.scrollWidget.installEventFilter(self)  # group labels animate inside the scroll area
        self._fit(panel)

    def eventFilter(self, obj, event):
        # Fluent restores each row to 36 px when the sidebar opens or collapses.
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest):
            self._fit(self.parent())
        return False

    def _fit(self, panel):
        # Dividers keep the groups distinct when the labels would crowd out a route.
        for header in self.headers:
            show = panel.height() >= DEFAULT_WINDOW_SIZE.height() and not header.isCompacted
            if header.isHidden() == show:
                header.setVisible(show)

        # Reserve the actual title bar, Back/Menu, avatar, dividers and layout gaps.
        # macOS insets the panel below the traffic lights, Windows uses different spacing.
        layout = panel.vBoxLayout
        available = panel.contentsRect().marginsRemoved(layout.contentsMargins()).height()
        available -= panel.topLayout.sizeHint().height() + 2 * layout.spacing()
        available -= panel.scrollLayout.sizeHint().height() + panel.bottomLayout.sizeHint().height()
        available += sum(row.height() for row in self.rows)
        height = max(29, min(36, available // len(self.rows)))
        for row in self.rows:
            if row.height() != height or row.itemWidget.height() != height:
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
