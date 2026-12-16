"""Playback is opt-in and local. Never launch a player or touch user files."""
import asyncio
from dataclasses import replace
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QTranslator
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.common.signals import signalBus
from app.lol import recording_library as lib
from app.lol.recording_match import Match, account_key
from app.view import recording_button as ui
from app.view.search_interface import GameTitleBar
from tests.test_recording_library import RESULT


class PlaybackTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        assert cls.app.platformName() == 'offscreen'

    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / 'OBS videos'
        self.folder.mkdir()
        self.enterContext(patch.object(lib, 'config_dir', return_value=str(self.root)))
        self.enterContext(patch.object(ui.connector, 'server', 'na1'))
        self.player = self.enterContext(patch.object(ui, 'QDesktopServices'))
        self.notice = self.enterContext(patch.object(ui, 'InfoBar'))
        for item, value in ((cfg.obsFolder, str(self.folder)), (cfg.obsEnabled, True)):
            self.addCleanup(cfg.set, item, cfg.get(item), save=False)
            cfg.set(item, value, save=False)
        self.library = lib.RecordingLibrary(self.folder)
        self.match = Match('NA1', 987, account_key('owner'))
        self.title = GameTitleBar()
        # IsolatedAsyncioTestCase has no Qt event loop to deliver deferred
        # deletes. Do not let an old panel listen to the next test's signals.
        self.addCleanup(self.app.sendPostedEvents, self.title, QEvent.DeferredDelete)
        self.addCleanup(self.title.deleteLater)
        self.addCleanup(self.title.close)
        self.title.resize(700, 72)
        self.title.updateTitleBar({'gameId': 987, 'queueId': 420, 'remake': False, 'win': True,
                                   'modeName': 'Ranked Solo/Duo', 'mapName': "Summoner's Rift",
                                   'durationSecs': 1925, 'gameCreation': '2026/12/16 13:58'})
        self.title.show()
        self.app.processEvents()

    def add(self, name, rename=False):
        path = self.folder / name
        path.write_bytes(b'original')
        now = time.time()
        self.library.remember(lib.Recording(path, now - 100, now, (self.match,), False, False), rename)
        return path

    async def button(self):
        ui.attachRecordings(self.title, '987', 'owner')
        button = self.title.findChild(ui.RecordingButton)
        self.assertIsNotNone(button)
        await button.task
        self.app.processEvents()
        return button

    async def test_open_only_upon_click_and_only_after_rename(self):
        self.add('obs.mp4', rename=True)
        button = await self.button()
        self.assertTrue(button.isHidden())
        job, = self.library.pending(self.match.account, self.match.server)
        _, name = self.library.finish(job, RESULT)
        signalBus.obsStatusChanged.emit('saved', name)
        signalBus.recordingLinksChanged.emit(self.match)
        await button.task
        self.app.processEvents()
        self.assertTrue(button.isVisible())
        self.assertGreater(button.x(), self.title.copyGameIdButton.x())
        self.assertEqual(button.accessibleName(), 'Play local recording')
        self.player.openUrl.assert_not_called()
        button.click()
        await button.task
        self.player.openUrl.assert_called_once()
        url, = self.player.openUrl.call_args.args
        self.assertTrue(url.isLocalFile())
        self.assertEqual(Path(url.toLocalFile()), self.folder / name)

    async def test_review_button_routes_one_verified_match_and_rejects_stale_title(self):
        self.add('game.mkv')
        button = await self.button()
        received = []
        signalBus.reviewRequested.connect(received.append)
        self.addCleanup(signalBus.reviewRequested.disconnect, received.append)
        self.assertTrue(button.reviewButton.isVisible())
        self.assertGreaterEqual(button.reviewButton.x(), self.title.copyGameIdButton.geometry().right())
        self.assertGreaterEqual(button.x(), button.reviewButton.geometry().right())
        button.reviewButton.click()
        self.assertEqual(received, [self.match])
        self.title.gameId = 988
        button.reviewButton.click()
        self.assertEqual(received, [self.match])
        signalBus.recordingContext.emit('', None)
        self.assertTrue(button.reviewButton.isHidden())
        self.player.openUrl.assert_not_called()

    async def test_replaced_video_is_not_opened(self):
        path = self.add('obs.mkv')
        button = await self.button()
        path.rename(self.folder / 'old.mkv')
        path.write_bytes(b'different')
        button.click()
        await button.task
        self.player.openUrl.assert_not_called()
        self.notice.warning.assert_called_once()
        self.assertTrue(button.isHidden())

    async def test_selecting_a_clip_only_rechecks_that_file_and_keeps_the_menu(self):
        for i in range(12):
            self.add(f'clip-{i}.mp4')
        button = await self.button()
        choices = button.clips
        selected = choices[7]
        with patch.object(lib, '_stamp', wraps=lib._stamp) as stamp:
            button.refresh(selected)
            await button.task
            stamp.assert_called_once_with(selected.path)
        self.assertEqual(button.clips, choices)
        self.assertEqual(button.toolTip(), 'Choose a recording')
        self.player.openUrl.assert_called_once()
        self.assertEqual(Path(self.player.openUrl.call_args.args[0].toLocalFile()), selected.path)

    async def test_one_unreadable_clip_does_not_hide_the_others(self):
        blocked = self.add('locked.mkv')
        available = self.add('available.mkv')
        stamp = lib._stamp

        def access(path):
            if path == blocked:
                raise PermissionError
            return stamp(path)

        with patch.object(lib, '_stamp', side_effect=access):
            button = await self.button()
            self.assertEqual([clip.path for clip in button.clips], [available])
            button.click()
            await button.task
        self.player.openUrl.assert_called_once()
        self.assertEqual(Path(self.player.openUrl.call_args.args[0].toLocalFile()), available)

    async def test_unrelated_recording_update_does_not_cancel_playback(self):
        self.add('chosen.mkv')
        button = await self.button()
        button.click()
        clicked = button.task
        signalBus.obsStatusChanged.emit('saved', 'another-game.mkv')
        signalBus.recordingLinksChanged.emit(replace(self.match, game_id=988))
        signalBus.recordingLinksChanged.emit(replace(self.match, account='other'))
        await button.task
        self.player.openUrl.assert_called_once()
        self.assertIs(clicked, button.task)

    async def test_busy_index_retries_the_selected_clip_without_opening_unverified_files(self):
        self.add('selected.mkv')
        button = await self.button()
        original = lib.RecordingLibrary._open
        attempts = 0

        def busy(library):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise sqlite3.OperationalError('database is locked')
            return original(library)

        with patch.object(lib.RecordingLibrary, '_open', busy):
            button.click()
            await button.task
        self.assertEqual(attempts, 2)
        self.player.openUrl.assert_called_once()
        self.notice.warning.assert_not_called()

    async def test_unavailable_index_does_not_forget_the_selection_or_launch_a_player(self):
        self.add('selected.mkv')
        button = await self.button()
        choices = button.clips
        with patch.object(lib.RecordingLibrary, '_open', side_effect=sqlite3.OperationalError('read failure')) as read:
            button.click()
            await button.task
        read.assert_called_once()
        self.assertTrue(button.isVisible())
        self.assertEqual(button.clips, choices)
        self.player.openUrl.assert_not_called()
        self.notice.warning.assert_called_once()
        button.click()
        await button.task
        self.player.openUrl.assert_called_once()

    async def test_same_match_updates_during_a_click_coalesce_after_the_player_opens(self):
        first = self.add('chosen.mkv')
        button = await self.button()
        second = self.add('second.mkv')
        with patch.object(lib, '_stamp', wraps=lib._stamp) as stamp:
            button.click()
            clicked = button.task
            for _ in range(20):
                signalBus.recordingLinksChanged.emit(self.match)
            await clicked
            await asyncio.sleep(0)
            await button.task
            self.assertEqual(stamp.call_count, 3)  # One selection and one two-file refresh.
        self.player.openUrl.assert_called_once()
        self.assertEqual(Path(self.player.openUrl.call_args.args[0].toLocalFile()), first)
        self.assertEqual([c.path for c in button.clips], [first, second])

    async def test_wrong_match_or_folder_cannot_open_a_selected_id(self):
        self.add('clip.mp4')
        button = await self.button()
        selected, = button.clips
        for other in (replace(self.match, server='KR'), replace(self.match, game_id=988),
                      replace(self.match, account='other')):
            self.assertEqual(self.library.clips(other, selected.id), ())
        self.assertEqual(lib.RecordingLibrary(self.root).clips(self.match, selected.id), ())
        button.refresh(replace(selected, stamp='stale'))
        await button.task
        self.player.openUrl.assert_not_called()
        self.notice.warning.assert_called_once()

    async def test_reused_title_never_opens_the_previous_game(self):
        self.add('clip.mp4')
        button = await self.button()
        self.title.gameId = 988
        button.click()
        await button.task
        self.assertTrue(button.isHidden())
        self.player.openUrl.assert_not_called()

    async def test_closing_a_panel_while_validating_does_not_launch_the_player(self):
        self.add('clip.mp4')
        button = await self.button()
        button.click()
        self.title.close()
        await button.task
        self.player.openUrl.assert_not_called()
        self.notice.warning.assert_not_called()

    async def test_several_clips_choose_the_second_file_and_handle_player_error(self):
        translator = QTranslator()
        self.assertTrue(translator.load('Seraphine.zh_CN', './app/resource/i18n'))
        self.app.installTranslator(translator)
        self.addCleanup(self.app.removeTranslator, translator)
        self.add('first.mkv')
        second = self.add('video & 2.MP4')
        button = await self.button()
        self.assertEqual(button.toolTip(), '选择要播放的录像')
        with patch.object(ui.RoundMenu, 'exec', autospec=True) as popup:
            button.click()
            popup.assert_called_once()
            menu = popup.call_args.args[0]
            self.assertEqual(len(menu.actions()), 2)
            self.player.openUrl.assert_not_called()
            self.player.openUrl.return_value = False
            menu.actions()[1].trigger()
            await button.task
        self.assertEqual(Path(self.player.openUrl.call_args.args[0].toLocalFile()), second)
        self.assertEqual(self.notice.warning.call_args.args[0], '无法打开录像')

    async def test_menu_keeps_the_full_generated_name_and_exposes_long_names(self):
        readable = self.add('2026-12-16 13-58-35 [Ranked Solo Duo] [Victory] Yasuo 12-3-8 32m05s.mkv')
        long_name = self.add('camera-' + 'w' * 130 + '.mkv')
        button = await self.button()
        with patch.object(ui.RoundMenu, 'exec', autospec=True) as popup, patch.object(button, 'screen') as screen:
            # The headless Qt font on Windows can use a square for every character.
            screen.return_value.availableGeometry.return_value.width.return_value = 1600
            button.click()
            menu = popup.call_args.args[0]
            first, second = menu.actions()
            self.assertEqual(first.text(), readable.name)
            self.assertNotEqual(second.text(), long_name.name)
            self.assertEqual(second.toolTip(), long_name.name)
            self.assertLess(menu.view.fontMetrics().horizontalAdvance(second.text()),
                            button.screen().availableGeometry().width())
            screen.return_value.availableGeometry.return_value.width.return_value = 420
            button.click()
            narrow = popup.call_args.args[0]
            self.assertEqual(narrow.actions()[0].toolTip(), readable.name)
            for action in narrow.actions():
                self.assertLessEqual(narrow.view.fontMetrics().horizontalAdvance(action.text()), 300)

    async def test_no_index_without_setup_and_no_lookup_for_disabled_feature(self):
        cfg.set(cfg.obsEnabled, False, save=False)
        ui.attachRecordings(self.title, 987, 'owner')
        self.assertIsNone(self.title.findChild(ui.RecordingButton))
        cfg.set(cfg.obsEnabled, True, save=False)
        button = await self.button()
        self.assertTrue(button.isHidden())
        self.assertFalse(self.library.db.exists())

    async def test_selects_only_the_correct_server_account_game_and_folder(self):
        self.add('one.mkv')
        for match in (replace(self.match, server='KR'), replace(self.match, account='other'),
                      replace(self.match, game_id=988)):
            self.assertEqual(self.library.clips(match), ())
        self.assertEqual(lib.RecordingLibrary(self.root).clips(self.match), ())
        button = await self.button()
        chosen, = button.clips
        signalBus.currentSummonerProfileChanged.emit({'puuid': 'someone else'})
        self.assertTrue(button.isHidden())
        button.refresh(chosen)
        self.player.openUrl.assert_not_called()

    async def test_profile_update_changes_owner_for_new_panels(self):
        from app.view.main_window import MainWindow

        window = Mock()
        window._MainWindow__updateAvatarIconName = AsyncMock()
        window.careerInterface.updateNameIconExp = AsyncMock()
        await MainWindow._MainWindow__onCurrentSummonerProfileChanged(window, {'puuid': 'new-owner'})
        window.careerInterface.setLoginSummonerPuuid.assert_called_once_with('new-owner')

    async def test_disabling_while_opening_cancels_playback(self):
        self.add('test.mov')
        button = await self.button()
        button.click()
        cfg.set(cfg.obsEnabled, False, save=False)
        signalBus.obsStatusChanged.emit('off', '')
        await asyncio.gather(button.task, return_exceptions=True)
        self.assertTrue(button.isHidden())
        self.player.openUrl.assert_not_called()

    async def test_disconnecting_while_opening_cancels_playback(self):
        self.add('test.mov')
        button = await self.button()
        button.click()
        signalBus.recordingContext.emit('', None)
        await asyncio.gather(button.task, return_exceptions=True)
        self.assertTrue(button.isHidden())
        self.player.openUrl.assert_not_called()
