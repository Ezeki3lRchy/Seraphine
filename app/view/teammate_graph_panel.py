"""Explore repeat teammates in the matches of saved players on one server."""
import asyncio
from collections import Counter
from datetime import date, datetime, timedelta
from html import escape
from math import ceil
import time

from PySide6.QtCore import QRectF, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QFrame,
                               QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from shiboken6 import isValid

from app.common.logger import logger
from app.common.qfluentwidgets import Theme
from app.common.signals import signalBus
from app.common.style_sheet import StyleSheet
from app.components.elided_text import ElidedText
from app.components.teammate_map import TeammateMap
from app.lol import saved_players, teammate_samples as samples
from app.lol.connector import connector
from app.lol.teammate_graph import dayCount


def _label(name='', text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(name)
    return label


def _button(text, action):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(action)
    return button


def _picker(label):
    box = QComboBox()
    box.setAccessibleName(label)
    box.setPlaceholderText(label)
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return box


def _day(timestamp):
    return date.fromtimestamp(timestamp / 1000)


def _dayRange(first, last):
    start, end = _day(first), _day(last)
    if start == end:
        return start.isoformat()
    pattern = '%m/%d' if start.year == end.year else '%Y/%m/%d'
    return start.strftime(pattern) + ' – ' + end.strftime(pattern)


def _shortNames(names):
    """Keep the tag when two players have the same game name."""
    short = {key: name.rpartition('#')[0] or name for key, name in names.items()}
    counts = Counter(s.casefold() for s in short.values())
    return {key: names[key] if counts[s.casefold()] > 1 else s for key, s in short.items()}


def visibleNetwork(graph, player, mate, byDays, limit=12):
    """Keep the selected pair and frequent peers visible even on a crowded server."""
    chosen = {player, mate}
    for peer in graph.peers(player, byDays):
        if len(chosen) == limit:
            break
        chosen.add(peer)
    weights = {pair: dayCount(times) if byDays else len(times) for pair, times in graph.edges.items()}
    ranked = sorted(weights, key=lambda p: (-weights[p], -len(graph.edges[p]), p))
    if len(chosen) < limit:
        for pair in ranked:
            if len(chosen.union(pair)) <= limit:
                chosen.update(pair)
            if len(chosen) == limit:
                break
    names = {key: graph.names[key] for key in sorted(chosen)}
    # Keep the selected player's links, then connect every other visible dot
    # before adding the strongest remaining pairs. The ranking stays complete.
    candidates = [pair for pair in ranked if chosen.issuperset(pair)]
    edges = {p: weights[p] for p in candidates if player in p}
    covered = {key for pair in edges for key in pair}
    for pair in candidates:
        if not covered.issuperset(pair):
            edges[pair] = weights[pair]
            covered.update(pair)
    for pair in candidates:
        if len(edges) >= 16:
            break
        edges[pair] = weights[pair]
    return _shortNames(names), edges


class TogetherChart(QWidget):
    """At most ten equal-length calendar intervals, including days with no games."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(91)
        self.setMouseTracking(True)
        self.bars = []

    def setTimes(self, times, startTime, endTime):
        first, last = _day(startTime), _day(endTime)
        days = (last - first).days + 1
        step = max(1, ceil(days / 10))
        counts = Counter((_day(t) - first).days // step for t in times)
        self.bars = []
        for i in range(ceil(days / step)):
            start = first + timedelta(days=i * step)
            end = min(last, start + timedelta(days=step - 1))
            label = start.isoformat() if start == end else f"{start.isoformat()} – {end.isoformat()}"
            self.bars.append((counts[i], f"{label} · {counts[i]}"))
        self.start, self.end = first.isoformat(), last.isoformat()
        self.setAccessibleName(', '.join(text for _, text in self.bars))
        self.update()

    def mouseMoveEvent(self, event):
        if self.bars:
            i = int(event.position().x() * len(self.bars) / max(1, self.width()))
            if 0 <= i < len(self.bars):
                self.setToolTip(self.bars[i][1])

    def paintEvent(self, event):
        if not self.bars:
            return
        with QPainter(self) as painter:
            font = self.font()
            font.setPixelSize(12)
            painter.setFont(font)
            width = self.width() / len(self.bars)
            bar = min(14, width * .46)
            scale = 43 / max(n for n, _ in self.bars)
            painter.fillRect(0, 64, self.width(), 1, QColor('#36454f'))
            for i, (count, _) in enumerate(self.bars):
                center = (i + .5) * width
                height = max(2, count * scale)
                painter.fillRect(QRectF(center - bar / 2, 64 - height, bar, height),
                                 QColor('#56bbc5' if count else '#53646e'))
                if count:
                    painter.setPen(QColor('#c1d2da'))
                    painter.drawText(QRectF(i * width, 44 - height, width, 18), Qt.AlignCenter, str(count))
            painter.setPen(QColor('#a5b8c4'))
            rect = QRectF(0, 68, self.width(), 20)
            if self.start == self.end:
                painter.drawText(rect, Qt.AlignCenter, self.start)
            else:
                painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, self.start)
                painter.drawText(rect, Qt.AlignRight | Qt.AlignVCenter, self.end)


class TeammateGraphPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('teammateGraph')
        self.connected = False
        self.busy = False
        self.task = None
        self.samples = {}
        self.failures = set()
        self.entries = []
        self.server = ''
        self.player = self.mate = ''
        self.graph = None
        self._picked = False
        self._buildControls()
        self._buildDetails()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(self.network, 1)
        layout.addWidget(self.details)
        # The chart and the surrounding panel use one palette in both application themes.
        self.setStyleSheet(StyleSheet.TEAMMATE_GRAPH.content(Theme.DARK))

    def _buildControls(self):
        self.network = QVBoxLayout()
        self.network.setContentsMargins(18, 15, 18, 13)
        self.network.setSpacing(10)
        toolbar = QHBoxLayout()
        self.serverBox = _picker(self.tr("Server"))
        self.serverBox.setMaximumWidth(110)
        self.serverBox.currentIndexChanged.connect(self._changeServer)
        self.playerBox = _picker(self.tr("Saved players"))
        self.playerBox.setMaximumWidth(300)
        self.playerBox.currentIndexChanged.connect(self._changePlayer)
        self.refreshButton = _button(self.tr("Refresh"), self._refresh)
        self.refreshButton.setToolTip(self.tr("Check the last 20 matches of each saved player on this server."))
        toolbar.addWidget(self.serverBox)
        toolbar.addWidget(self.playerBox, 1)
        toolbar.addStretch()
        toolbar.addWidget(self.refreshButton)
        self.network.addLayout(toolbar)
        metrics = QHBoxLayout()
        self.count = _label()
        self.countText = ElidedText(self.count)
        metrics.addWidget(self.count, 1)
        self.metricGroup = QButtonGroup(self)
        self.gamesButton = _button(self.tr("Matches together"), self._metricChanged)
        self.daysButton = _button(self.tr("Days together"), self._metricChanged)
        for button in (self.gamesButton, self.daysButton):
            button.setCheckable(True)
            self.metricGroup.addButton(button)
            metrics.addWidget(button)
        self.gamesButton.setChecked(True)
        self.network.addLayout(metrics)
        self.canvas = TeammateMap()
        self.canvas.playerSelected.connect(self._selectPlayer)
        self.canvas.pairSelected.connect(self._selectPair)
        self.empty = _label('graphEmpty')
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.canvas.hide()
        self.network.addWidget(self.canvas, 1)
        self.network.addWidget(self.empty, 1)
        self.legend = _label()
        self.legend.setWordWrap(True)
        self.status = _label()
        self.statusText = ElidedText(self.status, mode=Qt.ElideRight)
        self.network.addWidget(self.legend)
        self.network.addWidget(self.status)

    def _buildDetails(self):
        self.details = QFrame()
        self.details.setObjectName('teammateDetails')
        self.details.setFixedWidth(286)
        right = QVBoxLayout(self.details)
        right.setContentsMargins(17, 17, 17, 15)
        right.setSpacing(7)
        header = QHBoxLayout()
        self.name = _label('graphPlayer')
        self.nameText = ElidedText(self.name)
        header.addWidget(self.name, 1)
        self.careerButton = _button(self.tr("Career"), self._openCareer)
        header.addWidget(self.careerButton)
        right.addLayout(header)
        self.sampleLabel = _label()
        self.sampleLabel.setWordWrap(True)
        right.addWidget(self.sampleLabel)
        right.addSpacing(6)
        self.table = QTableWidget(0, 3)
        self.table.setAccessibleName(self.tr("Frequent teammates"))
        self.table.setHorizontalHeaderLabels([self.tr("Teammate"), self.tr("Matches"), self.tr("Days")])
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeaderItem(0).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.currentCellChanged.connect(self._pickRow)
        self.table.setMinimumHeight(114)
        self.table.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        right.addWidget(self.table, 1)
        rule = QFrame()
        rule.setObjectName('graphSeparator')
        rule.setFixedHeight(1)
        right.addWidget(rule)
        pairLayout = QHBoxLayout()
        self.pairLabel = _label('graphPair')
        self.pairText = ElidedText(self.pairLabel)
        self.pairCount = _label()
        pairLayout.addWidget(self.pairLabel, 1)
        pairLayout.addWidget(self.pairCount)
        right.addLayout(pairLayout)
        self.chart = TogetherChart()
        right.addWidget(self.chart)
        self.evidence = _label('graphEvidence')
        self.evidence.setWordWrap(True)
        self.evidence.setMinimumHeight(40)
        right.addWidget(self.evidence)
        self.details.hide()

    def showEvent(self, event):
        super().showEvent(event)
        self.reload()

    def hideEvent(self, event):
        self._cancel()
        self.graph = None
        self.samples = {}
        self.canvas.hide()
        self.details.hide()
        self.empty.clear()
        self.empty.show()
        super().hideEvent(event)

    def setAvailability(self, connected, busy):
        if (connected, busy) == (self.connected, self.busy):
            return
        self.connected, self.busy = connected, busy
        self._cancel()
        if self.isVisible():
            self.reload()

    def _clientServer(self):
        return saved_players.clientServer() if self.connected else None

    def _cancel(self):
        if self.task is not None:
            self.task.cancel()
            self.task = None

    def _refresh(self):
        if self.task is None:
            self.reload(force=True)
        else:
            self._cancel()
            self._rebuild()
            self.statusText.setText(self.tr("Refresh stopped. Showing the matches already loaded."))

    def reload(self, force=False):
        self._cancel()
        if not self.isVisible():
            return
        self.entries = saved_players.entries()
        if not self.entries:
            self.samples = {}
            self.failures = set()
            self._chooseServer()
            self._rebuild()
            return
        self.statusText.setText(self.tr("Loading saved matches…"))
        self.refreshButton.setEnabled(False)
        self.task = asyncio.ensure_future(self._load(force))

    def _chooseServer(self, preferred=None):
        servers = {s.server for s in self.samples.values()}
        live = self._clientServer()
        if live:
            servers.add(live)
        preferred = preferred or live or self.server
        if preferred not in servers:
            recent = max(self.samples.values(), key=lambda s: s.updated, default=None)
            preferred = recent.server if recent else ''
        if preferred != self.server:
            self.player = self.mate = ''
            self._picked = False
        self.server = preferred
        with QSignalBlocker(self.serverBox):
            self.serverBox.clear()
            for key in sorted(servers):
                self.serverBox.addItem(key, key)
            self.serverBox.setCurrentIndex(self.serverBox.findData(self.server))
            self.serverBox.setVisible(len(servers) > 1)

    def _changeServer(self, index):
        self._cancel()
        self._chooseServer(self.serverBox.itemData(index))
        self._rebuild()

    def _targets(self):
        if not self.server:
            return []
        return [entry for entry in self.entries
                if samples.onServer(entry, self.server, self.samples.get(entry['puuid']))]

    async def _load(self, force):
        task, session = asyncio.current_task(), connector.lcuSess
        live = self._clientServer()

        def current():
            return (isValid(self) and self.task is task and self.isVisible()
                    and connector.lcuSess is session and self._clientServer() == live)

        async def display():
            # The largest list can cover 2,000 matches. Keep the join off the UI thread.
            graph = await asyncio.to_thread(samples.graphFor, self.entries, self.samples.copy(), self.server)
            if current():
                self._rebuild(graph)

        try:
            cached, failed = await asyncio.to_thread(samples.readSamples, self.entries)
            if not current():
                return
            self.samples, self.failures = cached, failed
            self._chooseServer()
            await display()
            if not current() or not live or self.busy:
                return
            targets = [e for e in self._targets() if force or e['puuid'] not in cached
                       or not cached[e['puuid']].fresh()]
            if not targets:
                return
            self.refreshButton.setText(self.tr("Stop"))
            self.refreshButton.setEnabled(True)
            self.refreshButton.setToolTip(self.tr("Stop loading more matches"))
            lastPaint = 0
            for i, entry in enumerate(targets):
                if not current():
                    return
                self.statusText.setText(self.tr("Checking saved players · %1 of %2")
                                        .replace('%1', str(i + 1)).replace('%2', str(len(targets))))
                owner = entry['puuid']
                sample = await samples.fetchSample(owner, live, cached.get(owner))
                if not current():
                    return
                saved = saved_players.find(owner)
                if not saved or entry.get('added') != saved.get('added') or not samples.onServer(saved, live):
                    continue
                if sample is None:
                    failed.add(owner)
                else:
                    cached[owner] = sample
                    try:
                        samples.saveSample(entry, sample)
                    except OSError as exc:
                        logger.warning(f"Cannot save teammate sample: {type(exc).__name__}", samples.TAG)
                        failed.add(owner)
                    else:
                        failed.discard(owner)
                if i + 1 == len(targets) or time.monotonic() - lastPaint >= 1:
                    await display()
                    lastPaint = time.monotonic()
                await asyncio.sleep(0)
        finally:
            if isValid(self) and self.task is task:
                self.task = None
                self._finish()

    def _finish(self):
        targets = self._targets()
        active = [s for s in self.samples.values() if s.server == self.server]
        self.refreshButton.setText(self.tr("Refresh"))
        self.refreshButton.setToolTip(self.tr("Check the last 20 matches of each saved player on this server."))
        self.refreshButton.setEnabled(bool(targets and not self.busy and self.server == self._clientServer()))
        parts = [self.server] if self.server else []
        if self.busy and self.connected:
            parts.append(self.tr("Refresh paused during queue, champion select and play."))
        elif self.server != self._clientServer() and active:
            parts.append(self.tr("Offline"))
        if active:
            stamp = min(s.updated for s in active)
            parts.append(self.tr("Updated %1").replace('%1', datetime.fromtimestamp(stamp).strftime('%Y-%m-%d %H:%M')))
        if self.failures or any(s.partial for s in active):
            parts.append(self.tr("Some histories are incomplete."))
        self.statusText.setText('  ·  '.join(parts))
        if self.graph is not None and not self.empty.isHidden():
            self.empty.setText(self._emptyText())

    def _rebuild(self, graph=None):
        targets = self._targets()
        self.saved = {e['puuid'] for e in targets}
        self.graph = graph if graph is not None else samples.graphFor(targets, self.samples, self.server)
        unnamed = [key for key, name in self.graph.names.items() if not name]
        for number, key in enumerate(unnamed, 1):
            self.graph.names[key] = self.tr("Player %1").replace('%1', str(number))
        if self.task is None:
            self._finish()
        g = self.graph
        linked = {p for pair in g.edges for p in pair}
        teammates = sorted(linked - self.saved, key=lambda key: (g.names[key].casefold(), key))
        with QSignalBlocker(self.playerBox):
            self.playerBox.clear()
            for entry in targets:
                self.playerBox.addItem(g.names[entry['puuid']] + '  ★', entry['puuid'])
            if teammates:
                self.playerBox.insertSeparator(self.playerBox.count())
                for key in teammates:
                    self.playerBox.addItem(g.names[key], key)
            self.playerBox.setEnabled(bool(targets))
        summary = (self.tr("1 match") if g.gameCount == 1
                   else self.tr("%1 matches").replace('%1', str(g.gameCount)))
        if g.gameCount:
            summary += '  ·  ' + _dayRange(g.firstTime, g.lastTime)
        self.countText.setText(summary)
        # Do not let a later response override a player the user deliberately selected.
        if self.player not in self.saved and self.player not in linked:
            self._picked = False
        if not self._picked:
            self.player = next((e['puuid'] for e in targets if e['puuid'] in linked),
                               teammates[0] if teammates else '')
            self.mate = ''
        self._render()

    def _changePlayer(self, index):
        if index >= 0 and self.graph is not None and self.playerBox.itemData(index):
            self._selectPlayer(self.playerBox.itemData(index))

    def _selectPlayer(self, player):
        self._picked = True
        self.player, self.mate = player, ''
        self._render()

    def _selectPair(self, first, second):
        self._picked = True
        if self.player == second or (self.player != first and second in self.saved):
            first, second = second, first
        self.player, self.mate = first, second
        self._render()

    def _pickRow(self, row, column, previousRow, previousColumn):
        if row >= 0 and self.graph is not None and self.table.item(row, 0):
            self.mate = self.table.item(row, 0).data(Qt.UserRole)
            self._picked = True
            self._renderPair()

    def _metricChanged(self):
        if self.graph is not None:
            self._render()

    def _openCareer(self):
        if self.player:
            signalBus.toCareerInterface.emit(self.player)

    def _emptyText(self):
        if not self.entries:
            return self.tr("Save a player on Career or Search to start a graph.")
        if not self.server:
            return self.tr("Connect the League client to load your first matches.")
        if not self.saved:
            return self.tr("No saved players on this server.")
        if self.task is not None:
            return self.tr("Looking for repeat teammates…")
        if not self.graph.gameCount:
            return self.tr("No usable team records yet. Refresh with the League client connected.")
        if self.player:
            return self.tr("No repeat teammates found for this player.")
        return self.tr("No pair has played on the same team twice in these matches.")

    def _render(self):
        g = self.graph
        byDays = self.daysButton.isChecked()
        peers = g.peers(self.player, byDays) if self.player else []
        with QSignalBlocker(self.playerBox):
            self.playerBox.setCurrentIndex(self.playerBox.findData(self.player))
        self.canvas.setVisible(bool(peers))
        self.details.setVisible(bool(peers))
        self.legend.setVisible(bool(peers))
        self.empty.setVisible(not peers)
        if not peers:
            self.empty.setText(self._emptyText())
            return
        if self.mate not in peers:
            self.mate = peers[0]
        self.nameText.setText(g.names[self.player] + ('  ★' if self.player in self.saved else ''))
        self.careerButton.setVisible(not self.busy and self.server == self._clientServer())
        self.sampleLabel.setText(self.tr("Seen in %1 matches").replace('%1', str(g.playerCounts[self.player])))
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(peers))
            for row, peer in enumerate(peers):
                times = g.times(self.player, peer)
                label = g.names[peer] + ('  ★' if peer in self.saved else '')
                for column, value in enumerate((label, str(len(times)), str(dayCount(times)))):
                    item = QTableWidgetItem(value)
                    item.setData(Qt.UserRole, peer)
                    if column:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                        if column == (2 if byDays else 1):
                            item.setForeground(QColor('#7cdadf'))
                    else:
                        item.setToolTip('<qt>' + escape(label) + '</qt>')
                    self.table.setItem(row, column, item)
            self.table.setCurrentCell(peers.index(self.mate), 0)
            self.table.selectRow(peers.index(self.mate))
        self._renderPair()

    def _renderPair(self):
        g, player, mate = self.graph, self.player, self.mate
        byDays = self.daysButton.isChecked()
        names, weights = visibleNetwork(g, player, mate, byDays)
        self.canvas.setGraph(names, self.saved & names.keys(), weights, player, mate)
        unit = (self.tr("Thicker lines mean more days together") if byDays
                else self.tr("Thicker lines mean more matches together"))
        key = self.tr("★ Saved   ·   %1   ·   At least 2 matches").replace('%1', unit)
        if len(weights) < len(g.edges):
            key += '   ·   ' + self.tr("Showing %1 of %2 links").replace(
                '%1', str(len(weights))).replace('%2', str(len(g.edges)))
        self.legend.setText(key)
        times = g.times(player, mate)
        self.pairText.setText(f"{names[player]}  ·  {names[mate]}")
        days = dayCount(times)
        countText = self.tr("%1 matches · 1 day") if days == 1 else self.tr("%1 matches · %2 days")
        self.pairCount.setText(countText.replace('%1', str(len(times))).replace('%2', str(days)))
        self.chart.setTimes(times, g.firstTime, g.lastTime)
        thirds = g.thirds(player, mate)
        if thirds:
            third, count = thirds[0]
            text = (self.tr("%1 also played on their team once.") if count == 1
                    else self.tr("%1 also played on their team in %2 matches."))
            detail = text.replace('%2', str(count)).replace('%1', g.names[third])
        else:
            detail = self.tr("Last played together on %1.").replace('%1', _day(max(times)).isoformat())
        if player not in self.saved:
            shared = [p for p in g.peers(player, byDays) if p in self.saved]
            if len(shared) >= 2:
                a, b = shared[:2]
                detail += '\n' + self.tr("%1 and %2 played together in %3 of these %4 matches.").replace(
                    '%3', str(len(g.times(a, b)))).replace('%4', str(g.gameCount)).replace(
                    '%1', g.names[a]).replace('%2', g.names[b])
        self.evidence.setText(detail)
