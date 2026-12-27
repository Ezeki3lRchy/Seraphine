"""What the app knows about League's in-game settings: which key of which file a setting
is, the control it needs, its range and its default. No Qt, no files.

Labels are keys of the game's own string table (``options_*``), so the page shows the same
words as the game in each language: ``app/resource/options/names.json``, built by
``tools/build_game_settings_names.py``. The groups, their order, the slider ranges and the
values of the dropdowns come from the game's own options screen (its definition is in
Community Dragon's ``lolcommon.cdtb.bin.json``, game 16.24).

Two input modes have their own bindings: ``classic`` (point and click: ``GameEvents``,
``HUDEvents``, ``ShopEvents``, ``PracticeToolEvents``) and ``wasd`` (section ``WASD``).
"""
import re
from collections import namedtuple
from dataclasses import dataclass

GAME, INPUT = "game", "input"
# file: GAME (game.cfg) or INPUT (input.ini); PersistedSettings.json holds both
Key = namedtuple("Key", "file section name")

SWITCH, SLIDER, CHOICE, BINDING, RESOLUTION = "switch", "slider", "choice", "binding", "resolution"

UNBOUND = "[<Unbound>]"
MODIFIERS = ("Shift", "Ctrl", "Alt")  # in the order the client writes them
SLOTS = 2
NUMBER = r"-?[0-9]+(\.[0-9]+)?"


@dataclass(frozen=True)
class Option:
    key: Key
    label: str
    kind: str
    default: str = ""
    inverted: bool = False   # SWITCH: on in the game's screen is "0" in the file
    low: float = 0           # SLIDER: range in the file, and what `high` is shown as
    high: float = 1
    shown: int = 100
    integer: bool = False
    choices: tuple = ()      # CHOICE: (value, label)
    smart: Key = None        # BINDING: the "quick cast" switch of this binding
    height: Key = None       # RESOLUTION: the key of the height (`key` is the width)
    macOnly: bool = False    # the game shows it only on macOS

    def normal(self, value):
        """``value`` as the game writes it, or None when it is no value of this setting."""
        if not isinstance(value, str):
            return None
        text = value.strip()
        if self.kind == SWITCH:
            return text if text in ("0", "1") else None
        if self.kind == CHOICE:
            return text if text in [v for v, _ in self.choices] else None
        if self.kind == RESOLUTION:
            return text if re.fullmatch(r"[1-9][0-9]{2,4}", text) and 480 <= int(text) <= 16384 else None
        if self.kind == BINDING:
            return value if parseBinding(value) is not None else None

        if not re.fullmatch(NUMBER, text):
            return None
        number = float(text)
        if not self.low <= number <= self.high:
            return None
        return str(round(number)) if self.integer else f"{number:.4f}"

    def same(self, a, b):
        """Whether the game reads ``a`` and ``b`` as the same value."""
        if a == b:
            return True
        if self.kind == BINDING:
            a, b = parseBinding(a), parseBinding(b)
            return a is not None and a == b
        a, b = self.normal(a), self.normal(b)
        return a is not None and a == b


@dataclass(frozen=True)
class Group:
    label: str
    options: tuple
    mode: str = ""  # hotkeys: the input mode the group belongs to


def _splitBinding(value):
    """The slots of a binding as lists of tokens, or None when it is not one."""
    slots, tokens, i = [], [], 0
    while i < len(value):
        if value[i] == ",":
            slots.append(tokens)
            tokens = []
            i += 1
            continue
        # "[]]" is the key "]"
        match = re.compile(r"\[(\]|[^\]\x00-\x1f]{1,24})\]").match(value, i)
        if match is None:
            return None
        tokens.append(match[1])
        i = match.end()

    return [*slots, tokens]


def parseBinding(value):
    """``"[Ctrl][q],[F1]"`` -> ``[("Ctrl", "q"), ("F1",)]``: a tuple of tokens per slot, an
    empty tuple for a slot without a key; None when ``value`` is not a binding."""
    slots = _splitBinding(value.strip()) if value.strip() else [[]]
    if slots is None:
        return None

    parsed = []
    for tokens in slots:
        if tokens in (["<Unbound>"], [" "]):
            tokens = []
        modifiers = [m for m in MODIFIERS if m in tokens]
        parsed.append((*modifiers, *(t for t in tokens if t not in MODIFIERS)))
    while len(parsed) > 1 and not parsed[-1]:
        parsed.pop()

    return parsed


def formatBinding(slots):
    slots = list(slots)
    while len(slots) > 1 and not slots[-1]:
        slots.pop()
    return ",".join("".join(f"[{t}]" for t in slot) or UNBOUND for slot in slots)


def _game(section, name):
    return Key(GAME, section, name)


def _switch(section, name, label, default="1", **kwargs):
    return Option(_game(section, name), label, SWITCH, default, **kwargs)


def _slider(section, name, label, default, **kwargs):
    return Option(_game(section, name), label, SLIDER, default, **kwargs)


def _choice(section, name, label, default, *choices):
    return Option(_game(section, name), label, CHOICE, default, choices=choices)


def _volume(name, label):
    return (_slider("Volume", f"{name}Volume", label, "0.7500"),)


_IF = "options_interface_"
_WASD = "poro_wasd_options_flashhandlingtype_"
_DIRECTION = (("0", _WASD + "cursor_enhanced"), ("1", _WASD + "cursor_only"),
              ("2", _WASD + "cursor_fallback"))
