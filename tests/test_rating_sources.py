"""Score data supplied by the already loaded match, without further lookups."""
import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, patch

from app.lol import opscore, tools
from app.lol.player_rating import recentRating
from app.lol.rating_sources import detailRatings, rowRating
from tests.test_career_details import NetworkTestCase, PUUID, fullGame
from tests.test_season_match_history import fixture


def match(queue=420):
    data = fullGame(1000, queue)
    data.update(gameDuration=1800, gameType='MATCHED_GAME', gameMode='CLASSIC',
                mapId=11, gameCreation=1000000000000, teams=[])
    for i, p in enumerate(data['participants']):
        p.update(spell1Id=4, spell2Id=14)
        p['stats'].update(totalHeal=5000, kills=4, assists=6)
    data['participants'][0]['stats'].update(kills=12, totalDamageDealtToChampions=40000)
    return data


def serverCopy(data):
    players = [dict(p['stats'], participantId=p['participantId'], teamId=p['teamId'],
                    championId=p['championId'], puuid=identity['player']['puuid'],
                    enemyMissingPings=i, challenges={'soloKills': 2 if i == 0 else 0})
               for i, (p, identity) in enumerate(zip(data['participants'], data['participantIdentities']))]
    return {**data, 'participants': players[::-1]}


class SourceTest(NetworkTestCase):
    def test_bad_optional_detail_does_not_interrupt_other_players(self):
        row, = self.parsed(1, queueId=420)
        detail = match()
        bad = dict(detail, participantIdentities=23)
        self.assertIsNone(rowRating(row, PUUID, bad, None))
        self.assertEqual(detailRatings(dict(detail, participants=23), serverCopy(detail)), {})
        summary = dict(serverCopy(detail), gameDuration='1800')
        complete = fixture()['games'][0]['json']
        self.assertIsNotNone(opscore.scoreSummary(complete))
        self.assertIsNone(opscore.scoreSummary(dict(complete, gameDuration='1800')))
        with (patch.object(tools.connector, 'getGameDetailByGameIdQuietly', AsyncMock(return_value=detail)),
              patch.object(tools.opscoreModel, 'getSummary', AsyncMock(return_value=summary)) as fetch):
            done = []
            asyncio.run(tools.attachCareerDetails([row], PUUID, done.append))
            self.assertEqual(done, [row])
            self.assertEqual(row['scoreRank'], 1)
            self.assertIsNotNone(row['rating']['total'])
            fetch.assert_awaited_once()

    def test_null_fields_use_verified_server_values_and_observed_zeros_are_preserved(self):
        detail = match()
        summary = serverCopy(detail)
        p = detail['participants'][0]['stats']
        p.update(totalHeal=None, enemyMissingPings=0, challenges={'maxCsAdvantageOnLaneOpponent': 48})
        summary['participants'][-1]['enemyMissingPings'] = 8
        sample = detailRatings(detail, summary)[1]
        self.assertIsNotNone(sample['total'])
        self.assertEqual(sample['metrics']['missingPings'], 0)
        self.assertEqual(sample['metrics']['solo'], 2)
        self.assertIn('csAdvantage', [tag['kind'] for tag in sample['tags']])
        self.assertIsNone(p['totalHeal'])
        summary['participants'][-1]['championId'] += 1
        self.assertIsNone(detailRatings(detail, summary)[1]['total'])

    def test_public_history_attaches_stats_without_a_detail_call(self):
        raw = fixture()['games'][0]
        for i, p in enumerate(raw['json']['participants']):
            p.update(spell1Id=4, spell2Id=14, totalHeal=1000, enemyMissingPings=i,
                     perks={'styles': [{'selections': [{'perk': 0}]}]},
                     **{f'item{slot}': 0 for slot in range(7)})
        original = deepcopy(raw)
        row = asyncio.run(tools.parseGamesDataFromSGP(raw, PUUID))
        self.assertEqual(raw, original)
        self.assertEqual(self.net.started, [])
        self.assertEqual(self.summaries, [])
        self.assertFalse(tools.needsScores({'gamesInfo': [row]}))
        self.assertEqual(row['rating']['metrics']['missingPings'], 3)
        self.assertIsNotNone(row['rating']['total'])
        self.assertAlmostEqual(row['rating']['metrics']['damageShare'],
                               row['damage'] / sum(p['totalDamageDealtToChampions']
                                                   for p in raw['json']['participants'][:5]))

    def test_a_partial_detail_does_not_hide_a_complete_verified_summary(self):
        row, = self.parsed(1, queueId=420)
        detail = match()
        summary = serverCopy(detail)
        expected = rowRating(row, PUUID, None, summary)
        self.assertIsNotNone(expected['total'])
        detail['participants'] = detail['participants'][:1]
        detail['participantIdentities'] = detail['participantIdentities'][:1]
        self.assertEqual(rowRating(row, PUUID, detail, summary), expected)
        detail['participants'][0]['championId'] = 9
        self.assertIsNone(rowRating(row, PUUID, detail, summary))
        self.assertIsNone(rowRating(row, PUUID, None, dict(summary, queueId=440)))
        self.assertIsNone(rowRating(row, PUUID, None, dict(summary, gameId=1024)))

    def test_detail_summary_and_card_share_the_same_participant(self):
        row, = self.parsed(1, queueId=420)
        detail = match()
        summary = serverCopy(detail)
        first, last = summary['participants'][0], summary['participants'][-1]
        first['participantId'], last['participantId'] = last['participantId'], first['participantId']
        original = deepcopy((detail, summary))
        with (patch.object(tools.connector, 'getGameDetailByGameIdQuietly',
                           AsyncMock(return_value=detail)) as getDetail,
              patch.object(tools.connector, 'getGameSummaryViaSgpQuietly',
                           AsyncMock(return_value=summary)) as getSummary):
            asyncio.run(tools.attachCareerDetails([row], PUUID))
            getSummary.assert_awaited_once_with(1000)
            getDetail.assert_awaited_once_with(1000)
        self.assertEqual((detail, summary), original)
        self.assertEqual(row['rating']['metrics']['missingPings'], 0)
        self.assertEqual(row['rating']['metrics']['solo'], 2)
        self.assertIn('solo', [t['kind'] for t in row['rating']['tags']])
        self.assertEqual(row['badge'], 'MVP')
        self.assertEqual(recentRating([row])['count'], 1)

    def test_late_client_detail_respects_identity_and_does_not_invent_pings(self):
        row, = self.parsed(1)
        detail = match(430)
        detail['participantIdentities'].reverse()
        with patch.object(tools.connector, 'getGameDetailByGameIdQuietly', AsyncMock(return_value=detail)):
            asyncio.run(tools.attachSummonerScores([{'puuid': PUUID, 'gamesInfo': [row]}]))
        self.assertEqual(row['rating']['metrics']['kills'], 12)
        self.assertIsNotNone(row['rating']['total'])
        self.assertNotIn('missingPings', {t['kind'] for t in recentRating([row])['tags']})
        self.assertEqual(self.summaries, [])

    def test_unrelated_summary_and_missing_detail_never_rate_the_wrong_player(self):
        for change in ({'gameId': 1001}, {'queueId': 440}, {'gameType': 'CUSTOM_GAME'}):
            with self.subTest(change=change):
                row, = self.parsed(1, queueId=420)
                summary = dict(serverCopy(match()), **change)
                with (patch.object(tools.connector, 'getGameDetailByGameIdQuietly', AsyncMock(return_value=None)),
                      patch.object(tools.opscoreModel, 'getSummary', AsyncMock(return_value=summary))):
                    asyncio.run(tools.attachSummonerScores([{'puuid': PUUID, 'gamesInfo': [row]}]))
                self.assertIsNone(row.get('rating'))

    def test_rating_can_arrive_with_server_history_when_client_detail_is_unavailable(self):
        row, = self.parsed(1, queueId=420)
        summary = serverCopy(match())
        with (patch.object(tools.connector, 'getGameDetailByGameIdQuietly', AsyncMock(return_value=None)),
              patch.object(tools.opscoreModel, 'getSummary', AsyncMock(return_value=summary))):
            asyncio.run(tools.attachCareerDetails([row], PUUID))
        self.assertIsNotNone(row['rating']['total'])
        self.assertNotIn('badge', row)
