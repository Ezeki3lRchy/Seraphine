"""One row per in-game setting: its name on the left, the control for its value on the right.

A row shows a value of the game's files (``setValue(text)``; None: the files do not have it)
and emits ``changed(Key, text)`` when the user picks another one."""
import re

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget

from app.common import game_settings_catalog as catalog
from app.common import platform
from app.common.game_settings_names import nameOf
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, FluentIcon, IndicatorPosition,
                                       PushButton, SimpleCardWidget, Slider, StrongBodyLabel,
                                       SwitchButton, ToggleToolButton, themeColor)
from app.components.elided_text import ElidedComboBox
from app.components.key_binding import KeyBindingBox, slotText

CONTROL_WIDTH = 220
KEY_WIDTH = 128
QUICK_WIDTH = 100

RESOLUTIONS = ((1280, 720), (1366, 768), (1600, 900), (1680, 1050), (1920, 1080), (1920, 1200),
               (2560, 1080), (2560, 1440), (2560, 1600), (3440, 1440), (3840, 2160))


def optionText(key):
    """The full name of a setting where its group is not in sight."""
    option = catalog.OPTIONS.get(key)
    if option is None:
        return f"{key.section}: {key.name}"
    text = f"{nameOf(catalog.groupLabelOf(key))}: {nameOf(option.label)}"
    if key.section == "Quickbinds":
        text += f" ({nameOf('options_hotkeys_additionalhotkeys_quickcast_label')})"
    elif key in catalog.MUTES.values():
        text += f" ({QCoreApplication.translate('OptionRow', 'Mute')})"
    elif key.section == "WASD":
        text += f" – {nameOf(catalog.WASD_LABEL)}"
    return text


def valueText(key, text):
    """A value of a setting as the page shows it."""
    if text is None:
        return QCoreApplication.translate("OptionRow", "Default")
    option = catalog.OPTIONS.get(key)
    if option is None or option.normal(text) is None:
        return text
    if option.kind == catalog.SWITCH:
        return (QCoreApplication.translate("OptionRow", "On") if (text == "1") != option.inverted
                else QCoreApplication.translate("OptionRow", "Off"))
    if option.kind == catalog.CHOICE:
        return nameOf(dict(option.choices)[option.normal(text)])
    if option.kind == catalog.SLIDER:
        return _stepText(option, _step(option, text))
    if option.kind == catalog.BINDING:
        slots = [slotText(slot) for slot in catalog.parseBinding(text)]
        return ", ".join(filter(None, slots)) or QCoreApplication.translate("OptionRow", "No key")
    return text


# One step of a slider is one step of the number shown.
def _steps(option):
    return round(option.high - option.low) if option.integer else option.shown


def _step(option, text):
    # a value outside the range is shown as the nearest end
    known = text is not None and re.fullmatch(catalog.NUMBER, text.strip())
    value = min(max(float(text if known else option.default), option.low), option.high)
    return round((value - option.low) * _steps(option) / (option.high - option.low))


def _stepText(option, step):
    return str(round(option.low) + step) if option.integer else f"{step} %"


class _Slider(Slider):
    """The page scrolls when the wheel turns over a slider; its value stays."""

    def wheelEvent(self, event):
        event.ignore()


