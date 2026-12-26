"""Career page second stage: the match rows paint from the match list alone; the full game of
each row (badges, score, kill participation, the ten players) is fetched afterwards.

- parseSummonerData makes no full-game requests;
- attachGameScores keeps at most `limit` full-game requests waiting, in row order, and reports
  each game as it finishes (the game info page path, limit None, still starts them all);
- attachCareerDetails fills game['participants'] and calls onGame per game;
- connector.getGameDetailByGameIdQuietly fetches a finished game once per connection;
- CareerInterface shows the page before the full games arrive, refreshes each row when its
  game arrives, and starts recent teammates / laning / season only after the last one.

Only the network is replaced (fake connector methods, a fake LCU session); the parsing, the
semaphores, the cache and the widgets are the real ones.
"""
import asyncio
import os
import time
import unittest
from collections import OrderedDict
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.lol import connector as connector_module
from app.lol import rank_history, tools
from app.lol.connector import connector
from app.lol.exceptions import SummonerGamesNotFound
from app.lol.history_filter import HistoryFilter, matchesHistory
from app.view import career_interface

PUUID = "puuid-me"
ICON = "app/resource/images/champion-0.png"
NOW_MS = int(time.time() * 1000)


def stats(win, kills=5):
    return {'champLevel': 15, 'kills': kills, 'deaths': 3, 'assists': 7,
            **{f'item{i}': 0 for i in range(7)}, 'perk0': 0,
            'totalMinionsKilled': 150, 'neutralMinionsKilled': 10, 'goldEarned': 11000,
            'totalDamageDealtToChampions': 20000, 'totalDamageTaken': 15000,
            'visionScore': 20, 'largestMultiKill': 1,
            'gameEndedInEarlySurrender': False, 'win': win}


def listGame(i, queueId=430):
    """one entry of the LCU match list (only the player's own participant)"""
    return {'gameId': 1000 + i, 'gameCreation': NOW_MS - i * 3600_000, 'gameDuration': 1800,
            'queueId': queueId, 'mapId': 11, 'gameMode': 'CLASSIC', 'gameType': 'MATCHED_GAME',
            'participants': [{'participantId': 1, 'teamId': 100,
                              'championId': 1, 'spell1Id': 4, 'spell2Id': 14,
                              'stats': stats(i % 2 == 0),
                              'timeline': {'lane': 'MIDDLE', 'role': 'SOLO'}}]}


def fullGame(gameId, queueId=430):
    """LCU /lol-match-history/v1/games/{id}: ten players, PUUID is participant 1"""
    participants, identities = [], []
    for pid in range(1, 11):
        team = 100 if pid <= 5 else 200
        participants.append({'participantId': pid, 'teamId': team, 'championId': pid,
                             'stats': stats(team == 100, pid)})
        identities.append({'participantId': pid, 'player': {
            'puuid': PUUID if pid == 1 else f'p{pid}', 'gameName': f'P{pid}', 'tagLine': 'T'}})
    return {'gameId': gameId, 'queueId': queueId, 'participants': participants,
            'participantIdentities': identities}


async def icon(*args, **kwargs):
    return ICON


async def settle(turns=50):
    """let the background tasks run as far as they can without the held requests"""
    for _ in range(turns):
        await asyncio.sleep(0)


class FakeNetwork:
    """full-game requests of tools.attachGameScores; `gates[gameId]` holds one until set"""

    def __init__(self):
        self.gates = {}
        self.failing = set()
        self.started = []
        self.waiting = 0
        self.peakWaiting = 0

    async def detail(self, gameId):
        self.started.append(gameId)
        self.waiting += 1
        self.peakWaiting = max(self.peakWaiting, self.waiting)
        try:
            gate = self.gates.get(gameId)
            if gate is not None:
                await gate.wait()
            else:
                await asyncio.sleep(0)
        finally:
            self.waiting -= 1
        if gameId in self.failing:
            raise SummonerGamesNotFound()  # one of the app's BaseException subclasses
        return fullGame(gameId)


class NetworkTestCase(unittest.TestCase):

    def setUp(self):
        self.net = FakeNetwork()
        manager = SimpleNamespace(getNameMapByQueueId=lambda q: {'name': 'Draft', 'map': 'SR'},
                                  getMapNameById=lambda m: 'SR', champs={}, champRoles={})
        self.summaries = []

        async def summary(gameId):
            self.summaries.append(gameId)
            return None

        patches = [mock.patch.object(connector, 'manager', manager, create=True),
                   mock.patch.object(connector, 'getGameDetailByGameIdQuietly', self.net.detail),
                   mock.patch.object(connector, 'getGameSummaryViaSgpQuietly', summary),
                   mock.patch.object(connector, 'gameSummaries', OrderedDict()),
                   mock.patch.object(connector, '_summarySemaphore', asyncio.Semaphore(8)),
                   *[mock.patch.object(connector, name, icon) for name in
                     ('getProfileIcon', 'getChampionIcon', 'getSummonerSpellIcon',
                      'getItemIcon', 'getRuneIcon')]]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def parsed(self, n, queueId=430):
        async def parse():
            return [await tools.parseGameData(listGame(i, queueId)) for i in range(n)]
        return asyncio.run(parse())


