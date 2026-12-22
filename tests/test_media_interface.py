"""Real offscreen review controls with a deterministic media clock and temporary SQLite."""
import asyncio
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QEvent, QObject, Qt, QTranslator, QUrl, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app.common.config import cfg
from app.common.signals import signalBus
from app.lol import recording_library as lib
from app.lol.recording_review import LOCAL, Note, ReviewLibrary
from app.view import media_interface as ui
from app.view.review_widgets import clock_text, clock_value
from tests.test_recording_review import MATCH, PROFILE, track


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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.url = QUrl()
        self.loads = 0
        self.ms = 0
        self.playing = False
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

    def play(self):
        self.playing = True
        self.playbackStateChanged.emit(1)

    def pause(self):
        self.playing = False
        self.playbackStateChanged.emit(0)

    stop = pause

    def duration(self):
        return 120000

    def isSeekable(self):
        return self.can_seek


class MediaTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        assert cls.app.platformName() == 'offscreen'

    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / 'videos'
        self.folder.mkdir()
        self.enterContext(patch.object(lib, 'config_dir', return_value=str(self.root)))
        self.enterContext(patch.object(ui.connector, 'server', PROFILE.server))
        self.enterContext(patch('PySide6.QtMultimedia.QMediaPlayer', FakeMedia))
        self.enterContext(patch('PySide6.QtMultimedia.QAudioOutput', Mock))
        self.enterContext(patch('PySide6.QtMultimediaWidgets.QVideoWidget', QWidget))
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
        async with asyncio.timeout(4):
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
        p.forward.click()
        self.assertEqual(p.media.position(), 5000)
        p.speed.setCurrentIndex(1)
        self.assertEqual(p.media.rate, .5)
        signalBus.recordingContext.emit('GameStart', None)
        self.assertFalse(p.media.isPlaying())
        signalBus.recordingOwnerChanged.emit({'puuid': 'another'})
        await self.drain()
        self.assertTrue(p.media.url.isEmpty())
        self.assertFalse(self.view.catalog.list.count())
        self.assertIsNone(p.review)
        self.outside.openUrl.assert_not_called()

    async def test_long_review_note_scrolls_without_covering_the_edit_action(self):
        item = self.add()
        text = "Frame <1>\n" + "W" * 2000
        self.db.change(item, None, Note(4000, "Vision", text))
        self.view.resize(820, 620)
        p = await self.open_one()
        p.jump(p.review.notes[0])
        self.app.processEvents()
        self.assertTrue(p.detail.isVisible())
        self.assertTrue(p.detail.isReadOnly())
        self.assertEqual(p.detail.toPlainText(), text)
        self.assertGreater(p.detail.verticalScrollBar().maximum(), 0)
        self.assertLess(p.detail.geometry().bottom(), p.editButton.y())
        self.assertTrue(p.feed.rect().contains(p.editButton.geometry()))
        p.filter.setCurrentIndex(1)
        self.assertFalse(p.detail.isVisible())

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
            resume.wait(2)
            return review

        with patch.object(ReviewLibrary, 'review', side_effect=wait):
            self.view.openItem(item)
            self.assertTrue(await asyncio.to_thread(started.wait, 1))
            signalBus.recordingOwnerChanged.emit({'puuid': 'another'})
            resume.set()
            await self.drain()
        self.assertIsNone(self.view.player)
        self.assertFalse(self.view.catalog.list.count())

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
            await asyncio.wait_for(run, 2)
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
