"""Reading a key binding of the game from the keyboard and the mouse
(app/components/key_binding.py)."""
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QFocusEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

from app.common.game_settings_catalog import formatBinding, parseBinding
from app.components import key_binding as K

NONE, SHIFT, ALT, PAD = (Qt.NoModifier, Qt.ShiftModifier, Qt.AltModifier, Qt.KeypadModifier)
CTRL = K._MODIFIER_FLAGS["Ctrl"]
CTRL_KEY = next(key for key, name in K._MODIFIER_KEYS.items() if name == "Ctrl")


class KeyBindingTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.capture = K.KeyCapture(("q",))
        self.addCleanup(self.capture.deleteLater)
        self.slots = []
        self.capture.captured.connect(lambda: self.slots.append(self.capture.slot))

    def key(self, key, modifiers=NONE, kind=QEvent.KeyPress, repeat=False, code=None):
        event = (QKeyEvent(kind, key, modifiers, "", repeat) if code is None
                 else QKeyEvent(kind, key, modifiers, 0, code, 0, "", repeat))
        self.assertTrue(self.capture.event(event))

    def mouse(self, button, modifiers=NONE):
        self.capture.event(QMouseEvent(QEvent.MouseButtonPress, QPointF(5, 5), QPointF(5, 5),
                                       button, button, modifiers))

    def test_keys(self):
        for key, modifiers, slot in (
                (Qt.Key_Q, NONE, ("q",)), (Qt.Key_F5, NONE, ("F5",)),
                (Qt.Key_Tab, NONE, ("Tab",)), (Qt.Key_Backtab, SHIFT, ("Shift", "Tab")),
                (Qt.Key_Escape, NONE, ("Esc",)), (Qt.Key_Space, NONE, ("Space",)),
                (Qt.Key_Q, CTRL | ALT | SHIFT, ("Shift", "Ctrl", "Alt", "q")),
                # the number pad has keys of its own; the arrow keys only carry its mark
                (Qt.Key_5, PAD, ("Num5",)), (Qt.Key_Enter, PAD, ("NumEnter",)),
                (Qt.Key_Up, PAD, ("Up Arrow",))):
            with self.subTest(slot=slot):
                self.slots.clear()
                self.key(key, modifiers)
                self.assertEqual(self.slots, [slot])
                # what is written to the file reads back as the same key
                self.assertEqual(parseBinding(formatBinding([slot])), [slot])

    def test_every_token_can_be_written(self):
        tokens = {*K._KEYS.values(), *K._SHIFTED.values(), *K._NUMPAD.values(),
                  *K._WINDOWS.values(), *(f"Button {n}" for n in K._BUTTONS.values())}
        for token in tokens:
            self.assertEqual(parseBinding(formatBinding([(token,)])), [(token,)])
            self.assertTrue(K.slotText((token,)))
        self.assertEqual(set(K._SHIFTED.values()) - set(K._KEYS.values()), set())
        self.assertEqual(set(K._WINDOWS.values()) - set(K._KEYS.values()), set())
        self.assertEqual(set(K._MACOS.values()), set(K._WINDOWS.values()))
        self.assertEqual(len(K._MACOS), len(K._WINDOWS))

    def test_the_sign_on_a_key_of_another_layout_is_no_us_sign(self):
        # the key beside the left Shift of a German keyboard, unknown to a US one
        # and the one left of 1 on a British one, where Windows gives the US code to another key
        for system, code, signs in (("IS_WINDOWS", 0xE2, "<>"), ("IS_MACOS", 0x0A, "<>"),
                                    ("IS_WINDOWS", 0xDF, "`¬")):
            with mock.patch.multiple(K.platform, **{"IS_WINDOWS": False, "IS_MACOS": False, system: True}):
                self.key(Qt.Key(ord(signs[0])), code=code)
                self.key(Qt.Key(ord(signs[1])), SHIFT, code=code)
                self.assertEqual(self.slots, [])

    def test_windows_signs(self):
        with mock.patch.multiple(K.platform, IS_WINDOWS=True, IS_MACOS=False):
            self.key(Qt.Key_Semicolon, code=0xBA)
            self.key(Qt.Key_BracketRight, code=0xDD)
            self.key(Qt.Key_Colon, SHIFT, code=0xBA)
            self.key(Qt.Key_Exclam, SHIFT, code=0x31)
        self.assertEqual(self.slots, [("Semicolon",), ("]",), ("Shift", "Semicolon"), ("Shift", "1")])

    def test_macos_layouts_and_input_languages(self):
        with mock.patch.multiple(K.platform, IS_WINDOWS=False, IS_MACOS=True):
            for key, modifiers, code, slot in (
                    # French: the number row types signs, A is where Q is on a US keyboard
                    (Qt.Key_Ampersand, NONE, 0x12, ("1",)), (Qt.Key_Apostrophe, NONE, 0x15, ("4",)),
                    (Qt.Key_A, NONE, 0x0C, ("a",)), (Qt.Key_1, SHIFT, 0x12, ("Shift", "1")),
                    (Qt.Key_Semicolon, NONE, 0x2B, ("Semicolon",)), (Qt.Key_Comma, NONE, 0x2E, (",",)),
                    # Dvorak, German
                    (Qt.Key_BracketLeft, NONE, 0x1B, ("[",)), (Qt.Key_Minus, NONE, 0x2C, ("-",)),
                    # US
                    (Qt.Key_Semicolon, NONE, 0x29, ("Semicolon",)), (Qt.Key_BracketRight, NONE, 0x1E, ("]",)),
                    (Qt.Key_Exclam, SHIFT, 0x12, ("Shift", "1")), (Qt.Key_A, SHIFT, 0, ("Shift", "a")),
                    (Qt.Key_Colon, SHIFT, 0x29, ("Shift", "Semicolon")),
                    (Qt.Key_Space, SHIFT, 0x31, ("Shift", "Space")), (Qt.Key_F1, SHIFT, 0x7A, ("Shift", "F1")),
                    (Qt.Key_5, PAD, 0x57, ("Num5",)),
                    # Korean and Russian input types no Latin letters
                    (Qt.Key(0x1107), NONE, 0x0C, ("q",)), (Qt.Key(0x0424), NONE, 0x00, ("a",))):
                with self.subTest(slot=slot, code=code):
                    self.slots.clear()
                    self.key(key, modifiers, code=code)
                    self.assertEqual(self.slots, [slot])
            # a key of which only the sign with Shift is known is refused: French ; , and -
            self.slots.clear()
            for key, code in ((Qt.Key_Period, 0x2B), (Qt.Key_Question, 0x2E), (Qt.Key_Underscore, 0x18)):
                self.key(key, SHIFT, code=code)
            # and so is a letter at the place of a US sign: another key may type the sign
            for key, code in ((0xD6, 0x29), (0xDF, 0x1B), (0xC9, 0x2C), (0x042E, 0x2F)):  # Ö ß É Ю
                self.key(Qt.Key(key), code=code)
            self.key(Qt.Key_VolumeUp, code=0x48)
            self.assertEqual(self.slots, [])

    def test_the_box_shows_the_key_it_holds(self):
        self.key(CTRL_KEY, CTRL)
        self.assertIn("…", self.capture.label.text())
        self.key(Qt.Key_VolumeUp, CTRL)
        self.key(CTRL_KEY, NONE, QEvent.KeyRelease)
        self.assertEqual((self.capture.label.text(), self.slots), ("Q", []))

        self.key(CTRL_KEY, CTRL)
        self.capture.event(QFocusEvent(QEvent.FocusOut))
        self.assertEqual(self.capture.label.text(), "Q")
        self.key(CTRL_KEY, NONE, QEvent.KeyRelease)  # pressed for something else by then
        self.assertEqual(self.slots, [])

    def test_windows_takes_the_key_whatever_the_input_language_types(self):
        event = mock.Mock(**{"modifiers.return_value": CTRL, "nativeVirtualKey.return_value": 0x51,
                             "key.return_value": 0x0439})
        with mock.patch.object(K.platform, "IS_WINDOWS", True):
            self.assertEqual(K.keyToken(event), "q")

    def test_a_modifier_alone_counts_when_it_is_released(self):
        self.key(CTRL_KEY, CTRL)
        self.assertEqual(self.slots, [])
        self.key(CTRL_KEY, NONE, QEvent.KeyRelease)
        self.assertEqual(self.slots, [("Ctrl",)])

        self.slots.clear()
        self.key(Qt.Key_Shift, SHIFT)
        self.key(Qt.Key_E, SHIFT)
        self.key(Qt.Key_Shift, NONE, QEvent.KeyRelease)
        self.assertEqual(self.slots, [("Shift", "e")])

    def test_a_held_or_unknown_key_changes_nothing(self):
        self.key(Qt.Key_W, repeat=True)
        self.key(Qt.Key_VolumeUp)
        self.assertEqual((self.slots, self.capture.slot), ([], ("q",)))

    def test_mouse_buttons(self):
        self.mouse(Qt.RightButton, SHIFT)
        self.mouse(Qt.BackButton)
        self.assertEqual(self.slots, [("Shift", "Button 2"), ("Button 4",)])

    def test_the_dialog_names_the_other_settings_with_the_key(self):
        window = QWidget()
        self.addCleanup(window.deleteLater)
        box = K.KeyBindingBox("Spell 1", ("q",),
                              lambda slot: ["Open Shop"] if slot == ("p",) else [], window)
        self.assertEqual(box.usedLabel.text(), "")
        box.capture.setSlot(("p",))
        self.assertIn("Open Shop", box.usedLabel.text())
        box.capture.event(QKeyEvent(QEvent.KeyPress, Qt.Key_VolumeUp, NONE))
        self.assertIn("cannot be chosen", box.usedLabel.text())
        box.clearButton.click()
        self.assertEqual((box.slot(), box.usedLabel.text()), ((), ""))


if __name__ == "__main__":
    unittest.main()
