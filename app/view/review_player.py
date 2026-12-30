"""
Embedded review player, constructed only after a local video is selected.

See the README's "Playback controls" for the keys and mouse actions.
"""
from dataclasses import replace

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from app.common.config import cfg
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, ComboBox, FluentIcon, PlainTextEdit, PrimaryPushButton,
                                       PushButton, Slider, StrongBodyLabel, SubtitleLabel, TransparentPushButton,
                                       setCustomStyleSheet)
from app.components.elided_text import ElidedText
from app.lol.recording_events import Marker
from app.lol.recording_review import MAX_MS, Note
from app.view.review_editor import NoteEditor, delete_question, validated_note
from app.view.review_screen import FullScreen
from app.view.review_widgets import ReviewList, ReviewScrubber, Row, clock_text, hint, tool

SPEEDS = (0.25, 0.5, 0.75, 1, 1.5, 2)
NORMAL = SPEEDS.index(1)
# Playback of an event starts this long before it
LEAD = 4000


class ReviewPlayer(QWidget):
    goBack = Signal()
    external = Signal()
    changeNote = Signal(object, object)
    shift = Signal(int)
    exportChapters = Signal()
    shareVideo = Signal()
    finished = Signal()

    def __init__(self, parent=None, *, surface=None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget

        self.media = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.media.setAudioOutput(self.audio)
        # When a recording ends, Qt's sound thread disconnects from the audio output. The first time, PySide looks for a
        # Python override of that, which needs the interpreter lock. A jump in the main thread at that moment has it and
        # waits for a lock of the sound thread, so the application stands still for ever (seen on Windows).
        # After a disconnect here, PySide knows the answer.
        self.audio.volumeChanged.connect(self._state)
        self.audio.volumeChanged.disconnect(self._state)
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
        self.full = None  # the FullScreen window while the video is in it
        self.loop = [None, None]  # where the repeated part starts and ends
        self.looping = False
        self._inLoop = False
        self._wanted = None  # the newest place asked for while the picture of an earlier one is awaited
        self._picture = None  # start and end of the shown picture in ms, None until the one of a jump arrived
        self._frame = None  # the last picture itself, shown again in place of an empty one
        self._keeping = False
        self._refused = None  # a picture that seemed to be from before the jump
        self._edge = None  # middle and length of the picture that single steps forward started from
        self._back = None  # start and length of the picture that single steps back started from, how far they went
        self._steps = 0  # single pictures to go once the awaited one is shown
        self._reach = 0  # the last place with a picture for single steps
        self._seen = 0  # end of the last picture that was ever shown
        self._resume = False
        self._played = False  # whether it played before it stopped
        self._ended = False
        self._fromEnd = 100
        self._lastSpeed = NORMAL
        self._double = False
        self._rest = None  # where the ended video rested when a click started it again
        self._wheel = 0
        self._landing = QTimer(self)
        self._landing.setSingleShot(True)
        self._landing.setInterval(1000)
        self._landing.timeout.connect(self._waited)
        self._keepVolume = QTimer(self)
        self._keepVolume.setSingleShot(True)
        self._keepVolume.setInterval(600)
        self._keepVolume.timeout.connect(self._storeVolume)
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
        self.surface.videoSink().videoFrameChanged.connect(self._shown)
        self.surface.installEventFilter(self)
        self.setFocusPolicy(Qt.StrongFocus)
        self._shortcuts = self._keys(self, Qt.WidgetWithChildrenShortcut)
        self._setVolume(cfg.get(cfg.reviewVolume))

    def _keys(self, widget, context):
        """Playback shortcuts for the player and full screen."""
        second, minute = 1000, 60000
        table = [
            ('Space', self.toggle, False),
            ('Left', lambda: self.hop(-second), True), ('Right', lambda: self.hop(second), True),
            ('Ctrl+Left', lambda: self.hop(-30 * second), True), ('Ctrl+Right', lambda: self.hop(30 * second), True),
            ('Shift+Left', lambda: self.hop(-minute), True), ('Shift+Right', lambda: self.hop(minute), True),
            ('Ctrl+Alt+Left', lambda: self.hop(-5 * minute), True),
            ('Ctrl+Alt+Right', lambda: self.hop(5 * minute), True),
            ('Backspace', lambda: self.seek(0), False),
            ('D', lambda: self.step(-1), True), ('F', lambda: self.step(1), True),
            ('Up', lambda: self._louder(5), True), ('Down', lambda: self._louder(-5), True),
            ('M', self._mute, False),
            ('X', lambda: self._faster(-1), False), ('C', lambda: self._faster(1), False),
            ('Z', self._normalSpeed, False),
            ('[', self._loopStart, False), (']', self._loopEnd, False), ('\\', self._loopSwitch, False),
            ('P', self._favorite, False),
            ('Shift+PgUp', lambda: self._mark(-1), False), ('Shift+PgDown', lambda: self._mark(1), False),
            ('Return', self.fullScreen, False), ('Enter', self.fullScreen, False),
        ]
        shortcuts = []
        for key, action, repeats in table:
            shortcut = QShortcut(QKeySequence(key), widget)
            shortcut.setContext(context)
            shortcut.setAutoRepeat(repeats)
            shortcut.activated.connect(action)
            shortcut.activated.connect(self._reveal)
            shortcuts.append(shortcut)
        return shortcuts

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        header = QHBoxLayout()
        self.back = tool(FluentIcon.LEFT_ARROW, self.tr("Back to library"), self.goBack.emit)
        header.addWidget(self.back)
        self.title = SubtitleLabel()
        self._titleText = ElidedText(self.title)
        header.addWidget(self.title, 1)
        self.share = tool(FluentIcon.SHARE, self.tr("Share video"), self.shareVideo.emit)
        header.addWidget(self.share)
        self.chapters = tool(FluentIcon.DOCUMENT, self.tr("Export timeline as subtitles"), self.exportChapters.emit)
        header.addWidget(self.chapters)
        self.outside = PushButton(FluentIcon.MOVIE, self.tr("System player"))
        self.outside.clicked.connect(self.external.emit)
        header.addWidget(self.outside)
        layout.addLayout(header)
        columns = QHBoxLayout()
        columns.setSpacing(22)
        left = self.left = QVBoxLayout()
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
        # The progress bar and the row under it move to the full screen together
        self.controls = QWidget()
        inside = QVBoxLayout(self.controls)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(8)
        self.scrubber = ReviewScrubber()
        self.scrubber.seek.connect(self.seek)
        self.scrubber.drag.connect(self._scrub)
        self.scrubber.holding.connect(self._hold)
        inside.addWidget(self.scrubber)
        transport = QHBoxLayout()
        transport.setSpacing(3)
        self.play = tool(FluentIcon.PLAY_SOLID, self.tr("Play or pause (Space)"), self.toggle)
        self.rewind = TransparentPushButton("−5 s")
        self.rewindOne = TransparentPushButton("−1 s")
        self.forwardOne = TransparentPushButton("+1 s")
        self.forward = TransparentPushButton("+5 s")
        stepStyle = "TransparentPushButton[hasIcon=false] { padding: 5px 3px 6px; }"
        for button, amount, label in ((self.rewind, -5000, self.tr("Back 5 seconds")),
                                      (self.rewindOne, -1000, self.tr("Back 1 second (←)")),
                                      (self.forwardOne, 1000, self.tr("Forward 1 second (→)")),
                                      (self.forward, 5000, self.tr("Forward 5 seconds"))):
            setCustomStyleSheet(button, stepStyle, stepStyle)
            button.setMinimumWidth(40)
            button.setAccessibleName(label)
            hint(button, label)
            button.clicked.connect(lambda checked=False, step=amount: self.hop(step))
        self.elapsed = CaptionLabel('00:00 / 00:00')
        self.elapsed.setAlignment(Qt.AlignCenter)
        self.sound = tool(FluentIcon.VOLUME, self.tr("Mute or unmute (M)"), self._mute)
        self.volume = Slider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setMinimumWidth(38)
        self.volume.setMaximumWidth(80)
        self.volume.setFocusPolicy(Qt.NoFocus)
        self.volume.setAccessibleName(self.tr("Volume"))
        hint(self.volume, '')
        self.volume.valueChanged.connect(self._volume)
        self.speed = ComboBox()
        self.speed.addItems([f'{speed}×' for speed in SPEEDS])
        self.speed.setCurrentIndex(NORMAL)
        self.speed.setFixedWidth(87)
        self.speed.setAccessibleName(self.tr("Playback speed"))
        hint(self.speed, self.tr("Playback speed: slower (X), faster (C), normal (Z)"))
        self.speed.currentIndexChanged.connect(self._rate)
        self.whole = tool(FluentIcon.FULL_SCREEN, self.tr("Full screen (Enter)"), self.fullScreen)
        for control in (self.play, self.rewind, self.rewindOne, self.forwardOne, self.forward, self.elapsed,
                        self.sound, self.volume, self.speed, self.whole):
            transport.addWidget(control, int(control is self.elapsed))
        inside.addLayout(transport)
        left.addWidget(self.controls)
        action = QHBoxLayout()
        action.setContentsMargins(0, 10, 0, 0)
        self.add = PrimaryPushButton(FluentIcon.ADD, self.tr("Add note"))
        self.add.clicked.connect(lambda: self.edit())
        self.cut = PushButton(FluentIcon.CUT, self.tr("Save clip"))
        self.cut.clicked.connect(lambda: self.edit(clip=True))
        self.star = tool(FluentIcon.HEART, self.tr("Favorite this frame (P)"), self._favorite)
        action.addWidget(self.add, 1)
        action.addWidget(self.cut, 1)
        action.addWidget(self.star)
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
        left.addLayout(action)
        columns.addLayout(left, 1)

        self.panels = QStackedWidget()
        # Leaves the video a 16:9 area at every window size (app/common/window_size.py)
        self.panels.setFixedWidth(305)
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
        self.filter.currentIndexChanged.connect(lambda: self._fill())
        row.addWidget(self.filter)
        right.addLayout(row)
        self.list = ReviewList(compact=True)
        # A click on a row leaves the player's keys working
        self.list.setFocusPolicy(Qt.TabFocus)
        self.list.chosen.connect(self.jump)
        self.empty = CaptionLabel(self.tr("No markers here yet. Add a note at the current frame."))
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        right.addWidget(self.list, 1)
        right.addWidget(self.empty, 1)
        self._noteControls(right)
        self.editor = NoteEditor(self._place)
        self.editor.cancelled.connect(self._cancelEdit)
        self.editor.changed.connect(self.changeNote.emit)
        self.panels.addWidget(self.feed)
        self.panels.addWidget(self.editor)
        columns.addWidget(self.panels)
        layout.addLayout(columns, 1)

    def _noteControls(self, right):
        self.noteHeader = QWidget()
        heading = QHBoxLayout(self.noteHeader)
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(4)
        title = StrongBodyLabel()
        self.noteTitle = ElidedText(title, mode=Qt.ElideRight)
        heading.addWidget(title, 1)
        self.editButton = TransparentPushButton(FluentIcon.EDIT, self.tr("Edit"))
        self.editButton.clicked.connect(lambda: self.edit(self.activeNote))
        self.deleteNote = tool(FluentIcon.DELETE, QCoreApplication.translate("NoteEditor", "Delete this note"),
                               lambda: self._deleting(True))
        heading.addWidget(self.editButton)
        heading.addWidget(self.deleteNote)
        right.addWidget(self.noteHeader)
        self.detail = PlainTextEdit()
        self.detail.setMaximumHeight(90)
        self.detail.setAccessibleName(QCoreApplication.translate("NoteEditor", "Review note"))
        self.detail.setPlaceholderText(QCoreApplication.translate("NoteEditor", "What happened? What will you try next time?"))
        self.detail.setTabChangesFocus(True)
        self.detail.installEventFilter(self)
        self.detail.textChanged.connect(self._draftChanged)
        right.addWidget(self.detail)
        self.noteHint = CaptionLabel()
        self.noteHint.setWordWrap(True)
        self.noteHint.setTextFormat(Qt.PlainText)
        right.addWidget(self.noteHint)
        actions = QHBoxLayout()
        self.saveNote = PrimaryPushButton(FluentIcon.SAVE, QCoreApplication.translate("NoteEditor", "Save"))
        self.saveNote.clicked.connect(self._saveText)
        self.reel = PushButton(FluentIcon.PLAY, self.tr("Play clips"))
        self.reel.clicked.connect(self.playClips)
        self.cancelDelete = PushButton(QCoreApplication.translate("NoteEditor", "Cancel"))
        self.cancelDelete.clicked.connect(lambda: self._deleting(False))
        self.confirmDelete = PushButton(FluentIcon.DELETE, QCoreApplication.translate("NoteEditor", "Delete"))
        self.confirmDelete.clicked.connect(self._removeNote)
        for button in (self.saveNote, self.reel, self.cancelDelete, self.confirmDelete):
            actions.addWidget(button, 1)
        for button in (self.editButton, self.deleteNote, self.saveNote, self.cancelDelete, self.confirmDelete):
            button.setFocusPolicy(Qt.TabFocus)
            button.installEventFilter(self)
        right.addLayout(actions)
        self._showNote(None)

    def open(self, review, selected=None, advance=False):
        # The catalogue revalidates each range. Keep the active decoder for adjacent cuts
        # from the same unchanged video instead of reopening a potentially huge file.
        if self.ready and advance and selected and self.review and review.item.clip == self.review.item.clip:
            self.refresh(review)
            self.jump(selected)
            self.playingReel = True
            return
        self._unload()
        self.review = review
        self._selected = selected
        self._advance = advance
        self._autoplay = True
        self._titleText.setText(review.item.clip.path.name)
        self._message(self.tr("Loading recording…"))
        self.filter.setCurrentIndex(0)
        self._cancelEdit()
        self.refresh(review)
        self._controls()
        self.media.setSource(QUrl.fromLocalFile(str(review.item.clip.path)))

    def _message(self, text):
        self.video.setCurrentWidget(self.message)
        self.message.setText(text)

    def _error(self, *args):
        if self.review is not None:
            self.ready = False
            self.leaveFullScreen()
            self._controls()
            self._message(self.tr("This video could not be played here. Try the system player."))

    def _status(self, status):
        if status == self.media.MediaStatus.EndOfMedia and self.ready:
            if self._wanted is not None:
                played = self._played  # a paused jump to the end of a recording without sound reports it too
                self._landed()
                if played:
                    self.media.play()
            elif self.clipEnd is not None and self.media.position() < self.clipEnd - 100:
                # The clip before this one ended with the recording, and _tick has already gone on
                self._go(self.media.position())
                self.media.play()
            elif self.clipEnd is not None:
                self._end()
            elif self.looping and self._inLoop:
                self._go(self.loop[0])
                self.media.play()
            else:
                self._last()
        elif status == self.media.MediaStatus.LoadedMedia:
            self._loaded()
            if not self.ready and self.review:
                self.leaveFullScreen()
                self._message(self.tr("This video does not support seeking. Try the system player."))

    def _loaded(self, *_):
        if (not self.review or self.ready or not self.media.isSeekable() or not 0 < self.media.duration() <= MAX_MS
                or self.media.mediaStatus() not in (self.media.MediaStatus.LoadedMedia,
                                                    self.media.MediaStatus.BufferedMedia)):
            return
        self.duration = self._reach = self.media.duration()
        self.ready = True
        self.message.clear()  # the page shows it behind the full screen
        if self.full is None:
            self.video.setCurrentWidget(self.surface)
        self._controls()
        if self.isVisible() and self.full is None:
            self.setFocus()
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
        reading = self.panels.currentWidget() is self.feed
        idle = self.ready and not self._saving and reading
        # A click on the video leaves the cursor in the note that is being written
        self.setFocusPolicy(Qt.StrongFocus if reading else Qt.NoFocus)
        for widget in (self.play, self.rewind, self.rewindOne, self.forwardOne, self.forward, self.scrubber,
                       self.speed, self.sound, self.volume):
            widget.setEnabled(self.ready)
        for widget in (self.add, self.cut, self.star, self.whole, self.share):
            widget.setEnabled(idle)
        for widget in (self.back, self.sync, self.outside, self.chapters):
            widget.setEnabled(not self._saving and reading)
        self.feed.setEnabled(idle)
        for shortcut in self._shortcuts:
            shortcut.setEnabled(idle)

    def _mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.sound.setIcon(FluentIcon.MUTE if self.audio.isMuted() else FluentIcon.VOLUME)

    def _setVolume(self, percent):
        from PySide6.QtMultimedia import QtAudio
        scale = QtAudio.VolumeScale
        self.volume.blockSignals(True)
        self.volume.setValue(percent)
        self.volume.blockSignals(False)
        self.volume.setToolTip(self.tr("Volume %1% (↑ ↓ or the mouse wheel)").replace('%1', str(percent)))
        # Equal steps of the slider sound equally large
        self.audio.setVolume(QtAudio.convertVolume(percent / 100, scale.LogarithmicVolumeScale, scale.LinearVolumeScale))

    def _volume(self, percent):
        self._setVolume(percent)
        if self.audio.isMuted():
            self._mute()
        self._keepVolume.start()

    def _louder(self, percent):
        self._volume(min(100, max(0, self.volume.value() + percent)))

    def _storeVolume(self):
        self._keepVolume.stop()
        cfg.set(cfg.reviewVolume, self.volume.value())

    def _faster(self, steps):
        self.speed.setCurrentIndex(min(len(SPEEDS) - 1, max(0, self.speed.currentIndex() + steps)))

    def _rate(self, index):
        self.media.setPlaybackRate(SPEEDS[index])
        if index != NORMAL:
            self._lastSpeed = index

    def _normalSpeed(self):
        """1x, or back to the last other speed"""
        self.speed.setCurrentIndex(self._lastSpeed if self.speed.currentIndex() == NORMAL else NORMAL)

    def eventFilter(self, obj, event):
        if obj is self.detail:
            if event.type() == QEvent.ShortcutOverride and not obj.isReadOnly():
                # Arrows, Space and letter keys belong to the text until focus leaves it.
                event.accept()
                return True
            if event.type() == QEvent.FocusIn and self.playingReel:
                # A second recording must not replace a note while the user is typing.
                self.playingReel = False
        elif obj is self.surface:
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._double = False
                self._rest = self._place() if self._ended else None
            elif event.type() == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
                self._double = True
            elif event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                if self.full is None and self.panels.currentWidget() is self.feed:
                    self.setFocus()
                # The first click of a double click has already switched playback: this puts it back
                self.toggle()
                if self._double:
                    self._double = False
                    if self._rest is not None and self.ready:
                        self._go(self._rest)
                        self._ended = True
                    self.fullScreen()
                return True
            elif event.type() == QEvent.Wheel:
                self._wheel += event.angleDelta().y()
                notches = int(self._wheel / 120)
                self._wheel -= notches * 120
                if notches and self.ready:
                    self._louder(5 * notches)
                    self._reveal()
                return True
        elif (event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress)
              and event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter)
              and not event.modifiers() & ~Qt.KeypadModifier):
            # A focused note button takes precedence over play/pause and full screen.
            if event.type() == QEvent.ShortcutOverride:
                event.accept()
                return True
            if event.key() != Qt.Key_Space:
                if not event.isAutoRepeat():
                    obj.click()
                return True
        return super().eventFilter(obj, event)

    def fullScreen(self):
        """The video over the whole screen, or back in the page"""
        if self.full is not None:
            self.leaveFullScreen()
            return
        if not self.ready or self._saving or self.panels.currentWidget() is not self.feed:
            return
        self.full = FullScreen(self.surface, self.controls, self.screen())
        self.full.setWindowTitle(self.review.item.clip.path.name)
        self.full.setWindowIcon(self.window().windowIcon())
        self.full.closing.connect(self.leaveFullScreen)
        self._pageShortcuts, self._shortcuts = self._shortcuts, self._keys(self.full, Qt.WindowShortcut)
        leave = QShortcut(QKeySequence(Qt.Key_Escape), self.full)
        leave.activated.connect(self.leaveFullScreen)
        self._wholeButton(FluentIcon.BACK_TO_WINDOW, self.tr("Leave full screen (Enter or Esc)"))
        self.surface.show()
        self.controls.show()
        self.full.start()

    def leaveFullScreen(self):
        full, self.full = self.full, None
        if full is None:
            return
        self._shortcuts = self._pageShortcuts
        self.left.insertWidget(1, self.controls)
        self.controls.show()
        self.video.addWidget(self.surface)
        self.video.setCurrentWidget(self.surface if self.ready else self.message)
        self._wholeButton(FluentIcon.FULL_SCREEN, self.tr("Full screen (Enter)"))
        # Left because a game starts, it must not take the focus from another window
        active = full.isActiveWindow()
        full.finish()
        self._controls()
        if active and self.isVisible():
            self.window().activateWindow()
            self.setFocus()

    def _wholeButton(self, icon, text):
        self.whole.setIcon(icon)
        self.whole.setToolTip(text)
        self.whole.setAccessibleName(text)

    def _reveal(self):
        if self.full is not None:
            self.full.reveal()

    def _state(self, *_):
        self.play.setIcon(FluentIcon.PAUSE if self.media.isPlaying() else FluentIcon.PLAY_SOLID)
        if self.media.playbackState() != self.media.PlaybackState.StoppedState:
            self._played = self.media.isPlaying()

    def _last(self):
        """
        The media player is stopped and black at the end. Rest on a picture shortly before it instead:
        the sound can be longer than the video, so go back twice as far until there is one.
        """
        self._fromEnd *= 2
        if self._fromEnd < 2 * self.duration:
            self._go(max(0, self.duration - self._fromEnd), self._steps)
            self._ended = True

    def _pause(self):
        self.media.pause()
        if self.ready and self._picture is None:
            # Paused before the picture of a jump arrived, the media player never shows it
            self._go(self._place())

    def toggle(self):
        if self.ready:
            if self.media.isPlaying():
                self._pause()
            else:
                self._steps = 0
                self._back = None
                if self._ended:
                    self._go(0)
                self.media.play()

    def _tick(self, position):
        if self.clipEnd is not None and position >= self.clipEnd:
            self._end()
            return
        if self.looping and self.clipEnd is None:
            if self._inLoop and position >= self.loop[1]:
                self._go(self.loop[0])
                return
            self._inLoop = self.loop[0] <= position < self.loop[1]
        if self._wanted is None:
            self._showTime(position)

    def _showTime(self, position):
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
            self._go(end)
            self._tick(end)
            if self.playingReel:
                self.playingReel = False
                self.finished.emit()

    def _resetQueue(self):
        self.queue.clear()
        self.playingReel = False
        self.clipEnd = None

    def _go(self, ms, steps=0, edge=None):
        self._wanted = self._picture = self._refused = self._back = None
        self._steps = steps
        self._edge = edge
        # A place outside the repeated part stays there
        self._inLoop = False
        self._ended = False
        self._landing.start()
        self.media.setPosition(ms)
        if self.media.playbackState() == self.media.PlaybackState.StoppedState:
            self.media.pause()  # shows the picture, which a stopped player does not

    def seek(self, ms):
        if self.ready:
            self._resetQueue()
            self._go(min(self.duration, max(0, ms)))
            self._tick(self.media.position())

    def _scrub(self, ms):
        """
        Like seek, for places that follow each other quickly. A new one ends the decoding of the one before,
        so each waits until the picture before it is shown, and only the newest is kept.
        """
        if not self.ready:
            return
        self._resetQueue()
        ms = min(self.duration, max(0, ms))
        if self._landing.isActive():
            self._steps = 0
            self._wanted = ms
            self._ended = False
            self._showTime(ms)
        else:
            self._go(ms)
            self._tick(self.media.position())

    def _landed(self):
        self._landing.stop()
        if self._wanted is not None and self.ready:
            self._go(self._wanted, self._steps)

    def _waited(self):
        """The picture of a jump did not come in time. A refused one is it when there is none for a while after the place"""
        self._landed()
        if self._refused is not None and not self._landing.isActive():
            self._arrived(*self._refused)

    def _keep(self):
        """An empty picture is black, and Qt does not report another one directly after it: put the last one back"""
        sink = self.surface.videoSink()
        if self.ready and self._frame is not None and not sink.videoFrame().isValid():
            self._keeping = True
            sink.setVideoFrame(self._frame)
            self._keeping = False

    def _shown(self, frame):
        if self._keeping:
            return
        start, end = frame.startTime() / 1000, frame.endTime() / 1000
        if start < 0:  # an empty picture: the video is closed or at its end
            self._keep()
            # A jump there while paused reports no end of a recording with sound.
            # Before the end of what was shown there are pictures: it is a late one of an earlier jump
            if (self.ready and self.media.playbackState() == self.media.PlaybackState.PausedState
                    and self.media.position() >= self._seen):
                if self._wanted is not None:
                    self._landed()
                elif self._edge is not None:
                    # Single steps went behind the last picture: look for it, one picture back at a time
                    middle, length = self._edge
                    self._reach = max(middle, round(self.media.position() - length))
                    self._go(self._reach, self._steps, self._edge if self._reach > middle else None)
                else:
                    self._last()
            return
        # Directly after the shown one: when that is not where a jump goes, the playback before it sent this one
        late = self._frame is not None and 0 < start - self._frame.startTime() / 1000 < 100
        self._frame = frame
        self._fromEnd = 100
        self._seen = min(self.duration, max(self._seen, end))
        if self._landing.isActive():
            # A picture from before the jump can still arrive after it. The one that a step back started from
            # and one behind the start of a step forward are answers to the step, however far they are
            if self._back is not None and late:
                return
            answer = (self._back is not None and start >= self._back[0] or
                      self._edge is not None and start > self._edge[0])
            if not answer and not start - 100 <= self.media.position() <= max(start, end) + 100:
                if not late and not self.media.isPlaying():
                    self._refused = (start, end)
                return
            self._landed()
        if not self._landing.isActive():
            self._arrived(start, end)

    def _arrived(self, start, end):
        if self._back is not None and start >= self._back[0] > self._back[2]:
            # There is no picture just before that one: look further back. For a place about 4 s before the next
            # picture a paused video with sound shows nothing, so return to that one before
            first, length, far = self._back
            far += max(length, far / 2)
            if far < 3500:
                self._go(max(0, round(first - far)), self._steps)
                self._back = (first, length, far)
            else:
                self._go(int(first) + 1)
            return
        self._back = None
        self._picture = (start, end)
        if start > self._reach:
            self._reach = self.duration
        if self._steps:
            self.step(self._steps)

    def _place(self):
        if self._wanted is not None:
            return self._wanted
        position = self.media.position()
        if self._picture is not None and not self.media.isPlaying() and 0 < self._picture[0] - position < 500:
            # Updated only now and then during playback, the position can be a little behind the picture after a pause
            return int(self._picture[0]) + 1
        return position

    def _hold(self, held):
        """Playback rests while the handle is dragged"""
        if held:
            self._resume = self.media.isPlaying()
            if self._resume:
                self._pause()
        elif self._resume:
            self._resume = False
            if self.ready:
                self.media.play()

    def hop(self, ms):
        self._scrub(self._place() + ms)

    def step(self, pictures):
        if not self.ready:
            return
        if self.media.isPlaying():
            self._pause()
        if self._picture is None:
            self._steps += pictures
            return
        self._steps = 0
        start, end = self._picture
        length = end - start
        if length > 0:
            # Pictures can differ in length, so a single step goes just over the border of the shown one, 4 ms because
            # the stored times are rounded to milliseconds. Several steps count with the length of the shown one
            inside = length / 2 if abs(pictures) > 1 else min(length / 2, 4)
            far = (abs(pictures) - 1) * length + inside
            place = end + far if pictures > 0 else start - far
            place = round(min(max(0, place), self.duration - inside, self._reach))
            if start <= place < end:
                return  # it is the first or the last one
            self._scrub(place)
            if pictures > 0:
                self._edge = (round(start + length / 2), length)
            else:
                self._back = (start, length, far)

    def _loopStart(self):
        if self.ready:
            self.loop[0] = self._place()
            if self.loop[1] is not None and self.loop[1] <= self.loop[0]:
                self.loop[1] = None
                self.looping = False
            self._showLoop()

    def _loopEnd(self):
        start, end = self.loop[0] or 0, self._place()
        if self.ready and end > start:
            self._resetQueue()
            self.loop = [start, end]
            self.looping = True
            self._showLoop()
            self._go(start)

    def _loopSwitch(self):
        if self.loop[1] is not None:
            self.looping = not self.looping
            self._inLoop = self.loop[0] <= self.media.position() < self.loop[1]
            self._showLoop()

    def _showLoop(self):
        start, end = self.loop
        self.scrubber.loop = (start, end) if self.looping else (start, start) if start is not None and end is None else None
        self.scrubber.update()

    def _mark(self, direction):
        """The next or previous event, note or clip"""
        marks = [(max(0, e.video_ms - LEAD), e) for e in self.review.markers(self.duration)] if self.ready else []
        marks += [(n.position_ms, n) for n in self.review.notes if n.position_ms <= self.duration] if self.ready else []
        marks.sort(key=lambda mark: mark[0])
        now = self._place()
        if direction > 0:
            found = next((entry for start, entry in marks if start > now + 500), None)
        else:
            # Playback has moved on a little since the jump to the current one
            found = next((entry for start, entry in reversed(marks) if start < now - 1500), None)
        if found is not None:
            playing = self.media.isPlaying()
            self.jump(found, autoplay=playing)
            if playing:
                self.media.play()

    def _playClip(self, note, *, autoplay=True):
        self.clipEnd = None
        self._go(note.position_ms)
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
        if not self.ready or self._saving:
            return
        self._resetQueue()
        if self.detail.hasFocus():
            self.setFocus()
        self._highlight(entry)
        self._showNote(entry if isinstance(entry, Note) else None)
        if self.activeNote:
            if entry.end_ms is not None and entry.end_ms <= self.duration:
                self._playClip(entry, autoplay=autoplay)
            else:
                self.media.pause()
                self.seek(entry.position_ms)
        elif isinstance(entry, Marker):
            self.noteHint.setText(self.tr("Starting 4 seconds before the event."))
            self.noteHint.show()
            self.seek(entry.video_ms - LEAD)
            if autoplay:
                self.media.play()
        self._controls()

    def _highlight(self, entry):
        """A marker reached by a shortcut can be outside the current filter."""
        current = self.list.currentItem()
        if current is not None and current.data(Qt.UserRole).data == entry:
            return
        index = next((i for i in range(self.list.count()) if self.list.item(i).data(Qt.UserRole).data == entry), -1)
        self.list.setCurrentRow(index)

    def _showNote(self, note):
        self._deleting(False)
        if note is None or note != self.activeNote:
            self.activeNote = note
            self.detail.setPlainText(note.note if note else "")
        self.noteHeader.setVisible(note is not None)
        self.detail.setVisible(note is not None)
        self.noteTitle.setText(clock_text(note.position_ms) + "  ·  " + (note.tag or self.tr("Note")) if note else "")
        self._draftChanged()

    def _draftChanged(self):
        self.noteHint.hide()
        self.saveNote.setEnabled(self._hasDraft())

    def _hasDraft(self):
        return self.activeNote is not None and self.detail.toPlainText() != self.activeNote.note

    def editingNote(self):
        return (self.panels.currentWidget() is self.editor or self.detail.hasFocus()
                or self._hasDraft() or not self.confirmDelete.isHidden())

    def _saveText(self):
        if self._saving or self.activeNote is None:
            return
        draft = replace(self.activeNote, note=self.detail.toPlainText())
        updated = validated_note(draft, self.duration, self.noteHint)
        if updated is not None:
            self.changeNote.emit(self.activeNote, updated)

    def _deleting(self, confirm):
        if confirm:
            self._resetQueue()
            if self.media.isPlaying():
                self._pause()
            self.noteHint.setText(delete_question(self.activeNote))
        self.noteHint.setVisible(confirm)
        self.detail.setReadOnly(confirm)
        self.editButton.setEnabled(not confirm)
        self.deleteNote.setEnabled(not confirm)
        self.saveNote.setVisible(not confirm)
        self.reel.setVisible(not confirm)
        self.cancelDelete.setVisible(confirm)
        self.confirmDelete.setVisible(confirm)

    def _removeNote(self):
        if self.activeNote is not None and not self._saving and not self.confirmDelete.isHidden():
            self.changeNote.emit(self.activeNote, None)

    def edit(self, previous=None, clip=False):
        if not self.ready or self._saving:
            return
        self.leaveFullScreen()
        self._resetQueue()
        if self.media.isPlaying():
            self._pause()
        self.panels.setCurrentWidget(self.editor)
        self.editor.begin(self.duration, previous, clip)
        if previous is not None and previous == self.activeNote:
            # The original stays intact for the database's stale-edit check.
            self.editor.note.setPlainText(self.detail.toPlainText())
        self._controls()

    def _favorite(self):
        if self.ready and not self._saving:
            self.changeNote.emit(None, Note(self._place(), favorite=True))

    def _cancelEdit(self):
        self.panels.setCurrentWidget(self.feed)
        self._controls()

    def saving(self, active):
        self._saving = active
        self.editor.setEnabled(not active)
        self._controls()
        if not active and self.isVisible() and self.window().focusWidget() is None:
            # Switching the pressed button off took the focus, which the keys need
            self.setFocus()

    def refresh(self, review, saved=None):
        self.review = review
        self.saving(False)
        self._cancelEdit()
        self.sync.setVisible(bool(review.track.events))
        self.syncText.setText(self.tr("Estimated event timing  %1 s").replace('%1', f'{review.shift_ms / 1000:+g}'))
        selected = self.activeNote
        if saved is not None and (not self._hasDraft() or saved.id == self.activeNote.id):
            # Read back normalized text on Save, but keep a draft when adding a separate favorite.
            selected = saved
            self.activeNote = None
        self._fill(selected)

    def _fill(self, selected=None):
        if not self.review:
            return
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
        rows.sort(key=lambda pair: pair[0])
        self.list.fill(row for _, row in rows)
        if selected is not None and selected in self.review.notes:
            self._highlight(selected)
            self._showNote(selected)
        else:
            self._showNote(None)
        self.list.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.reel.setEnabled(self.ready and hasClips)

    def suspend(self):
        self._autoplay = False
        self._resume = False
        self.leaveFullScreen()
        if self._keepVolume.isActive():
            self._storeVolume()
        if self.ready and self.media.isPlaying():
            self._pause()

    def showEvent(self, event):
        super().showEvent(event)
        if self.panels.currentWidget() is self.feed:
            self.setFocus()

    def hideEvent(self, event):
        self.suspend()
        super().hideEvent(event)

    def release(self):
        self.leaveFullScreen()
        self._unload()

    def _unload(self):
        self.ready = False
        self.review = None
        self.duration = 0
        self._resetQueue()
        self._landing.stop()
        self._wanted = self._picture = self._refused = self._frame = self._edge = self._back = self._rest = None
        self._steps = self._seen = 0
        self._resume = self._played = self._ended = False
        self._fromEnd = 100
        self.loop = [None, None]
        self.looping = False
        self._showLoop()
        self.media.stop()
        self.media.setSource(QUrl())
        self.list.clear()
        self.scrubber.points = ()
        self._tick(0)
        self._titleText.setText("")
        self._showNote(None)
        self.editor.note.clear()
        self.editor.tag.clear()
        self.editor.previous = self._selected = None
        self.panels.setCurrentWidget(self.feed)
        self.saving(False)
