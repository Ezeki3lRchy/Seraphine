"""opgg_source: a player's profile, rank, match list and full games from OP.GG, converted to
the shapes the League client returns.

No test makes a network request: opgg_source._post is replaced by FakeOpgg, which answers the
three OP.GG tools from the texts in tests/fixtures/opgg_source/ (invented players and game
ids). The conversion rules are checked by passing the converted games through the parsers the
pages use (tools.parseGameData / parseGameDetailData, scoring, season_stats, payloads) over
the real connector with no client and the tables of tests/fixtures/static_source/.

Other test modules use FakeOpgg, offlineConnector(), resetOpggSource() and the names of the
fixture player and games from here.
"""
import asyncio
import datetime
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import aiohttp

from app.common.config import cfg
from app.lol import (opgg_history, opgg_source, payloads, scoring, season_stats, static_source,
                     tools)
from app.lol.connector import connector
from app.lol.opgg_history import parseText
from app.lol.opgg_source import OpggError, PlayerNotFound
from tests import LOG_RECORDS
from tests.test_static_source import fixtureManager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "opgg_source")

# the player and the games of the fixtures
REGION, NAME, TAG = "na", "Player One", "TEST"
PLAYER = "opgg:na:Player One#TEST"
SOLO_ID = "FixtureGameSoloAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
SECOND_ID = "FixtureGameSecondAAAAAAAAAAAAAAAAAAAAAAAAAA="
REMAKE_ID = "FixtureGameRemakeAAAAAAAAAAAAAAAAAAAAAAAAAA="
SOLO, SECOND, REMAKE = ("opgg:na:" + gameId for gameId in (SOLO_ID, SECOND_ID, REMAKE_ID))
ARENA = tuple("opgg:na:" + ("FixtureGameArena" + n).ljust(43, "A") + "="
              for n in ("One", "Two", "Three"))
KST = datetime.timezone(datetime.timedelta(hours=9))
UTC = datetime.timezone.utc
# the time opgg_source reads in every test that installs FakeOpgg: the fixture profile's rank
# of last season was recorded on 2026-01-08
NOW = datetime.datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
NOT_FOUND = {"jsonrpc": "2.0", "id": 1,
             "error": {"code": -32600, "message": "Summoner not found"}}


