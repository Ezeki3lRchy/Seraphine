"""Champ-select automation (app/lol/champ_select.py) and the OP.GG window it opens.

The real handlers run on stand-in sessions with a fake connector; no client is contacted.
Delays wait on gates, so a test decides which session events arrive while a call waits.
"""
import asyncio
import os
import unittest
from types import MethodType, SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget

from app.common.config import cfg
from app.common.signals import signalBus
from app.lol import champ_select as cs
from app.lol.exceptions import RetryMaximumAttempts
from app.view import main_window as mw
from app.view import opgg_window as ow

realSleep = asyncio.sleep
PICK, BAN = 10, 20


async def settle():
    for _ in range(20):
        await realSleep(0)


def session(mine=(), theirs=(), lane='middle', cell=0, champion=0, intent=0, intents=(), phase='BAN_PICK',
            banning=True, picking=False, picked=False, swaps=(), trades=(), listed=False, **extra):
    """A champ-select session of the local player at `cell`; `intents` are the teammates' picks.

    The bans are completed ban actions and the `bans` lists stay empty, as the client reports
    them in ranked and normal draft. `listed`: only the lists hold them (some custom games)"""
    me = {'cellId': cell, 'assignedPosition': lane, 'championId': champion, 'championPickIntent': intent}
    mates = [{'cellId': cell + i, 'assignedPosition': '', 'championId': 0, 'championPickIntent': intent}
             for i, intent in enumerate((*intents, 0, 0, 0, 0)[:4], 1)]
    bans = [] if listed else [
        {'id': 30 + actor, 'actorCellId': actor, 'type': 'ban', 'championId': champion,
         'isInProgress': False, 'completed': True}
        for first, team in ((cell + 1, mine), (cell + 5, theirs))
        for actor, champion in enumerate(team, first)]
    return {
        'localPlayerCellId': cell,
        'myTeam': [me, *mates],
        'bans': {'myTeamBans': list(mine) if listed else [],
                 'theirTeamBans': list(theirs) if listed else []},
        'actions': [[{'id': BAN, 'actorCellId': cell, 'type': 'ban', 'championId': 0,
                      'isInProgress': banning, 'completed': not banning}, *bans],
                    [{'id': PICK, 'actorCellId': cell, 'type': 'pick', 'championId': champion,
                      'isInProgress': picking, 'completed': picked}]],
        'pickOrderSwaps': [{'id': i, 'state': 'RECEIVED'} for i in swaps],
        'trades': [{'id': i, 'state': 'RECEIVED'} for i in trades],
        'timer': {'phase': phase, 'adjustedTimeLeftInPhase': 30000},
        **extra}


class FakeConnector:
    def __init__(self):
        self.calls = []
        self.session = None
        self.error = None
        self.gate = None

    async def request(self, *call):
        self.calls.append(call)
        gate, error = self.gate, self.error
        if gate:
            await gate.wait()
        if error:
            raise error

    async def selectChampion(self, actionId, championId, completed=None):
        await self.request('pick', actionId, championId, completed)

    async def banChampion(self, actionId, championId, completed=None):
        await self.request('ban', actionId, championId, completed)

    async def emptyBan(self, actionId):
        await self.request('empty', actionId)

    async def acceptSwap(self, id):
        await self.request('swap', id)

    async def acceptTrade(self, id):
        await self.request('trade', id)

    async def getChampSelectSession(self):
        return self.session


class ChampSelectCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.connector = FakeConnector()
        self.selection = cs.ChampionSelection()
        self.sleeping = []

        async def sleep(seconds):
            gate = asyncio.Event()
            self.sleeping.append(gate)
            await gate.wait()

        async def noop(*args):
            pass

        self.page = mock.Mock(updateAllyIcon=noop, updateEnemyIcon=noop)
        self.window = SimpleNamespace(
            championSelection=self.selection, gameInfoInterface=self.page,
            _champSelectSeq=0, _champSelectShownSeq=0, _allyPairs={}, _allyGameInfoCache={},
            _MainWindow__refreshHiddenAllies=noop, _MainWindow__refreshEnemies=mock.Mock())

        self.window._MainWindow__namedAllies = MethodType(mw.MainWindow._MainWindow__namedAllies, self.window)

        self.enterContext(mock.patch.object(cs, 'connector', self.connector))
        self.enterContext(mock.patch.object(cs.asyncio, 'sleep', sleep))
        for item in (cfg.enableAutoSelectChampion, cfg.enableAutoSelectTimeoutCompleted,
                     cfg.enableAutoBanChampion, cfg.enableEmptyBan, cfg.pretentBan,
                     cfg.autoAcceptCeilSwap, cfg.autoAcceptChampTrade, cfg.autoSelectChampion,
                     cfg.autoSelectChampionMid, cfg.autoBanChampion, cfg.autoBanChampionMid):
            self.addCleanup(setattr, item, 'value', item.value)
            item.value = item.defaultValue

    def configure(self, **values):
        for name, value in values.items():
            getattr(cfg, name).value = value

    def start(self, func, data):
        task = asyncio.ensure_future(func(data, self.selection))
        self.addCleanup(task.cancel)
        return task

    async def event(self, data):
        """A session event through the real MainWindow handler"""
        task = mw.MainWindow._MainWindow__onChampSelectChanged(self.window, {'data': data})
        self.addCleanup(task.cancel)
        await settle()
        return task

    async def wake(self):
        """End every delay that is running now"""
        gates, self.sleeping = self.sleeping, []
        for gate in gates:
            gate.set()
        await settle()


class BannedChampionTest(ChampSelectCase):
    async def test_pick_skips_the_bans_of_both_teams(self):
        self.configure(enableAutoSelectChampion=True, autoSelectChampionMid=[3, 7], autoSelectChampion=[99])
        for listed in (False, True):
            with self.subTest(listed=listed):
                self.connector.calls.clear()
                self.selection.reset()
                self.assertTrue(await cs.autoPick(session([7], [3], listed=listed), self.selection))
                self.assertEqual(self.connector.calls, [('pick', PICK, 99, None)])

    async def test_ban_skips_the_bans_of_both_teams(self):
        self.configure(enableAutoBanChampion=True, autoBanChampionMid=[3, 7], autoBanChampion=[99])
        for listed in (False, True):
            with self.subTest(listed=listed):
                self.connector.calls.clear()
                self.selection.reset()
                task = self.start(cs.autoBan, session([7], [3], listed=listed))
                await settle()
                await self.wake()
                self.assertTrue(task.result())
                self.assertEqual(self.connector.calls, [('ban', BAN, 99, True)])

    async def test_lock_in_skips_the_bans_of_both_teams(self):
        self.configure(enableAutoSelectTimeoutCompleted=True, autoSelectChampion=[7, 3, 99])
        for listed in (False, True):
            with self.subTest(listed=listed):
                self.connector.calls.clear()
                self.selection.reset()
                data = session([7], [3], cell=1, champion=3, banning=False, picking=True, listed=listed)
                self.connector.session = data
                task = self.start(cs.autoComplete, data)
                await settle()
                await self.wake()
                self.assertTrue(task.result())
                self.assertEqual(self.connector.calls, [('pick', PICK, 99, True)])

    def test_only_completed_ban_actions_are_bans(self):
        data = session([3], [4])
        data['actions'][0].append({'id': 31, 'actorCellId': 1, 'type': 'ban', 'championId': 7,
                                   'isInProgress': True, 'completed': False})
        data['actions'].append([{'id': 40, 'actorCellId': -1, 'type': 'ten_bans_reveal', 'championId': 8,
                                 'isInProgress': False, 'completed': True}])
        data['actions'].append([{'id': 41, 'actorCellId': 1, 'type': 'pick', 'championId': 9,
                                 'isInProgress': False, 'completed': True}])
        self.assertEqual(cs.ChampionSelection.getBans(data), {3, 4})

    async def test_ban_skips_a_champion_banned_during_the_delay(self):
        self.configure(enableAutoBanChampion=True, autoBanChampion=[3, 7, 99])
        self.start(cs.autoBan, session())
        await settle()
        self.start(cs.autoBan, session([3]))
        self.start(cs.autoBan, session([3], [7]))
        await settle()
        await self.wake()
        self.assertEqual(self.connector.calls, [('ban', BAN, 99, True)])

    async def test_friendly_ban_uses_the_session_read_after_the_delay(self):
        self.configure(enableAutoBanChampion=True, pretentBan=True, autoBanChampion=[3, 7, 50, 99])
        self.connector.session = session([3], [7], intents=[50])
        self.start(cs.autoBan, session())
        await settle()
        await self.wake()
        self.assertEqual(self.connector.calls, [('ban', BAN, 99, True)])


