"""The texts of the Career page's Play style and Champions views for a sample from OP.GG.

A sample from OP.GG is the listed games (at most 20) played since January 1, with no patch
filter. OP.GG gives a kill participation for every game but an Arena game, and no vision
score, team damage share, lane lead or lane opponent. A game of a mode Seraphine does not
know ("Other mode" on the Overview list) has no queue and is left out like a custom game.
From the list a game has its MVP / SVP badge only as the best score of the whole game. A
text that is not true for such a sample has an OP.GG case, and a client sample keeps its
text:

- Play style: the header tooltip, the Games tile tooltip, the Kill participation tile, the
  two tooltips of the Recent score tile.
- Champions: the Games column tooltip, the hints of the empty state, and the tooltip of a
  Summoner's Rift column on a row without a Summoner's Rift game.
- Both views show one given line in the place of their empty state (the page gives it when
  the list request failed).
- The Recent score tile counts the badges again when a recent game got its badge.
- Nothing either view paints or shows as a tooltip for an OP.GG sample names what the
  sample does not have.
- The two views of an OP.GG page (the fixture answers of tests/test_career_opgg.py) show
  the OP.GG texts and are never left in the loading state.

No test makes a network request or reads the clock for a text it compares.
"""
import asyncio
import itertools
import os
import re
import sys
import unittest
from datetime import timedelta
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication

from app.components import champion_stats_widget, paint, play_style_widget
from app.components.champion_stats_widget import ChampionStatsView
from app.components.play_style_widget import PlayStyleView
from app.lol import champion_stats, play_style, season_stats
from tests.test_career_opgg import OpggPageCase
from tests.test_opgg_source import ARENA, NAME, REGION, SECOND, SOLO, TAG, fixtureText
from tests.test_play_style import MONDAY, ms

CLIENT_SOURCES = ('match', 'sgp', 'lcu', '')

# Play style, header tooltip: its first line, then the lines every sample shares
OPGG_HEADER = ("Sample: the listed games played since January 1, newest first. Remakes, "
               "custom games (practice tool, custom lobbies) and \"Other mode\" games are not "
               "counted.")
CLIENT_HEADER = ("Season sample: games since January 1 on the current major patch, newest "
                 "first. Remakes and custom games (practice tool, custom lobbies) are not "
                 "counted, so the count can be lower than the Performance panel's season "
                 "games.")
CAP_LINE = "The sample stops at the newest %d games, so older season games are not included."
FILTER_LINE = "The filter only re-groups this sample by queue."
# Play style, Games tile tooltip
OPGG_GAMES = ("Games in the sample. Remakes, custom games (practice tool, custom lobbies) "
              "and \"Other mode\" games are not counted.")
CLIENT_GAMES = ("Games in the sample. Remakes and custom games (practice tool, custom "
                "lobbies) are not counted, so this can be lower than the Performance panel's "
                "season games.")
# Play style, Kill participation tile
KP_TIP = "(Kills + assists) / your team's kills, averaged over %d games."
LCU_KP_TIP = ("(Kills + assists) / your team's kills, averaged over the games that have full "
              "team data (%d of %d games). The match list of this server only has your own "
              "stats, so the rest is not known.")
ARENA_NOTE = " Arena games are not counted."
# Play style, Recent score tile: the tile's own tooltip and the one of the two badge counts
RECENT_TIP = ("From the recent games listed on Overview (not the season sample): the 0-10 game "
              "score of each game, MVP (best score of the winning team) and SVP (best score of "
              "the losing team).")
BADGE_TIP = "MVP: best score of the winning team. SVP: best score of the losing team."
OPGG_BADGES = ("From OP.GG's list a game counts only when you had the best score of the whole "
               "game; other games count once you open them.")
# the tile and its two badge counts leave out the rows without a queue
OPGG_NO_QUEUE = "Custom games and \"Other mode\" games are not counted."
# Champions, Games column tooltip
OPGG_COLUMN = ("Games played, wins and losses. Remakes, custom games, Arena and \"Other mode\" "
               "games are not counted.")
