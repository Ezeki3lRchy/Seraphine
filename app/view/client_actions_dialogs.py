"""Opt-in reward and friend actions from the Client tools page."""

import asyncio

import aiohttp
from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHeaderView, QHBoxLayout, QListWidgetItem,
                               QPlainTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout)
from qasync import asyncSlot

from app.common.config import cfg
from app.common.qfluentwidgets import (BodyLabel, CaptionLabel, CheckBox, LineEdit, ListWidget,
                                       PrimaryPushButton, PushButton, SettingCard, SubtitleLabel)
from app.common.signals import signalBus
from app.lol.client_actions import ClientActions, ClientChanged, ClientToolsError
from app.lol.connector import connector


class ClientActionsCard(SettingCard):
    def __init__(self, icon, title, content, button, dialog, parent=None):
        super().__init__(icon, title, content, parent)
        self.dialog_type = dialog
        self.dialog = None
        self.button = PushButton(button)
        self.hBoxLayout.addWidget(self.button)
        self.hBoxLayout.addSpacing(16)
        self.button.clicked.connect(self._open)
        if dialog is FriendsDialog:
            cfg.streamPrivacy.valueChanged.connect(self._privacy)
            self._privacy()

    def _privacy(self):
        private = cfg.get(cfg.streamPrivacy)
        self.button.setEnabled(not private)
        self.button.setToolTip(self.tr("Turn off Streamer privacy to manage friends.") if private else '')
        if private and self.dialog is not None:
            self.dialog.invalidate()

    def _open(self):
        if self.dialog is not None or self.dialog_type is FriendsDialog and cfg.get(cfg.streamPrivacy):
            return
        self.dialog = self.dialog_type(ClientActions(connector), self.window())
        self.dialog.finished.connect(self._closed)
        self.dialog.open()
        self.dialog.refresh()

    def _closed(self):
        self.dialog = None


