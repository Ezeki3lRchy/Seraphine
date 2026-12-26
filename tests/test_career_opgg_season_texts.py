"""The texts of the Play style and Champions views on OP.GG pages painted from the fixtures.

Every test paints real Career pages (OpggPageCase of tests/test_career_opgg.py: the page's
own load, parse and paint code over fake OP.GG answers) and reads what the two views paint
and show as tooltips:

- EmptyStateTest: a page whose list holds no game played since the season start shows the
  hint of an OP.GG sample.
- NothingCountedTest: a page whose listed season games are all remakes gives the Champions
  view that sample, and the view says that it counts none of its games.
- CapNoteTest: the cap notes show only when the sample can really be missing season games:
  OP.GG's list came back full and its oldest game was played since the season start.
- LeftOutTest: the texts name the games an OP.GG sample leaves out, and the two tooltips of
  the Recent score tile name the games without a queue, which the tile leaves out.
- BadgeCountTest: a badge that an opened game gave is counted by the row, the summary card
  and the Recent score tile at once, and the tooltips of the counts say which games count.
- FailedListTest: after a failed list request both views say that the matches could not be
  loaded, and the line above the list gives no number of games.
- NotShownTest: when no listed game is in the sample and a listed game could not be shown,
  the list area and both views say only that.

The match lists are built from the first game of tests/fixtures/opgg_source/opgg_matches.txt.
No test makes a network request or waits without a limit. The title line of a view starts
with the current year, so no test compares it.
"""
import datetime
import os
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.lol import opgg_source, season_stats, tools
from app.view import career_interface
from tests.test_career_opgg import OpggPageCase, detailPuuid, run
from tests.test_opgg_source import (ARENA, NAME, REGION, SECOND, SOLO, SOLO_ID, TAG, changed,
                                    fixtureText, playerTexts, resetOpggSource)
from tests.test_season_views_opgg_texts import (BADGE_TIP, CAP_LINE, FILTER_LINE, LIST_FAILED,
                                                NO_GAMES, OPGG_BADGES, OPGG_COLUMN, OPGG_GAMES,
                                                OPGG_HEADER, OPGG_HINT, OPGG_NO_QUEUE,
                                                OPGG_NOTHING_COUNTED, RECENT_TIP, championsTips,
                                                paintedTexts, playStyleTips, startingWith)

LIST_END = "]))"
NO_SAMPLE = "No season games to analyse yet."
NO_RECENT = "OP.GG has no recent matches for this player."
NOT_SHOWN = "Could not show 1 of the listed games."
# the first fixture game with a result the page cannot convert
BAD = ('"LOSE",', '"DRAW",')
# the list of an OP.GG page holds at most this many games
FULL = career_interface.OPGG_LIST_LIMIT
CHAMPIONS = ((115, "Ziggs"), (11, "Master Yi"), (267, "Nami"), (516, "Ornn"), (42, "Corki"))
# the result, score and place of the first fixture game, and those of a remake
PLAYED, REMADE = '"LOSE",3.04,10,', '"UNKNOWN",0,0,'


def gameTexts(text):
    """(the text before the first game of a match list text, [the text of each of its games])"""
    text = text.rstrip()
    if not text.endswith(LIST_END):
        raise AssertionError("not a match list text")
    start = text.index('GameHistory("')
    parts = text[start:-len(LIST_END)].split('),GameHistory("')
    return text[:start], [('GameHistory("' if i else "") + part + (")" if i < len(parts) - 1 else "")
                          for i, part in enumerate(parts)]


HEAD, (FIRST, OTHER) = gameTexts(fixtureText("opgg_matches.txt"))
ARENA_GAME = gameTexts(fixtureText("opgg_matches_arena.txt"))[1][0]


def listText(*games):
    """the match list text OP.GG answers for these games, newest first"""
    return HEAD + ",".join(games) + LIST_END


def gameId(number):
    """the page's id of listedGame(number, ...)"""
    return "opgg:na:" + ("FixtureGameListed%02d" % number).ljust(43, "A") + "="


