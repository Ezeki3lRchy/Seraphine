"""Career controls for the simple match history filter.
Ported from League Akari (MIT, Copyright (c) 2026 Hanxven)
"""

import shiboken6
from PySide6.QtCore import Qt, Signal, QSignalBlocker
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QListWidgetItem, QVBoxLayout, QWidget

from app.components.setting_cards import SettingSpinBox
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, CardWidget, CheckBox, ComboBox, Flyout,
                                       FlyoutAnimationType, FlyoutViewBase, LineEdit, ListWidget,
                                       PrimaryPushButton, PushButton, SmoothScrollArea, SwitchButton)


ADVANCED_HISTORY_MAX_GROUPS = 8
ADVANCED_HISTORY_MAX_TARGET = 100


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
    advancedRequested = Signal()
    stopRequested = Signal()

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
        self.advanced = PushButton(self.tr("Advanced filters"))
        self.advanced.setEnabled(False)
        self.advanced.clicked.connect(self.advancedRequested)
        self.advancedQuery = None
        self.searchStatus = CaptionLabel()
        self.searchStatus.setWordWrap(True)
        self.stopSearch = PushButton(self.tr("Stop search"))
        self.stopSearch.clicked.connect(self.stopRequested)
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
        advancedRow = QHBoxLayout()
        advancedRow.addWidget(self.advanced)
        advancedRow.addWidget(self.searchStatus, 1)
        advancedRow.addWidget(self.stopSearch)
        layout.addLayout(advancedRow)
        self.setSearchStatus('', False)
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
            self.setAdvancedQuery(None)
        self.changed.emit()

    def setAdvancedQuery(self, query):
        self.advancedQuery = query
        title = self.tr("Advanced filters")
        count = len(query.groups) if query is not None else 0
        self.advanced.setText(f"{title} ({count})" if count else title)

    def setSearchStatus(self, text, running):
        self.searchStatus.setText(text)
        self.searchStatus.setVisible(bool(text))
        self.stopSearch.setVisible(running)


