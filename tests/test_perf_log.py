"""app/common/perf_log.py: the opt-in performance log and its hooks in the connector and views.

Requests are real aiohttp requests against an aiohttp.web server on 127.0.0.1 (ephemeral
port); the match server probe runs against such a server too, so nothing leaves the machine.
Every test that switches the log on sets cfg.perfLog in memory only (never saved), writes
into its own temp directory and ends the run in cleanup, so the next test starts with the
log off.
"""
import asyncio
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import aiohttp
from aiohttp import web
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget

from app.common import perf_log, platform
from app.common.config import cfg, VERSION
from app.common.qfluentwidgets import ConfigItem
from app.lol import connector as connector_module
from app.lol.connector import connector, LcuWebSocket
from tests import LOG_RECORDS

PUUID = "8f2c1d0e-puuid-aaaa-bbbb-1234567890ab"
OTHER_PUUIDS = ["ally-puuid-0001", "ally-puuid-0002", "ally-puuid-0003", "ally-puuid-0004",
                "ally-puuid-0005"]
GAME_ID = "7212345678"
RIOT_NAME = "SomePlayerName"


def readRecords(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f]


class PerfMixin:
    """The log is on for the test, writing into a temp directory"""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp(prefix='seraphine-perf-test-')
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        cfg.perfLog.value = True
        self.addCleanup(setattr, cfg.perfLog, 'value', False)
        self.addCleanup(perf_log.close)
        self.path = self.startLog()

    def startLog(self):
        return perf_log.start(directory=self.dir)

    def records(self, kind=None):
        return [r for r in readRecords(self.path) if kind is None or r['kind'] == kind]

    def text(self):
        with open(self.path, encoding='utf-8') as f:
            return f.read()


def snapshot(directory):
    found = []
    for root, dirs, files in os.walk(directory):
        found += [os.path.relpath(os.path.join(root, name), directory) for name in dirs + files]
    return sorted(found)


class FakeConnector:
    """Stands in for the connector in probeAllies: records each fetch"""

    def __init__(self, answer=None, inTencent=False, block=None, ready=True):
        self.inTencent = inTencent
        self.ready = ready
        self.readyCalls = 0
        self.calls = []
        self.inFlight = 0
        self.maxInFlight = 0
        self.answer = answer or perf_log.ProbeAnswer(
            200, 1000, 0.25, {'top': ['games'], 'game': ['json', 'metadata'],
                              'json': ['participants'], 'participant': ['puuid']}, None)
        self.block = block  # an asyncio.Event every fetch waits for

    async def probeReady(self):
        self.readyCalls += 1
        return self.ready

    async def probeMatchHistoryViaSgp(self, puuid, count):
        self.calls.append((puuid, count))
        self.inFlight += 1
        self.maxInFlight = max(self.maxInFlight, self.inFlight)
        try:
            if self.block is not None:
                await self.block.wait()
            else:
                await asyncio.sleep(0.01)
        finally:
            self.inFlight -= 1
        return self.answer


def allyInfo(*puuids):
    return {'summoners': [{'puuid': p, 'summonerId': i} for i, p in enumerate(puuids)]}


class OffTest(unittest.TestCase):
    """Off (the default): no file, no directory, and every hook returns at once"""

    def test_off_by_default_writes_nothing(self):
        self.assertIs(cfg.get(cfg.perfLog), False)
        configDir = platform.config_dir()
        before = snapshot(configDir)

        self.assertIsNone(perf_log.start())
        self.assertFalse(perf_log.enabled())
        self.assertIsNone(perf_log.traceConfigs('lcu'))
        perf_log.accountStep('click')
        perf_log.accountStep('opened')

        fake = FakeConnector()
        perf_log.ws('/lol-gameflow/v1/gameflow-phase', 'Update')
        perf_log.phase('ChampSelect')
        perf_log.connected('NA1', False)
        perf_log.disconnected()
        perf_log.look('page', 'CareerInterface')
        perf_log.shown('CareerInterface', 'match-list', 20)
        perf_log.probeAllies(fake, allyInfo(*OTHER_PUUIDS), {'puuid': PUUID})

        async def connectorHooks():
            # inside a loop: Python 3.9 binds a semaphore to the current loop when it is made
            self.assertIs(type(perf_log.semaphore(3)), asyncio.Semaphore)
            socket_ = LcuWebSocket(0, 'token')

            @socket_.subscribe(event='e', uri='/lol-gameflow/v1/gameflow-phase', type=('Update',))
            async def callback(event):
                pass

            socket_.matchUri({'uri': '/lol-gameflow/v1/gameflow-phase', 'eventType': 'Update',
                              'data': 'Lobby'})
            await asyncio.sleep(0)

        asyncio.run(connectorHooks())

        self.assertEqual(fake.calls, [])
        self.assertFalse(os.path.exists(os.path.join(configDir, 'perf')))
        self.assertEqual(snapshot(configDir), before)


