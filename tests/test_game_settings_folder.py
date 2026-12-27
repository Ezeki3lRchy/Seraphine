"""Finding the game's ``Config`` folder in every layout (``platform.game_settings_folder``)."""
import os
import tempfile
import unittest

from app.common import platform

NAME = "PersistedSettings.json"


def makeFile(*parts):
    path = os.path.join(*parts)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{}")
    return path


class GameSettingsFolderTest(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)

    def riotInstall(self):
        folder = os.path.join(self.root, "Riot Games", "League of Legends")
        return folder, makeFile(folder, "Config", NAME)

    def assertFolderOf(self, path, found):
        self.assertTrue(found)
        self.assertEqual(os.path.normcase(os.path.realpath(found)),
                         os.path.normcase(os.path.dirname(path)))

    def test_riot_layout(self):
        folder, path = self.riotInstall()
        self.assertFolderOf(path, platform.game_settings_folder(folder))

    def test_riot_layout_with_backslashes(self):
        folder, path = self.riotInstall()
        self.assertFolderOf(path, platform.game_settings_folder(folder.replace("/", "\\")))

    def test_tencent_layout(self):
        for client in ("TCLS", "LeagueClient"):
            with self.subTest(client=client):
                root = tempfile.mkdtemp(dir=self.root)
                folder = os.path.join(root, client)
                os.makedirs(folder)
                path = makeFile(root, "Game", "Config", NAME)
                self.assertFolderOf(path, platform.game_settings_folder(folder))

    def test_missing_file(self):
        folder = os.path.join(self.root, "League of Legends")
        os.makedirs(os.path.join(folder, "Config"))
        self.assertEqual(platform.game_settings_folder(folder), "")

    def test_a_directory_of_that_name_is_not_the_file(self):
        folder = os.path.join(self.root, "League of Legends")
        os.makedirs(os.path.join(folder, "Config", NAME))
        self.assertEqual(platform.game_settings_folder(folder), "")

    def test_the_folder_with_the_account_file_wins(self):
        folder = os.path.join(self.root, "lol", "LeagueClient")
        makeFile(folder, "Config", "game.cfg")
        path = makeFile(self.root, "lol", "Game", "Config", NAME)
        self.assertFolderOf(path, platform.game_settings_folder(folder))

    def test_a_folder_with_only_the_games_own_files(self):
        folder = os.path.join(self.root, "League of Legends")
        path = makeFile(folder, "Config", "input.ini")
        self.assertFolderOf(path, platform.game_settings_folder(folder))

    def test_empty_folder(self):
        for folder in (None, ""):
            self.assertEqual(platform.game_settings_candidates(folder), [])
            self.assertEqual(platform.game_settings_folder(folder), "")


if __name__ == "__main__":
    unittest.main()
