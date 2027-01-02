"""Average rank of a game (app/lol/avg_rank.py, app/lol/opgg_history.py) and its line in the
career match row. Sources in order: OP.GG's at-the-time value, the ranks recorded when the
game started, an estimate from the players' current ranks."""
import asyncio
import datetime
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.lol import avg_rank, opgg_history

BOT = avg_rank.BOT_PUUID
FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "opgg_mcp_matches.json"


def stats(solo=None, flex=None):
    """a ranked-stats response; solo / flex are (tier, division) or None (unranked)"""
    def entry(rank):
        tier, division = rank or ('', 'NA')
        return {'tier': tier, 'division': division, 'leaguePoints': 0}
    return {'queueMap': {'RANKED_SOLO_5x5': entry(solo), 'RANKED_FLEX_SR': entry(flex)}}


def game(puuids, queueId=420, gameId=1, **extra):
    players = [{'puuid': p, 'teamId': 100 if i < (len(puuids) + 1) // 2 else 200}
               for i, p in enumerate(puuids)]
    return {'gameId': gameId, 'queueId': queueId, 'gameMode': 'CLASSIC', 'remake': False,
            'participants': players, **extra}


def opggText():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))['result']['content'][0]['text']


def stamp(iso):
    """an OP.GG created_at (the time a game ended) in ms"""
    return int(datetime.datetime.fromisoformat(iso).timestamp() * 1000)


class FakeConnector:
    def __init__(self, table, server=None):
        self.table = table
        self.server = server
        self.calls = []

    async def getRankedStatsByPuuidQuietly(self, puuid):
        self.calls.append(puuid)
        await asyncio.sleep(0)
        value = self.table.get(puuid)
        if isinstance(value, Exception):
            raise value
        return value


class RankValueTest(unittest.TestCase):

    def test_scale(self):
        self.assertEqual(avg_rank.rankValue('IRON', 'IV'), 0)
        self.assertEqual(avg_rank.rankValue('IRON', 'I'), 3)
        self.assertEqual(avg_rank.rankValue('gold', 'iv'), 12)
        self.assertEqual(avg_rank.rankValue('DIAMOND', 'I'), 27)
        self.assertEqual(avg_rank.rankValue('MASTER', 'NA'), 28)
        self.assertEqual(avg_rank.rankValue('GRANDMASTER', 'I'), 32)
        self.assertEqual(avg_rank.rankValue('CHALLENGER', ''), 36)

    def test_unranked_and_unknown(self):
        for tier in ('', None, 'NONE', 'UNRANKED', 'MYTHIC'):
            self.assertIsNone(avg_rank.rankValue(tier, 'I'), tier)
        # a tier without a usable division counts as its lowest division
        self.assertEqual(avg_rank.rankValue('GOLD', 'NA'), 12)

    def test_round_trip(self):
        for tier in avg_rank.TIERS:
            for division in avg_rank.DIVISIONS:
                value = avg_rank.rankValue(tier, division)
                self.assertEqual(avg_rank.rankFromValue(value), (tier, division))
        for tier in avg_rank.APEX:
            self.assertEqual(avg_rank.rankFromValue(avg_rank.rankValue(tier, 'NA')), (tier, ''))
        self.assertEqual(avg_rank.rankFromValue(30), ('MASTER', ''))
        self.assertEqual(avg_rank.rankFromValue(99), ('CHALLENGER', ''))
        self.assertEqual(avg_rank.rankFromValue(-3), ('IRON', 'IV'))

    def test_queue_key(self):
        self.assertEqual(avg_rank.queueRankKey(440), 'RANKED_FLEX_SR')
        for queueId in (420, 400, 430, 450, 1700, None):
            self.assertEqual(avg_rank.queueRankKey(queueId), 'RANKED_SOLO_5x5')

    def test_rank_values_of_bad_payloads(self):
        empty = {'RANKED_SOLO_5x5': None, 'RANKED_FLEX_SR': None}
        for payload in (None, {}, {'queueMap': None}, {'queueMap': []},
                        {'queueMap': {'RANKED_SOLO_5x5': None}}):
            self.assertEqual(avg_rank.rankValues(payload), empty)
        self.assertEqual(avg_rank.rankValues(stats(('GOLD', 'II'), ('MASTER', 'NA'))),
                         {'RANKED_SOLO_5x5': 14, 'RANKED_FLEX_SR': 28})


class AverageRankTest(unittest.TestCase):

    def test_average(self):
        # Gold IV (12) x 5 + Gold II (14) x 5 -> 13 = Gold III
        self.assertEqual(avg_rank.averageRank([12] * 5 + [14] * 5),
                         {'tier': 'GOLD', 'division': 'III', 'players': 10, 'total': 10})

    def test_unranked_players_are_left_out(self):
        self.assertEqual(avg_rank.averageRank([None, 16, None, 20]),
                         {'tier': 'PLATINUM', 'division': 'II', 'players': 2, 'total': 4})

    def test_one_ranked_player_is_enough(self):
        self.assertEqual(avg_rank.averageRank([None] * 9 + [27]),
                         {'tier': 'DIAMOND', 'division': 'I', 'players': 1, 'total': 10})

    def test_nobody_ranked(self):
        self.assertIsNone(avg_rank.averageRank([None] * 10))
        self.assertIsNone(avg_rank.averageRank([]))

    def test_apex(self):
        self.assertEqual(avg_rank.averageRank([28, 32, 36])['tier'], 'GRANDMASTER')
        self.assertEqual(avg_rank.averageRank([27, 28])['tier'], 'MASTER')  # 27.5 rounds to 28


class CandidateTest(unittest.TestCase):
    P = [f"p{i}" for i in range(10)]

    def test_matchmade_queues(self):
        for queueId in (420, 440, 400, 430, 450, 490, 1700, 900):
            self.assertEqual(avg_rank.gamePuuids(game(self.P, queueId)), self.P, queueId)

    def test_not_shown(self):
        self.assertEqual(avg_rank.gamePuuids(None), [])
        self.assertEqual(avg_rank.gamePuuids(game(self.P, remake=True)), [])
        for queueId in (0, 3100, 3140, 2000, 830, 840, 850, 870, 880, 890, None):
            self.assertEqual(avg_rank.gamePuuids(game(self.P, queueId)), [], queueId)
        self.assertEqual(avg_rank.gamePuuids(game(self.P, 9999, gameMode='PRACTICETOOL')), [])
        self.assertEqual(avg_rank.gamePuuids(game([], 420)), [])
        self.assertEqual(avg_rank.gamePuuids(game(self.P, participants=None)), [])
        # the practice tool row of the screenshot: one player, one team
        self.assertEqual(avg_rank.gamePuuids(game(['me'], 9999)), [])

    def test_bots_and_missing_puuids(self):
        self.assertEqual(avg_rank.gamePuuids(game(self.P[:9] + [BOT])), [])
        self.assertEqual(avg_rank.gamePuuids(game(self.P[:9] + [None])), [])
        self.assertEqual(avg_rank.gamePuuids(game(self.P[:9] + [''])), [])