class PickOrderTest(ChampSelectCase):
    """Auto pick over the events of one champ select; auto ban bans 60"""

    def setUp(self):
        super().setUp()
        self.configure(enableAutoSelectChampion=True, autoSelectChampion=[5, 99, 7],
                       enableAutoBanChampion=True, autoBanChampion=[60])

    async def test_pick_waits_for_the_ban(self):
        for shown in (0, 5):
            for empty in (False, True):
                with self.subTest(shown=shown, empty=empty):
                    self.configure(enableEmptyBan=empty)
                    ban = ('empty', BAN) if empty else ('ban', BAN, 60, True)
                    self.connector.calls.clear()
                    self.selection.reset()
                    await self.event(session(intent=shown))
                    await self.event(session(intent=shown, intents=[30]))
                    await self.event(session([5], intents=[30]))
                    self.assertEqual(self.connector.calls, [])
                    gate = self.connector.gate = asyncio.Event()
                    await self.wake()
                    await self.event(session([5]))
                    self.assertEqual(self.connector.calls, [ban])
                    gate.set()
                    self.connector.gate = None
                    await settle()
                    await self.event(session([5, 60], banning=False, picking=True))
                    self.assertEqual(self.connector.calls, [ban, ('pick', PICK, 99, None)])

    async def test_pick_does_not_wait_once_the_own_ban_is_done(self):
        # by hand during the delay, or by a request the client has not answered yet
        data = session([60], banning=False)
        data['actions'][0].append({'id': 21, 'actorCellId': 1, 'type': 'ban', 'championId': 0,
                                   'isInProgress': True, 'completed': False})
        for byHand in (True, False):
            with self.subTest(byHand=byHand):
                self.connector.calls.clear()
                self.selection.reset()
                await self.event(session())
                if not byHand:
                    gate = self.connector.gate = asyncio.Event()
                    self.addCleanup(gate.set)
                    await self.wake()
                    self.assertEqual(self.connector.calls, [('ban', BAN, 60, True)])
                    self.connector.calls.clear()
                await self.event(data)
                self.assertEqual(self.connector.calls, [('pick', PICK, 5, None)])

    async def test_other_requests_do_not_wait_for_the_ban(self):
        self.configure(autoAcceptCeilSwap=True)
        await self.event(session())
        await self.event(session(swaps=[8]))
        self.sleeping.pop().set()
        await settle()
        self.assertEqual(self.connector.calls, [('swap', 8)])

    async def test_a_shown_champion_that_is_banned_gives_way_to_the_next(self):
        done = dict(banning=False)
        for cleared in (True, False):  # does the client still report the banned champion as shown?
            with self.subTest(cleared=cleared):
                self.connector.calls.clear()
                self.selection.reset()
                await self.event(session(phase='PLANNING'))
                await self.event(session(intent=5, **done))
                self.assertEqual(self.connector.calls, [('pick', PICK, 5, None)])
                self.connector.calls.clear()

                for _ in range(2):
                    await self.event(session([5], intent=0 if cleared else 5, **done))
                await self.event(session([5], intent=99, **done))
                self.assertEqual(self.connector.calls, [('pick', PICK, 99, None)])

                await self.event(session([5], [99], intent=0 if cleared else 99, **done))
                await self.event(session([5], [99], intent=7, **done))
                self.assertEqual(self.connector.calls[1:], [('pick', PICK, 7, None)])

                for _ in range(2):
                    await self.event(session([5, 7], [99], **done))
                self.assertEqual(len(self.connector.calls), 2)

    async def test_a_champion_shown_by_hand_is_left_alone_until_it_is_banned(self):
        done = dict(banning=False)
        await self.event(session(intent=40, **done))
        await self.event(session(intent=41, **done))
        await self.event(session([5, 40], **done))
        await self.event(session([5, 40], champion=41, **done))
        self.assertEqual(self.connector.calls, [])
        await self.event(session([5, 40, 41], **done))
        self.assertEqual(self.connector.calls, [('pick', PICK, 99, None)])

    async def test_an_event_that_waited_with_nothing_to_ban_uses_the_newest_session(self):
        for shown, expected in ((0, [('pick', PICK, 99, None)]), (40, [])):
            with self.subTest(shown=shown):
                self.configure(autoBanChampion=[])
                self.connector.calls.clear()
                self.selection.reset()
                await self.event(session())
                await self.event(session([5], intent=shown))
                await self.wake()
                self.assertEqual(self.connector.calls, expected)


