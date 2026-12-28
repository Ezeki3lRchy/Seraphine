"""Exercise real offscreen controls and isolated review data, with no OS trash access."""
import asyncio
from dataclasses import replace
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from app.common.config import cfg
from app.common.signals import signalBus
from app.lol import recording_library as lib, recording_review as review
from app.view import media_interface as ui, review_catalog
from tests.test_recording_review import MATCH, PROFILE, track


class DeletionTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        assert cls.app.platformName() == 'offscreen'

    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / 'Videos'
        self.folder.mkdir()
        self.enterContext(patch.object(lib, 'config_dir', return_value=str(self.root)))
        self.enterContext(patch.object(ui.connector, 'server', PROFILE.server))
        self.enterContext(patch.object(review, 'QFile')).supportsMoveToTrash.return_value = True
        self.trash = self.enterContext(patch.object(review, '_trash_original'))
        self.infos = self.enterContext(patch.object(ui, 'InfoBar'))
        self.addCleanup(cfg.set, cfg.obsFolder, cfg.get(cfg.obsFolder), save=False)
        cfg.set(cfg.obsFolder, str(self.folder), save=False)
        self.db = review.ReviewLibrary(self.folder)
        self.view = ui.MediaInterface()
        self.view.resize(820, 620)
        self.opened = self.enterContext(patch.object(self.view, 'openItem'))
        self.addCleanup(self.app.sendPostedEvents, self.view, QEvent.DeferredDelete)
        self.addCleanup(self.view.deleteLater)
        self.addCleanup(self.view.close)
        self.addAsyncCleanup(self.view.aclose)
        signalBus.recordingOwnerChanged.emit({'puuid': 'reviewer'})
        self.changed = []
        connection = signalBus.recordingLinksChanged.connect(self.changed.append)
        self.addCleanup(signalBus.recordingLinksChanged.disconnect, connection)

    def add(self, name='A & B.mkv', matches=(MATCH,)):
        path = self.folder / name
        path.write_bytes(b'synthetic video')
        now = time.time()
        tracks = tuple(track(match, i * 30000) for i, match in enumerate(matches))
        recording = lib.Recording(path, now - 100, now, matches, False, False, tracks=tracks)
        self.assertEqual(self.db.remember(recording, False), 'linked')
        return next(item for item in self.db.items(PROFILE) if item.clip.path == path)

    async def drain(self):
        async with asyncio.timeout(20):
            while self.view._jobs:
                await asyncio.gather(*self.view._jobs, return_exceptions=True)
                self.app.processEvents()
        self.app.processEvents()

    async def show(self):
        self.view.show()
        await self.drain()
        return self.view.catalog

    def button(self):
        rows = self.view.catalog.list
        return rows.itemWidget(rows.item(0)).findChild(QPushButton)

    async def prompt(self):
        QTest.mouseClick(self.button(), Qt.LeftButton)
        await self.drain()
        self.assertIsInstance(self.view.dialog, ui.RemovalDialog)
        self.opened.assert_not_called()
        return self.view.dialog

    async def test_keyboard_and_mouse_cancel_do_not_open_or_delete(self):
        item = self.add()
        c = await self.show()
        rows = c.list
        rows.setCurrentRow(0)
        self.assertIn(item.clip.path.stem, self.button().accessibleName())
        dialog = await self.prompt()
        self.assertEqual(dialog.path.toPlainText(), str(item.clip.path))
        self.assertTrue(dialog.path.isReadOnly())
        self.assertFalse(dialog.trash.isChecked())
        self.assertIn('Recycle Bin' if sys.platform == 'win32' else 'Trash', dialog.trash.text())
        self.assertIs(dialog.focusWidget(), dialog.cancel)
        self.assertTrue(dialog.cancel.isDefault())
        self.assertIn('permanently', dialog.accessibleDescription())
        dialog.cancel.click()
        QTest.keyClick(self.button(), Qt.Key_Return)
        await self.drain()
        dialog = self.view.dialog
        dialog.delete.setFocus()
        QTest.keyClick(dialog.delete, Qt.Key_Return)
        self.assertIsNone(self.view.dialog)
        QTest.keyClick(rows, Qt.Key_Delete)
        await self.drain()
        dialog = self.view.dialog
        dialog.trash.click()
        QTest.keyClick(dialog.trash, Qt.Key_Escape)
        await self.drain()
        self.assertIsNone(self.view.dialog)
        self.opened.assert_not_called()
        self.trash.assert_not_called()
        self.assertEqual(self.db.items(PROFILE), (item,))
        self.assertEqual(self.changed, [])
        # Click the row outside the button. The ordinary open action still works.
        QTest.mouseClick(rows.itemWidget(rows.item(0)), Qt.LeftButton, pos=QPoint(70, 25))
        self.opened.assert_called_once_with(item)

    async def test_delete_key_uses_focused_button_and_tabs_scroll_it_into_view(self):
        for i in range(8):
            self.add(f'video-{i}.mkv')
        c = await self.show()
        rows = c.list
        rows.setCurrentRow(0)
        self.button().setFocus()
        for index in range(1, len(c.entries)):
            QTest.keyClick(self.app.focusWidget(), Qt.Key_Tab)
            self.app.processEvents()
            button = rows.itemWidget(rows.item(index)).findChild(QPushButton)
            self.assertIs(self.app.focusWidget(), button)
            self.assertTrue(rows.viewport().rect().contains(button.mapTo(rows.viewport(), button.rect().center())))
        QTest.keyClick(button, Qt.Key_Delete)
        await self.drain()
        self.assertEqual(self.view.dialog.path.toPlainText(), str(c.entries[-1].clip.path))
        self.view.dialog.reject()
        self.opened.assert_not_called()
        self.assertFalse(self.changed)

    async def test_default_removes_every_link_but_keeps_video_search_and_other_recording(self):
        matches = (MATCH, replace(MATCH, game_id=122))
        item = self.add(matches=matches)
        other = self.add('other.mkv', (replace(MATCH, game_id=123),))
        c = await self.show()
        c.match = MATCH
        c.search.setText(item.clip.path.stem)
        c.refresh()
        await self.drain()
        self.assertEqual(len(c.entries), 1)
        dialog = await self.prompt()
        self.assertTrue(any('2 linked games' in label.text() for label in dialog.findChildren(QLabel)))
        QTest.keyClick(dialog.delete, Qt.Key_Space)
        await self.drain()
        self.assertEqual(self.changed, list(matches))
        self.assertEqual(self.db.items(PROFILE), (other,))
        self.assertEqual(item.clip.path.read_bytes(), b'synthetic video')
        self.trash.assert_not_called()
        self.assertEqual((c.match, c.search.text(), c.entries), (MATCH, item.clip.path.stem, ()))
        self.assertTrue(c.empty.isVisible())
        self.infos.success.assert_called_once()

    async def test_missing_local_video_clears_last_source_without_attempting_trash(self):
        path = self.folder / 'offline.mp4'
        path.write_bytes(b'synthetic video')
        item = self.db.add_local(path)
        path.rename(self.root / 'moved.mp4')
        c = await self.show()
        dialog = await self.prompt()
        self.assertFalse(dialog.trash.isEnabled())
        dialog.trash.setChecked(True)  # Even a forced check cannot override an unavailable original.
        dialog.delete.click()
        await self.drain()
        self.trash.assert_not_called()
        self.assertEqual(self.changed, [item.match])
        self.assertFalse(self.db.profiles())
        self.assertFalse(c.profiles)
        self.assertIsNone(c.profile)
        self.assertFalse(c.backup.isEnabled())
        self.assertFalse(c.source.isVisible())
        self.assertTrue(c.pick.isVisible())

    async def test_opt_in_is_single_use_and_failed_reload_does_not_leave_deleted_rows(self):
        item = self.add()
        c = await self.show()
        dialog = await self.prompt()
        self.assertTrue(dialog.trash.isEnabled())
        self.trash.side_effect = lambda folder, clip: clip.path.rename(self.root / 'simulated-trash')
        dialog.trash.click()
        with patch.object(review.ReviewLibrary, 'profiles', side_effect=PermissionError()):
            dialog.delete.click()
            self.assertFalse(c.isEnabled())
            dialog.finished.emit(ui.RemovalDialog.Accepted)
            c.deleteItem.emit(item)
            await self.drain()
        self.trash.assert_called_once_with(self.folder, item.clip)
        self.assertFalse(item.clip.path.exists())
        self.assertEqual(self.changed, [item.match])
        self.assertTrue(c.isEnabled())
        self.assertFalse(c.entries)
        self.assertFalse(c.list.count())
        self.assertTrue(self.view._dirty)
        self.infos.success.assert_called_once()
        self.infos.warning.assert_called_once()

    async def test_stale_dialog_and_metadata_change_are_rejected(self):
        item = self.add()
        c = await self.show()
        dialog = await self.prompt()
        dialog.trash.click()
        self.db.change(item, None, review.Note(1000, 'new'))
        dialog.delete.click()
        await self.drain()
        self.assertEqual(c.entries[0].notes, 1)
        self.assertIn('changed', self.infos.warning.call_args.args[1])
        dialog = await self.prompt()
        self.view._reset(self.root)
        self.assertIsNone(self.view.dialog)
        dialog.finished.emit(ui.RemovalDialog.Accepted)
        await self.drain()
        self.assertEqual(self.changed, [])
        self.trash.assert_not_called()
        self.assertEqual(len(self.db.items(PROFILE)), 1)

    async def test_no_retry_and_distinct_error_notices(self):
        self.add()
        c = await self.show()
        for error, text in ((sqlite3.OperationalError('database is locked'), 'Could not delete'),
                            (review.TrashError(), 'entry was kept'),
                            (review.RemovalCommitError(), 'could not be updated')):
            with self.subTest(error=type(error).__name__):
                dialog = await self.prompt()
                dialog.trash.click()
                with patch.object(review.ReviewLibrary, 'remove_recording', side_effect=error) as operation:
                    dialog.delete.click()
                    await self.drain()
                operation.assert_called_once()
                self.assertIn(text, self.infos.warning.call_args.args[1])
                self.assertTrue(c.isEnabled())
                self.assertEqual(len(c.entries), 1)
                self.assertEqual(self.changed, [MATCH] if isinstance(error, review.RemovalCommitError) else [])
        self.infos.success.assert_not_called()

    async def test_selection_must_survive_prepare_and_confirmation(self):
        item = self.add()
        c = await self.show()
        with patch.object(review.ReviewLibrary, 'prepare_removal', side_effect=ValueError()):
            self.button().click()
            await self.drain()
        self.assertIsNone(self.view.dialog)
        self.assertIn('Could not verify', self.infos.warning.call_args.args[1])
        dialog = await self.prompt()
        self.view.hide()
        self.assertIsNone(self.view.dialog)
        dialog.finished.emit(ui.RemovalDialog.Accepted)
        self.view.show()
        await self.drain()
        dialog = await self.prompt()
        c.search.setText('changing filter')
        dialog.delete.click()
        c.refresh()
        await self.drain()
        self.assertIsNone(self.view.dialog)
        self.assertEqual(self.db.items(PROFILE), (item,))
        self.assertFalse(self.changed)

    async def test_account_reset_during_commit_still_notifies_links_and_refreshes_new_owner(self):
        item = self.add()
        c = await self.show()
        dialog = await self.prompt()
        started, resume = threading.Event(), threading.Event()
        remove = review.ReviewLibrary.remove_recording

        def wait_then_remove(library, *args, **kwargs):
            started.set()
            if not resume.wait(5):
                raise TimeoutError()
            return remove(library, *args, **kwargs)

        with patch.object(review.ReviewLibrary, 'remove_recording', wait_then_remove):
            dialog.delete.click()
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                signalBus.recordingOwnerChanged.emit({'puuid': 'other'})
                self.assertFalse(c.isEnabled())
            finally:
                resume.set()
            await self.drain()
        self.assertEqual(self.changed, [item.match])
        self.assertTrue(c.isEnabled())
        self.assertFalse(c.entries)
        self.assertFalse(c.profiles)
        self.infos.success.assert_not_called()

    async def test_last_item_on_filtered_page_returns_to_preceding_page(self):
        self.add('same-1.mkv')
        self.add('same-2.mkv')
        for module in (review, review_catalog, ui):
            self.enterContext(patch.object(module, 'PAGE_SIZE', 1))
        c = await self.show()
        c.search.setText('same')
        c.refresh()
        await self.drain()
        first = c.entries[0]
        c.next.click()
        await self.drain()
        self.assertEqual(c.offset, 1)
        dialog = await self.prompt()
        dialog.delete.click()
        await self.drain()
        self.assertEqual((c.offset, c.search.text(), c.entries), (0, 'same', (first,)))
        self.assertFalse(c.prev.isVisible())
        self.assertFalse(c.next.isVisible())

    async def test_no_recording_action_on_moments_or_patterns(self):
        item = self.add()
        self.db.change(item, None, review.Note(1000, 'vision', end_ms=2500, mistake=True, favorite=True))
        c = await self.show()
        for key in ('clips', 'favorites', 'patterns'):
            c.tabs.setCurrentItem(key)
            await self.drain()
            self.assertEqual(c.list.count(), 1)
            self.assertIsNone(c.list.itemWidget(c.list.item(0)))
            c.list.setCurrentRow(0)
            QTest.keyClick(c.list, Qt.Key_Delete)
            c.deleteItem.emit(item)
            await self.drain()
            self.assertIsNone(self.view.dialog)
