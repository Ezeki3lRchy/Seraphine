"""Ratings and display tags from made-up LCU and SGP matches."""
import copy
import math
import unittest

from app.lol.player_rating import MAX_RATING, rateMatch, recentRating


def game(*, win=True):
    participants = []
    for ident in range(1, 11):
        participants.append({
            'participantId': ident, 'teamId': 100 if ident <= 5 else 200,
            'win': win if ident <= 5 else not win, 'kills': 2, 'deaths': 3, 'assists': 2,
            'totalDamageDealtToChampions': 100, 'totalDamageTaken': 100,
            'totalHeal': 20, 'goldEarned': 100, 'visionScore': 10,
            'totalMinionsKilled': 120, 'neutralMinionsKilled': 30,
            'spell1Id': 4, 'spell2Id': 14,
        })
    return {'gameId': 1, 'gameDuration': 1800, 'queueId': 420, 'mapId': 11,
            'gameType': 'MATCHED_GAME', 'participants': participants}


def maxed(g):
    g['participants'][0].update(
        kills=10, deaths=0, assists=8, totalDamageDealtToChampions=1000, totalDamageTaken=1000,
        totalHeal=1000, goldEarned=1000, visionScore=100, totalMinionsKilled=300)
    return g


def lcu(g):
    lcuMatch = copy.deepcopy(g)
    keys = ('participantId', 'teamId', 'spell1Id', 'spell2Id')
    lcuMatch['participants'] = [
        {**{key: p[key] for key in keys},
         'stats': {key: value for key, value in p.items() if key not in keys}}
        for p in lcuMatch['participants']
    ]
    return lcuMatch


def row(rating, *, ident=1, win=True, **kwargs):
    return {'gameId': ident, 'queueId': 420, 'gameType': 'MATCHED_GAME',
            'win': win, 'rating': rating, **kwargs}


def tags(rating):
    return {tag['kind']: tag for tag in rating['tags']}


