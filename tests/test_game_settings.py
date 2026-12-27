"""The game's settings files (app/common/game_settings.py): reading, saving, the lock, copies
and files from elsewhere. On temp folders; no client, no game."""
import json
import os
import stat
import unittest
from unittest import mock

from app.common import game_settings as gs
from app.common.game_settings_catalog import GAME, INPUT, Key
from tests.game_settings_fixture import (GAME_CFG, INPUT_INI, PERSISTED, TEXTS, Folders,
                                         notRunning, persisted)

SPEED = Key(GAME, "General", "GameMouseSpeed")   # in both files
GAMMA = Key(GAME, "Accessibility", "ColorGamma")  # in the account file only
SHADOW = Key(GAME, "Performance", "ShadowQuality")  # in game.cfg only
SHOP = Key(INPUT, "GameEvents", "evtOpenShop")
SPELL2 = Key(INPUT, "GameEvents", "evtCastSpell2")  # not in input.ini


class SettingsCase(Folders, unittest.TestCase):

    def save(self, changes, **kwargs):
        return gs.save(self.folder, changes, self.root, kwargs.get("running", notRunning))

    def assertReason(self, reason, call, *args, **kwargs):
        with self.assertRaises(gs.GameSettingsError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.reason, reason)

    def mode(self, name):
        return stat.S_IMODE(os.stat(self.path(name)).st_mode)

    def copies(self):
        return gs.listCopies(self.root)


