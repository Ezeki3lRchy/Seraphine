"""The embedded search opens a player profile without loading a match list."""
import asyncio
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.common.signals import signalBus
from app.view import search_interface as si


def run(coro):
    return asyncio.run(coro)


class SearchOpensCareerTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.page = si.SearchInterface()
        self.addCleanup(self.destroy)
        self.opened = []
        signalBus.toCareerInterface.connect(self.opened.append)
        self.addCleanup(signalBus.toCareerInterface.disconnect, self.opened.append)

        history = cfg.get(cfg.searchHistory)
        self.addCleanup(cfg.set, cfg.searchHistory, history)
        cfg.set(cfg.searchHistory, "")

        self.byName = mock.AsyncMock()
        self.byPuuid = mock.AsyncMock()
        for name, value in (('getSummonerByName', self.byName),
                            ('getSummonerByPuuid', self.byPuuid)):
            p = mock.patch.object(si.connector, name, value)
            p.start()
            self.addCleanup(p.stop)

    def destroy(self):
        self.page.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def search(self, text):
        self.page.searchLineEdit.setText(text)
        # the coroutine behind the asyncSlot (no Qt event loop runs here)
        run(si.SearchInterface.onSearchButtonClicked.__wrapped__(self.page))

    def test_found_player_opens_career(self):
        self.byName.return_value = {'puuid': 'p-1', 'gameName': 'Thick egirl', 'tagLine': 'NA1'}
        self.search('Thick egirl#NA1')
        self.byName.assert_awaited_once_with('Thick egirl#NA1')
        self.assertEqual(self.opened, ['p-1'])
        self.assertEqual(cfg.get(cfg.searchHistory), 'Thick egirl#NA1')

    def test_puuid_is_looked_up_by_puuid(self):
        puuid = 'aaaa-bbbb-cccc-dddd-eeee'
        self.byPuuid.return_value = {'puuid': puuid}
        self.search(puuid)
        self.byPuuid.assert_awaited_once_with(puuid)
        self.byName.assert_not_called()
        self.assertEqual(self.opened, [puuid])

    def test_unknown_player_stays_with_a_message(self):
        self.byName.return_value = {'errorCode': 'RPC_ERROR', 'httpStatus': 404}
        with mock.patch.object(si.InfoBar, 'error') as bar:
            self.search('nobody#NA1')
        bar.assert_called_once()
        self.assertEqual(self.opened, [])
        self.assertEqual(cfg.get(cfg.searchHistory), '')

    def test_empty_box_does_nothing(self):
        self.search('')
        self.byName.assert_not_called()
        self.assertEqual(self.opened, [])

    def test_late_lookup_cannot_replace_new_search(self):
        async def run_searches():
            first = asyncio.Future()
            async def lookup(name):
                return await first if name == 'first' else {'puuid': 'new'}
            self.byName.side_effect = lookup
            search = si.SearchInterface.onSearchButtonClicked.__wrapped__
            self.page.searchLineEdit.setText('first')
            pending = asyncio.create_task(search(self.page))
            await asyncio.sleep(0)
            self.page.searchLineEdit.setText('second')
            await search(self.page)
            first.set_result({'puuid': 'old'})
            await pending
        run(run_searches())
        self.assertEqual(self.opened, ['new'])


if __name__ == '__main__':
    unittest.main()