_CAMERA = (("0", "options_movementheader_option2_label"),
           ("1", "options_movementheader_option1_label"),
           ("2", "options_movementheader_option3_label"))
_LOCK = "options_controls_cameralockmode_"
_QUALITY = tuple((str(i), f"options_video_qualitylevel_{name}") for i, name in enumerate(
    ("verylow", "low", "medium", "high", "veryhigh")))

CLASSIC_LABEL = "options_movementheader_classiccontrol_label"
WASD_LABEL = "options_movementheader_moderncontrol_label"

MOVEMENT_MODE = _choice("HUD", "Movement Mode", "options_hotkeys_primaryhotkeys_label", "0",
                        ("0", CLASSIC_LABEL), ("1", WASD_LABEL))

# --------------------------------------------------------------------------- hotkeys

_H = "options_hotkeys_additionalhotkeys_"
_CAST = _H + "abilitiesandsummonerspells_"
_PRIMARY = "options_hotkeys_primaryhotkeys_"

# (label, name in the event, whether the plain event is "UseX", not "CastX")
_SPELLS = (*((_PRIMARY + f"abilities_spell{i}", f"Spell{i}", False) for i in range(1, 5)),
           *((_PRIMARY + f"summonerspells_summonerspell{i}", f"AvatarSpell{i}", False)
             for i in (1, 2)),
           (_CAST + "rolequestactive", "RoleBound", False))
_ITEMS = (*((_PRIMARY + f"items_item{i}", f"Item{i}", True) for i in range(1, 7)),
          (_PRIMARY + "trinket_trinket", "VisionItem", True))
_CAST_MODES = (("normalcast", "NormalCast"), ("quickcast", "SmartCast"),
               ("quickcastwithindicator", "SmartCastWithIndicator"), ("selfcast", "SelfCast"),
               ("quickplusselfcast", "SmartPlusSelfCast"),
               ("quickcastwithindicatorplusselfcast", "SmartPlusSelfCastWithIndicator"))

