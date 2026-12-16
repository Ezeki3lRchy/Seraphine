"""Local review workspace. No index, filesystem or multimedia activity until opened."""
import asyncio
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QFileDialog, QStackedWidget, QVBoxLayout
import shiboken6

from app.common.config import cfg
from app.common.logger import logger
from app.common.qfluentwidgets import InfoBar, InfoBarPosition, isDarkTheme, qconfig
from app.common.signals import signalBus
from app.components.seraphine_interface import SeraphineInterface
from app.lol.connector import connector
from app.lol.recording_library import VIDEO_SUFFIXES
from app.lol.recording_match import account_key
from app.lol.recording_review import LOCAL, PAGE_SIZE, Moment, Profile, ReviewLibrary
from app.lol.recordings import _retry_disk
from app.view.review_catalog import ReviewCatalog


async def reviewOffline(app, closed):
    """Open the same workspace without starting the game, OBS or update listeners."""
    app.setQuitOnLastWindowClosed(False)
    app.lastWindowClosed.connect(closed.set)
    page = MediaInterface()
    page.setWindowTitle('Seraphine · ' + QCoreApplication.translate('ReviewCatalog', 'Media library'))
    page.setWindowIcon(QIcon('app/resource/images/logo.png'))
    page.setMinimumSize(820, 620)
    page.resize(1120, 760)
    try:
        page.show()
        await closed.wait()
    finally:
        await page.aclose()
        app.lastWindowClosed.disconnect(closed.set)
        page.deleteLater()


def _configured():
    folder = cfg.get(cfg.obsFolder)
    return Path(folder) if folder else None


