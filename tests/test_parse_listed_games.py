"""tools.parseListedGames: the rows of the games an OP.GG page lists.

A game whose parsing raises is left out and counted, and the log line names the exception
type only. Missing static data (StaticDataError) is raised, and a cancelled parse or an
exception of the app that is a BaseException passes through. tools.parseGameData is
replaced, so no game data, connector or network is used.
"""
import asyncio
import logging
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.lol import tools
from app.lol.exceptions import SummonerNotFound
from app.lol.static_source import StaticDataError
from tests import LOG_RECORDS

# loop turns a game takes that is still being parsed when another game fails
SLOW = 50


def listed(*gameIds):
    return [{'gameId': gameId} for gameId in gameIds]


class ParseListedGamesTest(unittest.TestCase):

    def setUp(self):
        # the default log level (ERROR) drops the warning line these tests read
        seraphine = logging.getLogger("Seraphine")
        self.addCleanup(seraphine.setLevel, seraphine.level)
        seraphine.setLevel(logging.WARNING)
        del LOG_RECORDS[:]
        self.cancelled = []

    def parser(self, failures=None, turns=None):
        """
        Stands in for tools.parseGameData. A game whose id is a key of `failures` raises
        that exception after one turn of the loop. Every other game gives the row
        {'row': id} after turns(id) turns, and its id is added to self.cancelled when it is
        cancelled before that
        """
        failures = failures or {}

        async def parseGameData(game):
            gameId = game['gameId']
            if gameId in failures:
                await asyncio.sleep(0)
                raise failures[gameId]
            try:
                for _ in range(turns(gameId) if turns else SLOW):
                    await asyncio.sleep(0)
            except asyncio.CancelledError:
                self.cancelled.append(gameId)
                raise
            return {'row': gameId}

        return mock.patch.object(tools, 'parseGameData', parseGameData)

    def parse(self, games, failures=None, turns=None):
        with self.parser(failures, turns):
            return asyncio.run(tools.parseListedGames(games))

    def leftOut(self):
        return [line for line in LOG_RECORDS if "left out" in line]

    def test_the_rows_are_in_list_order(self):
        # a game later in the list is parsed sooner
        rows, bad = self.parse(listed(4, 9, 2, 7), turns=lambda gameId: 10 - gameId)
        self.assertEqual(([row['row'] for row in rows], bad), ([4, 9, 2, 7], 0))
        self.assertEqual(self.leftOut(), [])
        self.assertEqual(self.parse([]), ([], 0))

    def test_a_game_whose_parsing_raises_is_left_out_and_counted(self):
        rows, bad = self.parse(listed(4, 9, 2, 7), {9: KeyError("Player One#TEST")},
                               turns=lambda gameId: 10 - gameId)
        self.assertEqual([row['row'] for row in rows], [4, 2, 7])
        self.assertEqual(bad, 1)
        # the log line holds the type name and nothing of the exception's text
        self.assertEqual(self.leftOut(),
                         ["WARNING - [Tools] a listed game was left out: KeyError"])
        self.assertEqual(self.cancelled, [])

    def test_every_bad_game_is_counted_and_logged(self):
        rows, bad = self.parse(listed(1, 2, 3, 4), {1: TypeError("one"), 4: ValueError("four")})
        self.assertEqual(([row['row'] for row in rows], bad), ([2, 3], 2))
        self.assertEqual(sorted(self.leftOut()),
                         ["WARNING - [Tools] a listed game was left out: TypeError",
                          "WARNING - [Tools] a listed game was left out: ValueError"])

        del LOG_RECORDS[:]
        self.assertEqual(self.parse(listed(1, 2), {1: OSError("a"), 2: OSError("b")}), ([], 2))
        self.assertEqual(len(self.leftOut()), 2)

    def test_missing_static_data_is_raised_and_the_other_games_are_cancelled(self):
        with self.assertRaises(StaticDataError) as raised:
            self.parse(listed(1, 2, 3), {2: StaticDataError("HTTP 503")})
        self.assertEqual(str(raised.exception), "HTTP 503")
        self.assertEqual(sorted(self.cancelled), [1, 3])
        self.assertEqual(self.leftOut(), [])

    def test_a_cancelled_parse_and_a_base_exception_of_the_app_pass_through(self):
        for failure in (asyncio.CancelledError(), SummonerNotFound()):
            with self.subTest(failure=type(failure).__name__):
                del self.cancelled[:]
                with self.assertRaises(type(failure)):
                    self.parse(listed(1, 2, 3), {2: failure})
                self.assertEqual(sorted(self.cancelled), [1, 3])
                self.assertEqual(self.leftOut(), [])

    def test_a_cancelled_call_ends_cancelled_and_stops_every_parse(self):
        async def go():
            task = asyncio.ensure_future(tools.parseListedGames(listed(1, 2, 3)))
            for _ in range(3):
                await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        with self.parser():
            asyncio.run(go())
        self.assertEqual(sorted(self.cancelled), [1, 2, 3])
        self.assertEqual(self.leftOut(), [])


if __name__ == "__main__":
    unittest.main()
