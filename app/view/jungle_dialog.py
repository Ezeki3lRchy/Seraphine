"""Interactive scouting report for completed games. No game-state polling or nested event loop."""
from functools import partial
from math import ceil

from PySide6.QtCore import Qt, QEvent, QRectF, QSignalBlocker, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QSizePolicy, QSlider, QStackedWidget,
                               QVBoxLayout, QWidget)

from app.common.qfluentwidgets import isDarkTheme
from app.common.style_sheet import StyleSheet
from app.components.design_tokens import palette, textFont, tint
from app.components.elided_text import ElidedComboBox, ElidedText
from app.components.jungle_map import JungleMap
from app.components.paint import drawText
from app.lol.jungle import ANALYSIS_MINUTES
from app.lol.jungle_routes import OBJECTIVES, PERIODS, PITS, ZONES, firstDragonRecord, phaseOf

from .jungle_card import marker, openingMap
from .jungle_labels import allChampions, campName, clock, eventName, gameCount, gameName, sideName, zoneName
from .jungle_tempo import JungleTempo


def _label(text='', style='routeMuted', wrap=False):
    label = QLabel(text)
    label.setObjectName(style)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    return label


def _button(text, action, style='routeChoice', *, check=False):
    button = QPushButton(text)
    button.setObjectName(style)
    button.setCheckable(check)
    button.setAutoDefault(False)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(lambda: action())
    return button


class _RoutePicker(ElidedComboBox):
    """Fluent's button opens with the mouse. Also allow direct keyboard selection."""

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_F4) or (
                key == Qt.Key_Down and event.modifiers() & Qt.AltModifier):
            event.accept()
            if not event.isAutoRepeat():
                self._toggleComboMenu()
            return
        targets = {Qt.Key_Up: self.currentIndex() - 1, Qt.Key_Down: self.currentIndex() + 1,
                   Qt.Key_Home: 0, Qt.Key_End: self.count() - 1}
        if key in targets:
            self.setCurrentIndex(max(0, min(self.count() - 1, targets[key])))
            event.accept()
            return
        super().keyPressEvent(event)


def _combo(name, width):
    box = _RoutePicker()
    box.setAutoDefault(False)
    box.setAccessibleName(name)
    box.setFixedWidth(width)
    return box


def _options(box, options, current):
    with QSignalBlocker(box):
        if [(box.itemData(i), box.itemText(i)) for i in range(box.count())] != options:
            box.clear()
            for key, text in options:
                box.addItem(text, userData=key)
        box.setCurrentIndex(box.findData(current))


def _rule():
    rule = QFrame()
    rule.setObjectName('routeRule')
    rule.setFixedHeight(1)
    return rule


def _scroll():
    area = QScrollArea()
    area.setObjectName('routeScroll')
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setWidgetResizable(True)
    area.setFocusPolicy(Qt.NoFocus)
    return area


def _pane(layout):
    page = QWidget()
    page.setObjectName('routePane')
    page.setLayout(layout)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    return page


class _CampButton(QAbstractButton):
    def __init__(self, key, count, total):
        super().__init__()
        self.count = count
        self.total = total
        self.setText(campName(key))
        self.setToolTip(f"{self.text()} · {count}/{total}")
        self.setAccessibleName(self.toolTip())
        self.setFixedHeight(36)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover)
        self.camp = key.removeprefix('invade:')

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        dark = isDarkTheme()
        pal = palette(dark)
        accent = QColor('#80e1ca' if dark else '#006e64')
        color = QColor({'red': '#ed836f' if dark else '#c95345', 'blue': '#80baff' if dark else '#3472b9',
                        'raptors': '#ffcb75' if dark else '#a36619',
                        'wolves': '#c391ee' if dark else '#8655ac'}.get(self.camp, pal['muted']))
        p.setPen(QPen(accent, 1) if self.hasFocus() else Qt.NoPen)
        p.setBrush(tint(accent, 40 if self.isChecked() else 18 if self.underMouse() else 0))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)
        height = self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(QRectF(10, height/2-4, 8, 8))
        font = textFont(13, self.isChecked())
        text = QFontMetrics(font).elidedText(self.text(), Qt.ElideRight, max(1, self.width()-166))
        ink = accent if self.isChecked() else pal['ink']
        drawText(p, QRectF(26, 0, self.width()-166, height), text, font, ink)
        left = self.width() - 132
        p.setPen(Qt.NoPen)
        p.setBrush(tint(pal['muted'], 49))
        p.drawRoundedRect(QRectF(left, height/2-2.5, 64, 5), 2.5, 2.5)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(left, height/2-2.5, 64*self.count/self.total, 5), 2.5, 2.5)
        drawText(p, QRectF(self.width()-66, 0, 42, height), f"{self.count}/{self.total}", font, ink, Qt.AlignCenter)
        if self.isChecked():
            drawText(p, QRectF(self.width()-25, 0, 21, height), '✓', textFont(13, True), accent, Qt.AlignCenter)
        p.end()


