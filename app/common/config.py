from enum import Enum
import os
import sys

from PySide6.QtCore import QLocale, QSize


from .qfluentwidgets import (qconfig, QConfig, ConfigItem, BoolValidator,
                             OptionsConfigItem, OptionsValidator, ConfigSerializer,
                             RangeConfigItem, RangeValidator, ColorConfigItem,
                             Theme)
from app.common import platform
from app.common.window_size import DEFAULT_WINDOW_SIZE, WINDOW_SIZES


class Language(Enum):
    # Stable config codes and native names, in picker order. Auto is a separate
    # choice even when the system locale matches one of the installed catalogs.
    ENGLISH = "en_US", "English"
    CHINESE_SIMPLIFIED = "zh_CN", "简体中文"
    JAPANESE = "ja_JP", "日本語"
    KOREAN = "ko_KR", "한국어"
    FRENCH = "fr_FR", "Français"
    AUTO = "Auto", None

    def __init__(self, code, label):
        self.code = code
        self.label = label

    def locale(self) -> QLocale:
        if self != Language.AUTO:
            return QLocale(self.code)

        # Use the shipped catalog for regional variants such as fr_CA.
        system = QLocale().language()
        for language in Language:
            if language != Language.AUTO:
                locale = QLocale(language.code)
                if locale.language() == system:
                    return locale
        return Language.ENGLISH.locale()


class LanguageSerializer(ConfigSerializer):
    def serialize(self, language: Language):
        return language.code

    def deserialize(self, value: str):
        return next((language for language in Language if language.code == value), Language.ENGLISH)


class QSizeSerializer(ConfigSerializer):
    def serialize(self, size: QSize) -> str:
        return f"{size.width()}, {size.height()}"

    def deserialize(self, value: str) -> QSize:
        width, height = map(int, value.split(', '))
        return QSize(width, height)


class WindowSizeValidator(OptionsValidator):
    """ Any other size in the file, such as the 1134 x 826 of versions up to 1.4.40, becomes the default """

    def correct(self, value):
        return value if self.validate(value) else DEFAULT_WINDOW_SIZE


def isWin11():
    return sys.platform == 'win32' and sys.getwindowsversion().build >= 22000


class _ObsFlag(BoolValidator):
    """Fluent's default boolean correction maps invalid values to True."""
    def validate(self, value):
        return type(value) is bool

    def correct(self, value):
        return value is True


class _CloseToTray(OptionsValidator):
    """True, False, or None until the first close asks.

    The dialog answers 1 or 0, and earlier versions saved those numbers."""
    def __init__(self):
        super().__init__([None, True, False])

    def correct(self, value):
        value = super().correct(value)
        return None if value is None else bool(value)


