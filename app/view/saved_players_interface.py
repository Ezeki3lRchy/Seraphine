"""Saved players page (sidebar): the players the user starred on the Career or Search page.

Click a row to open that player's Career page, drag rows to reorder, click the tag to edit
the note, x to remove. The list itself is local and works without the client
(app/lol/saved_players.py), and the rows' ranks and LP are asked while it is open
(app/lol/saved_ranks.py). A row only asks for its player (signalBus.toCareerInterface);
the main window decides how the player is opened, also when no client is connected.
Graph is built on first use and reads match history only while that view is open.
"""
import asyncio
import os
import time

from PySide6.QtCore import Qt, Signal, QSize, QCoreApplication
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QLabel, QWidget

from app.common.logger import logger
from app.common.qfluentwidgets import (SmoothScrollArea, LineEdit, TransparentToolButton,
                                       TransparentPushButton, IconWidget, FluentIcon,
                                       SegmentedWidget, ToolTipFilter, ToolTipPosition)
from app.common.signals import signalBus
from app.common.style_sheet import StyleSheet
from app.components.career_widgets import timeAgo
from app.components.champion_icon_widget import RoundIcon
from app.components.draggable_widget import DraggableItem, ItemsDraggableWidget
from app.components.elided_text import ElidedText
from app.components.match_widgets import tierText
from app.components.seraphine_interface import SeraphineInterface
from app.lol import saved_players, saved_ranks, static_source
from app.lol.connector import connector

TAG = "SavedPlayersInterface"

DEFAULT_ICON = 'app/resource/images/champion-0.png'
ROW_HEIGHT = 64
# seconds before an open list asks for a player's rank again
RANK_TTL = 10 * 60


def profileIconPath(iconId):
    """The profile icon file the connector caches, or None when it is not on disk"""
    if iconId is None:
        return None
    path = f"app/resource/game/profile icons/{iconId}.jpg"
    # the connector renames a complete download onto the path; an empty file is one an
    # older version left behind
    return path if os.path.exists(path) and os.path.getsize(path) > 0 else None


def rankText(entry):
    if entry.get('unreachable') or entry.get('rank') is None:
        return '--'
    rank = entry['rank']
    tier = tierText(rank[0], rank[1]) if rank else ""
    if not tier:
        return QCoreApplication.translate("SavedPlayerRow", "Unranked")
    return f"{tier} {rank[2]} LP" if len(rank) > 2 else tier


