"""Real widget geometry with the app's fonts and translations, without a desktop or a client."""
import os
import unittest
from contextlib import contextmanager
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QLocale, QTranslator
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from app.common.qfluentwidgets import FluentTranslator
from app.components.design_tokens import numberFont, textFont


# A little narrower than the page of the smallest window with expanded navigation (1280 - 250)
PAGE_WIDTH = 1134 - 250
LOCALES = ("en_US", "zh_CN", "ja_JP", "ko_KR", "fr_FR")


class LayoutTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise RuntimeError("Run layout tests with QT_QPA_PLATFORM=offscreen")
        # The Windows offscreen plugin has no system fonts by default.
        for name in ("segoeui.ttf", "segoeuib.ttf", "msyh.ttc", "msyhbd.ttc", "bahnschrift.ttf",
                     "YuGothR.ttc", "YuGothB.ttc", "malgun.ttf", "malgunbd.ttf", "seguiemj.ttf"):
            path = Path(r"C:\Windows\Fonts") / name
            if path.is_file():
                font = QFontDatabase.addApplicationFont(str(path))
                if font >= 0:
                    cls.addClassCleanup(QFontDatabase.removeApplicationFont, font)
        # QFonts resolved before registration can keep the offscreen placeholder
        # metrics. Don't use those here or leak our resolved fonts to later tests.
        for factory in (numberFont, textFont):
            factory.cache_clear()
            cls.addClassCleanup(factory.cache_clear)

    def show(self, widget, width=None):
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        if width is not None:
            widget.resize(width, 720)
        widget.show()
        self.app.processEvents()

    @contextmanager
    def translated(self, code):
        if code == "en_US":
            yield
            return
        locale = QLocale(code)
        seraphine = QTranslator()
        self.assertTrue(seraphine.load(locale, "Seraphine", ".", "./app/resource/i18n"))
        fluent = FluentTranslator(locale)
        self.app.installTranslator(fluent)
        self.app.installTranslator(seraphine)
        try:
            yield
        finally:
            self.app.removeTranslator(seraphine)
            self.app.removeTranslator(fluent)