class SaveTest(SettingsCase):

    def test_load(self):
        settings = gs.load(self.folder)
        self.assertEqual(settings.texts, TEXTS)
        self.assertEqual(settings.values[SPEED], "10")
        self.assertEqual(settings.values[SHADOW], "2")
        self.assertEqual(settings.values[SPELL2], "[w]")

    def test_the_account_file_wins_where_two_files_differ(self):
        self.write("game.cfg", GAME_CFG.replace("GameMouseSpeed=10", "GameMouseSpeed=3"))
        self.assertEqual(gs.load(self.folder).values[SPEED], "10")

    def test_each_setting_goes_to_the_files_that_hold_it(self):
        self.assertTrue(self.save({SPEED: "14", GAMMA: "0.4000", SHADOW: "4", SHOP: "[b]",
                                   SPELL2: "[x]"}))
        self.assertEqual(self.texts(), {
            PERSISTED: TEXTS[PERSISTED].replace('"10"', '"14"').replace("0.5000", "0.4000")
            .replace("[p]", "[b]").replace('"evtCastSpell2",\n                            '
                                           '"value": "[w]"',
                                           '"evtCastSpell2",\n                            '
                                           '"value": "[x]"'),
            "game.cfg": GAME_CFG.replace("Speed=10", "Speed=14").replace("Quality=2", "Quality=4"),
            "input.ini": INPUT_INI.replace("[p]", "[b]")})

    def test_a_new_setting_goes_to_its_file(self):
        self.save({Key(GAME, "General", "ThemeMusic"): "1", Key(GAME, "Performance", "EnableFXAA"): "0"})
        settings = gs.load(self.folder)
        self.assertEqual(settings.persisted[Key(GAME, "General", "ThemeMusic")], "1")
        self.assertNotIn(Key(GAME, "General", "ThemeMusic"), settings.ini)
        self.assertEqual(settings.ini[Key(GAME, "Performance", "EnableFXAA")], "0")
        self.assertNotIn(Key(GAME, "Performance", "EnableFXAA"), settings.persisted)

    def test_bytes_that_are_not_utf8_survive(self):
        raw = GAME_CFG.encode().replace(b"Somebody", b"Som\xe9body\xff")
        self.write("game.cfg", raw)
        self.save({SPEED: "14"})
        with open(self.path("game.cfg"), "rb") as f:
            self.assertEqual(f.read(), raw.replace(b"Speed=10", b"Speed=14"))
        gs.restoreCopy(self.folder, self.copies()[0]["name"], self.root, notRunning)
        with open(self.path("game.cfg"), "rb") as f:
            self.assertEqual(f.read(), raw)

    def test_nothing_is_written_without_a_change(self):
        self.assertFalse(self.save({SPEED: "10"}))
        self.assertEqual((self.texts(), self.copies()), (TEXTS, []))

    def test_refused_while_the_game_runs(self):
        self.assertReason("game-running", self.save, {SPEED: "14"}, running=lambda: True)
        self.assertEqual((self.texts(), self.copies()), (TEXTS, []))

    def test_the_game_is_found_by_its_process_name(self):
        for name, running in (("League of Legends.exe", True), ("LeagueofLegends", True),
                              ("LeagueClient.exe", False), ("LeagueClientUx.exe", False)):
            process = mock.Mock(info={"name": name})
            with mock.patch.object(gs.psutil, "process_iter", return_value=[process]):
                self.assertEqual(gs.isGameRunning(), running, name)

    def test_missing_files_and_folders(self):
        for folder in ("", None, os.path.join(self.folder, "nowhere"), self.root):
            with self.subTest(folder=folder):
                self.assertReason("missing", gs.load, folder)
                self.assertReason("missing", gs.setLocked, folder, True)
                self.assertEqual(gs.lockState(folder), gs.MISSING)

    def test_without_the_account_file_the_other_two_are_used(self):
        os.remove(self.path(PERSISTED))
        self.save({SPEED: "14", GAMMA: "0.4000", SPELL2: "[x]"})
        self.assertEqual(sorted(os.listdir(self.folder)), ["game.cfg", "input.ini"])
        values = gs.load(self.folder).values
        self.assertEqual((values[SPEED], values[GAMMA], values[SPELL2]), ("14", "0.4000", "[x]"))

    def test_a_setting_whose_file_is_missing_cannot_be_changed(self):
        os.remove(self.path("game.cfg"))
        settings = gs.load(self.folder)
        self.assertTrue(settings.canChange(SPEED))
        self.assertFalse(settings.canChange(SHADOW))
        self.assertReason("missing", self.save, {SPEED: "14", SHADOW: "1"})
        self.assertEqual(self.texts(), {n: t for n, t in TEXTS.items() if n != "game.cfg"})

    def test_a_broken_account_file_is_refused_and_kept(self):
        self.write(PERSISTED, '{"files": [')
        self.assertReason("invalid", self.save, {SPEED: "14"})
        self.assertEqual(self.read(PERSISTED), '{"files": [')
        self.assertEqual(gs.lockState(self.folder), gs.UNLOCKED)  # it can still be locked

    def test_a_failed_write_puts_every_file_back(self):
        gs.setLocked(self.folder, True)
        replace, calls = os.replace, []

        def failing(source, target):
            if target.startswith(self.folder):
                calls.append(target)
                if len(calls) == 2:
                    raise PermissionError(13, "in use")
            replace(source, target)

        with mock.patch.object(gs.os, "replace", failing):
            self.assertReason("denied", self.save, {SPEED: "14", SHADOW: "4"})
        self.assertEqual(self.texts(), TEXTS)  # no temporary file is left either
        self.assertEqual(gs.lockState(self.folder), gs.LOCKED)

    def test_a_write_that_cannot_be_undone_is_reported(self):
        replace, calls = os.replace, []

        def failing(source, target):
            if target.startswith(self.folder):
                calls.append(target)
                if len(calls) > 1:
                    raise OSError(5, "disk")
            replace(source, target)

        with mock.patch.object(gs.os, "replace", failing):
            self.assertReason("half-written", self.save, {SPEED: "14", SHADOW: "4"})
        self.assertEqual(gs.readCopy(self.copies()[0]["name"], self.root), TEXTS)

    def test_a_text_that_cannot_be_written_changes_no_file(self):
        with self.assertRaises(gs.GameSettingsError) as caught:
            gs.writeTexts(gs.load(self.folder), {PERSISTED: "{}", "game.cfg": "half \ud83d"})
        self.assertEqual((caught.exception.reason, self.texts()), ("invalid", TEXTS))

    def test_without_an_automatic_copy_nothing_is_written(self):
        with open(self.root, "w"):  # a file stands where the app's folder should be
            pass
        with self.assertRaises(gs.GameSettingsError):
            self.save({SPEED: "14"})
        self.assertEqual(self.texts(), TEXTS)

    def test_an_unreadable_process_list_stops_a_save(self):
        with mock.patch.object(gs.psutil, "process_iter", side_effect=OSError(5, "x")):
            self.assertReason("io", self.save, {SPEED: "14"}, running=None)
        self.assertEqual((self.texts(), self.copies()), (TEXTS, []))

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_a_link_stays_a_link(self):
        target = os.path.join(self.lol, "real.cfg")
        os.replace(self.path("game.cfg"), target)
        os.symlink(target, self.path("game.cfg"))
        self.save({SHADOW: "4"})
        self.assertTrue(os.path.islink(self.path("game.cfg")))
        with open(target, encoding="utf-8") as f:
            self.assertIn("ShadowQuality=4", f.read())


