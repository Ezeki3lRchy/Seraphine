"""Real offscreen review controls with a deterministic media clock and temporary SQLite."""
import asyncio
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTranslator, QUrl, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolButton, QWidget

from app.common.config import cfg
from app.common.signals import signalBus
from app.common.window_size import WINDOW_SIZES
from app.lol import recording_library as lib
from app.lol.recording_review import LOCAL, Note, ReviewLibrary
from app.view import media_interface as ui, review_catalog as ui_catalog
from app.view.obs_settings import ObsPage
from app.view.review_widgets import clock_text, clock_value
from tests.test_recording_review import MATCH, PROFILE, result, track


class FakeMedia(QObject):
    """Test UI state and stale callbacks without a platform codec or sound device."""
    positionChanged = Signal(int)
    mediaStatusChanged = Signal(int)
    playbackStateChanged = Signal(int)
    seekableChanged = Signal(bool)
    durationChanged = Signal(int)
    errorOccurred = Signal()

    class MediaStatus:
        LoadedMedia, BufferedMedia, EndOfMedia = 1, 2, 3

    class PlaybackState:
        StoppedState, PlayingState, PausedState = 0, 1, 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.url = QUrl()
        self.loads = 0
        self.ms = 0
        self.playing = False
        self.stopped = True
        self.rate = 1
        self.can_seek = True

    def setAudioOutput(self, obj):
        self.audio = obj

    def setVideoOutput(self, obj):
        self.surface = obj

    def setPlaybackRate(self, rate):
        self.rate = rate

    def setSource(self, url):
        self.url = url
        self.ms = 0
        if not url.isEmpty():
            self.loads += 1
            self.mediaStatusChanged.emit(self.MediaStatus.LoadedMedia)

    def setPosition(self, pos):
        self.ms = pos
        self.positionChanged.emit(pos)

    def position(self):
        return self.ms

    def mediaStatus(self):
        return self.MediaStatus.LoadedMedia

    def isPlaying(self):
        return self.playing

    def playbackState(self):
        return (self.PlaybackState.StoppedState if self.stopped else
                self.PlaybackState.PlayingState if self.playing else self.PlaybackState.PausedState)

    def _change(self, playing, stopped):
        self.playing, self.stopped = playing, stopped
        self.playbackStateChanged.emit(self.playbackState())

    def play(self):
        self._change(True, False)

    def pause(self):
        self._change(False, False)

    def stop(self):
        self._change(False, True)

    def end(self):
        """Playback reaches the end of the file"""
        self.setPosition(self.duration())
        self.stop()
        self.mediaStatusChanged.emit(self.MediaStatus.EndOfMedia)

    def duration(self):
        return 120000

    def isSeekable(self):
        return self.can_seek


class FakeAudio(QObject):
    volumeChanged = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.level = 1
        self.muted = False
        self.disconnected = []

    def disconnectNotify(self, method):
        self.disconnected.append(method.name())

    def setVolume(self, level):
        self.level = level

    def isMuted(self):
        return self.muted

    def setMuted(self, muted):
        self.muted = muted


