"""Shared controls for the library and review page. No media backend at import time."""
from dataclasses import dataclass
from html import escape
import re

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton,
                               QStyle, QStyledItemDelegate, QToolTip, QWidget)

from app.common.qfluentwidgets import (FluentIcon, TransparentToolButton, ToolTipFilter, ToolTipPosition,
                                       isDarkTheme, qconfig, themeColor)


def clock_text(ms, precise=False):
    seconds, rest = divmod(max(0, int(ms)), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    result = (f'{hours}:' if hours else '') + f'{minutes:02}:{seconds:02}'
    return result + (f'.{rest:03}' if precise else '')


def clock_value(text):
    pattern = r'(?:(\d{1,3}):)?([0-5]?\d):([0-5]\d)(?:\.(\d{1,3}))?'
    match = re.fullmatch(pattern, text.strip(), flags=re.ASCII)
    if not match:
        raise ValueError("Expected minutes and seconds")
    hours, minutes, seconds, rest = match.groups()
    return ((int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int((rest or '').ljust(3, '0'))


class _Hint(ToolTipFilter):
    """
    Its tooltip belongs to the window the widget is in and is deleted with it. The player's controls
    move to the full screen and back, so each tooltip lives only while it is shown.
    """

    def eventFilter(self, obj, event):
        if event.type() == QEvent.ToolTipChange and self._tooltip is not None:
            self._tooltip.setText(obj.toolTip())
        return super().eventFilter(obj, event)

    def hideToolTip(self):
        super().hideToolTip()
        if self._tooltip is not None:
            self._tooltip.deleteLater()
            self._tooltip = None


def hint(widget, text):
    widget.setToolTip(text)
    widget.installEventFilter(_Hint(widget, 450, ToolTipPosition.TOP))


def tool(icon, text, clicked):
    button = TransparentToolButton(icon)
    button.setFixedSize(34, 34)
    hint(button, text)
    button.setAccessibleName(text)
    button.clicked.connect(clicked)
    return button


def _color(light, dark):
    return QColor(dark if isDarkTheme() else light)


def ink():
    return _color('#1e2731', '#f3f5f8')


def subtext():
    return _color('#586777', '#b4becb')


def tone(kind):
    if kind in ('death', 'mistake'):
        return _color('#b43c46', '#ff9192')
    if kind in ('kill', 'clip'):
        return _color('#007362', '#56d6b5')
    if kind in ('assist', 'favorite'):
        return _color('#8f6009', '#f4bf62')
    if kind in ('dragon', 'herald', 'baron', 'turret', 'inhibitor'):
        return _color('#7050aa', '#c3a1ff')
    return _color('#126dad', '#7acbff')


def _font(size, bold=False):
    font = QFont('Segoe UI')
    font.setPixelSize(size)
    font.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return font


def _line(painter, rect, text, font, color, align=Qt.AlignLeft, middle=False):
    painter.setFont(font)
    painter.setPen(color)
    shown = QFontMetrics(font).elidedText(text, Qt.ElideMiddle if middle else Qt.ElideRight,
                                          max(0, int(rect.width())))
    painter.drawText(rect, align | Qt.AlignVCenter | Qt.TextSingleLine, shown)


@dataclass(frozen=True)
class Row:
    title: str
    detail: str
    data: object
    badge: str = ''
    kind: str = ''
    icon: FluentIcon = FluentIcon.MOVIE
    delete: str = ''


class _DeleteButton(QPushButton):
    def __init__(self, text, view):
        super().__init__(view.deleteIcon, text)
        self.view = view
        self.setFocusPolicy(Qt.StrongFocus)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        point = self.mapTo(self.view.viewport(), self.rect().center())
        self.view.scrollTo(self.view.indexAt(point))

    def keyPressEvent(self, event):
        # The selected row can differ from the button reached by tabbing.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Delete):
            self.click()
            return
        super().keyPressEvent(event)


class _Delegate(QStyledItemDelegate):
    def __init__(self, parent, compact):
        super().__init__(parent)
        self.compact = compact
        self.heading = _font(14, True)
        self.detail = _font(12)
        self.badge = _font(13, True)

    def sizeHint(self, option, index):
        return QSize(100, 62 if self.compact else 78)

    def paint(self, painter, option, index):
        row = index.data(Qt.UserRole)
        if row is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        bounds = QRectF(option.rect).adjusted(1, 3, -3, -3)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        bg = _color('#ffffff', '#303033')
        accent = tone(row.kind) if row.kind else themeColor()
        if selected or hover:
            bg = _color('#eaf4fb', '#353f49') if selected else _color('#f9fbfc', '#373739')
        painter.setBrush(bg)
        painter.setPen(QPen(accent if selected else _color('#e2e5ea', '#404044'), 1))
        painter.drawRoundedRect(bounds, 8, 8)
        cy = bounds.center().y()
        if self.compact:
            start = bounds.left() + 11
            painter.setPen(Qt.NoPen)
            painter.setBrush(accent)
            painter.drawRoundedRect(QRectF(start, cy - 12, 3, 24), 1.5, 1.5)
            width = QFontMetrics(self.badge).horizontalAdvance(row.badge) + 8
            _line(painter, QRectF(start + 11, cy - 11, width, 22), row.badge, self.badge, accent)
            x, end = start + width + 15, bounds.right() - 10
        else:
            x, end = bounds.left() + 72, bounds.right() - 24
            tile = QRectF(bounds.left() + 16, cy - 21, 42, 42)
            tint = QColor(accent)
            tint.setAlpha(26)
            painter.setPen(Qt.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(tile, 9, 9)
            row.icon.render(painter, tile.adjusted(11, 11, -11, -11))
            FluentIcon.CHEVRON_RIGHT.render(painter, QRectF(end - 5, cy - 6, 12, 12))
            if row.delete:
                actions = self.parent().indexWidget(index)
                if actions:
                    end = bounds.right() - actions.sizeHint().width() - 12
            if row.badge:
                badge_width = min(210, QFontMetrics(self.badge).horizontalAdvance(row.badge) + 4)
                _line(painter, QRectF(end - badge_width - 19, cy - 11, badge_width, 22),
                      row.badge, self.badge, tone(row.kind), Qt.AlignRight)
                end -= badge_width + 32
        r = QRectF(x, cy - (20 if row.detail else 11), max(0, end - x), 22)
        _line(painter, r, row.title, self.heading, ink(), middle=not self.compact)
        if row.detail:
            _line(painter, r.translated(0, 20), row.detail, self.detail, subtext())
        painter.restore()


class ReviewList(QListWidget):
    chosen = Signal(object)
    deleteRequested = Signal(object)

    def __init__(self, compact=False):
        super().__init__()
        self.setFrameShape(QFrame.NoFrame)
        self._theme()
        qconfig.themeChangedFinished.connect(self._theme)
        self.setItemDelegate(_Delegate(self, compact))
        self.setMouseTracking(True)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.itemClicked.connect(self._choose)

    def _theme(self):
        # Share the icon and style across a whole page of keyboard-accessible actions.
        background, border, hover, focus = (('#3c3c3f', '#525257', '#484850', '#7acbff') if isDarkTheme()
                                            else ('#ffffff', '#d9dde2', '#eef5fa', '#126dad'))
        self.setStyleSheet('QListWidget {background: transparent; border: none; outline: none;}'
                           f'QPushButton {{background: {background}; color: {ink().name()}; border: 1px solid {border};'
                           'border-radius: 5px; padding: 6px 12px; font-size: 14px; outline: none;}'
                           f'QPushButton:hover {{background: {hover};}}'
                           f'QPushButton:focus {{border: 2px solid {focus}; padding: 5px 11px;}}')
        self.deleteIcon = FluentIcon.DELETE.icon()
        for button in self.findChildren(_DeleteButton):
            button.setIcon(self.deleteIcon)

    def event(self, event):
        # Reached with Tab, the list keeps the keys it moves and opens a row with
        if (event.type() == QEvent.ShortcutOverride and event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter)
                and not event.modifiers() & ~Qt.KeypadModifier):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete and self.currentItem():
            row = self.currentItem().data(Qt.UserRole)
            if row.delete:
                self.deleteRequested.emit(row.data)
                return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentItem():
            self._choose(self.currentItem())
            return
        super().keyPressEvent(event)

    def _choose(self, item):
        self.chosen.emit(item.data(Qt.UserRole).data)

    def _actions(self, index):
        widget = self.itemWidget(self.item(index))
        return widget.findChild(_DeleteButton) if widget else None

    def _keys(self):
        return [self.item(i).data(Qt.UserRole).data.key for i in range(self.count())]

    def refill(self, rows):
        """fill() that keeps the scrolled place, the current row and a focused button, by the entries' keys."""
        old, current, bar = self._keys(), self.currentRow(), self.verticalScrollBar()
        focused = next((i for i in range(len(old)) if (button := self._actions(i)) and button.hasFocus()), -1)
        height = max(1, self.sizeHintForRow(0))
        top, rest = divmod(bar.value(), height)
        self.fill(rows)
        new = {key: i for i, key in enumerate(self._keys())}
        if current >= 0:
            self.setCurrentRow(new.get(old[current], -1))
        if focused >= 0 and old[focused] in new:
            self._actions(new[old[focused]]).setFocus()
        self.doItemsLayout()
        bar.setValue(next((new[key] * height + rest for key in old[top:] if key in new), 0))

    def fill(self, rows):
        self.setUpdatesEnabled(False)
        try:
            self.clear()
            for row in rows:
                item = QListWidgetItem()
                item.setData(Qt.UserRole, row)
                description = ' · '.join(x for x in (row.badge, row.title, row.detail) if x)
                item.setData(Qt.AccessibleTextRole, description)
                item.setToolTip(escape(description))
                self.addItem(item)
                if row.delete:
                    actions = QWidget()
                    layout = QHBoxLayout(actions)
                    layout.setContentsMargins(0, 0, 44, 0)
                    layout.addStretch()
                    button = _DeleteButton(row.delete, self)
                    button.setAccessibleName(row.delete + ' · ' + description)
                    button.clicked.connect(lambda checked=False, data=row.data: self.deleteRequested.emit(data))
                    layout.addWidget(button)
                    self.setItemWidget(item, actions)
        finally:
            self.setUpdatesEnabled(True)


class ReviewScrubber(QWidget):
    """
    The progress bar. Two lanes separate automatic events from notes and non-destructive ranges.

    A click asks for a place with `seek`. While the pointer drags the handle, `held` is true and
    `drag` reports each place; letting go asks for the last one with `seek`.
    """
    seek = Signal(int)
    drag = Signal(int)
    holding = Signal(bool)

    def __init__(self):
        super().__init__()
        self.duration = 0
        self.position = 0
        self.points = ()
        self.loop = None  # the repeated part, (from, until) in ms
        self.held = False
        self._hover = None  # x of the pointer
        self._pressed = 0
        self.setFixedHeight(60)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(self.tr("Recording timeline"))
        self.setCursor(Qt.PointingHandCursor)

    def setTime(self, position, duration):
        self.duration = duration
        if not self.held:
            self.position = position
        self.update()

    def _hold(self, held):
        if held != self.held:
            self.held = held
            self.holding.emit(held)

    def _x(self, ms):
        return 9 + max(1, self.width() - 18) * min(1, max(0, ms / max(self.duration, 1)))

    def _ms(self, x):
        return min(self.duration, max(0, round((x - 9) / max(1, self.width() - 18) * self.duration)))

    def _pick(self, point):
        lane = 0 if point.y() < 24 else 1 if point.y() > 37 else None
        if lane is not None:
            nearest = min((entry for entry in self.points if entry[0] == lane),
                          key=lambda v: abs(self._x(v[1]) - point.x()), default=None)
            if nearest and abs(self._x(nearest[1]) - point.x()) < 7:
                return nearest[1], nearest[4]
        return self._ms(point.x()), ''

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.duration:
            self._pressed = event.position().x()
            self.seek.emit(self._pick(event.position())[0])

    def mouseMoveEvent(self, event):
        if not self.duration:
            return
        self._hover = event.position().x()
        if event.buttons() & Qt.LeftButton:
            # A click on a marker stays on it when the hand trembles
            if not self.held and abs(self._hover - self._pressed) < 4:
                return
            ms, label = self._ms(self._hover), ''
            self._hold(True)
            self.position = ms
            self.drag.emit(ms)
        else:
            self._hold(False)
            ms, label = self._pick(event.position())
        self.update()
        QToolTip.showText(event.globalPosition().toPoint(), escape(f'{clock_text(ms)}  {label}'), self)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.held:
            self.seek.emit(self.position)
            self._hold(False)

    def leaveEvent(self, event):
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._hold(False)
        super().hideEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Left, Qt.Key_Right):
            step = -5000 if event.key() == Qt.Key_Left else 5000
            self.seek.emit(max(0, min(self.duration, self.position + step)))
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        # thicker under the pointer
        height = 5 if self._hover is None and not self.held else 8
        top = 29.5 - height / 2
        painter.setBrush(_color('#ced5dd', '#54585f'))
        painter.drawRoundedRect(QRectF(9, top, max(1, self.width() - 18), height), height / 2, height / 2)
        x = self._x(self.position)
        painter.setBrush(themeColor())
        painter.drawRoundedRect(QRectF(9, top, max(0, x - 9), height), height / 2, height / 2)
        if self.loop:
            start, end = map(self._x, self.loop)
            painter.setBrush(_color('#d97706', '#ffb454'))
            painter.drawRect(QRectF(start, 28, max(2, end - start), 3))
            for edge in (start, end):
                painter.drawRect(QRectF(edge - 1, 22, 2, 15))
        if self._hover is not None and self.duration:
            painter.setBrush(subtext())
            painter.drawRect(QRectF(self._x(self._ms(self._hover)) - 0.5, 21, 1, 17))
        for lane, ms, end, kind, _ in self.points:
            if ms > self.duration:
                continue
            pos = self._x(ms)
            painter.setBrush(tone(kind))
            if end is not None:
                painter.drawRoundedRect(QRectF(pos, 39, max(4, self._x(end) - pos), 7), 3, 3)
            else:
                painter.drawRoundedRect(QRectF(pos - 2, 10 if lane == 0 else 38, 4, 11), 2, 2)
        painter.setBrush(themeColor())
        painter.setPen(QPen(_color('#ffffff', '#202020'), 2))
        painter.drawEllipse(QPointF(x, 29.5), 7.5, 7.5)
        painter.end()
