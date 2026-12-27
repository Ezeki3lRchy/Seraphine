"""The "Game settings" page (app/view/game_settings_interface.py) on temp folders, with a
stand-in client."""
import asyncio
import gc
import os
import re
import stat
from pathlib import Path
from unittest import mock

import qasync
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget

from app.common import game_settings as gs
from app.common import game_settings_catalog as catalog
from app.common import game_settings_names
from app.common.config import Language, cfg
from app.common.game_settings_catalog import GAME, INPUT, Key
from app.components import game_setting_rows as rows
from app.components.game_settings_dialogs import CopyNameBox, ImportBox
from app.components.key_binding import KeyBindingBox
from app.lol import game_options
from app.view import game_settings_interface as view
from tests import test_game_options  # the module only: its tests are not collected here
from tests.game_settings_fixture import PERSISTED, Folders, notRunning, persisted
from tests.layout_case import LOCALES, LayoutTestCase

SPEED = Key(GAME, "General", "GameMouseSpeed")
STAMPS = Key(GAME, "HUD", "ShowTimestamps")
SPELL = Key(INPUT, "GameEvents", "evtCastSpell1")
SHOP = Key(INPUT, "GameEvents", "evtOpenShop")

PAGE_SIZE = 1280 - 250, 720 - 48  # the page of the smallest window


class PageCase(Folders, LayoutTestCase):

    def setUp(self):
        super().setUp()
        self.setConfig(cfg.lolFolder, [self.lol])
        for patch in (mock.patch.object(gs, "isGameRunning", notRunning),
                      mock.patch.object(game_options, "TAKEN_WAIT", 0)):
            patch.start()
            self.addCleanup(patch.stop)
        self.messages = []
        self.page = self.makePage()

    def setConfig(self, item, value):
        self.addCleanup(setattr, item, "value", item.value)
        item.value = value

    def makePage(self):
        page = view.GameSettingsInterface()
        page.root = self.root
        for name in ("showError", "showWarning", "showSuccess"):
            setattr(page, name, lambda *texts, kind=name[4:]: self.messages.append((kind, *texts)))
        page.confirm = mock.Mock(return_value=True)
        page.resize(*PAGE_SIZE)
        self.act(lambda: self.show(page))
        return page

    def act(self, do):
        """Run ``do()`` and everything it starts."""
        async def main():
            do()
            while asyncio.all_tasks() - {asyncio.current_task()}:
                self.app.processEvents()  # the dialogs start from a Qt timer
                await asyncio.sleep(0)
        asyncio.run(main())
        self.app.processEvents()

    def row(self, tab, key):
        self.page.tabs.setCurrentItem(tab)
        page = self.page._pages[tab]
        if tab == "hotkeys":
            index = next(i for i, (_, groups) in enumerate(page.entries)
                         if any(key == o.key for g in groups for o in g.options))
            page.list.setCurrentRow(index)
            groups = [page.built[group] for group in page.entries[index][1]]
        else:
            groups = page.groups
        return next(r for group in groups for r in group.rows if key in r.keys)

    def copies(self):
        self.page.tabs.setCurrentItem(view.COPIES)
        return self.page._pages[view.COPIES]

    def values(self):
        return gs.load(self.folder).values

    def readOnly(self):
        return {name for name in gs.FILES if not os.stat(self.path(name)).st_mode & stat.S_IWUSR}


