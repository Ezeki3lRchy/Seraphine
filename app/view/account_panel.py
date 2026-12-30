"""The user's own League accounts on the Start page (Windows): one click closes the client, signs
in to the chosen account and opens League. The accounts are in app/lol/accounts.py, the steps of a
switch in app/lol/account_switch.py; here are the list, its dialog and the texts."""
import asyncio

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout,
                               QWidget)
from qasync import asyncSlot
from shiboken6 import isValid

from app.common import perf_log, platform
from app.common.logger import logger
from app.common.qfluentwidgets import (Action, BodyLabel, CaptionLabel, FluentIcon, HyperlinkLabel,
                                       InfoBar, InfoBarPosition, LineEdit, MessageBox,
                                       MessageBoxBase, PasswordLineEdit, PrimaryPushButton,
                                       PushButton, RoundMenu, SmoothScrollArea, SubtitleLabel,
                                       ToolTipFilter, ToolTipPosition, TransparentToolButton)
from app.common.signals import signalBus
from app.components.career_widgets import timeAgo
from app.components.champion_icon_widget import RoundIcon
from app.components.elided_text import ElidedText
from app.lol import account_switch, accounts
from app.lol.accounts import AccountError, Login
from app.lol.riot_client import SIGNED_IN, RiotClient
from app.view.saved_players_interface import DEFAULT_ICON, profileIconPath, rankText

TAG = "AccountPanel"

PANEL_WIDTH = 680
ROW_HEIGHT = 52
ROW_SPACING = 6
SHOWN_ROWS = 5  # further ones scroll
LEAST_ROWS = 2  # shown in a low window


class AccountBox(MessageBoxBase):
    """Asks for the user name and password of one account."""

    def __init__(self, username="", hasPassword=False, isNew=True, parent=None):
        super().__init__(parent)
        self.hasPassword = hasPassword
        self.titleLabel = SubtitleLabel(
            self.tr("Add account") if isNew else self.tr("Edit account"), self)
        self.nameLabel = BodyLabel(self.tr("Riot user name (not the name shown in the game)"), self)
        self.nameEdit = LineEdit(self)
        self.nameEdit.setText(username)
        self.nameEdit.setMaxLength(accounts.MAX_USERNAME)
        self.nameEdit.setClearButtonEnabled(True)
        self.passwordLabel = BodyLabel(self.tr("Password"), self)
        self.passwordEdit = PasswordLineEdit(self)
        self.passwordEdit.setMaxLength(accounts.MAX_PASSWORD)
        if hasPassword:
            self.passwordEdit.setPlaceholderText(self.tr("Leave empty to keep the saved one"))
        self.noteLabel = CaptionLabel(self.tr(
            "Both are encrypted for your Windows user on this PC and go nowhere but the login page "
            "of the Riot Client."), self)
        self.noteLabel.setWordWrap(True)

        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addSpacing(4)
        for label, edit in ((self.nameLabel, self.nameEdit),
                            (self.passwordLabel, self.passwordEdit)):
            edit.setMinimumWidth(400)
            self.viewLayout.addWidget(label)
            self.viewLayout.addWidget(edit)
            edit.textChanged.connect(self._check)
            edit.returnPressed.connect(self.yesButton.click)
        self.viewLayout.addWidget(self.noteLabel)
        self.yesButton.setText(self.tr("Save"))
        self.cancelButton.setText(self.tr("Cancel"))
        self._check()
        (self.passwordEdit if username else self.nameEdit).setFocus()

    def _check(self):
        self.yesButton.setEnabled(bool(self.nameEdit.text().strip())
                                  and (self.hasPassword or bool(self.passwordEdit.text())))

    def username(self):
        return self.nameEdit.text().strip()

    def password(self):
        """"" keeps the saved one"""
        return self.passwordEdit.text()


class LogInButton(PrimaryPushButton):
    """It and the Cancel button take each other's place at a click, so the second click of a
    double-click would press the other one."""

    def mouseDoubleClickEvent(self, event):
        event.accept()


class StopButton(PushButton):
    """See LogInButton"""

    def mouseDoubleClickEvent(self, event):
        event.accept()