class MatchRatingTest(unittest.TestCase):
    def test_one_row_still_compares_against_both_teams(self):
        match = maxed(game())
        full = rateMatch(match)
        for seat in (1, 2, 6, 9):
            self.assertEqual(rateMatch(match, only=seat), {seat: full[seat]})
        self.assertEqual(rateMatch(match, only=99), {})

    def test_all_components_reach_the_seventeen_point_cap(self):
        match = maxed(game())
        rated = rateMatch(match)
        self.assertEqual(rated, rateMatch(lcu(match)))
        self.assertEqual(set(rated), set(range(1, 11)))
        self.assertEqual(rated[1]['parts'],
                         dict(kda=1, win=1, damage=3, taken=2, heal=2, cs=2, gold=2, kp=2, vision=2))
        self.assertEqual(rated[1]['total'], MAX_RATING)
        self.assertEqual(rated[1]['count'], 1)
        self.assertEqual(rated[1]['metrics']['kills'], 10)

    def test_component_interpolation_matches_the_upstream_equations(self):
        match = game()
        p = match['participants'][0]
        p.update(kills=4, deaths=2, assists=2, totalDamageDealtToChampions=172,
                 totalDamageTaken=100, totalHeal=80, goldEarned=133,
                 totalMinionsKilled=195, visionScore=17.2)
        score = rateMatch(match)[1]
        expect = dict(kda=3 / 7, win=1,
                      damage=3 * (172 / 572 * 5 - 1), taken=0, heal=1, cs=1,
                      gold=4 * (133 / 533 * 5 - 1), kp=(.5 - .3) / .7 * 2,
                      vision=2 * (17.2 / 57.2 * 5 - 1))
        for key, value in expect.items():
            self.assertAlmostEqual(score['parts'][key], value, msg=key)
        self.assertAlmostEqual(score['total'], sum(expect.values()))

    def test_normal_victory_against_a_surrender_uses_the_same_outcome_rules(self):
        match = game()
        for player in match['participants'][5:]:
            player.update(win=True, teamEarlySurrendered=True)
        self.assertEqual(rateMatch(match)[1]['parts']['win'], 1)
        self.assertEqual(rateMatch(match)[10]['parts']['win'], 0)

    def test_zero_vision_is_neutral_and_unavailable_vision_has_no_stat(self):
        match = maxed(game())
        for participant in match['participants']:
            del participant['visionScore']
        rated = rateMatch(match)
        self.assertEqual(rated[1]['total'], MAX_RATING - 2)
        self.assertEqual(rated[1]['parts']['vision'], 0)
        self.assertIsNone(rated[1]['metrics']['vision'])
        self.assertNotIn('visionScore', tags(recentRating([row(rated[1])])))

        match['participants'][1]['visionScore'] = 15
        rated = rateMatch(match)
        self.assertIsNone(rated[1]['total'])
        self.assertIsNone(rated[2]['total'])
        self.assertIsNotNone(rated[6]['total'])

    def test_missing_healing_withholds_score_and_missing_values_do_not_create_a_leader(self):
        match = maxed(game())
        del match['participants'][0]['totalHeal']
        del match['participants'][8]['totalDamageDealtToChampions']
        rated = rateMatch(match)
        self.assertIsNone(rated[1]['total'])
        self.assertEqual(rated[1]['count'], 0)
        self.assertIsNotNone(rated[2]['total'])
        self.assertEqual(tags(rated[1])['damage']['scope'], 'team')
        self.assertNotIn('damage', tags(rated[9]))
        self.assertNotIn('damage', tags(rated[10]))
        self.assertNotIn('heal', tags(rated[2]))

    def test_tied_match_leaders_and_team_leaders_have_their_own_scopes(self):
        match = maxed(game())
        for index in (0, 1, 5):
            match['participants'][index]['timeCCingOthers'] = 150 if index < 5 else 90
        for index in (2, 3, 4, 6, 7, 8, 9):
            match['participants'][index]['timeCCingOthers'] = 0
        rated = rateMatch(match)
        self.assertEqual(tags(rated[1])['cc']['scope'], 'game')
        self.assertEqual(tags(rated[2])['cc']['scope'], 'game')
        self.assertEqual(tags(rated[6])['cc']['scope'], 'team')
        self.assertNotIn('cc', tags(rated[7]))
        self.assertAlmostEqual(tags(rated[1])['damage']['share'], 1000 / 1400)

    def test_match_stat_thresholds_and_multikills_do_not_count_nested_streaks(self):
        match = maxed(game())
        first = match['participants'][0]
        first.update(pentaKills=1, quadraKills=2, tripleKills=4, doubleKills=7, largestMultiKill=5,
                     challenges={'soloKills': 2, 'maxCsAdvantageOnLaneOpponent': 40,
                                 'knockEnemyIntoTeamAndKill': 6, 'killsNearEnemyTurret': 6,
                                 'killsUnderOwnTurret': 5})
        second = match['participants'][1]
        second['challenges'] = {field: value - 1 for field, value in first['challenges'].items()}
        one, two = [tags(rateMatch(match)[pid]) for pid in (1, 2)]
        self.assertEqual(next(iter(one)), 'penta')
        self.assertEqual({kind: one[kind]['value'] for kind in ('penta', 'quadra', 'triple', 'double')},
                         dict(penta=1, quadra=1, triple=2, double=3))
        expected = dict(solo=2, csAdvantage=40, knockUp=6, dive=6, under=5)
        self.assertEqual({kind: one[kind]['value'] for kind in expected}, expected)
        self.assertTrue(expected.keys().isdisjoint(two))

        match['mapId'] = 12
        self.assertTrue({'dive', 'under'}.isdisjoint(tags(rateMatch(match)[1])))

    def test_full_5v5_is_required_and_unsupported_matches_are_ignored(self):
        valid = game()
        for changes in (
            dict(queueId=830), dict(queueId=1700), dict(queueId=1750), dict(gameMode='CHERRY'), dict(gameDuration=0),
            dict(gameType='CUSTOM_GAME'), dict(endOfGameResult='Abort_AntiCheatExit'),
            dict(participants=valid['participants'][:1]), dict(participants=valid['participants'][:-1]),
            dict(gameId='opgg:na:123'),
        ):
            with self.subTest(changes=changes.keys()):
                self.assertEqual(rateMatch(dict(valid, **changes)), {})
        for field, value in (
            ('participantId', 1), ('teamId', 200), ('win', False), ('playerSubteamId', 1),
            ('gameEndedInEarlySurrender', True), ('participantId', True),
        ):
            with self.subTest(field=field, value=value):
                invalid = copy.deepcopy(valid)
                invalid['participants'][1][field] = value
                self.assertEqual(rateMatch(invalid), {})


