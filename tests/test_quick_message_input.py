"""One native input request, using fakes only. No test types into the desktop."""
import ctypes
import sys
import unittest
from unittest.mock import Mock, patch

from app.common import quick_message_input as chat


class ChatInputTest(unittest.TestCase):
    def test_rejects_unsafe_or_unscoped_input_before_loading_os_helpers(self):
        for pid, text in [(None, 'Go'), (0, 'Go'), (True, 'Go'), (5, None), (5, ''), (5, '  '),
                          (5, ' /all test'), (5, 'Hi\nHello'), (5, '/ff'), (5, '／all'),
                          (5, '\tBye'), (5, 'Hi\x00'), (5, 'x' * 241), (5, '\ud800')]:
            with self.subTest(pid=pid, text=text), patch.object(chat.hotkey, 'foreground_game') as front:
                self.assertEqual(chat.request_chat(pid, text), chat.Result.BLOCKED)
                front.assert_not_called()

    def test_no_native_dispatch_when_offscreen_or_wrong_process(self):
        with patch.object(chat, '_windows') as win, patch.object(chat, '_mac') as mac:
            self.assertEqual(chat.request_chat(55, 'On my way'), chat.Result.BLOCKED)
            with patch.object(chat.hotkey, 'foreground_game', return_value=122):
                self.assertEqual(chat.request_chat(55, 'On my way'), chat.Result.BLOCKED)
            win.assert_not_called()
            mac.assert_not_called()

    def test_platform_exception_is_a_failure_without_a_retry(self):
        with patch.object(chat.hotkey, 'foreground_game', return_value=45), \
                patch.object(chat.sys, 'platform', 'win32'), \
                patch.object(chat, '_windows', side_effect=OSError('test')) as attempt:
            self.assertEqual(chat.request_chat(45, 'Go'), chat.Result.BLOCKED)
            attempt.assert_called_once()