class OptionRow(QWidget):
    changed = Signal(object, str)  # Key, text

    def __init__(self, option, parent=None):
        super().__init__(parent)
        self.option = option
        self.keys = [option.key]
        self.marked = False
        self._showing = False  # the controls report the values put into them, too

        self.nameLabel = BodyLabel(nameOf(option.label), self)
        self.nameLabel.setWordWrap(True)
        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(20, 5, 20, 5)
        self.hBoxLayout.setSpacing(12)
        self.hBoxLayout.addWidget(self.nameLabel, 1)
        self.setMinimumHeight(44)

    def showValues(self, values, usable):
        """Show ``values`` (Key -> text, None when absent); ``usable``: Key -> whether one of
        the game's files takes the setting."""
        self._showing = True
        self.setValues({key: values(key) for key in self.keys})
        self._showing = False
        self.setEnabled(all(map(usable, self.keys)))
        self.setToolTip("" if self.isEnabled() else QCoreApplication.translate(
            "OptionRow", "The game keeps this setting in a file that is not there yet. "
                         "Play one game first."))

    def setValues(self, values):
        for key, text in values.items():
            self.setValue(key, text)

    def pick(self, key, text):
        if not self._showing:
            self.changed.emit(key, text)

    def setMarked(self, marked):
        """The accent bar of a change that is not saved."""
        if marked != self.marked:
            self.marked = marked
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.marked:
            QPainter(self).fillRect(9, self.height() // 2 - 9, 3, 18, themeColor())


class SwitchRow(OptionRow):

    def __init__(self, option, parent=None):
        super().__init__(option, parent)
        self.switch = SwitchButton(self, IndicatorPosition.RIGHT)
        self.hBoxLayout.addWidget(self.switch, 0, Qt.AlignRight)
        self.switch.checkedChanged.connect(self._picked)

    def _picked(self, on):
        self.pick(self.option.key, "1" if on != self.option.inverted else "0")

    def setValue(self, key, text):
        self.switch.setChecked(((text or self.option.default) == "1") != self.option.inverted)


class SliderRow(OptionRow):

    def __init__(self, option, parent=None):
        super().__init__(option, parent)
        self.muteKey = catalog.MUTES.get(option.key)
        if self.muteKey:
            self.keys.append(self.muteKey)
            self.muteButton = ToggleToolButton(FluentIcon.MUTE, self)
            self.muteButton.setFixedSize(32, 32)
            self.muteButton.setToolTip(QCoreApplication.translate("OptionRow", "Mute"))
            self.muteButton.toggled.connect(
                lambda on: self.pick(self.muteKey, "1" if on else "0"))
            self.hBoxLayout.addWidget(self.muteButton)
        self.steps = _steps(option)
        self.valueLabel = BodyLabel(self)
        self.valueLabel.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.valueLabel.setFixedWidth(44)
        self.slider = _Slider(Qt.Horizontal, self)
        self.slider.setRange(0, self.steps)
        self.slider.setPageStep(max(1, self.steps // 10))
        self.slider.setFixedWidth(CONTROL_WIDTH - 56)
        self.hBoxLayout.addWidget(self.valueLabel)
        self.hBoxLayout.addWidget(self.slider)
        self.slider.valueChanged.connect(self._picked)

    def _text(self, step):
        o = self.option
        value = o.low + step * (o.high - o.low) / self.steps
        return str(round(value)) if o.integer else f"{value:.4f}"

    def _picked(self, step):
        self.valueLabel.setText(_stepText(self.option, step))
        self.pick(self.option.key, self._text(step))

    def setValue(self, key, text):
        if key == self.muteKey:
            self.muteButton.setChecked(text == "1")
            return
        step = _step(self.option, text)
        self.slider.setValue(step)
        self.valueLabel.setText(_stepText(self.option, step))


def _choose(comboBox, index, text):
    """Select an entry, or show ``text`` with none selected (-1)."""
    comboBox.setCurrentIndex(index)
    if index < 0:
        comboBox.setPlaceholderText(text)


class ChoiceRow(OptionRow):

    def __init__(self, option, parent=None):
        super().__init__(option, parent)
        self.comboBox = ElidedComboBox(self)
        self.comboBox.setFixedWidth(CONTROL_WIDTH)
        for value, label in option.choices:
            self.comboBox.addItem(nameOf(label), userData=value)
        self.hBoxLayout.addWidget(self.comboBox)
        self.comboBox.currentIndexChanged.connect(self._picked)

    def _picked(self, index):
        self.pick(self.option.key, self.comboBox.itemData(index))

    def setValue(self, key, text):
        value = self.option.default if text is None else self.option.normal(text)
        _choose(self.comboBox, self.comboBox.findData(value), text)


class ResolutionRow(OptionRow):

    def __init__(self, option, parent=None):
        super().__init__(option, parent)
        self.keys.append(option.height)
        self._reporting = False
        self.comboBox = ElidedComboBox(self)
        self.comboBox.setFixedWidth(CONTROL_WIDTH)
        self.hBoxLayout.addWidget(self.comboBox)
        screen = QApplication.primaryScreen()
        ratio = screen.devicePixelRatio()
        own = (round(screen.size().width() * ratio), round(screen.size().height() * ratio))
        for size in sorted({own, *(s for s in RESOLUTIONS if s[0] <= own[0] and s[1] <= own[1])}):
            self._add(size)
        self.comboBox.currentIndexChanged.connect(self._picked)

    def _add(self, size):
        self.comboBox.addItem(f"{size[0]} × {size[1]}", userData=size)

    def _picked(self, index):
        self._reporting = True
        for key, length in zip(self.keys, self.comboBox.itemData(index)):
            self.pick(key, str(length))
        self._reporting = False

    def setValues(self, values):
        if self._reporting:  # the new width still stands beside the old height
            return
        size = tuple(int(self.option.normal(text) or 0) for text in values.values())
        if all(size) and self.comboBox.findData(size) < 0:
            self._add(size)
        _choose(self.comboBox, self.comboBox.findData(size),
                " × ".join(valueText(None, text) for text in dict.fromkeys(values.values())))


class BindingRow(OptionRow):
    """``usedBy(option, slot)``: the names of the other settings that have the key."""

    def __init__(self, option, usedBy, quickColumn=False, parent=None):
        super().__init__(option, parent)
        self.usedBy = usedBy
        self.slots = None  # None: not in the files, the game uses its own key
        self.keyButtons = []
        for index in range(catalog.SLOTS):
            button = PushButton(self)
            button.setFixedWidth(KEY_WIDTH)
            button.clicked.connect(lambda _=False, i=index: self._ask(i))
            self.keyButtons.append(button)
            self.hBoxLayout.addWidget(button)
        if option.smart:
            self.keys.append(option.smart)
            self.quickSwitch = SwitchButton(self)
            self.quickSwitch.setOnText("")
            self.quickSwitch.setOffText("")
            self.quickSwitch.setFixedWidth(QUICK_WIDTH)
            self.hBoxLayout.addWidget(self.quickSwitch)
            self.quickSwitch.checkedChanged.connect(
                lambda on: self.pick(option.smart, "1" if on else "0"))
        elif quickColumn:
            self.hBoxLayout.addSpacing(QUICK_WIDTH + self.hBoxLayout.spacing())

    def setValue(self, key, text):
        if key == self.option.smart:
            self.quickSwitch.setChecked(text == "1")
            return
        slots = None if text is None else catalog.parseBinding(text)
        if slots is not None:
            slots += [()] * (catalog.SLOTS - len(slots))
        self.slots = slots
        for index, button in enumerate(self.keyButtons):
            if slots is None:
                full = QCoreApplication.translate("OptionRow", "Default") if index == 0 else "–"
            else:
                full = slotText(slots[index]) or "–"
            shown = button.fontMetrics().elidedText(full, Qt.ElideRight, KEY_WIDTH - 24)
            button.setText(shown.replace("&", "&&"))
            button.setToolTip(full if shown != full else "")

    def askSlot(self, slot):
        """The slot the user chose, None when cancelled. Replaced in the tests."""
        note = "" if self.slots is not None else QCoreApplication.translate(
            "OptionRow", "Your key replaces the game's default keys.")
        box = KeyBindingBox(self.nameLabel.text(), slot, lambda s: self.usedBy(self.option, s),
                            self.window(), note)
        result = box.slot() if box.exec() else None
        box.deleteLater()
        return result

    def _ask(self, index):
        before = self.slots
        slots = list(before or [()] * catalog.SLOTS)
        slot = self.askSlot(slots[index])
        # the files may have been read again while the dialog was open
        if slot is None or slot == slots[index] or self.slots != before:
            return
        if slot in slots and slot:
            slots[slots.index(slot)] = ()  # the same key twice says nothing
        slots[index] = slot
        text = catalog.formatBinding(slots)
        self.setValue(self.option.key, text)
        self.pick(self.option.key, text)


_ROWS = {catalog.SWITCH: SwitchRow, catalog.SLIDER: SliderRow, catalog.CHOICE: ChoiceRow,
         catalog.RESOLUTION: ResolutionRow}


class OptionGroup(QWidget):
    """A group of settings: its name and a card with a row for each."""

    changed = Signal(object, str)

    def __init__(self, group, usedBy, parent=None):
        super().__init__(parent)
        self.titleLabel = StrongBodyLabel(nameOf(group.label), self)
        self.card = SimpleCardWidget(self)
        cardLayout = QVBoxLayout(self.card)
        cardLayout.setContentsMargins(0, 4, 0, 4)
        cardLayout.setSpacing(0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.titleLabel)
        layout.addWidget(self.card)

        bindings = [o for o in group.options if o.kind == catalog.BINDING]
        quick = any(o.smart for o in bindings)
        if bindings:
            cardLayout.addWidget(self._header(quick))
        self.rows = []
        for option in group.options:
            if option.macOnly and not platform.IS_MACOS:
                continue
            row = (BindingRow(option, usedBy, quick) if option.kind == catalog.BINDING
                   else _ROWS[option.kind](option))
            row.changed.connect(self.changed)
            self.rows.append(row)
            cardLayout.addWidget(row)

    def _header(self, quick):
        header = QWidget(self.card)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 6, 20, 2)
        layout.setSpacing(12)
        layout.addStretch(1)
        columns = [(QCoreApplication.translate("OptionRow", "Key"), KEY_WIDTH),
                   (QCoreApplication.translate("OptionRow", "Second key"), KEY_WIDTH)]
        if quick:
            columns.append((nameOf("options_hotkeys_quickcastwithindicator_label"), QUICK_WIDTH))
        for text, width in columns:
            label = CaptionLabel(text, header)
            label.setWordWrap(True)
            label.setFixedWidth(width)
            label.setAlignment(Qt.AlignBottom | (
                Qt.AlignLeft if width == QUICK_WIDTH else Qt.AlignHCenter))
            layout.addWidget(label)
        return header

    def showValues(self, values, usable, pending):
        for row in self.rows:
            row.showValues(values, usable)
            row.setMarked(any(key in pending for key in row.keys))