CLIENT_COLUMN = "Games played, wins and losses. Remakes, custom games and Arena are not counted."
# Champions, empty state
NO_GAMES = "No season games yet."
OPGG_HINT = "Listed games played since January 1 show up here."
CLIENT_HINT = "Games played since January 1 on the current patch show up here."
NOTHING_COUNTED = ("No season games to show here.",
                   "Remakes, custom games and Arena are not counted in this view.")
OPGG_NOTHING_COUNTED = ("No season games to show here.",
                        "Remakes, custom games, Arena and \"Other mode\" games are not counted "
                        "in this view.")
# the line the page gives both views when the list request of an OP.GG page failed
LIST_FAILED = "Could not load the matches from OP.GG."
# Champions, cell tooltips
SMALL_NOTE = ("Small sample: fewer than %d games, the numbers say little."
              % champion_stats.MIN_GAMES)

# What a sample from OP.GG does not have or is not, as the words a text would name it with
ABSENT = (r"\bpatch\b", r"performance panel", r"this server", r"team data", r"full game data",
          r"ranked games", r"lane opponent", r"matchup", r"lane lead", r"laning", r"vision",
          r"\bwards?\b", r"team damage", r"team's damage", r"multi-kill", r"\bdouble\b",
          r"not available", r"\bloading\b")

ROLES = {1: ['mage'], 2: ['assassin'], 3: ['marksman'], 4: ['support'], 7: ['tank'],
         8: ['fighter']}
NAMES = {1: "Ahri", 2: "Zed", 3: "Jinx", 4: "Lulu", 7: "Ornn", 8: "Jax"}
# rows of the Overview list, as far as the Recent score tile reads them
RECENT = [{'queueId': 420, 'remake': False, 'opScore': 4.0 + i,
           'badge': 'MVP' if i == 2 else None} for i in range(5)]

_ids = itertools.count(1)


def opggGame(champ=1, win=True, queue=420, mapId=11, pos='MIDDLE', team=100, hour=0, score=6.0):
    """
    One game in the shape of opgg_source.seasonStats: a kill participation and a score unless
    it is an Arena game, and None for what OP.GG does not give
    """
    arena = queue in play_style.ARENA_QUEUES
    return {
        'championId': champ, 'teamId': team, 'damage': 24000, 'gold': 12000, 'cs': 180,
        'vision': None, 'doubleKills': None, 'tripleKills': None, 'quadraKills': None,
        'pentaKills': None, 'wardsPlaced': 8, 'wardsKilled': None, 'controlWards': 2,
        'position': pos, 'filterParticipants': [], 'custom': False, 'mapId': mapId,
        'opponentId': None, 'laneLead': None, 'score': None if arena else score,
        'damageShare': None, 'gameId': next(_ids), 'queueId': queue,
        'timeStamp': ms(MONDAY + timedelta(hours=hour)), 'version': None, 'kills': 5,
        'deaths': 3, 'assists': 7, 'win': win, 'remake': False, 'durationSecs': 1800,
        'kp': None if arena else 0.5,
    }


def clientGame(**fields):
    """the same game from a client's full game data: every field OP.GG leaves out is there"""
    game = opggGame(**fields)
    arena = game['queueId'] in play_style.ARENA_QUEUES
    game.update(vision=30, wardsKilled=3, doubleKills=1, tripleKills=0, quadraKills=0,
                pentaKills=0, version=16, damageShare=None if arena else 0.25,
                laneLead=None if game['position'] is None else True,
                opponentId=None if game['position'] is None else 50)
    return game


def sample(game=opggGame):
    """
    17 games that fill every section the two views have for an OP.GG sample: 14 ranked games
    on four champions, one ARAM game on a fifth and two Arena games on a sixth
    """
    games = [game(champ=i % 4 + 1, win=i % 3 != 0, queue=440 if i % 4 == 0 else 420,
                  pos='TOP' if i % 5 == 0 else 'MIDDLE', team=200 if i % 2 else 100, hour=5 * i)
             for i in range(14)]
    games.append(game(champ=7, queue=450, mapId=12, pos=None, hour=3))
    games += [game(champ=8, queue=1700, mapId=30, pos=None, hour=40 + i) for i in range(2)]
    return games


