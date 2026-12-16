"""Direct spectating never starts a real game or changes Seraphine's working directory."""
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from app.common import platform
from app.lol import connector as api
from app.lol.exceptions import SummonerNotFound, SummonerNotInGame
from app.view import auxiliary_interface as view


class SpectateTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.credentials = dict(observerServerIp="127.0.0.1", observerServerPort=8080,
                                observerEncryptionKey="sample", gameId=42)
        self.client = SimpleNamespace(
            server="TEST",
            getSummonerByName=AsyncMock(return_value={"puuid": "sample"}),
            getSummonerGamingInfoByPuuidViaSgp=AsyncMock(return_value={"playerCredentials": self.credentials}),
        )
        self.folders = []
        self.enterContext(patch.object(api.cfg, "get", return_value=self.folders))
        self.enterContext(patch.object(platform, "IS_WINDOWS", True))
        self.chdir = self.enterContext(patch.object(os, "chdir"))
        self.launch = self.enterContext(patch.object(api.subprocess, "Popen"))
        self.log = self.enterContext(patch.object(api, "logger"))

    async def spectate(self):
        return await api.LolClientConnector.spectateDirectly(self.client, "sample")

    async def test_windows_installs_keep_one_argument_and_set_only_the_child_directory(self):
        for name in ("", "TCLS", "LeagueClient", "Game"):
            with self.subTest(name=name):
                root = self.root / (name or "Riot Games") / "英雄联盟"
                folder = root / name
                folder.mkdir(parents=True)
                binary = root / "Game" / "League of Legends.exe"
                binary.parent.mkdir(exist_ok=True)
                binary.touch()
                self.folders[:] = [str(folder).replace("/", "\\")]
                self.assertTrue(await self.spectate())
                self.launch.assert_called_once_with(
                    [str(binary), "spectator 127.0.0.1:8080 sample 42 TEST"], cwd=str(binary.parent))
                self.launch.reset_mock()
                self.chdir.assert_not_called()

    async def test_empty_relative_and_missing_folders_do_not_launch_a_sibling_game(self):
        other = self.root / "Game" / "League of Legends.exe"
        other.parent.mkdir()
        other.touch()
        for entries in ([], [""], [None], ["."], [str(self.root / "Another install")]):
            with self.subTest(entries=entries):
                self.folders[:] = entries
                self.assertFalse(await self.spectate())
                self.launch.assert_not_called()
                self.chdir.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows drive-relative paths")
    def test_rooted_path_without_a_drive_never_uses_the_current_drive(self):
        with patch.object(Path, "is_file", return_value=True) as exists:
            self.assertEqual(platform.win_game_exe_path(r"\Games\League"), "")
            self.assertEqual(platform.win_game_exe_path(r"D:Games\League"), "")
            exists.assert_not_called()

    async def test_non_object_responses_do_not_launch_or_report_success(self):
        for value in (None, [], "unexpected"):
            self.client.getSummonerByName.return_value = value
            with self.assertRaises(SummonerNotFound):
                await self.spectate()
            self.client.getSummonerByName.return_value = {"puuid": "sample"}
            self.client.getSummonerGamingInfoByPuuidViaSgp.return_value = value
            with self.assertRaises(SummonerNotInGame):
                await self.spectate()
            self.launch.assert_not_called()

    async def test_launch_denied_does_not_change_directory_or_log_private_values(self):
        self.folders.append(str(self.root))
        self.launch.side_effect = PermissionError("sensitive")
        with patch.object(platform, "win_game_exe_path", return_value=str(self.root / "game.exe")):
            self.assertFalse(await self.spectate())
        self.launch.assert_called_once()
        self.chdir.assert_not_called()
        self.assertIn("PermissionError", str(self.log.error.call_args))
        self.assertNotIn("sensitive", str(self.log.error.call_args))

    async def test_invalid_credentials_are_not_logged_or_passed_to_a_child(self):
        for invalid in ("secret value", "secret\x00value", None):
            self.credentials["observerEncryptionKey"] = invalid
            with self.assertRaises(SummonerNotInGame):
                await self.spectate()
            self.assertNotIn("secret", str(self.log.error.call_args))
            self.launch.assert_not_called()

    async def test_mac_scans_when_no_folder_is_configured(self):
        bundle = self.root / "League of Legends.app"
        game = bundle / "Contents" / "LoL" / "Game" / "League of Legends"
        with (patch.object(platform, "IS_WINDOWS", False),
              patch.object(platform, "mac_lol_app_path", return_value=str(bundle))):
            self.assertFalse(await self.spectate())
            self.launch.assert_not_called()
            game.parent.mkdir(parents=True)
            game.touch()
            self.assertTrue(await self.spectate())
            self.launch.assert_called_once()
            (argv,) = self.launch.call_args.args
            self.assertEqual(Path(argv[0]), game)
            self.assertEqual(argv[1:], ["spectator 127.0.0.1:8080 sample 42 TEST"])
            self.assertFalse(self.launch.call_args.kwargs)
            self.chdir.assert_not_called()

    async def test_view_never_reports_success_on_a_failed_launch(self):
        card = Mock()
        card.lineEdit.text.return_value = "sample"
        card.tr.side_effect = lambda value: value
        clicked = view.SpectateCard._SpectateCard__onButtonClicked.__wrapped__
        for method, started in (("CMD", False), ("CMD", True), ("LCU", True)):
            with self.subTest(method=method, started=started):
                card.spectateTypeComboBox.currentData.return_value = method
                with (patch.object(view, "InfoBar") as bar,
                      patch.object(view.connector, "spectateDirectly", new=AsyncMock(return_value=started)) as direct,
                      patch.object(view.connector, "spectate", new=AsyncMock()) as lcu):
                    await clicked(card)
                    self.assertEqual(direct.await_count, int(method == "CMD"))
                    self.assertEqual(lcu.await_count, int(method == "LCU"))
                    self.assertEqual(bar.error.call_count, int(not started))
                    self.assertEqual(bar.success.call_count, int(started))