def fixtureText(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return f.read()


def changed(text, *pairs):
    """`text` with the first occurrence of each old part replaced: (old, new), ..."""
    for old, new in pairs:
        if old not in text:
            raise AssertionError(f"the fixture has no {old!r}")
        text = text.replace(old, new, 1)
    return text


def seasonsShifted(text, by):
    """a profile text with every season id raised by `by`"""
    text, count = re.subn(r'(PreviousSeason(?:Tier)?\()(\d+),',
                          lambda found: f"{found.group(1)}{int(found.group(2)) + by},", text)
    if not count:
        raise AssertionError("the profile has no season id")
    return text


def withoutPreviousSeasons(text):
    """a profile text whose two lists of previous seasons are empty"""
    for pattern in (r'\[PreviousSeason\(.*?\)\)\],(?=\[PreviousSeasonTier\()',
                    r'\[PreviousSeasonTier\(.*?\)\]\)\],(?=PreviousSeasonTier\()'):
        text, count = re.subn(pattern, "[],", text)
        if count != 1:
            raise AssertionError(f"the profile has no {pattern!r}")
    return text


def withoutSeason(text, seasonId):
    """a profile text with one season left out of both lists of previous seasons, as OP.GG
    leaves out a season in which the player had no rank"""
    for pattern in (rf'PreviousSeason\({seasonId},TierInfo\([^)]*\)\),',
                    rf'PreviousSeasonTier\({seasonId},\[.*?\]\),'):
        text, count = re.subn(pattern, "", text)
        if count != 1:
            raise AssertionError(f"the profile has no {pattern!r}")
    return text


def seasonEntries(text):
    """the PreviousSeasonTier(...) entries of a profile text in its order: the previous
    seasons, then the current season"""
    return re.findall(r'PreviousSeasonTier\(\d+,\[.*?\]\)', text)


def textBody(text):
    """the JSON-RPC answer that carries `text` as OP.GG's tool result"""
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": text}]}}


def playerTexts(name, puuid):
    """(profile text, match list text) of the fixture player under another name and puuid"""
    old = re.search(r'Summoner\(\d+,"[^"]*","[^"]*","([^"]+)"',
                    fixtureText("opgg_profile.txt")).group(1)
    return tuple(text.replace(old, puuid).replace('"Player One"', json.dumps(name))
                 for text in (fixtureText("opgg_profile.txt"), fixtureText("opgg_matches.txt")))


def resetOpggSource():
    """puts opgg_source back into the state it has right after import"""
    for store in (opgg_source._cache, opgg_source._aliases, opgg_source._links,
                  opgg_source._puuids, opgg_source._createdAt, opgg_source._details):
        store.clear()
    opgg_history._pausedUntil = 0.0
    opgg_source._slots = None


def ageCache(seconds):
    """makes every cached profile and match list `seconds` older"""
    for key, (stamp, value, limit) in list(opgg_source._cache.items()):
        opgg_source._cache[key] = stamp - seconds, value, limit


def offlineConnector(test):
    """
    Puts the real connector into the state it has with the client closed and the static
    data loaded: the tables of tests/fixtures/static_source/ as static_source.manager and as
    its manager, no client data. Icon downloads are recorded and not made; returns the mock
    that stands for static_source.downloadIcon. Everything is put back when the test ends
    """
    saved = dict(connector.__dict__)
    savedManager = static_source.manager

    def restore():
        connector.__dict__.clear()
        connector.__dict__.update(saved)
        static_source.manager = savedManager

    test.addCleanup(restore)
    static_source.manager = fixtureManager()
    connector.manager = static_source.manager
    connector.hasClientData = False
    patcher = mock.patch.object(static_source, "downloadIcon", mock.AsyncMock())
    download = patcher.start()
    test.addCleanup(patcher.stop)
    return download


class FakeOpgg:
    """
    Stands in for OP.GG's MCP endpoint. install(test) makes opgg_source send its requests
    here and read NOW as the current time for the rest of the test.

    profiles, matches: {(region, name, tag) in lower case: the text OP.GG answers}; a player
                       who is not there gets OP.GG's "Summoner not found" answer
    details:           {OP.GG game id: text}
    failure:           {tool name or 'all': an HTTP status, an exception to raise, or a body
                       to answer in place of the text}
    gate:              an asyncio.Event the answers wait on (None: they answer at once)
    calls:             the JSON-RPC payloads received, in order
    """

    def __init__(self):
        self.profiles, self.matches = {}, {}
        self.add(REGION, NAME, TAG, fixtureText("opgg_profile.txt"),
                 fixtureText("opgg_matches.txt"))
        self.details = {SOLO_ID: fixtureText("opgg_detail.txt"),
                        REMAKE_ID: fixtureText("opgg_detail_remake.txt")}
        self.failure = {}
        self.gate = None
        self.calls = []
        self.active = self.maxActive = 0

    def install(self, test):
        for name, stand in (("_post", self.post), ("_now", lambda: NOW)):
            patcher = mock.patch.object(opgg_source, name, stand)
            patcher.start()
            test.addCleanup(patcher.stop)
        return self

    def add(self, region, gameName, tagLine, profile=None, matches=None):
        key = region.lower(), gameName.lower(), tagLine.lower()
        if profile is not None:
            self.profiles[key] = profile
        if matches is not None:
            self.matches[key] = matches

    def tools(self):
        return [call["params"]["name"] for call in self.calls]

    def arguments(self, tool):
        """the arguments of every call of `tool`, in order"""
        return [call["params"]["arguments"] for call in self.calls
                if call["params"]["name"] == tool]

    async def post(self, payload):
        self.calls.append(payload)
        self.active += 1
        self.maxActive = max(self.maxActive, self.active)
        try:
            if self.gate is not None:
                await self.gate.wait()
            else:
                await asyncio.sleep(0)
            return self.answer(payload)
        finally:
            self.active -= 1

    def answer(self, payload):
        tool = payload["params"]["name"]
        arguments = payload["params"]["arguments"]
        failure = self.failure.get("all", self.failure.get(tool))
        if isinstance(failure, BaseException):
            raise failure
        if isinstance(failure, int):
            return failure, None
        if failure is not None:
            return 200, failure
        if tool == opgg_source.DETAIL_TOOL:
            text = self.details.get(arguments["game_id"])
        else:
            texts = self.profiles if tool == opgg_source.PROFILE_TOOL else self.matches
            text = texts.get((arguments["region"].lower(), arguments["game_name"].lower(),
                              arguments["tag_line"].lower()))
        return 200, NOT_FOUND if text is None else textBody(text)


def run(coro):
    return asyncio.run(coro)


class _Case(unittest.TestCase):
    def setUp(self):
        resetOpggSource()
        self.addCleanup(resetOpggSource)
        self.opgg = FakeOpgg().install(self)
        # the default log level (ERROR) drops the warning lines these tests read
        seraphine = logging.getLogger("Seraphine")
        self.addCleanup(seraphine.setLevel, seraphine.level)
        seraphine.setLevel(logging.WARNING)
        del LOG_RECORDS[:]

    def player(self, **kwargs):
        return run(opgg_source.fetchPlayer(REGION, NAME, TAG, **kwargs))

    def listed(self, *pairs, text=None):
        """fetchPlayer with the fixture match list changed by `pairs`: (data, games by id)"""
        self.opgg.add(REGION, NAME, TAG,
                      matches=changed(text or fixtureText("opgg_matches.txt"), *pairs))
        resetOpggSource()
        data = self.player()
        return data, {game["gameId"]: game for game in data["games"]["games"]}

    def logLines(self):
        return [line for line in LOG_RECORDS if "[OpggSource]" in line]

    def assertNothingPrivateLogged(self):
        for line in LOG_RECORDS:
            for private in ("Player", "TEST", "fixturePuuid", "FixtureGame", "secret"):
                self.assertNotIn(private, line)


# ---------------------------------------------------------------- ids, regions, account

class IdsTest(unittest.TestCase):
    def setUp(self):
        resetOpggSource()
        self.addCleanup(resetOpggSource)

    def test_a_player_id_holds_region_name_and_tag(self):
        self.assertEqual(opgg_source.playerId("NA", "Player One", "TEST"), PLAYER)
        self.assertEqual(opgg_source.parsePlayerId(PLAYER), ("na", "Player One", "TEST"))
        self.assertTrue(opgg_source.isPlayerId(PLAYER))
        # split at the first two ':' and at the last '#'
        odd = opgg_source.playerId("kr", "a:b#c", "KR1")
        self.assertEqual(odd, "opgg:kr:a:b#c#KR1")
        self.assertEqual(opgg_source.parsePlayerId(odd), ("kr", "a:b#c", "KR1"))

    def test_other_texts_are_not_player_ids(self):
        for text in ("2c0b2f3e-7a0c-5f0e-9d5c-1a2b3c4d5e6f", "opgg:na:NoTag", "opgg::a#b",
                     "opgg:na:#TAG", "opgg:na:name#", "opgg:na", "na:Player One#TEST", SOLO,
                     "", None, 123, b"opgg:na:a#b"):
            with self.subTest(text=text):
                self.assertIsNone(opgg_source.parsePlayerId(text))
                self.assertFalse(opgg_source.isPlayerId(text))

    def test_a_game_id_is_told_from_a_client_game_id_and_from_a_player_id(self):
        self.assertTrue(opgg_source.isGameId(SOLO))
        self.assertTrue(opgg_source.isGameId("opgg:euw:abc"))
        for gameId in (5123456789, "5123456789", PLAYER, "opgg:na:", "opgg::abc", "opgg:na",
                       None, ""):
            with self.subTest(gameId=gameId):
                self.assertFalse(opgg_source.isGameId(gameId))

    def test_region_of_server(self):
        for server, region in (("NA1", "na"), ("na1", "na"), ("KR", "kr"), ("EUW1", "euw"),
                               ("EUN1", "eune"), ("LA1", "lan"), ("LA2", "las"), ("OC1", "oce"),
                               ("ME1", "me"), ("HN1", None), ("PBE1", None), ("", None),
                               (None, None)):
            with self.subTest(server=server):
                self.assertEqual(opgg_source.regionOfServer(server), region)

    def test_the_lookup_regions(self):
        self.assertEqual(opgg_source.LOOKUP_REGIONS,
                         ("br", "eune", "euw", "jp", "kr", "lan", "las", "me", "na", "oce",
                          "ph", "ru", "sg", "th", "tr", "tw", "vn"))
        self.assertEqual(sorted(opgg_source.LOOKUP_REGIONS),
                         sorted(code.lower() for code in opgg_history.REGIONS.values()))

    def test_the_web_page_of_a_player(self):
        self.assertEqual(opgg_source.webUrl("NA", "Player One", "TEST"),
                         "https://op.gg/lol/summoners/na/Player%20One-TEST")
        self.assertEqual(opgg_source.webUrl("kr", "a/b?c", "KR#1"),
                         "https://op.gg/lol/summoners/kr/a%2Fb%3Fc-KR%231")
        self.assertEqual(opgg_source.webUrl("jp", "\u3042", "JP1"),
                         "https://op.gg/lol/summoners/jp/%E3%81%82-JP1")

    def test_a_linked_client_puuid_is_kept_for_the_session(self):
        self.assertIsNone(opgg_source.clientPuuidOf(PLAYER))
        opgg_source.linkClientPuuid(PLAYER, "client-puuid-1")
        self.assertEqual(opgg_source.clientPuuidOf(PLAYER), "client-puuid-1")
        self.assertIsNone(opgg_source.clientPuuidOf("opgg:na:Player Two#TEST"))


class AccountTest(unittest.TestCase):
    SUMMONER = {"gameName": "Player One", "tagLine": "TEST", "puuid": "client-puuid-1",
                "summonerLevel": 798, "profileIconId": 523}

    def setUp(self):
        for item in (cfg.opggAccount, cfg.opggLookupRegion):
            self.addCleanup(cfg.set, item, cfg.get(item))
        cfg.set(cfg.opggAccount, {})
        cfg.set(cfg.opggLookupRegion, "")

    def test_nothing_is_remembered_at_first(self):
        self.assertIsNone(opgg_source.rememberedAccount())
        self.assertIsNone(opgg_source.lastLookupRegion())

    def test_the_account_of_a_server_opgg_covers_is_saved(self):
        opgg_source.rememberAccount(self.SUMMONER, "NA1")

        account = {"gameName": "Player One", "tagLine": "TEST", "region": "na",
                   "puuid": "client-puuid-1"}
        self.assertEqual(opgg_source.rememberedAccount(), account)
        self.assertEqual(cfg.get(cfg.opggAccount), account)
        with open(cfg.file, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["Other"]["OpggAccount"], account)

        # another account replaces it as a whole new dict
        before = cfg.get(cfg.opggAccount)
        opgg_source.rememberAccount(dict(self.SUMMONER, gameName="Player Two",
                                         puuid="client-puuid-2"), "EUW1")
        self.assertEqual(opgg_source.rememberedAccount(),
                         {"gameName": "Player Two", "tagLine": "TEST", "region": "euw",
                          "puuid": "client-puuid-2"})
        self.assertEqual(before, account)

    def test_a_server_opgg_does_not_cover_changes_nothing(self):
        opgg_source.rememberAccount(self.SUMMONER, "NA1")
        for server in ("HN1", "PBE1", None):
            opgg_source.rememberAccount(dict(self.SUMMONER, gameName="Other"), server)
        self.assertEqual(opgg_source.rememberedAccount()["gameName"], "Player One")

    def test_an_incomplete_saved_account_counts_as_none(self):
        good = {"gameName": "Player One", "tagLine": "TEST", "region": "na",
                "puuid": "client-puuid-1"}
        for saved in ({}, dict(good, region="cn"), dict(good, tagLine=""),
                      dict(good, puuid=None), {k: v for k, v in good.items() if k != "gameName"},
                      "Player One#TEST"):
            with self.subTest(saved=saved):
                cfg.set(cfg.opggAccount, saved)
                self.assertIsNone(opgg_source.rememberedAccount())
        cfg.set(cfg.opggAccount, dict(good, extra=1))
        self.assertEqual(opgg_source.rememberedAccount(), good)

    def test_the_last_lookup_region(self):
        opgg_source.setLastLookupRegion("EUW")
        self.assertEqual(opgg_source.lastLookupRegion(), "euw")
        self.assertEqual(cfg.get(cfg.opggLookupRegion), "euw")
        with self.assertRaises(ValueError):
            opgg_source.setLastLookupRegion("cn")
        self.assertEqual(opgg_source.lastLookupRegion(), "euw")
        cfg.set(cfg.opggLookupRegion, "moon")
        self.assertIsNone(opgg_source.lastLookupRegion())


# ---------------------------------------------------------------- requests

class TransportTest(unittest.TestCase):
    """the real _post over a stand-in for aiohttp.ClientSession"""

    def post(self, status, body=None, requestError=None, bodyError=None, seen=None):
        """
        (result of _post, what the stand-in saw). `requestError` is raised when the request
        is sent and `bodyError` when the body is read; `seen` is filled also when _post raises
        """
        seen = {} if seen is None else seen

        class Response:
            def __init__(self):
                self.status = status

            async def __aenter__(self):
                if requestError is not None:
                    raise requestError
                return self

            async def __aexit__(self, *exc):
                return False

            async def json(self, **kwargs):
                seen["json"] = kwargs
                if bodyError is not None:
                    raise bodyError
                return body

        class Session:
            def __init__(self, **kwargs):
                seen["session"] = kwargs

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                seen["closed"] = True
                return False

            def post(self, url, **kwargs):
                seen["url"], seen["post"] = url, kwargs
                return Response()

        with mock.patch.object(opgg_source.aiohttp, "ClientSession", Session):
            return run(opgg_source._post({"id": 1})), seen

    def test_one_request_as_opgg_history_sends_it(self):
        result, seen = self.post(200, {"result": {}})

        self.assertEqual(result, (200, {"result": {}}))
        self.assertEqual(seen["url"], opgg_history.URL)
        self.assertEqual(seen["post"], {
            "json": {"id": 1}, "proxy": None,
            "headers": {"Accept": "application/json, text/event-stream"}})
        self.assertEqual(list(seen["session"]), ["timeout"])
        self.assertEqual(seen["session"]["timeout"].total, opgg_history.TIMEOUT)
        self.assertEqual(seen["json"], {"content_type": None})
        self.assertTrue(seen["closed"])

    def test_the_body_of_another_status_is_not_read(self):
        result, seen = self.post(429, {"result": {}})
        self.assertEqual(result, (429, None))
        self.assertNotIn("json", seen)
        self.assertTrue(seen["closed"])

    def test_the_session_is_closed_when_the_request_or_the_body_fails(self):
        for label, kwargs in (
                ("the request fails", {"requestError": aiohttp.ClientConnectionError("secret")}),
                ("the request times out", {"requestError": asyncio.TimeoutError()}),
                ("the body is cut", {"bodyError": aiohttp.ClientPayloadError("secret")}),
                ("the body is not JSON", {"bodyError": ValueError("secret")}),
                ("the call is cancelled", {"bodyError": asyncio.CancelledError()})):
            with self.subTest(label=label):
                seen = {}
                error = next(iter(kwargs.values()))
                with self.assertRaises(type(error)) as raised:
                    self.post(200, {"result": {}}, seen=seen, **kwargs)
                if not isinstance(error, asyncio.CancelledError):
                    self.assertIs(raised.exception, error)
                self.assertEqual(seen["url"], opgg_history.URL)
                self.assertEqual("json" in seen, "bodyError" in kwargs)
                self.assertTrue(seen.get("closed"))


class RequestTest(_Case):
    def test_the_three_tool_calls(self):
        self.player()
        run(opgg_source.fetchDetail(SOLO, PLAYER))

        self.assertEqual(sorted(self.opgg.tools()), sorted([
            opgg_source.PROFILE_TOOL, opgg_source.MATCHES_TOOL, opgg_source.DETAIL_TOOL]))
        for call in self.opgg.calls:
            self.assertEqual({k: v for k, v in call.items() if k != "params"},
                             {"jsonrpc": "2.0", "id": 1, "method": "tools/call"})
            self.assertEqual(sorted(call["params"]), ["arguments", "name"])
        self.assertEqual(self.opgg.arguments(opgg_source.PROFILE_TOOL), [{
            "game_name": "Player One", "tag_line": "TEST", "region": "NA",
            "desired_output_fields": opgg_source.PROFILE_FIELDS, "client_app": "Seraphine"}])
        self.assertEqual(self.opgg.arguments(opgg_source.MATCHES_TOOL), [{
            "game_name": "Player One", "tag_line": "TEST", "region": "NA", "limit": 20,
            "desired_output_fields": ["data.game_history"], "client_app": "Seraphine"}])
        # the time is sent back as OP.GG wrote it in the list
        self.assertEqual(self.opgg.arguments(opgg_source.DETAIL_TOOL), [{
            "region": "NA", "game_id": SOLO_ID, "created_at": "2026-12-17T14:12:36+09:00",
            "desired_output_fields": opgg_source.DETAIL_FIELDS, "client_app": "Seraphine"}])

    def test_profile_and_list_are_asked_at_the_same_time(self):
        async def go():
            self.opgg.gate = asyncio.Event()
            task = asyncio.ensure_future(opgg_source.fetchPlayer(REGION, NAME, TAG))
            for _ in range(5):
                await asyncio.sleep(0)
            waiting = self.opgg.active
            self.opgg.gate.set()
            await task
            return waiting

        self.assertEqual(run(go()), 2)

    def test_the_limit_is_five_to_twenty(self):
        for limit in (4, 21, 0):
            with self.assertRaises(ValueError):
                self.player(limit=limit)
        self.assertEqual(self.opgg.calls, [])
        self.player(limit=5)
        self.assertEqual(self.opgg.arguments(opgg_source.MATCHES_TOOL)[0]["limit"], 5)

    def test_at_most_four_requests_run_at_a_time(self):
        async def go():
            self.opgg.gate = asyncio.Event()
            tasks = [asyncio.ensure_future(opgg_source.fetchProfile(REGION, f"Nobody {n}", "X"))
                     for n in range(10)]
            for _ in range(10):
                await asyncio.sleep(0)
            waiting = self.opgg.active
            self.opgg.gate.set()
            return waiting, await asyncio.gather(*tasks, return_exceptions=True)

        waiting, results = run(go())
        self.assertEqual((waiting, self.opgg.maxActive), (4, opgg_source.MAX_REQUESTS))
        self.assertEqual([type(r) for r in results], [PlayerNotFound] * 10)
        self.assertEqual(len(self.opgg.calls), 10)

    def test_an_unknown_player_is_player_not_found(self):
        for kwargs in ({}, {"force": True}):
            with self.assertRaises(PlayerNotFound) as raised:
                run(opgg_source.fetchPlayer(REGION, "Nobody", "X", **kwargs))
            self.assertEqual(str(raised.exception), "")
        with self.assertRaises(PlayerNotFound):
            run(opgg_source.fetchProfile(REGION, "Nobody", "X"))
        # nothing is kept of a failed lookup: each call asked again
        self.assertEqual(self.opgg.tools().count(opgg_source.PROFILE_TOOL), 3)
        self.assertEqual(opgg_source._cache, {})
        self.assertEqual(self.logLines(), [])

    def test_every_other_failure_is_an_opgg_error_with_the_type_name_only(self):
        cases = (
            (500, "HTTP 500"),
            (aiohttp.ClientConnectionError("secret text"), "ClientConnectionError"),
            (asyncio.TimeoutError(), "TimeoutError"),
            (RuntimeError("secret text"), "RuntimeError"),
            ([1, 2], "BadAnswer"),
            ({"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "secret text"}},
             "RpcError"),
            ({"result": "secret text"}, "BadAnswer"),
            ({"result": {"isError": True, "content": [{"type": "text", "text": "secret text"}]}},
             "ToolError"),
            ({"result": {"content": [{"type": "image", "data": "secret text"}]}}, "NoText"),
            (textBody("secret text that is not in the format"), "ValueError"),
            (textBody(fixtureText("opgg_matches.txt")), "KeyError"),
            (textBody(changed(fixtureText("opgg_profile.txt"), ('"Player One"', "null"))),
             "ValueError"),
        )
        for failure, reason in cases:
            with self.subTest(reason=reason, failure=type(failure).__name__):
                resetOpggSource()
                del LOG_RECORDS[:]
                self.opgg.failure = {opgg_source.PROFILE_TOOL: failure}
                with self.assertRaises(OpggError) as raised:
                    self.player()
                self.assertEqual(str(raised.exception), reason)
                self.assertEqual(self.logLines(), [
                    f"WARNING - [OpggSource] lol_get_summoner_profile failed: {reason}"])
                self.assertNothingPrivateLogged()
                self.assertEqual([k for k in opgg_source._cache if k[0] == "profile"], [])

        self.opgg.failure = {}
        self.assertEqual(self.player()["summoner"]["puuid"], PLAYER)

    def test_a_cancelled_lookup_stays_cancelled_and_stops_both_requests(self):
        async def go():
            self.opgg.gate = asyncio.Event()
            task = asyncio.ensure_future(opgg_source.fetchPlayer(REGION, NAME, TAG))
            for _ in range(5):
                await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            for _ in range(5):
                await asyncio.sleep(0)
            return self.opgg.active

        self.assertEqual(run(go()), 0)
        self.assertEqual(opgg_source._cache, {})

    def test_a_failed_profile_stops_the_list_request(self):
        async def go():
            held = asyncio.Event()
            listRequest = []

            # the list request waits on its own gate; the profile is answered at once
            async def post(payload):
                if payload["params"]["name"] != opgg_source.MATCHES_TOOL:
                    return await self.opgg.post(payload)
                listRequest.append("sent")
                try:
                    await held.wait()
                except asyncio.CancelledError:
                    listRequest.append("cancelled")
                    raise
                listRequest.append("answered")
                return self.opgg.answer(payload)

            self.opgg.failure = {opgg_source.PROFILE_TOOL: 500}
            with mock.patch.object(opgg_source, "_post", post):
                with self.assertRaises(OpggError) as raised:
                    await opgg_source.fetchPlayer(REGION, NAME, TAG)
                for _ in range(5):
                    await asyncio.sleep(0)
                afterError = list(listRequest)
                waiting = len(asyncio.all_tasks()) - 1
                # the gate opens only now: a request that was not stopped would be answered
                held.set()
                for _ in range(5):
                    await asyncio.sleep(0)
            return str(raised.exception), afterError, waiting

        reason, afterError, waiting = run(go())
        self.assertEqual(reason, "HTTP 500")
        self.assertEqual(afterError, ["sent", "cancelled"])
        self.assertEqual(waiting, 0)
        self.assertEqual(self.opgg.tools(), [opgg_source.PROFILE_TOOL])
        self.assertEqual(opgg_source._cache, {})


class CacheTest(_Case):
    def test_profile_and_list_are_used_again_for_three_minutes(self):
        first = self.player()
        second = self.player()
        self.assertEqual(len(self.opgg.calls), 2)
        self.assertEqual(second, first)
        self.assertIsNot(second["games"]["games"][0], first["games"]["games"][0])

        ageCache(opgg_history.CACHE_TTL - 5)
        self.player()
        self.assertEqual(len(self.opgg.calls), 2)
        ageCache(10)
        self.player()
        self.assertEqual(len(self.opgg.calls), 4)

    def test_force_asks_again(self):
        self.player()
        self.player(force=True)
        self.assertEqual(sorted(self.opgg.tools()),
                         sorted([opgg_source.PROFILE_TOOL, opgg_source.MATCHES_TOOL] * 2))
        run(opgg_source.fetchProfile(REGION, NAME, TAG))
        self.assertEqual(len(self.opgg.calls), 4)
        run(opgg_source.fetchProfile(REGION, NAME, TAG, force=True))
        self.assertEqual(len(self.opgg.calls), 5)

    def test_another_spelling_of_the_same_name_uses_the_same_answer(self):
        self.player()
        run(opgg_source.fetchPlayer("NA", "player one", "test"))
        self.assertEqual(len(self.opgg.calls), 2)

    def test_another_limit_asks_for_the_list_only(self):
        self.player()
        self.player(limit=10)
        self.assertEqual(self.opgg.tools().count(opgg_source.PROFILE_TOOL), 1)
        self.assertEqual([a["limit"] for a in self.opgg.arguments(opgg_source.MATCHES_TOOL)],
                         [20, 10])

    def test_a_lookup_is_also_kept_under_the_riot_id_opgg_gives(self):
        # OP.GG finds the player under a spelling without the space
        profile, matches = fixtureText("opgg_profile.txt"), fixtureText("opgg_matches.txt")
        self.opgg.add(REGION, "playerone", TAG, profile, matches)
        data = run(opgg_source.fetchPlayer(REGION, "playerone", TAG))
        self.assertEqual(data["summoner"]["puuid"], PLAYER)
        self.assertEqual(len(self.opgg.calls), 2)

        self.player()
        self.assertEqual(len(self.opgg.calls), 2)
        run(opgg_source.fetchDetail(SOLO, PLAYER))

        # forgetting the player drops both spellings
        opgg_source.forget(PLAYER)
        self.player()
        self.assertEqual(len(self.opgg.calls), 5)
        run(opgg_source.fetchPlayer(REGION, "playerone", TAG))
        self.assertEqual(len(self.opgg.calls), 7)

    def test_forget_drops_the_profile_and_list_of_that_player_only(self):
        self.opgg.add(REGION, "Player Two", TAG,
                      *playerTexts("Player Two", "fixturePuuidOther"))
        self.player()
        run(opgg_source.fetchPlayer(REGION, "Player Two", TAG))
        self.assertEqual(len(self.opgg.calls), 4)

        opgg_source.forget(PLAYER)
        run(opgg_source.fetchPlayer(REGION, "Player Two", TAG))
        self.assertEqual(len(self.opgg.calls), 4)
        self.player()
        self.assertEqual(len(self.opgg.calls), 6)
        for other in ("opgg:na:Nobody#X", SOLO, "client-puuid", None):
            opgg_source.forget(other)
        self.player()
        self.assertEqual(len(self.opgg.calls), 6)

    def test_a_profile_that_cannot_be_converted_is_not_kept(self):
        good = fixtureText("opgg_profile.txt")
        for label, bad, reason in (
                ("an unknown tier", ('TierInfo("DIAMOND",1,63)', 'TierInfo("WOOD",1,63)'),
                 "ValueError"),
                ("no level", ('profileIcon523.jpg",798,', 'profileIcon523.jpg",null,'),
                 "TypeError"),
                ("no icon number", ("profileIcon523.jpg", "profileIcon.jpg"),
                 "AttributeError")):
            with self.subTest(label=label):
                resetOpggSource()
                del self.opgg.calls[:]
                self.opgg.add(REGION, NAME, TAG, profile=changed(good, bad))
                for lookup in (opgg_source.fetchProfile, opgg_source.fetchPlayer):
                    with self.assertRaises(OpggError) as raised:
                        run(lookup(REGION, NAME, TAG))
                    self.assertEqual(str(raised.exception), reason)
                    self.assertEqual([k for k in opgg_source._cache if k[0] == "profile"], [])
                    self.assertEqual((opgg_source._puuids, opgg_source._aliases), ({}, {}))
                self.assertEqual(self.opgg.tools().count(opgg_source.PROFILE_TOOL), 2)

                # OP.GG answers well again: the same lookup asks again and gives the player
                self.opgg.add(REGION, NAME, TAG, profile=good)
                self.assertEqual(self.player()["summoner"]["puuid"], PLAYER)
                self.assertEqual(self.opgg.tools().count(opgg_source.PROFILE_TOOL), 3)
                self.assertNothingPrivateLogged()

    def test_old_entries_are_dropped_when_a_new_one_is_stored(self):
        self.player()
        ageCache(opgg_history.CACHE_TTL + 1)
        self.opgg.add(REGION, "Player Two", TAG,
                      *playerTexts("Player Two", "fixturePuuidOther"))
        run(opgg_source.fetchPlayer(REGION, "Player Two", TAG))
        self.assertEqual({key[2] for key in opgg_source._cache}, {"player two"})


class PauseTest(_Case):
    def test_no_request_for_ten_minutes_after_403_or_429(self):
        for status in (403, 429):
            with self.subTest(status=status):
                resetOpggSource()
                del self.opgg.calls[:], LOG_RECORDS[:]
                self.opgg.failure = {}
                cached = self.player()
                self.opgg.failure = {"all": status}
                before = time.monotonic()
                with self.assertRaises(OpggError) as raised:
                    run(opgg_source.fetchProfile(REGION, "Nobody", "X"))
                self.assertEqual(str(raised.exception), f"HTTP {status}")
                self.assertAlmostEqual(opgg_history._pausedUntil - before, 600, delta=5)
                self.assertIn(f"WARNING - [OpggSource] OP.GG answered HTTP {status}: "
                              "no request for 600 s", self.logLines())

                self.opgg.failure = {}
                sent = len(self.opgg.calls)
                for call in (opgg_source.fetchProfile(REGION, "Nobody", "X"),
                             opgg_source.fetchPlayer(REGION, "Nobody", "X"),
                             opgg_source.fetchPlayer(REGION, NAME, TAG, force=True),
                             opgg_source.fetchDetail(SOLO, PLAYER)):
                    with self.assertRaises(OpggError) as raised:
                        run(call)
                    self.assertEqual(str(raised.exception), "Paused")
                self.assertEqual(len(self.opgg.calls), sent)
                # what is cached is still given
                self.assertEqual(self.player(), cached)
                self.assertEqual(len(self.opgg.calls), sent)

                # ten minutes later requests go out again
                opgg_history._pausedUntil = time.monotonic() - 1
                run(opgg_source.fetchDetail(SOLO, PLAYER))
                self.assertEqual(len(self.opgg.calls), sent + 1)

    def test_requests_that_waited_for_a_slot_are_not_sent(self):
        async def go():
            self.opgg.gate = asyncio.Event()
            tasks = [asyncio.ensure_future(opgg_source.fetchProfile(REGION, f"Nobody {n}", "X"))
                     for n in range(6)]
            for _ in range(10):
                await asyncio.sleep(0)
            self.opgg.failure = {"all": 429}
            self.opgg.gate.set()
            return await asyncio.gather(*tasks, return_exceptions=True)

        results = run(go())
        self.assertEqual([str(r) for r in results], ["HTTP 429"] * 4 + ["Paused"] * 2)
        self.assertEqual(len(self.opgg.calls), 4)

    def test_another_status_does_not_pause(self):
        self.opgg.failure = {"all": 500}
        with self.assertRaises(OpggError):
            self.player()
        self.assertEqual(opgg_history._pausedUntil, 0.0)
        self.opgg.failure = {}
        self.assertEqual(self.player()["summoner"]["puuid"], PLAYER)


# ---------------------------------------------------------------- profile and match list

class PlayerTest(_Case):
    def test_the_result_of_a_lookup(self):
        data = self.player()

        self.assertEqual(sorted(data), ["games", "rank", "region", "rows", "skipped",
                                        "summoner", "updatedAt", "url"])
        self.assertEqual(data["summoner"], {
            "gameName": "Player One", "tagLine": "TEST", "puuid": PLAYER,
            "profileIconId": 523, "summonerLevel": 798, "xpSinceLastLevel": 0,
            "xpUntilNextLevel": 1, "privacy": "PUBLIC"})
        self.assertEqual(data["region"], "na")
        self.assertEqual(data["url"], "https://op.gg/lol/summoners/na/Player%20One-TEST")
        self.assertEqual(data["updatedAt"], int(datetime.datetime(
            2026, 12, 24, 16, 14, 23, tzinfo=KST).timestamp() * 1000))
        self.assertEqual(data["skipped"], 0)
        self.assertEqual(data["games"]["gameCount"], 2)
        self.assertEqual([game["gameId"] for game in data["games"]["games"]], [SOLO, SECOND])
        self.assertEqual(list(data["rows"]), [SOLO, SECOND])
        self.assertTrue(all(opgg_source.isGameId(gameId) for gameId in data["rows"]))
        self.assertEqual(self.logLines(), [])

    def test_the_player_id_uses_the_riot_id_as_opgg_writes_it(self):
        data = run(opgg_source.fetchPlayer("NA", "player one", "test"))
        self.assertEqual(data["summoner"]["puuid"], PLAYER)
        self.assertEqual((data["summoner"]["gameName"], data["summoner"]["tagLine"]),
                         ("Player One", "TEST"))
        self.assertEqual(data["region"], "na")

    def test_both_ranked_queues_are_always_there_with_the_same_keys(self):
        queues = self.player()["rank"]["queueMap"]

        self.assertEqual(queues, {
            "RANKED_SOLO_5x5": {
                "tier": "DIAMOND", "division": "I", "leaguePoints": 63, "wins": 571,
                "losses": 561, "highestTier": "GRANDMASTER", "highestDivision": "",
                "highestLp": 828, "previousSeasonEndTier": "DIAMOND",
                "previousSeasonEndDivision": "I", "previousSeasonEndLp": 75},
            # unranked in Flex: empty tier and zeros; last season's Flex rank comes from
            # previous_season_tiers
            "RANKED_FLEX_SR": {
                "tier": "", "division": "", "leaguePoints": 0, "wins": 0, "losses": 0,
                "highestTier": "", "highestDivision": "", "previousSeasonEndTier": "EMERALD",
                "previousSeasonEndDivision": "I", "previousSeasonEndLp": 75}})

    def test_the_rank_block_of_the_page_reads_the_ranked_stats(self):
        self.assertEqual(payloads.parseDetailRankInfo(self.player()["rank"]), [
            ["Ranked Solo", "1132", "50 %", "571", "561", "Diamond I", "63", "Grandmaster ",
             "Diamond I"],
            ["Ranked Flex", "0", "--", "0", "0", "-- ", "0", "-- ", "Emerald I"]])

    def test_ranks_the_profile_does_not_have(self):
        text = changed(
            fixtureText("opgg_profile.txt"),
            # no rank this season, a season high without LP
            ('LeagueStat("SOLORANKED",TierInfo("DIAMOND",1,63),571,561,',
             'LeagueStat("SOLORANKED",TierInfo(null,null,null),null,null,'))
        text = re.sub(r'RankInfo\("GRANDMASTER",1,828,', 'RankInfo("GRANDMASTER",1,null,', text)
        # no season before the current one
        text = withoutPreviousSeasons(text)
        self.opgg.add(REGION, NAME, TAG, profile=text)

        queues = self.player()["rank"]["queueMap"]
        self.assertEqual(queues["RANKED_SOLO_5x5"], {
            "tier": "", "division": "", "leaguePoints": 0, "wins": 0, "losses": 0,
            "highestTier": "GRANDMASTER", "highestDivision": "", "previousSeasonEndTier": "",
            "previousSeasonEndDivision": ""})
        self.assertEqual((queues["RANKED_FLEX_SR"]["previousSeasonEndTier"],
                          queues["RANKED_FLEX_SR"]["previousSeasonEndDivision"]), ("", ""))

    def previousRanks(self, text, now=NOW):
        """(solo tier, solo division, flex tier, flex division) of last season in a profile
        that is read at the time `now`"""
        self.opgg.add(REGION, NAME, TAG, profile=text)
        resetOpggSource()
        with mock.patch.object(opgg_source, "_now", lambda: now):
            queues = self.player()["rank"]["queueMap"]
        return tuple(queues[queue][key] for queue in ("RANKED_SOLO_5x5", "RANKED_FLEX_SR")
                     for key in ("previousSeasonEndTier", "previousSeasonEndDivision"))

    def test_the_previous_season_follows_the_season_ids_of_the_profile(self):
        text = fixtureText("opgg_profile.txt")
        expected = self.player()["rank"]["queueMap"]

        # every season id two higher, as after a season change: the same card
        self.opgg.add(REGION, NAME, TAG, profile=seasonsShifted(text, 2))
        resetOpggSource()
        self.assertEqual(self.player()["rank"]["queueMap"], expected)

    def test_the_previous_season_is_the_newest_one_below_the_current_season(self):
        text = fixtureText("opgg_profile.txt")
        self.assertEqual(self.previousRanks(text), ("DIAMOND", "I", "EMERALD", "I"))

        # the 2026 season (33) has ended and is the first entry of the list; 35 is running
        ended = changed(
            text,
            ("[PreviousSeasonTier(31,",
             '[PreviousSeasonTier(33,[RankEntrie2("SOLORANKED",RankInfo("PLATINUM",2,40,'
             '"2027-01-07T18:44:00+09:00")),RankEntrie2("FLEXRANKED",RankInfo("GOLD",3,10,'
             '"2027-01-07T18:33:46+09:00"))]),PreviousSeasonTier(31,'),
            ("PreviousSeasonTier(33,[RankEntrie3(", "PreviousSeasonTier(35,[RankEntrie3("))
        self.assertEqual(self.previousRanks(ended, datetime.datetime(2027, 2, 1, tzinfo=UTC)),
                         ("PLATINUM", "II", "GOLD", "III"))

        # the list in another order: the largest id counts, not the first entry
        newest, older = seasonEntries(text)[:2]
        mixed = changed(text, (f"{newest},{older}", f"{older},{newest}"))
        self.assertEqual(self.previousRanks(mixed), ("DIAMOND", "I", "EMERALD", "I"))

        # An entry with the id of the current season is not the previous season. Read while
        # the rank of season 29 (recorded on 2025-01-09) is at most 380 days old
        same = changed(text, ("PreviousSeasonTier(31,", "PreviousSeasonTier(33,"))
        self.assertEqual(self.previousRanks(same, datetime.datetime(2025, 12, 25, tzinfo=UTC)),
                         ("DIAMOND", "III", "", ""))

    def test_without_a_current_season_id_the_previous_season_is_the_newest_entry(self):
        current = ('PreviousSeasonTier(33,[RankEntrie3("SOLORANKED",RankInfo("GRANDMASTER",1,'
                   '828,"2026-01-13T14:40:06+09:00"))])')
        for replacement in ("null", 'PreviousSeasonTier(null,[RankEntrie3("SOLORANKED",'
                                    'RankInfo("GRANDMASTER",1,828,"2026-01-13T14:40:06+09:00"))])'):
            with self.subTest(replacement=replacement[:30]):
                text = changed(fixtureText("opgg_profile.txt"), (current, replacement))
                self.assertEqual(self.previousRanks(text), ("DIAMOND", "I", "EMERALD", "I"))
                self.assertEqual(self.previousRanks(seasonsShifted(text, 2)),
                                 ("DIAMOND", "I", "EMERALD", "I"))

    def test_a_previous_season_without_a_season_id_is_an_error(self):
        self.opgg.add(REGION, NAME, TAG, profile=changed(
            fixtureText("opgg_profile.txt"),
            ("PreviousSeasonTier(29,", "PreviousSeasonTier(null,")))
        with self.assertRaises(OpggError) as raised:
            self.player()
        self.assertEqual(str(raised.exception), "TypeError")

    def test_the_profile_request_asks_for_the_day_each_previous_rank_was_recorded(self):
        fields = opgg_source.PROFILE_FIELDS
        self.assertIn("data.summoner.previous_season_tiers[].rank_entries[].rank_info."
                      "{tier,division,lp,created_at}", fields)
        # the Solo rank of last season is read from previous_season_tiers as well
        self.assertEqual([field for field in fields if "previous_seasons" in field], [])

    def test_last_seasons_ranks_of_both_queues_are_read_from_previous_season_tiers(self):
        text = fixtureText("opgg_profile.txt")
        # what previous_seasons holds, and whether it holds anything, changes nothing
        other = changed(text, ('PreviousSeason(31,TierInfo("DIAMOND",1,75))',
                               'PreviousSeason(31,TierInfo("GOLD",4,0))'))
        self.assertEqual(self.previousRanks(other), ("DIAMOND", "I", "EMERALD", "I"))
        empty, count = re.subn(r'\[PreviousSeason\(.*?\)\)\],(?=\[PreviousSeasonTier\()', "[],",
                               text)
        self.assertEqual(count, 1)
        self.assertEqual(self.previousRanks(empty), ("DIAMOND", "I", "EMERALD", "I"))

        tiers = changed(text, ('RankEntrie("SOLORANKED",RankInfo("DIAMOND",1,75,',
                               'RankEntrie("SOLORANKED",RankInfo("GOLD",2,75,'))
        self.assertEqual(self.previousRanks(tiers), ("GOLD", "II", "EMERALD", "I"))

    def test_a_season_opgg_leaves_out_gives_no_last_season_rank(self):
        # The player had no rank in the 2025 season (31), so the newest entry is the last
        # split of 2024 (29). Its Solo rank was recorded on 2025-01-09, 715 days before NOW
        skipped = withoutSeason(fixtureText("opgg_profile.txt"), 31)
        self.assertEqual(seasonEntries(skipped)[0][:22], "PreviousSeasonTier(29,")
        self.assertEqual(self.previousRanks(skipped), ("", "", "", ""))

        # the card of that player equals the card of a player with no earlier season at all
        skippedCard = self.player()["rank"]["queueMap"]
        self.opgg.add(REGION, NAME, TAG,
                      profile=withoutPreviousSeasons(fixtureText("opgg_profile.txt")))
        resetOpggSource()
        self.assertEqual(skippedCard, self.player()["rank"]["queueMap"])
        self.assertEqual(self.logLines(), [])

        # the same entry is last season's rank while it is at most 380 days old
        self.assertEqual(self.previousRanks(skipped, datetime.datetime(2025, 12, 25, tzinfo=UTC)),
                         ("DIAMOND", "III", "", ""))

    def test_a_rank_counts_as_last_seasons_for_380_days_after_it_was_recorded(self):
        text = fixtureText("opgg_profile.txt")
        solo = datetime.datetime(2026, 1, 8, 18, 44, 0, tzinfo=KST)
        flex = datetime.datetime(2026, 1, 8, 18, 33, 46, tzinfo=KST)
        self.assertEqual(opgg_source.LAST_SEASON_DAYS, 380)
        day = datetime.timedelta(days=1)
        second = datetime.timedelta(seconds=1)
        for now, expected in (
                (flex + 380 * day, ("DIAMOND", "I", "EMERALD", "I")),
                # each queue by its own time: Flex was recorded ten minutes before Solo
                (flex + 380 * day + second, ("DIAMOND", "I", "", "")),
                (solo + 380 * day, ("DIAMOND", "I", "", "")),
                (solo + 380 * day + second, ("", "", "", "")),
                (solo + 381 * day, ("", "", "", "")),
                # read by a clock that is behind the time of the record
                (flex - second, ("DIAMOND", "I", "EMERALD", "I"))):
            with self.subTest(now=now.isoformat()):
                self.assertEqual(self.previousRanks(text, now), expected)

    def test_a_rank_recorded_400_days_ago_is_no_last_season_rank(self):
        text = fixtureText("opgg_profile.txt")
        days = datetime.timedelta(days=400)
        # the ranks of the 2025 season (31), recorded on 2026-01-08
        self.assertEqual(
            self.previousRanks(text, datetime.datetime(2026, 1, 8, 18, 44, 0, tzinfo=KST) + days),
            ("", "", "", ""))
        # The player had no rank in the 2025 season, so the newest entry is the last split of
        # 2024 (29), whose Solo rank was recorded on 2025-01-09. Read in the 2026 season
        skipped = withoutSeason(text, 31)
        self.assertEqual(
            self.previousRanks(skipped,
                               datetime.datetime(2025, 1, 9, 18, 33, 7, tzinfo=KST) + days),
            ("", "", "", ""))

    def test_a_previous_rank_without_a_usable_time_is_no_rank(self):
        solo = 'RankInfo("DIAMOND",1,75,"2026-01-08T18:44:00+09:00")'
        for label, bad in (
                ("no time", 'RankInfo("DIAMOND",1,75,null)'),
                ("no such key", 'TierInfo("DIAMOND",1,75)'),
                ("a number", 'RankInfo("DIAMOND",1,75,1767865440)'),
                ("not a time", 'RankInfo("DIAMOND",1,75,"last winter")'),
                ("no UTC offset", 'RankInfo("DIAMOND",1,75,"2026-01-08T18:44:00")')):
            with self.subTest(label=label):
                text = changed(fixtureText("opgg_profile.txt"), (solo, bad))
                self.assertEqual(self.previousRanks(text), ("", "", "EMERALD", "I"))
                self.assertEqual(self.logLines(), [])

    def test_league_points_wins_and_losses_must_be_whole_numbers(self):
        stat = 'LeagueStat("SOLORANKED",TierInfo("DIAMOND",1,63),571,561,'
        for label, bad in (
                ("lp", 'LeagueStat("SOLORANKED",TierInfo("DIAMOND",1,12.5),571,561,'),
                ("lp", 'LeagueStat("SOLORANKED",TierInfo("DIAMOND",1,"63"),571,561,'),
                ("wins", 'LeagueStat("SOLORANKED",TierInfo("DIAMOND",1,63),571.5,561,'),
                ("wins", 'LeagueStat("SOLORANKED",TierInfo("DIAMOND",1,63),true,561,'),
                ("losses", 'LeagueStat("SOLORANKED",TierInfo("DIAMOND",1,63),571,"561",')):
            with self.subTest(label=label, bad=bad[-24:]):
                resetOpggSource()
                self.opgg.add(REGION, NAME, TAG,
                              profile=changed(fixtureText("opgg_profile.txt"), (stat, bad)))
                with self.assertRaises(OpggError) as raised:
                    self.player()
                self.assertEqual(str(raised.exception), "TypeError")

    def test_a_profile_never_updated_has_no_update_time(self):
        self.opgg.add(REGION, NAME, TAG, profile=changed(
            fixtureText("opgg_profile.txt"), ('798,"2026-12-24T16:14:23+09:00"', "798,null")))
        self.assertIsNone(self.player()["updatedAt"])

    def test_an_empty_list(self):
        self.opgg.add(REGION, NAME, TAG, matches=fixtureText("opgg_matches_empty.txt"))
        data = self.player()
        self.assertEqual((data["games"], data["rows"], data["skipped"]),
                         ({"gameCount": 0, "games": []}, {}, 0))

    def test_a_failed_list_gives_the_profile_alone(self):
        for failure in (500, aiohttp.ClientConnectionError("secret text"), NOT_FOUND,
                        textBody(fixtureText("opgg_profile.txt"))):
            with self.subTest(failure=type(failure).__name__):
                resetOpggSource()
                self.opgg.failure = {opgg_source.MATCHES_TOOL: failure}
                data = self.player()
                self.assertIsNone(data["games"])
                self.assertEqual((data["rows"], data["skipped"]), ({}, 0))
                self.assertEqual(data["summoner"]["puuid"], PLAYER)
                self.assertIn("RANKED_SOLO_5x5", data["rank"]["queueMap"])
                self.assertNothingPrivateLogged()

        # the failure is not cached: the next lookup has the games
        self.opgg.failure = {}
        self.assertEqual(self.player()["games"]["gameCount"], 2)


class ClockTest(unittest.TestCase):
    """the time opgg_source reads in the app: no test of this class replaces _now"""

    def setUp(self):
        resetOpggSource()
        self.addCleanup(resetOpggSource)
        # the function of the module itself, not the stand-in of FakeOpgg.install
        self.assertEqual((opgg_source._now.__module__, opgg_source._now.__name__),
                         ("app.lol.opgg_source", "_now"))

    def test_the_current_time_carries_a_utc_offset(self):
        now = opgg_source._now()
        self.assertIsInstance(now, datetime.datetime)
        self.assertIsNotNone(now.utcoffset())
        # it is the time of the system clock
        self.assertLess(abs(now - datetime.datetime.now(UTC)), datetime.timedelta(minutes=1))

    def test_the_age_of_a_rank_is_measured_from_the_current_time(self):
        # last season's ranks were recorded 10 days (Solo) and 400 days (Flex) before the
        # time of the system clock, whatever the date is
        now = datetime.datetime.now(KST)
        solo, flex = ((now - datetime.timedelta(days=days)).isoformat(timespec="seconds")
                      for days in (10, 400))
        opgg = FakeOpgg()
        opgg.add(REGION, NAME, TAG, profile=changed(
            fixtureText("opgg_profile.txt"),
            ('RankInfo("DIAMOND",1,75,"2026-01-08T18:44:00+09:00")',
             f'RankInfo("DIAMOND",1,75,"{solo}")'),
            ('RankInfo("EMERALD",1,75,"2026-01-08T18:33:46+09:00")',
             f'RankInfo("EMERALD",1,75,"{flex}")')))
        with mock.patch.object(opgg_source, "_post", opgg.post):
            queues = run(opgg_source.fetchPlayer(REGION, NAME, TAG))["rank"]["queueMap"]
        self.assertEqual(
            tuple(queues[queue][key] for queue in ("RANKED_SOLO_5x5", "RANKED_FLEX_SR")
                  for key in ("previousSeasonEndTier", "previousSeasonEndDivision")),
            ("DIAMOND", "I", "", ""))


class ListGameTest(_Case):
    def test_time_queue_and_the_one_participant(self):
        data = self.player()
        solo, second = data["games"]["games"]

        ended = datetime.datetime(2026, 12, 17, 14, 12, 36, tzinfo=KST).timestamp()
        # created_at is the end of the game
        self.assertEqual(solo["gameCreation"], int((ended - 1519) * 1000))
        self.assertEqual({k: v for k, v in solo.items()
                          if k not in ("participants", "participantIdentities")}, {
            "gameId": SOLO, "gameCreation": 1797482837000, "gameDuration": 1519,
            "queueId": 420, "mapId": 11, "gameType": "MATCHED_GAME"})
        self.assertEqual((second["queueId"], second["mapId"], second["gameDuration"]),
                         (440, 11, 2447))

        self.assertEqual(solo["participants"], [{
            "participantId": 4, "teamId": 100, "championId": 115, "spell1Id": 4,
            "spell2Id": 14, "timeline": {"lane": "BOTTOM", "role": "CARRY"},
            "stats": {
                "champLevel": 14, "kills": 3, "deaths": 9, "assists": 2,
                "totalMinionsKilled": 206, "neutralMinionsKilled": 0, "goldEarned": 10842,
                "totalDamageDealtToChampions": 17886, "totalDamageTaken": 17250,
                "largestMultiKill": 1, "visionWardsBoughtInGame": 0, "wardsPlaced": 3,
                "perk0": 8229, "perkPrimaryStyle": 8200, "perkSubStyle": 8000,
                "item0": 1056, "item1": 2031, "item2": 6655, "item3": 4645, "item4": 1058,
                "item5": 1058, "item6": 0,
                "win": False, "gameEndedInEarlySurrender": False,
                "teamEarlySurrendered": False}}])
        self.assertEqual(solo["participantIdentities"], [{"participantId": 4, "player": {
            "puuid": PLAYER, "gameName": "Player One", "tagLine": "TEST"}}])
        # red side, Mid: the id the full game gives that seat
        self.assertEqual((second["participants"][0]["participantId"],
                          second["participants"][0]["teamId"],
                          second["participants"][0]["timeline"]), (8, 200,
                                                                   {"lane": "MIDDLE",
                                                                    "role": "SOLO"}))
        # OP.GG gives no vision score and no wards killed
        for key in ("visionScore", "wardsKilled"):
            self.assertNotIn(key, solo["participants"][0]["stats"])

    def test_the_identity_of_a_row_carries_the_player_id_of_the_page(self):
        # the rows write the Riot ID in another letter case than the profile
        data, games = self.listed(
            text=fixtureText("opgg_matches.txt").replace('"Player One","TEST"',
                                                         '"PLAYER ONE","test"'))

        self.assertEqual(data["summoner"]["puuid"], PLAYER)
        self.assertEqual(sorted(games), sorted([SOLO, SECOND]))
        for game in games.values():
            self.assertEqual(game["participantIdentities"][0]["player"], {
                "puuid": PLAYER, "gameName": "PLAYER ONE", "tagLine": "test"})

    def test_the_row_fields(self):
        rows = self.player()["rows"]

        self.assertEqual(rows[SOLO], {
            "source": "opgg", "junglePosition": "BOTTOM", "avgRankChecked": True,
            "laningChecked": True, "opScore": 3.04, "scoreRank": 10, "scorePlayers": 10,
            "kp": 5 / 16, "badge": None,
            "avgRank": {"tier": "MASTER", "division": "", "source": "opgg"}})
        self.assertEqual(rows[SECOND]["junglePosition"], "MIDDLE")
        self.assertEqual(rows[SECOND]["avgRank"],
                         {"tier": "DIAMOND", "division": "I", "source": "opgg"})
        self.assertEqual((rows[SECOND]["opScore"], rows[SECOND]["scoreRank"],
                          rows[SECOND]["badge"]), (6.72, 3, None))
        # (10 + 11) / the 47 kills of the red team
        self.assertEqual(rows[SECOND]["kp"], 21 / 47)

    def test_the_badge_is_the_best_score_of_the_game(self):
        for result, rank, badge in (("WIN", 1, "MVP"), ("LOSE", 1, "SVP"), ("WIN", 2, None),
                                    ("LOSE", 2, None)):
            with self.subTest(result=result, rank=rank):
                data, games = self.listed(('"LOSE",3.04,10,', f'"{result}",9.1,{rank},'))
                self.assertEqual(data["rows"][SOLO]["badge"], badge)
                self.assertEqual((data["rows"][SOLO]["opScore"], data["rows"][SOLO]["scoreRank"]),
                                 (9.1, rank))
                self.assertEqual(games[SOLO]["participants"][0]["stats"]["win"], result == "WIN")

    def test_a_remake_has_no_score_and_ended_in_early_surrender(self):
        data, games = self.listed(('"LOSE",3.04,10,', '"UNKNOWN",0,0,'))

        stats = games[SOLO]["participants"][0]["stats"]
        self.assertEqual((stats["win"], stats["gameEndedInEarlySurrender"],
                          stats["teamEarlySurrendered"]), (False, True, True))
        row = data["rows"][SOLO]
        self.assertEqual((row["opScore"], row["scoreRank"], row["badge"]), (None, None, None))
        self.assertEqual(row["scorePlayers"], 10)
        # the other game is not touched
        self.assertFalse(games[SECOND]["participants"][0]["stats"]["gameEndedInEarlySurrender"])

    def test_a_remake_has_no_score_even_with_a_score_rank(self):
        for score, rank in ((3.04, 10), (9.1, 1)):
            with self.subTest(rank=rank):
                data, games = self.listed(('"LOSE",3.04,10,', f'"UNKNOWN",{score},{rank},'))
                self.assertTrue(games[SOLO]["participants"][0]["stats"]["gameEndedInEarlySurrender"])
                row = data["rows"][SOLO]
                self.assertEqual((row["opScore"], row["scoreRank"], row["badge"]),
                                 (None, None, None))

    def test_a_score_rank_of_zero_gives_no_score(self):
        data, _ = self.listed(('"LOSE",3.04,10,', '"WIN",3.04,0,'))
        row = data["rows"][SOLO]
        self.assertEqual((row["opScore"], row["scoreRank"], row["badge"]), (None, None, None))

    def test_game_types(self):
        for gameType, (queueId, mapId) in opgg_source.GAME_TYPES.items():
            with self.subTest(gameType=gameType):
                data, games = self.listed(('"SOLORANKED"', f'"{gameType}"'))
                self.assertEqual((games[SOLO]["queueId"], games[SOLO]["mapId"]),
                                 (queueId, mapId))
                self.assertEqual(games[SOLO]["gameType"], "MATCHED_GAME")
                self.assertNotIn("otherMode", data["rows"][SOLO])
        self.assertEqual(opgg_source.GAME_TYPES, {
            "SOLORANKED": (420, 11), "FLEXRANKED": (440, 11), "NORMAL": (400, 11),
            "ARAM": (450, 12), "ARENA": (1700, 30), "RANKED5S": (710, 11),
            "ARAM_MAYHEM": (2400, 12), "ARAM_MAYHEM_CLASSIC": (2450, 12), "CLASH": (700, 11),
            "URF": (1900, 11), "NEXUS_BLITZ": (1300, 21), "BOT": (870, 11)})

    def test_a_custom_game_and_an_unknown_mode_have_no_queue(self):
        for gameMap, mapId in (("SUMMONERS_RIFT", 11), ("HOWLING_ABYSS", 12), ("NEW_MAP", -1)):
            for gameType, other in (("CUSTOM", False), ("SOMETHING_NEW", True)):
                with self.subTest(gameMap=gameMap, gameType=gameType):
                    data, games = self.listed(('"SUMMONERS_RIFT","SOLORANKED"',
                                               f'"{gameMap}","{gameType}"'))
                    self.assertEqual((games[SOLO]["queueId"], games[SOLO]["mapId"]),
                                     (0, mapId))
                    self.assertEqual(data["rows"][SOLO].get("otherMode"),
                                     True if other else None)
                    self.assertEqual("otherMode" in data["rows"][SOLO], other)

    def test_positions(self):
        for position, expected, lane, role, blue, red in (
                ("TOP", "TOP", "TOP", "SOLO", 1, 6),
                ("JUNGLE", "JUNGLE", "JUNGLE", "NONE", 2, 7),
                ("MID", "MIDDLE", "MIDDLE", "SOLO", 3, 8),
                ("ADC", "BOTTOM", "BOTTOM", "CARRY", 4, 9),
                ("SUPPORT", "UTILITY", "BOTTOM", "SUPPORT", 5, 10)):
            with self.subTest(position=position):
                data, games = self.listed(('"BLUE","ADC"', f'"BLUE","{position}"'),
                                          ('"RED","MID"', f'"RED","{position}"'))
                self.assertEqual(data["rows"][SOLO]["junglePosition"], expected)
                self.assertEqual(games[SOLO]["participants"][0]["timeline"],
                                 {"lane": lane, "role": role})
                self.assertEqual([games[g]["participants"][0]["participantId"]
                                  for g in (SOLO, SECOND)], [blue, red])
                self.assertEqual(games[SOLO]["participantIdentities"][0]["participantId"], blue)

    def test_an_unknown_position(self):
        data, games = self.listed(('"BLUE","ADC"', '"BLUE",null'))
        self.assertIsNone(data["rows"][SOLO]["junglePosition"])
        self.assertEqual(games[SOLO]["participants"][0]["timeline"],
                         {"lane": "NONE", "role": "NONE"})
        self.assertEqual(games[SOLO]["participants"][0]["participantId"], 0)

    def test_the_average_rank(self):
        master = ('AverageTierInfo("MASTER",1,'
                  '"https://opgg-static.akamaized.net/images/border_new/master.png")')
        for replacement, expected in (
                ('AverageTierInfo("GOLD",2,"")', {"tier": "GOLD", "division": "II",
                                                 "source": "opgg"}),
                ('AverageTierInfo("CHALLENGER",1,"")', {"tier": "CHALLENGER", "division": "",
                                                       "source": "opgg"}),
                ("null", None),
                ('AverageTierInfo(null,null,null)', None),
                ('AverageTierInfo("UNRANKED",null,null)', None)):
            with self.subTest(replacement=replacement):
                data, _ = self.listed((master, replacement))
                self.assertEqual(data["rows"][SOLO].get("avgRank"), expected)
                self.assertEqual("avgRank" in data["rows"][SOLO], expected is not None)
                self.assertTrue(data["rows"][SOLO]["avgRankChecked"])

    def test_empty_item_slots_and_a_missing_rune(self):
        data, games = self.listed(("[1056,2031,6655,4645,1058,1058]", "[1056,2031]"),
                                  ("Rune(8200,8229,8000),[4,14],Stats(14,", "null,[4,14],Stats(14,"))
        stats = games[SOLO]["participants"][0]["stats"]
        self.assertEqual([stats[f"item{n}"] for n in range(7)], [1056, 2031, 0, 0, 0, 0, 0])
        self.assertEqual((stats["perk0"], stats["perkPrimaryStyle"], stats["perkSubStyle"]),
                         (0, 0, 0))

        data, games = self.listed(("[1056,2031,6655,4645,1058,1058]", "[]"))
        stats = games[SOLO]["participants"][0]["stats"]
        self.assertEqual([stats[f"item{n}"] for n in range(7)], [0] * 7)

    def test_a_stat_opgg_leaves_out_is_not_in_the_stats(self):
        # total_damage_taken and ward_place are null in this row
        _, games = self.listed(("Stats(14,17250,17886,0,15,0,3,3,9,2,1,",
                                "Stats(14,null,17886,0,15,0,null,3,9,2,null,"))
        stats = games[SOLO]["participants"][0]["stats"]
        for key in ("totalDamageTaken", "wardsPlaced", "largestMultiKill"):
            self.assertNotIn(key, stats)
        self.assertEqual(stats["visionWardsBoughtInGame"], 0)

    def test_a_game_that_cannot_be_converted_is_left_out_and_counted(self):
        for pairs, reason in (
                ((("Stats(18,20187,", "Stats(null,20187,"),), "TypeError"),
                ((('"LOSE",6.72,3,', '"DRAW",6.72,3,'),), "ValueError"),
                ((("[3157,6655,3175,4645,3135,3089]", "[1,2,3,4,5,6,7]"),), "ValueError"),
                ((('"RED","MID",[3157', '"PURPLE","MID",[3157'),), "StopIteration"),
                ((('"2026-12-17T11:44:18+09:00"', '"yesterday"'),), "ValueError"),
                ((('"FLEXRANKED",2447,', '"FLEXRANKED",null,'),), "TypeError"),
                # a game id that is not a non-empty text
                (((f'GameHistory("{SECOND_ID}"', "GameHistory(null"),), "TypeError"),
                (((f'GameHistory("{SECOND_ID}"', 'GameHistory(""'),), "TypeError"),
                (((f'GameHistory("{SECOND_ID}"', "GameHistory(5123456789"),), "TypeError")):
            with self.subTest(pairs=pairs):
                del LOG_RECORDS[:]
                data, games = self.listed(*pairs)

                self.assertEqual(data["skipped"], 1)
                self.assertEqual(data["games"]["gameCount"], 1)
                self.assertEqual((list(games), list(data["rows"])), ([SOLO], [SOLO]))
                self.assertEqual(self.logLines(), [
                    "WARNING - [OpggSource] a listed game was left out: "
                    f"{reason} (game_type FLEXRANKED)"])
                self.assertNothingPrivateLogged()
                # a game that was left out cannot be opened
                with self.assertRaises(OpggError) as raised:
                    run(opgg_source.fetchDetail(SECOND, PLAYER))
                self.assertEqual(str(raised.exception), "NotListed")

    def test_arena_rows(self):
        self.opgg.add(REGION, NAME, TAG, matches=fixtureText("opgg_matches_arena.txt"))
        data = self.player()

        self.assertEqual((data["games"]["gameCount"], data["skipped"]), (3, 0))
        self.assertEqual([game["gameId"] for game in data["games"]["games"]], list(ARENA))
        for game in data["games"]["games"]:
            me = game["participants"][0]
            row = data["rows"][game["gameId"]]
            self.assertEqual((game["queueId"], game["mapId"]), (1700, 30))
            # the six Arena teams have other keys: the row is on the blue side, no position
            self.assertEqual((me["teamId"], me["participantId"]), (100, 0))
            self.assertEqual(me["timeline"], {"lane": "NONE", "role": "NONE"})
            self.assertEqual((me["spell1Id"], me["spell2Id"]), (2201, 2202))
            self.assertEqual((me["stats"]["perk0"], me["stats"]["perkSubStyle"]), (0, 0))
            self.assertEqual(me["stats"]["item6"], 0)
            self.assertIsNone(row["junglePosition"])
            self.assertEqual((row["opScore"], row["scoreRank"], row["badge"]), (None, None, None))
            # an Arena game has no kill participation, as with a client
            self.assertIn("kp", row)
            self.assertIsNone(row["kp"])
            self.assertNotIn("avgRank", row)
            self.assertNotIn("otherMode", row)
        won, lost, _ = data["games"]["games"]
        self.assertEqual((won["participants"][0]["stats"]["win"],
                          lost["participants"][0]["stats"]["win"]), (True, False))
        self.assertEqual([lost["participants"][0]["stats"][f"item{n}"] for n in (4, 5, 6)],
                         [447111, 0, 0])


# ---------------------------------------------------------------- full games

class DetailTest(_Case):
    def detail(self, gameId=SOLO, viewer=PLAYER):
        return run(opgg_source.fetchDetail(gameId, viewer))

    def fixturePlayers(self, name="opgg_detail.txt"):
        """{game name: the OP.GG participant} of a full game fixture"""
        detail = parseText(fixtureText(name))["data"]["game_detail"]
        return {part["summoner"]["game_name"]: part
                for team in detail["teams"] for part in team["participants"]}

    def test_a_game_must_be_listed_and_its_viewer_looked_up_first(self):
        for gameId, viewer in ((SOLO, PLAYER), (5123456789, PLAYER), (PLAYER, PLAYER)):
            with self.assertRaises(OpggError) as raised:
                self.detail(gameId, viewer)
            self.assertEqual(str(raised.exception), "NotListed")
        self.player()
        for gameId, viewer in ((REMAKE, PLAYER), (SOLO, "opgg:na:Player Two#TEST"),
                               (SOLO, "client-puuid-1"), (SOLO, None)):
            with self.assertRaises(OpggError) as raised:
                self.detail(gameId, viewer)
            self.assertEqual(str(raised.exception), "NotListed")
        self.assertNotIn(opgg_source.DETAIL_TOOL, self.opgg.tools())

    def test_the_top_of_a_full_game_equals_its_list_entry(self):
        listed = self.player()["games"]["games"][0]
        game = self.detail()

        for key in ("gameId", "gameCreation", "gameDuration", "queueId", "mapId", "gameType"):
            self.assertEqual(game[key], listed[key], key)
        self.assertEqual(sorted(game), sorted([
            "gameId", "gameCreation", "gameDuration", "queueId", "mapId", "gameType", "teams",
            "participants", "participantIdentities", "opggScores", "opggRanks"]))

    def test_the_full_game_of_an_unknown_mode_is_marked(self):
        for gameType, queueId, other in (("SOMETHING_NEW", 0, True), ("CUSTOM", 0, False),
                                         ("SOLORANKED", 420, False)):
            with self.subTest(gameType=gameType):
                resetOpggSource()
                self.opgg.details[SOLO_ID] = changed(
                    fixtureText("opgg_detail.txt"),
                    ('"SUMMONERS_RIFT","SOLORANKED"', f'"SUMMONERS_RIFT","{gameType}"'))
                self.player()
                game = self.detail()
                self.assertEqual((game["queueId"], game["mapId"]), (queueId, 11))
                self.assertEqual(game.get("otherMode"), True if other else None)
                self.assertEqual("otherMode" in game, other)

    def test_participant_ids_run_blue_first_in_position_order(self):
        listed = self.player()["games"]["games"][0]["participants"][0]
        game = self.detail()

        self.assertEqual([p["participantId"] for p in game["participants"]], list(range(1, 11)))
        self.assertEqual([p["teamId"] for p in game["participants"]], [100] * 5 + [200] * 5)
        # Top, Jungle, Mid, Bot, Support of each side; OP.GG lists them in another order
        self.assertEqual([p["championId"] for p in game["participants"]],
                         [266, 72, 101, 115, 267, 897, 133, 38, 42, 12])
        self.assertEqual([(p["timeline"]["lane"], p["timeline"]["role"])
                          for p in game["participants"][:5]],
                         [("TOP", "SOLO"), ("JUNGLE", "NONE"), ("MIDDLE", "SOLO"),
                          ("BOTTOM", "CARRY"), ("BOTTOM", "SUPPORT")])
        # the viewed player has the id of the list entry
        mine = game["participants"][3]
        self.assertEqual(mine["participantId"], listed["participantId"])
        self.assertEqual(mine, listed)

    def test_unknown_or_repeated_positions_keep_the_order_of_opgg(self):
        self.opgg.details[SOLO_ID] = fixtureText("opgg_detail.txt").replace('"JUNGLE"', "null")
        self.player()
        game = self.detail()
        self.assertEqual([p["championId"] for p in game["participants"]],
                         [266, 267, 115, 72, 101, 897, 12, 133, 38, 42])
        self.assertEqual([p["participantId"] for p in game["participants"]], list(range(1, 11)))

        resetOpggSource()
        self.opgg.details[SOLO_ID] = changed(fixtureText("opgg_detail.txt"),
                                             ('"BLUE","SUPPORT"', '"BLUE","TOP"'))
        self.player()
        game = self.detail()
        self.assertEqual([p["championId"] for p in game["participants"]],
                         [266, 267, 115, 72, 101, 897, 133, 38, 42, 12])

    def test_identities(self):
        self.player()
        game = self.detail()
        identities = game["participantIdentities"]

        self.assertEqual([i["participantId"] for i in identities], list(range(1, 11)))
        self.assertEqual([i["player"]["gameName"] for i in identities], [
            "Player Two", "Player Four", "Player Five", "Player One", "Player Three",
            "Player Six", "Player Eight", "Player Nine", "Player Ten", "Player Seven"])
        for identity in identities:
            player = identity["player"]
            self.assertEqual(player["puuid"], f"opgg:na:{player['gameName']}#TEST")
            self.assertTrue(opgg_source.isPlayerId(player["puuid"]))
            self.assertEqual(player["summonerId"], identity["participantId"])
            self.assertEqual((player["tagLine"], player["profileIcon"]), ("TEST", 29))
        self.assertEqual(identities[3]["player"]["puuid"], PLAYER)

    def test_the_viewer_is_found_by_the_puuid_of_opgg_not_by_the_name(self):
        # the full game still has the name the player had before a rename
        self.opgg.details[SOLO_ID] = changed(fixtureText("opgg_detail.txt"),
                                             ('"Player One","TEST"),115', '"Old Name","OLD"),115'))
        self.player()
        mine = self.detail()["participantIdentities"][3]["player"]
        self.assertEqual((mine["puuid"], mine["gameName"], mine["tagLine"]),
                         (PLAYER, "Old Name", "OLD"))

    def test_a_game_without_the_viewer_is_an_error(self):
        self.opgg.details[SOLO_ID] = re.sub(r'"fixturePuuidPlayerOne0+"', '"fixturePuuidOther"',
                                            fixtureText("opgg_detail.txt"))
        self.player()
        with self.assertRaises(OpggError) as raised:
            self.detail()
        self.assertEqual(str(raised.exception), "ValueError")

    def test_a_player_without_a_name_gets_the_bot_identity(self):
        for replacement in ("null", 'Summoner(null,null,null)', 'Summoner("fixturePuuidX","","")'):
            with self.subTest(replacement=replacement):
                resetOpggSource()
                self.opgg.details[SOLO_ID] = re.sub(
                    r'Summoner\("[^"]*","Player Two","TEST"\)', replacement,
                    fixtureText("opgg_detail.txt"))
                self.player()
                game = self.detail()
                self.assertEqual(game["participantIdentities"][0], {
                    "participantId": 1, "player": {
                        "puuid": "00000000-0000-0000-0000-000000000000", "gameName": "",
                        "tagLine": "", "summonerId": 0, "profileIcon": 29}})
                self.assertEqual(game["participantIdentities"][1]["player"]["summonerId"], 2)

    def test_teams(self):
        self.player()
        self.assertEqual(self.detail()["teams"], [
            {"teamId": 100, "win": "Fail",
             "bans": [{"championId": 30, "pickTurn": 1}, {"championId": 555, "pickTurn": 2},
                      {"championId": 777, "pickTurn": 3}, {"championId": 893, "pickTurn": 4}],
             "baronKills": 0, "dragonKills": 0, "riftHeraldKills": 1, "hordeKills": 3,
             "towerKills": 2, "inhibitorKills": 0},
            {"teamId": 200, "win": "Win",
             "bans": [{"championId": 14, "pickTurn": 1}, {"championId": 63, "pickTurn": 2},
                      {"championId": 119, "pickTurn": 3}, {"championId": 517, "pickTurn": 4}],
             "baronKills": 0, "dragonKills": 3, "riftHeraldKills": 0, "hordeKills": 0,
             "towerKills": 11, "inhibitorKills": 3}])

    def test_red_listed_first_and_missing_objective_counts(self):
        text = fixtureText("opgg_detail.txt")
        head, blue, red, tail = re.match(
            r'(?s)(.*?\[)(Team\("BLUE",.*?\)\]\)),(Team\("RED",.*\)\]\))(\]\)\)\)\s*)$',
            text).groups()
        red = changed(red, ("GameStat(true,40,false,3,0,3,0,11,0,", "GameStat(true,40,false,null,null,null,null,null,null,"),
                      ("[14,63,119,517]", "null"))
        self.opgg.details[SOLO_ID] = head + red + "," + blue + tail
        self.player()
        game = self.detail()

        self.assertEqual([t["teamId"] for t in game["teams"]], [100, 200])
        self.assertEqual(game["teams"][1], {
            "teamId": 200, "win": "Win", "bans": [], "baronKills": 0, "dragonKills": 0,
            "riftHeraldKills": 0, "hordeKills": 0, "towerKills": 0, "inhibitorKills": 0})
        self.assertEqual([p["championId"] for p in game["participants"]],
                         [266, 72, 101, 115, 267, 897, 133, 38, 42, 12])

    def test_the_scores_of_opgg_by_participant_id(self):
        self.player()
        game = self.detail()

        self.assertEqual(game["opggScores"], {1: 3.77, 2: 4.79, 3: 3.29, 4: 3.04, 5: 4.36,
                                              6: 5.21, 7: 7.65, 8: 8.89, 9: 7.87, 10: 7.55})
        self.assertEqual(game["opggRanks"], {1: 8, 2: 6, 3: 9, 4: 10, 5: 7,
                                             6: 5, 7: 3, 8: 1, 9: 2, 10: 4})
        players = self.fixturePlayers()
        for identity in game["participantIdentities"]:
            stats = players[identity["player"]["gameName"]]["stats"]
            self.assertEqual(game["opggScores"][identity["participantId"]], stats["op_score"])
            self.assertEqual(game["opggRanks"][identity["participantId"]],
                             stats["op_score_rank"])
        for participant in game["participants"]:
            stats = participant["stats"]
            self.assertEqual((stats["gameEndedInEarlySurrender"], stats["teamEarlySurrendered"]),
                             (False, False))
        self.assertEqual([p["stats"]["win"] for p in game["participants"]],
                         [False] * 5 + [True] * 5)

    def test_a_remake(self):
        puuid = self.fixturePlayers("opgg_detail_remake.txt")["Player Eleven"]["summoner"]["puuid"]
        profile, matches = playerTexts("Player Eleven", puuid)
        self.opgg.add(REGION, "Player Eleven", TAG, profile, changed(
            matches, (SOLO_ID, REMAKE_ID), ('"LOSE",3.04,10,', '"UNKNOWN",0,0,')))
        viewer = "opgg:na:Player Eleven#TEST"
        data = run(opgg_source.fetchPlayer(REGION, "Player Eleven", TAG))
        self.assertEqual(data["summoner"]["puuid"], viewer)
        game = self.detail(REMAKE, viewer)

        self.assertEqual(game["gameDuration"], 65)
        self.assertEqual(len(game["participants"]), 10)
        for participant in game["participants"]:
            stats = participant["stats"]
            self.assertEqual((stats["win"], stats["gameEndedInEarlySurrender"],
                              stats["teamEarlySurrendered"]), (False, True, True))
        # the key is there, so the scoreboard asks no score model for an OP.GG game
        self.assertIn("opggScores", game)
        self.assertIsNone(game["opggScores"])
        self.assertIn("opggRanks", game)
        self.assertIsNone(game["opggRanks"])
        # OP.GG names a winning side even in a remake
        self.assertEqual([t["win"] for t in game["teams"]], ["Fail", "Win"])
        self.assertEqual(game["participantIdentities"][0]["player"]["puuid"], viewer)

    def test_the_raw_game_is_kept_and_converted_for_each_call(self):
        self.player()
        first = self.detail()
        first["participants"][0]["stats"]["kills"] = 99
        first["teams"][0]["bans"].append({"championId": 1})
        second = self.detail()

        self.assertEqual(self.opgg.tools().count(opgg_source.DETAIL_TOOL), 1)
        self.assertEqual(second["participants"][0]["stats"]["kills"], 3)
        self.assertEqual(len(second["teams"][0]["bans"]), 4)

        # another player of the game opens it from their own page: no new request
        puuid = self.fixturePlayers()["Player Two"]["summoner"]["puuid"]
        self.opgg.add(REGION, "Player Two", TAG, *playerTexts("Player Two", puuid))
        run(opgg_source.fetchPlayer(REGION, "Player Two", TAG))
        other = self.detail(SOLO, "opgg:na:Player Two#TEST")
        self.assertEqual(self.opgg.tools().count(opgg_source.DETAIL_TOOL), 1)
        self.assertEqual(other["participantIdentities"][0]["player"]["puuid"],
                         "opgg:na:Player Two#TEST")
        self.assertEqual(other["participantIdentities"][3]["player"]["puuid"], PLAYER)

    def test_a_failed_request_keeps_nothing(self):
        self.player()
        for failure, reason in ((500, "HTTP 500"),
                                (aiohttp.ClientConnectionError("secret text"), "ClientConnectionError"),
                                (textBody(fixtureText("opgg_matches.txt")), "KeyError"),
                                ({"result": {"isError": True, "content": []}}, "ToolError")):
            with self.subTest(reason=reason):
                self.opgg.failure = {opgg_source.DETAIL_TOOL: failure}
                with self.assertRaises(OpggError) as raised:
                    self.detail()
                self.assertEqual(str(raised.exception), reason)
                self.assertNothingPrivateLogged()
        self.assertEqual(opgg_source._details, {})
        self.opgg.failure = {}
        self.assertEqual(len(self.detail()["participants"]), 10)

    def test_a_full_game_that_cannot_be_converted_is_not_kept(self):
        good = fixtureText("opgg_detail.txt")
        self.player()
        for label, bad, reason in (
                ("an unknown result", ('"LOSE",3.77,8)', '"DRAW",3.77,8)'), "ValueError"),
                ("no score", ('"LOSE",3.77,8)', '"LOSE",null,8)'), "TypeError"),
                ("no game id", (f'GameDetail("{SOLO_ID}"', "GameDetail(null"), "TypeError"),
                ("no length", ('"SOLORANKED",1519,', '"SOLORANKED",null,'), "TypeError")):
            with self.subTest(label=label):
                self.opgg.details[SOLO_ID] = changed(good, bad)
                sent = self.opgg.tools().count(opgg_source.DETAIL_TOOL)
                for _ in range(2):
                    with self.assertRaises(OpggError) as raised:
                        self.detail()
                    self.assertEqual(str(raised.exception), reason)
                    self.assertEqual(opgg_source._details, {})
                # each try asked OP.GG again
                self.assertEqual(self.opgg.tools().count(opgg_source.DETAIL_TOOL), sent + 2)

                # OP.GG answers well again: the next try shows the game and keeps it
                self.opgg.details[SOLO_ID] = good
                self.assertEqual(len(self.detail()["participants"]), 10)
                self.assertEqual(self.opgg.tools().count(opgg_source.DETAIL_TOOL), sent + 3)
                self.assertEqual(list(opgg_source._details), [SOLO])
                self.assertNothingPrivateLogged()
                del opgg_source._details[SOLO]

    def test_a_game_the_viewer_is_not_in_is_not_kept(self):
        self.opgg.details[SOLO_ID] = re.sub(r'"fixturePuuidPlayerOne0+"', '"fixturePuuidOther"',
                                            fixtureText("opgg_detail.txt"))
        self.player()
        with self.assertRaises(OpggError):
            self.detail()
        self.assertEqual(opgg_source._details, {})

    def test_only_the_newest_hundred_raw_games_are_kept(self):
        self.player()
        for n in range(opgg_source.DETAIL_CACHE_SIZE):
            opgg_source._details[f"opgg:na:other{n}"] = {}
        self.detail()
        self.assertEqual(len(opgg_source._details), 100)
        self.assertNotIn("opgg:na:other0", opgg_source._details)
        self.assertIn(SOLO, opgg_source._details)


# ---------------------------------------------------------------- through the page parsers

class ConsumerTest(_Case):
    def setUp(self):
        super().setUp()
        self.download = offlineConnector(self)

    def test_the_career_row_of_each_listed_game(self):
        data = self.player()
        rows = {}
        for game in data["games"]["games"]:
            row = run(tools.parseGameData(game))
            row.update(data["rows"][game["gameId"]])
            rows[row["gameId"]] = row

        solo = rows[SOLO]
        self.assertEqual((solo["name"], solo["map"]), ("Ranked Solo/Duo", "Summoner's Rift"))
        self.assertEqual((solo["queueId"], solo["mapId"], solo["durationSecs"], solo["duration"]),
                         (420, 11, 1519, "25:19"))
        self.assertEqual((solo["kills"], solo["deaths"], solo["assists"], solo["cs"],
                          solo["gold"], solo["damage"], solo["champLevel"]),
                         (3, 9, 2, 206, 10842, 17886, 14))
        self.assertEqual((solo["win"], solo["remake"], solo["teamEarlySurrendered"]),
                         (False, False, False))
        self.assertEqual(solo["itemIds"], [1056, 2031, 6655, 4645, 1058, 1058, 0])
        self.assertEqual(solo["itemIcons"][-1], "app/resource/images/item-0.png")
        self.assertEqual(solo["championIcon"], "app/resource/game/champion icons/115.png")
        self.assertEqual(solo["runeIcon"], "app/resource/game/rune icons/8229.png")
        self.assertEqual(solo["spellIds"], [4, 14])
        self.assertEqual((solo["positionKey"], solo["participantId"], solo["teamId"]),
                         ("BOTTOM", 4, 100))
        self.assertEqual(solo["timeStamp"], 1797482837000)
        # the row fields of OP.GG replace the two the parser sets for a client game
        self.assertEqual((solo["source"], solo["junglePosition"]), ("opgg", "BOTTOM"))
        self.assertEqual((solo["opScore"], solo["scoreRank"], solo["kp"]), (3.04, 10, 5 / 16))

        second = rows[SECOND]
        self.assertEqual((second["name"], second["positionKey"], second["teamId"]),
                         ("Ranked Flex", "MIDDLE", 200))

    def test_rows_of_every_mode_parse(self):
        for gameType, (queueId, mapId) in opgg_source.GAME_TYPES.items():
            with self.subTest(gameType=gameType):
                _, games = self.listed(('"SOLORANKED"', f'"{gameType}"'))
                row = run(tools.parseGameData(games[SOLO]))
                self.assertEqual((row["queueId"], row["mapId"]), (queueId, mapId))
                self.assertEqual(row["map"], connector.manager.getMapNameById(mapId))
                self.assertTrue(row["name"])
        for gameType in ("CUSTOM", "SOMETHING_NEW"):
            with self.subTest(gameType=gameType):
                _, games = self.listed(('"SUMMONERS_RIFT","SOLORANKED"',
                                        f'"HOWLING_ABYSS","{gameType}"'))
                row = run(tools.parseGameData(games[SOLO]))
                self.assertEqual((row["queueId"], row["mapId"]), (0, 12))
                self.assertEqual(row["map"], connector.manager.getMapNameById(12))

    def test_remake_and_arena_rows_parse(self):
        _, games = self.listed(('"LOSE",3.04,10,', '"UNKNOWN",0,0,'))
        row = run(tools.parseGameData(games[SOLO]))
        self.assertEqual((row["remake"], row["teamEarlySurrendered"], row["win"]),
                         (True, True, False))

        self.opgg.add(REGION, NAME, TAG, matches=fixtureText("opgg_matches_arena.txt"))
        resetOpggSource()
        for game in self.player()["games"]["games"]:
            row = run(tools.parseGameData(game))
            self.assertEqual((row["name"], row["map"], row["positionKey"]),
                             ("Arena", "Arena", None))
            self.assertEqual(row["runeIcon"], "app/resource/images/rune-0.png")
            self.assertEqual(len(row["itemIcons"]), 7)

    def scoreboard(self, gameId=SOLO, viewer=PLAYER, name=NAME, drop=(), pairs=(), model=None):
        """
        parseGameDetailData of a full game with every client request refused. `pairs` change
        the text of the fixture game first, `drop` names keys to take out of the converted
        game, `model` is what the score model answers when it is asked
        """
        if pairs:
            self.opgg.details[SOLO_ID] = changed(fixtureText("opgg_detail.txt"), *pairs)
        run(opgg_source.fetchPlayer(REGION, name, TAG))
        game = run(opgg_source.fetchDetail(gameId, viewer))
        for key in drop:
            del game[key]
        refused = AssertionError("a request that needs the client")
        with mock.patch.object(connector, "getRankedSummary", side_effect=refused), \
                mock.patch.object(connector, "getSummonerByPuuid", side_effect=refused), \
                mock.patch.object(connector, "getRankedStatsByPuuidQuietly", side_effect=refused), \
                mock.patch.object(tools.opscoreModel, "scoresForLcuDetail",
                                  mock.AsyncMock(return_value=model)) as asked:
            detail = run(tools.parseGameDetailData(viewer, game, overview=True))
        return game, detail, asked

    def test_the_scoreboard_ranks_are_the_ranks_of_opgg(self):
        game, detail, model = self.scoreboard()

        model.assert_not_awaited()
        fixture = parseText(fixtureText("opgg_detail.txt"))["data"]["game_detail"]
        expected = {part["summoner"]["game_name"]: part["stats"]
                    for team in fixture["teams"] for part in team["participants"]}
        shown = {s["summonerName"]: s for team in detail["teams"].values()
                 for s in team["summoners"]}
        self.assertEqual(len(shown), 10)
        for name, stats in expected.items():
            self.assertEqual(shown[name]["scoreRank"], stats["op_score_rank"], name)
            self.assertEqual(shown[name]["score"], stats["op_score"], name)
            self.assertEqual(shown[name]["opScore"], round(stats["op_score"], 1), name)
        self.assertEqual(sorted(s["scoreRank"] for s in shown.values()), list(range(1, 11)))
        self.assertEqual({name: s["badge"] for name, s in shown.items() if s["badge"]},
                         {"Player Nine": "MVP", "Player Four": "SVP"})

        self.assertEqual((detail["gameId"], detail["queueId"], detail["win"], detail["remake"]),
                         (SOLO, 420, False, False))
        self.assertEqual((detail["modeName"], detail["mapName"]),
                         ("Ranked Solo/Duo", "Summoner's Rift"))
        blue, red = detail["teams"][100], detail["teams"][200]
        self.assertEqual((blue["win"], blue["kills"], red["win"], red["kills"]),
                         ("Fail", 16, "Win", 40))
        self.assertEqual((blue["towerKills"], blue["hordeKills"], red["dragonKills"],
                          red["inhibitorKills"]), (2, 3, 3, 3))
        self.assertEqual(len(blue["bans"]), 4)
        self.assertEqual([s["summonerName"] for s in blue["summoners"]],
                         ["Player Two", "Player Four", "Player Five", "Player One",
                          "Player Three"])
        mine = shown["Player One"]
        self.assertEqual((mine["isCurrent"], mine["puuid"], mine["participantId"]),
                         (True, PLAYER, 4))
        self.assertEqual([s["isCurrent"] for s in shown.values()].count(True), 1)
        self.assertEqual((mine["damageTaken"], mine["controlWards"], mine["wardsPlaced"],
                          mine["wardsKilled"], mine["visionScore"]), (17250, 0, 3, 0, 0))
        self.assertEqual(mine["subStyleIcon"], "app/resource/game/rune icons/8000.png")
        # a player is opened by this id from the scoreboard
        self.assertEqual(shown["Player Nine"]["puuid"], "opgg:na:Player Nine#TEST")

    # Player Ten gets the score of Player Nine and OP.GG ranks Player Ten first; Player
    # Three gets the score of Player Four and OP.GG ranks Player Three sixth. In both pairs
    # the other player dealt more damage
    TIES = (('"WIN",8.89,1)', '"WIN",8.89,2)'), ('"WIN",7.87,2)', '"WIN",8.89,1)'),
            ('"LOSE",4.79,6)', '"LOSE",4.79,7)'), ('"LOSE",4.36,7)', '"LOSE",4.79,6)'))
    # the order the scores alone give: of two equal scores the higher damage comes first
    BY_SCORE = {"Player Nine": (1, 8.89, "MVP"), "Player Ten": (2, 8.89, None),
                "Player Four": (6, 4.79, "SVP"), "Player Three": (7, 4.79, None)}

    def shown(self, detail):
        """{player name: (scoreRank, score, badge)} of a parsed full game"""
        return {s["summonerName"]: (s["scoreRank"], s["score"], s["badge"])
                for team in detail["teams"].values() for s in team["summoners"]}

    def test_equal_scores_keep_the_ranks_of_opgg(self):
        game, detail, model = self.scoreboard(pairs=self.TIES)

        model.assert_not_awaited()
        shown = self.shown(detail)
        self.assertEqual({name: shown[name] for name in ("Player Nine", "Player Ten",
                                                         "Player Four", "Player Three")}, {
            "Player Ten": (1, 8.89, "MVP"), "Player Nine": (2, 8.89, None),
            "Player Three": (6, 4.79, "SVP"), "Player Four": (7, 4.79, None)})
        ranks = {identity["player"]["gameName"]: game["opggRanks"][identity["participantId"]]
                 for identity in game["participantIdentities"]}
        self.assertEqual({name: rank for name, (rank, _, _) in shown.items()}, ranks)
        self.assertEqual(sorted(ranks.values()), list(range(1, 11)))
        self.assertEqual([name for name, (_, _, badge) in shown.items() if badge],
                         ["Player Three", "Player Ten"])

    def test_ranks_that_are_not_one_to_ten_once_each_are_not_used(self):
        byScore = self.BY_SCORE
        for label, more in (
                ("a rank twice", (('"WIN",7.65,3)', '"WIN",7.65,4)'),)),
                ("a rank of zero", (('"LOSE",3.04,10)', '"LOSE",3.04,0)'),)),
                ("a rank above ten", (('"LOSE",3.04,10)', '"LOSE",3.04,11)'),)),
                ("a rank that is not a whole number", (('"LOSE",3.04,10)', '"LOSE",3.04,9.5)'),)),
                ("no rank", (('"LOSE",3.04,10)', '"LOSE",3.04,null)'),))):
            with self.subTest(label=label):
                resetOpggSource()
                _, detail, model = self.scoreboard(pairs=self.TIES + more)
                model.assert_not_awaited()
                shown = self.shown(detail)
                self.assertEqual({name: shown[name] for name in byScore}, byScore)
                self.assertEqual(sorted(rank for rank, _, _ in shown.values()),
                                 list(range(1, 11)))

        # a full game without the ranks is ranked by its scores too
        resetOpggSource()
        _, detail, _ = self.scoreboard(pairs=self.TIES, drop=("opggRanks",))
        self.assertEqual({name: self.shown(detail)[name] for name in byScore}, byScore)

    def test_a_client_game_still_asks_the_score_model(self):
        _, detail, model = self.scoreboard(drop=("opggScores",))
        model.assert_awaited_once()
        self.assertEqual(len(detail["teams"][100]["summoners"]), 5)

    def test_a_client_game_is_scored_by_the_score_model(self):
        opgg, _, _ = self.scoreboard(pairs=self.TIES)
        resetOpggSource()
        # without 'opggScores' the game is a client game: the score model is asked, its equal
        # scores are put in order by damage, and a stray 'opggRanks' changes nothing
        game, detail, model = self.scoreboard(pairs=self.TIES, drop=("opggScores",),
                                              model=opgg["opggScores"])

        model.assert_awaited_once()
        self.assertEqual(game["opggRanks"], opgg["opggRanks"])
        shown = self.shown(detail)
        self.assertEqual({name: shown[name] for name in self.BY_SCORE}, self.BY_SCORE)
        players = scoring.lcuDetailPlayers(game)
        names = {identity["participantId"]: identity["player"]["gameName"]
                 for identity in game["participantIdentities"]}
        self.assertEqual(shown, {
            names[pid]: (result["scoreRank"], result["score"], result["badge"])
            for pid, result in scoring.scoreGameParticipants(
                players, opgg["opggScores"]).items()})

        # no model scores: Seraphine's formula, with or without the stray ranks
        resetOpggSource()
        _, withRanks, _ = self.scoreboard(pairs=self.TIES, drop=("opggScores",))
        resetOpggSource()
        _, plain, _ = self.scoreboard(pairs=self.TIES, drop=("opggScores", "opggRanks"))
        self.assertEqual(self.shown(withRanks), self.shown(plain))
        self.assertEqual(self.shown(plain), {
            names[pid]: (result["scoreRank"], result["score"], result["badge"])
            for pid, result in scoring.scoreGameParticipants(players).items()})

    def test_the_scoreboard_of_a_remake_shows_no_score(self):
        fixture = parseText(fixtureText("opgg_detail_remake.txt"))["data"]["game_detail"]
        puuid = fixture["teams"][0]["participants"][0]["summoner"]["puuid"]
        profile, matches = playerTexts("Player Eleven", puuid)
        self.opgg.add(REGION, "Player Eleven", TAG, profile, changed(
            matches, (SOLO_ID, REMAKE_ID), ('"LOSE",3.04,10,', '"UNKNOWN",0,0,')))
        game, detail, model = self.scoreboard(REMAKE, "opgg:na:Player Eleven#TEST",
                                              "Player Eleven")

        model.assert_not_awaited()
        self.assertTrue(detail["remake"])
        shown = [s for team in detail["teams"].values() for s in team["summoners"]]
        self.assertEqual(len(shown), 10)
        for summoner in shown:
            self.assertIsNone(summoner.get("opScore"))
            self.assertIsNone(summoner.get("badge"))

    def test_the_score_of_the_row_and_of_the_full_game_agree(self):
        data = self.player()
        game = run(opgg_source.fetchDetail(SOLO, PLAYER))
        row = data["rows"][SOLO]

        score = scoring.getGameScoreFromLcuDetail(game, PLAYER, game["opggScores"])
        self.assertEqual(score, {"badge": None, "opScore": 3.0, "scoreRank": 10,
                                 "scorePlayers": 10, "kp": 5 / 16})
        for key in ("scoreRank", "scorePlayers", "kp", "badge"):
            self.assertEqual(score[key], row[key], key)
        self.assertEqual(score["opScore"], round(row["opScore"], 1))

    def test_teammates_are_read_by_participant_id(self):
        self.player()
        game = run(opgg_source.fetchDetail(SOLO, PLAYER))
        mates = payloads.getTeammates(game, PLAYER)
        self.assertEqual(sorted(s["puuid"] for s in mates["summoners"]), sorted(
            f"opgg:na:Player {n}#TEST" for n in ("Two", "Three", "Four", "Five")))


class SeasonStatsTest(_Case):
    def stats(self, *names):
        result = []
        for name in names or ("opgg_matches.txt",):
            self.opgg.add(REGION, NAME, TAG, matches=fixtureText(name))
            resetOpggSource()
            data = self.player()
            result += [opgg_source.seasonStats(game, data["rows"][game["gameId"]])
                       for game in data["games"]["games"]]
        return result

    def test_the_keys_are_those_of_the_match_server_stats(self):
        with open(os.path.join(ROOT, "tests", "fixtures", "sgp_match_history.json"),
                  encoding="utf-8") as f:
            game = json.load(f)["games"][0]
        reference = season_stats.rawSgpGameStats(game, game["json"]["participants"][0]["puuid"])
        solo, _ = self.stats()

        self.assertEqual(len(reference), 32)
        self.assertEqual(sorted(solo), sorted(reference))

    def test_the_values_of_one_game(self):
        solo, second = self.stats()

        self.assertEqual(solo, {
            "championId": 115, "teamId": 100, "damage": 17886, "gold": 10842, "cs": 206,
            "wardsPlaced": 3, "controlWards": 0, "position": "BOTTOM",
            "filterParticipants": [{"puuid": PLAYER, "championId": 115, "name": "Player One",
                                    "tagLine": "TEST"}],
            "custom": False, "mapId": 11, "score": 3.04, "gameId": SOLO, "queueId": 420,
            "timeStamp": 1797482837000, "kills": 3, "deaths": 9, "assists": 2, "win": False,
            "remake": False, "durationSecs": 1519, "kp": 5 / 16,
            # not given by OP.GG: None, never 0
            "vision": None, "wardsKilled": None, "opponentId": None, "laneLead": None,
            "damageShare": None, "version": None, "doubleKills": None, "tripleKills": None,
            "quadraKills": None, "pentaKills": None})
        self.assertEqual((second["position"], second["teamId"], second["score"], second["kp"]),
                         ("MIDDLE", 200, 6.72, 21 / 47))

    def test_without_a_row_or_a_participant_there_are_no_stats(self):
        data = self.player()
        game = data["games"]["games"][0]
        self.assertIsNone(opgg_source.seasonStats(game, None))
        self.assertIsNone(opgg_source.seasonStats(game, {}))
        self.assertIsNone(opgg_source.seasonStats(dict(game, participants=[]), data["rows"][SOLO]))

    def test_remake_custom_and_arena_games(self):
        data, games = self.listed(('"LOSE",3.04,10,', '"UNKNOWN",0,0,'),
                                  ('"FLEXRANKED"', '"SOMETHING_NEW"'))
        remake = opgg_source.seasonStats(games[SOLO], data["rows"][SOLO])
        other = opgg_source.seasonStats(games[SECOND], data["rows"][SECOND])
        self.assertEqual((remake["remake"], remake["score"], remake["custom"]),
                         (True, None, False))
        # a game without a queue is kept out of the season views like a custom game
        self.assertEqual((other["custom"], other["queueId"]), (True, 0))

        arena = self.stats("opgg_matches_arena.txt")
        self.assertEqual([g["queueId"] for g in arena], [1700] * 3)
        for game in arena:
            self.assertEqual((game["kp"], game["score"], game["position"], game["custom"]),
                             (None, None, None, False))

    def test_the_season_views_read_them(self):
        stats = self.stats("opgg_matches.txt", "opgg_matches_arena.txt")

        # no game has a version: every game from the start on is kept
        self.assertEqual(season_stats.filterSeason(stats, 0), stats)
        # the three Arena games are newer than the two ranked games
        self.assertEqual(season_stats.filterSeason(stats, stats[0]["timeStamp"] + 1), stats[2:])

        ranked = season_stats.aggregate(stats[:2])
        self.assertEqual(ranked, {
            "games": 2, "winRate": 0.0, "kda": (13 + 13) / 13,
            "kp": (5 / 16 + 21 / 47) / 2, "kpGames": 2, "duration": (1519 + 2447) / 2})
        both = season_stats.aggregate(stats)
        self.assertEqual((both["games"], both["kpGames"], both["winRate"]), (5, 2, 1 / 5))


class PlayStyleTest(_Case):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def sample(self):
        result = []
        for name in ("opgg_matches.txt", "opgg_matches_arena.txt"):
            self.opgg.add(REGION, NAME, TAG, matches=fixtureText(name))
            resetOpggSource()
            data = self.player()
            result += [opgg_source.seasonStats(game, data["rows"][game["gameId"]])
                       for game in data["games"]["games"]]
        return result

    def paint(self, view):
        """grabs the view; a Python error inside its paint event fails the test"""
        errors = []
        with mock.patch.object(sys, "excepthook", lambda *args: errors.append(args[1])), \
                mock.patch.object(sys, "unraisablehook", lambda hook: errors.append(hook.exc_value)):
            image = view.grab()
        self.assertEqual(errors, [])
        return image

    def test_the_play_style_view_paints_a_sample_of_opgg(self):
        from app.components.play_style_widget import PlayStyleView

        manager = fixtureManager()
        view = PlayStyleView()
        view.resize(1000, 100)
        view.setSample(self.sample(), "opgg", True, manager.champRoles, [], manager.champs)

        self.assertEqual(view.state, "ready")
        profile = view.profile()
        self.assertEqual(profile["summary"]["games"], 5)
        # OP.GG gives no vision score and no team damage: those two tiles are not built
        self.assertEqual((profile["rates"]["vision"], profile["rates"]["damageShare"]),
                         (None, None))
        self.assertEqual(view.rateKeys(profile), ["kp", "damage", "cs", "gold"])

        image = self.paint(view)
        self.assertFalse(image.isNull())
        tips = [text for _, text, _ in view.tips]
        for start in ("(Kills + assists) / your team's kills, averaged over 2 games.",
                      "Damage dealt to champions per minute", "Minions + monsters killed",
                      "Gold earned per minute."):
            self.assertEqual(len([t for t in tips if t.startswith(start)]), 1, start)
        self.assertEqual([t for t in tips if "Vision score" in t or "Your damage to champions" in t],
                         [])

        # the same view still paints a sample that has every rate
        full = [dict(game, vision=30, damageShare=0.25) for game in self.sample()]
        view.setSample(full, "match", True, manager.champRoles, [], manager.champs)
        self.assertEqual(view.rateKeys(view.profile()),
                         ["kp", "damage", "cs", "gold", "vision", "damageShare"])
        self.paint(view)
        tips = [text for _, text, _ in view.tips]
        self.assertEqual(len([t for t in tips if t.startswith("Vision score per minute")]), 1)
        self.assertEqual(len([t for t in tips if t.startswith("Your damage to champions")]), 1)


class ImportTest(unittest.TestCase):
    def test_importing_makes_no_request_and_creates_no_file_or_folder(self):
        config = tempfile.mkdtemp(prefix="seraphine-opgg-import-")
        self.addCleanup(shutil.rmtree, config, ignore_errors=True)
        code = (
            "import os, socket\n"
            "attempts = []\n"
            "def refuse(self, *args):\n"
            "    attempts.append(args)\n"
            "    raise OSError('no network in this check')\n"
            "socket.socket.connect = refuse\n"
            "socket.socket.connect_ex = refuse\n"
            "def files():\n"
            "    return sorted(os.path.join(d, n) for d, dirs, names in\n"
            "                  os.walk(os.environ['SERAPHINE_CONFIG_DIR']) for n in dirs + names)\n"
            "import app.common.logger, app.lol.opgg_history\n"
            "before = files()\n"
            "from app.lol import opgg_history, opgg_source\n"
            "print(len(attempts), files() == before, len(opgg_source._cache),\n"
            "      len(opgg_source._details), opgg_history._pausedUntil)\n")
        env = dict(os.environ, SERAPHINE_CONFIG_DIR=config, QT_QPA_PLATFORM="offscreen")
        done = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertEqual(done.stdout.split()[-5:], ["0", "True", "0", "0", "0.0"])


if __name__ == "__main__":
    unittest.main()