class LockTest(SettingsCase):

    def test_locks_and_unlocks_all_three_files(self):
        modes = {name: self.mode(name) for name in TEXTS}
        self.assertEqual(gs.lockState(self.folder), gs.UNLOCKED)
        gs.setLocked(self.folder, True)
        self.assertEqual(gs.lockState(self.folder), gs.LOCKED)
        for name in TEXTS:
            self.assertFalse(self.mode(name) & 0o222)
            with self.assertRaises(PermissionError):
                open(self.path(name), "r+b")
        gs.setLocked(self.folder, False)
        self.assertEqual({name: self.mode(name) for name in TEXTS}, modes)

    @unittest.skipIf(os.name == "nt", "Windows has one write right")
    def test_unlocking_gives_everybody_their_rights_back(self):
        os.chmod(self.path(PERSISTED), 0o666)
        gs.setLocked(self.folder, True)
        with self.assertRaises(PermissionError):
            open(self.path(PERSISTED), "r+b")
        gs.setLocked(self.folder, False)
        self.assertEqual(self.mode(PERSISTED), 0o666)

    def test_a_lock_on_the_account_file_only_is_partly(self):
        # what older versions of the app did
        os.chmod(self.path(PERSISTED), 0o444)
        self.assertEqual(gs.lockState(self.folder), gs.PARTLY_LOCKED)
        gs.setLocked(self.folder, True)
        self.assertEqual(gs.lockState(self.folder), gs.LOCKED)

    def test_saving_keeps_the_lock_of_each_file(self):
        os.chmod(self.path(PERSISTED), 0o444)
        self.save({SPEED: "14", SHOP: "[b]"})
        self.assertIn("GameMouseSpeed=14", self.read("game.cfg"))
        self.assertFalse(self.mode(PERSISTED) & 0o222)
        self.assertTrue(self.mode("game.cfg") & 0o200)

    def test_a_failure_leaves_the_lock_as_it_was(self):
        chmod, calls = os.chmod, []

        def failing(path, mode):
            calls.append(path)
            if len(calls) == 3:
                raise PermissionError(1, "not the owner")
            chmod(path, mode)

        with mock.patch.object(gs.os, "chmod", failing):
            self.assertReason("denied", gs.setLocked, self.folder, True)
        self.assertEqual(gs.lockState(self.folder), gs.UNLOCKED)

    def test_a_failure_that_cannot_be_undone_is_the_same_error(self):
        chmod, calls = os.chmod, []

        def failing(path, mode):
            calls.append(path)
            if len(calls) > 1:
                raise PermissionError(1, "not the owner")
            chmod(path, mode)

        with mock.patch.object(gs.os, "chmod", failing):
            self.assertReason("denied", gs.setLocked, self.folder, True)
        self.assertEqual(gs.lockState(self.folder), gs.PARTLY_LOCKED)