def playStyleView(games, source, capped=True):
    view = PlayStyleView()
    view.resize(1600, 100)
    view.setSample(games, source, capped, ROLES, RECENT, NAMES)
    return view


def championsView(games, source, capped=True):
    view = ChampionStatsView()
    view.resize(1600, 100)
    view.setLoading()
    view.setSample(games, source, capped, NAMES)
    return view


class WholeText(QFontMetrics):
    """
    Font metrics that shorten no text. The tests read which texts a view paints; whether a
    text fits its place depends on the fonts of the platform the tests run on
    """

    def elidedText(self, text, *args):
        return text


def paintedTexts(view):
    """
    every string the view draws in one full repaint of its card, in drawing order, each one
    whole (see WholeText)
    """
    module = {PlayStyleView: play_style_widget, ChampionStatsView: champion_stats_widget}[type(view)]
    texts, errors = [], []
    real = paint.drawText

    def record(p, rect, string, *args, **kwargs):
        texts.append(string)
        return real(p, rect, string, *args, **kwargs)

    # the views draw with their own drawText name; drawRuns draws with the one of `paint`
    with mock.patch.object(paint, 'drawText', record), \
            mock.patch.object(module, 'drawText', record), \
            mock.patch.object(module, 'QFontMetrics', WholeText):
        if isinstance(view, PlayStyleView):
            view.resize(view.width(), view.layoutHeight(view.width()))
            view._dirty()
            # a Python error inside the paint event is printed, not raised: collect it
            with mock.patch.object(sys, 'excepthook', lambda *args: errors.append(args[1])), \
                    mock.patch.object(sys, 'unraisablehook',
                                      lambda hook: errors.append(hook.exc_value)):
                view.grab()
        else:
            view.renderWindow(0, view.height())
    if errors:
        raise errors[0]
    return texts


def playStyleTips(view):
    """the tooltips of the Play style card as it was last painted, in drawing order"""
    return [tip for _, tip, _ in view.tips]


def championsTips(view):
    """the tooltip of every cell of every row of the Champions table"""
    tips = [view.tipText((i, key)) for i in range(len(view.rows()))
            for key, _, _ in view.columns(view.width())]
    if view.hiddenColumns():
        tips.append(view.hiddenTip())
    return [tip for tip in tips if tip]


def tileTexts(texts, title):
    """(value, sub-line) painted under the title of a Play style tile"""
    below = [text for text in texts[texts.index(title) + 1:] if text != "?"]
    return below[0], below[1]


def startingWith(tips, start):
    return [tip for tip in tips if tip.startswith(start)]


class _ViewCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])


