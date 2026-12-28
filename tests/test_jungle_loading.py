"""Game Information jungle roles, loading, compact card and dialog lifetime."""
import asyncio
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from app.lol import tools
from app.lol.connector import connector


def pastGame(gameId, championId=64, source='lcu', spells=(11, 4), mapId=11, position=None,
             participantId=2, teamId=100, queueId=420, gameType='MATCHED_GAME',
             endOfGameResult='GameComplete', remake=False):
    return {'gameId': gameId, 'championId': championId, 'source': source, 'mapId': mapId,
            'spellIds': list(spells), 'junglePosition': position, 'participantId': participantId,
            'teamId': teamId, 'queueId': queueId, 'gameType': gameType,
            'endOfGameResult': endOfGameResult, 'remake': remake}


def timeline(participantId, startX, startY):
    """Frames 0-4: at 1:00 the player stands at (startX, startY), at the other minutes in mid."""
    frames = []
    for minute in range(5):
        x, y = (startX, startY) if minute == 1 else (7000, 7000)
        frames.append({'timestamp': minute * 60_000, 'events': [],
                       'participantFrames': {str(participantId): {
                           'position': {'x': x, 'y': y}, 'level': minute,
                           'minionsKilled': 0, 'jungleMinionsKilled': 4 * minute}}})
    return {'frames': frames}


class CurrentJunglerTest(unittest.TestCase):
    def test_position_or_smite(self):
        self.assertTrue(tools.isCurrentJungler({'selectedPosition': 'JUNGLE'}))
        self.assertTrue(tools.isCurrentJungler({'assignedPosition': 'jungle',
                                                'spell1Id': 4, 'spell2Id': 14}))
        self.assertTrue(tools.isCurrentJungler({'spell1Id': 11, 'spell2Id': 4}))
        self.assertTrue(tools.isCurrentJungler({'selectedPosition': 'NONE', 'spellIds': [4, 11]}))
        self.assertFalse(tools.isCurrentJungler({'selectedPosition': 'MIDDLE', 'spellIds': [4, 14]}))
        self.assertFalse(tools.isCurrentJungler({}))
        self.assertFalse(tools.isCurrentJungler({'assignedPosition': 'jungle', 'nameVisibilityType': 'HIDDEN'}))
        self.assertFalse(tools.isCurrentJungler({'spellIds': [11, 4], 'revealed': True}))

    def test_session_spells_by_puuid(self):
        gameData = {'playerChampionSelections': [
            {'puuid': 'a', 'spell1Id': 4, 'spell2Id': 11},
            {'puuid': '', 'spell1Id': 11, 'spell2Id': 4}]}
        team = [{'puuid': 'a'}, {'puuid': 'b'}]
        merged = tools.withSessionSpells(gameData, team)
        self.assertEqual(merged, [{'puuid': 'a', 'spellIds': [4, 11]},
                                  {'puuid': 'b', 'spellIds': None}])
        self.assertNotIn('spellIds', team[0])  # copies, the session is not changed
        self.assertTrue(tools.isCurrentJungler(merged[0]))
        self.assertFalse(tools.isCurrentJungler(merged[1]))


