"""Check the actual Fluent layout against the macOS system-button area (#16)."""
import os
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication, QWidget

from app.common.qfluentwidgets import FluentTitleBar, NavigationInterface
from app.view import main_window as main


class TitleBarTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise RuntimeError("run with QT_QPA_PLATFORM=offscreen")

    def layout(self, mac):
        # Real title and navigation widgets only. Never construct MainWindow,
        # a frameless native window or an actual system-button group.
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        self.addCleanup(parent.close)
        parent.resize(1134, 826)
        bar = FluentTitleBar(parent)
        nav = NavigationInterface(parent, showReturnButton=True)
        bar.resize(parent.width(), bar.height())
        nav.resize(46, parent.height())
        window = Mock(titleBar=bar, navigationInterface=nav, width=parent.width, height=parent.height,
                      setWindowTitle=parent.setWindowTitle, setWindowIcon=parent.setWindowIcon, show=parent.show)
        with (patch.object(main.platform, "IS_MACOS", mac), patch.object(main, "SplashScreen"),
              patch.object(sys, "excepthook")):
            main.MainWindow._MainWindow__initWindow(window)
        return window, parent

    def test_mac_logo_title_and_navigation_clear_system_controls(self):
        window, parent = self.layout(True)
        bar, panel = window.titleBar, window.navigationInterface.panel
        window.setSystemTitleBarButtonVisible.assert_called_once_with(True)
        self.assertTrue(all(b.isHidden() for b in (bar.minBtn, bar.maxBtn, bar.closeBtn)))
        self.assertTrue(bar.titleLabel.text())
        with patch.object(main.platform, "IS_MACOS", True):
            for fullscreen in (False, True):
                window.isFullScreen.return_value = fullscreen
                area = main.MainWindow.systemTitleBarRect(window, QSize(parent.width(), 28))
                self.assertEqual(area.top(), 0 if fullscreen else 8)
                for label in (bar.iconLabel, bar.titleLabel):
                    self.assertTrue(label.isVisible())
                    self.assertGreater(label.geometry().left(), area.right())
                for button in (panel.returnButton, panel.menuButton):
                    self.assertTrue(button.isVisible())
                    self.assertGreaterEqual(button.geometry().top(), bar.height())

    def test_windows_retains_compact_inset_and_fluent_controls(self):
        window, parent = self.layout(False)
        window.setSystemTitleBarButtonVisible.assert_not_called()
        self.assertLess(window.titleBar.iconLabel.x(), 46)
        self.assertTrue(window.titleBar.closeBtn.isVisible())
        self.assertLess(window.navigationInterface.panel.returnButton.y(), window.titleBar.height())
