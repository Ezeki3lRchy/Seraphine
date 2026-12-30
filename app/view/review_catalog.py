"""Browse local recordings, saved ranges and explicitly tagged mistakes."""
from datetime import datetime

from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from shiboken6 import isValid

from app.common.config import cfg
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, ComboBox, FluentIcon, IconWidget,
                                       LineEdit, Pivot, PrimaryPushButton, PushButton, TitleLabel,
                                       TransparentPushButton)
from app.components.elided_text import ElidedComboBox, ElidedText
from app.lol.recording_review import (ANY_GAME, GAME_NAME, LOCAL, PAGE_SIZE, GameFilter, Games, Item, Moment,
                                      Pattern)
from app.view.review_widgets import ReviewList, Row, clock_text, tool


def _outcome(won):
    return QCoreApplication.translate('GameTitleBar', 'Victory' if won else 'Defeat')


def _recording_title(item):
    stem = item.clip.path.stem
    # Keep the original filename on disk. Split the standard OBS name into two readable lines.
    match = GAME_NAME.fullmatch(stem)
    if not match:
        started, game = datetime.fromtimestamp(item.started), item.game
        if game is None:
            return stem, started.strftime('%Y-%m-%d  ·  %H:%M')
        outcome = game.outcome if game.won is None else _outcome(game.won)
        title = f'{game.champion}   ·   {outcome}   ·   ' + ' / '.join(map(str, game.kda))
        mins, secs = divmod(game.duration, 60)
        return title, f'{started:%Y-%m-%d  %H:%M}   ·   {game.mode}   ·   {mins}:{secs:02}'
    day, hour, minute, mode, result, champion, k, d, a, mins, secs, duplicate = match.groups()
    title = f'{champion}   ·   {result}   ·   {k} / {d} / {a}' + (duplicate or '')
    return title, f'{day}  {hour}:{minute}   ·   {mode}   ·   {mins}:{secs}'


