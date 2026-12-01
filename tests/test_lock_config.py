"""Auxiliary page "Lock config": finds the game's PersistedSettings.json in every layout.

The card only looked at ``<lolFolder>/../Game/Config`` (the Tencent layout), so on a Riot
install, where the file is ``<install>/Config/PersistedSettings.json``, the switch was
disabled. Built on temp folders with the offscreen platform; no client needed.
"""
import os
import stat
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from app.common import platform
from app.common.config import cfg
from app.view.auxiliary_interface import LockConfigCard

NAME = "PersistedSettings.json"


def makeFile(*parts):
    path = os.path.join(*parts)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{}")
    return path


class LayoutTestCase(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)

    def track(self, path):
        # a read-only file cannot be removed on Windows: unlock it before the cleanup
        self.addCleanup(lambda: os.path.exists(path) and os.chmod(path, 0o666))
        return path

    def riotInstall(self):
        folder = os.path.join(self.root, "Riot Games", "League of Legends")
        return folder, self.track(makeFile(folder, "Config", NAME))

    def tencentInstall(self, client="TCLS"):
        folder = os.path.join(self.root, "WeGameApps", "lol", client)
        os.makedirs(folder)
        return folder, self.track(makeFile(self.root, "WeGameApps", "lol", "Game", "Config", NAME))


class GameSettingsPathTest(LayoutTestCase):

    def assertSameFile(self, found, expected):
        self.assertTrue(found)
        self.assertEqual(os.path.normcase(os.path.realpath(found)),
                         os.path.normcase(os.path.realpath(expected)))

    def test_riot_layout(self):
        folder, path = self.riotInstall()
        self.assertSameFile(platform.game_settings_path(folder), path)

    def test_riot_layout_with_backslashes(self):
        folder, path = self.riotInstall()
        self.assertSameFile(platform.game_settings_path(folder.replace("/", "\\")), path)

    def test_tencent_layout(self):
        for client in ("TCLS", "LeagueClient"):
            with self.subTest(client=client):
                root = tempfile.mkdtemp(dir=self.root)
                folder = os.path.join(root, client)
                os.makedirs(folder)
                path = makeFile(root, "Game", "Config", NAME)
                self.assertSameFile(platform.game_settings_path(folder), path)

    def test_missing_file(self):
        folder = os.path.join(self.root, "League of Legends")
        os.makedirs(os.path.join(folder, "Config"))
        self.assertEqual(platform.game_settings_path(folder), "")

    def test_a_directory_of_that_name_is_not_the_file(self):
        folder = os.path.join(self.root, "League of Legends")
        os.makedirs(os.path.join(folder, "Config", NAME))
        self.assertEqual(platform.game_settings_path(folder), "")

    def test_empty_folder(self):
        for folder in (None, ""):
            self.assertEqual(platform.game_settings_candidates(folder), [])
            self.assertEqual(platform.game_settings_path(folder), "")


class LockConfigCardTest(LayoutTestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.card = LockConfigCard("Lock config", "", self.parent)

        saved = list(cfg.get(cfg.lolFolder))
        self.addCleanup(lambda: cfg.set(cfg.lolFolder, saved, save=False))
        cfg.set(cfg.lolFolder, [], save=False)

    def mode(self, path):
        return stat.S_IMODE(os.lstat(path).st_mode)

    def test_riot_install_enables_the_switch_and_locks_the_file(self):
        folder, path = self.riotInstall()
        self.card.loadNowMode(folder)

        self.assertTrue(self.card.switchButton.isEnabled())
        self.assertFalse(self.card.switchButton.isChecked())

        self.card.switchButton.setChecked(True)
        self.assertEqual(self.mode(path), 0o444)
        self.assertTrue(self.card.switchButton.isChecked())

        self.card.switchButton.setChecked(False)
        self.assertEqual(self.mode(path), 0o666)

    def test_tencent_install_still_works(self):
        folder, path = self.tencentInstall()
        self.card.loadNowMode(folder)

        self.assertTrue(self.card.switchButton.isEnabled())
        self.card.switchButton.setChecked(True)
        self.assertEqual(self.mode(path), 0o444)

    def test_locked_file_shows_as_on_without_touching_it(self):
        folder, path = self.riotInstall()
        os.chmod(path, 0o444)
        self.card.loadNowMode(folder)

        self.assertTrue(self.card.switchButton.isEnabled())
        self.assertTrue(self.card.switchButton.isChecked())
        self.assertEqual(self.mode(path), 0o444)

    def test_loading_an_unlocked_file_does_not_change_it(self):
        folder, path = self.riotInstall()
        before = self.mode(path)
        self.card.switchButton.setEnabled(True)
        self.card.loadNowMode(folder)

        self.assertFalse(self.card.switchButton.isChecked())
        self.assertEqual(self.mode(path), before)

    def test_missing_file_disables_and_a_later_client_enables_again(self):
        empty = os.path.join(self.root, "empty")
        os.makedirs(empty)
        self.card.loadNowMode(empty)
        self.assertFalse(self.card.switchButton.isEnabled())
        self.assertFalse(self.card.switchButton.isChecked())

        folder, _ = self.riotInstall()
        self.card.loadNowMode(folder)
        self.assertTrue(self.card.switchButton.isEnabled())

    def test_falls_back_to_the_first_configured_folder(self):
        folder, _ = self.riotInstall()
        cfg.set(cfg.lolFolder, [folder], save=False)
        self.card.loadNowMode()
        self.assertTrue(self.card.switchButton.isEnabled())

    def test_no_folder_at_all_disables(self):
        self.card.loadNowMode()
        self.assertFalse(self.card.switchButton.isEnabled())


if __name__ == "__main__":
    unittest.main()