class RowArea(SmoothScrollArea):
    """As high as its rows, and lower where the window has no room for that"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.fullHeight = 0
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def setRows(self, count):
        self.fullHeight = self._height(min(count, SHOWN_ROWS))
        self.setMinimumHeight(self._height(min(count, LEAST_ROWS)))
        self.setMaximumHeight(self.fullHeight)
        self.updateGeometry()

    @staticmethod
    def _height(rows):
        return max(0, rows * (ROW_HEIGHT + ROW_SPACING) - ROW_SPACING)

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self.fullHeight)


class AccountRow(QFrame):
    logInRequested = Signal(str)
    stopRequested = Signal()
    menuRequested = Signal(str)

    def __init__(self, entry, parent=None):
        super().__init__(parent)
        self.setObjectName("accountRow")
        self.setFixedHeight(ROW_HEIGHT)
        self.entryId = entry["id"]
        self.entry = {}
        self.running = False

        self._iconPath = profileIconPath(entry.get("icon")) or DEFAULT_ICON
        self.icon = RoundIcon(self._iconPath, 36, 4, 2)
        self.nameLabel = QLabel()
        self.nameLabel.setObjectName("accountName")
        self.nameText = ElidedText(self.nameLabel)
        self.stateLabel = QLabel()
        self.stateLabel.setObjectName("accountState")
        self.stateText = ElidedText(self.stateLabel, "", Qt.ElideRight)
        self.rankLabel = QLabel()
        self.rankLabel.setObjectName("accountRank")
        self.updateEntry(entry)
        self.button = LogInButton(self.tr("Log in"))
        self.button.setMinimumWidth(88)
        self.stopButton = StopButton(self.tr("Cancel"))
        self.stopButton.setMinimumWidth(88)
        self.stopButton.hide()
        self.menuButton = TransparentToolButton(FluentIcon.MORE)
        self.menuButton.setFixedSize(32, 32)
        self.menuButton.setToolTip(self.tr("Edit or remove"))
        self.menuButton.installEventFilter(
            ToolTipFilter(self.menuButton, 500, ToolTipPosition.TOP))

        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(1)
        texts.addWidget(self.nameLabel)
        texts.addWidget(self.stateLabel)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 6, 4)
        layout.setSpacing(12)
        layout.addWidget(self.icon)
        layout.addLayout(texts, 1)
        layout.addWidget(self.rankLabel)
        layout.addWidget(self.button)
        layout.addWidget(self.stopButton)
        layout.addWidget(self.menuButton)

        self.button.clicked.connect(lambda: self.logInRequested.emit(self.entryId))
        self.stopButton.clicked.connect(lambda: self.stopRequested.emit())
        self.menuButton.clicked.connect(lambda: self.menuRequested.emit(self.entryId))

    def updateEntry(self, entry):
        # A last-used change is common after a switch. Keep the existing
        # display label until its source changes, including after an edit.
        if entry.get("name"):
            name = f"{entry['name']}#{entry['tag']}"
        elif (not self.entry.get("name") and self.entry.get("login") == entry.get("login")
              and self.nameText.fullText not in ("", "?")):
            name = self.nameText.fullText
        else:
            name = accounts.displayUsername(entry) or "?"
        if name != self.nameText.fullText:
            self.nameText.setText(name)
        if entry.get("rank") != self.entry.get("rank"):
            self.rankLabel.setText(rankText(entry) if entry.get("rank") is not None else "")
        if self.entry:
            path = profileIconPath(entry.get("icon")) or DEFAULT_ICON
            if path != self._iconPath:
                self._iconPath = path
                self.icon.setIcon(path)
        self.entry = entry

    def setState(self, text, *, signedIn=False, running=False, enabled=True):
        self.running = running
        self.stateText.setText(text)
        self.rankLabel.setVisible(not running)
        self.stopButton.setVisible(running)
        self.stopButton.setEnabled(True)
        if running and self.button.hasFocus():
            # else Qt hands the focus from row to row and the list scrolls after it; on Cancel
            # a second press of Space would stop the switch
            self.setFocus()
        self.button.setVisible(not running)
        self.button.setEnabled(enabled and not signedIn)
        self.menuButton.setEnabled(enabled and not running)


class AccountPanel(QFrame):
    busyChanged = Signal(bool)
    leagueOpened = Signal()
    gameSettingsRequested = Signal()

    def __init__(self, store=None, parent=None):
        super().__init__(parent)
        self.setObjectName("accountPanel")
        self.store = store or accounts.store
        self.switch = None      # the AccountSwitch that runs
        self.switching = None   # its account's id
        self.signedIn = None    # puuid of the connected client's player
        self.rows = []
        self.isUnreadable = False

        self.titleLabel = QLabel(self.tr("My accounts"))
        self.titleLabel.setObjectName("accountTitle")
        self.addButton = PushButton(FluentIcon.ADD, self.tr("Add account"))
        self.emptyLabel = QLabel()
        self.emptyLabel.setObjectName("accountHint")
        self.emptyLabel.setWordWrap(True)
        self.settingsLink = HyperlinkLabel(
            self.tr("Lock the in-game settings to use the same ones on every account"))
        self.settingsLink.clicked.connect(self.gameSettingsRequested)

        self.scrollArea = RowArea()
        self.scrollArea.setObjectName("accountScroll")
        self.scrollArea.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scrollArea.setWidgetResizable(True)
        self.list = QWidget()
        self.list.setObjectName("accountList")
        self.listLayout = QVBoxLayout(self.list)
        self.listLayout.setContentsMargins(0, 0, 0, 0)
        self.listLayout.setSpacing(ROW_SPACING)
        self.scrollArea.setWidget(self.list)

        header = QHBoxLayout()
        header.addWidget(self.titleLabel)
        header.addStretch(1)
        header.addWidget(self.addButton)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addLayout(header)
        layout.addWidget(self.emptyLabel)
        layout.addWidget(self.scrollArea)
        layout.addWidget(self.settingsLink, alignment=Qt.AlignLeft)
        self.setFixedWidth(PANEL_WIDTH)

        self.addButton.clicked.connect(self._showAddMenu)
        signalBus.accountsChanged.connect(self._onAccountsChanged)
        signalBus.recordingOwnerChanged.connect(self._onPlayerChanged)
        self.rebuild()

    @staticmethod
    def isSupported():
        return platform.IS_WINDOWS

    # ---- list ----

    def rebuild(self):
        entries = self._entries()
        if self.isUnreadable and self.rows:  # what was read last stays, to try again on
            self._showStates()
            return
        if [row.entryId for row in self.rows] == [entry["id"] for entry in entries]:
            for row, entry in zip(self.rows, entries):
                row.updateEntry(entry)
        else:
            for row in self.rows:
                self.listLayout.removeWidget(row)
                row.hide()
                row.deleteLater()
            self.rows = []
            for entry in entries:
                row = AccountRow(entry)
                row.logInRequested.connect(self.logIn)
                row.stopRequested.connect(self._stopByUser)
                row.menuRequested.connect(self._showRowMenu)
                self.listLayout.addWidget(row)
                row.show()  # now, or the list is empty for a moment and loses its scroll position
                self.rows.append(row)
        self.scrollArea.setRows(len(entries))
        self.scrollArea.setVisible(bool(entries))
        self.emptyLabel.setText(self.errorText("list") if self.isUnreadable else self.tr(
            "Save your Riot accounts here, then one click signs in and opens League."))
        self.emptyLabel.setVisible(not entries)
        self.settingsLink.setVisible(len(entries) > 1)
        self._showStates()

    def _entries(self):
        try:
            entries = self.store.entries()
        except OSError as e:
            logger.warning(f"account list not read: {type(e).__name__}", TAG)
            self.isUnreadable = True
            return []
        self.isUnreadable = False
        return entries

    def _showStates(self, stage=None):
        busy = self.isBusy()
        self.addButton.setEnabled(not busy)
        for row in self.rows:
            if row.entryId == self.switching:
                row.setState(self.stageText(stage or account_switch.CHECKING), running=True)
                continue
            signedIn = bool(self.signedIn) and row.entry.get("puuid") == self.signedIn
            row.setState(self._stateText(row.entry, signedIn), signedIn=signedIn,
                         enabled=not busy)

    def _stateText(self, entry, signedIn):
        if signedIn:
            return self.tr("Signed in now")
        if not entry.get("lastUsed"):
            return self.tr("Not used yet")
        return self.tr("Last used: {0}").format(timeAgo(entry["lastUsed"] * 1000))

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh()  # "2 hours ago" moves on

    def _refresh(self):
        if self.isBusy():
            return
        if self.isUnreadable:
            self.rebuild()
        else:
            self._showStates()

    def _onPlayerChanged(self, player):
        """The connected client's player, None without a client"""
        self.signedIn = player.get("puuid") if player else None
        self._refresh()

    def _onAccountsChanged(self):
        if not self.isBusy():  # the end of a switch rebuilds the list
            self.rebuild()

    # ---- texts ----

    def stageText(self, stage):
        return {
            account_switch.CHECKING: self.tr("Checking the client..."),
            account_switch.IDENTIFYING: self.tr("Confirming the account..."),
            account_switch.CLOSING: self.tr("Closing the client..."),
            account_switch.STARTING: self.tr("Starting the Riot Client..."),
            account_switch.FILLING: self.tr("Filling in the login page..."),
            account_switch.SIGNING: self.tr("Signing in..."),
            account_switch.CHECK: self.tr(
                "Continue in the Riot Client: a question, or a wrong password"),
            account_switch.MANUAL: self.tr(
                "Sign in yourself in the Riot Client and tick \"Stay signed in\""),
            account_switch.LEAGUE: self.tr("Opening League..."),
        }[stage]

    def errorText(self, code):
        return {
            "gone": self.tr("This account is no longer in the list."),
            "busy": self.tr("A game or champion select is running. Switch after it."),
            "missing": self.tr("The Riot Client is not installed on this PC."),
            "silent": self.tr("The League client does not answer, so it could be in champion "
                              "select. Close it yourself and try again."),
            "close": self.tr("The Riot Client does not close. Close it yourself and try again."),
            "file": self.tr("The Riot Client's sign-in file cannot be read or written."),
            "start": self.tr("Windows did not start the Riot Client."),
            "client": self.tr("The Riot Client did not get ready. It may be updating itself."),
            "sign-in": self.tr("Nobody signed in. Try again."),
            "unconfirmed": self.tr(
                "Could not confirm the account. Check the signed-in account in Riot Client before playing."),
            "other-account": self.tr(
                "The Riot Client is signed in to another account than the chosen one."),
            "same-account": self.tr(
                "This login belongs to an account that is already in the list."),
            "list": self.tr("The account list cannot be read or saved. Try again in a moment."),
            "league": self.tr(
                "You are signed in, but League has not opened yet. It may still be updating; "
                "otherwise press Play in the Riot Client."),
            "full": self.tr("The list is full."),
            "same-name": self.tr("This user name is already in the list."),
        }[code]

    def _showError(self, title, code):
        InfoBar.error(title=title, content=self.errorText(code), orient=Qt.Vertical,
                      position=InfoBarPosition.BOTTOM_RIGHT, duration=15000, parent=self.window())

    # ---- a switch ----

    def isBusy(self):
        return self.switching is not None

    def stop(self):
        """Seraphine closes: the worker thread ends at its next step."""
        if self.switch is not None:
            self.switch.stop()

    def _stopByUser(self):
        self.stop()
        for row in self.rows:
            row.stopButton.setEnabled(False)

    def _setSwitching(self, entryId, switch):
        self.switching, self.switch = entryId, switch
        if switch is None:
            self.rebuild()  # it may have learned the account's name
        else:
            self._showStates()
        self.busyChanged.emit(self.isBusy())

    @asyncSlot(str)
    async def logIn(self, entryId):
        if self.isBusy():
            return
        perf_log.accountStep("click")
        loop = asyncio.get_running_loop()
        switch = account_switch.AccountSwitch(
            self.store, RiotClient(),
            lambda stage: loop.call_soon_threadsafe(self._onStage, switch, stage))
        self._setSwitching(entryId, switch)
        code = None
        outcome = "failed"
        try:
            worker = loop.run_in_executor(None, switch.run, entryId)
            await asyncio.shield(worker)
            outcome = "opened"
            if isValid(self):
                self.leagueOpened.emit()
        except account_switch.SwitchStopped:
            outcome = "cancelled"
        except asyncio.CancelledError:
            switch.stop()
            outcome = "cancelled"
            # Cancelling a Qt task cannot interrupt a blocking client call.
            # Keep the row locked until the worker actually stops, even if
            # shutdown cancels this task again.
            while not worker.done():
                try:
                    await asyncio.wait([worker])
                except asyncio.CancelledError:
                    continue
            if not worker.cancelled():
                worker.exception()
            raise
        except account_switch.SwitchError as e:
            code = e.code
        finally:
            perf_log.accountStep(outcome)
            if isValid(self):
                self._setSwitching(None, None)
        logger.info(f"account switch ended: {code or outcome}", TAG)
        if code is not None and isValid(self):
            self._showError(self.tr("Could not switch the account")
                            if code != "league" else self.tr("Signed in"), code)

    def _onStage(self, switch, stage):
        if isValid(self) and switch is self.switch:
            perf_log.accountStep(stage)
            for row in self.rows:
                if row.entryId == self.switching and row.stopButton.isEnabled():
                    row.stateText.setText(self.stageText(stage))
                    break

    # ---- changing the list ----

    def _showAddMenu(self):
        menu = RoundMenu(parent=self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        enter = Action(FluentIcon.EDIT, self.tr("Enter user name and password"), menu)
        enter.triggered.connect(lambda: self.addLogin())
        take = Action(FluentIcon.PEOPLE, self.tr("Take the account that is signed in now"), menu)
        take.triggered.connect(lambda: self.addSignedIn())
        menu.addActions([enter, take])
        menu.exec(self.addButton.mapToGlobal(self.addButton.rect().bottomLeft()))

    def _showRowMenu(self, entryId):
        row = next(row for row in self.rows if row.entryId == entryId)
        menu = RoundMenu(parent=self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        edit = Action(FluentIcon.EDIT, self.tr("Change user name or password"), menu)
        edit.triggered.connect(lambda: self.editLogin(entryId))
        remove = Action(FluentIcon.DELETE, self.tr("Remove from the list"), menu)
        remove.triggered.connect(lambda: self.removeAccount(entryId))
        menu.addActions([edit, remove])
        menu.exec(row.menuButton.mapToGlobal(row.menuButton.rect().bottomLeft()))

    def addLogin(self):
        box = AccountBox(parent=self.window())
        try:
            if box.exec():
                self._change(self.tr("Could not add the account"),
                             lambda: self.store.add(Login(box.username(), box.password())))
        finally:
            box.deleteLater()  # with the password in it

    def editLogin(self, entryId):
        try:
            saved = self.store.login(entryId)
        except AccountError:
            saved = None  # from another PC: both have to be entered again
        except OSError as e:
            self._showStoreError(self.tr("Could not save the account"), e)
            return
        box = AccountBox(saved.username if saved else "", saved is not None, isNew=False,
                         parent=self.window())
        try:
            if box.exec():
                password = box.password() or saved.password
                self._change(self.tr("Could not save the account"),
                             lambda: self.store.setLogin(entryId, Login(box.username(), password)))
        finally:
            box.deleteLater()  # with the password in it

    def removeAccount(self, entryId):
        box = MessageBox(
            self.tr("Remove this account from the list?"),
            self.tr("Seraphine deletes its saved user name, password and sign-in. "
                    "The Riot account itself stays as it is."), self.window())
        box.yesButton.setText(self.tr("Remove"))
        box.cancelButton.setText(self.tr("Cancel"))
        if box.exec():
            self._change(self.tr("Could not remove the account"),
                         lambda: self.store.remove(entryId))

    def _change(self, title, action):
        changed = False
        try:
            action()
            changed = True
        except AccountError as e:
            self._showError(title, e.code)
        except OSError as e:
            self._showStoreError(title, e)
        self.rebuild()
        if changed and self.isUnreadable:  # the rows are still those of before the change
            self._showError(self.tr("My accounts"), "list")

    def _showStoreError(self, title, error):
        logger.warning(f"account list not changed: {type(error).__name__}", TAG)
        self._showError(title, "list")

    @asyncSlot()
    async def addSignedIn(self):
        self.addButton.setEnabled(False)
        try:
            account = await asyncio.to_thread(_signedInAccount)
        finally:
            if isValid(self):
                self._showStates()
        if not isValid(self):
            return
        if account is None:
            InfoBar.warning(
                title=self.tr("No account is signed in"),
                content=self.tr("Sign in in the Riot Client, with \"Stay signed in\" ticked, "
                                "then try again."),
                orient=Qt.Vertical, position=InfoBarPosition.BOTTOM_RIGHT, duration=10000,
                parent=self.window())
            return
        puuid, name, tag = account
        self._change(self.tr("Could not add the account"),
                     lambda: self.store.add(puuid=puuid, name=name, tag=tag))


def _signedInAccount():
    client = RiotClient()
    if client.signIn() != SIGNED_IN:
        return None
    account = client.account()
    return account if account[0] is not None else None
