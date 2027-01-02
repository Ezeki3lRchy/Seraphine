"""The ranks and LP of saved players, asked while the Saved players list is open (no client, no network)."""
import asyncio
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.lol import saved_players as sp
from app.lol import opgg_source, saved_ranks
from app.view import saved_players_interface as spi
from tests.test_career_details import settle
from tests.test_opgg_source import NAME, REGION, TAG, FakeOpgg, resetOpggSource
from tests.test_saved_players_page import destroy


def ranked(tier, division, lp):
    return {'queueMap': {'RANKED_SOLO_5x5': {'tier': tier, 'division': division, 'leaguePoints': lp}}}


class FakeClient:
    """`ranks` {puuid: ranked stats, None for a failed request}"""
    hasClientData = True
    clientPlatformId = None

    def __init__(self, server='NA1', ranks=None):
        self.server, self.ranks = server, ranks or {}
        self.asked = []
        self.gate = None

    async def getRankedStatsByPuuidQuietly(self, puuid):
        self.asked.append(puuid)
        if self.gate:
            await self.gate.wait()
        return self.ranks.get(puuid)


class SavedRanksTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.multiple(sp, storePath=os.path.join(folder, 'saved_players.json'),
                                              _data=None, _dataPath=None))
        self.opgg = FakeOpgg().install(self)
        resetOpggSource()
        self.addCleanup(resetOpggSource)

    def connect(self, client):
        for module in (sp, saved_ranks):
            self.enterContext(mock.patch.object(module, 'connector', client))
        return client

    def save(self, puuid, rank, name=None, **location):
        sp.add(puuid, name or f'{puuid}#T', None, rank=rank, now=1)
        entry = sp._find(puuid)
        for key in ('server', 'region'):
            entry.pop(key, None)
        entry.update(location)

    def page(self):
        page = spi.SavedPlayersInterface()
        self.addCleanup(destroy, page)
        return page

    def labels(self, page):
        return {row.puuid: row.rankLabel.text() for row in page.rows()}

    def test_an_open_list_fills_in_the_lp_of_this_server_and_of_other_regions(self):
        client = self.connect(FakeClient(ranks={
            'same': ranked('GOLD', 'I', 12), 'old': ranked('MASTER', 'NA', 312), 'foreign': ranked('', 'NA', 0),
            'unranked': ranked('', 'NA', 0), 'failed': None}))
        self.save('same', ('GOLD', 'II'), server='NA1', region='na')
        self.save('unranked', None, server='NA1', region='na')
        self.save('failed', ('SILVER', 'I', 5), server='NA1', region='na')
        self.save('old', ('DIAMOND', 'I'))              # saved before servers were stored
        self.save('foreign', ('EMERALD', 'I'))          # the same, but a player of another server
        self.save('opgg', ('DIAMOND', 'I'), f'{NAME}#{TAG}', server='OTHER', region=REGION)
        self.save('has-lp', ('GOLD', 'I', 9), f'{NAME}#{TAG}', server='OTHER', region=REGION)

        async def main():
            page = self.page()
            page.setClientConnected(True)
            await settle()
            self.assertEqual(client.asked, [])          # a closed page asks nothing
            page.show()
            await settle(200)
            first = self.labels(page)
            asked = list(client.asked), len(self.opgg.calls)
            page.hide()
            page.show()
            await settle(200)
            return first, asked, (list(client.asked), len(self.opgg.calls))

        first, asked, again = asyncio.run(main())
        self.assertEqual(first, {'same': 'Gold I 12 LP', 'unranked': 'Unranked', 'failed': 'Silver I 5 LP',
                                 'old': 'Master 312 LP', 'foreign': 'Emerald I', 'opgg': 'Diamond I 63 LP',
                                 'has-lp': 'Gold I 9 LP'})
        self.assertEqual(sp.find('old')['rank'], ['MASTER', 'NA', 312])
        self.assertEqual((sorted(asked[0]), asked[1]), (['failed', 'foreign', 'old', 'same', 'unranked'], 1))
        # reopened at once: only what the client gave no rank for is asked again
        self.assertEqual((sorted(again[0][len(asked[0]):]), again[1]), (['failed', 'foreign'], 1))

    def test_a_note_being_typed_survives_and_closing_the_page_stops_the_requests(self):
        client = self.connect(FakeClient(ranks={p: ranked('GOLD', 'I', 50) for p in 'ab'}))
        client.gate = asyncio.Event()
        for puuid in 'ab':
            self.save(puuid, ('GOLD', 'II'), server='NA1', region='na')

        async def main():
            page = self.page()
            page.clientConnected = True
            page.show()
            await settle()
            row = page.rows()[0]
            row.noteButton.click()
            row.noteEdit.setText('typing')
            self.assertEqual(client.asked, [row.puuid])     # one client request at a time
            client.gate.set()
            await settle()
            self.assertTrue(row.editing)
            self.assertEqual(row.noteEdit.text(), 'typing')
            self.assertEqual(self.labels(page), {'a': 'Gold I 50 LP', 'b': 'Gold I 50 LP'})
            client.gate.clear()
            page.rankAsked.clear()
            page.hide()
            page.show()
            await settle()
            asked = len(client.asked)
            page.hide()
            client.gate.set()
            await settle()
            return len(client.asked) - asked

        self.assertEqual(asyncio.run(main()), 0)
        self.assertEqual(sp.find('b')['rank'], ['GOLD', 'I', 50])

    def test_an_answer_after_the_client_changed_server_is_dropped(self):
        client = self.connect(FakeClient(ranks={'a': ranked('', 'NA', 0)}))
        client.gate = asyncio.Event()
        self.save('a', ('GOLD', 'II', 3), server='NA1', region='na')

        async def main():
            task = asyncio.ensure_future(saved_ranks.fetch(sp.find('a')))
            await settle()
            client.server = 'EUW1'
            client.gate.set()
            return await task

        self.assertIsNone(asyncio.run(main()))

    def test_opgg_lp_is_taken_only_for_the_stored_rank(self):
        client = self.connect(FakeClient(server=None))
        client.hasClientData = False
        who = f'{NAME}#{TAG}'
        for stored, expected in ((('DIAMOND', 'I'), ('DIAMOND', 'I', 63)), (None, ('DIAMOND', 'I', 63)),
                                 (('DIAMOND', 'II'), None), (('MASTER', 'NA'), None)):
            entry = {'puuid': 'x', 'name': who, 'region': REGION, 'rank': None if stored is None else list(stored)}
            with self.subTest(stored=stored):
                self.assertEqual(asyncio.run(saved_ranks.fetch(entry)), expected)
        entry = {'puuid': 'x', 'name': who, 'region': REGION, 'rank': ['MASTER', 'NA']}
        for found, expected in ((ranked('MASTER', '', 285), ('MASTER', '', 285)), ({'queueMap': {}}, None)):
            with mock.patch.object(opgg_source, 'fetchRank', mock.AsyncMock(return_value=found)):
                self.assertEqual(asyncio.run(saved_ranks.fetch(entry)), expected)

    def test_filtering_and_reopening_ask_opgg_once_per_player(self):
        client = self.connect(FakeClient(server=None))
        client.hasClientData = False
        for n in range(12):
            self.save(f'p{n}', ('GOLD', 'II'), f'Nobody {n}#X', region=REGION)
        self.opgg.gate = asyncio.Event()

        async def main():
            page = self.page()
            page.show()
            await settle()
            for end in range(1, 7):
                page.filterEdit.setText('Nobody'[:end])
                page.rebuild()
                await settle()
            waiting = len(self.opgg.calls)
            self.opgg.gate.set()
            await settle(200)
            for _ in range(3):
                page.hide()
                page.show()
                await settle()
            return waiting, len(self.opgg.calls)

        self.assertEqual(asyncio.run(main()), (opgg_source.MAX_REQUESTS, 12))

    def test_a_late_opgg_answer_does_not_replace_the_client_rank(self):
        self.connect(FakeClient(server=None)).hasClientData = False
        self.save('a', ('DIAMOND', 'I'), f'{NAME}#{TAG}', region=REGION)
        self.opgg.gate = asyncio.Event()

        async def main():
            page = self.page()
            page.show()
            await settle()
            sp.setRank('a', ('DIAMOND', 'I', 80))
            self.opgg.gate.set()
            await settle(50)

        asyncio.run(main())
        self.assertEqual(sp.find('a')['rank'], ['DIAMOND', 'I', 80])

    def test_a_locked_file_does_not_stop_the_rest_of_the_list(self):
        self.connect(FakeClient(ranks={p: ranked('GOLD', 'I', 50) for p in 'abc'}))
        for puuid in 'abc':
            self.save(puuid, ('GOLD', 'II'), server='NA1', region='na')
        save, failures = sp._save, [PermissionError()]

        def locked(data):
            if failures:
                raise failures.pop()
            save(data)

        async def main():
            page = self.page()
            page.show()
            await settle(50)
            return self.labels(page)

        with mock.patch.object(sp, '_save', locked):
            labels = asyncio.run(main())
        self.assertEqual(labels, dict.fromkeys('abc', 'Gold I 50 LP'))
        sp._data = None
        self.assertEqual([sp.find(p)['rank'] for p in 'abc'], [['GOLD', 'I', 50]] * 3)

    def test_opgg_failures_and_players_without_a_region_keep_the_rank(self):
        client = self.connect(FakeClient(server=None))
        client.hasClientData = False
        self.save('missing', ('GOLD', 'II'), 'Nobody#0', region=REGION)
        self.save('no-region', ('GOLD', 'II'), region='')
        self.assertIsNone(saved_ranks.source(sp.find('no-region')))
        self.assertEqual(saved_ranks.source(sp.find('missing')), 'opgg')
        for failure in ({}, {'all': 500}):
            self.opgg.failure = failure
            self.assertIsNone(asyncio.run(saved_ranks.fetch(sp.find('missing'))))
        sp.markUnreachable('missing')
        self.assertIsNone(saved_ranks.source(sp.find('missing')))


if __name__ == "__main__":
    unittest.main()
