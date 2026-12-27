"""The list of League settings the app knows (app/common/game_settings_catalog.py) and the
names file built for it by tools/build_game_settings_names.py."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from app.common import game_settings_catalog as catalog
from app.common.config import Language
from app.common.game_settings_catalog import GAME, INPUT, OPTIONS, PAGES, Key

ROOT = pathlib.Path(__file__).resolve().parent.parent
NAMES = ROOT / "app" / "resource" / "options" / "names.json"


def option(section, name, file=GAME):
    return OPTIONS[Key(file, section, name)]


class ValuesTest(unittest.TestCase):

    def test_every_default_is_a_value_of_its_setting(self):
        for key, o in OPTIONS.items():
            if o.kind not in (catalog.BINDING, catalog.RESOLUTION):
                self.assertEqual(o.normal(o.default), o.default, key)

    def test_sliders(self):
        scale, speed = option("HUD", "MinimapScale"), option("General", "GameMouseSpeed")
        self.assertEqual([scale.normal(v) for v in ("1.8", " 3 ", "0", "3.01", "-1", "x", "", "nan", None)],
                         ["1.8000", "3.0000", "0.0000", None, None, None, None, None, None])
        self.assertEqual([speed.normal(v) for v in ("10", "10.0000", "0", "21")],
                         ["10", "10", None, None])

    def test_switches_and_choices(self):
        self.assertEqual([option("HUD", "ShowTimestamps").normal(v) for v in ("0", "1", "2", "true")],
                         ["0", "1", None, None])
        cap = option("Performance", "FrameCapType")
        self.assertEqual([cap.normal(v) for v in ("10", "2", "11", "")], ["10", "2", None, None])

    def test_resolution(self):
        width = option("General", "Width")
        self.assertEqual([width.normal(v) for v in ("1920", "0", "-5", "99", "123456", "19x20")],
                         ["1920", None, None, None, None, None])
        self.assertEqual(width.height, Key(GAME, "General", "Height"))


class BindingTest(unittest.TestCase):

    def test_reads_what_the_game_writes(self):
        for text, slots in (
                ("[q]", [("q",)]), ("[Ctrl][q]", [("Ctrl", "q")]),
                ("[p],[Button 4]", [("p",), ("Button 4",)]),
                ("[Alt][Shift][F1]", [("Shift", "Alt", "F1")]),
                ("[,]", [(",",)]), ("[,],[,]", [(",",), (",",)]), ("[]]", [("]",)]),
                ("[[]", [("[",)]), ("[[],[]]", [("[",), ("]",)]), ("[Num Lock]", [("Num Lock",)]),
                ("", [()]), ("[<Unbound>]", [()]), ("[ ]", [()]), ("[q],", [("q",)]),
                ("[<Unbound>],[q]", [(), ("q",)]), ("[a],[b],[c]", [("a",), ("b",), ("c",)])):
            with self.subTest(text=text):
                self.assertEqual(catalog.parseBinding(text), slots)

    def test_refuses_the_rest(self):
        for text in ("q", "[q", "q]", "[q]w", "[q] [w]", "[]", "[a\nb]", "[" + "x" * 30 + "]"):
            self.assertIsNone(catalog.parseBinding(text), text)

    def test_writing_reads_back(self):
        for slots in ([("q",)], [("Ctrl", "q"), ("Button 4",)], [(), (",",)], [("]",), ("[",)], [()]):
            self.assertEqual(catalog.parseBinding(catalog.formatBinding(slots)), slots)
        self.assertEqual(catalog.formatBinding([(), ()]), "[<Unbound>]")
        self.assertEqual(catalog.formatBinding([("q",), ()]), "[q]")

    def test_same(self):
        shop = option("GameEvents", "evtOpenShop", INPUT)
        self.assertTrue(shop.same("[Shift][Ctrl][p]", "[Ctrl][Shift][p],[<Unbound>]"))
        self.assertFalse(shop.same("[p]", "[Shift][p]"))
        # a damaged value is only the same as itself
        for text in ("p", "[]", "[q], [w]"):
            self.assertFalse(shop.same(text, "[p]") or shop.same("[p]", text) or shop.same(text, "x"))
            self.assertTrue(shop.same(text, text))


class CatalogTest(unittest.TestCase):

    def test_every_setting_has_one_place(self):
        shown = [o.key for groups in PAGES.values() for g in groups for o in g.options]
        self.assertEqual(len(shown), len(set(shown)))
        self.assertTrue(set(shown) <= set(OPTIONS))
        self.assertEqual({catalog.pageOf(key) for key in OPTIONS}, set(PAGES))
        self.assertEqual(catalog.pageOf(Key(INPUT, "GameEvents", "evtNew")), "hotkeys")
        self.assertEqual(catalog.pageOf(Key(GAME, "TFT", "New")), catalog.OTHER)

    def test_a_group_has_no_name_twice(self):
        for groups in PAGES.values():
            for group in groups:
                labels = [o.label for o in group.options]
                self.assertEqual(len(labels), len(set(labels)), group.label)

    def test_what_belongs_to_the_account(self):
        self.assertTrue(catalog.isAccountSetting(Key(INPUT, "Anything", "x")))
        self.assertTrue(catalog.isAccountSetting(Key(GAME, "HUD", "x")))
        self.assertTrue(catalog.isAccountSetting(Key(GAME, "General", "CameraMode")))
        for name in ("WindowMode", "Width", "WaitForVerticalSync"):
            self.assertFalse(catalog.isAccountSetting(Key(GAME, "General", name)))
        self.assertFalse(catalog.isAccountSetting(Key(GAME, "Performance", "ShadowQuality")))


class NamesTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location(
            "build_game_settings_names", ROOT / "tools" / "build_game_settings_names.py")
        cls.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.tool)

    def test_the_bundled_file_has_every_name_in_every_language(self):
        with open(NAMES, encoding="utf-8") as f:
            data = json.load(f)
        self.assertRegex(data["patch"], r"^\d+\.\d+$")
        self.assertEqual(set(data["names"]), {l.code for l in Language if l is not Language.AUTO})
        for code, names in data["names"].items():
            self.assertEqual(set(names), catalog.labels(), code)
            for key, text in names.items():
                self.assertTrue(text.strip(), (code, key))
                self.assertNotRegex(text, r"[<>@%]", (code, key))

    def test_the_folder_is_part_of_the_build(self):
        # the build specs leave out folders of app/resource whose name starts with "game"
        self.assertFalse(NAMES.parent.name.startswith("game"))
        for name in ("Seraphine.spec", "Seraphine.win.spec"):
            self.assertIn("startswith('game')", (ROOT / name).read_text(encoding="utf-8"))

    def run_tool(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            return self.tool.main(list(args)), output.getvalue()

    def test_the_tool(self):
        self.assertEqual(self.tool.clean("<b>Drag</b> Scroll:  "), "Drag Scroll")
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(self.tool, "neededKeys", return_value=["options_a", "options_b"]):
            out = os.path.join(folder, "names.json")
            for name in self.tool.LANGUAGES.values():
                with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as f:
                    json.dump({"entries": {"Options_A": f"{name} <i>one</i>", "options_b": "two",
                                           "other": "x"}}, f)
            args = ("--tables", folder, "--version", "1.2", "--out", out)
            self.assertEqual(self.run_tool(*args)[0], 0)
            with open(out, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["patch"], "1.2")
            self.assertEqual(data["names"]["fr_FR"], {"options_a": "fr_fr one", "options_b": "two"})

            os.remove(out)
            with open(os.path.join(folder, "ko_kr.json"), "w", encoding="utf-8") as f:
                json.dump({"entries": {"options_a": "x", "options_b": " "}}, f)
            code, output = self.run_tool(*args)
            self.assertEqual((code, os.path.exists(out)), (1, False))
            self.assertIn("ko_KR: no text for options_b", output)


if __name__ == "__main__":
    unittest.main()
