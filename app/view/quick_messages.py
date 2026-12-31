"""Copy match information or explicitly select a saved line in an opt-in chat panel."""
from dataclasses import dataclass
import sys
import time

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLabel, QVBoxLayout

from app.common import quick_message_hotkey as hotkey
from app.common import quick_message_input as chat
from app.common.config import cfg
from app.common.qfluentwidgets import (BodyLabel, CheckBox, ComboBox, FluentStyleSheet, FluentSystemColor,
                                       PlainTextEdit, PrimaryPushButton, PushButton, StrongBodyLabel,
                                       SubtitleLabel, ThemeColor, isDarkTheme, qconfig, setCustomStyleSheet,
                                       themeColor)
from app.common.signals import signalBus
from app.components.design_tokens import contrastWithWhite, palette, pillColor
from app.components.quick_message_panel import QuickMessagePanel
from app.lol.quick_messages import (Game, MessageCycle, PLAYING, PRESETS, ROLES, SIDES,
                                    custom_lines)
from app.lol.recording_match import spectator_or_replay


@dataclass(frozen=True)
class Preferences:
    enabled: bool = False
    key: str = hotkey.DEFAULT_KEY
    modifier: str = hotkey.DEFAULT_MODIFIER
    preset: str = 'objective'
    side: str = 'enemy'
    role: str = 'JUNGLE'
    text: str = ''
    oneClick: bool = False

    def customLines(self):
        lines = custom_lines(self.text)
        if self.oneClick and not all(map(chat.valid_line, lines)):
            raise ValueError("Invalid one-click message")
        return lines

    @classmethod
    def read(cls, value):
        source = value if isinstance(value, dict) else {}

        def choice(name, options, default):
            value = source.get(name)
            return value if value in options else default

        text = source.get('text')
        return cls(source.get('enabled') is True, choice('key', hotkey.KEYS, cls.key),
                   choice('modifier', hotkey.MODIFIERS, cls.modifier), choice('preset', PRESETS, cls.preset),
                   choice('side', SIDES, cls.side), choice('role', ROLES, cls.role),
                   text if isinstance(text, str) else '', source.get('oneClick') is True)


def _put(index, options, select, labels):
    for value in options:
        index.addItem(labels[value], userData=value)
    index.setCurrentIndex(options.index(select))


