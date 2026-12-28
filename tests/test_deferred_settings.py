import asyncio
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.common.signals import signalBus
from app.view.automation_interface import AutomationInterface
from app.view.client_tools_interface import ClientToolsInterface
from app.view.setting_interface import SettingInterface


class DeferredSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def openPage(self, view):
        page = view()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        page.resize(1024, 720)
        page.show()
        self.app.processEvents()
        return page

    def expand(self, card):
        self.assertFalse(card.editorBuilt)
        height = card.height()
        card.card.expandButton.click()
        self.app.processEvents()
        card.expandAni.setCurrentTime(card.expandAni.duration())
        self.app.processEvents()
        self.assertTrue(card.editorBuilt)
        self.assertGreater(card.height(), height)
        controls = list(card.widgets)
        self.assertTrue(controls)
        self.assertTrue(all(w.isVisible() for w in controls))
        card.setExpand(False)
        card.setExpand(True)
        self.assertEqual(card.widgets, controls)

    def test_general_history_and_appearance(self):
        page = self.openPage(SettingInterface)
        self.assertFalse(hasattr(page, "themeCard"))
        self.expand(page.apiConcurrencyCount)
        self.assertFalse(hasattr(page, "careerGamesCount"))
        applied = QSignalSpy(page.apiConcurrencyCount.applied)
        page.apiConcurrencyCount.pushButton.click()
        self.assertEqual(applied.count(), 1)
        page.tabs.setCurrentItem("appearance")
        self.app.processEvents()
        self.assertFalse(page.generalGroup.isVisible())
        self.assertTrue(page.personalizationGroup.isVisible())
        self.expand(page.themeColorCard)
        self.expand(page.gameTabColorSettingCard)
        self.expand(page.deathNumberColorSettingCard)
        page.tabs.setCurrentItem("history")
        self.app.processEvents()
        self.assertEqual(page.careerGroup.y(), 0)  # as high as the first section
        self.assertEqual(page.gameInfoGroup.y() - page.careerGroup.geometry().bottom() - 1, 24)
        self.expand(page.careerGamesCount)
        changed = QSignalSpy(page.careerGamesApplied)
        page.careerGamesCount.pushButton.click()
        self.assertEqual(changed.count(), 1)
        page.tabs.setCurrentItem("general")
        self.assertTrue(page.apiConcurrencyCount.isExpand)

    def test_update_before_first_visit(self):
        page = self.openPage(SettingInterface)
        signalBus.updateProgressChanged.emit(dict(state="downloading", version="1.5.0",
                                                   cur=25, total=100, kind="full"))
        signalBus.updateProgressChanged.emit({"state": "idle"})
        signalBus.checkUpdateFinished.emit()
        self.assertFalse(hasattr(page, "manualCheckUpdateCard"))
        page.tabs.setCurrentItem("update")
        self.app.processEvents()
        self.assertEqual(page.updateProgressBar.value(), 250)
        self.assertFalse(page.manualCheckUpdateCard.button.isEnabled())
        self.expand(page.httpProxyCard)
        self.assertEqual(page.httpProxyCard.lineEdit.text(), cfg.get(cfg.proxyAddr))

    def test_editors_reuse_controls(self):
        for view, names in (
            (AutomationInterface, ("autoAcceptMatchingCard", "autoAcceptSwapingCard", "aramTeamSideCard",
                                   "autoMatchmakingCard", "autoReplyCard")),
            (ClientToolsInterface, ("onlineStatusCard", "profileBackgroundCard", "profileTierCard",
                                    "onlineAvailabilityCard", "createPracticeLobbyCard", "spectateCard")),
        ):
            page = self.openPage(view)
            for name in names:
                with self.subTest(name=name):
                    self.expand(getattr(page, name))

    def test_champions_available_before_or_after_first_expansion(self):
        page = self.openPage(AutomationInterface)
        champions = {1: ["A", "app/resource/images/champion-0.png"]}
        for card in (page.autoSelectChampionCard, page.autoBanChampionsCard):
            item = card.defaultChampionsConfigItem
            self.addCleanup(cfg.set, item, cfg.get(item))
            cfg.set(item, [1])
            if card is page.autoSelectChampionCard:
                asyncio.run(card.initChampionList(champions))
            self.expand(card)
            asyncio.run(card.initChampionList(champions))
            self.assertEqual(card.defaultChampions.iconLayout.count(), 1)
            self.assertTrue(card.topSelectButton.isEnabled())

    def test_the_champion_list_reaches_the_client_tools_before_and_after_the_first_visit(self):
        champions = {1: ["A", "app/resource/images/champion-0.png"]}
        page = ClientToolsInterface()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        asyncio.run(page.initChampionList(champions))
        self.assertFalse(page.groups)
        page.show()
        self.assertIs(page.profileBackgroundCard.champions, champions)
        other = {2: ["B", "app/resource/images/champion-0.png"]}
        asyncio.run(page.initChampionList(other))
        self.assertIs(page.profileBackgroundCard.champions, other)
