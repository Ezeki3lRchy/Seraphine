"""LP of the season ranks on the Career rank cards (app/lol/peak_rank.py, opgg_history)."""
import asyncio
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QApplication

from app.common.signals import signalBus
from app.components import career_widgets
from app.lol import opgg_history, peak_rank, rank_history
from app.components.match_widgets import seasonRankTexts
from app.view import career_interface, game_info_interface
from tests.test_career_details import settle
from tests.test_career_load_seq import FakeConnector, info
from tests.test_premade_cards import player, team
from tests.test_saved_players_page import destroy

TEXT = """class LolGetSummonerProfile: data
class Data: summoner
class Summoner: current_season_high_tiers,previous_season_tiers
class CurrentSeasonHighTiers: season_id,rank_entries
class RankEntrie: game_type,high_rank_info
class HighRankInfo: tier,division,lp,created_at
class PreviousSeasonTier: season_id,rank_entries
class RankEntrie1: game_type,rank_info
class RankInfo: tier,division,lp,created_at
class RankEntrie2: game_type

LolGetSummonerProfile(Data(Summoner(CurrentSeasonHighTiers(33,[\
RankEntrie("SOLORANKED",HighRankInfo("GRANDMASTER",1,812,"2026-01-09T02:35:47+09:00")),\
RankEntrie("FLEXRANKED",HighRankInfo("DIAMOND",2,0,null)),\
RankEntrie("RANKED5S",HighRankInfo("MASTER",1,null,null)),RankEntrie("ARENA",HighRankInfo("GOLD",1,5,null)),\
RankEntrie("SOLORANKED",null)]),[\
PreviousSeasonTier(29,[RankEntrie1("SOLORANKED",RankInfo("GOLD",1,11,"2025-01-09T18:33:07+09:00")),RankEntrie1("FLEXRANKED",RankInfo("GOLD",2,22,"2025-01-09T18:33:07+09:00"))]),\
PreviousSeasonTier(31,[RankEntrie1("SOLORANKED",RankInfo("DIAMOND",1,62,"2026-01-08T18:44:00+09:00")),RankEntrie2("FLEXRANKED")]),\
PreviousSeasonTier(33,[RankEntrie1("SOLORANKED",RankInfo("IRON",4,1,"2026-01-08T18:44:00+09:00"))])])))"""
SINCE = 1767893747
NOW = SINCE + 300 * 86400


def entry(tier, division, lp, highest, highestDivision=''):
    return {'tier': tier, 'division': division, 'leaguePoints': lp,
            'highestTier': highest, 'highestDivision': highestDivision}


class SeasonHighsTextTest(unittest.TestCase):

    def test_highs_per_queue_without_incomplete_ones(self):
        self.assertEqual(opgg_history.seasonRanksFromText(TEXT, NOW), {
            'RANKED_SOLO_5x5': {'high': ('GRANDMASTER', '', 812), 'since': SINCE, 'last': ('DIAMOND', 'I', 62)},
            'RANKED_FLEX_SR': {'high': ('DIAMOND', 'II', 0), 'since': None}})
        with self.assertRaises(ValueError):
            opgg_history.seasonRanksFromText("class A: x\n\nA(1)")

    def test_last_season_is_not_an_older_season(self):
        def last(text, now=NOW):
            return opgg_history.seasonRanksFromText(text, now)['RANKED_SOLO_5x5'].get('last')

        self.assertEqual(last(TEXT, SINCE + 370 * 86400), ('DIAMOND', 'I', 62))
        self.assertIsNone(last(TEXT, SINCE + 390 * 86400))
        # unranked last season: OP.GG leaves that season out, and the newest one is a year older
        self.assertIsNone(last(TEXT.replace('PreviousSeasonTier(31,', 'PreviousSeasonTier(35,')))

    def test_an_unreadable_earlier_season_does_not_cost_the_highs(self):
        start = TEXT.index('PreviousSeasonTier(29,')
        for season in ('null', 'PreviousSeasonTier(null,[])', 'PreviousSeasonTier(31,[null])',
                       'PreviousSeasonTier(31,[RankEntrie1("SOLORANKED",RankInfo("DIAMOND",1,62,null))])'):
            with self.subTest(season=season):
                ranks = opgg_history.seasonRanksFromText(TEXT[:start] + season + '])))', NOW)
                self.assertEqual(ranks['RANKED_SOLO_5x5'], {'high': ('GRANDMASTER', '', 812), 'since': SINCE})

    def test_a_player_opgg_has_no_highs_for(self):
        self.assertEqual(opgg_history.seasonRanksFromText(
            "class A: data\nclass B: summoner\nclass C: current_season_high_tiers\n\nA(B(C(null)))"), {})


