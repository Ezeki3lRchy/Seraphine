import asyncio
import unittest
from unittest.mock import AsyncMock

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from app.common.config import cfg
from app.lol.client_actions import ActionResult, Choice, Friend, FriendList, Reward, RewardList
from app.view.client_actions_dialogs import ClientActionsCard, FriendsDialog, RewardsDialog
from app.view.client_tools_interface import ClientToolsInterface


class ClientActionsDialogsTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def opened(self, dialog):
        dialog.open()
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(dialog.reject)
        return dialog

    async def await_confirmation(self, action, dialog):
        job = action()
        for _ in range(8):
            if dialog._approval is not None:
                break
            await asyncio.sleep(0)
        self.assertIsNotNone(dialog._approval)
        return job, dialog._approval

    async def test_friend_checkboxes_and_filters_only_remove_the_confirmed_names(self):
        apple = Friend('a', 'pa', 'Apple#NA1', 'Friends', 10000)
        bear = Friend('b', 'pb', 'Bear#NA1', 'Friends')
        crow = Friend('c', 'pc', 'Crow#NA1', 'Duo')
        actions = AsyncMock()
        actions.friends.return_value = FriendList((apple, bear, crow), 4)
        actions.remove_friends.return_value = (ActionResult(crow.name, 'failed'),)
        dialog = self.opened(FriendsDialog(actions))
        await dialog.refresh()
        self.assertFalse(dialog.action_button.isEnabled())
        self.assertEqual(dialog.friends.topLevelItemCount(), 3)
        dialog.recent.setChecked(True)
        self.assertEqual(dialog.friends.topLevelItemCount(), 1)
        row = dialog.friends.topLevelItem(0)
        dialog.friends.setCurrentItem(row)
        self.app.sendEvent(dialog.friends, QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier))
        self.assertTrue(dialog.action_button.isEnabled())
        dialog.recent.setChecked(False)
        dialog.search.setText('duo')
        self.assertEqual(dialog.friends.topLevelItemCount(), 1)
        self.assertFalse(dialog.action_button.isEnabled())
        row = dialog.friends.topLevelItem(0)
        self.assertEqual(row.text(0), crow.name)
        row.setCheckState(0, Qt.Checked)

        job, confirmation = await self.await_confirmation(dialog.remove, dialog)
        self.assertIn('1', dialog.action_button.text())
        self.assertEqual(confirmation.findChild(QPlainTextEdit).toPlainText(), crow.name)
        actions.remove_friends.assert_not_awaited()
        confirmation.reject()
        await job
        actions.remove_friends.assert_not_awaited()
        job, confirmation = await self.await_confirmation(dialog.remove, dialog)
        confirmation.accept()
        await job
        self.assertEqual(actions.remove_friends.await_args.args[0], (crow,))
        self.assertIn('Could not complete', dialog.results.toPlainText())
        self.assertFalse(dialog.action_button.isEnabled())

    async def test_reward_requires_choice_and_independent_confirmation(self):
        reward = Reward('mission', 'mission-1', 'Win one match', (Choice('one', 'A'), Choice('two', 'B')), 1, 1)
        actions = AsyncMock()
        actions.rewards.return_value = RewardList((reward,), False)
        actions.claim.return_value = ActionResult(reward.name, 'ok')
        dialog = self.opened(RewardsDialog(actions))
        await dialog.refresh()
        dialog.offers.setCurrentRow(0)
        self.assertFalse(dialog.action_button.isEnabled())
        dialog.choices.item(0).setCheckState(Qt.Checked)
        dialog.choices.item(1).setCheckState(Qt.Checked)
        self.assertFalse(dialog.action_button.isEnabled())
        dialog.choices.item(0).setCheckState(Qt.Unchecked)
        self.assertTrue(dialog.action_button.isEnabled())
        job, confirmation = await self.await_confirmation(dialog.claim, dialog)
        self.assertEqual(confirmation.findChild(QPlainTextEdit).toPlainText(), 'B')
        actions.claim.assert_not_awaited()
        confirmation.accept()
        await job
        actions.claim.assert_awaited_once_with(reward, ('two',), keep_going=dialog._keep_going)
        self.assertIn('Accepted by the client', dialog.results.toPlainText())

    async def test_privacy_toggle_rejects_an_uncommitted_friend_removal(self):
        previous = cfg.get(cfg.streamPrivacy)
        cfg.set(cfg.streamPrivacy, False, save=False)
        self.addCleanup(cfg.set, cfg.streamPrivacy, previous, save=False)
        friend = Friend('a', 'p-a', 'Name#NA1', 'Group')
        actions = AsyncMock()
        actions.friends.return_value = FriendList((friend,), 0)
        page = ClientToolsInterface()
        page.build()
        self.addCleanup(page.deleteLater)
        self.assertIsInstance(page.rewardsCard, ClientActionsCard)
        card = page.friendsCard
        dialog = self.opened(FriendsDialog(actions, page))
        card.dialog = dialog
        await dialog.refresh()
        dialog.friends.topLevelItem(0).setCheckState(0, Qt.Checked)
        job, confirmation = await self.await_confirmation(dialog.remove, dialog)
        cfg.set(cfg.streamPrivacy, True, save=False)
        await job
        self.assertFalse(card.button.isEnabled())
        self.assertIn('Streamer privacy', card.button.toolTip())
        self.assertFalse(confirmation.isVisible())
        self.assertFalse(dialog.isVisible())
        actions.remove_friends.assert_not_awaited()
        self.assertTrue(page.rewardsCard.button.isEnabled())

    async def test_close_cancels_in_progress_read(self):
        actions = AsyncMock()
        started = asyncio.Event()

        async def load(**_):
            started.set()
            await asyncio.Future()

        actions.friends.side_effect = load
        dialog = self.opened(FriendsDialog(actions))
        read = dialog.refresh()
        await started.wait()
        self.assertTrue(dialog.close_button.isEnabled())
        dialog.reject()
        with self.assertRaises(asyncio.CancelledError):
            await read
        self.assertFalse(dialog.isVisible())
