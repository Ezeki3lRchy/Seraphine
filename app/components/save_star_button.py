"""Star toggle that saves / removes the shown player (Career header, Search header)."""
from PySide6.QtCore import Qt

from app.common.icons import Icon
from app.common.qfluentwidgets import (ToolButton, ToolTipFilter, ToolTipPosition, InfoBar,
                                       InfoBarPosition)
from app.common.signals import signalBus
from app.lol import saved_players


class StarToolTipFilter(ToolTipFilter):
    """Shows the tooltip of the disabled star too when it says what the button needs"""

    def _canShowToolTip(self) -> bool:
        star = self.parent()
        return bool(star.toolTip()) and (star.isEnabled() or star.needsClient)


class SaveStarButton(ToolButton):
    def __init__(self, parent=None):
        # ToolButton(icon, parent) re-enters __init__ through its overload: pass the parent
        # alone and set the icon afterwards
        super().__init__(parent)
        self.setIcon(Icon.STAR)
        self.puuid = None
        self.name = ''
        self.iconId = None
        self.rank = None
        self.region = None
        self.needsClient = False

        self.installEventFilter(StarToolTipFilter(self, 500, ToolTipPosition.TOP))
        self.clicked.connect(self.__onClicked)
        signalBus.savedPlayersChanged.connect(self.__updateState)
        self.setPlayer(None)

    def setPlayer(self, puuid, name='', iconId=None, rank=None, needsClient=False, region=None):
        """
        The player shown next to the button; None disables it. With `needsClient` the
        disabled button's tooltip says that saving this player needs the LoL client.
        `region` is the OP.GG region a saved entry gets (the region of an OP.GG page);
        None takes the connected client's
        """
        self.puuid = puuid
        self.name = name
        self.iconId = iconId
        self.rank = rank
        self.region = region
        self.needsClient = needsClient and puuid is None
        self.__updateState()

    def __updateState(self):
        self.setEnabled(self.puuid is not None)
        saved = self.puuid is not None and saved_players.isSaved(self.puuid)
        self.setIcon(Icon.STARFILLED if saved else Icon.STAR)
        if self.needsClient:
            self.setToolTip(self.tr("Start the LoL client to save this player."))
        else:
            self.setToolTip(self.tr("Remove from saved players") if saved
                            else self.tr("Save player"))

    def __onClicked(self):
        if saved_players.isSaved(self.puuid):
            saved_players.remove(self.puuid)
        elif not saved_players.add(self.puuid, self.name, self.iconId, self.rank,
                                   region=self.region):
            InfoBar.warning(
                self.tr("Saved players list is full"),
                self.tr("Remove someone from Saved players first (at most %1).").replace(
                    "%1", str(saved_players.MAX_PLAYERS)),
                orient=Qt.Vertical,
                position=InfoBarPosition.BOTTOM_RIGHT,
                duration=5000,
                parent=self.window())
            return

        signalBus.savedPlayersChanged.emit()
