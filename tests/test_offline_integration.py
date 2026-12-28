"""The main window's handlers driving the real Career page while no League client is
connected: the places where app/view/main_window.py, the Career page, its search bar, the
star button and the saved players list meet.

MainWindow is never built: its real handlers run on a plain object whose Career page and
search bar are the real widgets. OP.GG and the static data are the fakes of
tests/test_career_opgg.py (OpggPageCase), the client raises on any data request, and no
request is made.
"""
import asyncio
import os
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.common.signals import signalBus
from app.components import career_widgets
from app.lol import connector as connector_module
from app.lol import opgg_source, opscore, rank_history, saved_players, static_source, tools
from app.lol.connector import connector as REAL_CONNECTOR
from app.lol.static_source import StaticDataError
from app.view import career_interface, search_interface
from app.view import main_window as mw
from tests.test_career_opgg import ACCOUNT, FIRST_HINT, OpggPageCase
from tests.test_opgg_source import (NAME, PLAYER, REGION, SOLO, TAG, offlineConnector,
                                    playerTexts)
from tests.test_search_offline import bounded, run, until
from tests.test_static_source import fixtureManager

MW = mw.MainWindow
CLIENT_PUUID = 'aaaa-bbbb-cccc-dddd-eeee'
OTHER = "opgg:na:Player Two#TEST"
# the player signed in to the client that starts
SUMMONER = {'gameName': 'Player One', 'tagLine': 'TEST', 'puuid': 'me-puuid', 'profileIconId': 7}


class Window:
    """MainWindow's real handlers on an object that holds only what they read. Its Career
    page and search bar are the real ones"""
    _MainWindow__lockInterface = MW._MainWindow__lockInterface
    _MainWindow__unlockInterface = MW._MainWindow__unlockInterface
    _MainWindow__offlinePlayerId = MW._MainWindow__offlinePlayerId
    _MainWindow__showOfflineBar = MW._MainWindow__showOfflineBar
    lock = MW._MainWindow__lockInterface
    openPlayer = MW._MainWindow__switchToCareerInterface.__wrapped__
    openGame = MW._MainWindow__onGameInfoBarClicked.__wrapped__
    startClientSession = MW._MainWindow__startClientSession
    signIn = MW._MainWindow__changeCareerToCurrentSummoner
    _MainWindow__cancelAccountLookup = MW._MainWindow__cancelAccountLookup

    def __init__(self, page):
        self.isClientProcessRunning = False
        self._offlineOpenSeq = 0
        self._accountLookup = None
        self._gameStatusSeq = 0
        self.careerInterface = page
        self.searchInterface = page.searchBar
        self.savedPlayersInterface = mock.Mock()
        self.automationInterface = mock.Mock()
        self.clientToolsInterface = mock.Mock()
        self.gameSettingsInterface = mock.Mock()
        self.startInterface = mock.Mock()
        self.backgroundUpdater = mock.Mock()
        self.opggWindow = mock.Mock()
        # the page the window shows; the Career page is not the first one
        self.current = self.startInterface

    def tr(self, text):
        return text

    def checkAndSwitchTo(self, interface):
        """the real one makes the page the visible one, which sends it a show event"""
        if interface is not self.current:
            self.current = interface
            QApplication.sendEvent(interface, QShowEvent())


async def turns(count=50):
    """lets tasks that were started on the side run to their end (the fakes answer at once)"""
    for _ in range(count):
        await asyncio.sleep(0)


class IntegrationCase(OpggPageCase):

    def setUp(self):
        super().setUp()
        for name in ('_data', '_dataPath'):
            self.patch(saved_players, name, None)
        self.patch(saved_players, 'connector', self.connector)
        self.patch(rank_history, 'history', mock.Mock(return_value=[]))
        for item in (cfg.searchHistory, cfg.opggLookupRegion):
            self.addCleanup(cfg.set, item, cfg.get(item))
        self.windowBars = self.patch(mw, 'InfoBar', mock.Mock())
        self.window = Window(self.page)

    def profileRequests(self):
        """the names OP.GG was asked a profile for, in order"""
        return [arguments['game_name'] for arguments in
                self.opgg.arguments(opgg_source.PROFILE_TOOL)]