# Group label, then "label  classic event  WASD event"; "~" = _H, "-" = not in that mode.
_EVENTS = """
@ ~playermovement_label
options_hotkeys_movement_forward  -  MoveUp
options_hotkeys_movement_left  -  MoveLeft
options_hotkeys_movement_back  -  MoveDown
options_hotkeys_movement_right  -  MoveRight
~playermovement_playermoveclick  GameEvents/evtPlayerMoveClick  -
~playermovement_playerattackmoveclick  GameEvents/evtPlayerAttackMoveClick  -
~playermovement_playerattackonlyclick  GameEvents/evtPlayerAttackOnlyClick  -
~playermovement_playerattackmove  GameEvents/evtPlayerAttackMove  -
~playermovement_playerholdposition  GameEvents/evtPlayerHoldPosition  -
~playermovement_playerstopposition  GameEvents/evtPlayerStopPosition  -
~playermovement_movepetclick  GameEvents/evtPetMoveClick  PetMoveClick
~selectobject  -  SelectObject
~interactwithobject  -  InteractWithObject
wasd_options_hotkeys_primaryhotkeys_autoattack_label  -  AutoAttack
poro_elephan_castaction  -  CastAction
poro_wasd_options_cancelcurrentactions  -  CancelCurrentActions
@ ~abilitiesandsummonerspells_label
~abilitiesandsummonerspells_levelupspell1  GameEvents/evtLevelSpell1  LevelSpell1
~abilitiesandsummonerspells_levelupspell2  GameEvents/evtLevelSpell2  LevelSpell2
~abilitiesandsummonerspells_levelupspell3  GameEvents/evtLevelSpell3  LevelSpell3
~abilitiesandsummonerspells_levelupspell4  GameEvents/evtLevelSpell4  LevelSpell4
~abilitiesandsummonerspells_targetchampionsonly  GameEvents/evtChampionOnly  ChampionOnly
~abilitiesandsummonerspells_teleporthome  GameEvents/evtUseItem7  UseItem7
~abilitiesandsummonerspells_championspecificinteraction1  GameEvents/evtChampionSpecificInteractionButton1Click  ChampionSpecificInteraction1
~abilitiesandsummonerspells_championspecificinteraction2  GameEvents/evtChampionSpecificInteractionButton2Click  ChampionSpecificInteraction2
~abilitiesandsummonerspells_championspecificinteraction3  GameEvents/evtChampionSpecificInteractionButton3Click  ChampionSpecificInteraction3
~abilitiesandsummonerspells_championspecificinteraction4  GameEvents/evtChampionSpecificInteractionButton4Click  ChampionSpecificInteraction4
~abilitiesandsummonerspells_championspecificinteraction5  GameEvents/evtChampionSpecificInteractionButton5Click  ChampionSpecificInteraction5
~abilitiesandsummonerspells_championspecificinteraction6  GameEvents/evtChampionSpecificInteractionButton6Click  ChampionSpecificInteraction6
@ ~cameracontrol_label
~cameracontrol_centercameraonchampion  GameEvents/evtCameraSnap  CameraSnap
~cameracontrol_togglecameralock  GameEvents/evtCameraLockToggle  CameraLockToggle
~cameracontrol_selectself  GameEvents/evtSelectSelf  SelectSelf
~cameracontrol_selectally1  GameEvents/evtSelectAlly1  SelectAlly1
~cameracontrol_selectally2  GameEvents/evtSelectAlly2  SelectAlly2
~cameracontrol_selectally3  GameEvents/evtSelectAlly3  SelectAlly3
~cameracontrol_selectally4  GameEvents/evtSelectAlly4  SelectAlly4
~cameracontrol_cycleallies  GameEvents/evtCycleAllies  CycleAllies
~cameracontrol_scrollup  GameEvents/evtScrollUp  ScrollUp
~cameracontrol_scrolldown  GameEvents/evtScrollDown  ScrollDown
~cameracontrol_scrollleft  GameEvents/evtScrollLeft  ScrollLeft
~cameracontrol_scrollright  GameEvents/evtScrollRight  ScrollRight
~cameracontrol_dragscroll  GameEvents/evtOnUIMouse4Pan  OnUIMouse4Pan
~cameracontrol_dragscrolllock  GameEvents/evtDragScrollLock  DragScrollLock
poro_elephant_options_scout_ahead_mode_toggle  GameEvents/evtFreeDynamicCameraToggle  FreeDynamicCameraToggle
@ ~display_label
~display_showhealthbars  GameEvents/evtShowHealthBars  ShowHealthBars
~display_showsummonernames  GameEvents/evtShowSummonerNames  ShowSummonerNames
~display_showhidehud  GameEvents/evtDrawHud  DrawHud
~display_togglefpsdisplay  HUDEvents/evtToggleFPSAndLatency  ToggleFPSAndLatency
@ ~communication_label
~communication_alertping  GameEvents/evntPlayerPingCursor  PlayerPingCursor
~communication_quickalertping  GameEvents/evntPlayerPing  PlayerPing
~communication_cautionping  GameEvents/evntPlayerPingCursorDanger  PlayerPingCursorDanger
~communication_quickcautionping  GameEvents/evntPlayerPingDanger  PlayerPingDanger
~communication_onmywayping  GameEvents/evtPlayerPingOMW  PlayerPingOMW
~communication_missingenemyping  GameEvents/evtPlayerPingMIA  PlayerPingMIA
~communication_retreatping  GameEvents/evtPlayerPingRadialDanger  PlayerPingRadialDanger
~communication_assistmeping  GameEvents/evtPlayerPingComeHere  PlayerPingComeHere
~communication_pushping  GameEvents/evtPlayerPingPush  PlayerPingPush
~communication_allinping  GameEvents/evtPlayerPingAllIn  PlayerPingAllIn
~communication_quickareaiswardedping  GameEvents/evtPlayerPingAreaIsWarded  PlayerPingAreaIsWarded
~communication_visionneededping  GameEvents/evtPlayerPingVisionNeeded  PlayerPingVisionNeeded
~communication_chathistory  GameEvents/evtChatHistory  ChatHistory
@ options_hotkeys_expression_label
~communication_joke  GameEvents/evtEmoteJoke  EmoteJoke
~communication_taunt  GameEvents/evtEmoteTaunt  EmoteTaunt
~communication_dance  GameEvents/evtEmoteDance  EmoteDance
~communication_laugh  GameEvents/evtEmoteLaugh  EmoteLaugh
~communication_toggle  GameEvents/evtEmoteToggle  EmoteToggle
~communication_masteryemote  GameEvents/evtChampMasteryDisplay  ChampMasteryDisplay
~communication_fistbump  GameEvents/evtReciprocityTrigger  ReciprocityTrigger
~communication_mybad  GameEvents/evtReciprocityMyBadTrigger  ReciprocityMyBadTrigger
@ options_hotkeys_emote_label
~communication_openemotewheel  GameEvents/evtRadialEmoteOpen  OpenEmoteWheel
~communication_quickopenemotewheel  GameEvents/evtRadialEmoteInstantOpen  QuickOpenEmoteWheel
~communication_quickplayemotenorth  GameEvents/evtRadialEmotePlaySlot0  DirectionalEmoteNorth
~communication_quickplayemotenortheast  GameEvents/evtRadialEmotePlaySlot1  DirectionalEmoteNorthEast
~communication_quickplayemoteeast  GameEvents/evtRadialEmotePlaySlot2  DirectionalEmoteEast
~communication_quickplayemotesoutheast  GameEvents/evtRadialEmotePlaySlot3  DirectionalEmoteSouthEast
~communication_quickplayemotesouth  GameEvents/evtRadialEmotePlaySlot4  DirectionalEmoteSouth
~communication_quickplayemotesouthwest  GameEvents/evtRadialEmotePlaySlot5  DirectionalEmoteSouthWest
~communication_quickplayemotewest  GameEvents/evtRadialEmotePlaySlot6  DirectionalEmoteWest
~communication_quickplayemotenorthwest  GameEvents/evtRadialEmotePlaySlot7  DirectionalEmoteNorthWest
~communication_quickplayemotecenter  GameEvents/evtRadialEmotePlaySlot8  DirectionalEmoteCenter
@ ~menus_label
~menus_showscoreboard  GameEvents/evtShowScoreBoard  ShowScoreBoard
~menus_showscoreboardhold  HUDEvents/evtHoldShowScoreBoard  HoldShowScoreBoard
~menus_togglemousescreenlock  HUDEvents/evtToggleMouseClip  ToggleMouseClip
~menus_systemmenu  GameEvents/evtSysMenu  SysMenu
~menus_showadvancedplayerstats  GameEvents/evtShowCharacterMenu  ShowCharacterMenu
~menus_togglebasicplayerstats  HUDEvents/evtTogglePlayerStats  TogglePlayerStats
@ ~itemshop_label
~itemshop_openshop  GameEvents/evtOpenShop  OpenShop
~itemshop_focusshopsearchbar  ShopEvents/evtShopFocusSearch  ShopFocusSearch
~itemshop_switchshoptabs  ShopEvents/evtShopSwitchTabs  ShopSwitchTabs
~itemshop_purchaserecommended1  -  ShopPurchaseRecommended1
~itemshop_purchaserecommended2  -  ShopPurchaseRecommended2
~itemshop_purchaserecommended3  -  ShopPurchaseRecommended3
@ options_hotkeys_cursor_label
options_hotkeys_movecursorup_label  GameEvents/evtMoveCursorUp  MoveCursorUp
options_hotkeys_movecursordown_label  GameEvents/evtMoveCursorDown  MoveCursorDown
options_hotkeys_movecursorleft_label  GameEvents/evtMoveCursorLeft  MoveCursorLeft
options_hotkeys_movecursorright_label  GameEvents/evtMoveCursorRight  MoveCursorRight
@ options_hotkeys_voice_label
options_voice_inputsettings_voicecontrolhotkeys_showhidevoicechatpanel  GameEvents/evtShowVoicePanel  evtShowVoicePanel
options_voice_inputsettings_voicecontrolhotkeys_pushtotalk  GameEvents/evtPushToTalk  evtPushToTalk
options_voice_inputsettings_inputmode_pushtotalkteam  GameEvents/evtPushToTalkTeam  evtPushToTalkTeam
@ ~practicetool_label
~practicetool_fastforward30sec  PracticeToolEvents/evtPracticeToolIncGameClock  evtPracticeToolIncGameClock
~practicetool_addgold  PracticeToolEvents/evtPracticeToolIncGold  evtPracticeToolIncGold
~practicetool_leveiup  PracticeToolEvents/evtPracticeToolIncLevel  evtPracticeToolIncLevel
~practicetool_lockxplevel  PracticeToolEvents/evtPracticeToolLockLevel  evtPracticeToolLockLevel
~practicetool_autorefreshcooldowns  PracticeToolEvents/evtPracticeToolResetCooldown  evtPracticeToolResetCooldown
~practicetool_resetgame  PracticeToolEvents/evtPracticeToolResetGame  evtPracticeToolResetGame
~practicetool_autorefreshhp  PracticeToolEvents/evtPracticeToolResetHP  evtPracticeToolResetHP
~practicetool_autorefreshmana  PracticeToolEvents/evtPracticeToolResetPAR  evtPracticeToolResetPAR
~practicetool_revive  PracticeToolEvents/evtPracticeToolRevive  evtPracticeToolRevive
~practicetool_spawnallieddummy  PracticeToolEvents/evtPracticeToolSpawnAlliedTargetDummy  evtPracticeToolSpawnAlliedTargetDummy
~practicetool_spawnenemydummy  PracticeToolEvents/evtPracticeToolSpawnEnemyTargetDummy  evtPracticeToolSpawnEnemyTargetDummy
~practicetool_cleartargetdummies  PracticeToolEvents/evtPracticeToolRemoveTargetDummy  evtPracticeToolRemoveTargetDummy
~practicetool_spawnclouddrake  PracticeToolEvents/evtPracticeToolSpawnDragonAir  evtPracticeToolSpawnDragonAir
~practicetool_spawnelderdrake  PracticeToolEvents/evtPracticeToolSpawnDragonElder  evtPracticeToolSpawnDragonElder
~practicetool_spawninfernaldrake  PracticeToolEvents/evtPracticeToolSpawnDragonFire  evtPracticeToolSpawnDragonFire
~practicetool_spawnmountaindrake  PracticeToolEvents/evtPracticeToolSpawnDragonEarth  evtPracticeToolSpawnDragonEarth
~practicetool_spawnoceandrake  PracticeToolEvents/evtPracticeToolSpawnDragonOcean  evtPracticeToolSpawnDragonOcean
~practicetool_spawnjunglecamps  PracticeToolEvents/evtPracticeToolSpawnJungle  evtPracticeToolSpawnJungle
~practicetool_spawnjungleplants  PracticeToolEvents/evtPracticeToolSpawnJunglePlants  evtPracticeToolSpawnJunglePlants
~practicetool_teleporttocursor  PracticeToolEvents/evtPracticeToolTeleport  evtPracticeToolTeleport
~practicetool_toggleminionspawn  PracticeToolEvents/evtPracticeToolToggleMinions  evtPracticeToolToggleMinions
~practicetool_toggletowerfire  PracticeToolEvents/evtPracticeToolToggleTurrets  evtPracticeToolToggleTurrets
~practicetool_toggletowerinvincibility  PracticeToolEvents/evtPracticeToolTurretInv  evtPracticeToolTurretInv
"""


