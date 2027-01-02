"""The main window with no League client: lock and unlock, which player a request opens,
the remembered account, and the sequences around a client that is absent or ends.

MainWindow is never built: its real handlers run on a plain object with stand-in pages.
OP.GG and the mirror are fakes, and no request is made."""
import asyncio
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.common.signals import signalBus
from app.lol import opgg_source, static_source
from app.lol import saved_players as sp
from app.view import main_window as mw
from app.view import saved_players_interface as spi
from app.view import search_interface as si
from tests.test_search_offline import bounded, run, turns, until

MW = mw.MainWindow
BOT = '00000000-0000-0000-0000-000000000000'
CLIENT_PUUID = 'aaaa-bbbb-cccc-dddd-eeee'
ACCOUNT = {'gameName': 'Player One', 'tagLine': 'TEST', 'region': 'na', 'puuid': 'me-puuid'}
SUMMONER = {'gameName': 'Player One', 'tagLine': 'TEST', 'puuid': 'me-puuid', 'profileIconId': 7}
CLIENT_NEEDED = "LoL client not connected"


def profile(gameName, tagLine):
    return {'game_name': gameName, 'tagline': tagLine, 'puuid': f'opgg-puuid-{gameName}'}


class CareerPage:
    """stand-in for the Career page: records what the main window asks of it"""

    def __init__(self):
        self.puuid = None
        self.calls = []
        self.w = mock.Mock()
        self.historyFilters = mock.Mock()
        self.toggleMatch = mock.Mock()
        self.setLoginSummonerPuuid = mock.Mock()
        self.historyReady = True
        self.detailPanel = None

    def showOverview(self):
        self.calls.append('showOverview')

    def showOfflineHome(self):
        self.calls.append('showOfflineHome')
        self.puuid = None

    def setLoadingPageEnabled(self, enable):
        self.calls.append(('setLoadingPageEnabled', enable))

    async def updateInterface(self, puuid=None, summoner=None):
        self.calls.append(('updateInterface', puuid, summoner))
        self.puuid = puuid if summoner is None else summoner['puuid']
        return True

    def loads(self):
        return [call[1:] for call in self.calls if call[0] == 'updateInterface']


class Window:
    """MainWindow's real handlers on an object that holds only what they read"""
    _MainWindow__lockInterface = MW._MainWindow__lockInterface
    _MainWindow__unlockInterface = MW._MainWindow__unlockInterface
    _MainWindow__offlinePlayerId = MW._MainWindow__offlinePlayerId
    _MainWindow__showOfflineBar = MW._MainWindow__showOfflineBar
    lock = MW._MainWindow__lockInterface
    unlock = MW._MainWindow__unlockInterface
    openPlayer = MW._MainWindow__switchToCareerInterface.__wrapped__
    openGame = MW._MainWindow__onGameInfoBarClicked.__wrapped__
    signIn = MW._MainWindow__changeCareerToCurrentSummoner
    _MainWindow__rememberAccountByPlatformId = MW._MainWindow__rememberAccountByPlatformId
    _MainWindow__cancelAccountLookup = MW._MainWindow__cancelAccountLookup
    PLATFORM_ID_TRIES = MW.PLATFORM_ID_TRIES
    PLATFORM_ID_RETRY_DELAY = MW.PLATFORM_ID_RETRY_DELAY
    clientEnded = MW._MainWindow__onLolClientEnded.__wrapped__
    closed = MW.closeEvent.__wrapped__
    canInvite = MW._MainWindow__canInvite

    def __init__(self, searchBar=None, savedPage=None):
        self.closing = mock.Mock()
        self.isClientProcessRunning = False
        self._gameEntry = mw._GameEntry()
        self._offlineOpenSeq = 0
        self._accountLookup = None
        self.currentSummoner = None
        self.careerInterface = CareerPage()
        self.searchInterface = searchBar or mock.Mock()
        self.savedPlayersInterface = savedPage or mock.Mock()
        self.automationInterface = mock.Mock()
        self.clientToolsInterface = mock.Mock()
        self.gameSettingsInterface = mock.Mock()
        self.startInterface = mock.Mock()
        self.checkAndSwitchTo = mock.Mock()

    def tr(self, text):
        return text


class RoutingCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.mkdtemp(prefix='seraphine-offline-routing-')
        for name, value in (('storePath', os.path.join(folder, 'saved_players.json')),
                            ('_data', None), ('_dataPath', None)):
            self.patch(sp, name, value)
        for item, value in ((cfg.searchHistory, ""), (cfg.opggAccount, {}),
                            (cfg.opggLookupRegion, "")):
            self.addCleanup(cfg.set, item, cfg.get(item))
            cfg.set(item, value)
        p = mock.patch.dict(opgg_source._links, clear=True)
        p.start()
        self.addCleanup(p.stop)

        # the one OP.GG request these handlers may make, and the mirror, which they never use
        self.fetch = self.patch(opgg_source, 'fetchProfile', mock.AsyncMock())
        self.mirror = self.patch(static_source, 'ensureLoaded', mock.AsyncMock())
        self.bars = self.patch(mw, 'InfoBar', mock.Mock())
        self.window = Window()
        self.page = self.window.careerInterface

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value

    def open(self, puuid):
        run(bounded(self.window.openPlayer(puuid), "the request to open the player"))

    def bar(self, show):
        """(title, content) of the one bar `show` was asked for"""
        show.assert_called_once()
        kwargs = show.call_args.kwargs
        self.assertIs(kwargs['parent'], self.window)
        return kwargs['title'], kwargs['content']

    def assertNothingOpened(self):
        self.assertEqual(self.page.calls, [])
        self.window.checkAndSwitchTo.assert_not_called()
        self.assertEqual(opgg_source._links, {})

    def assertOpened(self, playerId):
        self.window.checkAndSwitchTo.assert_called_once_with(self.page)
        self.assertEqual(self.page.calls, ['showOverview', ('updateInterface', playerId, None)])