class MediaInterface(SeraphineInterface):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.folder = _configured()
        self._obsFolder = self.folder
        self.owner = None
        self.catalog = None
        self.player = None
        self.dialog = None
        self.job = None
        self._jobs = set()
        self._busy = False
        self._closed = False
        self._pendingMatch = None
        self._reel = []
        self._playRevision = 0
        self._dirty = True
        self.stack = QStackedWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 30, 28, 20)
        layout.addWidget(self.stack)
        self._theme()
        qconfig.themeChangedFinished.connect(self._theme)
        signalBus.recordingOwnerChanged.connect(self._ownerChanged)
        signalBus.recordingLinksChanged.connect(self._linked)
        signalBus.obsSettingsChanged.connect(self._settings)
        signalBus.obsDirectoryChanged.connect(self._followOBS)
        signalBus.recordingContext.connect(self._game)

    def _theme(self):
        color = '#232428' if isDarkTheme() else '#f4f6f9'
        self.viewport().setStyleSheet(f'background-color: {color}; border: none;')
        self.setFrameShape(self.Shape.NoFrame)

    def _create(self):
        if self.catalog is not None:
            return
        self.catalog = ReviewCatalog()
        self.stack.addWidget(self.catalog)
        self.catalog.reload.connect(self.reload)
        self.catalog.openItem.connect(self.openItem)
        self.catalog.playPage.connect(self._playPage)
        self.catalog.chooseFolder.connect(self._chooseFolder)
        self.catalog.importVideo.connect(self._chooseVideo)
        self.catalog.exportData.connect(self._backup)
        self.catalog.importData.connect(self._restore)
        self.catalog.setLocation(self.folder)

    def _createPlayer(self):
        if self.player is None:
            from app.view.review_player import ReviewPlayer
            self.player = ReviewPlayer()
            self.stack.addWidget(self.player)
            self.player.goBack.connect(self._back)
            self.player.external.connect(self._external)
            self.player.changeNote.connect(self._edit)
            self.player.shift.connect(self._adjust)
            self.player.exportChapters.connect(self._chapters)
            self.player.finished.connect(self._next)

    def _ownerChanged(self, data):
        account = account_key(data.get('puuid')) if isinstance(data, dict) else ''
        owner = Profile(account, (connector.server or '').upper()) if account else None
        if self.owner != owner:
            self.owner = owner
            self._reset(self.folder)

    def _settings(self, _):
        self._obsFolder = _configured()
        self._reset(self._obsFolder)

    def _followOBS(self):
        # A background reconnect must not displace an independent library,
        # interrupt a write, close a picker or discard a player's unsaved note.
        previous, self._obsFolder = self._obsFolder, _configured()
        if (self._closed or self._busy or self.dialog or self.folder != previous
                or previous == self._obsFolder or self.stack.currentWidget() is not self.catalog):
            return
        self._reset(self._obsFolder)

    def _linked(self, match):
        if not self.owner or self.owner == Profile(match.account, match.server):
            self._dirty = True
            if self.isVisible() and self.stack.currentWidget() is self.catalog and not self._busy:
                self.reload()

    def _game(self, phase, session):
        if phase in ('GameStart', 'InProgress', 'Reconnect'):
            # A clip can still be in the disk queue or waiting on the decoder.
            self._playRevision += 1
            if self.player:
                self.player.suspend()

    def _reset(self, folder, match=None):
        self._invalidate()
        self.folder = folder
        self._pendingMatch = match
        self._dirty = True
        if self.player:
            self.player.release()
        if self.catalog:
            self.stack.setCurrentWidget(self.catalog)
            self.catalog.reset(match)
            self.catalog.setLocation(folder)
            if self.isVisible():
                self.reload()

    def openMatch(self, match):
        folder = _configured()
        if (not cfg.get(cfg.obsEnabled) or not folder or self.owner != Profile(match.account, match.server)
                or self._closed):
            return False
        if self._busy or self.player and self.player.panels.currentWidget() is self.player.editor:
            self._notice(self.tr("Finish editing your note before opening another recording."))
            return True
        self._create()
        self._reset(folder, match)
        return True

    def showEvent(self, event):
        super().showEvent(event)
        self._create()
        if self._dirty and self.stack.currentWidget() is self.catalog:
            self.reload()

    def hideEvent(self, event):
        if self.player:
            self.player.suspend()
        if not self._busy and self.job is not None and not self.job.done():
            self.job.cancel()
            self._dirty = True
        super().hideEvent(event)

    def _invalidate(self):
        self._reel.clear()
        if self.dialog is not None:
            self.dialog.reject()
            self.dialog = None
        if self.job and not self.job.done():
            self.job.cancel()
        self.job = None
        self._busy = False
        if self.catalog:
            self.catalog.setEnabled(True)

    async def aclose(self):
        self._closed = True
        self._invalidate()
        if self.player:
            self.player.release()
        await asyncio.gather(*self._jobs, return_exceptions=True)

    def _notice(self, text, ok=False):
        if self._closed:
            return
        factory = InfoBar.success if ok else InfoBar.warning
        factory(self.tr("Media library"), text, position=InfoBarPosition.BOTTOM_RIGHT, duration=4500,
                parent=self.window())

    def _run(self, operation, done, message, *, busy=False):
        if self._closed or self._busy:
            return
        if self.job and not self.job.done() and self.job is not asyncio.current_task():
            self.job.cancel()
        self._busy = busy
        self.catalog.setEnabled(not busy)
        if self.player and self.player.review and busy:
            self.player.saving(True)

        async def execute():
            try:
                result = await _retry_disk(operation, delays=(0.1, 0.25))
                if self._current():
                    self._unlock()
                    done(result)
            except Exception as exc:
                logger.warning(f"media library: {type(exc).__name__}", "OBS")
                if self._current():
                    self._unlock()
                    self._reel.clear()
                    if isinstance(exc, FileExistsError):
                        self._notice(self.tr("That file already exists. Choose a new name."))
                    else:
                        self._notice(message)

        self.job = asyncio.create_task(execute())
        self._jobs.add(self.job)
        self.job.add_done_callback(self._jobs.discard)

    def _current(self):
        return shiboken6.isValid(self) and not self._closed and self.job is asyncio.current_task()

    def _unlock(self):
        self._busy = False
        self.catalog.setEnabled(True)
        if self.player:
            self.player.saving(False)

    def reload(self):
        if self._closed or self.catalog is None or self._busy or self.stack.currentWidget() is not self.catalog:
            return
        c = self.catalog
        if not self.folder:
            def recent(folder):
                self._dirty = False
                self.folder = folder
                c.setLocation(folder)
                if folder:
                    self._dirty = True
                    self.reload()
                else:
                    c.reset()

            self._run(ReviewLibrary.last_local_folder, recent, self.tr("Could not read the recording index. Refresh to retry."))
            return
        library = ReviewLibrary(self.folder)
        match, owner = c.match, self.owner
        mode, selected, offset = c.mode, c.profile, c.offset
        search, tag = c.search.text().strip(), c.tag
        cached = None if self._dirty else c.profiles

        def page():
            profiles = library.profiles() if cached is None else cached
            if owner:
                profiles = tuple(p for p in profiles if p in (LOCAL, owner))
            profile = owner if match else selected
            if profile not in profiles:
                profile = owner if owner in profiles else next(iter(profiles), None)
            entries, reviewed = (), 0
            if profile and (not match or profile == owner):
                if mode == 'all':
                    entries = library.items(profile, search, game_id=match.game_id if match else None, offset=offset)
                elif mode == 'patterns' and not tag:
                    patterns, reviewed = library.patterns(profile)
                    entries = tuple(p for p in patterns if search.casefold() in p.tag.casefold())[offset:offset + PAGE_SIZE + 1]
                else:
                    entries = library.moments(profile, 'mistakes' if tag else mode, search, tag, offset)
            return profiles, profile, entries, reviewed

        def loaded(result):
            profiles, profile, entries, reviewed = result
            self._dirty = False
            c.setProfiles(profiles, profile, owner)
            c.render(entries, reviewed)
            auto, self._pendingMatch = self._pendingMatch, None
            if auto and match == auto and len(entries) == 1 and self.isVisible():
                self.openItem(entries[0])

        self._run(page, loaded, self.tr("Could not read the recording index. Refresh to retry."))

    def openItem(self, entry, advance=False):
        moment = entry if isinstance(entry, Moment) else None
        item = moment.item if moment else entry
        profile = Profile(item.match.account, item.match.server)
        if self.owner and profile not in (LOCAL, self.owner) or item.clip.path.parent != self.folder:
            return
        if not advance:
            self._reel.clear()
        library = ReviewLibrary(self.folder)
        revision = self._playRevision

        def prepare():
            review = library.review(item)
            if moment and moment.note not in review.notes:
                raise ValueError("Stale clip")
            return review

        def show(review):
            if not self.isVisible() or revision != self._playRevision:
                return
            self._createPlayer()
            self.stack.setCurrentWidget(self.player)
            self.player.open(review, moment.note if moment else None, advance)

        self._run(prepare, show, self.tr("Recording unavailable. Check the folder and refresh the library."))

    def _playPage(self, entries):
        self._reel = list(entries)
        self._next()

    def _next(self):
        if self._reel and self.isVisible():
            self.openItem(self._reel.pop(0), True)

    def _back(self):
        self._reel.clear()
        self.player.release()
        self.stack.setCurrentWidget(self.catalog)
        self.reload()

    def _external(self):
        item = self.player.review.item
        library = ReviewLibrary(self.folder)
        self.player.media.pause()

        def launch(review):
            if self.isVisible() and self.player.review and self.player.review.item == item:
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(item.clip.path))):
                    self._notice(self.tr("Could not open the system player."))

        self._run(lambda: library.review(item), launch, self.tr("The recording has moved or changed."))

    def _edit(self, previous, updated):
        library = ReviewLibrary(self.folder)
        review, duration = self.player.review, self.player.duration

        def save():
            # Never repeat a committed write because a subsequent read hit a database lock.
            saved = library.change(review.item, previous, updated, duration)
            notes = [note for note in review.notes if note != previous]
            if saved:
                notes.append(saved)
            return replace(review, notes=tuple(sorted(notes, key=lambda n: (n.position_ms, n.id))))

        self._run(save, self.player.refresh, self.tr("Could not save the note. Check the file and try again."), busy=True)

    def _adjust(self, offset):
        library = ReviewLibrary(self.folder)
        review = self.player.review

        def save():
            library.adjust(review.item, offset)
            return replace(review, shift_ms=offset)

        self._run(save, self.player.refresh, self.tr("Could not adjust timing. The limit is five minutes."), busy=True)

    def _pick(self, title, action, *, pattern='', save='', directory=False):
        if self.dialog is not None or self._busy:
            return
        dialog = QFileDialog(self, title, str(self.folder or ''), pattern)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        if directory:
            dialog.setFileMode(QFileDialog.Directory)
            dialog.setOption(QFileDialog.ShowDirsOnly)
        elif save:
            dialog.setAcceptMode(QFileDialog.AcceptSave)
            dialog.setDefaultSuffix(save)
            dialog.setOption(QFileDialog.DontConfirmOverwrite, True)  # exclusive writer will refuse an existing file
        else:
            dialog.setFileMode(QFileDialog.ExistingFile)
        dialog.fileSelected.connect(lambda path: action(Path(path)) if self.dialog is dialog else None)
        dialog.finished.connect(lambda _: self._finishDialog(dialog))
        self.dialog = dialog
        dialog.open()

    def _finishDialog(self, dialog):
        if self.dialog is dialog:
            self.dialog = None

    def _chooseFolder(self):
        self._pick(self.tr("Choose a library folder"), self._reset, directory=True)

    def _chooseVideo(self):
        suffixes = ' '.join('*' + ext for ext in sorted(VIDEO_SUFFIXES))
        self._pick(self.tr("Add video"), self._addVideo, pattern=f'Video ({suffixes})')

    def _addVideo(self, path):
        library = ReviewLibrary(path.parent)

        def added(item):
            self.folder = path.parent
            self._dirty = True
            self.catalog.reset()
            self.catalog.setLocation(self.folder)
            self.catalog.setProfiles((LOCAL,), LOCAL, self.owner)
            self.openItem(item)

        self._run(lambda: library.add_local(path), added,
                  self.tr("Choose a local video that is not already linked to OBS."), busy=True)

    def _backup(self):
        from app.lol.recording_transfer import backup
        profile, library = self.catalog.profile, ReviewLibrary(self.folder)
        self._pick(self.tr("Back up this profile"), lambda path: self._run(
            lambda: backup(library, profile, path), self._report, self.tr("Could not create the backup."), busy=True),
            pattern='JSON (*.json)', save='json')

    def _restore(self):
        from app.lol.recording_transfer import restore
        library, owner = ReviewLibrary(self.folder), self.owner

        def restored(report):
            self._dirty = True
            self.catalog.reset()
            self.catalog.setProfiles((report.profile,), report.profile, owner)
            self.reload()
            self._report(report)

        self._pick(self.tr("Restore a backup into this folder"), lambda path: self._run(
            lambda: restore(library, path, owner), restored,
            self.tr("Could not restore this backup. Check the profile, files and recording folder."), busy=True),
            pattern='JSON (*.json)')

    def _report(self, report):
        message = self.tr("%1 recordings · %2 notes · %3 skipped")
        self._notice(message.replace('%1', str(report.videos)).replace('%2', str(report.notes))
                     .replace('%3', str(report.skipped)), not report.skipped)

    def _chapters(self):
        from app.lol.recording_transfer import subtitles
        review = self.player.review
        labels = dict(self.player._labels)
        duration = self.player.duration
        self._pick(self.tr("Export timeline as subtitles"), lambda path: self._run(
            lambda: subtitles(review, labels, path, duration), lambda _: self._notice(self.tr("Subtitle file saved."), True),
            self.tr("Could not export timeline. Check that it contains markers or tags."), busy=True),
            pattern='SubRip (*.srt)', save='srt')