class ChangeTest(PageCase):

    def test_a_change_is_written_only_by_save(self):
        before = self.texts()
        row = self.row("game", SPEED)
        self.assertEqual(row.valueLabel.text(), "10")
        self.assertFalse(self.page.saveButton.isEnabled())

        row.slider.setValue(row.slider.value() + 5)
        self.assertEqual(self.page.pending, {SPEED: "15"})
        self.assertTrue(row.marked)
        self.assertIn("1", self.page.countLabel.text())
        self.assertEqual(self.texts(), before)

        self.act(self.page.saveButton.click)
        self.assertEqual(self.values()[SPEED], "15")
        self.assertEqual(self.page.pending, {})
        self.assertFalse(row.marked)
        self.assertFalse(self.page.saveButton.isEnabled())
        [(kind, _, text)] = self.messages
        self.assertEqual(kind, "Success")
        self.assertIn("Lock", text)  # the client is closed and the files are open to it

    def test_a_value_set_back_is_no_change(self):
        row = self.row("interface", STAMPS)
        row.switch.setChecked(True)
        self.assertEqual(self.page.pending, {STAMPS: "1"})
        row.switch.setChecked(False)
        self.assertEqual(self.page.pending, {})

    def test_discard(self):
        row = self.row("interface", STAMPS)
        row.switch.setChecked(True)
        self.page.discardButton.click()
        self.assertEqual(self.page.pending, {})
        self.assertFalse(row.switch.isChecked())

    def test_changes_survive_a_new_look_at_the_files(self):
        self.row("interface", STAMPS).switch.setChecked(True)
        gs.save(self.folder, {SPEED: "17"}, self.root, notRunning)
        self.act(self.page.refresh)
        self.assertEqual(self.page.pending, {STAMPS: "1"})
        self.assertEqual(self.row("game", SPEED).valueLabel.text(), "17")

    def test_nothing_is_written_while_the_game_runs(self):
        before = self.texts()
        self.row("interface", STAMPS).switch.setChecked(True)
        with mock.patch.object(gs, "isGameRunning", return_value=True):
            self.act(self.page.saveButton.click)
        self.assertEqual(self.texts(), before)
        self.assertEqual(self.page.pending, {STAMPS: "1"})
        self.assertEqual(self.messages, [
            ("Error", "Not saved", self.page.errorText("game-running"))])

    def test_a_key_binding(self):
        row = self.row("hotkeys", SPELL)
        self.assertEqual([b.text() for b in row.keyButtons], ["Q", "–"])
        row.askSlot = mock.Mock(return_value=("Ctrl", "e"))
        row.keyButtons[1].click()
        row.askSlot.assert_called_once_with(())
        self.assertEqual(self.page.pending, {SPELL: "[q],[Ctrl][e]"})
        # the same key in both places is moved
        row.askSlot.return_value = ("q",)
        row.keyButtons[1].click()
        self.assertEqual(self.page.pending, {SPELL: "[<Unbound>],[q]"})
        row.askSlot.return_value = None
        row.keyButtons[0].click()
        self.assertEqual(self.page.pending, {SPELL: "[<Unbound>],[q]"})
        self.act(self.page.saveButton.click)
        self.assertEqual(self.values()[SPELL], "[<Unbound>],[q]")

    def test_the_other_settings_with_a_key(self):
        option = catalog.OPTIONS[SPELL]
        [name] = self.page._usedBy(option, ("p",))
        self.assertIn("Open Shop", name)
        # W is a key of the other input mode only for its own settings
        self.assertEqual(len(self.page._usedBy(option, ("w",))), 1)
        self.page._onChanged(SHOP, "[o]")
        self.assertEqual(self.page._usedBy(option, ("p",)), [])

    def test_a_binding_the_files_do_not_have(self):
        key = Key(INPUT, "GameEvents", "evtCastSpell3")
        row = self.row("hotkeys", key)
        self.assertEqual(row.keyButtons[0].text(), "Default")
        # OK without a key in the dialog leaves the game's own keys alone
        row.askSlot = mock.Mock(return_value=())
        row.keyButtons[0].click()
        self.assertEqual((self.page.pending, row.keyButtons[0].text()), ({}, "Default"))
        row.askSlot.return_value = ("t",)
        row.keyButtons[1].click()
        self.assertEqual(self.page.pending, {key: "[<Unbound>],[t]"})

    def test_the_dialog_says_that_default_keys_are_replaced(self):
        for key, said in ((Key(INPUT, "GameEvents", "evtCastSpell3"), True), (SPELL, False)):
            row = self.row("hotkeys", key)
            with mock.patch.object(rows, "KeyBindingBox") as box:
                box.return_value.exec.return_value = False
                row.askSlot(())
            self.assertEqual("default" in box.call_args.args[-1], said)

    def test_a_binding_that_is_damaged(self):
        for damaged in ("[]", "q"):
            with self.subTest(damaged=damaged):
                self.messages.clear()
                self.write(PERSISTED, persisted().replace('"[q]"', f'"{damaged}"'))
                self.act(self.page.refresh)
                row = self.row("hotkeys", SPELL)
                self.assertEqual(row.keyButtons[0].text(), "Default")
                row.askSlot = mock.Mock(return_value=("e",))
                row.keyButtons[0].click()
                self.assertTrue(self.page.saveButton.isEnabled())
                self.act(self.page.saveButton.click)
                self.assertEqual(self.values()[SPELL], "[e]")
                self.assertEqual([m[0] for m in self.messages], ["Success"])

    def test_the_input_mode_changes_the_list(self):
        row = self.row("hotkeys", catalog.MOVEMENT_MODE.key)
        row.comboBox.setCurrentIndex(1)
        page = self.page._pages["hotkeys"]
        self.assertEqual(page.mode, "wasd")
        self.assertEqual(self.row("hotkeys", Key(INPUT, "WASD", "MoveUp")).keyButtons[0].text(), "W")
        self.page.discardButton.click()
        self.assertEqual(page.mode, "classic")

    def test_mute_and_resolution(self):
        volume, mute = Key(GAME, "Volume", "MasterVolume"), Key(GAME, "Volume", "MasterMute")
        self.row("sound", volume).muteButton.setChecked(True)
        self.assertEqual(self.page.pending, {mute: "1"})
        self.page.discardButton.click()

        width, height = Key(GAME, "General", "Width"), Key(GAME, "General", "Height")
        row = self.row("video", width)
        self.assertEqual(row.comboBox.currentText(), "1920 × 1080")
        row.comboBox.setCurrentIndex(row.comboBox.findData((1280, 720))
                                     if row.comboBox.findData((1280, 720)) >= 0 else 0)
        size = row.comboBox.currentData()
        self.assertEqual(self.page.pending, {width: str(size[0]), height: str(size[1])})

    def test_the_list_of_resolutions_has_no_mixed_sizes(self):
        width, height = Key(GAME, "General", "Width"), Key(GAME, "General", "Height")
        row = self.row("video", width)
        sizes = [row.comboBox.itemData(i) for i in range(row.comboBox.count())]
        for index in range(len(sizes)):
            row.comboBox.setCurrentIndex(index)
        self.page.discardButton.click()
        self.assertEqual(row.comboBox.currentData(), (1920, 1080))
        gs.save(self.folder, {width: "1111", height: "777"}, self.root, notRunning)
        self.act(self.page.refresh)
        self.assertEqual(row.comboBox.currentData(), (1111, 777))
        self.assertEqual([row.comboBox.itemData(i) for i in range(row.comboBox.count())],
                         [*sizes, (1111, 777)])

    def test_values_outside_the_known_range(self):
        scale, mode = Key(GAME, "HUD", "MinimapScale"), Key(GAME, "General", "WindowMode")
        with open(self.path("game.cfg"), "a") as f:
            f.write("\r\n[General]\r\nWindowMode=7\r\n")
        self.write("game.cfg", self.read("game.cfg").replace("WindowMode=2", "WindowMode=7"))
        self.write(PERSISTED, persisted().replace("1.8000", "9.5").replace('"10"', '"-4"'))
        self.act(self.page.refresh)
        row = self.row("interface", scale)
        self.assertEqual(row.valueLabel.text(), "100 %")
        self.assertEqual(self.row("game", SPEED).valueLabel.text(), "1")
        row = self.row("video", mode)
        self.assertEqual((row.comboBox.text(), row.comboBox.currentIndex()), ("7", -1))
        self.assertEqual(self.page.pending, {})
        # the first entry and the default can be chosen
        for index in range(row.comboBox.count()):
            row.comboBox.setCurrentIndex(index)
            self.assertEqual(row.comboBox.text(), row.comboBox.itemText(index))
            self.assertEqual(self.page.pending, {mode: row.comboBox.itemData(index)})
            self.page.discardButton.click()
            self.assertEqual(row.comboBox.text(), "7")

    def test_a_setting_of_the_mac_only(self):
        key = Key(GAME, "General", "OSXMouseAcceleration")
        for mac in (True, False):
            with mock.patch.object(rows.platform, "IS_MACOS", mac):
                self.page = self.makePage()
                self.page.tabs.setCurrentItem("game")
                shown = [row.option.key for group in self.page._pages["game"].groups
                         for row in group.rows]
            self.assertEqual(key in shown, mac)

    def test_every_row_shows_values_without_changing_them(self):
        for tab in catalog.PAGES:
            self.page.tabs.setCurrentItem(tab)
        hotkeys = self.page._pages["hotkeys"]
        for index in range(hotkeys.list.count()):
            hotkeys.list.setCurrentRow(index)
        shown = [group for name in catalog.PAGES if name != "hotkeys"
                 for group in self.page._pages[name].groups] + list(hotkeys.built.values())
        self.assertGreater(sum(len(group.rows) for group in shown), 250)
        for group in shown:
            for row in group.rows:
                option = row.option
                values = [None, option.default or None]
                if option.kind == catalog.SLIDER:
                    values += [str(option.low), str(option.high)]
                values += [value for value, _ in option.choices]
                for value in values:
                    row.showValues(lambda key, v=value: v if key == row.option.key else None,
                                   lambda key: True)
        self.assertEqual(self.page.pending, {})

    def test_what_a_control_reports_is_a_value_of_its_setting(self):
        for tab in [name for name in catalog.PAGES if name != "hotkeys"]:
            self.page.tabs.setCurrentItem(tab)
            for group in self.page._pages[tab].groups:
                for row in group.rows:
                    picked = []
                    row.changed.connect(lambda key, text: picked.append((key, text)))
                    if isinstance(row, rows.SliderRow):
                        row.slider.setValue(0)
                        row.slider.setValue(row.steps)
                    elif isinstance(row, rows.SwitchRow):
                        row.switch.setChecked(not row.switch.isChecked())
                    else:
                        for index in range(row.comboBox.count()):
                            row.comboBox.setCurrentIndex(index)
                    for key, text in picked:
                        self.assertEqual(catalog.OPTIONS[key].normal(text), text, key)
        self.act(self.page.saveButton.click)
        self.assertEqual(self.page.pending, {})


