"""The streamer privacy setting also works without the League client."""
from app.common.config import cfg
from app.common.icons import Icon
from app.common.qfluentwidgets import SwitchSettingCard


class StreamPrivacyCard(SwitchSettingCard):
    def __init__(self, parent=None):
        super().__init__(
            Icon.LOCK, self.tr("Streamer privacy"),
            self.tr("Hide player identities and notes in Game Information and live item value.\n"
                    "Also hide your sidebar identity and the Home account list.\n"
                    "Career, Saved Players, Media and League itself can still show names."),
            cfg.streamPrivacy, parent)
        self.switchButton.indicator.setAccessibleName(self.titleLabel.text())
        self.contentLabel.ensurePolished()
        self.setFixedHeight(self.height() + 2 * self.contentLabel.fontMetrics().lineSpacing())
