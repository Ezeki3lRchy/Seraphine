"""Game settings page (sidebar): League's in-game settings, without starting a game.

One tab per page of the game's own options (``app/common/game_settings_catalog.py``) and one
for saved copies, import and export. A change is only marked until "Save" writes it: with a
client open through ``app/lol/game_options.py``, else to the files alone. "Lock settings"
makes the files read-only, so neither the client nor the game can put other values in them;
it is the only lock of these files in the app.

Works without a client. ``setClient`` tells the page which client is connected.
"""
import asyncio
import os
import time

from PySide6.QtCore import QEvent, QSignalBlocker, QStandardPaths, Qt, Signal
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout,
                               QWidget)
from qasync import asyncSlot, asyncWrap

from app.common import game_settings, platform
from app.common import game_settings_catalog as catalog
from app.common.config import cfg
from app.common.game_settings import GameSettingsError
from app.common.game_settings_names import nameOf
from app.common.logger import logger
from app.common.qfluentwidgets import (BodyLabel, FluentIcon, IndicatorPosition, InfoBar,
                                       InfoBarPosition, ListWidget, MessageBox,
                                       PrimaryPushButton, PushButton, SegmentedWidget,
                                       SimpleCardWidget, SmoothScrollArea, StrongBodyLabel,
                                       SwitchButton, ToolTipFilter, ToolTipPosition,
                                       TransparentToolButton)
from app.common.style_sheet import StyleSheet
from app.components.elided_text import ElidedComboBox, ElidedText
from app.components.game_setting_rows import OptionGroup, optionText
from app.components.game_settings_dialogs import CopyNameBox, ImportBox, pageTitle
from app.components.key_binding import KeyBindingBox
from app.components.seraphine_interface import SeraphineInterface
from app.lol import game_options
from app.lol.connector import connector

TAG = "GameSettingsInterface"

COPIES = "copies"


def copyTime(copy):
    # several automatic copies can come from one minute
    return time.strftime("%Y-%m-%d %H:%M:%S" if copy['auto'] else "%Y-%m-%d %H:%M",
                         time.localtime(copy['time']))


def sameFolder(a, b):
    """Whether two paths are one folder; Windows and macOS ignore the case of letters."""
    return a == b or os.path.isdir(a) and os.path.isdir(b) and os.path.samefile(a, b)


def documentsFolder():
    return QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)


class ScrollPage(SmoothScrollArea):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = QWidget()
        self.view.setObjectName("settingsView")
        self.vBoxLayout = QVBoxLayout(self.view)
        self.vBoxLayout.setContentsMargins(0, 0, 16, 0)
        self.vBoxLayout.setSpacing(18)
        self.vBoxLayout.setAlignment(Qt.AlignTop)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWidget(self.view)
        self.setWidgetResizable(True)


class OptionsPage(ScrollPage):
    """Every group of one page, one below the other."""

    changed = Signal(object, str)

    def __init__(self, page, usedBy, parent=None):
        super().__init__(parent)
        self.groups = [OptionGroup(group, usedBy, self.view) for group in catalog.PAGES[page]]
        for group in self.groups:
            group.changed.connect(self.changed)
            self.vBoxLayout.addWidget(group)

    def showValues(self, values, usable, pending):
        for group in self.groups:
            group.showValues(values, usable, pending)


