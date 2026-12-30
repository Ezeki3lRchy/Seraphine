"""Offline checks of same-side parsing and recent teammate counts."""

import json
import unittest
from datetime import datetime
from pathlib import Path

from app.lol.history_filter import BOT_PUUID
from app.lol.teammate_graph import Roster, buildGraph, dayCount, isExcludedGame, rosterFromGame


def timeOn(day, hour=0):
    return int(datetime(2026, 12, day, hour).timestamp()) * 1000


def lcuGame(**overrides):
    players = [
        {"participantId": 1, "player": {"puuid": "a", "gameName": "One", "tagLine": "NA"}},
        {"participantId": 2, "player": {"puuid": "b", "summonerName": "Two"}},
        {"participantId": 3, "player": {"puuid": "c", "gameName": "Three"}},
        {"participantId": 4, "player": {"puuid": None}},
    ]
    participants = [{"participantId": i, "teamId": team, "stats": {}}
                    for i, team in enumerate((100, 100, 200, 100), 1)]
    return {"gameId": 1, "gameCreation": timeOn(1), "queueId": 420, "gameType": "MATCHED_GAME",
            "participantIdentities": players[::-1], "participants": participants, **overrides}


def roster(game, day, **players):
    return Roster(str(game), timeOn(day), players)


class RosterTest(unittest.TestCase):
    def test_lcu_joins_ids_and_uses_only_owner_side(self):
        self.assertEqual(rosterFromGame(lcuGame(), "a"),
                         Roster("1", timeOn(1), {"a": "One#NA", "b": "Two"}, partial=True))
        self.assertIsNone(rosterFromGame(lcuGame(), "c"))
        self.assertIsNone(rosterFromGame(lcuGame(), "missing"))

    def test_sgp_accepts_flat_and_wrapped_and_rejects_fixture_remake(self):
        fixture = Path(__file__).parent / "fixtures" / "sgp_match_history.json"
        games = json.loads(fixture.read_text(encoding="utf-8"))["games"]
        first = games[0]
        first["json"]["participants"][3].update(riotIdGameName="Owner", riotIdTagline="NA")
        expected = Roster("5000000001", 1783000000000, {
            "puuid-0": "", "puuid-1": "", "puuid-2": "", "puuid-me": "Owner#NA", "puuid-4": "",
        })
        self.assertEqual(rosterFromGame(first, "puuid-me"), expected)
        self.assertEqual(rosterFromGame(first["json"], "puuid-me"), expected)
        self.assertTrue(isExcludedGame(games[2]))
        self.assertIsNone(rosterFromGame(games[2], "puuid-me"))

    def test_excluded_modes_and_bot_identity(self):
        for overrides in ({"queueId": "1750"}, {"gameMode": "CHERRY"}, {"queueId": 830},
                          {"gameType": "CUSTOM_GAME"}, {"endOfGameResult": "Abort_TooFewPlayers"}):
            with self.subTest(overrides=overrides):
                game = lcuGame(**overrides)
                self.assertTrue(isExcludedGame(game))
                self.assertIsNone(rosterFromGame(game, "a"))
        game = lcuGame()
        game["participantIdentities"][0]["player"]["puuid"] = BOT_PUUID
        self.assertTrue(isExcludedGame(game))
        self.assertIsNone(rosterFromGame(game, "a"))

    def test_malformed_games_and_owner_without_team(self):
        for game in (None, {"json": []}, lcuGame(gameId=True), lcuGame(gameCreation=0),
                     lcuGame(gameCreation=10 ** 40), lcuGame(participants={}),
                     lcuGame(participantIdentities=None)):
            with self.subTest(game=game):
                self.assertIsNone(rosterFromGame(game, "a"))
        game = lcuGame()
        game["participants"][0]["teamId"] = None
        self.assertIsNone(rosterFromGame(game, "a"))

    def test_match_list_row_has_no_roster(self):
        game = lcuGame()
        game["participants"] = game["participants"][:1]
        self.assertFalse(isExcludedGame(game))
        self.assertIsNone(rosterFromGame(game, "a"))


class GraphTest(unittest.TestCase):
    def test_same_game_both_sides_and_duplicate_sides(self):
        games = [
            roster(1, 1, a="A", b="B", c="C"), Roster(1, timeOn(1), {"a": "A", "b": "B"}),
            roster(1, 1, d="D", e="E"), roster(2, 1, a="A", b="B", c="C"),
            roster(2, 1, d="D", e="E"), roster(3, 3, x="X", y="Y"),
        ]
        graph = buildGraph(games, {"a": "A", "d": "D"})
        self.assertEqual(graph.gameCount, 2)
        self.assertEqual(graph.firstTime, timeOn(1))
        self.assertEqual(graph.lastTime, timeOn(1))
        self.assertEqual(graph.playerCounts, dict.fromkeys("abcde", 2))
        self.assertEqual(graph.times("b", "a"), (timeOn(1), timeOn(1)))
        self.assertEqual(dayCount(graph.times("a", "b")), 1)
        self.assertEqual(graph.thirds("a", "b"), [("c", 2)])
        self.assertNotIn(("a", "d"), graph.edges)
        self.assertIn(("b", "c"), graph.edges)
        self.assertEqual(graph, buildGraph(reversed(games), {"d": "D", "a": "A"}))

    def test_shared_teammate_and_no_direct_tie(self):
        graph = buildGraph([roster(1, 1, a="A", b="B"), roster(2, 2, b="B", c="C"),
                            roster(3, 3, a="A", b="B", d="D"), roster(4, 4, b="B", c="C")],
                           {"a": "A", "c": "C"})
        self.assertEqual(graph.peers("b"), ["a", "c"])
        self.assertEqual(graph.times("a", "c"), ())
        self.assertEqual(graph.thirds("a", "c"), [])
        self.assertEqual(graph.times("a", "d"), (timeOn(3),))
        self.assertNotIn(("a", "d"), graph.edges)
        self.assertEqual(graph.thirds("a", "b"), [("d", 1)])

    def test_rank_by_games_days_and_display_name(self):
        games = [
            roster(1, 1, a="A", b="Same", c="Zulu", d="Alpha", e="Same"),
            roster(2, 1, a="A", c="Zulu"), roster(3, 1, a="A", c="Zulu"),
            roster(4, 2, a="A", b="Same", d="Alpha", e="Same"),
        ]
        graph = buildGraph(games, {"a": "A"})
        self.assertEqual(graph.peers("a"), ["c", "d", "b", "e"])
        self.assertEqual(graph.peers("a", byDays=True), ["d", "b", "e", "c"])
        self.assertEqual(dayCount([timeOn(1, 23), timeOn(2)]), 2)

    def test_latest_known_name_saved_override_and_empty_graph(self):
        games = [roster(1, 1, a="Old A", b="Old B", c="Never Changed"),
                 roster(2, 2, a="Newest A", b="New B", c=""),
                 roster(3, 3, a="Latest A", b="  ", e="")]
        graph = buildGraph(games, {"a": "Saved A", "f": "Saved F"})
        self.assertEqual(graph.names, {"a": "Saved A", "b": "New B", "c": "Never Changed", "e": "", "f": "Saved F"})
        empty = buildGraph([None, Roster("1", 0, {"a": "A", "b": "B"})], {"a": "A"})
        self.assertEqual((empty.gameCount, empty.firstTime, empty.lastTime), (0, 0, 0))
        self.assertEqual(empty.names, {"a": "A"})
