"""Offscreen checks for post-game and chat settings on the Automation page."""
import asyncio
import os
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.view.automation_interface import AutomationInterface
from app.view.client_tools_interface import ClientToolsInterface
from app.view.main_window import MainWindow
from app.view.overlays_interface import OverlaysInterface


class AutomationSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.defaults = {
            cfg.autoHonor: False, cfg.autoPlayAgain: False,
            cfg.autoMatchmaking: False, cfg.matchmakingMinimumMembers: 1,
            cfg.matchmakingDelay: 5, cfg.matchmakingIgnoreInvitees: False,
            cfg.rematchStrategy: "never", cfg.rematchFixedDuration: 2,
            cfg.autoReply: False, cfg.autoReplyText: "",
            cfg.autoSendARAMTeamSide: False, cfg.aramVisibleToTeam: False,
        }
        for item, default in self.defaults.items():
            self.addCleanup(cfg.set, item, item.value)
            item.value = default
        self.page = AutomationInterface()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)
        self.page.resize(1000, 800)
        self.page.show()
        self.app.processEvents()

    def test_every_group_is_on_the_page_and_waits_for_the_client(self):
        page = self.page
        page.resize(1024, 460)
        self.app.processEvents()
        groups = [page.pickGroup, page.gameGroup, page.chatGroup]
        self.assertEqual(page.groups, groups)
        self.assertTrue(all(group.isVisible() for group in groups))
        for above, below in zip(groups, groups[1:]):
            self.assertGreaterEqual(below.y(), above.geometry().bottom())
        self.assertGreater(page.verticalScrollBar().maximum(), 0)
        reply = page.autoReplyCard
        page.setClientConnected(False)
        self.assertFalse(reply.isEnabled())
        page.hide()
        page.show()
        self.assertIs(reply, page.autoReplyCard)
        page.setClientConnected(True)
        self.assertTrue(reply.isEnabled())

    def test_the_client_can_come_and_go_before_the_first_visit(self):
        page = AutomationInterface()
        self.addCleanup(page.deleteLater)
        page.setClientConnected(False)
        self.assertFalse(page.groups)
        page.show()
        self.assertFalse(page.autoAcceptMatchingCard.isEnabled())

    def test_the_wheel_scrolls_the_page_and_leaves_the_values(self):
        overlays = OverlaysInterface()
        self.addCleanup(overlays.deleteLater)
        self.addCleanup(overlays.close)
        overlays.show()
        accept = self.page.autoAcceptMatchingCard
        accept.setExpand(True)
        accept.expandAni.setCurrentTime(accept.expandAni.duration())
        for page, name in ((overlays, "goldOverlayOpacityCard"), (overlays, "cooldownLedgerScaleCard"),
                           (self.page, "autoAcceptMatchingCard")):
            with self.subTest(name):
                page.resize(2000, 400)  # without fonts the letters are wide
                self.app.processEvents()
                control = getattr(page, name)
                control = control.lineEdit if control is accept else control.slider
                value, bar = control.value(), page.verticalScrollBar()
                page.ensureWidgetVisible(control)
                before = bar.value()
                QTest.wheelEvent(page.windowHandle(), QPointF(control.mapTo(page, control.rect().center())),
                                 QPoint(0, -120))
                end = time.monotonic() + 20
                while bar.value() <= before and time.monotonic() < end:  # the page glides
                    QTest.qWait(5)
                self.assertGreater(bar.value(), before)
                self.assertEqual(control.value(), value)

    def test_the_champions_reach_both_pages_before_their_first_visit(self):
        automation, tools = AutomationInterface(), ClientToolsInterface()
        self.addCleanup(automation.deleteLater)
        self.addCleanup(tools.deleteLater)
        names = {-1: "None", 1: "Annie", 103: "Ahri"}
        with mock.patch("app.view.automation_interface.connector", SimpleNamespace(
                manager=SimpleNamespace(getChampions=lambda: names),
                getChampionIcon=mock.AsyncMock(side_effect="{}.png".format))):
            asyncio.run(MainWindow._MainWindow__initChampionList(
                SimpleNamespace(automationInterface=automation, clientToolsInterface=tools)))
        champions = {1: ["Annie", "1.png"], 103: ["Ahri", "103.png"]}
        self.assertEqual(automation.autoSelectChampionCard.champions, champions)
        self.assertEqual(automation.autoBanChampionsCard.champions, champions)
        self.assertFalse(tools.groups)
        tools.build()
        self.assertEqual(tools.profileBackgroundCard.champions, champions)

    def test_defaults_and_independent_switches(self):
        for item, default in self.defaults.items():
            self.assertEqual(item.group, "Functions")
            self.assertEqual(item.defaultValue, default, item.key)
        page = self.page
        cards = [
            (page.autoHonorCard, cfg.autoHonor, page.gameGroup),
            (page.autoPlayAgainCard, cfg.autoPlayAgain, page.gameGroup),
            (page.autoMatchmakingCard, cfg.autoMatchmaking, page.gameGroup),
            (page.autoReplyCard, cfg.autoReply, page.chatGroup),
            (page.aramTeamSideCard, cfg.autoSendARAMTeamSide, page.pickGroup),
        ]
        page.setClientConnected(False)
        for card, item, group in cards:
            self.assertIs(card.parent(), group)
            self.assertFalse(card.isEnabled())
            self.assertFalse(card.switchButton.isChecked())
        page.setClientConnected(True)
        for card, item, group in cards:
            self.assertTrue(card.isEnabled())
            card.switchButton.setChecked(True)
            self.assertTrue(cfg.get(item))
            self.assertEqual([other for _, other, _ in cards if cfg.get(other)], [item])
            card.switchButton.setChecked(False)
            self.assertFalse(cfg.get(item))

    def test_aram_visibility(self):
        card = self.page.aramTeamSideCard
        card.setExpand(True)
        self.assertFalse(card.visibleSwitch.isChecked())
        card.visibleSwitch.setChecked(True)
        self.assertTrue(cfg.get(cfg.aramVisibleToTeam))
        self.assertFalse(cfg.get(cfg.autoSendARAMTeamSide))

    def test_reply_saved_on_click_or_focus_loss(self):
        card = self.page.autoReplyCard
        card.setExpand(True)
        card.expandAni.setCurrentTime(card.expandAni.duration())
        self.app.processEvents()
        bottom = card.replyText.mapTo(card.view, card.replyText.rect().bottomLeft())
        self.assertTrue(card.view.rect().contains(bottom))
        self.assertFalse(card.saveButton.isEnabled())
        card.replyText.setPlainText("Away\n稍后回复")
        self.assertEqual(cfg.get(cfg.autoReplyText), "")
        card.saveButton.click()
        self.assertEqual(cfg.get(cfg.autoReplyText), "Away\n稍后回复")
        self.assertFalse(card.saveButton.isEnabled())
        card.replyText.clear()
        self.app.sendEvent(card.replyText, QFocusEvent(QEvent.FocusOut, Qt.TabFocusReason))
        self.assertEqual(cfg.get(cfg.autoReplyText), "")

    def test_matchmaking_options(self):
        card = self.page.autoMatchmakingCard
        card.setExpand(True)
        self.assertEqual(card.minimumMembers.value(), 1)
        self.assertEqual(card.minimumMembers.maximum(), 99)
        self.assertEqual(card.delay.value(), 5)
        self.assertEqual(card.fixedDuration.value(), 2)
        self.assertFalse(card.ignoreInvitees.isChecked())
        self.assertEqual(card.strategy.currentData(), "never")
        self.assertFalse(card.fixedDuration.isEnabled())
        card.minimumMembers.setValue(5)
        card.delay.setValue(0)
        card.ignoreInvitees.setChecked(True)
        self.assertEqual(cfg.get(cfg.matchmakingMinimumMembers), 5)
        self.assertEqual(cfg.get(cfg.matchmakingDelay), 0)
        self.assertTrue(cfg.get(cfg.matchmakingIgnoreInvitees))
        card.strategy.setCurrentIndex(1)
        self.assertEqual(cfg.get(cfg.rematchStrategy), "fixed-duration")
        self.assertTrue(card.fixedDuration.isEnabled())
        card.fixedDuration.setValue(180)
        self.assertEqual(cfg.get(cfg.rematchFixedDuration), 180)
        card.strategy.setCurrentIndex(2)
        self.assertEqual(cfg.get(cfg.rematchStrategy), "estimated-duration")
        self.assertFalse(card.fixedDuration.isEnabled())
