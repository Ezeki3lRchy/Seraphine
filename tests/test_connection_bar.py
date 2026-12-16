import unittest
from unittest.mock import patch

from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app.view.start_interface import ConnectionBar, StartInterface


class ConnectionBarTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_only_the_visible_waiting_page_animates(self):
        if self.app.platformName() != "offscreen":
            self.fail("run with QT_QPA_PLATFORM=offscreen")
        window = QWidget()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        page = StartInterface(window)
        sweep = page.processBar.sweep
        self.assertEqual(sweep.state(), sweep.State.Stopped)
        window.show()
        self.assertTrue(QTest.qWaitForWindowExposed(window))
        self.assertEqual(sweep.state(), sweep.State.Running)
        page.hide()
        self.assertEqual(sweep.state(), sweep.State.Stopped)
        page.show()
        self.assertEqual(sweep.state(), sweep.State.Running)
        with patch("app.view.start_interface.connector"):
            page.hideLoadingPage()
        page.hide()
        page.show()
        self.assertEqual(sweep.state(), sweep.State.Stopped)
        window.showMinimized()
        self.app.processEvents()
        self.assertTrue(window.isMinimized())
        page.showLoadingPage()
        self.assertEqual(sweep.state(), sweep.State.Stopped)
        window.showNormal()
        self.assertTrue(QTest.qWaitForWindowExposed(window))
        self.assertEqual(sweep.state(), sweep.State.Running)

    def test_sweep_and_reconnect(self):
        bar = ConnectionBar()
        bar.resize(1000, 4)
        frame = QImage(bar.size(), QImage.Format_ARGB32)

        def lit_pixels():
            frame.fill(0)
            bar.render(frame, renderFlags=bar.RenderFlag.DrawChildren)
            return [x for x in range(frame.width()) if frame.pixelColor(x, 2).alpha() >= 128]

        bar.start()
        period = bar.sweep.duration()
        # Each seventh advances 200 pixels, including across the loop boundary.
        for step in range(1, 9):
            bar.sweep.setCurrentTime(round(period * step / 7))
            edge = (step % 7) * 200
            self.assertEqual(lit_pixels(), list(range(max(0, edge - 400), min(edge, 1000))))

        bar.stop()
        self.assertFalse(lit_pixels())
        bar.start()
        self.assertEqual(bar.sweep.state(), bar.sweep.State.Running)
        self.assertEqual(bar.sweep.currentTime(), 0)
        bar.stop()
