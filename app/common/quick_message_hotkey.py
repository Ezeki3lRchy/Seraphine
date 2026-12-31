"""Register one chosen shortcut with the OS while the game is in front."""
from __future__ import annotations

import ctypes
import itertools
import sys

import psutil

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication
from PySide6.QtGui import QGuiApplication


KEYS = ('F6', 'F7', 'F8', 'F9', 'F10', 'F11')
MODIFIERS = ('shift', 'alt')
DEFAULT_KEY = 'F8'
DEFAULT_MODIFIER = 'shift'
_WINDOWS_KEYS = {key: 0x70 + int(key[1:]) - 1 for key in KEYS}
_MAC_KEYS = dict(zip(KEYS, (0x61, 0x62, 0x64, 0x65, 0x6D, 0x67)))
_GAME_PROCESS_NAMES = {
    'win32': {'League of Legends.exe'},
    'darwin': {'League of Legends', 'LeagueofLegends'},
}
_SKIP_PLATFORMS = ('offscreen', 'minimal')


def supported():
    return sys.platform in _GAME_PROCESS_NAMES and QGuiApplication.platformName() not in _SKIP_PLATFORMS


def foreground_game():
    if not supported():
        return None
    try:
        if sys.platform == 'win32':
            import win32gui
            import win32process
            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                return None
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
        else:
            from Cocoa import NSWorkspace
            app = NSWorkspace.sharedWorkspace().frontmostApplication()
            pid = app.processIdentifier() if app else 0
        if pid and psutil.Process(pid).name() in _GAME_PROCESS_NAMES[sys.platform]:
            return pid
    except (psutil.Error, RuntimeError, OSError, ImportError):
        return None
    except Exception:
        # Foreground handles can go stale in the middle of this snapshot (including pywintypes.error).
        return None
    return None


class _WindowsHotkey(QAbstractNativeEventFilter):
    _ids = itertools.cycle(range(0x7000, 0x7FFF))
    _message = 0x0312  # WM_HOTKEY

    def __init__(self, window, notify):
        super().__init__()
        from ctypes import wintypes
        self._type = wintypes.MSG
        self._api = ctypes.windll.user32
        self._api.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
        self._api.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
        self._notify = notify
        self._window = window
        self._state = None

    def register(self, key, modifier):
        self.close()
        hwnd, identifier = int(self._window.winId()), next(self._ids)
        modifiers = 0x4000 | 0x0002 | {'shift': 0x0004, 'alt': 0x0001}[modifier]
        if not self._api.RegisterHotKey(hwnd, identifier, modifiers, _WINDOWS_KEYS[key]):
            return False
        self._state = hwnd, identifier
        QCoreApplication.instance().installNativeEventFilter(self)
        return True

    def close(self):
        if self._state is not None:
            self._api.UnregisterHotKey(*self._state)
            self._state = None
            QCoreApplication.instance().removeNativeEventFilter(self)

    def nativeEventFilter(self, eventType, message):
        if self._state is None or bytes(eventType) not in (b'windows_generic_MSG', b'windows_dispatcher_MSG'):
            return False, 0
        msg = self._type.from_address(int(message))
        if msg.message == self._message and (msg.hWnd, msg.wParam) == self._state:
            self._notify()
            return True, 0
        return False, 0


def _fourcc(code):
    return int.from_bytes(code.encode('ascii'), 'big')


class _EventSpec(ctypes.Structure):
    _fields_ = [('event_class', ctypes.c_uint32), ('kind', ctypes.c_uint32)]


class _HotkeyID(ctypes.Structure):
    _fields_ = [('signature', ctypes.c_uint32), ('identifier', ctypes.c_uint32)]


class _MacHotkey:
    """Carbon's registered shortcut event delivers only the requested chord."""
    _handler_type = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    _signature = _fourcc('SrQM')
    _ids = itertools.count(1)
    _not_handled = -9874

    def __init__(self, notify):
        framework = '/System/Library/Frameworks/Carbon.framework/Carbon'
        api = self._api = ctypes.CDLL(framework)
        ptr, u32, status = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32
        prototypes = (
            ('GetApplicationEventTarget', ptr, ()),
            ('InstallEventHandler', status,
             (ptr, self._handler_type, u32, ctypes.POINTER(_EventSpec), ptr, ctypes.POINTER(ptr))),
            ('RemoveEventHandler', status, (ptr,)),
            ('RegisterEventHotKey', status, (u32, u32, _HotkeyID, ptr, u32, ctypes.POINTER(ptr))),
            ('UnregisterEventHotKey', status, (ptr,)),
            ('GetEventParameter', status, (ptr, u32, u32, ptr, ctypes.c_ulong, ptr, ptr)),
        )
        for name, result, arguments in prototypes:
            function = getattr(api, name)
            function.argtypes, function.restype = arguments, result
        self._notify = notify
        self._event_handler = self._handler_type(self._handle)
        self._handler_ref = ptr()
        self._hotkey_ref = ptr()
        self._identifier = None

    def _handle(self, _next, event, _data):
        identity = _HotkeyID()
        if self._api.GetEventParameter(event, _fourcc('----'), _fourcc('hkid'), None,
                                       ctypes.sizeof(identity), None, ctypes.byref(identity)):
            return self._not_handled
        if (identity.signature, identity.identifier) != (self._signature, self._identifier):
            return self._not_handled
        self._notify()
        return 0

    def register(self, key, modifier):
        self.close()
        target = self._api.GetApplicationEventTarget()
        # kEventHotKeyReleased is delivered once, even when the key is held.
        event = _EventSpec(_fourcc('keyb'), 6)
        if not target or self._api.InstallEventHandler(target, self._event_handler, 1, ctypes.byref(event),
                                                       None, ctypes.byref(self._handler_ref)):
            return False
        identifier = next(self._ids)
        flags = (1 << 12) | {'shift': 1 << 9, 'alt': 1 << 11}[modifier]
        if self._api.RegisterEventHotKey(_MAC_KEYS[key], flags, _HotkeyID(self._signature, identifier),
                                         target, 0, ctypes.byref(self._hotkey_ref)):
            self.close()
            return False
        self._identifier = identifier
        return True

    def close(self):
        self._identifier = None
        if self._hotkey_ref:
            self._api.UnregisterEventHotKey(self._hotkey_ref)
            self._hotkey_ref = ctypes.c_void_p()
        if self._handler_ref:
            self._api.RemoveEventHandler(self._handler_ref)
            self._handler_ref = ctypes.c_void_p()


def create_hotkey(window, notify):
    if not supported():
        return None
    try:
        return _WindowsHotkey(window, notify) if sys.platform == 'win32' else _MacHotkey(notify)
    except (AttributeError, ImportError, OSError):
        return None
