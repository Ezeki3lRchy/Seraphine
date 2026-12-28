"""The close button's choice is saved as true or false, and Settings shows it."""
import asyncio
import json
import os
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.common.icons import Icon
from app.common.qfluentwidgets import qconfig
from app.components.setting_cards import LooseSwitchSettingCard
from app.view import main_window


class ShutdownStarted(Exception):
    """The window goes on to exit; the test stops there."""


class CloseToTrayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(cfg.set, cfg.enableCloseToTray, cfg.enableCloseToTray.value)
        cfg.enableCloseToTray.value = None

    def load(self, stored):
        """Start with `stored` in the settings file."""
        cfg.save()
        with open(cfg.file, encoding="utf-8") as f:
            data = json.load(f)
        data["General"]["EnableCloseToTray"] = stored
        with open(cfg.file, "w", encoding="utf-8") as f:
            json.dump(data, f)
        qconfig.load()

    def saved(self):
        with open(cfg.file, encoding="utf-8") as f:
            return json.load(f)["General"]["EnableCloseToTray"]

    def card(self):
        card = LooseSwitchSettingCard(Icon.EXIT, "title", "content", cfg.enableCloseToTray)
        self.addCleanup(card.deleteLater)
        # A living card would save Off when setUp's cleanup restores None.
        self.addCleanup(cfg.enableCloseToTray.valueChanged.disconnect, card.setValue)
        return card

    def closeWindow(self, answer):
        """Click the close button and give the first-close dialog `answer`."""
        self.closing = mock.Mock()
        window = types.SimpleNamespace(
            tr=str, closing=self.closing, update=mock.Mock(), hide=mock.Mock(), isTrayExit=False, _gameEntry=main_window._GameEntry(),
            _MainWindow__terminateListeners=mock.Mock(side_effect=ShutdownStarted))
        dialog = mock.Mock()
        dialog.exec.return_value = answer

        async def asyncWrap(function):  # the real one needs the Qt event loop
            return function()

        with mock.patch.object(main_window, "MessageBox", return_value=dialog) as box, \
                mock.patch.object(main_window, "asyncWrap", asyncWrap):
            asyncio.run(main_window.MainWindow.closeEvent.__wrapped__(window, mock.Mock()))
        return box.call_count

    def test_minimize_is_saved_as_true_and_shown_as_on(self):
        card = self.card()
        self.assertFalse(card.switchButton.isChecked())
        self.assertEqual(self.closeWindow(1), 1)
        self.closing.emit.assert_not_called()  # a second start still finds this window
        self.assertIs(self.saved(), True)
        self.assertTrue(card.switchButton.isChecked())
        qconfig.load()
        self.assertTrue(self.card().switchButton.isChecked())
        self.assertEqual(self.closeWindow(1), 0)  # asked only once

    def test_exit_is_saved_as_false_and_shown_as_off(self):
        card = self.card()
        with self.assertRaises(ShutdownStarted):
            self.closeWindow(0)
        self.closing.emit.assert_called_once_with()
        self.assertIs(self.saved(), False)
        self.assertFalse(card.switchButton.isChecked())

    def test_settings_files_of_earlier_versions(self):
        for stored, value in ((1, True), (0, False), (True, True), (False, False),
                              (None, None), ("yes", None)):
            with self.subTest(stored=stored):
                self.load(stored)
                self.assertIs(cfg.get(cfg.enableCloseToTray), value)
                self.assertEqual(self.card().switchButton.isChecked(), value is True)
                cfg.save()
                self.assertIs(self.saved(), value)

    def test_switch_keeps_the_users_choice_after_an_earlier_version(self):
        for stored in (1, 0):
            with self.subTest(stored=stored):
                self.load(stored)
                card = self.card()
                for _ in range(2):
                    card.switchButton.setChecked(not card.switchButton.isChecked())
                    shown = card.switchButton.isChecked()
                    self.assertIs(self.saved(), shown)
                    qconfig.load()
                    self.assertEqual(self.card().switchButton.isChecked(), shown)


if __name__ == "__main__":
    unittest.main()
