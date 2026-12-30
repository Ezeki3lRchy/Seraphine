import unittest
from types import SimpleNamespace

from app.lol.client_actions import (ClientActions, ClientChanged, _EVENTS, _FRIENDS, _GROUPS,
                                    _HISTORY, _MISSIONS, _SUMMONER)

A = 'friend-a'
B = 'friend-b'
C = 'friend-c'


def friend(key, name, puuid=None):
    return {'id': key + '@na1.pvp.net', 'puuid': puuid or key, 'gameName': name,
            'gameTag': 'NA1', 'groupId': 0}


def mission(*group_names):
    return {'id': 'reward-1', 'title': 'Mission A', 'status': 'SELECT_REWARDS',
            'rewardStrategy': {'selectMinGroupCount': 1, 'selectMaxGroupCount': 1},
            'rewards': [{'rewardGroup': key, 'description': label, 'rewardFulfilled': False,
                         'rewardGroupSelected': False} for key, label in group_names]}


def event(key, count):
    return {'eventId': key, 'eventInfo': {'eventName': key.title(), 'unclaimedRewardCount': count}}


def track(*choices):
    return {'rewardOptions': [{'rewardGroupId': key, 'rewardName': title, 'state': 'Unselected',
                               'selected': False} for key, title in choices]}


class Response:
    def __init__(self, data=None, status=200, error=None):
        self.data = data
        self.status = status
        self.error = error

    async def __aenter__(self):
        if self.error:
            raise self.error
        return self

    async def __aexit__(self, *_):
        pass

    async def json(self):
        return self.data

    async def read(self):
        return b''


class Session:
    def __init__(self, routes):
        self.routes = routes
        self.closed = False
        self.sent = []

    def request(self, method, path, **kwargs):
        self.sent.append((method, path, kwargs))
        result = self.routes.get((method, path), Response(status=404))
        return result() if callable(result) else result


class ClientActionsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.routes = {
            ('GET', _SUMMONER): Response({'puuid': 'me'}),
            ('GET', _FRIENDS): Response([friend(A, 'A'), friend(B, 'B'), friend(C, 'C')]),
            ('GET', _GROUPS): Response([{'id': 0, 'name': 'Duo'}]),
            ('GET', _MISSIONS): Response([mission(('one', 'Blue Essence'), ('one', 'Icon'), ('two', 'Reroll'))]),
            ('GET', _EVENTS): Response([]),
            ('PUT', '/lol-missions/v1/player/reward-1'): Response(status=204),
            ('DELETE', f'{_FRIENDS}/{A}@na1.pvp.net'): Response(status=204),
            ('DELETE', f'{_FRIENDS}/{B}@na1.pvp.net'): Response(status=204),
            ('DELETE', f'{_FRIENDS}/{C}@na1.pvp.net'): Response(status=204),
        }
        self.session = Session(self.routes)
        self.client = SimpleNamespace(lcuSess=self.session)
        self.actions = ClientActions(self.client)

    @property
    def writes(self):
        return [(method, path, kwargs['json']) for method, path, kwargs in self.session.sent if method != 'GET']

    async def test_invalidation_during_last_account_check_stops_event_and_mission_writes(self):
        self.routes['GET', _EVENTS] = Response([event('safe', 1)])
        prefix = f'{_EVENTS}/safe/reward-track'
        self.routes['GET', f'{prefix}/items'] = Response([track(('r1', 'A'))])
        self.routes['GET', f'{prefix}/bonus-items'] = Response([])
        self.routes['POST', f'{prefix}/claim-all'] = Response(status=204)
        entries = (await self.actions.rewards()).entries
        self.assertEqual({item.kind for item in entries}, {'event', 'mission'})
        for item in entries:
            calls = []

            def same_user():
                # The account reply is still current, but the dialog was invalidated
                # between the original confirmation and the final account recheck.
                calls.append(True)
                return Response({'puuid': 'me'})

            self.routes['GET', _SUMMONER] = same_user
            choices = ('two',) if item.kind == 'mission' else ()
            result = await self.actions.claim(item, choices, keep_going=lambda: len(calls) < 2)
            self.assertEqual(len(calls), 2)
            self.assertEqual(result.status, 'changed')
            self.assertEqual(self.writes, [])

    async def test_mission_uses_an_explicit_group_and_looks_up_fresh_state(self):
        data = await self.actions.rewards()
        self.assertEqual(self.writes, [])
        self.assertFalse(data.incomplete)
        reward, = data.entries
        self.assertEqual([(c.key, c.label) for c in reward.choices],
                         [('one', 'Blue Essence · Icon'), ('two', 'Reroll')])
        for invalid in ((), ('missing',), ('one', 'one'), ('one', 'two')):
            with self.assertRaises(ValueError):
                await self.actions.claim(reward, invalid)
        self.assertEqual(self.writes, [])
        self.assertEqual((await self.actions.claim(reward, ('two',))).status, 'ok')
        self.assertEqual(self.writes, [('PUT', '/lol-missions/v1/player/reward-1', {'rewardGroups': ['two']})])
        self.routes['GET', _MISSIONS] = Response([dict(mission(('two', 'Reroll')), status='FULFILLED')])
        self.assertEqual((await self.actions.claim(reward, ('two',))).status, 'changed')
        self.assertEqual(len(self.writes), 1)
        self.assertTrue(all(not kw['allow_redirects'] for _, _, kw in self.session.sent))

    async def test_paid_locked_malformed_and_completed_missions_are_not_offered(self):
        candidates = [
            dict(mission(('one', 'A')), id='paid', requiresPurchase=True),
            dict(mission(('one', 'A')), id='locked', locked=True),
            dict(mission(('one', 'A')), id='strategyless', rewardStrategy={}),
            dict(mission(('a/b', 'A')), id='bad-group'),
            dict(mission(('one', 'A')), id='..'),
            dict(mission(('one', 'A')), id='done', status='COMPLETED'),
            dict(mission(('one', 'A')), id='premium',
                 metadata={'npeRewardPack': {'premiumReward': True}}),
        ]
        self.routes['GET', _MISSIONS] = Response(candidates)
        self.assertEqual((await self.actions.rewards()).entries, ())
        self.assertEqual(self.writes, [])

    async def test_only_claim_all_with_a_count_matched_unambiguous_preview(self):
        self.routes['GET', _MISSIONS] = Response([])
        self.routes['GET', _EVENTS] = Response([event('safe', 2), event('ambiguous', 1), event('partial', 2)])
        for key, offer in (('safe', track(('r1', 'A'))),
                           ('ambiguous', track(('r1', 'A'), ('r2', 'B'))),
                           ('partial', track(('r1', 'A')))):
            prefix = f'{_EVENTS}/{key}/reward-track'
            self.routes['GET', f'{prefix}/items'] = Response([offer])
            self.routes['GET', f'{prefix}/bonus-items'] = Response(
                [track(('r2', 'B'))] if key == 'safe' else [])
            self.routes['POST', f'{prefix}/claim-all'] = Response(status=204)
        data = await self.actions.rewards()
        self.assertTrue(data.incomplete)
        safe, = data.entries
        self.assertEqual([choice.label for choice in safe.choices], ['A', 'B'])
        self.assertEqual(self.writes, [])
        with self.assertRaises(ValueError):
            await self.actions.claim(safe, ('r1',))
        self.assertEqual((await self.actions.claim(safe, ())).status, 'ok')
        self.assertEqual(self.writes, [('POST', f'{_EVENTS}/safe/reward-track/claim-all', None)])
        self.routes['GET', f'{_EVENTS}/safe/reward-track/bonus-items'] = Response([])
        self.assertEqual((await self.actions.claim(safe, ())).status, 'changed')
        self.assertEqual(len(self.writes), 1)

    async def test_dropped_response_never_replays_a_confirmed_action(self):
        import aiohttp
        from aiohttp import web
        from aiohttp.test_utils import TestServer

        received = []

        async def current(request):
            return web.json_response({'puuid': 'me'})

        async def lose_reply(request):
            await request.read()
            received.append(request.method)
            # The write took effect, but the connection died before its reply.
            request.transport.close()
            return web.Response(status=204)

        app = web.Application()
        app.router.add_get(_SUMMONER, current)
        app.router.add_route('*', '/action', lose_reply)
        async with TestServer(app, host='127.0.0.1') as server:
            async with aiohttp.ClientSession(base_url=server.make_url('/'),
                                             timeout=aiohttp.ClientTimeout(total=5)) as session:
                actions = ClientActions(SimpleNamespace(lcuSess=session))
                for method in ('PUT', 'DELETE', 'POST'):
                    with self.subTest(method=method):
                        received.clear()
                        result = await actions._write(method, '/action', 'Selected')
                        self.assertEqual(result.status, 'unconfirmed')
                        self.assertEqual(received, [method])

    async def test_retry_after_one_lost_claim_refreshes_before_it_may_submit(self):
        reward, = (await self.actions.rewards()).entries
        self.routes['PUT', '/lol-missions/v1/player/reward-1'] = Response(error=TimeoutError())
        self.assertEqual((await self.actions.claim(reward, ('two',))).status, 'unconfirmed')
        self.assertEqual(len(self.writes), 1)
        self.routes['GET', _MISSIONS] = Response([])
        self.assertEqual((await self.actions.claim(reward, ('two',))).status, 'changed')
        self.assertEqual(len(self.writes), 1)

    async def test_friend_membership_must_match_puuid_and_active_account(self):
        selected = (await self.actions.friends()).entries
        self.assertEqual([f.group for f in selected], ['Duo'] * 3)
        self.routes['GET', _FRIENDS] = Response([friend(A, 'A'), friend(B, 'B', 'replacement')])
        result = await self.actions.remove_friends(selected)
        self.assertEqual([(r.name, r.status) for r in result],
                         [('A#NA1', 'ok'), ('B#NA1', 'changed'), ('C#NA1', 'changed')])
        self.assertEqual(self.writes, [('DELETE', f'{_FRIENDS}/{A}@na1.pvp.net', None)])
        self.routes['GET', _SUMMONER] = Response({'puuid': 'someone-else'})
        self.assertEqual([r.status for r in await self.actions.remove_friends(selected)], ['changed'] * 3)
        self.assertEqual(len(self.writes), 1)

    async def test_session_change_in_a_recheck_never_dispatches_to_new_connection(self):
        selected = (await self.actions.friends()).entries
        new_session = Session({})

        def swap():
            self.client.lcuSess = new_session
            return Response({'puuid': 'me'})

        self.routes['GET', _SUMMONER] = swap
        result = await self.actions.remove_friends(selected)
        self.assertEqual([r.status for r in result], ['changed'] * 3)
        self.assertEqual(self.writes, [])
        self.assertEqual(new_session.sent, [])
        with self.assertRaises(ClientChanged):
            await self.actions.friends()

    async def test_friend_batch_reports_http_failure_then_stops_on_lost_reply(self):
        selected = (await self.actions.friends()).entries
        self.routes['DELETE', f'{_FRIENDS}/{A}@na1.pvp.net'] = Response(status=403)
        self.routes['DELETE', f'{_FRIENDS}/{B}@na1.pvp.net'] = Response(error=TimeoutError())
        result = await self.actions.remove_friends(selected)
        self.assertEqual([r.status for r in result], ['failed', 'unconfirmed', 'changed'])
        self.assertEqual([p for _, p, _ in self.writes],
                         [f'{_FRIENDS}/{A}@na1.pvp.net', f'{_FRIENDS}/{B}@na1.pvp.net'])

    async def test_stop_while_rechecking_the_owner_does_not_submit_the_write(self):
        selected = (await self.actions.friends()).entries
        keep_going = True

        def stop():
            nonlocal keep_going
            keep_going = False
            return Response({'puuid': 'me'})

        self.routes['GET', _FRIENDS] = lambda: (
            self.routes.update({('GET', _SUMMONER): stop}) or Response([friend(A, 'A'), friend(B, 'B')]))
        self.assertEqual([r.status for r in await self.actions.remove_friends(selected, lambda: keep_going)],
                         ['changed'] * 3)
        self.assertEqual(self.writes, [])

    async def test_recent_filter_uses_own_shared_rosters_and_latest_game_creation(self):
        history = {'games': {'games': [
            {'gameId': 123, 'gameCreation': 300, 'participantIdentities':
             [{'player': {'puuid': 'me'}}, {'player': {'puuid': A}}]},
            {'gameId': 124, 'gameCreation': 210, 'participantIdentities': [{'player': {'puuid': 'me'}}]},
            {'gameId': 123, 'gameCreation': 500, 'participantIdentities':
             [{'player': {'puuid': 'me'}}, {'player': {'puuid': A}}]},
            {'gameId': 125, 'gameCreation': 500, 'participantIdentities':
             [{'player': {'puuid': 'unknown'}}, {'player': {'puuid': C}}]},
        ]}}
        self.routes['GET', f'{_HISTORY}/me/matches'] = Response(history)
        details = []

        async def detail(game_id):
            details.append(game_id)
            if game_id == 124:
                return {'gameId': game_id, 'gameCreation': 210, 'participantIdentities':
                        [{'player': {'puuid': 'me'}}, {'player': {'puuid': A}}, {'player': {'puuid': B}}]}

        self.client.getGameDetailByGameIdQuietly = detail
        data = await self.actions.friends(include_recent=True)
        self.assertEqual(details, [124, 125])
        self.assertEqual(data.recent_games, 2)
        self.assertEqual({f.puuid: f.latest for f in data.entries}, {A: 300, B: 210, C: None})

    async def test_unsupported_recent_data_does_not_disable_friend_management(self):
        data = await self.actions.friends(include_recent=True)
        self.assertIsNone(data.recent_games)
        self.assertEqual([f.puuid for f in data.entries], [A, B, C])
        self.assertEqual(self.writes, [])
