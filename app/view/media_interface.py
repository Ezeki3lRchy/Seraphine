"""Local review workspace. No index, filesystem or multimedia activity until opened."""
import asyncio
from dataclasses import replace
from pathlib import Path
import time

from PySide6.QtCore import QCoreApplication, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QFileDialog, QStackedWidget, QVBoxLayout
import shiboken6

from app.common.config import cfg
from app.common.logger import logger
from app.common.qfluentwidgets import InfoBar, InfoBarPosition, isDarkTheme, qconfig
from app.common.signals import signalBus
from app.common.single_instance import Listener
from app.components.seraphine_interface import SeraphineInterface
from app.lol.connector import connector
from app.lol.recording_library import VIDEO_SUFFIXES
from app.lol.recording_match import account_key, result_for
from app.lol.recording_retention import GIB, RetentionLibrary
from app.lol.recording_review import (LOCAL, PAGE_SIZE, Games, Moment, Profile, RemovalCommitError, ReviewLibrary,
                                      TrashError)
from app.lol.recordings import _disk, _retry_disk
from app.view.review_catalog import ReviewCatalog
from app.view.review_removal import RemovalDialog
from app.view.review_share import ShareDialog
from app.view.review_retention import RetentionDialog, video_size


# The list shows the champions and results found so far after every this many requests
_LOOKUPS = 20
# Seconds until the client is asked again for a game that it had no result for
_ASK_AGAIN = 600


async def reviewOffline(app, closed):
    """Open the same workspace without starting the game, OBS or update listeners."""
    app.setQuitOnLastWindowClosed(False)
    app.lastWindowClosed.connect(closed.set)
    page = MediaInterface()
    page.setWindowTitle('Seraphine · ' + QCoreApplication.translate('ReviewCatalog', 'Media library'))
    page.setWindowIcon(QIcon('app/resource/images/logo.png'))
    page.setMinimumSize(880, 620)
    page.resize(1120, 760)
    listener = Listener(page)
    try:
        page.show()
        await closed.wait()
    finally:
        listener.close()
        await page.aclose()
        app.lastWindowClosed.disconnect(closed.set)
        page.deleteLater()


def _configured():
    folder = cfg.get(cfg.obsFolder)
    return Path(folder) if folder else None


