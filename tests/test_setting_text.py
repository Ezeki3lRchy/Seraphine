from PySide6.QtCore import QEvent, QPoint
from PySide6.QtWidgets import QScrollArea

from app.common.qfluentwidgets import SettingCard, Theme, qconfig, setTheme
from app.view.automation_interface import AutomationInterface
from app.view.client_tools_interface import ClientToolsInterface
from app.view.overlays_interface import OverlaysInterface
from app.view.setting_interface import SettingInterface
from tests.layout_case import LOCALES, PAGE_WIDTH, LayoutTestCase


class SettingTextTest(LayoutTestCase):
    def settle(self):
        for _ in range(6):
            self.app.processEvents()

    def test_descriptions_fit_at_14_pixels_in_every_language(self):
        self.addCleanup(setTheme, qconfig.themeMode.value, save=False)
        for code in LOCALES:
            with self.translated(code):
                for Page in (SettingInterface, AutomationInterface, ClientToolsInterface, OverlaysInterface):
                    page = Page()
                    page.resize(PAGE_WIDTH, 720)
                    page.show()
                    try:
                        for theme in (Theme.LIGHT, Theme.DARK):
                            setTheme(theme, save=False)
                            sections = ('general', 'history', 'appearance', 'update') if Page is SettingInterface else (None,)
                            for section in sections:
                                with self.subTest(language=code, page=Page.__name__, section=section, theme=theme):
                                    if section:
                                        page.tabs.setCurrentItem(section)
                                    self.settle()
                                    self.assertEqual(page.width(), PAGE_WIDTH)
                                    self.checkCards(page)
                    finally:
                        page.close()
                        page.deleteLater()
                        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def checkCards(self, page):
        headers = [card for card in page.scrollWidget.findChildren(SettingCard)
                   if card.isVisible() and card.contentLabel.isVisible()]
        self.assertTrue(headers)
        positions = []
        for header in headers:
            title, label = header.titleLabel, header.contentLabel
            text = title.text()
            self.assertEqual(label.font().pixelSize(), 14, text)
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), text)
            self.assertLess(title.geometry().bottom(), label.y(), text)
            self.assertTrue(header.rect().contains(label.geometry()), text)
            self.assertLessEqual(header.mapTo(page, QPoint(header.width(), 0)).x(), page.width(), text)
            for i in range(header.hBoxLayout.count()):
                control = header.hBoxLayout.itemAt(i).widget()
                if control is not None and control.isVisible():
                    self.assertFalse(control.geometry().intersects(label.geometry()), text)
            parent = header.parent()
            if isinstance(parent, QScrollArea):
                self.assertEqual(parent.viewportMargins().top(), header.height(), text)
            positions.append((header.mapTo(page.scrollWidget, QPoint()).y(), header.height(), text))
        for (top, height, text), (after, _, _) in zip(sorted(positions), sorted(positions)[1:]):
            self.assertLessEqual(top + height, after, text)

    def test_expanded_card_keeps_its_controls_when_a_description_reflows(self):
        page = SettingInterface()
        self.show(page, PAGE_WIDTH)
        card = page.apiConcurrencyCount
        card.setExpand(True)
        card.expandAni.setCurrentTime(card.expandAni.duration())
        self.settle()
        headerHeight = card.card.height()
        editorHeight = card.height() - headerHeight
        subtitle = card.card.contentLabel.text()
        card.card.setContent('\n'.join([subtitle] * 5))
        self.settle()
        self.assertTrue(card.isExpand)
        self.assertTrue(card.lineEdit.isVisible())
        self.assertGreater(card.card.height(), headerHeight)
        self.assertEqual(card.height() - card.card.height(), editorHeight)
        self.checkCards(page)
        card.card.setContent(subtitle)
        self.settle()
        self.assertEqual(card.card.height(), headerHeight)
        self.assertEqual(card.height() - card.card.height(), editorHeight)