class PlayStyleTextTest(_ViewCase):

    def test_the_header_tooltip_of_an_opgg_sample(self):
        games = sample()
        view = playStyleView(games, 'opgg')
        self.assertEqual(view.headerTip().split("\n"),
                         [OPGG_HEADER, CAP_LINE % len(games), FILTER_LINE])
        # it is the tooltip of the painted title line
        paintedTexts(view)
        self.assertEqual(playStyleTips(view)[0], view.headerTip())
        # a sample that is not capped has no cap line
        view.setSample(games, 'opgg', False)
        self.assertEqual(view.headerTip().split("\n"), [OPGG_HEADER, FILTER_LINE])

    def test_the_header_tooltip_of_a_client_sample(self):
        games = sample(clientGame)
        for source in CLIENT_SOURCES:
            with self.subTest(source=source):
                # a view that showed an OP.GG sample before shows the client's text again
                view = playStyleView(sample(), 'opgg')
                paintedTexts(view)
                view.setSample(games, source, True)
                self.assertEqual(view.headerTip().split("\n"),
                                 [CLIENT_HEADER, CAP_LINE % len(games), FILTER_LINE])
                paintedTexts(view)
                self.assertEqual(playStyleTips(view)[0], view.headerTip())
                view.setSample(games, source, False)
                self.assertEqual(view.headerTip().split("\n"), [CLIENT_HEADER, FILTER_LINE])

    def test_the_games_tile_tooltip(self):
        view = playStyleView(sample(), 'opgg')
        paintedTexts(view)
        self.assertEqual(startingWith(playStyleTips(view), "Games in the sample."), [OPGG_GAMES])
        for source in CLIENT_SOURCES:
            with self.subTest(source=source):
                view.setSample(sample(clientGame), source, True)
                paintedTexts(view)
                self.assertEqual(startingWith(playStyleTips(view), "Games in the sample."),
                                 [CLIENT_GAMES])

    def test_the_kill_participation_tile(self):
        """15 of the 17 games have a kill participation: the two others are Arena games"""
        view = playStyleView(sample(), 'opgg')
        texts = paintedTexts(view)
        self.assertEqual(view.profile()['summary']['games'], 17)
        self.assertEqual(tileTexts(texts, "Kill participation"), ("50%", "15 games"))
        self.assertEqual(startingWith(playStyleTips(view), "(Kills + assists)"),
                         [KP_TIP % 15 + ARENA_NOTE])
        # without an Arena game the tile counts every game
        view.setSample(sample()[:14], 'opgg', True)
        texts = paintedTexts(view)
        self.assertEqual(tileTexts(texts, "Kill participation"), ("50%", "14 games"))
        self.assertEqual(startingWith(playStyleTips(view), "(Kills + assists)"),
                         [KP_TIP % 14 + ARENA_NOTE])

        tips = {'match': KP_TIP % 15, 'sgp': KP_TIP % 15, '': KP_TIP % 15,
                'lcu': LCU_KP_TIP % (15, 17)}
        for source in CLIENT_SOURCES:
            with self.subTest(source=source):
                view.setSample(sample(clientGame), source, True)
                texts = paintedTexts(view)
                self.assertEqual(tileTexts(texts, "Kill participation"),
                                 ("50%", "15 games with team data"))
                self.assertEqual(startingWith(playStyleTips(view), "(Kills + assists)"),
                                 [tips[source]])
                view.setSample(sample(clientGame)[:14], source, True)
                self.assertEqual(tileTexts(paintedTexts(view), "Kill participation"),
                                 ("50%", "14 games"))

    def test_the_recent_score_tooltips(self):
        """an OP.GG sample says which games its badge counts hold; a client sample does not"""
        view = playStyleView(sample(), 'opgg')
        paintedTexts(view)
        tips = playStyleTips(view)
        self.assertEqual([tip.split("\n") for tip in startingWith(tips, "From the recent games")],
                         [[RECENT_TIP, OPGG_NO_QUEUE, OPGG_BADGES]])
        self.assertEqual([tip.split("\n") for tip in startingWith(tips, "MVP: best score")],
                         [[BADGE_TIP, OPGG_NO_QUEUE, OPGG_BADGES]])
        for source in CLIENT_SOURCES:
            with self.subTest(source=source):
                view.setSample(sample(clientGame), source, True)
                paintedTexts(view)
                tips = playStyleTips(view)
                self.assertEqual(startingWith(tips, "From the recent games"), [RECENT_TIP])
                self.assertEqual(startingWith(tips, "MVP: best score"), [BADGE_TIP])
                self.assertEqual([tip for tip in tips if "OP.GG" in tip or "Other mode" in tip],
                                 [])

    def test_the_recent_score_tile_leaves_out_a_game_without_a_queue(self):
        """what the sentence of the two tooltips says: such a row adds no score and no badge"""
        noQueue = {'queueId': 0, 'remake': False, 'opScore': 9.5, 'badge': 'SVP'}
        view = PlayStyleView()
        view.resize(1600, 100)
        view.setSample(sample(), 'opgg', False, ROLES, RECENT + [noQueue], NAMES)
        texts = paintedTexts(view)
        self.assertIn("last %d games" % len(RECENT), texts)
        self.assertIn("MVP ×1", texts)
        self.assertIn("SVP ×0", texts)
        # the best score is the best of RECENT, not the 9.5 of the row without a queue
        self.assertEqual(view.profile()['recent']['best'], max(game['opScore'] for game in RECENT))

    def test_the_recent_score_tile_counts_a_badge_a_game_got_later(self):
        recent = [dict(game) for game in RECENT]
        view = PlayStyleView()
        view.resize(1600, 100)
        view.setSample(sample(), 'opgg', False, ROLES, recent, NAMES)
        texts = paintedTexts(view)
        self.assertIn("MVP ×1", texts)
        self.assertIn("SVP ×0", texts)
        view.setQueue(420)

        recent[0]['badge'] = 'SVP'
        view.refreshRecent()

        # the queue filter stays, and every filter counts the new badge
        self.assertEqual(view.queueId, 420)
        for queueId in (420, None):
            view.setQueue(queueId)
            texts = paintedTexts(view)
            self.assertIn("MVP ×1", texts)
            self.assertIn("SVP ×1", texts)
            self.assertNotIn("SVP ×0", texts)
        # a view without a sample has nothing to count
        for empty in (view.setEmpty, view.setLoading):
            empty()
            view.refreshRecent()
            self.assertEqual(view.profiles, {})

    def test_a_given_line_takes_the_place_of_the_empty_state(self):
        view = playStyleView(sample(), 'opgg')
        view.setEmpty(LIST_FAILED)
        self.assertEqual(view.state, 'empty')
        self.assertEqual(paintedTexts(view)[1:], [LIST_FAILED])
        # the next state of the view does not keep the line
        for name, following in (("no sample", view.setEmpty),
                                ("a sample without games", lambda: view.setSample([], 'opgg')),
                                ("loading", view.setLoading)):
            with self.subTest(name):
                view.setEmpty(LIST_FAILED)
                following()
                self.assertIsNone(view.notice)
                self.assertNotIn(LIST_FAILED, paintedTexts(view))
        view.setEmpty(LIST_FAILED)
        view.setSample(sample(), 'opgg')
        self.assertEqual((view.state, view.notice), ('ready', None))
        self.assertNotIn(LIST_FAILED, paintedTexts(view))