class FakeFrame:
    """A picture of a 50 fps video, in the microseconds of QVideoFrame"""

    def __init__(self, ms, end=None):
        self.start, self.end = (ms // 20 * 20000, ms // 20 * 20000 + 20000) if end is None else (ms * 1000, end * 1000)

    def startTime(self):
        return self.start

    def endTime(self):
        return self.end

    def isValid(self):
        return self.start >= 0


class FakeSink(QObject):
    videoFrameChanged = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.frame = FakeFrame(-1)

    def videoFrame(self):
        return self.frame

    def setVideoFrame(self, frame):
        """As Qt's, it does not report an empty picture that follows an empty one"""
        if frame is not self.frame and (frame.isValid() or self.frame.isValid()):
            self.frame = frame
            self.videoFrameChanged.emit(frame)


class FakeSurface(QWidget):
    """The video widget. A test sends the picture of a position with `show_picture`."""

    def __init__(self):
        super().__init__()
        self.sink = FakeSink(self)

    def videoSink(self):
        return self.sink

    def show_picture(self, ms, end=None):
        self.sink.setVideoFrame(FakeFrame(ms, end))


class MediaTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        assert cls.app.platformName() == 'offscreen'

    async def asyncSetUp(self):
        self.enterContext(patch.object(cfg, 'save'))  # the temporary folders stay out of the config file
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / 'videos'
        self.folder.mkdir()
        self.enterContext(patch.object(lib, 'config_dir', return_value=str(self.root)))
        self.enterContext(patch.object(ui.connector, 'server', PROFILE.server))
        self.enterContext(patch('PySide6.QtMultimedia.QMediaPlayer', FakeMedia))
        self.enterContext(patch('PySide6.QtMultimedia.QAudioOutput', FakeAudio))
        self.enterContext(patch('PySide6.QtMultimediaWidgets.QVideoWidget', FakeSurface))
        self.infos = self.enterContext(patch.object(ui, 'InfoBar'))
        self.outside = self.enterContext(patch.object(ui, 'QDesktopServices'))
        for item, value in ((cfg.obsEnabled, True), (cfg.obsFolder, str(self.folder))):
            self.addCleanup(cfg.set, item, cfg.get(item), save=False)
            cfg.set(item, value, save=False)
        self.db = ReviewLibrary(self.folder)
        self.view = ui.MediaInterface()
        self.view.resize(884, 737)
        self.addCleanup(self.app.sendPostedEvents, self.view, QEvent.DeferredDelete)
        self.addCleanup(self.view.deleteLater)
        self.addCleanup(self.view.close)
        self.addAsyncCleanup(self.view.aclose)
        signalBus.recordingOwnerChanged.emit({'puuid': 'reviewer'})

    async def test_obs_reconnect_only_updates_an_idle_linked_library(self):
        other = self.root / 'new'
        other.mkdir()
        cfg.set(cfg.obsFolder, str(other), save=False)
        signalBus.obsDirectoryChanged.emit()
        self.assertEqual(self.view.folder, other)
        self.view._reset(self.root)
        cfg.set(cfg.obsFolder, str(self.folder), save=False)
        signalBus.obsDirectoryChanged.emit()
        self.assertEqual(self.view.folder, self.root)
        self.view._reset(self.folder)
        self.add()
        await self.open_one()
        cfg.set(cfg.obsFolder, str(other), save=False)
        signalBus.obsDirectoryChanged.emit()
        self.assertEqual(self.view.folder, self.folder)
        self.assertIs(self.view.stack.currentWidget(), self.view.player)

    def add(self, match=MATCH, name='game.mkv'):
        path = self.folder / name
        path.write_bytes(b'placeholder')
        now = time.time()
        self.db.remember(lib.Recording(path, now - 100, now, (match,), False, False,
                                       tracks=(track(match),)), False)
        return self.db.items(PROFILE, game_id=match.game_id)[0]

    async def drain(self):
        async with asyncio.timeout(20):
            while self.view._jobs:
                await asyncio.gather(*self.view._jobs, return_exceptions=True)
                self.app.processEvents()
        self.app.processEvents()

    async def open_one(self):
        self.assertTrue(self.view.openMatch(MATCH))
        self.view.show()
        await self.drain()
        player = self.view.player
        self.assertIsNotNone(player)
        self.assertTrue(player.ready)
        self.assertFalse(player.media.isPlaying())
        return player

    async def test_passive_until_requested_single_match_seek_and_profile_invalidation(self):
        self.assertIsNone(self.view.catalog)
        self.assertFalse(self.db.db.exists())
        self.assertFalse(self.view.openMatch(replace(MATCH, account='wrong')))
        first = self.add()
        p = await self.open_one()
        self.assertEqual(p.media.url, QUrl.fromLocalFile(str(first.clip.path)))
        self.assertEqual(p.list.count(), 1)
        p.list._choose(p.list.item(0))
        self.assertTrue(p.media.isPlaying())
        self.assertEqual(p.media.position(), 0)
        p.surface.show_picture(0)
        p.forward.click()
        self.assertEqual(p.media.position(), 5000)
        p.speed.setCurrentIndex(1)
        self.assertEqual(p.media.rate, .5)
        for phase in ('Matchmaking', 'ReadyCheck', 'ChampSelect'):
            signalBus.recordingContext.emit(phase, None)
            self.assertTrue(p.media.isPlaying())
            self.assertIs(self.view.stack.currentWidget(), p)
        signalBus.recordingContext.emit('GameStart', None)
        self.assertFalse(p.media.isPlaying())
        self.assertIs(self.view.stack.currentWidget(), p)
        self.assertEqual(p.media.position(), 5000)
        signalBus.recordingOwnerChanged.emit({'puuid': 'another'})
        await self.drain()
        self.assertTrue(p.media.url.isEmpty())
        self.assertFalse(self.view.catalog.list.count())
        self.assertIsNone(p.review)
        self.outside.openUrl.assert_not_called()

    async def test_every_window_size_gives_the_video_a_16_9_area(self):
        self.add()
        player = await self.open_one()
        for size in WINDOW_SIZES:
            with self.subTest(size=size):
                # the page beside the expanded navigation, under the title bar
                self.view.resize(size.width() - 250, size.height() - 48)
                self.app.processEvents()
                self.assertEqual(self.view.size(), QSize(size.width() - 250, size.height() - 48))
                area = player.surface.size()
                self.assertAlmostEqual(area.width() * 9 / 16, area.height(), delta=4)

    async def show_games(self, *results):
        """One recording per result, the newest first; None: no result is known."""
        matches = [replace(MATCH, game_id=200 + i) for i in range(len(results))]
        for match, data in reversed(list(zip(matches, results))):
            self.add(match, f'game-{match.game_id}.mkv')
            if data:
                self.db.save_result(match, data)
        self.view.show()
        await self.drain()
        return matches

    def listed(self):
        return [entry.match.game_id for entry in self.view.catalog.entries]

    async def test_recordings_can_be_filtered_by_champion_result_and_mode(self):
        await self.show_games(result('亚索'), result('Ahri', '失败'), result('亚索', '失败', '极地大乱斗'), None)
        c = self.view.catalog
        texts = [[item.text for item in box.items] for box in (c.champion, c.outcome, c.queue)]
        self.assertEqual(texts, [['All champions', '亚索 (2)', 'Ahri (1)'], ['All results', 'Victory (1)', 'Defeat (2)'],
                                 ['All game modes', '单双排 (2)', '极地大乱斗 (1)']])
        self.assertTrue(all(box.isVisible() for box in (c.champion, c.outcome, c.queue)))
        self.assertEqual(self.listed(), [200, 201, 202, 203])
        self.assertFalse(c.scope.isVisible())

        c.champion.setCurrentIndex(1)
        await self.drain()
        self.assertEqual(self.listed(), [200, 202])
        c.outcome.setCurrentIndex(2)
        await self.drain()
        self.assertEqual(self.listed(), [202])
        self.assertEqual([box.currentText() for box in (c.champion, c.outcome)], ['亚索 (1)', 'Defeat (1)'])
        self.assertEqual(c.outcome.itemText(1), 'Victory (1)')
        self.assertTrue(c.explanation.text().startswith('1 without a known champion and result.'))
        c.search.setText('Ahri')
        c.refresh()
        await self.drain()
        self.assertEqual(self.listed(), [])
        self.assertTrue(c.empty.isVisible())
        self.assertEqual(c.emptyTitle.text(), 'No matches found')
        c.search.clear()
        c.scope.click()
        await self.drain()
        self.assertEqual(self.listed(), [200, 201, 202, 203])
        self.assertFalse(c.explanation.isVisible())
        self.assertEqual([box.currentIndex() for box in (c.champion, c.outcome, c.queue)], [0, 0, 0])

        # the mistakes compare the last games of all champions
        c.champion.setCurrentIndex(1)
        await self.drain()
        c.tabs.setCurrentItem('patterns')
        await self.drain()
        self.assertFalse(c.champion.isVisible() or c.outcome.isVisible() or c.queue.isVisible())
        self.assertFalse(c.scope.isVisible())
        c.tabs.setCurrentItem('all')
        await self.drain()
        self.assertEqual(self.listed(), [200, 202])
        self.assertEqual(c.champion.currentText(), '亚索 (2)')

        # the filter of the recordings stays when that of a tag is cleared
        self.db.change(self.db.items(PROFILE)[0], None, Note(1000, 'Vision', mistake=True))
        c.tabs.setCurrentItem('patterns')
        await self.drain()
        c._choose(c.entries[0])
        await self.drain()
        c.scope.click()
        await self.drain()
        c.tabs.setCurrentItem('all')
        await self.drain()
        self.assertEqual(self.listed(), [200, 202])

    async def test_filters_apply_to_clips_and_favorites_with_their_own_counts(self):
        await self.show_games(result('亚索'), result('Ahri'), result('Ahri'))
        for item, notes in zip(self.db.items(PROFILE), ((1, 'a', 9), (2, 'b', 9), (3, 'c', None))):
            self.db.change(item, None, Note(notes[0], notes[1], end_ms=notes[2], favorite=True))
        c = self.view.catalog
        for tab, champions, kept in (('clips', ['All champions', 'Ahri (1)', '亚索 (1)'], ['b']),
                                     ('favorites', ['All champions', 'Ahri (2)', '亚索 (1)'], ['b', 'c'])):
            c.tabs.setCurrentItem(tab)
            await self.drain()
            self.assertEqual([item.text for item in c.champion.items], champions)
            c.champion.setCurrentIndex(1)
            await self.drain()
            self.assertEqual([entry.note.tag for entry in c.entries], kept)
            c.scope.click()
            await self.drain()

    async def test_another_profile_starts_without_a_filter(self):
        await self.show_games(result('亚索'), result('Ahri'))
        video = self.folder / lib.filename(time.time(), result('Zed'), '.mkv')
        video.write_bytes(b'copied from another computer')
        self.db.add_local(video)
        c = self.view.catalog
        self.view._dirty = True
        self.view.reload()
        await self.drain()
        c.champion.setCurrentIndex(1)
        await self.drain()
        c.source.setCurrentIndex(c.profiles.index(LOCAL))
        await self.drain()
        self.assertEqual([item.text for item in c.champion.items], ['All champions', 'Zed (1)'])
        self.assertEqual((c.champion.currentIndex(), len(c.entries)), (0, 1))

    async def test_a_chosen_champion_stays_offered_without_any_entry(self):
        await self.show_games(result('亚索'), result('Ahri', '失败'))
        c = self.view.catalog
        c.champion.setCurrentIndex(c.champion.findData('Ahri'))
        await self.drain()
        c.outcome.setCurrentIndex(1)
        await self.drain()
        self.assertEqual(c.champion.currentText(), 'Ahri (0)')
        self.assertTrue(c.empty.isVisible() and c.champion.isVisible())

    async def test_a_recording_that_kept_its_name_shows_its_looked_up_game(self):
        await self.show_games(result('亚索'), None)
        c = self.view.catalog
        titles = [ui_catalog._recording_title(entry) for entry in c.entries]
        self.assertEqual(titles[0][0], '亚索   ·   Victory   ·   12 / 3 / 8')
        self.assertTrue(titles[0][1].endswith('   ·   单双排   ·   32:05'))
        self.assertEqual(titles[1][0], 'game-201')

    async def test_a_library_without_any_result_says_why_there_are_no_filters(self):
        await self.show_games(None, None)
        c = self.view.catalog
        self.assertFalse(c.champion.isVisible())
        self.assertTrue(c.explanation.isVisible())
        self.assertTrue(c.explanation.text().startswith('2 without a known champion and result.'))

    async def test_missing_results_are_looked_up_while_the_client_is_open(self):
        self.enterContext(patch.object(ui, '_LOOKUPS', 2))
        asked = []

        async def lookup(match):
            asked.append(match.game_id)
            return None if match.game_id == 201 else result('Ahri')

        self.enterContext(patch.object(ui, 'result_for', lookup))
        # without the client nothing is asked
        await self.show_games(None, None, None, None, None)
        self.assertEqual(asked, [])
        self.enterContext(patch.object(ui.connector, 'hasClientData', True, create=True))
        self.view.catalog.refresh()
        await self.drain()
        # the game without a result is not asked again by the reloads in between
        self.assertEqual(asked, [200, 201, 202, 203, 204])
        self.assertEqual(self.view.catalog.champion.itemText(1), 'Ahri (4)')
        self.assertEqual([m.game_id for m in self.db.without_result(PROFILE)], [201])
        self.view.reload()
        self.view.hide()
        self.view.show()
        await self.drain()
        self.assertEqual(len(asked), 5)
        # it is asked again on request, and some minutes later
        c = self.view.catalog
        next(button for button in c.findChildren(QToolButton) if button.toolTip() == 'Refresh library').click()
        await self.drain()
        self.assertEqual(asked[5:], [201])
        self.view.hide()
        with patch.object(ui.time, 'monotonic', return_value=time.monotonic() + ui._ASK_AGAIN + 1):
            self.view.show()
            await self.drain()
        self.assertEqual(asked[5:], [201, 201])

    async def test_the_lookup_goes_on_after_a_game(self):
        lookup = self.enterContext(patch.object(ui, 'result_for', AsyncMock(return_value=result('Ahri'))))
        await self.show_games(None, None)
        self.enterContext(patch.object(ui.connector, 'hasClientData', True, create=True))
        signalBus.recordingContext.emit('InProgress', None)
        self.view.reload()
        await self.drain()
        lookup.assert_not_awaited()
        for shown in (True, False):
            with self.subTest(shown=shown):
                self.view.setVisible(shown)
                signalBus.recordingContext.emit('EndOfGame', None)
                await self.drain()
                self.view.show()
                await self.drain()
                self.assertEqual(self.db.without_result(PROFILE), ())
                self.add(replace(MATCH, game_id=300), 'next.mkv')
                signalBus.recordingContext.emit('InProgress', None)

    async def test_a_video_added_by_hand_is_not_looked_up(self):
        lookup = self.enterContext(patch.object(ui, 'result_for', AsyncMock(return_value=None)))
        video = self.folder / 'copied.mkv'
        video.write_bytes(b'copied from another computer')
        self.db.add_local(video)
        self.enterContext(patch.object(ui.connector, 'hasClientData', True, create=True))
        self.view.show()
        await self.drain()
        self.assertEqual(len(self.view.catalog.entries), 1)
        lookup.assert_not_awaited()

    async def test_looked_up_results_wait_for_an_open_list_and_keep_the_place(self):
        self.enterContext(patch.object(ui, 'result_for', AsyncMock(return_value=result('Ahri'))))
        await self.show_games(result('亚索'), *[None] * 20)
        c = self.view.catalog
        self.enterContext(patch.object(ui.connector, 'hasClientData', True, create=True))
        c.champion._showComboMenu()
        self.assertTrue(c.choosing)
        c.refresh()
        async with asyncio.timeout(20):
            while self.db.without_result(PROFILE):
                await asyncio.sleep(0.01)
        self.app.processEvents()
        self.assertEqual([item.text for item in c.champion.items], ['All champions', '亚索 (1)'])
        c.list.setCurrentRow(7)
        place = c.list.verticalScrollBar().maximum() // 2
        c.list.verticalScrollBar().setValue(place)
        self.assertGreater(place, 0)
        c.champion.dropMenu.close()
        await self.drain()
        self.assertFalse(c.choosing)
        self.assertEqual([item.text for item in c.champion.items], ['All champions', 'Ahri (20)', '亚索 (1)'])
        self.assertEqual((c.list.currentRow(), c.list.verticalScrollBar().value()), (7, place))

    async def test_a_change_under_an_open_list_closes_it(self):
        await self.show_games(result('Ahri'), result('亚索'))
        c = self.view.catalog
        for change in (False, True):
            with self.subTest(change=change):
                c.champion._showComboMenu()
                if change:
                    match = replace(MATCH, game_id=300)
                    self.add(match, 'next.mkv')
                    self.db.save_result(match, result('Ahri'))
                self.view.reload()
                await self.drain()
                self.assertEqual(c.choosing, not change)
        self.assertEqual(c.champion.itemText(1), 'Ahri (2)')

    async def test_new_entries_leave_the_place_the_row_and_the_focus(self):
        await self.show_games(*[result('Ahri')] * 20)
        c = self.view.catalog
        self.view.activateWindow()
        c.list.setCurrentRow(9)
        c.list._actions(9).setFocus()
        bar = c.list.verticalScrollBar()
        bar.setValue(3 * 78 + 20)
        chosen = c.entries[9].key
        self.add(replace(MATCH, game_id=300), 'next.mkv')
        self.view.reload()
        await self.drain()
        self.assertEqual(len(c.entries), 21)
        self.assertEqual((c.list.currentRow(), c.entries[10].key), (10, chosen))
        self.assertEqual(bar.value(), 4 * 78 + 20)
        self.assertTrue(c.list._actions(10).hasFocus())
        # another selection starts at the top
        c.champion.setCurrentIndex(1)
        await self.drain()
        self.assertEqual((bar.value(), c.list.currentRow()), (0, -1))

    async def test_a_game_a_hidden_page_or_another_owner_stops_the_lookup(self):
        matches = await self.show_games(None)
        self.enterContext(patch.object(ui.connector, 'hasClientData', True, create=True))
        for stop in (lambda: signalBus.recordingContext.emit('GameStart', None), self.view.hide,
                     lambda: signalBus.recordingOwnerChanged.emit({'puuid': 'another'})):
            with self.subTest(stop=stop):
                signalBus.recordingContext.emit('Lobby', None)
                signalBus.recordingOwnerChanged.emit({'puuid': 'reviewer'})
                asked = asyncio.Event()

                async def lookup(match):
                    asked.set()
                    await asyncio.Event().wait()

                with patch.object(ui, 'result_for', AsyncMock(side_effect=lookup)) as result_for:
                    self.view.show()
                    self.view.reload()
                    async with asyncio.timeout(20):
                        await asked.wait()
                    stop()
                    await self.drain()
                    self.assertEqual(result_for.await_count, 1)
                    self.assertTrue(self.view._dirty or self.view.owner.account != PROFILE.account)
        self.assertEqual(self.db.without_result(PROFILE), tuple(matches))

    async def test_long_review_note_scrolls_without_covering_its_actions(self):
        item = self.add()
        text = "Frame <1>\n" + "W" * 2000
        self.db.change(item, None, Note(4000, "Vision", text))
        self.view.resize(820, 620)
        p = await self.open_one()
        p.jump(p.review.notes[0])
        self.app.processEvents()
        self.assertTrue(p.detail.isVisible())
        self.assertFalse(p.detail.isReadOnly())
        self.assertEqual(p.detail.toPlainText(), text)
        self.assertGreater(p.detail.verticalScrollBar().maximum(), 0)
        for button in (p.editButton, p.saveNote, p.deleteNote):
            self.assertTrue(button.isVisible())
            self.assertTrue(p.feed.rect().contains(button.mapTo(p.feed, button.rect().bottomRight())))
        p.filter.setCurrentIndex(1)
        self.assertFalse(p.detail.isVisible())

    async def test_selecting_a_mistake_allows_editing_its_body_and_saving_in_place(self):
        item = self.add()
        original = self.db.change(item, None, Note(4000, 'vision', 'original', 9000, favorite=True, mistake=True))
        p = await self.open_one()
        p.filter.setCurrentIndex(5)  # Mistakes
        self.app.processEvents()
        entry = p.list.item(0)
        self.assertIsNotNone(entry)
        QTest.mouseClick(p.list.viewport(), Qt.LeftButton, pos=p.list.visualItemRect(entry).center())
        self.assertIs(p.panels.currentWidget(), p.feed)
        self.assertEqual(p.detail.toPlainText(), 'original')
        self.assertFalse(p.saveNote.isEnabled())
        p.detail.setPlainText('Wait for support next time')
        self.assertTrue(p.saveNote.isEnabled())
        self.assertEqual(self.db.review(item).notes, (original,))
        p.saveNote.click()
        await self.drain()
        changed = replace(original, note='Wait for support next time')
        self.assertEqual(self.db.review(item).notes, (changed,))
        self.assertEqual(p.activeNote, changed)
        self.assertEqual(p.detail.toPlainText(), changed.note)
        self.assertFalse(p.saveNote.isEnabled())
        self.assertEqual(p.filter.currentIndex(), 5)

    async def test_tag_only_notes_have_blank_editable_text_and_events_cannot_be_edited(self):
        item = self.add()
        tagged = self.db.change(item, None, Note(4000, 'vision', mistake=True))
        p = await self.open_one()
        p.jump(tagged)
        self.assertTrue(p.detail.isVisible())
        self.assertFalse(p.detail.isReadOnly())
        self.assertEqual(p.detail.toPlainText(), '')
        p.detail.setPlainText('draft')
        p.filter.setCurrentIndex(1)  # Events
        p.list._choose(p.list.item(0))
        self.assertTrue(p.detail.isHidden() or p.detail.isReadOnly())
        self.assertFalse(p.saveNote.isVisible() and p.saveNote.isEnabled())
        self.assertFalse(p.deleteNote.isVisible() and p.deleteNote.isEnabled())
        self.assertEqual(self.db.review(item).notes, (tagged,))

    async def test_inline_note_text_reaches_the_full_editor_and_survives_a_failed_save(self):
        item = self.add()
        original = self.db.change(item, None, Note(4000, 'vision', 'original'))
        p = await self.open_one()
        p.jump(original)
        p.detail.setPlainText('draft')
        p.editButton.click()
        self.assertIs(p.panels.currentWidget(), p.editor)
        self.assertEqual(p.editor.note.toPlainText(), 'draft')
        p.editor.cancel.click()
        self.assertIs(p.panels.currentWidget(), p.feed)
        self.assertEqual(self.db.review(item).notes, (original,))
        p.detail.setPlainText('try again')
        with patch.object(ReviewLibrary, 'change', side_effect=PermissionError()):
            p.saveNote.click()
            await self.drain()
        self.assertEqual(self.db.review(item).notes, (original,))
        self.assertEqual(p.detail.toPlainText(), 'try again')
        self.assertTrue(p.saveNote.isEnabled())
        p.saveNote.click()
        await self.drain()
        self.assertEqual(self.db.review(item).notes, (replace(original, note='try again'),))

    async def test_selected_note_can_be_deleted_directly_after_confirmation(self):
        item = self.add()
        selected = self.db.change(item, None, Note(4000, 'clip', 'delete me', 9000, favorite=True))
        other = self.db.change(item, None, Note(5000, 'keep me'))
        p = await self.open_one()
        p.jump(selected)
        self.assertTrue(p.deleteNote.isVisible())
        p.deleteNote.click()
        self.assertIs(p.panels.currentWidget(), p.feed)
        self.assertTrue(p.confirmDelete.isVisible())
        self.assertEqual(self.db.review(item).notes, (selected, other))
        p.cancelDelete.click()
        self.assertFalse(p.confirmDelete.isVisible())
        self.assertEqual(self.db.review(item).notes, (selected, other))
        p.deleteNote.click()
        p.confirmDelete.click()
        await self.drain()
        self.assertEqual(self.db.review(item).notes, (other,))
        self.assertEqual(item.clip.path.read_bytes(), b'placeholder')
        self.assertIsNone(p.activeNote)

    async def test_inline_draft_survives_a_favorite_timing_change_and_career_link(self):
        item = self.add()
        note = self.db.change(item, None, Note(4000, note='original'))
        p = await self.open_one()
        p.jump(note)
        p.detail.setPlainText('draft')
        p.star.click()
        await self.drain()
        self.assertEqual(p.activeNote, note)
        self.assertEqual(p.detail.toPlainText(), 'draft')
        p.shift.emit(1000)
        await self.drain()
        self.assertTrue(self.view.openMatch(MATCH))
        await self.drain()
        self.assertEqual(p.review.shift_ms, 1000)
        self.assertEqual(p.detail.toPlainText(), 'draft')
        self.assertTrue(p.saveNote.isEnabled())
        stored = self.db.review(item).notes
        self.assertIn(note, stored)
        self.assertEqual(sum(n.favorite for n in stored), 1)

    async def test_a_note_reached_by_hotkey_outside_the_filter_keeps_its_draft(self):
        item = self.add()
        note = self.db.change(item, None, Note(4000, 'vision'))
        p = await self.open_one()
        self.view.activateWindow()
        p.filter.setCurrentIndex(1)  # Only events are listed, but the keys visit every marker.
        p.setFocus()
        self.app.processEvents()
        QTest.keyClick(p, Qt.Key_PageDown, Qt.ShiftModifier)
        self.assertEqual(p.activeNote, note)
        p.detail.setPlainText('keep this')
        p.star.click()
        await self.drain()
        self.assertEqual(p.activeNote, note)
        self.assertEqual(p.detail.toPlainText(), 'keep this')
        self.assertTrue(p.saveNote.isEnabled())
        self.assertEqual(p.filter.currentIndex(), 1)
        self.assertEqual(p.list.count(), 1)

    async def test_inline_save_keeps_invalid_text_and_displays_the_stored_text_after_trimming(self):
        item = self.add()
        note = self.db.change(item, None, Note(4000, note='original'))
        p = await self.open_one()
        p.jump(note)
        for text in ('', 'A' * 4001):
            p.detail.setPlainText(text)
            p.saveNote.click()
            self.assertTrue(p.noteHint.isVisible())
            self.assertTrue(p.detail.isVisible())
            self.assertEqual(p.detail.toPlainText(), text)
            self.assertEqual(self.db.review(item).notes, (note,))
        p.detail.setPlainText(' original ')
        p.saveNote.click()
        await self.drain()
        self.assertEqual(p.detail.toPlainText(), 'original')
        self.assertFalse(p.saveNote.isEnabled())
        self.assertFalse(p.noteHint.isVisible())

    async def test_note_buttons_take_space_and_enter_while_focused(self):
        item = self.add()
        note = self.db.change(item, None, Note(4000, note='original'))
        p = await self.open_one()
        p.jump(note)
        self.view.activateWindow()
        self.app.processEvents()
        for key, text in ((Qt.Key_Space, 'first'), (Qt.Key_Return, 'second')):
            p.detail.setFocus()
            p.detail.setPlainText(text)
            QTest.keyClick(p.detail, Qt.Key_Tab)
            self.assertTrue(p.saveNote.hasFocus())
            QTest.keyClick(p.saveNote, key)
            await self.drain()
            self.assertEqual(self.db.review(item).notes[0].note, text)
            self.assertFalse(p.media.isPlaying())
            self.assertIsNone(p.full)

    async def test_typing_in_the_selected_note_does_not_run_player_shortcuts(self):
        item = self.add()
        note = self.db.change(item, None, Note(4000, 'vision'))
        p = await self.open_one()
        p.jump(note)
        p.surface.show_picture(4000)
        self.view.activateWindow()
        p.detail.setFocus()
        self.app.processEvents()
        self.assertTrue(p.detail.hasFocus())
        QTest.keyClicks(p.detail, 'cp x')
        QTest.keyClick(p.detail, Qt.Key_Left)
        QTest.keyClicks(p.detail, 'a')
        self.assertEqual(p.detail.toPlainText(), 'cp ax')
        self.assertEqual(p.media.position(), 4000)
        self.assertEqual(p.media.rate, 1)
        self.assertFalse(p.media.isPlaying())
        self.assertEqual(self.db.review(item).notes, (note,))
        p.setFocus()
        QTest.keyClick(p, Qt.Key_Right)
        self.assertEqual(p.media.position(), 5000)

    async def test_editor_validation_save_update_delete_and_trim(self):
        item = self.add()
        p = await self.open_one()
        p.seek(15000)
        p.cut.click()
        e = p.editor
        self.assertEqual((e.start.text(), e.end.text()), ('00:07.000', '00:19.000'))
        e.mistake.setChecked(True)
        e.save.click()
        self.assertIs(p.panels.currentWidget(), e)
        e.tag.setText('vision')
        e.note.setPlainText('Wait for support')
        e.end.setText('00:01')
        e.save.click()
        self.assertFalse(self.db.review(item).notes)
        p.seek(20000)
        e.endButton.click()
        e.save.click()
        await self.drain()
        self.assertIs(p.panels.currentWidget(), p.feed)
        note = self.db.review(item).notes[0]
        self.assertEqual((note.position_ms, note.end_ms), (7000, 20000))
        self.assertTrue(note.mistake)
        p.jump(note)
        self.assertEqual(p.media.position(), 7000)
        p.media.setPosition(20100)
        self.assertEqual(p.media.position(), 20000)
        self.assertFalse(p.media.isPlaying())
        p.editButton.click()
        e.tag.setText('timing')
        e.save.click()
        await self.drain()
        self.assertEqual(p.review.notes[0].tag, 'timing')
        p.edit(p.review.notes[0])
        e.remove.click()
        e.cancel.click()
        self.assertEqual(len(self.db.review(item).notes), 1)
        e.remove.click()
        e.save.click()
        await self.drain()
        self.assertFalse(self.db.review(item).notes)
        self.assertEqual(item.clip.path.read_bytes(), b'placeholder')

    async def test_failed_edit_keeps_draft_no_implicit_duplicate_and_external_rechecks_identity(self):
        item = self.add()
        p = await self.open_one()
        p.add.click()
        p.editor.tag.setText('draft')
        with patch.object(ReviewLibrary, 'change', side_effect=PermissionError()):
            p.editor.save.click()
            await self.drain()
        self.assertIs(p.panels.currentWidget(), p.editor)
        self.assertEqual(p.editor.tag.text(), 'draft')
        self.assertTrue(p.editor.save.isEnabled())
        p.editor.save.click()
        await self.drain()
        self.assertEqual(len(self.db.review(item).notes), 1)
        item.clip.path.write_bytes(b'replacement')
        p.outside.click()
        await self.drain()
        self.outside.openUrl.assert_not_called()

    async def test_cross_file_reel_rechecks_every_selection_and_stops_at_end(self):
        items = [self.add(replace(MATCH, game_id=i), f'{i}.mkv') for i in (122, 123)]
        for item in items:
            self.db.change(item, None, Note(3000, 'clip', end_ms=5200))
        self.view.show()
        await self.drain()
        c = self.view.catalog
        c.tabs.setCurrentItem('clips')
        await self.drain()
        self.assertEqual(c.list.count(), 2)
        c.reel.click()
        await self.drain()
        p = self.view.player
        self.assertEqual(p.review.item.clip.path, c.entries[0].item.clip.path)
        self.assertTrue(p.media.isPlaying())
        p.media.setPosition(5210)
        await self.drain()
        self.assertEqual(p.review.item.clip.path, c.entries[1].item.clip.path)
        self.assertTrue(p.media.isPlaying())
        p.media.setPosition(5210)
        await self.drain()
        self.assertFalse(p.media.isPlaying())
        self.assertEqual(p.media.position(), 5200)

    async def test_adjacent_ranges_share_decoder_but_a_replacement_between_clips_is_blocked(self):
        item = self.add()
        for ms in (3000, 6000, 9000):
            self.db.change(item, None, Note(ms, 'clip', end_ms=ms + 1000))
        self.view.show()
        await self.drain()
        c = self.view.catalog
        c.tabs.setCurrentItem('clips')
        await self.drain()
        c.reel.click()
        await self.drain()
        p = self.view.player
        p.media.setPosition(4100)
        await self.drain()
        self.assertEqual(p.media.position(), 6000)
        self.assertEqual(p.media.loads, 1)
        item.clip.path.write_bytes(b'replacement')
        p.media.setPosition(7100)
        await self.drain()
        self.assertFalse(p.media.isPlaying())
        self.assertEqual(p.media.loads, 1)
        self.infos.warning.assert_called_once()

    async def test_an_edit_started_while_the_next_clip_loads_stops_the_reel(self):
        for game in (121, 122, 123):
            item = self.add(replace(MATCH, game_id=game), f'{game}.mkv')
            self.db.change(item, None, Note(3000, 'clip', end_ms=5200))
        self.view.show()
        await self.drain()
        catalog = self.view.catalog
        catalog.tabs.setCurrentItem('clips')
        await self.drain()
        catalog.reel.click()
        await self.drain()
        p = self.view.player
        first = p.review
        # The next verification is scheduled, but cannot finish before this task yields.
        p.media.setPosition(5210)
        self.assertTrue(self.view._reel)
        p.detail.setPlainText('still writing')
        await self.drain()
        self.assertIs(p.review, first)
        self.assertFalse(self.view._reel)
        self.assertEqual(p.detail.toPlainText(), 'still writing')

    async def test_mistake_drilldown_and_multiple_recording_choice(self):
        first = self.add()
        self.db.change(first, None, Note(42000, 'VISION', mistake=True))
        self.add(name='second.mp4')
        self.assertTrue(self.view.openMatch(MATCH))
        self.view.show()
        await self.drain()
        c = self.view.catalog
        self.assertEqual(c.list.count(), 2)
        self.assertIsNone(self.view.player)
        c.tabs.setCurrentItem('patterns')
        await self.drain()
        self.assertEqual(c.list.count(), 1)
        c.list._choose(c.list.item(0))
        await self.drain()
        self.assertEqual(c.tag, 'VISION')
        c.list._choose(c.list.item(0))
        await self.drain()
        self.assertEqual(self.view.player.media.position(), 42000)
        self.assertEqual(self.view.player.activeNote.tag, 'VISION')

    async def test_stale_open_cancelled_on_profile_switch_without_creating_player(self):
        item = self.add()
        self.view.show()
        await self.drain()
        started, resume = threading.Event(), threading.Event()
        review = self.db.review(item)

        def wait(*args):
            started.set()
            resume.wait(30)
            return review

        with patch.object(ReviewLibrary, 'review', side_effect=wait):
            self.view.openItem(item)
            self.assertTrue(await asyncio.to_thread(started.wait, 1))
            signalBus.recordingOwnerChanged.emit({'puuid': 'another'})
            resume.set()
            await self.drain()
        self.assertIsNone(self.view.player)
        self.assertFalse(self.view.catalog.list.count())

    async def test_obs_settings_open_on_their_own_page_and_lead_back(self):
        cfg.set(cfg.obsEnabled, False, save=False)
        self.view = view = ui.MediaInterface(obs=ObsPage())
        view.resize(884, 737)
        self.addCleanup(self.app.sendPostedEvents, view, QEvent.DeferredDelete)
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.close)
        self.addAsyncCleanup(view.aclose)
        self.assertIs(view.obs.card.window(), view)  # its messages reach the window before a visit
        signalBus.recordingOwnerChanged.emit({'puuid': 'reviewer'})
        view.show()
        await self.drain()
        catalog = view.catalog
        self.assertFalse(view.obs.isVisible())
        self.assertTrue(catalog.empty.isVisible())
        for button in (catalog.setup, catalog.obs):
            self.assertTrue(button.isVisible())
            button.click()
            self.app.processEvents()
            self.assertIs(view.stack.currentWidget(), view.obs)
            self.assertTrue(view.obs.card.isVisible() and view.obs.card.isExpand)
            view.obs.back.click()
            await self.drain()
            self.assertIs(view.stack.currentWidget(), catalog)

        # saving another folder keeps the page, which shows the connection; the library follows
        other = self.root / 'new'
        other.mkdir()
        (other / 'game.mkv').write_bytes(b'video data')
        ReviewLibrary(other).add_local(other / 'game.mkv')
        catalog.obs.click()
        view.obs.card.folder.setText(str(other))
        view.obs.card.applyButton.click()
        await self.drain()
        self.assertEqual(view.folder, other)
        self.assertIs(view.stack.currentWidget(), view.obs)
        view.obs.back.click()
        await self.drain()
        self.assertEqual(catalog.list.count(), 1)
        self.assertFalse(catalog.setup.isVisible())

        # a recording that is still being checked does not replace the page opened after it
        view.openItem(ReviewLibrary(other).items(LOCAL)[0])
        catalog.obs.click()
        await self.drain()
        self.assertIs(view.stack.currentWidget(), view.obs)
        view.obs.back.click()
        await self.drain()

        # nothing is left to set up while OBS is on
        empty = self.root / 'empty'
        empty.mkdir()
        catalog.obs.click()
        view.obs.card.folder.setText(str(empty))
        view.obs.card.applyButton.click()
        view.obs.back.click()
        await self.drain()
        self.assertTrue(catalog.empty.isVisible())
        self.assertFalse(catalog.setup.isVisible())
        self.assertTrue(catalog.obs.isVisible())

        # a match opened from another page is shown even while the settings are open
        catalog.obs.click()
        self.assertTrue(view.openMatch(MATCH))
        await self.drain()
        self.assertIs(view.stack.currentWidget(), catalog)

    async def test_no_obs_settings_in_the_offline_review(self):
        self.view.show()
        await self.drain()
        self.assertTrue(self.view.catalog.empty.isVisible())
        self.assertFalse(self.view.catalog.obs.isVisible())
        self.assertFalse(self.view.catalog.setup.isVisible())

    async def test_offline_manual_video_and_real_chinese_messages(self):
        tr = QTranslator()
        self.assertTrue(tr.load("Seraphine.zh_CN", "./app/resource/i18n"))
        self.app.installTranslator(tr)
        self.addCleanup(self.app.removeTranslator, tr)
        signalBus.recordingOwnerChanged.emit(None)
        self.view.show()
        await self.drain()
        self.assertEqual(self.view.catalog.importButton.text(), '添加录像')
        path = self.folder / 'old.mp4'
        path.write_bytes(b'old data')
        self.view._addVideo(path)
        await self.drain()
        p = self.view.player
        self.assertEqual(p.add.text(), '添加笔记')
        self.assertEqual(p.review.item.match.account, LOCAL.account)
        p.star.click()
        await self.drain()
        self.assertTrue(p.review.notes[0].favorite)
        p.back.click()
        await self.drain()
        self.assertEqual(self.view.catalog.list.count(), 1)
        self.assertTrue(p.media.url.isEmpty())

    async def test_local_video_found_after_restart_without_configuring_obs(self):
        path = self.folder / 'archive.mp4'
        path.write_bytes(b'video data')
        self.db.add_local(path)
        self.view.folder = None
        cfg.set(cfg.obsFolder, '', save=False)
        cfg.set(cfg.obsEnabled, False, save=False)
        self.view.show()
        await self.drain()
        self.assertEqual(self.view.folder, self.folder)
        self.assertEqual(self.view.catalog.list.count(), 1)
        self.assertEqual(cfg.get(cfg.obsFolder), '')
        self.assertFalse(cfg.get(cfg.obsEnabled))

    async def test_no_action_when_paused_page_is_hidden_or_media_is_broken(self):
        self.add()
        p = await self.open_one()
        p.play.click()
        self.view.hide()
        self.assertFalse(p.media.isPlaying())
        self.view.show()
        p.media.errorOccurred.emit()
        self.assertFalse(p.play.isEnabled())
        self.assertFalse(p.add.isEnabled())
        self.assertTrue(p.outside.isEnabled())

    async def test_dialog_actions_export_private_backup_and_public_subtitles_then_restore_in_another_folder(self):
        # Exercise the controls and real file operations without a native desktop dialog.
        item = self.add()
        self.db.change(item, None, Note(4000, 'Vision', 'private review', 7000, mistake=True))
        p = await self.open_one()
        c = self.view.catalog

        async def select(action, path, suffix=None):
            with patch.object(ui, 'QFileDialog') as factory:
                action()
                dialog = factory.return_value
                self.assertIs(self.view.dialog, dialog)
                dialog.open.assert_called_once()
                if suffix:
                    dialog.setDefaultSuffix.assert_called_once_with(suffix)
                dialog.fileSelected.connect.call_args.args[0](str(path))
                dialog.finished.connect.call_args.args[0](1)
                self.assertIsNone(self.view.dialog)
                await self.drain()

        captions = self.root / '复盘时间轴.srt'
        await select(p.chapters.click, captions, 'srt')
        self.assertIn('Vision', captions.read_text(encoding='utf-8-sig'))
        self.assertNotIn('private review', captions.read_text(encoding='utf-8-sig'))
        p.back.click()
        await self.drain()
        archive = self.root / '完整备份.json'
        await select(c.backup.click, archive, 'json')
        self.assertIn('private review', archive.read_text(encoding='utf-8'))
        other = self.root / '另一台电脑'
        other.mkdir()
        (other / item.clip.path.name).write_bytes(item.clip.path.read_bytes())
        await select(c.chooseFolder.emit, other)
        self.assertEqual(self.view.folder, other)
        self.assertEqual(cfg.get(cfg.obsFolder), str(self.folder))
        self.assertFalse(c.entries)
        await select(c.restore.click, archive)
        self.assertEqual(len(c.entries), 1)
        restored = ReviewLibrary(other).review(c.entries[0])
        self.assertEqual(restored.notes[0].note, 'private review')
        self.assertEqual(restored.notes[0].end_ms, 7000)
        self.infos.warning.assert_not_called()

    async def test_late_file_dialog_callback_cannot_export_a_previous_profile(self):
        self.add()
        self.view.show()
        await self.drain()
        with patch.object(ui, 'QFileDialog') as factory:
            self.view.catalog.backup.click()
            selected = factory.return_value.fileSelected.connect.call_args.args[0]
            signalBus.recordingOwnerChanged.emit({'puuid': 'another'})
            factory.return_value.reject.assert_called_once()
            path = self.root / 'stale.json'
            selected(str(path))
            await self.drain()
            self.assertFalse(path.exists())

    async def test_no_autoplay_when_game_starts_while_clip_is_being_verified(self):
        item = self.add()
        self.db.change(item, None, Note(5000, 'clip', end_ms=8500))
        self.view.show()
        await self.drain()
        self.view.openItem(self.db.moments(PROFILE, 'clips')[0])
        signalBus.recordingContext.emit('GameStart', None)
        await self.drain()
        self.assertFalse(self.view.player and self.view.player.media.isPlaying())

    async def test_late_decoder_readiness_never_starts_background_playback(self):
        item = self.add()
        self.db.change(item, None, Note(5000, 'clip', end_ms=8500))
        self.view.show()
        await self.drain()
        moment = self.db.moments(PROFILE, 'clips')[0]
        for interrupted in ('hide', 'InProgress', 'Reconnect'):
            with self.subTest(interrupted=interrupted):
                with patch.object(FakeMedia, 'isSeekable', return_value=False):
                    self.view.openItem(moment)
                    await self.drain()
                    p = self.view.player
                    self.assertFalse(p.ready)
                if interrupted == 'hide':
                    self.view.hide()
                else:
                    signalBus.recordingContext.emit(interrupted, None)
                p.media.seekableChanged.emit(True)
                self.assertTrue(p.ready)
                self.assertFalse(p.media.isPlaying())
                self.assertEqual(p.media.position(), 5000)
                self.view.show()
                self.assertFalse(p.media.isPlaying())
                p.play.click()
                self.assertTrue(p.media.isPlaying())
                p.back.click()
                await self.drain()

    async def test_offline_window_waits_for_shutdown_and_releases_the_player(self):
        closed = asyncio.Event()
        fake_app = Mock()
        with patch.object(ui, 'MediaInterface', return_value=self.view):
            run = asyncio.create_task(ui.reviewOffline(fake_app, closed))
            await asyncio.sleep(0)
            self.assertTrue(self.view.isVisible())
            fake_app.setQuitOnLastWindowClosed.assert_called_once_with(False)
            fake_app.lastWindowClosed.connect.assert_called_once_with(closed.set)
            closed.set()
            await asyncio.wait_for(run, 20)
            fake_app.lastWindowClosed.disconnect.assert_called_once_with(closed.set)
        self.assertTrue(self.view._closed)
        self.assertFalse(self.view._jobs)

    async def test_time_input_and_mouse_hit_lane(self):
        self.add()
        p = await self.open_one()
        for ms in (0, 100, 1000, 120000, 3600000, 24 * 3600000):
            self.assertEqual(clock_value(clock_text(ms, True)), ms)
        for value in ('1:60', '2.4', '2:00.1234', '00:60:00', '-1:00'):
            with self.assertRaises(ValueError):
                clock_value(value)
        scrubber = p.scrubber
        point = scrubber.rect().topLeft()
        point.setX(round(scrubber._x(3200)))
        point.setY(13)
        QTest.mouseClick(scrubber, Qt.LeftButton, pos=point)
        self.assertEqual(p.media.position(), 3200)

    async def test_share_validates_the_original_and_closes_when_a_game_starts(self):
        from app.view import review_share

        item = self.add()
        player = await self.open_one()
        with patch.object(review_share, 'copy_file') as copy, patch.object(review_share.Nextcloud, 'publish') as post:
            player.share.click()
            dialog = self.view.dialog
            self.assertIsInstance(dialog, review_share.ShareDialog)
            self.assertFalse(player.media.isPlaying())
            self.assertIsNone(dialog.selection.note)
            dialog.copy.click()
            await self.drain()
            copy.assert_called_once_with(item.clip.path)
            item.clip.path.write_bytes(b'replacement')
            dialog.copy.click()
            await self.drain()
            copy.assert_called_once()
            self.assertTrue(dialog.status.text())
            dialog.cloud.click()
            dialog.publish.click()
            post.assert_not_called()
            signalBus.recordingContext.emit('InProgress', None)
            self.assertIsNone(self.view.dialog)
            player.share.click()
            self.assertIsNone(self.view.dialog)

    async def test_saved_clip_must_be_exported_before_copy_and_never_silently_becomes_full_video(self):
        from app.view import review_share
        from app.lol.recording_share import Video

        item = self.add()
        clip = self.db.change(item, None, Note(1000, 'favorite', end_ms=3400))
        player = await self.open_one()
        player.share.click()
        dialog = self.view.dialog
        self.assertEqual(dialog.selection.note, clip)
        self.assertFalse(dialog.cloud.isEnabled())
        self.assertFalse(dialog.copy.isEnabled())
        self.assertFalse(dialog.nearby.isEnabled())
        destination = self.root / 'shared.mp4'

        def render(target, mute, stop):
            self.assertEqual(target, destination)
            self.assertTrue(mute)
            target.write_bytes(b'only saved frames')
            return Video(target, lib._identity(lib._stamp(target)))

        dialog.mute.setChecked(True)
        with patch.object(review_share.Selection, 'export', side_effect=render), \
                patch.object(review_share, 'copy_file') as copy:
            dialog._save(destination)
            await self.drain()
            self.assertTrue(dialog.copy.isEnabled())
            dialog.copy.click()
            await self.drain()
            copy.assert_called_once_with(destination)
            self.db.change(item, clip, None)
            dialog.copy.click()
            await self.drain()
            copy.assert_called_once()
            dialog.mute.setChecked(False)
            self.assertFalse(dialog.copy.isEnabled())
            self.assertEqual(dialog.selection.note, clip)
        self.assertEqual(item.clip.path.read_bytes(), b'placeholder')

    async def test_cloud_requires_an_explicit_action_and_can_revoke_only_that_link(self):
        from datetime import date
        from app.lol.recording_cloud import PublicLink
        from app.view import review_share

        self.add()
        player = await self.open_one()
        link = PublicLink('https://cloud.invalid/s/abcdef', '29', 'Seraphine-123.mp4', date(2030, 4, 18))
        with patch.object(review_share.Nextcloud, 'publish', new=AsyncMock(return_value=link)) as post, \
                patch.object(review_share.Nextcloud, 'revoke', new=AsyncMock()) as revoke:
            player.share.click()
            dialog = self.view.dialog
            dialog.cloud.click()
            dialog.server.setText('https://cloud.invalid')
            dialog.user.setText('test')
            dialog.password.setText('not-stored')
            dialog.access.setText('for-recipient')
            post.assert_not_called()
            dialog.publish.click()
            # The link cannot be created twice by a second click.
            dialog.publish.click()
            await self.drain()
            post.assert_awaited_once()
            self.assertEqual(post.call_args.kwargs['link_password'], 'for-recipient')
            self.assertEqual((dialog.password.text(), dialog.access.text()), ('', ''))
            self.assertEqual(dialog.url.text(), link.url)
            image = dialog.qr.pixmap().toImage()
            self.assertEqual(image.pixelColor(0, 0), Qt.white)
            self.assertEqual(image.pixelColor(image.width() - 1, image.height() - 1), Qt.white)
            self.assertFalse(image.isNull())
            self.assertTrue(dialog.revoke.isVisible())
            dialog.revoke.click()
            await self.drain()
            revoke.assert_awaited_once_with(link)
            self.assertEqual(dialog.url.text(), '')
            self.assertIs(dialog.pages.currentWidget(), dialog.local)

    async def _cloud_upload(self):
        self.add()
        player = await self.open_one()
        player.share.click()
        dialog = self.view.dialog
        dialog.cloud.click()
        dialog.server.setText('https://cloud.invalid')
        dialog.user.setText('test')
        dialog.password.setText('private')
        dialog.publish.click()
        return dialog

    async def test_wait_for_created_link_even_if_close_or_escape_is_pressed(self):
        from app.lol.recording_cloud import Nextcloud
        from tests.test_recording_share import Cloud

        entered, finish = asyncio.Event(), asyncio.Event()
        cloud = Cloud()

        async def request(account, session, method, suffix, data=None):
            self.assertEqual(method, 'POST')
            entered.set()
            await finish.wait()
            return cloud.data

        with patch.object(Nextcloud, '_session', return_value=cloud), patch.object(Nextcloud, '_share', request):
            dialog = await self._cloud_upload()
            await asyncio.wait_for(entered.wait(), 5)
            try:
                self.assertFalse(dialog.closeButton.isEnabled())
                dialog.reject()
                dialog.close()
                self.assertIs(self.view.dialog, dialog)
                self.assertTrue(dialog.isVisible())
            finally:
                finish.set()
                await self.drain()
            self.assertEqual(dialog.url.text(), cloud.data['url'])
            self.assertTrue(dialog.closeButton.isEnabled())
            self.assertTrue(dialog.revoke.isVisible())

    async def test_profile_change_discards_the_dialog_and_revokes_only_the_late_link(self):
        from app.lol.recording_cloud import Nextcloud
        from tests.test_recording_share import Cloud

        entered, finish = asyncio.Event(), asyncio.Event()
        cloud = Cloud()
        requests = []

        async def request(account, session, method, suffix, data=None):
            requests.append((method, suffix))
            if method == 'POST':
                entered.set()
                await finish.wait()
                return cloud.data

        with patch.object(Nextcloud, '_session', return_value=cloud), patch.object(Nextcloud, '_share', request):
            await self._cloud_upload()
            await asyncio.wait_for(entered.wait(), 5)
            try:
                signalBus.recordingOwnerChanged.emit({'puuid': 'other'})
                self.assertIsNone(self.view.dialog)
            finally:
                finish.set()
                await self.drain()
            self.assertEqual(requests, [('POST', ''), ('DELETE', '/428')])

    async def test_lost_reply_after_profile_change_logs_only_the_random_remote_filename(self):
        from app.lol.recording_cloud import CloudError, Nextcloud
        from app.view import review_share
        from tests.test_recording_share import Cloud

        entered, finish = asyncio.Event(), asyncio.Event()
        remote = []

        async def request(account, session, method, suffix, data=None):
            remote.append(data['path'].removeprefix('/'))
            entered.set()
            await finish.wait()
            raise CloudError('private server information')

        with patch.object(Nextcloud, '_session', return_value=Cloud()), patch.object(Nextcloud, '_share', request), \
                patch.object(review_share.logger, 'error') as log:
            await self._cloud_upload()
            await asyncio.wait_for(entered.wait(), 5)
            try:
                signalBus.recordingOwnerChanged.emit({'puuid': 'other'})
                self.assertIsNone(self.view.dialog)
            finally:
                finish.set()
                await self.drain()
            self.assertRegex(remote[0], r'^Seraphine-[0-9a-f]{24}\.[a-z0-9]{2,4}$')
            log.assert_called_once_with(f"Check files and links in Nextcloud for {remote[0]}", "Media")

    async def test_lost_create_reply_exposes_only_the_remote_filename_for_recovery(self):
        from app.lol import recording_cloud
        from tests.test_recording_share import Cloud

        async def request(*_args, **_kwargs):
            await asyncio.Event().wait()

        with patch.object(recording_cloud.Nextcloud, '_session', return_value=Cloud()), \
                patch.object(recording_cloud.Nextcloud, '_share', request), \
                patch.object(recording_cloud, '_LINK_TIMEOUT', 0.05):
            dialog = await self._cloud_upload()
            await self.drain()
            self.assertTrue(dialog.closeButton.isEnabled())
            self.assertEqual(dialog.url.text(), '')
            self.assertRegex(dialog.status.text(), r'Seraphine-[0-9a-f]{24}\.')
            self.assertNotIn('private', dialog.status.text())
            self.assertNotIn('https://', dialog.status.text())

    async def test_cancel_during_upload_shows_the_remote_filename_without_creating_a_link(self):
        from app.lol.recording_cloud import Nextcloud

        entered = asyncio.Event()

        async def slow_upload(*_args, **kwargs):
            kwargs['prepared']('Seraphine-check.mp4')
            entered.set()
            await asyncio.Event().wait()

        with patch.object(Nextcloud, 'publish', slow_upload):
            dialog = await self._cloud_upload()
            await asyncio.wait_for(entered.wait(), 5)
            dialog.closeButton.click()
            await self.drain()
            self.assertIs(self.view.dialog, dialog)
            self.assertIn('Seraphine-check.mp4', dialog.status.text())
            self.assertEqual(dialog.password.text(), '')
            self.assertEqual(dialog.url.text(), '')
            dialog.reject()
            self.assertIsNone(self.view.dialog)

    async def test_share_cancelled_on_profile_change_cannot_publish_a_late_link(self):
        from app.view import review_share

        self.add()
        player = await self.open_one()
        entered = asyncio.Event()
        stopped = asyncio.Event()

        async def hold(*args, **kwargs):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        with patch.object(review_share.Nextcloud, 'publish', side_effect=hold):
            player.share.click()
            dialog = self.view.dialog
            dialog.cloud.click()
            dialog.server.setText('https://cloud.invalid')
            dialog.user.setText('user')
            dialog.password.setText('secret')
            dialog.publish.click()
            await asyncio.wait_for(entered.wait(), 5)
            signalBus.recordingOwnerChanged.emit({'puuid': 'another'})
            self.assertIsNone(self.view.dialog)
            await self.drain()
            self.assertTrue(stopped.is_set())

    async def test_share_over_wifi_requires_click_and_stops_while_dialog_hidden(self):
        from app.lol import recording_lan

        self.add()
        player = await self.open_one()
        share = Mock(url='http://192.168.1.4:64500/random/video.mp4', close=AsyncMock())
        with patch.object(recording_lan, 'addresses', return_value=('192.168.1.4',)), \
                patch.object(recording_lan, 'start_share', new=AsyncMock(return_value=share)) as start:
            player.share.click()
            dialog = self.view.dialog
            dialog.nearby.click()
            await self.drain()
            start.assert_not_called()
            dialog.start.click()
            await self.drain()
            start.assert_awaited_once()
            self.assertEqual(dialog.url.text(), share.url)
            self.assertTrue(dialog._expiry.isActive())
            self.assertTrue(dialog.stop.isVisible())
            self.view.hide()
            await self.drain()
            share.close.assert_awaited_once()
            self.assertIsNone(self.view.dialog)