class ParseSummonerDataTest(NetworkTestCase):

    def test_no_full_game_requests_before_the_page_paints(self):
        summoner = {'puuid': PUUID, 'profileIconId': 1, 'summonerLevel': 30,
                    'xpSinceLastLevel': 0, 'xpUntilNextLevel': 1, 'gameName': 'Me',
                    'tagLine': 'T', 'privacy': 'PUBLIC'}

        async def main():
            async def games():
                return {'gameCount': 5, 'games': [listGame(i) for i in range(5)]}

            async def rank():
                return {}
            return await tools.parseSummonerData(
                summoner, asyncio.ensure_future(rank()), asyncio.ensure_future(games()))

        info = asyncio.run(main())

        self.assertEqual(self.net.started, [])
        self.assertEqual(len(info['games']['games']), 5)
        self.assertEqual((info['games']['wins'], info['games']['losses']), (3, 2))
        for game in info['games']['games']:
            self.assertNotIn('participants', game)
            self.assertNotIn('scoreRank', game)


class AttachGameScoresTest(NetworkTestCase):

    def test_limit_bounds_the_waiting_requests_and_keeps_row_order(self):
        games = self.parsed(6)
        finished = []

        async def onDetail(game, detail):
            finished.append(game['gameId'])

        details = asyncio.run(tools.attachGameScores(games, PUUID, onDetail, limit=2))

        self.assertEqual(self.net.peakWaiting, 2)
        self.assertEqual(self.net.started, [g['gameId'] for g in games])
        self.assertEqual(finished, [g['gameId'] for g in games])
        self.assertEqual([d['gameId'] for d in details], [g['gameId'] for g in games])
        for game in games:
            self.assertEqual(game['scorePlayers'], 10)
            self.assertIsNotNone(game['kp'])

    def test_without_limit_every_request_starts_at_once(self):
        """the game info page (attachSummonerScores) passes no limit"""
        games = self.parsed(6)
        asyncio.run(tools.attachGameScores(games, PUUID))
        self.assertEqual(self.net.peakWaiting, 6)

    def test_a_failed_game_or_callback_does_not_stop_the_others(self):
        games = self.parsed(3)
        self.net.failing.add(games[1]['gameId'])
        seen = []

        async def onDetail(game, detail):
            seen.append((game['gameId'], detail is None))
            if game is games[0]:
                raise RuntimeError("row gone")

        details = asyncio.run(tools.attachGameScores(games, PUUID, onDetail, limit=1))

        self.assertIsNone(details[1])
        self.assertIsNotNone(details[0])
        self.assertIsNotNone(details[2])
        self.assertNotIn('scoreRank', games[1])
        self.assertEqual(seen, [(games[0]['gameId'], False), (games[1]['gameId'], True),
                                (games[2]['gameId'], False)])

    def test_ranked_summary_is_requested_once_per_game(self):
        games = self.parsed(3, queueId=420)

        async def summary(gameId):
            self.summaries.append(gameId)
            return {'participants': [{'participantId': 1, 'championId': 1}]}

        with mock.patch.object(connector, 'getGameSummaryViaSgpQuietly', summary):
            asyncio.run(tools.attachGameScores(games, PUUID, limit=1))

        self.assertEqual(sorted(self.summaries), sorted(g['gameId'] for g in games))


    def test_cancelling_stops_the_pending_summaries(self):
        """another summoner opened: the ranked summaries still in flight are cancelled"""
        games = self.parsed(2, queueId=420)
        hold = asyncio.Event()
        cancelled = []

        async def summary(gameId):
            try:
                await hold.wait()
            except asyncio.CancelledError:
                cancelled.append(gameId)
                raise

        async def main():
            task = asyncio.ensure_future(tools.attachGameScores(games, PUUID, limit=1))
            await settle()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await settle()

        with mock.patch.object(connector, 'getGameSummaryViaSgpQuietly', summary):
            asyncio.run(main())
        self.assertEqual(sorted(cancelled), sorted(g['gameId'] for g in games))


