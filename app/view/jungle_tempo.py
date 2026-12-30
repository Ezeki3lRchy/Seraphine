"""First takedown and team objectives from the filtered jungle history."""

from collections import Counter
from html import escape

from PySide6.QtCore import QEvent, QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QSizePolicy, QStyle, QToolTip, QVBoxLayout, QWidget)

from app.common.qfluentwidgets import isDarkTheme, qconfig
from app.components.design_tokens import numberFont, palette, textFont, tint
from app.components.paint import drawText
from app.components.elided_text import ElidedText
from app.lol.jungle import ANALYSIS_MINUTES
from app.lol.jungle_routes import OBJECTIVES, RESOURCE_MINUTES, objectiveMedian
from app.view.jungle_labels import clock, eventName, gameCount, gameName, objectiveName

_MARKS = {
    'kill': ('×', '#00766a', '#7ef4cc'),
    'dragon': ('◆', '#95550d', '#ffcb75'),
    'grub': ('●', '#7450a4', '#d0abff'),
    'herald': ('▲', '#325da5', '#78beff'),
    'baron': ('■', '#9d3d6f', '#ffa6cb'),
}
_AXIS_SECONDS = RESOURCE_MINUTES * 60
_ROUTE_SECONDS = ANALYSIS_MINUTES * 60
_NAME_WIDTH = 154
_OBJECTIVE_WIDTH = 130
_ROW_HEIGHT = 43
_CHIP_COLUMNS = 3


def _kind(event):
    return 'kill' if event.kind == 'assist' else event.kind


def _style(kind, dark):
    symbol, light, night = _MARKS[kind]
    return symbol, QColor(night if dark else light)


def _rail(width):
    return 9 + _NAME_WIDTH, width - _OBJECTIVE_WIDTH - 8


def _xFor(seconds, left, right):
    return left + (right - left) * seconds / _AXIS_SECONDS


def _ticks(left, right):
    step = 5 if right - left >= 300 else 10
    return range(0, RESOURCE_MINUTES + 1, step)


def _elide(text, rect, font):
    return QFontMetrics(font).elidedText(text, Qt.ElideRight, max(0, int(rect.width())))


def _caption(text, name='routeMuted', *, wrap=False):
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    return label


def _button(text, name='routeChoice'):
    button = QPushButton(text)
    button.setObjectName(name)
    button.setCursor(Qt.PointingHandCursor)
    button.setAutoDefault(False)
    return button


class _EventButton(QPushButton):
    def __init__(self, text):
        super().__init__(text)
        self.setObjectName("routeChoice")
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoDefault(False)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def initStyleOption(self, option):
        super().initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SE_PushButtonContents, option, self)
        option.text = QFontMetrics(self.font()).elidedText(self.text(), Qt.ElideMiddle, rect.width())


class _TempoAxis(QWidget):
    def __init__(self, gameText, objectiveText, parent=None):
        super().__init__(parent)
        self.setFixedHeight(28)
        self.gameText = gameText
        self.objectiveText = objectiveText
        self.rowWidth = 0

    def paintEvent(self, event):
        pal = palette()
        painter = QPainter(self)
        width = self.rowWidth or self.width()
        left, right = _rail(width)
        font = textFont(12)
        drawText(painter, QRectF(10, 0, _NAME_WIDTH - 10, self.height()),
                 self.gameText, font, pal['muted'])
        amount = QFontMetrics(numberFont(12)).horizontalAdvance("30:00")
        for minute in _ticks(left, right):
            x = _xFor(minute * 60, left, right)
            drawText(painter, QRectF(x - amount, 0, 2 * amount, self.height()),
                     clock(minute * 60), numberFont(12), pal['muted'], Qt.AlignCenter)
        objective = QRectF(right + 21, 0, width - right - 31, self.height())
        drawText(painter, objective, _elide(self.objectiveText, objective, font),
                 font, pal['muted'], Qt.AlignRight | Qt.AlignVCenter)
        painter.end()


