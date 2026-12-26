"""The Career page between its two sources.

- showClientLoading(): the ring while a client that just started has not loaded its first
  player. It asks nobody, takes the page shown away and lets no older load paint.
- The remembered account's page opened from OP.GG by a search gets the saved client puuid,
  as the page opened by the first show or by Back to me does.

Built on OpggPageCase (tests/test_career_opgg.py): OP.GG and the static data are fakes, a
request to the client raises, no test makes a network request.
"""
import asyncio
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QApplication

from app.lol import opgg_source, rank_history
from app.lol.static_source import StaticDataError
from tests.test_career_opgg import ACCOUNT, RETRY_HINT, OpggPageCase, run
from tests.test_opgg_source import PLAYER, REGION, TAG, playerTexts

OTHER = "opgg:na:Player Two#TEST"


class ClientLoadingTest(OpggPageCase):
    """showClientLoading(): the ring in the place of the page, nobody shown, no request"""

    def show(self):
        async def go():
            QApplication.sendEvent(self.page, QShowEvent())
            await asyncio.sleep(0.01)

        run(go())

    def assertClientLoading(self):
        page = self.page
        self.assertTrue(page.hintPage.isHidden())
        self.assertFalse(page.progressRing.isHidden())
        for widget in (page.name, page.icon, page.refreshButton, page.backToMeButton,
                       page.saveButton, page.viewSwitch, page.gameInfoArea, page.sourceLabel,
                       page.opggButton):
            self.assertTrue(widget.isHidden())
        self.assertIsNone(page.puuid)
        self.assertIsNone(page._opgg)
        self.assertIsNone(page._retryLoad)
        self.assertEqual(page.games, {})
        self.assertIsNone(page.saveButton.puuid)
        self.assertFalse(page.isOpggPage())
        self.assertFalse(page.historyReady)

    def test_it_takes_an_opgg_page_away_and_asks_nobody(self):
        self.load()
        page = self.page
        self.assertTrue(page.isOpggPage())
        tasks = [page.playStyleIconTask, *page.championIconTasks]
        asked = len(self.opgg.calls), self.connector.icons
        seq = page._loadSeq
        self.ensureLoaded.reset_mock()

        page.showClientLoading()

        self.assertClientLoading()
        self.assertEqual(page._loadSeq, seq + 1)
        self.assertEqual((len(self.opgg.calls), self.connector.icons), asked)
        self.ensureLoaded.assert_not_called()
        self.assertNoClientRequest()
        self.assertNoBar()
        # the page's own tasks of the player shown before are stopped
        for task in (page.playStyleIconTask, page.detailTask, *page.championIconTasks):
            self.assertIsNone(task)
        self.assertTrue(all(task.done() or task.cancelling() for task in tasks if task))

        # nobody is shown: a refresh has nothing to ask OP.GG for
        run(page.refresh.__wrapped__(page))
        run(page.refresh.__wrapped__(page, force=True))
        self.assertEqual(len(self.opgg.calls), asked[0])
        self.assertNoClientRequest()
        self.assertClientLoading()

    def test_it_closes_an_expanded_game(self):
        self.load()
        page = self.page

        async def go():
            page.toggleMatch(self.rows()[0].gameId)
            await page.detailTask
            self.assertIsNotNone(page.detailPanel)
            page.showClientLoading()

        run(go())
        self.assertIsNone(page.detailPanel)
        self.assertIsNone(page.detailRow)
        self.assertClientLoading()

    def test_it_replaces_the_first_hint_and_the_remembered_account_is_not_loaded(self):
        self.account.return_value = dict(ACCOUNT)
        page = self.page
        page.showOfflineHome()
        self.assertFalse(page.hintPage.isHidden())

        page.showClientLoading()

        self.assertClientLoading()
        # the page is shown for the first time: no load of the remembered account starts
        self.show()
        self.assertEqual(self.opgg.calls, [])
        self.ensureLoaded.assert_not_called()
        self.assertNoClientRequest()
        self.assertClientLoading()

    def test_it_replaces_the_retry_hint_and_keeps_nothing_to_retry(self):
        self.ensureLoaded.side_effect = StaticDataError('TimeoutError')
        self.load()
        self.assertHint(RETRY_HINT, retry=True)
        self.assertEqual(self.page._retryLoad, (PLAYER, False))

        self.page.showClientLoading()

        self.assertClientLoading()

    def test_a_load_from_opgg_that_was_running_paints_nothing(self):
        for name in ('static data', 'OP.GG', 'icons'):
            with self.subTest(held_at=name):
                self.ensureLoaded.side_effect = None
                self.opgg.gate = self.connector.iconGate = None
                held = None

                async def go():
                    nonlocal held
                    held = asyncio.Event()

                    async def waitStatic():
                        await held.wait()

                    if name == 'static data':
                        self.ensureLoaded.side_effect = waitStatic
                    elif name == 'OP.GG':
                        self.opgg.gate = held
                    else:
                        self.connector.iconGate = held
                    slow = asyncio.ensure_future(self.page.updateInterface(puuid=PLAYER))
                    await asyncio.sleep(0.01)
                    self.page.showClientLoading()
                    held.set()
                    return await slow

                self.assertIs(run(go()), False)
                self.assertClientLoading()
                self.assertNoBar()
                self.assertNoClientRequest()

    def test_a_failing_load_that_was_running_shows_no_hint_and_no_bar(self):
        async def go():
            self.opgg.failure['all'] = 500
            self.opgg.gate = asyncio.Event()
            slow = asyncio.ensure_future(self.page.updateInterface(puuid=PLAYER))
            await asyncio.sleep(0.01)
            self.page.showClientLoading()
            self.opgg.gate.set()
            return await slow

        self.assertIs(run(go()), False)
        self.assertClientLoading()
        self.assertNoBar()

    def test_a_player_can_be_opened_from_opgg_afterwards(self):
        self.page.showClientLoading()
        self.assertIs(self.load(), True)
        self.assertPagePainted()
        self.assertTrue(self.page.isOpggPage())