class PageOrderTest(ChampSelectCase):
    async def test_an_event_that_waited_does_not_bring_back_an_old_order(self):
        self.configure(enableAutoBanChampion=True, autoBanChampion=[])
        old, new = session(), session(intents=[30])
        await self.event(old)
        self.page.updateAllySummonersOrder.assert_not_called()
        await self.event(new)
        await self.wake()
        self.page.updateAllySummonersOrder.assert_called_once_with(new['myTeam'])

    async def test_hidden_teammates_reach_the_page_with_their_players(self):
        icons = self.page.updateAllyIcon = mock.AsyncMock()
        self.window._allyPairs = {'code': 'p'}
        self.window._allyGameInfoCache = {'p': {'summonerId': 7}}
        data = session(intents=[30])
        data['myTeam'][1] |= {'puuid': '', 'summonerId': 0, 'nameVisibilityType': 'HIDDEN',
                              'obfuscatedPuuid': 'code', 'championId': 64}
        await self.event(data)
        self.assertIs(self.window._allySlots, data['myTeam'])
        for call in (self.page.updateJunglers.mock_calls[0], icons.mock_calls[0],
                     self.page.updateAllySummonersOrder.mock_calls[0]):
            named = call.args[-1][1]
            self.assertEqual((named['puuid'], named['summonerId'], named['championId'], named['cellId']),
                             ('p', 7, 64, 1))

    async def test_an_event_that_waited_for_an_icon_does_not_either(self):
        download = asyncio.Event()

        async def updateAllyIcon(team):
            if team[0] is old['myTeam'][0]:
                await download.wait()

        self.page.updateAllyIcon = updateAllyIcon
        old, new = session(), session(intents=[30])
        await self.event(old)
        await self.event(new)
        download.set()
        await settle()
        self.page.updateAllySummonersOrder.assert_called_once_with(new['myTeam'])

    async def test_an_older_event_is_shown_when_the_newer_one_fails(self):
        download = asyncio.Event()

        async def updateAllyIcon(team):
            if team[0] is new['myTeam'][0]:
                raise RuntimeError('icon')
            await download.wait()

        self.page.updateAllyIcon = updateAllyIcon
        old, new = session(), session(intents=[30])
        await self.event(old)
        self.assertIsInstance((await self.event(new)).exception(), RuntimeError)
        download.set()
        await settle()
        self.page.updateAllySummonersOrder.assert_called_once_with(old['myTeam'])

    async def test_a_waiting_event_with_none_after_it_is_shown(self):
        self.configure(enableAutoBanChampion=True, autoBanChampion=[60])
        data = session()
        await self.event(data)
        await self.wake()
        self.assertEqual(self.connector.calls, [('ban', BAN, 60, True)])
        self.page.updateAllySummonersOrder.assert_called_once_with(data['myTeam'])