class HeaderTest(PerfMixin, unittest.TestCase):

    def test_login_timings_only_accept_known_stage_labels(self):
        for value in ('click', 'starting', PUUID, 'username', 'secret', 'other-account', 'opened'):
            perf_log.accountStep(value)
        rows = self.records('login')
        self.assertEqual([r['stage'] for r in rows], ['click', 'starting', 'opened'])
        self.assertTrue(all(set(r) == {'kind', 'stage', 't'} for r in rows))

    def test_header_is_the_first_line(self):
        header = readRecords(self.path)[0]
        self.assertEqual(header['kind'], 'header')
        self.assertEqual(header['version'], VERSION)
        self.assertEqual(header['platform'], sys.platform)
        self.assertIs(header['frozen'], False)
        self.assertEqual(header['apiConcurrency'], cfg.get(cfg.apiConcurrencyNumber))
        self.assertEqual(header['debug'], perf_log.debugSwitches())
        self.assertIs(header['debug']['PerfLog'], True)
        self.assertGreaterEqual(header['t'], 0)
        self.assertRegex(os.path.basename(self.path), r'^perf-\d{8}-\d{6}\.jsonl$')
        self.assertEqual(os.path.dirname(self.path), self.dir)

    def test_a_debug_switch_added_later_is_in_the_header(self):
        perf_log.close()
        item = ConfigItem("Debug", "SomeLaterSwitch", 3)
        setattr(type(cfg), 'someLaterSwitchForTest', item)
        self.addCleanup(delattr, type(cfg), 'someLaterSwitchForTest')

        self.path = perf_log.start(directory=self.dir)
        debug = readRecords(self.path)[0]['debug']
        self.assertEqual(debug['SomeLaterSwitch'], 3)
        self.assertEqual(debug, perf_log.debugSwitches())

    def test_second_run_in_the_same_second_gets_its_own_file(self):
        perf_log.close()
        with mock.patch.object(perf_log.time, 'strftime', return_value='20261209-210000'):
            first = perf_log.start(directory=self.dir)
            perf_log.close()
            second = perf_log.start(directory=self.dir)
        self.assertEqual(os.path.basename(first), 'perf-20261209-210000.jsonl')
        self.assertEqual(os.path.basename(second), 'perf-20261209-210000-1.jsonl')
        self.path = second
        self.assertEqual(self.records()[0]['kind'], 'header')

    def test_default_directory_is_under_the_config_dir(self):
        perf_log.close()
        perfDir = os.path.join(platform.config_dir(), 'perf')
        self.assertFalse(os.path.exists(perfDir))
        self.addCleanup(shutil.rmtree, perfDir, ignore_errors=True)
        # cleanups run last-in first-out: the file is closed before its folder is removed
        # (Windows cannot remove a folder holding an open file)
        self.addCleanup(perf_log.close)

        path = perf_log.start()
        self.assertEqual(os.path.dirname(path), perfDir)

    def test_start_twice_keeps_the_first_run(self):
        self.assertIsNone(perf_log.start(directory=self.dir))
        self.assertEqual(len(os.listdir(self.dir)), 1)


class WriteFailureTest(PerfMixin, unittest.TestCase):

    def test_a_write_failure_stops_the_log_after_one_line(self):
        run = perf_log._run

        class Broken:
            def write(self, line):
                raise OSError("disk full at /secret/place")

            def flush(self):
                pass

            def close(self):
                pass

        run.file.close()
        run.file = Broken()
        del LOG_RECORDS[:]

        perf_log.phase('Lobby')
        perf_log.shown('CareerInterface', 'match-list', 3)
        perf_log.phase('ChampSelect')

        self.assertFalse(perf_log.enabled())
        lines = [line for line in LOG_RECORDS if 'perf log' in line]
        self.assertEqual(len(lines), 1)
        self.assertIn('OSError', lines[0])
        self.assertNotIn('secret', lines[0])


