"""Career controls for the simple match history filter.
Ported from League Akari (MIT, Copyright (c) 2026 Hanxven)
"""

import shiboken6
from PySide6.QtCore import Qt, Signal, QSignalBlocker
from PySide6.QtWidgets import QHBoxLayout, QListWidgetItem, QVBoxLayout, QWidget

from app.common.qfluentwidgets import (ComboBox, Flyout, FlyoutAnimationType, FlyoutViewBase,
                                       LineEdit, ListWidget, PushButton, SwitchButton)


class ChoiceList(FlyoutViewBase):
    """One checkable list per open picker. Keep selected items first when reopening."""

    def __init__(self, options, selected, searchable):
        super().__init__()
        layout = QVBoxLayout(self)
        self.search = LineEdit(self)
        self.search.setPlaceholderText(self.tr("Search"))
        self.search.setClearButtonEnabled(True)
        self.search.setVisible(searchable)
        layout.addWidget(self.search)
        self.items = ListWidget()
        self.items.setFixedSize(280, 260 if searchable else 210)
        layout.addWidget(self.items)
        self._itemsByKey = {}
        for key in sorted(options, key=lambda k: k not in selected):
            self.addOption(key, options[key], key in selected)
        self.search.textChanged.connect(self._search)

    def addOption(self, key, name, checked=False):
        if key in self._itemsByKey:
            item = self._itemsByKey[key]
            with QSignalBlocker(self.items):  # A rename is not a checkbox change.
                item.setText(name)
        else:
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, key)
            item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            self.items.addItem(item)
            self._itemsByKey[key] = item
        item.setHidden(self.search.text().strip().casefold() not in name.casefold())

    def removeOption(self, key):
        item = self._itemsByKey.pop(key)
        self.items.takeItem(self.items.row(item))

    def _search(self, text):
        term = text.strip().casefold()
        for i in range(self.items.count()):
            item = self.items.item(i)
            item.setHidden(term not in item.text().casefold())


class FilterPicker(PushButton):
    changed = Signal()

    def __init__(self, title, searchable=True):
        super().__init__()
        self.setText(title)
        self.title = title
        self.searchable = searchable
        self.options = {}
        self.selected = set()
        self._retained = set()
        self._view = None
        self.clicked.connect(self._open)

    def setOptions(self, options):
        self._closePicker()
        # Selections missing from the new roster stay available only until deselected.
        self._retained = self.selected.difference(options)
        self.options = {k: self.options[k] for k in self._retained} | options
        self._updateLabel()

    def addOption(self, key, name):
        self._retained.discard(key)
        if self.options.get(key) == name:
            return
        self.options[key] = name
        self.setEnabled(True)
        if self._view is not None:
            self._view.addOption(key, name)
        if key in self.selected:
            self._updateLabel()

    def clear(self):
        self._closePicker()
        for key in self._retained:
            del self.options[key]
        self._retained.clear()
        self.selected.clear()
        self._updateLabel()

    def _updateLabel(self):
        self.setEnabled(bool(self.options))
        count = len(self.selected)
        self.setText(f"{self.title} ({count})" if count else self.title)
        self.setToolTip("\n".join(sorted(self.options[key] for key in self.selected)))

    def _open(self):
        self._closePicker()
        view = ChoiceList(self.options, self.selected, self.searchable)
        self._view = view
        view.items.itemChanged.connect(self._toggle)
        popup = Flyout.make(view, self, self, FlyoutAnimationType.DROP_DOWN, isMacInputMethodEnabled=True)
        popup.closed.connect(self._onClosed)

    def _closePicker(self):
        if self._view is not None:
            popup = self._view.window()
            self._view = None
            popup.close()

    def _onClosed(self):
        if self._view is not None and self.sender() is self._view.window():
            self._view = None

    def _toggle(self, item):
        # A closed flyout can still emit changes until Qt deletes it.
        if self._view is None or item.listWidget() is not self._view.items:
            return
        key = item.data(Qt.UserRole)
        if key not in self.options:
            return
        if item.checkState() == Qt.Checked:
            self.selected.add(key)
        else:
            self.selected.discard(key)
            if key in self._retained:
                self._retained.remove(key)
                del self.options[key]
                self._view.removeOption(key)
                if not self.options:
                    self._closePicker()
        self._updateLabel()
        self.changed.emit()


class HistoryFilters(QWidget):
    changed = Signal()

    def __init__(self, queueFilter):
        super().__init__()
        self.result = ComboBox()
        self.result.addItem(self.tr("All results"), userData='all')
        self.result.addItem(self.tr("Win"), userData='win')
        self.result.addItem(self.tr("Loss"), userData='loss')
        self.timeRange = ComboBox()
        for value, text in [
            ('all', self.tr("All time")), ('last3Hours', self.tr("Last 3 hours")),
            ('last12Hours', self.tr("Last 12 hours")), ('last24Hours', self.tr("Last 24 hours")),
            ('last3Days', self.tr("Last 3 days")), ('last7Days', self.tr("Last 7 days")),
            ('last30Days', self.tr("Last 30 days")),
        ]:
            self.timeRange.addItem(text, userData=value)
        self.champions = FilterPicker(self.tr("Champions"))
        self.players = FilterPicker(self.tr("Played with"))
        self.positions = FilterPicker(self.tr("Positions"), searchable=False)
        self.positions.setOptions({
            'TOP': self.tr("Top"), 'JUNGLE': self.tr("Jungle"), 'MIDDLE': self.tr("Mid"),
            'BOTTOM': self.tr("Bottom"), 'UTILITY': self.tr("Support"),
        })
        self.positions.hide()
        self.clean = SwitchButton()
        self.clean.onText = self.clean.offText = self.tr("Clean samples")
        self.clean.setToolTip(self.tr("Matched games of at least 10 minutes, excluding remakes, aborted games and PvE"))
        self.reset = PushButton(self.tr("Clear"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(queueFilter)
        top.addSpacing(12)
        top.addWidget(self.clean)
        top.addStretch()
        layout.addLayout(top)
        controls = QHBoxLayout()
        controls.setSpacing(6)
        layout.addLayout(controls)
        for control in (self.result, self.timeRange, self.champions, self.players,
                        self.positions, self.reset):
            controls.addWidget(control)
        controls.addStretch()
        for picker in (self.champions, self.players, self.positions):
            picker.changed.connect(self.changed)
        self.result.currentIndexChanged.connect(self.changed)
        self.timeRange.currentIndexChanged.connect(self.changed)
        self.clean.checkedChanged.connect(self.changed)
        self.reset.clicked.connect(self.clear)

    def closePopups(self):
        for picker in (self.champions, self.players, self.positions):
            picker._closePicker()
        for combo in (self.result, self.timeRange):
            menu = combo.dropMenu
            if menu is not None and shiboken6.isValid(menu):
                # The menu's itemClicked connection lives until deferred deletion.
                menu.view.blockSignals(True)
            combo._closeComboMenu()

    def clear(self):
        with QSignalBlocker(self):
            self.result.setCurrentIndex(0)
            self.timeRange.setCurrentIndex(0)
            self.clean.setChecked(False)
            for picker in (self.champions, self.players, self.positions):
                picker.clear()
        self.changed.emit()