class AttachCareerDetailsTest(NetworkTestCase):

    def test_players_are_filled_per_game(self):
        games = self.parsed(3)
        self.net.failing.add(games[2]['gameId'])
        rows = []

        details = asyncio.run(tools.attachCareerDetails(
            games, PUUID, lambda game: rows.append((game['gameId'], len(game['participants']))),
            limit=1))

        self.assertEqual(rows, [(games[0]['gameId'], 10), (games[1]['gameId'], 10),
                                (games[2]['gameId'], 0)])
        self.assertEqual([p['teamId'] for p in games[0]['participants']], [100] * 5 + [200] * 5)
        self.assertEqual(games[0]['participants'][0]['puuid'], PUUID)
        self.assertIsNone(details[2])


class Response:

    def __init__(self, status, data):
        self.status, self.data = status, data

    async def json(self, **kwargs):
        return self.data

    def release(self):
        pass


class GameDetailCacheTest(unittest.TestCase):

    def setUp(self):
        self.requests = []
        self.answers = {}

        test = self

        class Session:
            async def get(self, path, params=None, ssl=None):
                test.requests.append(path)
                gameId = int(path.rsplit('/', 1)[1])
                return test.answers.get(gameId) or Response(200, fullGame(gameId))

        for name, value in (('lcuSess', Session()), ('semaphore', None), ('stateSemaphore', None),
                            ('iconSemaphore', None), ('gameDetails', OrderedDict())):
            p = mock.patch.object(connector, name, value)
            p.start()
            self.addCleanup(p.stop)

    def fetch(self, *gameIds):
        async def main():
            connector.semaphore = connector.stateSemaphore = connector.iconSemaphore = asyncio.Semaphore(1)
            return [await connector.getGameDetailByGameIdQuietly(g) for g in gameIds]
        return asyncio.run(main())

    def test_a_game_is_fetched_once(self):
        first, again, asText = self.fetch(7, 7, "7")
        self.assertEqual(self.requests, ["/lol-match-history/v1/games/7"])
        self.assertIs(first, again)
        self.assertIs(first, asText)

    def test_failures_are_not_kept(self):
        async def fail():
            connector.semaphore = asyncio.Semaphore(1)
            return await asyncio.gather(connector.getGameDetailByGameIdQuietly(7),
                                        connector.getGameDetailByGameIdQuietly("7"))

        self.answers[7] = Response(500, {})
        self.assertEqual(asyncio.run(fail()), [None, None])
        self.assertEqual(len(self.requests), 1)
        del self.answers[7]
        self.assertIsNotNone(self.fetch(7)[0])
        self.assertEqual(len(self.requests), 2)

    def test_the_least_recently_used_game_is_dropped(self):
        with mock.patch.object(connector_module, 'GAME_DETAIL_CACHE_SIZE', 2):
            self.fetch(1, 2, 1, 3)  # 1 used again, so 2 is the oldest when 3 arrives
            self.assertEqual(list(connector.gameDetails), ["1", "3"])
            self.fetch(1, 2)
        self.assertEqual(self.requests, [f"/lol-match-history/v1/games/{g}" for g in (1, 2, 3, 2)])

    def test_a_new_connection_starts_empty(self):
        fresh = connector_module.LolClientConnector()
        fresh.gameDetails["1"] = fullGame(1)
        fresh._LolClientConnector__reset()
        self.assertEqual(len(fresh.gameDetails), 0)

    def test_cancelling_one_waiter_does_not_cancel_the_shared_detail(self):
        async def run():
            connector.semaphore = asyncio.Semaphore(2)
            gate = asyncio.Event()
            get = connector.lcuSess.get

            async def delayed(*args, **kwargs):
                response = await get(*args, **kwargs)
                await gate.wait()
                return response

            connector.lcuSess.get = delayed
            first = asyncio.create_task(connector.getGameDetailByGameIdQuietly(7))
            second = asyncio.create_task(connector.getGameDetailByGameIdQuietly("7"))
            await settle()
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            gate.set()
            result = await second
            self.assertEqual(result['gameId'], 7)
            self.assertIs(await connector.getGameDetailByGameIdQuietly(7), result)
            self.assertEqual(len(self.requests), 1)

        asyncio.run(run())

    def test_last_waiter_cancels_request_and_releases_slot_for_retry(self):
        async def run():
            connector.semaphore = asyncio.Semaphore(1)
            cancelled = asyncio.Event()

            async def held(*args, **kwargs):
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

            with mock.patch.object(connector.lcuSess, 'get', held):
                task = asyncio.create_task(connector.getGameDetailByGameIdQuietly(7))
                await settle()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                await settle()
                self.assertTrue(cancelled.is_set())
            self.assertFalse(connector.semaphore.locked())
            self.assertEqual((await connector.getGameDetailByGameIdQuietly(7))['gameId'], 7)

        asyncio.run(run())

    def test_reset_isolates_inflight_and_queued_details(self):
        async def run():
            client = connector_module.LolClientConnector()
            client.semaphore = asyncio.Semaphore(1)
            gate = asyncio.Event()

            async def delayed(*args, **kwargs):
                await gate.wait()
                return Response(200, fullGame(7))

            client.lcuSess = mock.Mock(get=delayed)
            old = [asyncio.create_task(client.getGameDetailByGameIdQuietly(g)) for g in (7, 8)]
            await settle()
            client._LolClientConnector__reset()
            client.semaphore = asyncio.Semaphore(1)
            client.lcuSess = connector.lcuSess
            fresh = asyncio.create_task(client.getGameDetailByGameIdQuietly(7))
            await settle()
            gate.set()
            self.assertEqual(await asyncio.gather(*old), [None, None])
            self.assertEqual(self.requests, ["/lol-match-history/v1/games/7"])
            self.assertIs(client.gameDetails["7"], await fresh)

        asyncio.run(run())