class HotkeysPage(QWidget):
    """The groups of the input mode in use, listed on the left. A group is built when it is
    first chosen."""

    changed = Signal(object, str)

    def __init__(self, usedBy, parent=None):
        super().__init__(parent)
        self.usedBy = usedBy
        self.mode = None
        self.entries = []  # (name, groups) per line of the list
        self.built = {}    # Group -> OptionGroup
        self._shown = None

        self.list = ListWidget(self)
        self.list.setFixedWidth(236)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.page = ScrollPage(self)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addWidget(self.list)
        layout.addWidget(self.page, 1)
        self.list.currentRowChanged.connect(self._choose)

    def _setMode(self, mode):
        self.mode = mode
        groups = [g for g in catalog.PAGES["hotkeys"] if g.mode in ("", mode)]
        general = [g for g in groups if g.options[0].kind != catalog.BINDING]
        self.entries = [(nameOf("options_video_general_label"), general),
                        *((nameOf(g.label), [g]) for g in groups if g not in general)]
        with QSignalBlocker(self.list):
            self.list.clear()
            self.list.addItems([name for name, _ in self.entries])
            for row, (name, _) in enumerate(self.entries):
                self.list.item(row).setToolTip(name)
            self.list.setCurrentRow(0)

    def _choose(self, row):
        chosen = self.entries[row][1]
        for group in chosen:
            if group not in self.built:
                widget = self.built[group] = OptionGroup(group, self.usedBy, self.page.view)
                widget.changed.connect(self.changed)
                self.page.vBoxLayout.addWidget(widget)
        for group, widget in self.built.items():
            widget.setVisible(group in chosen)
            if group in chosen:
                widget.showValues(*self._shown)
        self.page.verticalScrollBar().setValue(0)

    def showValues(self, values, usable, pending):
        self._shown = values, usable, pending
        mode = "wasd" if values(catalog.MOVEMENT_MODE.key) == "1" else "classic"
        if mode != self.mode:
            self._setMode(mode)
            self._choose(0)
        for widget in self.built.values():  # a hidden row may have a dialog open
            widget.showValues(values, usable, pending)


class CopyRow(QWidget):
    use = Signal(object)
    export = Signal(object)
    delete = Signal(object)

    def __init__(self, copy, parent=None):
        super().__init__(parent)
        self.copy = copy
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 6, 12, 6)
        layout.setSpacing(10)

        timeText = copyTime(copy)
        self.nameLabel = BodyLabel(self)
        self.nameText = ElidedText(self.nameLabel, timeText if copy['auto'] else copy['name'])
        layout.addWidget(self.nameLabel, 1)
        if not copy['auto']:
            timeLabel = QLabel(timeText, self)
            timeLabel.setObjectName("timeLabel")
            layout.addWidget(timeLabel)
            layout.addSpacing(8)
        self.useButton = PushButton(self.tr("Restore") if copy['auto'] else self.tr("Use"), self)
        self.exportButton = TransparentToolButton(FluentIcon.SHARE, self)
        self.deleteButton = TransparentToolButton(FluentIcon.DELETE, self)
        for button, tip, signal in ((self.useButton, "", self.use),
                                    (self.exportButton, self.tr("Export"), self.export),
                                    (self.deleteButton, self.tr("Delete"), self.delete)):
            layout.addWidget(button)
            button.clicked.connect(lambda _=False, s=signal: s.emit(self.copy))
            if tip:
                button.setToolTip(tip)
                button.installEventFilter(ToolTipFilter(button, 500, ToolTipPosition.TOP))


class CopiesPage(ScrollPage):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.saveButton = PushButton(FluentIcon.SAVE_COPY, self.tr("Save a copy"), self.view)
        self.importButton = PushButton(FluentIcon.DOWNLOAD, self.tr("Import a file"), self.view)
        self.exportButton = PushButton(FluentIcon.SHARE, self.tr("Export to a file"), self.view)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        for button in (self.saveButton, self.importButton, self.exportButton):
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.vBoxLayout.addLayout(buttons)

        self.noteLabel = QLabel(self.tr(
            "Keep several copies and switch between them, or export the settings to use them on "
            "another computer or give them to a friend. Before you use a copy or a file, you see "
            "what will change."), self.view)
        self.vBoxLayout.addWidget(self.noteLabel)
        self.ownTitle, self.ownCard = self._section(self.tr("Your copies"))
        self.emptyLabel = QLabel(self.tr("No copies yet."), self.view)
        self.vBoxLayout.addWidget(self.emptyLabel)
        self.autoTitle, self.autoCard = self._section(self.tr("Automatic copies"))
        self.autoLabel = QLabel(self.tr(
            "Made before Seraphine changes the game's files. The newest {0} are kept.").format(
                game_settings.AUTO_KEPT), self.view)
        self.vBoxLayout.insertWidget(self.vBoxLayout.indexOf(self.autoCard), self.autoLabel)
        for label in (self.noteLabel, self.emptyLabel, self.autoLabel):
            label.setObjectName("noteLabel")
            label.setWordWrap(True)

    def _section(self, title):
        label = StrongBodyLabel(title, self.view)
        card = SimpleCardWidget(self.view)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(0)
        self.vBoxLayout.addWidget(label)
        self.vBoxLayout.addWidget(card)
        return label, card

    def showCopies(self, copies):
        """Returns the new rows, to be connected."""
        for row in self.rows:
            row.hide()
            row.deleteLater()
        self.rows = []
        for copy in copies:
            card = self.autoCard if copy['auto'] else self.ownCard
            row = CopyRow(copy, card)
            card.layout().addWidget(row)
            self.rows.append(row)
        own = any(not copy['auto'] for copy in copies)
        auto = any(copy['auto'] for copy in copies)
        self.ownCard.setVisible(own)
        self.emptyLabel.setVisible(not own)
        for widget in (self.autoTitle, self.autoLabel, self.autoCard):
            widget.setVisible(auto)
        return self.rows


