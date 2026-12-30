from app.common.config import cfg
from app.common.icons import Icon
from app.common.qfluentwidgets import FluentIcon, PushSettingCard, SwitchSettingCard
from app.components.card_page import CardPage
from app.components.setting_cards import SliderSettingCard


class OverlaysInterface(CardPage):
    """The windows Seraphine shows beside or above the game. They need no League client: the two in-game
    ones read the running game, and the lock card is the only way to unlock a click-through overlay."""

    def __init__(self, parent=None, *, quickMessages=None):
        super().__init__(self.tr("Overlays"), parent)
        self.quickMessages = quickMessages

    def _build(self):
        self.goldOverlayCard = SwitchSettingCard(
            Icon.DESKTOPRIGHT, self.tr("Item value overlay"),
            self.tr("Show the team lead over time and rank all players by item value "
                    "in borderless or windowed mode"),
            cfg.enableGoldOverlay)
        self.goldOverlayOpacityCard = SliderSettingCard(
            cfg.goldOverlayOpacity, Icon.BLUR, self.tr("Item value overlay opacity"),
            self.tr("Opacity of the item value overlay, in percent"))
        self.goldOverlayLockCard = SwitchSettingCard(
            Icon.LOCK, self.tr("Lock item value overlay"),
            self.tr("Lock the overlay's position and let clicks pass through it to the game"),
            cfg.goldOverlayLocked)
        self.goldGroup = self.addGroup(
            self.tr("Item value overlay"),
            self.goldOverlayCard, self.goldOverlayOpacityCard, self.goldOverlayLockCard)

        self.cooldownLedgerCard = SwitchSettingCard(
            FluentIcon.STOP_WATCH, self.tr("Cooldown ledger"),
            self.tr("On Summoner's Rift, shows one row per enemy. Click an ability, "
                    "summoner spell or item you see used to time its usual cooldown.\n"
                    "You start every timer yourself; nothing is detected. Times are approximate: "
                    "they use the level and items you last saw."),
            cfg.enableCooldownLedger)
        # two explicit lines (a setting card's description does not wrap): one line taller,
        # measured with the card's stylesheet font
        ledgerText = self.cooldownLedgerCard.contentLabel
        ledgerText.ensurePolished()
        self.cooldownLedgerCard.setFixedHeight(
            self.cooldownLedgerCard.height() + ledgerText.fontMetrics().lineSpacing())
        self.cooldownLedgerScaleCard = SliderSettingCard(
            cfg.cooldownLedgerScale, FluentIcon.ZOOM, self.tr("Cooldown ledger size"),
            self.tr("Size of the cooldown ledger panel, in percent of its normal size"))
        self.ledgerGroup = self.addGroup(
            self.tr("Cooldown ledger"), self.cooldownLedgerCard, self.cooldownLedgerScaleCard)

        self.autoShowOpggCard = SwitchSettingCard(
            Icon.WINDOW, self.tr("Show OP.GG window automatically"),
            self.tr("Show OP.GG window automatically when champion selection starts"),
            cfg.autoShowOpgg)
        self.opggOnTopCard = SwitchSettingCard(
            Icon.PADDINGTOP, self.tr(
                "Show OP.GG window on top"),
            self.tr(
                "Show OP.GG window in front of other windows while selecting champions"),
            cfg.enableOpggOnTop)
        self.opggGroup = self.addGroup(self.tr("OP.GG window"), self.autoShowOpggCard, self.opggOnTopCard)

        if self.quickMessages is not None:
            card = PushSettingCard(self.tr("Configure"), FluentIcon.CHAT, self.tr("Quick messages"),
                                   self.tr("Preview presets or custom lines for game chat."), self)
            card.clicked.connect(self.quickMessages.edit)
            self.addGroup(self.tr("Game chat"), card)