class LockTest(IntegrationCase):

    def test_the_lock_shows_the_offline_home_of_the_real_page_and_asks_nothing(self):
        self.account.return_value = dict(ACCOUNT)
        page = self.page

        # as in MainWindow.__init__: no event loop runs yet, so nothing may start a task
        self.window.lock()

        self.assertHint(FIRST_HINT, retry=False)
        self.assertIsNone(page.puuid)
        self.assertEqual(self.opgg.calls, [])
        self.ensureLoaded.assert_not_called()
        self.assertNoClientRequest()
        self.assertNoBar()
        bar = page.searchBar
        self.assertFalse(bar.clientConnected)
        self.assertTrue(bar.isEnabled())
        self.assertFalse(bar.regionBox.isHidden())
        self.assertEqual(bar.regionBox.currentText(), REGION.upper())

    def test_the_first_look_at_the_page_after_the_lock_loads_the_remembered_account(self):
        self.account.return_value = dict(ACCOUNT)
        window, page = self.window, self.page
        window.lock()

        async def go():
            window.checkAndSwitchTo(page)
            await turns()
            await self.settle()

        run(go())
        self.assertPagePainted()
        self.assertEqual(page.puuid, PLAYER)
        self.assertEqual(self.profileRequests(), [NAME])
        self.assertNoClientRequest()