class _StateMixin:
    """fresh module state: rank cache, snapshot and average rank stores in a temp dir, OP.GG cache"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, value in (('_ranks', {}), ('_pending', {}), ('_semaphore', None),
                            ('_store', None),
                            ('storePath', os.path.join(folder.name, 'game_ranks.json')),
                            ('_rankStore', None),
                            ('rankStorePath', os.path.join(folder.name, 'game_avg_ranks.json'))):
            patcher = mock.patch.object(avg_rank, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(opgg_history._cache, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self, table, server=None):
        fake = FakeConnector(table, server)
        patcher = mock.patch.object(avg_rank, 'connector', fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake


class EstimateTest(_StateMixin, unittest.TestCase):
    """no OP.GG value and no snapshot: the players' current ranks"""

    def test_queue_decides_which_rank_is_used(self):
        self.connect({'a': stats(('GOLD', 'IV'), ('DIAMOND', 'I')),
                      'b': stats(('GOLD', 'II'), None)})
        solo, flex, normal = game(['a', 'b'], 420, 1), game(['a', 'b'], 440, 2), \
            game(['a', 'b'], 430, 3)
        asyncio.run(avg_rank.attachAverageRanks([solo, flex, normal]))
        self.assertEqual(solo['avgRank'], {'tier': 'GOLD', 'division': 'III', 'players': 2,
                                           'total': 2, 'source': 'estimate'})
        self.assertEqual(flex['avgRank'], {'tier': 'DIAMOND', 'division': 'I', 'players': 1,
                                           'total': 2, 'source': 'estimate'})
        self.assertEqual(normal['avgRank'], solo['avgRank'])

    def test_each_player_is_looked_up_once(self):
        fake = self.connect({p: stats(('SILVER', 'I')) for p in 'abcd'})
        games = [game(['a', 'b', 'c'], gameId=1), game(['a', 'b', 'd'], gameId=2)]
        seen = []
        asyncio.run(avg_rank.attachAverageRanks(games, seen.append))
        self.assertEqual(sorted(fake.calls), ['a', 'b', 'c', 'd'])
        self.assertEqual(sorted(g['gameId'] for g in seen), [1, 2])
        # a second page with the same players: served from the cache, checked games skipped
        again = game(['a', 'd'], gameId=3)
        asyncio.run(avg_rank.attachAverageRanks(games + [again]))
        self.assertEqual(len(fake.calls), 4)
        self.assertEqual(again['avgRank']['tier'], 'SILVER')

    def test_cache_expires(self):
        fake = self.connect({'a': stats(('SILVER', 'I')), 'b': stats(('SILVER', 'I'))})
        asyncio.run(avg_rank.attachAverageRanks([game(['a', 'b'])]))
        with mock.patch.object(avg_rank, 'RANK_TTL', -1):
            asyncio.run(avg_rank.attachAverageRanks([game(['a', 'b'], gameId=2)]))
        self.assertEqual(len(fake.calls), 4)

    def test_failed_lookups_are_left_out_and_not_cached(self):
        fake = self.connect({'a': stats(('GOLD', 'I')), 'b': None})
        g = game(['a', 'b'])
        asyncio.run(avg_rank.attachAverageRanks([g]))
        self.assertEqual(g['avgRank'], {'tier': 'GOLD', 'division': 'I', 'players': 1,
                                        'total': 2, 'source': 'estimate'})
        self.assertTrue(g['avgRankChecked'])
        asyncio.run(avg_rank.attachAverageRanks([game(['a', 'b'], gameId=2)]))
        self.assertEqual(fake.calls.count('a'), 1)
        self.assertEqual(fake.calls.count('b'), 2)

    def test_every_lookup_failed_is_retried_next_time(self):
        fake = self.connect({})
        g = game(['a', 'b'])
        seen = []
        asyncio.run(avg_rank.attachAverageRanks([g], seen.append))
        self.assertNotIn('avgRank', g)
        self.assertFalse(g['avgRankChecked'])
        self.assertEqual(seen, [])
        fake.table.update(a=stats(('IRON', 'IV')), b=stats())
        asyncio.run(avg_rank.attachAverageRanks([g], seen.append))
        self.assertEqual(g['avgRank']['tier'], 'IRON')
        self.assertEqual(seen, [g])

    def test_nobody_ranked_and_excluded_games(self):
        fake = self.connect({'a': stats(), 'b': stats()})
        unranked, custom, remake = game(['a', 'b'], gameId=1), game(['a', 'b'], 0, 2), \
            game(['a', 'b'], gameId=3, remake=True)
        seen = []
        asyncio.run(avg_rank.attachAverageRanks([unranked, custom, remake, None], seen.append))
        for g in (unranked, custom, remake):
            self.assertNotIn('avgRank', g)
            self.assertTrue(g['avgRankChecked'])
        self.assertEqual(seen, [])
        self.assertEqual(sorted(fake.calls), ['a', 'b'])  # nothing asked for the excluded games

    def test_an_exception_is_logged_by_type_name_only(self):
        self.connect({'a': RuntimeError("token=secret"), 'b': stats(('GOLD', 'I'))})
        g, other = game(['a', 'b'], gameId=1), game(['b', 'c'], gameId=2)
        with mock.patch.object(avg_rank.logger, 'warning') as warning:
            asyncio.run(avg_rank.attachAverageRanks([g, other]))
        self.assertNotIn('avgRank', g)
        self.assertEqual(other['avgRank']['tier'], 'GOLD')
        text = " ".join(str(call.args[0]) for call in warning.call_args_list)
        self.assertIn("RuntimeError", text)
        self.assertNotIn("secret", text)

    def test_cancelling_one_page_keeps_the_shared_lookup(self):
        async def run():
            gate = asyncio.Event()
            calls = []

            async def slow(puuid):
                calls.append(puuid)
                await gate.wait()
                return stats(('GOLD', 'I'))

            with mock.patch.object(avg_rank, 'connector',
                                   mock.Mock(getRankedStatsByPuuidQuietly=slow, server=None)):
                first = asyncio.ensure_future(avg_rank.attachAverageRanks([game(['a', 'b'])]))
                for _ in range(5):
                    await asyncio.sleep(0)
                second = game(['a', 'b'], gameId=2)
                later = asyncio.ensure_future(avg_rank.attachAverageRanks([second]))
                for _ in range(5):
                    await asyncio.sleep(0)
                first.cancel()
                gate.set()
                await later
                with self.assertRaises(asyncio.CancelledError):
                    await first
            return calls, second

        calls, second = asyncio.run(run())
        self.assertEqual(sorted(calls), ['a', 'b'])
        self.assertEqual(second['avgRank']['tier'], 'GOLD')


