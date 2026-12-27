"""Editing single values in the text of League's settings files."""
import difflib
import json
import unittest

from app.common import game_settings_files as files
from app.common.game_settings_catalog import GAME, INPUT, OPTIONS, Key
from tests.game_settings_fixture import ACCOUNT, GAME_CFG, INPUT_INI, persisted

SPEED = Key(GAME, "General", "GameMouseSpeed")
SHOP = Key(INPUT, "GameEvents", "evtOpenShop")


def changedLines(old, new):
    lines = difflib.ndiff(old.splitlines(keepends=True), new.splitlines(keepends=True))
    return [line for line in lines if line[0] in "+-"]


class PersistedTest(unittest.TestCase):

    def test_reads_every_value(self):
        values = files.persistedValues(persisted())
        self.assertEqual(values[SPEED], "10")
        self.assertEqual(values[Key(GAME, "HUD", "Movement Mode")], "0")
        self.assertEqual(values[Key(INPUT, "WASD", "MoveUp")], "[w]")
        self.assertEqual(len(values), sum(len(s) for f in ACCOUNT.values() for s in f.values()))

    def test_an_edit_changes_only_its_values(self):
        for indent in (4, 2, "\t", None):
            for eol in ("\n", "\r\n"):
                for bom in ("", "\ufeff"):
                    with self.subTest(indent=indent, eol=eol, bom=bom):
                        def write(content):
                            return bom + persisted(content, indent).replace("\n", eol)

                        expected = json.loads(json.dumps(ACCOUNT))
                        expected["Game.cfg"]["General"]["GameMouseSpeed"] = "14"
                        expected["Input.ini"]["GameEvents"]["evtOpenShop"] = "[Ctrl][é]"
                        self.assertEqual(
                            files.editPersisted(write(ACCOUNT), {SPEED: "14", SHOP: "[Ctrl][é]"}),
                            write(expected))

    def test_added_settings_look_like_the_others(self):
        # the text must be what the client itself would have written with these settings
        changes = {Key(GAME, "General", "ThemeMusic"): "1",
                   Key(GAME, "General", "CameraModeWASD"): "2",
                   Key(GAME, "LossOfControl", "LossOfControlEnabled"): "0",
                   Key(INPUT, "WASD", "MoveDown"): "[s]"}
        expected = json.loads(json.dumps(ACCOUNT))
        expected["Game.cfg"]["General"].update(ThemeMusic="1", CameraModeWASD="2")
        expected["Game.cfg"]["LossOfControl"] = {"LossOfControlEnabled": "0"}
        expected["Input.ini"]["WASD"]["MoveDown"] = "[s]"
        for indent in (4, 2, None):
            with self.subTest(indent=indent):
                self.assertEqual(files.editPersisted(persisted(indent=indent), changes),
                                 persisted(expected, indent))

    def test_adds_to_empty_lists(self):
        for old in ({"Game.cfg": {"General": {}}}, {"Game.cfg": {}}, {}):
            for indent in (4, None):
                with self.subTest(old=old, indent=indent):
                    new = files.editPersisted(persisted(old, indent), {SPEED: "14"})
                    self.assertEqual(new, persisted({"Game.cfg": {"General": {
                        "GameMouseSpeed": "14"}}}, indent))

    def test_a_setting_listed_twice_changes_in_both_places(self):
        old = persisted().replace('"name": "CameraMode"', '"name": "GameMouseSpeed"')
        new = files.editPersisted(old, {SPEED: "14"})
        self.assertEqual(new.count('"value": "14"'), 2)
        self.assertEqual(files.persistedValues(new)[SPEED], "14")

    def test_unknown_members_and_files_stay(self):
        data = json.loads(persisted())
        data["files"].append({"name": "Other.cfg", "surprise": [1, {"a": None}, True, -1.5e3]})
        data["files"][0]["sections"][0]["settings"][0]["extra"] = {"é": "\u2028"}
        old = json.dumps(data, indent=4, ensure_ascii=False)
        new = files.editPersisted(old, {SPEED: "14"})
        self.assertEqual(len(changedLines(old, new)), 2)
        data["files"][0]["sections"][2]["settings"][2]["value"] = "14"
        self.assertEqual(json.loads(new), data)

    def test_refuses_other_shapes(self):
        for text in ("", "{", "[]", "{}", '{"files": {}}', '{"files": [1]}', '{"files": [{}]}',
                     '{"files": [{"name": "Game.cfg"}]}',
                     '{"files": [{"name": "Game.cfg", "sections": [{"name": "General"}]}]}',
                     '{"files": [{"name": "Game.cfg", "sections": [{"name": "General", '
                     '"settings": [{"name": "Width"}]}]}]}', "[" * 100000):
            with self.subTest(text=text[:60]), self.assertRaises(ValueError):
                files.persistedValues(text)