class ChampionsTextTest(_ViewCase):

    def test_the_games_column_tooltip(self):
        view = championsView(sample(), 'opgg')
        self.assertEqual(view.columnTip('games').split("\n"), [OPGG_COLUMN, "Click to sort."])
        header = next(i for i, row in enumerate(view.rows()) if row[2] == 'header')
        self.assertEqual(view.tipText((header, 'games')), view.columnTip('games'))
        for source in CLIENT_SOURCES:
            with self.subTest(source=source):
                view.setSample(sample(clientGame), source, True)
                self.assertEqual(view.columnTip('games').split("\n"),
                                 [CLIENT_COLUMN, "Click to sort."])

    def test_a_given_line_takes_the_place_of_the_two_lines(self):
        view = championsView(sample(), 'opgg')
        view.setEmpty('opgg', LIST_FAILED)
        self.assertEqual((view.state, view.emptyTexts()), ('empty', (LIST_FAILED, None)))
        self.assertEqual(paintedTexts(view)[1:], [LIST_FAILED])
        # the next state of the view does not keep the line
        for name, following, texts in (
                ("no sample", lambda: view.setEmpty('opgg'), (NO_GAMES, OPGG_HINT)),
                ("no sample of a client", view.setEmpty, (NO_GAMES, CLIENT_HINT)),
                ("a sample without games", lambda: view.setSample([], 'opgg'),
                 (NO_GAMES, OPGG_HINT)),
                ("loading", view.setLoading, ("Loading the season sample...", None))):
            with self.subTest(name):
                view.setEmpty('opgg', LIST_FAILED)
                following()
                self.assertIsNone(view.notice)
                self.assertEqual(view.emptyTexts(), texts)
                self.assertNotIn(LIST_FAILED, paintedTexts(view))
        view.setEmpty('opgg', LIST_FAILED)
        view.setSample(sample(), 'opgg')
        self.assertEqual((view.state, view.notice), ('ready', None))
        self.assertNotIn(LIST_FAILED, paintedTexts(view))

    def test_the_empty_hint_of_an_opgg_sample(self):
        for name, empty in (("a sample without games", lambda v: v.setSample([], 'opgg', True)),
                            ("no sample", lambda v: v.setEmpty('opgg'))):
            with self.subTest(name):
                # a client sample was shown before
                view = championsView(sample(clientGame), 'match')
                paintedTexts(view)
                empty(view)
                self.assertEqual((view.state, view.emptyTexts()),
                                 ('empty', (NO_GAMES, OPGG_HINT)))
                # the title line, then the two lines of the empty state
                self.assertEqual(paintedTexts(view)[1:], [NO_GAMES, OPGG_HINT])

    def test_the_empty_hint_of_a_client_sample(self):
        for source in CLIENT_SOURCES:
            with self.subTest(source=source):
                # an OP.GG sample was shown before
                view = championsView(sample(), 'opgg')
                paintedTexts(view)
                view.setSample([], source)
                self.assertEqual((view.state, view.emptyTexts()),
                                 ('empty', (NO_GAMES, CLIENT_HINT)))
                self.assertEqual(paintedTexts(view)[1:], [NO_GAMES, CLIENT_HINT])

    def test_an_empty_state_without_a_source_has_the_client_hint(self):
        """setEmpty() names no source: nothing an OP.GG sample left behind picks the hint"""
        for name, before in (("an OP.GG sample", lambda v: v.setSample(sample(), 'opgg', True)),
                             ("an empty OP.GG sample", lambda v: v.setSample([], 'opgg', True)),
                             ("an empty OP.GG state", lambda v: v.setEmpty('opgg'))):
            with self.subTest(name):
                view = ChampionStatsView()
                view.resize(1600, 100)
                before(view)
                self.assertEqual(view.source, 'opgg')
                view.setEmpty()
                self.assertEqual((view.source, view.state, view.emptyTexts()),
                                 ("", 'empty', (NO_GAMES, CLIENT_HINT)))
                self.assertEqual(paintedTexts(view)[1:], [NO_GAMES, CLIENT_HINT])

    def test_a_sample_with_nothing_this_view_counts_keeps_its_two_lines(self):
        """an Arena game alone: the second line names what the view leaves out of that sample"""
        for source in ('opgg',) + CLIENT_SOURCES:
            with self.subTest(source=source):
                view = championsView([opggGame(queue=1700, mapId=30, pos=None)], source)
                lines = OPGG_NOTHING_COUNTED if source == 'opgg' else NOTHING_COUNTED
                self.assertEqual((view.state, view.emptyTexts()), ('empty', lines))
                self.assertEqual(paintedTexts(view)[1:], list(lines))

    def championRow(self, view, championId):
        return next(i for i, row in enumerate(view.rows())
                    if row[2] == 'champ' and row[3]['championId'] == championId)

    def test_a_rift_column_of_a_row_without_a_rift_game(self):
        """Ornn was played in one ARAM game: his Damage, CS and Gold cells have no figure"""
        titles = (('damage', "Damage"), ('cs', "CS"), ('gold', "Gold"))
        view = championsView(sample(), 'opgg')
        ornn = self.championRow(view, 7)
        for key, title in titles:
            with self.subTest(key=key):
                self.assertEqual(view.cellTexts(key, view.rows()[ornn][3])[0], "--")
                self.assertEqual(view.tipText((ornn, key)).split("\n"),
                                 ["Ornn", f"{title}: Summoner's Rift games only.", SMALL_NOTE])
        # a row with Summoner's Rift games keeps its figure and the games it is over
        ahri = self.championRow(view, 1)
        self.assertEqual(view.tipText((ahri, 'damage')).split("\n"),
                         ["Ahri", "Damage per minute: 800", "over 4 games"])

        # a score that OP.GG did not give is not known
        view.setSample([opggGame(champ=1, score=None), opggGame(champ=2)], 'opgg', True)
        self.assertEqual(view.tipText((self.championRow(view, 1), 'score')).split("\n"),
                         ["Ahri", "Score: not known for these games", SMALL_NOTE])

        for source in CLIENT_SOURCES:
            view = championsView(sample(clientGame), source)
            ornn = self.championRow(view, 7)
            for key, title in titles:
                with self.subTest(source=source, key=key):
                    self.assertEqual(view.tipText((ornn, key)).split("\n"),
                                     ["Ornn", f"{title}: not known for these games", SMALL_NOTE])