class LockTest(PageCase):

    def test_lock_save_and_unlock(self):
        self.act(lambda: self.page.lockSwitch.setChecked(True))
        self.assertEqual(self.readOnly(), set(gs.FILES))
        self.assertIn("Locked", self.page.statusLabel.text())

        self.row("interface", STAMPS).switch.setChecked(True)
        self.act(self.page.saveButton.click)
        self.assertEqual(self.values()[STAMPS], "1")
        self.assertEqual(self.readOnly(), set(gs.FILES))
        self.assertEqual(self.messages, [("Success", "Game settings saved")])

        self.act(lambda: self.page.lockSwitch.setChecked(False))
        self.assertEqual(self.readOnly(), set())
        self.assertFalse(self.page.lockSwitch.isChecked())

    def test_the_lock_of_earlier_versions(self):
        os.chmod(self.path(PERSISTED), 0o444)
        self.act(self.page.refresh)
        self.assertFalse(self.page.lockSwitch.isChecked())
        self.assertIn("Only some", self.page.statusLabel.text())
        self.assertEqual(self.readOnly(), {PERSISTED})
        self.act(lambda: self.page.lockSwitch.setChecked(True))
        self.assertEqual(self.readOnly(), set(gs.FILES))

    def test_a_failure_shows_the_real_state(self):
        with mock.patch.object(gs, "setLocked", side_effect=gs.GameSettingsError("denied")):
            self.act(lambda: self.page.lockSwitch.setChecked(True))
        self.assertFalse(self.page.lockSwitch.isChecked())
        self.assertEqual(self.messages, [("Error", "Not locked", self.page.errorText("denied"))])


