"""Local-game ownership and result parsing for OBS names."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from app.lol import recording_match as rm


SUMMONER = {'puuid': 'local-puuid', 'summonerId': 43}


def session(game=121):
    return {'gameData': {'gameId': game, 'teamOne': [{'puuid': 'another-player'}], 'teamTwo': [SUMMONER]}}


def detail(game=121):
    return {'gameId': game, 'queueId': 420, 'gameDuration': 1970, 'platformId': 'NA1',
            'participantIdentities': [{'participantId': 7, 'player': SUMMONER}],
            'participants': [{'participantId': 1, 'championId': 1, 'stats': {}},
                             {'participantId': 7, 'championId': 157,
                              'stats': {'win': True, 'kills': 10, 'deaths': 2, 'assists': 9}}]}


class MatchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.conn = self.enterContext(patch.object(rm, 'connector'))
        self.conn.server = 'na1'
        self.conn.manager.getNameMapByQueueId.return_value = {'name': '单双排'}
        self.conn.manager.getChampionNameById.return_value = '亚索'
        self.lcu = self.conn.getGameDetailByGameIdQuietly = AsyncMock(return_value=detail())
        self.sgp = self.conn.getGameSummaryViaSgpQuietly = AsyncMock(return_value=None)
        self.match = rm.identify(session(), SUMMONER)
        self.enterContext(patch.object(rm, 'isChineseText', return_value=True))

    def test_both_teams_and_pseudonymous_key(self):
        self.assertEqual((self.match.server, self.match.game_id), ('NA1', 121))
        self.assertNotIn(SUMMONER['puuid'], self.match.account)
        payload = session()
        payload['gameData'].update(teamOne=[{'summonerId': 43}], teamTwo=[])
        self.assertEqual(rm.identify(payload, SUMMONER), self.match)
        payload['gameData']['teamOne'][0]['puuid'] = 'other'
        self.assertIsNone(rm.identify(payload, SUMMONER))

    def test_unidentified_or_spectating(self):
        for payload in [None, {}, session(0), session(True), session(2**63), dict(session(), isSpectator=True),
                        dict(session(), isReplay=True), {'gameData': {'gameId': 121, 'teamOne': []}}]:
            self.assertIsNone(rm.identify(payload, SUMMONER))
        for local in [None, {}, {'puuid': 'other'}, {'puuid': '00000000-0000-0000-0000-000000000000'}]:
            self.assertIsNone(rm.identify(session(), local))

    def test_practice_tool_is_a_mode_not_a_roster_size_or_a_custom_flag(self):
        for queue in ({'id': 3140}, {'id': '3140', 'gameMode': 'CLASSIC'},
                      {'id': 0, 'gameMode': 'PRACTICETOOL'}):
            payload = session()
            payload['gameData']['queue'] = queue
            self.assertTrue(rm.practice_tool(payload))
            self.assertEqual(rm.identify(payload, SUMMONER), self.match)  # still link manual recordings
        self.assertTrue(rm.practice_tool({'map': {'gameMode': 'PRACTICETOOL'}}))
        self.assertTrue(rm.practice_tool({'gameData': {'gameMode': 'PRACTICETOOL'}}))
        self.assertTrue(rm.practice_tool({'gameData': {'queueId': 3140}}))
        for queue_id in (0, -1, 3100, 420, 430, 450):
            data = {'queue': {'id': queue_id, 'gameMode': 'CLASSIC'}, 'isCustomGame': True, 'teamTwo': [SUMMONER]}
            self.assertFalse(rm.practice_tool({'gameData': data, 'map': {'id': 11}}))
        for payload in (None, {}, session(), {'gameData': None}, {'map': [], 'gameData': {'queue': None}},
                        {'gameData': {'queue': {'id': 0}}}):
            self.assertIsNone(rm.practice_tool(payload))
        for queue_id in ('420', 430, 450, 3100, 3120):
            self.assertIs(rm.practice_tool({'gameData': {'queue': {'id': queue_id}}}), False)

    async def test_identity_join_not_first_participant(self):
        self.assertEqual(await rm.result_for(self.match),
                         {'champion': '亚索', 'mode': '单双排', 'duration': 1970, 'outcome': '胜利', 'kda': [10, 2, 9]})
        self.lcu.assert_awaited_once_with(121)
        self.sgp.assert_not_called()
        self.conn.manager.getChampionNameById.assert_called_once_with(157)

    async def test_sgp_fallback_and_no_server_on_lockfile_client(self):
        self.conn.server = None
        self.lcu.return_value = None
        self.sgp.return_value = {'gameId': 121, 'gameDuration': 620, 'queueId': 420, 'participants': [
            dict(SUMMONER, win=False, kills=0, deaths=3, assists=5, championId=157)]}
        match = rm.identify(session(), SUMMONER)
        self.assertEqual((await rm.result_for(match))['outcome'], '失败')
        self.sgp.assert_awaited_once_with(121)

    def test_localized_recording_outcome_matches_the_selected_language(self):
        from PySide6.QtCore import QTranslator
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        for locale, victory, defeat in [('en_US', 'Victory', 'Defeat'), ('ja_JP', '勝利', '敗北'),
                                        ('ko_KR', '승리', '패배'), ('fr_FR', 'Victoire', 'Défaite')]:
            with self.subTest(locale=locale), patch.object(rm, 'isChineseText', return_value=False):
                translator = QTranslator()
                if locale != 'en_US':
                    self.assertTrue(translator.load('Seraphine.' + locale, './app/resource/i18n'))
                    self.assertTrue(app.installTranslator(translator))
                try:
                    payload = detail()
                    self.assertEqual(rm._result(payload, self.match)['outcome'], victory)
                    payload['participants'][1]['stats']['win'] = False
                    self.assertEqual(rm._result(payload, self.match)['outcome'], defeat)
                finally:
                    if locale != 'en_US':
                        app.removeTranslator(translator)

    async def test_server_changed_mid_request(self):
        async def switch(_):
            self.conn.server = 'EUW1'
            return detail()

        self.lcu.side_effect = switch
        self.assertIsNone(await rm.result_for(self.match))
        self.sgp.assert_not_called()

    async def test_incomplete_cached_detail_is_retried_over_the_real_connector(self):
        from app.lol.connector import LolClientConnector

        client = LolClientConnector()
        client.manager = self.conn.manager
        client.hasClientData = True
        client.server = 'NA1'
        client.semaphore = asyncio.Semaphore(1)
        partial = detail()
        partial['participants'][1]['stats'] = {}
        response = AsyncMock(status=200)
        response.json.side_effect = [partial, detail()]
        with patch.object(rm, 'connector', client), \
                patch.object(client, '_LolClientConnector__get', new=AsyncMock(return_value=response)) as read, \
                patch.object(client, 'getGameSummaryViaSgpQuietly', new=AsyncMock(return_value=None)) as sgp:
            self.assertIsNone(await rm.result_for(self.match))
            self.assertIsNotNone(await rm.result_for(self.match))
            self.assertEqual(read.await_count, 2)
            sgp.assert_awaited_once_with(121)
            if hasattr(client, 'gameDetails'):
                self.assertEqual((await rm.result_for(self.match))['kda'], [10, 2, 9])
                self.assertEqual(read.await_count, 2)

    async def test_wrong_game_account_platform_ambiguous_and_bad_stats(self):
        duplicate = detail()
        duplicate['participantIdentities'] *= 2
        wrong = detail()
        wrong['participantIdentities'][0]['player'] = {'puuid': 'other'}
        for value in (False, None, -2, '8'):
            malformed = detail()
            malformed['participants'][1]['stats']['kills'] = value
            self.lcu.return_value = malformed
            self.assertIsNone(await rm.result_for(self.match))
        for data in (detail(122), dict(detail(), platformId='KR'), duplicate, wrong, None, {},
                     dict(detail(), gameDuration=0), dict(detail(), participants=[{}])):
            self.lcu.return_value = data
            self.assertIsNone(await rm.result_for(self.match))

    async def test_late_fallback_cannot_evict_a_newer_cached_response(self):
        partial = detail()
        partial['participants'][1]['stats'] = {}
        newer = detail()
        self.conn.gameDetails = {'121': partial}
        self.lcu.return_value = partial

        async def fallback(_):
            self.conn.gameDetails['121'] = newer
            return None

        self.sgp.side_effect = fallback
        self.assertIsNone(await rm.result_for(self.match))
        self.assertIs(self.conn.gameDetails['121'], newer)

    async def test_cancelled_fallback_cannot_pin_the_partial_lcu_response(self):
        partial = detail()
        partial['participants'][1]['stats'] = {}
        self.conn.gameDetails = {'121': partial}
        self.lcu.side_effect = lambda game_id: self.conn.gameDetails.get(str(game_id), detail())
        reached = asyncio.Event()

        async def fallback(_):
            reached.set()
            await asyncio.Event().wait()

        self.sgp.side_effect = fallback
        read = asyncio.create_task(rm.result_for(self.match))
        await asyncio.wait_for(reached.wait(), 20)
        read.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await read
        self.assertNotIn('121', self.conn.gameDetails)
        result = await asyncio.wait_for(rm.result_for(self.match), 20)
        self.assertEqual(result['kda'], [10, 2, 9])
        self.sgp.assert_awaited_once_with(121)
