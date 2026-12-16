"""Playback from an expanded match, using the user's default video player."""
import asyncio
from html import escape
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
import shiboken6

from app.common.config import cfg
from app.common.logger import logger
from app.common.qfluentwidgets import (Action, FluentIcon, InfoBar, InfoBarPosition, RoundMenu,
                                       ToolButton, ToolTipFilter, ToolTipPosition)
from app.common.signals import signalBus
from app.lol.connector import connector
from app.lol.recording_match import Match, account_key
from app.lol.recordings import playable_clips


def attachRecordings(title, game_id, puuid):
    """Called for the signed-in player's detail panel only. Never query per list row."""
    account = account_key(puuid)
    if not account or not cfg.get(cfg.obsEnabled) or not cfg.get(cfg.obsFolder):
        return
    if not str(game_id).isascii() or not str(game_id).isdigit() or len(str(game_id)) > 19:
        return
    match = Match((connector.server or '').upper(), int(game_id), account)
    if not 0 < match.game_id < 2**63:
        return
    old = title.findChild(RecordingButton)
    if old is not None:
        old._clear()
        old.reviewButton.setParent(None)
        old.reviewButton.deleteLater()
        old.setParent(None)
        old.deleteLater()
    button = RecordingButton(match, title)
    # Keep the copy button on the left. Its geometry bounds the painted game ID.
    title.titleBarLayout.addWidget(button.reviewButton)
    title.titleBarLayout.addWidget(button)
    button.refresh()


class RecordingButton(ToolButton):
    def __init__(self, match, parent):
        super().__init__(parent)
        self.setIcon(FluentIcon.MOVIE)
        self.reviewButton = ToolButton(FluentIcon.LIBRARY, parent)
        self.reviewButton.setFixedSize(34, 34)
        self.reviewButton.setToolTip(self.tr("Review in Seraphine"))
        self.reviewButton.setAccessibleName(self.reviewButton.toolTip())
        self.reviewButton.installEventFilter(ToolTipFilter(self.reviewButton, 500, ToolTipPosition.LEFT))
        self.reviewButton.clicked.connect(self._review)
        self.reviewButton.hide()
        self.match = match
        self.clips = ()
        self.task = None
        self._dirty = False
        self.setFixedSize(34, 34)
        self.hide()
        self.installEventFilter(ToolTipFilter(self, 500, ToolTipPosition.LEFT))
        self.clicked.connect(self._choose)
        signalBus.obsStatusChanged.connect(self._status)
        signalBus.obsDirectoryChanged.connect(self.refresh)
        signalBus.recordingLinksChanged.connect(self._changed)
        signalBus.recordingContext.connect(self._context)
        signalBus.currentSummonerProfileChanged.connect(self._profile)

    def _review(self):
        if (self.match and self.clips and self.isVisible() and cfg.get(cfg.obsEnabled)
                and str(self.parentWidget().gameId) == str(self.match.game_id)
                and self.match.server == (connector.server or '').upper()
                and self.clips[0].path.parent == Path(cfg.get(cfg.obsFolder))):
            signalBus.reviewRequested.emit(self.match)

    def _context(self, phase, session):
        if not phase:
            self._clear()

    def _profile(self, data):
        if self.match and account_key(data.get('puuid')) != self.match.account:
            self._clear()

    def _clear(self):
        self.match = None
        self.clips = ()
        self.hide()
        self.reviewButton.hide()
        if self.task and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()

    def _status(self, state, detail):
        if state in ('off', 'connecting'):
            self.refresh()

    def _changed(self, match):
        if match != self.match:
            return
        if self.task and not self.task.done():
            # A newly indexed file must not cancel a click already being validated.
            self._dirty = True
        else:
            self.refresh()

    def _after_load(self, task):
        if shiboken6.isValid(self) and self.task is task and self._dirty and self.match:
            self.refresh()

    def refresh(self, selected=None):
        if selected is None:
            self._dirty = False
        if self.task:
            self.task.cancel()
        if (not self.match or not cfg.get(cfg.obsEnabled) or not cfg.get(cfg.obsFolder)
                or self.match.server != (connector.server or '').upper()):
            self.clips = ()
            self.hide()
            self.reviewButton.hide()
            return
        folder = Path(cfg.get(cfg.obsFolder))
        if self.clips and self.clips[0].path.parent != folder:
            self.clips = ()
            self.hide()
            self.reviewButton.hide()
        self.task = asyncio.create_task(self._load(folder, selected))
        self.task.add_done_callback(self._after_load)

    async def _load(self, folder, selected):
        try:
            clip_id = selected.id if selected is not None else None
            clips = await playable_clips(folder, self.match, clip_id)
        except Exception as exc:
            logger.warning(f"recording lookup: {type(exc).__name__}", "OBS")
            clips = None
        if (not shiboken6.isValid(self) or self.task is not asyncio.current_task()
                or not self.match or not cfg.get(cfg.obsEnabled)
                or folder != Path(cfg.get(cfg.obsFolder)) or self.match.server != (connector.server or '').upper()):
            return
        if selected is not None:
            # Closing a detail panel hides it immediately, but Qt can defer
            # deleting its widgets until after this disk check returns.
            if not self.isVisible():
                return
            if str(self.parentWidget().gameId) != str(self.match.game_id):
                self._clear()
                return
        if clips is None:
            # A temporary index failure says nothing about the file's identity.
            # Keep the selection available to retry, but never launch it unchecked.
            if selected is not None:
                self._unavailable()
            return
        if selected is None:
            self.clips = clips
        elif selected not in clips:
            self.clips = tuple(clip for clip in self.clips if clip != selected)
        self.setVisible(bool(self.clips))
        self.reviewButton.setVisible(bool(self.clips))
        label = self.tr("Choose a recording") if len(self.clips) > 1 else self.tr("Play local recording")
        self.setToolTip(label)
        self.setAccessibleName(label)
        if selected is not None:
            # Revalidate the indexed file after a click, including clicks on old menu items.
            if selected not in clips or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(selected.path))):
                self._unavailable()

    def _unavailable(self):
        InfoBar.warning(self.tr("Recording unavailable"),
                        self.tr("Check the recording folder and your default video player."),
                        position=InfoBarPosition.BOTTOM_RIGHT, duration=4000, parent=self.window())

    def _choose(self):
        if len(self.clips) == 1:
            self.refresh(self.clips[0])
        elif self.clips:
            menu = RoundMenu(parent=self)
            menu.setAttribute(Qt.WA_DeleteOnClose)
            metrics = menu.view.fontMetrics()
            # Fit a normal generated name and leave room for icons and margins
            # on smaller screens. Keep very long camera names readable on hover.
            available = self.screen().availableGeometry().width() - 120
            width = max(80, min(available, metrics.horizontalAdvance('0' * 80)))
            for clip in self.clips:
                name = metrics.elidedText(clip.path.name, Qt.ElideMiddle, width)
                action = Action(FluentIcon.PLAY, name.replace('&', '&&'), menu)
                if name != clip.path.name:
                    action.setToolTip(escape(clip.path.name))
                action.triggered.connect(lambda checked=False, selected=clip: self.refresh(selected))
                menu.addAction(action)
            menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
