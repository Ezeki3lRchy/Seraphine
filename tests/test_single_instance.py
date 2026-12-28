"""One Seraphine per user: real processes and a real local socket, each with its own config folder."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication, QWidget

from app.common import platform, single_instance
from tests import LOG_RECORDS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
START = "from app.common import single_instance; print(single_instance.claim(), flush=True); "


class SingleInstanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SERAPHINE_CONFIG_DIR=self.folder))
        self.enterContext(patch.object(single_instance, "_lock", None))
        self.addCleanup(self.release)
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)

    def release(self):
        if single_instance._lock is not None:
            os.close(single_instance._lock)
            single_instance._lock = None

    def start(self, *command):
        """Another process, as a second click on the icon starts it."""
        process = subprocess.Popen([sys.executable, *command], cwd=ROOT, env=dict(os.environ),
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        return process

    def listen(self):
        listener = single_instance.Listener(self.window)
        self.addCleanup(listener.close)
        return listener

    def ended(self, process, seconds=30):
        """What the process printed; this one keeps handling its events meanwhile."""
        end = time.monotonic() + seconds
        while process.poll() is None:
            self.assertLess(time.monotonic(), end, "still running")
            self.app.processEvents()
            time.sleep(0.01)
        return process.stdout.read().strip()

    def test_another_start_shows_the_window_and_ends(self):
        self.assertTrue(single_instance.claim())
        self.listen()
        for hide in (self.window.hide, self.window.showMinimized, self.window.showMaximized, self.window.showMinimized,
                     lambda: self.window.setWindowState(Qt.WindowMinimized | Qt.WindowMaximized)):
            hide()
            processes = [self.start("-c", START), self.start("-c", START)]
            self.assertEqual([self.ended(p) for p in processes], ["False", "False"])
            self.assertTrue(self.window.isVisible())
            self.assertFalse(self.window.isMinimized())
        self.assertTrue(self.window.isMaximized())  # the size it had before
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_the_running_one_is_still_starting(self):
        self.assertTrue(single_instance.claim())
        process = self.start("-c", START)
        with self.assertRaises(subprocess.TimeoutExpired):
            process.wait(1.5)
        self.listen()
        self.assertEqual(self.ended(process), "False")
        self.assertTrue(self.window.isVisible())

    def test_the_running_one_is_closing(self):
        self.assertTrue(single_instance.claim())
        self.listen().close()
        process = self.start("-c", START)
        with self.assertRaises(AssertionError):
            self.ended(process, 1.5)
        self.assertFalse(self.window.isVisible())
        self.release()
        self.assertEqual(self.ended(process), "True")

    def test_after_a_crash(self):
        crashed = self.start("-c", START + (
            "from PySide6.QtWidgets import QApplication, QWidget; app = QApplication([]); "
            "listener = single_instance.Listener(QWidget()); print('ready', flush=True); app.exec()"))
        self.assertEqual([crashed.stdout.readline().strip() for _ in range(2)], ["True", "ready"])
        crashed.kill()
        crashed.wait()
        self.assertTrue(single_instance.claim())
        self.listen()
        self.assertEqual(self.ended(self.start("-c", START)), "False")
        self.assertTrue(self.window.isVisible())

    def test_no_answer(self):
        self.assertTrue(single_instance.claim())
        held = single_instance._lock
        self.addCleanup(os.close, held)
        with patch.object(single_instance, "PATIENCE", 0.3), \
                patch.object(single_instance, "_tellNoAnswer") as tell:
            self.assertFalse(single_instance.claim())  # nobody listens
            tell.assert_called_once_with()
            self.listen()  # listens, but this thread is busy
            self.assertFalse(single_instance.claim())
        self.assertEqual(tell.call_count, 2)

    def test_the_text_in_the_users_language(self):
        with open(os.path.join(self.folder, "config.json"), "w", encoding="utf-8") as f:
            f.write('{"Personalization": {"Language": "zh_CN"}}')
        text = self.ended(self.start("-X", "utf8", "-c", (
            "from unittest.mock import patch; from app.common import single_instance\n"
            "with patch('PySide6.QtWidgets.QMessageBox.warning') as warning:\n"
            "    single_instance._tellNoAnswer()\n"
            "print(ascii(warning.call_args.args[2]))")))
        self.assertIn(ascii("Seraphine 已经在运行").strip("'"), text)

    def test_a_config_folder_that_cannot_be_written(self):
        LOG_RECORDS.clear()
        with patch.object(platform, "lock_file", side_effect=PermissionError(13, "private", "path")):
            self.assertTrue(single_instance.claim())
        self.assertEqual(len(LOG_RECORDS), 1)
        self.assertTrue(LOG_RECORDS[0].endswith("PermissionError"), LOG_RECORDS)

    def test_each_config_folder_has_its_own(self):
        self.assertTrue(single_instance.claim())
        self.addCleanup(os.close, single_instance._lock)
        name = single_instance._serverName()
        with tempfile.TemporaryDirectory() as other, patch.dict(os.environ, SERAPHINE_CONFIG_DIR=other):
            self.assertNotEqual(single_instance._serverName(), name)
            self.assertTrue(single_instance.claim())
            self.release()

    def test_main_runs_once(self):
        first = self.start("main.py", "--review")
        path = os.path.join(self.folder, single_instance.LOCK_NAME)
        end = time.monotonic() + 30
        while not os.path.exists(path):
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)
        time.sleep(0.2)
        second = self.start("main.py", "--review")
        self.assertEqual((self.ended(second, 60), second.returncode), ("", 0))
        self.assertIsNone(first.poll())

    def test_main_answers_until_the_window_closes(self):
        first = self.start("-c", START + (
            "import main\n"
            "from PySide6.QtCore import QTimer, Signal; from PySide6.QtWidgets import QWidget\n"
            "from app.view import main_window\n"
            "class Window(QWidget):\n"
            "    closing = Signal()\n"
            "    def raise_(self): QTimer.singleShot(0, self.closing.emit)\n"
            "main_window.MainWindow = Window\n"
            "main.main()"))
        self.assertEqual(first.stdout.readline().strip(), "True")
        self.assertEqual(self.ended(self.start("-c", START)), "False")
        later = self.start("-c", START)
        with self.assertRaises(subprocess.TimeoutExpired):
            later.wait(1.5)
        first.kill()
        self.assertEqual(self.ended(later), "True")


if __name__ == "__main__":
    unittest.main()
