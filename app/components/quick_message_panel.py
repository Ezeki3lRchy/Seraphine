"""Transient mouse-only line picker. Selection has no chat or clipboard side effects here."""
from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from app.common import platform
from app.common.qfluentwidgets import (BodyLabel, FluentIcon, ScrollArea, StrongBodyLabel,
                                       TransparentToolButton, qconfig)
from app.components.design_tokens import numberFont, palette, textFont, tint


class _Line(QWidget):
    """A plain-text hit target. Never interpret a message as HTML or a mnemonic."""
    selected = Signal(int)
    _wrap = Qt.TextWordWrap | Qt.TextWrapAnywhere | Qt.AlignLeft | Qt.AlignVCenter

    def __init__(self, index, text, parent):
        super().__init__(parent)
        self.index = index
        self.text = text
        self.setAccessibleName(text)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFont(textFont(14))
        self.setAttribute(Qt.WA_Hover)
        self._press = None
        self.current = False

    def fit(self, width):
        bounds = self.fontMetrics().boundingRect(QRect(0, 0, width - 58, 9999), self._wrap, self.text)
        self.setFixedHeight(max(40, bounds.height() + 16))

    def paintEvent(self, event):
        colors = palette()
        hover = self.underMouse() and self.isEnabled()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(tint(colors['ink'], 32 if self._press is not None else 23 if hover or self.current else 12))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(self.rect(), 7, 7)
        painter.setFont(numberFont(13))
        if self.current:
            painter.setBrush(colors['ink'])
            painter.drawRoundedRect(0, self.height() // 2 - 8, 3, 16, 1.5, 1.5)
        painter.setPen(colors['ink'] if hover or self.current else colors['muted'])
        painter.drawText(QRect(4, 0, 33, self.height()), Qt.AlignCenter, f'{self.index + 1:02d}')
        painter.setFont(self.font())
        painter.setPen(colors['ink'])
        painter.drawText(self.rect().adjusted(40, 0, -12, 0), self._wrap, self.text)
        painter.end()

    def mousePressEvent(self, event):
        self._press = None
        if event.button() == Qt.LeftButton and not event.modifiers() and self.isEnabled():
            self._press = event.globalPosition().toPoint()
            self.update()

    def mouseDoubleClickEvent(self, event):
        # Qt delivers this instead of the second press. Only the matching
        # release may select a line, just like the first click.
        self.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is not None and (event.globalPosition().toPoint() - self._press).manhattanLength() > 5:
            self._press = None
            self.update()

    def mouseReleaseEvent(self, event):
        start, self._press = self._press, None
        self.update()
        if (start is not None and event.button() == Qt.LeftButton and not event.modifiers()
                and self.isVisible() and self.isEnabled() and self.rect().contains(event.position().toPoint())
                and (event.globalPosition().toPoint() - start).manhattanLength() <= 5):
            self.selected.emit(self.index)

    def hideEvent(self, event):
        self._press = None
        super().hideEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.EnabledChange:
            self._press = None
        super().changeEvent(event)


class QuickMessagePanel(QWidget):
    selected = Signal(int)

    def __init__(self, lines, *, preview=False, parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self._drag = None
        self._pinned = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 10)
        layout.setSpacing(6)
        header = QHBoxLayout()
        heading = self.tr("One-click chat")
        if preview:
            heading += ' · ' + self.tr("Preview")
        self.setWindowTitle(heading)
        self.title = StrongBodyLabel(heading, self)
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.dismiss = TransparentToolButton(FluentIcon.CLOSE, self)
        self.dismiss.setAccessibleName(self.tr("Close"))
        self.dismiss.setFocusPolicy(Qt.NoFocus)
        self.dismiss.setFixedSize(28, 28)
        self.dismiss.clicked.connect(self.hide)
        header.addWidget(self.title, 1)
        header.addWidget(self.dismiss)
        layout.addLayout(header)

        self.scroll = ScrollArea(self)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidgetResizable(True)
        content = QWidget()
        stack = QVBoxLayout(content)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(5)
        self.rows = [_Line(i, line, content) for i, line in enumerate(lines)]
        for row in self.rows:
            row.selected.connect(self._select)
            stack.addWidget(row)
        self.scroll.setWidget(content)
        self.scroll.enableTransparentBackground()
        layout.addWidget(self.scroll, 1)

        self.status = BodyLabel(self)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextColor(palette(False)['muted'], palette(True)['muted'])
        self.status.setFixedHeight(self.status.fontMetrics().lineSpacing() * 2 + 4)
        layout.addWidget(self.status)
        qconfig.themeChangedFinished.connect(self.update)

    def _select(self, index):
        for row in self.rows:
            row.current = row.index == index
            row.update()
        self.selected.emit(index)

    def setStatus(self, text, *, busy=False):
        self.status.setText(text)
        for row in self.rows:
            row.setEnabled(not busy)
            row.setCursor(Qt.ArrowCursor if busy else Qt.PointingHandCursor)

    def fit(self, area):
        width = min(360, area.width() - 16)
        for row in self.rows:
            row.fit(width - 44)  # reserve space for margins and the scrollbar
        height = sum(row.height() for row in self.rows) + max(0, len(self.rows) - 1) * 5
        self.scroll.widget().setMinimumHeight(height)
        chrome = 19 + 28 + 12 + self.status.height()
        self.setFixedSize(width, min(area.height() - 16, 600, height + chrome))

    def clamped(self, point, area):
        return QPoint(max(area.x(), min(point.x(), area.right() + 1 - self.width())),
                      max(area.y(), min(point.y(), area.bottom() + 1 - self.height())))

    def present(self):
        cursor = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor) or self.screen()
        area = screen.availableGeometry()
        self.fit(area)
        pos = self.pos() if self._pinned and area.contains(self.pos()) else cursor + QPoint(14, 14)
        self.move(self.clamped(pos, area))
        self.show()
        platform.set_window_no_activate(self.winId())

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() < self.scroll.y():
            self._drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            point = event.globalPosition().toPoint()
            area = (QGuiApplication.screenAt(point) or self.screen()).availableGeometry()
            self.move(self.clamped(point - self._drag, area))
            self._pinned = True

    def mouseReleaseEvent(self, event):
        self._drag = None

    def hideEvent(self, event):
        self._drag = None
        super().hideEvent(event)

    def paintEvent(self, event):
        colors = palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(colors['hairline'], 1))
        painter.setBrush(colors['sheet'])
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 12, 12)
        painter.end()
