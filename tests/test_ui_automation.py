"""The Windows calls of the login form, on a window of our own with made-up texts."""
import os
import sys
import threading
import time
import unittest
from unittest.mock import patch

from app.common import platform


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class UiAutomationTests(unittest.TestCase):
    NAME, PASSWORD, REMEMBER, BUTTON = 11, 12, 13, 14  # a native control's number is its id

    def setUp(self):
        import win32con
        import win32gui
        self.pressed = []

        def onCommand(hwnd, message, wparam, lparam):
            if wparam & 0xFFFF == self.BUTTON:
                self.pressed.append(self.BUTTON)
            return 0

        window = win32gui.WNDCLASS()
        window.lpszClassName = f"SeraphineTest{id(self)}"
        window.lpfnWndProc = {win32con.WM_COMMAND: onCommand}
        self.addCleanup(win32gui.UnregisterClass, window.lpszClassName, None)
        win32gui.RegisterClass(window)
        self.hwnd = win32gui.CreateWindow(window.lpszClassName, "test", win32con.WS_OVERLAPPEDWINDOW,
                                          50, 50, 400, 300, 0, 0, 0, None)
        self.addCleanup(win32gui.DestroyWindow, self.hwnd)
        child = win32con.WS_CHILD | win32con.WS_VISIBLE
        for i, (kind, style, number) in enumerate((
                ("EDIT", 0, self.NAME), ("EDIT", win32con.ES_PASSWORD, self.PASSWORD),
                ("BUTTON", win32con.BS_AUTOCHECKBOX, self.REMEMBER), ("BUTTON", 0, self.BUTTON))):
            win32gui.CreateWindow(kind, "", child | style, 10, 10 + 40 * i, 200, 30,
                                  self.hwnd, number, 0, None)
        win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)

    def onWorker(self, work):
        """`work` on another thread, as in the app, while this one serves its window."""
        import win32gui
        result = {}

        def run():
            try:
                result["value"] = work()
            except BaseException as e:
                result["error"] = e

        thread = threading.Thread(target=run)
        thread.start()
        deadline = time.monotonic() + 30
        while thread.is_alive() and time.monotonic() < deadline:
            win32gui.PumpWaitingMessages()
            time.sleep(0.005)
        self.assertFalse(thread.is_alive(), "the call did not come back")
        if "error" in result:
            raise result["error"]
        return result["value"]

    def test_controls_are_found_filled_in_and_pressed(self):
        from app.common.ui_automation import Automation, AutomationError
        name, password = "some user", "pä密\U0001f600"

        def work():
            with Automation() as automation:
                root = automation.window(self.hwnd)
                box, secret, tick, button = (root.find(str(n)) for n in (
                    self.NAME, self.PASSWORD, self.REMEMBER, self.BUTTON))
                self.assertIsNone(root.find("no such id"))
                self.assertEqual((box.isPassword(), secret.isPassword()), (False, True))
                self.assertTrue(box.isSame(root.find(str(self.NAME))))
                self.assertFalse(box.isSame(secret))
                box.setText(name)
                secret.setText(password)
                self.assertEqual((box.text(), box.textLength()), (name, len(name)))
                self.assertFalse(tick.isOn())
                tick.toggle()
                self.assertTrue(tick.isOn())
                self.assertIn(["Button"], [b.classes() for b in root.buttons()])
                self.assertTrue(button.isEnabled())
                with self.assertRaises(AutomationError):
                    button.setText("x")
                button.press()
            with self.assertRaises(AutomationError):
                box.text()  # closed

        import win32gui
        self.onWorker(work)
        self.onWorker(lambda: time.sleep(0.3))  # the press is a message of its own
        self.assertEqual(self.pressed, [self.BUTTON])
        self.assertEqual(win32gui.GetWindowText(win32gui.GetDlgItem(self.hwnd, self.PASSWORD)),
                         password)

    def test_a_window_that_is_gone(self):
        from app.common.ui_automation import Automation, AutomationError

        def work():
            with Automation() as automation, self.assertRaises(AutomationError):
                automation.window(0x7FFFFFF0)

        self.onWorker(work)

    def test_a_window_that_closes_while_they_are_listed(self):
        with patch("win32gui.EnumWindows", lambda visit, extra: visit(0x7FFFFFF0, extra)), \
                patch("win32gui.IsWindowVisible", return_value=True):
            self.assertEqual(platform.windows_of({os.getpid()}), [])

    def test_a_minimized_window_comes_back(self):
        import win32con
        import win32gui
        self.assertIn(self.hwnd, platform.windows_of({os.getpid()}))
        self.assertEqual(platform.windows_of({0xFFFFFFF0}), [])
        win32gui.ShowWindow(self.hwnd, win32con.SW_MINIMIZE)
        self.assertTrue(win32gui.IsIconic(self.hwnd))
        self.onWorker(lambda: platform.restore_window(self.hwnd))
        self.onWorker(lambda: time.sleep(0.3))
        self.assertFalse(win32gui.IsIconic(self.hwnd))
        platform.bring_to_front(self.hwnd)
        for call in (platform.restore_window, platform.bring_to_front):
            call(0x7FFFFFF0)  # closed meanwhile


if __name__ == "__main__":
    unittest.main()