def _binding(label, section, name, smart=None):
    return Option(Key(INPUT, section, name), label, BINDING, smart=smart)


def _castGroups(mode):
    """The plain bindings of the abilities and items (with their quick cast switches, which
    only the classic mode has), then one group per way of casting."""
    section, prefix = ("GameEvents", "evt") if mode == "classic" else ("WASD", "")

    def plain(label, name, used):
        event = f"evt{'Use' if used else 'Cast'}{name}"
        smart = Key(INPUT, "Quickbinds", event + "smart") if mode == "classic" else None
        return _binding(label, section, prefix + event[3:], smart)

    groups = [Group(_PRIMARY + "abilities_label", tuple(plain(*s) for s in _SPELLS), mode),
              Group(_PRIMARY + "items_label", tuple(plain(*s) for s in _ITEMS), mode)]
    for label, name in _CAST_MODES:
        groups.append(Group(f"{_H}{label}_label", tuple(
            _binding(row, section, f"{prefix}{name}{target}")
            for row, target, _ in (*_SPELLS, *_ITEMS)), mode))
    return groups


def _eventGroups(mode):
    groups = []
    for line in _EVENTS.strip().splitlines():
        if line.startswith("@"):
            groups.append((line[2:].replace("~", _H), []))
            continue
        label, classic, wasd = line.replace("~", _H).split("  ")
        if mode == "classic" and classic != "-":
            groups[-1][1].append(_binding(label, *classic.split("/")))
        elif mode == "wasd" and wasd != "-":
            groups[-1][1].append(_binding(label, "WASD", wasd))

    return [Group(label, tuple(options), mode) for label, options in groups]