class ClassifyTest(unittest.TestCase):
    """A real example of each class, taken from the paths the connector requests"""

    EXAMPLES = [
        ('lcu', f'/lol-match-history/v1/products/lol/{PUUID}/matches', 'history-list'),
        ('lcu', f'/lol-match-history/v1/games/{GAME_ID}', 'full-game'),
        ('lcu', f'/lol-match-history/v1/game-timelines/{GAME_ID}', 'timeline'),
        ('lcu', f'/lol-ranked/v1/ranked-stats/{PUUID}', 'rank'),
        ('lcu', f'/lol-summoner/v2/summoners/puuid/{PUUID}', 'summoner'),
        ('lcu', '/lol-summoner/v1/current-summoner', 'summoner'),
        ('lcu', '/lol-summoner/v1/summoners/123', 'summoner'),
        ('lcu', f'/lol-champion-mastery/v1/{PUUID}/champion-mastery', 'mastery'),
        ('lcu', '/lol-game-data/assets/v1/items.json', 'game-data'),
        ('lcu', '/lol-game-data/assets/v1/champion-summary.json', 'game-data'),
        ('lcu', '/lol-game-queues/v1/queues', 'game-data'),
        ('lcu', '/lol-game-data/assets/v1/champion-icons/86.png', 'icon'),
        ('lcu', '/lol-game-data/assets/v1/profile-icons/29.jpg', 'icon'),
        ('lcu', '/lol-game-data/assets/ASSETS/Items/Icons2D/1001_Class_T1_BootsofSpeed.png',
         'icon'),
        ('lcu', '/lol-game-data/assets/v1/perk-images/Styles/Precision/Conqueror/Conqueror.png',
         'icon'),
        ('lcu', '/lol-game-data/assets/DATA/Spells/Icons2D/SummonerFlash.png', 'icon'),
        ('lcu', '/lol-champ-select/v1/session', 'champ-select'),
        ('lcu', '/lol-champ-select/v1/session/actions/3', 'champ-select'),
        ('lcu', '/lol-gameflow/v1/gameflow-phase', 'gameflow'),
        ('lcu', '/lol-gameflow/v1/session', 'gameflow'),
        ('lcu', '/lol-honor-v2/v1/ballot/', 'honor'),
        ('lcu', '/lol-honor/v1/honor', 'honor'),
        ('lcu', '/lol-pre-end-of-game/v1/complete/missions-celebration', 'pre-end-of-game'),
        ('lcu', '/lol-matchmaking/v1/search', 'matchmaking'),
        ('lcu', '/lol-matchmaking/v1/ready-check/accept', 'ready-check'),
        ('lcu', '/lol-lobby/v2/lobby', 'lobby'),
        ('lcu', '/lol-chat/v1/me', 'chat'),
        ('lcu', '/entitlements/v1/token', 'entitlements'),
        ('lcu', '/lol-platform-config/v1/namespaces/PlayerPreferences', 'platform-config'),
        ('lcu', '/lol-game-settings/v1/ready', 'game-settings'),
        ('lcu', '/lol-settings/v2/account/GamePreferences/game-settings', 'game-settings'),
        ('lcu', '/data-store/v1/install-dir', 'other'),
        ('lcu', '/lol-perks/v1/currentpage', 'other'),
        ('lcu', '/riotclient/ux-show', 'other'),
        ('rc', '/chat/v5/participants/champ-select', 'chat-participants'),
        ('rc', '/chat/v5/participants', 'chat-participants'),
        ('match', f'/match-history-query/v1/products/lol/player/{PUUID}/SUMMARY',
         'riot-history'),
        ('match', f'/match-history-query/v1/products/lol/NA1_{GAME_ID}/SUMMARY', 'riot-game'),
        ('match', f'/match-history-query/v1/products/lol/NA1_{GAME_ID}/DETAILS', 'riot-game'),
        ('sgp', f'/match-history-query/v1/products/lol/player/{PUUID}/SUMMARY', 'sgp-history'),
        ('sgp', f'/match-history-query/v1/products/lol/HN1_{GAME_ID}/DETAILS', 'sgp-game'),
        ('sgp', f'/gsm/v1/ledge/spectator/region/hn1/puuid/{PUUID}', 'sgp-spectator'),
        ('sgp', f'/leagues-ledge/v2/rankedStats/puuid/{PUUID}', 'sgp-rank'),
        ('sgp', f'/summoner-ledge/v1/regions/hn1/summoners/puuid/{PUUID}', 'sgp-summoner'),
        # the same path on another host is another class
        ('match', '/lol-chat/v1/me', 'other'),
    ]

    def test_every_example(self):
        for host, path, cls in self.EXAMPLES:
            with self.subTest(host=host, path=path):
                self.assertEqual(perf_log.classify(host, path), cls)

    def test_every_class_has_an_example(self):
        classes = {cls for _, _, cls in perf_log.CLASSES}
        self.assertEqual(classes, {cls for _, _, cls in self.EXAMPLES} - {'other'})


class Server:
    """aiohttp.web on 127.0.0.1: the game client's / match server's paths used here"""

    def __init__(self):
        self.gate = asyncio.Event()
        self.seen = []
        self.matchStatus = 200
        self.matchBody = None
        self.tokenCalls = 0
        self.tokenDelay = 0.0

    async def start(self):
        async def json_(request):
            self.seen.append((request.path, dict(request.query), dict(request.headers)))
            return web.json_response({'ok': True})

        async def missing(request):
            return web.json_response({'errorCode': 'x'}, status=404)

        async def hold(request):
            await self.gate.wait()
            return web.json_response({'ok': True})

        async def history(request):
            self.seen.append((request.path, dict(request.query), dict(request.headers)))
            if self.matchStatus != 200:
                return web.Response(status=self.matchStatus, body=b'{"err": 1}')
            return web.Response(body=json.dumps(self.matchBody).encode(),
                                content_type='application/json')

        async def token(request):
            self.tokenCalls += 1
            await asyncio.sleep(self.tokenDelay)
            return web.json_response({'accessToken': 'match-token'})

        app = web.Application()
        app.router.add_get('/entitlements/v1/token', token)
        app.router.add_get('/lol-match-history/v1/games/{gameId}', json_)
        app.router.add_get('/lol-match-history/v1/products/lol/{puuid}/matches', json_)
        app.router.add_get('/lol-summoner/v1/missing', missing)
        app.router.add_get('/lol-lobby/v2/lobby', hold)
        app.router.add_get('/match-history-query/v1/products/lol/player/{puuid}/SUMMARY', history)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, '127.0.0.1', 0)
        await site.start()
        self.url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        return self

    async def stop(self):
        self.gate.set()
        await self.runner.cleanup()