class FolderTest(PageCase):

    def test_no_files(self):
        cfg.lolFolder.value = [os.path.join(self.root, "nowhere"), ""]
        self.act(self.page.refresh)
        self.assertIs(self.page.stack.currentWidget(), self.page.messagePage)
        self.assertIn("not found", self.page.messageLabel.text())
        for widget in (self.page.saveButton, self.page.lockSwitch, self.page.discardButton):
            self.assertFalse(widget.isEnabled())
        self.assertFalse(self.page.tabs.isVisible())
        # a client that connects brings its own folder
        with mock.patch.object(view, "connector", test_game_options.Client(self.path(PERSISTED))):
            self.act(lambda: self.page.setClient(self.lol))
        self.assertIsNot(self.page.stack.currentWidget(), self.page.messagePage)
        self.assertTrue(self.page.lockSwitch.isEnabled())

    def test_a_damaged_file_is_repaired_with_a_copy(self):
        gs.saveCopy(gs.load(self.folder).texts, "mine", self.root)
        before = self.texts()
        self.row("interface", STAMPS).switch.setChecked(True)  # and not saved
        self.write(PERSISTED, "{ broken")
        os.chmod(self.path(PERSISTED), 0o444)
        self.act(self.page.refresh)
        self.assertIn("damaged", self.page.statusLabel.text())
        self.assertFalse(self.page.saveButton.isEnabled())
        self.assertFalse(self.page.tabs.isVisible())
        self.assertEqual(self.read(PERSISTED), "{ broken")

        page = self.page._pages[view.COPIES]
        self.assertIs(self.page.stack.currentWidget(), page)
        for button in (page.saveButton, page.importButton, page.exportButton):
            self.assertFalse(button.isEnabled())
        self.act(page.rows[0].useButton.click)
        self.assertEqual(self.texts(), before)
        self.assertEqual(self.readOnly(), {PERSISTED})
        self.assertTrue(self.page.tabs.isVisible())
        self.assertIsNot(self.page.stack.currentWidget(), page)  # back on the tab chosen before
        self.assertTrue(self.copies().saveButton.isEnabled())
        self.assertEqual(self.page.pending, {STAMPS: "1"})

    def test_nothing_is_shown_before_the_first_look(self):
        page = view.GameSettingsInterface()
        self.addCleanup(page.deleteLater)
        self.assertTrue(page.retryButton.isHidden())
        cfg.lolFolder.value = []
        self.act(page.refresh)
        self.assertFalse(page.retryButton.isHidden())

    def test_two_installations(self):
        other = os.path.join(self.root, "Other")
        os.makedirs(os.path.join(other, "Config"))
        with open(os.path.join(other, "Config", "game.cfg"), "w") as f:
            f.write("[General]\nGameMouseSpeed=3\n[HUD]\nShowTimestamps=1\n")
        cfg.lolFolder.value = [self.lol, other]
        self.act(self.page.refresh)
        self.assertTrue(self.page.folderBox.isVisible())
        self.assertEqual(self.page.folder, self.folder)
        self.act(lambda: self.page.folderBox.setCurrentIndex(1))
        self.assertEqual(self.row("game", SPEED).valueLabel.text(), "3")
        # stays chosen
        self.act(self.page.refresh)
        self.assertEqual(self.page.folderBox.currentIndex(), 1)
        # this installation has no file for a key binding yet
        self.assertFalse(self.row("hotkeys", SPELL).isEnabled())

    def test_changes_never_go_to_another_installation(self):
        other = os.path.join(self.root, "Other")
        os.makedirs(os.path.join(other, "Config"))
        path = os.path.join(other, "Config", PERSISTED)
        Path(path).write_text(persisted(), encoding="utf-8")
        self.row("interface", STAMPS).switch.setChecked(True)
        # no folder for a moment: they stay
        cfg.lolFolder.value = []
        self.act(self.page.refresh)
        cfg.lolFolder.value = [self.lol]
        self.act(self.page.refresh)
        self.assertEqual((self.page.pending, self.messages), ({STAMPS: "1"}, []))

        with mock.patch.object(view, "connector", test_game_options.Client(path)):
            self.act(lambda: self.page.setClient(other))
            self.assertEqual((self.page.folder, self.page.pending),
                             (os.path.join(other, "Config"), {}))
            self.assertEqual([m[:2] for m in self.messages],
                             [("Warning", "Another game folder is in use now")])
        self.assertFalse(self.page.saveButton.isEnabled())

    def test_a_dialog_that_is_open_when_the_folder_changes(self):
        other = os.path.join(self.root, "Other")
        os.makedirs(os.path.join(other, "Config"))
        Path(other, "Config", PERSISTED).write_text(persisted(), encoding="utf-8")
        gs.saveCopy({PERSISTED: persisted().replace('"10"', '"5"')}, "mine", self.root)
        self.page.tabs.setCurrentItem(view.COPIES)

        client = test_game_options.Client(os.path.join(other, "Config", PERSISTED))
        client.data["game"]["General"]["GameMouseSpeed"] = 3

        def answer(source, preview):
            self.page.setClient(other)
            return {c.key: c.new for c in preview.changes}

        self.page.askChanges = answer
        before = self.texts()
        with mock.patch.object(view, "connector", client):
            for visible in (True, False):  # a hidden page does not read the new folder at once
                self.messages.clear()
                self.act(lambda: self.page.setClient(""))
                self.page.tabs.setCurrentItem(view.COPIES)
                button = self.page._pages[view.COPIES].rows[0].useButton
                with mock.patch.object(self.page, "isVisible", return_value=visible):
                    self.act(button.click)
                self.assertEqual((self.texts(), client.sent()), (before, []))
                self.assertEqual([m[0] for m in self.messages], ["Warning"])

    def test_a_save_before_the_new_folder_is_read_goes_to_the_one_shown(self):
        other = os.path.join(self.root, "Other")
        os.makedirs(os.path.join(other, "Config"))
        path = os.path.join(other, "Config", PERSISTED)
        Path(path).write_text(persisted(), encoding="utf-8")
        client = test_game_options.Client(path)
        client.data["game"]["General"]["GameMouseSpeed"] = 3
        with mock.patch.object(view, "connector", client):
            self.row("interface", STAMPS).switch.setChecked(True)
            self.page.clientFolder = other
            self.act(self.page.saveButton.click)
            self.assertEqual((self.values()[STAMPS], self.values()[SPEED]), ("1", "10"))
            self.assertEqual([m[0] for m in self.messages], ["Success"])  # nothing was discarded
            self.page.folder = self.page.lastFolder = self.folder
            self.act(lambda: self.page.lockSwitch.setChecked(True))
        self.assertEqual(self.readOnly(), set(gs.FILES))
        self.assertEqual(self.values()[SPEED], "10")
        self.assertEqual(client.sent(), [])

    def test_a_saved_change_that_the_client_undoes_can_be_saved_again(self):
        client = test_game_options.Client(self.path(PERSISTED))
        real = game_options.save

        async def save(*args, **kwargs):  # the client has loaded its settings right after it
            self.page.clientFolder = ""
            result = await real(self.folder, args[1], None, self.root)
            self.page.clientFolder = self.lol
            return result

        self.row("interface", STAMPS).switch.setChecked(True)
        with mock.patch.object(view, "connector", client), \
                mock.patch.object(game_options, "save", save):
            self.act(self.page.saveButton.click)
        self.assertEqual(self.page.pending, {STAMPS: "1"})
        self.assertTrue(self.page.saveButton.isEnabled())

    def test_a_key_dialog_that_is_open_when_the_files_are_read_again(self):
        row = self.row("hotkeys", SPELL)

        def answer(slot):
            self.write(PERSISTED, content)
            self.act(self.page.refresh)
            return ("t",)

        row.askSlot = answer
        for content in (persisted().replace('"[q]"', '"[z]"'), "{ broken"):
            row.keyButtons[1].click()
            self.assertEqual(self.page.pending, {})
        self.assertEqual(self.page._usedBy(catalog.OPTIONS[SPELL], ("p",)), [])

    def test_a_key_dialog_closes_with_its_folder(self):
        other = os.path.join(self.root, "Other")
        os.makedirs(os.path.join(other, "Config"))
        Path(other, "Config", PERSISTED).write_text(persisted(), encoding="utf-8")
        row, window = self.row("hotkeys", SPELL), self.page.window()

        def change():
            [box] = window.findChildren(KeyBindingBox)
            box.capture.setSlot(("t",))
            cfg.lolFolder.value = [other]
            self.act(self.page.refresh)
            late.start(2000)

        def accept():
            for box in window.findChildren(KeyBindingBox):
                box.accept()

        late = QTimer(interval=2000, singleShot=True)  # only when nothing closed the dialog
        late.timeout.connect(accept)
        QTimer.singleShot(50, change)
        row.keyButtons[1].click()
        self.assertTrue(late.isActive())
        late.stop()
        self.assertEqual(self.page.folder, os.path.join(other, "Config"))
        self.assertEqual(self.page.pending, {})

    def test_a_hidden_row_is_up_to_date(self):
        row = self.row("hotkeys", SPELL)
        self.write(PERSISTED, persisted().replace('"[q]"', '"[z]"'))
        self.row("hotkeys", catalog.MOVEMENT_MODE.key)
        self.act(self.page.refresh)
        self.assertEqual(row.keyButtons[0].text(), "Z")

    def test_one_folder_written_in_two_ways(self):
        link = os.path.join(self.root, "LINK")
        os.makedirs(self.root, exist_ok=True)
        try:
            os.symlink(self.lol, link, target_is_directory=True)
        except OSError:
            self.skipTest("links need extra rights on Windows")
        self.row("interface", STAMPS).switch.setChecked(True)
        cfg.lolFolder.value = [link, self.lol]
        self.act(self.page.refresh)
        self.assertEqual((self.page.pending, self.messages), ({STAMPS: "1"}, []))
        self.assertFalse(self.page.folderBox.isVisible())
        self.page.clientFolder = self.lol
        self.assertIs(self.page._client(self.page.folder), view.connector)

    def test_an_old_answer_is_dropped(self):
        real, calls = game_options.load, []

        async def main():
            gate = asyncio.Event()

            async def load(folder, client):
                calls.append(folder)
                if len(calls) == 1:
                    await gate.wait()
                return await real(folder, client)

            with mock.patch.object(game_options, "load", load):
                old = asyncio.ensure_future(self.page.reload())
                await asyncio.sleep(0)
                gs.save(self.folder, {SPEED: "12"}, self.root, notRunning)
                await self.page.reload()
                shown = self.page.options
                gate.set()
                await old
            self.assertIs(self.page.options, shown)

        asyncio.run(main())
        self.assertEqual(self.row("game", SPEED).valueLabel.text(), "12")