class OpggTextTest(unittest.TestCase):
    """the text format of OP.GG's MCP endpoint (the fixture is a response of the real service)"""

    def test_captured_response(self):
        entries = opgg_history.entriesFromText(opggText())
        self.assertEqual(len(entries), 5)
        first = entries[0]
        self.assertEqual((first['tier'], first['division']), ('GRANDMASTER', ''))
        self.assertEqual(first['championIds'], [3])
        self.assertEqual(first['duration'], 1011)
        self.assertEqual(first['createdAt'] * 1000, stamp("2026-10-17T01:53:14+09:00"))

    def text(self, games):
        return ("class R: data\nclass D: game_history\n"
                "class G: created_at,game_length_second,average_tier_info,participants\n"
                "class A: tier,division\nclass P: champion_id\n\n"
                f"R(D([{games}]))")

    def test_divisions_and_missing_tiers(self):
        entries = opgg_history.entriesFromText(self.text(
            'G("2026-01-02T03:04:05+00:00",1800,A("GOLD",4),[P(1)]),'
            'G("2026-01-02T04:04:05+00:00",900,None,[P(2)]),'
            'G("2026-01-02T05:04:05+00:00",900,A("emerald",1),[]),'
            'G("not a date",900,A("GOLD",2),[P(3)]),'
            'G("2026-01-02T06:04:05+00:00",null,A("WOOD",2),[P(4)]),'
            'G("2026-01-02T07:04:05+00:00",90,A("MASTER",1),[P(5),P(6)]),'
            'G("2026-01-02T08:04:05+00:00",null,A("GOLD",2),[P(7)]),'
            'G("2026-01-02T09:04:05+00:00","1800",A("GOLD",2),[P(8)]),'
            'G("2026-01-02T10:04:05+00:00",true,A("GOLD",2),[P(9)])'))
        # left out: no tier, no date, an unknown tier, and a length that is not a number
        self.assertEqual([(e['tier'], e['division'], e['championIds']) for e in entries],
                         [('GOLD', 'IV', [1]), ('EMERALD', 'I', []), ('MASTER', '', [5, 6])])
        self.assertEqual([e['duration'] for e in entries], [1800, 900, 90])

    def test_strings_with_escapes_and_brackets(self):
        parsed = opgg_history.parseText(
            'class A: name,list\n\nA("a \\"quoted\\", (b) [c]",[1,-2.5,true,"x"])')
        self.assertEqual(parsed, {'name': 'a "quoted", (b) [c]', 'list': [1, -2.5, True, 'x']})

    def test_bad_text_raises_value_error(self):
        for text in ("", "class A: x\n", "class A: x\n\nA(1", "class A: x\n\nB(1)",
                     "class A: x\n\nA(1) trailing", "class A: x\n\nA(1,2)",
                     "Summoner not found", "class A: x\n\nA(what)", "class A: x\n\nA(\"open"):
            with self.assertRaises(ValueError, msg=text):
                opgg_history.parseText(text)
        with self.assertRaises(ValueError):
            opgg_history.entriesFromText("class A: x\n\nA(1)")

    def test_regions(self):
        self.assertEqual(opgg_history.opggRegion('NA1'), 'NA')
        self.assertEqual(opgg_history.opggRegion('kr'), 'KR')
        self.assertEqual(opgg_history.opggRegion('EUN1'), 'EUNE')
        for server in ('HN1', 'HN10', 'BGP2', 'TJ100', 'PBE1', '', None):
            self.assertIsNone(opgg_history.opggRegion(server), server)

    def test_match_by_time_and_champion(self):
        entries = opgg_history.entriesFromText(opggText())
        ended = stamp("2026-10-17T01:32:01+09:00")
        # the game started 1452 s before OP.GG's created_at; the client's time is a little earlier
        created = ended - 1452_000
        hit = opgg_history.matchEntry(entries, {'timeStamp': created - 90_000, 'championId': 7})
        self.assertEqual(hit['duration'], 1452)
        # another champion, too far away in time, or no time: not this game
        self.assertIsNone(opgg_history.matchEntry(
            entries, {'timeStamp': created, 'championId': 8}))
        self.assertIsNone(opgg_history.matchEntry(
            entries, {'timeStamp': created + 11 * 60_000, 'championId': 7}))
        self.assertIsNone(opgg_history.matchEntry(
            entries, {'timeStamp': created - 11 * 60_000, 'championId': 7}))
        # the window is 600 s on each side of the start: 600 s away is this game, 601 s is not
        for edge in (-600_000, 600_000):
            hit = opgg_history.matchEntry(entries, {'timeStamp': created + edge, 'championId': 7})
            self.assertEqual(hit['duration'], 1452, edge)
        for outside in (-601_000, 601_000):
            self.assertIsNone(opgg_history.matchEntry(
                entries, {'timeStamp': created + outside, 'championId': 7}), outside)
        # the time the game ended is not the time of its row
        self.assertIsNone(opgg_history.matchEntry(
            entries, {'timeStamp': ended, 'championId': 7}))
        self.assertIsNone(opgg_history.matchEntry(entries, {'championId': 7}))
        self.assertIsNone(opgg_history.matchEntry([], {'timeStamp': created, 'championId': 7}))

    def test_the_nearest_game_wins(self):
        # started at 1000 s and at 1400 s
        entries = [{'createdAt': 1900, 'duration': 900, 'championIds': [1], 'tier': 'GOLD',
                    'division': 'I'},
                   {'createdAt': 3200, 'duration': 1800, 'championIds': [1], 'tier': 'IRON',
                    'division': 'I'}]
        self.assertEqual(opgg_history.matchEntry(
            entries, {'timeStamp': 1300_000, 'championId': 1})['tier'], 'IRON')
        self.assertEqual(opgg_history.matchEntry(
            entries, {'timeStamp': 1100_000, 'championId': 1})['tier'], 'GOLD')

    def test_the_next_game_on_the_same_champion_gets_its_own_value(self):
        # a measured case: a game on champion 81 ended after 2106 s, and the player's next game,
        # also on champion 81, was created 261 s later and lasted 1437 s
        ended = "2026-01-02T03:04:05+00:00"
        entries = opgg_history.entriesFromText(self.text(
            'G("2026-01-02T03:32:23+00:00",1437,A("GOLD",4),[P(81)]),'
            f'G("{ended}",2106,A("SILVER",1),[P(81)])'))
        self.assertEqual(entries[0]['createdAt'] - entries[1]['createdAt'], 261 + 1437)
        created = stamp(ended) + 261_000
        # also when the client's time is earlier than the start of the game
        for early in (0, 93_000):
            for order in (entries, entries[::-1]):
                hit = opgg_history.matchEntry(
                    order, {'timeStamp': created - early, 'championId': 81})
                self.assertEqual((hit['tier'], hit['division'], hit['duration']),
                                 ('GOLD', 'IV', 1437), early)
        hit = opgg_history.matchEntry(
            entries, {'timeStamp': stamp(ended) - 2106_000, 'championId': 81})
        self.assertEqual((hit['tier'], hit['division'], hit['duration']), ('SILVER', 'I', 2106))

    def test_a_game_of_another_length_is_not_the_rows_game(self):
        # OP.GG lists a remake of 200 s on champion 81 and not yet the player's next game, which
        # is on the same champion, was created 430 s after the remake started and lasted 1800 s
        ended = "2026-01-02T03:04:05+00:00"
        remake = opgg_history.entriesFromText(self.text(
            f'G("{ended}",200,A("SILVER",1),[P(81)])'))
        started = stamp(ended) - 200_000
        row = {'timeStamp': started + 430_000, 'championId': 81, 'durationSecs': 1800}
        self.assertIsNone(opgg_history.matchEntry(remake, row))
        # the row of the remake itself still gets the remake
        hit = opgg_history.matchEntry(
            remake, {'timeStamp': started - 30_000, 'championId': 81, 'durationSecs': 200})
        self.assertEqual((hit['tier'], hit['duration']), ('SILVER', 200))

        # once OP.GG lists both games, the row gets its own game, also when the start of the
        # remake is nearer to the row's time
        both = opgg_history.entriesFromText(self.text(
            'G("2026-01-02T03:38:15+00:00",1800,A("GOLD",4),[P(81)]),'
            f'G("{ended}",200,A("SILVER",1),[P(81)])'))
        self.assertEqual(both[0]['createdAt'] - both[0]['duration'],
                         started / 1000 + 430 + 20)
        for order in (both, both[::-1]):
            hit = opgg_history.matchEntry(order, row)
            self.assertEqual((hit['tier'], hit['duration']), ('GOLD', 1800))
            late = dict(row, timeStamp=started + 200_000)
            hit = opgg_history.matchEntry(order, late)
            self.assertEqual((hit['tier'], hit['duration']), ('GOLD', 1800))

    def test_the_length_of_the_row_may_differ_by_120_seconds(self):
        # started at 1000 s
        entries = [{'createdAt': 2800, 'duration': 1800, 'championIds': [1], 'tier': 'GOLD',
                    'division': 'I'}]

        def hit(secs):
            return opgg_history.matchEntry(
                entries, {'timeStamp': 1000_000, 'championId': 1, 'durationSecs': secs})

        for secs in (1800, 1700, 1900, 1680, 1920, 1800.5):
            self.assertEqual(hit(secs)['tier'], 'GOLD', secs)
        for secs in (1679, 1921, 200, 0):
            self.assertIsNone(hit(secs), secs)

    def test_a_row_without_a_length_is_matched_by_time_and_champion_alone(self):
        entries = [{'createdAt': 2800, 'duration': 1800, 'championIds': [1], 'tier': 'GOLD',
                    'division': 'I'}]
        row = {'timeStamp': 1000_000, 'championId': 1}
        self.assertEqual(opgg_history.matchEntry(entries, row)['tier'], 'GOLD')
        # a length that is not a number counts as no length
        for secs in (None, '200', True, [200]):
            self.assertEqual(
                opgg_history.matchEntry(entries, dict(row, durationSecs=secs))['tier'], 'GOLD',
                secs)


