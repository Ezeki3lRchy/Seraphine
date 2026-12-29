"""One manual OBS launch action for the sidebar, tray and OBS settings."""
import asyncio
from pathlib import Path
import subprocess

import psutil
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFileDialog, QSystemTrayIcon
from shiboken6 import isValid

from app.common import obs_install, obs_launch, platform
from app.common.config import cfg
from app.common.logger import logger
from app.common.qfluentwidgets import Action, FluentIcon, InfoBar, InfoBarPosition


class ObsLauncher(Action):
    def __init__(self, window):
        super().__init__(FluentIcon.VIDEO, self.tr("Start OBS"), window)
        self._window = window
        self._task = None
        self._picker = None
        self._closed = False
        # Dispatch can finish before the new process is visible to the next click.
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(4000)
        self._delay.timeout.connect(lambda: self.setEnabled(True))
        self.triggered.connect(self._start)

    def _start(self):
        if self.isEnabled() and not self._closed:
            self.setEnabled(False)
            self._task = asyncio.create_task(self._run(cfg.get(cfg.obsExecutable)))

    def choose(self):
        """Choose another Windows installation without starting it."""
        if self.isEnabled() and not self._closed:
            self._pick(start=False)

    def _pick(self, *, start):
        self.setEnabled(False)
        if not self._window.isVisible() or self._window.isMinimized():
            self._window.show()
        title = self.tr("Select obs64.exe to start OBS") if start else self.tr("Choose the OBS program")
        dialog = QFileDialog(self._window, title)
        dialog.setFileMode(QFileDialog.ExistingFile)
        dialog.setNameFilter("OBS Studio (obs64.exe obs32.exe)")
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.finished.connect(lambda result: self._picked(dialog, result, start))
        self._picker = dialog
        dialog.open()

    def _picked(self, dialog, result, start):
        self._picker = None
        if self._closed:
            return
        if result != QFileDialog.Accepted:
            self.setEnabled(True)
            return
        path = str(Path(dialog.selectedFiles()[0]))
        self._task = asyncio.create_task(self._run(path, picked=True, start=start))

    async def _run(self, path, *, picked=False, start=True):
        try:
            if picked and await asyncio.to_thread(obs_install.resolve_windows_obs, path) is None:
                result = 'missing'
            elif start:
                result = await asyncio.to_thread(obs_launch.launch_obs, path)
            else:
                result = 'selected'
            if not isValid(self) or self._closed:
                return
            if result == 'missing':
                if platform.IS_WINDOWS and not picked:
                    self._pick(start=True)
                elif platform.IS_WINDOWS:
                    self._notice(self.tr("Choose obs64.exe or obs32.exe from a local OBS installation."), error=True)
                else:
                    self._notice(self.tr("OBS Studio was not found. Check that it is installed."), error=True)
                return
            if result == 'started':
                self._delay.start()
            if picked:
                previous = cfg.get(cfg.obsExecutable)
                cfg.set(cfg.obsExecutable, path, save=False)
                try:
                    cfg.save()
                except OSError:
                    cfg.set(cfg.obsExecutable, previous, save=False)
                    self._notice(self.tr("Could not save the OBS program location."), error=True)
                    return
            if result == 'selected':
                self._notice(self.tr("OBS program location saved."))
            elif result == 'running':
                self._notice(self.tr("OBS is already running. Check its system tray icon."))
        except (OSError, ValueError, subprocess.SubprocessError, psutil.Error) as exc:
            logger.warning(f"OBS launch: {type(exc).__name__}", "OBS")
            if isValid(self) and not self._closed:
                self._notice(self.tr("Could not start OBS Studio. Check the installation and try again."), error=True)
        finally:
            self._task = None
            if isValid(self) and not self._closed and self._picker is None and not self._delay.isActive():
                self.setEnabled(True)

    def _notice(self, text, *, error=False):
        window = self._window
        if not window.isVisible() or window.isMinimized():
            icon = QSystemTrayIcon.Warning if error else QSystemTrayIcon.Information
            window.trayIcon.showMessage("OBS Studio", text, icon, 5000)
            return
        show = InfoBar.warning if error else InfoBar.info
        show("OBS Studio", text, orient=Qt.Vertical, position=InfoBarPosition.BOTTOM_RIGHT,
             duration=5000, parent=window)

    def stop(self):
        self._closed = True
        self._delay.stop()
        if self._picker is not None:
            self._picker.reject()
        if self._task is not None:
            self._task.cancel()
