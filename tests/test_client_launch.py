"""Launch decisions with isolated installs and mocked OS calls. No client runs."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from app.common import client_launch as launch


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "英雄联盟 & Co (100%) ^!"
        self.enterContext(patch.dict(os.environ, PROGRAMDATA=str(self.root / "data")))
        self.enterContext(patch.object(launch.platform, "IS_WINDOWS", True))
        self.start = self.enterContext(patch.object(os, "startfile", create=True))
        self.run = self.enterContext(patch.object(subprocess, "run"))

    def file(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def check(self, folder, expected, kind, args=""):
        self.start.reset_mock()
        self.assertEqual(launch.launch_client(folder.as_posix()), kind)
        self.start.assert_called_once_with(str(expected), "open", arguments=args, cwd=str(expected.parent))
        self.run.assert_not_called()

    def test_tencent_root_launcher_and_lcu_in_special_path(self):
        client = self.file("TCLS/Client.exe")
        self.file("LeagueClient/LeagueClient.exe")
        for folder in (self.root, self.root / "TCLS", self.root / "LeagueClient"):
            with self.subTest(folder=folder):
                self.check(folder, client, "tencent")

    def test_riot_client_root_and_game_prefer_the_product_launcher(self):
        service = self.file("Riot Client/RiotClientServices.exe")
        league = self.file("League of Legends/LeagueClient.exe")
        game = self.file("League of Legends/Game/League of Legends.exe")
        for folder in (service.parent, self.root, league.parent, game.parent):
            with self.subTest(folder=folder):
                self.check(folder, service, "riot", "--launch-product=league_of_legends --launch-patchline=live")
        pbe = self.file("League of Legends (PBE)/LeagueClient.exe")
        self.check(pbe.parent, service, "riot", "--launch-product=league_of_legends --launch-patchline=pbe")

    def test_riot_custom_location_only_for_its_matching_install(self):
        service = self.file("elsewhere/RiotClientServices.exe")
        league = self.file("LoL/LeagueClient.exe")
        other = self.file("other/LeagueClient.exe")
        config = self.file("data/Riot Games/RiotClientInstalls.json")
        config.write_text(json.dumps({"associated_client": {
            str(self.root / "VALORANT"): str(service),
            str(other.parent): str(self.file("bad.exe")),
            str(league.parent) + "/": str(service),
        }}), encoding="utf-8-sig")
        self.assertEqual(launch.find_riot_league(), league.parent.as_posix())
        self.check(league.parent, service, "riot", "--launch-product=league_of_legends --launch-patchline=live")
        self.check(other.parent, other, "league")

    def test_missing_or_broken_metadata_keeps_legacy_client(self):
        league = self.file("Live/LeagueClient.exe")
        self.check(league.parent, league, "league")
        config = self.file("data/Riot Games/RiotClientInstalls.json")
        for data in ("{", "null", '["bad"]', '{"associated_client": []}', '{"associated_client": {"key": null}}'):
            with self.subTest(data=data):
                config.write_text(data, encoding="utf8")
                self.assertEqual(launch.find_riot_league(), "")
                self.check(league.parent, league, "league")

    def test_invalid_folder_never_launches_cwd_sibling_or_a_directory(self):
        self.file("Riot Client/RiotClientServices.exe")
        bad = self.root / "unrelated"
        (bad / "Client.exe").mkdir(parents=True)
        for value in (None, "", ".", "TCLS", str(bad), str(bad / "missing")):
            with self.subTest(value=value):
                self.assertIsNone(launch.launch_client(value))
        self.start.assert_not_called()
        self.run.assert_not_called()

    def test_shell_rejection_is_a_failure(self):
        self.file("Client.exe")
        self.start.side_effect = PermissionError("cancelled")
        with self.assertRaises(PermissionError):
            launch.launch_client(str(self.root))
        self.start.assert_called_once()

    def test_mac_open_checks_exit_and_skips_missing_bundle(self):
        with (patch.object(launch.platform, "IS_WINDOWS", False),
              patch.object(launch.platform, "mac_lol_app_path") as resolve):
            resolve.return_value = ""
            self.assertIsNone(launch.launch_client(""))
            self.run.assert_not_called()
            resolve.return_value = "/Applications/League of Legends.app"
            self.assertEqual(launch.launch_client("saved"), "mac")
            resolve.assert_called_with("saved")
            self.run.assert_called_once_with(["open", resolve.return_value], check=True, timeout=15)
            self.run.side_effect = subprocess.CalledProcessError(1, "open")
            with self.assertRaises(subprocess.CalledProcessError):
                launch.launch_client("saved")
        self.start.assert_not_called()
