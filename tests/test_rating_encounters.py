"""History encounter evidence uses the first unfiltered history page and player PUUID."""
import unittest
from unittest.mock import AsyncMock

from app.lol.tools import _historyEncounters, _historyGames


def game(gid, queue, created, *, sgp):
    match = {'gameId': gid, 'queueId': queue, 'gameCreation': created,
             'participants': [{'participantId': 2, 'teamId': 200}, {'participantId': 1, 'teamId': 100}]}
    if sgp:
        for participant in match['participants']:
            participant['puuid'] = str(participant['participantId'])
        return {'json': match}
    match['participantIdentities'] = [
        {'participantId': 1, 'player': {'puuid': '1'}}, {'participantId': 2, 'player': {'puuid': '2'}}
    ]
    return match


class EncounterHistoryTest(unittest.IsolatedAsyncioTestCase):
    def test_a_newer_match_without_an_id_does_not_promote_an_old_match(self):
        for sgp in (False, True):
            older = game(5, 420, 5, sgp=sgp)
            newer = game(0, 420, 6, sgp=sgp)
            for games in ([newer, older], [older, newer], [None, older]):
                self.assertEqual(_historyEncounters(games, [older], '1', sgp=sgp), (None, {5: 100}))

    async def test_queue_filter_cannot_make_a_prior_match_the_newest(self):
        for sgp in (False, True):
            with self.subTest(sgp=sgp):
                ranked = [game(gid, 420, gid, sgp=sgp) for gid in range(14, 3, -1)]
                newer = game(16, 440, 16, sgp=sgp)
                arena = game(15, 1750, 15, sgp=sgp)
                page = AsyncMock(return_value=[ranked[0], newer, arena, *ranked[1:]])
                first, filtered = await _historyGames(page, 420, sgp=sgp)
                page.assert_awaited_once_with(0, 14)
                self.assertEqual(filtered, ranked)
                latest, teams = _historyEncounters(first, filtered, '2', sgp=sgp)
                self.assertEqual(latest, 16)
                self.assertEqual(teams, dict.fromkeys((16, *range(14, 3, -1)), 200))

    def test_unknown_player_and_newer_arena_do_not_produce_team_evidence(self):
        old = game(5, 420, 5, sgp=True)
        arena = game(6, 1700, 6, sgp=True)
        self.assertEqual(_historyEncounters([arena, old], [old], '1', sgp=True), (6, {5: 100}))
        self.assertEqual(_historyEncounters([arena, old], [old], 'absent', sgp=True), (6, {}))
        self.assertEqual(_historyEncounters([], [], 'absent', sgp=True), (None, {}))
