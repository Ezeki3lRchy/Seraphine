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
from PySide6.QtCore import QEvent, QPoint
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

    def mockSteam(self):
        running = self.enterContext(patch.object(ui.obs_launch, 'obs_running', return_value=False))
        desktop = self.enterContext(patch.object(ui, 'QDesktopServices'))
        desktop.openUrl.return_value = True
        return running, desktop.openUrl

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
        running, openUrl = self.mockSteam()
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
            self.action.viaSteam.trigger()
            self.assertFalse(self.action.isEnabled())
            self.assertFalse(self.action.viaSteam.isEnabled())
        finally:
            resume.set()
        await self.action._task
        self.action.trigger()
        self.action.viaSteam.trigger()
        self.launch.assert_called_once_with('')
        running.assert_not_called()
        openUrl.assert_not_called()
        self.assertTrue(self.action._delay.isActive())
        self.assertFalse(self.action.isEnabled())
        self.action._delay.stop()
        self.action._delay.timeout.emit()
        self.assertTrue(self.action.isEnabled())
        self.assertTrue(self.action.viaSteam.isEnabled())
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
        running, openUrl = self.mockSteam()
        self.action.choose()
        self.assertFalse(self.action.viaSteam.isEnabled())
        self.action.viaSteam.trigger()
        running.assert_not_called()
        openUrl.assert_not_called()
        self.finish_picker()
        self.assertTrue(self.action.isEnabled())
        self.assertTrue(self.action.viaSteam.isEnabled())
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

    async def test_steam_dispatches_exact_obs_url_on_gui_thread_and_leaves_settings_alone(self):
        running, openUrl = self.mockSteam()
        blocked = AssertionError('Steam opens OBS from its own library')
        self.enterContext(patch.object(ui.obs_install, 'find_windows_obs', side_effect=blocked))
        self.enterContext(patch.object(ui.obs_install, 'resolve_windows_obs', side_effect=blocked))
        started, resume = threading.Event(), threading.Event()
        guiThread = threading.get_ident()
        cfg.set(cfg.obsExecutable, str(self.exe), save=False)
        cfg.set(cfg.obsEnabled, True, save=False)
        cfg.set(cfg.obsAutoRecord, True, save=False)
        cfg.save()
        original = self.config.read_bytes()

        def check():
            self.assertNotEqual(threading.get_ident(), guiThread)
            started.set()
            self.assertTrue(resume.wait(5))
            return False

        def openOnGui(url):
            self.assertEqual(threading.get_ident(), guiThread)
            self.assertEqual(url.toString(), 'steam://run/1905180')
            return True

        running.side_effect = check
        openUrl.side_effect = openOnGui
        self.action.viaSteam.trigger()
        pending = self.action._task
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            self.assertFalse(self.action.isEnabled() or self.action.viaSteam.isEnabled())
            self.action.trigger()
            self.action.viaSteam.trigger()
            self.action.choose()
        finally:
            resume.set()
        await pending
        self.action.trigger()
        self.action.viaSteam.trigger()
        running.assert_called_once_with()
        openUrl.assert_called_once()
        self.launch.assert_not_called()
        self.assertIsNone(self.action._picker)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(cfg.get(cfg.obsExecutable), str(self.exe))
        self.assertTrue(cfg.get(cfg.obsEnabled) and cfg.get(cfg.obsAutoRecord))
        self.connect.assert_not_called()

    async def test_steam_can_open_from_the_tray_without_starting_recording(self):
        running, openUrl = self.mockSteam()
        self.window.hide()
        self.action.viaSteam.trigger()
        await self.action._task
        running.assert_called_once_with()
        openUrl.assert_called_once()
        self.assertEqual(openUrl.call_args.args[0].toString(), 'steam://run/1905180')
        self.assertFalse(self.window.isVisible())
        self.assertFalse(cfg.get(cfg.obsEnabled) or cfg.get(cfg.obsAutoRecord))
        self.connect.assert_not_called()
        self.launch.assert_not_called()
        self.assertFalse(self.config.exists())

    async def test_running_obs_leaves_the_current_session_open_and_explains_how_to_switch(self):
        running, openUrl = self.mockSteam()
        running.return_value = True
        self.action.viaSteam.trigger()
        await self.action._task
        running.assert_called_once_with()
        openUrl.assert_not_called()
        self.info.info.assert_called_once()
        self.assertIn('Steam', self.info.info.call_args.args[1])
        self.info.warning.assert_not_called()
        self.launch.assert_not_called()
        self.assertIsNone(self.action._picker)
        self.assertTrue(self.action.isEnabled() and self.action.viaSteam.isEnabled())
        self.assertFalse(self.config.exists())

    async def test_failed_steam_dispatch_can_be_retried_without_launching_directly(self):
        running, openUrl = self.mockSteam()
        openUrl.return_value = False
        self.action.viaSteam.trigger()
        await self.action._task
        openUrl.assert_called_once()
        self.info.warning.assert_called_once()
        self.assertIn('Steam', self.info.warning.call_args.args[1])
        self.assertTrue(self.action.isEnabled() and self.action.viaSteam.isEnabled())

        running.side_effect = OSError('private process detail')
        self.action.viaSteam.trigger()
        await self.action._task
        openUrl.assert_called_once()
        self.assertEqual(self.info.warning.call_count, 2)
        self.assertNotIn('private process detail', str(self.info.warning.mock_calls))
        self.assertTrue(self.action.isEnabled() and self.action.viaSteam.isEnabled())
        self.launch.assert_not_called()
        self.assertIsNone(self.action._picker)
        self.assertFalse(self.config.exists())
        self.connect.assert_not_called()

    async def test_shutdown_while_checking_for_obs_prevents_steam_dispatch(self):
        running, openUrl = self.mockSteam()
        started, resume = threading.Event(), threading.Event()

        def check():
            started.set()
            self.assertTrue(resume.wait(5))
            return False

        running.side_effect = check
        self.action.viaSteam.trigger()
        pending = self.action._task
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            self.action.stop()
        finally:
            resume.set()
        await asyncio.gather(pending, return_exceptions=True)
        self.action.viaSteam.trigger()
        running.assert_called_once_with()
        openUrl.assert_not_called()
        self.launch.assert_not_called()
        self.assertIsNone(self.action._task)
        self.assertFalse(self.config.exists())

    async def test_obs_page_controls_offer_both_launch_modes_in_all_languages(self):
        running, openUrl = self.mockSteam()
        self.launch.return_value = 'shown'
        for lang in ('en_US', 'zh_CN', 'ja_JP', 'ko_KR', 'fr_FR'):
            with self.subTest(language=lang), self.translated(lang):
                action = ui.ObsLauncher(self.window)
                self.addCleanup(action.stop)
                page = ObsPage(action)
                self.show(page, 820)
                self.assertEqual(page.width(), 820)
                buttons = (page.start, page.startViaSteam, page.chooseProgram)
                geometries = [button.rect().translated(button.mapTo(page, QPoint())) for button in buttons]
                for button in buttons:
                    self.assertTrue(button.isVisible())
                for i, rect in enumerate(geometries):
                    self.assertTrue(page.rect().contains(rect))
                    for other in geometries[i + 1:]:
                        self.assertFalse(rect.intersects(other))
                self.assertEqual(page.start.text(), action.text())
                self.assertEqual(page.startViaSteam.text(), action.viaSteam.text())
                self.assertLessEqual(abs(geometries[0].center().y() - geometries[1].center().y()), 1)
                if lang != 'en_US':
                    self.assertNotEqual(page.start.text(), 'Start OBS')
                    self.assertNotEqual(page.startViaSteam.text(), 'Start OBS via Steam')
                    self.assertNotEqual(page.chooseProgram.text(), 'Choose OBS program')
                page.start.click()
                self.assertFalse(any(button.isEnabled() for button in buttons))
                await action._task
                self.assertTrue(all(button.isEnabled() for button in buttons))
                page.startViaSteam.click()
                self.assertFalse(any(button.isEnabled() for button in buttons))
                await action._task
                page.close()
        self.assertEqual(self.launch.call_count, 5)
        self.assertEqual(running.call_count, 5)
        self.assertEqual(openUrl.call_count, 5)