class SavedPlayerRow(DraggableItem):
    openRequested = Signal(str)
    removeRequested = Signal(str)
    noteChanged = Signal(str, str)

    def __init__(self, entry, parent=None):
        super().__init__(parent)
        self.entry = entry
        self.puuid = entry['puuid']
        unreachable = bool(entry.get('unreachable'))

        self.hBoxLayout = QHBoxLayout(self)
        self.handle = IconWidget(FluentIcon.MENU)
        self.icon = RoundIcon(profileIconPath(entry.get('icon')) or DEFAULT_ICON, 40, 4, 2)
        self.textLayout = QVBoxLayout()
        name = entry.get('name') or '?'
        if unreachable:
            name = self.tr("%1 (cached name)").replace("%1", name)
        self.nameLabel = QLabel()
        self.nameText = ElidedText(self.nameLabel, name)
        if unreachable:
            sub = self.tr("Couldn't load from this server")
        else:
            sub = self.tr("Saved %1").replace("%1", timeAgo(entry.get('added', 0) * 1000))
        self.subLabel = QLabel()
        self.subText = ElidedText(self.subLabel, sub, Qt.ElideRight)
        self.noteButton = TransparentPushButton(FluentIcon.TAG, '')
        self.noteEdit = LineEdit()
        self.editing = False
        self.rankLabel = QLabel(rankText(entry))
        self.removeButton = TransparentToolButton(FluentIcon.CLOSE)

        self.__initWidget(unreachable)
        self.__initLayout()

    def __initWidget(self, unreachable):
        self.setFixedHeight(ROW_HEIGHT)
        self.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
        self.setCursor(Qt.PointingHandCursor)

        self.handle.setFixedSize(16, 16)
        self.handle.setToolTip(self.tr("Drag to reorder"))
        self.handle.installEventFilter(ToolTipFilter(self.handle, 500, ToolTipPosition.TOP))
        self.nameLabel.setObjectName("savedNameLabel")
        self.subLabel.setObjectName("savedSubLabel")
        self.subLabel.setProperty("unreachable", unreachable)
        self.rankLabel.setObjectName("savedRankLabel")
        # a minimum, not a fixed width: macOS fonts are wider than Windows' (no clipping)
        self.rankLabel.setMinimumWidth(160)
        self.rankLabel.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.__showNote()
        self.noteButton.setToolTip(self.tr("Edit note"))
        self.noteButton.installEventFilter(
            ToolTipFilter(self.noteButton, 500, ToolTipPosition.TOP))
        self.noteButton.clicked.connect(self.__startEditNote)
        self.noteEdit.setMaxLength(saved_players.MAX_NOTE)
        self.noteEdit.setPlaceholderText(self.tr("duo, smurf?, toxic..."))
        self.noteEdit.setMinimumWidth(160)
        self.noteEdit.setVisible(False)
        self.noteEdit.editingFinished.connect(self.commitNote)

        self.removeButton.setIconSize(QSize(12, 12))
        self.removeButton.setFixedSize(QSize(30, 30))
        self.removeButton.setToolTip(self.tr("Remove from saved players"))
        self.removeButton.installEventFilter(
            ToolTipFilter(self.removeButton, 500, ToolTipPosition.TOP))
        self.removeButton.clicked.connect(lambda: self.removeRequested.emit(self.puuid))

    def __initLayout(self):
        self.hBoxLayout.setContentsMargins(12, 8, 10, 8)
        self.hBoxLayout.setSpacing(12)
        self.hBoxLayout.addWidget(self.handle)
        self.hBoxLayout.addWidget(self.icon)

        self.textLayout.setContentsMargins(0, 0, 0, 0)
        self.textLayout.setSpacing(2)
        self.textLayout.addWidget(self.nameLabel)
        self.textLayout.addWidget(self.subLabel)
        self.hBoxLayout.addLayout(self.textLayout, 1)

        self.hBoxLayout.addWidget(self.noteButton)
        self.hBoxLayout.addWidget(self.noteEdit)
        self.hBoxLayout.addWidget(self.rankLabel)
        self.hBoxLayout.addWidget(self.removeButton)

    def sizeHint(self):
        return QSize(700, ROW_HEIGHT)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        # only a left click opens (the list decides whether the release ended a drag)
        if e.button() == Qt.LeftButton and not self.editing:
            self.openRequested.emit(self.puuid)

    def hideEvent(self, e):
        # leaving the page while typing keeps the note
        self.commitNote()
        super().hideEvent(e)

    def setRank(self, rank):
        self.entry['rank'] = rank
        self.rankLabel.setText(rankText(self.entry))

    def setIcon(self, path):
        self.icon.image = QPixmap(path)
        self.icon.havePic = True
        self.icon.update()

    def __showNote(self):
        note = self.entry.get('note', '')
        self.noteButton.setText(note or self.tr("Add note"))

    def __startEditNote(self):
        self.editing = True
        self.noteButton.setVisible(False)
        self.noteEdit.setText(self.entry.get('note', ''))
        self.noteEdit.setVisible(True)
        self.noteEdit.setFocus()
        self.noteEdit.selectAll()

    def commitNote(self):
        """Store the note being edited (editingFinished comes on Return and again on focus
        loss, and the page may also commit before a rebuild: act once)"""
        if not self.editing:
            return
        self.editing = False
        note = self.noteEdit.text().strip()
        self.noteEdit.setVisible(False)
        self.noteButton.setVisible(True)
        if note != self.entry.get('note', ''):
            self.entry['note'] = note
            self.noteChanged.emit(self.puuid, note)
        self.__showNote()