class RecentRatingTest(unittest.TestCase):
    def test_early_surrender_does_not_raise_aggregate_win_points_or_win_rate_tags(self):
        sample = rateMatch(game(win=False))[1]
        games = [row(sample, ident=i, win=True, teamEarlySurrendered=True) for i in range(16)]
        result = recentRating(games)
        self.assertEqual(result['parts']['win'], 0)
        self.assertNotIn('highWinRate', tags(result))

    def test_recomputes_kda_and_win_rate_instead_of_averaging_scores(self):
        high = rateMatch(maxed(game()))[1]
        low = rateMatch(game(win=False))[1]
        summary = recentRating([row(high, ident=1), row(low, ident=2, win=False)])
        self.assertAlmostEqual(summary['parts']['kda'], math.sqrt(22 / 3 - 2) * (3 / 7))
        self.assertEqual(summary['parts']['win'], 0)
        self.assertEqual(summary['parts']['damage'], 1.5)
        self.assertNotEqual(summary['total'], (high['total'] + low['total']) / 2)
        self.assertEqual(summary['count'], 2)

    def test_recent_tags_use_reported_stats_and_ignore_remakes_and_duplicates(self):
        match = maxed(game())
        match['participants'][0]['enemyMissingPings'] = 0
        match['participants'][0]['challenges'] = {'soloKills': 2}
        rating = rateMatch(match)[1]
        repeated = row(rating, ident=1, spellIds=[4, 14], earlyDeathsWithEnemyJunglerInvolved=3)
        second = row(rating, ident=2, spellIds=[14, 4], earlyDeathsWithEnemyJunglerInvolved=3)
        third = row(rating, ident=3, remake=True, win=False)
        recent = recentRating([repeated, repeated, second, third])
        self.assertEqual(recent['sampleCount'], 2)
        self.assertEqual(tags(recent)['missingPings']['value'], 0)
        self.assertEqual(tags(recent)['soloKills']['value'], 2)
        self.assertEqual(tags(recent)['flashPosition']['flashOnD'], 1)
        self.assertEqual(tags(recent)['flashPosition']['flashOnF'], 1)
        self.assertEqual(tags(recent)['veryEasyGank']['count'], 2)
        self.assertNotIn('veryEasyGank', tags(recentRating([repeated, second], isJungler=True)))
        self.assertNotIn('missingPings', tags(recentRating([repeated, row(None, ident=3)])))

    def test_recent_thresholds_use_only_the_required_sample_sizes(self):
        rating = rateMatch(maxed(game()))[1]
        def samples(count, wins=None):
            return tags(recentRating([row(rating, ident=i + 1, win=wins is None or i < wins)
                                      for i in range(count)]))

        self.assertNotIn('outstanding', samples(4))
        self.assertIn('outstanding', samples(5))
        self.assertNotIn('extraordinary', samples(7))
        self.assertIn('extraordinary', samples(8))
        self.assertNotIn('highWinRate', samples(15))
        self.assertNotIn('highWinRate', samples(16, 13))
        self.assertAlmostEqual(samples(16, 14)['highWinRate']['value'], 14 / 16)

    def test_no_achievements_from_an_unmeasured_kill_damage_ratio(self):
        match = game()
        match['participants'][0]['totalDamageDealtToChampions'] = 0
        rating = rateMatch(match)[1]
        self.assertIsNone(rating['metrics']['killDamageEfficiency'])
        result = tags(recentRating([row(rating)]))
        self.assertNotIn('killDamageLow', result)
        self.assertNotIn('killDamageHigh', result)
        self.assertIsNone(recentRating([row(None, remake=True)]))