class CareerSecondStageTest(NetworkTestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.view = career_interface.CareerInterface()
        self.addCleanup(self.view.deleteLater)
        self.games = self.parsed(3)
        self.teammates = mock.AsyncMock(return_value={'puuid': PUUID, 'summoners': []})
        self.laning = mock.AsyncMock(return_value=None)
        self.season = mock.AsyncMock(return_value=(None, '', {}))

        async def parse(summoner, rankTask, gamesTask):
            await rankTask
            await gamesTask
            games = {'gameCount': 3, 'wins': 2, 'losses': 1, 'kills': 15, 'deaths': 9,
                     'assists': 21, 'games': self.games}
            return {'name': 'Me', 'isPublic': True, 'tagLine': 'T', 'icon': ICON, 'iconId': 1,
                    'level': 30, 'xpSinceLastLevel': 0, 'xpUntilNextLevel': 1, 'puuid': PUUID,
                    'rankInfo': {}, 'games': games, 'champions': []}

        lcu = SimpleNamespace(maxRefCnt=1, getSummonerByPuuid=mock.AsyncMock(return_value={'puuid': PUUID}),
                              getSummonerGamesByPuuid=mock.AsyncMock(return_value={}),
                              getRankedStatsByPuuid=mock.AsyncMock(return_value={}))
        for target, name, value in [
                (career_interface, 'connector', lcu),
                (career_interface, 'parseSummonerData', parse),
                (career_interface, 'getRecentTeammates', self.teammates),
                (career_interface, 'attachLaningScores', self.laning),
                (career_interface.season_stats, 'fetchSeasonGames', self.season),
                (career_interface.saved_players, 'refresh', lambda *a: False),
                (rank_history, 'record', lambda *a, **k: None),
                (rank_history, 'history', lambda *a, **k: [])]:
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def rows(self):
        layout = self.view.gameInfoLayout
        return [w for w in (layout.itemAt(i).widget() for i in range(layout.count()))
                if isinstance(w, career_interface.CareerGameRow)]

    def test_inline_match_and_queue_buttons(self):
        from app.view import search_interface as si

        async def main():
            page = self.view
            self.games[0]['queueId'] = 420
            self.games[1]['queueId'] = 2400
            await page.updateInterface(puuid=PUUID)
            first, second, _ = self.rows()
            team = {'win': 'Win', 'summoners': []}
            game = dict(gameId=first.gameId, queueId=420, win=True, remake=False,
                        teams={100: team, 200: team})
            raw = {'gameId': first.gameId}
            with mock.patch.object(si.connector, 'gameDetails', {str(first.gameId): raw}), \
                    mock.patch.object(si, 'parseGameDetailData', return_value=game) as parse, \
                    mock.patch.object(si.connector, 'getGameDetailByGameId') as fetch:
                page.toggleMatch(str(first.gameId))
                await page.detailTask
                parse.assert_awaited_once_with(PUUID, raw, overview=True)
                fetch.assert_not_called()
                self.assertTrue(first.expanded)
                self.assertIs(page.detailPanel.game, game)
                self.assertFalse(page.detailPanel.detailTeam1.isHidden())
                self.assertFalse(page.detailPanel.modeBar.isHidden())
                layout = page.gameInfoLayout
                self.assertEqual(layout.indexOf(page.detailPanel), layout.indexOf(first) + 1)
                page.toggleMatch(str(first.gameId))
                self.assertIsNone(page.detailPanel)
                self.assertFalse(first.expanded)
                page.toggleMatch(first.gameId)
                pending = page.detailTask
                page.toggleMatch(second.gameId)
                self.assertIs(page.detailRow, second)
                page.queueFilter.items['2400'].click()
                await asyncio.sleep(0)
                self.assertTrue(pending.cancelled())
                self.assertIsNone(page.detailPanel)
                self.assertEqual([r.gameId for r in self.rows()], [second.gameId])
                page.queueFilter.items['0'].click()
                self.assertEqual(len(self.rows()), 3)
                self.assertLessEqual(page.queueFilter.sizeHint().width(), 810)

        asyncio.run(main())

    def test_more_games_preserves_filter_and_ignores_duplicates(self):
        async def main():
            page = self.view
            await page.updateInterface(puuid=PUUID)
            page.queueFilter.items['420'].click()
            self.assertFalse(self.rows())
            new = dict(self.games[0], queueId=420, gameId=98765)
            batch = {'games': [self.games[0], new]}
            fetch = mock.AsyncMock(return_value=batch)
            with mock.patch.object(career_interface.connector, 'getSummonerGamesByPuuidSlowly',
                                   fetch, create=True), mock.patch.object(
                    career_interface, 'parseGamesDataConcurrently', side_effect=lambda rows: rows):
                offset = page.historyOffset
                await page.loadMore.__wrapped__(page)
                fetch.assert_awaited_once_with(PUUID, offset, offset + 9)
                self.assertEqual([r.gameId for r in self.rows()], [98765])
                await page.loadMore.__wrapped__(page)
                self.assertTrue(page.moreButton.isHidden())
                self.assertEqual(len(page.games['games']), 4)

        asyncio.run(main())

    def picker(self, button):
        # Exercise the actual controls without showing a native popup.
        with mock.patch.object(career_interface.Flyout, 'make') as popup:
            button.click()
        view = popup.call_args.args[0]
        self.addCleanup(view.deleteLater)
        return view

    def test_result_time_and_clean_samples_combine_with_queue_and_paging(self):
        async def main():
            page = self.view
            self.games[0]['queueId'] = 420
            self.games[2]['durationSecs'] = 540
            self.games[1]['timeStamp'] = NOW_MS - 4 * 3600_000
            await page.updateInterface(puuid=PUUID)
            filters = page.historyFilters
            self.assertTrue(filters.positions.isHidden())  # LCU timeline.lane is not teamPosition
            filters.result.setCurrentIndex(2)
            self.assertEqual([r.gameId for r in self.rows()], [1001])
            filters.timeRange.setCurrentIndex(1)
            self.assertFalse(self.rows())
            filters.result.setCurrentIndex(1)
            self.assertEqual([r.gameId for r in self.rows()], [1000, 1002])
            filters.clean.setChecked(True)
            self.assertEqual([r.gameId for r in self.rows()], [1000])
            page.queueFilter.items['430'].click()
            self.assertFalse(self.rows())
            extra = [dict(listGame(i), gameCreation=NOW_MS) for i in (3, 4)]
            with mock.patch.object(career_interface.connector, 'getSummonerGamesByPuuidSlowly',
                                   mock.AsyncMock(return_value={'games': extra}), create=True):
                await page.loadMore.__wrapped__(page)
            self.assertEqual([r.gameId for r in self.rows()], [1004])
            self.assertEqual([g['gameId'] for g in page.summaryCard.games], [1004])
            self.assertEqual(len(page.games['games']), 5)
            filters.reset.click()
            self.assertEqual([r.gameId for r in self.rows()], [1001, 1002, 1003, 1004])

        asyncio.run(main())

    def test_champions_and_players_follow_late_details_and_new_pages(self):
        async def main():
            page = self.view
            original = self.net.detail

            async def detail(gameId):
                data = await original(gameId)
                if gameId == 1001:
                    data['participantIdentities'][-1]['player'].update(puuid='other', gameName='Other')
                if gameId == 1002:
                    data['participants'][-1]['championId'] = 20
                return data

            gate = self.net.gates[1001] = asyncio.Event()
            with mock.patch.object(connector, 'getGameDetailByGameIdQuietly', detail), \
                    mock.patch.object(career_interface.connector, 'manager', connector.manager, create=True):
                connector.manager.champs = {1: 'Annie', 10: 'Kayle'}
                await page.updateInterface(puuid=PUUID)
                filters = page.historyFilters
                champions = self.picker(filters.champions)
                champions.items.item(0).setCheckState(Qt.Checked)
                champions.items.item(1).setCheckState(Qt.Checked)
                self.assertFalse(self.rows())
                await settle()
                self.assertEqual([r.gameId for r in self.rows()], [1000])
                players = self.picker(filters.players)
                players.search.setText('p10#t')
                visible = [players.items.item(i) for i in range(players.items.count())
                           if not players.items.item(i).isHidden()]
                self.assertEqual([item.text() for item in visible], ['P10#T'])
                visible[0].setCheckState(Qt.Checked)
                self.assertEqual(filters.players.selected, {'p10'})
                gate.set()
                await page.detailsTask
                self.assertEqual([r.gameId for r in self.rows()], [1000])
                self.assertIn('other', filters.players.options)
                self.assertEqual(players.items.count(), 11)
                self.assertTrue(players.items.item(10).isHidden())
                with mock.patch.object(career_interface.connector, 'getSummonerGamesByPuuidSlowly',
                                       mock.AsyncMock(return_value={'games': [listGame(3)]}), create=True):
                    await page.loadMore.__wrapped__(page)
                self.assertEqual([r.gameId for r in self.rows()], [1000, 1003])
                self.assertEqual(self.net.started, [1000, 1001, 1002, 1003])

        asyncio.run(main())

    def test_late_matches_keep_inline_detail_open(self):
        async def main():
            page = self.view
            gate = self.net.gates[1001] = asyncio.Event()
            await page.updateInterface(puuid=PUUID)
            await settle()
            players = self.picker(page.historyFilters.players)
            players.items.item(1).setCheckState(Qt.Checked)
            first, = self.rows()
            with mock.patch.object(career_interface.GameDetailView, 'loadMatch', return_value=None):
                page.toggleMatch(first.gameId)
                await page.detailTask
                panel = page.detailPanel
                gate.set()
                await page.detailsTask
                self.assertEqual(len(self.rows()), 3)
                self.assertIs(page.detailRow, first)
                self.assertIs(page.detailPanel, panel)
                self.assertEqual(page.gameInfoLayout.indexOf(panel), page.gameInfoLayout.indexOf(first) + 1)
                page.closeMatch()

        asyncio.run(main())

    def test_season_positions_only_from_match_server_apply_to_paging(self):
        async def main():
            page = self.view
            sample = [dict(self.games[0], position='MIDDLE'), dict(self.games[1], gameId=1003, position='TOP')]
            for source in ('lcu', 'match'):
                self.season.return_value = (sample, source, {})
                await page.updateInterface(puuid=PUUID)
                await page.detailsTask
                await page.seasonTask
                self.assertEqual(page.historyFilters.positions.isHidden(), source == 'lcu')
            picker = self.picker(page.historyFilters.positions)
            picker.items.item(0).setCheckState(Qt.Checked)
            self.assertFalse(self.rows())
            with mock.patch.object(career_interface.connector, 'getSummonerGamesByPuuidSlowly',
                                   mock.AsyncMock(return_value={'games': [listGame(3)]}), create=True):
                await page.loadMore.__wrapped__(page)
            self.assertEqual([r.gameId for r in self.rows()], [1003])

        asyncio.run(main())

    def test_sgp_positions_and_new_player_reset(self):
        async def main():
            page = self.view
            self.games[0]['queueId'] = 420
            summary = {'participants': [{'puuid': 'other', 'teamPosition': 'JUNGLE'},
                                        {'puuid': PUUID, 'teamPosition': 'TOP'}]}
            with mock.patch.object(connector, 'getGameSummaryViaSgpQuietly', return_value=summary):
                await page.updateInterface(puuid=PUUID)
                await page.detailsTask
            filters = page.historyFilters
            self.assertFalse(filters.positions.isHidden())
            picker = self.picker(filters.positions)
            picker.items.item(0).setCheckState(Qt.Checked)
            self.assertEqual([r.gameId for r in self.rows()], [1000])
            filters.result.setCurrentIndex(1)
            filters.timeRange.setCurrentIndex(2)
            filters.clean.setChecked(True)
            self.picker(filters.players).items.item(1).setCheckState(Qt.Checked)
            page.queueFilter.items['420'].click()
            from tests.test_career_load_seq import info
            await page.repaintInterface(info('another-puuid', 'Another'))
            self.assertEqual(page.queueFilter.currentRouteKey(), '0')
            self.assertEqual(filters.result.currentData(), 'all')
            self.assertEqual(filters.timeRange.currentData(), 'all')
            self.assertFalse(filters.clean.isChecked())
            self.assertTrue(filters.positions.isHidden())
            self.assertFalse(filters.positions.selected)
            self.assertFalse(filters.players.selected)
            self.assertFalse(filters.players.options)

        asyncio.run(main())

    def test_win_loss_matches_displayed_rows(self):
        async def main():
            self.games[0]['teamEarlySurrendered'] = True
            self.games[1]['endOfGameResult'] = 'Abort_Unexpected'
            self.games[2]['remake'] = True
            await self.view.updateInterface(puuid=PUUID)
            results = {row.gameId: row.resultType for row in self.rows()}
            for index, outcome in ((1, 'win'), (2, 'lose')):
                with self.subTest(outcome=outcome):
                    self.view.historyFilters.result.setCurrentIndex(index)
                    self.assertEqual([row.gameId for row in self.rows()],
                                     [gid for gid, result in results.items() if result == outcome])
            self.view.historyFilters.clean.setChecked(True)
            self.assertFalse(self.rows())

        asyncio.run(main())

    def test_bot_is_not_a_played_with_option(self):
        bot = '00000000-0000-0000-0000-000000000000'
        detail = fullGame(1000)
        detail['participantIdentities'][-1]['player'].update(puuid=bot, gameName='Doom Bot')

        async def main():
            with mock.patch.object(connector, 'getGameDetailByGameIdQuietly', return_value=detail):
                await self.view.updateInterface(puuid=PUUID)
                await self.view.detailsTask
            options = self.view.historyFilters.players.options
            self.assertIn('p2', options)
            self.assertNotIn(bot, options)

        asyncio.run(main())

    def test_missing_detail_uses_sgp_roster_and_always_keeps_viewed_player(self):
        self.games[0]['queueId'] = 420
        self.net.failing.update([1000, 1001])
        summary = {'gameId': 1000, 'queueId': 420, 'participants': [
            {'puuid': PUUID, 'championId': 1, 'teamPosition': 'TOP'},
            {'puuid': 'ally', 'championId': 42, 'riotIdGameName': 'Friend', 'riotIdTagline': 'NA1'}]}

        async def main():
            page = self.view
            with mock.patch.object(connector, 'getGameSummaryViaSgpQuietly', return_value=summary):
                await page.updateInterface(puuid=PUUID)
                await page.detailsTask
            players = page.historyFilters.players
            with self.subTest('SGP roster'):
                self.assertEqual(players.options.get('ally'), 'Friend#NA1')
                state = HistoryFilter(summonerPuuids={'ally'}, championIds={42})
                self.assertTrue(matchesHistory(self.games[0], state, NOW_MS))
                self.assertFalse(matchesHistory(self.games[1], state, NOW_MS))
            with self.subTest('viewed player with no roster'):
                picker = self.picker(players)
                item = next(picker.items.item(i) for i in range(picker.items.count())
                            if picker.items.item(i).data(Qt.UserRole) == PUUID)
                item.setCheckState(Qt.Checked)
                self.assertEqual([row.gameId for row in self.rows()], [1000, 1001, 1002])

        asyncio.run(main())

    def test_ranked_roles_follow_summary_then_season_positions(self):
        self.games = self.parsed(3, queueId=420)
        self.games[0]['positionKey'] = 'JUNGLE'
        summary = {'gameId': 1000, 'queueId': 420,
                   'participants': [{'puuid': PUUID, 'championId': 1, 'teamPosition': 'TOP'}]}
        gate = asyncio.Event()

        async def season(puuid):
            await gate.wait()
            return [dict(self.games[1], position='BOTTOM')], 'match', {}

        async def main():
            page = self.view
            self.season.side_effect = season
            with mock.patch.object(connector, 'getGameSummaryViaSgpQuietly',
                                   side_effect=lambda gid: summary if gid == 1000 else None):
                await page.updateInterface(puuid=PUUID)
                await page.detailsTask
            with self.subTest('ranked summary overrides inferred role'):
                self.assertEqual(dict(page.summaryCard.summary['positions']), {'TOP': 1, 'MIDDLE': 2})
            gate.set()
            await page.seasonTask
            with self.subTest('late season positions refresh the visible card'):
                self.assertEqual(dict(page.summaryCard.summary['positions']), {'TOP': 1, 'BOTTOM': 1, 'MIDDLE': 1})
            self.picker(page.historyFilters.positions).items.item(0).setCheckState(Qt.Checked)
            self.assertEqual([row.gameId for row in self.rows()], [1000])
            self.assertEqual(page.summaryCard.summary['positions'], [('TOP', 1)])

        asyncio.run(main())

    def test_linked_match_clears_filters_before_late_positions(self):
        from app.view.main_window import MainWindow

        async def main():
            page = self.view
            window = SimpleNamespace(careerInterface=page, checkAndSwitchTo=mock.Mock(),
                                     isClientProcessRunning=True)
            self.season.return_value = ([dict(self.games[0], position='TOP'),
                                         dict(self.games[1], position='JUNGLE')], 'match', {})
            await page.updateInterface(puuid=PUUID)
            await page.detailsTask
            await page.seasonTask
            filters = page.historyFilters
            self.picker(filters.positions).items.item(0).setCheckState(Qt.Checked)
            filters.clean.setChecked(True)
            self.assertEqual([row.gameId for row in self.rows()], [1000])
            self.games = [await tools.parseGameData(listGame(i)) for i in range(3)]
            with mock.patch.object(career_interface.GameDetailView, 'loadMatch', return_value=None):
                await MainWindow._MainWindow__onGameInfoBarClicked.__wrapped__(window, PUUID, 'Me', '1001')
                await page.detailTask
                panel = page.detailPanel
                self.assertEqual(page.detailRow.gameId, 1001)
                await page.detailsTask
                await page.seasonTask
                self.assertIs(page.detailPanel, panel)
                self.assertFalse(filters.positions.selected)
                self.assertFalse(filters.clean.isChecked())
                page.closeMatch()

        asyncio.run(main())

    def test_load_more_recovers_after_failed_switch(self):
        async def main():
            page = self.view
            await page.updateInterface(puuid=PUUID)
            await page.detailsTask
            lcu = career_interface.connector
            for index, stage in enumerate(('fetch', 'details'), 3):
                gate = asyncio.Event()
                if stage == 'details':
                    self.net.gates[1000 + index] = gate

                async def fetch(*args):
                    if stage == 'fetch':
                        await gate.wait()
                    return {'games': [listGame(index)]}

                with self.subTest(stage=stage), mock.patch.object(
                        lcu, 'getSummonerGamesByPuuidSlowly', fetch, create=True):
                    more = asyncio.create_task(page.loadMore.__wrapped__(page))
                    await settle()
                    with mock.patch.object(lcu, 'getSummonerByPuuid', return_value={'errorCode': 1}), \
                            mock.patch.object(career_interface.InfoBar, 'error'):
                        await page.updateInterface(puuid='missing')
                    self.assertFalse(page.moreButton.isEnabled())
                    gate.set()
                    await more
                    self.assertTrue(page.moreButton.isEnabled())
                    self.assertEqual(self.rows()[-1].gameId, 1000 + index)

        asyncio.run(main())

    def test_page_shows_before_the_full_games(self):
        gate = asyncio.Event()
        for game in self.games:
            self.net.gates[game['gameId']] = gate

        async def main():
            self.assertIs(await self.view.updateInterface(puuid=PUUID), True)
            await settle()

            # painted from the match list: rows without players, loading page off
            rows = self.rows()
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(not row.teams and row.kpValue == "" for row in rows))
            self.assertFalse(self.view.detailsTask.done())
            # connector.maxRefCnt (1) rows waiting, not all three
            self.assertEqual(self.net.started, [self.games[0]['gameId']])
            # the stages that need the full games have not started
            self.assertIsNone(self.view.teammatesTask)
            self.assertIsNone(self.view.laningTask)
            self.assertIsNone(self.view.seasonTask)

            gate.set()
            await self.view.detailsTask
            return rows

        rows = asyncio.run(main())

        for row in rows:
            self.assertEqual([len(team) for team in row.teams], [5, 5])
            self.assertNotEqual(row.kpValue, "")
            self.assertIn("#", row.scoreTip)
        self.assertEqual(self.net.peakWaiting, 1)
        self.teammates.assert_awaited_once()
        details = self.teammates.await_args.args[2]
        self.assertEqual([d['gameId'] for d in details], [g['gameId'] for g in self.games])
        self.laning.assert_awaited_once()
        self.season.assert_awaited_once()
        self.assertIsNotNone(self.view.summaryCard.summary)

    def test_teammates_written_during_the_load_are_not_shown_for_the_new_summoner(self):
        """the previous summoner's second stage may finish while this one loads"""
        parse = career_interface.parseSummonerData

        async def staleThenParse(summoner, rankTask, gamesTask):
            info = await parse(summoner, rankTask, gamesTask)
            self.view.recentTeammatesInfo = {'puuid': 'puuid-previous', 'summoners': []}
            return info

        gate = asyncio.Event()
        self.net.gates[self.games[0]['gameId']] = gate

        async def main():
            with mock.patch.object(career_interface, 'parseSummonerData', staleThenParse):
                await self.view.updateInterface(puuid=PUUID)
            self.assertIsNone(self.view.recentTeammatesInfo)
            gate.set()
            await self.view.detailsTask
            await self.view.teammatesTask

        asyncio.run(main())
        self.assertEqual(self.view.recentTeammatesInfo['puuid'], PUUID)

    def test_rows_rebuilt_by_the_filter_are_refreshed_too(self):
        """refresh() rebuilds the rows (filter) right after updateInterface returns"""
        gate = asyncio.Event()
        self.net.gates[self.games[0]['gameId']] = gate

        async def main():
            await self.view.updateInterface(puuid=PUUID)
            first = self.rows()
            self.view.queueFilter.setCurrentItem('430')  # queue 430: every game
            await settle()
            rebuilt = self.rows()
            self.assertFalse(set(map(id, first)) & set(map(id, rebuilt)))
            gate.set()
            await self.view.detailsTask
            return rebuilt

        rebuilt = asyncio.run(main())
        self.assertEqual(len(rebuilt), 3)
        self.assertTrue(all(len(row.teams) == 2 for row in rebuilt))


if __name__ == "__main__":
    unittest.main()
