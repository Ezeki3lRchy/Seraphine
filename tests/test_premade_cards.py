"""Offscreen game info cards using the real score loader and saved note editor."""
import asyncio
import os
import tempfile
from contextlib import contextmanager
from unittest import mock

from PySide6.QtWidgets import QApplication

from app.common.signals import signalBus
from app.lol import connector as connector_module
from app.lol import opscore, saved_players, tools
from app.view.game_info_interface import GameInfoInterface
from app.view.saved_players_interface import SavedPlayersInterface
from tests.test_career_details import ICON, NetworkTestCase, Response, fullGame, settle
from tests.test_saved_players_page import destroy


def player(number, games=None):
    return {'puuid': f'p{number}', 'summonerId': number, 'name': f'Player {number}',
            'tagLine': 'NA1', 'level': 30, 'icon': ICON, 'championId': 0,
            'xpSinceLastLevel': 0, 'xpUntilNextLevel': 100,
            'rankInfo': {'solo': {}, 'flex': {}}, 'gamesInfo': games or [],
            'kda': [1, 1, 1], 'wins': 0, 'losses': 0, 'remakes': 0, 'totalGames': 0}


def team(*players):
    ids = [p['summonerId'] for p in players]
    return {'summoners': list(players), 'order': ids, 'champions': dict.fromkeys(ids, 0)}


@contextmanager
def httpClient():
    """Use real connector methods instead of NetworkTestCase's game fetchers."""
    client = connector_module.LolClientConnector()
    client.semaphore = asyncio.Semaphore(1)
    client.lcuSess = mock.Mock()
    client.matchSgpHost = 'https://local.invalid'
    client.platformId = 'NA1'
    client.matchSgpToken = 'test'
    client.matchSgpSess = mock.Mock()
    with (mock.patch.object(connector_module, 'connector', client),
          mock.patch.object(tools, 'connector', client),
          mock.patch.object(opscore, 'connector', client)):
        yield client