class QuickMessages(QObject):
    changed = Signal()

    def __init__(self, window, *, clipboard=None, foreground=None, registrar=None, submit=None):
        super().__init__(window)
        self.window = window
        self.preferences = Preferences.read(cfg.get(cfg.quickMessages))
        self.cycle = MessageCycle()
        self.game = None
        self.phase = None
        self.game_id = None
        self.stream = cfg.get(cfg.streamPrivacy)
        self._front = foreground or hotkey.foreground_game
        self._factory = registrar or hotkey.create_hotkey
        self._clipboard = clipboard if clipboard is not None else QGuiApplication.clipboard()
        self._handler = None
        self._registered = None
        self._epoch = 0
        self._failed = None
        self._retryAt = 0.0
        self._closed = False
        self._dialog = None
        self._toast = None
        self._panel = None
        self._openUntil = None
        self._submit = submit or chat.request_chat
        self._lastSample = None
        self._playerSince = time.perf_counter()
        self._gamePid = None
        self._spectator = False
        self._panelReady = False
        self._submitting = False

        self._watch = QTimer(self)
        self._watch.setInterval(350)
        self._watch.timeout.connect(self._updateShortcut)
        QGuiApplication.instance().applicationStateChanged.connect(self._onAppStateChanged)
        self._hideToast = QTimer(self)
        self._hideToast.setSingleShot(True)
        self._hideToast.setInterval(2100)
        self._hideToast.timeout.connect(self._hideFeedback)

        signalBus.recordingContext.connect(self.setPhase)
        signalBus.liveGameDataChanged.connect(self.sample)
        signalBus.livePlayerSampled.connect(self._playerSample)
        cfg.quickMessages.valueChanged.connect(self._configChanged)
        cfg.streamPrivacy.valueChanged.connect(self._streamChanged)

    def close(self):
        self._closed = True
        self._openUntil = None
        self._watch.stop()
        self._unregister()
        self._hideFeedback()
        if self._toast is not None:
            self._toast.deleteLater()
            self._toast = None
        if self._dialog is not None:
            self._dialog.reject()

    def _configChanged(self, data):
        self._openUntil = None
        self.preferences = Preferences.read(data)
        self.cycle.reset()
        self._unregister()
        self._updateWatch()
        self.changed.emit()

    def _streamChanged(self, value):
        self.stream = bool(value)
        self.cycle.reset()
        self._updateWatch()
        self.changed.emit()

    def setPhase(self, phase, session):
        active = phase in PLAYING
        details = session.get('gameData') if isinstance(session, dict) else None
        game_id = details.get('gameId') if isinstance(details, dict) else None
        reset = (not active or self.phase not in PLAYING or (phase == 'GameStart' and self.phase == 'InProgress')
                 or (self.game_id and game_id and self.game_id != game_id))
        if reset or self.phase != phase:
            self._resetPlayer()
        if reset:
            self.game = None
            self._gamePid = None
            self._openUntil = None
            self._spectator = False
            self.cycle.reset()
            self.game_id = None
            self._unregister()
            self._hideFeedback()
        self.phase = phase
        if active and isinstance(session, dict):
            spectator = spectator_or_replay(session)
            if self._spectator != spectator:
                self._resetPlayer()
                self._spectator = spectator
        if active and game_id:
            self.game_id = game_id
        self._updateWatch()
        self.changed.emit()

    def sample(self, summary):
        if self._closed or self.phase not in PLAYING:
            return
        game = Game.from_summary(summary)
        if game is None and self.game is not None:
            self._hideFeedback()
        self.game = game
        self._updateWatch()
        self.changed.emit()

    def _resetPlayer(self):
        # Reject late replies from a poll that started in the previous
        # process, match, or gameflow phase.
        self._playerSince = time.perf_counter()
        self._lastSample = None

    def _playerSample(self, present, started):
        if self._closed:
            return
        # A tie cannot prove that the poll began after the change.
        verified = present and started > self._playerSince and self.phase == 'InProgress' and not self._spectator
        self._lastSample = started if verified else None
        self._panelStatus()

    def _canSubmit(self):
        return self._lastSample is not None and 0 <= time.perf_counter() - self._lastSample < 12

    def _canCopy(self):
        return not self._closed and self.phase in PLAYING and self.game is not None and bool(self.lines())

    def inPanelGame(self):
        return not self._closed and self.phase in ('GameStart', 'InProgress') and not self._spectator

    def _ready(self):
        if self._closed or not self.preferences.enabled:
            return False
        if self.preferences.oneClick:
            # Opening the panel does not require opponents, gold, or a full
            # scoreboard. Input is gated separately by fresh player evidence.
            return self.inPanelGame() and bool(self.lines())
        return self._canCopy()

    def _updateWatch(self):
        if self._ready():
            if not self._watch.isActive():
                self._watch.start()
            self._updateShortcut()
        else:
            self._openUntil = None
            self._watch.stop()
            self._unregister()

    def _onAppStateChanged(self, state):
        # Check as soon as the player switches from the editor back to League.
        # The regular watcher also covers switches between other applications.
        if state == Qt.ApplicationInactive and self._watch.isActive():
            QTimer.singleShot(0, self, self._updateShortcut)

    def _unregister(self):
        self._closePanel()
        if self._registered is not None:
            self._handler.close()
            self._epoch += 1
        self._registered = self._failed = None
        self._retryAt = 0.0

    def _updateShortcut(self):
        current_pid = self._front() if self._ready() else None
        if current_pid is not None:
            # An Alt+Tab does not replace the game. A new process must prove
            # participation again, even if gameflow stayed in InProgress.
            if self._gamePid != current_pid:
                self._resetPlayer()
                if self._gamePid is not None:
                    self._openUntil = None
            self._gamePid = current_pid
        self._panelStatus()
        if current_pid is None:
            self._unregister()
            self._hideFeedback()
            return
        if current_pid != self._registered:
            self._register(current_pid)
        if self._openUntil is not None:
            if time.perf_counter() >= self._openUntil:
                self._openUntil = None
            elif (self._dialog is None and self.preferences.oneClick and self._ready()
                  and current_pid == self._front()):
                self._openUntil = None
                self._togglePanel()

    def _register(self, pid):
        # Retrying a failed registration must not close a manually opened panel.
        retrying = pid == self._failed
        if retrying and time.perf_counter() < self._retryAt:
            return
        if not retrying:
            self._unregister()
        if self._handler is None:
            self._handler = self._factory(self.window, self._nativeActivated)
        prefs = self.preferences
        if self._handler is not None and self._handler.register(prefs.key, prefs.modifier):
            self._registered = pid
            self._failed = None
            if prefs.oneClick and sys.platform == 'win32':
                self._handler.watchPanel(pid)
            if retrying:
                self._hideFeedback()
        else:
            self._failed = pid
            self._retryAt = time.perf_counter() + 2
            if not retrying:
                self._feedback(self.tr("Shortcut unavailable. Choose another key in Quick messages."))
        self.changed.emit()

    def _nativeActivated(self):
        # Capture the registration state so a queued press cannot affect a new match or a new preset.
        pid = self._registered
        epoch = self._epoch
        QTimer.singleShot(0, self, lambda: self._activated(pid, epoch))

    def _activated(self, pid, epoch):
        if (pid is None or pid != self._registered or epoch != self._epoch
                or pid != self._front() or not self._ready()):
            return
        if self.preferences.oneClick:
            if self._dialog is not None:
                if not self._dialog.closeIfUnchanged():
                    self._feedback(self.tr("Save or cancel in Quick messages before opening the in-game panel."))
                    return
                # Closing a modal dialog can move focus back to its parent.
                if pid != self._front() or epoch != self._epoch or not self._ready():
                    return
            self._togglePanel()
            return
        copied = self.copyNext()
        if copied is not None:
            self._feedback(self.copiedText(copied))
        else:
            self._feedback(self.tr("All lines copied. Restart the sequence in Quick messages."))

    def _closePanel(self):
        if self._panel is not None:
            panel, self._panel = self._panel, None
            panel.hide()
            panel.deleteLater()

    def openOnReturn(self):
        # A single explicit request for this match, independent of OS hotkey delivery.
        if self._dialog is None and self.preferences.oneClick and self._ready():
            self._openUntil = time.perf_counter() + 30
            self._updateShortcut()

    def _togglePanel(self):
        if self._panel is not None and self._panel.isVisible():
            self._panel.hide()
            return
        if self._panel is None:
            self._panel = QuickMessagePanel(self.lines())
            self._panel.selected.connect(self._selectLine)
        self._panelStatus(force=True)
        self._panel.present()

    def _panelStatus(self, *, force=False):
        if self._panel is None:
            return
        ready = self._canSubmit()
        if not force and ready == self._panelReady:
            return
        self._panelReady = ready
        if ready:
            self._panel.setStatus(self.tr("Close game chat before clicking a line."))
        else:
            self._panel.setStatus(self.tr("Waiting for live player data."), busy=True)

    def _selectLine(self, index):
        panel = self._panel
        if (panel is None or self.sender() is not panel or not panel.isVisible()
                or self._submitting or self._dialog is not None):
            return
        # A manual open also requires the same foreground game and fresh player
        # evidence. It does not require the OS to have granted the shortcut.
        pid = self._gamePid
        if (pid is None or not self.preferences.oneClick or not self._ready()
                or pid != self._front()):
            self._unregister()
            return
        if not self._canSubmit():
            self._panelStatus()
            return
        lines = self.lines()
        if not 0 <= index < len(lines):
            return
        # Only protect against a nested event during this synchronous call.
        self._submitting = True
        try:
            outcome = self._submit(pid, lines[index])
        finally:
            self._submitting = False
        if self._panel is not panel:
            return
        if outcome == chat.Result.MODIFIERS:
            panel.setStatus(self.tr("Release the shortcut keys first."))
        elif outcome == chat.Result.PERMISSION:
            panel.setStatus(self.tr("macOS Accessibility permission is required."))
        elif outcome == chat.Result.REQUESTED:
            panel.setStatus(self.tr("Check game chat for your message."))
        else:
            panel.setStatus(self.tr("Input blocked. Check game chat."))

    def copiedText(self, copied):
        position, length = copied
        return (self.tr("Copied line %1 of %2. Paste it into game chat.")
                .replace('%1', str(position)).replace('%2', str(length)))

    def _feedback(self, text):
        if QGuiApplication.platformName() in ('offscreen', 'minimal'):
            return
        if self._toast is None:
            self._toast = QLabel(text, None, Qt.ToolTip | Qt.WindowStaysOnTopHint
                                 | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
            self._toast.setAttribute(Qt.WA_ShowWithoutActivating)
            self._toast.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
            self._toast.setWordWrap(True)
            self._toast.setStyleSheet(
                "QLabel{color:#f8fafc;background:#202832;border:1px solid #627084;border-radius:7px;padding:10px}")
        self._toast.setText(text)
        screen = QGuiApplication.screenAt(QCursor.pos()) or self.window.screen()
        area = screen.availableGeometry()
        width = min(460, area.width() - 44, self._toast.fontMetrics().horizontalAdvance(text) + 28)
        self._toast.resize(width, self._toast.heightForWidth(width))
        self._toast.move(max(area.left(), area.right() - self._toast.width() - 22), area.top() + 48)
        self._toast.show()
        self._hideToast.start()

    def _hideFeedback(self):
        self._hideToast.stop()
        if self._toast is not None:
            self._toast.hide()

    def lines(self, preferences=None):
        prefs = preferences or self.preferences
        if prefs.oneClick or prefs.preset == 'custom':
            if self.stream:
                return ()
            try:
                return prefs.customLines()
            except ValueError:
                return ()
        if prefs.preset == 'objective':
            return (self.tr("Group for the next objective."),)
        if prefs.preset == 'regroup':
            return (self.tr("Reset and regroup."),)
        game = self.game
        if game is None:
            return ()
        if prefs.preset == 'score':
            ours, theirs = game.team_kills()
            return ((self.tr("%1 | Kills: our team %2, opponents %3")
                     .replace('%1', game.time).replace('%2', str(ours)).replace('%3', str(theirs))),)
        if prefs.preset == 'items':
            return ((self.tr("%1 | Item gold: our team %2, opponents %3")
                     .replace('%1', game.time).replace('%2', str(game.ally_value))
                     .replace('%3', str(game.enemy_value))),)
        target = game.player(prefs.side, prefs.role)
        if target is None:
            return ()
        kda = '/'.join(map(str, target.kda))
        return ((self.tr("%1 | %2: %3 K/D/A, %4 item gold")
                 .replace('%1', game.time).replace('%3', kda).replace('%4', str(target.item_value))
                 .replace('%2', target.champion)),)

    def copyNext(self):
        if self.preferences.oneClick or not self._canCopy():
            return None
        copied = self.cycle.copy(self.lines(), self._clipboard.setText)
        if copied is not None:
            self.changed.emit()
        return copied

    def resetCycle(self):
        self.cycle.reset()
        self.changed.emit()

    def edit(self):
        if self._closed:
            return
        self._openUntil = None
        self._closePanel()
        if self._dialog is not None:
            self._dialog.raise_()
            return
        dialog = QuickMessageDialog(self, self.window)
        self._dialog = dialog
        dialog.finished.connect(self._dismissed)
        dialog.open()

    def _dismissed(self, _):
        self._dialog = None


class QuickMessageDialog(QDialog):
    def __init__(self, messages, parent):
        super().__init__(parent)
        self.messages = messages
        self._previewPanel = None
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setWindowTitle(self.tr("Quick messages"))
        self.setMinimumWidth(525)
        # A native QDialog otherwise keeps the OS background behind Fluent's themed text.
        FluentStyleSheet.DIALOG.apply(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(SubtitleLabel(self.windowTitle()))
        self.info = BodyLabel()
        self.info.setWordWrap(True)
        self.info.setTextColor(palette(False)['muted'], palette(True)['muted'])
        layout.addWidget(self.info)

        p = messages.preferences
        form = QFormLayout()
        self.enable = CheckBox(self.tr("Enable the in-game shortcut"))
        focus = ('CheckBox { border: 2px solid transparent; border-radius: 4px; padding: 2px; }'
                 'CheckBox:focus { border-color: %s; }')
        setCustomStyleSheet(self.enable, focus % '#126dad', focus % '#7acbff')
        self.enable.setChecked(p.enabled)
        self._otherEnabled = False
        self.action = ComboBox()
        _put(self.action, ('copy', 'panel'), 'panel' if p.oneClick else 'copy',
             {'copy': self.tr("Copy next"), 'panel': self.tr("One-click chat (experimental)")})
        self._row(form, self.tr("Shortcut action"), self.action)
        form.addRow(self.enable)
        self.preset = ComboBox()
        _put(self.preset, PRESETS, p.preset, {
            'objective': self.tr("Group for an objective"), 'regroup': self.tr("Reset and regroup"),
            'score': self.tr("Team kill score"), 'items': self.tr("Team item value"),
            'player': self.tr("Player by position"), 'custom': self.tr("Custom lines"),
        })
        self.messageLabel = self._row(form, self.tr("Message"), self.preset)
        self.side, self.role = ComboBox(), ComboBox()
        _put(self.side, SIDES, p.side, {'ally': self.tr("Ally"), 'enemy': self.tr("Opponent")})
        _put(self.role, ROLES, p.role, {
            'TOP': self.tr("Top"), 'JUNGLE': self.tr("Jungle"), 'MIDDLE': self.tr("Mid"),
            'BOTTOM': self.tr("Bottom"), 'UTILITY': self.tr("Support"),
        })
        targets = QHBoxLayout()
        targets.addWidget(self.side)
        targets.addWidget(self.role)
        self.target_row = BodyLabel(self.tr("Target"))
        self.target_row.setBuddy(self.side)
        form.addRow(self.target_row, targets)
        self.modifier, self.key = ComboBox(), ComboBox()
        alt = self.tr("Ctrl+Option") if sys.platform == 'darwin' else self.tr("Ctrl+Alt")
        _put(self.modifier, hotkey.MODIFIERS, p.modifier, {'shift': self.tr("Ctrl+Shift"), 'alt': alt})
        _put(self.key, hotkey.KEYS, p.key, {key: key for key in hotkey.KEYS})
        keys = QHBoxLayout()
        keys.addWidget(self.modifier)
        keys.addWidget(self.key)
        self.shortcut = BodyLabel()
        self.shortcut.setBuddy(self.modifier)
        form.addRow(self.shortcut, keys)
        # Multi-line guidance can otherwise compress the combo boxes below
        # the text and arrow's painted height when switching action.
        for combo in (self.action, self.preset, self.side, self.role, self.modifier, self.key):
            combo.setMinimumHeight(32)
        layout.addLayout(form)

        self.editor = PlainTextEdit()
        self.editor.setPlaceholderText(self.tr("Write one message per line."))
        self.editor.setAccessibleName(self.tr("Custom lines"))
        self.editor.setPlainText('' if messages.stream else p.text)
        layout.addWidget(self.editor)

        self.preview = StrongBodyLabel()
        self.preview.setTextFormat(Qt.PlainText)
        self.preview.setMinimumWidth(0)
        self.preview.setWordWrap(True)
        self.preview.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.preview.setAccessibleName(self.tr("Next message preview"))
        layout.addWidget(self.preview)
        self.status = BodyLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.lastCopy = BodyLabel()
        self.lastCopy.setTextColor(*FluentSystemColor.SUCCESS_FOREGROUND.value)
        self.lastCopy.setWordWrap(True)
        layout.addWidget(self.lastCopy)

        actions = self._actions = QHBoxLayout()
        self.restart = PushButton(self.tr("Restart sequence"))
        self.restart.clicked.connect(messages.resetCycle)
        self.copy = PushButton(self.tr("Copy next"))
        self.copy.clicked.connect(self._copy)
        self.tryPanel = PushButton(self.tr("Preview panel"))
        self.tryPanel.clicked.connect(self._tryPanel)
        self.openInGame = PushButton(self.tr("Save and open in game"))
        self.openInGame.clicked.connect(self._saveAndOpen)
        actions.addWidget(self.restart)
        actions.addWidget(self.copy)
        actions.addWidget(self.tryPanel)
        actions.addWidget(self.openInGame)
        actions.addStretch(1)
        cancel = PushButton(self.tr("Cancel"))
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.save = PrimaryPushButton(self.tr("Save"))
        self.save.clicked.connect(self._save)
        actions.addWidget(self.save)
        layout.addLayout(actions)

        for button in (self.restart, self.copy, self.tryPanel, self.openInGame):
            setCustomStyleSheet(button, 'PushButton:disabled { color: #696969; }',
                                'PushButton:disabled { color: #aaa; }')
        qconfig.themeChangedFinished.connect(self._updateAccent)
        cfg.themeColor.valueChanged.connect(self._updateAccent)
        self._updateAccent()

        self._hiddenText = p.text if messages.stream else None
        self.action.currentIndexChanged.connect(self._actionChanged)
        for picker in (self.preset, self.side, self.role, self.modifier, self.key):
            picker.currentIndexChanged.connect(self.refresh)
        self.enable.toggled.connect(self.refresh)
        self.editor.textChanged.connect(self._discardPreview)
        self.editor.textChanged.connect(self.refresh)
        self.finished.connect(self._discardPreview)
        messages.changed.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _row(form, title, field):
        label = BodyLabel(title)
        label.setBuddy(field)
        form.addRow(label, field)
        return label

    def _actionChanged(self):
        self._discardPreview()
        self.lastCopy.clear()
        # A previously enabled copy shortcut never opts into simulated input.
        previous = self.enable.isChecked()
        self.enable.setChecked(self._otherEnabled)
        self._otherEnabled = previous
        if (self.action.currentData() == 'panel' and not self.messages.stream
                and not self.editor.toPlainText().strip()):
            self.editor.setPlainText('\n'.join((
                self.tr("Group for dragon."), self.tr("I will set up vision."),
                self.tr("Wait for me."), self.tr("Fall back. Do not chase."),
                self.tr("Push this wave, then recall."), self.tr("Nice try. Next fight!"))))
        self.refresh()

    def _discardPreview(self):
        if self._previewPanel is not None:
            self._previewPanel.hide()
            self._previewPanel.deleteLater()
            self._previewPanel = None

    def closeIfUnchanged(self):
        # Never discard a draft or turn a visible preview into a live panel.
        if (self._preferences() != self.messages.preferences
                or (self._previewPanel is not None and self._previewPanel.isVisible())):
            return False
        self.reject()
        return True

    def _tryPanel(self):
        # The preview never shares a click handler with the live panel.
        lines = self.messages.lines(self._preferences())
        if not lines or self.action.currentData() != 'panel':
            return
        self._discardPreview()
        panel = self._previewPanel = QuickMessagePanel(lines, preview=True, parent=self)
        panel.setStatus(self.tr("Preview only. Nothing will be sent."))
        panel.selected.connect(self._previewSelected)
        panel.present()

    def _previewSelected(self, index):
        if self._previewPanel is None or self.sender() is not self._previewPanel:
            return
        lines = self.messages.lines(self._preferences())
        if 0 <= index < len(lines):
            # The full text is visible on the selected row. Bound the echo
            # to one line even for a 240-byte unbroken word.
            echo = self.tr("Preview") + f" {index + 1}/{len(lines)} · " + lines[index]
            shown = self.preview.fontMetrics().elidedText(echo, Qt.ElideRight, self.preview.width() - 6)
            self.preview.setText(shown)
            self._fitText()

    def _updateAccent(self):
        # A custom accent can be bright in Light or deep blue in Dark.
        def ink(fill):
            return 'white' if contrastWithWhite(fill.name()) >= 4.5 else 'black'

        accent = themeColor()
        # Match the normal, hover and pressed fills in FluentStyleSheet.BUTTON.
        hover, press = ((ThemeColor.DARK_1, ThemeColor.DARK_2) if isDarkTheme()
                        else (ThemeColor.LIGHT_1, ThemeColor.LIGHT_3))
        button = (f'PrimaryPushButton:enabled {{ color: {ink(accent)}; }}'
                  f'PrimaryPushButton:enabled:hover {{ color: {ink(hover.color())}; }}'
                  f'PrimaryPushButton:enabled:pressed {{ color: {ink(press.color())}; }}')
        setCustomStyleSheet(self.save, button + 'PrimaryPushButton:disabled { color: #535353; }',
                            button + 'PrimaryPushButton:disabled { color: #aaa; }')
        # The tick is white in Light and black in Dark. Reuse the adjusted
        # fills for selections so even a white accent is visible on white.
        light = pillColor(accent, minContrast=4.6)
        dark = accent.lighter(140) if ink(accent) == 'white' else accent
        self.enable.setCheckedColor(light, dark)
        fill = dark if isDarkTheme() else light
        selection = f'selection-background-color: {fill.name()}; selection-color: {ink(fill)};'
        setCustomStyleSheet(self.editor,
                            f'PlainTextEdit {{ {selection} placeholder-text-color: #646464; }}',
                            f'PlainTextEdit {{ {selection} placeholder-text-color: #b8b8b8; }}')
        preview = f'StrongBodyLabel {{ {selection} }}'
        setCustomStyleSheet(self.preview, preview, preview)

    def _preferences(self):
        return Preferences(self.enable.isChecked(), self.key.currentData(), self.modifier.currentData(),
                           self.preset.currentData(), self.side.currentData(), self.role.currentData(),
                           self._hiddenText if self._hiddenText is not None else self.editor.toPlainText(),
                           self.action.currentData() == 'panel')

    def refresh(self, *_):
        prefs = self._preferences()
        direct = prefs.oneClick
        custom = direct or prefs.preset == 'custom'
        player = not direct and prefs.preset == 'player'
        self.info.setText(
            self.tr("Use the shortcut to toggle the panel. Click a line to send it to the current channel. "
                    "Close chat first to avoid sending a draft. Do not switch windows during input. "
                    "The game may block or restrict simulated input.")
            if direct else self.tr("Press the shortcut with League in front to copy one line. "
                                   "Open the desired game chat, paste the line, and press Enter to send it."))
        self.shortcut.setText(self.tr("Panel shortcut") if direct else self.tr("Copy shortcut"))
        self.tryPanel.setVisible(direct)
        self.openInGame.setVisible(direct and self.messages.inPanelGame())
        for widget in (self.messageLabel, self.preset, self.restart, self.copy, self.lastCopy):
            widget.setVisible(not direct)
        for widget in (self.side, self.role, self.target_row):
            widget.setVisible(player)
        if self.messages.stream and self._hiddenText is None:
            self._discardPreview()
            self._hiddenText = self.editor.toPlainText()
            self.editor.blockSignals(True)
            self.editor.clear()
            self.editor.blockSignals(False)
        elif not self.messages.stream and self._hiddenText is not None:
            self.editor.blockSignals(True)
            self.editor.setPlainText(self._hiddenText)
            self.editor.blockSignals(False)
            self._hiddenText = None
        self.editor.setVisible(custom and not self.messages.stream)
        if custom:
            self.editor.setFixedHeight(min(168, self.editor.fontMetrics().lineSpacing() * 6 + 22) if direct else 112)
        prefs = self._preferences()
        current = prefs == self.messages.preferences
        status, can_save = '', True
        if custom and self.messages.stream:
            status = self.tr("Custom messages are hidden while streamer privacy is on.")
        elif custom:
            try:
                if not prefs.customLines() and prefs.enabled:
                    status = self.tr("Add a message before enabling the shortcut.")
                    can_save = False
            except ValueError:
                status = self.tr("Use up to 12 lines with at most 240 UTF-8 bytes per line and no slash commands.")
                can_save = False
        if prefs.enabled and not hotkey.supported():
            status = status or (self.tr("System shortcuts are unavailable here. You can still preview the panel.")
                                if direct else self.tr("System shortcuts are unavailable here. You can still copy from this dialog."))
        lines = self.messages.lines(prefs)
        pos = self.messages.cycle.position(lines) if current else 0
        if direct:
            preview = self.tr("One message per line. Click a line to send it.")
        elif pos < len(lines):
            preview = (self.tr("Next message (%1 of %2)\n%3").replace('%1', str(pos + 1))
                       .replace('%2', str(len(lines))).replace('%3', lines[pos]))
        elif lines:
            preview = self.tr("All lines copied. Restart the sequence to use them again.")
        else:
            preview = self.tr("No message available for this selection.")
        if player and self.messages.game is not None and not lines:
            status = status or self.tr("The game did not report a unique player in this position.")
        if not current:
            status = status or self.tr("Save these settings before using this message.")
        self.status.setText(status)
        self.status.setVisible(bool(status))
        self.preview.setText(preview)
        self.save.setEnabled(can_save)
        self.tryPanel.setEnabled(direct and bool(lines))
        self.openInGame.setEnabled(direct and prefs.enabled and can_save and bool(lines))
        self.copy.setEnabled(current and pos < len(lines) and self.messages._canCopy())
        self.restart.setEnabled(current and len(lines) > 1 and pos > 0)
        # The in-game action row needs more than 525 px in some translations.
        margins = self.layout().contentsMargins()
        self.setMinimumWidth(max(525, self._actions.sizeHint().width() + margins.left() + margins.right()))
        self._fitText()

    def _fitText(self):
        # The wrapped labels change height as the user switches mode. Qt's
        # default minimum for a wrapping label only reserves a single line.
        margins = self.layout().contentsMargins()
        width = self.width() - margins.left() - margins.right()
        for label in (self.info, self.preview, self.status, self.lastCopy):
            if not label.isHidden():
                label.setMinimumHeight(max(0, label.heightForWidth(width)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fitText()

    def _save(self):
        if self.save.isEnabled():
            cfg.set(cfg.quickMessages, vars(self._preferences()))
            self.accept()

    def _saveAndOpen(self):
        if self.openInGame.isEnabled() and self.openInGame.isVisible():
            self._save()
            self.messages.openOnReturn()

    def _copy(self):
        if self._preferences() == self.messages.preferences and (copied := self.messages.copyNext()) is not None:
            self.lastCopy.setText(self.messages.copiedText(copied))
