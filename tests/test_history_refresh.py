"""Career regressions using the real connector and scripted LCU / SGP HTTP responses."""
import asyncio
import os
import unittest
from collections import Counter, OrderedDict
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.components.history_filters import Flyout
from app.lol.connector import JsonManager, connector
from app.lol.history_filter import HistoryFilter, matchesHistory
from app.view.career_interface import CareerInterface, CareerGameRow
from tests.test_career_details import PUUID, Response, fullGame, listGame

DETAIL = '/lol-match-history/v1/games/1000'
SEASON = f'/match-history-query/v1/products/lol/player/{PUUID}/SUMMARY'
SUMMARY = '/match-history-query/v1/products/lol/HN10_1000/SUMMARY'
ICON = '/lol-game-data/assets/v1/champion-icons/99005.png'


def detail(game):
    data = fullGame(game['gameId'], game['queueId'])
    for entry in data['participantIdentities']:
        entry['player'].update(summonerId=entry['participantId'], profileIcon=1)
    for player in data['participants']:
        player['stats']['teamEarlySurrendered'] = False
    return data


def summary(game, position):
    data = detail(game)
    players = [dict(p['stats'], championId=p['championId'], teamId=p['teamId'],
                    participantId=p['participantId'], puuid=i['player']['puuid'],
                    riotIdGameName=i['player']['gameName'], riotIdTagline='T',
                    teamPosition=position if p['participantId'] == 1 else '')
               for p, i in zip(data['participants'], data['participantIdentities'])]
    return {'json': dict(game, participants=players)}


class HistorySession:
    def __init__(self):
        self.games = [listGame(0)]
        self.details = {}
        self.calls = Counter()
        self.season = []
        self.failedDetails = 0
        self.retryGate = asyncio.Event()
        self.retryGate.set()
        self.seasonGate = asyncio.Event()
        self.seasonGate.set()
        self.iconTimeout = False

    async def get(self, path, params=None, **kwargs):
        self.calls[path] += 1
        if path.startswith('/lol-summoner/'):
            return Response(200, dict(puuid=PUUID, gameName='Me', tagLine='T', profileIconId=1,
                                      summonerLevel=30, xpSinceLastLevel=0, xpUntilNextLevel=1, privacy='PUBLIC'))
        if path.startswith('/lol-ranked/'):
            return Response(200, {})
        if path.endswith('/matches'):
            return Response(200, {'games': {'gameCount': len(self.games), 'games': self.games}})
        if path.startswith('/lol-match-history/v1/games/'):
            if self.calls[path] <= self.failedDetails:
                return Response(503, {'errorCode': 'SERVICE_UNAVAILABLE'})
            if self.calls[path] > 1:
                await self.retryGate.wait()
            game = next(g for g in self.games if path.endswith('/' + str(g['gameId'])))
            data = self.details.get(game['gameId']) or detail(game)
            if self.iconTimeout:
                data['participants'][4]['championId'] = 99005
            return Response(200, data)
        if path == SEASON:
            await self.seasonGate.wait()
            return Response(200, {'games': self.season if params['startIndex'] == 0 else []})
        if path == SUMMARY:
            data = summary(self.games[0], 'TOP')
            if self.iconTimeout:
                data['json']['participants'][4]['championId'] = 99005
            return Response(200, data)
        if path == ICON and self.iconTimeout:
            raise asyncio.TimeoutError()
        return Response(404, {'errorCode': 'NOT_FOUND'})


class HistoryRefreshTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.http = HistorySession()
        queues = [dict(id=q, name='Draft', mapId=11) for q in (420, 430)]
        spells = [dict(id=s, iconPath=f'/spell/{s}') for s in (4, 14)]
        manager = JsonManager([], spells + [{}] * 3, [], queues, [dict(id=2, name='Olaf')], {}, {}, [])
        self.enterContext(mock.patch.multiple(
            connector, create=True, lcuSess=self.http, sgpSess=self.http, inTencent=True,
            sgpToken='test', server='HN10', manager=manager, gameDetails=OrderedDict(),
            _pendingGameDetails={}, gameSummaries=OrderedDict(), _pendingGameSummaries={},
            _summarySemaphore=asyncio.Semaphore(8),
            semaphore=asyncio.Semaphore(5), iconSemaphore=asyncio.Semaphore(5),
            stateSemaphore=asyncio.Semaphore(1)))
        self.page = CareerInterface()
        self.filters = self.page.historyFilters
        self.addCleanup(self.page.deleteLater)

    def rows(self):
        layout = self.page.gameInfoLayout
        return [row.gameId for i in range(layout.count())
                if isinstance(row := layout.itemAt(i).widget(), CareerGameRow)]

    def openPicker(self, picker):
        picker.click()
        popup, = [p for p in picker.findChildren(Flyout) if p.isVisible()]
        return popup

    def selectFirst(self, picker):
        popup = self.openPicker(picker)
        popup.view.items.item(0).setCheckState(Qt.Checked)
        popup.close()

    async def load(self):
        await self.page.updateInterface(puuid=PUUID)
        await self.page.detailsTask

    async def test_played_with_keeps_newest_riot_id_after_clear(self):
        self.http.games.append(listGame(1))
        self.http.season = [summary(game, 'TOP') for game in self.http.games]
        for game, name in zip(self.http.games, ('Newest', 'Older')):
            data = detail(game)
            data['participantIdentities'][1]['player'].update(gameName=name, tagLine=name[:3])
            self.http.details[game['gameId']] = data
        await self.load()
        await self.page.seasonTask

        popup = self.openPicker(self.filters.players)
        item = popup.view._itemsByKey['p2']
        before = item.text()
        item.setCheckState(Qt.Checked)
        self.filters.reset.click()
        popup = self.openPicker(self.filters.players)
        self.addCleanup(popup.close)
        self.assertEqual((before, popup.view._itemsByKey['p2'].text()), ('Newest#New', 'Newest#New'))

    async def test_http_retry_restores_roster_and_active_filter(self):
        self.http.failedDetails = 1
        self.http.seasonGate.clear()  # Keep the season's LCU kill participation fetch out of this retry.
        self.http.retryGate.clear()
        await self.load()
        self.selectFirst(self.filters.champions)
        self.assertEqual(self.rows(), [])
        self.http.retryGate.set()
        await self.page.teammatesTask
        self.assertEqual(self.http.calls[DETAIL], 2)
        self.assertEqual(len(self.page.recentTeammatesInfo['summoners']), 4)
        self.assertIn('p2', self.filters.players.options)
        self.assertEqual(self.rows(), [1000])
        self.assertTrue(matchesHistory(self.page.games['games'][0], HistoryFilter(summonerPuuids={'p2'}), 0))
        self.http.seasonGate.set()
        await self.page.seasonTask

    async def test_season_response_recovers_roster_while_retry_pending(self):
        self.http.failedDetails = 1
        self.http.retryGate.clear()
        self.http.seasonGate.clear()
        self.http.season = [summary(self.http.games[0], 'TOP')]
        await self.load()
        self.selectFirst(self.filters.champions)
        self.assertFalse(self.rows())
        self.http.seasonGate.set()
        await self.page.seasonTask
        self.assertEqual(self.http.calls[SEASON], 2)
        self.assertIn('p2', self.filters.players.options)
        self.assertEqual(self.rows(), [1000])
        self.http.retryGate.set()
        await self.page.teammatesTask

    async def test_icon_timeout_keeps_player_and_champion_ids(self):
        self.http.games = [listGame(0, 420)]
        self.http.iconTimeout = True
        await self.load()
        self.assertEqual(self.http.calls[ICON], 5)
        self.assertEqual(self.http.calls[SUMMARY], 1)
        self.assertEqual(self.http.calls[DETAIL], 1)
        game = self.page.games['games'][0]
        self.assertEqual(len(self.filters.players.options), 10)
        self.assertTrue(matchesHistory(game, HistoryFilter(summonerPuuids={'p5', 'p10'},
                                                          championIds={99005, 10}), 0))
        row = self.page.gameInfoLayout.itemAt(0).widget()
        self.assertTrue(row.playerIcons[id(game['participants'][4])].isNull())

    async def test_refresh_never_offers_rows_outside_retained_position(self):
        self.http.games.append(dict(listGame(1), gameCreation=self.http.games[0]['gameCreation']))
        self.http.season = [summary(g, pos) for g, pos in zip(self.http.games, ('TOP', 'JUNGLE'))]
        await self.load()
        await self.page.seasonTask
        self.selectFirst(self.filters.positions)
        self.assertEqual(self.rows(), [1000])
        self.http.seasonGate.clear()
        await self.page.refresh.__wrapped__(self.page)
        self.assertEqual(self.rows(), [1000])
        self.assertFalse(self.filters.positions.isHidden())
        self.http.seasonGate.set()
        await self.page.detailsTask
        await self.page.seasonTask
        self.assertEqual(self.rows(), [1000])

    async def test_disconnect_invalidates_open_player_picker(self):
        await self.load()
        picker = self.filters.players
        popup = self.openPicker(picker)
        self.page._CareerInterface__onLolClientEnded()
        self.assertFalse(popup.isVisible())
        popup.view.items.item(1).setCheckState(Qt.Checked)
        self.assertFalse(picker.selected)

    async def test_loading_invalidates_position_picker_before_refresh(self):
        self.http.season = [summary(self.http.games[0], 'TOP')]
        await self.load()
        await self.page.seasonTask
        popup = self.openPicker(self.filters.positions)
        self.page.setLoadingPageEnabled(True)
        self.assertFalse(popup.isVisible())
        popup.view.items.item(0).setCheckState(Qt.Checked)
        self.assertFalse(self.filters.positions.selected)

    async def test_loading_invalidates_result_and_time_menus(self):
        await self.load()
        for combo in (self.filters.result, self.filters.timeRange):
            with self.subTest(combo=combo.currentText()):
                self.page.setLoadingPageEnabled(False)
                combo._showComboMenu()
                menu = combo.dropMenu
                self.assertTrue(menu.isVisible())
                self.page.setLoadingPageEnabled(True)
                self.assertFalse(menu.isVisible())
                menu.view.itemClicked.emit(menu.view.item(1))
                self.assertEqual(combo.currentData(), 'all')