class RequestTest(PerfMixin, unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.server = await Server().start()
        self.addAsyncCleanup(self.server.stop)

    async def session(self, host='lcu', **kw):
        sess = aiohttp.ClientSession(base_url=self.server.url,
                                     trace_configs=perf_log.traceConfigs(host), **kw)
        self.addAsyncCleanup(sess.close)
        return sess

    async def get(self, sess, path, **kw):
        res = await sess.get(path, **kw)
        await res.read()
        return res

    async def test_request_line_carries_no_path_or_id(self):
        sess = await self.session()
        await self.get(sess, f'/lol-match-history/v1/games/{GAME_ID}', params={'puuid': PUUID})
        await self.get(sess, f'/lol-match-history/v1/products/lol/{PUUID}/matches',
                       params={'begIndex': 0, 'endIndex': 19})
        await self.get(sess, f'/lol-match-history/v1/games/{GAME_ID}', params={'puuid': PUUID})
        await self.get(sess, '/lol-summoner/v1/missing')

        reqs = self.records('req')
        self.assertEqual([(r['cls'], r['repeat'], r['status']) for r in reqs],
                         [('full-game', False, 200), ('history-list', False, 200),
                          ('full-game', True, 200), ('summoner', False, 404)])
        for r in reqs:
            self.assertEqual((r['host'], r['method'], r['err'], r['wait']), ('lcu', 'GET', None, 0.0))
            self.assertGreaterEqual(r['ans'], 0)
            self.assertEqual(r['pool'], 0.0)
            self.assertNotIn('probe', r)

        text = self.text()
        for secret in (PUUID, GAME_ID, '127.0.0.1', 'lol-match-history', 'begIndex',
                       self.server.url):
            self.assertNotIn(secret, text)

    async def test_queue_wait_is_the_semaphore_wait_of_this_task(self):
        sem = perf_log.semaphore(1)
        self.assertIsInstance(sem, perf_log.TimedSemaphore)
        sess = await self.session()

        async def holder():
            async with sem:
                await asyncio.sleep(0.1)

        held = asyncio.ensure_future(holder())
        await asyncio.sleep(0)
        async with sem:
            await self.get(sess, f'/lol-match-history/v1/games/{GAME_ID}')
            await self.get(sess, f'/lol-match-history/v1/games/{GAME_ID}')
        await held

        first, second = self.records('req')
        self.assertGreaterEqual(first['wait'], 0.08)
        self.assertEqual(second['wait'], 0.0)  # read by the first request of the hold

    async def test_a_wait_without_a_request_does_not_reach_later_requests(self):
        sem = perf_log.semaphore(1)
        sess = await self.session()

        async def holder():
            async with sem:
                await asyncio.sleep(0.05)

        held = asyncio.ensure_future(holder())
        await asyncio.sleep(0)
        async with sem:
            # waited, then no request (an icon found on disk), and a task started in the hold
            child = asyncio.ensure_future(self.get(sess, '/lol-chat/v1/me'))
            await child
        await held
        await self.get(sess, f'/lol-match-history/v1/games/{GAME_ID}')  # outside the semaphore

        self.assertEqual([r['wait'] for r in self.records('req')], [0.0, 0.0])

    async def test_pool_wait_is_apart_from_the_answer(self):
        sess = await self.session(connector=aiohttp.TCPConnector(limit=1))

        first = asyncio.ensure_future(self.get(sess, '/lol-lobby/v2/lobby'))
        await asyncio.sleep(0.02)
        second = asyncio.ensure_future(self.get(sess, '/lol-lobby/v2/lobby'))
        await asyncio.sleep(0.1)
        self.server.gate.set()
        await asyncio.gather(first, second)

        pools = sorted(r['pool'] for r in self.records('req'))
        self.assertEqual(pools[0], 0.0)
        self.assertGreaterEqual(pools[1], 0.05)
        for r in self.records('req'):
            self.assertEqual(r['cls'], 'lobby')

    async def test_a_failed_request_has_its_error_type(self):
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        sock.close()
        sess = aiohttp.ClientSession(base_url=f'http://127.0.0.1:{port}',
                                     trace_configs=perf_log.traceConfigs('rc'))
        self.addAsyncCleanup(sess.close)

        with self.assertRaises(aiohttp.ClientConnectorError):
            await sess.get('/chat/v5/participants')

        (r,) = self.records('req')
        self.assertEqual((r['cls'], r['host'], r['status'], r['err']),
                         ('chat-participants', 'rc', None, 'ClientConnectorError'))


class EventTest(PerfMixin, unittest.TestCase):

    def test_websocket_line_has_the_uri_and_type_only(self):
        async def dispatch():
            socket_ = LcuWebSocket(0, 'token')

            @socket_.subscribe(event='OnJsonApiEvent_lol-champ-select_v1_session',
                               uri='/lol-champ-select/v1/session', type=('Update',))
            async def callback(event):
                pass

            socket_.matchUri({'uri': '/lol-champ-select/v1/session', 'eventType': 'Update',
                              'data': {'myTeam': [{'puuid': PUUID, 'gameName': RIOT_NAME}]}})
            await asyncio.sleep(0)

        asyncio.run(dispatch())
        perf_log.ws('/lol-gameflow/v1/gameflow-phase', '<b>odd</b>')

        self.assertEqual([(r['uri'], r['type']) for r in self.records('ws')],
                         [('/lol-champ-select/v1/session', 'Update'),
                          ('/lol-gameflow/v1/gameflow-phase', 'other')])
        self.assertNotIn(PUUID, self.text())
        self.assertNotIn(RIOT_NAME, self.text())

    def test_phase_connect_and_disconnect(self):
        perf_log.disconnected()  # no connect yet: nothing
        perf_log.phase('ChampSelect')
        perf_log.phase('a phase with spaces / slashes')
        perf_log.connected('NA1', False)
        perf_log.connected(None, False)
        perf_log.disconnected()
        perf_log.disconnected()

        self.assertEqual([r['phase'] for r in self.records('phase')], ['ChampSelect', 'other'])
        self.assertEqual([(r['server'], r['cn']) for r in self.records('connect')],
                         [('NA1', False), (None, False)])
        self.assertEqual(len(self.records('disconnect')), 1)

    def test_shown_carries_the_phase(self):
        perf_log.phase('Lobby')
        perf_log.shown('CareerInterface', 'match-list', 20)
        perf_log.shown('SearchInterface', 'match-detail')

        self.assertEqual([(r['screen'], r['milestone'], r['phase'], r.get('count'))
                          for r in self.records('shown')],
                         [('CareerInterface', 'match-list', 'Lobby', 20),
                          ('SearchInterface', 'match-detail', 'Lobby', None)])

    def test_game_info_page_reports_its_columns(self):
        from app.view.game_info_interface import GameInfoInterface
        app = QApplication.instance() or QApplication([])  # noqa: F841
        page = GameInfoInterface()
        self.addCleanup(page.deleteLater)

        page.updateAllySummoners({'summoners': [], 'champions': {}, 'order': []})
        page.updateEnemySummoners({'summoners': [], 'champions': {}})

        self.assertEqual([(r['screen'], r['milestone'], r['count']) for r in self.records('shown')],
                         [('GameInfoInterface', 'ally-columns', 0),
                          ('GameInfoInterface', 'enemy-columns', 0)])

    def careerPage(self):
        from app.view import career_interface
        app = QApplication.instance() or QApplication([])  # noqa: F841
        page = career_interface.CareerInterface()
        self.addCleanup(page.deleteLater)
        return career_interface, page

    def test_career_load_is_a_look(self):
        career_interface, page = self.careerPage()
        lcu = SimpleNamespace(getSummonerByPuuid=mock.AsyncMock(side_effect=LookupError()))
        with mock.patch.object(career_interface, 'connector', lcu):
            with self.assertRaises(LookupError):
                asyncio.run(page.updateInterface(puuid=PUUID))

        self.assertEqual([(r['what'], r['page']) for r in self.records('look')],
                         [('load', 'CareerInterface')])
        self.assertNotIn(PUUID, self.text())

    def test_career_average_ranks_report_their_line(self):
        career_interface, page = self.careerPage()
        games = [{'gameId': 1}, {'gameId': 2}]
        update = page._CareerInterface__updateAverageRanks
        page.puuid = PUUID
        with mock.patch.object(career_interface, 'attachAverageRanks', mock.AsyncMock()):
            asyncio.run(update(PUUID, games))
            asyncio.run(update('another-player', games))  # a player no longer shown: no line
        with mock.patch.object(career_interface, 'attachAverageRanks',
                               mock.AsyncMock(side_effect=ValueError())):
            asyncio.run(update(PUUID, games))  # failed: logged, no line

        self.assertEqual([(r['screen'], r['milestone'], r['count']) for r in self.records('shown')],
                         [('CareerInterface', 'avg-ranks', 2)])

    def test_inline_match_click_is_a_look_then_the_detail_is_shown(self):
        from app.view import search_interface
        app = QApplication.instance() or QApplication([])  # noqa: F841
        updateGame = mock.Mock()

        async def main():
            page = search_interface.GameDetailView()
            self.addCleanup(page.deleteLater)
            with mock.patch.object(search_interface.connector, 'getGameDetailByGameId',
                                   mock.AsyncMock()), \
                    mock.patch.object(search_interface, 'parseGameDetailData', mock.AsyncMock()), \
                    mock.patch.object(page, 'updateGame', updateGame):
                await page.loadMatch(GAME_ID, 'me')

        asyncio.run(main())

        updateGame.assert_called_once()
        self.assertEqual([(r['kind'], r.get('what', r.get('milestone')), r.get('page', r.get('screen')))
                          for r in self.records() if r['kind'] in ('look', 'shown')],
                         [('look', 'click', 'GameDetailView'),
                          ('shown', 'match-detail', 'GameDetailView')])
        self.assertNotIn(GAME_ID, self.text())


class PageA(QWidget):
    pass


class PageB(QWidget):
    pass


class WindowWatcherTest(PerfMixin, unittest.TestCase):

    def startLog(self):
        self.app = QApplication.instance() or QApplication([])
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)
        self.window.stackedWidget = QStackedWidget(self.window)
        self.window.stackedWidget.addWidget(PageA())
        self.window.stackedWidget.addWidget(PageB())
        return perf_log.start(self.window, directory=self.dir)

    def test_looks(self):
        self.window.stackedWidget.setCurrentIndex(1)
        QCoreApplication.sendEvent(self.window, QEvent(QEvent.Type.WindowActivate))
        QCoreApplication.sendEvent(self.window, QEvent(QEvent.Type.WindowDeactivate))
        QCoreApplication.sendEvent(self.window, QHideEvent())
        QCoreApplication.sendEvent(self.window, QShowEvent())
        perf_log._run.watcher.onAppState(Qt.ApplicationState.ApplicationInactive)
        perf_log._run.watcher.onAppState(Qt.ApplicationState.ApplicationActive)

        looks = self.records('look')
        self.assertEqual(looks[0], {'t': looks[0]['t'], 'kind': 'look', 'what': 'start',
                                    'page': 'PageA', 'active': False, 'visible': False})
        self.assertEqual([(r['what'], r['page']) for r in looks[1:]],
                         [('page', 'PageB'), ('activate', 'PageB'), ('deactivate', 'PageB'),
                          ('hide', 'PageB'), ('show', 'PageB'), ('app-inactive', 'PageB'),
                          ('app-active', 'PageB')])

    def test_nothing_after_the_run_ended(self):
        perf_log.close()
        self.window.stackedWidget.setCurrentIndex(1)
        QCoreApplication.sendEvent(self.window, QEvent(QEvent.Type.WindowActivate))
        self.assertEqual([r['what'] for r in self.records('look')], ['start'])


