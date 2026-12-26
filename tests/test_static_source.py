"""static_source: the game data tables and icons read from the Community Dragon mirror.

No test makes a network request: static_source._newSession is replaced by FakeMirror, which
answers the seven table files from tests/fixtures/static_source/ and every icon URL with a
small image. The saved copies go to a temporary folder that stands for config_dir().

Other test modules use FakeMirror, fixtureManager() and resetStaticSource() from here.
"""
import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import aiohttp

from app.common.config import Language, cfg
from app.lol import opgg_source, static_source
from app.lol.connector import JsonManager
from tests import LOG_RECORDS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "static_source")
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
DAY = 24 * 3600


def fixtureBytes():
    """{file name: the bytes of that table file in tests/fixtures/static_source/}"""
    files = {}
    for name in static_source.FILES:
        with open(os.path.join(FIXTURES, name), "rb") as f:
            files[name] = f.read()
    return files


def fixtureManager():
    """A JsonManager built from the fixture tables the way ensureLoaded() builds it. Call it
    with the repository root as the working directory (JsonManager opens a bundled file)"""
    return static_source._buildManager(
        {name: json.loads(data) for name, data in fixtureBytes().items()})


def resetStaticSource():
    """puts static_source back into the state it has right after import"""
    static_source.manager = None
    static_source._held.clear()
    static_source._pending.clear()
    static_source._session = None
    static_source._slots = None


class _Response:
    def __init__(self, status, body, headers):
        self.status = status
        self.headers = headers
        self._body = body

    async def read(self):
        return self._body


class _Get:
    """the `async with session.get(...)` of one request"""

    def __init__(self, mirror, url, headers):
        self.mirror, self.url, self.headers = mirror, url, headers

    async def __aenter__(self):
        mirror = self.mirror
        mirror.active += 1
        mirror.maxActive = max(mirror.maxActive, mirror.active)
        try:
            if mirror.gate is not None:
                await mirror.gate.wait()
            else:
                await asyncio.sleep(0)
            return mirror.answer(self.url, self.headers)
        finally:
            mirror.active -= 1

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, mirror):
        self.mirror = mirror
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()
        return False

    async def close(self):
        if not self.closed:
            self.closed = True
            self.mirror.closed += 1

    def get(self, url, headers=None, proxy="not given"):
        if self.closed:
            raise RuntimeError("request on a closed session")
        self.mirror.requests.append(url)
        self.mirror.headers.append(dict(headers or {}))
        self.mirror.proxies.append(proxy)
        return _Get(self.mirror, url, dict(headers or {}))


class FakeMirror:
    """
    Stands in for the Community Dragon mirror. install(test) makes static_source open its
    sessions here for the rest of the test.

    tables:  {file name: bytes} of the seven table files (the fixtures by default)
    etags:   {file name: the ETag header of that file}; a file without an entry has none
    icon:    the body of every other URL
    failure: {file name or 'icon': an HTTP status or an exception to raise}; the key 'all'
             applies to every request
    gate:    an asyncio.Event the answers wait on (None: they answer at once)
    """

    def __init__(self):
        self.tables = fixtureBytes()
        self.etags = {name: '"v1-%s"' % name for name in self.tables}
        self.icon = PNG
        self.failure = {}
        self.gate = None
        self.requests, self.headers, self.proxies = [], [], []
        self.sessions = self.closed = self.active = self.maxActive = 0

    def install(self, test):
        patcher = mock.patch.object(static_source, "_newSession", self.session)
        patcher.start()
        test.addCleanup(patcher.stop)
        return self

    def session(self):
        self.sessions += 1
        return _Session(self)

    def answer(self, url, headers):
        name = url.rsplit("/", 1)[1]
        isTable = "/v1/" in url and name in self.tables and "/default/assets/" not in url
        failure = self.failure.get("all", self.failure.get(name if isTable else "icon"))
        if isinstance(failure, BaseException):
            raise failure
        if failure is not None:
            return _Response(failure, b"refused", {})
        if not isTable:
            return _Response(200, self.icon, {})
        etag = self.etags.get(name)
        if etag is not None and headers.get("If-None-Match") == etag:
            return _Response(304, b"", {"ETag": etag})
        return _Response(200, self.tables[name], {} if etag is None else {"ETag": etag})


class _Case(unittest.TestCase):
    def setUp(self):
        self.config = tempfile.mkdtemp(prefix="seraphine-static-")
        self.addCleanup(shutil.rmtree, self.config, ignore_errors=True)
        patcher = mock.patch.object(static_source, "config_dir", lambda: self.config)
        patcher.start()
        self.addCleanup(patcher.stop)
        resetStaticSource()
        self.addCleanup(resetStaticSource)
        self.mirror = FakeMirror().install(self)
        # the default log level (ERROR) drops the warning lines these tests read
        seraphine = logging.getLogger("Seraphine")
        self.addCleanup(seraphine.setLevel, seraphine.level)
        seraphine.setLevel(logging.WARNING)
        del LOG_RECORDS[:]

    def folder(self, locale="default"):
        return os.path.join(self.config, "static", locale)

    def age(self, seconds, locale="default"):
        """makes every saved file `seconds` old"""
        then = time.time() - seconds
        for name in os.listdir(self.folder(locale)):
            os.utime(os.path.join(self.folder(locale), name), (then, then))

    def load(self):
        """a fresh ensureLoaded(), as after a restart of the app"""
        static_source.manager = None
        asyncio.run(static_source.ensureLoaded())
        return static_source.manager

    def warnings(self):
        return [line for line in LOG_RECORDS if "[StaticSource]" in line]


