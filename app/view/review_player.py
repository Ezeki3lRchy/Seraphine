"""Embedded review player, constructed only after a local video is selected."""
from html import escape

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, ComboBox, FluentIcon, PrimaryPushButton,
                                       PushButton, StrongBodyLabel, SubtitleLabel, TransparentPushButton)
from app.lol.recording_events import Marker
from app.lol.recording_review import MAX_MS, Note
from app.view.review_editor import NoteEditor
from app.view.review_widgets import ReviewList, ReviewScrubber, Row, clock_text, tool


class ReviewPlayer(QWidget):
    goBack = Signal()
    external = Signal()
    changeNote = Signal(object, object)
    shift = Signal(int)
    exportChapters = Signal()
    finished = Signal()

    def __init__(self, parent=None, *, surface=None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget

        self.media = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.media.setAudioOutput(self.audio)
        self.surface = surface or QVideoWidget()
        self.media.setVideoOutput(self.surface)
        self.surface.setMinimumSize(200, 140)
        self.surface.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.review = None
        self.duration = 0
        self.ready = False
        self.clipEnd = None
        self.queue = []
        self.playingReel = False
        self.activeNote = None
        self._saving = False
        self._labels = {
            'start': self.tr("Game start"), 'end': self.tr("Game end"), 'death': self.tr("Death"),
            'kill': self.tr("Kill"), 'assist': self.tr("Assist"), 'dragon': self.tr("Dragon"),
            'baron': self.tr("Baron"), 'herald': self.tr("Rift Herald"), 'turret': self.tr("Turret"),
            'inhibitor': self.tr("Inhibitor")
        }
        self._build()
        self.media.positionChanged.connect(self._tick)
        self.media.playbackStateChanged.connect(self._state)
        self.media.mediaStatusChanged.connect(self._status)
        self.media.errorOccurred.connect(self._error)
        self.media.seekableChanged.connect(self._loaded)
        self.media.durationChanged.connect(self._loaded)
        self._space = QShortcut(QKeySequence(Qt.Key_Space), self)
        self._space.setContext(Qt.WidgetWithChildrenShortcut)
        self._space.activated.connect(self.toggle)

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        header = QHBoxLayout()
        self.back = tool(FluentIcon.LEFT_ARROW, self.tr("Back to library"), self.goBack.emit)
        header.addWidget(self.back)
        self.title = SubtitleLabel()
        self.title.setTextFormat(Qt.PlainText)
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        header.addWidget(self.title, 1)
        self.chapters = tool(FluentIcon.DOCUMENT, self.tr("Export timeline as subtitles"), self.exportChapters.emit)
        header.addWidget(self.chapters)
        self.outside = PushButton(FluentIcon.MOVIE, self.tr("System player"))
        self.outside.clicked.connect(self.external.emit)
        header.addWidget(self.outside)
        layout.addLayout(header)
        columns = QHBoxLayout()
        columns.setSpacing(22)
        left = QVBoxLayout()
        left.setSpacing(8)
        self.video = QStackedWidget()
        self.video.setStyleSheet("QStackedWidget { background: #101319; border-radius: 8px; }")
        self.message = BodyLabel()
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setStyleSheet("color: white; padding: 15px; background: transparent;")
        self.video.addWidget(self.message)
        self.video.addWidget(self.surface)
        left.addWidget(self.video, 1)
        self.scrubber = ReviewScrubber()
        self.scrubber.seek.connect(self.seek)
        left.addWidget(self.scrubber)
        transport = QHBoxLayout()
        transport.setSpacing(4)
        self.play = tool(FluentIcon.PLAY_SOLID, self.tr("Play or pause (Space)"), self.toggle)
        self.rewind = TransparentPushButton("−5 s")
        self.forward = TransparentPushButton("+5 s")
        for button, amount, label in ((self.rewind, -5000, self.tr("Back 5 seconds")),
                                      (self.forward, 5000, self.tr("Forward 5 seconds"))):
            button.setFixedWidth(50)
            button.setAccessibleName(label)
            button.clicked.connect(lambda checked=False, step=amount: self.seek(self.media.position() + step))
        self.elapsed = CaptionLabel('00:00 / 00:00')
        self.elapsed.setAlignment(Qt.AlignCenter)
        self.sound = tool(FluentIcon.VOLUME, self.tr("Mute or unmute"), self._mute)
        self.speed = ComboBox()
        self.speed.addItems(['0.25×', '0.5×', '0.75×', '1×', '1.5×', '2×'])
        self.speed.setCurrentIndex(3)
        self.speed.setFixedWidth(87)
        self.speed.setAccessibleName(self.tr("Playback speed"))
        self.speed.currentIndexChanged.connect(lambda i: self.media.setPlaybackRate((0.25, 0.5, 0.75, 1, 1.5, 2)[i]))
        for control in (self.play, self.rewind, self.forward, self.elapsed, self.sound, self.speed):
            transport.addWidget(control, int(control is self.elapsed))
        left.addLayout(transport)
        action = QHBoxLayout()
        action.setContentsMargins(0, 10, 0, 0)
        self.add = PrimaryPushButton(FluentIcon.ADD, self.tr("Add note"))
        self.add.clicked.connect(lambda: self.edit())
        self.cut = PushButton(FluentIcon.CUT, self.tr("Save clip"))
        self.cut.clicked.connect(lambda: self.edit(clip=True))
        self.star = tool(FluentIcon.HEART, self.tr("Favorite this frame"), self._favorite)
        action.addWidget(self.add, 1)
        action.addWidget(self.cut, 1)
        action.addWidget(self.star)
        left.addLayout(action)
        self.sync = QWidget()
        calibration = QHBoxLayout(self.sync)
        calibration.setContentsMargins(0, 4, 0, 0)
        self.syncText = CaptionLabel()
        self.syncText.setWordWrap(True)
        calibration.addWidget(self.syncText, 1)
        for offset, label in ((-1000, '−1 s'), (1000, '+1 s')):
            button = TransparentPushButton(label)
            button.setFixedWidth(56)
            button.clicked.connect(lambda checked=False, step=offset: self.shift.emit(self.review.shift_ms + step))
            calibration.addWidget(button)
        calibration.addWidget(tool(FluentIcon.ROTATE, self.tr("Reset event timing"), lambda: self.shift.emit(0)))
        left.addWidget(self.sync)
        columns.addLayout(left, 1)

        self.panels = QStackedWidget()
        self.panels.setFixedWidth(292)
        self.feed = QWidget()
        right = QVBoxLayout(self.feed)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(StrongBodyLabel(self.tr("Timeline")), 1)
        self.filter = ComboBox()
        self.filter.addItems([self.tr("All"), self.tr("Events"), self.tr("Notes"), self.tr("Clips"),
                              self.tr("Favorites"), self.tr("Mistakes")])
        self.filter.setFixedWidth(134)
        self.filter.setAccessibleName(self.tr("Timeline filter"))
        self.filter.currentIndexChanged.connect(self._fill)
        row.addWidget(self.filter)
        right.addLayout(row)
        self.list = ReviewList(compact=True)
        self.list.chosen.connect(self.jump)
        self.empty = CaptionLabel(self.tr("No markers here yet. Add a note at the current frame."))
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        right.addWidget(self.list, 1)
        right.addWidget(self.empty, 1)
        self.detail = CaptionLabel()
        self.detail.setTextFormat(Qt.PlainText)
        self.detail.setWordWrap(True)
        self.detail.setMaximumHeight(72)
        right.addWidget(self.detail)
        actions = QHBoxLayout()
        self.editButton = PushButton(FluentIcon.EDIT, self.tr("Edit"))
        self.editButton.clicked.connect(lambda: self.edit(self.activeNote))
        self.reel = PushButton(FluentIcon.PLAY, self.tr("Play clips"))
        self.reel.clicked.connect(self.playClips)
        actions.addWidget(self.editButton)
        actions.addWidget(self.reel, 1)
        right.addLayout(actions)
        self.editor = NoteEditor(self.media.position)
        self.editor.cancelled.connect(self._cancelEdit)
        self.editor.changed.connect(self.changeNote.emit)
        self.panels.addWidget(self.feed)
        self.panels.addWidget(self.editor)
        columns.addWidget(self.panels)
        layout.addLayout(columns, 1)

    def open(self, review, selected=None, advance=False):
        # The catalogue revalidates each range. Keep the active decoder for adjacent cuts
        # from the same unchanged video instead of reopening a potentially huge file.
        if self.ready and advance and selected and self.review and review.item.clip == self.review.item.clip:
            self.refresh(review)
            self.jump(selected)
            self.playingReel = True
            return
        self.release()
        self.review = review
        self._selected = selected
        self._advance = advance
        self._autoplay = True
        self._title()
        self._message(self.tr("Loading recording…"))
        self.filter.setCurrentIndex(0)
        self._cancelEdit()
        self.refresh(review)
        self._controls()
        self.media.setSource(QUrl.fromLocalFile(str(review.item.clip.path)))

    def _title(self):
        if self.review is not None:
            name = self.review.item.clip.path.name
            self.title.setText(self.title.fontMetrics().elidedText(name, Qt.ElideMiddle, self.title.width() - 2))
            self.title.setToolTip(escape(name))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._title()

    def _message(self, text):
        self.video.setCurrentWidget(self.message)
        self.message.setText(text)

    def _error(self, *args):
        if self.review is not None:
            self.ready = False
            self._controls()
            self._message(self.tr("This video could not be played here. Try the system player."))

    def _status(self, status):
        if status == self.media.MediaStatus.EndOfMedia:
            self._end()
        elif status == self.media.MediaStatus.LoadedMedia:
            self._loaded()
            if not self.ready and self.review:
                self._message(self.tr("This video does not support seeking. Try the system player."))

    def _loaded(self, *_):
        if (not self.review or self.ready or not self.media.isSeekable() or not 0 < self.media.duration() <= MAX_MS
                or self.media.mediaStatus() not in (self.media.MediaStatus.LoadedMedia,
                                                    self.media.MediaStatus.BufferedMedia)):
            return
        self.duration = self.media.duration()
        self.ready = True
        self.video.setCurrentWidget(self.surface)
        self._controls()
        self._fill()
        start = self.review.start_ms()
        self.seek(start if start < self.duration else 0)
        # Decode the requested frame without starting playback or changing system audio.
        self.media.pause()
        if self._selected is not None:
            self.jump(self._selected, autoplay=self._autoplay and self.isVisible())
            self.playingReel = self._advance
            self._selected = None

    def _controls(self):
        idle = self.ready and not self._saving and self.panels.currentWidget() is self.feed
        for widget in (self.play, self.forward, self.rewind, self.scrubber, self.speed, self.sound):
            widget.setEnabled(self.ready)
        for widget in (self.add, self.cut, self.star):
            widget.setEnabled(idle)
        for widget in (self.back, self.sync, self.outside, self.chapters):
            widget.setEnabled(not self._saving and self.panels.currentWidget() is self.feed)
        self.editButton.setEnabled(self.ready and self.activeNote is not None and not self._saving)
        self._space.setEnabled(idle)

    def _mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.sound.setIcon(FluentIcon.MUTE if self.audio.isMuted() else FluentIcon.VOLUME)

    def _state(self, *_):
        self.play.setIcon(FluentIcon.PAUSE if self.media.isPlaying() else FluentIcon.PLAY_SOLID)

    def toggle(self):
        if self.ready:
            if self.media.isPlaying():
                self.media.pause()
            else:
                self.media.play()

    def _tick(self, position):
        if self.clipEnd is not None and position >= self.clipEnd:
            self._end()
            return
        self.scrubber.setTime(position, self.duration)
        self.elapsed.setText(f'{clock_text(position)} / {clock_text(self.duration)}')

    def _end(self):
        end, self.clipEnd = self.clipEnd, None
        if end is None:
            return
        if self.queue:
            self._playClip(self.queue.pop(0))
        else:
            self.media.pause()
            if end < self.duration:
                self.media.setPosition(end)
            self._tick(end)
            if self.playingReel:
                self.playingReel = False
                self.finished.emit()

    def _resetQueue(self):
        self.queue.clear()
        self.playingReel = False
        self.clipEnd = None

    def seek(self, ms):
        if self.ready:
            self._resetQueue()
            self.media.setPosition(min(self.duration, max(0, ms)))
            self._tick(self.media.position())

    def _playClip(self, note, *, autoplay=True):
        self.clipEnd = None
        self.media.setPosition(note.position_ms)
        self.clipEnd = note.end_ms
        if autoplay:
            self.media.play()

    def playClips(self):
        self._resetQueue()
        if self.ready:
            self.queue = [n for n in self.review.notes if n.end_ms and n.end_ms <= self.duration]
            if self.queue:
                self._playClip(self.queue.pop(0))

    def jump(self, entry, *, autoplay=True):
        if not self.ready:
            return
        self._resetQueue()
        self.activeNote = entry if isinstance(entry, Note) else None
        if self.activeNote:
            self.detail.setText(entry.note or entry.tag)
            if entry.end_ms is not None and entry.end_ms <= self.duration:
                self._playClip(entry, autoplay=autoplay)
            else:
                self.media.pause()
                self.seek(entry.position_ms)
        elif isinstance(entry, Marker):
            self.detail.setText(self.tr("Starting 4 seconds before the event."))
            self.seek(entry.video_ms - 4000)
            if autoplay:
                self.media.play()
        self._controls()

    def edit(self, previous=None, clip=False):
        if not self.ready or self._saving:
            return
        self._resetQueue()
        self.media.pause()
        self.panels.setCurrentWidget(self.editor)
        self.editor.begin(self.duration, previous, clip)
        self._controls()

    def _favorite(self):
        if self.ready and not self._saving:
            self.changeNote.emit(None, Note(self.media.position(), favorite=True))

    def _cancelEdit(self):
        self.panels.setCurrentWidget(self.feed)
        self._controls()

    def saving(self, active):
        self._saving = active
        self.editor.setEnabled(not active)
        self._controls()

    def refresh(self, review):
        self.review = review
        self.activeNote = None
        self.detail.clear()
        self.saving(False)
        self._cancelEdit()
        self.sync.setVisible(bool(review.track.events))
        self.syncText.setText(self.tr("Estimated event timing  %1 s").replace('%1', f'{review.shift_ms / 1000:+g}'))
        self._fill()

    def _fill(self, *_):
        if not self.review:
            return
        self.activeNote = None
        self.editButton.setEnabled(False)
        self.detail.clear()
        mode = self.filter.currentIndex()
        rows, points = [], []
        for e in self.review.markers(self.duration if self.ready else MAX_MS):
            title = self._labels[e.kind]
            points.append((0, e.video_ms, None, e.kind, title))
            if mode in (0, 1):
                label = self.tr("Game %1").replace('%1', clock_text(e.game_ms))
                rows.append((e.video_ms, Row(title, label, e, clock_text(e.video_ms), e.kind)))
        hasClips = False
        for n in self.review.notes:
            kind = 'mistake' if n.mistake else 'clip' if n.end_ms else 'favorite' if n.favorite else 'note'
            flags = []
            if n.mistake:
                flags.append(self.tr("Mistake"))
            if n.favorite:
                flags.append(self.tr("Favorite"))
            if n.end_ms:
                length = n.end_ms - n.position_ms
                duration = f'{length / 1000:g} s' if length < 10000 else clock_text(length)
                flags.append(self.tr("Clip") + ' · ' + duration)
                hasClips |= n.end_ms <= self.duration
            title = n.tag or (flags[0] if flags else self.tr("Note"))
            points.append((1, n.position_ms, n.end_ms, kind, title))
            if mode in (0, 2) or mode == 3 and n.end_ms or mode == 4 and n.favorite or mode == 5 and n.mistake:
                desc = ' · '.join(flags + [n.note]) if n.note else ' · '.join(flags)
                rows.append((n.position_ms, Row(title, desc, n, clock_text(n.position_ms), kind)))
        self.scrubber.points = tuple(points)
        self.scrubber.update()
        self.list.fill(row for _, row in sorted(rows, key=lambda pair: pair[0]))
        self.list.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.reel.setEnabled(self.ready and hasClips)

    def suspend(self):
        self._autoplay = False
        if self.ready:
            self.media.pause()

    def hideEvent(self, event):
        self.suspend()
        super().hideEvent(event)

    def release(self):
        self.ready = False
        self.review = None
        self.duration = 0
        self._resetQueue()
        self.media.stop()
        self.media.setSource(QUrl())
        self.list.clear()
        self.scrubber.points = ()
        self._tick(0)
        self.title.clear()
        self.detail.clear()
        self.editor.note.clear()
        self.editor.tag.clear()
        self.editor.previous = self.activeNote = self._selected = None
        self.panels.setCurrentWidget(self.feed)
        self.saving(False)