class ClientActionsDialog(QDialog):
    def __init__(self, actions, title, parent=None):
        super().__init__(parent)
        self.actions = actions
        self._busy = False
        self._invalid = False
        self._stop = False
        self._approval = None
        self._refresh_task = None
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setWindowTitle(title)
        self.resize(640, 520)
        self.setMinimumSize(450, 350)
        self.body_layout = QVBoxLayout(self)
        self.body_layout.setContentsMargins(22, 20, 22, 20)
        self.body_layout.setSpacing(10)
        self.body_layout.addWidget(SubtitleLabel(title))
        self.notice = CaptionLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.PlainText)
        self.results = QPlainTextEdit()
        self.results.setReadOnly(True)
        self.results.setMaximumHeight(110)
        self.results.setAccessibleName(self.tr("Action results"))
        self.results.hide()
        self.refresh_button = PushButton(self.tr("Refresh"))
        self.refresh_button.clicked.connect(self.refresh)
        self.close_button = PushButton(self.tr("Close"))
        self.close_button.clicked.connect(self.reject)
        self.close_button.setDefault(True)
        signalBus.lolClientChanged.connect(self.invalidate)
        signalBus.lolClientEnded.connect(self.invalidate)

    def _footer(self, action, *, stop=False):
        self.action_button = PrimaryPushButton(action)
        self.action_button.setAutoDefault(False)
        self.action_button.setEnabled(False)
        self.stop_button = PushButton(self.tr("Stop after current request")) if stop else None
        if self.stop_button is not None:
            self.stop_button.clicked.connect(self._stop_pending)
            self.stop_button.hide()
        self.body_layout.addWidget(self.notice)
        self.body_layout.addWidget(self.results)
        buttons = QHBoxLayout()
        buttons.addWidget(self.refresh_button)
        buttons.addStretch()
        if self.stop_button is not None:
            buttons.addWidget(self.stop_button)
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.action_button)
        self.body_layout.addLayout(buttons)

    def _stop_pending(self):
        self._stop = True
        self.stop_button.setEnabled(False)

    def invalidate(self, *_):
        self._invalid = True
        if self._approval is not None:
            self._approval.reject()
        self._forget_selection()
        self.results.clear()
        self.results.hide()
        self.reject()
        if self._busy:
            self.hide()

    def reject(self):
        if self._refresh_task is not None:
            self._invalid = True
            self._refresh_task.cancel()
        elif not self._busy:
            super().reject()

    def _set_busy(self, busy, *, stopping=False):
        self._busy = busy
        self._stop = False
        self.close_button.setEnabled(not busy or self._refresh_task is not None)
        self.refresh_button.setEnabled(not busy)
        if self.stop_button is not None:
            self.stop_button.setVisible(stopping)
            self.stop_button.setEnabled(stopping)
        self._update_controls()
        if not busy and self._invalid:
            self.reject()

    def _keep_going(self):
        return not self._invalid and not self._stop

    def _forget_selection(self):
        raise NotImplementedError

    def _update_controls(self):
        raise NotImplementedError

    async def _load(self):
        raise NotImplementedError

    @asyncSlot()
    async def refresh(self):
        if self._busy or self._invalid:
            return
        self._forget_selection()
        self.results.hide()
        self.notice.setText(self.tr("Loading from the League client…"))
        self._refresh_task = asyncio.current_task()
        self._set_busy(True)
        try:
            await self._load()
        except ClientChanged:
            self.notice.setText(self.tr("The League account changed. Close and reopen this tool."))
        except asyncio.CancelledError:
            self._invalid = True
            raise
        except (ClientToolsError, aiohttp.ClientError, TimeoutError, OSError):
            self.notice.setText(self.tr("Could not load data from the League client. Refresh to try again."))
        finally:
            self._refresh_task = None
            self._set_busy(False)

    async def _approve(self, title, explanation, preview, action):
        confirmation = QDialog(self)
        confirmation.setAttribute(Qt.WA_DeleteOnClose)
        confirmation.setWindowTitle(title)
        confirmation.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        confirmation.setMinimumSize(440, 280)
        layout = QVBoxLayout(confirmation)
        layout.setContentsMargins(22, 18, 22, 18)
        body = BodyLabel(explanation)
        body.setTextFormat(Qt.PlainText)
        body.setWordWrap(True)
        layout.addWidget(body)
        names = QPlainTextEdit()
        names.setReadOnly(True)
        names.setPlainText(preview)
        names.setAccessibleName(title)
        layout.addWidget(names)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = PushButton(self.tr("Cancel"))
        cancel.setDefault(True)
        cancel.clicked.connect(confirmation.reject)
        confirm = PrimaryPushButton(action)
        confirm.setAutoDefault(False)
        confirm.clicked.connect(confirmation.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(confirm)
        layout.addLayout(buttons)
        self._approval = confirmation
        done = asyncio.get_running_loop().create_future()
        confirmation.finished.connect(lambda result: done.set_result(result) if not done.done() else None)
        confirmation.open()
        cancel.setFocus()
        try:
            return await done == QDialog.Accepted and not self._invalid
        finally:
            self._approval = None

    def _report(self, entries):
        if self._invalid:
            return
        status = {
            'ok': self.tr("Accepted by the client"),
            'changed': self.tr("Skipped or changed. Refresh to check."),
            'failed': self.tr("Could not complete. Refresh before trying again."),
            'unconfirmed': self.tr("No confirmation from the client. Refresh to check what was applied."),
        }
        self.results.setPlainText('\n'.join(f'{entry.name}   ·   {status[entry.status]}' for entry in entries))
        self.results.show()
        self.notice.setText(self.tr("Refresh to see the current list."))


class RewardsDialog(ClientActionsDialog):
    def __init__(self, actions, parent=None):
        super().__init__(actions, self.tr("Event and mission rewards"), parent)
        self.offers = ListWidget()
        self.offers.setAccessibleName(self.tr("Claimable rewards"))
        self.offers.currentItemChanged.connect(self._options)
        self.body_layout.addWidget(self.offers, 1)
        self.instructions = CaptionLabel()
        self.instructions.setWordWrap(True)
        self.body_layout.addWidget(self.instructions)
        self.choices = ListWidget()
        self.choices.setAccessibleName(self.tr("Reward choices"))
        self.choices.itemChanged.connect(self._update_controls)
        self.body_layout.addWidget(self.choices, 1)
        self._footer(self.tr("Review claim"))
        self.action_button.clicked.connect(self.claim)

    def _forget_selection(self):
        self.offers.clear()
        self.choices.clear()
        self.instructions.clear()

    async def _load(self):
        data = await self.actions.rewards()
        if self._invalid:
            return
        for offer in data.entries:
            source = self.tr("Event") if offer.kind == 'event' else self.tr("Mission")
            item = QListWidgetItem(f'{offer.name}   ·   {source}')
            item.setData(Qt.UserRole, offer)
            self.offers.addItem(item)
        if data.incomplete:
            self.notice.setText(self.tr("Some rewards could not be verified. Only verified offers are shown."))
        elif not data.entries:
            self.notice.setText(self.tr("There are no claimable rewards."))
        else:
            self.notice.setText(self.tr("Choose a reward to review what you will receive."))

    def _selection(self):
        item = self.offers.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    def _options(self, selected, _previous):
        self.choices.clear()
        self.instructions.clear()
        if selected is not None:
            offer = selected.data(Qt.UserRole)
            if offer.kind == 'event':
                prompt = self.tr("Claim all listed event rewards together.")
            elif offer.minimum == offer.maximum:
                prompt = self.tr("Select %1 reward groups.").replace('%1', str(offer.minimum))
            else:
                prompt = self.tr("Select %1 to %2 reward groups.").replace('%1', str(offer.minimum)).replace(
                    '%2', str(offer.maximum))
            self.instructions.setText(prompt)
            for choice in offer.choices:
                row = QListWidgetItem(choice.label)
                row.setData(Qt.UserRole, choice)
                if offer.kind == 'mission':
                    row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
                    mark = Qt.Checked if offer.minimum == len(offer.choices) else Qt.Unchecked
                    row.setCheckState(mark)
                else:
                    row.setFlags(row.flags() & ~Qt.ItemIsUserCheckable)
                self.choices.addItem(row)
        self._update_controls()

    def _choices(self):
        return tuple(self.choices.item(i).data(Qt.UserRole) for i in range(self.choices.count())
                     if self.choices.item(i).checkState() == Qt.Checked)

    def _update_controls(self, *_):
        self.offers.setEnabled(not self._busy)
        self.choices.setEnabled(not self._busy)
        offer = self._selection()
        possible = offer is not None and (offer.kind == 'event'
                                          or offer.minimum <= len(self._choices()) <= offer.maximum)
        self.action_button.setEnabled(bool(not self._busy and not self._invalid and possible))

    @asyncSlot()
    async def claim(self):
        if self._busy or self._invalid or self._approval is not None:
            return
        offer = self._selection()
        if offer is None:
            return
        choices = self._choices()
        if offer.kind == 'mission' and not offer.minimum <= len(choices) <= offer.maximum:
            return
        selected = offer.choices if offer.kind == 'event' else choices
        approve = await self._approve(self.tr("Claim rewards?"), self.tr("Claim these rewards on this account?"),
                                      '\n'.join(choice.label for choice in selected), self.tr("Claim"))
        if not approve:
            return
        self._set_busy(True)
        try:
            result = await self.actions.claim(offer, tuple(choice.key for choice in choices),
                                              keep_going=self._keep_going)
            self._forget_selection()
            self._report((result,))
        finally:
            self._set_busy(False)


class FriendsDialog(ClientActionsDialog):
    def __init__(self, actions, parent=None):
        super().__init__(actions, self.tr("Manage friends"), parent)
        self.entries = ()
        self.recent_games = None
        filters = QHBoxLayout()
        self.search = LineEdit()
        self.search.setPlaceholderText(self.tr("Search by Riot ID or group"))
        self.search.setAccessibleName(self.search.placeholderText())
        self.search.textChanged.connect(self._filter)
        filters.addWidget(self.search, 1)
        self.recent = CheckBox(self.tr("Recently played together only"))
        self.recent.stateChanged.connect(self._filter)
        self.recent.setEnabled(False)
        filters.addWidget(self.recent)
        self.body_layout.addLayout(filters)
        self.friends = QTreeWidget()
        self.friends.setHeaderLabels((self.tr("Riot ID"), self.tr("Group"), self.tr("Last shared match")))
        self.friends.setRootIsDecorated(False)
        self.friends.setUniformRowHeights(True)
        self.friends.setSelectionMode(QAbstractItemView.NoSelection)
        self.friends.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.friends.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.friends.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.friends.itemChanged.connect(self._update_controls)
        self.body_layout.addWidget(self.friends, 1)
        self._footer(self.tr("Review removal"), stop=True)
        self.action_button.clicked.connect(self.remove)

    def _forget_selection(self):
        self.entries = ()
        self.recent_games = None
        self.friends.clear()

    async def _load(self):
        data = await self.actions.friends(include_recent=True)
        if self._invalid:
            return
        self.entries = data.entries
        self.recent_games = data.recent_games
        self.recent.setChecked(False)
        self._filter()
        if not self.entries:
            self.notice.setText(self.tr("The client did not return any friends."))
        elif self.recent_games is None:
            self.notice.setText(self.tr("Recent match data is unavailable. You can still search by Riot ID or group."))
        else:
            self.notice.setText(self.tr("Shared matches use %1 recent games with available rosters.").replace(
                                '%1', str(self.recent_games)))

    def _filter(self, *_):
        query = self.search.text().strip().casefold()
        recent_only = self.recent.isChecked()
        self.friends.clear()
        for friend in self.entries:
            if ((recent_only and friend.latest is None)
                    or query and query not in friend.name.casefold() and query not in friend.group.casefold()):
                continue
            last = '—' if friend.latest is None else QDateTime.fromMSecsSinceEpoch(friend.latest).date().toString(
                Qt.ISODate)
            row = QTreeWidgetItem((friend.name, friend.group, last))
            row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
            row.setData(0, Qt.UserRole, friend)
            row.setCheckState(0, Qt.Unchecked)
            self.friends.addTopLevelItem(row)
        self._update_controls()

    def _selection(self):
        return tuple(self.friends.topLevelItem(i).data(0, Qt.UserRole)
                     for i in range(self.friends.topLevelItemCount())
                     if self.friends.topLevelItem(i).checkState(0) == Qt.Checked)

    def _update_controls(self, *_):
        self.friends.setEnabled(not self._busy)
        self.search.setEnabled(not self._busy)
        self.recent.setEnabled(not self._busy and self.recent_games is not None)
        count = len(self._selection())
        self.action_button.setEnabled(bool(not self._busy and not self._invalid and count))
        self.action_button.setText(self.tr("Review removal (%1)").replace('%1', str(count)) if count
                                   else self.tr("Review removal"))

    @asyncSlot()
    async def remove(self):
        if self._busy or self._invalid or self._approval is not None or cfg.get(cfg.streamPrivacy):
            return
        selected = self._selection()
        if not selected:
            return
        approve = await self._approve(self.tr("Remove selected friends?"),
                                      self.tr("Remove %1 selected friends from this account?").replace(
                                          '%1', str(len(selected))),
                                      '\n'.join(friend.name for friend in selected),
                                      self.tr("Remove selected friends"))
        if not approve:
            return
        self._set_busy(True, stopping=True)
        try:
            results = await self.actions.remove_friends(selected, self._keep_going)
            self._forget_selection()
            self._report(results)
        finally:
            self._set_busy(False)