class _Openings(QWidget):
    """Opening camp and zone are independent filters. The number on the map is a game."""

    campPicked = Signal(object)
    minutePicked = Signal(int)
    areaPicked = Signal(object)
    gamePicked = Signal(int)
    viewGames = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        header = QHBoxLayout()
        header.addWidget(_label(self.tr("Start at 1:00"), 'routeHeading'))
        header.addStretch()
        self.allStarts = _button('', lambda: self.campPicked.emit(None), 'routeLink', check=True)
        header.addWidget(self.allStarts)
        layout.addLayout(header)
        self.camps = _scroll()
        layout.addWidget(self.camps, 2)
        layout.addWidget(_rule())

        times = QHBoxLayout()
        times.setSpacing(5)
        times.addWidget(_label(self.tr("Position"), 'routeHeading'))
        times.addStretch()
        self.timeButtons = {}
        for minute in (2, 3, 4):
            button = _button(f"{minute}:00", partial(self.minutePicked.emit, minute), check=True)
            times.addWidget(button)
            self.timeButtons[minute] = button
        self.later = _combo(self.tr("Later minutes"), 90)
        self.later.setPlaceholderText(self.tr("More"))
        for minute in range(5, ANALYSIS_MINUTES+1):
            self.later.addItem(f"{minute}:00", userData=minute)
        self.later.currentIndexChanged.connect(self._pickLater)
        times.addWidget(self.later)
        layout.addLayout(times)
        columns = QHBoxLayout()
        columns.addWidget(_label(self.tr("Area / game #")))
        columns.addStretch()
        self.rate = _label()
        columns.addWidget(self.rate)
        layout.addLayout(columns)
        self.zones = _scroll()
        self.zones.setMinimumHeight(108)
        layout.addWidget(self.zones, 3)
        self.review = _button('', self.viewGames.emit, 'routePrimary')
        layout.addWidget(self.review)
        self.campButtons = {}
        self.zoneButtons = {}
        self._campOptions = None
        self._zoneOptions = None

    def _pickLater(self, index):
        if index >= 0:
            self.minutePicked.emit(self.later.itemData(index))

    def refresh(self, h, names):
        self.allStarts.setText(self.tr("All") + f" · {gameCount(len(h.pool))}")
        self.allStarts.setChecked(h.camp is None)
        if self._campOptions != list(h.camps.items()):
            self._campOptions = list(h.camps.items())
            self.campButtons = {}
            layout = QVBoxLayout()
            page = _pane(layout)
            layout.setSpacing(2)
            for key, count in self._campOptions:
                b = self.campButtons[key] = _CampButton(key, count, len(h.pool))
                b.clicked.connect(lambda checked=False, k=key: self.campPicked.emit(k))
                layout.addWidget(b)
            layout.addStretch()
            self.camps.setWidget(page)
            self.camps.setMinimumHeight(38 * min(3, len(h.camps)))
            self.camps.setMaximumHeight(38 * min(4, len(h.camps)))
        for key, button in self.campButtons.items():
            button.setChecked(h.camp == key)
        for minute, button in self.timeButtons.items():
            button.setChecked(minute == h.minute)
        with QSignalBlocker(self.later):
            self.later.setCurrentIndex(self.later.findData(h.minute))
        start, end = PERIODS[phaseOf(h.minute*60)]
        self.rate.setText(f"×  {start}–{end} " + self.tr("Same-area takedowns"))
        options = h.minute, tuple(h.fromCamp)
        if self._zoneOptions != options:
            self._zoneOptions = options
            self._buildZones(h, names)
        for key, b in self.zoneButtons.items():
            b.setChecked(h.area == key)
        self.review.setText(self.tr("View routes") + f"  ·  {gameCount(len(h.games))}   →")

    def _buildZones(self, h, names):
        layout = QVBoxLayout()
        page = _pane(layout)
        self.zoneButtons = {}
        for area in ZONES:
            games = h.at(area)
            if not games and area in ('base', 'missing'):
                continue
            row = QHBoxLayout()
            row.setSpacing(4)
            title = self.tr("Missing") if area == 'missing' else zoneName(area)
            toggle = self.zoneButtons[area] = _button(title + ('  ›' if games else ''),
                                                      partial(self.areaPicked.emit, area), 'routeLink', check=True)
            toggle.setEnabled(bool(games))
            toggle.setFixedWidth(94)
            row.addWidget(toggle)
            numbers = QGridLayout()
            numbers.setSpacing(3)
            involved = 0
            for i, game in enumerate(games):
                fought = game.foughtIn(h.minute)
                involved += bool(fought)
                label = str(game.number) + (' ×' if fought else '')
                b = _button(label, partial(self.gamePicked.emit, game.number), 'routeNumber')
                b.setFixedSize(35, 27)
                b.setToolTip(f"{gameName(game, names)} · {h.minute}:00 · {zoneName(area)}")
                b.setAccessibleName(b.toolTip())
                numbers.addWidget(b, i//4, i%4)
            row.addLayout(numbers)
            row.addStretch()
            row.addWidget(_label(f"{involved} / {len(games)}" if games and area not in ('base', 'missing')
                                 else "—", 'routeHeading'))
            layout.addLayout(row)
        layout.addStretch()
        self.zones.setMinimumHeight(min(145, 36 * len(self.zoneButtons)))
        self.zones.setWidget(page)


class _GameLog(QWidget):
    """Keep event identity, not just its time, when a takedown coincides with a sample."""

    picked = Signal(int)
    periodPicked = Signal(int)
    compare = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(0, 0, 0, 0)
        self.caption = _label('', 'routeAccent', wrap=True)
        self.category = _label()
        layout.addWidget(self.caption)
        layout.addWidget(self.category)
        controls = QHBoxLayout()
        self.periods = []
        for index, (start, end) in enumerate(PERIODS):
            b = _button(f"{start}–{end} " + self.tr("min"), partial(self.periodPicked.emit, index), check=True)
            controls.addWidget(b)
            self.periods.append(b)
        layout.addLayout(controls)
        self.scroll = _scroll()
        layout.addWidget(self.scroll, 1)
        bottom = QHBoxLayout()
        self.first = _label('', wrap=True)
        bottom.addWidget(self.first, 1)
        self.tempo = _button(self.tr("Compare objectives") + '  →', self.compare.emit, 'routeLink')
        bottom.addWidget(self.tempo)
        layout.addLayout(bottom)
        self._key = None

    def describe(self, game, event):
        if event.kind in OBJECTIVES:
            return self.tr("Team’s first %1").replace("%1", eventName(event))
        camp = game.campNear(event)
        if camp:
            return self.tr("Near %1").replace("%1", campName(camp))
        return eventName(event)

    def refresh(self, game, phase, entries, current):
        event = entries[current]
        self.caption.setText(f"{clock(event.seconds)}   {self.describe(game, event)}")
        if event.kind in OBJECTIVES:
            self.category.setText(self.tr("Team objective"))
        elif event.kind == 'position':
            self.category.setText(self.tr("Position sample"))
        else:
            self.category.setText(self.tr("Takedown location"))
        for index, button in enumerate(self.periods):
            button.setChecked(index == phase)
        if self._key != (game, phase):
            self._key = game, phase
            layout = QVBoxLayout()
            page = _pane(layout)
            layout.setSpacing(2)
            self.rows = []
            for i, e in enumerate(entries):
                mark = {'kill': '×', 'assist': '×', 'dragon': '◆', 'grub': '●',
                        'herald': '▲', 'baron': '■'}.get(e.kind, '•' if e.xy else '–')
                label = f"{clock(e.seconds)}     {mark}    {self.describe(game, e)}"
                b = _button(label, partial(self.picked.emit, i), 'routeSlot', check=True)
                b.setMinimumHeight(31)
                layout.addWidget(b)
                self.rows.append(b)
            layout.addStretch()
            self.scroll.setWidget(page)
            self.first.setText((self.tr("First takedown") + '  ' + clock(game.fights[0].seconds))
                               if game.fights else self.tr("No takedown by 14:00"))
        for i, b in enumerate(self.rows):
            b.setChecked(i == current)
        self.scroll.ensureWidgetVisible(self.rows[current], 0, 4)


class JungleDialog(QDialog):
    """Modeless and owned by one player column. All three tabs share the same scope."""

    OPENING, SINGLE, TEMPO = range(3)

    def __init__(self, history, names, player, parent=None):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(self.tr("Jungle routes") + (f" · {player}" if player else ""))
        self.history = history
        self.names = names
        self.tab = self.OPENING
        self._selected = None
        self.phase = 0
        self.entries = []
        self._owner = parent.window() if parent else None
        if self._owner is not None:
            self._owner.installEventFilter(self)
        self._build(player or '')
        StyleSheet.JUNGLE_ROUTES.apply(self)
        self._refresh()
        available = self.screen().availableGeometry()
        self.resize(min(856, available.width()-30), min(634, available.height()-60))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Hide and watched is self._owner and self.isVisible():
            self.close()
        return super().eventFilter(watched, event)

    def _build(self, player):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 13)
        outer.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(_label(self.tr("Jungle routes"), 'routeTitle'))
        who = _label()
        self.player = ElidedText(who, player)
        head.addWidget(who, 1)
        self.sides = {}
        for blue, style in ((True, 'routeBlue'), (False, 'routeRed')):
            b = self.sides[blue] = _button(sideName(blue), partial(self._side, blue), style, check=True)
            head.addWidget(b)
        self.champions = _combo(self.tr("Champion"), 207)
        self.champions.currentIndexChanged.connect(self._champion)
        head.addWidget(self.champions)
        outer.addLayout(head)

        nav = QHBoxLayout()
        nav.setSpacing(8)
        self.tabs = []
        for i, title in enumerate((self.tr("Opening paths"), self.tr("By game"), self.tr("Objectives"))):
            b = _button(title, partial(self._go, i), 'routeTab', check=True)
            nav.addWidget(b)
            self.tabs.append(b)
        nav.addStretch()
        self.count = _label()
        nav.addWidget(self.count)
        outer.addLayout(nav)
        outer.addWidget(_rule())

        self.filters = QWidget()
        filters = QHBoxLayout(self.filters)
        filters.setContentsMargins(0, 0, 0, 0)
        self.camps = _combo(self.tr("Opening camp"), 195)
        self.camps.currentIndexChanged.connect(lambda: self._camp(self.camps.currentData()))
        self.area = _button('', partial(self._zone, None), 'routeLink')
        self.games = _combo(self.tr("Historical game"), 225)
        self.games.currentIndexChanged.connect(lambda: self._openGame(self.games.currentData()))
        for w in (self.camps, self.area, self.games):
            filters.addWidget(w)
        self.windowText = _label()
        self._windowLabel = ElidedText(self.windowText, mode=Qt.ElideRight)
        self.windowText.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        filters.addWidget(self.windowText, 1)
        outer.addWidget(self.filters)
        self.content = QStackedWidget()
        outer.addWidget(self.content, 1)
        details = QHBoxLayout()
        pane = _pane(details)
        details.setSpacing(21)
        col = QVBoxLayout()
        col.setSpacing(7)
        self.map = JungleMap()
        self.map.setAccessibleName(self.tr("Historical positions"))
        self.map.selected.connect(self._mapPicked)
        col.addWidget(self.map, 1)
        self.scrub = QWidget()
        bar = QHBoxLayout(self.scrub)
        bar.setContentsMargins(0, 0, 0, 0)
        self.back = _button('‹', partial(self._step, -1))
        self.next = _button('›', partial(self._step, 1))
        self.back.setAccessibleName(self.tr("Previous minute"))
        self.next.setAccessibleName(self.tr("Next minute"))
        self.minute = QSlider(Qt.Horizontal)
        self.minute.setObjectName("routeMinute")
        self.minute.setAccessibleName(self.tr("Minute"))
        self.minute.setRange(1, ANALYSIS_MINUTES)
        self.minute.setPageStep(1)
        self.minute.valueChanged.connect(self._minute)
        for w in (self.back, self.next):
            w.setFixedSize(38, 30)
        bar.addWidget(self.back)
        bar.addWidget(self.minute, 1)
        bar.addWidget(self.next)
        col.addWidget(self.scrub)
        self.legend = _label('', wrap=True)
        self.legend.setAlignment(Qt.AlignCenter)
        col.addWidget(self.legend)
        details.addLayout(col, 11)
        self.sidePanel = QStackedWidget()
        self.sidePanel.setMinimumWidth(343)
        self.openings = _Openings()
        self.openings.campPicked.connect(self._camp)
        self.openings.minutePicked.connect(self._target)
        self.openings.areaPicked.connect(self._zone)
        self.openings.gamePicked.connect(self._openGame)
        self.openings.viewGames.connect(partial(self._go, self.SINGLE))
        self.sidePanel.addWidget(self.openings)
        self.log = _GameLog()
        self.log.picked.connect(self._select)
        self.log.periodPicked.connect(lambda index: self._minute(PERIODS[index][0]+1))
        self.log.compare.connect(partial(self._go, self.TEMPO))
        self.sidePanel.addWidget(self.log)
        details.addWidget(self.sidePanel, 10)
        self.content.addWidget(pane)
        self.tempo = JungleTempo()
        self.tempo.gamePicked.connect(self._pickTempo)
        self.tempo.eventPicked.connect(self._jump)
        self.tempo.routePicked.connect(partial(self._go, self.SINGLE))
        self.content.addWidget(self.tempo)
        outer.addWidget(_rule())
        foot = QHBoxLayout()
        self.note = _label('', wrap=True)
        foot.addWidget(self.note, 1)
        self.closeButton = _button(self.tr("Close"), self.close)
        self.closeButton.setMinimumWidth(76)
        foot.addWidget(self.closeButton)
        outer.addLayout(foot)

    def _side(self, blue):
        if blue != self.history.blue:
            self.history.pickSide(blue)
            self._selected = None
        self._refresh()

    def _champion(self, index):
        self.history.pickChampion(self.champions.itemData(index))
        self._selected = None
        self._refresh()

    def _camp(self, camp):
        self.history.pickCamp(camp)
        self._selected = None
        self._refresh()

    def _target(self, minute):
        self.history.pickMinute(minute)
        self._selected = None
        self._refresh()

    def _zone(self, area):
        self.history.pickArea(None if self.history.area == area else area)
        self._selected = None
        self._refresh()

    def _go(self, tab):
        if self.tab == self.OPENING and tab == self.SINGLE:
            self._selected = None
        self.tab = tab
        self._refresh()

    def _openGame(self, number):
        h = self.history
        if not any(g.number == number for g in h.games):
            h.pickArea(None)
        h.pickGame(number)
        self._selected = None
        self._go(self.SINGLE)

    def _pickTempo(self, number):
        self.history.pickGame(number)
        self._selected = None
        self._refresh()

    def _jump(self, event):
        # Resource rows after 14:00 have no position map. Keep the timeline visible.
        if event.seconds <= ANALYSIS_MINUTES * 60:
            self._selected = event
            self._go(self.SINGLE)

    def _mapPicked(self, key):
        if self.tab == self.OPENING:
            self._openGame(key)
        elif self.tab == self.SINGLE:
            self._select(key)

    def _step(self, direction):
        t = self._selected.seconds
        minute = int(t // 60) + 1 if direction > 0 else ceil(t / 60) - 1
        self._minute(max(1, min(ANALYSIS_MINUTES, minute)))

    def _minute(self, minute):
        entries = self.history.current.log(phaseOf(minute*60))
        self._selected = next(e for e in entries if e.kind == 'position' and e.seconds == minute*60)
        self._showGame()

    def _select(self, index):
        self._selected = self.entries[index]
        self._showGame()

    def _refresh(self):
        h = self.history
        for blue, b in self.sides.items():
            b.setEnabled(h.hasSide(blue))
            b.setChecked(blue == h.blue)
        options = [(None, allChampions(h, self.names, len(h.sideGames)))]
        options += [(key, f"{self.names.get(key) or key} · {count}") for key, count in h.champions.most_common()]
        _options(self.champions, options, h.champion)
        for i, b in enumerate(self.tabs):
            b.setChecked(i == self.tab)
        count = gameCount(len(h.games))
        if len(h.games) < 3:
            count += " · " + self.tr("Small sample")
        self.count.setText(count)
        self.filters.setVisible(self.tab != self.OPENING)
        if self.tab != self.OPENING:
            camps = [(None, f"{campName(None)} · {len(h.pool)}")]
            camps += [(key, f"{campName(key)} · {amount}") for key, amount in h.camps.items()]
            _options(self.camps, camps, h.camp)
            self.area.setVisible(h.area is not None)
            if h.area:
                self.area.setText(f"{h.minute}:00 · {zoneName(h.area)}   ×")
                self.area.setAccessibleName(self.tr("Remove area filter") + ' · ' + zoneName(h.area))
            self.games.setVisible(self.tab == self.SINGLE)
            _options(self.games, [(g.number, gameName(g, self.names)) for g in h.games], h.current.number)
            self._windowLabel.setText(self.tr("First 30 minutes") if self.tab == self.TEMPO else self.tr("First 14 minutes"))
        self.content.setCurrentIndex(int(self.tab == self.TEMPO))
        self.scrub.setVisible(self.tab == self.SINGLE)
        if self.tab == self.TEMPO:
            self.tempo.setHistory(h, self.names)
            got, played = firstDragonRecord(h.games)
            ratio = f"{got}/{played}" if played else '—'
            self.note.setText(self.tr("Team first dragon: %1. Objectives show the team's first of each type. "
                                      "Medians exclude games without a record.").replace('%1', ratio))
            return
        self.sidePanel.setCurrentIndex(self.tab)
        if self.tab == self.OPENING:
            self.openings.refresh(h, self.names)
            openingMap(self.map, h, self.names)
            self.legend.setText(self.tr("◆ 1:00 start    ● Game # at %1:00    ┄ Sample order").replace('%1', str(h.minute)))
            self.note.setText(self.tr("Select an area or game number. Starts are estimated from the 1:00 position. "
                                      "× marks a kill or assist in that area during the indicated period."))
        else:
            self.legend.setText(self.tr("Numbers = minutes    × Takedown    ◆ Dragon    ● Grubs"))
            self.note.setText(self.tr("The dashed lines connect minute samples, not exact paths. "
                                      "Takedown markers show where the kill happened."))
            if self._selected is None:
                self._minute(h.minute)
            else:
                self._showGame()

    def _showGame(self):
        game = self.history.current
        selected = self._selected
        self.phase = phaseOf(selected.seconds)
        self.entries = game.log(self.phase)
        # Preserve distinct records with the same time. Missing-position rows are regenerated.
        current = next((i for i, e in enumerate(self.entries) if e is selected), None)
        if current is None:
            current = self.entries.index(selected)
        self.log.refresh(game, self.phase, self.entries, current)
        with QSignalBlocker(self.minute):
            self.minute.setValue(max(1, int(selected.seconds//60)))
        self.back.setEnabled(selected.seconds > 60)
        self.next.setEnabled(selected.seconds < ANALYSIS_MINUTES*60)

        start, end = PERIODS[self.phase]
        marks = []
        for i, e in enumerate(self.entries):
            # Pit symbols identify the objective. They never enter the player's path.
            if e.kind in OBJECTIVES:
                xy = PITS['dragon' if e.kind == 'dragon' else 'upper']
            else:
                xy = e.xy
            if xy is None:
                continue
            label = str(int(e.seconds//60)) if e.kind == 'position' else ''
            kind = {'position': 'pin', 'assist': 'kill'}.get(e.kind, e.kind)
            tip = f"{clock(e.seconds)} · {self.log.describe(game, e)}"
            marks.append(marker(xy, kind, label, i, tip))
        self.map.setRoutes([game.path(start+1, end)], marks, active=current)
