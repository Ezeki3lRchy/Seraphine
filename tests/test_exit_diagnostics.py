"""Only the primary online window records a session. Never read a user's actual config."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.common import exit_diagnostics as diag
from tests.test_main_window_start import NATIVE, QUIET, ROOT


class ExitDiagnosticsTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.folder = Path(home.name)
        self.marker = self.folder / diag.MARKER

    def start(self, version='1.2.3'):
        return diag.watch_session(self.folder, version)

    def interrupted(self):
        with self.assertRaises(RuntimeError), self.start():
            raise RuntimeError('account, credential, recording path')

    def test_clean_quit_and_explicit_restart_do_not_leave_a_notice(self):
        for status in (None, 0):
            with self.assertRaises(SystemExit), self.start() as previous:
                self.assertIsNone(previous)
                raise SystemExit(status)
            self.assertFalse(self.marker.exists())
        with self.start() as previous:
            self.assertIsNone(previous)
        self.assertFalse(self.marker.exists())

    def test_newer_version_skips_an_unfinished_update_and_nonzero_exit_is_not_clean(self):
        self.interrupted()
        with self.assertRaises(SystemExit), self.start('1.2.4') as previous:
            self.assertIsNone(previous)
            raise SystemExit(1)
        with self.start('1.2.4') as previous:
            self.assertEqual(previous.version, '1.2.4')
        self.assertFalse(self.marker.exists())

    def test_only_strict_start_time_version_and_platform_are_kept(self):
        self.interrupted()
        data = json.loads(self.marker.read_text())
        self.assertEqual(set(data), {'version', 'platform', 'started'})
        self.assertNotIn('account', str(data))
        self.assertRegex(data['started'], r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC$')
        with self.start() as previous:
            self.assertEqual(diag.Session(**data), previous)
        with self.start() as previous:
            self.assertIsNone(previous)

    def test_corrupt_unknown_or_untrusted_markers_never_reach_the_window(self):
        self.interrupted()
        data = json.loads(self.marker.read_text())
        for bad in [b'{', b'\xff', b'{}', b'null', b'[]', b'A' * 1000,
                    json.dumps(dict(data, platform='an account')).encode(),
                    json.dumps(dict(data, started='a recording path')).encode(),
                    json.dumps(dict(data, extra='a token')).encode()]:
            self.marker.write_bytes(bad)
            with self.start() as previous:
                self.assertIsNone(previous)
                self.assertEqual(set(json.loads(self.marker.read_text())), set(data))
            self.assertFalse(self.marker.exists())

    def test_marker_symlink_does_not_modify_an_unrelated_file(self):
        target = self.folder / 'user-file'
        target.write_text('unchanged')
        try:
            self.marker.symlink_to(target)
        except (NotImplementedError, OSError):
            self.skipTest('host does not permit this symlink')
        with self.start() as previous:
            self.assertIsNone(previous)
            self.assertEqual(target.read_text(), 'unchanged')
        self.assertTrue(self.marker.is_symlink())
        self.assertEqual(target.read_text(), 'unchanged')

    def test_failed_replace_keeps_the_old_marker_and_cleans_up_private_temp(self):
        self.interrupted()
        saved = self.marker.read_bytes()
        with patch.object(Path, 'replace', side_effect=OSError), self.start() as previous:
            self.assertIsNone(previous)
        self.assertEqual(list(self.folder.iterdir()), [self.marker])
        self.assertEqual(self.marker.read_bytes(), saved)

    def test_clean_exit_only_removes_its_own_summary(self):
        with self.start():
            self.marker.write_bytes(b'different content')
        self.assertEqual(self.marker.read_bytes(), b'different content')

    def test_fatal_exception_dialog_leaves_a_marker_but_never_its_details(self):
        from app.view import main_window

        with patch.object(main_window, 'ExceptionMessageBox') as dialog, \
                patch.object(main_window, 'signalBus'), patch.object(main_window, 'logger'):
            dialog.return_value.exec.return_value = False
            with self.assertRaises(SystemExit) as exit_status, self.start():
                main_window.MainWindow._MainWindow__onShowExceptionMessageBox(Mock(), 'private traceback')
        self.assertEqual(exit_status.exception.code, 1)
        self.assertNotIn('private', self.marker.read_text())
        with self.start() as previous:
            self.assertIsNotNone(previous)

    def test_failed_write_does_not_block_start_or_repeat_the_same_notice(self):
        self.interrupted()
        with patch.object(diag, '_write', return_value=False), self.start() as previous:
            self.assertIsNone(previous)
        missing = self.folder / 'missing'
        with diag.watch_session(missing, '1.2.3') as previous:
            self.assertIsNone(previous)
        self.assertFalse(missing.exists())

    def test_offline_review_and_a_failed_lock_never_touch_the_marker(self):
        # Import main in its own process: it changes the working directory and the Qt binding.
        self.interrupted()
        saved = self.marker.read_bytes()
        self.child(r"""
import sys
from unittest.mock import Mock, patch
import main
with patch.object(main, '_run') as run:
    main.single_instance._lock = 0
    sys.argv = ['main.py', '--review']
    main.main()
    run.assert_called_once_with()
    run.reset_mock()
    main.single_instance._lock = None
    sys.argv = ['main.py']
    main.main()
    run.assert_called_once_with()
""")
        self.assertEqual(self.marker.read_bytes(), saved)

    def child(self, code, expected=0):
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', SERAPHINE_CONFIG_DIR=str(self.folder),
                   APPDATA=str(self.folder), HOME=str(self.folder), USERPROFILE=str(self.folder),
                   PYTHONIOENCODING='utf-8')
        run = subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=env, capture_output=True,
                             encoding='utf-8', errors='replace', timeout=120)
        self.assertEqual(run.returncode, expected, run.stdout[-1200:] + run.stderr[-2500:])
        self.assertNotIn('Traceback (most recent call last)', run.stderr, run.stderr[-2000:])
        return run.stdout

    def test_forced_process_exit_then_two_real_offscreen_launches(self):
        # Use the real entry point and lock, but no external requests, League process or tray UI.
        code = NATIVE + """
import main as program
assert program.single_instance.claim() and program.single_instance.ownsLock()
""" + QUIET + """
from PySide6.QtCore import QTimer

class Window(main.MainWindow):
    notices = 0

    def __init__(self):
        super().__init__()
        QTimer.singleShot(450, self.finish)

    def showPreviousExit(self, previous):
        self.notices += 1
        super().showPreviousExit(previous)
        bar, = [b for b in self.findChildren(main.InfoBar) if previous.started in b.content]
        assert previous.version in bar.content and previous.platform in bar.content
        button, = bar.findChildren(main.PushButton)
        with patch.object(main.QDesktopServices, 'openUrl', return_value=True) as openLogs:
            button.click()
            openLogs.assert_called_once_with(main.QUrl.fromLocalFile(main.logger.directory))
        bar.close()

    def finish(self):
        print('local notices:', self.notices, flush=True)
        if abort:
            os._exit(17)
        self.trayMenu.actions()[-1].trigger()

main.MainWindow = Window
program.main()
os._exit(0)
"""
        self.assertIn('local notices: 0', self.child('abort = True\n' + code, 17))
        self.assertTrue(self.marker.is_file())
        for count in (1, 0):
            self.assertIn(f'local notices: {count}', self.child('abort = False\n' + code))
            self.assertFalse(self.marker.exists())
