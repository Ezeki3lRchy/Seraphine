"""OP.GG layout with real translations and simulated work areas."""
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, QRect, QRectF, QSize
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QWidget

from app.components import opgg_build_widgets as cards
from app.view import opgg_window as opgg
from app.view.opgg_tier_interface import TierInterface
from tests.layout_case import LayoutTestCase, LOCALES
from tests.test_opgg_build import load, parse, parseArena


class OpggLayoutTest(LayoutTestCase):
    def test_short_desktop_and_client_on_another_scale(self):
        primary, secondary = Mock(), Mock()
        primary.geometry.return_value = QRect(0, 0, 1280, 720)
        primary.availableGeometry.return_value = QRect(0, 28, 1280, 652)
        primary.devicePixelRatio.return_value = 1.5
        secondary.geometry.return_value = QRect(-2000, 0, 1600, 900)
        secondary.availableGeometry.return_value = QRect(-2000, 10, 1600, 870)
        secondary.devicePixelRatio.return_value = 1.25
        window = QWidget()
        self.addCleanup(window.deleteLater)
        with patch.object(opgg, "QGuiApplication") as app, patch.object(opgg, "getLolClientWindowPos") as client:
            app.primaryScreen.return_value = primary
            app.screens.return_value = [primary, secondary]
            for bounds, target, x, y in (
                (None, primary, 640, 28),
                (QRectF(0, 0, 900, 506), primary, 600, 28),
                (QRectF(250, 100, 1280, 720), primary, 640, 28),
                (QRectF(-2000, 600, 1000, 562), secondary, -1200, 54),
            ):
                with self.subTest(client=bounds):
                    client.return_value = bounds
                    opgg.OpggWindow._OpggWindow__moveRightCenter(window)
                    area = target.availableGeometry()
                    self.assertEqual(window.pos(), QPoint(x, y))
                    self.assertEqual(window.size(), QSize(640, 826).boundedTo(area.size()))
                    self.assertTrue(area.contains(window.geometry()))

    def test_tier_headers_fit_when_sorted_and_align_with_their_values(self):
        name = "Nunu & Willump"
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                page = TierInterface()
                table = page.tierList
                table.updateList([dict(name=name, championId=20, icon=None, tier=2, rank=1,
                                       winRate=.5, pickRate=.25, banRate=.02)])
                self.show(page, 618)
                header, row = table.titleBar, table.items[0]
                row.grab()
                self.assertTrue(row.nameLabel.text())
                self.assertEqual(row.nameLabel.accessibleName(), name)
                for column in ("winRateLabel", "pickRateLabel", "banRateLabel"):
                    button, value = getattr(header, column), getattr(row, column)
                    header._ListTitleBar__setSelected(button)
                    self.app.processEvents()
                    self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())
                    self.assertEqual(button.width(), value.width())
                    self.assertLessEqual(abs(button.mapTo(page, QPoint()).x() - value.mapTo(page, QPoint()).x()), 1)

    def test_french_build_and_trend_labels_fit(self):
        self.enterContext(self.translated("fr_FR"))
        ranked = parse(load("opgg_build_ranked_adc.json"), "ADC")
        arena = parseArena(load("opgg_build_arena.json"))
        for card, data in ((cards.TrendsCard(), ranked["trends"]), (cards.DuoPartnersCard(), arena["synergies"]),
                           (cards.SkillsCard(), ranked["championSkills"])):
            with self.subTest(card=type(card).__name__):
                self.addCleanup(card.deleteLater)
                with patch.object(cards, "drawText", wraps=cards.drawText) as draw:
                    card.setData(data)
                    card.resize(603, card.height())
                    card.grab()
                self.assertTrue(draw.called)
                for call in draw.call_args_list:
                    _, rect, label, font, *_ = call.args
                    self.assertLessEqual(QFontMetrics(font).horizontalAdvance(label), rect.width() + 1, label)