class OneRequestTest(ChampSelectCase):
    # action: handler, its done flag, session, the request it sends
    ACTIONS = {
        'ban': (cs.autoBan, 'isChampionBanned', session(), ('ban', BAN, 5, True)),
        'empty ban': (cs.autoBan, 'isChampionBanned', session(), ('empty', BAN)),
        'pick': (cs.autoPick, 'isChampionPicked', session(), ('pick', PICK, 5, None)),
        'show': (cs.autoShow, 'isChampionShowed', session(phase='PLANNING'), ('pick', PICK, 5, None)),
    }

    def prepare(self, name):
        self.configure(enableAutoBanChampion=True, enableEmptyBan=name == 'empty ban', autoBanChampion=[5],
                       enableAutoSelectChampion=True, autoSelectChampion=[5])
        self.connector.calls.clear()
        self.connector.gate = self.connector.error = None
        self.selection = cs.ChampionSelection()
        return self.ACTIONS[name]

    async def test_events_while_it_waits_send_nothing_more(self):
        for name in self.ACTIONS:
            with self.subTest(action=name):
                func, flag, data, request = self.prepare(name)
                gate = self.connector.gate = asyncio.Event()
                first = self.start(func, data)
                await settle()
                second = self.start(func, data)
                await settle()
                await self.wake()  # the ban delay is over, the request is under way
                third = self.start(func, data)
                await settle()
                await self.wake()
                gate.set()
                await settle()
                self.assertEqual(self.connector.calls, [request])
                self.assertTrue(first.result())
                self.assertFalse(second.result() or third.result())
                self.assertTrue(getattr(self.selection, flag))

    async def test_a_failed_request_is_tried_again_by_the_next_event(self):
        for error in (RuntimeError(), RetryMaximumAttempts(), asyncio.CancelledError()):
            for name in self.ACTIONS:
                with self.subTest(action=name, error=error):
                    func, flag, data, request = self.prepare(name)
                    self.connector.error = error
                    task = self.start(func, data)
                    await settle()
                    await self.wake()
                    with self.assertRaises(type(error)):
                        task.result()
                    self.assertFalse(getattr(self.selection, flag))

                    self.connector.error = None
                    task = self.start(func, data)
                    await settle()
                    await self.wake()
                    self.assertTrue(task.result())
                    self.assertEqual(self.connector.calls, [request] * 2)
                    self.assertTrue(getattr(self.selection, flag))

    async def test_a_cancelled_delay_is_started_again_by_the_next_event(self):
        for name in ('ban', 'empty ban'):
            with self.subTest(action=name):
                func, flag, data, request = self.prepare(name)
                task = self.start(func, data)
                await settle()
                task.cancel()
                await settle()
                self.assertTrue(task.cancelled())
                self.assertEqual(self.connector.calls, [])
                self.start(func, data)
                await settle()
                await self.wake()
                self.assertEqual(self.connector.calls, [request])

    async def test_a_ban_with_nothing_to_ban_is_tried_again_by_the_next_event(self):
        self.configure(enableAutoBanChampion=True, pretentBan=True, autoBanChampion=[5])
        for name, answer in (('no team', {'errorCode': 'RPC_ERROR'}), ('banned', session([5])),
                             ('a teammate wants it', session(intents=[5]))):
            with self.subTest(name):
                self.connector.calls.clear()
                self.connector.session = answer
                self.selection = cs.ChampionSelection()
                task = self.start(cs.autoBan, session())
                await settle()
                await self.wake()
                self.assertIsNone(task.result())
                self.assertEqual(self.connector.calls, [])

                self.connector.session = session()
                self.start(cs.autoBan, session())
                await settle()
                await self.wake()
                self.assertEqual(self.connector.calls, [('ban', BAN, 5, True)])

    async def test_lock_in_works_for_the_first_player_of_the_blue_team(self):
        self.configure(enableAutoSelectTimeoutCompleted=True)
        data = session(cell=0, champion=5, banning=False, picking=True)
        self.connector.session = data
        task = self.start(cs.autoComplete, data)
        await settle()
        await self.wake()
        self.assertTrue(task.result())
        self.assertEqual(self.connector.calls, [('pick', PICK, 5, True)])

    async def test_lock_in_stops_when_the_champ_select_is_gone(self):
        self.configure(enableAutoSelectTimeoutCompleted=True)
        for cell in (0, 1):
            for answer in ({'errorCode': 'RPC_ERROR', 'httpStatus': 404}, {}):
                with self.subTest(cell=cell, answer=answer):
                    self.selection.reset()
                    self.connector.session = answer
                    task = self.start(cs.autoComplete, session(cell=cell, champion=5, banning=False, picking=True))
                    await settle()
                    await self.wake()
                    self.assertIsNone(task.result())
                    self.assertEqual(self.connector.calls, [])

    async def test_lock_in_does_nothing_without_a_cell(self):
        self.configure(enableAutoSelectTimeoutCompleted=True)
        self.assertIsNone(await cs.autoComplete({'actions': []}, self.selection))
        self.assertFalse(self.selection.isChampionPickedCompleted)


