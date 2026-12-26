"""Saved players and the client state: the region stored on an entry, and the profile
icons of the Saved players page with no client (from the mirror, a fake here).

The store is a temp file, the icon folder a temp folder; no request is made."""
import asyncio
import json
import logging
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from app.lol import saved_players as sp
from app.lol import static_source
from app.view import saved_players_interface as spi
from tests import LOG_RECORDS
from tests.test_search_offline import run


def client(server, platformId=None):
    """a connector with a client's data loaded on `server`; a client found without a
    server name (None) has the platform id it reported, or none yet"""
    return SimpleNamespace(hasClientData=True, server=server, clientPlatformId=platformId)


NO_CLIENT = SimpleNamespace(hasClientData=False, server=None, clientPlatformId=None)


class StoreCase(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='seraphine-saved-offline-')
        self.path = os.path.join(self.dir, 'saved_players.json')
        for name, value in (('storePath', self.path), ('_data', None), ('_dataPath', None)):
            self.patch(sp, name, value)
        self.connect(NO_CLIENT)

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value

    def connect(self, connector):
        self.patch(sp, 'connector', connector)

    def stored(self):
        """the entries as the file holds them"""
        with open(self.path, encoding='utf-8') as f:
            return json.load(f)['players']


class RegionTest(StoreCase):

    def test_client_region(self):
        self.assertIsNone(sp.clientRegion())
        for server, region in (('NA1', 'na'), ('EUN1', 'eune'), ('kr', 'kr'),
                               ('HN1', ''), ('PBE1', '')):
            with self.subTest(server=server):
                self.connect(client(server))
                self.assertEqual(sp.clientRegion(), region)

    def test_client_region_of_a_client_found_without_a_server_name(self):
        # the platform id the client reported stands for the server name
        for platformId, region in (('EUW1', 'euw'), ('NA1', 'na'), ('HN1', '')):
            with self.subTest(platformId=platformId):
                self.connect(client(None, platformId))
                self.assertEqual(sp.clientRegion(), region)
        # a server name comes first
        self.connect(client('KR', 'EUW1'))
        self.assertEqual(sp.clientRegion(), 'kr')
        # neither is known yet: no region, which is not the '' of a server OP.GG lacks
        self.connect(client(None))
        self.assertIsNone(sp.clientRegion())
        # a platform id left from a session is not used once no client is connected
        self.connect(SimpleNamespace(hasClientData=False, server=None, clientPlatformId='EUW1'))
        self.assertIsNone(sp.clientRegion())

    def test_a_client_whose_server_is_not_known_stores_no_region(self):
        sp.add('known', 'Known#1', 1, region='na')
        self.connect(client(None))
        sp.add('new', 'New#1', 1)
        self.assertTrue(sp.refresh('known', 'Known#2', 1, None))
        by = {e['puuid']: e for e in self.stored()}
        self.assertNotIn('region', by['new'])
        self.assertEqual(by['known']['region'], 'na')
        # once the client reported its platform id, the region is stored
        self.connect(client(None, 'EUW1'))
        self.assertTrue(sp.refresh('new', 'New#1', 1, None))
        self.assertTrue(sp.refresh('known', 'Known#2', 1, None))
        by = {e['puuid']: e for e in self.stored()}
        self.assertEqual((by['new']['region'], by['known']['region']), ('euw', 'euw'))

    def test_add_with_no_client_stores_no_region(self):
        sp.add('a', 'A#1', 1, now=100)
        self.assertEqual(self.stored(), [{
            'puuid': 'a', 'name': 'A#1', 'icon': 1, 'note': '', 'added': 100, 'rank': None,
            'unreachable': False}])

    def test_add_with_a_client_stores_its_region(self):
        self.connect(client('EUW1'))
        sp.add('a', 'A#1', 1)
        self.connect(client('HN1'))
        sp.add('b', 'B#2', 2)
        self.assertEqual([(e['puuid'], e['region']) for e in self.stored()],
                         [('b', ''), ('a', 'euw')])

    def test_add_takes_a_given_region_before_the_client(self):
        self.connect(client('EUW1'))
        sp.add('a', 'A#1', 1, region='kr')
        sp.add('b', 'B#2', 2, region='')
        self.connect(NO_CLIENT)
        sp.add('c', 'C#3', 3, region='na')
        self.assertEqual([(e['puuid'], e['region']) for e in self.stored()],
                         [('c', 'na'), ('b', ''), ('a', 'kr')])

    def test_add_refuses_an_unknown_region_and_an_opgg_id(self):
        with self.assertRaises(ValueError):
            sp.add('a', 'A#1', 1, region='NA')
        with self.assertRaises(ValueError):
            sp.add('a', 'A#1', 1, region='cn')
        with self.assertRaises(ValueError):
            sp.add('opgg:na:Player One#TEST', 'Player One#TEST', 1)
        self.assertEqual(sp.entries(), [])
        self.assertFalse(os.path.exists(self.path))

    def test_refresh_with_no_client_leaves_the_region_as_it_is(self):
        sp.add('old', 'Old#1', 1)
        sp.add('known', 'Known#1', 1, region='na')
        self.assertTrue(sp.refresh('old', 'New#1', 2, None))
        self.assertFalse(sp.refresh('known', 'Known#1', 1, None))
        by = {e['puuid']: e for e in self.stored()}
        self.assertNotIn('region', by['old'])
        self.assertEqual(by['known']['region'], 'na')

    def test_refresh_with_a_client_stores_its_region(self):
        sp.add('old', 'Old#1', 1)
        sp.add('known', 'Known#1', 1, region='na')
        self.connect(client('KR'))
        # the region alone is a change
        self.assertTrue(sp.refresh('old', 'Old#1', 1, None))
        self.assertFalse(sp.refresh('old', 'Old#1', 1, None))
        self.assertTrue(sp.refresh('known', 'Known#1', 1, None))
        self.assertEqual({e['puuid']: e['region'] for e in self.stored()},
                         {'old': 'kr', 'known': 'kr'})
        # the same player seen from a server OP.GG does not cover
        self.connect(client('HN1'))
        self.assertTrue(sp.refresh('known', 'Known#1', 1, None))
        self.assertEqual(sp.find('known')['region'], '')
        with self.assertRaises(ValueError):
            sp.refresh('known', 'Known#1', 1, None, region='cn')

    def test_refresh_does_not_add_a_player(self):
        self.connect(client('NA1'))
        self.assertFalse(sp.refresh('nobody', 'N#1', 1, None))
        self.assertIsNone(sp.find('nobody'))

    def test_old_entries_keep_their_unknown_keys_and_get_no_region_by_themselves(self):
        old = {'puuid': 'a', 'name': 'A#1', 'icon': 1, 'note': 'duo', 'added': 5, 'rank': None,
               'unreachable': False, 'legacy': {'kept': True}}
        with open(self.path, 'w', encoding='utf-8') as f:
            json.dump({'version': 1, 'players': [old]}, f)
        self.assertEqual(sp.entries(), [old])
        sp.setNote('a', 'smurf')
        sp.refresh('a', 'A#2', 3, ('GOLD', 'II'))
        sp.markUnreachable('a')
        entry = self.stored()[0]
        self.assertEqual(entry['legacy'], {'kept': True})
        self.assertNotIn('region', entry)

        self.connect(client('NA1'))
        sp.refresh('a', 'A#2', 3, None)
        entry = self.stored()[0]
        self.assertEqual(entry['region'], 'na')
        self.assertEqual(entry['legacy'], {'kept': True})
        self.assertEqual((entry['note'], entry['rank']), ('smurf', ['GOLD', 'II']))

    def test_find_gives_a_copy(self):
        self.assertIsNone(sp.find('a'))
        sp.add('a', 'A#1', 1, region='na')
        found = sp.find('a')
        self.assertEqual((found['name'], found['region']), ('A#1', 'na'))
        found['name'] = 'changed'
        self.assertEqual(sp.find('a')['name'], 'A#1')


