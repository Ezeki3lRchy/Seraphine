"""Game settings backups (app/common/game_settings.py) and their card on the Auxiliary
page, on temp folders with the offscreen platform; no client, no game."""
import json
import os
import stat
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget

from app.common import game_settings as gs
from app.view.auxiliary_interface import GameSettingsBackupCard

A = json.dumps({"files": [{"name": "Game.cfg", "sections": [
    {"name": "General", "settings": [{"name": "EnableTargetedAttackMove", "value": "1"}]}]}]})
B = json.dumps({"files": [{"name": "Input.ini", "sections": [
    {"name": "GameEvents", "settings": [{"name": "evtOpenShop", "value": "[p]"}]}]}]})


def notRunning():
    return False


class Folders(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "cfg")
        game = os.path.join(tmp.name, "League of Legends", "Config")
        os.makedirs(game)
        self.settings = os.path.join(game, "PersistedSettings.json")
        self.write(A)
        # a read-only file cannot be removed on Windows: unlock it before the cleanup
        self.addCleanup(lambda: os.path.exists(self.settings) and os.chmod(self.settings, 0o666))

    def write(self, text):
        if os.path.exists(self.settings):
            os.chmod(self.settings, 0o666)
        with open(self.settings, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, path=None):
        with open(path or self.settings, encoding="utf-8") as f:
            return f.read()

    def lock(self):
        os.chmod(self.settings, 0o444)

    def mode(self):
        return stat.S_IMODE(os.lstat(self.settings).st_mode)


class GameSettingsTest(Folders):

    def test_backup_and_import_round_trip(self):
        self.assertEqual(gs.saveBackup(self.settings, "main", self.root), "main")
        self.write(B)

        locked = gs.importBackup("main", self.settings, self.root, gameRunning=notRunning)

        self.assertFalse(locked)
        self.assertEqual(self.read(), A)
        # the replaced settings are kept as the automatic backup
        self.assertEqual(self.read(os.path.join(gs.backupDir(self.root), gs.AUTO_NAME + ".json")), B)
        self.assertEqual([b['name'] for b in gs.listBackups(self.root)], [gs.AUTO_NAME, "main"])
        self.assertTrue(gs.listBackups(self.root)[0]['auto'])

    def test_import_can_be_undone(self):
        gs.saveBackup(self.settings, "main", self.root)
        self.write(B)
        gs.importBackup("main", self.settings, self.root, gameRunning=notRunning)
        gs.importBackup(gs.AUTO_NAME, self.settings, self.root, gameRunning=notRunning)
        self.assertEqual(self.read(), B)

    def test_a_locked_file_stays_locked(self):
        gs.saveBackup(self.settings, "main", self.root)
        self.write(B)
        self.lock()

        self.assertTrue(gs.importBackup("main", self.settings, self.root, gameRunning=notRunning))
        self.assertEqual(self.read(), A)
        self.assertEqual(self.mode(), 0o444)

    def test_nothing_changes_while_the_game_runs(self):
        gs.saveBackup(self.settings, "main", self.root)
        self.write(B)
        with self.assertRaises(gs.GameSettingsError) as e:
            gs.importBackup("main", self.settings, self.root, gameRunning=lambda: True)
        self.assertEqual(e.exception.reason, "game-running")
        self.assertEqual(self.read(), B)
        self.assertEqual([b['name'] for b in gs.listBackups(self.root)], ["main"])

    def test_a_broken_backup_is_not_imported(self):
        gs.saveBackup(self.settings, "main", self.root)
        with open(os.path.join(gs.backupDir(self.root), "main.json"), "w") as f:
            f.write("not json")
        with self.assertRaises(gs.GameSettingsError) as e:
            gs.importBackup("main", self.settings, self.root, gameRunning=notRunning)
        self.assertEqual(e.exception.reason, "invalid")
        self.assertEqual(self.read(), A)

    def test_a_broken_settings_file_is_not_backed_up(self):
        for text in ("{", "[1, 2]", ""):
            with self.subTest(text=text):
                self.write(text)
                with self.assertRaises(gs.GameSettingsError) as e:
                    gs.saveBackup(self.settings, "x", self.root)
                self.assertEqual(e.exception.reason, "invalid")
        self.assertEqual(gs.listBackups(self.root), [])

    def test_bom_is_accepted_and_bytes_are_kept(self):
        raw = b"\xef\xbb\xbf" + A.encode()
        with open(self.settings, "wb") as f:
            f.write(raw)
        gs.saveBackup(self.settings, "bom", self.root)
        with open(os.path.join(gs.backupDir(self.root), "bom.json"), "rb") as f:
            self.assertEqual(f.read(), raw)

    def test_existing_name_needs_overwrite(self):
        gs.saveBackup(self.settings, "main", self.root)
        self.write(B)
        with self.assertRaises(gs.GameSettingsError) as e:
            gs.saveBackup(self.settings, "main", self.root)
        self.assertEqual(e.exception.reason, "exists")
        gs.saveBackup(self.settings, "main", self.root, overwrite=True)
        self.assertEqual(self.read(os.path.join(gs.backupDir(self.root), "main.json")), B)

    def test_missing_files(self):
        with self.assertRaises(gs.GameSettingsError) as e:
            gs.saveBackup("", "x", self.root)
        self.assertEqual(e.exception.reason, "missing")
        with self.assertRaises(gs.GameSettingsError) as e:
            gs.importBackup("nope", self.settings, self.root, gameRunning=notRunning)
        self.assertEqual(e.exception.reason, "missing")
        with self.assertRaises(gs.GameSettingsError) as e:
            gs.deleteBackup("nope", self.root)
        self.assertEqual(e.exception.reason, "missing")

    def test_names_are_file_safe(self):
        self.assertEqual(gs.cleanName(' a/b:c*?"<>| '), "a_b_c______")
        self.assertEqual(gs.cleanName("_before-import"), "before-import")
        self.assertEqual(gs.cleanName("con"), "con_")
        self.assertEqual(gs.cleanName("name. "), "name")
        self.assertEqual(len(gs.cleanName("x" * 200)), gs.MAX_NAME)
        for bad in ("", "   ", "___", None):
            with self.assertRaises(gs.GameSettingsError):
                gs.cleanName(bad)
        self.assertNotIn(":", gs.defaultName(0))

    def test_delete(self):
        gs.saveBackup(self.settings, "main", self.root)
        gs.deleteBackup("main", self.root)
        self.assertEqual(gs.listBackups(self.root), [])

    def test_game_check_reads_process_names(self):
        def procs(*names):
            return [mock.Mock(info={'name': n}) for n in names]

        with mock.patch.object(gs.psutil, "process_iter", return_value=procs("x.exe", "League of Legends.exe")):
            self.assertTrue(gs.isGameRunning())
        with mock.patch.object(gs.psutil, "process_iter", return_value=procs("LeagueClientUx.exe")):
            self.assertFalse(gs.isGameRunning())