class OpenPlayerTest(IntegrationCase):

    def open(self, puuid):
        async def go():
            await self.window.openPlayer(puuid)
            await turns()
            await self.settle()

        run(go())

    def test_an_opgg_id_with_no_client_is_loaded_by_the_real_page(self):
        window, page = self.window, self.page
        window.lock()

        self.open(PLAYER)

        self.assertIs(window.current, page)
        self.ensureLoaded.assert_awaited_once_with()
        self.assertEqual(sorted(self.opgg.tools()),
                         sorted([opgg_source.PROFILE_TOOL, opgg_source.MATCHES_TOOL]))
        self.assertPagePainted()
        self.assertTrue(page.isOpggPage())
        self.assertEqual(page.puuid, PLAYER)
        self.assertEqual(len(self.rows()), 2)
        self.assertNoClientRequest()
        self.assertNoStoreWritten()
        self.assertNoBar()
        self.assertEqual(self.windowBars.method_calls, [])

    def test_a_player_opened_from_another_page_is_not_replaced_by_the_remembered_account(self):
        # the page switch of the request is the first look at the Career page since the lock
        self.account.return_value = dict(ACCOUNT)
        self.opgg.add(REGION, "Player Two", TAG, *playerTexts("Player Two", "fixturePuuidOther"))
        window, page = self.window, self.page
        window.lock()

        self.open(OTHER)

        self.assertEqual(page.puuid, OTHER)
        self.assertPagePainted("Player Two")
        self.assertEqual(self.profileRequests(), ["Player Two"])

        # the look was used up: a later one loads nothing either
        asked = len(self.opgg.calls)

        async def again():
            QApplication.sendEvent(page, QShowEvent())
            await turns()

        run(again())
        self.assertEqual(len(self.opgg.calls), asked)
        self.assertEqual(page.puuid, OTHER)

    def test_a_game_bar_of_another_page_opens_its_player_not_the_remembered_account(self):
        self.account.return_value = dict(ACCOUNT)
        self.opgg.add(REGION, "Player Two", TAG, *playerTexts("Player Two", "fixturePuuidOther"))
        window, page = self.window, self.page
        window.lock()

        async def go():
            await window.openGame(OTHER, "Player Two", SOLO)
            await turns()
            await self.settle()

        run(go())
        self.assertEqual(page.puuid, OTHER)
        self.assertEqual(self.profileRequests(), ["Player Two"])
        self.assertNoClientRequest()

    def test_a_search_with_no_client_opens_the_player_on_the_real_page(self):
        window, page = self.window, self.page
        window.lock()
        asked = []
        signalBus.toCareerInterface.connect(asked.append)
        self.addCleanup(signalBus.toCareerInterface.disconnect, asked.append)
        bar = page.searchBar
        bar.regionBox.setCurrentText(REGION.upper())
        # typed in another spelling than the profile's own
        bar.searchLineEdit.setText("player one#test")

        async def go():
            window.checkAndSwitchTo(page)
            await search_interface.SearchInterface.onSearchButtonClicked.__wrapped__(bar)
            for puuid in asked:
                await window.openPlayer(puuid)
            await turns()
            await self.settle()

        run(go())
        self.assertEqual(asked, [PLAYER])
        self.assertEqual(page.puuid, PLAYER)
        self.assertPagePainted()
        self.assertEqual(opgg_source.lastLookupRegion(), REGION)
        self.assertNoClientRequest()
        self.assertEqual(self.windowBars.method_calls, [])
        # the search asked for the profile once; the page used that answer
        self.assertEqual(self.opgg.tools().count(opgg_source.PROFILE_TOOL), 1)

    def test_a_saved_player_with_no_client_opens_linked_and_the_star_acts_on_the_entry(self):
        saved_players.add(CLIENT_PUUID, "player one#test", 7, region=REGION)
        window, page = self.window, self.page
        window.lock()

        self.open(CLIENT_PUUID)

        self.assertEqual(self.windowBars.method_calls, [])
        self.assertEqual(page.puuid, PLAYER)
        self.assertPagePainted()
        self.assertEqual(opgg_source.clientPuuidOf(PLAYER), CLIENT_PUUID)
        star = page.saveButton
        self.assertEqual((star.puuid, star.isEnabled(), star.needsClient),
                         (CLIENT_PUUID, True, False))
        self.assertEqual(star.toolTip(), "Remove from saved players")
        self.assertEqual(page.tierGraphCard.puuid, CLIENT_PUUID)
        # painting the page changed nothing of the saved entry
        self.assertEqual(saved_players.find(CLIENT_PUUID)['name'], "player one#test")

        star.click()
        self.assertFalse(saved_players.isSaved(CLIENT_PUUID))
        self.assertEqual(star.toolTip(), "Save player")
        star.click()
        # saved again with the page's name and the page's region
        entry = saved_players.find(CLIENT_PUUID)
        self.assertEqual((entry['name'], entry['region']), ("Player One#TEST", REGION))
        self.assertEqual([entry['puuid'] for entry in saved_players.entries()], [CLIENT_PUUID])
        self.assertNoClientRequest()