class WithLpTest(unittest.TestCase):

    def peak(self, current, high=None, points=(), since=SINCE):
        """what the card shows for the peak: '812', '812+', ('DIAMOND', 'II', 80) or None"""
        before = dict(current)
        got = peak_rank.withLp(current, {'high': high, 'since': since} if high else None, points)
        self.assertEqual(current, before)
        if 'highestLp' in got:
            return f"{got['highestLp']}{'+' if got['highestLpAtLeast'] else ''}"
        return got.get('highestRecorded')

    def test_the_lp_of_the_same_peak(self):
        self.assertEqual(self.peak(entry('MASTER', 'NA', 900, 'GRANDMASTER', 'NA'), ('GRANDMASTER', '', 812)), '812')
        self.assertEqual(self.peak(entry('EMERALD', 'I', 90, 'DIAMOND', 'II'), ('DIAMOND', 'II', 0)), '0')

    def test_a_new_peak_opgg_has_not_read_yet(self):
        self.assertEqual(self.peak(entry('GRANDMASTER', 'NA', 850, 'GRANDMASTER', 'NA'),
                                   ('GRANDMASTER', '', 812)), '850')
        self.assertEqual(self.peak(entry('CHALLENGER', 'NA', 1200, 'CHALLENGER', 'NA'),
                                   ('GRANDMASTER', '', 812)), '1200+')

    def test_the_lp_at_master_says_nothing_about_grandmaster(self):
        peak = entry('DIAMOND', 'I', 40, 'CHALLENGER', 'NA')
        self.assertEqual(self.peak(peak, ('GRANDMASTER', '', 812), [(SINCE + 1, 'MASTER', '', 900)]),
                         ('GRANDMASTER', '', 812))
        self.assertIsNone(self.peak(entry('MASTER', 'NA', 600, 'GRANDMASTER', 'NA')))

    def test_opgg_ranks_of_an_earlier_season_are_not_used(self):
        for current, high in ((entry('GOLD', 'II', 20, 'GOLD', 'I'), ('DIAMOND', 'I', 62)),
                              (entry('DIAMOND', 'I', 20, 'MASTER', 'NA'), ('GRANDMASTER', '', 828)),
                              (entry('NONE', 'NA', 0, 'NONE', 'NA'), ('GOLD', 'IV', 1))):
            with self.subTest(high=high):
                points = [(SINCE, current['highestTier'], current['highestDivision'], 99)]
                self.assertIsNone(self.peak(current, high, points))
                current.update(previousSeasonEndTier='DIAMOND', previousSeasonEndDivision='I')
                self.assertNotIn('previousSeasonEndLp',
                                 peak_rank.withLp(current, {'high': high, 'since': SINCE, 'last': ('DIAMOND', 'I', 75)}))

    def test_another_rank_is_named_with_its_lp(self):
        self.assertEqual(self.peak(entry('DIAMOND', 'III', 10, 'DIAMOND', 'I'), ('DIAMOND', 'II', 60)),
                         ('DIAMOND', 'II', 60))
        self.assertEqual(self.peak(entry('DIAMOND', 'III', 10, 'MASTER', 'NA'), ('DIAMOND', 'I', 90)),
                         ('DIAMOND', 'I', 90))
        # the card already shows the current rank
        self.assertIsNone(self.peak(entry('DIAMOND', 'II', 60, 'DIAMOND', 'I'), ('DIAMOND', 'II', 60)))

    def test_the_stored_ranks_of_this_season(self):
        peak, high = entry('DIAMOND', 'II', 10, 'DIAMOND', 'I'), ('DIAMOND', 'II', 60)
        points = [(SINCE - 1, 'DIAMOND', 'I', 99), (SINCE, 'DIAMOND', 'I', 45), (SINCE + 9, 'DIAMOND', 'I', 30)]
        self.assertEqual(self.peak(peak, high, points), '45+')
        # OP.GG missed the 45, so it may have missed more
        self.assertEqual(self.peak(peak, ('DIAMOND', 'I', 20), points), '45+')
        self.assertEqual(self.peak(peak, ('DIAMOND', 'I', 60), points), '60')
        self.assertEqual(self.peak(peak, high, [(SINCE, 'MASTER', '', 5)]), high)
        # it is not known which of them are of this season
        self.assertEqual(self.peak(peak, high, points, since=None), high)
        self.assertIsNone(self.peak(peak, None, points))

    def test_nothing_to_show(self):
        for current, high in (({}, ('GOLD', 'I', 5)), (entry('', '', 0, '', ''), ('GOLD', 'I', 5)),
                              (entry('GOLD', 'I', 9, 'NONE', 'NA'), None), (entry('GOLD', 'II', 9, 'GOLD', 'I'), None),
                              (entry('MASTER', 'NA', None, 'MASTER', 'NA'), None)):
            with self.subTest(current=current):
                self.assertIsNone(self.peak(current, high))
        self.assertEqual(peak_rank.withLp(None), {})

    def test_an_entry_that_has_the_lp_keeps_it(self):
        current = {**entry('GRANDMASTER', '', 900, 'GRANDMASTER'), 'highestLp': 828}
        self.assertEqual(peak_rank.withLp(current), current)

    def test_last_season(self):
        current = {'previousSeasonEndTier': 'DIAMOND', 'previousSeasonEndDivision': 'I'}
        for last, lp in ((('DIAMOND', 'I', 62), 62), (('DIAMOND', 'II', 62), None), (None, None)):
            with self.subTest(last=last):
                self.assertEqual(peak_rank.withLp(current, {'last': last}).get('previousSeasonEndLp'), lp)
        master = {'previousSeasonEndTier': 'MASTER', 'previousSeasonEndDivision': 'NA'}
        self.assertEqual(peak_rank.withLp(master, {'last': ('MASTER', '', 0)})['previousSeasonEndLp'], 0)