_HOTKEY_OPTIONS = (
    Group("options_hotkeys_quickcastwithindicator_label", (
        _switch("HUD", "SmartCastOnKeyRelease",
                "options_hotkeys_quickcastwithindicator_replacequickcastwithindicator", "0"),
        _switch("HUD", "SmartCastWithIndicator_CastWhenNewSpellSelected",
                "options_hotkeys_quickcastwithindicator_castthepressedspell", "0"),
    )),
    Group("options_hotkeys_advancedkeybindingoptions_label", (
        _switch("General", "EnableLeftMouseButtonAttackMove",
                "options_hotkeys_advancedkeybindingoptions_bindautoattackmovetoleftclick", "0"),
    ), "classic"),
    Group("options_wasdadvancedsettings", (
        _switch("General", "WASDMovementRotation", "poro_wasd_option_movementrotation_description",
                "0"),
        _choice("General", "FlashHandlingType", _WASD + "label", "1", *_DIRECTION),
        _choice("General", "DashHandlingType", "poro_wasd_options_dashhandlingtype_label", "1",
                *_DIRECTION),
    ), "wasd"),
)

# ------------------------------------------------------------------------ other pages

_COMBAT = _IF + "combattext_"

PAGES = {
    "hotkeys": (Group("options_hotkeys_primaryhotkeys_label", (MOVEMENT_MODE,)), *_HOTKEY_OPTIONS,
                *(g for mode in ("classic", "wasd")
                  for g in (*_castGroups(mode), *_eventGroups(mode)))),
    "game": (
        Group("options_controls_label", (
            _slider("General", "GameMouseSpeed", "options_controls_mousespeed", "10", low=1,
                    high=20, integer=True),
            _switch("General", "OSXMouseAcceleration", "options_game_controls_osxmouseacceleration",
                    "0", macOnly=True),
        )),
        Group("options_gameplay_label", (
            _switch("General", "AutoAcquireTarget", "options_gameplay_autoattack"),
            _switch("General", "PredictMovement", "options_gameplay_usemovementprediction", "0"),
            _switch("General", "ShowTurretRangeIndicators",
                    "options_gameplay_showturretrangeindicators"),
            _switch("General", "EnableTargetedAttackMove", "options_gameplay_attackmoveoncursor"),
            _switch("General", "TargetChampionsOnlyAsToggle",
                    "options_gameplay_treattargetchampionsonlyasatoggle"),
            _switch("General", "RecommendJunglePaths", "options_recommend_jungle_path_label", "0"),
            _switch("General", "ClampCastTargetLocationWithinMaxRange",
                    "options_clamp_cast_target_location_within_max_range", "0"),
            _switch("General", "EnableChampionSpellPreview",
                    "options_gameplay_championspellpreview_label"),
            _switch("HUD", "EnableItemComponentPurchasing", "options_gameplay_autobuild_label"),
            _switch("General", "LearnSpellOnCast", "options_gameplay_learnspelloncast_label", "0"),
        )),
    ),
    "camera": (
        Group("options_camera_header", (
            _choice("General", "CameraMode", CLASSIC_LABEL, "0", *_CAMERA),
            _choice("General", "CameraModeWASD", WASD_LABEL, "1", *_CAMERA),
            _choice("HUD", "CameraLockMode", _LOCK + "label", "0",
                    ("0", _LOCK + "persideoffset"), ("1", _LOCK + "fixedoffset"),
                    ("2", _LOCK + "semilocked")),
        )),
        Group("options_controls_label", (
            _slider("HUD", "MapScrollSpeed", "options_controls_cameramovespeedmouse", "0.5000"),
            _slider("HUD", "KeyboardScrollSpeed", "options_controls_cameramovespeedkeyboard",
                    "0.5000"),
            _switch("General", "SnapCameraOnRespawn", "options_controls_movecameraonrevive"),
            _switch("HUD", "ScrollSmoothingEnabled", "options_controls_enablesmoothcamera", "0"),
            _switch("HUD", "MiddleClickDragScrollEnabled",
                    "options_controls_mousebuttondragscroll", "0"),
            _switch("General", "CameraZoomOnMouseScroll",
                    "options_controls_camera_zoomonmousewheel"),
        )),
        Group("options_movementheader_option1_label", (
            _slider("General", "DynamicCameraSpeed", "dynamiccamera_speed_label", "0.5000"),
            _slider("General", "OffsetEdgepanSpeed", "dynamiccamera_scoutahead_edgepan_speed_label",
                    "0.5000"),
            _slider("General", "CameraOffsetScale", "dynamiccamera_scoutahead_drag_speed_label",
                    "0.3300"),
            _switch("General", "EnableScoutAheadPopOut",
                    "dynamiccamera_scoutahead_enable_popout"),
            _choice("HUD", "DynamicCameraLockMode", _LOCK + "label", "0",
                    ("0", _LOCK + "persideoffset"), ("1", _LOCK + "fixedoffset")),
        )),
    ),
    "interface": (
        Group(_IF + "interfacesize_label", (
            _slider("HUD", "GlobalScale", _IF + "interfacesize_hudscale", "0.0000"),
            _slider("General", "CursorScale", _IF + "interfacesize_cursorscale", "1.0000", high=2,
                    shown=200),
            _slider("HUD", "ShopScale", _IF + "interfacesize_shopscale", "0.4300"),
            _slider("HUD", "ChatScale", "options_interfacesize_chatscale_label", "100", high=100,
                    integer=True),
            _slider("HUD", "ObjectiveVoteScale", _IF + "interfacesize_objectiveplanningscale",
                    "1.0000"),
            _slider("HUD", "DeathRecapScale", _IF + "interfacesize_deathrecapscale", "1.0000"),
            _slider("HUD", "PracticeToolScale", _IF + "interfacesize_practicetoolscale", "1.0000"),
        )),
        Group(_IF + "minimap_label", (
            _slider("HUD", "MinimapScale", _IF + "interfacesize_minimapscale", "1.8000", high=3),
            _switch("HUD", "FlipMiniMap", _IF + "minimap_showminimaponleft", "0"),
            _switch("HUD", "MinimapMoveSelf", _IF + "minimap_allowminimapmovement"),
            _switch("HUD", "ShowNeutralCamps", _IF + "minimap_showneutralcamps"),
            _switch("HUD", "MinimapEnableAllTimers", _IF + "minimap_enableallminimaptimers", "0"),
        )),
        Group(_IF + "healthandresourcebars_label", (
            _switch("HUD", "DrawHealthBars", _IF + "healthandresourcebars_showhealthbars"),
            _choice("HUD", "ShowSummonerNames",
                    _IF + "healthandresourcebars_shownamesabovehealthbar", "1",
                    ("0", _IF + "healthandresourcebars_shownamesabovehealthbar_none"),
                    ("1", _IF + "healthandresourcebars_shownamesabovehealthbar_summonername"),
                    ("2", _IF + "healthandresourcebars_shownamesabovehealthbar_championname")),
            _switch("Performance", "EnableHUDAnimations",
                    _IF + "healthandresourcebars_enablehudanimations"),
            _switch("HUD", "ShowHealthBarShake",
                    _IF + "healthandresourcebars_showhealthbaranimations"),
            _switch("LossOfControl", "LossOfControlEnabled",
                    _IF + "healthandresourcebars_showlossofcontrolui"),
            _switch("HUD", "HidePlayerNames", _IF + "healthandresourcebars_enablestreamermode",
                    "0"),
            _switch("HUD", "ShowLastHitAssist", _IF + "healthandresroucebars_showlasthitassist"),
        )),
        Group(_IF + "notifications_label", (
            _switch("HUD", "FlashScreenWhenDamaged", _IF + "notifications_screenflashondamage"),
            _switch("HUD", "FlashScreenWhenStunned",
                    _IF + "notifications_screenflashonlossofcontrol"),
            _switch("HUD", "ShowOffScreenPointsOfInterest",
                    _IF + "notifications_showoffscreenpointsofinterest"),
            _switch("HUD", "ShowChampionIndicator",
                    _IF + "notifications_championhightlightoncameracenter", "0"),
        )),
        Group(_IF + "abilityandattackdisplay_label", (
            _choice("HUD", "NumericCooldownFormat", _IF + "abilitycooldowndisplay_label", "1",
                    *((str(i), _IF + f"abilitycooldowndisplay_{name}") for i, name in enumerate(
                        ("none", "seconds", "minutesandseconds", "minutes")))),
            _switch("HUD", "AutoDisplayTarget",
                    _IF + "abilityandattackdisplay_showtargetframeonattack"),
            _switch("HUD", "ShowAttackRadius", _IF + "abilityandattackdisplay_showattackrange"),
            _switch("HUD", "ShowAutoAttackRangeIndicatorLine",
                    _IF + "abilityandattackdisplay_showautoattackrangeindicatorline"),
            _switch("HUD", "EnableLineMissileVis",
                    _IF + "abilityandattackdisplay_enablelinemissiledisplay"),
            _switch("HUD", "ShowSpellCosts", _IF + "abilityandattackdisplay_showspellcosts"),
            _switch("HUD", "ShowSpellRecommendations", _IF + "showspellrecommendations"),
            _switch("HUD", "DisableHudSpellClick",
                    _IF + "abilityandattackdisplay_disablehudspellclick", "0"),
        )),
        Group(_IF + "tooltips_label", (
            _switch("General", "AlwaysShowExtendedTooltip",
                    _IF + "tooltips_alwaysshowextendedtooltipinfo", "0"),
            _switch("General", "CursorOverride", _IF + "legacycursor_enablelegacycursor", "0"),
        )),
        Group(_IF + "scoreboard_label", (
            _switch("HUD", "MirroredScoreboard", _IF + "scoreboard_mirrorscoreboardlayout", "0"),
            _switch("HUD", "ShowSummonerNamesInScoreboard",
                    _IF + "scoreboard_showsummonernames", "0"),
            _switch("HUD", "ShowTeamFramesOnLeft", _IF + "teamframes_showteamframesonleft", "0"),
        )),
        Group(_IF + "chat_label", (
            _choice("HUD", "ChatChannelVisibility", _IF + "chat_channelvisibility_label", "2",
                    ("0", _IF + "chat_channelvisibility_partyonly"),
                    ("1", _IF + "chat_channelvisibility_team"),
                    ("2", _IF + "chat_channelvisibility_all")),
            _switch("HUD", "ShowAllChannelChat", _IF + "chat_showallchatmatchedgames", "0"),
            _switch("HUD", "ShowAlliedChat", _IF + "chat_showalliedchat"),
            _switch("HUD", "ShowTimestamps", _IF + "chat_showtimestamps", "0"),
        )),
        Group(_IF + "emotes_label", (
            _choice("HUD", "EmotePopupUIDisplayMode", _IF + "emotes_emotebubbledisplay_label", "0",
                    ("0", _IF + "emotes_emotebubbledisplay_on"),
                    ("1", _IF + "emotes_emotebubbledisplay_mutesound"),
                    ("2", _IF + "emotes_emotebubbledisplay_off")),
            _choice("HUD", "EmoteSize", _IF + "emotes_emotesize_label", "0",
                    ("0", _IF + "emotes_emotesize_normal"), ("1", _IF + "emotes_emotesize_small")),
            _switch("HUD", "HideEnemySummonerEmotes", _IF + "emotes_muteenemyemotes", "0"),
            _switch("HUD", "HideReciprocityFist", _IF + "reciprocityreaction_mute", "0"),
            _choice("HUD", "EternalsMilestoneDisplayMode",
                    _IF + "eternals_eternalsmilestonedisplay", "0",
                    ("0", _IF + "eternals_eternalsmilestonedisplay_all"),
                    ("1", _IF + "eternals_eternalsmilestonedisplay_selfandteamonly"),
                    ("2", _IF + "eternals_eternalsmilestonedisplay_none")),
        )),
        Group(_COMBAT + "label", tuple(
            _switch("FloatingText", f"{name}_Enabled", _COMBAT + label) for name, label in (
                ("Damage", "damage"), ("EnemyDamage", "enemydamage"), ("Heal", "heal"),
                ("ManaDamage", "mana"), ("Gold", "gold"), ("Experience", "experience"),
                ("Level", "level"), ("Invulnerable", "status"), ("Special", "special"),
                ("Dodge", "dodge"), ("QuestReceived", "quest"), ("Score", "score")))),
    ),
    "sound": (
        Group("options_sound_gameaudio_label", (
            _switch("General", "EnableAudio", "options_sound_disableallsound", "1", inverted=True),
            *(option for name, label in (
                ("Master", "mastervolume"), ("Music", "musicvolume"),
                ("Announcer", "announcervolume"), ("Voice", "voicevolume"),
                ("Sfx", "soundfxvolume"), ("Notifications", "notificationsvolume"),
                ("Ambience", "ambiencevolume"), ("Pings", "pingsvolume"))
              for option in _volume(name, "options_sound_" + label)),
            _switch("General", "EnableCustomAnnouncer", "options_sound_disablecustomannouncer", "1",
                    inverted=True),
            _choice("General", "ThemeMusic", "options_sound_thememusic_label", "0",
                    ("0", "options_sound_thememusic_updated"),
                    ("1", "options_sound_thememusic_classic")),
            _switch("General", "EnableGlobalSpellCastNotifications",
                    "options_accessibility_global_spell_notification_label", "0"),
        )),
        Group("options_sound_voicechat_label", (
            *_volume("PlayerVoice", "options_sound_playervoicevolume"),
            _switch("Voice", "ShowVoicePanelWithScoreboard",
                    "options_voice_inputsettings_showvoicepanelwithscoreboard"),
            _switch("Voice", "ShowVoiceChatHalos",
                    "options_voice_inputsettings_showspeakingindicatorsonhud"),
        )),
    ),
    "video": (
        Group("options_video_general_label", (
            Option(_game("General", "Width"), "options_resolution_label", RESOLUTION,
                   height=_game("General", "Height")),
            _choice("General", "WindowMode", "options_windowmode_label", "0",
                    ("0", "options_windowmode_fullscreen"), ("1", "options_windowmode_windowed"),
                    ("2", "options_windowmode_borderless")),
            _switch("ColorPalette", "ColorPalette", "options_video_colorblindmode", "0"),
            _switch("General", "RelativeTeamColors", "options_video_userelativeteamcolors"),
            _switch("General", "HideEyeCandy", "options_video_hideeyecandy", "0"),
            _switch("General", "EnableScreenShake", "options_video_enablescreenshake"),
        )),
        Group("options_video_graphics_label", (
            _choice("Performance", "CharacterQuality", "options_video_characterquality_label", "2",
                    *_QUALITY),
            _choice("Performance", "EnvironmentQuality", "options_video_environmentquality_label",
                    "2", *_QUALITY),
            _choice("Performance", "EffectsQuality", "options_video_effectsquality_label", "2",
                    *_QUALITY),
            _choice("Performance", "ShadowQuality", "options_video_shadowquality_label", "2",
                    ("0", "options_video_qualitylevel_off"), *_QUALITY[1:]),
        )),
        Group("options_video_advanced_label", (
            _choice("Performance", "FrameCapType", "options_video_frameratecap", "5",
                    *((value, f"options_video_frameratecap_{name}") for value, name in (
                        ("3", "25"), ("4", "30"), ("5", "60"), ("6", "80"), ("7", "120"),
                        ("8", "144"), ("9", "200"), ("2", "240"), ("10", "uncapped")))),
            _switch("Performance", "EnableFXAA", "options_video_antialiasing"),
            _switch("General", "WaitForVerticalSync", "options_video_waitforvsync", "0"),
        )),
        Group("options_video_accessibility_label", tuple(
            _slider("Accessibility", f"Color{name}",
                    f"options_video_accessibility_color{name.lower()}", "0.5000")
            for name in ("Level", "Gamma", "Brightness", "Contrast"))),
    ),
}

