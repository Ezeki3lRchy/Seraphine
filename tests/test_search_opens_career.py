"""A search on the Search page opens the player's Career page; the Career page's history
button still shows the match list on the Search page. Built offscreen, no client: the
connector calls are stand-ins."""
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
        with mock.patch.object(self.page, 'searchAndShowFirstPage') as listGames:
            self.search('Thick egirl#NA1')

        self.byName.assert_awaited_once_with('Thick egirl#NA1')
        self.assertEqual(self.opened, ['p-1'])
        listGames.assert_not_called()  # no match list is loaded for a search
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

    def test_history_button_still_shows_the_match_list(self):
        with mock.patch.object(self.page, 'searchAndShowFirstPage',
                               mock.AsyncMock(return_value=True)) as listGames, \
                mock.patch.object(self.page.gamesView.gamesTab, 'clickFirstTab') as first:
            run(self.page.showMatchHistory())
        listGames.assert_awaited_once_with()
        first.assert_called_once_with()
        self.assertEqual(self.opened, [])

    def test_history_button_without_games_opens_nothing(self):
        with mock.patch.object(self.page, 'searchAndShowFirstPage',
                               mock.AsyncMock(return_value=False)), \
                mock.patch.object(self.page.gamesView.gamesTab, 'clickFirstTab') as first:
            run(self.page.showMatchHistory())
        first.assert_not_called()


if __name__ == '__main__':
    unittest.main()