class HistoryGroupEditor(CardWidget):
    removeRequested = Signal(object)

    def __init__(self, group, champions, positions, parent=None):
        super().__init__(parent)
        self.kind = ComboBox()
        self.kind.setAccessibleName(self.tr("Group action"))
        self.kind.addItem(self.tr("Include"), userData=False)
        self.kind.addItem(self.tr("Exclude"), userData=True)
        self.kind.setCurrentIndex(int(group.exclude) if group else 0)
        result = {'all': self.tr("All results"), 'win': self.tr("Win"), 'loss': self.tr("Loss")}
        self.result = ComboBox()
        self.result.setAccessibleName(self.tr("Result"))
        for key, text in result.items():
            self.result.addItem(text, userData=key)
        self.result.setCurrentIndex(list(result).index(group.winLoss) if group else 0)
        self.positions = self._picker(self.tr("Positions"), positions, group.positions if group else (),
                                      searchable=False)
        self.played = self._picker(self.tr("Played champions"), champions, group.playedChampions if group else ())
        self.enemies = self._picker(self.tr("Opposing team champions"), champions,
                                    group.enemyChampions if group else ())
        self.enemies.setAccessibleDescription(self.tr("Match any selected champion on the opposing team"))
        self.clean = CheckBox(self.tr("Clean samples"))
        self.clean.setChecked(bool(group and group.cleanSamples))
        self.clean.setToolTip(self.tr("Matched games of at least 10 minutes, excluding remakes, aborted games and PvE"))
        remove = PushButton(self.tr("Remove group"))
        remove.clicked.connect(lambda: self.removeRequested.emit(self))
        layout = QGridLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        for i, widget in enumerate((self.kind, self.result, remove, self.positions,
                                    self.played, self.enemies, self.clean)):
            layout.addWidget(widget, i // 3, i % 3)

    @staticmethod
    def _picker(title, options, selections, *, searchable=True):
        picker = FilterPicker(title, searchable=searchable)
        # Keep an active ID selectable even if a provider has since omitted it from its catalog.
        picker.setOptions({key: str(key) for key in selections} | options)
        picker.selected.update(selections)
        picker._updateLabel()
        return picker

    def group(self):
        return dict(exclude=self.kind.currentData(), winLoss=self.result.currentData(),
                    positions=frozenset(self.positions.selected),
                    playedChampions=frozenset(self.played.selected),
                    enemyChampions=frozenset(self.enemies.selected), cleanSamples=self.clean.isChecked())

    def closePopups(self):
        for picker in (self.positions, self.played, self.enemies):
            picker._closePicker()


class AdvancedHistoryDialog(QDialog):
    """Edit a draft. Only the Apply and Find actions change the active history."""

    def __init__(self, query, champions, positions, canExtend, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setWindowTitle(self.tr("Advanced filters"))
        self.resize(680, 492)
        self._champions = champions
        self._positions = positions
        self.editors = []
        self.target = None
        self.join = ComboBox()
        self.join.setAccessibleName(self.tr("Combine inclusion groups"))
        self.join.addItem(self.tr("Match any inclusion group"), userData=False)
        self.join.addItem(self.tr("Match all inclusion groups"), userData=True)
        self.join.setCurrentIndex(int(query.requireAll) if query else 0)

        introduction = BodyLabel(self.tr("Conditions within a group must all match. A matching exclusion group removes the game."))
        introduction.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addWidget(introduction)
        top = QHBoxLayout()
        top.addWidget(self.join)
        top.addStretch()
        self.addGroup = PushButton(self.tr("Add group"))
        self.addGroup.clicked.connect(lambda: self._appendGroup())
        top.addWidget(self.addGroup)
        layout.addLayout(top)

        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        self.groupsLayout = QVBoxLayout(content)
        self.groupsLayout.setContentsMargins(0, 0, 8, 0)
        self.groupsLayout.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        for group in (query.groups if query else ()) or (None,):
            self._appendGroup(group)

        label = CaptionLabel(self.tr("Target matches"))
        self.count = SettingSpinBox()
        self.count.setMinimumWidth(138)
        self.count.setRange(1, ADVANCED_HISTORY_MAX_TARGET)
        self.count.setValue(20)
        self.count.setAccessibleName(label.text())
        note = CaptionLabel(self.tr("Find matches can load more pages from the League client.") if canExtend
                            else self.tr("Find matches searches only the loaded history from this source."))
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QHBoxLayout()
        buttons.addWidget(label)
        buttons.addWidget(self.count)
        buttons.addStretch()
        self.cancel = PushButton(self.tr("Cancel"))
        self.cancel.clicked.connect(self.reject)
        self.apply = PushButton(self.tr("Apply filters"))
        self.apply.clicked.connect(self.accept)
        self.find = PrimaryPushButton(self.tr("Find matches"))
        self.find.clicked.connect(self._find)
        for button in (self.cancel, self.apply, self.find):
            button.setAutoDefault(False)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.finished.connect(self._closePopups)

    def _appendGroup(self, group=None):
        editor = HistoryGroupEditor(group, self._champions, self._positions)
        self.editors.append(editor)
        self.groupsLayout.insertWidget(len(self.editors) - 1, editor)
        editor.removeRequested.connect(self._removeGroup)
        self.addGroup.setEnabled(len(self.editors) < ADVANCED_HISTORY_MAX_GROUPS)

    def _removeGroup(self, editor):
        editor.closePopups()
        self.editors.remove(editor)
        self.groupsLayout.removeWidget(editor)
        editor.hide()
        editor.deleteLater()
        self.addGroup.setEnabled(True)

    def _closePopups(self):
        for editor in self.editors:
            editor.closePopups()

    def _find(self):
        self.target = self.count.value()
        self.accept()

    def query(self):
        return tuple(editor.group() for editor in self.editors), self.join.currentData()