class FieldNamesTest(unittest.TestCase):

    def test_key_names_only(self):
        data = {'games': [{'metadata': {'matchId': 'NA1_1'},
                           'json': {'gameId': 1, 'participants': [
                               {'puuid': PUUID, 'riotIdGameName': RIOT_NAME, 'kills': 3,
                                '12345': 'by id', PUUID: 1}],
                               'teams': []}}],
                'nextIndex': 11}
        self.assertEqual(perf_log.fieldNames(data), {
            'top': ['games', 'nextIndex'],
            'game': ['json', 'metadata'],
            'json': ['gameId', 'participants', 'teams'],
            'participant': ['kills', 'puuid', 'riotIdGameName']})
        self.assertNotIn(RIOT_NAME, json.dumps(perf_log.fieldNames(data)))
        self.assertNotIn(PUUID, json.dumps(perf_log.fieldNames(data)))

    def test_missing_levels_are_empty(self):
        self.assertEqual(perf_log.fieldNames({'games': []}),
                         {'top': ['games'], 'game': [], 'json': [], 'participant': []})
        self.assertEqual(perf_log.fieldNames([]),
                         {'top': [], 'game': [], 'json': [], 'participant': []})


class ProbeTest(PerfMixin, unittest.IsolatedAsyncioTestCase):

    async def waitProbe(self):
        tasks = list(perf_log._run.probeTasks) if perf_log._run else []
        if tasks:
            await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 10)

    async def test_four_other_allies_at_the_same_time(self):
        fake = FakeConnector(block=asyncio.Event())
        perf_log.phase('ChampSelect')
        perf_log.probeAllies(fake, allyInfo(PUUID, *OTHER_PUUIDS[:3], OTHER_PUUIDS[0], None,
                                            *OTHER_PUUIDS[3:]), {'puuid': PUUID})
        for _ in range(100):
            if fake.inFlight == 4:
                break
            await asyncio.sleep(0.01)
        fake.block.set()
        await self.waitProbe()

        self.assertEqual(fake.readyCalls, 1)
        self.assertEqual(fake.calls, [(p, 11) for p in OTHER_PUUIDS[:4]])
        self.assertEqual(fake.maxInFlight, 4)
        probes = self.records('probe')
        self.assertEqual([(r['g'], r['status'], r['size'], r['secs'], r['err']) for r in probes],
                         [(1, 200, 1000, 0.25, None)] * 4)
        self.assertEqual(probes[0]['fields']['participant'], ['puuid'])
        (group,) = self.records('probe-group')
        self.assertEqual((group['g'], group['n'], group['cancelled']), (1, 4, False))
        self.assertGreater(group['wall'], 0)
        for puuid in [PUUID] + OTHER_PUUIDS:
            self.assertNotIn(puuid, self.text())

    async def test_once_per_champ_select(self):
        fake = FakeConnector()
        perf_log.phase('ChampSelect')
        perf_log.probeAllies(fake, allyInfo('a', 'b'), {'puuid': 'a'})
        await self.waitProbe()
        perf_log.phase('ChampSelect')  # the same champ select
        perf_log.probeAllies(fake, allyInfo('a', 'b'), {'puuid': 'a'})
        await self.waitProbe()
        self.assertEqual(len(fake.calls), 1)

        perf_log.phase('Lobby')
        perf_log.phase('ChampSelect')
        perf_log.probeAllies(fake, allyInfo('a', 'b'), {'puuid': 'a'})
        await self.waitProbe()
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual([r['g'] for r in self.records('probe-group')], [1, 2])

    async def test_stops_for_the_run_after_429_or_403(self):
        for status in (429, 403):
            with self.subTest(status=status):
                perf_log.close()
                self.path = perf_log.start(directory=self.dir)
                fake = FakeConnector(answer=perf_log.ProbeAnswer(status, 10, 0.1, None, None))
                for _ in range(2):
                    perf_log.phase('Lobby')
                    perf_log.phase('ChampSelect')
                    perf_log.probeAllies(fake, allyInfo('a', 'b'), {'puuid': 'a'})
                    await self.waitProbe()
                self.assertEqual(len(fake.calls), 1)

    async def test_never_on_cn_outside_champ_select_or_in_game(self):
        fake = FakeConnector()
        perf_log.phase('ChampSelect')
        perf_log.probeAllies(FakeConnector(inTencent=True), allyInfo('a', 'b'), {'puuid': 'a'})
        perf_log.phase('InProgress')
        perf_log.probeAllies(fake, allyInfo('a', 'b'), {'puuid': 'a'})
        perf_log.phase('Lobby')
        perf_log.probeAllies(fake, allyInfo('a', 'b'), {'puuid': 'a'})
        await self.waitProbe()
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.records('probe-group'), [])

    async def test_nothing_asked_without_match_server_or_token(self):
        fake = FakeConnector(ready=False)
        perf_log.phase('ChampSelect')
        perf_log.probeAllies(fake, allyInfo('a', 'b'), {'puuid': 'a'})
        await self.waitProbe()

        self.assertEqual(fake.calls, [])
        (group,) = self.records('probe-group')
        self.assertEqual((group['n'], group['wall'], group['cancelled']), (0, None, False))

    async def test_a_game_cancels_a_running_probe(self):
        fake = FakeConnector(block=asyncio.Event())
        perf_log.phase('ChampSelect')
        perf_log.probeAllies(fake, allyInfo('a', 'b', 'c'), {'puuid': 'a'})
        await asyncio.sleep(0.02)
        perf_log.phase('GameStart')
        await self.waitProbe()

        self.assertEqual(self.records('probe'), [])
        (group,) = self.records('probe-group')
        self.assertEqual((group['n'], group['cancelled']), (0, True))


    async def test_a_429_that_arrived_before_the_game_started_stops_the_probe(self):
        # one ally answers 429 at once, another is slow; the game starts before the slow
        # answer, either after the 429 was written or in the same turn of the loop
        class Connector(FakeConnector):
            async def probeMatchHistoryViaSgp(self, puuid, count):
                self.calls.append((puuid, count))
                if puuid != 'b':
                    await self.block.wait()
                    return self.answer
                if self.startGameWithAnswer:
                    perf_log.phase('GameStart')
                return perf_log.ProbeAnswer(429, 10, 0.01, None, None)

        for sameTurn in (False, True):
            with self.subTest(sameTurn=sameTurn):
                perf_log.close()
                self.path = perf_log.start(directory=self.dir)
                fake = Connector(block=asyncio.Event())
                fake.startGameWithAnswer = sameTurn
                perf_log.phase('ChampSelect')
                perf_log.probeAllies(fake, allyInfo('a', 'b', 'c'), {'puuid': 'a'})
                if not sameTurn:
                    for _ in range(500):
                        if self.records('probe'):
                            break
                        await asyncio.sleep(0.01)
                    perf_log.phase('GameStart')
                await self.waitProbe()
                perf_log.phase('EndOfGame')
                perf_log.phase('ChampSelect')
                perf_log.probeAllies(fake, allyInfo('a', 'b', 'c'), {'puuid': 'a'})
                await self.waitProbe()

                self.assertEqual(fake.calls, [('b', 11), ('c', 11)])
                self.assertEqual([r['status'] for r in self.records('probe')], [429])
                (group,) = self.records('probe-group')
                self.assertEqual((group['n'], group['cancelled']), (1, True))