class PremadeCardsTest(NetworkTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.multiple(saved_players, storePath=os.path.join(folder, 'players.json'),
                                              _data=None, _dataPath=None))
        self.page = GameInfoInterface()
        self.addCleanup(destroy, self.page)

    def test_lcu_details_refresh_visible_cards_and_team_letters(self):
        games = self.parsed(5)

        async def run():
            self.page.updateAllySummoners(team(player(6, games), player(7)))
            allies = self.page.allyView.items
            self.assertIsNone(allies[6].header.premadeTeam)
            await settle()
            self.assertEqual(client.lcuSess.get.await_count, 5)
            self.assertEqual([c.header.premadeTeam for c in allies.values()], ['A', 'A'])
            self.page.updateEnemySummoners(team(player(8), player(11)))
            # Player 8 is now in a confirmed enemy party. Their history with
            # players 6 and 7 must not suppress the independent allied duo.
            self.page.resetPlayerTags([player(6), player(7)],
                                      [dict(player(i), teamParticipantId=42) for i in (8, 11)])
            self.assertEqual([c.header.premadeTeam for c in allies.values()], ['B', 'B'])
            self.assertEqual([c.header.premadeTeam for c in self.page.enemyView.items.values()], ['A', 'A'])
            self.page.clearEnemy()
            self.assertEqual(allies[6].header.premadeTeam, 'A')

        with httpClient() as client:
            client.lcuSess.get = mock.AsyncMock(side_effect=lambda path, **kw:
                                                Response(200, fullGame(int(path.rsplit('/', 1)[1]))))
            asyncio.run(run())

    def test_progressive_enemy_and_ally_groups_and_reset(self):
        def history(start, ids):
            return [dict(g, gameId=start+i, scoreChecked=True, premadeTeams={200: ids})
                    for i, g in enumerate(self.parsed(5))]

        ally = player(1, history(10, ['p1', 'p2']))
        self.page.updateAllySummoners(team(ally))
        header = self.page.allyView.items[1].header
        self.assertIsNone(header.premadeTeam)
        self.page.updateAllySummoners(team(ally, player(2)))
        self.assertIs(self.page.allyView.items[1].header, header)
        self.page.updateEnemySummoners(team(player(3, history(20, ['p3', 'p4'])), player(4)))
        self.assertEqual(header.premadeTeam, 'A')
        self.assertEqual([c.header.premadeTeam for c in self.page.enemyView.items.values()], ['B', 'B'])
        header.resize(212, header.height())
        header.grab()
        self.assertIn('Premade team A', [text for _, text in header.tips])
        self.page.resetPlayerTags()
        self.assertIsNone(header.premadeTeam)
        self.page.updateAllySummoners(dict(team(ally, player(2)), isLobby=True))
        self.assertIsNone(header.premadeTeam)

    def test_lobby_and_champ_select_share_pending_detail_requests(self):
        async def run(queue, lobby, select):
            gate = asyncio.Event()
            paths, summaries = [], []

            async def get(path, **kwargs):
                paths.append(path)
                await gate.wait()
                return Response(200, fullGame(int(path.rsplit('/', 1)[1]), queue))

            async def summary(path, **kwargs):
                summaries.append(path)
                await gate.wait()
                return Response(200, {'json': {'participants': [
                    {'participantId': i, 'championId': i} for i in range(1, 11)]}})

            # Exercise the real connector cache, including one request waiting for a slot.
            with httpClient() as client:
                client.lcuSess.get = get
                client.matchSgpSess.get = summary
                self.page.updateAllySummoners(dict(team(player(6, lobby)), isLobby=True))
                await settle()
                self.page.updateAllySummoners(team(player(6, select)))
                await settle()
                gate.set()
                await settle()
            self.assertCountEqual(paths, [f"/lol-match-history/v1/games/{g['gameId']}" for g in lobby])
            self.assertCountEqual(summaries, [
                f"/match-history-query/v1/products/lol/NA1_{g['gameId']}/SUMMARY"
                for g in lobby if queue == 420])
            for games in (lobby, select):
                self.assertTrue(all(g['premadeTeams'] and 'scoreRank' in g for g in games))

        for queue in (430, 420):
            with self.subTest(queue=queue):
                asyncio.run(run(queue, self.parsed(2, queue), self.parsed(2, queue)))

    def test_summary_failure_is_shared_but_retryable_after_one_caller_cancels(self):
        async def run():
            gate = asyncio.Event()

            async def unavailable(path, **kwargs):
                await gate.wait()
                return Response(503, {})

            with httpClient() as client:
                get = client.matchSgpSess.get = mock.AsyncMock(side_effect=unavailable)
                tasks = [asyncio.create_task(opscore.getSummary(gameId)) for gameId in (7, '7', 7)]
                await settle()
                tasks[0].cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await tasks[0]
                gate.set()
                self.assertEqual(await asyncio.gather(*tasks[1:]), [None, None])
                self.assertEqual(get.await_count, 1)
                data = {'participants': [{'participantId': 1}]}
                get.side_effect = None
                get.return_value = Response(200, {'json': data})
                self.assertEqual(await opscore.getSummary(7), data)
                self.assertEqual(await opscore.getSummary('7'), data)
                self.assertEqual(get.await_count, 2)

        asyncio.run(run())

    def test_reconnect_does_not_share_or_cache_a_previous_summary(self):
        async def run():
            gate = asyncio.Event()

            async def delayed(path, **kwargs):
                await gate.wait()
                return Response(200, {'json': {'participants': [{'championId': 1}]}})

            with httpClient() as client:
                client.matchSgpSess.get = delayed
                old = asyncio.create_task(opscore.getSummary(7))
                await settle()
                client._LolClientConnector__reset()
                client.matchSgpHost, client.platformId, client.matchSgpToken = 'https://local.invalid', 'NA1', 'new'
                data = {'participants': [{'championId': 2}]}
                client.matchSgpSess = mock.Mock(get=mock.AsyncMock(return_value=Response(200, {'json': data})))
                fresh = asyncio.create_task(opscore.getSummary(7))
                await settle()
                gate.set()
                self.assertEqual(await fresh, data)
                self.assertIsNone(await old)
                self.assertEqual(await opscore.getSummary(7), data)
                client.matchSgpSess.get.assert_awaited_once()

        asyncio.run(run())

    def test_old_score_completion_cannot_mark_a_new_game(self):
        old = self.parsed(5)
        new = self.parsed(4)

        async def run():
            gate = self.net.gates[old[-1]['gameId']] = asyncio.Event()
            self.page.updateAllySummoners(team(player(6, old), player(7)))
            await settle()
            self.page.clear()
            self.page.updateAllySummoners(team(player(6, new), player(7)))
            await settle()
            self.assertTrue(all(g.get('premadeTeams') for g in new))
            gate.set()
            await settle()
            self.assertIsNone(self.page.allyView.items[6].header.premadeTeam)

        asyncio.run(run())

    def test_saved_note_tracks_edit_clear_and_removal_without_rebuilding_card(self):
        saved_players.add('p1', 'Player 1#NA1', None)
        saved_players.setNote('p1', 'duo')
        self.page.updateEnemySummoners(team(player(1), player(2)))
        header = self.page.enemyView.items[1].header
        self.assertEqual(header.savedNote, 'duo')
        self.assertEqual(self.page.enemyView.items[2].header.savedNote, '')
        editor = SavedPlayersInterface()
        self.addCleanup(destroy, editor)
        row = editor.rows()[0]
        for text in ('  plays mid  ', ' ', '<b>duo</b>'):
            row.noteButton.click()
            row.noteEdit.setText(text)
            row.commitNote()
            self.assertEqual(header.savedNote, text.strip())
        header.grab()
        self.assertTrue(any('&lt;b&gt;duo' in text for _, text in header.tips))
        row.removeButton.click()
        self.assertEqual(header.savedNote, '')
        self.assertIs(header, self.page.enemyView.items[1].header)

    def test_lobby_shows_and_refreshes_notes_without_premade_badges(self):
        saved_players.add('p1', 'Player 1#NA1', None)
        saved_players.setNote('p1', 'duo')
        games = [dict(g, scoreChecked=True, premadeTeams={100: ['p1', 'p2']}) for g in self.parsed(5)]
        info = team(player(1, games), player(2))
        self.page.updateAllySummoners(dict(info, isLobby=True))
        header = self.page.allyView.items[1].header
        self.assertEqual(header.savedNote, 'duo')
        self.assertIsNone(header.premadeTeam)
        saved_players.setNote('p1', 'plays mid')
        signalBus.savedPlayerNoteChanged.emit()
        self.assertEqual(header.savedNote, 'plays mid')
        self.assertIsNone(header.premadeTeam)
        self.page.updateAllySummoners(info)
        self.assertEqual(header.premadeTeam, 'A')
        self.assertEqual(header.savedNote, 'plays mid')
        # Starting directly from a lobby can reuse its columns without another load.
        self.page.updateAllySummoners(dict(info, isLobby=True))
        self.assertIsNone(header.premadeTeam)
        self.page.resetPlayerTags(info['summoners'])
        self.assertEqual(header.premadeTeam, 'A')

    def test_note_omitted_on_self_and_cleared_on_new_session(self):
        saved_players.add('p1', 'Player 1#NA1', None)
        saved_players.setNote('p1', 'duo')
        self.page.updateAllySummoners(team(dict(player(1), isSelf=True)))
        self.assertEqual(self.page.allyView.items[1].header.savedNote, '')
        self.page.updateAllySummoners(team(player(1)))
        header = self.page.allyView.items[1].header
        self.assertEqual(header.savedNote, 'duo')
        self.page.resetPlayerTags()
        signalBus.savedPlayersChanged.emit()
        self.assertEqual(header.savedNote, '')
        self.page.clear()
        self.assertFalse(self.page.allyView.items)
