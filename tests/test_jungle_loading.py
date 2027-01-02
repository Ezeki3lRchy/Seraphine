"""Game Information jungle roles, loading, compact card and dialog lifetime."""
import asyncio
import unittest
from types import MethodType, SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from app.lol import tools
from app.lol.connector import connector
from app.lol.exceptions import RetryMaximumAttempts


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
        # a hidden slot that was tied to its player counts, a player without a slot has no role
        self.assertTrue(tools.isCurrentJungler({'assignedPosition': 'jungle', 'revealed': True}))
        self.assertFalse(tools.isCurrentJungler({'assignedPosition': '', 'revealed': True, 'synthesized': True}))

    def test_session_spells_by_puuid(self):
        gameData = {'playerChampionSelections': [
            {'puuid': 'a', 'spell1Id': 4, 'spell2Id': 11, 'championId': 64},
            {'puuid': '', 'spell1Id': 11, 'spell2Id': 4}]}
        team = [{'puuid': 'a', 'championId': 0}, {'puuid': 'b'}]
        merged = tools.withSessionSpells(gameData, team)
        self.assertEqual(merged, [{'puuid': 'a', 'championId': 64, 'spellIds': [4, 11]},
                                  {'puuid': 'b', 'spellIds': None}])
        self.assertNotIn('spellIds', team[0])  # copies, the session is not changed
        self.assertTrue(tools.isCurrentJungler(merged[0]))
        self.assertFalse(tools.isCurrentJungler(merged[1]))
        # the team entry's own champion counts first
        self.assertEqual(tools.withSessionSpells(gameData, [{'puuid': 'a', 'championId': 5}])[0]['championId'], 5)

    def test_after_a_role_swap_smite_tells_who_jungles(self):
        team = [{'selectedPosition': 'TOP', 'spellIds': [4, 11]}, {'selectedPosition': 'JUNGLE', 'spellIds': [4, 12]},
                {'selectedPosition': 'MIDDLE', 'spellIds': [4, 14]}]
        self.assertEqual(tools.currentJunglers(team), [True, False, False])
        # nobody with Smite, or spells that are not known: the position is all there is
        team[0]['spellIds'] = None
        self.assertEqual(tools.currentJunglers(team), [False, True, False])
        # champion select: the spells can still change, so both count
        self.assertEqual(tools.currentJunglers([{'assignedPosition': 'jungle', 'spell1Id': 4, 'spell2Id': 14},
                                                {'assignedPosition': 'top', 'spell1Id': 11, 'spell2Id': 4}]), [True, True])
        hidden = {'nameVisibilityType': 'HIDDEN', 'spellIds': [4, 11]}
        self.assertEqual(tools.currentJunglers([hidden]), [False])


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
                   mock.patch.object(connector, 'getGameTimelineViaSgpQuietly', sgp),
                   mock.patch.object(connector, 'probeReady', mock.AsyncMock(return_value=False))]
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

    @mock.patch.object(connector, 'isInTencent', lambda: True)
    def test_each_timeline_from_its_own_source(self):
        games = [pastGame(1), pastGame(2, championId=5),
                 pastGame(5, source='sgp', participantId=7, teamId=200),
                 pastGame(6)]                                # timeline fails: left out
        samples = asyncio.run(tools.loadJungleSamples(games, 'me'))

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

        with mock.patch.object(connector, 'getGameTimelineQuietly', lcu), \
                mock.patch.object(connector, 'probeReady', mock.AsyncMock(return_value=False)):
            return asyncio.run(tools.loadJungleSamples(
                [pastGame(1), pastGame(2), pastGame(3, championId=5)], 'me'))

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
        self.assertEqual(section.lines[1], "No Ekko · others: 3 games")
        section.setSamples(samples, 0, {99: "Ekko"}, 'Player')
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
        self.partial = set()    # first game ids whose load shows its first game before it waits
        self.puuids = []

        async def load(games, puuid, onPartial, championId):
            ids = [game['gameId'] for game in games]
            self.calls.append(ids)
            self.puuids.append(puuid)
            self.champions.append(championId)
            if ids and ids[0] in self.partial:
                onPartial([{'gameId': ids[0], 'championId': games[0]['championId'], 'sample': sample}])
            gate = self.gates.get(ids[0]) if ids else None
            if gate is not None:
                await gate.wait()
            return [{'gameId': game['gameId'], 'championId': game['championId'], 'sample': sample} for game in games]

        self.champions = []     # the champion each load was told to begin with
        self.older = mock.AsyncMock(return_value=[])
        manager = mock.Mock(champs={64: "Lee Sin", 5: "Xin Zhao", 254: "Vi"})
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
                   mock.patch.object(game_info_interface, 'olderJungleGames', self.older),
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
        return [row['gameId'] for row in view.items[summonerId].jungleSamples]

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

    @staticmethod
    def hiddenTeam(championId=0):
        return [{'cellId': i, 'assignedPosition': position, 'summonerId': 0, 'puuid': '',
                 'nameVisibilityType': 'HIDDEN', 'spell1Id': 4, 'spell2Id': 14,
                 'championId': championId if position == 'jungle' else 0, 'championPickIntent': 0}
                for i, position in enumerate(('top', 'jungle', 'middle', 'bottom'))] + [
                {'cellId': 4, 'assignedPosition': 'utility', 'summonerId': 5, 'puuid': 'e',
                 'nameVisibilityType': 'VISIBLE', 'spell1Id': 4, 'spell2Id': 14, 'championId': 0,
                 'championPickIntent': 0}]

    def showAllies(self, update, **info):
        """Players a and b both jungle, a on Lee Sin and b on Jarvan. Only the champion tells them apart."""
        games = {'a': [pastGame(i, 64) for i in range(8)], 'b': [pastGame(i, 59) for i in range(8)],
                 'c': [pastGame(i, 1, spells=(4, 14), participantId=3) for i in range(8)],
                 'd': [pastGame(i, 2, spells=(4, 14), participantId=4) for i in range(8)], 'e': []}
        allies = [dict(summoner(index, puuid, False, [pastGame(10 * index)]), championId=0)
                  for index, puuid in enumerate(games, 1)]
        update(self.team(*allies) | info)
        for ally in allies:     # the columns are built without game rows
            ally['gamesInfo'] = games[ally['puuid']]

    def test_locked_champion_shows_the_hidden_junglers_routes_in_champion_select(self):
        async def main():
            view = self.page.allyView
            self.showAllies(self.page.updateAllySummoners)
            self.page.updateJunglers(view, self.hiddenTeam())
            await self.settle()
            cards = {column.info['puuid']: column.jungleSection for column in view.items.values()}
            self.assertEqual([puuid for puuid, card in cards.items() if not card.isHidden()], ['a', 'b'])
            self.assertEqual(cards['a'].lines[0], "Possible jungler")

            self.page.updateJunglers(view, self.hiddenTeam(64))
            self.assertEqual([puuid for puuid, card in cards.items() if not card.isHidden()], ['a'])
            self.assertEqual(cards['a'].lines[:2], ["Likely jungler", "Lee Sin · 1 game"])
            self.assertIn("This is a guess", cards['a'].toolTip())
            self.assertEqual(self.calls, [[10], [20]])   # the lock itself asks for nothing more
            cards['a'].click()
            report = cards['a'].dialog

            # the game names the jungler: same card and same open report, no longer a guess
            roster = [dict(item, summonerId=i, puuid=puuid, nameVisibilityType='VISIBLE',
                           selectedPosition=item['assignedPosition'].upper())
                      for i, (item, puuid) in enumerate(zip(self.hiddenTeam(64), 'cabde', strict=True), 1)]
            self.page.resetPlayerTags(roster, [])
            self.page.resetJungleRoles()
            self.page.updateJunglers(view, roster)
            self.assertEqual(cards['a'].lines[:2], ["Jungle routes", "Lee Sin · 1 game"])
            self.assertNotIn("This is a guess", cards['a'].toolTip())
            self.assertIs(cards['a'].dialog, report)
            self.assertEqual(self.calls, [[10], [20]])
        self.runAsync(main())

    def test_the_first_games_show_while_the_rest_load(self):
        async def main():
            self.gates[10] = asyncio.Event()
            self.partial.add(10)
            self.page.updateAllySummoners(self.team(summoner(1, 'a', True, [pastGame(10), pastGame(11)])))
            await self.settle()
            card = self.page.allyView.items[1].jungleSection
            self.assertEqual(self.puuids, ['a'])
            self.assertEqual(self.samplesOf(self.page.allyView, 1), [10])
            self.assertTrue(card.isEnabled())
            self.gates[10].set()
            await self.settle()
            self.assertEqual(self.samplesOf(self.page.allyView, 1), [10, 11])
            self.assertEqual(self.calls, [[10, 11]])
        self.runAsync(main())

    def enemy(self, *pastGames, champion=64):
        """One enemy jungler in a running game, on this champion."""
        slot = {'summonerId': 1, 'puuid': 'a', 'selectedPosition': 'JUNGLE', 'spellIds': [4, 11], 'championId': champion}
        self.page.updateJunglers(self.page.enemyView, [slot])
        player = dict(summoner(1, 'a', True, list(pastGames)), championId=champion)
        self.page.updateEnemySummoners(self.team(player) | {'champions': {1: champion}})
        return self.page.enemyView.items[1]

    def test_older_games_are_searched_for_the_champion_the_enemy_plays(self):
        async def main():
            gate = asyncio.Event()

            async def older(puuid):
                await gate.wait()
                return [pastGame(i, 64) for i in (11, 30, 31, 32, 33, 34, 35)] + [pastGame(40, 254)]

            self.older.side_effect = older
            card = self.enemy(pastGame(10, 5), pastGame(11, 5)).jungleSection
            await self.settle()
            # no routes of another champion while the search runs, and one search for all updates
            self.assertEqual((card.lines[-1], self.calls), ("Loading routes…", []))
            self.page.updateJunglers(self.page.enemyView, self.page.enemyView.team)
            await self.settle()
            self.older.assert_awaited_once_with('a')
            gate.set()
            await self.settle()
            self.assertEqual(self.calls, [[10, 11, 30, 31, 32, 33, 34]])
            self.assertEqual(self.champions, [64])
            self.assertEqual(card.lines[1], "Lee Sin · 5 games")
            # another champion of the same player needs no second search, only its own games
            self.page.updateJunglers(self.page.enemyView, [dict(self.page.enemyView.team[0], championId=254)])
            await self.settle()
            self.assertEqual(self.calls[1:], [[40]])
            self.assertEqual(self.samplesOf(self.page.enemyView, 1), [10, 11, 40])
            self.page.updateJunglers(self.page.enemyView, [dict(self.page.enemyView.team[0], championId=64)])
            await self.settle()
            self.assertEqual(len(self.calls), 2)
            self.older.assert_awaited_once()
            self.page.cancelJungleLoads()
            self.assertEqual((self.page._olderGames, self.page._jungleRows), ({}, {}))
        self.runAsync(main())

    def test_the_games_of_a_champion_picked_before_stop_loading(self):
        async def main():
            self.older.return_value = [pastGame(30, 64), pastGame(40, 254)]
            self.gates[30] = asyncio.Event()
            self.enemy(pastGame(10, 5), champion=5)
            await self.settle()
            view = self.page.enemyView
            self.page.updateJunglers(view, [dict(view.team[0], championId=64)])
            await self.settle()
            (before,), slot = self.page._jungleTasks.values(), view.team[0]
            self.page.updateJunglers(view, [dict(slot, championId=254)])
            await self.settle()
            self.assertTrue(before.cancelled())
            self.assertFalse(self.page._jungleTasks)
            self.assertEqual(self.calls, [[10], [30], [40]])
            self.assertEqual(self.samplesOf(view, 1), [10, 40])
        self.runAsync(main())

    def test_other_champions_show_by_name_when_the_search_finds_nothing(self):
        async def main():
            for answer in ({'return_value': [pastGame(40, 254)]}, {'side_effect': KeyError('participants')}):
                with self.subTest(answer=answer):
                    self.page.clear()
                    self.calls.clear()
                    self.older.configure_mock(**answer)
                    card = self.enemy(pastGame(10, 5)).jungleSection
                    await self.settle()
                    self.assertEqual(self.calls, [[10]])
                    self.assertEqual(card.lines[1], "No Lee Sin · others: 1 game")
        self.runAsync(main())

    def test_a_listed_game_on_the_champion_needs_no_search(self):
        async def main():
            self.enemy(pastGame(10, 5), pastGame(11, 64))
            await self.settle()
            self.assertEqual(self.calls, [[10, 11]])
            # an unknown champion has nothing to search for
            self.page.clear()
            self.enemy(pastGame(10, 5), champion=0)
            await self.settle()
            self.older.assert_not_awaited()
        self.runAsync(main())

    def test_a_search_ends_with_its_page_and_an_open_report_outlives_the_game_start(self):
        async def main():
            gate = asyncio.Event()

            async def waiting(puuid):
                await gate.wait()

            self.older.side_effect = waiting
            self.enemy(pastGame(10, 5))
            await self.settle()
            task = self.page._olderTasks['a']
            self.page.clear()
            await self.settle()
            self.assertTrue(task.cancelled())
            self.assertEqual((self.page._olderTasks, self.page._olderGames, self.calls), ({}, {}, []))

            self.older.side_effect = None
            self.older.reset_mock()
            column = self.enemy(pastGame(10, 5))
            slot, card = self.page.enemyView.team[0], column.jungleSection
            await self.settle()
            card.click()
            report = card.dialog
            self.page.resetPlayerTags([], [slot])
            self.page.resetJungleRoles()
            self.page.updateJunglers(self.page.enemyView, [slot])
            await self.settle()
            self.assertIs(card.dialog, report)
            self.assertIsNotNone(report)
            self.older.assert_awaited_once()
            # a player who left takes the search along
            self.page.resetPlayerTags([], [])
            self.page.resetJungleRoles()
            self.assertEqual((self.page._olderGames, self.page._jungleRows), ({}, {}))
        self.runAsync(main())

    @staticmethod
    def told(*rows, gameTime=1):
        return {'gameTime': gameTime, 'allyPlayers': [], 'enemyPlayers': [
            {'name': name, 'championName': champion} for name, champion in rows]}

    def test_the_running_game_corrects_a_champion_of_the_client(self):
        async def main():
            icon = mock.AsyncMock(side_effect=[RetryMaximumAttempts(), ''])
            with (mock.patch.object(connector, 'getChampionIcon', icon),
                  mock.patch('app.view.game_info_interface.logger.warning') as warning):
                column = self.enemy(pastGame(10, 5), pastGame(11, 64), champion=5)
                await self.settle()
                self.assertEqual(column.jungleSection.lines[1], "Xin Zhao · 1 game")
                # two players of that name, a name nobody has, a champion that is not known,
                # and a later time, when a champion can have taken another's form
                for update in (self.told(('P', 'Lee Sin'), ('P', 'Vi')), self.told(('Q', 'Lee Sin')),
                               self.told(('P', '?')), self.told(('P', 'Lee Sin'), gameTime=900), None):
                    self.page._syncChampions(update)
                self.assertEqual(self.page.enemyView.team[0]['championId'], 5)

                for champion in (5, 64):    # an icon that fails is asked for again
                    self.page._syncChampions(self.told(('P', 'Lee Sin'), ('Q', 'Vi')))
                    await self.settle()
                    self.assertEqual(column.header.championId, champion)
                self.assertIn("RetryMaximumAttempts", str(warning.mock_calls))
                self.assertEqual(column.jungleSection.lines[1], "Lee Sin · 1 game")
                self.assertFalse(self.page._championTasks)
                self.assertEqual(self.calls, [[10, 11]])    # the same games, nothing is loaded again
        self.runAsync(main())

    def test_a_right_champion_stays_as_it_is(self):
        async def main():
            self.enemy(pastGame(10, 64))
            team = self.page.enemyView.team
            self.page._syncChampions(self.told(('P', 'lee sin')))
            self.assertIs(self.page.enemyView.team, team)
            self.assertFalse(self.page._championTasks)
        self.runAsync(main())

    def test_a_new_champion_select_starts_without_the_last_guess(self):
        async def main():
            view = self.page.allyView
            self.showAllies(self.page.updateAllySummoners)
            self.page.updateJunglers(view, self.hiddenTeam(64))
            await self.settle()
            self.assertTrue(self.shown(view, 1))
            # the next champion select: nobody of the last one is in it, its session is not here yet
            self.page.resetPlayerTags([], [])
            self.page.resetJungleRoles()
            self.assertFalse(self.shown(view, 1))
            self.assertEqual(view.items[1].jungleChampionId, 0)
            self.assertIsNone(view.team)
            self.page.updateJunglers(view, self.hiddenTeam(64))     # the old columns are still there
            self.assertFalse(self.shown(view, 1))
            self.page.resetJungleRoles()
            self.showAllies(self.page.updateAllySummoners)          # the players come first this time
            await self.settle()
            self.assertEqual([i for i in view.items if self.shown(view, i)], [])
        self.runAsync(main())

    def test_a_player_who_left_takes_no_part_in_the_guess(self):
        async def main():
            view = self.page.allyView
            self.showAllies(self.page.updateAllySummoners)
            self.page.resetPlayerTags([{'summonerId': i, 'puuid': puuid} for i, puuid in enumerate('bcde', 2)], [])
            self.page.updateJunglers(view, self.hiddenTeam())
            await self.settle()
            self.assertEqual([i for i in view.items if self.shown(view, i)], [2])
        self.runAsync(main())

    def test_a_private_best_guess_leaves_no_card_on_a_weaker_one(self):
        async def main():
            view = self.page.allyView
            self.showAllies(self.page.updateAllySummoners)
            self.page.updateJunglers(view, self.hiddenTeam())
            await self.settle()
            self.assertTrue(self.shown(view, 1) and self.shown(view, 2))
            view.items[1].info['isPublic'] = False
            view.items[1].info['gamesInfo'] += [pastGame(9, 64)] * 2     # a little more likely than b
            self.page.updateJunglers(view, self.hiddenTeam())
            self.assertFalse(self.shown(view, 1) or self.shown(view, 2))
        self.runAsync(main())

    def test_a_pick_made_while_the_columns_load_is_shown(self):
        from app.view.main_window import MainWindow

        async def main():
            page, view = self.page, self.page.allyView
            team = self.hiddenTeam(64)
            for i, slot in enumerate(team[:4]):
                slot['obfuscatedPuuid'] = f'code {i}'
            team[0]['championId'] = 59
            window = SimpleNamespace(gameInfoInterface=page, _allySlots=team, _allyIconTasks=set(),
                                     _allyPairs={f'code {i}': puuid for i, puuid in enumerate('bacd')},
                                     _allyGameInfoCache={puuid: {'summonerId': i} for i, puuid in enumerate('abcde', 1)})
            for name in ('namedAllies', 'drawAllyChampions', 'showAllies'):
                name = '_MainWindow__' + name
                setattr(window, name, MethodType(getattr(MainWindow, name), window))
            # everybody was still on champion 1 when this load began
            info = self.team(*[dict(summoner(i, puuid, False, [pastGame(10 * i)]), championId=1)
                               for i, puuid in enumerate('abcde', 1)])
            info['champions'] = dict.fromkeys(info['champions'], 1)
            window._MainWindow__showAllies(info)
            await self.settle()
            self.assertFalse(window._allyIconTasks)
            self.assertEqual([view.items[i].header.championId for i in (1, 2, 3)], [64, 59, 1])
            # the slot names the jungler: the card is no guess
            self.assertEqual([i for i in view.items if self.shown(view, i)], [1])
            self.assertEqual(view.items[1].jungleSection.lines[0], "Jungle routes")

            # a newer session arrives during the download of an icon: its pick is the one that stays
            gate = asyncio.Event()

            async def icon(championId):
                await gate.wait()
                return ''

            with mock.patch.object(connector, 'getChampionIcon', icon):
                older, newer = (self.hiddenTeam(championId)[1] | {'obfuscatedPuuid': 'code 1'} for championId in (5, 59))
                window._allySlots = [older]
                page.updateJunglers(view, window._MainWindow__namedAllies())
                draw = asyncio.ensure_future(page.updateAllyIcon(window._MainWindow__namedAllies()))
                await asyncio.sleep(0)
                window._allySlots = [newer]
                page.updateJunglers(view, window._MainWindow__namedAllies())
                gate.set()
                await draw
            self.assertEqual(view.items[1].header.championId, 59)
        with mock.patch.object(connector, 'getChampionIcon', mock.AsyncMock(return_value='')):
            self.runAsync(main())

    def test_an_open_report_survives_a_guess_that_moves(self):
        async def main():
            view = self.page.allyView
            self.showAllies(self.page.updateAllySummoners)
            self.page.updateJunglers(view, self.hiddenTeam(64))
            await self.settle()
            card = view.items[1].jungleSection
            card.click()
            report = card.dialog
            self.page.updateJunglers(view, self.hiddenTeam(59))
            await self.settle()
            self.assertIs(card.dialog, report)
            self.assertTrue(self.shown(view, 2))
            report.close()
            self.page.updateJunglers(view, self.hiddenTeam(59))
            self.assertFalse(self.shown(view, 1))
        self.runAsync(main())

    def test_a_guessed_card_follows_the_champion_of_its_slot(self):
        async def main():
            view = self.page.allyView
            self.showAllies(self.page.updateAllySummoners)
            view.items[1].header.championId = 59
            self.page.updateJunglers(view, self.hiddenTeam(64))
            await self.settle()
            self.assertEqual(view.items[1].jungleSection.championId, 64)
        self.runAsync(main())

    def test_a_wrong_guess_gives_way_to_the_real_jungler(self):
        async def main():
            view = self.page.allyView
            self.showAllies(self.page.updateAllySummoners)
            self.page.updateJunglers(view, self.hiddenTeam(64))
            await self.settle()
            self.assertTrue(self.shown(view, 1))
            roster = [{'summonerId': i, 'puuid': puuid, 'selectedPosition': 'JUNGLE' if puuid == 'c' else 'TOP'}
                      for i, puuid in enumerate('abcde', 1)]
            self.page.resetPlayerTags(roster, [])
            self.page.resetJungleRoles()
            self.page.updateJunglers(view, roster)
            await self.settle()
            self.assertFalse(self.shown(view, 1))
            self.assertTrue(self.shown(view, 3))
            self.assertEqual(view.items[3].jungleSection.lines[0], "Jungle routes")
        self.runAsync(main())

    def test_no_guess_in_a_lobby_or_on_the_enemy_side(self):
        async def main():
            self.showAllies(self.page.updateAllySummoners, isLobby=True)
            self.page.updateJunglers(self.page.allyView, self.hiddenTeam(64))
            self.showAllies(self.page.updateEnemySummoners)
            self.page.updateJunglers(self.page.enemyView, self.hiddenTeam(64))
            await self.settle()
            self.assertEqual(self.calls, [])
        self.runAsync(main())

    def test_more_games_do_not_close_or_change_an_open_report(self):
        async def main():
            self.page.updateAllySummoners(self.team(summoner(1, 'a', True, [pastGame(10)])))
            await self.settle()
            column = self.page.allyView.items[1]
            card = column.jungleSection
            first = column.jungleSamples
            card.click()
            report = card.dialog
            more = first + [dict(first[0], gameId=11)]
            column.setJungleSamples(more)
            self.assertIs(card.dialog, report)
            self.assertIs(card.samples, first)
            report.close()
            self.assertIs(card.samples, more)
            self.assertEqual(card.lines[1], "Lee Sin · 2 games")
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
            self.assertEqual(self.calls, [[10], [11]])
            await self.settle()
            self.assertEqual(self.samplesOf(self.page.enemyView, 1), [11, 10])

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