class FakeResponse:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self, content_type=None):
        return self.body


class FakeSession:
    def __init__(self, status=200, body=None):
        self.response = FakeResponse(status, body)
        self.posts = []

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        return self.response


class OpggFetchTest(unittest.TestCase):

    def setUp(self):
        patcher = mock.patch.dict(opgg_history._cache, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_refusal_stops_every_request_for_ten_minutes(self):
        self.enterContext(mock.patch.object(opgg_history, '_pausedUntil', 0.0))
        for status in (403, 429):
            opgg_history._pausedUntil = 0.0
            session = FakeSession(status=status, body={})
            for _ in range(3):
                with self.assertRaises(ValueError):
                    asyncio.run(opgg_history.fetchSeasonRanks("Some One", "TAG", "KR", session))
            self.assertEqual(len(session.posts), 1)
            self.assertTrue(opgg_history.paused())

    def test_request_and_cache(self):
        session = FakeSession(body=json.loads(FIXTURE.read_text(encoding="utf-8")))
        fetch = opgg_history.fetchAverageTiers
        entries = asyncio.run(fetch("Some One", "TAG", "KR", session))
        self.assertEqual(len(entries), 5)
        url, kwargs = session.posts[0]
        self.assertEqual(url, "https://mcp-api.op.gg/mcp")
        arguments = kwargs['json']['params']['arguments']
        self.assertEqual(kwargs['json']['params']['name'], "lol_list_summoner_matches")
        self.assertEqual((arguments['game_name'], arguments['tag_line'], arguments['region']),
                         ("Some One", "TAG", "KR"))
        self.assertIn("data.game_history[].average_tier_info.{division,tier}",
                      arguments['desired_output_fields'])
        # the same player again: no second request; another player: one more
        self.assertIs(asyncio.run(fetch("Some One", "TAG", "KR", session)), entries)
        asyncio.run(fetch("Other", "TAG", "KR", session))
        self.assertEqual(len(session.posts), 2)

    def test_failures_raise_and_are_not_cached(self):
        for session in (FakeSession(status=500, body={}),
                        FakeSession(body={'error': {'code': -32000}}),
                        FakeSession(body={'result': {'isError': True, 'content': []}}),
                        FakeSession(body={'result': {'content': []}}),
                        FakeSession(body={'result': {'content': [
                            {'type': 'text', 'text': 'Summoner not found'}]}}),
                        FakeSession(body=[])):
            with self.assertRaises(ValueError):
                asyncio.run(opgg_history.fetchAverageTiers("A", "B", "KR", session))
        self.assertEqual(opgg_history._cache, {})


class SourceTest(_StateMixin, unittest.TestCase):
    """OP.GG first, then the snapshot taken when the game started, then the estimate"""

    # created_at of the fixture's game on champion 7, which lasted 1452 s
    CREATED = "2026-10-17T01:32:01+09:00"

    def opgg(self, result):
        calls = []

        async def fetch(name, tagLine, region):
            calls.append((name, tagLine, region))
            if isinstance(result, Exception):
                raise result
            return result

        patcher = mock.patch.object(opgg_history, 'fetchAverageTiers', fetch)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def test_opgg_value_is_used_without_any_rank_lookup(self):
        fake = self.connect({'a': stats(('IRON', 'IV')), 'b': stats(('IRON', 'IV'))}, 'NA1')
        calls = self.opgg(opgg_history.entriesFromText(opggText()))
        hit = game(['a', 'b'], timeStamp=stamp(self.CREATED) - 1452_000, championId=7,
                   remake=True)
        miss = game(['a', 'b'], gameId=2, timeStamp=stamp(self.CREATED) - 1452_000 - 86_400_000,
                    championId=7)
        seen = []
        asyncio.run(avg_rank.attachAverageRanks([hit, miss], seen.append, ("Me", "NA1")))
        self.assertEqual(calls, [("Me", "NA1", "NA")])
        # OP.GG's own value, also for a remake
        self.assertEqual(hit['avgRank'],
                         {'tier': 'GRANDMASTER', 'division': '', 'source': 'opgg'})
        self.assertEqual(miss['avgRank']['source'], 'estimate')
        self.assertEqual(miss['avgRank']['tier'], 'IRON')
        self.assertEqual(sorted(fake.calls), ['a', 'b'])
        self.assertEqual(seen, [hit, miss])

    def test_no_rank_lookup_when_opgg_covers_every_game(self):
        fake = self.connect({}, 'KR')
        self.opgg(opgg_history.entriesFromText(opggText()))
        hit = game(['a', 'b'], timeStamp=stamp(self.CREATED) - 1452_000, championId=7)
        asyncio.run(avg_rank.attachAverageRanks([hit], None, ("Me", "KR1")))
        self.assertEqual(hit['avgRank']['source'], 'opgg')
        self.assertEqual(fake.calls, [])

    def test_no_opgg_request_without_region_or_riot_id(self):
        calls = self.opgg([])
        for gameId, (server, riotId) in enumerate((
                ('HN1', ("Me", "1234")), (None, ("Me", "1234")),
                ('NA1', None), ('NA1', ("Me", "")), ('NA1', ("", "NA1")))):
            self.connect({'a': stats(('GOLD', 'I')), 'b': stats()}, server)
            g = game(['a', 'b'], gameId=gameId)
            asyncio.run(avg_rank.attachAverageRanks([g], None, riotId))
            self.assertEqual(g['avgRank']['source'], 'estimate')
        self.assertEqual(calls, [])

    def test_opgg_failure_falls_back_and_logs_the_type_name_only(self):
        self.connect({'a': stats(('GOLD', 'I')), 'b': stats()}, 'KR')
        self.opgg(RuntimeError("Bearer secret"))
        g = game(['a', 'b'])
        with mock.patch.object(avg_rank.logger, 'warning') as warning:
            asyncio.run(avg_rank.attachAverageRanks([g], None, ("Me", "KR1")))
        self.assertEqual(g['avgRank']['source'], 'estimate')
        text = " ".join(str(call.args[0]) for call in warning.call_args_list)
        self.assertIn("RuntimeError", text)
        self.assertNotIn("secret", text)

    def session(self, gameId=77, queueId=420, one=('a', 'b'), two=('c', 'd')):
        return {'gameData': {'gameId': gameId, 'queue': {'id': queueId},
                             'teamOne': [{'puuid': p} for p in one],
                             'teamTwo': [{'puuid': p} for p in two]}}

    def test_snapshot_taken_at_game_start_beats_the_estimate(self):
        fake = self.connect({'a': stats(('GOLD', 'IV'), ('SILVER', 'I')),
                             'b': stats(('GOLD', 'II')), 'c': stats(), 'd': None})
        asyncio.run(avg_rank.snapshotGame(self.session()))
        stored = json.loads(pathlib.Path(avg_rank.storePath).read_text(encoding="utf-8"))
        # rank values only, no player ids
        self.assertEqual(stored['games']['77']['RANKED_SOLO_5x5'], [12, 14, None, None])
        self.assertEqual(sorted(stored['games']['77']),
                         ['RANKED_FLEX_SR', 'RANKED_SOLO_5x5', 't'])

        # later everybody climbed: the row still shows the ranks of that day
        fake.table.update({p: stats(('DIAMOND', 'I'), ('DIAMOND', 'I')) for p in 'abcd'})
        avg_rank._ranks.clear()
        calls = len(fake.calls)
        solo, flex = game(list('abcd'), gameId=77), game(list('abcd'), 440, gameId=77)
        other = game(list('abcd'), gameId=78)
        with mock.patch.object(avg_rank, '_store', None):   # as after a restart
            asyncio.run(avg_rank.attachAverageRanks([solo]))
            asyncio.run(avg_rank.attachAverageRanks([flex]))
            self.assertEqual(len(fake.calls), calls)
            asyncio.run(avg_rank.attachAverageRanks([other]))
        self.assertEqual(solo['avgRank'], {'tier': 'GOLD', 'division': 'III', 'players': 2,
                                           'total': 4, 'source': 'snapshot'})
        self.assertEqual(flex['avgRank'], {'tier': 'SILVER', 'division': 'I', 'players': 1,
                                           'total': 4, 'source': 'snapshot'})
        self.assertEqual(other['avgRank']['source'], 'estimate')
        self.assertEqual(other['avgRank']['tier'], 'DIAMOND')

    def test_nothing_is_recorded_for_games_that_do_not_count(self):
        fake = self.connect({p: stats(('GOLD', 'I')) for p in 'abcd'})
        for session in (self.session(queueId=0), self.session(queueId=840),
                        self.session(gameId=None), self.session(two=()),
                        self.session(two=('c', BOT)), self.session(two=('c', None)),
                        {}, None, {'gameData': None}):
            asyncio.run(avg_rank.snapshotGame(session))
        self.assertEqual(fake.calls, [])
        self.assertFalse(os.path.exists(avg_rank.storePath))

    def test_failed_lookups_and_a_second_start_do_not_overwrite(self):
        fake = self.connect({})
        asyncio.run(avg_rank.snapshotGame(self.session()))
        self.assertFalse(os.path.exists(avg_rank.storePath))   # every lookup failed
        fake.table.update({p: stats(('GOLD', 'I')) for p in 'abcd'})
        asyncio.run(avg_rank.snapshotGame(self.session()))
        fake.table.update({p: stats(('IRON', 'I')) for p in 'abcd'})
        avg_rank._ranks.clear()
        calls = len(fake.calls)
        asyncio.run(avg_rank.snapshotGame(self.session()))   # reconnect to the same game
        self.assertEqual(len(fake.calls), calls)
        self.assertEqual(avg_rank.snapshotRank({'gameId': 77, 'queueId': 420})['tier'], 'GOLD')

    def test_store_is_capped_and_survives_bad_files(self):
        with mock.patch.object(avg_rank, 'MAX_SNAPSHOTS', 3):
            for gameId in range(5):
                avg_rank.saveSnapshot(gameId, [{'RANKED_SOLO_5x5': 12}], now=gameId)
        self.assertEqual(sorted(avg_rank._loadStore()), ['2', '3', '4'])
        for content in ("not json", "[]", '{"games": 3}', '{"games": {"9": 5}}',
                        '{"games": {"9": {"RANKED_SOLO_5x5": ["x", null]}}}'):
            pathlib.Path(avg_rank.storePath).write_text(content, encoding="utf-8")
            with mock.patch.object(avg_rank, '_store', None):
                self.assertIsNone(avg_rank.snapshotRank({'gameId': 9, 'queueId': 420}), content)

    def test_an_exception_while_recording_is_logged_by_type_name_only(self):
        self.connect({'a': RuntimeError("token=secret"), 'b': stats(), 'c': stats(),
                      'd': stats()})
        with mock.patch.object(avg_rank.logger, 'warning') as warning:
            asyncio.run(avg_rank.snapshotGame(self.session()))
        text = " ".join(str(call.args[0]) for call in warning.call_args_list)
        self.assertIn("RuntimeError", text)
        self.assertNotIn("secret", text)


def puuids(prefix, count=10):
    """player ids that cannot appear in a stored rank by accident"""
    return [f"puuid-{prefix}-{i:02d}-7f3a9c" for i in range(count)]


class StorePathTest(unittest.TestCase):

    def test_next_to_the_snapshot_store(self):
        self.assertEqual(os.path.dirname(avg_rank.rankStorePath),
                         os.path.dirname(avg_rank.storePath))
        self.assertEqual(os.path.basename(avg_rank.rankStorePath), 'game_avg_ranks.json')
        self.assertNotEqual(avg_rank.rankStorePath, avg_rank.storePath)


class StoreTest(_StateMixin, unittest.TestCase):
    """average ranks kept on disk: a Career page seen before is painted without asking anyone"""

    CREATED = SourceTest.CREATED
    SILVER = {'tier': 'SILVER', 'division': 'II', 'players': 10, 'total': 10,
              'source': 'estimate'}

    def restart(self):
        """as after closing and opening Seraphine: memory caches empty, files kept"""
        avg_rank._ranks.clear()
        avg_rank._semaphore = None   # an asyncio.Semaphore belongs to the loop that first waited on it
        avg_rank._store = None
        avg_rank._rankStore = None
        opgg_history._cache.clear()

    def stored(self):
        path = pathlib.Path(avg_rank.rankStorePath)
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))['games']

    def write(self, content):
        pathlib.Path(avg_rank.rankStorePath).write_text(content, encoding="utf-8")

    def opgg(self, answers, shown):
        """OP.GG answers one list of entries per request; each request records how many
        rows had been painted when it was made"""
        asked = []

        async def fetch(name, tagLine, region):
            asked.append(len(shown))
            return answers.pop(0)

        patcher = mock.patch.object(opgg_history, 'fetchAverageTiers', fetch)
        patcher.start()
        self.addCleanup(patcher.stop)
        return asked

    def test_a_second_view_after_a_restart_asks_the_client_nothing(self):
        gold, diamond, unranked = puuids('g'), puuids('d'), puuids('u')
        table = {p: stats(('GOLD', 'II')) for p in gold}
        table.update({p: stats(('DIAMOND', 'IV'), ('DIAMOND', 'IV')) for p in diamond})
        table.update({p: stats() for p in unranked})
        fake = self.connect(table, 'HN1')

        def page():
            return [game(gold, gameId=1), game(diamond, 440, gameId=2),
                    game(unranked, gameId=3), game(gold, 0, gameId=4)]

        first = page()
        asyncio.run(avg_rank.attachAverageRanks(first, None, ("Me", "1234")))
        self.assertEqual(len(fake.calls), 30)
        self.assertEqual(sorted(self.stored()), ['1', '2', '3'])   # a custom game is not kept

        self.restart()
        second, seen = page(), []
        asyncio.run(avg_rank.attachAverageRanks(second, seen.append, ("Me", "1234")))
        self.assertEqual(len(fake.calls), 30)
        self.assertEqual([g['gameId'] for g in seen], [1, 2])
        self.assertEqual(second[0]['avgRank'], {'tier': 'GOLD', 'division': 'II', 'players': 10,
                                                'total': 10, 'source': 'estimate'})
        for old, new in zip(first, second):
            self.assertEqual(new.get('avgRank'), old.get('avgRank'), new['gameId'])
            self.assertTrue(new['avgRankChecked'], new['gameId'])
        self.assertNotIn('avgRank', second[2])   # nobody ranked: known, nothing to paint

    def test_a_game_with_failed_lookups_is_shown_but_not_kept(self):
        players = puuids('p')
        table = {p: stats(('SILVER', 'II')) for p in players}
        table[players[3]] = table[players[7]] = None   # the client did not answer for two
        fake = self.connect(table, 'HN1')
        g, seen = game(players, gameId=5), []
        asyncio.run(avg_rank.attachAverageRanks([g], seen.append))
        self.assertEqual(g['avgRank'], {**self.SILVER, 'players': 8})
        self.assertEqual(seen, [g])
        self.assertEqual(self.stored(), {})

        # next view: only the two are asked again; now they answer, so the game is kept
        table[players[3]] = table[players[7]] = stats(('SILVER', 'II'))
        again = game(players, gameId=5)
        asyncio.run(avg_rank.attachAverageRanks([again]))
        self.assertEqual(again['avgRank'], self.SILVER)
        self.assertEqual([fake.calls.count(p) for p in players],
                         [1, 1, 1, 2, 1, 1, 1, 2, 1, 1])
        self.assertEqual(self.stored()['5']['players'], 10)

        self.restart()
        calls = len(fake.calls)
        asyncio.run(avg_rank.attachAverageRanks([game(players, gameId=5)]))
        self.assertEqual(len(fake.calls), calls)

    def test_opgg_replaces_a_stored_estimate_outside_china(self):
        hit, miss = puuids('h'), puuids('m')
        fake = self.connect({p: stats(('IRON', 'IV')) for p in hit + miss}, 'NA1')
        shown = []

        def onGame(g):
            shown.append((g['gameId'], g['avgRank']))

        asked = self.opgg([[], opgg_history.entriesFromText(opggText())] * 2, shown)
        created = stamp(self.CREATED) - 1452_000

        def page():
            return [game(hit, gameId=9, timeStamp=created, championId=7),
                    game(miss, gameId=10, timeStamp=created - 86_400_000, championId=7)]

        asyncio.run(avg_rank.attachAverageRanks(page(), onGame, ("Me", "NA1")))
        self.assertEqual({key: entry['source'] for key, entry in self.stored().items()},
                         {'9': 'estimate', '10': 'estimate'})

        self.restart()
        shown.clear()
        calls = len(fake.calls)
        second = page()
        asyncio.run(avg_rank.attachAverageRanks(second, onGame, ("Me", "NA1")))
        # both stored estimates were painted before OP.GG was asked, then OP.GG's value
        # replaced the one it has
        self.assertEqual(asked, [0, 2])
        self.assertEqual([(gameId, rank['source']) for gameId, rank in shown],
                         [(9, 'estimate'), (10, 'estimate'), (9, 'opgg')])
        self.assertEqual(second[0]['avgRank'],
                         {'tier': 'GRANDMASTER', 'division': '', 'source': 'opgg'})
        self.assertEqual(second[1]['avgRank']['source'], 'estimate')
        self.assertTrue(all(g['avgRankChecked'] for g in second))
        self.assertEqual(len(fake.calls), calls)
        stored = self.stored()
        self.assertEqual(stored['9'], {'tier': 'GRANDMASTER', 'division': '', 'source': 'opgg',
                                       'rule': 2, 't': stored['9']['t']})
        self.assertEqual(stored['10']['source'], 'estimate')
        self.assertNotIn('rule', stored['10'])

        # OP.GG's value is final: a view of that game alone asks neither OP.GG nor the client
        self.restart()
        g = page()[0]
        asyncio.run(avg_rank.attachAverageRanks([g], onGame, ("Me", "NA1")))
        self.assertEqual(g['avgRank']['source'], 'opgg')
        self.assertEqual(len(asked), 2)
        self.assertEqual(len(fake.calls), calls)

    def test_a_stored_opgg_value_without_the_rule_marker_is_looked_up_again(self):
        players, others = puuids('p'), puuids('o')
        fake = self.connect({p: stats(('IRON', 'IV')) for p in players + others}, 'NA1')
        shown = []

        def onGame(g):
            shown.append((g['gameId'], g['avgRank']))

        fixture = opgg_history.entriesFromText(opggText())
        asked = self.opgg([fixture, [], fixture, []], shown)
        created = stamp(self.CREATED) - 1452_000
        grandmaster = {'tier': 'GRANDMASTER', 'division': '', 'source': 'opgg'}
        iron = {'tier': 'IRON', 'division': 'IV', 'players': 10, 'total': 10,
                'source': 'estimate'}

        def view(games, page):
            self.write(json.dumps({'version': 1, 'games': games}))
            self.restart()
            shown.clear()
            asked.clear()
            asyncio.run(avg_rank.attachAverageRanks(page, onGame, ("Me", "NA1")))

        def row():
            return game(players, gameId=9, timeStamp=created, championId=7)

        # written by hand: an OP.GG value with no marker, or with another one, can be the value
        # of another game
        silver = {'tier': 'SILVER', 'division': 'I', 'source': 'opgg', 't': 1}
        for old in (silver, {**silver, 'rule': 1}):
            # OP.GG has the game: only the estimate next to it is painted from the file, then
            # OP.GG's value, which is stored with the marker
            calls = len(fake.calls)
            view({'9': old, '10': {**self.SILVER, 't': 1}}, [row(), game(others, gameId=10)])
            self.assertEqual(asked, [1], old)
            self.assertEqual(shown, [(10, self.SILVER), (9, grandmaster)], old)
            self.assertEqual(len(fake.calls), calls, old)
            stored = self.stored()
            self.assertGreater(stored['9']['t'], 1)
            self.assertEqual(stored, {'9': {**grandmaster, 'rule': 2, 't': stored['9']['t']},
                                      '10': {**self.SILVER, 't': 1}}, old)

            # OP.GG does not have the game: the row gets the estimate, never the old value
            view({'9': old}, [row()])
            self.assertEqual(asked, [0], old)
            self.assertEqual(shown, [(9, iron)], old)
            self.assertEqual(sorted(fake.calls[calls:]), sorted(players), old)
            stored = self.stored()
            self.assertEqual(stored, {'9': {**iron, 't': stored['9']['t']}}, old)

        # with the marker the stored value is final
        calls = len(fake.calls)
        view({'9': {**silver, 'rule': 2}}, [row()])
        self.assertEqual(asked, [])
        self.assertEqual(shown, [(9, {'tier': 'SILVER', 'division': 'I', 'source': 'opgg'})])
        self.assertEqual(len(fake.calls), calls)

    def test_a_row_does_not_take_the_value_of_a_remake_on_the_same_champion(self):
        players = puuids('p')
        fake = self.connect({p: stats(('GOLD', 'IV')) for p in players}, 'NA1')
        # a remake of 200 s on champion 81; the player's next game, on the same champion, was
        # created 430 s after the remake started and lasted 1800 s
        started = 1_800_000_000
        remake = {'createdAt': started + 200, 'duration': 200, 'championIds': [81],
                  'tier': 'SILVER', 'division': 'I'}
        nextGame = {'createdAt': started + 450 + 1800, 'duration': 1800, 'championIds': [81],
                    'tier': 'PLATINUM', 'division': 'II'}
        asked = self.opgg([[remake], [remake, nextGame]], [])

        def row():
            return game(players, gameId=2, timeStamp=(started + 430) * 1000, championId=81,
                        durationSecs=1800)

        # OP.GG lists only the remake: the row gets the estimate, and no OP.GG value is stored
        first = row()
        asyncio.run(avg_rank.attachAverageRanks([first], None, ("Me", "NA1")))
        self.assertEqual(first['avgRank'], {'tier': 'GOLD', 'division': 'IV', 'players': 10,
                                            'total': 10, 'source': 'estimate'})
        self.assertEqual({key: entry['source'] for key, entry in self.stored().items()},
                         {'2': 'estimate'})

        # later OP.GG lists both games: the row takes the value of its own game
        self.restart()
        calls = len(fake.calls)
        second = row()
        asyncio.run(avg_rank.attachAverageRanks([second], None, ("Me", "NA1")))
        platinum = {'tier': 'PLATINUM', 'division': 'II', 'source': 'opgg'}
        self.assertEqual(second['avgRank'], platinum)
        stored = self.stored()
        self.assertEqual(stored, {'2': {**platinum, 'rule': 2, 't': stored['2']['t']}})
        self.assertEqual((len(asked), len(fake.calls)), (2, calls))

    def test_on_a_china_server_the_stored_estimate_stays(self):
        players = puuids('p')
        fake = self.connect({p: stats(('GOLD', 'I')) for p in players}, 'HN1')
        shown = []
        asked = self.opgg([], shown)
        asyncio.run(avg_rank.attachAverageRanks([game(players, gameId=4)], None, ("Me", "1234")))
        self.restart()
        calls = len(fake.calls)
        g = game(players, gameId=4)
        asyncio.run(avg_rank.attachAverageRanks([g], shown.append, ("Me", "1234")))
        self.assertEqual(asked, [])
        self.assertEqual(len(fake.calls), calls)
        self.assertEqual(shown, [g])
        self.assertEqual(g['avgRank']['source'], 'estimate')
        self.assertTrue(g['avgRankChecked'])
        self.assertEqual(self.stored()['4']['source'], 'estimate')

    def test_the_store_keeps_the_newest_500_games(self):
        self.assertEqual(avg_rank.MAX_STORED_RANKS, 500)
        self.write(json.dumps({'version': 1, 'games': {
            str(i): {**self.SILVER, 't': 1000 + i} for i in range(500)}}))
        avg_rank.saveRanks({'new': self.SILVER}, now=5000)
        stored = self.stored()
        self.assertEqual(len(stored), 500)
        self.assertNotIn('0', stored)
        self.assertEqual(stored['1'], {**self.SILVER, 't': 1001})
        self.assertEqual(stored['new'], {**self.SILVER, 't': 5000})
        # writing an old game again makes it new: the next new game drops the one after it
        avg_rank.saveRanks({'1': self.SILVER}, now=6000)
        avg_rank.saveRanks({'newer': self.SILVER}, now=7000)
        stored = self.stored()
        self.assertEqual(len(stored), 500)
        self.assertNotIn('2', stored)
        self.assertEqual(stored['1']['t'], 6000)
        self.assertIn('newer', stored)

    def test_a_bad_file_is_ignored_and_rewritten(self):
        players, others = puuids('p'), puuids('o')
        fake = self.connect({p: stats(('GOLD', 'I')) for p in players + others}, 'HN1')
        badEntries = [5, None, [], 'GOLD',
                      {**self.SILVER, 'source': 'snapshot', 't': 1},
                      {**self.SILVER, 'tier': 'WOOD', 't': 1},
                      {**self.SILVER, 'tier': [], 't': 1},
                      {**self.SILVER, 'tier': {}, 't': 1},
                      {**self.SILVER, 'division': [], 't': 1},
                      {**self.SILVER, 'division': 'V', 't': 1},
                      {**self.SILVER, 'tier': 'MASTER', 'division': 'I', 't': 1},
                      {'source': 'opgg', 'tier': None, 't': 1},
                      dict(self.SILVER),
                      {**self.SILVER, 't': 'yesterday'}]
        contents = ["not json", "", "[]", '{"games": 3}', '{"games": []}'] + \
            [json.dumps({'version': 1, 'games': {'1': entry}}) for entry in badEntries]
        for content in contents:
            self.write(content)
            self.restart()
            calls = len(fake.calls)
            g = game(players, gameId=1)
            asyncio.run(avg_rank.attachAverageRanks([g]))
            self.assertEqual(len(fake.calls), calls + 10, content)
            self.assertEqual(g['avgRank']['tier'], 'GOLD', content)
            self.assertEqual(self.stored()['1']['tier'], 'GOLD', content)

        # a usable game next to a broken one is still painted from the file and kept
        self.write(json.dumps({'version': 1, 'games': {'1': 5, '2': {**self.SILVER, 't': 1}}}))
        self.restart()
        calls = len(fake.calls)
        broken, good = game(players, gameId=1), game(others, gameId=2)
        asyncio.run(avg_rank.attachAverageRanks([broken, good]))
        self.assertEqual(sorted(fake.calls[calls:]), sorted(players))
        self.assertEqual(good['avgRank'], self.SILVER)
        self.assertEqual(self.stored(), {'1': {**self.SILVER, 'tier': 'GOLD', 'division': 'I',
                                               't': self.stored()['1']['t']},
                                         '2': {**self.SILVER, 't': 1}})

    def test_the_key_includes_the_platform_when_the_game_has_one(self):
        self.assertEqual(avg_rank.rankKey({'gameId': 5, 'platformId': 'HN1'}), 'HN1_5')
        self.assertEqual(avg_rank.rankKey({'gameId': 5}), '5')
        self.assertEqual(avg_rank.rankKey({'gameId': 5, 'platformId': None}), '5')
        self.assertIsNone(avg_rank.rankKey({'platformId': 'HN1'}))

        players = puuids('p')
        fake = self.connect({p: stats(('GOLD', 'I')) for p in players}, 'HN1')
        asyncio.run(avg_rank.attachAverageRanks([game(players, gameId=5, platformId='HN1')]))
        self.assertEqual(list(self.stored()), ['HN1_5'])
        self.restart()
        calls = len(fake.calls)
        asyncio.run(avg_rank.attachAverageRanks([game(players, gameId=5, platformId='HN1')]))
        self.assertEqual(len(fake.calls), calls)
        # the same game id on another server is another game
        other = game(players, gameId=5, platformId='HN10')
        asyncio.run(avg_rank.attachAverageRanks([other]))
        self.assertEqual(len(fake.calls), calls + 10)
        self.assertEqual(sorted(self.stored()), ['HN10_5', 'HN1_5'])
        # without a game id the row is still painted, nothing is kept
        self.restart()
        nameless = game(players, gameId=None)
        asyncio.run(avg_rank.attachAverageRanks([nameless]))
        self.assertEqual(nameless['avgRank']['tier'], 'GOLD')
        self.assertEqual(sorted(self.stored()), ['HN10_5', 'HN1_5'])

    def test_a_cancelled_page_keeps_the_games_it_finished(self):
        fast, slow = puuids('f'), puuids('s')

        async def run():
            gate = asyncio.Event()

            async def lookup(puuid):
                if puuid == slow[0]:
                    await gate.wait()
                return stats(('GOLD', 'I'))

            client = mock.Mock(getRankedStatsByPuuidQuietly=lookup, server='HN1')
            with mock.patch.object(avg_rank, 'connector', client):
                finished, waiting = game(fast, gameId=1), game(slow, gameId=2)
                task = asyncio.ensure_future(
                    avg_rank.attachAverageRanks([finished, waiting]))
                for _ in range(100):
                    await asyncio.sleep(0)
                self.assertEqual(finished['avgRank']['tier'], 'GOLD')
                self.assertNotIn('avgRank', waiting)
                # nine of the ten players of the second game have answered
                self.assertEqual(sum(p in avg_rank._ranks for p in slow), 9)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                stored = self.stored()
                gate.set()
                for _ in range(10):
                    await asyncio.sleep(0)
            return stored

        self.assertEqual(sorted(asyncio.run(run())), ['1'])

        self.restart()
        fake = self.connect({p: stats(('GOLD', 'I')) for p in fast + slow}, 'HN1')
        asyncio.run(avg_rank.attachAverageRanks([game(fast, gameId=1), game(slow, gameId=2)]))
        self.assertEqual(sorted(fake.calls), sorted(slow))
        self.assertEqual(sorted(self.stored()), ['1', '2'])

    def test_a_page_cancelled_while_opgg_answers_writes_nothing(self):
        players = puuids('p')
        self.connect({p: stats(('GOLD', 'I')) for p in players}, 'KR')
        self.opgg([[]], [])
        asyncio.run(avg_rank.attachAverageRanks([game(players, gameId=3)], None, ("Me", "KR1")))
        before = pathlib.Path(avg_rank.rankStorePath).read_bytes()
        self.restart()

        async def run():
            gate = asyncio.Event()

            async def fetch(name, tagLine, region):
                await gate.wait()
                return []

            g = game(players, gameId=3)
            with mock.patch.object(opgg_history, 'fetchAverageTiers', fetch):
                task = asyncio.ensure_future(
                    avg_rank.attachAverageRanks([g], None, ("Me", "KR1")))
                for _ in range(10):
                    await asyncio.sleep(0)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            return g

        g = asyncio.run(run())
        self.assertEqual(g['avgRank']['source'], 'estimate')   # painted before the wait
        self.assertFalse(g.get('avgRankChecked'))               # OP.GG still to be asked
        self.assertEqual(pathlib.Path(avg_rank.rankStorePath).read_bytes(), before)

    def test_the_file_holds_no_player_ids_or_names(self):
        hit, ranked, unranked = puuids('h'), puuids('r'), puuids('u')
        table = {p: stats(('GOLD', 'I')) for p in hit + ranked}
        table.update({p: stats() for p in unranked})
        self.connect(table, 'NA1')
        self.opgg([opgg_history.entriesFromText(opggText())], [])
        created = stamp(self.CREATED) - 1452_000
        games = [game(hit, gameId=1, timeStamp=created, championId=7),
                 game(ranked, gameId=2, timeStamp=created - 86_400_000, championId=7),
                 game(unranked, gameId=3, timeStamp=created - 86_400_000, championId=7)]
        for g in games:
            for i, player in enumerate(g['participants']):
                player.update(gameName=f"Someone{i}", tagLine="TAG9", summonerName=f"Someone{i}",
                              summonerId=987654321 + i)
        asyncio.run(avg_rank.attachAverageRanks(games, None, ("Me", "NA1")))

        text = pathlib.Path(avg_rank.rankStorePath).read_text(encoding="utf-8")
        for p in hit + ranked + unranked:
            self.assertNotIn(p, text)
        for word in ("puuid", "Someone", "TAG9", "98765432"):
            self.assertNotIn(word, text)
        stored = self.stored()
        self.assertEqual({key: (entry['source'], entry['tier']) for key, entry in stored.items()},
                         {'1': ('opgg', 'GRANDMASTER'), '2': ('estimate', 'GOLD'),
                          '3': ('estimate', None)})
        for entry in stored.values():
            self.assertLessEqual(set(entry), set(avg_rank.RANK_FIELDS) | {'t', 'rule'})