# the mute switch of each volume slider, shown in the slider's row
MUTES = {_game("Volume", f"{name}Volume"): _game("Volume", f"{name}Mute") for name in (
    "Master", "Music", "Announcer", "Voice", "Sfx", "Notifications", "Ambience", "Pings",
    "PlayerVoice")}


def _index():
    options, places = {}, {}

    def add(page, group, option):
        # a setting listed twice would have two controls
        assert option.key not in options, option.key
        options[option.key] = option
        places[option.key] = page, group.label

    for page, groups in PAGES.items():
        for group in groups:
            for option in group.options:
                add(page, group, option)
                if option.smart:
                    add(page, group, Option(option.smart, option.label, SWITCH, "0"))
                if option.height:
                    add(page, group, Option(option.height, option.label, RESOLUTION))
                if option.key in MUTES:
                    add(page, group, Option(MUTES[option.key], option.label, SWITCH, "0"))
    return options, places


OPTIONS, _PLACES = _index()

OTHER = "other"


def pageOf(key):
    """The page a setting belongs to; unknown bindings are hotkeys, the rest is OTHER."""
    if key in _PLACES:
        return _PLACES[key][0]
    return "hotkeys" if key.file == INPUT else OTHER


def groupLabelOf(key):
    """The label of the group that a key of ``OPTIONS`` is in."""
    return _PLACES[key][1]


