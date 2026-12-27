"""Key bindings of the game: their names, reading one from the keyboard or mouse, and the
dialog that asks for one."""
from PySide6.QtCore import QCoreApplication, QEvent, Qt, Signal
from PySide6.QtWidgets import QFrame, QVBoxLayout

from app.common import platform
from app.common.game_settings_catalog import MODIFIERS
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, MessageBoxBase, PushButton,
                                       SubtitleLabel, TitleLabel, isDarkTheme)

_KEYS = {
    Qt.Key_Space: "Space", Qt.Key_Tab: "Tab", Qt.Key_Backtab: "Tab", Qt.Key_Return: "Return",
    Qt.Key_Enter: "Return", Qt.Key_Backspace: "Back", Qt.Key_Escape: "Esc",
    Qt.Key_CapsLock: "CapsLock", Qt.Key_NumLock: "NumLock", Qt.Key_Home: "Home",
    Qt.Key_End: "End", Qt.Key_PageUp: "PgUp", Qt.Key_PageDown: "PgDn", Qt.Key_Delete: "Del",
    Qt.Key_Insert: "Ins", Qt.Key_Up: "Up Arrow", Qt.Key_Down: "Down Arrow",
    Qt.Key_Left: "Left Arrow", Qt.Key_Right: "Right Arrow",
    Qt.Key_Semicolon: "Semicolon", Qt.Key_Backslash: "Backslash",
    **{Qt.Key(Qt.Key_F1 + i): f"F{i + 1}" for i in range(12)},
    **{Qt.Key(Qt.Key_A + i): chr(ord("a") + i) for i in range(26)},
    **{Qt.Key(Qt.Key_0 + i): str(i) for i in range(10)},
    **{Qt.Key(ord(c)): c for c in "'`[],./-="},
}
# What a US keyboard types with Shift, and on which key
_SHIFTED = dict(zip(map(ord, '!@#$%^&*()_+{}|:"<>?~'),
                    [*"1234567890-=[]", "Backslash", "Semicolon", *"',./`"]))
_NUMPAD = {**{Qt.Key(Qt.Key_0 + i): f"Num{i}" for i in range(10)},
           Qt.Key_Plus: "Num+", Qt.Key_Minus: "Num-", Qt.Key_Asterisk: "*", Qt.Key_Slash: "Num/",
           Qt.Key_Period: "Num.", Qt.Key_Comma: "Num.", Qt.Key_Enter: "NumEnter"}
# Windows' own key codes, the same whatever the modifiers and the input language are
_WINDOWS = {**{code: chr(code).lower() for code in (*range(0x30, 0x3A), *range(0x41, 0x5B))},
            0xBA: "Semicolon", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/", 0xC0: "`",
            0xDB: "[", 0xDC: "Backslash", 0xDD: "]", 0xDE: "'"}
# macOS' key codes name the place of a key on a US keyboard
_MACOS = {**dict(zip((0x1D, 0x12, 0x13, 0x14, 0x15, 0x17, 0x16, 0x1A, 0x1C, 0x19), "0123456789")),
          **dict(zip((0x00, 0x0B, 0x08, 0x02, 0x0E, 0x03, 0x05, 0x04, 0x22, 0x26, 0x28, 0x25, 0x2E,
                      0x2D, 0x1F, 0x23, 0x0C, 0x0F, 0x01, 0x11, 0x20, 0x09, 0x0D, 0x07, 0x10, 0x06),
                     "abcdefghijklmnopqrstuvwxyz")),
          0x29: "Semicolon", 0x18: "=", 0x2B: ",", 0x1B: "-", 0x2F: ".", 0x2C: "/", 0x32: "`",
          0x21: "[", 0x2A: "Backslash", 0x1E: "]", 0x27: "'"}

_MODIFIER_KEYS = {Qt.Key_Shift: "Shift", Qt.Key_Alt: "Alt"}
_MODIFIER_FLAGS = {"Shift": Qt.ShiftModifier, "Alt": Qt.AltModifier}
# Qt on macOS calls the Command key "Control" and the Control key "Meta"
if platform.IS_MACOS:
    _MODIFIER_KEYS[Qt.Key_Meta] = "Ctrl"
    _MODIFIER_FLAGS["Ctrl"] = Qt.MetaModifier
