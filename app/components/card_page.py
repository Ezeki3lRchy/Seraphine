"""A page of the sidebar that is made of setting cards."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QWidget

from app.common.qfluentwidgets import ExpandLayout
from app.common.style_sheet import StyleSheet
from app.components.seraphine_interface import SeraphineInterface
from app.components.setting_cards import ReadableSettingCardGroup


class CardPage(SeraphineInterface):
    """Every group of the page is in view, one below the other under its own heading. The cards
    are built when the page is first shown."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.groups = []
        self._built = False
        self._connected = True

        self.titleLabel = QLabel(title, self)
        self.titleLabel.setObjectName("titleLabel")
        self.scrollWidget = QWidget()
        self.scrollWidget.setObjectName("scrollWidget")
        self.expandLayout = ExpandLayout(self.scrollWidget)
        self.expandLayout.setSpacing(24)
        self.expandLayout.setContentsMargins(36, 0, 36, 0)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setViewportMargins(0, 84, 0, 20)
        self.setWidget(self.scrollWidget)
        self.setWidgetResizable(True)
        StyleSheet.CARD_PAGE.apply(self)
        self.titleLabel.move(36, 18)

    def showEvent(self, event):
        self.build()
        super().showEvent(event)

    def build(self):
        if not self._built:
            self._built = True
            self._build()
            self.setClientConnected(self._connected)

    def _build(self):
        """Add the groups."""
        raise NotImplementedError

    def addGroup(self, title, *cards):
        group = ReadableSettingCardGroup(title, self.scrollWidget)
        for card in cards:
            group.addSettingCard(card)
        self.expandLayout.addWidget(group)
        group.show()
        self.groups.append(group)
        return group

    def setClientConnected(self, connected):
        """The cards of most pages act on the League client."""
        self._connected = connected
        for group in self.groups:
            group.setEnabled(connected)