class GameSettingsBackupCardTest(Folders):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.parent = QWidget()
        self.addCleanup(self.destroy)
        self.path = self.settings
        self.card = GameSettingsBackupCard("t", "c", lambda: self.path, self.parent, root=self.root)
        self.errors, self.successes, self.confirms = [], [], []
        self.answer = True
        self.card.showError = lambda title, content: self.errors.append(content)
        self.card.showSuccess = lambda title, content="": self.successes.append(title)

        def confirm(title, content):
            self.confirms.append(content)
            return self.answer
        self.card.confirm = confirm
        p = mock.patch.object(gs, "isGameRunning", return_value=False)
        p.start()
        self.addCleanup(p.stop)

    def destroy(self):
        self.parent.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def names(self):
        return [row.name for row in self.card.rows]

    def backup(self, name):
        self.card.askName = lambda default: name
        self.card.backupButton.click()

    def test_empty_list_then_a_backup_row(self):
        self.assertEqual(self.names(), [])
        self.assertIn(self.card.emptyWidget, self.card.widgets)

        self.backup("main")
        self.assertEqual(self.names(), ["main"])
        self.assertNotIn(self.card.emptyWidget, self.card.widgets)
        self.assertEqual(len(self.successes), 1)

    def test_cancelled_name_saves_nothing(self):
        self.backup(None)
        self.assertEqual(self.names(), [])

    def test_existing_name_asks_before_replacing(self):
        self.backup("main")
        self.write(B)
        self.answer = False
        self.backup("main")
        self.assertEqual(self.read(os.path.join(gs.backupDir(self.root), "main.json")), A)
        self.answer = True
        self.backup("main")
        self.assertEqual(self.read(os.path.join(gs.backupDir(self.root), "main.json")), B)
        self.assertEqual(len(self.confirms), 2)

    def test_import_and_delete_from_a_row(self):
        self.backup("main")
        self.write(B)
        self.card.rows[0].importButton.click()
        self.assertEqual(self.read(), A)
        self.assertEqual(self.names(), [gs.AUTO_NAME, "main"])
        self.assertEqual(self.card.rows[0].nameLabel.text(), "Before last import")

        self.card.rows[1].deleteButton.click()
        self.assertEqual(self.names(), [gs.AUTO_NAME])
        self.assertEqual(self.errors, [])

    def test_declined_import_changes_nothing(self):
        self.backup("main")
        self.write(B)
        self.answer = False
        self.card.rows[0].importButton.click()
        self.assertEqual(self.read(), B)

    def test_import_while_the_game_runs_shows_an_error(self):
        self.backup("main")
        self.write(B)
        with mock.patch.object(gs, "isGameRunning", return_value=True):
            self.card.rows[0].importButton.click()
        self.assertEqual(self.read(), B)
        self.assertEqual(len(self.errors), 1)
        self.assertIn("game", self.errors[0])

    def test_no_settings_file_shows_an_error(self):
        self.path = ""
        self.backup("main")
        self.assertEqual(self.names(), [])
        self.assertEqual(len(self.errors), 1)


if __name__ == "__main__":
    unittest.main()
