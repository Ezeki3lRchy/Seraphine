"""Offscreen Star invitation tests with synthetic history and isolated settings."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTranslator, Signal
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea, QVBoxLayout, QWidget

from app.common.config import cfg
from app.common.signals import SignalBus
from app.common.update_progress import progressPayload
from app.view import star_invitation as star
from app.view.main_window import MainWindow
from tests import test_history_refresh as history


class Page(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.vBoxLayout = QVBoxLayout(self)
        self.gameInfoArea = QScrollArea()
        self.vBoxLayout.addWidget(self.gameInfoArea)
        self.historyFilters = self
        self.moreButton = QPushButton()
        self.vBoxLayout.addWidget(self.moreButton)
        self.historyReady = True
        self.detailPanel = None


class Host(QWidget):
    """Use the real MainWindow wiring and decision without starting any listeners."""
    showNoticeMessageBox = Signal(str)
    showUpdateMessageBox = Signal(dict)
    periodicUpdateFound = Signal(dict)
    _MainWindow__canInvite = MainWindow._MainWindow__canInvite

    def __init__(self, page):
        super().__init__()
        self.resize(820, 620)
        self.careerInterface = page
        QVBoxLayout(self).addWidget(page)
        self.searchInterface = page
        self._gameStatus = 'Lobby'
        self.isClientProcessRunning = True
        self.isGaming = self.updateBoxOpen = self.manualCheckBusy = self._applyingUpdate = False
        self._updateProgressBar = self._updateReadyBar = self.periodicCheckThread = None
        self.checkUpdateThread, self.checkNoticeThread = Mock(), Mock()
        self.checkUpdateThread.isRunning.return_value = self.checkNoticeThread.isRunning.return_value = False
        self.backgroundUpdater = Mock()
        self.backgroundUpdater.isBusy.return_value = False
        MainWindow._MainWindow__initStarInvitation(self)


class InvitationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        assert cls.app.platformName() == 'offscreen'

    def setUp(self):
        self.settings = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'config.json'
        self.enterContext(patch.object(cfg, 'file', self.settings))
        self.addCleanup(cfg.set, cfg.starInvitationSeen, cfg.get(cfg.starInvitationSeen), save=False)
        cfg.set(cfg.starInvitationSeen, False, save=False)
        self.desktop = self.enterContext(patch.object(star, 'QDesktopServices'))
        # Don't send synthetic match or update events into other windows awaiting Qt cleanup.
        self.bus = SignalBus()
        self.enterContext(patch.object(star, 'signalBus', self.bus))
        self.host = Host(Page())
        self.addCleanup(self.host.deleteLater)
        self.addCleanup(self.host.close)
        self.host.show()
        self.host.activateWindow()
        self.app.processEvents()
        self.page = self.host.careerInterface
        self.card = self.host.findChild(star.StarInvitation)

    def scroll(self):
        event = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(), QPoint(0, -120),
                            Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
        self.app.sendEvent(self.page.gameInfoArea.viewport(), event)

    def expire(self):
        self.assertTrue(self.card._delay.isActive())
        self.card._delay.stop()
        self.card._delay.timeout.emit()
        self.app.processEvents()

    def offer(self):
        self.scroll()
        self.expire()
        self.assertTrue(self.card.isVisible())

    def test_fresh_card_construction_and_own_hide_do_not_cancel_browsing(self):
        # Fluent Widgets installs an event filter on the card itself during construction.
        self.assertIsNotNone(self.card)
        self.assertTrue(self.card.isHidden())
        self.scroll()
        self.app.sendEvent(self.card, QEvent(QEvent.Hide))
        self.expire()
        self.assertTrue(self.card.isVisible())
        self.card.decline.click()
        self.assertFalse(self.card.isVisible())

    def test_auto_open_and_unknown_game_state_do_not_consume_invitation(self):
        self.assertFalse(self.card.isVisible())
        self.assertFalse(self.card._delay.isActive())
        for phase in (None, '', 'Matchmaking', 'ReadyCheck', 'ChampSelect', 'GameStart',
                      'InProgress', 'Reconnect', 'WaitingForStatus'):
            with self.subTest(phase=phase):
                self.host._gameStatus = phase
                self.scroll()
                self.assertFalse(self.card._delay.isActive())
        self.assertFalse(self.settings.exists())
        self.host._gameStatus = 'None'
        self.offer()
        self.assertFalse(self.card.openButton.hasFocus())
        self.assertFalse(self.card.decline.hasFocus())
        self.desktop.openUrl.assert_not_called()

    def test_recheck_after_browsing_before_display(self):
        for target, name, busy in (
                (self.host, '_gameStatus', 'ReadyCheck'), (self.host, 'isGaming', True),
                (self.page, 'historyReady', False), (self.page, 'detailPanel', object()),
                (self.host, 'isClientProcessRunning', False), (self.host, 'updateBoxOpen', True),
                (self.host, 'manualCheckBusy', True), (self.host, '_updateProgressBar', object()),
                (self.host, '_updateReadyBar', object()), (self.host, '_applyingUpdate', True),
                (self.host, 'periodicCheckThread', object()),
                (self.host.checkNoticeThread, 'isRunning', lambda: True),
                (self.host.checkUpdateThread, 'isRunning', lambda: True),
                (self.host.backgroundUpdater, 'isBusy', lambda: True),
                (self.host, 'isActiveWindow', lambda: False),
                (self.host, 'isMinimized', lambda: True)):
            with self.subTest(condition=name):
                self.page.changed.emit()
                with patch.object(target, name, busy):
                    self.expire()
                self.assertFalse(self.card.isVisible())
                self.assertFalse(cfg.get(cfg.starInvitationSeen))
        # the search bar stays enabled with no client: only the client state counts
        self.host.isClientProcessRunning = False
        self.scroll()
        self.assertFalse(self.card._delay.isActive())
        self.host.isClientProcessRunning = True
        self.offer()

    def test_modal_popup_and_hidden_page_defer_without_saving(self):
        for method in ('activeModalWidget', 'activePopupWidget'):
            self.scroll()
            with patch.object(QApplication, method, return_value=self.host):
                self.expire()
        self.scroll()
        self.page.hide()
        self.assertFalse(self.card._delay.isActive())
        self.assertFalse(self.settings.exists())
        self.page.show()
        self.app.processEvents()
        self.offer()

    def test_open_match_waits_for_return_to_the_overview(self):
        self.bus.careerGameBarClicked.emit('1')
        self.page.detailPanel = object()
        self.app.processEvents()
        self.assertFalse(self.card._delay.isActive())
        self.bus.careerGameBarClicked.emit('1')
        self.page.detailPanel = None
        self.app.processEvents()
        self.expire()
        self.assertTrue(self.card.isVisible())

    def test_decline_is_remembered_on_next_window_and_only_stores_seen(self):
        self.offer()
        self.card.decline.click()
        self.assertFalse(self.card.isVisible())
        self.desktop.openUrl.assert_not_called()
        settings = json.loads(self.settings.read_text(encoding='utf-8'))
        self.assertIs(settings['Other']['StarInvitationSeen'], True)
        other = Host(Page())
        self.addCleanup(other.deleteLater)
        self.assertIsNone(other.findChild(star.StarInvitation))

    def test_escape_dismisses_without_navigation(self):
        self.offer()
        self.card.openButton.setFocus()
        QTest.keyClick(self.card.openButton, Qt.Key_Escape)
        self.assertFalse(self.card.isVisible())
        self.desktop.openUrl.assert_not_called()
        self.assertTrue(cfg.get(cfg.starInvitationSeen))

    def test_only_explicit_click_opens_the_repository_once(self):
        self.offer()
        self.desktop.openUrl.assert_not_called()
        self.card.openButton.click()
        self.card.openButton.click()
        self.desktop.openUrl.assert_called_once()
        self.assertEqual(self.desktop.openUrl.call_args.args[0].toString(),
                         'https://github.com/Ezeki3lRchy/Seraphine')
        self.assertFalse(self.card.isVisible())

    def test_failed_browser_action_leaves_selectable_link_and_close(self):
        self.desktop.openUrl.return_value = False
        self.offer()
        self.card.openButton.click()
        self.assertTrue(self.card.isVisible())
        self.assertEqual(self.card.caption.text(), star.GITHUB_URL)
        self.assertTrue(self.card.caption.textInteractionFlags() & Qt.TextSelectableByKeyboard)
        self.assertFalse(self.card.openButton.isVisible())
        self.card.decline.click()
        self.assertFalse(self.card.isVisible())
        self.desktop.openUrl.assert_called_once()

    def test_new_game_or_update_yields_without_another_invitation(self):
        self.scroll()
        self.host.showNoticeMessageBox.emit('notice')
        self.assertFalse(self.card._delay.isActive())
        self.scroll()
        self.bus.recordingContext.emit('ChampSelect', None)
        self.assertFalse(self.card._delay.isActive())
        self.offer()
        self.bus.updateProgressChanged.emit(progressPayload('downloading', '1.4.11', 20, 100))
        self.assertFalse(self.card.isVisible())
        self.assertTrue(cfg.get(cfg.starInvitationSeen))

    def test_settings_save_failure_skips_prompt(self):
        self.scroll()
        with patch.object(cfg, 'save', side_effect=PermissionError()):
            self.expire()
        self.assertFalse(self.card.isVisible())
        self.desktop.openUrl.assert_not_called()

    def test_all_translations_are_present_and_fit(self):
        for locale in ('zh_CN', 'ja_JP', 'ko_KR', 'fr_FR'):
            with self.subTest(locale=locale):
                translator = QTranslator()
                self.assertTrue(translator.load(f'app/resource/i18n/Seraphine.{locale}.qm'))
                self.app.installTranslator(translator)
                try:
                    host = Host(Page())
                    card = host.findChild(star.StarInvitation)
                    host.show()
                    card.show()
                    self.app.processEvents()
                    for control, original in ((card.title, 'Enjoying Seraphine?'),
                                              (card.caption, 'You can give it a Star on GitHub.'),
                                              (card.openButton, 'Open GitHub'), (card.decline, 'No thanks')):
                        self.assertNotEqual(control.text(), original)
                        self.assertTrue(control.isVisible())
                        self.assertTrue(card.rect().contains(control.geometry()))
                    self.assertFalse(card.openButton.geometry().intersects(card.decline.geometry()))
                    self.desktop.openUrl.return_value = False
                    card.openButton.click()
                    self.assertNotEqual(card.title.text(), 'Could not open GitHub. Copy this link instead.')
                    self.assertNotEqual(card.decline.text(), 'Close')
                    host.close()
                    host.deleteLater()
                finally:
                    self.app.removeTranslator(translator)


class CareerLoadTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        assert cls.app.platformName() == 'offscreen'

    async def test_automatic_load_then_error_with_previous_rows_needs_a_successful_retry(self):
        history.HistoryRefreshTests.setUp(self)
        self.addCleanup(cfg.set, cfg.starInvitationSeen, cfg.get(cfg.starInvitationSeen), save=False)
        cfg.set(cfg.starInvitationSeen, False, save=False)
        host = Host(self.page)
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        host.show()
        host.activateWindow()
        self.app.processEvents()
        card = host.findChild(star.StarInvitation)
        await history.HistoryRefreshTests.load(self)
        self.app.processEvents()
        self.assertTrue(self.page.historyReady)
        self.assertFalse(card._delay.isActive())
        self.filters.changed.emit()
        self.assertTrue(card._delay.isActive())
        with patch('app.view.career_interface.InfoBar'):
            await self.page.updateInterface(summoner={'errorCode': 'error'})
        self.assertTrue(self.page.games['games'])
        self.assertFalse(self.page.historyReady)
        self.filters.changed.emit()
        self.assertFalse(card._delay.isActive())
        await history.HistoryRefreshTests.load(self)
        self.assertTrue(self.page.historyReady)
        self.assertFalse(card._delay.isActive())
        self.filters.changed.emit()
        self.assertTrue(card._delay.isActive())
        self.assertFalse(cfg.get(cfg.starInvitationSeen))