class EveryTextTest(_ViewCase):
    """nothing a view paints or shows as a tooltip for an OP.GG sample names what it lacks"""

    def assertNothingAbsent(self, texts):
        self.assertTrue(texts)
        for text in texts:
            for words in ABSENT:
                self.assertIsNone(re.search(words, text, re.IGNORECASE), (words, text))

    def test_the_play_style_view(self):
        view = playStyleView(sample(), 'opgg')
        texts = paintedTexts(view)
        # every section an OP.GG sample fills is painted, the two it cannot fill are not
        for title in ("Games", "Win rate", "KDA", "Play time", "Champion pool",
                      "Kill participation", "Damage / min", "CS / min", "Gold / min",
                      "Positions", "Champion focus", "Sides", "Classes", "Recent score",
                      "Activity"):
            self.assertIn(title, texts)
        for title in ("Vision / min", "Team damage share"):
            self.assertNotIn(title, texts)
        self.assertEqual(play_style.headline(view.profile()),
                         {'position': 'MIDDLE', 'class': None, 'championId': 1,
                          'championShare': 4 / 17})
        self.assertNothingAbsent(texts + playStyleTips(view))
        for queueId in (420, 440):
            view.setQueue(queueId)
            self.assertEqual(view.queueId, queueId)
            self.assertNothingAbsent(paintedTexts(view) + playStyleTips(view))

        # the empty states of an OP.GG page
        for empty in (lambda: view.setSample([], 'opgg', True), view.setEmpty):
            empty()
            self.assertEqual(view.state, 'empty')
            texts = paintedTexts(view)
            self.assertEqual(texts[1:], ["No season games to analyse yet."])
            self.assertNothingAbsent(texts)

    def test_the_champions_view(self):
        view = championsView(sample(), 'opgg')
        self.assertEqual([key for key, _, _ in view.columns(view.width())],
                         ['champion', 'games', 'winRate', 'kda', 'kp', 'score', 'damage', 'cs',
                          'gold'])
        # no champion can be opened: there is no lane opponent
        for championId in NAMES:
            view.toggleExpanded(championId)
        self.assertEqual([row[2] for row in view.rows()], ['header', 'total'] + ['champ'] * 5)
        self.assertIsNone(view.note())
        self.assertNothingAbsent(paintedTexts(view) + championsTips(view))
        for queueId in (420, 440):
            view.setQueue(queueId)
            self.assertEqual(view.queueId, queueId)
            self.assertNothingAbsent(paintedTexts(view) + championsTips(view))

        # too narrow for every column: the note of the title line and the longer tooltips
        view.resize(520, 100)
        view.setQueue(None)
        self.assertTrue(view.hiddenColumns())
        self.assertNothingAbsent(paintedTexts(view) + championsTips(view))

        # the empty states of an OP.GG page
        for empty in (lambda: view.setSample([], 'opgg', True), lambda: view.setEmpty('opgg'),
                      lambda: view.setSample(sample()[-2:], 'opgg', True)):
            empty()
            self.assertEqual(view.state, 'empty')
            self.assertNothingAbsent(paintedTexts(view))

    def test_the_check_finds_the_client_texts(self):
        """the same check fails on a client sample, whose texts name what OP.GG lacks"""
        for view, tips in ((playStyleView(sample(clientGame), 'match'), playStyleTips),
                           (championsView(sample(clientGame), 'match'), championsTips)):
            with self.subTest(view=type(view).__name__):
                texts = paintedTexts(view)
                with self.assertRaises(AssertionError):
                    self.assertNothingAbsent(texts + tips(view))