else:
    _MODIFIER_KEYS[Qt.Key_Control] = "Ctrl"
    _MODIFIER_FLAGS["Ctrl"] = Qt.ControlModifier

_BUTTONS = {Qt.LeftButton: 1, Qt.RightButton: 2, Qt.MiddleButton: 3, Qt.BackButton: 4,
            Qt.ForwardButton: 5, Qt.ExtraButton3: 6, Qt.ExtraButton4: 7, Qt.ExtraButton5: 8}

_SYMBOLS = {"Semicolon": ";", "Backslash": "\\", "Return": "Enter", "Back": "Backspace",
            "Del": "Delete", "Ins": "Insert", "PgUp": "Page Up", "PgDn": "Page Down",
            "CapsLock": "Caps Lock", "NumLock": "Num Lock", "Up Arrow": "↑", "Down Arrow": "↓",
            "Left Arrow": "←", "Right Arrow": "→", "*": "Num *", "NumEnter": "Num Enter"}


def keyToken(event):
    """The game's name of the key of a ``QKeyEvent``, "" for a key it cannot use."""
    if event.modifiers() & Qt.KeypadModifier and event.key() in _NUMPAD:
        return _NUMPAD[event.key()]
    key, code = event.key(), event.nativeVirtualKey()
    if platform.IS_WINDOWS and code in _WINDOWS:
        return _WINDOWS[code]
    if not Qt.Key_Space < key < Qt.Key_Escape or Qt.Key_A <= key <= Qt.Key_Z:
        return _KEYS.get(key, "")
    # A key that types a sign or a letter of another alphabet. The number row, which types signs
    # on some keyboards, and other alphabets go by the place of the key. Where that is the place
    # of a sign, or the letter is a Latin one as in "ö", another key may type that sign.
    if platform.IS_WINDOWS:
        return ""
    place = _MACOS.get(code, "") if platform.IS_MACOS else ""
    if place.isdigit():
        return place
    if key > 0x7F:
        return place if key > 0x24F and len(place) == 1 and place.isalpha() else ""
    if event.modifiers() & Qt.ShiftModifier:
        # the sign is not the one the key has without Shift, which only a US keyboard tells
        return place if _SHIFTED.get(key) == place else ""
    return _KEYS.get(key, "")


def _tokenText(token):
    names = {"Button 1": QCoreApplication.translate("KeyBinding", "Left click"),
             "Button 2": QCoreApplication.translate("KeyBinding", "Right click"),
             "Button 3": QCoreApplication.translate("KeyBinding", "Middle click")}
    if token in names:
        return names[token]
    if token.startswith("Button "):
        return QCoreApplication.translate("KeyBinding", "Mouse {0}").format(token[7:])
    if token.startswith("Num") and len(token) == 4:
        return f"Num {token[3]}"
    return _SYMBOLS.get(token) or (token.upper() if len(token) == 1 else token)


def slotText(slot):
    """``("Ctrl", "q")`` -> ``Ctrl + Q``; "" for a slot without a key."""
    return " + ".join(map(_tokenText, slot))