class SavedPlayersList(ItemsDraggableWidget):
    orderChanged = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.reorderEnabled = True
        # rows fill the width (the base centres fixed-width items)
        self.vBoxLayout.setAlignment(Qt.AlignTop)
        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        StyleSheet.SAVED_PLAYERS_INTERFACE.apply(self)

    def addRow(self, row: SavedPlayerRow):
        self._addItem(row)

    def clearRows(self):
        for row in list(self.items):
            self._removeItem(row)

    def wasDragging(self):
        return self.isDragging

    def mouseMoveEvent(self, e):
        if self.reorderEnabled:
            super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        dragged = self.isDragging
        super().mouseReleaseEvent(e)
        if dragged:
            self.orderChanged.emit([row.puuid for row in self.items])


class SavedPlayersInterface(SeraphineInterface):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.clientConnected = False
        self.iconTasks = []
        self.rankTasks = set()
        self.rankPending = set()    # the keys being asked, as in rankAsked
        self.rankAsked = {}     # {(puuid, source, client server): monotonic time of the last answer}
        self.rankClientLock = asyncio.Lock()
        self.graph = None
        # Unknown phase is distinct from the client's idle phase "None".
        self.graphBusy = True

        self.vBoxLayout = QVBoxLayout(self)
        self.headerLayout = QHBoxLayout()
        self.titleLabel = QLabel(self.tr("Saved players"))
        self.countLabel = QLabel()
        self.filterEdit = LineEdit()
        self.viewSwitch = SegmentedWidget()
        self.viewSwitch.addItem('list', self.tr("List"), icon=FluentIcon.MENU)
        self.viewSwitch.addItem('graph', self.tr("Graph"), icon=FluentIcon.PEOPLE)
        self.viewSwitch.setCurrentItem('list')

        self.scrollArea = SmoothScrollArea()
        self.scrollWidget = QWidget()
        self.scrollLayout = QVBoxLayout(self.scrollWidget)
        self.list = SavedPlayersList()
        self.emptyLabel = QLabel()
        self.hintLabel = QLabel(self.tr(
            "Click a row to open their career · drag to reorder · click the tag to edit the note"))

        self.__initWidget()
        self.__initLayout()

        self.filterEdit.textChanged.connect(self.rebuild)
        self.viewSwitch.currentItemChanged.connect(self._showView)
        self.list.orderChanged.connect(saved_players.reorder)
        signalBus.savedPlayersChanged.connect(self.rebuild)
        signalBus.initialGameStatus.connect(self._phaseChanged)
        signalBus.gameStatusChanged.connect(self._phaseChanged)
        signalBus.clientPlatformReady.connect(self._platformReady)
        self.rebuild()

    def __initWidget(self):
        self.titleLabel.setObjectName("savedTitleLabel")
        self.countLabel.setObjectName("savedCountLabel")
        self.hintLabel.setObjectName("savedHintLabel")
        self.emptyLabel.setObjectName("savedEmptyLabel")
        self.emptyLabel.setAlignment(Qt.AlignCenter)
        self.emptyLabel.setWordWrap(True)

        self.filterEdit.setPlaceholderText(self.tr("Filter by name or note"))
        self.filterEdit.setClearButtonEnabled(True)
        self.filterEdit.setMinimumWidth(260)

        self.scrollArea.setObjectName("savedScrollArea")
        self.scrollWidget.setObjectName("savedScrollWidget")
        self.scrollArea.setWidget(self.scrollWidget)
        self.scrollArea.setWidgetResizable(True)
        self.scrollArea.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        StyleSheet.SAVED_PLAYERS_INTERFACE.apply(self)

    def __initLayout(self):
        self.headerLayout.setContentsMargins(0, 0, 0, 0)
        self.headerLayout.setSpacing(12)
        self.headerLayout.addWidget(self.titleLabel, alignment=Qt.AlignVCenter)
        self.headerLayout.addWidget(self.countLabel, alignment=Qt.AlignBottom)
        self.headerLayout.addStretch(1)
        self.headerLayout.addWidget(self.filterEdit, alignment=Qt.AlignVCenter)
        self.headerLayout.addWidget(self.viewSwitch, alignment=Qt.AlignVCenter)

        self.scrollLayout.setContentsMargins(0, 0, 8, 0)
        self.scrollLayout.setSpacing(0)
        self.scrollLayout.addWidget(self.list)
        self.scrollLayout.addWidget(self.emptyLabel)
        self.scrollLayout.addStretch(1)

        self.vBoxLayout.setContentsMargins(30, 32, 30, 20)
        self.vBoxLayout.setSpacing(12)
        self.vBoxLayout.addLayout(self.headerLayout)
        self.vBoxLayout.addWidget(self.scrollArea, 1)
        self.vBoxLayout.addWidget(self.hintLabel)

    def setClientConnected(self, connected):
        self.clientConnected = connected
        if not connected:
            self.graphBusy = True
        if self.graph:
            self.graph.setAvailability(connected, self.graphBusy)
        if connected and not self.scrollArea.isHidden():
            self.__loadMissingIcons()
        self.__cancelRankTasks()
        self.__loadRanks()

    def _phaseChanged(self, phase):
        self.graphBusy = phase not in ('None', 'Lobby', 'EndOfGame')
        if self.graph:
            self.graph.setAvailability(self.clientConnected, self.graphBusy)

    def _platformReady(self):
        if self.clientConnected and self.graph and self.graph.isVisible():
            self.graph.reload()
        self.__loadRanks()

    def _showView(self, key):
        graph = key == 'graph'
        if graph and self.graph is None:
            from app.view.teammate_graph_panel import TeammateGraphPanel
            self.graph = TeammateGraphPanel(self)
            self.graph.hide()
            self.graph.setAvailability(self.clientConnected, self.graphBusy)
            self.vBoxLayout.addWidget(self.graph, 1)
        self.filterEdit.setVisible(not graph)
        self.scrollArea.setVisible(not graph)
        self.hintLabel.setVisible(not graph and bool(self.list.items))
        if self.graph:
            self.graph.setVisible(graph)
        if graph:
            self.__cancelIconTasks()
            self.__cancelRankTasks()
        elif self.isVisible():
            self.__loadMissingIcons()
        self.__loadRanks()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.__cancelRankTasks()

    def showEvent(self, e):
        super().showEvent(e)
        # with a client the icons are loaded when it connects and on every rebuild
        if not self.clientConnected and not self.scrollArea.isHidden():
            self.__loadMissingIcons()
        self.__loadRanks()

    def rebuild(self):
        for row in self.rows():
            row.commitNote()
        self.__cancelIconTasks()
        self.list.clearRows()

        allEntries = saved_players.entries()
        text = self.filterEdit.text()
        shown = [entry for entry in allEntries if saved_players.matches(entry, text)]
        # reordering a filtered list would mix up the hidden rows' positions
        self.list.reorderEnabled = not text.strip()

        for entry in shown:
            row = SavedPlayerRow(entry)
            row.openRequested.connect(self.__onOpenRequested)
            row.removeRequested.connect(self.__onRemoveRequested)
            row.noteChanged.connect(self.__saveNote)
            self.list.addRow(row)

        self.countLabel.setText(f"{len(allEntries)} / {saved_players.MAX_PLAYERS}")
        if not allEntries:
            self.emptyLabel.setText(self.tr(
                "No saved players yet. Use the star next to a player's name on the Career or "
                "Search page to save them."))
        elif not shown:
            self.emptyLabel.setText(self.tr("No saved player matches the filter."))
        self.emptyLabel.setVisible(not shown)
        self.list.setVisible(bool(shown))
        self.hintLabel.setVisible(bool(shown) and not self.scrollArea.isHidden())

        if self.graph and not self.graph.isHidden():
            self.graph.reload()
        elif self.clientConnected or self.isVisible():
            self.__loadMissingIcons()
        self.__loadRanks()

    def rows(self):
        return list(self.list.items)

    def __saveNote(self, puuid, note):
        if saved_players.setNote(puuid, note):
            signalBus.savedPlayerNoteChanged.emit()

    def __onOpenRequested(self, puuid):
        # the release that ends a drag also reaches the row: that is not a click
        if self.list.wasDragging():
            return
        signalBus.toCareerInterface.emit(puuid)

    def __onRemoveRequested(self, puuid):
        saved_players.remove(puuid)
        signalBus.savedPlayersChanged.emit()

    def __cancelRankTasks(self):
        for task in self.rankTasks:
            task.cancel()
        self.rankTasks, self.rankPending = set(), set()

    def __loadRanks(self):
        """Fill in the rank and LP of the shown rows, only while the list is open"""
        if not self.isVisible() or self.scrollArea.isHidden():
            return
        now, server = time.monotonic(), saved_players.clientServer()
        due = {'client': [], 'opgg': []}
        for row in self.rows():
            source = saved_ranks.source(row.entry)
            key = row.puuid, source, server if source == 'client' else None
            if (source and key not in self.rankPending
                    and now - self.rankAsked.get(key, -RANK_TTL) >= RANK_TTL):
                due[source].append((key, dict(row.entry)))
        for source, asked in due.items():
            if asked:
                self.rankPending.update(key for key, _ in asked)
                task = asyncio.ensure_future(self.__updateRanks(source, asked, self.rankPending))
                self.rankTasks.add(task)
                task.add_done_callback(self.rankTasks.discard)

    async def __updateRanks(self, source, asked, pending):
        if source == 'opgg':
            await asyncio.gather(*(self.__updateRank(key, entry, pending) for key, entry in asked))
            return
        # one client request at a time: the other pages share the client's request slot
        async with self.rankClientLock:
            for key, entry in asked:
                await self.__updateRank(key, entry, pending)

    async def __updateRank(self, key, entry, pending):
        puuid, source, _ = key
        rank = await saved_ranks.fetch(entry)
        pending.discard(key)
        if rank is not None or source == 'opgg':
            # a player OP.GG gives no LP for is not asked again at once either
            self.rankAsked[key] = time.monotonic()
        stored = saved_players.find(puuid)
        if rank is None or stored is None or (source == 'opgg' and stored.get('rank') != entry.get('rank')):
            return
        try:
            saved_players.setRank(puuid, rank)
        except OSError as e:
            # the file is in use: the row still shows the rank, and the next change saves it
            logger.warning(f"saved player rank not written: {type(e).__name__}", TAG)
        for row in self.rows():
            if row.puuid == puuid:
                row.setRank(list(rank))

    def __cancelIconTasks(self):
        for task in self.iconTasks:
            task.cancel()
        self.iconTasks = []

    def __loadMissingIcons(self):
        self.__cancelIconTasks()
        missing = {row.entry.get('icon') for row in self.rows()}
        missing = [iconId for iconId in missing
                   if iconId is not None and profileIconPath(iconId) is None]
        if self.clientConnected:
            for iconId in missing:
                self.iconTasks.append(asyncio.ensure_future(self.__loadIcon(iconId)))
        elif missing:
            self.iconTasks.append(asyncio.ensure_future(self.__loadIconsOffline(missing)))

    async def __loadIcon(self, iconId):
        """one download per icon id, shown on every row that uses it"""
        path = await connector.getProfileIcon(iconId)
        for row in self.rows():
            if row.entry.get('icon') == iconId:
                row.setIcon(path)

    async def __loadIconsOffline(self, iconIds):
        """
        No client: the icons come from the mirror, which needs its game data first. A
        failure leaves the rows' icons as they are
        """
        try:
            await static_source.ensureLoaded()
        except static_source.StaticDataError as e:
            logger.warning(f"profile icons not loaded: {type(e).__name__}", TAG)
            return
        connector.adoptStaticManager()
        await asyncio.gather(*(self.__loadIconOffline(iconId) for iconId in iconIds))

    async def __loadIconOffline(self, iconId):
        try:
            await connector.getProfileIcon(iconId)
        except static_source.StaticDataError as e:
            logger.warning(f"profile icon not loaded: {type(e).__name__}", TAG)
            return
        # the mirror writes nothing for an icon it does not have
        path = profileIconPath(iconId)
        if path is None:
            return
        for row in self.rows():
            if row.entry.get('icon') == iconId:
                row.setIcon(path)
