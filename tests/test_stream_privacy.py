"""Regression checks for streamer privacy across settings, cards and overlays."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QWidget

from app.common.config import cfg
from app.common.qfluentwidgets import qconfig
from app.common.signals import signalBus
from app.components import gold_overlay, item_gold_panel
from app.components.rich_tooltip import RichToolTip
from app.view import game_info_interface as gi, main_window, start_interface
from app.view.client_tools_interface import ClientToolsInterface
from app.view.stream_privacy import StreamPrivacyCard
from tests.layout_case import LOCALES, PAGE_WIDTH, LayoutTestCase
from tests.test_game_info_layout import TextPainter
from tests.test_gold_overlay import summaryOf
from tests.test_premade_cards import player, team


class StreamPrivacyTest(LayoutTestCase):
    def setUp(self):
        self.addCleanup(cfg.set, cfg.streamPrivacy, cfg.get(cfg.streamPrivacy), False)
        cfg.set(cfg.streamPrivacy, False, save=False)

    def setPrivate(self, value):
        cfg.set(cfg.streamPrivacy, value, save=False)

    def captureHeader(self, header):
        with patch.object(gi, "QPainter", TextPainter), patch.object(TextPainter, "spans", [], create=True):
            self.assertFalse(header.grab().isNull())
            return " ".join(text for text, _ in TextPainter.spans)

    def test_client_tools_toggle_works_offline_and_uses_preference(self):
        page = ClientToolsInterface()
        page.setClientConnected(False)
        self.show(page, PAGE_WIDTH)
        self.assertTrue(page.streamPrivacyGroup.isEnabled())
        self.assertFalse(page.profileGroup.isEnabled())
        self.assertFalse(page.streamPrivacyCard.isChecked())
        with patch.object(qconfig, "save") as save:
            QTest.mouseClick(page.streamPrivacyCard.switchButton.indicator, Qt.LeftButton)
        save.assert_called_once()
        self.assertTrue(cfg.get(cfg.streamPrivacy))
        self.assertTrue(page.streamPrivacyCard.isChecked())
        self.setPrivate(False)
        self.assertFalse(page.streamPrivacyCard.isChecked())

    def test_toggle_explanation_fits_at_the_small_window_width(self):
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                card = StreamPrivacyCard()
                self.show(card, PAGE_WIDTH)
                self.assertLess(card.minimumSizeHint().width(), PAGE_WIDTH)
                self.assertFalse(card.grab().isNull())

    def test_mask_painted_identity_and_cached_tooltip_and_prevent_profile_open(self):
        page = gi.GameInfoInterface()
        self.show(page, 640)
        original = dict(player(3), name="HiddenRiotName", tagLine="TAG987", level=9876,
                        recentlyChampionName="PreviousPick")
        page.updateAllySummoners(team(original))
        header = page.allyView.items[3].header
        header.setFixedWidth(430)
        header.setPlayerTags('A', 'Private memo')
        card = self.captureHeader(header)
        for text in ("Hidden", "TAG987", "9876", "Private memo"):
            self.assertIn(text, card)

        tooltip = next(text for _, text in header.tips if "HiddenRiotName" in text)
        RichToolTip.showText(header.mapToGlobal(header.nameRect.center()), tooltip, header, header.nameRect)
        self.addCleanup(RichToolTip.hideText)
        self.assertTrue(RichToolTip._instance.isVisible())

        self.setPrivate(True)
        self.assertFalse(RichToolTip._instance.isVisible())
        self.assertEqual(header.tips, [])
        card = self.captureHeader(header)
        tips = " ".join(text for _, text in header.tips)
        self.assertIn("Ally 1", card)
        self.assertIn("Team A", card)
        self.assertEqual(header.nameWithTag(), "Ally 1")
        self.assertEqual(header.accessibleName(), "Ally 1")
        self.assertTrue(header.avatar.isHidden())
        for secret in ("HiddenRiotName", "TAG987", "9876", "PreviousPick", "Private memo"):
            self.assertNotIn(secret, card)
            self.assertNotIn(secret, tips)

        navigation = QSignalSpy(signalBus.toCareerInterface)
        QTest.mouseClick(header, Qt.LeftButton, pos=header.nameRect.center())
        self.assertEqual(navigation.count(), 0)

        self.setPrivate(False)
        card = self.captureHeader(header)
        self.assertIn("TAG987", card)
        self.assertIn("Private memo", card)
        self.assertFalse(header.avatar.isHidden())
        QTest.mouseClick(header, Qt.LeftButton, pos=header.nameRect.center())
        self.assertEqual(navigation.count(), 1)
        self.assertEqual(navigation.at(0), [original['puuid']])

    def test_privacy_covers_open_and_reopened_player_reports(self):
        from tests.test_jungle_routes import history

        page = gi.GameInfoInterface()
        self.show(page, 640)
        page.updateEnemySummoners(team(dict(player(2), name="RealName", tagLine="HIDDEN", championId=64)))
        column = page.enemyView.items[2]
        samples = history()
        column.setJungleSamples(samples)
        card = column.jungleSection
        self.addCleanup(card.dismiss)
        card.showRoutes()
        self.assertIn("RealName#HIDDEN", card.dialog.windowTitle())

        for private, name in [(True, "Enemy 1"), (False, "RealName#HIDDEN")]:
            self.setPrivate(private)
            self.assertIsNone(card.dialog)
            self.assertIs(card.samples, samples)
            card.showRoutes()
            self.assertEqual(card.dialog.windowTitle(), f"Jungle routes · {name}")
            dialog = card.dialog
            page.enemyView._syncStreamPrivacy(private)
            self.assertIs(card.dialog, dialog)

    def test_private_mode_applies_to_late_cards_and_preserves_champion_icons(self):
        self.setPrivate(True)
        page = gi.GameInfoInterface()
        self.show(page, 640)
        self_info = dict(player(1), isSelf=True)
        enemy_info = dict(player(2), championId=1)
        page.updateAllySummoners(team(self_info))
        page.updateEnemySummoners(team(enemy_info))
        own = page.allyView.items[1].header
        enemy = page.enemyView.items[2].header
        self.assertEqual(own.nameWithTag(), "You")
        self.assertEqual(enemy.nameWithTag(), "Enemy 1")
        self.assertFalse(enemy.avatar.isHidden())
        self.assertTrue(enemy.avatar.progressRing.isHidden())
        own.updateChampion(12, self_info["icon"])
        self.assertFalse(own.avatar.isHidden())
        self.assertTrue(own.avatar.progressRing.isHidden())
        enemy.updateChampion(0, enemy_info["icon"])
        self.assertTrue(enemy.avatar.isHidden())

    def test_recent_game_never_dispatches_identifying_arguments_in_private_mode(self):
        game = dict(gameId=4242, name='Ranked', queueId=420, shortTime='12/30', championId=1,
                    kills=2, deaths=3, assists=4, win=True, remake=False)
        column = gi.PlayerColumn(player(3, [game]))
        self.show(column, 400)
        navigation = QSignalSpy(signalBus.gameInfoBarClicked)
        row = column.gameRows[0]
        row.clicked.emit()
        self.assertEqual(navigation.count(), 1)
        self.setPrivate(True)
        row.clicked.emit()
        self.assertEqual(navigation.count(), 1)

    def test_pending_offline_profile_navigation_stops_when_privacy_turns_on(self):
        async def identify(_):
            self.setPrivate(True)
            return "remote-player"

        window = SimpleNamespace(isClientProcessRunning=False, _MainWindow__offlinePlayerId=AsyncMock(side_effect=identify),
                                 checkAndSwitchTo=Mock(), careerInterface=Mock())
        openGame = main_window.MainWindow._MainWindow__onGameInfoBarClicked.__wrapped__
        asyncio.run(openGame(window, 'test-id', 'Name', '4242'))
        window._MainWindow__offlinePlayerId.assert_awaited_once_with('test-id')
        window.checkAndSwitchTo.assert_not_called()

    def test_live_panel_tooltip_and_overlay_hide_riot_name_even_without_champion(self):
        summary = summaryOf([(3000, 1900)])
        first, second = summary["rankings"]
        first.update(name="RiotAccountOne#NA1", championName="")
        second.update(name="RiotAccountTwo#EUW", championName="Ahri")
        content = item_gold_panel.ItemGoldContent()
        self.show(content, 640)
        content.setSummary(summary)
        self.assertFalse(content.grab().isNull())
        self.assertTrue(any("RiotAccountTwo" in text for _, text in content.tips))

        overlay = gold_overlay.GoldOverlay()
        self.addCleanup(overlay.deleteLater)
        overlay.setSummary(summary)
        image = QImage(overlay.size(), QImage.Format_ARGB32_Premultiplied)
        image.fill(0)

        def overlayText():
            strings = []
            with patch.object(item_gold_panel, "drawText", side_effect=lambda *args: strings.append(args[2])):
                with QPainter(image) as painter:
                    overlay.drawContent(painter)
            return strings

        self.assertIn("R", overlayText())
        self.setPrivate(True)
        self.assertEqual(content.tips, [])
        self.assertFalse(content.grab().isNull())
        tips = [text for _, text in content.tips]
        self.assertFalse(any("RiotAccount" in text for text in tips))
        self.assertTrue(any("Ahri" in text for text in tips))
        shown = overlayText()
        self.assertIn("Ahri", shown)
        self.assertIn("?", shown)
        self.assertNotIn("R", shown)
        self.setPrivate(False)
        self.assertIn("R", overlayText())

    def test_sidebar_disables_profile_shortcut_and_drops_in_flight_identity(self):
        avatar = SimpleNamespace(name='', setToolTip=Mock(), toolTip=Mock(return_value=''), repaint=Mock(),
                                 installEventFilter=Mock())
        window = SimpleNamespace(tr=str, currentSummoner={'profileIconId': 111, 'gameName': 'PrivateID'},
                                 avatarWidget=avatar, isClientProcessRunning=True,
                                 careerInterface=Mock(), checkAndSwitchTo=Mock(), _avatarTip=Mock())
        methods = main_window.MainWindow
        for name in ("__privateAvatar", "__onStreamPrivacyChanged", "__updateAvatarIconName", "__onAvatarWidgetClicked"):
            attribute = f"_MainWindow{name}"
            setattr(window, attribute, getattr(methods, attribute).__get__(window))

        async def run():
            async def profileIcon(_):
                window._MainWindow__onStreamPrivacyChanged(True)
                self.setPrivate(True)
                return "app/resource/images/gold.png"

            fetch = AsyncMock(side_effect=profileIcon)
            with patch.object(main_window.connector, 'getProfileIcon', fetch):
                await window._MainWindow__updateAvatarIconName()
                fetch.assert_awaited_once()
                self.assertEqual(avatar.name, "League account")
                avatar.setToolTip.assert_called_with("")
                window._avatarTip.hideToolTip.assert_called_once()
                window._MainWindow__onAvatarWidgetClicked()
                window.checkAndSwitchTo.assert_not_called()
                fetch.reset_mock()
                await window._MainWindow__updateAvatarIconName()
                fetch.assert_not_awaited()

            with (patch.object(main_window.connector, 'getProfileIcon', AsyncMock(return_value="app/resource/images/game.png")),
                  patch.object(main_window.connector, 'server', 'NA1')):
                self.setPrivate(False)
                await window._MainWindow__updateAvatarIconName()
            self.assertIn("PrivateID", avatar.name)
            window._MainWindow__onAvatarWidgetClicked()
            window.checkAndSwitchTo.assert_called_once_with(window.careerInterface)

        asyncio.run(run())

    def test_home_account_list_hides_while_enabled(self):
        class AccountPanel(QWidget):
            busyChanged = Signal(bool)

            @staticmethod
            def isSupported():
                return True

        from PySide6.QtWidgets import QVBoxLayout

        panel = AccountPanel()
        QVBoxLayout(panel)
        panel.isBusy = lambda: False
        with patch.object(start_interface, 'AccountPanel', Mock(return_value=panel, isSupported=lambda: True)):
            start = start_interface.StartInterface()
            self.show(start, 640)
            self.assertTrue(panel.isVisible())
            self.setPrivate(True)
            self.assertTrue(panel.isHidden())
            self.setPrivate(False)
            self.assertTrue(panel.isVisible())
