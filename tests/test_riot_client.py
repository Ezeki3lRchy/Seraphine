"""The Riot Client's file, interface and processes: made-up files, fake answers, no client."""
import base64
import json
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import psutil

from app.common import client_launch
from app.lol import riot_client
from app.lol.riot_client import _request as real_request
from app.lol.riot_client import (SIGNED_IN, SIGNED_OUT, STARTING, RiotClient, RiotClientError,
                                 signInOwner, withoutSignIn)

FIRST = "11111111-1111-4111-8111-111111111111"


def idToken(claims):
    return "eyJh." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".c2ln"


def signInFile(puuid=FIRST, before="", newline="\n"):
    text = f"""{before}psl:
    authorization:
        riot-client:
            claims:
            - "a: b"
            id_token: "{idToken({'sub': puuid, 'n': 'ü?>'})}"
            refresh_token: "secret"
riot-login:
    persist:
        region: "NA"
rso-authenticator:
    tdid:
        name: "tdid"
        value: "this-pc"
"""
    return text.replace("\n", newline).encode()


class SignInFileTests(unittest.TestCase):
    def test_the_owner_is_read_from_the_id_token(self):
        for newline in ("\n", "\r\n"):
            self.assertEqual(signInOwner(signInFile(newline=newline)), FIRST)
        for data in (b"", b"\n\n", b"psl:\n", signInFile("not a puuid"), signInFile(None),
                     withoutSignIn(signInFile()), b"\xff\xfe\x00",
                     signInFile().replace(b"id_token", b"other"),
                     b"psl:\n  authorization:\n    id_token: a.####.c\n",
                     b"psl:\n  authorization:\n    id_token: a.W10.c\n",
                     # a token somewhere else is not the sign-in
                     f"other:\n  id_token: {idToken({'sub': FIRST})}\n".encode()):
            self.assertIsNone(signInOwner(data), data)

    def test_only_the_sign_in_is_taken_out(self):
        for newline in ("\n", "\r\n"):
            data = signInFile(before="install:\n    globals: null\n", newline=newline)
            left = withoutSignIn(data)
            self.assertNotIn(b"token", left)
            self.assertNotIn(b"psl", left)
            self.assertEqual(left, data.replace(data[data.index(b"psl"):data.index(b"riot-login")], b""))
            self.assertEqual(withoutSignIn(left), left)
        # another product's data next to it stays
        data = signInFile().replace(b"psl:\n", b"psl:\n    other:\n        x: 1\n")
        self.assertIn(b"psl:\n    other:\n        x: 1\nriot-login", withoutSignIn(data))
        # the last block of a file without a line end
        self.assertEqual(withoutSignIn(b"a: 1\npsl:\n  authorization:\n    x: 1"), b"a: 1\n")
        # the same words in another place are not touched
        other = b"x:\n  psl:\n    authorization:\n      y: 1\n"
        self.assertEqual(withoutSignIn(other), other)


class RiotClientTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.client = RiotClient(self.folder)
        self.lockfile = self.folder / "Config" / "lockfile"
        self.lockfile.parent.mkdir()
        self.lockfile.write_text("Riot Client:12:3456:pass:https", encoding="utf-8")
        self.answers = {}
        self.request = self.enterContext(patch.object(
            riot_client, "_request", side_effect=lambda port, user, password, method, path:
            self.answers.get(f"{method} {path}")))
        self.processes = []
        self.enterContext(patch.object(riot_client.psutil, "process_iter",
                                       side_effect=lambda attrs: list(self.processes)))
        self.enterContext(patch.object(riot_client, "logger"))

    def process(self, name, pid=1, exe="", ends=True):
        def terminate():
            if ends:
                self.processes.remove(process)
        process = SimpleNamespace(pid=pid, info={"name": name}, exe=lambda: exe,
                                  terminate=Mock(side_effect=terminate))
        self.processes.append(process)
        return process

    def test_who_is_signed_in(self):
        session = "GET /rso-auth/v1/session"
        for answer, state in ((None, STARTING), ((404, {"type": "authenticated"}), STARTING),
                              ((200, None), STARTING), ((200, {"type": None}), STARTING),
                              ((200, {"type": "needs_authentication"}), SIGNED_OUT),
                              ((200, {"type": "authenticated"}), SIGNED_IN)):
            self.answers[session] = answer
            self.assertEqual(self.client.signIn(), state, answer)
        self.request.assert_called_with(3456, "riot", "pass", "GET", "/rso-auth/v1/session")
        self.request.reset_mock()
        for text in ("", "a:b", "a:1:x:p:https"):
            self.lockfile.write_text(text, encoding="utf-8")
            self.assertEqual(self.client.signIn(), STARTING)
        self.lockfile.unlink()
        self.assertEqual(self.client.signIn(), STARTING)
        self.request.assert_not_called()

    def test_loopback_checks_do_not_reload_system_certificates_or_reuse_connections(self):
        # Call the real request helper with only its network transport replaced.
        with (patch.object(ssl.SSLContext, 'load_default_certs') as load,
              patch.object(riot_client.http.client, 'HTTPSConnection') as connection):
            reply = connection.return_value.getresponse.return_value
            reply.status, reply.read.return_value = 200, b'{"type":"ok"}'
            for port in (1234, 5678):
                self.assertEqual(real_request(port, 'fixture', 'fake', 'GET', '/test'), (200, {'type': 'ok'}))
            load.assert_not_called()
            self.assertEqual([call.args for call in connection.call_args_list],
                             [('127.0.0.1', 1234), ('127.0.0.1', 5678)])
            self.assertEqual(connection.return_value.close.call_count, 2)
            for call in connection.call_args_list:
                self.assertEqual(call.kwargs['context'].protocol, ssl.PROTOCOL_TLS_CLIENT)

    def test_the_account_and_its_second_source(self):
        self.assertEqual(self.client.account(), (None, "", ""))
        self.assertEqual(self.request.call_count, 2)  # no alias request without an identity
        self.answers["GET /rso-auth/v1/authorization"] = 200, {"subject": FIRST}
        self.answers["GET /player-account/aliases/v1/active"] = 200, {"game_name": "N ", "tag_line": 5}
        self.assertEqual(self.client.account(), (FIRST, "N", ""))
        other = FIRST.replace("1", "2")
        self.answers["GET /riot-client-auth/v1/userinfo"] = 200, {"sub": other}
        self.assertEqual(self.client.account()[0], other)

    def test_identity_only_and_unknown_identity_never_fetch_aliases(self):
        self.assertIsNone(self.client.accountId())
        self.answers["GET /riot-client-auth/v1/userinfo"] = 200, {"sub": FIRST}
        self.assertEqual(self.client.accountId(), FIRST)
        self.assertEqual([c.args[-1] for c in self.request.call_args_list],
                         ["/riot-client-auth/v1/userinfo", "/rso-auth/v1/authorization",
                          "/riot-client-auth/v1/userinfo"])

    def test_each_busy_check_scans_once_and_rechecks_the_game_before_a_retry(self):
        self.process("LeagueClientUx.exe")
        scans = riot_client.psutil.process_iter
        with patch.object(riot_client, "getPortTokenServerByPidViaPsutil", return_value=("77", "token", "NA")):
            self.assertTrue(self.client.isBusy(lambda _: self.process("League of Legends.exe")))
        self.assertEqual(scans.call_count, 2)
        self.assertEqual(self.request.call_count, 1)

    def test_silent_league_stops_as_soon_as_the_last_attempt_fails(self):
        self.process("LeagueClientUx.exe")
        wait = Mock()
        with patch.object(riot_client, "getPortTokenServerByPidViaPsutil", return_value=("77", "token", "NA")):
            with self.assertRaises(RiotClientError) as fail:
                self.client.isBusy(wait)
        self.assertEqual(fail.exception.code, "silent")
        self.assertEqual(self.request.call_count, riot_client.LEAGUE_ANSWERS)
        self.assertEqual(wait.call_count, riot_client.LEAGUE_ANSWERS - 1)

    def test_failed_phase_requests_do_not_authorize_closing_the_client(self):
        self.process("LeagueClientUx.exe")
        self.answers["GET /lol-gameflow/v1/gameflow-phase"] = 503, {"message": "not ready"}
        with patch.object(riot_client, "getPortTokenServerByPidViaPsutil", return_value=("77", "token", "NA")):
            with self.assertRaises(RiotClientError) as fail:
                self.client.isBusy(Mock())
        self.assertEqual(fail.exception.code, "silent")

    def test_graceful_close_uses_the_initial_snapshot_and_stops_scanning_on_exit(self):
        self.process("RiotClientServices.exe")
        self.client.close(lambda _: self.processes.clear())
        self.assertEqual(riot_client.psutil.process_iter.call_count, 3)

    def test_a_game_or_champion_select_is_not_left(self):
        phase, wait = "GET /lol-gameflow/v1/gameflow-phase", Mock()
        self.assertFalse(self.client.isBusy(wait))
        self.answers[phase] = 200, "ChampSelect"
        self.assertFalse(self.client.isBusy(wait))  # no League client runs
        self.process("LeagueClientUx.exe")
        with patch.object(riot_client, "getPortTokenServerByPidViaPsutil",
                          return_value=("77", "token", "NA")) as arguments:
            self.assertTrue(self.client.isBusy(wait))
            for value, busy in (("ReadyCheck", True), ("InProgress", True), ("Lobby", False),
                                ("EndOfGame", False), (None, False)):
                self.answers[phase] = 200, value
                self.assertEqual(self.client.isBusy(wait), busy, value)
            arguments.side_effect = psutil.NoSuchProcess(1)
            self.assertFalse(self.client.isBusy(wait))
        wait.assert_not_called()
        self.process("league of legends.exe")
        self.assertTrue(self.client.isBusy(wait))

    def test_every_league_client_is_asked(self):
        for pid in (1, 2):
            self.process("LeagueClientUx.exe", pid)
        phases = {71: "Lobby", 72: "ChampSelect"}
        asked = []

        def request(port, user, password, method, path):
            asked.append((port, method))
            return 200, phases[port]

        with patch.object(riot_client, "getPortTokenServerByPidViaPsutil",
                          side_effect=lambda pid: (str(70 + pid), "token", "NA")), \
                patch.object(riot_client, "_request", request):
            self.assertTrue(self.client.isBusy(Mock()))
            self.assertEqual(asked, [(71, "GET"), (72, "GET")])
            asked.clear()
            self.lockfile.unlink()
            self.client.close(Mock(side_effect=lambda _: self.processes.clear()))
            self.assertEqual(asked, [(71, "POST"), (72, "POST")])

    def test_a_league_client_that_does_not_answer_is_not_closed(self):
        phase = "GET /lol-gameflow/v1/gameflow-phase"
        process = self.process("LeagueClientUx.exe")
        with patch.object(riot_client, "getPortTokenServerByPidViaPsutil",
                          return_value=("77", "token", "NA")):
            with self.assertRaises(RiotClientError) as caught:
                self.client.isBusy(Mock())
            self.assertEqual(caught.exception.code, "silent")
            for unknown in (psutil.AccessDenied, lambda pid: (None, None, None)):
                with patch.object(riot_client, "getPortTokenServerByPidViaPsutil",
                                  side_effect=unknown), \
                        self.assertRaises(RiotClientError) as caught:
                    self.client.isBusy(Mock())
                self.assertEqual(caught.exception.code, "silent")
            # a slow one answers the second time, and one that was just closing is gone
            late = Mock(side_effect=lambda _: self.answers.update({phase: (200, "Lobby")}))
            self.assertFalse(self.client.isBusy(late))
            self.answers.clear()
            self.assertFalse(self.client.isBusy(lambda _: self.processes.remove(process)))

    def test_closing_asks_first_and_ends_only_what_is_left(self):
        wait = Mock()
        self.client.close(wait)
        self.request.assert_not_called()
        other = self.process("notepad.exe")
        client = self.process("RiotClientServices.exe")
        wait.side_effect = lambda _: self.processes.remove(client)
        self.client.close(wait)
        self.request.assert_called_once_with(3456, "riot", "pass", "POST",
                                             "/process-control/v1/process/quit")
        client.terminate.assert_not_called()
        # it does not follow the request
        client = self.process("Riot Client.exe")
        with patch.object(riot_client, "QUIT_TIMEOUT", 0):
            self.client.close(Mock())
            client.terminate.assert_called_once()
            other.terminate.assert_not_called()
            left = self.process("LeagueClient.exe", ends=False)
            for error in (None, psutil.AccessDenied):  # it runs as administrator
                left.terminate.side_effect = error
                with patch.object(riot_client, "KILL_TIMEOUT", 0.05), \
                        self.assertRaises(RiotClientError) as caught:
                    self.client.close(Mock())
                self.assertEqual(caught.exception.code, "close")

    def test_opening_league(self):
        exe, launch = Path("/riot/RiotClientServices.exe"), \
            "POST /product-launcher/v1/products/league_of_legends/patchlines/live"
        with patch.object(client_launch, "start_riot_client") as start:
            self.answers[launch] = 200, "id"
            self.client.openLeague(exe)
            start.assert_not_called()
            for answer in (None, (404, None)):
                self.answers[launch] = answer
                self.client.openLeague(exe)
            self.assertEqual(start.call_count, 2)
            start.side_effect = OSError
            with self.assertRaises(RiotClientError) as caught:
                self.client.start(exe)
        self.assertEqual(caught.exception.code, "start")

    def test_late_product_launch_does_not_also_restart_riot(self):
        def started(*args):
            self.process("LeagueClient.exe")
            return None

        self.request.side_effect = started
        with patch.object(client_launch, "start_riot_client") as start:
            self.client.openLeague(Path("/riot/RiotClientServices.exe"))
            start.assert_not_called()

    def test_cancellation_after_an_unanswered_launch_prevents_a_second_start(self):
        wait = Mock(side_effect=InterruptedError())
        with patch.object(client_launch, "start_riot_client") as start:
            with self.assertRaises(InterruptedError):
                self.client.openLeague(Path("/riot/RiotClientServices.exe"), wait)
            wait.assert_called_once_with(0)
            start.assert_not_called()

    def test_only_windows_of_the_installed_client_get_a_password(self):
        home = self.folder.resolve()
        exe = home / "Riot Client" / "RiotClientServices.exe"
        self.process("Riot Client.exe", 1, str(home / "Riot Client" / "UX" / "Riot Client.exe"))
        self.process("Riot Client.exe", 2, str(home / "Downloads" / "Riot Client.exe"))
        self.process("Riot Client.exe", 3, str(home / "Riot Client 2" / "Riot Client.exe"))
        gone = self.process("RiotClientUx.exe", 4)
        gone.exe = Mock(side_effect=psutil.NoSuchProcess(4))
        with patch.object(riot_client.platform, "windows_of", return_value=[9]) as windows:
            self.assertEqual(self.client.windows(exe), [9])
        windows.assert_called_once_with({1})
        self.processes.clear()
        self.assertEqual(self.client.windows(exe), [])

    @unittest.skipIf(sys.platform == "win32", "a link needs more rights there")
    def test_a_client_folder_that_is_a_link(self):
        home = self.folder.resolve()
        (home / "real").mkdir()
        (home / "link").symlink_to(home / "real")
        self.process("Riot Client.exe", 1, str(home / "real" / "UX" / "Riot Client.exe"))
        with patch.object(riot_client.platform, "windows_of", return_value=[9]):
            self.assertEqual(self.client.windows(home / "link" / "RiotClientServices.exe"), [9])

    def test_the_sign_in_file_is_replaced_as_a_whole(self):
        self.assertIsNone(self.client.readSignIn())
        self.client.writeSignIn(b"one\r\n")
        self.client.writeSignIn(b"two\r\n")
        self.assertEqual(self.client.readSignIn(), b"two\r\n")
        self.assertEqual([p.name for p in self.client.signInFile.parent.iterdir()],
                         ["RiotGamesPrivateSettings.yaml"])
        with patch.object(riot_client, "FILE_TIMEOUT", 0.05), \
                patch.object(riot_client.os, "replace", side_effect=PermissionError), \
                self.assertRaises(RiotClientError) as caught:
            self.client.writeSignIn(b"three")
        self.assertEqual(caught.exception.code, "file")
        self.assertEqual(self.client.readSignIn(), b"two\r\n")
        self.assertEqual(len(list(self.client.signInFile.parent.iterdir())), 1)


class FindRiotClientTests(unittest.TestCase):
    def test_only_an_existing_absolute_path_from_riots_list(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        exe = folder / "RiotClientServices.exe"
        records = folder / "data" / "Riot Games" / "RiotClientInstalls.json"
        records.parent.mkdir(parents=True)
        with patch.dict(client_launch.os.environ, PROGRAMDATA=str(folder / "data")):
            self.assertIsNone(client_launch.find_riot_client())
            for value, found in ((exe, None), ("RiotClientServices.exe", None), (5, None)):
                records.write_text(json.dumps({"rc_default": str(value)}), encoding="utf-8")
                self.assertEqual(client_launch.find_riot_client(), found)
            exe.touch()
            (folder / "other.exe").touch()
            records.write_text(json.dumps({"rc_default": str(folder / "other.exe"),
                                           "rc_live": exe.as_posix()}), encoding="utf-8")
            self.assertEqual(client_launch.find_riot_client(), exe)
            records.write_text("[]", encoding="utf-8")
            self.assertIsNone(client_launch.find_riot_client())


if __name__ == "__main__":
    unittest.main()