class LoadTest(_Case):
    def test_a_fresh_load_builds_the_manager_and_saves_the_files(self):
        manager = self.load()

        self.assertIsInstance(manager, JsonManager)
        self.assertEqual(sorted(self.mirror.requests),
                         sorted(static_source.BASE + "default/v1/" + name
                                for name in static_source.FILES))
        self.assertEqual(self.mirror.proxies, [None] * 7)
        self.assertEqual(self.mirror.headers, [{}] * 7)
        self.assertEqual((self.mirror.sessions, self.mirror.closed), (1, 1))
        saved = sorted(os.listdir(self.folder()))
        self.assertEqual(saved, sorted(list(static_source.FILES)
                                       + [name + ".etag" for name in static_source.FILES]))
        for name, data in self.mirror.tables.items():
            with open(os.path.join(self.folder(), name), "rb") as f:
                self.assertEqual(f.read(), data)
            with open(os.path.join(self.folder(), name + ".etag"), encoding="utf-8") as f:
                self.assertEqual(f.read(), self.mirror.etags[name])
        self.assertEqual(self.warnings(), [])

        self.assertEqual(manager.champs[115], "Ziggs")
        self.assertEqual(manager.getItemInfo(1056)["priceTotal"], 400)
        self.assertTrue(manager.getItemIconPath(1056).startswith("/lol-game-data/assets/"))
        self.assertIn(1205, manager.cherryAugments)
        self.assertEqual(manager.skinAugments, {})

    def test_a_loaded_manager_makes_no_further_request(self):
        async def go():
            await asyncio.gather(static_source.ensureLoaded(), static_source.ensureLoaded(),
                                 static_source.ensureLoaded())
            first = static_source.manager
            await static_source.ensureLoaded()
            return first

        first = asyncio.run(go())
        # three callers at the same time shared one load
        self.assertEqual((len(self.mirror.requests), self.mirror.sessions), (7, 1))
        self.assertIs(static_source.manager, first)
        self.assertEqual(static_source._pending, {})

    def test_a_copy_younger_than_24_hours_is_used_without_a_request(self):
        first = self.load()
        self.age(DAY - 600)
        second = self.load()

        self.assertEqual(len(self.mirror.requests), 7)
        self.assertIsNot(second, first)
        self.assertEqual(second.champs, first.champs)
        self.assertEqual(second.items, first.items)

    def test_an_older_copy_is_asked_with_its_etag_and_a_304_keeps_it(self):
        self.load()
        self.age(DAY + 600)
        del self.mirror.requests[:], self.mirror.headers[:]
        manager = self.load()

        self.assertEqual(len(self.mirror.requests), 7)
        for url, headers in zip(self.mirror.requests, self.mirror.headers):
            self.assertEqual(headers, {"If-None-Match": self.mirror.etags[url.rsplit("/", 1)[1]]})
        self.assertEqual(manager.champs[115], "Ziggs")
        self.assertEqual(self.warnings(), [])
        for name in static_source.FILES:
            path = os.path.join(self.folder(), name)
            self.assertLess(time.time() - os.path.getmtime(path), 60)
            with open(path, "rb") as f:
                self.assertEqual(f.read(), self.mirror.tables[name])

        # the 304 answers count as a check: no request for the next 24 hours
        self.load()
        self.assertEqual(len(self.mirror.requests), 7)

    def test_a_changed_file_replaces_the_copy_and_its_etag(self):
        self.load()
        self.age(DAY + 600)
        items = json.loads(self.mirror.tables["items.json"])
        items.append({"id": 999001, "name": "New item", "description": "", "priceTotal": 1,
                      "iconPath": "/lol-game-data/assets/ASSETS/Items/Icons2D/New.png"})
        self.mirror.tables["items.json"] = json.dumps(items).encode("utf-8")
        self.mirror.etags["items.json"] = '"v2"'
        manager = self.load()

        self.assertEqual(manager.getItemInfo(999001)["name"], "New item")
        with open(os.path.join(self.folder(), "items.json"), "rb") as f:
            self.assertEqual(f.read(), self.mirror.tables["items.json"])
        with open(os.path.join(self.folder(), "items.json.etag"), encoding="utf-8") as f:
            self.assertEqual(f.read(), '"v2"')
        self.assertEqual([n for n in os.listdir(self.folder()) if n.endswith(".part")], [])

    def test_a_file_without_an_etag_is_saved_without_one_and_asked_plainly(self):
        del self.mirror.etags["queues.json"]
        self.load()
        self.assertFalse(os.path.exists(os.path.join(self.folder(), "queues.json.etag")))
        self.age(DAY + 600)
        del self.mirror.requests[:], self.mirror.headers[:]
        self.load()
        sent = dict(zip((u.rsplit("/", 1)[1] for u in self.mirror.requests), self.mirror.headers))
        self.assertEqual(sent["queues.json"], {})
        self.assertLess(time.time() - os.path.getmtime(os.path.join(self.folder(), "queues.json")), 60)

    def test_the_saved_copy_is_used_when_the_mirror_fails(self):
        for failure, cause in ((aiohttp.ClientConnectionError("secret text"), "ClientConnectionError"),
                               (asyncio.TimeoutError(), "TimeoutError"),
                               (500, "HTTP 500")):
            with self.subTest(cause=cause):
                self.mirror.failure = {}
                first = self.load()
                self.age(DAY + 600)
                self.mirror.failure = {"all": failure}
                del LOG_RECORDS[:]
                manager = self.load()

                self.assertEqual(manager.champs, first.champs)
                self.assertEqual(self.warnings(), [
                    f"WARNING - [StaticSource] mirror not reachable ({cause}): "
                    "using the saved copy of 7 files"])
                # the copies stay old, so the next load asks the mirror again
                count = len(self.mirror.requests)
                self.load()
                self.assertEqual(len(self.mirror.requests), count + 7)

    def test_one_failed_file_uses_its_copy_and_the_others_are_updated(self):
        self.load()
        self.age(DAY + 600)
        self.mirror.failure = {"perks.json": 503}
        del LOG_RECORDS[:]
        self.load()

        self.assertEqual(self.warnings(), [
            "WARNING - [StaticSource] mirror not reachable (HTTP 503): "
            "using the saved copy of 1 files"])
        fresh = [name for name in static_source.FILES
                 if time.time() - os.path.getmtime(os.path.join(self.folder(), name)) < 60]
        self.assertEqual(sorted(fresh), sorted(set(static_source.FILES) - {"perks.json"}))

    def test_without_a_copy_a_failing_mirror_raises_and_the_next_call_tries_again(self):
        for failure, cause in ((aiohttp.ClientConnectionError("secret text"), "ClientConnectionError"),
                               (404, "HTTP 404")):
            with self.subTest(cause=cause):
                self.mirror.failure = {"all": failure}
                with self.assertRaises(static_source.StaticDataError) as raised:
                    self.load()
                self.assertEqual(str(raised.exception), cause)
                self.assertIsNone(static_source.manager)
                self.assertEqual(static_source._pending, {})
                self.assertFalse(os.path.exists(os.path.join(self.config, "static")))
                self.assertEqual(self.mirror.closed, self.mirror.sessions)

        self.mirror.failure = {}
        self.assertEqual(self.load().champs[115], "Ziggs")

    def test_a_body_that_is_not_json_is_not_saved(self):
        self.mirror.tables["items.json"] = b"<html>not the file</html>"
        with self.assertRaises(static_source.StaticDataError) as raised:
            self.load()
        self.assertEqual(str(raised.exception), "JSONDecodeError")
        self.assertFalse(os.path.exists(os.path.join(self.folder(), "items.json")))

        # with a copy, the copy is kept and used
        self.mirror.tables = fixtureBytes()
        self.load()
        self.age(DAY + 600)
        self.mirror.tables["items.json"] = b"<html>not the file</html>"
        self.mirror.etags["items.json"] = '"v2"'
        manager = self.load()
        self.assertEqual(manager.getItemInfo(1056)["priceTotal"], 400)
        with open(os.path.join(self.folder(), "items.json"), "rb") as f:
            self.assertEqual(f.read(), fixtureBytes()["items.json"])

    def test_a_copy_that_cannot_be_read_is_asked_again(self):
        self.load()
        with open(os.path.join(self.folder(), "items.json"), "wb") as f:
            f.write(b'[{"id": 1')
        del self.mirror.requests[:], self.mirror.headers[:], LOG_RECORDS[:]
        manager = self.load()

        self.assertEqual(self.mirror.requests, [static_source.BASE + "default/v1/items.json"])
        self.assertEqual(self.mirror.headers, [{}])
        self.assertEqual(manager.getItemInfo(1056)["priceTotal"], 400)
        self.assertEqual(self.warnings(), [
            "WARNING - [StaticSource] saved copy of items.json not readable "
            "(JSONDecodeError), asking the mirror"])
        with open(os.path.join(self.folder(), "items.json"), "rb") as f:
            self.assertEqual(f.read(), self.mirror.tables["items.json"])

    def test_an_etag_that_cannot_be_read_is_asked_without_it(self):
        etag = os.path.join(self.folder(), "items.json.etag")
        real = open

        def refusing(path, *args, **kwargs):
            if path == etag:
                raise PermissionError("secret text")
            return real(path, *args, **kwargs)

        # bytes that are not UTF-8, bytes that no request header may carry, a file that
        # cannot be opened
        for content, cause in ((b"\xff\xfe", "UnicodeDecodeError"), (b"\x00" * 16, "ValueError"),
                               (None, "PermissionError")):
            with self.subTest(cause=cause):
                self.load()
                if content is not None:
                    with open(etag, "wb") as f:
                        f.write(content)
                self.age(DAY + 600)
                del self.mirror.requests[:], self.mirror.headers[:], LOG_RECORDS[:]
                if content is None:
                    with mock.patch.object(static_source, "open", refusing, create=True):
                        manager = self.load()
                else:
                    manager = self.load()

                self.assertEqual(len(self.mirror.requests), 7)
                sent = dict(zip((u.rsplit("/", 1)[1] for u in self.mirror.requests),
                                self.mirror.headers))
                self.assertEqual(sent["items.json"], {})
                self.assertEqual(sent["perks.json"],
                                 {"If-None-Match": self.mirror.etags["perks.json"]})
                self.assertEqual(manager.getItemInfo(1056)["priceTotal"], 400)
                self.assertEqual(self.warnings(), [
                    f"WARNING - [StaticSource] etag of items.json not readable ({cause}), "
                    "asking the mirror without it"])
                # the answer replaced the etag file
                with open(etag, encoding="utf-8") as f:
                    self.assertEqual(f.read(), self.mirror.etags["items.json"])

    def test_an_answer_of_another_shape_is_not_saved(self):
        for name in static_source.FILES:
            for body in (b'{"message": "moved"}', b"[1, 2, 3, 4]"):
                with self.subTest(name=name, body=body):
                    self.mirror.tables = fixtureBytes()
                    self.mirror.tables[name] = body
                    # nothing is saved, so the next call asks the mirror again
                    for _ in range(2):
                        del self.mirror.requests[:]
                        with self.assertRaises(static_source.StaticDataError) as raised:
                            self.load()
                        self.assertIn(str(raised.exception), ("KeyError", "TypeError"))
                        self.assertEqual(len(self.mirror.requests), 7)
                        self.assertIsNone(static_source.manager)
                        self.assertEqual(static_source._pending, {})
                        self.assertFalse(os.path.exists(os.path.join(self.config, "static")))

        # the mirror is right again
        self.mirror.tables = fixtureBytes()
        self.assertEqual(self.load().champs[115], "Ziggs")
        self.assertEqual(len(os.listdir(self.folder())), 14)

    def test_an_answer_of_another_shape_leaves_the_saved_copies_in_use(self):
        first = self.load()
        self.age(DAY + 600)
        # two files changed on the mirror: one has the right shape, the other has not
        items = json.loads(self.mirror.tables["items.json"])
        items.append({"id": 999001, "name": "New item", "description": "", "priceTotal": 1,
                      "iconPath": "/lol-game-data/assets/ASSETS/Items/Icons2D/New.png"})
        changed = {"items.json": json.dumps(items).encode("utf-8"),
                   "queues.json": b'{"message": "moved"}'}
        self.mirror.tables.update(changed)
        for name in changed:
            self.mirror.etags[name] = '"v2"'
        del self.mirror.requests[:], LOG_RECORDS[:]
        manager = self.load()

        self.assertEqual(len(self.mirror.requests), 7)
        self.assertEqual(manager.queues, first.queues)
        self.assertIsNone(manager.getItemInfo(999001))
        self.assertEqual(self.warnings(), [
            "WARNING - [StaticSource] answer of the mirror not usable (TypeError): "
            "using the saved copy of 2 files"])
        # neither answer was saved, and both copies stay old
        for name in changed:
            path = os.path.join(self.folder(), name)
            with open(path, "rb") as f:
                self.assertEqual(f.read(), fixtureBytes()[name])
            with open(path + ".etag", encoding="utf-8") as f:
                self.assertEqual(f.read(), '"v1-%s"' % name)
            self.assertGreater(time.time() - os.path.getmtime(path), DAY)
        self.assertEqual([n for n in os.listdir(self.folder()) if n.endswith(".part")], [])

        # so the next load asks for both again; the mirror is right now
        self.mirror.tables["queues.json"] = fixtureBytes()["queues.json"]
        del self.mirror.requests[:], self.mirror.headers[:]
        manager = self.load()
        self.assertEqual(sorted(self.mirror.requests),
                         [static_source.BASE + "default/v1/" + name for name in sorted(changed)])
        self.assertEqual(self.mirror.headers,
                         [{"If-None-Match": '"v1-%s"' % url.rsplit("/", 1)[1]}
                          for url in self.mirror.requests])
        self.assertEqual(manager.getItemInfo(999001)["name"], "New item")
        for name in changed:
            path = os.path.join(self.folder(), name)
            with open(path, "rb") as f:
                self.assertEqual(f.read(), self.mirror.tables[name])
            with open(path + ".etag", encoding="utf-8") as f:
                self.assertEqual(f.read(), '"v2"')

    def test_an_answer_of_another_shape_for_a_file_without_a_copy_raises(self):
        self.load()
        path = os.path.join(self.folder(), "queues.json")
        os.remove(path)
        os.remove(path + ".etag")
        self.mirror.tables["queues.json"] = b'{"message": "moved"}'
        del self.mirror.requests[:]
        with self.assertRaises(static_source.StaticDataError) as raised:
            self.load()

        self.assertEqual(str(raised.exception), "TypeError")
        self.assertEqual(self.mirror.requests, [static_source.BASE + "default/v1/queues.json"])
        self.assertIsNone(static_source.manager)
        self.assertFalse(os.path.exists(path))
        self.assertFalse(os.path.exists(path + ".etag"))

    def failedLoad(self, cause):
        """a load that raises StaticDataError(cause); returns the files that were asked for"""
        del self.mirror.requests[:], self.mirror.headers[:]
        with self.assertRaises(static_source.StaticDataError) as raised:
            self.load()
        self.assertEqual(str(raised.exception), cause)
        self.assertIsNone(static_source.manager)
        return self.asked()

    def asked(self):
        return sorted(url.rsplit("/", 1)[1] for url in self.mirror.requests)

    def assertAllSaved(self):
        """the seven files and their etags are on disk as the mirror serves them"""
        self.assertEqual(sorted(os.listdir(self.folder())),
                         sorted(list(static_source.FILES)
                                + [name + ".etag" for name in static_source.FILES]))
        for name, data in self.mirror.tables.items():
            with open(os.path.join(self.folder(), name), "rb") as f:
                self.assertEqual(f.read(), data)
            with open(os.path.join(self.folder(), name + ".etag"), encoding="utf-8") as f:
                self.assertEqual(f.read(), self.mirror.etags[name])

    def test_after_one_failed_file_the_next_load_asks_for_that_file_only(self):
        every = sorted(static_source.FILES)
        # the first and the last file of the list: the answers are kept whatever the order
        for missing, failure, cause in (
                ("items.json", 503, "HTTP 503"),
                ("cherry-augments.json", aiohttp.ClientConnectionError("secret text"),
                 "ClientConnectionError")):
            with self.subTest(missing=missing):
                resetStaticSource()
                shutil.rmtree(os.path.join(self.config, "static"), ignore_errors=True)
                self.mirror.failure = {missing: failure}
                self.assertEqual(self.failedLoad(cause), every)
                # nothing is saved before a manager was built
                self.assertFalse(os.path.exists(os.path.join(self.config, "static")))

                # the file fails again: the six answers are still kept
                self.assertEqual(self.failedLoad(cause), [missing])
                self.assertFalse(os.path.exists(os.path.join(self.config, "static")))

                self.mirror.failure = {}
                del self.mirror.requests[:], self.mirror.headers[:], LOG_RECORDS[:]
                manager = self.load()
                self.assertEqual(self.asked(), [missing])
                self.assertEqual(self.mirror.headers, [{}])
                self.assertEqual(manager.champs[115], "Ziggs")
                self.assertEqual(manager.getItemInfo(1056)["priceTotal"], 400)
                self.assertAllSaved()
                self.assertEqual(static_source._held, {})
                self.assertEqual(self.warnings(), [])

                # the saved files are young: the next load makes no request
                self.load()
                self.assertEqual(len(self.mirror.requests), 1)

    def test_a_kept_answer_replaces_an_older_copy_once_the_manager_is_built(self):
        self.load()
        self.age(DAY + 600)
        # items.json changed on the mirror, and perks.json has no copy and cannot be fetched
        items = json.loads(self.mirror.tables["items.json"])
        items.append({"id": 999001, "name": "New item", "description": "", "priceTotal": 1,
                      "iconPath": "/lol-game-data/assets/ASSETS/Items/Icons2D/New.png"})
        self.mirror.tables["items.json"] = json.dumps(items).encode("utf-8")
        self.mirror.etags["items.json"] = '"v2"'
        perks = os.path.join(self.folder(), "perks.json")
        os.remove(perks)
        os.remove(perks + ".etag")
        self.mirror.failure = {"perks.json": 503}
        self.assertEqual(self.failedLoad("HTTP 503"), sorted(static_source.FILES))
        with open(os.path.join(self.folder(), "items.json"), "rb") as f:
            self.assertEqual(f.read(), fixtureBytes()["items.json"])
        self.assertFalse(os.path.exists(perks))

        self.mirror.failure = {}
        del self.mirror.requests[:]
        manager = self.load()
        # the other five answered 304 in the failed load and are young again
        self.assertEqual(self.asked(), ["perks.json"])
        self.assertEqual(manager.getItemInfo(999001)["name"], "New item")
        self.assertAllSaved()

    def test_a_shape_error_drops_the_kept_answers(self):
        every = sorted(static_source.FILES)
        moved = b'{"message": "moved"}'
        # the answer of another shape is the one that arrives in the second load, or one
        # of the kept answers
        for label, first, second in (
                ("the new answer", {}, {"queues.json": moved}),
                ("a kept answer", {"perks.json": moved}, {})):
            with self.subTest(label=label):
                resetStaticSource()
                self.mirror.tables = dict(fixtureBytes(), **first)
                self.mirror.failure = {"queues.json": 503}
                self.assertEqual(self.failedLoad("HTTP 503"), every)

                self.mirror.failure = {}
                self.mirror.tables.update(second)
                self.assertEqual(self.failedLoad("TypeError"), ["queues.json"])
                self.assertEqual(static_source._held, {})
                self.assertFalse(os.path.exists(os.path.join(self.config, "static")))

                # everything is asked again, also while the mirror still answers wrongly
                self.assertEqual(self.failedLoad("TypeError"), every)
                self.mirror.tables = fixtureBytes()
                del self.mirror.requests[:]
                self.assertEqual(self.load().champs[115], "Ziggs")
                self.assertEqual(self.asked(), every)
                self.assertAllSaved()
                shutil.rmtree(os.path.join(self.config, "static"))

    def test_clear_cache_drops_the_kept_answers(self):
        self.mirror.failure = {"queues.json": 503}
        self.failedLoad("HTTP 503")
        self.assertEqual(len(static_source._held), 6)
        static_source.clearCache()
        self.assertEqual(static_source._held, {})

        self.mirror.failure = {}
        del self.mirror.requests[:]
        self.load()
        self.assertEqual(self.asked(), sorted(static_source.FILES))
        self.assertAllSaved()

    def test_kept_answers_are_not_used_for_another_language(self):
        saved = cfg.language.value
        self.addCleanup(setattr, cfg.language, "value", saved)
        cfg.language.value = Language.ENGLISH
        self.mirror.failure = {"queues.json": 503}
        self.failedLoad("HTTP 503")

        cfg.language.value = Language.KOREAN
        self.mirror.failure = {}
        del self.mirror.requests[:]
        self.load()
        self.assertEqual(sorted(self.mirror.requests),
                         sorted(static_source.BASE + "ko_kr/v1/" + name
                                for name in static_source.FILES))
        self.assertEqual(os.listdir(os.path.join(self.config, "static")), ["ko_kr"])
        self.assertEqual(static_source._held, {})

    def test_a_cancelled_load_leaves_nothing_behind(self):
        async def go():
            self.mirror.gate = asyncio.Event()
            task = asyncio.ensure_future(static_source.ensureLoaded())
            for _ in range(5):
                await asyncio.sleep(0)
            self.assertEqual(self.mirror.active, 7)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            for _ in range(5):
                await asyncio.sleep(0)

        asyncio.run(go())
        self.assertIsNone(static_source.manager)
        self.assertEqual((static_source._pending, static_source._held), ({}, {}))
        self.assertEqual((self.mirror.active, self.mirror.closed), (0, 1))
        self.assertFalse(os.path.exists(os.path.join(self.config, "static")))

    def test_the_folder_of_the_mirror_follows_the_interface_language(self):
        saved = cfg.language.value
        self.addCleanup(setattr, cfg.language, "value", saved)
        for language, folder in ((Language.ENGLISH, "default"),
                                 (Language.CHINESE_SIMPLIFIED, "zh_cn"),
                                 (Language.JAPANESE, "ja_jp"), (Language.KOREAN, "ko_kr"),
                                 (Language.FRENCH, "fr_fr")):
            with self.subTest(language=language.code):
                cfg.language.value = language
                self.assertEqual(static_source._locale(), folder)

        cfg.language.value = Language.KOREAN
        self.load()
        self.assertEqual(sorted(self.mirror.requests),
                         sorted(static_source.BASE + "ko_kr/v1/" + name
                                for name in static_source.FILES))
        self.assertEqual(os.listdir(os.path.join(self.config, "static")), ["ko_kr"])

    def test_clear_cache_deletes_the_copies_and_forgets_the_manager(self):
        static_source.clearCache()  # nothing saved yet: no error
        self.load()
        self.assertTrue(os.path.isdir(self.folder()))
        static_source.clearCache()

        self.assertFalse(os.path.exists(os.path.join(self.config, "static")))
        self.assertIsNone(static_source.manager)
        asyncio.run(static_source.ensureLoaded())
        self.assertEqual(len(self.mirror.requests), 14)
        self.assertEqual(static_source.manager.champs[115], "Ziggs")

    def clearedWhileAsked(self):
        """
        A load of saved copies older than a day during which Settings "Delete cache" runs:
        clearCache() is called while the seven requests wait at the mirror, then the mirror
        answers. Returns the StaticDataError the load raised
        """
        self.age(DAY + 600)
        static_source.manager = None
        del self.mirror.requests[:], self.mirror.headers[:], LOG_RECORDS[:]

        async def go():
            self.mirror.gate = asyncio.Event()
            task = asyncio.ensure_future(static_source.ensureLoaded())
            for _ in range(5):
                await asyncio.sleep(0)
            self.assertEqual(self.mirror.active, 7)
            static_source.clearCache()
            self.mirror.gate.set()
            with self.assertRaises(static_source.StaticDataError) as raised:
                await asyncio.wait_for(task, 10)
            return raised.exception

        try:
            return asyncio.run(go())
        finally:
            self.mirror.gate = None

    def test_clear_cache_while_old_copies_are_asked_again_fails_the_load(self):
        self.load()
        failure = self.clearedWhileAsked()

        # every file was asked with its etag, and the 304 answers found no copy to keep
        self.assertEqual(str(failure), "FileNotFoundError")
        self.assertEqual(self.asked(), sorted(static_source.FILES))
        for url, headers in zip(self.mirror.requests, self.mirror.headers):
            self.assertEqual(headers, {"If-None-Match": self.mirror.etags[url.rsplit("/", 1)[1]]})
        self.assertIsNone(static_source.manager)
        self.assertEqual((static_source._pending, static_source._held), ({}, {}))
        self.assertEqual(self.mirror.closed, self.mirror.sessions)
        self.assertFalse(os.path.exists(os.path.join(self.config, "static")))
        self.assertEqual(self.warnings(), [])

        # the retry asks for every file without an etag and saves the answers
        del self.mirror.requests[:], self.mirror.headers[:]
        manager = self.load()
        self.assertEqual(self.asked(), sorted(static_source.FILES))
        self.assertEqual(self.mirror.headers, [{}] * 7)
        self.assertEqual(manager.champs[115], "Ziggs")
        self.assertAllSaved()
        self.assertEqual(self.warnings(), [])

    def test_clear_cache_while_one_file_changed_on_the_mirror_fails_the_load_too(self):
        self.load()
        # items.json changed on the mirror: its answer is the new file, the six others are 304
        items = json.loads(self.mirror.tables["items.json"])
        items.append({"id": 999001, "name": "New item", "description": "", "priceTotal": 1,
                      "iconPath": "/lol-game-data/assets/ASSETS/Items/Icons2D/New.png"})
        self.mirror.tables["items.json"] = json.dumps(items).encode("utf-8")
        self.mirror.etags["items.json"] = '"v2"'
        failure = self.clearedWhileAsked()

        self.assertEqual(str(failure), "FileNotFoundError")
        self.assertIsNone(static_source.manager)
        self.assertEqual(static_source._pending, {})
        self.assertFalse(os.path.exists(os.path.join(self.config, "static")))

        # the retry asks for each of the six without an etag
        del self.mirror.requests[:], self.mirror.headers[:]
        manager = self.load()
        sent = dict(zip((u.rsplit("/", 1)[1] for u in self.mirror.requests), self.mirror.headers))
        for name in set(static_source.FILES) - {"items.json"}:
            self.assertEqual(sent[name], {})
        self.assertEqual(manager.getItemInfo(999001)["name"], "New item")
        self.assertAllSaved()