# Of the machine or of the installed game, never taken over from another file.
NOT_IMPORTED = frozenset({_game("General", "CfgVersion"), _game("General", "LanguageIndex"),
                          _game("General", "LanguageLocaleRegion"), _game("Voice", "InputDevice")})

# What the game keeps with the account, from its SettingsToPersist.json (16.24). Every
# other setting exists only in game.cfg on this computer.
_ACCOUNT_SECTIONS = frozenset(("HUD", "TFTHUD", "ItemShop", "Volume", "FloatingText",
                               "LossOfControl", "ColorPalette", "Chat", "TFTChat"))
_ACCOUNT_NAMES = {
    "General": frozenset((
        "CfgVersion", "PredictMovement", "RecommendJunglePaths", "GameMouseSpeed",
        "SnapCameraOnRespawn", "RelativeTeamColors", "EnableTargetedAttackMove",
        "AutoAcquireTarget", "ShowTurretRangeIndicators", "OSXMouseAcceleration", "ThemeMusic",
        "EnableAudio", "LanguageIndex", "LanguageLocaleRegion", "EnableLeftMouseButtonAttackMove",
        "TargetChampionsOnlyAsToggle", "AlwaysShowExtendedTooltips", "CursorOverride",
        "CursorScale", "EnableScreenShake", "WASDMovementRotation", "CameraMode", "CameraModeWASD",
        "DynamicCameraSpeed", "OffsetEdgepanSpeed", "CameraOffsetScale", "EnableScoutAheadPopOut",
        "FlashHandlingType", "DashHandlingType", "CameraZoomOnMouseScroll",
        "ClampCastTargetLocationWithinMaxRange")),
    "Performance": frozenset(("EnableHUDAnimations",)),
    "Voice": frozenset(("ShowVoicePanelWithScoreboard", "ShowVoiceChatHalos")),
    "Accessibility": frozenset(("ColorLevel", "ColorGamma", "ColorBrightness", "ColorContrast")),
    "Replay": frozenset(("MinimapNativeOffsetX", "MinimapNativeOffsetY", "MinimapMapOpacity",
                         "MinimapBackgroundOpacity")),
}


def isAccountSetting(key):
    return (key.file == INPUT or key.section in _ACCOUNT_SECTIONS
            or key.name in _ACCOUNT_NAMES.get(key.section, ()))


def labels():
    """Every string table key the page needs."""
    found = {group.label for groups in PAGES.values() for group in groups}
    for option in OPTIONS.values():
        found.add(option.label)
        found.update(label for _, label in option.choices)
    return found