class MediaInterface(SeraphineInterface):
    def __init__(self, parent=None, obs=None):
        """obs: the page with the OBS settings, None where nothing records."""
        super().__init__(parent)
        # A click beside the player leaves it the keys
        self.setFocusPolicy(Qt.NoFocus)
        self.folder = _configured()
        self._obsFolder = self.folder
        self.owner = None
        self.catalog = None
        self.player = None
        self.dialog = None
        self.job = None
        self.lookup = None  # asks the client for the results of recordings that have none
        self._noResult = {}  # matches the client had no result for, and when to ask again
        self._gaming = False
        self._jobs = set()
        self._busy = False
        self._removing = False
        self._cleanup_request = None
        self._closed = False
        self._pendingMatch = None
        self._reel = []
        self._playRevision = 0
        self._dirty = True
        self.stack = QStackedWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 30, 28, 20)
        layout.addWidget(self.stack)
        self.obs = obs
        if obs is not None:
            # in the window from the start, on the stack once it is opened
            obs.setParent(self)
            obs.hide()
            obs.goBack.connect(self._closeOBS)
        self._theme()
        qconfig.themeChangedFinished.connect(self._theme)
        signalBus.recordingOwnerChanged.connect(self._ownerChanged)
        signalBus.recordingLinksChanged.connect(self._linked)
        signalBus.obsSettingsChanged.connect(self._settings)
        signalBus.obsDirectoryChanged.connect(self._followOBS)
        signalBus.recordingContext.connect(self._game)
        if self.obs is not None:
            signalBus.recordingRetentionRequested.connect(self._start_cleanup)

    def _theme(self):
        color = '#232428' if isDarkTheme() else '#f4f6f9'
        self.viewport().setStyleSheet(f'background-color: {color}; border: none;')
        self.setFrameShape(self.Shape.NoFrame)

    def _create(self):
        if self.catalog is not None:
            return
        self.catalog = ReviewCatalog(offersOBS=self.obs is not None)
        self.stack.addWidget(self.catalog)
        self.catalog.reload.connect(self.reload)
        self.catalog.rescan.connect(self._noResult.clear)
        self.catalog.openItem.connect(self.openItem)
        self.catalog.deleteItem.connect(self._deleteItem)
        self.catalog.playPage.connect(self._playPage)
        self.catalog.chooseFolder.connect(self._chooseFolder)
        self.catalog.importVideo.connect(self._chooseVideo)
        self.catalog.exportData.connect(self._backup)
        self.catalog.importData.connect(self._restore)
        self.catalog.setLocation(self.folder)
        self.catalog.openOBS.connect(self._openOBS)
        self.catalog.storageCleanup.connect(self._storage_settings)

    def _openOBS(self):
        if self.stack.indexOf(self.obs) < 0:
            self.stack.addWidget(self.obs)
        self.stack.setCurrentWidget(self.obs)

    def _closeOBS(self):
        self.stack.setCurrentWidget(self.catalog)
        if self._dirty:
            self.reload()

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
            self.player.shareVideo.connect(self._share)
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
                or previous == self._obsFolder or self.player and self.stack.currentWidget() is self.player):
            return
        self._reset(self._obsFolder)

    def _linked(self, match):
        if not self.owner or self.owner == Profile(match.account, match.server):
            self._dirty = True
            if self.isVisible() and self.stack.currentWidget() is self.catalog and not self._busy:
                self.reload()

    def _game(self, phase, session):
        played, self._gaming = self._gaming, phase in ('GameStart', 'InProgress', 'Reconnect')
        if played and not self._gaming:
            self._dirty = True  # the lookups go on after the game
            if self.isVisible() and self.dialog is None:
                self.reload()
        if self._gaming:
            if isinstance(self.dialog, ShareDialog):
                self.dialog.invalidate()
            self._stopLookup()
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
            # Saving the OBS settings leaves their page open, so that it can show the connection
            if match or self.stack.currentWidget() is not self.obs:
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
        if self._busy or self.player and self.player.editingNote():
            self._notice(self.tr("Finish editing your note before opening another recording."))
            return True
        self._create()
        self._reset(folder, match)
        return True

    def showEvent(self, event):
        super().showEvent(event)
        self._create()
        if any(due <= time.monotonic() for due in self._noResult.values()):
            self._dirty = True
        if self._dirty and self.stack.currentWidget() is self.catalog:
            self.reload()

    def hideEvent(self, event):
        if isinstance(self.dialog, (RetentionDialog, ShareDialog)):
            self.dialog.invalidate()
        elif isinstance(self.dialog, RemovalDialog):
            self.dialog.reject()
        if self.player:
            self.player.suspend()
        self._stopLookup()
        if not self._busy and self.job is not None and not self.job.done():
            self.job.cancel()
            self._dirty = True
        if (self.obs is not None and self.stack.currentWidget() is self.obs
                and not event.spontaneous() and self.window().isVisible()):
            self.stack.setCurrentWidget(self.catalog)  # the sidebar opens the recordings again
        super().hideEvent(event)

    def _invalidate(self):
        self._reel.clear()
        if self.dialog is not None:
            if isinstance(self.dialog, (RetentionDialog, ShareDialog)):
                self.dialog.invalidate()
            else:
                self.dialog.reject()
            self.dialog = None
        self._stopLookup()
        if self.job and not self.job.done():
            self.job.cancel()
        self.job = None
        # Once confirmed, a removal must finish and notify every affected match
        # even when the active profile or folder changes mid-transaction.
        if self._cleanup_request is not None:
            self._cleanup_request.cancelled.set()
        self._busy = self._removing or self._cleanup_request is not None
        if self.catalog:
            self.catalog.setEnabled(not self._busy)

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
        if self.catalog is not None:
            self.catalog.setEnabled(True)
        if self.player:
            self.player.saving(False)

    def reload(self):
        if self._closed or self.catalog is None or self._busy or self.stack.currentWidget() is not self.catalog:
            return
        if isinstance(self.dialog, RemovalDialog):
            self.dialog.reject()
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
        search, tag, chosen = c.search.text().strip(), c.tag, c.games
        filtersGames = c.filtersGames
        cached = None if self._dirty else c.profiles

        def page():
            profiles = library.profiles() if cached is None else cached
            if owner:
                profiles = tuple(p for p in profiles if p in (LOCAL, owner))
            profile = owner if match else selected
            if profile not in profiles:
                profile = owner if owner in profiles else next(iter(profiles), None)
            entries, reviewed, games = (), 0, Games()
            if profile and (not match or profile == owner):
                if filtersGames:
                    games = library.games(profile, mode, chosen)
                if mode == 'all':
                    entries = library.items(profile, search, game_id=match.game_id if match else None, offset=offset,
                                            games=chosen)
                elif mode == 'patterns' and not tag:
                    patterns, reviewed = library.patterns(profile)
                    entries = tuple(p for p in patterns if search.casefold() in p.tag.casefold())[offset:offset + PAGE_SIZE + 1]
                elif mode == 'patterns':
                    entries = library.moments(profile, 'mistakes', search, tag, offset)
                else:
                    entries = library.moments(profile, mode, search, tag, offset, chosen)
            return profiles, profile, entries, reviewed, games

        def loaded(result):
            profiles, profile, entries, reviewed, games = result
            self._dirty = False
            c.setProfiles(profiles, profile, owner)
            c.setGames(games)
            if offset and not entries and mode == 'all':
                c.offset = max(0, offset - PAGE_SIZE) if profile == selected else 0
                self.reload()
                return
            c.render(entries, reviewed)
            auto, self._pendingMatch = self._pendingMatch, None
            if auto and match == auto and len(entries) == 1 and self.isVisible():
                self.openItem(entries[0])
            elif games.unknown and profile == owner:
                self._startLookup(library, owner)

        self._run(page, loaded, self.tr("Could not read the recording index. Refresh to retry."))

    def _startLookup(self, library, owner):
        """Files that kept their name (renaming off, several games in one file) have no stored result."""
        if self._gaming or not connector.hasClientData or self.lookup and not self.lookup.done():
            return
        self.lookup = asyncio.create_task(self._lookUp(library, owner))
        self._jobs.add(self.lookup)
        self.lookup.add_done_callback(self._jobs.discard)

    def _stopLookup(self):
        if self.lookup and not self.lookup.done():
            self.lookup.cancel()
            self._dirty = True  # the next load starts it again
        self.lookup = None

    async def _lookUp(self, library, owner):
        found = False
        try:
            matches = await _retry_disk(library.without_result, owner)
            for i, match in enumerate(m for m in matches if self._noResult.get(m, 0) <= time.monotonic()):
                if found and i % _LOOKUPS == 0:
                    break
                result = await result_for(match)
                if not connector.hasClientData:
                    break
                if result is None:
                    self._noResult[match] = time.monotonic() + _ASK_AGAIN
                    continue
                await _retry_disk(library.save_result, match, result)
                found = True
            # Not under an open list or dialog, and not in place of a click that is still being handled
            while found and (self.catalog.choosing or self.dialog is not None or self.job and not self.job.done()):
                await asyncio.sleep(0.2)
        except Exception as exc:
            logger.warning(f"media library results: {type(exc).__name__}", "OBS")
        if not found or not shiboken6.isValid(self) or self._closed or self.lookup is not asyncio.current_task():
            return
        self.lookup = None
        self._dirty = True
        self.reload()

    def _canDelete(self, item):
        if (self._closed or self._busy or not self.isVisible() or self.dialog is not None
                or self.stack.currentWidget() is not self.catalog or not self.catalog.canDelete(item)):
            return False
        profile = Profile(item.match.account, item.match.server)
        return (profile == self.catalog.profile and (not self.owner or profile in (LOCAL, self.owner))
                and item.clip.path.parent == self.folder)

    def _deleteItem(self, item):
        if not self._canDelete(item) or self.job and not self.job.done():
            return
        library = ReviewLibrary(self.folder)

        def confirm(removal):
            if not self._canDelete(item):
                return
            dialog = RemovalDialog(removal, self)

            def finished(result):
                if self.dialog is not dialog:
                    return
                self.dialog = None
                if result != RemovalDialog.Accepted or not self._canDelete(item):
                    return
                trash = removal.can_trash and dialog.trash.isChecked()
                self._busy = self._removing = True
                self.catalog.setEnabled(False)
                task = asyncio.create_task(self._remove(library, removal, trash, self.owner))
                self._jobs.add(task)
                task.add_done_callback(self._jobs.discard)

            self.dialog = dialog
            dialog.finished.connect(finished)
            dialog.open()

        self._run(lambda: library.prepare_removal(item), confirm,
                  self.tr("Could not verify the recording. Refresh the library."), busy=True)

    async def _remove(self, library, removal, trash, owner):
        # Never retry a destructive operation, even on a transient database lock.
        try:
            matches = await _disk(lambda: library.remove_recording(removal, trash=trash))
        except Exception as exc:
            logger.warning(f"media library removal: {type(exc).__name__}", "OBS")
            ok = False
            matches = ()
            if isinstance(exc, RemovalCommitError):
                # The metadata remains, but these match buttons lost a playable video.
                matches = removal.matches
                message = self.tr(
                    "The original video was moved to the system trash, but the library could not be updated. Refresh the library.")
            elif isinstance(exc, TrashError):
                message = self.tr("Could not move the original video. The library entry was kept.")
            elif isinstance(exc, ValueError):
                message = self.tr("The recording has changed. Refresh the library before deleting it.")
            else:
                message = self.tr("Could not delete the recording. Refresh the library.")
        else:
            ok = True
            message = (self.tr("Library entry deleted and original video moved to the system trash.") if trash
                       else self.tr("Library entry deleted. The original video was left untouched."))
        # Keep the busy guard up while our own _linked receives these signals.
        for match in matches:
            signalBus.recordingLinksChanged.emit(match)
        self._removing = False
        if self._closed or not shiboken6.isValid(self):
            return
        self._unlock()
        self._dirty = True
        if self.folder == removal.item.clip.path.parent and self.owner == owner:
            if ok:
                # Do not leave deleted rows actionable if the next read fails.
                self.catalog.render(())
            self._notice(message, ok)
        if self.isVisible():
            self.reload()

    def _storage_settings(self):
        if self._closed or self._busy or self.dialog is not None or not self.isVisible():
            return
        folder, profile = self.folder, self.owner
        if not folder or folder != _configured() or profile is None:
            self._notice(self.tr("Open the configured OBS folder with the League client connected to set a storage limit."))
            return
        library = RetentionLibrary(folder)

        def show(limit):
            if self._closed or self.folder != folder or self.owner != profile or not self.isVisible() or self.dialog:
                return
            dialog = RetentionDialog(folder, limit, self)
            dialog.previewRequested.connect(
                lambda value: self._storage_action(dialog, library, profile, value * GIB, saving=False))
            dialog.saveRequested.connect(
                lambda value: self._storage_action(dialog, library, profile, value * GIB, saving=True))

            def finished(_result):
                if self.dialog is dialog:
                    self.dialog = None

            dialog.finished.connect(finished)
            self.dialog = dialog
            dialog.open()

        self._run(lambda: library.limit(profile), show, self.tr("Could not read storage cleanup settings."), busy=True)

    def _storage_action(self, dialog, library, profile, limit, *, saving):
        if (self._closed or self._busy or self.dialog is not dialog or self.folder != library.folder
                or self.owner != profile or self.folder != _configured()):
            return
        if not saving:
            def preview_ready(preview):
                if self.dialog is dialog:
                    dialog.show_preview(preview)

            self._run(lambda: library.preview(profile, limit), preview_ready,
                      self.tr("Could not verify the indexed video sizes."), busy=True)
            return
        if not dialog.accepts_limit(limit):
            return

        def saved(_):
            if self.dialog is dialog:
                dialog.accept()
            self._notice(self.tr("Storage limit saved. Cleanup will run after a new automatic recording.") if limit
                         else self.tr("Automatic storage cleanup turned off."), True)

        preview, cancelled = dialog.previewed, dialog.cancelled
        dialog.saving(True)
        self._run(lambda: library.configure(profile, limit, preview, cancelled=cancelled), saved,
                  self.tr("Could not save the setting. Check access to the folder and the system trash."), busy=True)

        def restore(_):
            if self.dialog is dialog and shiboken6.isValid(dialog):
                dialog.saving(False)

        self.job.add_done_callback(restore)

    def _cleanup_available(self, request):
        return (not self._closed and self.obs is not None and not self._busy and self.dialog is None
                and not self._gaming and not (self.player and self.player.review)
                and self.owner == Profile(request.match.account, request.match.server)
                and request.folder == _configured() and not request.cancelled.is_set()
                and cfg.get(cfg.obsEnabled) is True and cfg.get(cfg.obsAutoRecord) is True)

    def _start_cleanup(self, request):
        if not self._cleanup_available(request):
            return
        task = asyncio.create_task(self._cleanup(request))
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)

    async def _cleanup(self, request):
        library = RetentionLibrary(request.folder)
        profile = Profile(request.match.account, request.match.server)
        try:
            # No media lock or interrupted catalogue reads while cleanup is off.
            limit = await _retry_disk(library.limit, profile, delays=(0.1, 0.25))
        except Exception as exc:
            logger.warning(f"storage limit access: {type(exc).__name__}", "OBS")
            return
        if not limit or not self._cleanup_available(request):
            return

        # Cancel catalogue reads before taking the media guard. New opens wait
        # until the cleanup releases it, including when the view was never opened.
        if self.job and not self.job.done():
            self.job.cancel()
        self._stopLookup()
        self._busy = True
        self._cleanup_request = request
        if self.catalog is not None:
            self.catalog.setEnabled(False)
        report = None
        try:
            report = await _disk(library.cleanup, request)
            for match in report.removed:
                signalBus.recordingLinksChanged.emit(match)
        finally:
            self._cleanup_request = None
            if not self._closed and shiboken6.isValid(self):
                self._unlock()
        if self._closed or not shiboken6.isValid(self) or report is None:
            return
        if report.removed or report.problem or report.over_limit:
            notices = {
                'index': self.tr("A video moved to the system trash before the recording index could be updated."),
                'trash': self.tr("Cleanup stopped because a video could not be moved to the system trash."),
                'changed': self.tr("Cleanup stopped because a recording or its folder changed."),
                'recovery': self.tr("Cleanup paused. Check the Seraphine-Recovery folder inside your recordings before continuing."),
                'error': self.tr("Cleanup stopped because the recording library could not be updated."),
            }
            message = self.tr("Protected or unverified videos keep the library above the storage limit.") if report.over_limit else (
                notices.get(report.problem, ''))
            if report.removed:
                prefix = self.tr("Moved %1 videos (%2) to the system trash.").replace('%1', str(len(report.removed)))
                message = (prefix.replace('%2', video_size(report.bytes_moved)) + ' ' + message).strip()
            self._notice(message, not report.problem and not report.over_limit)
            self._dirty = True
        if self._dirty and self.isVisible():
            self.reload()

    def openItem(self, entry, advance=False):
        if self._cleanup_request is not None:
            return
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
            if (not self.isVisible() or self.stack.currentWidget() is self.obs
                    or revision != self._playRevision):
                return
            # An edit can begin while the next clip is being checked on disk.
            if advance and self.player and self.player.editingNote():
                self._reel.clear()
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

    def _share(self):
        player = self.player
        if (self._closed or self._busy or self._gaming or self.dialog is not None or not self.isVisible()
                or player is None or not player.ready or not player.review or self.stack.currentWidget() is not player):
            return
        player.suspend()
        dialog = ShareDialog(player.review, player.activeNote, player.duration, self._jobs, self)
        dialog.finished.connect(lambda _: self._finishDialog(dialog))
        self.dialog = dialog
        dialog.open()

    def _external(self):
        item = self.player.review.item
        library = ReviewLibrary(self.folder)
        self.player._pause()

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
            return replace(review, notes=tuple(sorted(notes, key=lambda n: (n.position_ms, n.id)))), saved

        self._run(save, lambda result: self.player.refresh(*result),
                  self.tr("Could not save the note. Check the file and try again."), busy=True)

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
