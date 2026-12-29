"""Observe the commands that would start or show OBS without launching it."""
import ctypes
import os
from pathlib import Path, PureWindowsPath
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch

from app.common import obs_install, obs_launch, platform


class ObsLaunchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(platform, "IS_WINDOWS", True))
        self.enterContext(patch.object(platform, "IS_MACOS", False))
        self.enterContext(patch.object(platform, "is_local_drive", return_value=True))
        self.enterContext(patch.object(platform, "allow_foreground"))
        self.processes = self.enterContext(patch.object(obs_launch.psutil, "process_iter", return_value=[]))
        self.detect = self.enterContext(patch.object(obs_install, "find_windows_obs", return_value=None))
        self.windows = self.enterContext(patch.object(platform, "windows_of", return_value=[]))
        self.front = self.enterContext(patch.object(platform, "bring_to_front"))
        self.run = self.enterContext(patch.object(subprocess, "run"))
        blocked = AssertionError("Tests must not start any application")
        self.enterContext(patch.object(obs_launch.QProcess, "startDetached", side_effect=blocked))
        self.enterContext(patch.object(obs_launch.QProcess, "start", side_effect=blocked))
        self.enterContext(patch.object(os, "startfile", side_effect=blocked, create=True))
        self.commands = []
        self.start = self.enterContext(patch.object(platform, "start_detached", side_effect=self.capture_command))

    def capture_command(self, process):
        self.commands.append((process.program(), list(process.arguments()), process.workingDirectory()))
        return True

    def executable(self, folder, name="obs64.exe"):
        path = self.root / folder / "bin" / "64bit" / name
        path.parent.mkdir(parents=True)
        path.touch()
        return path

    def check_command(self, executable, arguments):
        self.assertEqual(len(self.commands), 1)
        program, actual_arguments, working_directory = self.commands[0]
        self.assertEqual(Path(program), executable)
        self.assertEqual(actual_arguments, arguments)
        self.assertEqual(Path(working_directory), executable.parent)
        self.run.assert_not_called()

    def test_starts_the_discovered_steam_exe_directly_in_its_own_directory(self):
        exe = self.executable("Game library & 录像/steamapps/common/OBS Studio")
        self.detect.return_value = exe
        self.assertEqual(obs_launch.launch_obs(), "started")
        self.check_command(exe, ["--disable-updater", "--steam"])
        self.detect.assert_called_once_with()

    def test_explicit_standalone_exe_uses_its_own_directory_and_no_arguments(self):
        exe = self.executable("Other OBS & 录像 (100%)")
        self.assertEqual(obs_launch.launch_obs(str(exe)), "started")
        self.check_command(exe, [])
        self.detect.assert_not_called()

    def test_shortcut_path_uses_the_actual_obs_directory_and_steam_flags(self):
        exe = self.executable("Other drive/steamapps/common/OBS Studio")
        alias = self.root / "obs64.exe"
        # Creating a real symlink on Windows can need extra privileges.
        with patch.object(Path, "resolve", return_value=exe):
            self.assertEqual(obs_launch.launch_obs(str(alias)), "started")
        self.check_command(exe, ["--disable-updater", "--steam"])

    def test_steam_library_on_a_junction_keeps_steam_updates(self):
        target = self.executable("Other drive/OBS Studio")
        self.detect.return_value = self.root / "steamapps/common/OBS Studio/bin/64bit/obs64.exe"
        with patch.object(Path, "resolve", return_value=target):
            self.assertEqual(obs_launch.launch_obs(), "started")
        self.check_command(target, ["--disable-updater", "--steam"])

    def test_invalid_configured_exe_never_starts_another_install(self):
        valid = self.executable("OBS Studio")
        self.detect.return_value = valid
        wrong = valid.with_name("different.exe")
        wrong.touch()
        for path in (wrong, f'"{valid}" --startrecording', self.root / "removed/obs64.exe",
                     "steam://run/1905180"):
            with self.subTest(path=path):
                self.assertEqual(obs_launch.launch_obs(str(path)), "missing")
        self.detect.assert_not_called()
        self.start.assert_not_called()
        self.run.assert_not_called()

    def test_no_install_reports_missing(self):
        self.assertEqual(obs_launch.launch_obs(), "missing")
        self.start.assert_not_called()
        self.run.assert_not_called()

    def test_process_creation_failure_reaches_the_caller(self):
        self.detect.return_value = self.executable("OBS Studio")
        self.start.side_effect = lambda process: False
        with self.assertRaises(OSError):
            obs_launch.launch_obs()

    def test_frozen_obs_child_keeps_system_paths_without_the_bundle_plugins(self):
        executable = self.executable("OBS Studio")
        bundle = self.root / "Seraphine" / "_internal"
        other_program = bundle.with_name("_internal-tools") / "bin"
        external_plugin = self.root / "OBS Plugin"
        inherited = {
            "PATH": os.pathsep.join((str(bundle), str(other_program), str(bundle / "Qt" / "bin"))),
            "QT_PLUGIN_PATH": str(bundle / "Qt" / "plugins"),
            "QT_QPA_PLATFORM_PLUGIN_PATH": os.pathsep.join((str(bundle / "Qt" / "platforms"), str(external_plugin))),
        }
        launch_env = {}

        def inspect(process):
            env = process.processEnvironment()
            for name in inherited:
                launch_env[name] = env.value(name) if env.contains(name) else None
            return True

        self.start.side_effect = inspect
        with patch.dict(os.environ, inherited), patch.object(sys, "_MEIPASS", str(bundle), create=True):
            self.assertEqual(obs_launch.launch_obs(str(executable)), "started")
            self.assertEqual({key: os.environ[key] for key in inherited}, inherited)
        self.assertEqual(launch_env, {"PATH": str(other_program), "QT_PLUGIN_PATH": None,
                                      "QT_QPA_PLATFORM_PLUGIN_PATH": str(external_plugin)})

    def test_running_obs_activates_its_window_without_launching_new_instance(self):
        self.processes.return_value = [
            SimpleNamespace(pid=11, info={"name": "Steam.exe"}),
            SimpleNamespace(pid=23, info={"name": "OBS64.EXE"}),
            SimpleNamespace(pid=99, info={"name": None}),
        ]
        self.windows.return_value = [101, 102]
        self.assertEqual(obs_launch.launch_obs(), "shown")
        self.windows.assert_called_once_with({23})
        self.front.assert_called_once_with(101)
        self.detect.assert_not_called()
        self.start.assert_not_called()
        self.run.assert_not_called()

    def test_running_obs_without_a_visible_window_never_starts_another_copy(self):
        self.processes.return_value = [SimpleNamespace(pid=42, info={"name": "obs32.exe"})]
        self.assertEqual(obs_launch.launch_obs(), "running")
        self.windows.assert_called_once_with({42})
        self.front.assert_not_called()
        self.detect.assert_not_called()
        self.start.assert_not_called()

    def test_running_obs_is_shown_with_a_stale_configured_path(self):
        self.processes.return_value = [SimpleNamespace(pid=42, info={"name": "obs64.exe"})]
        self.windows.return_value = [101]
        old = str(self.root / "old installation" / "obs64.exe")
        with patch.object(obs_install, "resolve_windows_obs", return_value=None) as validate:
            self.assertEqual(obs_launch.launch_obs(old), "shown")
        validate.assert_not_called()
        self.front.assert_called_once_with(101)
        self.detect.assert_not_called()
        self.start.assert_not_called()

    def test_macos_requests_obs_bundle_from_launch_services(self):
        with patch.object(platform, "IS_WINDOWS", False), patch.object(platform, "IS_MACOS", True):
            self.assertEqual(obs_launch.launch_obs(), "started")
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args, (["/usr/bin/open", "-b", "com.obsproject.obs-studio"],))
        self.assertIs(self.run.call_args.kwargs["check"], True)
        self.detect.assert_not_called()
        self.start.assert_not_called()


class ObsWindowsShimTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(platform, "IS_WINDOWS", True))

    def test_obs_installer_location_comes_from_the_machine_registry(self):
        key = object()
        winreg = SimpleNamespace(HKEY_LOCAL_MACHINE=99, REG_SZ=1, OpenKey=MagicMock(), QueryValueEx=Mock())
        winreg.OpenKey.return_value.__enter__.return_value = key
        winreg.QueryValueEx.return_value = (r"D:\Installed OBS", winreg.REG_SZ)
        with patch.dict(sys.modules, winreg=winreg):
            self.assertEqual(platform.obs_install_root(), r"D:\Installed OBS")
            winreg.OpenKey.assert_called_once_with(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\OBS Studio")
            winreg.QueryValueEx.assert_called_once_with(key, "")
            winreg.QueryValueEx.return_value = (b"not a path", 3)
            self.assertIsNone(platform.obs_install_root())
            winreg.OpenKey.side_effect = FileNotFoundError
            self.assertIsNone(platform.obs_install_root())

    def test_mapped_network_drive_is_not_local(self):
        drive_type = Mock(side_effect=[3, 4])
        windll = SimpleNamespace(kernel32=SimpleNamespace(GetDriveTypeW=drive_type))
        with patch.object(ctypes, "windll", windll, create=True):
            self.assertTrue(platform.is_local_drive(PureWindowsPath(r"D:\Games\OBS")))
            self.assertFalse(platform.is_local_drive(PureWindowsPath(r"Z:\Shared\OBS")))
        self.assertEqual(drive_type.call_args_list, [call("D:\\"), call("Z:\\")])

    def test_detached_start_uses_qprocess_success_flag(self):
        with patch.object(sys, "frozen", False, create=True):
            for result in (True, False):
                with self.subTest(result=result):
                    process = Mock()
                    process.startDetached.return_value = result
                    self.assertIs(platform.start_detached(process), result)
                    process.startDetached.assert_called_once_with()

    def test_frozen_launch_restores_application_dll_directory_after_failure(self):
        events = []
        directory = r"C:\Seraphine\_internal"

        def current(length, buffer):
            self.assertGreater(length, len(directory))
            buffer.value = directory
            return len(directory)

        def set_directory(value):
            events.append(value)
            return True

        def start():
            events.append("launch")
            raise OSError("could not start OBS")

        process = SimpleNamespace(startDetached=start)
        kernel = SimpleNamespace(GetDllDirectoryW=current, SetDllDirectoryW=set_directory)
        with (patch.object(sys, "frozen", True, create=True),
              patch.object(ctypes, "WinDLL", return_value=kernel, create=True)):
            with self.assertRaises(OSError):
                platform.start_detached(process)
        self.assertEqual(events, [None, "launch", directory])


if __name__ == "__main__":
    unittest.main()
