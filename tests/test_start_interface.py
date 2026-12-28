"""Real landing-page controls, isolated settings and a fake process boundary."""
import asyncio
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from app.common.config import cfg
from app.view import main_window as main
from app.view import setting_interface as settings
from app.view import start_interface as start


class StartInterfaceTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise RuntimeError("run with QT_QPA_PLATFORM=offscreen")

    def setUp(self):
        self.enterContext(patch.object(cfg, "save"))
        self.addCleanup(cfg.set, cfg.lolFolder, cfg.get(cfg.lolFolder), save=False)
        self.addCleanup(cfg.set, cfg.enableStartLolWithApp, cfg.get(cfg.enableStartLolWithApp), save=False)
        cfg.set(cfg.lolFolder, [], save=False)
        self.launch = self.enterContext(patch.object(start, "launch_client", return_value="riot"))
        self.bar = self.enterContext(patch.object(start, "InfoBar"))
        self.logger = self.enterContext(patch.object(start, "logger"))
        self.page = start.StartInterface()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)

    async def test_first_folder_from_settings_is_immediately_used_on_click(self):
        choose = settings.SettingInterface._SettingInterface__onLolFolderCardClicked
        with patch.object(settings.QFileDialog, "getExistingDirectory", side_effect=["", "D:/LoL & Co"]):
            choose(self.page)
            self.assertEqual(cfg.get(cfg.lolFolder), [])
            choose(self.page)
        self.assertEqual(self.page.pathComboBox.currentText(), "D:/LoL & Co")
        self.assertEqual(self.page.pathComboBox.text(), "D:/LoL && Co")
        cfg.set(cfg.lolFolder, ["D:/LoL & Co", "E:/英雄联盟"], save=False)
        self.page.pathComboBox.setCurrentIndex(1)
        cfg.set(cfg.lolFolder, ["D:/LoL & Co", "E:/英雄联盟", "F:/LoL"], save=False)
        done = asyncio.Event()
        self.bar.info.side_effect = lambda **kwargs: done.set()
        self.page.pushButton.click()
        await asyncio.wait_for(done.wait(), 20)
        self.launch.assert_called_once_with("E:/英雄联盟")
        self.assertIn("Play", self.bar.info.call_args.kwargs["content"])
        self.bar.success.assert_not_called()
        self.assertTrue(self.page.loading)
        self.assertFalse(self.page.pushButton.isEnabled())
        await self.page.startClient()
        self.launch.assert_called_once()
        self.page.pathComboBox.setCurrentIndex(0)
        self.assertTrue(self.page.pushButton.isEnabled())
        self.page.pathComboBox.setCurrentIndex(1)
        self.assertFalse(self.page.pushButton.isEnabled())
        self.page._retryTimer.stop()
        self.page._retryTimer.timeout.emit()
        self.assertTrue(self.page.pushButton.isEnabled())

    async def test_connection_clears_retry_delay(self):
        await self.page.startClient()
        self.assertTrue(self.page._retryTimer.isActive())
        with patch.object(start, "connector"):
            self.page.hideLoadingPage()
        self.assertFalse(self.page._retryTimer.isActive())
        self.assertTrue(self.page.pushButton.isEnabled())
        self.page.showLoadingPage()
        await self.page.startClient()
        self.assertEqual(self.launch.call_count, 2)

    async def test_slow_dispatch_does_not_block_or_duplicate_and_connection_wins(self):
        loop = asyncio.get_running_loop()
        started, finish = asyncio.Event(), threading.Event()
        worker = []

        def slow(folder):
            worker.append(threading.get_ident())
            loop.call_soon_threadsafe(started.set)
            finish.wait(30)
            return "league"

        self.launch.side_effect = slow
        task = self.page.startClient()
        try:
            await asyncio.wait_for(started.wait(), 20)
            self.assertNotEqual(worker, [threading.get_ident()])
            self.assertFalse(self.page.pushButton.isEnabled())
            await self.page.startClient()
            self.launch.assert_called_once()
            with patch.object(start, "connector"):
                self.page.hideLoadingPage()
        finally:
            finish.set()
            await task
        self.assertTrue(self.page.pushButton.isEnabled())
        self.assertFalse(self.page.loading)
        self.bar.info.assert_not_called()
        await self.page.startClient()
        self.launch.assert_called_once()

    async def test_invalid_folder_and_os_errors_are_visible_and_retryable(self):
        self.launch.side_effect = [None, PermissionError("private-folder"), subprocess.TimeoutExpired("open", 15)]
        for title in ("Invalid path", "Could not start the League client", "Could not start the League client"):
            self.bar.reset_mock()
            await self.page.startClient()
            self.bar.error.assert_called_once()
            self.assertEqual(self.bar.error.call_args.kwargs["title"], title)
            self.assertIs(self.bar.error.call_args.kwargs["parent"], self.page.window())
            self.bar.success.assert_not_called()
            self.bar.info.assert_not_called()
            self.assertTrue(self.page.pushButton.isEnabled())
        self.assertIn("PermissionError", str(self.logger.error.call_args_list))
        self.assertNotIn("private-folder", str(self.logger.mock_calls))

    def test_avatar_and_startup_share_button_action_only_when_disconnected(self):
        window = SimpleNamespace(isClientProcessRunning=False, startInterface=Mock(),
                                 processListener=SimpleNamespace(runningPid=0),
                                 _MainWindow__syncUpdaterGameStatus=Mock())
        absent = main.MainWindow._MainWindow__onLolClientAbsent
        cfg.set(cfg.enableStartLolWithApp, False, save=False)
        absent(window)
        cfg.set(cfg.enableStartLolWithApp, True, save=False)
        window.processListener.runningPid = 42
        absent(window)
        window.processListener.runningPid = 0
        window.isClientProcessRunning = True
        absent(window)
        window.startInterface.startClient.assert_not_called()
        window.isClientProcessRunning = False
        absent(window)
        window.startInterface.startClient.assert_called_once_with()
        window.startInterface.startClient.reset_mock()
        main.MainWindow._MainWindow__onAvatarWidgetClicked(window)
        window.startInterface.startClient.assert_called_once_with()

    def test_empty_config_discovery_and_learned_path_only_replace_a_real_tcls_sibling(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "LeagueClient parent"
        game = root / "LeagueClient"
        game.mkdir(parents=True)
        window = main.MainWindow
        with (patch.object(main.platform, "IS_WINDOWS", True), patch.object(main.platform, "IS_MACOS", False),
              patch.object(main, "getLoLPathByRegistry", return_value=str(root / "removed" / "TCLS")),
              patch.object(main, "find_riot_league", return_value=game.as_posix())):
            window._MainWindow__initConfig(None)
            self.assertEqual(self.page.pathComboBox.currentText(), game.as_posix())
            window._MainWindow__setLolInstallFolder(None, str(game))
            self.assertEqual(cfg.get(cfg.lolFolder), [game.as_posix()])
            (root / "TCLS").mkdir()
            (root / "TCLS" / "Client.exe").touch()
            window._MainWindow__setLolInstallFolder(None, str(game))
            self.assertEqual(cfg.get(cfg.lolFolder), [game.as_posix(), (root / "TCLS").as_posix()])
            with patch.object(main, "getLoLPathByRegistry", return_value=str(root / "TCLS")):
                window._MainWindow__initConfig(None)
                self.assertEqual(cfg.get(cfg.lolFolder)[0], game.as_posix())
                cfg.set(cfg.lolFolder, [], save=False)
                window._MainWindow__initConfig(None)
                self.assertEqual(cfg.get(cfg.lolFolder), [str(root / "TCLS")])