class FetchTest(unittest.TestCase):

    def test_unavailable_servers_and_failures_leave_the_card_as_it_is(self):
        with mock.patch.object(opgg_history, 'fetchSeasonRanks') as fetch:
            for server, riotId in (('HN1', ('A', 'B')), (None, ('A', 'B')), ('NA1', ('A', ''))):
                client = mock.Mock(server=server, clientPlatformId=None)
                with mock.patch.object(peak_rank, 'connector', client):
                    self.assertEqual(asyncio.run(peak_rank.fetchRanks(riotId)), {})
            fetch.assert_not_called()
            fetch.side_effect = ValueError("Some One")
            with mock.patch.object(peak_rank, 'connector', mock.Mock(server='NA1')), \
                    mock.patch.object(peak_rank.logger, 'warning') as warning:
                self.assertEqual(asyncio.run(peak_rank.fetchRanks(('Some One', 'TAG'))), {})
            self.assertNotIn('Some One', warning.call_args.args[0])

    def test_a_client_found_without_a_server_name_is_known_by_its_platform_id(self):
        with mock.patch.object(peak_rank, 'connector', mock.Mock(server=None, clientPlatformId='EUW1')):
            self.assertEqual(peak_rank.lookup(('A', 'B')), ('EUW', 'A', 'B'))


class CareerCardTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def drawn(self, card):
        texts = []
        with mock.patch.object(career_widgets, 'drawRuns',
                               side_effect=lambda p, x, y, h, runs: texts.extend(r[0].strip() for r in runs) or x):
            card.grab()
        return texts

    def test_cards_update_when_opgg_answers_and_a_late_answer_is_dropped(self):
        view = career_interface.CareerInterface()
        self.addCleanup(view.deleteLater)
        view.resize(3200, 900)  # the Windows test runner has no fonts, and letters are wide there
        queueMap = {'RANKED_SOLO_5x5': {**entry('MASTER', 'NA', 300, 'GRANDMASTER', 'NA'),
                                        'previousSeasonEndTier': 'DIAMOND', 'previousSeasonEndDivision': 'I'}}
        gate = asyncio.Event()
        asked = []

        async def fetchRanks(riotId):
            asked.append(riotId)
            if len(asked) == 1:
                await gate.wait()
            if len(asked) > 1:
                return {}
            return {'RANKED_SOLO_5x5': {'high': ('GRANDMASTER', '', 812), 'since': None, 'last': ('DIAMOND', 'I', 62)}}

        async def parse(summoner, rankTask, gamesTask):
            await rankTask
            await gamesTask
            return {**info(summoner['puuid'], summoner['puuid']), 'rankInfo': {'queueMap': queueMap}}

        async def main():
            await view.updateInterface(puuid='a')
            before = self.drawn(view.soloCard)
            await asyncio.sleep(0)
            gate.set()
            await view.peakRankTask
            after = self.drawn(view.soloCard)
            # a refresh whose OP.GG request fails keeps the LP already found
            await view.updateInterface(puuid='a')
            await view.peakRankTask
            self.assertIn('Grandmaster 812 LP', self.drawn(view.soloCard))
            gate.clear()
            asked.clear()
            await view.updateInterface(puuid='b')
            stale = view.peakRankTask
            await asyncio.sleep(0)
            asked.append('second load answers at once')
            await view.updateInterface(puuid='c')
            gate.set()
            await asyncio.gather(stale, view.peakRankTask, return_exceptions=True)
            return before, after, stale.cancelled(), self.drawn(view.soloCard)

        with mock.patch.object(career_interface, 'connector', FakeConnector()), \
                mock.patch.object(career_interface, 'parseSummonerData', parse), \
                mock.patch.object(career_interface, 'parseDetailRankInfo', return_value=[['', '', '', '', '']] * 2), \
                mock.patch.object(rank_history, 'record'), \
                mock.patch.object(rank_history, 'history', return_value=[]), \
                mock.patch.object(peak_rank, 'fetchRanks', fetchRanks):
            before, after, cancelled, last = asyncio.run(main())
        self.assertEqual(before, ['Peak', 'Grandmaster', 'Last season', 'Diamond I'])
        self.assertEqual(after, ['Peak', 'Grandmaster 812 LP', 'Last season', 'Diamond I 62 LP'])
        self.assertTrue(cancelled)
        self.assertEqual(last, before)

    def test_a_platform_id_that_arrives_after_the_page_asks_opgg_then(self):
        view = career_interface.CareerInterface()
        self.addCleanup(view.deleteLater)
        view.resize(3200, 900)
        queueMap = {'RANKED_SOLO_5x5': entry('MASTER', 'NA', 300, 'GRANDMASTER', 'NA')}
        client = FakeConnector()
        client.server = client.clientPlatformId = None

        async def parse(summoner, rankTask, gamesTask):
            await rankTask
            await gamesTask
            return {**info(summoner['puuid'], summoner['puuid']), 'rankInfo': {'queueMap': queueMap}}

        async def main():
            signalBus.clientPlatformReady.emit()    # no page yet: nothing to ask
            self.assertIsNone(view.peakRankTask)
            await view.updateInterface(puuid='a')
            await view.peakRankTask
            before = self.drawn(view.soloCard)
            client.clientPlatformId = 'NA1'
            signalBus.clientPlatformReady.emit()
            await view.peakRankTask
            return before, self.drawn(view.soloCard)

        high = {'RANKED_SOLO_5x5': {'high': ('GRANDMASTER', '', 812), 'since': None}}
        with mock.patch.object(career_interface, 'connector', client), \
                mock.patch.object(peak_rank, 'connector', client), \
                mock.patch.object(career_interface, 'parseSummonerData', parse), \
                mock.patch.object(career_interface, 'parseDetailRankInfo', return_value=[['', '', '', '', '']] * 2), \
                mock.patch.object(rank_history, 'record'), \
                mock.patch.object(rank_history, 'history', return_value=[]), \
                mock.patch.object(opgg_history, 'fetchSeasonRanks', mock.AsyncMock(return_value=high)) as fetch:
            before, after = asyncio.run(main())
        self.assertEqual((before, after), (['Peak', 'Grandmaster'], ['Peak', 'Grandmaster 812 LP']))
        self.assertEqual(len([call for call in fetch.await_args_list if call.args[0] == view.puuid]), 1)

    def test_the_card_names_the_rank_of_an_lp_from_another_rank_and_says_why(self):
        card = career_widgets.RankCard("Ranked Solo/Duo")
        self.addCleanup(card.deleteLater)
        card.resize(1600, card.HEIGHT)
        peak = entry('DIAMOND', 'III', 10, 'DIAMOND', 'I')
        for extra, text, tip in (
                ({'highestRecorded': ('DIAMOND', 'II', 60)}, 'Diamond I (D2 60 LP)', 'Diamond II 60 LP'),
                ({'highestLp': 45, 'highestLpAtLeast': True}, 'Diamond I 45+ LP', 'at least'),
                ({}, 'Diamond I', 'no LP is on record'), ({'highestLp': 45}, 'Diamond I 45 LP', None)):
            with self.subTest(text=text):
                card.updateRank({**peak, **extra})
                self.assertEqual(self.drawn(card), ['Peak', text])
                card.grab()
                with mock.patch.object(career_widgets, 'RichToolTip') as toolTip:
                    pos = card.peakRect.center()
                    self.app.sendEvent(card, QHelpEvent(QEvent.ToolTip, pos, card.mapToGlobal(pos)))
                if tip:
                    self.assertIn(tip, toolTip.showText.call_args.args[1])
                else:
                    toolTip.showText.assert_not_called()


class GameInformationTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(mock.patch.object(peak_rank, 'connector', mock.Mock(server='NA1')))
        self.enterContext(mock.patch.object(rank_history, 'history', return_value=[]))
        self.page = game_info_interface.GameInfoInterface()
        self.addCleanup(destroy, self.page)

    def player(self, number):
        rank = {'tierKey': 'DIAMOND', 'division': 'III', 'lp': 10, 'highestTier': 'DIAMOND', 'highestDivision': 'I',
                'previousTier': 'EMERALD', 'previousDivision': 'II'}
        return dict(player(number), rankInfo={'solo': rank, 'flex': {}})

    def texts(self, view):
        return [seasonRankTexts(column.header.season) for column in view.items.values()]

    def test_both_teams_get_their_lp_once_and_a_failure_keeps_the_rank_names(self):
        asked, active = [], []

        async def fetch(name, tagLine, region):
            asked.append((name, tagLine, region))
            active.append(len(active) + 1)
            self.assertLessEqual(len(active), peak_rank.MAX_REQUESTS)
            await asyncio.sleep(0)
            active.pop()
            if name == 'Player 7':
                raise ValueError("bad status")
            return {'RANKED_SOLO_5x5': {'high': ('DIAMOND', 'I', 62), 'since': None, 'last': ('EMERALD', 'II', 7)}}

        async def main():
            allies, enemies = (team(*(self.player(i) for i in numbers)) for numbers in (range(1, 6), range(6, 11)))
            self.page.updateAllySummoners(allies)
            self.page.updateEnemySummoners(enemies)
            before = self.texts(self.page.allyView)
            await settle()
            # the same players again, as while a team is loading, ask nothing more
            self.page.updateAllySummoners(allies)
            await settle()
            return before

        with mock.patch.object(opgg_history, 'fetchSeasonRanks', fetch):
            before = asyncio.run(main())
        names = ('Diamond I',) * 2, ('Emerald II',) * 2
        found = ('Diamond I 62 LP', 'D1 62 LP'), ('Emerald II 7 LP', 'E2 7 LP')
        self.assertEqual(before, [names] * 5)
        self.assertEqual(self.texts(self.page.allyView), [found] * 5)
        self.assertEqual(self.texts(self.page.enemyView), [found, names] + [found] * 3)
        self.assertEqual(sorted(asked), sorted((f'Player {i}', 'NA1', 'NA') for i in range(1, 11)))

    def test_two_cards_of_a_player_share_one_request_and_a_cleared_card_is_left_alone(self):
        gate, asked = asyncio.Event(), []

        async def fetch(name, tagLine, region):
            asked.append(name)
            await gate.wait()
            return {'RANKED_SOLO_5x5': {'high': ('DIAMOND', 'I', 62), 'since': None}}

        async def main():
            self.page.updateAllySummoners(team(self.player(1)))
            await settle()
            self.page.clearAlly()
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)
            self.page.updateAllySummoners(team(self.player(1)))
            await settle()
            gate.set()
            await settle()

        with mock.patch.object(opgg_history, 'fetchSeasonRanks', fetch):
            asyncio.run(main())
        self.assertEqual(asked, ['Player 1'])
        self.assertEqual(self.texts(self.page.allyView)[0][0], ('Diamond I 62 LP', 'D1 62 LP'))
        self.assertEqual(peak_rank._pending, {})

    def test_a_platform_id_that_arrives_after_the_cards_asks_opgg_then(self):
        found = {'RANKED_SOLO_5x5': {'high': ('DIAMOND', 'I', 62), 'since': None}}

        async def main():
            self.page.updateAllySummoners(team(self.player(1)))
            await settle()
            fetch.assert_not_called()
            peak_rank.connector.clientPlatformId = 'NA1'
            for _ in range(2):
                signalBus.clientPlatformReady.emit()
            await settle()

        client = mock.Mock(server=None, clientPlatformId=None)
        with mock.patch.object(peak_rank, 'connector', client), \
                mock.patch.object(opgg_history, 'fetchSeasonRanks', mock.AsyncMock(return_value=found)) as fetch:
            asyncio.run(main())
        # Career pages of other tests can still be alive and hear the signal too
        self.assertEqual([call.args for call in fetch.await_args_list if call.args[0] == 'Player 1'],
                         [('Player 1', 'NA1', 'NA')])
        self.assertEqual(self.texts(self.page.allyView)[0][0], ('Diamond I 62 LP', 'D1 62 LP'))

    def test_a_server_without_opgg_shows_the_lp_the_client_gives(self):
        info = self.player(1)
        info['rankInfo']['solo'].update(division='I', lp=45)
        with mock.patch.object(peak_rank.connector, 'server', 'HN1'), \
                mock.patch.object(peak_rank, 'fetchRanks') as fetch:
            self.page.updateAllySummoners(team(info))
        fetch.assert_not_called()
        self.assertEqual(self.texts(self.page.allyView), [(('Diamond I 45+ LP', 'D1 45+ LP'), ('Emerald II',) * 2)])


if __name__ == "__main__":
    unittest.main()
