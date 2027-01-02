"""Which hidden ally jungles in ranked champion select, from what each of them played recently."""
import unittest

from app.lol.ally_roles import likelyJunglers, playedPosition


def game(position, championId=1, queueId=420, source='lcu', **changes):
    seat = ('TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'UTILITY').index(position) + 1
    return {'mapId': 11, 'queueId': queueId, 'remake': False, 'championId': championId, 'teamId': 100,
            'participantId': seat, 'junglePosition': position if source == 'sgp' else None,
            'spellIds': [4, 11 if position == 'JUNGLE' else 14], **changes}


def player(puuid, *games, mastery=None):
    return {'puuid': puuid, 'gamesInfo': list(games),
            'mastery': {k: {'level': 7, 'points': v} for k, v in (mastery or {}).items()}}


def slot(position, championId=0, **changes):
    return {'assignedPosition': position, 'championId': championId, 'championPickIntent': 0, 'puuid': '',
            'summonerId': 0, 'nameVisibilityType': 'HIDDEN', 'spell1Id': 4, 'spell2Id': 14, **changes}


TEAM = [slot('top'), slot('jungle'), slot('middle'), slot('bottom'),
        slot('utility', puuid='me', summonerId=5, nameVisibilityType='VISIBLE')]


def specialists():
    return [player(name, *[game(position)] * 8) for name, position in
            (('t', 'TOP'), ('j', 'JUNGLE'), ('m', 'MIDDLE'), ('b', 'BOTTOM'))]


class AllyRolesTest(unittest.TestCase):
    def test_recent_role_names_the_jungler_before_any_pick(self):
        guesses = likelyJunglers(TEAM, specialists() + [player('me', *[game('JUNGLE')] * 8)])
        self.assertEqual(list(guesses), ['j'])
        self.assertTrue(guesses['j'].likely)
        self.assertFalse(guesses['j'].certain)
        self.assertEqual(guesses['j'].championId, 0)

    def test_the_locked_champion_decides_between_two_junglers(self):
        players = specialists()
        players[0] = player('x', *[game('JUNGLE', 64)] * 8)
        players[1] = player('y', *[game('JUNGLE', 5)] * 8)
        before = likelyJunglers(TEAM, players)
        self.assertEqual(set(before), {'x', 'y'})
        self.assertFalse(any(guess.likely for guess in before.values()))

        locked = [TEAM[0], slot('jungle', 64), *TEAM[2:]]
        after = likelyJunglers(locked, players)
        self.assertEqual(list(after), ['x'])
        self.assertTrue(after['x'].likely)
        self.assertEqual(after['x'].championId, 64)

    def test_the_flash_key_decides_between_two_junglers(self):
        players = specialists()
        players[0] = player('d', *[game('JUNGLE')] * 8)
        players[1] = player('f', *[game('JUNGLE', spellIds=[11, 4])] * 8)

        def guess(top, jungle):
            return likelyJunglers([slot('top', spell1Id=top[0], spell2Id=top[1]),
                                   slot('jungle', spell1Id=jungle[0], spell2Id=jungle[1]), *TEAM[2:]], players)

        for holder, guesses in (('d', guess((14, 4), (4, 11))), ('f', guess((4, 14), (11, 4)))):
            self.assertEqual(list(guesses), [holder])
            self.assertTrue(guesses[holder].likely)
        # slots without Flash say nothing about the key
        self.assertEqual(set(guess((6, 14), (6, 11))), {'d', 'f'})

    def test_mastery_counts_when_the_recent_games_do_not_show_the_champion(self):
        players = specialists()
        players[0] = player('x', *[game('JUNGLE', 5)] * 8, mastery={64: 900_000, 5: 100_000})
        players[1] = player('y', *[game('JUNGLE', 5)] * 8, mastery={5: 1_000_000})
        self.assertEqual(list(likelyJunglers([TEAM[0], slot('jungle', 64), *TEAM[2:]], players)), ['x'])

    def test_a_declared_champion_counts_before_the_pick(self):
        players = [player('x', *[game('JUNGLE', 64)] * 8), player('y', *[game('JUNGLE', 5)] * 8)]
        team = [slot('jungle', championPickIntent=5), slot('top')]
        self.assertEqual(list(likelyJunglers(team, players)), ['y'])

    def test_a_weak_guess_waits_for_the_rest_of_the_team(self):
        flexible = player('f', *[game('JUNGLE')] * 3, *[game('TOP')] * 3)
        self.assertEqual(likelyJunglers(TEAM, [flexible]), {})
        self.assertEqual(list(likelyJunglers(TEAM, [specialists()[1]])), ['j'])

    def test_players_without_games_give_no_guess(self):
        self.assertEqual(likelyJunglers(TEAM, [player(name) for name in 'abcd']), {})

    def test_players_who_all_fit_equally_give_no_guess(self):
        for count in (2, 3, 4):
            slots = [TEAM[1], *TEAM[:1], *TEAM[2:4]][:count]
            with self.subTest(hidden=count):
                self.assertEqual(likelyJunglers(slots, [player(name) for name in 'abcd'[:count]]), {})
                support = [player(name, *[game('UTILITY')] * 8) for name in 'abcd'[:count]]
                self.assertEqual(likelyJunglers(slots, support), {})
        # one clear jungler among three still shows
        self.assertEqual(list(likelyJunglers(TEAM[:3], specialists()[:3])), ['j'])

    def test_the_only_hidden_player_holds_the_only_hidden_slot(self):
        self.assertTrue(likelyJunglers([TEAM[1]], [player('a')])['a'].likely)

    def test_a_visible_jungler_or_no_role_gives_no_guess(self):
        visible = slot('jungle', puuid='j', summonerId=2, nameVisibilityType='VISIBLE')
        self.assertEqual(likelyJunglers([TEAM[0], visible, *TEAM[2:]], specialists()), {})
        self.assertEqual(likelyJunglers([slot('') for _ in range(4)], specialists()), {})
        self.assertEqual(likelyJunglers([], specialists()), {})

    def test_smite_marks_the_slot_when_the_client_gives_no_role(self):
        team = [slot(''), slot('', spell2Id=11), slot(''), slot('')]
        self.assertEqual(list(likelyJunglers(team, specialists())), ['j'])

    def test_a_hidden_slot_with_its_player_is_no_guess(self):
        team = [TEAM[0], slot('jungle', 64, puuid='t'), *TEAM[2:]]
        guesses = likelyJunglers(team, specialists())
        self.assertEqual(list(guesses), ['t'])
        self.assertTrue(guesses['t'].certain)

    def test_role_of_a_past_game(self):
        self.assertEqual(playedPosition(game('JUNGLE', queueId=490)), 'JUNGLE')
        self.assertEqual(playedPosition(game('BOTTOM')), 'BOTTOM')
        self.assertEqual(playedPosition(game('MIDDLE', source='sgp', participantId=1)), 'MIDDLE')
        self.assertIsNone(playedPosition(game('BOTTOM', queueId=490)))      # seats follow no role there
        self.assertIsNone(playedPosition(game('BOTTOM', teamId=200)))       # the seat is not on this side
        self.assertIsNone(playedPosition(game('JUNGLE', spellIds=[4, 14]))) # no Smite

    def test_only_rift_matches_count(self):
        aram = [game('JUNGLE', mapId=12)] * 8
        bots = [game('JUNGLE', queueId=870)] * 8
        remakes = [game('JUNGLE', remake=True)] * 8
        players = [player('a', *aram), player('b', *bots), player('c', *remakes), player('d', *[game('JUNGLE')] * 2)]
        self.assertEqual(list(likelyJunglers(TEAM, players)), ['d'])


if __name__ == '__main__':
    unittest.main()
