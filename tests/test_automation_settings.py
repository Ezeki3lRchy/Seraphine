"""Offscreen checks for post-game and chat settings on Auxiliary Functions."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.view.auxiliary_interface import AuxiliaryInterface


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
        self.page = AuxiliaryInterface()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)
        self.page.resize(1000, 800)
        self.page.show()
        self.app.processEvents()

    def test_tabs_build_once_and_reset_scroll_without_losing_state(self):
        page = self.page
        self.assertFalse(hasattr(page, "autoReplyCard"))
        page.resize(1024, 460)
        page.setClientConnected(False)
        page.tabs.setCurrentItem("profile")
        self.app.processEvents()
        self.assertFalse(page.autoReplyCard.isEnabled())
        self.assertTrue(page.profileGroup.isVisible())
        self.assertFalse(page.bpGroup.isVisible())
        reply = page.autoReplyCard
        scroll = page.verticalScrollBar()
        self.assertGreater(scroll.maximum(), 0)
        scroll.setValue(scroll.maximum())
        page.tabs.setCurrentItem("client")
        self.app.processEvents()
        self.assertEqual(scroll.value(), 0)
        self.assertTrue(page.gameSettingsBackupCard.isEnabled())
        self.assertFalse(page.restartClientCard.isEnabled())
        page.tabs.setCurrentItem("profile")
        self.assertIs(reply, page.autoReplyCard)
        page.setClientConnected(True)
        self.assertTrue(reply.isEnabled())

    def test_defaults_and_independent_switches(self):
        self.page.tabs.setCurrentItem("game")
        self.page.tabs.setCurrentItem("profile")
        for item, default in self.defaults.items():
            self.assertEqual(item.group, "Functions")
            self.assertEqual(item.defaultValue, default, item.key)
        page = self.page
        cards = [
            (page.autoHonorCard, cfg.autoHonor, page.gameGroup),
            (page.autoPlayAgainCard, cfg.autoPlayAgain, page.gameGroup),
            (page.autoMatchmakingCard, cfg.autoMatchmaking, page.gameGroup),
            (page.autoReplyCard, cfg.autoReply, page.profileGroup),
            (page.aramTeamSideCard, cfg.autoSendARAMTeamSide, page.bpGroup),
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
        self.page.tabs.setCurrentItem("profile")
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
        self.page.tabs.setCurrentItem("game")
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