class IniTest(unittest.TestCase):

    def test_reads_every_value(self):
        values = files.iniValues(GAME_CFG)
        self.assertEqual(values[SPEED], "10")
        self.assertEqual(values[Key(GAME, "General", "NewKeyOfAPatch")], "a=b")
        self.assertEqual(values[Key(GAME, "HUD", "Movement Mode")], "0")
        self.assertEqual(files.iniValues(INPUT_INI)[Key(INPUT, "GameEvents", "evtSelectSelf")],
                         "[F1],[,]")

    def test_an_edit_changes_only_its_values(self):
        for eol in ("\r\n", "\n"):
            for tail in ("", eol, eol * 2):
                for bom in ("", "\ufeff"):
                    with self.subTest(eol=eol, tail=tail, bom=bom):
                        old = bom + GAME_CFG.replace("\r\n", eol) + tail
                        self.assertEqual(files.editIni(old, {SPEED: "14"}),
                                         old.replace("GameMouseSpeed=10", "GameMouseSpeed=14"))

    def test_added_settings_go_to_the_end_of_their_section(self):
        gamma = Key(GAME, "Accessibility", "ColorGamma")
        new = files.editIni(GAME_CFG, {
            Key(GAME, "General", "HideEyeCandy"): "1", Key(GAME, "Mobile", "A"): "2",
            gamma: "0.4000", Key(GAME, "Mobile", "UserId"): "", SPEED: "3"})
        self.assertEqual(new, GAME_CFG.replace("Speed=10", "Speed=3").replace(
            "NewKeyOfAPatch=a=b", "NewKeyOfAPatch=a=b\r\nHideEyeCandy=1").replace(
            "UserId=12345", "UserId=\r\nA=2\r\n\r\n[Accessibility]\r\nColorGamma=0.4000"))

    def test_a_change_and_an_addition_at_an_empty_last_value(self):
        old = "[Volume]\nMasterVolume="
        self.assertEqual(
            files.editIni(old, {Key(GAME, "Volume", "MasterVolume"): "0.5000",
                                Key(GAME, "Volume", "MasterMute"): "1"}),
            "[Volume]\nMasterVolume=0.5000\nMasterMute=1")

    def test_empty_and_header_only_files(self):
        self.assertEqual(files.editIni("", {SPEED: "3"}), "[General]\r\nGameMouseSpeed=3")
        self.assertEqual(files.editIni("[General]\n", {SPEED: "3"}),
                         "[General]\nGameMouseSpeed=3\n")

    def test_comments_and_lines_before_the_first_section_are_no_values(self):
        text = "a=1\n;[HUD]\n[General]\n;GameMouseSpeed=3\n#x=1\nnothing\nGameMouseSpeed=4\n"
        self.assertEqual(files.iniValues(text), {SPEED: "4"})
        self.assertEqual(files.editIni(text, {SPEED: "5"}),
                         text.replace("GameMouseSpeed=4", "GameMouseSpeed=5"))

    def test_the_sections_tell_the_file(self):
        self.assertEqual({key.file for key in files.iniValues(GAME_CFG)}, {GAME})
        self.assertEqual({key.file for key in files.iniValues(INPUT_INI)}, {INPUT})

    def test_spaces_around_a_name_and_a_value(self):
        text = "[Performance]\r\n  ShadowQuality = 2\r\n  ; Note = 3\r\n"
        self.assertEqual(files.iniValues(text), {Key(GAME, "Performance", "ShadowQuality"): "2"})
        self.assertEqual(files.editIni(text, {Key(GAME, "Performance", "ShadowQuality"): "4"}),
                         text.replace("= 2", "= 4"))
        for blank in ("", " ", "\t "):
            text = f"[HUD]\nA={blank}\nB= x y {blank}\n"
            self.assertEqual(files.iniValues(text), {Key(GAME, "HUD", "A"): "", Key(GAME, "HUD", "B"): "x y"})
            edited = files.editIni(text, {Key(GAME, "HUD", "A"): "1", Key(GAME, "HUD", "B"): "z"})
            self.assertEqual(edited, f"[HUD]\nA=1{blank}\nB= z {blank}\n")
            self.assertEqual(files.editIni(text, {Key(GAME, "HUD", "C"): "1"}), text + "C=1\n")
            self.assertEqual(files.dropIniLines(text, lambda _, name: name == "B"), f"[HUD]\nA={blank}\n")

    def test_dropping_lines(self):
        def unwanted(section, name):
            return section == "Mobile" or name == "InputDevice"

        self.assertEqual(files.dropIniLines(GAME_CFG, unwanted), GAME_CFG.replace(
            "InputDevice=Somebody's microphone\r\n", "").replace("UserId=12345", ""))
        self.assertEqual(files.dropIniLines(INPUT_INI, unwanted), INPUT_INI)

    def test_an_edit_is_read_back_for_every_known_setting(self):
        for key in OPTIONS:
            if key.file == GAME:
                new = files.editIni(GAME_CFG, {key: "7"})
                self.assertEqual(files.iniValues(new, GAME),
                                 {**files.iniValues(GAME_CFG, GAME), key: "7"})


if __name__ == "__main__":
    unittest.main()