class ClientTest(PageCase):

    def setUp(self):
        super().setUp()
        self.client = test_game_options.Client(self.path(PERSISTED))
        patch = mock.patch.object(view, "connector", self.client)
        patch.start()
        self.addCleanup(patch.stop)
        self.act(lambda: self.page.setClient(self.lol))

    def test_a_save_reaches_the_client(self):
        self.assertIn("client is open", self.page.statusLabel.text())
        self.row("interface", STAMPS).switch.setChecked(True)
        self.act(self.page.saveButton.click)
        self.assertIs(self.client.data["game"]["HUD"]["ShowTimestamps"], True)
        self.assertEqual(self.values()[STAMPS], "1")
        self.assertEqual(self.messages, [("Success", "Game settings saved")])

    def test_the_client_refuses(self):
        self.client.takes = False
        self.row("interface", STAMPS).switch.setChecked(True)
        with mock.patch.object(self.client, "reloadGameOptions", mock.AsyncMock()):
            self.act(self.page.saveButton.click)
        self.assertEqual(self.messages[0][0], "Warning")

    def test_the_lock_keeps_what_the_client_has(self):
        self.client.data["game"]["General"]["GameMouseSpeed"] = 16  # not in the file yet
        self.act(self.page.refresh)
        self.assertEqual(self.row("game", SPEED).valueLabel.text(), "16")
        self.act(lambda: self.page.lockSwitch.setChecked(True))
        self.assertEqual(self.values()[SPEED], "16")
        self.assertEqual(self.row("game", SPEED).valueLabel.text(), "16")

    def test_the_client_goes_away(self):
        self.act(lambda: self.page.setClient(""))
        self.assertNotIn("client is open", self.page.statusLabel.text())
        self.assertEqual(self.page.folder, self.folder)