class ClientStartTest(IntegrationCase):
    """a client that starts takes the Career page: nothing is loaded from OP.GG for it"""

    def setUp(self):
        super().setUp()

        async def nothing(*args, **kwargs):
            return None

        async def startConnector(pid):
            # connector.start() has loaded the client's own data when it returns
            self.connector.hasClientData = True
            return True

        window = self.window
        window._MainWindow__startConnector = startConnector
        window._MainWindow__changeCareerToCurrentSummoner = nothing
        window._MainWindow__updateAvatarIconName = nothing
        window._MainWindow__syncUpdaterGameStatus = mock.Mock()
        window._MainWindow__setLolInstallFolder = mock.Mock()
        window._MainWindow__initChampionList = nothing
        window.opggWindow.initWindow = nothing
        client = types.SimpleNamespace(getInstallFolder=mock.AsyncMock(return_value='C:/LoL'),
                                       getGameStatus=mock.AsyncMock(return_value='None'))
        for name, value in (('connector', client),
                            ('opgg', types.SimpleNamespace(start=nothing)),
                            ('ChampionAlias', types.SimpleNamespace(checkAndUpdate=nothing))):
            self.patch(mw, name, value)

    def test_the_page_switch_of_a_client_start_loads_nothing_from_opgg(self):
        self.account.return_value = dict(ACCOUNT)
        window, page = self.window, self.page
        window.lock()
        seq = page._loadSeq

        async def go():
            championsInit, status, statusSeq = await window.startClientSession(77)
            await championsInit
            await turns()
            # the signed-in player's page would be loaded here; a later look at the
            # page loads nothing from OP.GG either
            QApplication.sendEvent(page, QShowEvent())
            await turns()

        run(go())
        self.assertIs(window.current, page)
        self.assertTrue(window.isClientProcessRunning)
        self.assertEqual(self.opgg.calls, [])
        self.ensureLoaded.assert_not_called()
        # the start put the page into its loading state once, and no load followed
        self.assertEqual(page._loadSeq, seq + 1)
        self.assertIsNone(page.puuid)
        self.assertTrue(page.searchBar.clientConnected)

    def signInHeld(self):
        """
        The window runs its real sign-in handler. The client's answer to the first request
        of the session, the signed-in player, waits at the returned gate; `asked` gets an
        entry when the request is made. Returns (gate, asked)
        """
        window = self.window
        gate, asked = asyncio.Event(), []

        async def currentSummoner():
            asked.append('getCurrentSummoner')
            await gate.wait()
            return dict(SUMMONER)

        mw.connector.getCurrentSummoner = currentSummoner
        mw.connector.server = 'NA1'
        window._MainWindow__changeCareerToCurrentSummoner = \
            lambda: MW._MainWindow__changeCareerToCurrentSummoner(window)
        self.patch(mw, 'signalBus', mock.Mock())
        self.patch(opgg_source, 'rememberAccount', mock.Mock())
        return gate, asked

    def recordLoads(self):
        """
        The loads of the Career page, as (keyword arguments, result). The client of these
        tests refuses every data request, so the load of a client player fails: its
        result is the text of the refusal
        """
        page, loads = self.page, []
        load = page.updateInterface

        async def recorded(**kwargs):
            try:
                result = await load(**kwargs)
            except AssertionError as refused:
                result = str(refused)
            loads.append((kwargs, result))
            return result

        page.updateInterface = recorded
        self.addCleanup(delattr, page, 'updateInterface')
        return loads

    def test_a_starting_client_shows_the_ring_and_no_hint_until_its_player_is_loaded(self):
        self.account.return_value = dict(ACCOUNT)
        window, page = self.window, self.page
        window.lock()
        self.assertHint(FIRST_HINT, retry=False)
        gate, asked = self.signInHeld()
        loads = self.recordLoads()

        async def go():
            start = asyncio.create_task(window.startClientSession(77))
            await until(lambda: asked, "the client is asked for the signed-in player")
            # the client is connected and has not answered its first request
            self.assertIs(window.current, page)
            self.assertTrue(window.isClientProcessRunning)
            self.assertTrue(page.hintPage.isHidden())
            self.assertFalse(page.progressRing.isHidden())
            self.assertTrue(page.name.isHidden())
            self.assertIsNone(page.puuid)
            self.assertEqual(loads, [])
            gate.set()
            championsInit, status, statusSeq = await bounded(start, "the client start")
            await championsInit
            await until(lambda: loads, "the load of the signed-in player ends")

        run(go())
        self.assertEqual([kwargs for kwargs, result in loads], [{'summoner': SUMMONER}])
        self.assertEqual(self.opgg.calls, [])
        self.ensureLoaded.assert_not_called()

    def test_an_opgg_page_is_gone_when_a_client_starts_also_when_its_player_fails_to_load(self):
        window, page = self.window, self.page
        window.lock()
        gate, asked = self.signInHeld()
        loads = self.recordLoads()

        async def go():
            await window.openPlayer(PLAYER)
            await turns()
            await self.settle()
            self.assertTrue(page.isOpggPage())
            self.assertPagePainted()
            requests = len(self.opgg.calls), self.ensureLoaded.await_count

            start = asyncio.create_task(window.startClientSession(77))
            await until(lambda: asked, "the client is asked for the signed-in player")
            # the OP.GG page is gone before the client answered anything
            self.assertIsNone(page.puuid)
            self.assertTrue(page.name.isHidden())
            self.assertTrue(page.sourceLabel.isHidden())
            self.assertTrue(page.hintPage.isHidden())
            self.assertFalse(page.progressRing.isHidden())
            gate.set()
            championsInit, status, statusSeq = await bounded(start, "the client start")
            await championsInit
            await until(lambda: len(loads) == 2, "the load of the signed-in player ends")

            # that load failed: the client refused its requests
            kwargs, result = loads[1]
            self.assertEqual(kwargs, {'summoner': SUMMONER})
            self.assertTrue(result.startswith("request to the client"), result)
            self.assertFalse(page.isOpggPage())
            # the Refresh button and the refresh on entering a lobby ask OP.GG nothing
            page.refreshButton.click()
            await turns()
            await bounded(page.refresh(), "the refresh on entering a lobby")
            await turns()
            return requests

        requests = run(go())
        self.assertEqual((len(self.opgg.calls), self.ensureLoaded.await_count), requests)
        self.assertEqual([kwargs for kwargs, result in loads if kwargs.get('puuid') == PLAYER],
                         [{'puuid': PLAYER}])

    def test_back_to_me_with_client_data_and_no_signed_in_player_asks_the_client(self):
        self.account.return_value = dict(ACCOUNT)
        page = self.page
        client = types.SimpleNamespace(
            hasClientData=True, getCurrentSummoner=mock.AsyncMock(return_value={'errorCode': 'x'}))
        self.patch(career_interface, 'connector', client)

        run(page._CareerInterface__changeToCurrentSummoner.__wrapped__(page))

        client.getCurrentSummoner.assert_awaited_once_with()
        self.assertEqual(self.opgg.calls, [])
        self.ensureLoaded.assert_not_called()


