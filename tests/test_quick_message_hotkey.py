"""Exercise the native hotkey ABI with the real Python MSG type on every OS."""
import ctypes
from ctypes import wintypes
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QByteArray
from PySide6.QtWidgets import QApplication

from app.common import quick_message_hotkey as hotkey


class WindowsHotkeyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.api = Mock()
        self.notify = Mock()
        self.hwnd = 0x110000001 if ctypes.sizeof(wintypes.HWND) == 8 else 0x101
        self.window = Mock()
        self.window.winId.return_value = self.hwnd
        with patch.object(ctypes, 'windll', SimpleNamespace(user32=self.api), create=True):
            self.binding = hotkey._WindowsHotkey(self.window, self.notify)
        self.addCleanup(self.binding.close)

    def dispatch(self, kind=b'windows_dispatcher_MSG', *, message=0x0312, hwnd=None, identifier=None):
        native = wintypes.MSG()
        native.hWnd = self.hwnd if hwnd is None else hwnd
        native.message = message
        native.wParam = self.identifier if identifier is None else identifier
        native.lParam = 0x770006
        return self.binding.nativeEventFilter(QByteArray(kind), ctypes.addressof(native))

    def register(self):
        self.assertTrue(self.binding.register('F8', 'shift'))
        self.identifier = self.api.RegisterHotKey.call_args.args[1]
        self.api.RegisterHotKey.assert_called_with(self.hwnd, self.identifier, 0x4006, 0x77)

    def test_ctrl_shift_f8_consumes_message_before_windows_dispatches_it_again(self):
        self.register()
        for kind in (b'windows_dispatcher_MSG', b'windows_generic_MSG'):
            self.notify.reset_mock()
            self.assertEqual(self.dispatch(kind), (True, 0))
            self.notify.assert_called_once_with()

    def test_wrong_window_old_chord_and_other_native_messages_pass_through(self):
        self.register()
        for args in ({'hwnd': 0xFFFFFFFF}, {'message': 0x0200}, {'kind': b'not_windows'}):
            self.assertEqual(self.dispatch(**args), (False, 0))
        first = self.identifier
        self.register()
        self.api.UnregisterHotKey.assert_called_once_with(self.hwnd, first)
        self.assertEqual(self.dispatch(identifier=first), (False, 0))
        self.binding.close()
        self.assertEqual(self.dispatch(), (False, 0))
        self.notify.assert_not_called()

    def test_failed_registration_does_not_install_a_working_filter(self):
        self.api.RegisterHotKey.return_value = 0
        self.assertFalse(self.binding.register('F8', 'shift'))
        self.identifier = self.api.RegisterHotKey.call_args.args[1]
        self.assertEqual(self.dispatch(), (False, 0))
        self.notify.assert_not_called()
