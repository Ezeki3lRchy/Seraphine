"""Exercise the native hotkey ABI with the real Python MSG type on every OS."""
import ctypes
from ctypes import wintypes
import sys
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

    def dispatch(self, kind=b'windows_dispatcher_MSG', *, message=0x0312, hwnd=None, identifier=None, tick=100):
        native = wintypes.MSG()
        native.time = tick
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

    @unittest.skipUnless(sys.platform == 'win32', 'Windows message dispatcher')
    def test_qt_dispatcher_delivers_one_notification_per_posted_hotkey(self):
        import win32gui

        # A message-only window on this test thread. No key is registered
        # with Windows and no keyboard input is generated.
        self.hwnd = win32gui.CreateWindowEx(0, 'STATIC', '', 0, 0, 0, 0, 0, -3, 0, 0, None)
        self.addCleanup(win32gui.DestroyWindow, self.hwnd)
        self.window.winId.return_value = self.hwnd
        self.register()
        for count in (1, 2):
            win32gui.PostMessage(self.hwnd, 0x0312, self.identifier, 0x770006)
            self.app.processEvents()
            self.assertEqual(self.notify.call_count, count)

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

    @patch.object(hotkey, '_windows_tick', return_value=80)
    def test_missing_windows_message_and_either_delivery_order_toggle_once_per_press(self, _tick):
        self.register()
        keys = set()
        self.api.GetAsyncKeyState.side_effect = lambda vk: -32768 if vk in keys else 1
        with patch.object(hotkey, '_windows_foreground_pid', return_value=42):
            self.binding.watchPanel(42)
            for count, order in enumerate(('state-only', 'message-first', 'state-first'), 1):
                keys.update((0x11, 0x10, 0x77))
                if order == 'message-first':
                    self.dispatch()
                self.binding._checkPanelKey()
                if order == 'state-first':
                    self.dispatch()
                self.binding._checkPanelKey()
                self.assertEqual(self.notify.call_count, count)
                keys.clear()
                self.binding._checkPanelKey()

    @patch.object(hotkey, '_windows_tick', return_value=0xFFFFFFF0)
    def test_late_message_for_a_sampled_press_is_ignored_even_after_release_and_tick_wrap(self, _tick):
        self.register()
        keys = set()
        self.api.GetAsyncKeyState.side_effect = lambda vk: -32768 if vk in keys else 0
        with patch.object(hotkey, '_windows_foreground_pid', return_value=42) as front:
            self.binding.watchPanel(42)
            keys.update((0x11, 0x10, 0x77))
            self.binding._checkPanelKey()
            keys.clear()
            self.binding._checkPanelKey()
            self.dispatch(tick=0xFFFFFFE0)
            self.notify.assert_called_once_with()
            front.return_value = None
            self.dispatch(tick=2)
            front.return_value = 42
            self.notify.assert_called_once_with()
            self.dispatch(tick=20)
            self.assertEqual(self.notify.call_count, 2)

    @patch.object(hotkey, '_windows_tick', return_value=80)
    def test_only_the_selected_chord_in_the_registered_foreground_game_can_open_the_panel(self, _tick):
        self.assertTrue(self.binding.register('F10', 'alt'))
        keys = set()
        self.api.GetAsyncKeyState.side_effect = lambda vk: -32768 if vk in keys else 0
        with patch.object(hotkey, '_windows_foreground_pid', return_value=42) as front:
            self.binding.watchPanel(42)
            for chord in ((0x11, 0x10, 0x79), (0x11, 0x12, 0x77), (0x12, 0x79),
                          (0x11, 0x12, 0x79, 0x5B), (0x11, 0x12, 0x79, 0x10)):
                keys.update(chord)
                self.binding._checkPanelKey()
                keys.clear()
                self.binding._checkPanelKey()
                self.notify.assert_not_called()
            self.api.GetAsyncKeyState.reset_mock()
            keys.update((0x11, 0x12, 0x79))
            front.return_value = 43
            self.binding._checkPanelKey()
            self.api.GetAsyncKeyState.assert_not_called()
            self.notify.assert_not_called()
            front.return_value = 42
            self.binding._checkPanelKey()  # already held when returning to League
            self.notify.assert_not_called()
            keys.clear()
            self.binding._checkPanelKey()
            keys.update((0x11, 0x12, 0x79))
            self.binding._checkPanelKey()
            self.notify.assert_called_once_with()
            self.binding.close()
            self.api.GetAsyncKeyState.reset_mock()
            self.binding._checkPanelKey()
            self.api.GetAsyncKeyState.assert_not_called()