class ReviewCatalog(QWidget):
    reload = Signal()
    rescan = Signal()
    openItem = Signal(object)
    deleteItem = Signal(object)
    playPage = Signal(object)
    chooseFolder = Signal()
    importVideo = Signal()
    exportData = Signal()
    importData = Signal()
    openOBS = Signal()
    storageCleanup = Signal()

    def __init__(self, offersOBS=False):
        super().__init__()
        self.profiles = ()
        self.entries = ()
        self.mode = 'all'
        self.tag = ''
        self.match = None
        self.offset = 0
        self.games = ANY_GAME
        self._listed = Games()
        self._moved = True  # by the user to other entries: the next ones start at the top
        self._reviewed = 0
        self._offersOBS = offersOBS
        self._searchTimer = QTimer(self)
        self._searchTimer.setSingleShot(True)
        self._searchTimer.setInterval(220)
        self._searchTimer.timeout.connect(self.refresh)
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(13)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(TitleLabel(self.tr("Media library")), 1)
        self.source = ComboBox()
        self.source.setMinimumWidth(154)
        self.source.setAccessibleName(self.tr("Review profile"))
        self.source.currentIndexChanged.connect(self._profile)
        header.addWidget(self.source)
        self.importButton = PrimaryPushButton(FluentIcon.ADD, self.tr("Add video"))
        self.importButton.clicked.connect(self.importVideo.emit)
        header.addWidget(self.importButton)
        self.backup = tool(FluentIcon.SAVE, self.tr("Back up this profile"), self.exportData.emit)
        header.addWidget(self.backup)
        self.restore = tool(FluentIcon.FOLDER_ADD, self.tr("Restore a backup into this folder"), self.importData.emit)
        header.addWidget(self.restore)
        layout.addLayout(header)

        location = QHBoxLayout()
        folder = tool(FluentIcon.FOLDER, self.tr("Choose a library folder"), self.chooseFolder.emit)
        location.addWidget(folder)
        self.location = CaptionLabel()
        self._locationText = ElidedText(self.location)
        location.addWidget(self.location, 1)
        self.cleanup = PushButton(self.tr("Storage cleanup"))
        self.cleanup.clicked.connect(self.storageCleanup.emit)
        self.cleanup.setVisible(self._offersOBS)
        location.addWidget(self.cleanup)
        self.scope = TransparentPushButton(FluentIcon.CLOSE, self.tr("Clear filter"))
        self.scope.clicked.connect(self.clearScope)
        self.scope.hide()
        location.addWidget(self.scope)
        layout.addLayout(location)

        filters = QHBoxLayout()
        self.tabs = Pivot()
        for key, label in (('all', self.tr("Recordings")), ('clips', self.tr("Clips")),
                           ('favorites', self.tr("Favorites")), ('patterns', self.tr("Mistakes"))):
            self.tabs.addItem(key, label)
        self.tabs.setCurrentItem('all')
        self.tabs.currentItemChanged.connect(self._tab)
        filters.addWidget(self.tabs)
        filters.addStretch(1)
        self.obs = PushButton(FluentIcon.SETTING, self.tr("OBS settings"))
        self.obs.clicked.connect(self.openOBS.emit)
        filters.addWidget(self.obs)
        layout.addLayout(filters)
        self.obs.setVisible(self._offersOBS)

        find = QHBoxLayout()
        find.setSpacing(8)
        self.champion, self.outcome, self.queue = ElidedComboBox(), ElidedComboBox(), ElidedComboBox()
        for box, name in ((self.champion, self.tr("Champion")), (self.outcome, self.tr("Result")),
                          (self.queue, self.tr("Game mode"))):
            box.setAccessibleName(name)
            box.setMaximumWidth(200)
            box.currentIndexChanged.connect(self._filter)
            find.addWidget(box)
        find.addStretch()
        self.search = LineEdit()
        self.search.setPlaceholderText(self.tr("Find a recording, tag or note"))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(230)
        self.search.setMaximumWidth(300)
        self.search.textChanged.connect(lambda: self._searchTimer.start())
        find.addWidget(self.search, 1)
        layout.addLayout(find)

        self.explanation = CaptionLabel()
        self.explanation.setTextFormat(Qt.PlainText)
        self.explanation.setWordWrap(True)
        self.explanation.hide()
        layout.addWidget(self.explanation)
        self.list = ReviewList()
        self.list.chosen.connect(self._choose)
        self.list.deleteRequested.connect(self.deleteItem.emit)
        layout.addWidget(self.list, 1)

        self.empty = QWidget()
        center = QVBoxLayout(self.empty)
        center.setSpacing(14)
        center.addStretch(1)
        self.emptyIcon = IconWidget(FluentIcon.MOVIE)
        self.emptyIcon.setFixedSize(40, 40)
        center.addWidget(self.emptyIcon, 0, Qt.AlignHCenter)
        self.emptyTitle = BodyLabel()
        self.emptyText = CaptionLabel()
        for label in (self.emptyTitle, self.emptyText):
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            label.setAlignment(Qt.AlignCenter)
            center.addWidget(label)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch(1)
        self.setup = PushButton(FluentIcon.VIDEO, self.tr("Set up OBS"))
        self.setup.clicked.connect(self.openOBS.emit)
        actions.addWidget(self.setup)
        self.pick = PushButton(FluentIcon.FOLDER, self.tr("Choose folder"))
        self.pick.clicked.connect(self.chooseFolder.emit)
        actions.addWidget(self.pick)
        actions.addStretch(1)
        center.addLayout(actions)
        center.addStretch(1)
        layout.addWidget(self.empty, 1)

        footer = QHBoxLayout()
        self.count = CaptionLabel()
        footer.addWidget(self.count, 1)
        self.reel = PushButton(FluentIcon.PLAY, self.tr("Play these clips"))
        self.reel.clicked.connect(lambda: self.playPage.emit(self.entries))
        footer.addWidget(self.reel)
        self.prev = tool(FluentIcon.LEFT_ARROW, self.tr("Previous page"), lambda: self._page(-1))
        self.next = tool(FluentIcon.RIGHT_ARROW, self.tr("Next page"), lambda: self._page(1))
        footer.addWidget(self.prev)
        footer.addWidget(self.next)
        footer.addWidget(tool(FluentIcon.SYNC, self.tr("Refresh library"), self._rescan))
        layout.addLayout(footer)
        self.reset()

    def _tab(self, key):
        self.mode = key
        self.match = None
        self.tag = ''
        with QSignalBlocker(self.search):
            self.search.clear()
        self.refresh()

    def _profile(self, *_):
        self.tag = ''
        self.match = None
        self.games = ANY_GAME
        self.refresh()

    def _filter(self, *_):
        self.games = GameFilter(self.champion.currentData(), self.outcome.currentData(), self.queue.currentData())
        self.refresh()

    def _page(self, direction):
        self.offset = max(0, self.offset + direction * PAGE_SIZE)
        self._moved = True
        self.reload.emit()

    def _rescan(self):
        self.rescan.emit()
        self.refresh()

    def refresh(self):
        self._searchTimer.stop()
        self.offset = 0
        self._moved = True
        self.reload.emit()

    def clearScope(self):
        if self.filtersGames:
            self.games = ANY_GAME
        self.match = None
        self.tag = ''
        self.refresh()

    def reset(self, match=None):
        self._searchTimer.stop()
        self.mode = 'all'
        self.match = match
        self.offset = 0
        self.tag = ''
        self.games = ANY_GAME
        self.setGames(Games())
        with QSignalBlocker(self.tabs), QSignalBlocker(self.source), QSignalBlocker(self.search):
            self.tabs.setCurrentItem('all')
            self.search.clear()
            self.source.clear()
        self.profiles = ()
        self.render((), 0)
        self._moved = True

    @property
    def profile(self):
        index = self.source.currentIndex()
        if 0 <= index < len(self.profiles):
            return self.profiles[index]
        return None

    @staticmethod
    def _offer(box, choices, index):
        """choices: (text, data). An open menu finds its entry by the text, so it cannot outlive a change."""
        if [item.text for item in box.items] != [text for text, _ in choices]:
            box._closeComboMenu()
        with QSignalBlocker(box):
            box.clear()
            for text, data in choices:
                box.addItem(text, userData=data)
            box.setCurrentIndex(index)

    def setProfiles(self, profiles, current, signed):
        labels = []
        for i, profile in enumerate(profiles):
            if profile == LOCAL:
                label = self.tr("Local videos")
            elif profile == signed:
                label = self.tr("My games")
            else:
                label = self.tr("Profile %1").replace('%1', str(i + 1))
            if profile.server:
                label += ' · ' + profile.server
            labels.append((label, profile))
        self.profiles = profiles
        self._offer(self.source, labels, profiles.index(current) if current in profiles else 0)
        self.source.setVisible(bool(profiles))

    @property
    def choosing(self):
        """A list is open: a reload would exchange its entries under the pointer."""
        menus = (box.dropMenu for box in (self.source, self.champion, self.outcome, self.queue))
        return any(menu and isValid(menu) and menu.isVisible() for menu in menus)

    @property
    def filtersGames(self):
        """The mistakes are compared over the last games of all champions, a match is one game already."""
        return self.mode != 'patterns' and self.match is None

    def setGames(self, games):
        """Offer what the listed entries contain, and keep a chosen name that they no longer do."""
        self._listed = games
        champions, modes = dict(games.champions), dict(games.modes)
        for names, chosen in ((champions, self.games.champion), (modes, self.games.mode)):
            if chosen:
                names.setdefault(chosen, 0)
        for box, everything, choices, chosen in (
                (self.champion, ('', self.tr("All champions")), champions.items(), self.games.champion),
                (self.outcome, (None, self.tr("All results")), ((True, games.won), (False, games.lost)), self.games.won),
                (self.queue, ('', self.tr("All game modes")), modes.items(), self.games.mode)):
            offered = [everything[::-1]]
            offered += [(f'{_outcome(value) if box is self.outcome else value} ({count})', value) for value, count in choices]
            self._offer(box, offered, [value for _, value in offered].index(chosen))
            box.setVisible(self.filtersGames and (games.known > 0 or self.games != ANY_GAME))

    def setLocation(self, folder):
        self._locationText.setText(str(folder) if folder else self.tr("Choose your OBS folder or add a local video."))
        self.restore.setEnabled(bool(folder))
        self.cleanup.setEnabled(bool(folder))

    def _choose(self, value):
        if isinstance(value, Pattern):
            self.tag = value.tag
            with QSignalBlocker(self.search):
                self.search.clear()
            self.refresh()
        else:
            self.openItem.emit(value)

    def _row(self, entry):
        if isinstance(entry, Pattern):
            games = self.tr("1 game") if entry.games == 1 else self.tr("%1 games").replace('%1', str(entry.games))
            label = games + '   ·   ' + self._notes(entry.count)
            recent, previous = min(self._reviewed, 10), min(10, max(0, self._reviewed - 10))
            trend = self.tr("Recent %1").replace('%1', f'{entry.recent}/{recent}')
            if previous:
                trend += '   ·   ' + self.tr("Previous %1").replace('%1', f'{entry.previous}/{previous}')
            return Row(entry.tag, label, entry, trend, 'mistake', FluentIcon.FLAG)
        if isinstance(entry, Moment):
            note = entry.note
            label = note.tag or note.note or (self.tr("Favorite") if self.mode == 'favorites' else self.tr("Clip"))
            title, info = _recording_title(entry.item)
            detail = title + '   ·   ' + info
            time = clock_text(note.position_ms)
            kind, icon = 'favorite', FluentIcon.HEART
            if note.end_ms is not None:
                time += ' – ' + clock_text(note.end_ms)
                kind, icon = 'clip', FluentIcon.CUT
            if note.mistake:
                kind, icon = 'mistake', FluentIcon.FLAG
            return Row(label, detail, entry, time, kind, icon)
        if isinstance(entry, Item):
            title, detail = _recording_title(entry)
            if entry.match.account != LOCAL.account:
                detail += '   ·   ' + self.tr("Game %1").replace('%1', str(entry.match.game_id))
            if entry.notes:
                detail += '   ·   ' + self._notes(entry.notes)
            badge = ''
            if entry.clips:
                badge = self.tr("1 clip") if entry.clips == 1 else self.tr("%1 clips").replace('%1', str(entry.clips))
            return Row(title, detail, entry, badge, 'clip' if badge else '', delete=self.tr("Delete"))
        raise TypeError("Unknown library entry")

    def _incomplete(self):
        if self.profile == LOCAL:
            text = self.tr("%1 without a known champion and result. The filters leave them out.")
        else:
            text = self.tr("%1 without a known champion and result. The filters leave them out. "
                           "Seraphine looks them up while this account is signed in to the League client.")
        return text.replace('%1', str(self._listed.unknown))

    def canDelete(self, item):
        return (self.mode == 'all' and not self._searchTimer.isActive() and isinstance(item, Item)
                and any(entry is item for entry in self.entries))

    def _notes(self, count):
        return self.tr("1 note") if count == 1 else self.tr("%1 notes").replace('%1', str(count))

    def render(self, entries, reviewed=0):
        self._reviewed = reviewed
        self.entries = entries[:PAGE_SIZE]
        fill = self.list.fill if self._moved else self.list.refill
        self._moved = False
        self.list.setVisible(bool(entries))
        fill(self._row(entry) for entry in self.entries)
        self.empty.setVisible(not entries)
        self.prev.setVisible(self.offset > 0)
        self.next.setVisible(len(entries) > PAGE_SIZE)
        self.reel.setVisible(bool(entries) and self.mode == 'clips')
        self.backup.setEnabled(self.profile is not None)
        filtered = self.filtersGames and self.games != ANY_GAME
        self.scope.setVisible(bool(self.tag or self.match or filtered))
        incomplete = self.filtersGames and self._listed.unknown > 0 and (
            filtered or not self._listed.known and self.profile != LOCAL)
        self.explanation.setVisible(self.mode == 'patterns' or self.match is not None or incomplete)
        if incomplete:
            self.explanation.setText(self._incomplete())
        elif self.match:
            self.explanation.setText(self.tr("Recordings for game %1").replace('%1', str(self.match.game_id)))
        elif self.tag:
            self.explanation.setText(self.tr("Mistakes tagged “%1”").replace('%1', self.tag))
        else:
            self.explanation.setText(self.tr(
                "Only notes marked as mistakes count. Compare the last 10 reviewed games with the previous 10."))
        if entries:
            self.count.setText(self.tr("Showing %1").replace('%1', f'{self.offset + 1}–{self.offset + len(self.entries)}'))
        else:
            self.count.clear()
            self.pick.setVisible(not self.profile)
            self.setup.hide()
            if self.search.text() or self.tag or self.match or filtered:
                text = self.tr("No matches found"), self.tr("Try a different filter or folder.")
            elif self.mode == 'patterns':
                text = self.tr("No mistakes tagged yet"), self.tr("Open a recording, add a tag and mark the note as a mistake.")
            elif self.mode != 'all':
                text = self.tr("Nothing saved here yet"), self.tr("Open a recording to save clips and favorite frames.")
            else:
                text = self.tr("Your recordings will appear here"), self.tr(
                    "Record your matches with OBS or add an existing video. You can review it without the game client.")
                self.setup.setVisible(self._offersOBS and not cfg.get(cfg.obsEnabled))
            self.emptyTitle.setText(text[0])
            self.emptyText.setText(text[1])
