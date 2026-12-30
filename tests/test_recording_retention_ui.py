"""Exercise the storage limit controls offscreen and use fake trash for every move."""
import asyncio
from types import SimpleNamespace
from threading import Event
from unittest.mock import patch

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import QApplication, QWidget

from app.common.config import cfg
from app.common.signals import signalBus
from app.lol.recording_retention import DEFAULT_GIB, GIB
from app.view import media_interface as ui
from tests.test_recording_retention import RetentionFixture
from tests.test_recording_review import PROFILE


class _ObsPage(QWidget):
    goBack = Signal()


class RetentionUiTest(RetentionFixture):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        assert cls.app.platformName() == 'offscreen'

    def setUp(self):
        super().setUp()
        for key, value in ((cfg.obsFolder, str(self.folder)), (cfg.obsEnabled, True), (cfg.obsAutoRecord, True)):
            self.addCleanup(cfg.set, key, cfg.get(key), save=False)
            cfg.set(key, value, save=False)
        self.view = ui.MediaInterface(obs=_ObsPage())
        self.view.owner = PROFILE
        self.view.resize(900, 620)
        self.addCleanup(self.app.sendPostedEvents, self.view, QEvent.DeferredDelete)
        self.addCleanup(self.view.deleteLater)
        self.addCleanup(self.view.close)
        self.notice = self.enterContext(patch.object(self.view, '_notice'))

    async def drain(self):
        async with asyncio.timeout(10):
            while self.view._jobs:
                await asyncio.gather(*self.view._jobs, return_exceptions=True)
                self.app.processEvents()
        self.app.processEvents()

    def test_dialog_requires_a_fresh_preview_and_can_turn_off(self):
        async def check():
            self.video('in library')
            self.view.show()
            await self.drain()
            try:
                self.view.catalog.cleanup.click()
                await self.drain()
                dialog = self.view.dialog
                self.assertIsInstance(dialog, ui.RetentionDialog)
                self.assertFalse(dialog.save.isEnabled())
                self.assertEqual(dialog.size.value(), DEFAULT_GIB)
                dialog.preview.click()
                await self.drain()
                self.assertTrue(dialog.save.isEnabled())
                self.assertIn('1 indexed videos', dialog.status.text())
                self.assertEqual(self.library.limit(PROFILE), 0)
                dialog.size.setValue(2)
                self.assertFalse(dialog.save.isEnabled())
                dialog.preview.click()
                await self.drain()
                dialog.save.click()
                await self.drain()
                self.assertIsNone(self.view.dialog)
                self.assertEqual(self.library.limit(PROFILE), 2 * GIB)
                self.move.assert_not_called()
                self.view.catalog.cleanup.click()
                await self.drain()
                dialog = self.view.dialog
                self.assertTrue(dialog.disable.isVisible())
                dialog.disable.click()
                await self.drain()
                self.assertIsNone(self.view.dialog)
                self.assertEqual(self.library.limit(PROFILE), 0)
            finally:
                await self.view.aclose()

        asyncio.run(check())

    def test_watched_or_shared_file_blocks_cleanup_and_unopened_library_can_clean(self):
        async def check():
            old = self.video('older')
            new = self.video('next stop')
            self.assertIsNone(self.view.catalog)
            self.enable(12)
            request = self.trigger(new)
            try:
                self.view.player = SimpleNamespace(review=object())
                signalBus.recordingRetentionRequested.emit(request)
                await self.drain()
                self.move.assert_not_called()
                self.view.player = None
                signalBus.recordingRetentionRequested.emit(request)
                await self.drain()
                self.move.assert_called_once()
                self.assertEqual(self.moves, [old.path])
                self.assertEqual(self.recovery_folders(), ())
                self.assertTrue(new.path.exists())
                self.assertFalse(self.view._busy)
                self.notice.assert_called_once()
                self.assertIn('Moved 1 videos', self.notice.call_args.args[0])
            finally:
                await self.view.aclose()

        asyncio.run(check())

    def test_save_cannot_hide_a_pending_commit_and_profile_change_invalidates_it(self):
        async def check():
            self.view.show()
            await self.drain()
            self.view.catalog.cleanup.click()
            await self.drain()
            dialog = self.view.dialog
            dialog.preview.click()
            await self.drain()
            entered, release = Event(), Event()
            configure = ui.RetentionLibrary.configure

            def hold(library, *args, **kwargs):
                entered.set()
                if not release.wait(5):
                    raise TimeoutError
                return configure(library, *args, **kwargs)

            try:
                with patch.object(ui.RetentionLibrary, 'configure', hold):
                    dialog.save.click()
                    self.assertTrue(await asyncio.to_thread(entered.wait, 4))
                    self.assertFalse(dialog.closeButton.isEnabled())
                    self.assertFalse(dialog.size.isEnabled())
                    dialog.reject()
                    self.assertIs(self.view.dialog, dialog)
                    self.view._ownerChanged(None)
                    release.set()
                    await self.drain()
                    self.assertIsNone(self.view.dialog)
                    self.assertEqual(self.library.limit(PROFILE), 0)
            finally:
                release.set()
                await self.view.aclose()

        asyncio.run(check())

    def test_wrong_profile_folder_or_disabled_automation_do_not_start_cleanup(self):
        async def check():
            old = self.video('older')
            request = self.trigger(self.video('finished'))
            self.enable(12)
            try:
                with patch.object(self.view, 'owner', object()):
                    signalBus.recordingRetentionRequested.emit(request)
                    await self.drain()
                cfg.set(cfg.obsFolder, str(self.folder.parent), save=False)
                signalBus.recordingRetentionRequested.emit(request)
                await self.drain()
                cfg.set(cfg.obsFolder, str(self.folder), save=False)
                cfg.set(cfg.obsAutoRecord, False, save=False)
                signalBus.recordingRetentionRequested.emit(request)
                await self.drain()
                self.move.assert_not_called()
                self.assertTrue(old.path.exists())
            finally:
                await self.view.aclose()

        asyncio.run(check())