class DeletedCacheTest(IntegrationCase):
    """Settings "Delete cache" while an OP.GG page is shown: static_source forgets its
    manager, and the real connector, which still holds it, then serves no icon"""

    def setUp(self):
        super().setUp()
        self.download = offlineConnector(self)
        for module in (career_interface, search_interface, tools, opscore, career_widgets,
                       connector_module):
            self.patch(module, 'connector', REAL_CONNECTOR)
        # the saved copies clearCache() deletes are looked for in a folder of this test
        self.patch(static_source, 'config_dir', lambda: self.stores)

    def test_a_row_expands_after_the_saved_game_data_was_deleted(self):
        page = self.page
        self.load()
        self.assertPagePainted()

        async def loadAgain():
            # what a new download from the mirror gives
            static_source.manager = fixtureManager()

        self.ensureLoaded.side_effect = loadAgain
        static_source.clearCache()
        self.assertIsNone(static_source.manager)
        self.assertIsNotNone(REAL_CONNECTOR.manager)

        async def go():
            page.toggleMatch(SOLO)
            await page.detailTask

        run(go())

        self.assertEqual(self.detailBars.method_calls, [])
        panel = page.detailPanel
        self.assertIsNotNone(panel)
        players = [row.s for table in (panel.detailTeam1, panel.detailTeam2)
                   for row in table.rows]
        self.assertEqual(len(players), 10)
        self.assertIsNotNone(static_source.manager)
        self.assertIs(REAL_CONNECTOR.manager, static_source.manager)

    def test_a_row_of_a_page_without_game_data_closes_with_the_bar(self):
        page = self.page
        self.load()
        self.ensureLoaded.side_effect = StaticDataError('ClientConnectorError')
        static_source.clearCache()

        async def go():
            page.toggleMatch(SOLO)
            await page.detailTask

        run(go())

        self.assertEqual(self.bar(bars=self.detailBars), (
            "Get game infomation failed", "Could not load this game from OP.GG."))
        self.assertIsNone(page.detailPanel)
        self.assertEqual(self.opgg.tools().count(opgg_source.DETAIL_TOOL), 0)


if __name__ == "__main__":
    unittest.main()