class GameSettingsInterface(SeraphineInterface):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.root = None           # where the copies are kept; None: the config folder
        self.clientFolder = ""     # install folder of the connected client
        self.folder = ""           # the game's Config folder in use
        self.lastFolder = ""       # the same, kept while there is none
        self.options = None        # game_options.Options, None while there is nothing to show
        self.damaged = False       # the game's files cannot be read; a copy can replace them
        self.lock = game_settings.MISSING
        self.pending = {}          # Key -> text, changed and not saved
        self._busy = False
        self._request = 0
        self._pages = {}

        self.titleLabel = QLabel(self.tr("Game settings"), self)
        self.countLabel = QLabel(self)
        self.discardButton = PushButton(self.tr("Discard"), self)
        self.saveButton = PrimaryPushButton(FluentIcon.SAVE, self.tr("Save"), self)
        self.statusLabel = QLabel(self)
        self.lockLabel = BodyLabel(self.tr("Lock settings"), self)
        self.lockSwitch = SwitchButton(self, IndicatorPosition.RIGHT)
        self.tabs = SegmentedWidget(self)
        self.folderLabel = QLabel(self)
        self.folderBox = ElidedComboBox(self)

        self.stack = QStackedWidget(self)
        self.messagePage = QWidget(self)
        self.messageLabel = QLabel(self.messagePage)
        self.retryButton = PushButton(FluentIcon.SYNC, self.tr("Try again"), self.messagePage)

        self._initWidget()
        self._initLayout()

    def _initWidget(self):
        self.titleLabel.setObjectName("titleLabel")
        self.countLabel.setObjectName("countLabel")
        self.statusLabel.setObjectName("statusLabel")
        self.statusLabel.setWordWrap(True)
        self.folderLabel.setObjectName("folderLabel")
        self.folderLabel.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.folderText = ElidedText(self.folderLabel)
        self.folderBox.setMaximumWidth(320)
        self.folderBox.hide()
        self.messageLabel.setObjectName("messageLabel")
        self.messageLabel.setAlignment(Qt.AlignCenter)
        self.messageLabel.setWordWrap(True)
        self.retryButton.hide()  # nothing has been tried yet
        tip = self.tr("Makes the game's settings files read-only, so that the client and the "
                      "game cannot change them. You can still change them here.")
        for widget in (self.lockLabel, self.lockSwitch):
            widget.setToolTip(tip)
            widget.installEventFilter(ToolTipFilter(widget, 300, ToolTipPosition.BOTTOM))

        for page in catalog.PAGES:
            self.tabs.addItem(page, pageTitle(page))
        self.tabs.addItem(COPIES, self.tr("Copies and files"))
        self.tabs.setCurrentItem("hotkeys")

        self.tabs.currentItemChanged.connect(lambda _: self._showTab())
        self.discardButton.clicked.connect(self._discard)
        self.saveButton.clicked.connect(self._onSave)
        self.lockSwitch.checkedChanged.connect(self._onLock)
        self.folderBox.currentIndexChanged.connect(self._onFolder)
        self.retryButton.clicked.connect(self.refresh)
        StyleSheet.GAME_SETTINGS_INTERFACE.apply(self)
        self._update()

    def _initLayout(self):
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.titleLabel, 1)
        for widget in (self.countLabel, self.discardButton, self.saveButton):
            top.addWidget(widget)

        middle = QHBoxLayout()
        middle.setSpacing(12)
        middle.addWidget(self.statusLabel, 1)
        middle.addSpacing(24)
        middle.addWidget(self.lockLabel)
        middle.addWidget(self.lockSwitch)

        bottom = QHBoxLayout()
        bottom.setSpacing(24)
        bottom.addWidget(self.tabs)
        bottom.addWidget(self.folderLabel, 1)
        bottom.addWidget(self.folderBox, 1)

        message = QVBoxLayout(self.messagePage)
        message.setSpacing(18)
        message.addStretch(1)
        message.addWidget(self.messageLabel)
        message.addWidget(self.retryButton, 0, Qt.AlignHCenter)
        message.addStretch(2)
        self.stack.addWidget(self.messagePage)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 18, 20, 20)
        layout.setSpacing(12)
        for part in (top, middle, bottom):
            layout.addLayout(part)
            part.setContentsMargins(0, 0, 16, 0)
        layout.addWidget(self.stack, 1)

    # ------------------------------------------------------------ reading the settings

    def setClient(self, folder):
        """``folder``: the install folder of the client that connected, "" when it is gone."""
        self.clientFolder = folder or ""
        if self.isVisible():
            self.refresh()

    def _client(self, folder):
        """The connected client when it belongs to ``folder``: the page may still show another
        installation when a client connects."""
        own = platform.game_settings_folder(self.clientFolder) if self.clientFolder else ""
        return connector if own and sameFolder(own, folder) else None

    def _folders(self):
        """The ``Config`` folders to choose from: the connected client's, else one per
        installation set in Settings."""
        installs = [self.clientFolder] if self.clientFolder else cfg.get(cfg.lolFolder)
        folders = []
        for folder in map(platform.game_settings_folder, installs):
            if folder and not self._find(folder, folders):
                folders.append(folder)
        return folders

    @staticmethod
    def _find(folder, folders):
        return next((f for f in folders if sameFolder(f, folder)), "")

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def event(self, event):
        # the player may come back from a game or the client, where the settings changed
        if event.type() == QEvent.WindowActivate and self.isVisible():
            self.refresh()
        return super().event(event)

    @asyncSlot()
    async def refresh(self):
        await self.reload()

    async def reload(self):
        """Read the files and the client again; changes that are not saved stay."""
        if self._busy:
            return
        self._request += 1
        request = self._request
        folders = self._folders()
        folder = self._find(self.folder, folders) or next(iter(folders), "")
        options, reason = None, ""
        try:
            options = await game_options.load(folder, self._client(folder))
        except GameSettingsError as e:
            reason = e.reason
        if request != self._request:
            return

        if not sameFolder(folder, self.folder):
            for box in self.window().findChildren(KeyBindingBox):
                box.reject()  # it asks for a key of the other folder
        if folder:
            if self.pending and not sameFolder(folder, self.lastFolder):
                self.pending = {}
                self.showWarning(self.tr("Another game folder is in use now"), self.tr(
                    "The changes you had not saved were for the other one and are discarded."))
            self.lastFolder = folder
        self.folder, self.options = folder, options
        self.damaged = reason == "invalid"
        self.lock = game_settings.lockState(folder)
        with QSignalBlocker(self.folderBox):
            self.folderBox.clear()
            self.folderBox.addItems(folders)
            self.folderBox.setCurrentIndex(folders.index(folder) if folder else -1)
        self.folderText.setText(folder)
        self.folderBox.setVisible(len(folders) > 1)
        self.folderLabel.setVisible(len(folders) <= 1)
        if options is None:
            self.messageLabel.setText(self.errorText(reason))
            self.retryButton.show()
        else:
            self.pending = {key: value for key, value in self.pending.items()
                            if self._differs(key, value)}
        self._showTab()

    def _differs(self, key, value):
        saved, option = self.options.values.get(key), catalog.OPTIONS[key]
        return saved is None or not option.same(saved, value)

    def _value(self, key):
        return self.pending.get(key, self.options.values.get(key))

    def _usedBy(self, option, slot):
        """The other settings of the same input mode that have the key ``slot``."""
        if self.options is None:
            return []
        wasd = option.key.section == "WASD"
        names = []
        for key, other in catalog.OPTIONS.items():
            if (other.kind == catalog.BINDING and key != option.key
                    and (key.section == "WASD") == wasd):
                text = self._value(key)
                if text is not None and slot in (catalog.parseBinding(text) or ()):
                    names.append(optionText(key))
        return names

    # ------------------------------------------------------------------- what is shown

    def _showTab(self):
        if self.options is None and not self.damaged:
            self.stack.setCurrentWidget(self.messagePage)
        else:
            name = COPIES if self.damaged else self.tabs.currentRouteKey()
            if name not in self._pages:
                self._pages[name] = self._build(name)
                self.stack.addWidget(self._pages[name])
            self.stack.setCurrentWidget(self._pages[name])
        self._update()

    def _build(self, name):
        if name == COPIES:
            page = CopiesPage(self)
            page.saveButton.clicked.connect(self._onSaveCopy)
            page.importButton.clicked.connect(self._onImport)
            page.exportButton.clicked.connect(self._onExport)
            return page
        page = HotkeysPage(self._usedBy, self) if name == "hotkeys" else OptionsPage(
            name, self._usedBy, self)
        page.changed.connect(self._onChanged)
        return page

    def _update(self):
        """Bring the header and the open tab in line with the state."""
        usable = self.options is not None and not self._busy
        count = len(self.pending)
        self.countLabel.setText(self.tr("Not saved: {0}").format(count) if count else "")
        self.saveButton.setEnabled(usable and count > 0)
        self.discardButton.setEnabled(usable and count > 0)
        self.tabs.setVisible(self.options is not None)
        self.tabs.setEnabled(usable)
        self.stack.setEnabled(not self._busy)
        # another installation has other settings
        self.folderBox.setEnabled(not self._busy and not count)
        with QSignalBlocker(self.lockSwitch):
            self.lockSwitch.setChecked(self.lock == game_settings.LOCKED)
        self.lockSwitch.setEnabled(not self._busy and self.lock != game_settings.MISSING)
        self.statusLabel.setText(self._status())

        page = self.stack.currentWidget()
        if isinstance(page, CopiesPage):
            for button in (page.saveButton, page.importButton, page.exportButton):
                button.setEnabled(not self.damaged)
            self._showCopies(page)
        elif self.options is not None:
            page.showValues(self._value, self.options.settings.canChange, self.pending)

    def _status(self):
        if self.damaged:
            return self.tr("The game's settings files are damaged. Restore a copy to repair them.")
        if self.options is None:
            return ""
        if self.lock == game_settings.LOCKED:
            return self.tr("Locked: the client and the game cannot change these settings.")
        if self.lock == game_settings.PARTLY_LOCKED:
            return self.tr("Only some of the game's settings files are locked. Turn on the lock "
                           "to lock all of them.")
        if self.options.client:
            return self.tr("The client is open. Changes are also saved to your account.")
        return self.tr("At the next login the client puts your account's settings back. Lock the "
                       "settings to keep your changes.")

    def _showCopies(self, page):
        try:
            copies = game_settings.listCopies(self.root)
        except GameSettingsError as e:
            self.showError(self.tr("The copies cannot be shown"), self.errorText(e.reason))
            return
        if [row.copy for row in page.rows] == copies and page.rows:
            return
        for row in page.showCopies(copies):
            row.use.connect(self._onUseCopy)
            row.export.connect(self._onExportCopy)
            row.delete.connect(self._onDeleteCopy)

    async def _ask(self, dialog, *args):
        """The answer of one of the dialogs below. It runs outside the task that waits for it:
        the event loop cannot go on with other tasks while a dialog runs inside one."""
        folder = self.folder
        answer = await asyncWrap(dialog, *args)
        if answer and not (sameFolder(folder, self.folder) and self._find(folder, self._folders())):
            self.showWarning(self.tr("Another game folder is in use now"),
                             self.tr("Nothing was done. Try again."))
            return None
        return answer

    # dialogs and messages, replaced in the tests

    @staticmethod
    def _exec(box, answer):
        result = answer() if box.exec() else None
        box.deleteLater()
        return result

    def askName(self, default):
        box = CopyNameBox(default, self.window())
        return self._exec(box, box.name)

    def askChanges(self, source, preview):
        """The changes the user takes over, None when cancelled."""
        box = ImportBox(source, preview, self.window())
        return self._exec(box, box.changes)

    def confirm(self, title, content):
        return bool(self._exec(MessageBox(title, content, self.window()), lambda: True))

    # without a folder the file dialogs start in the working directory, inside the app
    def askOpenPath(self):
        return QFileDialog.getOpenFileName(
            self.window(), self.tr("Import a file"), documentsFolder(),
            self.tr("Settings files") + " (*.json *.cfg *.ini)")[0]

    def askSavePath(self, name):
        return QFileDialog.getSaveFileName(
            self.window(), self.tr("Export to a file"),
            os.path.join(documentsFolder(), name + ".json"),
            self.tr("Settings files") + " (*.json)")[0]

    def showError(self, title, content):
        self._notice(InfoBar.error, title, content, 8000)

    def showWarning(self, title, content):
        self._notice(InfoBar.warning, title, content, 8000)

    def showSuccess(self, title, content=""):
        self._notice(InfoBar.success, title, content, 4000)

    def _notice(self, show, title, content, duration):
        show(title=title, content=content, orient=Qt.Vertical, isClosable=True,
             position=InfoBarPosition.BOTTOM_RIGHT, duration=duration, parent=self.window())

    def errorText(self, reason):
        return {
            "missing": self.tr("The game's settings files were not found. Choose the client's "
                               "folder in Settings, or play one game so that the game makes "
                               "them."),
            "invalid": self.tr("The file is damaged and cannot be read."),
            "unrelated": self.tr("This file has no League of Legends settings in it."),
            "game-running": self.tr("A game is running. The game writes its own settings when it "
                                    "ends, so try again after the game."),
            "denied": self.tr("The file is in use by another program, or you have no permission "
                              "to change it."),
            "half-written": self.tr("Only part of the settings was written. Restore the newest "
                                    "automatic copy."),
            "io": self.tr("The file could not be read or written."),
        }[reason]

    # --------------------------------------------------------------------- the actions

    async def _run(self, title, job):
        """Run ``job()`` with the page disabled, then read everything again. Returns its
        result; None after an error, which is shown."""
        if self._busy:
            return None
        self._busy = True
        self._request += 1  # a reading that is under way is out of date
        self._update()
        try:
            return await job()
        except GameSettingsError as e:
            logger.warning(f"game settings: {e.reason} {e.cause}".rstrip(), TAG)
            self.showError(title, self.errorText(e.reason))
            return None
        finally:
            self._busy = False
            await self.reload()

    def _load(self):
        return game_options.load(self.folder, self._client(self.folder))

    async def _save(self, changes, restore=None):
        async def save():
            result = await game_options.save(
                self.folder, changes, self._client(self.folder), self.root, restore=restore)
            if changes and not self._find(self.folder, self._folders()):
                # the page goes on to another folder: what is saved is not discarded there
                self.pending = {key: value for key, value in self.pending.items()
                                if changes.get(key) != value}
            return result

        result = await self._run(self.tr("Not saved"), save)
        if result is None:
            return
        logger.info(f"game settings {result}, lock: {self.lock}", TAG)
        if result == game_options.CLIENT_REFUSED:
            self.showWarning(self.tr("Saved, but the client did not take every change"), self.tr(
                "The files are changed, but the client can overwrite them. Close the client, "
                "save again and lock the settings."))
        elif result == game_options.SAVED_FILES and self.lock != game_settings.LOCKED:
            self.showSuccess(self.tr("Game settings saved"), self.tr(
                "Lock the settings, or the client puts your account's settings back at the next "
                "login."))
        elif result == game_options.UNCHANGED:
            self.showSuccess(self.tr("These settings are in use already"))
        else:
            self.showSuccess(self.tr("Game settings saved"))

    def _onChanged(self, key, value):
        if self.options is None:  # a dialog of a row was open when the files went away
            return
        self.pending[key] = value
        if not self._differs(key, value):
            del self.pending[key]
        self._update()

    def _discard(self):
        self.pending = {}
        self._update()

    @asyncSlot()
    async def _onSave(self):
        await self._save(dict(self.pending))

    @asyncSlot(bool)
    async def _onLock(self, locked):
        await self._run(
            self.tr("Not locked") if locked else self.tr("Not unlocked"),
            lambda: game_options.setLocked(self.folder, locked, self._client(self.folder),
                                           self.root))

    @asyncSlot(int)
    async def _onFolder(self, index):
        self.folder = self.folderBox.itemText(index)
        await self.reload()

    def _isSettled(self):
        """Copies hold what is saved, and an import is compared with it."""
        if self.pending:
            self.showWarning(self.tr("You have changes that are not saved"),
                             self.tr("Save or discard them first."))
        return not self.pending

    @asyncSlot()
    async def _onSaveCopy(self):
        name = self._isSettled() and await self._ask(self.askName, game_settings.defaultName())
        if not name:
            return
        title = self.tr("Copy not saved")

        async def save(overwrite):
            options = await self._load()
            return await asyncio.to_thread(
                game_settings.saveCopy, options.texts(), name, self.root, overwrite)

        async def saveNew():
            try:
                return await save(False)
            except GameSettingsError as e:
                if e.reason != "exists":
                    raise
                return ""

        saved = await self._run(title, saveNew)
        if saved == "" and await self._ask(
                self.confirm, self.tr("Replace the copy?"),
                self.tr("There is a copy named \"{0}\".").format(game_settings.cleanName(name))):
            saved = await self._run(title, lambda: save(True))
        if saved:
            self.showSuccess(self.tr("Saved as \"{0}\"").format(saved))

    async def _offer(self, source, title, read):
        """Show what the settings of ``read()`` change, and save what the user takes over."""
        async def compare():
            values = await asyncio.to_thread(read)
            options = await self._load()
            current = game_settings.fromTexts(options.texts(), self.folder)
            return game_settings.preview(current, values)

        preview = await self._run(title, compare)
        if preview is None:
            return
        if not preview.changes:
            self.showSuccess(self.tr("Nothing to change"), self.tr(
                "Your settings are the same as in \"{0}\".").format(source))
            return
        changes = await self._ask(self.askChanges, source, preview)
        if changes:
            await self._save(changes)

    @asyncSlot()
    async def _onImport(self):
        path = self._isSettled() and await self._ask(self.askOpenPath)
        if path:
            await self._offer(os.path.basename(path), self.tr("Not imported"),
                              lambda: game_settings.readImport(path))

    @asyncSlot(object)
    async def _onUseCopy(self, copy):
        if not self.damaged and not self._isSettled():
            return
        # an automatic copy goes back whole, and so does any copy over damaged files
        if not copy['auto'] and not self.damaged:
            await self._offer(copy['name'], self.tr("Copy not used"), lambda: (
                game_settings.valuesToImport(game_settings.readCopy(copy['name'], self.root))))
            return
        if await self._ask(self.confirm, self.tr("Restore this copy?"), self.tr(
                "All game settings go back to how they were on {0}. The current ones are kept as "
                "an automatic copy.").format(copyTime(copy))):
            await self._save({}, restore=copy['name'])

    async def _export(self, name, read):
        path = await self._ask(self.askSavePath, name)
        if not path:
            return

        async def export():
            texts = await read()
            await asyncio.to_thread(
                game_settings.writeNew, path, game_settings.packForExport(texts))
            return True

        if await self._run(self.tr("Not exported"), export):
            self.showSuccess(self.tr("Settings exported"), os.path.basename(path))

    @asyncSlot()
    async def _onExport(self):
        async def read():
            return (await self._load()).texts()

        if self._isSettled():
            await self._export(self.tr("League settings"), read)

    @asyncSlot(object)
    async def _onExportCopy(self, copy):
        async def read():
            return await asyncio.to_thread(game_settings.readCopy, copy['name'], self.root)

        await self._export(copy['name'].lstrip("_"), read)

    @asyncSlot(object)
    async def _onDeleteCopy(self, copy):
        name = copyTime(copy) if copy['auto'] else copy['name']
        if await self._ask(self.confirm, self.tr("Delete the copy?"),
                           self.tr("\"{0}\" will be deleted.").format(name)):
            await self._run(self.tr("Not deleted"), lambda: asyncio.to_thread(
                game_settings.deleteCopy, copy['name'], self.root))
