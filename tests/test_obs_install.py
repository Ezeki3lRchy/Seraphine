"""Discover OBS from temporary installs and stubbed Windows metadata."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.common import obs_install


class ObsInstallTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.program_files = self.root / "Program Files"
        self.program_files_x86 = self.root / "Program Files (x86)"
        self.enterContext(patch.dict(os.environ, {
            "ProgramW6432": str(self.program_files),
            "ProgramFiles": str(self.program_files),
            "ProgramFiles(x86)": str(self.program_files_x86),
        }))
        self.enterContext(patch.object(obs_install.platform, "IS_WINDOWS", True))
        self.steam_key = self.enterContext(patch.object(obs_install.platform, "hkcu_get_value", return_value=None))
        self.obs_key = self.enterContext(
            patch.object(obs_install.platform, "obs_install_root", return_value=None))
        self.local_drive = self.enterContext(
            patch.object(obs_install.platform, "is_local_drive", return_value=True))

    def file(self, path, content=b""):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def steam_obs(self, library):
        return self.file(library / "steamapps/common/OBS Studio/bin/64bit/obs64.exe")

    def standalone_obs(self):
        return self.file(self.program_files / "obs-studio/bin/64bit/obs64.exe")

    def test_steam_on_another_drive_with_escaped_unicode_paths(self):
        steam = self.root / "Steam Installation"
        secondary = self.root / "Other Drive" / "录像 & Studio (100%)"
        expected = self.steam_obs(secondary)
        stale = self.root / "Removed drive"
        escaped = str(secondary).replace("\\", "\\\\")
        escaped_stale = str(stale).replace("\\", "\\\\")
        text = ('"libraryfolders"\n{\n'
                f'   "0" {{ "path" "{escaped_stale}" "apps" {{ "1905180" "420" }} }}\n'
                f'   "1" {{ "path" "{escaped}" "apps" {{ "1905180" "420" }} }}\n'
                '}')
        self.file(steam / "steamapps/libraryfolders.vdf", text.encode("utf-8-sig"))
        self.steam_key.return_value = (steam.as_posix(), 1)
        self.standalone_obs()

        self.assertEqual(obs_install.find_windows_obs(), expected)
        self.assertTrue(obs_install.is_steam_install(expected))
        self.steam_key.assert_called_once_with(r"Software\Valve\Steam", "SteamPath")
        self.obs_key.assert_not_called()

    def test_default_steam_then_registered_obs_then_default_standalone(self):
        default = self.standalone_obs()
        custom = self.file(self.root / "Capture & Stream/bin/64bit/obs64.exe")
        self.obs_key.return_value = str(custom.parents[2])
        steam = self.steam_obs(self.program_files_x86 / "Steam")

        self.assertEqual(obs_install.find_windows_obs(), steam)
        steam.unlink()
        self.assertEqual(obs_install.find_windows_obs(), custom)
        self.assertFalse(obs_install.is_steam_install(custom))
        custom.unlink()
        self.assertEqual(obs_install.find_windows_obs(), default)
        default.unlink()
        self.assertIsNone(obs_install.find_windows_obs())

    def test_unreadable_registry_leaves_defaults_available(self):
        self.steam_key.side_effect = PermissionError
        self.obs_key.side_effect = PermissionError
        expected = self.standalone_obs()
        self.assertEqual(obs_install.find_windows_obs(), expected)

    def test_legacy_layout_and_steam_config_location(self):
        steam = self.program_files_x86 / "Steam"
        alternate = self.root / "Other Disk"
        escaped = str(alternate).replace("\\", "\\\\")
        text = f'// Steam Library Folders\n"LibraryFolders" {{ "TimeNextStatsReport" "0" "1" "{escaped}" }}'
        self.file(steam / "config/libraryfolders.vdf", text.encode("utf-8"))
        expected = self.steam_obs(alternate)
        self.assertEqual(obs_install.find_windows_obs(), expected)

    def test_corrupt_library_data_and_unrelated_path_keys(self):
        steam = self.program_files_x86 / "Steam"
        other = self.root / "Other Disk"
        self.steam_obs(other)
        escaped = str(other).replace("\\", "\\\\")
        default = self.standalone_obs()
        vdf = steam / "steamapps/libraryfolders.vdf"
        for bad in (b"\xff", b"z" * (obs_install._VDF_LIMIT + 1),
                    f'"libraryfolders" {{ "1" {{ "path" "{escaped}" }}'.encode(),
                    f'"libraryfolders" {{ "junk" {{ "path" "{escaped}" }} }}'.encode(),
                    f'"libraryfolders" {{ "1" {{ "apps" {{ "path" "{escaped}" }} }} }}'.encode()):
            with self.subTest(prefix=bad[:50]):
                self.file(vdf, bad)
                self.assertEqual(obs_install.find_windows_obs(), default)

    def test_vdf_does_not_double_decode_unc_or_windows_directory_names(self):
        text = (r'"libraryfolders" { "1" { "path" "D:\\My Library\\Steam" } '
                r'"2" { "path" "\\\\Server\\Share" } }')
        self.assertEqual(obs_install._parse_library_paths(text), (r"D:\My Library\Steam", r"\\Server\Share"))

    def test_explicit_exe_must_be_an_existing_local_file(self):
        exe = self.file(self.root / "Capture & Stream (100%)" / "OBS64.EXE")
        old = self.file(self.root / "Capture & Stream (100%)" / "obs32.exe")
        self.assertEqual(obs_install.resolve_windows_obs(str(exe)), exe)
        self.assertEqual(obs_install.resolve_windows_obs(old), old)
        any_exe = self.file(self.root / "other.exe")
        directory = self.root / "different" / "obs64.exe"
        directory.mkdir(parents=True)
        for invalid in (None, 1, "", "obs64.exe", directory, any_exe, self.root / "obs64.exe",
                        exe.parent / ".." / exe.parent.name / exe.name, f'"{exe}"', f'{exe} --startrecording',
                        "steam://run/1905180", r"\\server\share\obs64.exe", "//server/share/obs64.exe",
                        r"\\?\C:\OBS\obs64.exe", f"{exe}:stream", f"{exe}\0"):
            with self.subTest(path=invalid):
                self.assertIsNone(obs_install.resolve_windows_obs(invalid))

    def test_mapped_drives_and_redirected_targets_are_refused(self):
        exe = self.file(self.root / "obs64.exe")
        self.local_drive.return_value = False
        with patch.object(Path, "resolve") as resolve:
            self.assertIsNone(obs_install.resolve_windows_obs(exe))
        resolve.assert_not_called()
        self.local_drive.side_effect = [True, False]
        self.assertIsNone(obs_install.resolve_windows_obs(exe))

    def test_non_windows_call_skips_windows_discovery(self):
        self.standalone_obs()
        with patch.object(obs_install.platform, "IS_WINDOWS", False):
            self.assertIsNone(obs_install.find_windows_obs())
        self.steam_key.assert_not_called()


if __name__ == "__main__":
    unittest.main()