class OfflineIconsTest(StoreCase):
    """the page's missing profile icons with no client"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.icons = tempfile.mkdtemp(prefix='seraphine-saved-icons-')
        seraphine = logging.getLogger("Seraphine")
        self.addCleanup(seraphine.setLevel, seraphine.level)
        seraphine.setLevel(logging.WARNING)
        self.patch(spi, 'profileIconPath', self.iconPath)
        self.calls = []
        # icon ids the mirror has no file for, and ids whose download fails
        self.absent, self.failing = set(), set()
        self.loadFailure = None
        self.patch(spi.static_source, 'ensureLoaded', self.ensureLoaded)
        self.patch(spi, 'connector', SimpleNamespace(
            getProfileIcon=self.getProfileIcon,
            adoptStaticManager=lambda: self.calls.append('adopt')))
        sp.add('a', 'Alpha#NA1', 11, now=100)
        sp.add('b', 'Bravo#NA1', 22, now=200)
        sp.add('c', 'Charlie#NA1', 11, now=300)
        sp.add('d', 'Delta#NA1', None, now=400)
        self.page = spi.SavedPlayersInterface()
        self.addCleanup(self.destroy)

    def destroy(self):
        self.page.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def iconPath(self, iconId):
        if iconId is None:
            return None
        path = os.path.join(self.icons, f"{iconId}.jpg")
        return path if os.path.exists(path) and os.path.getsize(path) > 0 else None

    async def ensureLoaded(self):
        self.calls.append('ensureLoaded')
        await asyncio.sleep(0)
        if self.loadFailure is not None:
            raise self.loadFailure

    async def getProfileIcon(self, iconId):
        self.calls.append(('icon', iconId))
        await asyncio.sleep(0)
        if iconId in self.failing:
            raise static_source.StaticDataError('private-detail')
        path = os.path.join(self.icons, f"{iconId}.jpg")
        if iconId not in self.absent:
            self.writeIcon(iconId)
        return path

    def writeIcon(self, iconId):
        image = QImage(8, 8, QImage.Format_RGB32)
        image.fill(0x336699)
        self.assertTrue(image.save(os.path.join(self.icons, f"{iconId}.jpg"), 'JPG'))

    def shown(self, connected=False, then=None):
        """shows the page inside a running loop and waits for its icon tasks"""
        async def main():
            if connected:
                self.page.setClientConnected(True)
            self.page.resize(900, 400)
            self.page.show()
            await asyncio.gather(*self.page.iconTasks)
            if then is not None:
                then()
                await asyncio.gather(*self.page.iconTasks)

        run(main())

    def images(self):
        """puuid -> the key of the image its row shows"""
        return {row.puuid: row.icon.image.cacheKey() for row in self.page.rows()}

    def logLines(self, start):
        return [line for line in LOG_RECORDS[start:] if '[SavedPlayersInterface]' in line]

    def test_construction_and_a_hidden_page_ask_for_nothing(self):
        self.assertEqual(self.calls, [])
        self.page.rebuild()
        self.assertEqual(self.page.iconTasks, [])
        self.assertEqual(self.calls, [])

    def test_shown_with_no_client_loads_the_game_data_then_each_missing_icon_once(self):
        before = self.images()
        self.shown()
        self.assertEqual(self.calls[:2], ['ensureLoaded', 'adopt'])
        self.assertEqual(sorted(self.calls[2:]), [('icon', 11), ('icon', 22)])
        after = self.images()
        for row in self.page.rows():
            with self.subTest(row=row.puuid):
                self.assertFalse(row.icon.image.isNull())
                # every row with an icon id shows the download; the one without keeps its image
                self.assertEqual(after[row.puuid] != before[row.puuid], row.puuid != 'd')

    def test_icons_already_on_disk_ask_for_nothing(self):
        for iconId in (11, 22):
            self.writeIcon(iconId)
        self.shown()
        self.assertEqual(self.calls, [])

    def test_game_data_failure_is_logged_by_type_and_leaves_the_icons(self):
        self.loadFailure = static_source.StaticDataError('private-detail')
        before = self.images()
        start = len(LOG_RECORDS)
        self.shown()
        self.assertEqual(self.calls, ['ensureLoaded'])
        self.assertEqual(self.images(), before)
        lines = self.logLines(start)
        self.assertEqual(len(lines), 1)
        self.assertIn('StaticDataError', lines[0])
        self.assertNotIn('private-detail', lines[0])

    def test_one_failed_icon_is_logged_by_type_and_the_others_still_load(self):
        self.failing = {11}
        before = self.images()
        start = len(LOG_RECORDS)
        self.shown()
        self.assertEqual(sorted(self.calls[2:]), [('icon', 11), ('icon', 22)])
        after = self.images()
        self.assertEqual({puuid for puuid in after if after[puuid] != before[puuid]}, {'b'})
        lines = self.logLines(start)
        self.assertEqual(len(lines), 1)
        self.assertIn('StaticDataError', lines[0])
        self.assertNotIn('private-detail', lines[0])

    def test_downloaded_icon_is_put_on_every_row_that_uses_it(self):
        # the mirror has no file for 22: that row keeps its image
        self.absent = {22}
        before = self.images()
        self.shown()
        after = self.images()
        self.assertNotEqual(after['a'], before['a'])
        self.assertNotEqual(after['c'], before['c'])
        self.assertEqual(after['b'], before['b'])
        self.assertEqual(after['d'], before['d'])

    def test_rebuild_while_shown_loads_what_is_still_missing(self):
        self.absent = {22}

        def rebuild():
            self.calls.clear()
            self.absent = set()
            self.page.rebuild()

        self.shown(then=rebuild)
        self.assertEqual(self.calls, ['ensureLoaded', 'adopt', ('icon', 22)])

    def test_with_a_client_the_icons_come_from_the_client(self):
        self.shown(connected=True)
        self.assertEqual(sorted(self.calls), [('icon', 11), ('icon', 22)])


if __name__ == '__main__':
    unittest.main()