class CopiesTest(PageCase):

    def names(self):
        return [row.copy["name"] for row in self.copies().rows if not row.copy["auto"]]

    def saveCopy(self, name):
        self.page.askName = mock.Mock(return_value=name)
        self.act(self.copies().saveButton.click)

    def test_save_use_and_delete_a_copy(self):
        self.saveCopy("ranked")
        self.assertEqual(self.names(), ["ranked"])
        gs.save(self.folder, {SPEED: "18", STAMPS: "1"}, self.root, notRunning)
        self.act(self.page.refresh)

        [row] = [row for row in self.copies().rows if row.copy["name"] == "ranked"]
        self.page.askChanges = mock.Mock(return_value=None)
        before = self.texts()
        self.act(row.useButton.click)
        self.assertEqual(self.texts(), before)  # cancelled

        self.page.askChanges = lambda source, preview: {c.key: c.new for c in preview.changes}
        self.act(row.useButton.click)
        self.assertEqual((self.values()[SPEED], self.values()[STAMPS]), ("10", "0"))
        self.act(row.useButton.click)
        self.assertEqual(self.messages[-1][1], "Nothing to change")

        self.page.confirm.return_value = False
        self.act(row.deleteButton.click)
        self.assertEqual(self.names(), ["ranked"])
        self.page.confirm.return_value = True
        self.act(row.deleteButton.click)
        self.assertEqual(self.names(), [])

    def test_a_name_that_is_taken_is_asked_about(self):
        self.saveCopy("ranked")
        gs.save(self.folder, {SPEED: "18"}, self.root, notRunning)
        self.page.confirm.return_value = False
        self.saveCopy("ranked")
        path = os.path.join(gs.copyDir(self.root), "ranked.json")
        self.assertEqual(gs.fromTexts(gs.unpack(gs._read(path))).values[SPEED], "10")
        self.page.confirm.return_value = True
        self.saveCopy("ranked")
        self.assertEqual(gs.fromTexts(gs.unpack(gs._read(path))).values[SPEED], "18")

    def test_the_rest_of_the_app_goes_on_while_a_dialog_is_open(self):
        """With the real dialogs, on the event loop of the app."""
        del self.page.confirm
        page, ticks, errors = self.copies(), [], []
        self.saveCopy("mine")
        del self.page.askName
        page.rows[0].copy["auto"] = True  # asks before it is used
        loop = qasync.QEventLoop(self.app)
        loop.set_exception_handler(lambda _, context: errors.append(context["message"]))

        async def tick():
            while True:
                ticks.append(1)
                await asyncio.sleep(.001)

        def close(count, tries=400):
            # by class: a dialog that was closed waits for its deletion
            boxes = [box for box in self.page.window().findChildren(view.CopyNameBox)
                     + self.page.window().findChildren(view.MessageBox) if box.isVisible()]
            waits = not boxes or len(ticks) < count + 5
            if waits and tries:
                QTimer.singleShot(5, lambda: close(count, tries - 1))
                return
            if waits:
                errors.append("the other task stands still")
                loop.stop()
            for box in boxes:
                box.reject()

        async def main():
            other = asyncio.ensure_future(tick())
            for button in (page.saveButton, page.rows[0].useButton, page.rows[0].deleteButton):
                before = len(ticks)
                QTimer.singleShot(0, button.click)
                QTimer.singleShot(5, lambda n=before: close(n))
                await asyncio.sleep(.02)
                while asyncio.all_tasks() - {asyncio.current_task(), other}:
                    await asyncio.sleep(.002)
            count = len(ticks)
            await asyncio.sleep(.02)
            self.assertGreater(len(ticks), count)
            other.cancel()

        with loop:
            try:
                loop.run_until_complete(main())
            except RuntimeError as e:  # stopped by close()
                errors.append(str(e))
        loop = None
        gc.collect()  # its timers must be deleted in this thread
        self.assertEqual(errors, [])

    def test_the_file_dialogs_start_in_the_users_documents(self):
        folder = view.documentsFolder()
        self.assertTrue(os.path.isabs(folder))
        with mock.patch.object(view.QFileDialog, "getSaveFileName", return_value=("", "")) as save, \
                mock.patch.object(view.QFileDialog, "getOpenFileName", return_value=("", "")) as read:
            self.page.askSavePath("mine")
            self.page.askOpenPath()
        self.assertEqual(save.call_args.args[2], os.path.join(folder, "mine.json"))
        self.assertEqual(read.call_args.args[2], folder)

    def test_only_a_usable_name_can_be_saved(self):
        box = CopyNameBox("mine", self.page)
        for name, usable in (("...", False), ("_", False), ("", False), (" a ", True), ("_a", True)):
            box.lineEdit.setText(name)
            self.assertEqual(box.yesButton.isEnabled(), usable, name)

    def test_automatic_copies_of_one_minute_can_be_told_apart(self):
        times = [view.copyTime({"auto": auto, "time": t}) for auto in (True, False) for t in (60, 61)]
        self.assertEqual(len(set(times)), 3)

    def test_restore_puts_the_exact_files_back(self):
        before = self.texts()
        self.row("interface", STAMPS).switch.setChecked(True)
        self.act(self.page.saveButton.click)
        self.assertNotEqual(self.texts(), before)
        [row] = self.copies().rows
        self.assertTrue(row.copy["auto"])
        self.act(row.useButton.click)
        self.assertEqual(self.texts(), before)
        self.assertEqual(len(self.copies().rows), 2)

    def test_export_and_import(self):
        path = os.path.join(self.root, "for a friend.json")
        os.makedirs(self.root, exist_ok=True)
        self.page.askSavePath = mock.Mock(return_value=path)
        self.act(self.copies().exportButton.click)
        self.assertNotIn("Somebody", Path(path).read_text(encoding="utf-8"))

        gs.save(self.folder, {SPEED: "18"}, self.root, notRunning)
        self.act(self.page.refresh)
        self.page.askOpenPath = mock.Mock(return_value=path)
        asked = []

        def take(source, preview):
            asked.append((source, preview.changes))
            return {c.key: c.new for c in preview.changes}

        self.page.askChanges = take
        self.act(self.copies().importButton.click)
        self.assertEqual(asked, [("for a friend.json", [gs.Change(SPEED, "18", "10")])])
        self.assertEqual(self.values()[SPEED], "10")

    def test_other_files_are_refused_and_change_nothing(self):
        os.makedirs(self.root, exist_ok=True)
        path = os.path.join(self.root, "notes.json")
        self.page.askOpenPath = mock.Mock(return_value=path)
        self.page.askChanges = mock.Mock()
        before = self.texts()
        for text, reason in (("[1, 2]", "unrelated"), ("{ broken", "invalid"), ("", "unrelated")):
            with open(path, "w") as f:
                f.write(text)
            self.messages.clear()
            self.act(self.copies().importButton.click)
            self.assertEqual(self.messages, [
                ("Error", "Not imported", self.page.errorText(reason))])
        self.page.askChanges.assert_not_called()
        self.assertEqual(self.texts(), before)

    def test_unsaved_changes_come_first(self):
        self.row("interface", STAMPS).switch.setChecked(True)
        page = self.copies()
        self.page.askName = self.page.askOpenPath = self.page.askSavePath = mock.Mock()
        for button in (page.saveButton, page.importButton, page.exportButton):
            self.messages.clear()
            self.act(button.click)
            self.assertEqual(self.messages[0][0], "Warning")
        self.page.askName.assert_not_called()

    def test_the_import_dialog_takes_the_ticked_pages(self):
        settings = gs.load(self.folder)
        preview = gs.preview(settings, {SPEED: "12", STAMPS: "1", SHOP: "[o]",
                                        Key(GAME, "General", "NewKeyOfAPatch"): "c"})
        self.assertEqual(len(preview.changes), 4)
        box = ImportBox("file.json", preview, self.page)
        self.assertEqual(set(box.boxes), {"hotkeys", "game", "interface", "other"})
        self.assertEqual(len(box.changes()), 4)
        box.boxes["hotkeys"].setChecked(False)
        box.boxes["other"].setChecked(False)
        self.assertEqual(box.changes(), {SPEED: "12", STAMPS: "1"})
        for tick in box.boxes.values():
            tick.setChecked(False)
        self.assertFalse(box.yesButton.isEnabled())