class LockTest(RoutingCase):

    def test_lock_and_unlock_tell_every_page_and_start_nothing(self):
        window = self.window
        window.lock()
        window.searchInterface.setClientConnected.assert_called_once_with(False)
        window.searchInterface.setEnabled.assert_not_called()
        window.automationInterface.setClientConnected.assert_called_once_with(False)
        window.clientToolsInterface.setClientConnected.assert_called_once_with(False)
        window.savedPlayersInterface.setClientConnected.assert_called_once_with(False)
        self.assertEqual(self.page.calls, ['showOfflineHome'])

        window.unlock()
        window.searchInterface.setClientConnected.assert_called_with(True)
        window.searchInterface.setEnabled.assert_not_called()
        window.automationInterface.setClientConnected.assert_called_with(True)
        window.clientToolsInterface.setClientConnected.assert_called_with(True)
        window.savedPlayersInterface.setClientConnected.assert_called_with(True)
        # the offline home is shown by the lock only
        self.assertEqual(self.page.calls, ['showOfflineHome'])
        self.fetch.assert_not_called()
        self.mirror.assert_not_called()

    def test_lock_and_unlock_switch_the_real_search_bar(self):
        bar = si.SearchInterface()
        self.addCleanup(QApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(bar.deleteLater)
        window = Window(searchBar=bar)
        self.assertTrue(bar.clientConnected)
        window.lock()
        self.assertFalse(bar.clientConnected)
        self.assertTrue(bar.isEnabled())
        self.assertFalse(bar.regionBox.isHidden())
        window.unlock()
        self.assertTrue(bar.clientConnected)
        self.assertTrue(bar.isEnabled())
        self.assertTrue(bar.regionBox.isHidden())
        self.fetch.assert_not_called()
        self.mirror.assert_not_called()

    def test_invitation_needs_a_client_not_an_enabled_search_bar(self):
        window = self.window
        window._gameStatus = 'Lobby'
        window.isGaming = window.updateBoxOpen = window.manualCheckBusy = False
        window._applyingUpdate = False
        window._updateProgressBar = window._updateReadyBar = window.periodicCheckThread = None
        window.checkUpdateThread, window.checkNoticeThread = mock.Mock(), mock.Mock()
        window.checkUpdateThread.isRunning.return_value = False
        window.checkNoticeThread.isRunning.return_value = False
        window.backgroundUpdater = mock.Mock()
        window.backgroundUpdater.isBusy.return_value = False
        window.findChildren = lambda kind: []
        # with no client the search bar is enabled, so its state says nothing
        window.searchInterface.isEnabled.return_value = True
        self.assertFalse(window.canInvite())
        window.isClientProcessRunning = True
        self.assertTrue(window.canInvite())
        window.searchInterface.isEnabled.assert_not_called()


class OpenPlayerTest(RoutingCase):
    """an OP.GG page only with no client, a client puuid only with a client
    or through its saved entry"""

    def test_bot_is_never_opened(self):
        for connected in (True, False):
            self.window.isClientProcessRunning = connected
            self.open(BOT)
        self.assertNothingOpened()
        self.bars.warning.assert_not_called()

    def test_client_puuid_with_a_client_opens_from_the_client(self):
        self.window.isClientProcessRunning = True
        sp.add(CLIENT_PUUID, 'Alpha#NA1', 1, region='na')
        self.open(CLIENT_PUUID)
        self.assertOpened(CLIENT_PUUID)
        self.page.w.close.assert_called_once_with()
        self.fetch.assert_not_called()
        self.assertEqual(self.bars.mock_calls, [])
        self.assertEqual(opgg_source._links, {})

    def test_opgg_id_with_a_client_is_ignored(self):
        self.window.isClientProcessRunning = True
        for text in ('opgg:na:Player One#TEST', 'opgg:broken'):
            self.open(text)
        self.assertNothingOpened()
        self.assertEqual(self.bars.mock_calls, [])

    def test_opgg_id_with_no_client_is_opened_unchanged(self):
        self.open('opgg:na:Player One#TEST')
        self.assertOpened('opgg:na:Player One#TEST')
        self.fetch.assert_not_called()
        self.assertEqual(self.bars.mock_calls, [])

    def test_text_with_the_prefix_that_is_no_player_id_is_ignored(self):
        self.open('opgg:broken')
        self.assertNothingOpened()
        self.assertEqual(self.bars.mock_calls, [])

    def test_client_puuid_with_no_client_and_no_saved_entry_shows_the_bar(self):
        cfg.set(cfg.opggAccount, ACCOUNT)
        self.open(CLIENT_PUUID)
        self.assertEqual(self.bar(self.bars.warning),
                         (CLIENT_NEEDED, "Start the LoL client to open this player."))
        self.assertNothingOpened()
        self.fetch.assert_not_called()


class SavedPlayerTest(RoutingCase):
    """a saved client puuid opened with no client"""

    SAVED_BAR = (CLIENT_NEEDED, "Start the LoL client to open a saved player's career.")

    def test_name_without_a_tag_shows_the_bar(self):
        cfg.set(cfg.opggAccount, ACCOUNT)
        sp.add(CLIENT_PUUID, 'Alpha', 1, region='na')
        self.open(CLIENT_PUUID)
        self.assertEqual(self.bar(self.bars.warning), self.SAVED_BAR)
        self.assertNothingOpened()
        self.fetch.assert_not_called()

    def test_entry_of_a_server_opgg_does_not_cover_shows_the_bar(self):
        # the remembered account's region is not used for an entry marked ''
        cfg.set(cfg.opggAccount, ACCOUNT)
        sp.add(CLIENT_PUUID, 'Alpha#NA1', 1, region='')
        self.open(CLIENT_PUUID)
        self.assertEqual(self.bar(self.bars.warning), self.SAVED_BAR)
        self.assertNothingOpened()
        self.fetch.assert_not_called()

    def test_entry_without_region_and_no_remembered_account_shows_the_bar(self):
        sp.add(CLIENT_PUUID, 'Alpha#NA1', 1)
        self.assertNotIn('region', sp.find(CLIENT_PUUID))
        # the region box's last region is never used for a saved row
        cfg.set(cfg.opggLookupRegion, 'kr')
        self.open(CLIENT_PUUID)
        self.assertEqual(self.bar(self.bars.warning), self.SAVED_BAR)
        self.assertNothingOpened()
        self.fetch.assert_not_called()

    def test_entry_region_is_asked_and_the_profile_names_the_page(self):
        cfg.set(cfg.opggAccount, ACCOUNT)
        cfg.set(cfg.opggLookupRegion, 'kr')
        sp.add(CLIENT_PUUID, 'alpha#na1', 1, region='euw')
        self.fetch.return_value = profile('Alpha', 'NA1')
        self.open(CLIENT_PUUID)
        self.fetch.assert_awaited_once_with('euw', 'alpha', 'na1')
        self.assertOpened('opgg:euw:Alpha#NA1')
        self.assertEqual(opgg_source.clientPuuidOf('opgg:euw:Alpha#NA1'), CLIENT_PUUID)
        self.assertEqual(self.bars.mock_calls, [])
        # opening a row leaves the search bar's last region alone
        self.assertEqual(opgg_source.lastLookupRegion(), 'kr')
        self.assertEqual(sp.find(CLIENT_PUUID)['name'], 'alpha#na1')

    def test_entry_without_region_is_asked_in_the_account_region(self):
        cfg.set(cfg.opggAccount, ACCOUNT)
        sp.add(CLIENT_PUUID, 'Alpha#NA1', 1)
        self.fetch.return_value = profile('Alpha', 'NA1')
        self.open(CLIENT_PUUID)
        self.fetch.assert_awaited_once_with('na', 'Alpha', 'NA1')
        self.assertOpened('opgg:na:Alpha#NA1')
        self.assertEqual(opgg_source.clientPuuidOf('opgg:na:Alpha#NA1'), CLIENT_PUUID)
        self.assertNotIn('region', sp.find(CLIENT_PUUID))

    def test_unknown_player_shows_the_bar_and_links_nothing(self):
        sp.add(CLIENT_PUUID, 'Alpha#NA1', 1, region='euw')
        self.fetch.side_effect = opgg_source.PlayerNotFound()
        self.open(CLIENT_PUUID)
        self.assertEqual(self.bar(self.bars.error), (
            "Summoner not found",
            "OP.GG has no Alpha#NA1 in EUW. Start the LoL client to open this player."))
        self.bars.warning.assert_not_called()
        self.assertNothingOpened()

    def test_any_other_failure_says_the_request_failed(self):
        sp.add(CLIENT_PUUID, 'Alpha#NA1', 1, region='euw')
        self.fetch.side_effect = opgg_source.OpggError('TimeoutError')
        self.open(CLIENT_PUUID)
        self.assertEqual(self.bar(self.bars.error), (
            "OP.GG request failed", "Check the network connection and try again."))
        self.assertNothingOpened()

    def test_answer_after_a_client_connected_is_dropped(self):
        for answer in (profile('Alpha', 'NA1'), opgg_source.PlayerNotFound(),
                       opgg_source.OpggError('TimeoutError')):
            with self.subTest(answer=type(answer).__name__):
                sp.remove(CLIENT_PUUID)
                sp.add(CLIENT_PUUID, 'Alpha#NA1', 1, region='euw')
                self.window.isClientProcessRunning = False

                async def main():
                    waiting = asyncio.Future()
                    asked = []

                    async def lookup(*args):
                        asked.append(args)
                        return await waiting
                    self.fetch.side_effect = lookup
                    pending = asyncio.create_task(self.window.openPlayer(CLIENT_PUUID))
                    await until(lambda: asked, "the row asks OP.GG")
                    self.window.isClientProcessRunning = True
                    if isinstance(answer, Exception):
                        waiting.set_exception(answer)
                    else:
                        waiting.set_result(answer)
                    await bounded(pending, "the request to open the player")

                run(main())
                self.assertNothingOpened()
                self.assertEqual(self.bars.mock_calls, [])


class GameInfoBarTest(RoutingCase):
    """a game clicked on the Game Information page, whose cards stay after the client ended"""

    def click(self, puuid, gameId='1001'):
        run(bounded(self.window.openGame(puuid, 'Name', gameId),
                            "the request to open the game"))

    def test_with_a_client_the_player_and_the_game_open_from_the_client(self):
        self.window.isClientProcessRunning = True
        self.click(CLIENT_PUUID)
        self.assertOpened(CLIENT_PUUID)
        self.page.historyFilters.clear.assert_called_once_with()
        self.page.toggleMatch.assert_called_once_with('1001')
        self.fetch.assert_not_called()

    def test_with_a_client_an_opgg_id_is_ignored(self):
        self.window.isClientProcessRunning = True
        self.click('opgg:na:Player One#TEST', 'opgg:na:game')
        self.assertNothingOpened()
        self.page.toggleMatch.assert_not_called()

    def test_with_no_client_an_unsaved_player_shows_the_bar(self):
        self.click(CLIENT_PUUID)
        self.assertEqual(self.bar(self.bars.warning),
                         (CLIENT_NEEDED, "Start the LoL client to open this player."))
        self.assertNothingOpened()
        self.page.toggleMatch.assert_not_called()

    def test_with_no_client_a_saved_player_opens_without_the_client_game(self):
        sp.add(CLIENT_PUUID, 'Alpha#NA1', 1, region='na')
        self.fetch.return_value = profile('Alpha', 'NA1')
        self.click(CLIENT_PUUID)
        self.assertOpened('opgg:na:Alpha#NA1')
        self.assertEqual(opgg_source.clientPuuidOf('opgg:na:Alpha#NA1'), CLIENT_PUUID)
        # the game id is the client's: nothing on an OP.GG page can show it
        self.page.toggleMatch.assert_not_called()
        self.page.historyFilters.clear.assert_not_called()


class RememberAccountTest(RoutingCase):
    """the signed-in player is saved only on a server OP.GG covers"""

    def signIn(self, server, summoner=SUMMONER):
        connector = mock.Mock(server=server)
        connector.getCurrentSummoner = mock.AsyncMock(return_value=summoner)
        emitted = []

        async def main():
            with mock.patch.object(mw, 'connector', connector), \
                    mock.patch.object(mw, 'signalBus') as bus:
                await bounded(self.window.signIn(), "the sign-in")
                emitted.extend(bus.recordingOwnerChanged.emit.call_args_list)
            # the task the handler started for the signed-in player's page
            await asyncio.sleep(0)

        run(main())
        self.assertEqual(emitted, [mock.call(summoner)])
        # the server name came with the client's command line: the client is asked
        # nothing more, and no lookup runs on the side
        connector.getPlatformIdQuietly.assert_not_called()
        self.assertIsNone(self.window._accountLookup)

    def test_sign_in_on_an_opgg_region_saves_the_account(self):
        self.signIn('EUW1')
        self.assertEqual(opgg_source.rememberedAccount(), {
            'gameName': 'Player One', 'tagLine': 'TEST', 'region': 'euw', 'puuid': 'me-puuid'})
        # the other steps of the handler are done too
        self.assertEqual(self.window.currentSummoner, SUMMONER)
        self.page.setLoginSummonerPuuid.assert_called_once_with('me-puuid')
        self.assertEqual(self.page.loads(), [(None, SUMMONER)])
        self.fetch.assert_not_called()
        self.mirror.assert_not_called()

    def test_sign_in_on_another_server_changes_nothing_saved(self):
        cfg.set(cfg.opggAccount, ACCOUNT)
        other = dict(SUMMONER, gameName='Somebody', tagLine='CN', puuid='cn-puuid')
        for server in ('HN1', 'PBE1'):
            with self.subTest(server=server):
                self.signIn(server, other)
                self.assertEqual(opgg_source.rememberedAccount(), ACCOUNT)
        self.assertEqual(self.window.currentSummoner, other)

    def test_a_later_sign_in_replaces_the_account(self):
        self.signIn('NA1')
        self.signIn('KR', dict(SUMMONER, gameName='Second', puuid='second-puuid'))
        self.assertEqual(opgg_source.rememberedAccount(), {
            'gameName': 'Second', 'tagLine': 'TEST', 'region': 'kr', 'puuid': 'second-puuid'})


class LockfileClient:
    """
    Stand-in for the connector of a client that was found through its lockfile (macOS):
    it has no server name. The client reports `platformId` from question number `ready`
    on (None: never); as with the real connector, the first answer is kept in
    clientPlatformId and the client is not asked again
    """
    server = None
    hasClientData = True

    def __init__(self, summoner=SUMMONER, platformId=None, ready=1):
        self.summoner, self.platformId, self.ready = summoner, platformId, ready
        self.clientPlatformId = None
        self.asked = 0

    async def getCurrentSummoner(self):
        return self.summoner

    async def getPlatformIdQuietly(self):
        if self.clientPlatformId is None:
            self.asked += 1
            if self.platformId is not None and self.asked >= self.ready:
                self.clientPlatformId = self.platformId
        return self.clientPlatformId


class ShutdownReached(Exception):
    """ends the close handler of the stand-in window after the steps the test looks at"""


class LockfileClientTest(RoutingCase):
    """the signed-in account of a client that was found without a server name: the window
    asks the client for its platform id on the side. Fakes only, no client is asked"""

    def setUp(self):
        super().setUp()
        self.bus = self.patch(mw, 'signalBus', mock.Mock())
        # the waits between two questions are recorded and not waited
        self.waits = []
        sleep = asyncio.sleep

        async def noWait(seconds):
            if seconds:
                self.waits.append(seconds)
            await sleep(0)
        self.patch(asyncio, 'sleep', noWait)

    def connect(self, client):
        """the window and the saved players list see `client` as the connector"""
        for module in (mw, sp):
            p = mock.patch.object(module, 'connector', client)
            p.start()
            self.addCleanup(p.stop)
        return client

    async def signIn(self):
        """the sign-in of the connected client; returns the lookup it started"""
        await self.window.signIn()
        return self.window._accountLookup

    def test_a_late_platform_id_remembers_the_account_and_gives_the_region(self):
        client = self.connect(LockfileClient(platformId='EUW1', ready=3))

        async def main():
            lookup = await self.signIn()
            # the sign-in did not wait for the platform id: until it is known no account
            # is remembered and a saved player gets no region
            self.assertFalse(lookup.done())
            self.assertIsNone(opgg_source.rememberedAccount())
            self.assertIsNone(sp.clientRegion())
            sp.add('early-puuid', 'Early#EUW', 1)
            await bounded(lookup, "the platform id lookup")

        run(main())
        self.assertEqual((client.asked, self.waits), (3, [3, 3]))
        self.assertEqual(opgg_source.rememberedAccount(), {
            'gameName': 'Player One', 'tagLine': 'TEST', 'region': 'euw', 'puuid': 'me-puuid'})
        self.assertEqual(sp.clientRegion(), 'euw')
        sp.add('late-puuid', 'Late#EUW', 1)
        self.assertNotIn('region', sp.find('early-puuid'))
        self.assertEqual(sp.find('late-puuid')['region'], 'euw')
        # the other steps of the handler are done too
        self.assertEqual(self.window.currentSummoner, SUMMONER)
        self.bus.recordingOwnerChanged.emit.assert_called_once_with(SUMMONER)
        self.page.setLoginSummonerPuuid.assert_called_once_with('me-puuid')
        self.assertEqual(self.page.loads(), [(None, SUMMONER)])
        self.fetch.assert_not_called()

    def test_a_platform_id_opgg_does_not_cover_remembers_nothing(self):
        cfg.set(cfg.opggAccount, ACCOUNT)
        client = self.connect(LockfileClient(platformId='HN1'))

        async def main():
            await bounded(await self.signIn(), "the platform id lookup")

        run(main())
        self.assertEqual((client.asked, self.waits), (1, []))
        self.assertEqual(opgg_source.rememberedAccount(), ACCOUNT)
        # the server is known and OP.GG does not cover it
        self.assertEqual(sp.clientRegion(), '')

    def test_a_client_that_never_gives_a_platform_id_remembers_nothing(self):
        cfg.set(cfg.opggAccount, ACCOUNT)
        client = self.connect(LockfileClient())

        async def main():
            await bounded(await self.signIn(), "the platform id lookup")

        run(main())
        # ten questions, three seconds apart, and then the lookup has ended
        self.assertEqual((MW.PLATFORM_ID_TRIES, MW.PLATFORM_ID_RETRY_DELAY), (10, 3))
        self.assertEqual((client.asked, self.waits), (10, [3] * 9))
        self.assertTrue(self.window._accountLookup.done())
        self.assertEqual(opgg_source.rememberedAccount(), ACCOUNT)
        # no region is stored: a saved player keeps the one it has, a new one gets none
        self.assertIsNone(sp.clientRegion())
        sp.add('kept-puuid', 'Kept#NA1', 1, region='na')
        sp.refresh('kept-puuid', 'Kept#NA1', 2, None)
        sp.add('new-puuid', 'New#NA1', 1)
        self.assertEqual(sp.find('kept-puuid')['region'], 'na')
        self.assertNotIn('region', sp.find('new-puuid'))

    def test_the_lookup_asks_nothing_more_once_the_client_has_ended(self):
        client = self.connect(LockfileClient())
        ask = client.getPlatformIdQuietly

        async def askThenEnd():
            answer = await ask()
            if client.asked == 2:
                # what __onLolClientEnded does
                self.window.currentSummoner = None
            return answer
        client.getPlatformIdQuietly = askThenEnd

        async def main():
            await bounded(await self.signIn(), "the platform id lookup")

        run(main())
        self.assertEqual((client.asked, self.waits), (2, [3, 3]))
        self.assertIsNone(opgg_source.rememberedAccount())

    def test_the_next_sign_in_stops_the_lookup_of_the_one_before(self):
        first = LockfileClient()
        second = LockfileClient(dict(SUMMONER, gameName='Second', puuid='second-puuid'),
                                platformId='KR')

        async def main():
            answer = asyncio.Event()     # never set: the first client does not answer
            asked = []

            async def held():
                asked.append('first')
                await answer.wait()
            first.getPlatformIdQuietly = held
            with mock.patch.object(mw, 'connector', first):
                older = await self.signIn()
                await until(lambda: asked, "the first lookup asks the client")
            with mock.patch.object(mw, 'connector', second):
                newer = await self.signIn()
                # the window keeps one lookup: the older one was stopped, not left running
                self.assertTrue(older.cancelled())
                self.assertIs(self.window._accountLookup, newer)
                await bounded(newer, "the second lookup")
            self.assertEqual(asked, ['first'])

        run(main())
        self.assertEqual(opgg_source.rememberedAccount(), {
            'gameName': 'Second', 'tagLine': 'TEST', 'region': 'kr', 'puuid': 'second-puuid'})

    def test_a_changed_profile_of_the_signed_in_player_keeps_the_lookup_going(self):
        client = self.connect(LockfileClient(platformId='EUW1', ready=2))

        async def main():
            lookup = await self.signIn()
            await until(lambda: client.asked, "the lookup asks the client")
            # what __onCurrentSummonerProfileChanged does for a new icon
            self.window.currentSummoner = dict(SUMMONER, profileIconId=8)
            await bounded(lookup, "the lookup")

        run(main())
        self.assertEqual(client.asked, 2)
        self.assertEqual(opgg_source.rememberedAccount()['region'], 'euw')

    def test_the_lookup_asks_nothing_more_once_another_player_is_signed_in(self):
        client = self.connect(LockfileClient(platformId='EUW1', ready=5))

        async def main():
            lookup = await self.signIn()
            await until(lambda: client.asked, "the lookup asks the client")
            self.window.currentSummoner = dict(SUMMONER, puuid='another-puuid')
            await bounded(lookup, "the lookup")

        run(main())
        self.assertLess(client.asked, 5)
        self.assertIsNone(opgg_source.rememberedAccount())

    def test_the_shutdown_stops_the_lookup(self):
        self.connect(LockfileClient())
        window = self.window
        window.isTrayExit = True
        window._MainWindow__terminateListeners = mock.Mock()
        window._MainWindow__closeLedger = mock.AsyncMock()
        window.opggWindow = mock.Mock()
        window.goldOverlay = mock.Mock()
        window.recordings = mock.Mock(aclose=mock.AsyncMock())
        window.mediaInterface = mock.Mock(aclose=mock.AsyncMock())
        # the stand-in stops the handler after its last wait, the lookup's
        cancelLookup = window._MainWindow__cancelAccountLookup

        async def cancelThenStop():
            await cancelLookup()
            raise ShutdownReached

        async def main():
            lookup = await self.signIn()
            await until(lambda: mw.connector.asked, "the lookup asks the client")
            with mock.patch.object(mw, 'cfg', mock.Mock()), \
                    mock.patch.object(window, '_MainWindow__cancelAccountLookup', cancelThenStop), \
                    mock.patch.object(mw, 'liveClientPoller', mock.Mock(aclose=mock.AsyncMock())):
                with self.assertRaises(ShutdownReached):
                    await bounded(window.closed(mock.Mock()), "the shutdown")
            return lookup

        lookup = run(main())
        self.assertTrue(lookup.cancelled())
        self.assertIsNone(window._accountLookup)
        self.assertIsNone(opgg_source.rememberedAccount())


class SequenceTest(RoutingCase):
    """sequences around a client that is absent or ends, with the real search bar and the
    real Saved players page wired to the window's handlers through the signal bus"""

    def setUp(self):
        super().setUp()
        self.searchBar = si.SearchInterface()
        self.savedPage = None
        self.addCleanup(self.destroy)
        self.window = Window(searchBar=self.searchBar)
        self.page = self.window.careerInterface
        self.tasks = []
        signalBus.toCareerInterface.connect(self.onOpenRequest)
        self.addCleanup(signalBus.toCareerInterface.disconnect, self.onOpenRequest)

    def destroy(self):
        for widget in (self.searchBar, self.savedPage):
            if widget is not None:
                widget.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def onOpenRequest(self, puuid):
        """what the asyncSlot wiring of the real window does with toCareerInterface"""
        self.tasks.append(asyncio.ensure_future(self.window.openPlayer(puuid)))

    async def search(self, text, region=None):
        if region:
            self.searchBar.regionBox.setCurrentText(region)
        self.searchBar.searchLineEdit.setText(text)
        await bounded(si.SearchInterface.onSearchButtonClicked.__wrapped__(self.searchBar),
                      "the search")

    async def settle(self):
        while self.tasks:
            await bounded(self.tasks.pop(0), "a request to open a player")

    def test_a_start_with_no_client_then_a_search(self):
        async def main():
            # construction: MainWindow.__initInterface locks the interface
            self.window.lock()
            self.assertEqual(self.page.calls, ['showOfflineHome'])
            self.assertFalse(self.searchBar.clientConnected)
            self.fetch.assert_not_called()
            self.mirror.assert_not_called()

            self.fetch.return_value = profile('Player One', 'TEST')
            await self.search('player one#test', region='NA')
            await self.settle()

        run(main())
        self.fetch.assert_awaited_once_with('na', 'player one', 'test')
        self.window.checkAndSwitchTo.assert_called_once_with(self.page)
        self.assertEqual(self.page.calls, [
            'showOfflineHome', 'showOverview', ('updateInterface', 'opgg:na:Player One#TEST', None)])
        # the main window itself asks the mirror for nothing; the Career page does that
        self.mirror.assert_not_called()

    def test_a_search_answered_after_the_client_took_over_opens_nothing(self):
        async def main():
            self.window.lock()
            waiting = asyncio.Future()

            asked = []

            async def lookup(*args):
                asked.append(args)
                return await waiting
            self.fetch.side_effect = lookup
            pending = asyncio.create_task(self.search('player one#test', region='NA'))
            await until(lambda: asked, "the search asks OP.GG")
            # the client session starts: the flag is set long before the unlock
            self.window.isClientProcessRunning = True
            waiting.set_result(profile('Player One', 'TEST'))
            await pending
            await self.settle()

        emitted = []
        signalBus.toCareerInterface.connect(emitted.append)
        self.addCleanup(signalBus.toCareerInterface.disconnect, emitted.append)
        run(main())
        # the search bar was not unlocked yet and emitted the id; the window ignored it
        self.assertEqual(emitted, ['opgg:na:Player One#TEST'])
        self.assertEqual(self.page.calls, ['showOfflineHome'])
        self.window.checkAndSwitchTo.assert_not_called()

    def endedWindow(self):
        """the attributes the real __onLolClientEnded reads, for a connected window"""
        window = self.window
        window.isClientProcessRunning = True
        window.currentSummoner = SUMMONER
        window.isGaming = True
        window._gameStatus = 'Lobby'
        window._gameStatusSeq = window._champSelectEpoch = window._lobbyRefreshSeq = 0
        window._allyIconTasks = set()
        window.championSelection = mock.Mock()
        window._lobbyRefreshTimer = mock.Mock()
        window.clientFocus = mock.Mock()
        window.gameInfoInterface = mock.Mock()
        window.opggWindow = mock.Mock()
        window.setWindowTitle = mock.Mock()
        window._MainWindow__cancelLedgerRefresh = mock.AsyncMock()
        window._MainWindow__updateAvatarIconName = mock.AsyncMock()
        window._MainWindow__syncUpdaterGameStatus = mock.Mock()
        return window

    def test_c_the_client_ends(self):
        window = self.endedWindow()
        cfg.set(cfg.opggAccount, ACCOUNT)
        byName = self.patch(si.connector, 'getSummonerByName', mock.AsyncMock())

        async def main():
            waiting = asyncio.Future()

            asked = []

            async def lookup(*args):
                asked.append(args)
                return await waiting
            byName.side_effect = lookup
            # a client search is still waiting when the client ends
            pending = asyncio.create_task(self.search('Somebody#NA1'))
            await until(lambda: asked, "the search asks the client")

            with mock.patch.object(mw, 'connector', mock.Mock(close=mock.AsyncMock())), \
                    mock.patch.object(mw, 'liveClientPoller'), mock.patch.object(mw, 'signalBus'), \
                    mock.patch.object(mw.opgg, 'close', mock.AsyncMock()):
                await bounded(window.clientEnded(), "the end of the client session")
            waiting.set_result({'puuid': CLIENT_PUUID})
            await pending
            await self.settle()

            self.assertFalse(window.isClientProcessRunning)
            self.assertIsNone(window.currentSummoner)
            self.page.setLoginSummonerPuuid.assert_called_once_with(None)
            # the Career page ends on its offline home, and the app goes to the Start page
            self.assertEqual(self.page.calls, [('setLoadingPageEnabled', True), 'showOfflineHome'])
            window.startInterface.showLoadingPage.assert_called_once_with()
            window.checkAndSwitchTo.assert_called_once_with(window.startInterface)
            window.savedPlayersInterface.setClientConnected.assert_called_once_with(False)
            window.automationInterface.setClientConnected.assert_called_once_with(False)
            window.clientToolsInterface.setClientConnected.assert_called_once_with(False)
            # the search bar is offline, emptied, on the account's region; the late
            # answer of the client search opened nothing
            self.assertFalse(self.searchBar.clientConnected)
            self.assertEqual(self.searchBar.searchLineEdit.text(), '')
            self.assertEqual(self.searchBar.regionBox.currentText(), 'NA')
            self.assertEqual(cfg.get(cfg.searchHistory), '')
            # nothing was asked of OP.GG or the mirror
            self.fetch.assert_not_called()
            self.mirror.assert_not_called()

            # and the next search goes to OP.GG
            window.checkAndSwitchTo.reset_mock()
            self.fetch.return_value = profile('Player One', 'TEST')
            await self.search('Player One#TEST')
            await self.settle()

        run(main())
        self.assertEqual(self.page.calls[2:], [
            'showOverview', ('updateInterface', 'opgg:na:Player One#TEST', None)])
        window.checkAndSwitchTo.assert_called_once_with(self.page)

    def test_e_of_two_saved_rows_only_the_newer_request_opens(self):
        sp.add('older-puuid', 'Older#NA1', 1, region='na')
        sp.add('newer-puuid', 'Newer#NA1', 1, region='na')
        for answer in (profile('Older', 'NA1'), opgg_source.PlayerNotFound(),
                       opgg_source.OpggError('TimeoutError')):
            with self.subTest(older=type(answer).__name__):
                self.window = Window(searchBar=self.searchBar)
                self.page = self.window.careerInterface
                self.bars.reset_mock()
                opgg_source._links.clear()

                async def main():
                    older = asyncio.Future()

                    asked = []

                    async def lookup(region, gameName, tagLine):
                        asked.append(gameName)
                        return await older if gameName == 'Older' else profile('Newer', 'NA1')
                    self.fetch.side_effect = lookup
                    signalBus.toCareerInterface.emit('older-puuid')
                    await until(lambda: asked, "the older row asks OP.GG")
                    signalBus.toCareerInterface.emit('newer-puuid')
                    await bounded(self.tasks.pop(), "the newer row's request")
                    if isinstance(answer, Exception):
                        older.set_exception(answer)
                    else:
                        older.set_result(answer)
                    await self.settle()

                run(main())
                self.assertOpened('opgg:na:Newer#NA1')
                self.assertEqual(opgg_source._links, {'opgg:na:Newer#NA1': 'newer-puuid'})
                self.assertEqual(self.bars.mock_calls, [])

    def test_e_a_search_makes_a_waiting_saved_row_stale(self):
        sp.add('older-puuid', 'Older#NA1', 1, region='na')

        async def main():
            self.window.lock()
            older = asyncio.Future()

            asked = []

            async def lookup(region, gameName, tagLine):
                asked.append(gameName)
                return await older if gameName == 'Older' else profile('Player One', 'TEST')
            self.fetch.side_effect = lookup
            signalBus.toCareerInterface.emit('older-puuid')
            await until(lambda: asked, "the row asks OP.GG")
            await self.search('Player One#TEST', region='KR')
            await bounded(self.tasks.pop(), "the request to open the searched player")
            older.set_result(profile('Older', 'NA1'))
            await self.settle()

        run(main())
        self.assertEqual(self.page.loads(), [('opgg:kr:Player One#TEST', None)])
        self.assertEqual(opgg_source._links, {})

    def test_e_a_saved_row_makes_a_waiting_search_stale(self):
        sp.add('row-puuid', 'Row Player#NA1', 1, region='na')

        async def main():
            self.window.lock()
            answers = {'Searched': asyncio.Future(), 'Row Player': asyncio.Future()}
            asked = []

            async def lookup(region, gameName, tagLine):
                asked.append(gameName)
                return await answers[gameName]
            self.fetch.side_effect = lookup
            searching = asyncio.create_task(self.search('Searched#NA1', region='NA'))
            await until(lambda: asked == ['Searched'], "the search asks OP.GG")
            # the saved row is clicked while the search waits for its answer
            signalBus.toCareerInterface.emit('row-puuid')
            await until(lambda: asked == ['Searched', 'Row Player'], "the row asks OP.GG")
            # the search is answered first, the row last
            answers['Searched'].set_result(profile('Searched', 'NA1'))
            await searching
            await turns()
            answers['Row Player'].set_result(profile('Row Player', 'NA1'))
            await self.settle()

        run(main())
        # the row was the user's last request: its player is the one opened
        self.assertEqual(self.page.loads(), [('opgg:na:Row Player#NA1', None)])
        self.assertEqual(opgg_source._links, {'opgg:na:Row Player#NA1': 'row-puuid'})
        self.assertEqual(self.bars.mock_calls, [])
        # the search that was dropped left no trace
        self.assertEqual(cfg.get(cfg.searchHistory), '')
        self.assertIsNone(opgg_source.lastLookupRegion())

    def test_g_a_saved_row_clicked_with_no_client(self):
        sp.add('unsaved-region', 'Bravo#NA1', 1)
        sp.add(CLIENT_PUUID, 'Alpha#NA1', 1, region='euw')
        self.savedPage = spi.SavedPlayersInterface()
        window = self.window = Window(searchBar=self.searchBar, savedPage=self.savedPage)
        self.page = window.careerInterface
        self.fetch.return_value = profile('Alpha', 'NA1')

        async def main():
            window.lock()
            self.assertFalse(self.savedPage.clientConnected)
            rows = {row.puuid: row for row in self.savedPage.rows()}

            # no region on the entry and no remembered account: the app stays where it is
            rows['unsaved-region'].openRequested.emit('unsaved-region')
            await self.settle()
            self.assertEqual(self.bar(self.bars.warning), (
                CLIENT_NEEDED, "Start the LoL client to open a saved player's career."))
            self.assertEqual(self.page.calls, ['showOfflineHome'])
            window.checkAndSwitchTo.assert_not_called()
            self.fetch.assert_not_called()

            rows[CLIENT_PUUID].openRequested.emit(CLIENT_PUUID)
            await self.settle()

        run(main())
        self.fetch.assert_awaited_once_with('euw', 'Alpha', 'NA1')
        window.checkAndSwitchTo.assert_called_once_with(self.page)
        self.assertEqual(self.page.calls, [
            'showOfflineHome', 'showOverview', ('updateInterface', 'opgg:euw:Alpha#NA1', None)])
        self.assertEqual(opgg_source.clientPuuidOf('opgg:euw:Alpha#NA1'), CLIENT_PUUID)
        # the list is as it was: keyed by client puuids, no OP.GG id in it
        self.assertEqual([entry['puuid'] for entry in sp.entries()], [CLIENT_PUUID, 'unsaved-region'])
        self.assertIsNone(opgg_source.lastLookupRegion())


if __name__ == '__main__':
    unittest.main()