class ManagerTest(_Case):
    def test_only_the_queues_of_the_table_are_kept_each_with_its_map(self):
        manager = self.load()
        listed = {queue["id"] for queue in json.loads(self.mirror.tables["queues.json"])}
        self.assertTrue({0, 1010, 2300} <= listed)

        self.assertEqual(sorted(manager.queues), sorted(static_source.QUEUE_MAPS))
        for queueId, mapId in static_source.QUEUE_MAPS.items():
            self.assertEqual(manager.queues[queueId]["mapId"], mapId)
            self.assertEqual(manager.getNameMapByQueueId(queueId)["map"],
                             manager.getMapNameById(mapId))
        self.assertEqual(manager.queues[420]["name"], "Ranked Solo/Duo")
        self.assertEqual(manager.getMapNameById(manager.queues[1700]["mapId"]),
                         manager.getMapNameById(30))
        # a game without a queue gets its name without the table
        self.assertEqual(list(manager.getNameMapByQueueId(0)), ["name"])

    def test_every_queue_opgg_source_can_give_is_in_the_table_with_the_same_map(self):
        for gameType, (queueId, mapId) in opgg_source.GAME_TYPES.items():
            self.assertEqual(static_source.QUEUE_MAPS.get(queueId), mapId, gameType)

    def test_champions_above_10000_are_left_out(self):
        manager = self.load()
        listed = {champion["id"] for champion in
                  json.loads(self.mirror.tables["champion-summary.json"])}
        self.assertIn(60001, listed)
        self.assertEqual(sorted(manager.champs), sorted(listed - {60001}))
        self.assertEqual(manager.champs[-1], "None")
        self.assertEqual(manager.champRoles[115], ["mage"])
        self.assertEqual(manager.getChampionIconPath(115),
                         "/lol-game-data/assets/v1/champion-icons/115.png")

    def test_spells_runes_and_rune_styles(self):
        manager = self.load()
        self.assertEqual(sorted(manager.spells), [4, 7, 11, 12, 14, 21, 2201, 2202])
        self.assertTrue(manager.getSummonerSpellIconPath(4).startswith("/lol-game-data/assets/"))
        self.assertTrue(manager.getRuneIconPath(8229).startswith("/lol-game-data/assets/"))
        self.assertEqual(manager.getRuneName(8229), "Arcane Comet")
        # the sub style icon of a scoreboard row comes from perkstyles.json
        style = manager.getRuneIconPath(8400)
        self.assertTrue(style.startswith("/lol-game-data/assets/"))
        self.assertNotEqual(style, manager.getRuneIconPath(8200))
        self.assertIsNone(manager.perkStyles)


