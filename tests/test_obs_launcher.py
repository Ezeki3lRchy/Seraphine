"""Manual OBS launch from the app, isolated from real installations and recording settings."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QFileDialog, QWidget

from app.common.config import cfg
from app.common.signals import signalBus
from app.view import obs_launcher as ui
from app.view.obs_settings import ObsPage
from tests.layout_case import LayoutTestCase


class ObsLauncherTests(LayoutTestCase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.exe = self.root / 'OBS Studio & 录像' / 'obs64.exe'
        self.exe.parent.mkdir()
        self.exe.touch()
        self.config = self.root / 'config.json'
        self.enterContext(patch.object(cfg, 'file', self.config))
        for item in (cfg.obsExecutable, cfg.obsEnabled, cfg.obsAutoRecord, cfg.obsFolder):
            self.addCleanup(cfg.set, item, cfg.get(item), save=False)
            cfg.set(item, item.defaultValue, save=False)
        self.enterContext(patch.object(ui.platform, 'IS_WINDOWS', True))
        self.enterContext(patch.object(ui.platform, 'is_local_drive', return_value=True))
        self.launch = self.enterContext(patch.object(ui.obs_launch, 'launch_obs', return_value='started'))
        self.info = self.enterContext(patch.object(ui, 'InfoBar'))
        self.connect = Mock()
        signalBus.obsSettingsChanged.connect(self.connect)
        self.addCleanup(signalBus.obsSettingsChanged.disconnect, self.connect)
        self.window = QWidget()
        self.window.trayIcon = Mock()
        self.show(self.window)
        self.action = ui.ObsLauncher(self.window)
        self.addCleanup(self.action.stop)

    def finish_picker(self, selected=None):
        picker = self.action._picker
        self.assertIsNotNone(picker)
        self.assertEqual(picker.fileMode(), QFileDialog.ExistingFile)
        self.assertIn('obs64.exe', picker.nameFilters()[0])
        if selected is None:
            picker.reject()
        else:
            picker.selectFile(str(selected))
            picker.accept()
        self.app.sendPostedEvents(picker, QEvent.DeferredDelete)
        self.assertIsNone(self.action._picker)

    async def test_repeated_clicks_wait_for_the_worker_and_then_for_process_startup(self):
        started, resume = threading.Event(), threading.Event()
        thread = threading.get_ident()

        def slow(path):
            self.assertNotEqual(threading.get_ident(), thread)
            started.set()
            self.assertTrue(resume.wait(5))
            return 'started'

        self.launch.side_effect = slow
        self.action.trigger()
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            self.action.trigger()
            self.assertFalse(self.action.isEnabled())
        finally:
            resume.set()
        await self.action._task
        self.action.trigger()
        self.launch.assert_called_once_with('')
        self.assertTrue(self.action._delay.isActive())
        self.assertFalse(self.action.isEnabled())
        self.action._delay.stop()
        self.action._delay.timeout.emit()
        self.assertTrue(self.action.isEnabled())
        self.assertFalse(self.config.exists())
        self.connect.assert_not_called()

    async def test_missing_install_asks_once_then_launches_and_keeps_only_the_selected_program(self):
        self.window.hide()
        self.launch.side_effect = ['missing', 'started']
        self.action.trigger()
        await self.action._task
        self.assertTrue(self.window.isVisible())
        dialog = self.action._picker
        self.action.trigger()
        self.assertIs(self.action._picker, dialog)
        self.finish_picker(self.exe)
        await self.action._task
        self.assertEqual([c.args[0] for c in self.launch.call_args_list], ['', str(self.exe)])
        saved = json.loads(self.config.read_text(encoding='utf-8'))['OBS']
        self.assertEqual(saved['Executable'], str(self.exe))
        self.assertFalse(saved['Enabled'] or saved['AutoRecord'])
        self.assertEqual(saved['Folder'], '')
        self.connect.assert_not_called()

    async def test_cancel_is_not_a_launch_and_settings_can_change_the_program_without_starting_it(self):
        self.action.choose()
        self.finish_picker()
        self.assertTrue(self.action.isEnabled())
        self.assertFalse(self.config.exists())
        self.action.choose()
        self.finish_picker(self.exe)
        await self.action._task
        self.launch.assert_not_called()
        self.assertTrue(self.action.isEnabled())
        self.action.trigger()
        await self.action._task
        self.launch.assert_called_once_with(str(self.exe))

    async def test_unavailable_program_and_save_failure_keep_the_previous_choice(self):
        cfg.set(cfg.obsExecutable, 'previous', save=False)
        with patch.object(ui.obs_install, 'resolve_windows_obs', return_value=None):
            self.action.choose()
            self.finish_picker(self.exe)
            await self.action._task
        self.launch.assert_not_called()
        self.assertEqual(cfg.get(cfg.obsExecutable), 'previous')
        self.assertTrue(self.action.isEnabled())
        with patch.object(cfg, 'save', side_effect=PermissionError()):
            self.action.choose()
            self.finish_picker(self.exe)
            await self.action._task
        self.assertEqual(cfg.get(cfg.obsExecutable), 'previous')
        self.assertEqual(self.info.warning.call_count, 2)
        self.assertTrue(self.action.isEnabled())

    async def test_running_in_the_tray_or_failure_notifies_without_opening_the_main_window(self):
        self.window.hide()
        self.launch.side_effect = ['running', PermissionError('private path'), 'shown']
        for _ in range(3):
            self.action.trigger()
            await self.action._task
            self.assertTrue(self.action.isEnabled())
            self.assertFalse(self.window.isVisible())
        self.assertEqual(self.window.trayIcon.showMessage.call_count, 2)
        self.assertNotIn('private path', str(self.window.trayIcon.mock_calls))
        self.connect.assert_not_called()

    async def test_shutdown_rejects_an_open_file_picker_without_launching(self):
        self.action.choose()
        self.action.stop()
        self.app.processEvents()
        self.assertIsNone(self.action._picker)
        self.launch.assert_not_called()

    async def test_obs_page_controls_share_one_action_in_all_languages(self):
        for lang in ('en_US', 'zh_CN', 'ja_JP', 'ko_KR', 'fr_FR'):
            with self.subTest(language=lang), self.translated(lang):
                action = ui.ObsLauncher(self.window)
                self.addCleanup(action.stop)
                page = ObsPage(action)
                self.show(page, 820)
                self.assertTrue(page.rect().contains(page.start.geometry()))
                self.assertTrue(page.rect().contains(page.chooseProgram.geometry()))
                self.assertFalse(page.start.geometry().intersects(page.chooseProgram.geometry()))
                self.assertEqual(page.start.text(), action.text())
                if lang != 'en_US':
                    self.assertNotEqual(page.start.text(), 'Start OBS')
                    self.assertNotEqual(page.chooseProgram.text(), 'Choose OBS program')
                page.start.click()
                self.assertFalse(page.chooseProgram.isEnabled() or page.start.isEnabled())
                await action._task
                page.close()
        self.assertEqual(self.launch.call_count, 5)