def listedGame(number, ended, gameType="SOLORANKED", gameMap="SUMMONERS_RIFT",
               champion=CHAMPIONS[0], position="ADC", result="LOSE", score=3.04, rank=10):
    """the first fixture game with another id, another end time and the given values"""
    return changed(
        FIRST,
        (SOLO_ID, gameId(number)[len("opgg:na:"):]),
        ("2026-12-17T14:12:36+09:00", ended),
        ('"SUMMONERS_RIFT","SOLORANKED"', f'"{gameMap}","{gameType}"'),
        ('115,"Ziggs","BLUE","ADC"', f'{champion[0]},"{champion[1]}","BLUE",'
         + ("null" if position is None else f'"{position}"')),
        ('"LOSE",3.04,10,', f'"{result}",{score},{rank},'))


def december(count):
    """`count` ranked games on five champions, two a day back from 2026-12-19, newest first"""
    return [listedGame(i, "2026-12-%02dT%02d:10:00+09:00" % (19 - i // 2, 20 - i % 2 * 3),
                       gameType="FLEXRANKED" if i % 4 == 0 else "SOLORANKED",
                       champion=CHAMPIONS[i % 5], result="WIN" if i % 3 else "LOSE",
                       score=round(3 + i * 37 % 60 / 10, 2), rank=2 + i % 8)
            for i in range(count)]


def painted(view):
    """every text the view paints in its place on the page, in drawing order"""
    # the page is never shown: grabbing the view lays the page out, so the view has the
    # width the page gives it before its texts are read
    view.grab()
    return paintedTexts(view)


class SeasonViewsCase(OpggPageCase):
    """an OP.GG page and the texts of its two season views"""

    def setUp(self):
        super().setUp()
        # wide enough for every note of the two title lines and every column
        self.page.resize(1700, 1000)

    def show(self, *games, text=None):
        """loads the fixture player's page with these listed games (or this match list text)"""
        resetOpggSource()
        self.opgg.add(REGION, NAME, TAG, matches=listText(*games) if text is None else text)
        self.assertIs(self.load(), True)
        self.assertTrue(self.page.isOpggPage())
        return self.page

    def views(self):
        return self.page.playStyleView, self.page.championsView

    def texts(self):
        """(painted texts and tooltips of the Play style view, the same of the Champions view)"""
        style, champions = self.views()
        styleTexts = painted(style)
        championTexts = painted(champions)
        return styleTexts + playStyleTips(style), championTexts + championsTips(champions)

    def assertNoText(self, words, texts):
        self.assertEqual([text for text in texts if words in text], [])


class EmptyStateTest(SeasonViewsCase):
    """a list without a game played since the season start: the hint of an OP.GG sample"""

    def assertEmptyOpggState(self):
        style, champions = self.views()
        self.assertEqual((style.state, champions.state, champions.source),
                         ('empty', 'empty', 'opgg'))
        self.assertEqual(painted(style)[1:], [NO_SAMPLE])
        self.assertEqual(painted(champions)[1:], [NO_GAMES, OPGG_HINT])
        self.assertNoText("current patch", painted(champions))

    def test_opgg_lists_no_game(self):
        self.show(text=fixtureText("opgg_matches_empty.txt"))
        self.assertEqual(self.rows(), [])
        self.assertEmptyOpggState()

    def test_every_listed_game_is_from_before_the_season_start(self):
        self.show(FIRST, OTHER)
        newest = max(row.game['timeStamp'] for row in self.rows())
        self.patch(season_stats, 'seasonStart', lambda now=None: newest + 1)
        self.assertIs(self.load(), True)
        self.assertEqual(len(self.rows()), 2)
        self.assertEmptyOpggState()

    def test_the_only_listed_game_is_a_remake_from_before_the_season_start(self):
        self.show(changed(FIRST, (PLAYED, REMADE)))
        row, = self.rows()
        self.assertTrue(row.game['remake'])
        self.patch(season_stats, 'seasonStart', lambda now=None: row.game['timeStamp'] + 1)
        self.assertIs(self.load(), True)
        self.assertEqual(self.page._opgg['season'], [])
        self.assertEmptyOpggState()

    def test_every_empty_state_the_page_sets_for_an_opgg_player_names_the_source(self):
        """the page never gives the Champions view of an OP.GG player the client's hint"""
        view = self.page.championsView
        calls = []
        setEmpty = view.setEmpty

        def record(*args, **kwargs):
            calls.append((args, kwargs))
            setEmpty(*args, **kwargs)
            self.assertEqual(view.emptyTexts()[1], OPGG_HINT)

        self.patch(view, 'setEmpty', record)
        for name, text in (("no game", fixtureText("opgg_matches_empty.txt")),
                           ("a remake", listText(changed(FIRST, (PLAYED, REMADE))))):
            with self.subTest(name):
                del calls[:]
                self.show(text=text)
                self.assertTrue(calls)
                for args, kwargs in calls:
                    self.assertEqual((args[:1], kwargs.get('notice')), (('opgg',), None))


class NothingCountedTest(SeasonViewsCase):
    """
    The listed season games are all remakes: a listed game was played since January 1, so
    the Champions view does not say that such games show up. It has the sample and its two
    lines for a sample with nothing it counts. The Play style view keeps its one line
    """

    def assertNothingCounted(self, sample):
        """`sample`: the game ids of the sample the Champions view was given"""
        style, champions = self.views()
        self.assertEqual([game['gameId'] for game in self.page._opgg['season']], sample)
        texts = painted(champions)
        self.assertEqual(texts[1:], list(OPGG_NOTHING_COUNTED))
        self.assertNoText(NO_GAMES, texts)
        self.assertNoText(OPGG_HINT, texts)
        self.assertEqual(championsTips(champions), [])
        self.assertEqual((champions.state, champions.source, champions.notice,
                          [game['gameId'] for game in champions.games]),
                         ('empty', 'opgg', None, sample))
        # the Play style view has no sample and says that there is nothing to analyse
        self.assertEqual((style.state, list(style.games), style.notice), ('empty', [], None))
        self.assertEqual(painted(style)[1:], [NO_SAMPLE])
        self.assertEqual(playStyleTips(style), [])
        # no icon is asked for a sample without a counted game
        self.assertIsNone(self.page.playStyleIconTask)
        self.assertEqual(self.page.championIconTasks, [])

    def test_the_only_listed_game_is_a_remake(self):
        self.show(changed(FIRST, (PLAYED, REMADE)))
        row, = self.rows()
        self.assertEqual((row.gameId, row.game['remake']), (SOLO, True))
        self.assertGreaterEqual(row.game['timeStamp'], season_stats.seasonStart())
        self.assertNothingCounted([SOLO])
        self.assertNoBar()
        self.assertNoClientRequest()

    def test_two_remakes(self):
        self.show(changed(FIRST, (PLAYED, REMADE)), changed(OTHER, ('"LOSE",6.72,3,', REMADE)))
        self.assertEqual([row.game['remake'] for row in self.rows()], [True, True])
        self.assertNothingCounted([SOLO, SECOND])

    def test_a_remake_of_this_season_and_a_game_from_before_the_season_start(self):
        self.show(changed(FIRST, (PLAYED, REMADE)), OTHER)
        newer, older = (row.game['timeStamp'] for row in self.rows())
        self.patch(season_stats, 'seasonStart', lambda now=None: (older + newer) / 2)
        self.assertIs(self.load(), True)
        self.assertEqual([row.game['remake'] for row in self.rows()], [True, False])
        self.assertNothingCounted([SOLO])

    def test_the_two_lines_go_when_the_list_has_a_counted_game(self):
        page = self.page
        self.show(changed(FIRST, (PLAYED, REMADE)))
        self.assertNothingCounted([SOLO])

        self.opgg.add(REGION, NAME, TAG, matches=listText(changed(FIRST, (PLAYED, REMADE)), OTHER))
        run(page.refresh.__wrapped__(page, force=True))

        style, champions = self.views()
        self.assertEqual((style.state, champions.state), ('ready', 'ready'))
        self.assertEqual([game['gameId'] for game in champions.games], [SOLO, SECOND])
        self.assertEqual(champions.profile()['total']['games'], 1)
        styleTexts, championTexts = self.texts()
        for line in OPGG_NOTHING_COUNTED + (NO_SAMPLE,):
            self.assertNoText(line, styleTexts + championTexts)

    def test_an_empty_list_after_the_remake_has_the_hint_again(self):
        page = self.page
        self.show(changed(FIRST, (PLAYED, REMADE)))
        self.assertNothingCounted([SOLO])

        self.opgg.add(REGION, NAME, TAG, matches=fixtureText("opgg_matches_empty.txt"))
        run(page.refresh.__wrapped__(page, force=True))

        champions = page.championsView
        self.assertEqual((champions.state, list(champions.games)), ('empty', []))
        self.assertEqual(painted(champions)[1:], [NO_GAMES, OPGG_HINT])


class CapNoteTest(SeasonViewsCase):
    """capped only when the list is full and its oldest game is of this season"""

    def assertCapped(self, count):
        """both views carry their cap note for a sample of `count` games"""
        style, champions = self.views()
        self.assertEqual((style.capped, champions.capped, len(style.games), len(champions.games)),
                         (True, True, count, count))
        self.assertIn(f"  ·  capped at the newest {count}", painted(style))
        self.assertIn(f"  ·  only the newest {count}", painted(champions))
        self.assertEqual(style.headerTip().split("\n"),
                         [OPGG_HEADER, CAP_LINE % count, FILTER_LINE])
        self.assertEqual(playStyleTips(style)[0], style.headerTip())

    def assertNotCapped(self, count):
        """a sample of `count` games without a cap note in either view"""
        style, champions = self.views()
        self.assertEqual((style.state, champions.state), ('ready', 'ready'))
        self.assertEqual((style.capped, champions.capped, len(style.games), len(champions.games)),
                         (False, False, count, count))
        styleTexts, championTexts = self.texts()
        for words in ("capped at", "only the newest", "The sample stops"):
            self.assertNoText(words, styleTexts + championTexts)
        self.assertEqual(style.headerTip().split("\n"), [OPGG_HEADER, FILTER_LINE])
        self.assertEqual(playStyleTips(style)[0], style.headerTip())

    def test_a_full_list_of_this_season_is_capped(self):
        self.show(*december(FULL))
        self.assertEqual(len(self.rows()), FULL)
        self.assertCapped(FULL)

    def test_a_shorter_list_is_all_opgg_has(self):
        for count in (FULL - 1, 7, 1):
            with self.subTest(count=count):
                self.show(*december(count))
                self.assertEqual(len(self.rows()), count)
                self.assertNotCapped(count)

    def test_the_fixture_list_of_two_games(self):
        self.show(FIRST, OTHER)
        self.assertEqual([row.gameId for row in self.rows()], [SOLO, SECOND])
        self.assertNotCapped(2)

    def test_a_full_list_that_reaches_back_before_the_season_start(self):
        """20 listed games, the newest 5 played since January 1: no season game is missing"""
        january10 = datetime.datetime(2026, 1, 10, 12).timestamp()
        self.patch(career_interface, 'time', types.SimpleNamespace(time=lambda: january10))
        games = [listedGame(i, "2026-01-%02dT20:10:00+09:00" % (9 - i) if i < 5
                            else "2025-12-%02dT20:10:00+09:00" % (30 - i),
                            champion=CHAMPIONS[i % 5], result="WIN" if i % 3 else "LOSE")
                 for i in range(FULL)]
        self.show(*games)
        self.assertEqual(len(self.rows()), FULL)
        self.assertEqual([game['gameId'] for game in self.page.playStyleView.games],
                         [gameId(i) for i in range(5)])
        self.assertNotCapped(5)

    def test_the_oldest_game_of_a_full_list_decides(self):
        self.show(*december(FULL))
        oldest = min(row.game['timeStamp'] for row in self.rows())
        # started exactly at the season start: of this season, older season games can be missing
        self.patch(season_stats, 'seasonStart', lambda now=None: oldest)
        self.assertIs(self.load(), True)
        self.assertCapped(FULL)
        # one millisecond before the season start: the list holds every season game
        self.patch(season_stats, 'seasonStart', lambda now=None: oldest + 1)
        self.assertIs(self.load(), True)
        self.assertNotCapped(FULL - 1)

    def test_a_listed_game_that_cannot_be_converted_counts_for_a_full_list(self):
        games = december(FULL)
        games[3] = changed(games[3], ('"LOSE",', '"DRAW",'))
        self.show(*games)
        self.assertEqual(len(self.rows()), FULL - 1)
        self.assertEqual(self.listTexts(), ["Could not show 1 of the listed games."])
        self.assertCapped(FULL - 1)
        # the same games without the one that cannot be converted: a list of 19
        del games[3]
        self.show(*games)
        self.assertEqual(self.listTexts(), [])
        self.assertNotCapped(FULL - 1)

    def test_a_listed_game_that_cannot_be_parsed_counts_for_a_full_list(self):
        parse = tools.parseGameData

        async def parseOrFail(game):
            if game['gameId'] == gameId(3):
                raise KeyError('secret')
            return await parse(game)

        self.patch(tools, 'parseGameData', parseOrFail)
        self.show(*december(FULL))
        self.assertEqual(len(self.rows()), FULL - 1)
        self.assertEqual(self.listTexts(), ["Could not show 1 of the listed games."])
        self.assertCapped(FULL - 1)


class LeftOutTest(SeasonViewsCase):
    """the texts of an OP.GG sample name exactly the games it leaves out"""

    def games(self):
        """an ARAM game, an unknown mode, a custom game, a normal game and the two fixture games"""
        return [listedGame(1, "2026-12-19T20:00:00+09:00", gameType="ARAM", gameMap="HOWLING_ABYSS",
                           champion=CHAMPIONS[3], position=None, score=6.1, rank=4),
                listedGame(2, "2026-12-19T18:00:00+09:00", gameType="SOMETHING_NEW",
                           champion=CHAMPIONS[1], position="JUNGLE", score=5.5, rank=5),
                listedGame(3, "2026-12-19T16:00:00+09:00", gameType="CUSTOM",
                           champion=CHAMPIONS[4], score=5.0, rank=6),
                listedGame(4, "2026-12-19T14:00:00+09:00", gameType="NORMAL", position="MID"),
                FIRST, OTHER]

    def test_an_other_mode_game_and_a_custom_game_are_left_out_and_named(self):
        self.show(*self.games())
        rows = self.rows()
        self.assertEqual([row.gameId for row in rows],
                         [gameId(1), gameId(2), gameId(3), gameId(4), SOLO, SECOND])
        self.assertEqual((rows[1].game['name'], rows[1].game['queueId'], rows[2].game['queueId']),
                         ("Other mode", 0, 0))
        style, champions = self.views()
        # all six games are in the sample; the two without a queue are not counted
        self.assertEqual(([game['gameId'] for game in style.games],
                          [game['gameId'] for game in style.games if game['custom']]),
                         ([row.gameId for row in rows], [gameId(2), gameId(3)]))
        self.assertEqual((style.profile()['summary']['games'],
                          champions.profile()['total']['games']), (4, 4))
        self.assertEqual({row['championId'] for row in champions.profile()['champions']},
                         {CHAMPIONS[3][0], CHAMPIONS[0][0]})

        styleTexts, championTexts = self.texts()
        self.assertEqual(style.headerTip().split("\n"), [OPGG_HEADER, FILTER_LINE])
        self.assertEqual(startingWith(styleTexts, "Sample:"), [style.headerTip()])
        self.assertEqual(startingWith(styleTexts, "Games in the sample."), [OPGG_GAMES])
        self.assertEqual(startingWith(championTexts, "Games played, wins and losses."),
                         [OPGG_COLUMN + "\nClick to sort."])
        # every text about what is not counted names the "Other mode" games
        for text in styleTexts + championTexts:
            if "Remakes" in text:
                self.assertIn('"Other mode" games are not counted', text)

    def test_the_recent_score_tile_names_the_games_without_a_queue_it_leaves_out(self):
        """six rows with a score: the tile counts the four that have a queue, and says so"""
        self.show(*self.games())
        rows = self.rows()
        self.assertEqual([row.game['queueId'] for row in rows], [450, 0, 0, 400, 420, 440])
        self.assertNotIn(None, [row.game['opScore'] for row in rows])
        view = self.page.playStyleView
        self.assertEqual(view.source, 'opgg')
        texts = painted(view)
        self.assertIn("Recent score", texts)
        self.assertIn("last 4 games", texts)
        tips = playStyleTips(view)
        self.assertEqual([tip.split("\n") for tip in startingWith(tips, "From the recent games")],
                         [[RECENT_TIP, OPGG_NO_QUEUE, OPGG_BADGES]])
        self.assertEqual([tip.split("\n") for tip in startingWith(tips, "MVP: best score")],
                         [[BADGE_TIP, OPGG_NO_QUEUE, OPGG_BADGES]])
        # the sentence is in these two tooltips and nowhere else
        self.assertEqual(len([text for text in texts + tips if OPGG_NO_QUEUE in text]), 2)

    def test_a_badge_of_a_game_without_a_queue_is_not_in_the_counts_of_the_tile(self):
        """the best score of an "Other mode" game: the row has the badge, the tile counts none"""
        games = self.games()
        games[1] = listedGame(2, "2026-12-19T18:00:00+09:00", gameType="SOMETHING_NEW",
                              champion=CHAMPIONS[1], position="JUNGLE", result="WIN", score=9.4,
                              rank=1)
        self.show(*games)
        row = self.rows()[1]
        self.assertEqual((row.game['name'], row.game['queueId'], row.game['badge']),
                         ("Other mode", 0, 'MVP'))
        self.assertEqual(row.tags, [("MVP", mock.ANY)])
        view = self.page.playStyleView
        texts = painted(view)
        self.assertIn("last 4 games", texts)
        self.assertIn("MVP ×0", texts)
        self.assertIn("SVP ×0", texts)
        badgeTip, = startingWith(playStyleTips(view), "MVP: best score")
        self.assertEqual(badgeTip.split("\n"), [BADGE_TIP, OPGG_NO_QUEUE, OPGG_BADGES])

    def test_the_champions_view_also_leaves_out_arena(self):
        self.show(ARENA_GAME, *self.games())
        style, champions = self.views()
        self.assertEqual(self.rows()[0].gameId, ARENA[0])
        self.assertEqual((style.profile()['summary']['games'],
                          champions.profile()['total']['games']), (5, 4))
        self.assertEqual(champions.columnTip('games'), OPGG_COLUMN + "\nClick to sort.")

    def test_a_sample_of_games_the_champions_view_leaves_out(self):
        """an Arena game and an unknown mode: the Play style view counts the Arena game"""
        self.show(ARENA_GAME, self.games()[1])
        style, champions = self.views()
        self.assertEqual((style.state, style.profile()['summary']['games'], champions.state),
                         ('ready', 1, 'empty'))
        self.assertEqual(painted(champions)[1:], list(OPGG_NOTHING_COUNTED))


class BadgeCountTest(SeasonViewsCase):
    """the badge counts of an OP.GG page"""

    # the fixture game seen from the page of its best loser: the list gives this player the
    # 10th place of the game, the full game gives the SVP badge
    VIEWER = "opgg:na:Player Four#TEST"

    def loadViewer(self):
        self.opgg.add(REGION, "Player Four", TAG,
                      *playerTexts("Player Four", detailPuuid("Player Four")))
        self.assertIs(self.load(self.VIEWER), True)

    def expand(self, gameId):
        async def go():
            self.page.toggleMatch(gameId)
            await self.page.detailTask

        run(go())

    def counts(self):
        """(the row's tags, the summary card's SVP count, the SVP count the tile paints)"""
        tile, = [text for text in painted(self.page.playStyleView) if text.startswith("SVP ×")]
        return self.rows()[0].tags, self.page.summaryCard.summary['svp'], tile

    def test_an_opened_game_that_gives_a_badge_is_counted_everywhere_at_once(self):
        self.loadViewer()
        self.assertEqual(self.counts(), ([("10th", mock.ANY)], 0, "SVP ×0"))
        asked = len(self.opgg.calls)

        self.expand(SOLO)

        # the full game was the only request: no reload painted the tile again
        self.assertEqual(len(self.opgg.calls), asked + 1)
        self.assertEqual(self.counts(), ([("SVP", mock.ANY)], 1, "SVP ×1"))
        self.assertIn("MVP ×0", painted(self.page.playStyleView))
        # the queue filters of the view count it too
        view = self.page.playStyleView
        view.setQueue(420)
        self.assertEqual(view.queueId, 420)
        self.assertIn("SVP ×1", painted(view))

    def test_an_opened_game_that_gives_no_badge_changes_no_count(self):
        self.show(FIRST, OTHER)
        self.assertEqual(self.counts(), ([("10th", mock.ANY)], 0, "SVP ×0"))
        self.expand(SOLO)
        self.assertEqual(self.counts(), ([("10th", mock.ANY)], 0, "SVP ×0"))

    def test_the_tooltips_of_the_counts_say_which_games_count(self):
        self.loadViewer()
        for name, act in (("from the list", lambda: None), ("a game opened", lambda: self.expand(SOLO))):
            with self.subTest(name):
                act()
                view = self.page.playStyleView
                self.assertEqual(view.source, 'opgg')
                texts = painted(view)
                tips = playStyleTips(view)
                self.assertIn("Recent score", texts)
                self.assertEqual(startingWith(tips, "From the recent games"),
                                 [RECENT_TIP + "\n" + OPGG_NO_QUEUE + "\n" + OPGG_BADGES])
                self.assertEqual(startingWith(tips, "MVP: best score"),
                                 [BADGE_TIP + "\n" + OPGG_NO_QUEUE + "\n" + OPGG_BADGES])


class FailedListTest(SeasonViewsCase):
    """a failed list request is named in the place of the empty state"""

    def assertListFailedShown(self):
        style, champions = self.views()
        self.assertEqual(self.listTexts(), [LIST_FAILED])
        # the number of recent games is not known
        self.assertEqual(self.page.recent20GamesLabel.text(), "Recent matches")
        self.assertEqual((style.state, champions.state), ('empty', 'empty'))
        self.assertEqual(painted(style)[1:], [LIST_FAILED])
        self.assertEqual(painted(champions)[1:], [LIST_FAILED])

    def test_both_views_say_that_the_matches_could_not_be_loaded(self):
        self.opgg.failure[opgg_source.MATCHES_TOOL] = 500
        self.assertIs(self.load(), True)
        self.assertPagePainted()
        self.assertListFailedShown()
        self.assertNoBar()

    def test_the_line_goes_when_the_list_arrives(self):
        page = self.page
        self.opgg.failure[opgg_source.MATCHES_TOOL] = 500
        self.assertIs(self.load(), True)
        self.assertListFailedShown()

        del self.opgg.failure[opgg_source.MATCHES_TOOL]
        run(page.refresh.__wrapped__(page, force=True))

        style, champions = self.views()
        self.assertEqual((style.state, champions.state), ('ready', 'ready'))
        self.assertEqual(page.recent20GamesLabel.text(), "Recent matches (Last 2 games)")
        styleTexts, championTexts = self.texts()
        self.assertNoText(LIST_FAILED, styleTexts + championTexts)

    def test_an_empty_list_after_a_failed_one_is_an_empty_list(self):
        page = self.page
        self.opgg.failure[opgg_source.MATCHES_TOOL] = 500
        self.assertIs(self.load(), True)
        self.assertListFailedShown()

        del self.opgg.failure[opgg_source.MATCHES_TOOL]
        self.opgg.add(REGION, NAME, TAG, matches=fixtureText("opgg_matches_empty.txt"))
        run(page.refresh.__wrapped__(page, force=True))

        style, champions = self.views()
        self.assertEqual(self.listTexts(), [NO_RECENT])
        self.assertEqual(page.recent20GamesLabel.text(), "Recent matches (Last 0 games)")
        self.assertEqual(painted(style)[1:], [NO_SAMPLE])
        self.assertEqual(painted(champions)[1:], [NO_GAMES, OPGG_HINT])

    def test_a_list_that_fails_on_a_refresh_takes_the_sample_away(self):
        """the page shown before had a sample; after the failed list its views name the failure"""
        page = self.page
        self.assertIs(self.load(), True)
        self.assertEqual(page.playStyleView.state, 'ready')

        self.opgg.failure[opgg_source.MATCHES_TOOL] = 500
        run(page.refresh.__wrapped__(page, force=True))

        self.assertEqual(self.rows(), [])
        self.assertListFailedShown()


class NotShownTest(SeasonViewsCase):
    """
    No listed game is in the sample and a listed game could not be shown: OP.GG did list a
    game, and whether the player has season games is not known. The list area and both
    views say only that the game could not be shown
    """

    def assertOnlyNotShown(self):
        style, champions = self.views()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.listTexts(), [NOT_SHOWN])
        self.assertEqual((style.state, champions.state), ('empty', 'empty'))
        self.assertEqual(painted(style)[1:], [NOT_SHOWN])
        self.assertEqual(painted(champions)[1:], [NOT_SHOWN])
        styleTexts, championTexts = self.texts()
        for line in (NO_RECENT, NO_SAMPLE, NO_GAMES, OPGG_HINT):
            self.assertNoText(line, self.listTexts() + styleTexts + championTexts)

    def test_the_only_listed_game_cannot_be_converted(self):
        self.show(changed(FIRST, BAD))
        self.assertPagePainted()
        self.assertOnlyNotShown()
        self.assertNoBar()

    def test_the_only_listed_game_cannot_be_parsed(self):
        async def fail(game):
            raise KeyError('secret')

        self.patch(tools, 'parseGameData', fail)
        self.show(FIRST)
        self.assertOnlyNotShown()

    def test_a_filter_keeps_its_own_line(self):
        """with a mode chosen, the line of that mode stands above the line of the game"""
        page = self.show(changed(FIRST, BAD))
        page.queueFilter.setCurrentItem('420')
        self.assertEqual(self.listTexts(), ["No matches in this mode", NOT_SHOWN])

    def test_a_remake_beside_the_game(self):
        """the Champions view has the remake as its sample; the Play style view names the game"""
        self.show(changed(FIRST, (PLAYED, REMADE)), changed(OTHER, BAD))
        style, champions = self.views()
        self.assertEqual(self.listTexts(), [NOT_SHOWN])
        self.assertEqual(painted(style)[1:], [NOT_SHOWN])
        self.assertEqual(painted(champions)[1:], list(OPGG_NOTHING_COUNTED))

    def test_a_counted_game_beside_the_game(self):
        """the views have a sample: the line stays in the list area alone"""
        self.show(FIRST, changed(OTHER, BAD))
        style, champions = self.views()
        self.assertEqual(self.listTexts(), [NOT_SHOWN])
        self.assertEqual((style.state, champions.state), ('ready', 'ready'))
        styleTexts, championTexts = self.texts()
        self.assertNoText(NOT_SHOWN, styleTexts + championTexts)

    def test_the_line_goes_when_opgg_lists_no_game(self):
        page = self.page
        self.show(changed(FIRST, BAD))
        self.assertOnlyNotShown()

        self.opgg.add(REGION, NAME, TAG, matches=fixtureText("opgg_matches_empty.txt"))
        run(page.refresh.__wrapped__(page, force=True))

        style, champions = self.views()
        self.assertEqual(self.listTexts(), [NO_RECENT])
        self.assertEqual(painted(style)[1:], [NO_SAMPLE])
        self.assertEqual(painted(champions)[1:], [NO_GAMES, OPGG_HINT])


if __name__ == '__main__':
    unittest.main()