class KeyCapture(QFrame):
    """Shows the keys pressed on it. ``slot``: the tokens; a modifier alone counts once it is
    released again. ``refused``: a key was pressed that the game cannot use."""

    captured = Signal()
    refused = Signal()

    def __init__(self, slot, parent=None):
        super().__init__(parent)
        self.slot = slot
        self._lastModifier = None
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(96)
        self.setObjectName("keyCapture")
        rgb = "255, 255, 255" if isDarkTheme() else "0, 0, 0"
        self.setStyleSheet(f"#keyCapture {{border: 1px solid rgba({rgb}, 0.2); border-radius: 6px;"
                           f" background-color: rgba({rgb}, 0.05);}}")

        self.label = TitleLabel(self)
        self.label.setAlignment(Qt.AlignCenter)
        layout = QVBoxLayout(self)
        layout.addWidget(self.label)
        self._show(slotText(slot))

    def _show(self, text):
        self.label.setText(text or "–")

    def setSlot(self, slot):
        self.slot = slot
        self._show(slotText(slot))
        self.captured.emit()

    @staticmethod
    def _held(modifiers):
        return tuple(m for m in MODIFIERS if modifiers & _MODIFIER_FLAGS[m])

    def event(self, event):
        # Here and not in keyPressEvent: Qt handles Tab, Esc and shortcuts before that.
        kind = event.type()
        if kind == QEvent.ShortcutOverride:
            event.accept()
            return True
        if kind == QEvent.KeyPress:
            if not event.isAutoRepeat():
                self._pressed(event)
            return True
        if kind == QEvent.KeyRelease:
            modifier = _MODIFIER_KEYS.get(event.key())
            if modifier and modifier == self._lastModifier and not event.isAutoRepeat():
                self._lastModifier = None
                self.setSlot((modifier,))
            elif modifier:
                self._show(slotText(self.slot))
            return True
        if kind == QEvent.FocusOut:
            self._lastModifier = None
            self._show(slotText(self.slot))
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            self.setFocus()
            if event.button() in _BUTTONS:
                self._lastModifier = None
                self.setSlot((*self._held(event.modifiers()), f"Button {_BUTTONS[event.button()]}"))
            return True
        return super().event(event)

    def _pressed(self, event):
        self._lastModifier = _MODIFIER_KEYS.get(event.key())
        held = self._held(event.modifiers())
        if self._lastModifier:
            held = tuple(m for m in MODIFIERS if m in (*held, self._lastModifier))
            self._show(slotText(held) + " + …")
            return
        token = keyToken(event)
        if token:
            self.setSlot((*held, token))
        else:
            self.refused.emit()


class KeyBindingBox(MessageBoxBase):
    """Asks for one key of a binding. ``usedBy``: slot -> names of the settings that have it;
    ``note``: more to know before choosing."""

    def __init__(self, title, slot, usedBy, parent=None, note=""):
        super().__init__(parent)
        self.usedBy = usedBy
        self.titleLabel = SubtitleLabel(title, self)
        self.titleLabel.setWordWrap(True)
        hint = self.tr("Press a key, or click in the box with a mouse button. Ctrl, Shift and Alt "
                       "can be held at the same time.")
        self.hintLabel = BodyLabel(f"{hint}\n{note}" if note else hint, self)
        self.hintLabel.setWordWrap(True)
        self.capture = KeyCapture(slot, self)
        self.usedLabel = CaptionLabel(self)
        self.usedLabel.setWordWrap(True)
        self.usedLabel.setMinimumHeight(self.usedLabel.fontMetrics().lineSpacing() * 2)
        self.usedLabel.setAlignment(Qt.AlignTop | Qt.AlignLeft)

        for widget in (self.titleLabel, self.hintLabel, self.capture, self.usedLabel):
            self.viewLayout.addWidget(widget)
        self.clearButton = PushButton(self.tr("No key"), self.buttonGroup)
        self.clearButton.setAttribute(Qt.WA_LayoutUsesWidgetRect)
        self.buttonLayout.insertWidget(1, self.clearButton, 1, Qt.AlignVCenter)
        self.widget.setFixedWidth(460)

        self.yesButton.setText(self.tr("OK"))
        self.cancelButton.setText(self.tr("Cancel"))
        # the keyboard belongs to the box: Space or Enter must not press a button
        for button in (self.yesButton, self.clearButton, self.cancelButton):
            button.setFocusPolicy(Qt.NoFocus)
        self.clearButton.clicked.connect(lambda: self.capture.setSlot(()))
        self.capture.captured.connect(self._showUsers)
        self.capture.refused.connect(
            lambda: self.usedLabel.setText(self.tr("This key cannot be chosen here.")))
        self._showUsers()
        self.capture.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        self.capture.setFocus()

    def _showUsers(self):
        names = self.usedBy(self.capture.slot) if self.capture.slot else []
        self.usedLabel.setText(
            self.tr("Also used by: {0}").format(", ".join(names)) if names else "")

    def slot(self):
        return self.capture.slot