class WindowsInputTest(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.GetAsyncKeyState.return_value = 0
        self.api.GetForegroundWindow.return_value = 714
        self.api.GetWindowThreadProcessId.return_value = 2

        def identify(hwnd, pid):
            ctypes.cast(pid, ctypes.POINTER(ctypes.c_uint32))[0] = 45
            return 2

        self.api.GetWindowThreadProcessId.side_effect = identify
        self.api.SendInput.side_effect = lambda n, events, size: n
        front = patch.object(chat.hotkey, 'foreground_game', return_value=45)
        self.front = front.start()
        self.addCleanup(front.stop)

    def test_windows_one_batch_unicode_and_balanced_enter_with_correct_native_stride(self):
        text = '走吧! 🐉'
        self.assertEqual(chat._windows(45, text, self.api), chat.Result.REQUESTED)
        self.api.SendInput.assert_called_once()
        count, events, size = self.api.SendInput.call_args.args
        self.assertEqual(size, 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
        self.assertEqual(count, len(events))
        self.assertEqual(count, 4 + len(text.encode('utf-16-le')))
        self.assertTrue(all(e.type == 1 for e in events))
        keys = [(e.ki.wVk, e.ki.wScan, e.ki.dwFlags) for e in events]
        self.assertEqual(keys[:2], [(13, 28, 0), (13, 28, 2)])
        self.assertEqual(keys[-2:], keys[:2])
        self.assertTrue(all(vk == 0 and f == 4 for vk, code, f in keys[2:-2:2]))
        self.assertEqual(keys[3:-2:2], [(0, code, 6) for _, code, _ in keys[2:-2:2]])
        self.assertEqual(b''.join(code.to_bytes(2, 'little') for _, code, _ in keys[2:-2:2]),
                         text.encode('utf-16-le'))

    def test_modifiers_enter_focus_and_process_mismatch_fail_closed(self):
        for key in (0x10, 0x11, 0x12, 0x5b, 0x5c, 0x0d):
            self.api.GetAsyncKeyState.side_effect = lambda code: -32768 if code == key else 0
            self.assertEqual(chat._windows(45, 'Hi', self.api), chat.Result.MODIFIERS)
        self.api.GetAsyncKeyState.side_effect = None
        self.assertEqual(chat._windows(99, 'Hi', self.api), chat.Result.BLOCKED)
        self.api.GetForegroundWindow.side_effect = [714, 788]
        self.assertEqual(chat._windows(45, 'Hi', self.api), chat.Result.BLOCKED)
        self.api.GetForegroundWindow.side_effect = None
        self.front.return_value = None
        self.assertEqual(chat._windows(45, 'Hi', self.api), chat.Result.BLOCKED)
        self.api.SendInput.assert_not_called()

    def test_no_retry_after_partial_native_delivery(self):
        self.api.SendInput.side_effect = None
        self.api.SendInput.return_value = 2
        self.assertEqual(chat._windows(45, 'Hello', self.api), chat.Result.BLOCKED)
        self.api.SendInput.assert_called_once()


class MacInputTest(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.CGPreflightPostEventAccess.return_value = True
        self.api.CGEventSourceFlagsState.return_value = 0
        self.api.kCGEventFlagMaskShift = 1
        self.api.kCGEventFlagMaskAlternate = 2
        self.api.kCGEventFlagMaskCommand = 4
        self.api.kCGEventFlagMaskControl = 8
        self.api.CGEventCreateKeyboardEvent.side_effect = lambda source, key, down: (key, down)
        front = patch.object(chat.hotkey, 'foreground_game', return_value=45)
        self.front = front.start()
        self.addCleanup(front.stop)

    def test_mac_targets_only_registered_process_without_requesting_permissions(self):
        self.assertEqual(chat._mac(45, '先集合😀', self.api), chat.Result.REQUESTED)
        post = self.api.CGEventPostToPid
        self.assertEqual(post.call_count, 6)
        self.assertEqual([call.args[0] for call in post.call_args_list], [45] * 6)
        signatures = [call.args[1] for call in post.call_args_list]
        self.assertEqual(signatures[:2], [(36, True), (36, False)])
        self.assertEqual(signatures[-2:], signatures[:2])
        self.api.CGEventKeyboardSetUnicodeString.assert_called_once_with(signatures[2], 5, '先集合😀')
        self.api.CGRequestPostEventAccess.assert_not_called()

    def test_preflight_modifiers_malformed_event_or_lost_foreground_prevent_dispatch(self):
        self.api.CGPreflightPostEventAccess.return_value = False
        self.assertEqual(chat._mac(45, 'Go', self.api), chat.Result.PERMISSION)
        self.api.CGPreflightPostEventAccess.return_value = True
        self.api.CGEventSourceFlagsState.return_value = 1
        self.assertEqual(chat._mac(45, 'Go', self.api), chat.Result.MODIFIERS)
        self.api.CGEventSourceFlagsState.return_value = 0
        self.front.return_value = None
        self.assertEqual(chat._mac(45, 'Go', self.api), chat.Result.BLOCKED)
        self.front.return_value = 45
        self.api.CGEventCreateKeyboardEvent.side_effect = [1, 2, None, 4, 5, 6]
        self.assertEqual(chat._mac(45, 'Go', self.api), chat.Result.BLOCKED)
        self.api.CGEventPostToPid.assert_not_called()

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS event encoding')
    def test_native_unicode_roundtrip_without_posting(self):
        import Quartz
        api = Mock(wraps=Quartz)
        api.CGEventPostToPid = Mock()
        api.CGPreflightPostEventAccess = Mock(return_value=True)
        api.CGEventSourceFlagsState = Mock(return_value=0)
        for name in ('kCGEventFlagMaskShift', 'kCGEventFlagMaskControl', 'kCGEventFlagMaskCommand',
                     'kCGEventFlagMaskAlternate', 'kCGEventSourceStateCombinedSessionState'):
            setattr(api, name, getattr(Quartz, name))
        for text in ('龙坑集合😀', 'x' * 240):
            self.assertEqual(chat._mac(45, text, api), chat.Result.REQUESTED)
            event = api.CGEventPostToPid.call_args_list[-4].args[1]
            self.assertEqual(Quartz.CGEventKeyboardGetUnicodeString(event, 256, None, None)[1], text)