class LoadJungleSamplesTest(unittest.TestCase):
    def setUp(self):
        self.asked = []

        async def lcu(gameId):
            self.asked.append(('lcu', gameId))
            return {1: timeline(2, 7760, 4010), 2: timeline(2, 6970, 5460)}.get(gameId)

        async def sgp(gameId):
            self.asked.append(('sgp', gameId))
            return timeline(7, 7060, 10870)

        patches = [mock.patch.object(connector, 'getGameTimelineQuietly', lcu),
                   mock.patch.object(connector, 'getGameTimelineViaSgpQuietly', sgp)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_akari_game_rules(self):
        games = [pastGame(1), None,
                 pastGame(2, source='sgp', spells=(4, 14), position='JUNGLE'),  # match server role
                 pastGame(3, spells=(4, 14)),                       # no Smite, no role: not jungle
                 pastGame(4, mapId=12),                             # not the Rift
                 pastGame(5, gameType='CUSTOM_GAME'),
                 pastGame(6, queueId=830),                          # bots
                 pastGame(7, endOfGameResult='Abort_TooFewPlayers'),
                 pastGame(8, remake=True),
                 pastGame(9, endOfGameResult=None)]                 # local client: no field
        self.assertEqual([game['gameId'] for game in tools.jungleGames(games)], [1, 2, 9])

    def test_each_timeline_from_its_own_source(self):
        games = [pastGame(1), pastGame(2, championId=5),
                 pastGame(5, source='sgp', participantId=7, teamId=200),
                 pastGame(6)]                                # timeline fails: left out
        samples = asyncio.run(tools.loadJungleSamples(games))

        self.assertEqual(sorted(self.asked), [('lcu', 1), ('lcu', 2), ('lcu', 6), ('sgp', 5)])
        self.assertEqual([s['championId'] for s in samples], [64, 5, 64])
        starts = [s['sample']['jungle']['startCamp'] for s in samples]
        self.assertEqual(starts, [{'camp': 'red', 'side': 'blue'},
                                  {'camp': 'raptors', 'side': 'blue'},
                                  {'camp': 'red', 'side': 'red'}])
        self.assertEqual([s['sample']['isBlue'] for s in samples], [True, True, False])

        summary = tools.jungleSummary(samples, 64)
        self.assertEqual(summary['all']['gamesAnalyzed'], 3)
        self.assertEqual(summary['champion']['gamesAnalyzed'], 2)
        self.assertIsNone(tools.jungleSummary(samples, 99)['champion'])
        self.assertEqual(tools.jungleSummary([], 64), {'all': None, 'champion': None})


class JungleSectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def samples(self):
        async def lcu(gameId):
            return {1: timeline(2, 7760, 4010), 2: timeline(2, 7760, 4010),
                    3: timeline(2, 7060, 10870)}[gameId]

        with mock.patch.object(connector, 'getGameTimelineQuietly', lcu):
            return asyncio.run(tools.loadJungleSamples(
                [pastGame(1), pastGame(2), pastGame(3, championId=5)]))

    def card(self):
        from app.view.game_info_interface import JungleSection
        card = JungleSection()
        self.addCleanup(card.deleteLater)
        return card

    def test_percentages_round_half_up_as_akari(self):
        section = self.card()
        samples = [self.samples()[0] for _ in range(8)]
        for i, s in enumerate(samples):
            s['sample']['objectives']['gotFirstDragon'] = i == 0
        section.setSamples(samples, 64, {64: 'Lee Sin'}, 'Player')
        self.assertIn("First dragon  1/8 · 13%", section.toolTip())

    def test_current_champion_first_then_all(self):
        section = self.card()
        samples = self.samples()
        section.setSamples(samples, 64, {64: "Lee Sin"}, 'Player')
        self.assertEqual(section.lines, ["Jungle routes", "Lee Sin · 2 games",
                                         "1:00  Red buff  2/2", "3:00  Middle  2/2"])
        self.assertIn("Top side 0% · Middle 75% · Bot side 25%", section.toolTip())
        self.assertIn("Level 3 0/2 · 3:00–4:00 0/2", section.toolTip())
        self.assertIn("First dragon  —", section.toolTip())
        section.setSamples(samples, 99, {99: "Ekko"}, 'Player')
        self.assertEqual(section.lines[1], "All champions · 3 games")
        self.assertEqual(section.history.camps, {'red': 2, 'invade:red': 1})

    def test_no_timeline(self):
        section = self.card()
        section.setSamples([], 64, {}, 'Player')
        self.assertFalse(section.isEnabled())
        self.assertEqual(section.lines[-1], "No timeline of a recent jungle game")
        section.click()
        self.assertIsNone(section.dialog)


def summoner(summonerId, puuid, isJungler, jungleGames):
    """
    the fields a game info column reads (see parseSummonerGameInfo); no game rows, the past
    jungle games come from the patched ``jungleGames``
    """
    return {"name": "P", "tagLine": "T", "icon": "", "championId": 64, "level": 30,
            "rankInfo": {"solo": {}, "flex": {}}, "gamesInfo": [], "jungleGames": jungleGames,
            "xpSinceLastLevel": 0, "xpUntilNextLevel": 1, "puuid": puuid,
            "summonerId": summonerId, "kda": [0, 0, 0], "wins": 0, "losses": 0, "remakes": 0,
            "totalGames": 0, "cellId": 0, "selectedPosition": None, "isJungler": isJungler,
            "fateFlag": None, "relationTo": 0, "isPublic": True, "recentlyChampionName": "",
            "mastery": {}}


class GameInfoJungleTest(unittest.TestCase):
    """the page: loads in the background, follows who jungles, drops loads from before a clear"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from app.lol import jungle
        from app.view import game_info_interface
        self.calls = []
        sample = jungle.jungleSample(timeline(2, 7760, 4010)['frames'], 2, 100)

        self.gates = {}   # first game id -> asyncio.Event the load waits for

        async def load(games):
            ids = [game['gameId'] for game in games]
            self.calls.append(ids)
            gate = self.gates.get(ids[0]) if ids else None
            if gate is not None:
                await gate.wait()
            return [{'championId': 64, 'sample': sample, 'ids': ids}]

        manager = mock.Mock(champs={64: "Lee Sin"})
        self.current = None

        def pick(gamesInfo):
            return self.current.info['jungleGames']

        page = game_info_interface.GameInfoInterface
        fill = page._GameInfoInterface__fillJungle

        def fillWith(page, column):
            self.current = column
            return fill(page, column)

        patches = [mock.patch.object(game_info_interface, 'loadJungleSamples', load),
                   mock.patch.object(game_info_interface, 'jungleGames', pick),
                   mock.patch.object(page, '_GameInfoInterface__fillJungle', fillWith),
                   mock.patch.object(connector, 'manager', manager, create=True)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.page = game_info_interface.GameInfoInterface()
        self.addCleanup(self.page.deleteLater)

    def team(self, *summoners):
        return {'summoners': list(summoners), 'champions': {s['summonerId']: 64 for s in summoners},
                'order': [s['summonerId'] for s in summoners]}

    @staticmethod
    def shown(view, summonerId):
        column = view.items[summonerId]
        return not column.jungleSection.isHidden() and column.jungleSamples is not None

    def runAsync(self, coroutine):
        asyncio.run(coroutine)

    @staticmethod
    def samplesOf(view, summonerId):
        return view.items[summonerId].jungleSamples[0]['ids']

    async def settle(self):
        for _ in range(5):
            await asyncio.sleep(0)

    def test_anonymized_roster_closes_report_and_disallows_late_player_column(self):
        async def main():
            v = self.page.enemyView
            seen = {'summonerId': 1, 'puuid': 'a', 'assignedPosition': 'jungle'}
            hidden = {'summonerId': 0, 'puuid': '', 'nameVisibilityType': 'HIDDEN', 'spellIds': [4, 11]}
            self.page.updateJunglers(v, [seen])
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await self.settle()
            card = v.items[1].jungleSection
            card.click()
            self.assertIsNotNone(card.dialog)
            self.page.updateJunglers(v, [hidden])
            self.assertTrue(card.isHidden())
            self.assertIsNone(card.dialog)
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(11)])))
            await self.settle()
            self.assertFalse(self.shown(v, 1))
            self.assertEqual(self.calls, [[10]])
            self.page.updateJunglers(v, [seen])
            await self.settle()
            self.assertTrue(self.shown(v, 1))
            self.assertEqual(self.calls, [[10], [11]])
        self.runAsync(main())

    def test_leave_roster_while_timeline_loads_does_not_restore_card(self):
        async def main():
            self.gates[10] = asyncio.Event()
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await asyncio.sleep(0)
            self.page.updateJunglers(self.page.enemyView, [])
            self.gates[10].set()
            await self.settle()
            card = self.page.enemyView.items[1].jungleSection
            self.assertTrue(card.isHidden())
            self.assertIsNone(card.history)
        self.runAsync(main())

    def test_a_load_from_before_clear_is_dropped(self):
        async def main():
            self.gates[10] = asyncio.Event()
            self.page.updateAllySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await asyncio.sleep(0)
            self.page.clear()
            # the same player now on the enemy side: a new load, shown there
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await asyncio.sleep(0)
            self.gates[10].set()
            await self.settle()
            self.assertEqual(self.calls, [[10], [10]])
            self.assertTrue(self.shown(self.page.enemyView, 1))
            self.assertEqual(self.page.allyView.items, {})

        self.runAsync(main())

    def test_smite_picked_then_dropped(self):
        async def main():
            self.page.updateAllySummoners(self.team(summoner(1, 'a', False, [pastGame(10)])))
            await asyncio.sleep(0)
            self.assertEqual(self.calls, [])
            self.assertFalse(self.shown(self.page.allyView, 1))

            self.page.updateJunglers(self.page.allyView, [{'summonerId': 1, 'spell1Id': 11, 'spell2Id': 4}])
            await asyncio.sleep(0)
            self.assertEqual(self.calls, [[10]])
            self.assertTrue(self.shown(self.page.allyView, 1))

            self.page.updateJunglers(self.page.allyView, [{'summonerId': 1, 'spell1Id': 4, 'spell2Id': 14}])
            self.assertFalse(self.shown(self.page.allyView, 1))

            # picked again: the samples are kept, no second request
            self.page.updateJunglers(self.page.allyView, [{'summonerId': 1, 'assignedPosition': 'jungle'}])
            await asyncio.sleep(0)
            self.assertEqual(self.calls, [[10]])
            self.assertTrue(self.shown(self.page.allyView, 1))

        self.runAsync(main())

    def test_new_games_are_read_again_without_a_clear(self):
        async def main():
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await asyncio.sleep(0)
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await asyncio.sleep(0)
            self.assertEqual(self.calls, [[10]])   # the same games: one load
            self.page.updateEnemySummoners(
                self.team(summoner(1, 'a', True, [pastGame(11), pastGame(10)])))
            await asyncio.sleep(0)
            self.assertEqual(self.calls, [[10], [11, 10]])

        self.runAsync(main())

    def test_clear_before_the_load_starts(self):
        async def main():
            self.page.updateAllySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            self.page.clear()          # the load has not run a step yet
            await self.settle()
            self.assertEqual(self.calls, [])
            self.assertEqual(self.page._jungleSamples, {})

        self.runAsync(main())

    def test_an_older_history_does_not_replace_a_newer_one(self):
        async def main():
            self.gates[10] = asyncio.Event()
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await asyncio.sleep(0)
            self.page.updateEnemySummoners(
                self.team(summoner(1, 'a', True, [pastGame(11), pastGame(10)])))
            await self.settle()
            self.assertEqual(self.samplesOf(self.page.enemyView, 1), [11, 10])
            self.gates[10].set()       # the older history ends last
            await self.settle()
            self.assertEqual(self.samplesOf(self.page.enemyView, 1), [11, 10])

        self.runAsync(main())

    def test_card_reuses_one_report_closes_on_role_and_player_changes(self):
        async def main():
            info = summoner(1, 'a', True, [pastGame(10)])
            self.page.setJungleSide('red')
            self.page.updateEnemySummoners(self.team(info))
            await self.settle()
            column = self.page.enemyView.items[1]
            card = column.jungleSection
            self.assertTrue(card.preferredSide)
            card.click()
            self.assertIsNotNone(card.dialog)
            dialog = card.dialog
            dialog.tabs[1].click()
            self.page.updateEnemySummoners(self.team(info))
            self.page.updateJunglers(self.page.enemyView, [{'puuid': 'a', 'spellIds': [11, 4]}])
            self.assertIs(card.dialog, dialog)
            self.assertEqual(dialog.tab, dialog.SINGLE)
            column.updateChampion(99, "")
            self.assertIsNone(card.dialog)
            self.assertEqual(self.calls, [[10]])
            card.click()
            self.page.updateJunglers(self.page.enemyView, [{'puuid': 'a', 'spellIds': [4, 14]}])
            self.assertIsNone(card.dialog)
            self.assertTrue(card.isHidden())
            self.page.updateJunglers(self.page.enemyView, [{'puuid': 'a', 'spellIds': [11, 4]}])
            card.click()
            self.page.updateEnemySummoners(self.team(summoner(1, 'b', False, [])))
            self.assertIsNone(card.dialog)
            self.assertFalse(self.shown(self.page.enemyView, 1))
        self.runAsync(main())

    def test_anonymous_or_private_other_player_does_not_request_jungle_history(self):
        async def main():
            other = dict(summoner(1, 'a', True, [pastGame(10)]), isPublic=False)
            self.page.updateEnemySummoners(self.team(other))
            await self.settle()
            self.assertEqual(self.calls, [])
            self.assertFalse(self.shown(self.page.enemyView, 1))
            self.page.updateJunglers(self.page.enemyView,
                                     [{'puuid': 'b', 'nameVisibilityType': 'HIDDEN', 'spellIds': [4, 11]}])
            self.page.updateEnemySummoners(self.team(summoner(2, 'b', True, [pastGame(11)])))
            await self.settle()
            self.assertEqual(self.calls, [])
            mine = dict(summoner(3, 'c', True, [pastGame(13)]), isPublic=False, isSelf=True)
            self.page.updateAllySummoners(self.team(mine))
            await self.settle()
            self.assertEqual(self.calls, [[13]])
        self.runAsync(main())

    def test_only_failed_timelines_get_one_new_attempt_at_game_start(self):
        async def main():
            view = self.page.allyView
            member = {'summonerId': 1, 'puuid': 'a', 'spellIds': [11, 4]}
            other = {'summonerId': 2, 'puuid': 'b', 'spellIds': [11, 4]}
            with mock.patch('app.view.game_info_interface.loadJungleSamples', new=mock.AsyncMock(return_value=[])):
                self.page.updateAllySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
                await self.settle()
            self.assertFalse(view.items[1].jungleSection.isEnabled())
            self.page.updateAllySummoners(self.team(summoner(1, 'a', True, [pastGame(10)]),
                                                    summoner(2, 'b', True, [pastGame(11)])))
            await self.settle()
            self.page.updateJunglers(view, [member, other])
            await self.settle()
            self.assertEqual(self.calls, [[11]])
            self.page.resetPlayerTags([member, other], [])
            self.page.resetJungleRoles()
            self.page.updateJunglers(view, [member, other])
            await self.settle()
            self.assertEqual(self.calls, [[11], [10]])
            self.assertTrue(view.items[1].jungleSection.isEnabled())
        self.runAsync(main())

    def test_disconnect_drops_open_dialog_and_history_even_if_preserving_the_roster(self):
        async def main():
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await self.settle()
            column = self.page.enemyView.items[1]
            card = column.jungleSection
            card.click()
            self.assertIsNotNone(card.dialog)
            self.page.cancelJungleLoads()
            self.assertIsNone(card.dialog)
            self.assertTrue(card.isHidden())
            self.assertIsNone(column.jungleSamples)
            self.assertFalse(self.page._jungleSamples)
        self.runAsync(main())

    def test_existing_game_side_info_used_without_another_history_request(self):
        async def main():
            self.page.updateAllySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            self.page.updateEnemySummoners(self.team(summoner(2, 'b', True, [pastGame(11)])))
            await self.settle()
            ally = self.page.allyView.items[1].jungleSection
            enemy = self.page.enemyView.items[2].jungleSection
            self.page._syncJungleSide({'localKnown': False, 'team': 'ORDER'})
            self.assertIsNone(ally.preferredSide)
            self.page._syncJungleSide({'localKnown': True, 'team': 'CHAOS'})
            self.assertFalse(ally.preferredSide)
            self.assertTrue(enemy.preferredSide)
            self.page._syncJungleSide(None)
            self.assertFalse(ally.preferredSide)
            self.assertEqual(self.calls, [[10], [11]])
        self.runAsync(main())

    def test_a_role_change_touches_only_its_own_side(self):
        async def main():
            self.page.updateAllySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await self.settle()
            self.page.updateJunglers(self.page.allyView, [{'puuid': 'a', 'spellIds': [4, 14]}])
            self.assertFalse(self.shown(self.page.allyView, 1))
            self.assertTrue(self.shown(self.page.enemyView, 1))

        self.runAsync(main())

    def test_a_role_from_before_the_column_is_kept(self):
        async def main():
            # the enemy drops Smite while their history is still loading: no column yet
            self.page.updateJunglers(self.page.enemyView, [{'puuid': 'a', 'spellIds': [4, 14]}])
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await self.settle()
            self.assertEqual(self.calls, [])
            self.assertFalse(self.shown(self.page.enemyView, 1))
            self.assertFalse(self.page.enemyView.items[1].info['isJungler'])

            # a later session with Smite again
            self.page.updateJunglers(self.page.enemyView, [{'puuid': 'a', 'spellIds': [11, 4]}])
            await self.settle()
            self.assertEqual(self.calls, [[10]])
            self.assertTrue(self.shown(self.page.enemyView, 1))

        self.runAsync(main())

    def test_the_newest_role_wins_whichever_id_it_came_by(self):
        async def main():
            self.page.updateJunglers(self.page.enemyView,
                                     [{'summonerId': 1, 'puuid': 'a', 'spellIds': [11, 4]}])
            self.page.updateJunglers(self.page.enemyView, [{'puuid': 'a', 'spellIds': [4, 14]}])
            self.page.updateEnemySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await self.settle()
            self.assertEqual(self.calls, [])
            self.assertFalse(self.shown(self.page.enemyView, 1))

        self.runAsync(main())

    def test_roles_of_the_last_game_are_dropped(self):
        async def main():
            self.page.updateJunglers(self.page.allyView, [{'puuid': 'a', 'spellIds': [11, 4]}])
            self.page.resetJungleRoles()   # a new champ select
            self.page.updateAllySummoners(self.team(summoner(1, 'a', False, [pastGame(10)])))
            await self.settle()
            self.assertEqual(self.calls, [])

        self.runAsync(main())

    def test_a_disconnect_cancels_and_game_start_loads_again(self):
        async def main():
            self.gates[10] = asyncio.Event()
            self.page.updateAllySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await asyncio.sleep(0)
            self.page.cancelJungleLoads()
            self.gates[10].set()
            await self.settle()
            self.assertFalse(self.shown(self.page.allyView, 1))

            # game start: the kept ally still jungles, so the section is loaded again
            self.page.updateJunglers(self.page.allyView,
                                     [{'summonerId': 1, 'selectedPosition': 'JUNGLE'}])
            await self.settle()
            self.assertEqual(self.calls, [[10], [10]])
            self.assertTrue(self.shown(self.page.allyView, 1))

        self.runAsync(main())


if __name__ == '__main__':
    unittest.main()
