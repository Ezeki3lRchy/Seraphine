"""Direct spectating never starts a real game or changes Seraphine's working directory."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from app.common import platform
from app.lol import connector as api
from app.lol.exceptions import SummonerNotFound, SummonerNotInGame
from app.view import client_tools_interface as view


class SpectateTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.credentials = dict(observerServerIp="127.0.0.1", observerServerPort=8080,
                                observerEncryptionKey="sample", gameId=42)
        self.client = api.LolClientConnector()
        self.client.server = "TEST"
        self.client.inTencent = True
        self.client.sgpSess = object()
        self.client.sgpToken = "sample"
        self.client.getSummonerByName = AsyncMock(return_value={"puuid": "sample"})
        self.client.getSummonerGamingInfoByPuuidViaSgp = AsyncMock(return_value={"playerCredentials": self.credentials})
        self.client.getInstallFolder = AsyncMock(return_value="")
        self.folders = []
        self.enterContext(patch.object(api.cfg, "get", return_value=self.folders))
        self.enterContext(patch.object(platform, "IS_WINDOWS", True))
        self.chdir = self.enterContext(patch.object(os, "chdir"))
        self.launch = self.enterContext(patch.object(api.subprocess, "Popen"))
        self.log = self.enterContext(patch.object(api, "logger"))

    async def spectate(self):
        return await self.client.spectateDirectly("sample")

    async def test_unsupported_connections_skip_both_lookups_and_recommend_lcu(self):
        card = Mock()
        card.lineEdit.text.return_value = "sample"
        card.spectateTypeComboBox.currentData.return_value = "CMD"
        card.tr.side_effect = lambda value: value
        clicked = view.SpectateCard._SpectateCard__onButtonClicked.__wrapped__
        for region, tencent, token, session in (("NA1", False, "sample", object()),
                                                (None, True, "sample", object()),
                                                ("HN1", True, None, object()),
                                                ("HN1", True, "sample", None)):
            self.client.inTencent, self.client.server = tencent, region
            self.client.sgpToken, self.client.sgpSess = token, session
            with self.subTest(region=region), patch.object(view, "connector", self.client), patch.object(view, "InfoBar") as bar:
                await clicked(card)
                bar.error.assert_called_once()
                self.assertIn("LCU API", bar.error.call_args.kwargs["content"])
                bar.success.assert_not_called()
                self.client.getSummonerByName.assert_not_awaited()
                self.client.getSummonerGamingInfoByPuuidViaSgp.assert_not_awaited()
                self.launch.assert_not_called()

    async def test_session_change_cancels_a_pending_lookup(self):
        async def switch_during_name(_):
            self.client.sgpSess = object()
            return {"puuid": "sample"}

        async def switch_during_credentials(_):
            self.client.sgpSess = None
            return {"playerCredentials": self.credentials}

        self.client.getSummonerByName.side_effect = switch_during_name
        self.assertFalse(await self.spectate())
        self.client.getSummonerGamingInfoByPuuidViaSgp.assert_not_awaited()
        self.client.getSummonerByName.side_effect = None
        self.client.getSummonerGamingInfoByPuuidViaSgp.side_effect = switch_during_credentials
        self.assertFalse(await self.spectate())
        self.client.getSummonerGamingInfoByPuuidViaSgp.assert_awaited_once()
        self.launch.assert_not_called()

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

    async def test_connected_install_takes_priority_without_reordering_preferences(self):
        saved = self.root / "Riot"
        active = self.root / "Tencent"
        for root in (saved, active):
            (root / "Game").mkdir(parents=True)
            (root / "Game" / "League of Legends.exe").touch()
        (active / "LeagueClient").mkdir()
        folders = [str(saved), str(active / "TCLS")]
        self.folders[:] = folders
        self.client.getInstallFolder.return_value = str(active / "LeagueClient")
        self.assertTrue(await self.spectate())
        expected = active / "Game" / "League of Legends.exe"
        self.launch.assert_called_once_with(
            [str(expected), "spectator 127.0.0.1:8080 sample 42 TEST"], cwd=str(expected.parent))
        self.assertEqual(self.folders, folders)

        self.launch.reset_mock()
        self.client.getInstallFolder.return_value = None
        self.assertFalse(await self.spectate())
        self.launch.assert_not_called()

    async def test_disconnection_during_folder_lookup_cancels_the_launch(self):
        async def disconnected():
            self.client.sgpSess = None
            return str(self.root)

        self.client.getInstallFolder.side_effect = disconnected
        with patch.object(platform, "win_game_exe_path") as resolve:
            self.assertFalse(await self.spectate())
            resolve.assert_not_called()
            self.launch.assert_not_called()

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