class RememberedAccountLinkTest(OpggPageCase):
    """the remembered account's OP.GG page has the saved client puuid, however it was opened"""

    def setUp(self):
        super().setUp()
        self.history = self.patch(rank_history, 'history', mock.Mock(return_value=[]))
        self.opgg.add(REGION, "Player Two", TAG, *playerTexts("Player Two", "fixturePuuidOther"))

    def assertLinked(self, puuid='client-puuid-one'):
        page = self.page
        self.assertEqual(page.puuid, PLAYER)
        self.assertEqual(opgg_source.clientPuuidOf(PLAYER), puuid)
        star = page.saveButton
        self.assertTrue(star.isEnabled())
        self.assertEqual((star.puuid, star.name, star.toolTip()),
                         (puuid, "Player One#TEST", "Save player"))
        self.assertEqual(page.tierGraphCard.puuid, puuid)
        self.assertFalse(page.tierGraphCard.isHidden())
        self.assertEqual({call.args[0] for call in self.history.call_args_list}, {puuid})
        self.assertNoClientRequest()
        self.assertNoStoreWritten()

    def assertNotLinked(self, playerId):
        page = self.page
        self.assertEqual(page.puuid, playerId)
        self.assertIsNone(opgg_source.clientPuuidOf(playerId))
        self.assertFalse(page.saveButton.isEnabled())
        self.assertIsNone(page.saveButton.puuid)
        self.assertIsNone(page.tierGraphCard.puuid)
        self.assertTrue(page.tierGraphCard.isHidden())
        self.history.assert_not_called()

    def test_a_search_for_the_remembered_account_links_its_client_puuid(self):
        self.account.return_value = dict(ACCOUNT)
        self.assertIsNone(opgg_source.clientPuuidOf(PLAYER))
        self.load()
        self.assertLinked()
        # the page is the account's own: Back to me has nowhere to go
        self.assertFalse(self.page.backToMeButton.isEnabled())

    def test_the_account_is_found_under_another_spelling(self):
        # the search text and the saved account differ in case from OP.GG's own spelling
        self.account.return_value = dict(ACCOUNT, gameName="PLAYER ONE", tagLine="Test")
        self.load("opgg:na:player one#test")
        self.assertLinked()

    def test_another_player_gets_no_client_puuid(self):
        self.account.return_value = dict(ACCOUNT)
        self.load(OTHER)
        self.assertNotLinked(OTHER)
        self.assertTrue(self.page.backToMeButton.isEnabled())

    def test_the_same_name_on_another_server_gets_no_client_puuid(self):
        self.account.return_value = dict(ACCOUNT, region='euw')
        self.load()
        self.assertNotLinked(PLAYER)

    def test_without_a_remembered_account_nothing_is_linked(self):
        self.load()
        self.assertNotLinked(PLAYER)

    def test_a_link_made_before_stays(self):
        self.account.return_value = dict(ACCOUNT)
        opgg_source.linkClientPuuid(PLAYER, 'client-puuid-of-the-session')
        self.load()
        self.assertLinked('client-puuid-of-the-session')

    def test_the_link_holds_after_another_player_was_opened(self):
        self.account.return_value = dict(ACCOUNT)
        self.load()
        self.history.reset_mock()
        self.load(OTHER)
        self.assertNotLinked(OTHER)
        self.load()
        self.assertLinked()


if __name__ == "__main__":
    unittest.main()
