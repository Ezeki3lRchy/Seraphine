"""One deliberate preset selection requests native text input in the active game.

There is no chat or delivery state in the Live Client Data API. Only use this
with the in-game chat closed. Never activate a window, touch the clipboard,
schedule a retry, or claim the game accepted the input.
"""
import ctypes as ct
from enum import Enum, auto
import sys
import unicodedata

from app.common import quick_message_hotkey as hotkey


class Result(Enum):
    REQUESTED = auto()
    BLOCKED = auto()
    MODIFIERS = auto()
    PERMISSION = auto()


def valid_line(text):
    """Allow printable messages only, including after compatibility normalization."""
    return (isinstance(text, str) and text.isprintable() and bool(text.strip())
            and not unicodedata.normalize('NFKC', text).lstrip().startswith('/')
            and len(text.encode('utf-8')) <= 240)


def request_chat(pid, text):
    """Recheck even when called outside the panel."""
    if type(pid) is not int or pid <= 0 or not valid_line(text):
        return Result.BLOCKED
    try:
        if hotkey.foreground_game() != pid:
            return Result.BLOCKED
        if sys.platform == 'win32':
            return _windows(pid, text)
        if sys.platform == 'darwin':
            return _mac(pid, text)
    except Exception:
        # A disappearing desktop, missing library or native error must not
        # trigger more input. Exception messages may include private text.
        pass
    return Result.BLOCKED


class _KeyboardInput(ct.Structure):
    _fields_ = [('wVk', ct.c_uint16), ('wScan', ct.c_uint16), ('dwFlags', ct.c_uint32),
                ('time', ct.c_uint32), ('dwExtraInfo', ct.c_size_t)]


class _MouseInput(ct.Structure):
    # The mouse member sets the size and alignment of the native INPUT union.
    _fields_ = [('dx', ct.c_int32), ('dy', ct.c_int32), ('mouseData', ct.c_uint32),
                ('dwFlags', ct.c_uint32), ('time', ct.c_uint32), ('dwExtraInfo', ct.c_size_t)]


class _Payload(ct.Union):
    _fields_ = [('ki', _KeyboardInput), ('mi', _MouseInput)]


class _Input(ct.Structure):
    _anonymous_ = ('payload',)
    _fields_ = [('type', ct.c_uint32), ('payload', _Payload)]


def _windows(pid, text, api=None):
    if api is None:
        api = ct.WinDLL('user32')
        api.GetForegroundWindow.restype = ct.c_void_p
        api.GetWindowThreadProcessId.argtypes = (ct.c_void_p, ct.POINTER(ct.c_uint32))
        api.GetAsyncKeyState.restype = ct.c_int16
        api.SendInput.argtypes = (ct.c_uint, ct.POINTER(_Input), ct.c_int)
        api.SendInput.restype = ct.c_uint
    hwnd = api.GetForegroundWindow()
    owner = ct.c_uint32()
    if not hwnd or not api.GetWindowThreadProcessId(hwnd, ct.byref(owner)) or owner.value != pid:
        return Result.BLOCKED

    # Windows takes a single ordered batch. KEYEVENTF_UNICODE produces text
    # instead of interpreting the user's letters as gameplay shortcuts.
    key_up, unicode_key = 0x02, 0x04
    enter = (0x0D, 0x1C, 0)
    raw = text.encode('utf-16-le')
    units = (ct.c_uint16 * (len(raw) // 2)).from_buffer_copy(raw)
    keys = [enter, *((0, unit, unicode_key) for unit in units), enter]
    events = (_Input * (len(keys) * 2))()
    for i, (vk, scan, flags) in enumerate(keys):
        for side, extra in enumerate((0, key_up)):
            event = events[2 * i + side]
            event.type = 1  # INPUT_KEYBOARD
            event.ki = _KeyboardInput(vk, scan, flags | extra)

    # Never turn Enter into Shift+Enter (all chat) or a shell shortcut.
    if any(api.GetAsyncKeyState(k) & 0x8000 for k in (0x10, 0x11, 0x12, 0x5B, 0x5C, 0x0D)):
        return Result.MODIFIERS
    if hotkey.foreground_game() != pid or api.GetForegroundWindow() != hwnd:
        return Result.BLOCKED
    written = api.SendInput(len(events), events, ct.sizeof(_Input))
    return Result.REQUESTED if written == len(events) else Result.BLOCKED


def _mac(pid, text, api=None):
    if api is None:
        import Quartz as api
    if not api.CGPreflightPostEventAccess():
        return Result.PERMISSION
    # Prepare the complete sequence before posting anything. The text is
    # attached to a single key-down with a UTF-16 length, including non-BMP.
    events = [api.CGEventCreateKeyboardEvent(None, key, down)
              for key in (0x24, 0x31, 0x24) for down in (True, False)]
    if any(event is None for event in events):
        return Result.BLOCKED
    for event in events:
        api.CGEventSetFlags(event, 0)
    api.CGEventKeyboardSetUnicodeString(events[2], len(text.encode('utf-16-le')) // 2, text)
    modifiers = (api.kCGEventFlagMaskShift | api.kCGEventFlagMaskControl
                 | api.kCGEventFlagMaskCommand | api.kCGEventFlagMaskAlternate)
    if api.CGEventSourceFlagsState(api.kCGEventSourceStateCombinedSessionState) & modifiers:
        return Result.MODIFIERS
    if hotkey.foreground_game() != pid:
        return Result.BLOCKED
    for event in events:
        api.CGEventPostToPid(pid, event)
    return Result.REQUESTED