class LookTest(PageCase):

    def assertInside(self, widget, outer):
        left = widget.mapTo(outer, widget.rect().topLeft()).x()
        self.assertGreaterEqual(left, 0, widget)
        self.assertLessEqual(left + widget.width(), outer.width(), widget)

    def test_every_language_fits_the_smallest_window(self):
        gs.saveCopy(gs.load(self.folder).texts, "W" * gs.MAX_NAME, self.root)
        gs.saveAutoCopy(gs.load(self.folder).texts, self.root)
        for code in LOCALES:
            name = next(l for l in Language if l.code == code).locale().name()
            with self.subTest(language=code), self.translated(code), \
                    mock.patch.object(game_settings_names, "LANGUAGE", name):
                self.page = page = self.makePage()
                self.assertEqual(page.width(), PAGE_SIZE[0])
                for widget in (page.saveButton, page.lockSwitch, page.tabs):
                    self.assertInside(widget, page)
                    self.assertGreaterEqual(widget.width(), widget.minimumSizeHint().width())
                for tab in (*catalog.PAGES, view.COPIES):
                    page.tabs.setCurrentItem(tab)
                    self.app.processEvents()
                    shown = page._pages[tab]
                    scroll = shown.page if tab == "hotkeys" else shown
                    if tab == "hotkeys":
                        shown.list.setCurrentRow(1)
                        self.app.processEvents()
                    self.assertEqual(scroll.horizontalScrollBar().maximum(), 0, tab)
                    for row in scroll.view.findChildren(rows.OptionRow):
                        label = row.nameLabel
                        if label.isVisible():
                            self.assertGreaterEqual(
                                label.height(), label.heightForWidth(label.width()), label.text())
                            self.assertInside(row, scroll.viewport())
                for row in shown.rows:
                    self.assertLess(row.nameLabel.geometry().right(), row.useButton.x())
                    self.assertInside(row.deleteButton, scroll.viewport())

    def test_both_themes_give_the_texts_a_colour(self):
        for theme in ("light", "dark"):
            sheet = Path(f"app/resource/qss/{theme}/game_settings_interface.qss").read_text()
            rule = re.search(r"^QLabel \{([^}]*)\}", sheet, re.M)
            self.assertIn(" color:", rule[1])

    def test_the_texts_of_settings_and_values(self):
        volume, mute = Key(GAME, "Volume", "MasterVolume"), Key(GAME, "Volume", "MasterMute")
        for key, text, shown in (
                (volume, "0.3", "30 %"), (mute, "1", "On"), (SPEED, "12", "12"),
                (Key(GAME, "General", "EnableAudio"), "0", "On"),  # "Disable All Sound"
                (SPELL, "[Ctrl][q],[Button 5]", "Ctrl + Q, Mouse 5"),
                (SPELL, "[<Unbound>]", "No key"), (SPELL, None, "Default"),
                (Key(GAME, "General", "WindowMode"), "2", "Borderless"),
                (Key(GAME, "X", "Y"), "z", "z")):
            self.assertEqual(rows.valueText(key, text), shown)
        names = [rows.optionText(key) for key in catalog.OPTIONS]
        self.assertEqual(rows.optionText(Key(GAME, "X", "Y")), "X: Y")
        doubles = {name for name in names if names.count(name) > 1}
        # the two sides of the resolution
        self.assertEqual(doubles, {rows.optionText(Key(GAME, "General", "Width"))})

    def test_the_header_keeps_its_height(self):
        self.assertIsInstance(self.page.stack.currentWidget(), QWidget)
        self.assertLess(self.page.stack.y(), 170)