class _GameRail(QAbstractButton):
    """One keyboard-selectable row. Points represent events at their original times."""

    def __init__(self, game, names, missingText, parent=None):
        super().__init__(parent)
        self.game = game
        self.events = game.milestones()
        self.championName = names.get(game.champion) or str(game.champion)
        self._missingText = missingText
        self._objectiveText = (f"{clock(game.resources[0].seconds)} · {objectiveName(game.resources[0].kind)}"
                               if game.resources else "—")
        self._hits = []
        self.setText(gameName(game, names))
        self.setAccessibleName(self.text())
        self.setAccessibleDescription(
            ", ".join(f"{clock(e.seconds)} · {eventName(e)}" for e in self.events) or missingText)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCheckable(True)
        self.setFixedHeight(_ROW_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_Hover)

    def setSelected(self, selected):
        self.setChecked(selected)
        self.update()

    def nextCheckState(self):
        # The parent applies the shared selection, also when picking an event on the map.
        pass

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.isAutoRepeat():
            event.accept()
            self.click()
        else:
            super().keyPressEvent(event)

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            message = next((f"{clock(e.seconds)} · {eventName(e)}"
                            for bounds, e in self._hits if bounds.contains(QPointF(event.pos()))),
                           f"{self.accessibleName()}\n{self.accessibleDescription()}")
            QToolTip.showText(event.globalPos(), "<qt>" + escape(message).replace("\n", "<br>") + "</qt>", self)
            return True
        return super().event(event)

    def _markCenters(self, left, right):
        # Stack nearby marks vertically while preserving their exact time on the x axis.
        # There are at most five events per row, one per objective and one takedown.
        groups = []
        for event in self.events:
            x = _xFor(event.seconds, left, right)
            if groups and x - groups[-1][-1][0] < 12:
                groups[-1].append((x, event))
            else:
                groups.append([(x, event)])
        for group in groups:
            top = (self.height() - (len(group) - 1) * 9) / 2
            for i, (x, event) in enumerate(group):
                yield QPointF(x, top + i * 9), event

    def paintEvent(self, event):
        dark = isDarkTheme()
        pal = palette(dark)
        accent = _style('kill', dark)[1]
        base = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        height = self.height()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        selected = self.isChecked()
        if selected or self.underMouse():
            painter.setPen(Qt.NoPen)
            painter.setBrush(tint(accent, (35 if dark else 24) if selected else 13))
            painter.drawRoundedRect(base, 5, 5)
        if self.hasFocus():
            painter.setPen(QPen(accent, 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(base, 5, 5)

        painter.setPen(QPen(pal['hairline'], 1))
        painter.drawLine(QLineF(base.left() + 1, base.bottom(), base.right() - 1, base.bottom()))
        left, right = _rail(self.width())
        for minute in _ticks(left, right):
            x = _xFor(minute * 60, left, right)
            painter.drawLine(QLineF(x, 0, x, height - 2))
        painter.drawLine(QLineF(left, height / 2, right, height / 2))

        self._hits = []
        font = textFont(13, selected)
        number = QRectF(9, (height - 22) / 2, 28, 22)
        painter.setBrush(tint(accent, 56 if selected else 26))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(number, 5, 5)
        drawText(painter, number, str(self.game.number), numberFont(13), accent, Qt.AlignCenter)
        nameRect = QRectF(number.right() + 8, 0, left - number.right() - 24, height)
        drawText(painter, nameRect, _elide(self.championName, nameRect, font), font, pal['ink'])
        objectiveRect = QRectF(right + 21, 0, self.width() - right - 31, height)
        drawText(painter, objectiveRect, _elide(self._objectiveText, objectiveRect, font),
                 font, pal['ink'], Qt.AlignRight | Qt.AlignVCenter)
        if not self.events:
            mid = QRectF(left, 0, right - left, height)
            painter.fillRect(QRectF(mid.center().x() - 53, mid.center().y() - 8, 106, 16), pal['sheet'])
            drawText(painter, mid, _elide(self._missingText, mid, textFont(12)),
                     textFont(12), pal['muted'], Qt.AlignCenter)
        for point, entry in self._markCenters(left, right):
            self._paintMark(painter, point, entry, dark)
            self._hits.append((QRectF(point.x() - 6, point.y() - 4, 12, 8), entry))
        painter.end()

    @staticmethod
    def _paintMark(painter, point, event, dark):
        kind = _kind(event)
        _, color = _style(kind, dark)
        x, y = point.x(), point.y()
        painter.setBrush(color)
        painter.setPen(Qt.NoPen)
        if kind == 'kill':
            painter.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QLineF(x - 3.3, y - 3.3, x + 3.3, y + 3.3))
            painter.drawLine(QLineF(x - 3.3, y + 3.3, x + 3.3, y - 3.3))
        elif kind == 'dragon':
            painter.drawPolygon(QPolygonF([QPointF(x, y - 4), QPointF(x + 4, y),
                                           QPointF(x, y + 4), QPointF(x - 4, y)]))
        elif kind == 'herald':
            painter.drawPolygon(QPolygonF([QPointF(x, y - 4), QPointF(x + 4.6, y + 4), QPointF(x - 4.6, y + 4)]))
        elif kind == 'baron':
            painter.drawRect(QRectF(x - 4, y - 4, 8, 8))
        else:
            painter.drawEllipse(point, 4, 4)


class JungleTempo(QWidget):
    """Compare the currently filtered games without fetching additional timelines."""

    gamePicked = Signal(int)
    eventPicked = Signal(object)
    routePicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []
        self._cohort = ()
        self._selected = None
        self._details = []
        self._empty = self.tr("No record")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        summary = QFrame()
        summary.setObjectName("routeInset")
        summaryLayout = QHBoxLayout(summary)
        summaryLayout.setContentsMargins(12, 8, 12, 9)
        summaryLayout.setSpacing(12)
        self._counts = self._metric(summaryLayout, self.tr("First team objective"), 5)
        self._dragon = self._metric(summaryLayout, self.tr("Median first dragon"), 3)
        self._grubs = self._metric(summaryLayout, self.tr("Median first grubs"), 3)
        layout.addWidget(summary)

        head = QHBoxLayout()
        head.addWidget(_caption(self.tr("First events by game"), 'routeHeading', wrap=True))
        # Each marker stays with its name, but the five keys can flow onto another line.
        self._legend = _caption('', wrap=True)
        self._legend.setTextFormat(Qt.RichText)
        self._legend.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(self._legend, 1)
        layout.addLayout(head)

        self._scroll = QScrollArea()
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setObjectName("routeTempoScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setMinimumHeight(_ROW_HEIGHT * 2)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        content = QWidget()
        content.setObjectName("routeTempoRows")
        content.setAutoFillBackground(False)
        self._rowLayout = QVBoxLayout(content)
        self._rowLayout.setContentsMargins(0, 0, 0, 0)
        self._rowLayout.setSpacing(0)
        self._rowLayout.addStretch()
        self._scroll.setWidget(content)
        self._axis = _TempoAxis(self.tr("Game"), self.tr("First objective"))
        self._scroll.viewport().installEventFilter(self)
        table = QVBoxLayout()
        table.setSpacing(0)
        table.addWidget(self._axis)
        table.addWidget(self._scroll, 1)
        layout.addLayout(table, 1)

        active = QHBoxLayout()
        self._match = _caption('', 'routeHeading')
        self._matchText = ElidedText(self._match)
        active.addWidget(self._match, 1)
        self._route = _button(self.tr("View route"), "routeLink")
        self._route.clicked.connect(self.routePicked)
        active.addWidget(self._route)
        layout.addLayout(active)
        self._chipLayout = QGridLayout()
        self._chipLayout.setSpacing(5)
        for col in range(_CHIP_COLUMNS):
            self._chipLayout.setColumnStretch(col, 1)
        layout.addLayout(self._chipLayout)
        qconfig.themeChanged.connect(self._themeChanged)
        self._themeChanged()

    @staticmethod
    def _metric(layout, title, stretch):
        column = QVBoxLayout()
        column.setSpacing(3)
        column.addWidget(_caption(title, wrap=True))
        value = _caption('', 'routeAccent', wrap=True)
        column.addWidget(value)
        layout.addLayout(column, stretch)
        return value

    def _themeChanged(self):
        dark = isDarkTheme()
        keys = []
        for kind in _MARKS:
            mark, color = _style(kind, dark)
            name = self.tr("First takedown") if kind == 'kill' else objectiveName(kind)
            label = escape(name).replace(' ', '&nbsp;')
            keys.append(f'<span style="color:{color.name()}; font-weight:700">{mark}</span>&nbsp;{label}')
        self._legend.setText(' &nbsp; '.join(keys))
        self._axis.update()
        for row in self._rows:
            row.update()

    def eventFilter(self, source, event):
        if event.type() == QEvent.Resize and source is self._scroll.viewport():
            # Keep the axis aligned when Qt adds or removes a vertical scroll bar.
            self._axis.rowWidth = event.size().width()
            self._axis.update()
        return super().eventFilter(source, event)

    def setHistory(self, history, championNames):
        games = history.games
        cohort = tuple((g, championNames.get(g.champion)) for g in games)
        if cohort != self._cohort:
            self._cohort = cohort
            counts = Counter(g.firstObjective() for g in games)
            entries = [f"{objectiveName(kind)} · {gameCount(counts[kind])}"
                       for kind in OBJECTIVES if counts[kind]]
            if counts[None]:
                entries.append(f"{self._empty} · {gameCount(counts[None])}")
            self._counts.setText("   ".join(e.replace(" ", "\u00a0") for e in entries) or self._empty)
            for kind, label in (('dragon', self._dragon), ('grub', self._grubs)):
                time, n = objectiveMedian(games, kind)
                label.setText(f"{clock(time)} · {gameCount(n)}" if n else self._empty)
            self._setRows(games, championNames)

        selected = history.current
        for row in self._rows:
            if row.game is selected:
                if not row.isChecked():
                    row.setSelected(True)
                    self._scroll.ensureWidgetVisible(row, 0, 4)
            elif row.isChecked():
                row.setSelected(False)
        # Keep the buttons stable when the other tabs refresh with the same selection.
        display = gameName(selected, championNames)
        if self._selected != (selected, display):
            self._selected = selected, display
            self._matchText.setText(display)
            self._setDetails(selected.milestones())

    def _setRows(self, games, names):
        focused = next((row.game.number for row in self._rows if row.hasFocus()), None)
        for row in self._rows:
            self._rowLayout.removeWidget(row)
            row.hide()
            row.deleteLater()
        self._rows = []
        for game in games:
            row = _GameRail(game, names, self._empty)
            row.clicked.connect(lambda _checked, number=game.number: self.gamePicked.emit(number))
            self._rowLayout.insertWidget(self._rowLayout.count() - 1, row)
            self._rows.append(row)
            if game.number == focused:
                row.setFocus()

    def _setDetails(self, events):
        for item in self._details:
            self._chipLayout.removeWidget(item)
            item.hide()
            item.deleteLater()
        self._details = []
        for event in events:
            symbol, _, _ = _MARKS[_kind(event)]
            label = f"{symbol}  {eventName(event)} · {clock(event.seconds)}"
            if event.seconds <= _ROUTE_SECONDS:
                item = _EventButton(label + '  ›')
                item.setAccessibleName(
                    self.tr("View %1 on the route").replace("%1", f"{eventName(event)} · {clock(event.seconds)}"))
                item.setToolTip(item.accessibleName())
                item.clicked.connect(lambda _checked, event=event: self.eventPicked.emit(event))
            else:
                item = _caption(label, wrap=True)
            row, column = divmod(len(self._details), _CHIP_COLUMNS)
            self._chipLayout.addWidget(item, row, column)
            self._details.append(item)
        if not events:
            label = _caption(self._empty)
            self._chipLayout.addWidget(label, 0, 0)
            self._details.append(label)