class AssetUrlTest(unittest.TestCase):
    def test_the_prefix_is_dropped_and_the_rest_is_lower_case_under_default(self):
        self.assertEqual(
            static_source.assetUrl("/lol-game-data/assets/ASSETS/Items/Icons2D/1056_Class_T1_DoransRing.png"),
            "https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/default/"
            "assets/items/icons2d/1056_class_t1_doransring.png")
        self.assertEqual(static_source.assetUrl("/lol-game-data/assets/v1/champion-icons/115.png"),
                         static_source.BASE + "default/v1/champion-icons/115.png")

    def test_another_path_is_refused(self):
        for path in ("https://example.invalid/a.png", "/fe/lol-static-assets/a.png", ""):
            with self.assertRaises(ValueError):
                static_source.assetUrl(path)


class IconTest(_Case):
    ASSET = "/lol-game-data/assets/v1/Champion-Icons/115.png"

    def setUp(self):
        super().setUp()
        self.target = os.path.join(self.config, "icons", "champion icons", "115.png")

    def download(self, *targets):
        async def go():
            return await asyncio.gather(
                *(static_source.downloadIcon(self.ASSET, t) for t in targets or (self.target,)),
                return_exceptions=True)
        return asyncio.run(go())

    def test_the_icon_is_written_and_its_folder_created(self):
        self.assertEqual(self.download(), [None])

        with open(self.target, "rb") as f:
            self.assertEqual(f.read(), PNG)
        self.assertEqual(os.listdir(os.path.dirname(self.target)), ["115.png"])
        self.assertEqual(self.mirror.requests,
                         [static_source.BASE + "default/v1/champion-icons/115.png"])
        self.assertEqual(self.mirror.proxies, [None])
        self.assertEqual((self.mirror.sessions, self.mirror.closed), (1, 1))
        self.assertIsNone(static_source._session)
        self.assertEqual(static_source._pending, {})
        self.assertEqual(self.warnings(), [])

    def test_the_body_goes_to_a_part_file_that_is_renamed(self):
        seen = []
        replace = os.replace

        def recording(source, target):
            with open(source, "rb") as f:
                seen.append((source, target, os.path.exists(target), f.read()))
            replace(source, target)

        with mock.patch.object(static_source.os, "replace", recording):
            self.download()
        self.assertEqual(seen, [(self.target + ".part", self.target, False, PNG)])
        self.assertFalse(os.path.exists(self.target + ".part"))

        # a failed rename leaves neither the part file nor the icon
        os.remove(self.target)
        with mock.patch.object(static_source.os, "replace", side_effect=OSError("disk")):
            result, = self.download()
        self.assertIsInstance(result, OSError)
        self.assertEqual(os.listdir(os.path.dirname(self.target)), [])

    def test_an_answer_other_than_200_writes_nothing(self):
        self.mirror.failure = {"icon": 404}
        self.assertEqual(self.download(), [None])

        self.assertFalse(os.path.exists(os.path.dirname(self.target)))
        self.assertEqual(self.warnings(), [
            "WARNING - [StaticSource] icon download answered 404, nothing written"])
        self.assertEqual(self.mirror.closed, self.mirror.sessions)

    def test_an_empty_body_writes_nothing(self):
        self.mirror.icon = b""
        self.assertEqual(self.download(), [None])

        self.assertFalse(os.path.exists(os.path.dirname(self.target)))
        self.assertEqual(self.warnings(), [
            "WARNING - [StaticSource] icon download answered 200 with an empty body, "
            "nothing written"])

    def test_a_transport_error_raises_static_data_error(self):
        for failure, cause in ((aiohttp.ClientConnectionError("secret text"), "ClientConnectionError"),
                               (asyncio.TimeoutError(), "TimeoutError")):
            with self.subTest(cause=cause):
                self.mirror.failure = {"icon": failure}
                result, = self.download()
                self.assertIsInstance(result, static_source.StaticDataError)
                self.assertEqual(str(result), cause)
                self.assertFalse(os.path.exists(os.path.dirname(self.target)))
                self.assertEqual(self.mirror.closed, self.mirror.sessions)
                self.assertEqual(static_source._pending, {})

    def test_callers_of_one_file_at_the_same_time_share_one_download(self):
        self.assertEqual(self.download(self.target, self.target, self.target), [None] * 3)
        self.assertEqual(len(self.mirror.requests), 1)
        with open(self.target, "rb") as f:
            self.assertEqual(f.read(), PNG)

        # a later call downloads again: the caller decides whether the file is needed
        self.download()
        self.assertEqual(len(self.mirror.requests), 2)

    def test_at_most_eight_downloads_run_at_a_time_over_one_session(self):
        targets = [os.path.join(self.config, "icons", f"{n}.png") for n in range(20)]

        async def go():
            self.mirror.gate = asyncio.Event()
            tasks = [asyncio.ensure_future(static_source.downloadIcon(self.ASSET, t))
                     for t in targets]
            for _ in range(10):
                await asyncio.sleep(0)
            waiting = self.mirror.active
            self.mirror.gate.set()
            await asyncio.gather(*tasks)
            return waiting

        self.assertEqual(asyncio.run(go()), static_source.MAX_DOWNLOADS)
        self.assertEqual(self.mirror.maxActive, 8)
        self.assertEqual(len(self.mirror.requests), 20)
        self.assertEqual((self.mirror.sessions, self.mirror.closed), (1, 1))
        self.assertTrue(all(os.path.getsize(t) == len(PNG) for t in targets))

    def test_a_download_goes_on_for_the_callers_that_stay_and_stops_with_the_last(self):
        async def go():
            self.mirror.gate = asyncio.Event()
            first = asyncio.ensure_future(static_source.downloadIcon(self.ASSET, self.target))
            second = asyncio.ensure_future(static_source.downloadIcon(self.ASSET, self.target))
            for _ in range(5):
                await asyncio.sleep(0)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            self.mirror.gate.set()
            await second
            stayed = os.path.getsize(self.target)

            os.remove(self.target)
            self.mirror.gate = asyncio.Event()
            only = asyncio.ensure_future(static_source.downloadIcon(self.ASSET, self.target))
            for _ in range(5):
                await asyncio.sleep(0)
            only.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await only
            self.mirror.gate.set()
            for _ in range(5):
                await asyncio.sleep(0)
            return stayed

        self.assertEqual(asyncio.run(go()), len(PNG))
        self.assertFalse(os.path.exists(self.target))
        self.assertEqual(static_source._pending, {})
        self.assertEqual(self.mirror.closed, self.mirror.sessions)
        self.assertEqual(len(self.mirror.requests), 2)