class ConnectorProbeTest(PerfMixin, unittest.IsolatedAsyncioTestCase):
    """connector.probeMatchHistoryViaSgp against a stand-in match server"""

    BODY = {'games': [{'metadata': {'matchId': f'NA1_{GAME_ID}'},
                       'json': {'gameId': int(GAME_ID), 'participants': [
                           {'puuid': PUUID, 'riotIdGameName': RIOT_NAME, 'kills': 2}]}}]}

    async def asyncSetUp(self):
        self.server = await Server().start()
        self.server.matchBody = self.BODY
        self.addAsyncCleanup(self.server.stop)

        saved = dict(connector.__dict__)

        async def restore():
            if connector.matchSgpSess is not None:
                await connector.matchSgpSess.close()
            connector.__dict__.clear()
            connector.__dict__.update(saved)

        self.addAsyncCleanup(restore)
        connector.inTencent = False
        connector.matchSgpSess = None
        connector.matchSgpHost = self.server.url
        connector.platformId = 'NA1'
        connector.matchSgpToken = 'match-token'
        connector.semaphore = connector.stateSemaphore = connector.iconSemaphore = asyncio.Semaphore(1)

    async def test_answer(self):
        answer = await connector.probeMatchHistoryViaSgp(PUUID, 11)

        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.size, len(json.dumps(self.BODY).encode()))
        self.assertGreater(answer.seconds, 0)
        self.assertIsNone(answer.err)
        self.assertEqual(answer.fields['participant'], ['kills', 'puuid', 'riotIdGameName'])
        path, query, headers = self.server.seen[-1]
        self.assertEqual(query, {'startIndex': '0', 'count': '11'})
        self.assertEqual(headers['Authorization'], 'Bearer match-token')

    async def test_refused_answer_has_no_fields(self):
        self.server.matchStatus = 429
        answer = await connector.probeMatchHistoryViaSgp(PUUID, 11)
        self.assertEqual((answer.status, answer.size, answer.fields, answer.err),
                         (429, len(b'{"err": 1}'), None, None))

    async def test_nothing_to_ask_on_cn_or_without_token(self):
        connector.inTencent = True
        self.assertIsNone(await connector.probeMatchHistoryViaSgp(PUUID, 11))
        connector.inTencent = False
        connector.matchSgpToken = None
        connector.lcuSess = None
        with mock.patch.object(connector, 'semaphore', None):
            self.assertIsNone(await connector.probeMatchHistoryViaSgp(PUUID, 11))
        self.assertEqual(self.server.seen, [])

    async def test_probe_through_the_connector_writes_no_ids(self):
        perf_log.phase('ChampSelect')
        perf_log.probeAllies(connector, allyInfo(PUUID, *OTHER_PUUIDS), {'puuid': PUUID})
        await asyncio.wait_for(asyncio.gather(*perf_log._run.probeTasks), 10)

        reqs = self.records('req')
        self.assertEqual({(r['host'], r['cls'], r.get('probe')) for r in reqs},
                         {('match', 'riot-history', True)})
        self.assertEqual(len(reqs), 4)
        self.assertEqual(len(self.records('probe')), 4)
        text = self.text()
        for secret in [PUUID, GAME_ID, RIOT_NAME, 'NA1', 'match-token'] + OTHER_PUUIDS:
            self.assertNotIn(secret, text)

    async def test_token_is_fetched_once_and_outside_the_group_clock(self):
        connector.matchSgpToken = None
        connector.lcuSess = aiohttp.ClientSession(base_url=self.server.url)
        self.addAsyncCleanup(connector.lcuSess.close)
        self.server.tokenDelay = 0.3

        perf_log.phase('ChampSelect')
        perf_log.probeAllies(connector, allyInfo(PUUID, *OTHER_PUUIDS), {'puuid': PUUID})
        await asyncio.wait_for(asyncio.gather(*perf_log._run.probeTasks), 10)

        self.assertEqual(self.server.tokenCalls, 1)
        self.assertEqual(len(self.records('probe')), 4)
        (group,) = self.records('probe-group')
        self.assertEqual(group['n'], 4)
        self.assertLess(group['wall'], 0.3)