class NextChampSelectTest(ChampSelectCase):
    """ChampionSelection.reset() while a call of the previous champ select waits"""

    async def test_a_waiting_action_is_dropped(self):
        self.configure(enableAutoSelectTimeoutCompleted=True, autoAcceptCeilSwap=True,
                       autoAcceptChampTrade=True, enableAutoBanChampion=True, autoBanChampion=[5])
        lockIn = session(cell=1, champion=5, banning=False, picking=True)
        for name, func, data, settings, answer in (
                ('ban', cs.autoBan, session(), {}, None),
                ('friendly ban', cs.autoBan, session(), {'pretentBan': True}, session()),
                ('friendly ban, empty team', cs.autoBan, session(), {'pretentBan': True}, {}),
                ('empty ban', cs.autoBan, session(), {'enableEmptyBan': True}, None),
                ('lock in', cs.autoComplete, lockIn, {}, lockIn),
                ('swap', cs.autoSwap, session(swaps=[8]), {}, None),
                ('trade', cs.autoTrade, session(trades=[9]), {}, None)):
            with self.subTest(action=name):
                self.configure(**{'pretentBan': False, 'enableEmptyBan': False, **settings})
                self.connector.session = answer
                self.connector.calls.clear()
                self.selection.reset()
                task = self.start(func, data)
                await settle()
                self.selection.reset()
                self.selection.isChampionBanned = self.selection.isChampionPickedCompleted = True
                await self.wake()
                self.assertEqual(self.connector.calls, [])
                self.assertTrue(self.selection.isChampionBanned)
                self.assertTrue(self.selection.isChampionPickedCompleted)
                self.assertTrue(task.result(), 'the rest of the old event would run')

    async def test_a_request_that_ends_later_keeps_the_new_flags(self):
        self.configure(enableAutoSelectChampion=True, autoSelectChampion=[5], enableAutoBanChampion=True,
                       autoBanChampion=[5], autoAcceptCeilSwap=True)
        for error in (None, RuntimeError()):
            for func, flag, data in ((cs.autoBan, 'isChampionBanned', session()),
                                     (cs.autoPick, 'isChampionPicked', session()),
                                     (cs.autoShow, 'isChampionShowed', session()),
                                     (cs.autoSwap, 'isChampionPickedCompleted', session(swaps=[8]))):
                for value in (False, True):
                    with self.subTest(func=func.__name__, error=error, value=value):
                        self.selection.reset()
                        self.connector.calls.clear()
                        self.connector.error = error
                        gate = self.connector.gate = asyncio.Event()
                        task = self.start(func, data)
                        await settle()
                        await self.wake()
                        self.assertEqual(len(self.connector.calls), 1)
                        self.selection.reset()
                        setattr(self.selection, flag, value)
                        gate.set()
                        await settle()
                        self.assertIs(task.exception(), error)
                        self.assertIs(getattr(self.selection, flag), value)

    async def test_the_old_event_does_not_go_on_to_its_other_actions(self):
        self.configure(enableAutoBanChampion=True, autoBanChampion=[5], enableAutoSelectChampion=True,
                       autoSelectChampion=[5])
        task = await self.event(session())
        self.selection.reset()
        await self.wake()
        self.assertTrue(task.done())
        self.assertIsNone(task.exception())
        self.assertEqual(self.connector.calls, [])
        self.assertFalse(self.selection.isChampionPicked)


