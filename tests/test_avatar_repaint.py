"""The navigation avatar is painted only when something changed: an expanded sidebar at rest
must not keep the window repainting. Offscreen only."""
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.components.avatar_widget import NavigationAvatarWidget


class CountingAvatar(NavigationAvatarWidget):
    paints = 0

    def paintEvent(self, e):
        self.paints += 1
        super().paintEvent(e)


class AvatarRepaintTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def waitForPaint(self, avatar, before):
        deadline = time.monotonic() + 5
        while avatar.paints <= before and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertGreater(avatar.paints, before)

    def avatar(self, compacted):
        avatar = CountingAvatar("app/resource/images/game.png", "Player")
        self.addCleanup(avatar.deleteLater)
        avatar.setCompacted(compacted)
        avatar.show()
        self.assertTrue(QTest.qWaitForWindowExposed(avatar))
        self.waitForPaint(avatar, 0)
        QTest.qWait(100)
        return avatar

    def test_no_repaint_at_rest(self):
        for compacted in (True, False):
            with self.subTest(compacted=compacted):
                avatar = self.avatar(compacted)
                before = avatar.paints
                QTest.qWait(200)
                # a late expose may add a paint; a repaint loop adds hundreds
                self.assertLess(avatar.paints - before, 5)

    def test_still_repaints_on_request(self):
        avatar = self.avatar(False)
        before = avatar.paints
        avatar.update()
        self.waitForPaint(avatar, before)

    def test_name_font(self):
        font = self.avatar(False).font()
        self.assertEqual(font.pixelSize(), 14)
        self.assertEqual(font.families(), ["Segoe UI", "Microsoft YaHei"])


if __name__ == "__main__":
    unittest.main()
