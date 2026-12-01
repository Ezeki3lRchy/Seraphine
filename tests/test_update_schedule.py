"""Hourly update check while the app runs (app/common/update_schedule.py and MainWindow's
timer slots), on stand-ins: no network, no window, no thread is started."""
import itertools
import os
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.common import update_schedule as us
from app.common.config import cfg
from app.view import main_window as mw

INFO = {'tag_name': 'v9.9.9'}


class RulesTest(unittest.TestCase):

    def test_should_check_truth_table(self):
        for enabled, auto, packaged, gaming, busy in itertools.product(
                (False, True), (False, True), (False, True), (None, False, True), (False, True)):
            expected = enabled and auto and packaged and gaming is not True and not busy
            with self.subTest(enabled=enabled, auto=auto, packaged=packaged, gaming=gaming, busy=busy):
                self.assertIs(us.shouldCheck(enabled, auto, packaged, gaming, busy), expected)

    def test_should_offer_truth_table(self):
        for eligible, staged, busy in itertools.product((False, True), repeat=3):
            with self.subTest(eligible=eligible, staged=staged, busy=busy):
                self.assertIs(us.shouldOffer(eligible, staged, busy),
                              eligible and not staged and not busy)

    def test_interval_is_an_hour(self):
        self.assertEqual(us.INTERVAL_MS, 3_600_000)


class MainWindowSlotsTest(unittest.TestCase):

    def setUp(self):
        for item, value in ((cfg.enableCheckUpdate, True), (cfg.autoDownloadUpdate, True)):
            old = cfg.get(item)
            self.addCleanup(cfg.set, item, old, False)
            cfg.set(item, value, False)
        for name, value in (('isPackaged', mock.Mock(return_value=True)),
                            ('StoppableThread', mock.Mock()),
                            ('stagedFor', mock.Mock(return_value=None))):
            p = mock.patch.object(mw, name, value)
            p.start()
            self.addCleanup(p.stop)

        self.updater = types.SimpleNamespace(gaming=False, isBusy=mock.Mock(return_value=False))
        self.fake = types.SimpleNamespace(
            periodicCheckThread=None, manualCheckBusy=False, updateBoxOpen=False,
            backgroundUpdater=self.updater, periodicCheckUpdate=mock.Mock(),
            periodicUpdateFound=mock.Mock(), checkUpdateLock=None,
            _MainWindow__backgroundUpdateEligible=mock.Mock(return_value=True),
            _MainWindow__onUpdateAvailable=mock.Mock(),
            _MainWindow__onPeriodicThreadFinished=mock.Mock())

    def tick(self):
        mw.MainWindow._MainWindow__onUpdateCheckTimer(self.fake)

    def test_timer_starts_a_check(self):
        self.tick()
        mw.StoppableThread.assert_called_once()
        self.assertIs(self.fake.periodicCheckThread, mw.StoppableThread.return_value)
        mw.StoppableThread.return_value.start.assert_called_once_with()

    def test_timer_skips_when_not_wanted(self):
        cases = (
            lambda: cfg.set(cfg.enableCheckUpdate, False, False),
            lambda: cfg.set(cfg.autoDownloadUpdate, False, False),
            lambda: setattr(mw.isPackaged, 'return_value', False),
            lambda: setattr(self.updater, 'gaming', True),
            lambda: setattr(self.fake, 'periodicCheckThread', object()),
            lambda: setattr(self.fake, 'manualCheckBusy', True),
            lambda: setattr(self.fake, 'updateBoxOpen', True),
            lambda: setattr(self.updater.isBusy, 'return_value', True),
        )
        for i, change in enumerate(cases):
            with self.subTest(case=i):
                self.setUp()  # fresh stand-ins (the patches stack and are undone in order)
                change()
                self.tick()
                mw.StoppableThread.assert_not_called()

    def test_finished_thread_is_forgotten(self):
        thread = object()
        self.fake.periodicCheckThread = thread
        mw.MainWindow._MainWindow__onPeriodicThreadFinished(self.fake, object())
        self.assertIs(self.fake.periodicCheckThread, thread)
        mw.MainWindow._MainWindow__onPeriodicThreadFinished(self.fake, thread)
        self.assertIsNone(self.fake.periodicCheckThread)

    def test_worker_emits_only_an_update(self):
        for status, info, emitted in (("update", INFO, True), ("latest", None, False),
                                      ("error", None, False)):
            with self.subTest(status=status):
                self.fake.periodicUpdateFound.reset_mock()
                with mock.patch.object(mw, 'checkUpdateOutcome', return_value=(status, info)):
                    mw.MainWindow.periodicCheckUpdate(self.fake)
                self.assertEqual(self.fake.periodicUpdateFound.emit.called, emitted)

    def test_worker_survives_a_crash(self):
        with mock.patch.object(mw, 'checkUpdateOutcome', side_effect=RuntimeError):
            mw.MainWindow.periodicCheckUpdate(self.fake)
        self.fake.periodicUpdateFound.emit.assert_not_called()

    def found(self):
        mw.MainWindow._MainWindow__onPeriodicUpdateFound(self.fake, INFO)

    def test_found_release_goes_to_the_background_path(self):
        self.found()
        self.fake._MainWindow__onUpdateAvailable.assert_called_once_with(INFO)

    def test_found_release_never_opens_the_dialog_or_repeats_ready(self):
        for name, change in (
                ('not eligible', lambda: setattr(
                    self.fake._MainWindow__backgroundUpdateEligible, 'return_value', False)),
                ('already staged', lambda: setattr(mw.stagedFor, 'return_value', {'version': '9.9.9'})),
                ('downloading', lambda: setattr(self.updater.isBusy, 'return_value', True))):
            with self.subTest(name):
                self.setUp()
                change()
                self.found()
                self.fake._MainWindow__onUpdateAvailable.assert_not_called()


if __name__ == '__main__':
    unittest.main()