class Config(QConfig):
    # The program path is an explicit Windows choice, separate from the recording folder.
    obsExecutable = ConfigItem("OBS", "Executable", "")
    obsEnabled = ConfigItem("OBS", "Enabled", False, _ObsFlag())
    obsPort = RangeConfigItem("OBS", "Port", 4455, RangeValidator(1, 65535))
    obsFolder = ConfigItem("OBS", "Folder", "")
    obsRename = ConfigItem("OBS", "Rename", True, _ObsFlag())
    obsAutoRecord = ConfigItem("OBS", "AutoRecord", False, _ObsFlag())
    obsUseLocalSettings = ConfigItem("OBS", "UseLocalSettings", False, _ObsFlag())

    lolFolder = ConfigItem("General", "LolPath", [])
    enableStartLolWithApp = ConfigItem("General", "EnableStartLolWithApp",
                                       False, BoolValidator())

    micaEnabled = ConfigItem(
        "Personalization", "MicaEnabled", isWin11(), BoolValidator())
    dpiScale = OptionsConfigItem("Personalization",
                                 "DpiScale",
                                 "Auto",
                                 OptionsValidator(
                                     [1, 1.25, 1.5, 1.75, 2, "Auto"]),
                                 restart=True)

    # 默认英文 (原为 AUTO, 中文系统会显示中文); 已保存的设置不受影响, 设置页仍可切换
    language = OptionsConfigItem("Personalization",
                                 "Language",
                                 Language.ENGLISH,
                                 OptionsValidator(Language),
                                 LanguageSerializer(),
                                 restart=True)

    # 胜 / 负 / 重开卡片颜色 (#AARRGGBB): OP.GG 同款蓝 / 红, 灰
    winCardColor = ColorConfigItem(
        "Personalization", "WinCardColor", '#285383e8')
    loseCardColor = ColorConfigItem(
        "Personalization", "LoseCardColor", '#28e84057')
    remakeCardColor = ColorConfigItem(
        "Personalization", "RemakeCardColor", '#289aa1ae')

    lightDeathsNumberColor = ColorConfigItem(
        "Personalization", "LightDeathsNumberColor", "#ffb60000")
    darkDeathsNumberColor = ColorConfigItem(
        "Personalization", "DarkDeathsNumberColor", "#ffff8d8d")

    careerGamesNumber = RangeConfigItem("Functions", "CareerGamesNumber", 20,
                                        RangeValidator(10, 100))
    apiConcurrencyNumber = RangeConfigItem("Functions", "ApiConcurrencyNumber", 1,
                                           RangeValidator(1, 100), restart=True)

    gameInfoFilter = ConfigItem(
        "Functions", "GameInfoFilter", False, BoolValidator())

    autoShowOpgg = ConfigItem("Functions", "AutoShowOpgg", True,
                              BoolValidator())
    enableOpggOnTop = ConfigItem(
        "Functions", "EnableOpggOnTop", False, BoolValidator())
    enableAutoAcceptMatching = ConfigItem("Functions",
                                          "EnableAutoAcceptMatching", False,
                                          BoolValidator())
    enableAutoReconnect = ConfigItem("Functions",
                                     "EnableAutoReconnect", False,
                                     BoolValidator())
    autoHonor = ConfigItem("Functions", "AutoHonor", False, BoolValidator())
    autoPlayAgain = ConfigItem("Functions", "AutoPlayAgain", False, BoolValidator())
    autoMatchmaking = ConfigItem("Functions", "AutoMatchmaking", False, BoolValidator())
    matchmakingMinimumMembers = RangeConfigItem(
        "Functions", "MatchmakingMinimumMembers", 1, RangeValidator(1, 99))
    matchmakingDelay = RangeConfigItem(
        "Functions", "MatchmakingDelay", 5, RangeValidator(0, 2**31 - 1))
    matchmakingIgnoreInvitees = ConfigItem(
        "Functions", "MatchmakingIgnoreInvitees", False, BoolValidator())
    rematchStrategy = OptionsConfigItem(
        "Functions", "RematchStrategy", "never",
        OptionsValidator(["never", "fixed-duration", "estimated-duration"]))
    rematchFixedDuration = RangeConfigItem(
        "Functions", "RematchFixedDuration", 2, RangeValidator(1, 2**31 - 1))
    autoReply = ConfigItem("Functions", "AutoReply", False, BoolValidator())
    autoReplyText = ConfigItem("Functions", "AutoReplyText", "")
    autoSendARAMTeamSide = ConfigItem("Functions", "AutoSendARAMTeamSide", False, BoolValidator())
    aramVisibleToTeam = ConfigItem("Functions", "AramVisibleToTeam", False, BoolValidator())

    autoAcceptMatchingDelay = RangeConfigItem(
        "Functions", "AutoAcceptMatchingDelay", 0, RangeValidator(0, 11))

    # Windows, with auto accept on: minimize the client again when it comes to the front
    # for a ready check (app/common/client_focus.py)
    hideClientOnReadyCheck = ConfigItem(
        "Functions", "HideClientOnReadyCheck", False, BoolValidator())

    enableAutoSelectTimeoutCompleted = ConfigItem("Functions",
                                                  "EnableAutoSelectTimeoutCompleted", False,
                                                  BoolValidator())

    enableRandomSkin = ConfigItem(
        "Functions", "enableRandomSkin", False, BoolValidator())

    enableAutoSelectChampion = ConfigItem(
        "Functions", "EnableAutoSelectChampion", False, BoolValidator())
    autoSelectChampion = ConfigItem(
        "Functions", "AutoSelectChampion", [])
    autoSelectChampionTop = ConfigItem(
        "Functions", "AutoSelectChampionTop", [])
    autoSelectChampionJug = ConfigItem(
        "Functions", "AutoSelectChampionJug", [])
    autoSelectChampionMid = ConfigItem(
        "Functions", "AutoSelectChampionMid", [])
    autoSelectChampionBot = ConfigItem(
        "Functions", "AutoSelectChampionBot", [])
    autoSelectChampionSup = ConfigItem(
        "Functions", "AutoSelectChampionSup", [])

    enableAutoBanChampion = ConfigItem(
        "Functions", "EnableAutoBanChampion", False, BoolValidator())
    autoBanChampion = ConfigItem(
        "Functions", "AutoBanChampion", [])
    autoBanChampionTop = ConfigItem(
        "Functions", "AutoBanChampionTop", [])
    autoBanChampionJug = ConfigItem(
        "Functions", "AutoBanChampionJug", [])
    autoBanChampionMid = ConfigItem(
        "Functions", "AutoBanChampionMid", [])
    autoBanChampionBot = ConfigItem(
        "Functions", "AutoBanChampionBot", [])
    autoBanChampionSup = ConfigItem(
        "Functions", "AutoBanChampionSup", [])

    autoBanDelay = RangeConfigItem(
        "Functions", "AutoBanDelay", 0, RangeValidator(0, 25))
    pretentBan = ConfigItem("Functions", "PrententBan", False, BoolValidator())
    enableEmptyBan = ConfigItem(
        "Functions", "EnableEmptyBan", False, BoolValidator())

    autoAcceptCeilSwap = ConfigItem(
        "Functions", "AutoAcceptCeilSwap", False, BoolValidator())
    autoAcceptChampTrade = ConfigItem(
        "Functions", "AutoAcceptChampTrade", False, BoolValidator())
    enableAramBenchSwap = ConfigItem(
        "Functions", "EnableAramBenchSwap", False, OptionsValidator([False, True]))
    aramBenchChampions = ConfigItem("Functions", "AramBenchChampions", [])
    aramBenchSwapDelay = RangeConfigItem(
        "Functions", "AramBenchSwapDelay", 3, RangeValidator(1, 10))

    # 排位选人: 用 Riot Client 聊天房名单补出被 Riot 标为 HIDDEN 的队友.
    # 只进 config.json, 无设置界面 / 翻译.
    revealHiddenTeammates = ConfigItem(
        "Functions", "RevealHiddenTeammates", True, BoolValidator())

    lastNoticeSha = ConfigItem("Other", "LastNoticeSha", "")
    starInvitationSeen = ConfigItem("Other", "StarInvitationSeen", False, BoolValidator())
    obsTipsSeen = ConfigItem("Other", "ObsTipsSeen", False, _ObsFlag())

    enableCloseToTray = ConfigItem(
        "General", "EnableCloseToTray", None, _CloseToTray())

    searchHistory = ConfigItem(
        "Other", "SearchHistory", ""
    )

    # The signed-in account of the last client session on a server OP.GG covers:
    # {'gameName', 'tagLine', 'region', 'puuid'}, or {} when there is none. Always set as
    # a whole new dict. Only in config.json, no settings card (see opgg_source)
    opggAccount = ConfigItem("Other", "OpggAccount", {})
    # The OP.GG region code of the last player lookup made with the client closed, or ""
    opggLookupRegion = ConfigItem("Other", "OpggLookupRegion", "")

    enableGameStartMinimize = ConfigItem("General",
                                         "EnableGameStartMinimize", False,
                                         BoolValidator())

    enableCheckUpdate = ConfigItem("General",
                                   "EnableCheckUpdate", True,
                                   BoolValidator())

    # Packaged builds: download + stage a newer release in the background and only
    # ask for a restart (off -> the update dialog)
    autoDownloadUpdate = ConfigItem("General", "AutoDownloadUpdate", True,
                                    BoolValidator())

    logLevel = OptionsConfigItem(
        "General", "LogLevel", 40, OptionsValidator([10, 20, 30, 40]), restart=True)

    enableProxy = ConfigItem("General", "EnableProxy", False, BoolValidator())
    proxyAddr = ConfigItem("General", "HttpProxy", "")

    opggRegion = ConfigItem("Functions", "OpggRegion", "kr",
                            OptionsValidator(["kr", "na", "global"]), restart=True)
    opggTier = ConfigItem("Functions", "OpggTier", "emerald_plus", OptionsValidator([
        "ibsg", "gold_plus", "platinum_plus", "emerald_plus", "diamond_plus", "master", "master_plus", "grandmaster", "challenger"
    ]))
    opggPosition = ConfigItem("Functions", "OpggPosition", "MID", OptionsValidator([
        "TOP", "JUNGLE", "MID", "ADC", "SUPPORT"]))

    enableReserveGameinfo = ConfigItem(
        "Functions", "EnableReserveGameinfo", False, BoolValidator())

    # In-game item gold overlay (opt-in): opacity in percent, lock = click-through
    enableGoldOverlay = ConfigItem(
        "Functions", "EnableGoldOverlay", False, BoolValidator())
    goldOverlayOpacity = RangeConfigItem(
        "Functions", "GoldOverlayOpacity", 85, RangeValidator(30, 100))
    goldOverlayLocked = ConfigItem(
        "Functions", "GoldOverlayLocked", False, BoolValidator())
    # [x, y] of the overlay's top-left corner; empty = default spot
    goldOverlayPos = ConfigItem("Other", "GoldOverlayPos", [])

    # In-game cooldown ledger panel (opt-in); shares goldOverlayLocked with the overlay
    enableCooldownLedger = ConfigItem(
        "Functions", "EnableCooldownLedger", False, BoolValidator())
    # [x, y] of the ledger panel's top-left corner; empty = default spot
    cooldownLedgerPos = ConfigItem("Other", "CooldownLedgerPos", [])
    # the ledger panel's size, in percent of its normal size
    cooldownLedgerScale = RangeConfigItem(
        "Functions", "CooldownLedgerScale", 100, RangeValidator(80, 200))

    # In-game shortcut, copy preset and custom lines. One-click chat is a separate opt-in.
    quickMessages = ConfigItem("Functions", "QuickMessages", {})

    enableSilent = ConfigItem(
        "General", "EnableSilent", False, BoolValidator())

    # Volume of the recording player in percent; set in the player, no settings card
    reviewVolume = RangeConfigItem("Other", "ReviewVolume", 100, RangeValidator(0, 100))

    windowSize = OptionsConfigItem(
        "Personalization", "WindowSize", DEFAULT_WINDOW_SIZE,
        WindowSizeValidator(WINDOW_SIZES), QSizeSerializer())

    streamPrivacy = ConfigItem("Personalization", "StreamPrivacy", False, BoolValidator())

    # Performance log (app/common/perf_log.py): only in config.json, no settings card
    perfLog = ConfigItem("Debug", "PerfLog", False, BoolValidator(), restart=True)
    # Separate request slots for champ-select actions and icon downloads
    # (app/lol/connector.py, retry's lane): only in config.json, no settings card
    separateSlots = ConfigItem("Debug", "SeparateSlots", False, BoolValidator(), restart=True)


YEAR = 2023
AUTHOR = "Ezeki3lRchy"
VERSION = "1.4.70"
BETA = None
FEEDBACK_URL = "https://github.com/Ezeki3lRchy/Seraphine/issues?q=is%3Aissue"
GITHUB_URL = "https://github.com/Ezeki3lRchy/Seraphine"
LOCAL_PATH = platform.config_dir()

cfg = Config()

# 默认跟随系统深浅色 (qfluentwidgets 默认是 Light); 运行中系统切换时由 MainWindow 的
# SystemThemeListener 即时跟随. 必须改继承来的同一个配置项: SystemThemeListener 读的是
# qconfig.themeMode, 子类另建一个配置项它看不到
cfg.themeMode.defaultValue = Theme.AUTO
cfg.themeMode.value = Theme.AUTO

qconfig.load(os.path.join(LOCAL_PATH, "config.json"), cfg)


def isChineseText() -> bool:
    return cfg.language.value.locale().language() == QLocale.Chinese
