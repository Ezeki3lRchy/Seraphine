"""LP of the season-high rank on the Career rank cards (app/lol/peak_rank.py, opgg_history)."""
import asyncio
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.components import career_widgets
from app.lol import opgg_history, peak_rank, rank_history
from app.view import career_interface
from tests.test_career_load_seq import FakeConnector, info

TEXT = """class LolGetSummonerProfile: data
class Data: summoner
class Summoner: current_season_high_tiers
class CurrentSeasonHighTiers: rank_entries
class RankEntrie: game_type,high_rank_info
class HighRankInfo: tier,division,lp

LolGetSummonerProfile(Data(Summoner(CurrentSeasonHighTiers([\
RankEntrie("SOLORANKED",HighRankInfo("GRANDMASTER",1,812)),RankEntrie("FLEXRANKED",HighRankInfo("DIAMOND",2,0)),\
RankEntrie("RANKED5S",HighRankInfo("MASTER",1,null)),RankEntrie("ARENA",HighRankInfo("GOLD",1,5)),\
RankEntrie("SOLORANKED",null)]))))"""


def entry(tier, division, lp, highest, highestDivision=''):
    return {'tier': tier, 'division': division, 'leaguePoints': lp,
            'highestTier': highest, 'highestDivision': highestDivision}


class SeasonHighsTextTest(unittest.TestCase):

    def test_highs_per_queue_without_incomplete_ones(self):
        self.assertEqual(opgg_history.seasonHighsFromText(TEXT), {
            'RANKED_SOLO_5x5': ('GRANDMASTER', '', 812), 'RANKED_FLEX_SR': ('DIAMOND', 'II', 0)})
        with self.assertRaises(ValueError):
            opgg_history.seasonHighsFromText("class A: x\n\nA(1)")

    def test_a_player_opgg_has_no_highs_for(self):
        self.assertEqual(opgg_history.seasonHighsFromText(
            "class A: data\nclass B: summoner\nclass C: current_season_high_tiers\n\nA(B(C(null)))"), {})


class WithLpTest(unittest.TestCase):

    def lp(self, current, high):
        before = dict(current)
        got = peak_rank.withLp(current, high).get('highestLp')
        self.assertEqual(current, before)
        return got

    def test_the_lp_of_the_same_peak(self):
        self.assertEqual(self.lp(entry('MASTER', 'NA', 900, 'GRANDMASTER', 'NA'), ('GRANDMASTER', '', 812)), 812)
        self.assertEqual(self.lp(entry('EMERALD', 'I', 90, 'DIAMOND', 'II'), ('DIAMOND', 'II', 0)), 0)

    def test_a_new_peak_opgg_has_not_read_yet(self):
        self.assertEqual(self.lp(entry('GRANDMASTER', 'NA', 850, 'GRANDMASTER', 'NA'), ('GRANDMASTER', '', 812)), 850)
        self.assertIsNone(self.lp(entry('CHALLENGER', 'NA', 1200, 'CHALLENGER', 'NA'), ('GRANDMASTER', '', 812)))

    def test_below_master_the_division_has_to_match(self):
        self.assertIsNone(self.lp(entry('DIAMOND', 'I', 10, 'DIAMOND', 'I'), ('DIAMOND', 'II', 60)))

    def test_nothing_to_show(self):
        for current, high in (({}, ('GOLD', 'I', 5)), (None, None), (entry('GOLD', 'I', 9, 'GOLD', 'I'), None)):
            with self.subTest(current=current):
                self.assertNotIn('highestLp', peak_rank.withLp(current, high))


class FetchTest(unittest.TestCase):

    def test_unavailable_servers_and_failures_leave_the_card_as_it_is(self):
        with mock.patch.object(opgg_history, 'fetchSeasonHighs') as fetch:
            for server, riotId in (('HN1', ('A', 'B')), (None, ('A', 'B')), ('NA1', ('A', ''))):
                with mock.patch.object(peak_rank, 'connector', mock.Mock(server=server)):
                    self.assertEqual(asyncio.run(peak_rank.fetchHighs(riotId)), {})
            fetch.assert_not_called()
            fetch.side_effect = ValueError("Some One")
            with mock.patch.object(peak_rank, 'connector', mock.Mock(server='NA1')), \
                    mock.patch.object(peak_rank.logger, 'warning') as warning:
                self.assertEqual(asyncio.run(peak_rank.fetchHighs(('Some One', 'TAG'))), {})
            self.assertNotIn('Some One', warning.call_args.args[0])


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
        queueMap = {'RANKED_SOLO_5x5': entry('MASTER', 'NA', 300, 'GRANDMASTER', 'NA')}
        gate = asyncio.Event()
        asked = []

        async def fetchHighs(riotId):
            asked.append(riotId)
            if len(asked) == 1:
                await gate.wait()
            return {'RANKED_SOLO_5x5': ('GRANDMASTER', '', 812)} if len(asked) == 1 else {}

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
                mock.patch.object(peak_rank, 'fetchHighs', fetchHighs):
            before, after, cancelled, last = asyncio.run(main())
        self.assertIn('Grandmaster', before)
        self.assertIn('Grandmaster 812 LP', after)
        self.assertTrue(cancelled)
        self.assertIn('Grandmaster', last)


if __name__ == "__main__":
    unittest.main()
