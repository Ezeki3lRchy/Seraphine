"""Settings page: no push button is narrower than its content needs.

A fixed 100 px width clipped the label of the "Check now" button (the stylesheet's
horizontal padding makes its size hint far wider than 100 px). The page is built and laid
out on the offscreen platform (no window is shown on screen, no client or network needed),
in each supported language, with translators installed the way main.py does.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QLocale, QTranslator
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QPushButton

from app.common.config import cfg
from app.common.qfluentwidgets import FluentTranslator
from app.view.setting_interface import SettingInterface

FONT_DIR = r"C:\Windows\Fonts"
FONT_FILES = ("segoeui.ttf", "msyh.ttc", "malgun.ttf", "YuGothR.ttc")


class SettingButtonsTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # The Windows offscreen platform has no fonts of its own.
        for name in FONT_FILES:
            path = os.path.join(FONT_DIR, name)
            if os.path.exists(path):
                fontId = QFontDatabase.addApplicationFont(path)
                if fontId >= 0:
                    cls.addClassCleanup(QFontDatabase.removeApplicationFont, fontId)

    def buildPage(self, locale=None):
        translators = []
        if locale is not None:
            fluent = FluentTranslator(locale)
            seraphine = QTranslator()
            self.assertTrue(seraphine.load(locale, "Seraphine", ".", "./app/resource/i18n"))
            translators = [fluent, seraphine]
        for t in translators:
            self.app.installTranslator(t)
        page = SettingInterface()
        page.resize(1000, 800)
        self.assertEqual(self.app.platformName(), "offscreen")
        page.show()
        # Visit each lazy tab while the translators are installed. A hidden
        # tab has no final button sizes until Qt has laid it out once.
        for tab in ("functions", "general", "appearance", "update"):
            page.tabs.setCurrentItem(tab)
            self.app.processEvents()
        for t in translators:
            self.app.removeTranslator(t)
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        self._translators = translators  # keep alive until the page is measured
        return page

    def assertButtonsFit(self, page):
        buttons = page.findChildren(QPushButton)
        self.assertGreater(len(buttons), 5)
        for b in buttons:
            with self.subTest(text=b.text(), owner=type(b.parent()).__name__):
                self.assertGreaterEqual(b.width(), b.sizeHint().width())
                self.assertGreaterEqual(b.width(), b.minimumSizeHint().width())

    def test_english(self):
        page = self.buildPage()
        self.assertEqual(page.manualCheckUpdateCard.button.text(), "Check now")
        self.assertButtonsFit(page)

    def test_chinese(self):
        page = self.buildPage(QLocale("zh_CN"))
        self.assertNotEqual(page.manualCheckUpdateCard.button.text(), "Check now")
        self.assertButtonsFit(page)

    def test_language_picker_and_translated_controls(self):
        self.addCleanup(setattr, cfg.language, "value", cfg.language.value)
        for code, title, system, check, off in (
            ("ja_JP", "言語", "システム設定に従う", "今すぐ確認", "オフ"),
            ("ko_KR", "언어", "시스템 설정 사용", "지금 확인", "꺼짐"),
            ("fr_FR", "Langue", "Selon le système", "Vérifier", "Désactivé"),
        ):
            with self.subTest(code=code):
                cfg.language.deserializeFrom(code)
                page = self.buildPage(cfg.language.value.locale())
                picker = page.languageCard.comboBox
                self.assertEqual(page.languageCard.titleLabel.text(), title)
                self.assertEqual([picker.itemText(i) for i in range(picker.count())],
                                 ["English", "简体中文", "日本語", "한국어", "Français", system])
                self.assertEqual([picker.itemData(i) for i in range(picker.count())], cfg.language.options)
                self.assertEqual(picker.currentText(), cfg.language.value.label)
                self.assertEqual(page.manualCheckUpdateCard.button.text(), check)
                self.assertEqual(page.checkUpdateCard.switchButton.offText, off)
                self.assertButtonsFit(page)

    def test_card_buttons_are_at_least_100_px_wide(self):
        page = self.buildPage()
        for card in (page.manualCheckUpdateCard, page.lolFolderCard,
                     page.viewLogCard, page.deleteResourceCard, page.feedbackCard):
            with self.subTest(card=card.titleLabel.text()):
                self.assertGreaterEqual(card.button.width(), 100)

    def test_check_now_button_still_fits_while_a_check_is_running(self):
        # The update check only disables the button; its text is unchanged
        page = self.buildPage()
        button = page.manualCheckUpdateCard.button
        button.setEnabled(False)
        self.app.processEvents()
        self.assertGreaterEqual(button.width(), button.sizeHint().width())


if __name__ == "__main__":
    unittest.main()
