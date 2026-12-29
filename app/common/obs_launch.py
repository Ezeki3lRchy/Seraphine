"""Open OBS on request, independently of the recording service. Run off the GUI thread."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import psutil
from PySide6.QtCore import QProcess, QProcessEnvironment

from app.common import obs_install, platform


def obs_processes():
    """The OBS application, excluding its browser, crash reporter and encoding helpers."""
    names = {'obs64.exe', 'obs32.exe', 'obs.exe', 'obs'}
    return (p for p in psutil.process_iter(['name']) if (p.info['name'] or '').casefold() in names)


def obs_running():
    return any(obs_processes())


def _external_environment(bundle):
    """OBS ships its own Qt. Keep Seraphine's libraries and plugins out of the child."""
    env = QProcessEnvironment.systemEnvironment()
    for key in ('PATH', 'QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH', 'QML2_IMPORT_PATH', 'QML_IMPORT_PATH'):
        if env.contains(key):
            entries = [part for part in env.value(key).split(os.pathsep)
                       if part and not Path(part).is_relative_to(bundle)]
            if entries:
                env.insert(key, os.pathsep.join(entries))
            else:
                env.remove(key)
    return env


def launch_obs(preferred=''):
    """Return started, shown, running or missing. No connection or recording is requested."""
    if platform.IS_MACOS:
        # Launch Services also activates an existing instance, including a hidden one.
        subprocess.run(['/usr/bin/open', '-b', 'com.obsproject.obs-studio'], check=True,
                       timeout=15, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return 'started'
    pids = {p.pid for p in obs_processes()}
    if pids:
        windows = platform.windows_of(pids)
        if windows:
            platform.bring_to_front(windows[0])
            return 'shown'
        return 'running'

    steam = False
    if platform.IS_WINDOWS:
        location = preferred or obs_install.find_windows_obs()
        exe = obs_install.resolve_windows_obs(location)
        if exe is not None:
            steam = obs_install.is_steam_install(Path(location)) or obs_install.is_steam_install(exe)
    else:
        program = shutil.which('obs')
        exe = Path(program) if program else None
    if exe is None or not exe.is_absolute():
        return 'missing'

    process = QProcess()
    process.setProgram(str(exe))
    process.setWorkingDirectory(str(exe.parent))
    if steam:
        # As in the Steam shortcut, updates are managed by Steam.
        process.setArguments(['--disable-updater', '--steam'])
    if getattr(sys, '_MEIPASS', None):
        process.setProcessEnvironment(_external_environment(Path(sys._MEIPASS)))
    if not platform.start_detached(process):
        raise OSError("OBS did not start")
    return 'started'