class CopiesTest(SettingsCase):

    def test_names(self):
        self.assertEqual(gs.cleanName(" my/set:up. "), "my_set_up")
        self.assertEqual(gs.cleanName("_auto-1"), "auto-1")
        self.assertEqual(gs.cleanName("con"), "con_")
        self.assertEqual(gs.cleanName("con.backup"), "con_.backup")
        self.assertEqual(gs.cleanName("Nul .x"), "Nul_.x")
        self.assertEqual(len(gs.cleanName("a" * 200)), gs.MAX_NAME)
        for name in ("", None, " . ", "___"):
            self.assertReason("invalid", gs.cleanName, name)

    def test_a_copy_holds_the_exact_files(self):
        self.assertEqual(gs.saveCopy(gs.load(self.folder).texts, "ranked", self.root), "ranked")
        self.assertEqual(gs.readCopy("ranked", self.root), TEXTS)
        self.assertReason("exists", gs.saveCopy, gs.load(self.folder).texts, "ranked", self.root)
        self.save({SPEED: "14"})
        gs.saveCopy(gs.load(self.folder).texts, "ranked", self.root, overwrite=True)
        self.assertNotEqual(gs.readCopy("ranked", self.root), TEXTS)
        gs.deleteCopy("ranked", self.root)
        self.assertReason("missing", gs.readCopy, "ranked", self.root)
        self.assertReason("missing", gs.deleteCopy, "ranked", self.root)

    def test_every_write_is_preceded_by_an_automatic_copy(self):
        self.save({SPEED: "14"})
        after = self.texts()
        auto, = self.copies()
        self.assertTrue(auto["auto"])
        self.assertTrue(gs.restoreCopy(self.folder, auto["name"], self.root, notRunning))
        self.assertEqual(self.texts(), TEXTS)
        # and the restore can be undone in turn
        self.assertEqual(gs.readCopy(self.copies()[0]["name"], self.root), after)
        self.assertFalse(gs.restoreCopy(self.folder, auto["name"], self.root, notRunning))

    def test_a_restore_repairs_damaged_and_missing_files(self):
        gs.saveCopy(TEXTS, "mine", self.root)
        for locked in (False, True):
            for damaged in ("{ broken", "", "\ufeff[]"):
                with self.subTest(locked=locked, damaged=damaged):
                    self.write(PERSISTED, damaged)
                    os.remove(self.path("input.ini"))
                    gs.setLocked(self.folder, locked)
                    before = self.texts()
                    self.assertTrue(gs.restoreCopy(self.folder, "mine", self.root, notRunning))
                    self.assertEqual(self.texts(), TEXTS)
                    self.assertEqual(gs.lockState(self.folder), gs.LOCKED if locked else gs.UNLOCKED)
                    # the damaged file is kept too
                    self.assertIn(before, [gs.readCopy(c["name"], self.root) for c in self.copies()])
                    gs.setLocked(self.folder, False)

    def test_a_failed_restore_leaves_no_new_file(self):
        gs.saveCopy(TEXTS, "mine", self.root)
        self.save({SPEED: "14"})
        os.remove(self.path(PERSISTED))
        before = self.texts()
        replace, calls = os.replace, []

        def failing(source, target):
            if target.startswith(self.folder):
                calls.append(target)
                if len(calls) == 2:
                    raise PermissionError(13, "in use")
            replace(source, target)

        with mock.patch.object(gs.os, "replace", failing):
            self.assertReason("denied", gs.restoreCopy, self.folder, "mine", self.root, notRunning)
        self.assertEqual(self.texts(), before)

    def test_an_old_automatic_copy_that_cannot_be_deleted_stops_nothing(self):
        with mock.patch.object(gs, "AUTO_KEPT", 1), \
                mock.patch.object(gs.os, "remove", side_effect=PermissionError(13, "in use")):
            self.save({SPEED: "14"})
            self.save({SPEED: "15"})
        self.assertEqual(gs.load(self.folder).values[SPEED], "15")
        self.assertEqual(len(self.copies()), 2)

    def test_a_copy_may_be_larger_than_one_file(self):
        with mock.patch.object(gs, "MAX_BYTES", len(TEXTS[PERSISTED]) + 10):
            gs.saveCopy(gs.load(self.folder).texts, "mine", self.root)
            self.assertEqual(gs.readCopy("mine", self.root), TEXTS)

    def test_an_export_into_a_folder_that_is_gone(self):
        self.assertReason("io", gs.writeNew, os.path.join(self.root, "gone", "x.json"), "{}")

    def test_the_newest_automatic_copies_are_kept(self):
        gs.saveCopy(gs.load(self.folder).texts, "mine", self.root)
        with mock.patch.object(gs, "AUTO_KEPT", 3):
            for n in range(1, 7):
                self.save({SPEED: str(n)})
                newest = self.copies()[1]["path"] if len(self.copies()) > 1 else ""
                for copy in self.copies():  # one second apart, for file systems that need it
                    os.utime(copy["path"], (copy["time"] - 1,) * 2)
                self.assertTrue(newest)
        copies = self.copies()
        self.assertEqual([c["auto"] for c in copies], [False, True, True, True])
        speeds = [gs.fromTexts(gs.readCopy(c["name"], self.root)).values[SPEED] for c in copies]
        self.assertEqual(speeds, ["10", "5", "4", "3"])

    def test_the_same_texts_are_copied_once(self):
        for _ in range(3):
            gs.saveAutoCopy(gs.load(self.folder).texts, self.root)
        self.assertEqual(len(self.copies()), 1)

    def test_a_copy_of_an_older_version_still_works(self):
        os.makedirs(gs.copyDir(self.root))
        for name in ("_before-import", "old one"):
            with open(os.path.join(gs.copyDir(self.root), name + ".json"), "w",
                      newline="") as f:
                f.write(persisted().replace('"10"', '"5"'))
        self.assertEqual([(c["name"], c["auto"]) for c in self.copies()],
                         [("old one", False), ("_before-import", True)])
        gs.restoreCopy(self.folder, "old one", self.root, notRunning)
        self.assertEqual(self.texts(), {**TEXTS, PERSISTED: persisted().replace('"10"', '"5"')})

    def test_a_restore_is_refused_while_the_game_runs_or_from_a_damaged_copy(self):
        gs.saveCopy(gs.load(self.folder).texts, "mine", self.root)
        self.save({SPEED: "14"})
        texts = self.texts()
        self.assertReason("game-running", gs.restoreCopy, self.folder, "mine", self.root,
                          lambda: True)
        for content in ("", "{", "[1]", "{}", '{"files": 1}',
                        json.dumps({"format": gs.FORMAT}), json.dumps({"format": gs.FORMAT, "files": {}}),
                        json.dumps({"format": gs.FORMAT, "version": 1, "files": {PERSISTED: "{"}}),
                        json.dumps({"format": gs.FORMAT, "version": 2, "files": TEXTS}),
                        json.dumps({"format": gs.FORMAT, "version": 1,
                                    "files": {**TEXTS, "game.cfg": None}})):
            with self.subTest(content=content):
                gs.writeNew(os.path.join(gs.copyDir(self.root), "mine.json"), content)
                with self.assertRaises(gs.GameSettingsError):
                    gs.restoreCopy(self.folder, "mine", self.root, notRunning)
                self.assertEqual(self.texts(), texts)