class ConnectorStartTest(unittest.TestCase):
    """connector.start / close with the log on and off: the semaphore, the sessions' traces,
    the connect and disconnect lines"""

    def setUp(self):
        saved = dict(connector.__dict__)

        def restore():
            connector.__dict__.clear()
            connector.__dict__.update(saved)

        self.addCleanup(restore)
        self.dir = tempfile.mkdtemp(prefix='seraphine-perf-test-')
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.addCleanup(perf_log.close)

    def run_start(self):
        created = []
        real = aiohttp.ClientSession

        def factory(*args, **kw):
            created.append(kw.get('trace_configs'))
            return real(*args, **kw)

        async def go():
            async def nothing(*a, **kw):
                return None

            patches = [
                mock.patch.object(connector_module, 'getPortTokenServer',
                                  return_value=(1234, 'token', None)),
                mock.patch.object(connector_module, 'getRiotClientPortToken',
                                  return_value=(5678, 'rc-token')),
                mock.patch.object(aiohttp, 'ClientSession', factory),
                mock.patch.object(connector, '_LolClientConnector__initManager', nothing),
                mock.patch.object(connector, '_LolClientConnector__initFolder', lambda: None),
                mock.patch.object(connector, '_LolClientConnector__runListener', nothing),
                mock.patch.object(connector, '_LolClientConnector__initRuneStyle', nothing),
            ]
            for p in patches:
                p.start()
            try:
                await connector.start(4321)
                semaphoreType = type(connector.semaphore)
                await connector.close()
            finally:
                for p in reversed(patches):
                    p.stop()
            return semaphoreType

        return asyncio.run(go()), created

    def test_log_off(self):
        semaphoreType, created = self.run_start()
        self.assertIs(semaphoreType, asyncio.Semaphore)
        self.assertEqual(created, [None, None])  # lcu, rc
        self.assertEqual(os.listdir(self.dir), [])

    def test_log_on(self):
        cfg.perfLog.value = True
        self.addCleanup(setattr, cfg.perfLog, 'value', False)
        path = perf_log.start(directory=self.dir)

        semaphoreType, created = self.run_start()
        self.assertIs(semaphoreType, perf_log.TimedSemaphore)
        self.assertEqual(len(created), 2)
        for configs in created:
            self.assertEqual(len(configs), 1)
            self.assertIsInstance(configs[0], aiohttp.TraceConfig)
        kinds = [r['kind'] for r in readRecords(path)]
        self.assertEqual(kinds, ['header', 'connect', 'disconnect'])
        self.assertEqual(readRecords(path)[1]['server'], None)


class ReportFriendlyTest(PerfMixin, unittest.TestCase):
    """Every line is one JSON object with t and kind, in time order"""

    def test_lines(self):
        perf_log.phase('Lobby')
        perf_log.look('click', 'SearchInterface')
        perf_log.shown('SearchInterface', 'match-detail')
        with open(self.path, encoding='utf-8') as f:
            lines = f.read().split('\n')
        self.assertEqual(lines[-1], '')
        times = []
        for line in lines[:-1]:
            record = json.loads(line)
            self.assertTrue({'t', 'kind'} <= set(record))
            self.assertFalse(re.search(r'\s', line))
            times.append(record['t'])
        self.assertEqual(times, sorted(times))


if __name__ == '__main__':
    unittest.main()