class OpggPageTextTest(OpggPageCase):
    """the two views of an OP.GG page, fed by the page from the fixture answers"""

    def assertNothingAbsent(self, texts):
        EveryTextTest.assertNothingAbsent(self, texts)

    def test_the_sample_of_the_page_has_the_shape_these_tests_build(self):
        self.load()
        real, built = self.page.playStyleView.games[0], opggGame()
        self.assertEqual(sorted(real), sorted(built))
        self.assertEqual({key for key, value in real.items() if value is None},
                         {key for key, value in built.items() if value is None})

    def test_the_play_style_view_of_an_opgg_page(self):
        self.load()
        view = self.page.playStyleView
        self.assertEqual((view.source, view.state), ('opgg', 'ready'))
        lines = view.headerTip().split("\n")
        self.assertEqual((lines[0], lines[-1]), (OPGG_HEADER, FILTER_LINE))

        view.resize(1600, 100)
        texts = paintedTexts(view)
        tips = playStyleTips(view)
        self.assertEqual(tips[0], view.headerTip())
        self.assertEqual(startingWith(tips, "Games in the sample."), [OPGG_GAMES])
        self.assertEqual(view.rateKeys(view.profile()), ['kp', 'damage', 'cs', 'gold'])
        self.assertEqual(tileTexts(texts, "Kill participation"), ("38%", "2 games"))
        self.assertEqual(startingWith(tips, "(Kills + assists)"), [KP_TIP % 2 + ARENA_NOTE])
        self.assertNothingAbsent(texts + tips)

    def test_the_kill_participation_tile_of_a_page_with_an_arena_game(self):
        arena, both = fixtureText("opgg_matches_arena.txt"), fixtureText("opgg_matches.txt")
        start, end = arena.index('GameHistory("'), both.index('GameHistory("')
        self.opgg.add(REGION, NAME, TAG, matches=both[:end]
                      + arena[start:arena.index('),GameHistory("') + 2] + both[end:])
        self.load()
        self.assertEqual([row.gameId for row in self.rows()], [ARENA[0], SOLO, SECOND])
        view = self.page.playStyleView
        profile = view.profile()
        self.assertEqual((profile['summary']['games'], profile['rates']['kpGames']), (3, 2))

        view.resize(1600, 100)
        texts = paintedTexts(view)
        tips = playStyleTips(view)
        self.assertEqual(tileTexts(texts, "Kill participation"), ("38%", "2 games"))
        self.assertEqual(startingWith(tips, "(Kills + assists)"), [KP_TIP % 2 + ARENA_NOTE])
        self.assertNothingAbsent(texts + tips)

    def test_the_champions_view_of_an_opgg_page(self):
        self.load()
        view = self.page.championsView
        self.assertEqual((view.source, view.state), ('opgg', 'ready'))
        view.resize(1600, 100)
        self.assertNothingAbsent(paintedTexts(view) + championsTips(view))

    def statesAtTheNextLoopTurn(self):
        """
        Makes each view's setLoading note the view's state at the next turn of the event
        loop, the first moment a paint could show it; returns the list the notes go to
        """
        seen = []
        for view in (self.page.playStyleView, self.page.championsView):
            def setLoading(*args, view=view, real=view.setLoading):
                real(*args)
                asyncio.get_running_loop().call_soon(
                    lambda: seen.append((type(view).__name__, view.state)))

            self.patch(view, 'setLoading', setLoading)
        return seen

    def test_the_views_of_an_opgg_page_are_never_left_loading(self):
        """the page gives both views their sample in the same turn that set them loading"""
        seen = self.statesAtTheNextLoopTurn()
        self.load()
        self.assertEqual(sorted(seen), [('ChampionStatsView', 'ready'), ('PlayStyleView', 'ready')])

    def test_nor_when_no_listed_game_is_of_this_season(self):
        self.load()
        newest = max(row.game['timeStamp'] for row in self.rows())
        self.patch(season_stats, 'seasonStart', lambda now=None: newest + 1)
        seen = self.statesAtTheNextLoopTurn()
        self.load()
        self.assertEqual(sorted(seen), [('ChampionStatsView', 'empty'), ('PlayStyleView', 'empty')])
        self.assertNothingAbsent(paintedTexts(self.page.playStyleView))


if __name__ == '__main__':
    unittest.main()