class OpggBuildSignalTest(ChampSelectCase):
    async def test_mode_and_lane_of_the_locked_champion(self):
        shown = []
        signalBus.toOpggBuildInterface.connect(lambda *args: shown.append(args))
        self.addCleanup(signalBus.toOpggBuildInterface.disconnect)
        done = dict(champion=5, banning=False, picked=True)
        pair = session(lane='', **done)
        pair['myTeam'] = pair['myTeam'][:2]
        for data, expected in (
                (session(lane='top', **done), (5, 'ranked', 'TOP')),
                (session(lane='jungle', **done), (5, 'ranked', 'JUNGLE')),
                (session(lane='middle', **done), (5, 'ranked', 'MID')),
                (session(lane='bottom', **done), (5, 'ranked', 'ADC')),
                (session(lane='utility', **done), (5, 'ranked', 'SUPPORT')),
                (session(lane='', **done), (5, '', '')),
                (session(lane='', benchEnabled=True, **done), (5, 'aram', '')),
                (pair, (5, 'arena', ''))):
            with self.subTest(expected=expected):
                shown.clear()
                self.selection.reset()
                self.assertTrue(await cs.showOpggBuild(data, self.selection))
                self.assertFalse(await cs.showOpggBuild(data, self.selection))
                self.assertEqual(shown, [expected])