class ImportTest(SettingsCase):

    def file(self, content):
        path = os.path.join(self.lol, "import.txt")
        with open(path, "wb") as f:
            f.write(content if isinstance(content, bytes) else content.encode())
        return path

    def preview(self, content):
        return gs.preview(gs.load(self.folder), gs.readImport(self.file(content)))

    def test_an_export_comes_back(self):
        exported = gs.packForExport(gs.load(self.folder).texts)
        self.save({SPEED: "14", SHOP: "[b]", SHADOW: "4"})
        result = self.preview(exported)
        self.assertEqual(result.changes, [gs.Change(SPEED, "14", "10"), gs.Change(SHADOW, "4", "2"),
                                          gs.Change(SHOP, "[b]", "[p]")])
        self.assertEqual((result.refused, result.unknown), (0, 0))
        self.save({c.key: c.new for c in result.changes})
        self.assertEqual(self.texts(), TEXTS)

    def test_an_export_names_nobody(self):
        exported = gs.packForExport(gs.load(self.folder).texts)
        self.assertNotIn("Somebody", exported)
        self.assertNotIn("12345", exported)
        self.assertIn("NewKeyOfAPatch=a=b", exported)
        self.assertIn("Somebody", gs.pack(gs.load(self.folder).texts))

    def test_the_games_own_files_are_accepted(self):
        for content, key, value in (
                (persisted().replace('"10"', '"5"'), SPEED, "5"),
                ("\ufeff" + persisted(indent=None).replace('"10"', '"5"'), SPEED, "5"),
                (GAME_CFG.replace("Quality=2", "Quality=0"), SHADOW, "0"),
                (INPUT_INI.replace("[p]", "[Shift][Tab]"), SHOP, "[Shift][Tab]")):
            with self.subTest(content=content[:20]):
                change, = self.preview(content).changes
                self.assertEqual((change.key, change.new), (key, value))

    def test_other_files_are_refused(self):
        for content, reason in (
                ("", "unrelated"), ("  \r\n", "unrelated"), ("hello", "unrelated"),
                ("{", "invalid"), ("{}", "unrelated"), ("[]", "unrelated"), ("[1, 2]", "unrelated"),
                ('{"files": ["a"]}', "invalid"), ('{"files": []}', "unrelated"),
                (persisted({"Game.cfg": {"Foo": {"Bar": "1"}}}), "unrelated"),
                ("[General]\nWidth=800\nHeight=600\nLanguage=en\n", "unrelated"),
                (b"\x89PNG\r\n\x1a\n\x00\x00", "unrelated"),
                (GAME_CFG.encode("utf-16"), "unrelated"),
                (b"[HUD]\n" + b"x=1\n" * gs.MAX_BYTES, "unrelated"),
                ("[" * 100000, "unrelated"), ('{"files":' * 100000, "unrelated"),
                (json.dumps({"format": gs.FORMAT, "version": 1, "files": {"other": "x"}}),
                 "invalid")):
            with self.subTest(content=content[:40]):
                self.assertReason(reason, gs.readImport, self.file(content))
        self.assertReason("missing", gs.readImport, os.path.join(self.lol, "gone"))

    def test_bad_values_are_left_out(self):
        result = self.preview(persisted({
            "Game.cfg": {"General": {"GameMouseSpeed": "21", "CameraMode": "9", "CursorScale": "1.5",
                                     "ThemeMusic": "1\nWidth=1", "RelativeTeamColors": "yes"},
                         "Chat": {"EnableChatFilter": "a\r\n[HUD]"}},
            "Input.ini": {"GameEvents": {"evtOpenShop": "p", "evtSelectSelf": "[F2],[]]"}}}))
        self.assertEqual([(c.key.name, c.old, c.new) for c in result.changes],
                         [("CursorScale", None, "1.5000"), ("evtSelectSelf", "[F1],[,]", "[F2],[]]")])
        self.assertEqual(result.refused, 6)

    def test_settings_the_app_does_not_know(self):
        # taken over when the game's files have them, left out otherwise
        result = self.preview(persisted({"Game.cfg": {
            "Chat": {"EnableChatFilter": "0", "Later": "1"}, "Mobile": {"UserId": "99999"},
            "General": {"CfgVersion": "1.1", "ThemeMusic": "1"}, "New": {"Thing": "1"}}}))
        self.assertEqual([c.key.name for c in result.changes], ["EnableChatFilter", "ThemeMusic"])
        self.assertEqual((result.unknown, result.refused), (2, 0))

    def test_a_number_the_app_does_not_know_stays_a_number(self):
        result = self.preview(persisted({"Game.cfg": {
            "Chat": {"EnableChatFilter": "off"}, "HUD": {"MinimapScale": "1.0"},
            "General": {"NewKeyOfAPatch": "anything"}}}))
        self.assertEqual([c.key.name for c in result.changes], ["MinimapScale", "NewKeyOfAPatch"])
        self.assertEqual(result.refused, 1)

    def test_the_same_value_written_differently_is_no_change(self):
        result = self.preview(persisted({"Game.cfg": {"HUD": {"MinimapScale": "1.8"}},
                                         "Input.ini": {"GameEvents": {
                                             "evtToggleSomething": "[<Unbound>]",
                                             "evtCastSpell1": "[q],[<Unbound>]"}}}))
        self.assertEqual((result.changes, result.same), ([], 3))


if __name__ == "__main__":
    unittest.main()