class RowTest(unittest.TestCase):
    """the extra line of CareerGameRow"""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def row(self, **extra):
        from app.components.career_widgets import CareerGameRow
        data = {'gameId': 7, 'queueId': 420, 'name': 'Ranked Solo/Duo', 'remake': False,
                'win': True, 'championIcon': '', 'spell1Icon': '', 'spell2Icon': '',
                'itemIcons': [''] * 7, 'itemIds': [0] * 7, 'timeStamp': 0, 'champLevel': 18,
                'kills': 1, 'deaths': 2, 'assists': 3, 'kp': 0.5, 'cs': 100, 'gold': 9000,
                'durationSecs': 1800, 'participants': [], **extra}
        row = CareerGameRow(data, 'me')
        self.addCleanup(row.deleteLater)
        row.resize(1200, CareerGameRow.HEIGHT)
        return row

    def paint(self, row):
        return row._CareerGameRow__content()

    def test_no_line_without_data(self):
        row = self.row()
        self.paint(row)
        self.assertEqual(row.avgRankText, "")
        self.assertTrue(row.avgRankRect.isNull())

    def test_line_appears_when_the_data_arrives(self):
        row = self.row()
        before = self.paint(row).toImage()
        row.game['avgRank'] = {'tier': 'GOLD', 'division': 'IV', 'players': 9, 'total': 10,
                               'source': 'snapshot'}
        row.refreshAvgRank()
        after = self.paint(row).toImage()
        self.assertEqual(row.avgRankText, "Gold IV")
        self.assertFalse(row.avgRankPixmap.isNull())
        self.assertFalse(row.avgRankRect.isNull())
        self.assertIn("Gold IV", row.avgRankTip)
        self.assertIn("recorded when the game started (9 of 10", row.avgRankTip)
        self.assertNotEqual(before, after)

    def test_an_estimate_is_marked(self):
        row = self.row(avgRank={'tier': 'GOLD', 'division': 'II', 'players': 3, 'total': 10,
                                'source': 'estimate'})
        self.assertEqual(row.avgRankText, "≈ Gold II")
        self.assertIn("Estimate from the players' current ranks (3 of 10", row.avgRankTip)
        self.assertIn("≈ Gold II", row.avgRankTip)
        for source in ('opgg', 'snapshot'):
            exact = self.row(avgRank={'tier': 'GOLD', 'division': 'II', 'players': 3,
                                      'total': 10, 'source': source})
            self.assertEqual(exact.avgRankText, "Gold II", source)
            self.assertNotIn("Estimate", exact.avgRankTip)

    def test_every_line_fits_the_row(self):
        row = self.row(laning={'mine': 53, 'theirs': 47, 'position': 'MIDDLE'},
                       avgRank={'tier': 'GRANDMASTER', 'division': '', 'source': 'opgg'})
        self.paint(row)
        self.assertEqual(row.avgRankText, "Grandmaster")
        self.assertIn("OP.GG", row.avgRankTip)
        self.assertGreaterEqual(row.statsRect.top(), 0)
        self.assertGreater(row.avgRankRect.top(), row.laningRect.top())
        self.assertLessEqual(row.avgRankRect.bottom(), row.height())


if __name__ == "__main__":
    unittest.main()
