"""The search bar with no League client: the region box and the OP.GG lookup.

A new search bar is in the connected state (tests/test_search_opens_career.py). These
tests put it in the offline state with setClientConnected(False); OP.GG is a fake and no
request is made."""
import asyncio
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.common.signals import signalBus
from app.components.search_line_edit import MyCompleterMenu
from app.lol import opgg_source
from app.view import search_interface as si

# what OP.GG answers for a lookup typed in another case
PROFILE = {'game_name': 'Player One', 'tagline': 'TEST', 'puuid': 'opgg-puuid-1'}
ACCOUNT = {'gameName': 'Player One', 'tagLine': 'TEST', 'region': 'euw', 'puuid': 'client-puuid-1'}
search = si.SearchInterface.onSearchButtonClicked.__wrapped__


def run(coro, seconds=10):
    """runs a test's coroutine to its end; the test fails when that takes more than `seconds`"""
    return asyncio.run(bounded(coro, "the test's coroutine", seconds))


async def bounded(awaitable, what, seconds=2):
    """the result of `awaitable`; the test fails when it has not ended after `seconds`"""
    task = asyncio.ensure_future(awaitable)
    _, waiting = await asyncio.wait({task}, timeout=seconds)
    if waiting:
        task.cancel()
        raise AssertionError(f"{what} did not end within {seconds} s")
    return task.result()


async def until(condition, what, turns=200):
    """lets the event loop run until `condition()` holds; the test fails when it does not
    hold after `turns` turns of the loop"""
    for _ in range(turns):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError(f"{what}: not after {turns} turns of the event loop")


async def turns(count=20):
    """lets tasks that were started on the side run to their end (the fakes answer at once)"""
    for _ in range(count):
        await asyncio.sleep(0)


class OfflineSearchTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        for item, value in ((cfg.searchHistory, ""), (cfg.opggAccount, {}),
                            (cfg.opggLookupRegion, "")):
            self.addCleanup(cfg.set, item, cfg.get(item))
            cfg.set(item, value)

        self.page = si.SearchInterface()
        self.addCleanup(self.destroy)
        self.opened = []
        signalBus.toCareerInterface.connect(self.opened.append)
        self.addCleanup(signalBus.toCareerInterface.disconnect, self.opened.append)

        self.fetch = mock.AsyncMock(return_value=PROFILE)
        self.byName = mock.AsyncMock()
        self.byPuuid = mock.AsyncMock()
        self.warning = mock.Mock()
        self.error = mock.Mock()
        for target, name, value in ((si.opgg_source, 'fetchProfile', self.fetch),
                                    (si.connector, 'getSummonerByName', self.byName),
                                    (si.connector, 'getSummonerByPuuid', self.byPuuid),
                                    (si.InfoBar, 'warning', self.warning),
                                    (si.InfoBar, 'error', self.error)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def destroy(self):
        self.page.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def offline(self, region='NA'):
        self.page.setClientConnected(False)
        if region:
            self.page.regionBox.setCurrentText(region)

    def search(self, text):
        self.page.searchLineEdit.setText(text)
        run(search(self.page))

    def bar(self, show):
        """(title, content) of the one bar `show` was asked for"""
        show.assert_called_once()
        kwargs = show.call_args.kwargs
        self.assertIs(kwargs['parent'], self.page.window())
        return kwargs['title'], kwargs['content']

    def assertNothingHappened(self):
        self.assertEqual(self.opened, [])
        self.assertEqual(cfg.get(cfg.searchHistory), '')
        self.assertIsNone(opgg_source.lastLookupRegion())
        self.byName.assert_not_called()
        self.byPuuid.assert_not_called()

    # ---- the two states

    def test_new_search_bar_is_connected_and_hides_the_region_box(self):
        self.assertTrue(self.page.clientConnected)
        self.assertTrue(self.page.regionBox.isHidden())
        self.assertEqual(self.page.searchLineEdit.placeholderText(), "Please input summoner name")
        self.byName.return_value = {'puuid': 'p-1'}
        self.search('Player One#TEST')
        self.byName.assert_awaited_once_with('Player One#TEST')
        self.fetch.assert_not_called()
        self.assertEqual(self.opened, ['p-1'])

    def test_offline_state_is_enabled_with_region_box_and_placeholder(self):
        self.page.setClientConnected(False)
        self.assertFalse(self.page.clientConnected)
        self.assertTrue(self.page.isEnabled())
        box = self.page.regionBox
        self.assertFalse(box.isHidden())
        self.assertEqual(self.page.searchLineEdit.placeholderText(), "Riot ID as name#tag")
        codes = [box.itemText(i) for i in range(box.count())]
        self.assertEqual(codes, ['BR', 'EUNE', 'EUW', 'JP', 'KR', 'LAN', 'LAS', 'ME', 'NA', 'OCE',
                                 'PH', 'RU', 'SG', 'TH', 'TR', 'TW', 'VN'])
        self.assertEqual(codes, sorted(codes))
        # no remembered account and no earlier lookup: no region, the placeholder shows
        self.assertEqual(box.currentText(), '')
        self.assertEqual(box.text(), "Region")

        self.page.setClientConnected(True)
        self.assertTrue(box.isHidden())
        self.assertEqual(self.page.searchLineEdit.placeholderText(), "Please input summoner name")

    def test_region_box_starts_on_the_account_then_on_the_last_lookup(self):
        cfg.set(cfg.opggLookupRegion, 'kr')
        self.page.setClientConnected(False)
        self.assertEqual(self.page.regionBox.currentText(), 'KR')

        self.page.setClientConnected(True)
        cfg.set(cfg.opggAccount, ACCOUNT)
        self.page.setClientConnected(False)
        self.assertEqual(self.page.regionBox.currentText(), 'EUW')

        self.page.setClientConnected(True)
        cfg.set(cfg.opggAccount, {})
        cfg.set(cfg.opggLookupRegion, '')
        self.page.setClientConnected(False)
        self.assertEqual(self.page.regionBox.currentText(), '')

    def test_text_and_region_change_only_when_the_state_changes_to_offline(self):
        edit = self.page.searchLineEdit
        edit.setText('typed')
        self.page.setClientConnected(True)       # already connected
        self.assertEqual(edit.text(), 'typed')
        self.page.setClientConnected(False)      # the client ended
        self.assertEqual(edit.text(), '')

        edit.setText('Player One#TEST')
        self.page.regionBox.setCurrentText('JP')
        self.page.setClientConnected(False)      # a second lock, e.g. a failed client start
        self.assertEqual(edit.text(), 'Player One#TEST')
        self.assertEqual(self.page.regionBox.currentText(), 'JP')
        self.page.setClientConnected(True)       # a client connected
        self.assertEqual(edit.text(), 'Player One#TEST')

    # ---- the four bars

    def test_search_without_a_tag_asks_for_the_tag(self):
        self.offline()
        for text in ('Player One', 'Player One#', '#TEST', ' # '):
            with self.subTest(text=text):
                self.warning.reset_mock()
                self.search(text)
                self.assertEqual(self.bar(self.warning), (
                    "Tag needed", "Type the Riot ID as name#tag, for example Name#NA1."))
        self.fetch.assert_not_called()
        self.error.assert_not_called()
        self.assertNothingHappened()

    def test_search_without_a_region_asks_for_the_region(self):
        self.offline(region=None)
        self.search('Player One#TEST')
        self.assertEqual(self.bar(self.warning), (
            "Region needed", "Choose the player's region in the box next to the search field."))
        self.fetch.assert_not_called()
        self.error.assert_not_called()
        self.assertNothingHappened()

    def test_unknown_player_names_the_riot_id_and_the_region(self):
        self.offline('EUNE')
        self.fetch.side_effect = opgg_source.PlayerNotFound()
        self.search('Nobody#TEST')
        self.fetch.assert_awaited_once_with('eune', 'Nobody', 'TEST')
        self.assertEqual(self.bar(self.error), (
            "Summoner not found",
            "OP.GG has no Nobody#TEST in EUNE. Check the name, the tag and the region."))
        self.warning.assert_not_called()
        self.assertNothingHappened()

    def test_a_riot_id_that_holds_a_placeholder_is_shown_as_typed(self):
        self.offline()
        self.fetch.side_effect = opgg_source.PlayerNotFound()
        self.search('%2 %1#TEST')
        self.assertEqual(self.bar(self.error)[1],
                         "OP.GG has no %2 %1#TEST in NA. Check the name, the tag and the region.")

    def test_any_other_failure_says_the_request_failed(self):
        self.offline()
        self.fetch.side_effect = opgg_source.OpggError('TimeoutError')
        self.search('Player One#TEST')
        self.assertEqual(self.bar(self.error), (
            "OP.GG request failed", "Check the network connection and try again."))
        self.warning.assert_not_called()
        self.assertNothingHappened()

    # ---- success

    def test_found_player_opens_the_id_built_from_the_profile(self):
        self.offline()
        self.search('  player one # test ')
        self.fetch.assert_awaited_once_with('na', 'player one', 'test')
        # the id carries OP.GG's own spelling, the history the typed text
        self.assertEqual(self.opened, ['opgg:na:Player One#TEST'])
        self.assertEqual(self.opened, [opgg_source.playerId('na', 'Player One', 'TEST')])
        self.assertEqual(cfg.get(cfg.searchHistory), 'player one # test')
        self.assertEqual(opgg_source.lastLookupRegion(), 'na')
        self.warning.assert_not_called()
        self.error.assert_not_called()
        self.byName.assert_not_called()
        self.byPuuid.assert_not_called()

    def test_a_puuid_typed_offline_is_not_sent_to_the_client(self):
        self.offline()
        self.search('aaaa-bbbb-cccc-dddd-eeee')
        self.assertEqual(self.bar(self.warning)[0], "Tag needed")
        self.assertNothingHappened()

    def test_history_entry_chosen_offline_is_looked_up_in_the_region_box_region(self):
        async def main():
            cfg.set(cfg.searchHistory, 'Player One#TEST')
            self.offline('KR')
            menu = MyCompleterMenu(self.page.searchLineEdit)
            # what a click on the entry runs: it fills the field and presses search
            menu._MyCompleterMenu__onItemSelected('Player One#TEST')
            await until(lambda: self.opened, "the search of the history entry")

        run(main())
        self.fetch.assert_awaited_once_with('kr', 'Player One', 'TEST')
        self.assertEqual(self.opened, ['opgg:kr:Player One#TEST'])

    # ---- only the newest search counts

    def pendingThenNewer(self, older):
        """a first search still waits when a second one is answered; then the first is
        answered with `older` (a profile, or an exception to raise)"""
        async def main():
            first = asyncio.Future()
            asked = []

            async def lookup(region, gameName, tagLine):
                asked.append(gameName)
                return await first if gameName == 'first' else PROFILE
            self.fetch.side_effect = lookup
            self.page.searchLineEdit.setText('first#TEST')
            pending = asyncio.create_task(search(self.page))
            await until(lambda: asked, "the first search asks OP.GG")
            self.page.searchLineEdit.setText('second#TEST')
            await bounded(search(self.page), "the second search")
            self.error.reset_mock()
            if isinstance(older, Exception):
                first.set_exception(older)
            else:
                first.set_result(older)
            await bounded(pending, "the first search")

        self.offline()
        run(main())
        self.assertEqual(self.opened, ['opgg:na:Player One#TEST'])
        self.assertEqual(cfg.get(cfg.searchHistory), 'second#TEST')
        self.error.assert_not_called()
        self.warning.assert_not_called()

    def test_older_search_that_answers_later_is_dropped(self):
        self.pendingThenNewer({'game_name': 'Old', 'tagline': 'TEST', 'puuid': 'x'})

    def test_older_search_that_fails_later_shows_no_bar(self):
        for failure in (opgg_source.PlayerNotFound(), opgg_source.OpggError('TimeoutError')):
            with self.subTest(failure=type(failure).__name__):
                self.opened.clear()
                cfg.set(cfg.searchHistory, '')
                self.page.setClientConnected(True)
                self.pendingThenNewer(failure)

    def test_a_search_that_only_shows_a_bar_also_makes_the_older_one_stale(self):
        async def main():
            first = asyncio.Future()
            asked = []

            async def lookup(*args):
                asked.append(args)
                return await first
            self.fetch.side_effect = lookup
            self.page.searchLineEdit.setText('first#TEST')
            pending = asyncio.create_task(search(self.page))
            await until(lambda: asked, "the first search asks OP.GG")
            self.page.searchLineEdit.setText('no tag')
            await bounded(search(self.page), "the search without a tag")
            first.set_result(PROFILE)
            await bounded(pending, "the first search")

        self.offline()
        run(main())
        self.assertEqual(self.bar(self.warning)[0], "Tag needed")
        self.assertEqual(self.opened, [])

    def pendingThenOpenRequest(self, request):
        """a search waits for OP.GG while `request()` asks for a player somewhere else in
        the app; then the search is answered. Returns the fake lookup's calls"""
        asked = []

        async def main():
            waiting = asyncio.Future()

            async def lookup(*args):
                asked.append(args)
                return await waiting
            self.fetch.side_effect = lookup
            self.byName.side_effect = lookup
            self.page.searchLineEdit.setText('Player One#TEST')
            pending = asyncio.create_task(search(self.page))
            await until(lambda: asked, "the search asks for the player")
            request()
            waiting.set_result(dict(PROFILE, puuid='p-1'))
            await bounded(pending, "the search")

        run(main())
        self.error.assert_not_called()
        self.warning.assert_not_called()
        return asked

    def test_a_player_asked_for_elsewhere_makes_a_waiting_offline_search_stale(self):
        requests = {
            'a row or a name': lambda: signalBus.toCareerInterface.emit('row-puuid'),
            'a game of the game info page': lambda: signalBus.gameInfoBarClicked.emit(
                'row-puuid', 'Row Player#NA1', '4242')}
        for name, request in requests.items():
            with self.subTest(request=name):
                self.opened.clear()
                self.page.setClientConnected(True)
                self.offline()
                self.pendingThenOpenRequest(request)
                # the answer of the search opened nothing and left no trace
                self.assertEqual([puuid for puuid in self.opened if puuid != 'row-puuid'], [])
                self.assertEqual(cfg.get(cfg.searchHistory), '')
                self.assertIsNone(opgg_source.lastLookupRegion())

    def test_with_a_client_a_player_asked_for_elsewhere_leaves_the_search_as_it_was(self):
        self.pendingThenOpenRequest(lambda: signalBus.toCareerInterface.emit('row-puuid'))
        self.assertEqual(self.opened, ['row-puuid', 'p-1'])
        self.assertEqual(cfg.get(cfg.searchHistory), 'Player One#TEST')
        self.fetch.assert_not_called()

    # ---- one Enter press with the history dropdown open

    def pressEnter(self, text, region='NA', connected=False, failure=None):
        """One Enter press in the field that holds `text`, with the history dropdown open.
        The dropdown has the keyboard: it passes the key to the field and clicks the search
        button, so the search handler is called twice for the one press. The lookup
        raises `failure` when one is given"""
        async def answer(*args):
            await asyncio.sleep(0)     # a request waits for its answer
            if failure is not None:
                raise failure
            return {'puuid': 'p-1'} if connected else PROFILE
        self.fetch.side_effect = answer
        self.byName.side_effect = answer
        cfg.set(cfg.searchHistory, 'Old One#NA1')
        if not connected:
            self.offline(region)

        async def main():
            page = self.page
            page.resize(600, 40)
            page.show()
            edit = page.searchLineEdit
            edit.setFocus()
            edit._showCompleterMenu()      # what focusing or typing in the field does
            menu = edit._completerMenu
            await turns(5)
            edit.setText(text)
            self.assertTrue(menu.isVisible(), "the history dropdown is not open")
            QApplication.sendEvent(menu, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
            await turns()

        run(main())

    def test_one_enter_press_without_a_tag_shows_one_bar(self):
        self.pressEnter('Player One')
        self.assertEqual(self.bar(self.warning)[0], "Tag needed")
        self.fetch.assert_not_called()
        self.assertEqual(self.opened, [])

    def test_one_enter_press_without_a_region_shows_one_bar(self):
        self.pressEnter('Player One#TEST', region=None)
        self.assertEqual(self.bar(self.warning)[0], "Region needed")
        self.fetch.assert_not_called()
        self.assertEqual(self.opened, [])

    def test_one_enter_press_asks_opgg_once_and_opens_the_player(self):
        self.pressEnter('Player One#TEST')
        self.fetch.assert_awaited_once_with('na', 'Player One', 'TEST')
        self.assertEqual(self.opened, ['opgg:na:Player One#TEST'])
        self.warning.assert_not_called()
        self.error.assert_not_called()

    def test_one_enter_press_that_finds_nobody_shows_one_bar(self):
        self.pressEnter('Nobody#TEST', failure=opgg_source.PlayerNotFound())
        self.assertEqual(self.bar(self.error)[0], "Summoner not found")
        self.assertEqual(self.fetch.await_count, 1)
        self.assertEqual(self.opened, [])

    def test_one_enter_press_with_a_client_opens_the_player_once(self):
        self.pressEnter('Player One#TEST', connected=True)
        self.assertEqual(self.opened, ['p-1'])
        self.fetch.assert_not_called()
        self.warning.assert_not_called()
        self.error.assert_not_called()

    def pendingThenState(self, startConnected, newState, answer):
        """a search waits for its answer while setClientConnected(newState) is called"""
        async def main():
            waiting = asyncio.Future()
            asked = []

            async def lookup(*args):
                asked.append(args)
                return await waiting
            self.fetch.side_effect = lookup
            self.byName.side_effect = lookup
            self.page.searchLineEdit.setText('Player One#TEST')
            pending = asyncio.create_task(search(self.page))
            await until(lambda: asked, "the search asks for the player")
            self.page.setClientConnected(newState)
            if isinstance(answer, Exception):
                waiting.set_exception(answer)
            else:
                waiting.set_result(answer)
            await bounded(pending, "the search")

        if not startConnected:
            self.offline()
        run(main())
        self.assertEqual(self.opened, [])
        self.assertEqual(cfg.get(cfg.searchHistory), '')
        self.error.assert_not_called()
        self.warning.assert_not_called()

    def test_pending_offline_search_is_dropped_when_a_client_connects(self):
        self.pendingThenState(False, True, PROFILE)
        self.assertIsNone(opgg_source.lastLookupRegion())

    def test_pending_offline_failure_is_silent_when_a_client_connects(self):
        self.pendingThenState(False, True, opgg_source.PlayerNotFound())

    def test_pending_offline_search_is_dropped_by_a_second_lock(self):
        self.pendingThenState(False, False, PROFILE)

    def test_pending_client_search_is_dropped_when_the_client_ends(self):
        self.pendingThenState(True, False, {'puuid': 'p-1'})
        self.fetch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
