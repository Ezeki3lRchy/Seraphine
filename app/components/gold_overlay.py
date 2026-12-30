"""Always-on-top live chart and match-wide item value ranking."""
from PySide6.QtCore import Qt, QPoint, QPointF, QRectF
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from app.common import platform
from app.common.config import cfg
from app.common.logger import logger
from app.common.signals import signalBus
from app.components.gold_display import drawChart
from app.components.item_gold_panel import drawRankHeader, drawRankings

TAG = "GoldOverlay"

WIDTH = 360
PAD = 18
DIVIDER = 207
RANK_TOP = 245
ROW_H = 35.5
BOTTOM = 16

# It sits on the game, independent of the main window's light/dark mode.
COLORS = {
    'sheet': QColor('#10161F'),
    'border': QColor('#394350'),
    'ink': QColor('#F1F5FB'),
    'muted': QColor('#A1ADBF'),
    'hairline': QColor('#2A3442'),
    'gold': QColor('#FFD480'),
}


def overlayAllowed():
    """Never put a real window on screen from offscreen runs (tests / render scripts)"""
    return QGuiApplication.platformName() not in ('offscreen', 'minimal')


def overlayPosition(value):
    """Saved [x, y] -> QPoint, or None (default spot) when missing or corrupted"""
    if not isinstance(value, (list, tuple)):
        return None
    try:
        x, y = value
        return QPoint(int(x), int(y))
    except (TypeError, ValueError, OverflowError):
        return None


def overlayHeight(summary):
    count = len(summary['rankings']) if summary else 0
    return RANK_TOP + round(ROW_H * count) + BOTTOM


class GoldOverlay(QWidget):

    def __init__(self):
        super().__init__(None)
        self.summary = None
        self.icons = {}
        self._dragOffset = None

        # macOS hides Qt.Tool windows when the app deactivates (the game gets focus)
        # unless this is set before the native window exists; no effect elsewhere
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWindowTitle("Seraphine - " + self.tr("Item value"))
        self.__applyFlags()
        self.setWindowOpacity(cfg.get(cfg.goldOverlayOpacity) / 100)
        self.resize(WIDTH, overlayHeight(None))

        signalBus.liveGameDataChanged.connect(self.setSummary)
        signalBus.liveChampionIconLoaded.connect(self.__setIcon)
        cfg.enableGoldOverlay.valueChanged.connect(self.__updateVisible)
        cfg.goldOverlayOpacity.valueChanged.connect(self.__setOpacity)
        cfg.goldOverlayLocked.valueChanged.connect(self.__onLockChanged)
        cfg.streamPrivacy.valueChanged.connect(self.update)

    # ---------------- state ----------------

    def __setOpacity(self, value):
        self.setWindowOpacity(value / 100)

    def __setIcon(self, name, pixmap):
        self.icons[name] = pixmap
        self.update()

    def setSummary(self, summary):
        try:
            oldHeight = overlayHeight(self.summary)
            self.summary = summary
            if summary is not None and overlayHeight(summary) != oldHeight:
                if self.isVisible():
                    self.__placeOnScreen(self.pos())
                else:
                    self.resize(WIDTH, overlayHeight(summary))
            self.__updateVisible()
            self.update()
        except Exception as e:
            logger.error(f"item value overlay update failed: {type(e).__name__}", TAG)

    def __updateVisible(self):
        try:
            wanted = (self.summary is not None and cfg.get(cfg.enableGoldOverlay)
                      and overlayAllowed())
            if wanted and not self.isVisible():
                self.__placeOnScreen()
                self.show()
                platform.set_window_no_activate(self.winId())
            elif not wanted and self.isVisible():
                self.hide()
        except Exception as e:
            logger.error(f"item value overlay visibility failed: {type(e).__name__}", TAG)

    def __applyFlags(self):
        flags = (Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                 | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        locked = bool(cfg.get(cfg.goldOverlayLocked))
        if locked:
            flags |= Qt.WindowTransparentForInput
        # the attribute first: while WA_TransparentForMouseEvents is set, Qt adds
        # WindowTransparentForInput to any flags given, so setting the flags before clearing
        # it would leave an unlocked overlay click-through
        self.setAttribute(Qt.WA_TransparentForMouseEvents, locked)
        self.setWindowFlags(flags)

    def __onLockChanged(self):
        try:
            visible = self.isVisible()
            self.__applyFlags()  # recreates the native window and hides it
            if visible:
                self.show()
                platform.set_window_no_activate(self.winId())
        except Exception as e:
            logger.error(f"item value overlay lock failed: {type(e).__name__}", TAG)

    def __placeOnScreen(self, point=None):
        if point is None:
            point = overlayPosition(cfg.get(cfg.goldOverlayPos))
        screen = (QGuiApplication.screenAt(point) if point is not None else None) \
            or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        height = overlayHeight(self.summary)
        scale = min(1, area.height() / height, area.width() / WIDTH)
        self.resize(round(WIDTH * scale), round(height * scale))
        maxX = area.x() + area.width() - self.width()
        maxY = area.y() + area.height() - self.height()
        if point is None:
            point = QPoint(maxX - 24, area.y() + 160)
        self.move(min(max(point.x(), area.x()), maxX), min(max(point.y(), area.y()), maxY))

    # ---------------- dragging ----------------

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._dragOffset = e.globalPosition().toPoint() - self.pos()
        e.accept()

    def mouseMoveEvent(self, e):
        if self._dragOffset is not None:
            self.move(e.globalPosition().toPoint() - self._dragOffset)
        e.accept()

    def mouseReleaseEvent(self, e):
        if self._dragOffset is not None:
            self._dragOffset = None
            cfg.set(cfg.goldOverlayPos, [self.x(), self.y()])
        e.accept()

    # ---------------- painting ----------------

    def paintEvent(self, e):
        if self.summary is None:
            return
        try:
            with QPainter(self) as p:
                self.drawContent(p)
        except Exception as e:
            logger.error(f"item value overlay paint failed: {type(e).__name__}", TAG)

    def drawContent(self, p):
        s, pal = self.summary, COLORS
        height = overlayHeight(s)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        p.scale(self.width() / WIDTH, self.height() / height)
        background = QLinearGradient(0, 0, 0, height)
        background.setColorAt(0, QColor('#151D29'))
        background.setColorAt(.39, pal['sheet'])
        background.setColorAt(1, QColor('#10141C'))
        p.setPen(QPen(pal['border'], 1.1))
        p.setBrush(background)
        p.drawRoundedRect(QRectF(2, 2, WIDTH - 4, height - 4), 14, 14)

        w = WIDTH - 2 * PAD
        drawChart(p, QRectF(PAD, 12, w, 190), s, pal)
        p.setPen(QPen(pal['border'], 1))
        p.drawLine(QPointF(PAD, DIVIDER), QPointF(WIDTH - PAD, DIVIDER))
        drawRankHeader(p, QRectF(PAD, DIVIDER + 4, w, 34), len(s['rankings']), pal)
        drawRankings(p, QRectF(PAD, RANK_TOP, w, len(s['rankings']) * ROW_H), s, self.icons, pal)
