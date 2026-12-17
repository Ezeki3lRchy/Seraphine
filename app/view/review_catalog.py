"""Browse local recordings, saved ranges and explicitly tagged mistakes."""
from datetime import datetime
from html import escape
import re

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, ComboBox, FluentIcon, IconWidget,
                                       LineEdit, Pivot, PrimaryPushButton, PushButton, TitleLabel,
                                       TransparentPushButton)
from app.lol.recording_review import LOCAL, PAGE_SIZE, Item, Moment, Pattern
from app.view.review_widgets import ReviewList, Row, clock_text, tool


def _recording_title(item):
    stem = item.clip.path.stem
    # Keep the original filename on disk. Split the standard OBS name into two readable lines.
    match = re.fullmatch(
        r'(\d{4}-\d\d-\d\d) (\d\d)-(\d\d)-\d\d \[([^\]]+)\] \[([^\]]+)\] (.+) '
        r'(\d+)-(\d+)-(\d+) (\d+)m(\d\d)s( \(\d+\))?', stem)
    if not match:
        return stem, datetime.fromtimestamp(item.started).strftime('%Y-%m-%d  ·  %H:%M')
    day, hour, minute, mode, result, champion, k, d, a, mins, secs, duplicate = match.groups()
    title = f'{champion}   ·   {result}   ·   {k} / {d} / {a}' + (duplicate or '')
    return title, f'{day}  {hour}:{minute}   ·   {mode}   ·   {mins}:{secs}'


class ReviewCatalog(QWidget):
    reload = Signal()
    openItem = Signal(object)
    deleteItem = Signal(object)
    playPage = Signal(object)
    chooseFolder = Signal()
    importVideo = Signal()
    exportData = Signal()
    importData = Signal()

    def __init__(self):
        super().__init__()
        self.profiles = ()
        self.entries = ()
        self.mode = 'all'
        self.tag = ''
        self.match = None
        self.offset = 0
        self._reviewed = 0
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
        self.source.setFixedWidth(154)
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
        self.location.setTextFormat(Qt.PlainText)
        self.location.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        location.addWidget(self.location, 1)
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
        self.search = LineEdit()
        self.search.setPlaceholderText(self.tr("Find a recording, tag or note"))
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(230)
        self.search.textChanged.connect(lambda: self._searchTimer.start())
        filters.addWidget(self.search)
        layout.addLayout(filters)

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
        self.pick = PushButton(FluentIcon.FOLDER, self.tr("Choose folder"))
        self.pick.clicked.connect(self.chooseFolder.emit)
        center.addWidget(self.pick, 0, Qt.AlignHCenter)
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
        footer.addWidget(tool(FluentIcon.SYNC, self.tr("Refresh library"), self.refresh))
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
        self.refresh()

    def _page(self, direction):
        self.offset = max(0, self.offset + direction * PAGE_SIZE)
        self.reload.emit()

    def refresh(self):
        self._searchTimer.stop()
        self.offset = 0
        self.reload.emit()

    def clearScope(self):
        self.match = None
        self.tag = ''
        self.refresh()

    def reset(self, match=None):
        self._searchTimer.stop()
        self.mode = 'all'
        self.match = match
        self.offset = 0
        self.tag = ''
        with QSignalBlocker(self.tabs), QSignalBlocker(self.source), QSignalBlocker(self.search):
            self.tabs.setCurrentItem('all')
            self.search.clear()
            self.source.clear()
        self.profiles = ()
        self.render((), 0)

    @property
    def profile(self):
        index = self.source.currentIndex()
        if 0 <= index < len(self.profiles):
            return self.profiles[index]
        return None

    def setProfiles(self, profiles, current, signed):
        with QSignalBlocker(self.source):
            self.source.clear()
            self.profiles = profiles
            for i, profile in enumerate(profiles):
                if profile == LOCAL:
                    label = self.tr("Local videos")
                elif profile == signed:
                    label = self.tr("My games")
                else:
                    label = self.tr("Profile %1").replace('%1', str(i + 1))
                if profile.server:
                    label += ' · ' + profile.server
                self.source.addItem(label)
            if current in profiles:
                self.source.setCurrentIndex(profiles.index(current))
        self.source.setVisible(bool(profiles))

    def setLocation(self, folder):
        self._folder = str(folder) if folder else self.tr("Choose your OBS folder or add a local video.")
        self.location.setToolTip(escape(self._folder))
        self.location.setText(self.location.fontMetrics().elidedText(self._folder, Qt.ElideMiddle, self.location.width()))
        self.restore.setEnabled(bool(folder))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_folder'):
            self.location.setText(self.location.fontMetrics().elidedText(
                self._folder, Qt.ElideMiddle, max(120, self.width() - 215)))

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

    def canDelete(self, item):
        return (self.mode == 'all' and not self._searchTimer.isActive() and isinstance(item, Item)
                and any(entry is item for entry in self.entries))

    def _notes(self, count):
        return self.tr("1 note") if count == 1 else self.tr("%1 notes").replace('%1', str(count))

    def render(self, entries, reviewed=0):
        self._reviewed = reviewed
        self.entries = entries[:PAGE_SIZE]
        self.list.fill(self._row(entry) for entry in self.entries)
        self.list.setVisible(bool(entries))
        self.empty.setVisible(not entries)
        self.prev.setVisible(self.offset > 0)
        self.next.setVisible(len(entries) > PAGE_SIZE)
        self.reel.setVisible(bool(entries) and self.mode == 'clips')
        self.backup.setEnabled(self.profile is not None)
        self.scope.setVisible(bool(self.tag or self.match))
        self.explanation.setVisible(self.mode == 'patterns' or self.match is not None)
        if self.match:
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
            if self.search.text() or self.tag or self.match:
                text = self.tr("No matches found"), self.tr("Try a different filter or folder.")
            elif self.mode == 'patterns':
                text = self.tr("No mistakes tagged yet"), self.tr("Open a recording, add a tag and mark the note as a mistake.")
            elif self.mode != 'all':
                text = self.tr("Nothing saved here yet"), self.tr("Open a recording to save clips and favorite frames.")
            else:
                text = self.tr("Your recordings will appear here"), self.tr(
                    "Link OBS in Settings or add an existing video. You can review it without the game client.")
            self.emptyTitle.setText(text[0])
            self.emptyText.setText(text[1])