class SessionTest(unittest.TestCase):
    def test_a_request_to_the_mirror_may_take_twelve_seconds(self):
        async def go():
            session = static_source._newSession()
            try:
                return type(session), session.timeout.total
            finally:
                await session.close()

        self.assertEqual(asyncio.run(go()), (aiohttp.ClientSession, 12))


class ImportTest(unittest.TestCase):
    def test_importing_makes_no_request_and_creates_no_folder(self):
        config = tempfile.mkdtemp(prefix="seraphine-static-import-")
        self.addCleanup(shutil.rmtree, config, ignore_errors=True)
        code = (
            "import os, socket\n"
            "attempts = []\n"
            "def refuse(self, *args):\n"
            "    attempts.append(args)\n"
            "    raise OSError('no network in this check')\n"
            "socket.socket.connect = refuse\n"
            "socket.socket.connect_ex = refuse\n"
            "from app.lol import static_source\n"
            "print(len(attempts), static_source.manager, static_source._session,\n"
            "      os.path.exists(os.path.join(os.environ['SERAPHINE_CONFIG_DIR'], 'static')))\n")
        env = dict(os.environ, SERAPHINE_CONFIG_DIR=config, QT_QPA_PLATFORM="offscreen")
        done = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertEqual(done.stdout.split()[-4:], ["0", "None", "None", "False"])


if __name__ == "__main__":
    unittest.main()