class OpggWindowLaneTest(unittest.IsolatedAsyncioTestCase):
    """The real OpggWindow on a plain QWidget: its native frame needs a desktop"""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.loads = []
        self.lanes = {'TOP', 'JUNGLE', 'MID', 'ADC', 'SUPPORT'}
        self.waits = False
        self.error = None

        def frame(window, parent=None):
            QWidget.__init__(window)
            window.titleBar = QWidget(window)
            layout = window.titleBar.hBoxLayout = QHBoxLayout(window.titleBar)
            layout.addStretch()
            layout.addStretch()

        async def getChampionBuild(region, mode, championId, position, tier):
            # a build in opgg's cache is returned without giving way to other tasks
            self.loads.append((championId, mode, position))
            if self.waits:
                await settle()
            if self.error:
                raise self.error
            if mode == 'ranked' and position not in self.lanes:
                position = min(self.lanes)
            return {'data': {'summary': {'position': position, 'championId': championId}}, 'version': '16.1'}

        async def getTierList(region, mode, tier):
            if self.error:
                raise self.error
            return {'data': dict.fromkeys(self.lanes, []) if mode == 'ranked' else [], 'version': '16.1'}

        self.enterContext(mock.patch.object(ow.OpggWindowBase, '__init__', frame))
        self.enterContext(mock.patch.object(ow, 'opgg', SimpleNamespace(
            getChampionBuild=getChampionBuild, getTierList=getTierList)))
        for item in (cfg.opggRegion, cfg.opggTier, cfg.opggPosition):
            self.addCleanup(setattr, item, 'value', item.value)
        self.window = ow.OpggWindow()
        self.window.buildInterface.updateInterface = mock.Mock()
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(signalBus.toOpggBuildInterface.disconnect,
                        self.window._OpggWindow__toChampionBuildInterface)

    async def ask(self, *args):
        self.loads.clear()
        signalBus.toOpggBuildInterface.emit(*args)
        for _ in range(5):
            await settle()
        self.assertIs(self.window.stackedWidget.currentWidget(),
                      self.window.errorInterface if self.error else self.window.buildInterface)
        return self.loads

    def filters(self):
        return self.window.modeComboBox.currentData(), self.window.positionComboBox.currentData()

    def shown(self):
        """Champion and lane of the build on the page"""
        summary = self.window.buildInterface.updateInterface.call_args.args[0]['summary']
        return summary['championId'], summary['position']

    async def choose(self, comboBox, data):
        """Pick a filter by hand"""
        comboBox.setCurrentIndex(comboBox.findData(data))
        for _ in range(5):
            await settle()

    async def test_mode_and_lane_change_with_one_load(self):
        for self.waits in (False, True):
            with self.subTest(waits=self.waits):
                await self.ask(5, 'aram', '')
                self.assertEqual(await self.ask(6, 'ranked', 'SUPPORT'), [(6, 'ranked', 'SUPPORT')])
                self.assertEqual(self.filters(), ('ranked', 'SUPPORT'))
                await self.ask(5, 'ranked', 'MID')

    async def test_the_same_champion_in_another_lane_loads_that_lane(self):
        await self.ask(5, 'ranked', 'MID')
        self.assertEqual(await self.ask(5, 'ranked', 'TOP'), [(5, 'ranked', 'TOP')])
        self.assertEqual(self.filters(), ('ranked', 'TOP'))
        self.assertEqual(await self.ask(5, 'ranked', 'TOP'), [])
        self.assertEqual(await self.ask(5, '', ''), [])

    async def test_a_lane_without_data_shows_the_lane_op_gg_has_with_one_load(self):
        self.lanes = {'ADC'}
        for self.waits in (False, True):
            with self.subTest(waits=self.waits):
                self.assertEqual(await self.ask(5, 'ranked', 'TOP'), [(5, 'ranked', 'TOP')])
                self.assertEqual(self.filters(), ('ranked', 'ADC'))

    async def test_a_filter_chosen_by_hand_still_loads(self):
        await self.ask(5, 'ranked', 'MID')
        self.loads.clear()
        await self.choose(self.window.positionComboBox, 'TOP')
        self.assertEqual(self.loads, [(5, 'ranked', 'TOP')])
        self.assertEqual(await self.ask(5, 'ranked', 'TOP'), [])

    async def test_a_filter_changed_on_the_tier_page_does_not_hide_an_old_build(self):
        window = self.window
        for comboBox, data, request in (
                (window.positionComboBox, 'TOP', (5, 'ranked', 'TOP')),
                (window.modeComboBox, 'aram', (5, 'aram', '')),
                (window.regionComboBox, 'na', (5, 'ranked', 'MID')),
                (window.tierComboBox, 'gold_plus', (5, 'ranked', 'MID'))):
            with self.subTest(data=data):
                await self.ask(5, 'ranked', 'MID')
                window.setCurrentInterface(window.tierInterface)
                before = comboBox.currentData()
                self.assertNotEqual(before, data)
                await self.choose(comboBox, data)
                self.assertIs(window.stackedWidget.currentWidget(), window.tierInterface)
                self.assertEqual(len(await self.ask(*request)), 1)
                window.setCurrentInterface(window.tierInterface)
                self.assertEqual(await self.ask(*request), [])
                await self.choose(comboBox, before)

    async def test_a_build_that_failed_to_load_is_loaded_by_the_next_request(self):
        await self.ask(5, 'ranked', 'MID')
        self.error = ConnectionError()
        await self.ask(7, 'ranked', 'MID')
        self.assertEqual(self.shown(), (5, 'MID'))
        self.error = None
        self.assertEqual(await self.ask(7, 'ranked', 'MID'), [(7, 'ranked', 'MID')])
        self.assertEqual(self.shown(), (7, 'MID'))

    async def test_a_locked_champion_opens_its_build_after_the_tier_list_failed(self):
        window = self.window
        window.setCurrentInterface(window.tierInterface)
        self.error = ConnectionError()
        await self.choose(window.regionComboBox, 'na')
        self.assertIs(window.stackedWidget.currentWidget(), window.errorInterface)
        self.error = None
        self.assertEqual(await self.ask(5, 'ranked', 'MID'), [(5, 'ranked', 'MID')])

    async def test_a_filter_chosen_on_the_error_page_loads_the_page_that_failed(self):
        window = self.window
        for page in (window.tierInterface, window.buildInterface):
            with self.subTest(page=type(page).__name__):
                self.error = None
                await self.ask(5, 'ranked', 'MID')
                window.setCurrentInterface(page)
                self.error = ConnectionError()
                await self.choose(window.regionComboBox, 'na')
                self.assertIs(window.stackedWidget.currentWidget(), window.errorInterface)
                self.error = None
                await self.choose(window.regionComboBox, 'global')
                self.assertIs(window.stackedWidget.currentWidget(), page)

    async def test_the_last_of_two_quick_requests_is_shown(self):
        await self.ask(5, 'ranked', 'MID')
        self.waits = True
        signalBus.toOpggBuildInterface.emit(6, 'ranked', 'MID')
        await realSleep(0)
        self.assertEqual(await self.ask(5, 'ranked', 'MID'), [(5, 'ranked', 'MID')])
        self.assertEqual(self.shown(), (5, 'MID'))


if __name__ == "__main__":
    unittest.main()
