"""Offscreen OBS settings, including the real QConfig serialization path."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTranslator
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from app.common.config import cfg
from app.common.qfluentwidgets import BodyLabel, MessageBoxBase, PushButton
from app.common.signals import SignalBus, signalBus
from app.lol import obs_setup
from app.view.obs_settings import ObsPage, ObsSettingsCard


class ObsSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.assertEqual(self.app.platformName(), 'offscreen')
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.folder / 'config.json'
        self.enterContext(patch.object(cfg, 'file', self.config))
        for item in (cfg.obsExecutable, cfg.obsEnabled, cfg.obsPort, cfg.obsFolder, cfg.obsRename, cfg.obsAutoRecord,
                     cfg.obsUseLocalSettings, cfg.obsTipsSeen):
            self.addCleanup(cfg.set, item, cfg.get(item), save=False)
            cfg.set(item, item.defaultValue, save=False)
        self.changes = []
        callback = self.changes.append
        signalBus.obsSettingsChanged.connect(callback)
        self.addCleanup(signalBus.obsSettingsChanged.disconnect, callback)

    def buildCard(self):
        card = ObsSettingsCard()
        self.addCleanup(card.deleteLater)
        self.addCleanup(signalBus.obsStatusChanged.disconnect, card._showStatus)
        self.addCleanup(signalBus.obsDirectoryChanged.disconnect, card._syncFields)
        return card

    def test_apply_and_disable_only_persist_public_settings(self):
        card = self.buildCard()
        self.assertFalse(cfg.get(cfg.obsEnabled))
        self.assertFalse(card.disableButton.isEnabled())
        self.assertEqual((card.port.minimum(), card.port.value(), card.port.maximum()), (1, 4455, 65535))
        self.assertEqual(card.password.echoMode(), QLineEdit.Password)
        self.assertTrue(card.folder.isReadOnly())
        self.assertTrue(card.rename.isChecked())
        self.assertFalse(card.autoRecord.isChecked())
        card.autoRecord.setChecked(True)
        card.password.setText(" secret with spaces ")
        card.port.setValue(4456)
        card._setFolder(self.folder.as_posix())
        card.rename.setChecked(False)
        self.assertEqual(self.changes, [])
        self.assertFalse(self.config.exists())

        card.applyButton.click()
        self.assertEqual(self.changes, [" secret with spaces "])
        self.assertTrue(card.disableButton.isEnabled())
        raw = self.config.read_text(encoding='utf-8')
        self.assertNotIn('secret', raw)
        self.assertEqual(json.loads(raw)['OBS'], {
            'Enabled': True, 'Port': 4456, 'Folder': str(self.folder), 'Rename': False, 'AutoRecord': True,
            'UseLocalSettings': False, 'Executable': ''})
        self.assertTrue(self.buildCard().autoRecord.isChecked())
        self.assertEqual(self.buildCard().password.text(), '')

        signalBus.obsStatusChanged.emit('auth', '')
        self.assertIn('password', card.card.contentLabel.text())
        card.password.setText('changed secret')
        card.applyButton.click()
        card.disableButton.click()
        self.assertEqual(self.changes[1:], ['changed secret', ''])
        self.assertEqual(card.password.text(), '')
        raw = self.config.read_text(encoding='utf-8')
        self.assertNotIn('secret', raw)
        self.assertFalse(json.loads(raw)['OBS']['Enabled'])

    def test_malformed_recording_preferences_never_grant_permission(self):
        self.assertIs(cfg.obsAutoRecord.defaultValue, False)
        self.assertIs(cfg.obsUseLocalSettings.defaultValue, False)
        for item in (cfg.obsAutoRecord, cfg.obsEnabled, cfg.obsRename, cfg.obsUseLocalSettings):
            for value in (None, 'false', 'true', 0, 1, [], {}, False, True):
                with self.subTest(key=item.key, value=value):
                    item.deserializeFrom(value)
                    self.assertIs(cfg.get(item), value is True)

    def test_consent_is_required_before_accessing_obs(self):
        page = ObsPage()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        self.assertCardFits(page)
        with patch.object(obs_setup, 'enable_server') as enable:
            page.card.setupButton.click()
            QTest.qWait(230)
            dialog = page.findChild(MessageBoxBase)
            self.assertTrue(dialog.isVisible())
            self.assertTrue(dialog.rect().contains(dialog.widget.geometry()))
            text = dialog.widget.findChild(BodyLabel)
            self.assertIn('network', text.text())
            self.assertGreaterEqual(text.height(), text.heightForWidth(text.width()))
            dialog.cancelButton.click()
            QTest.qWait(130)
            enable.assert_not_called()
        self.assertFalse(self.config.exists())
        self.assertFalse(self.changes)

    def test_setup_uses_obs_without_copying_the_password_and_can_switch_back(self):
        card = self.buildCard()
        card.password.setText('manual-secret')
        card.autoRecord.setChecked(True)

        async def approve():
            card._startSetup()
            self.assertFalse(card.setupButton.isEnabled())
            card._startSetup()
            await card._setupTask

        result = obs_setup.Connection(4567, 'obs-secret', True)
        with patch.object(obs_setup, 'enable_server', return_value=result) as enable:
            asyncio.run(approve())
            enable.assert_called_once_with()
        self.assertTrue(card.setupButton.isEnabled())
        self.assertEqual(self.changes, [''])
        self.assertIn('Start OBS', card.card.contentLabel.text())
        self.assertEqual(card.password.text(), '')
        self.assertEqual(card.port.value(), 4567)
        self.assertFalse(card.browse.isEnabled())
        self.assertNotIn('secret', self.config.read_text(encoding='utf-8'))
        self.assertTrue(cfg.get(cfg.obsAutoRecord))
        self.assertTrue(cfg.get(cfg.obsUseLocalSettings))
        restored = self.buildCard()
        self.assertFalse(restored.password.isEnabled())
        cfg.set(cfg.obsFolder, str(self.folder), save=False)
        signalBus.obsDirectoryChanged.emit()
        self.assertEqual(restored.folder.text(), str(self.folder))
        restored.applyButton.click()
        self.assertTrue(cfg.get(cfg.obsUseLocalSettings))
        restored.setupButton.click()
        self.assertTrue(restored.browse.isEnabled())
        restored.password.setText('manual-secret')
        restored.applyButton.click()
        self.assertFalse(cfg.get(cfg.obsUseLocalSettings))
        self.assertEqual(self.changes, ['', '', 'manual-secret'])
        self.assertNotIn('secret', self.config.read_text(encoding='utf-8'))

    def test_setup_failure_does_not_connect_or_grant_future_access(self):
        card = self.buildCard()
        for reason in ('missing', 'invalid', 'running', 'unsafe', 'write'):
            with self.subTest(reason=reason), patch.object(obs_setup, 'enable_server',
                                                          side_effect=obs_setup.SetupError(reason)):
                asyncio.run(card._setup())
                self.assertEqual(card.card.contentLabel.text(), card._messages[reason])
                self.assertFalse(self.config.exists())
        with patch.object(cfg, 'file', self.folder), patch.object(
                obs_setup, 'enable_server', return_value=obs_setup.Connection(4578, 'private', True)):
            asyncio.run(card._setup())
        self.assertIn('WebSocket is on', card.card.contentLabel.text())
        self.assertFalse(cfg.get(cfg.obsEnabled))
        self.assertFalse(cfg.get(cfg.obsUseLocalSettings))
        self.assertFalse(self.changes)

    def test_slow_start_is_shown_as_pending_and_updates_to_recording(self):
        bus = SignalBus()
        with (patch('app.view.obs_settings.signalBus', bus),
              patch('app.view.obs_settings.InfoBar.info') as info,
              patch('app.view.obs_settings.InfoBar.warning') as warning):
            card = ObsSettingsCard()
            self.addCleanup(card.deleteLater)
            bus.obsStatusChanged.emit('autoStartPending', '')
            self.assertIn('Waiting for confirmation', card.card.contentLabel.text())
            info.assert_called_once()
            self.assertEqual(info.call_args.args[1], card.card.contentLabel.text())
            self.assertIs(info.call_args.kwargs['parent'], card.window())
            warning.assert_not_called()
            with patch.object(card, '_remindTips'):
                bus.obsStatusChanged.emit('recording', '')
            self.assertEqual(card.card.contentLabel.text(), 'OBS is recording.')

    def test_automatic_control_warnings_are_visible_outside_their_page(self):
        # Other settings pages can still be awaiting Qt's deferred deletion in a full run.
        bus = SignalBus()
        with patch('app.view.obs_settings.signalBus', bus), patch('app.view.obs_settings.InfoBar.warning') as warning:
            card = ObsSettingsCard()
            self.addCleanup(card.deleteLater)
            for state in ('autoUnavailable', 'autoModeUnknown', 'autoStartFailed', 'autoStopFailed', 'autoDetached'):
                warning.reset_mock()
                bus.obsStatusChanged.emit(state, '')
                warning.assert_called_once()
                self.assertEqual(warning.call_args.args[1], card.card.contentLabel.text())
                self.assertIs(warning.call_args.kwargs['parent'], card.window())
            warning.reset_mock()
            bus.obsStatusChanged.emit('disconnected', '')
            warning.assert_not_called()

    def tipsDialog(self, page):
        QTest.qWait(230)
        dialog = page.findChild(MessageBoxBase)
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.rect().contains(dialog.widget.geometry()))
        for label in dialog.widget.findChildren(BodyLabel):
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        return dialog

    def closeDialog(self, dialog):
        dialog.yesButton.click()
        QTest.qWait(130)

    def test_connecting_reminds_until_the_player_opens_the_recording_tips(self):
        page = ObsPage()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        page.resize(1000, 800)
        page.show()
        card = page.card
        for state in ('connecting', 'waitObs', 'disconnected', 'auth'):
            card._showStatus(state, '')
        self.assertIsNone(card._tipsBar)
        card._showStatus('idle', '')
        bar = card._tipsBar
        self.assertTrue(bar.isVisible())
        self.assertLess(bar.duration, 0)
        # The button must not be cut off. Offscreen fonts on Windows are too wide to check the width.
        QTest.qWait(300)
        self.assertLessEqual(bar.geometry().bottom(), page.rect().bottom())
        self.assertTrue(bar.rect().contains(bar.findChild(PushButton).geometry()))
        card._showStatus('recording', '')
        self.assertIs(card._tipsBar, bar)
        # Ignoring the reminder is not the same as having seen the tips.
        self.assertFalse(cfg.get(cfg.obsTipsSeen))

        bar.findChild(PushButton).click()
        dialog = self.tipsDialog(page)
        self.assertIn('NVENC', ' '.join(label.text() for label in dialog.widget.findChildren(BodyLabel)))
        self.closeDialog(dialog)
        self.assertIsNone(card._tipsBar)
        self.assertTrue(json.loads(self.config.read_text(encoding='utf-8'))['Other']['ObsTipsSeen'])
        card._showStatus('idle', '')
        self.assertIsNone(card._tipsBar)
        self.assertFalse(self.changes)
        # The tips stay available in the card.
        card.tipsButton.click()
        self.closeDialog(self.tipsDialog(page))

    def test_closing_the_reminder_counts_even_when_the_config_is_read_only(self):
        card = self.buildCard()
        with patch.object(cfg, 'file', self.folder):
            card._showStatus('recording', '')
            card._tipsBar.closeButton.click()
            self.assertTrue(cfg.get(cfg.obsTipsSeen))
            card._showStatus('idle', '')
        self.assertIsNone(card._tipsBar)

    def test_empty_relative_and_unc_paths_cannot_enable_linking(self):
        card = self.buildCard()
        for path in ('', 'recordings', '//server/share/recordings'):
            with self.subTest(path=path):
                card._setFolder(path)
                card.applyButton.click()
                self.assertIn('local folder', card.card.contentLabel.text())
                self.assertFalse(cfg.get(cfg.obsEnabled))
        self.assertEqual(self.changes, [])
        self.assertFalse(self.config.exists())

    def test_status_uses_plain_text_and_preserves_full_name_on_hover(self):
        card = self.buildCard()
        label = card.card.contentLabel
        name = '中' * 180 + '.mkv'
        signalBus.obsStatusChanged.emit('saved', name)
        self.assertEqual(label.textFormat(), Qt.PlainText)
        self.assertTrue(label.text().startswith('Renamed'))
        self.assertTrue(label.text().endswith('.mkv'))
        self.assertLess(len(label.text()), len(name))
        self.assertEqual(label.toolTip(), name)
        signalBus.obsStatusChanged.emit('remux', name)
        self.assertIn('without renaming', label.text())
        self.assertEqual(label.toolTip(), '')

    def test_save_failure_does_not_connect_or_prevent_session_disable(self):
        card = self.buildCard()
        card._setFolder(self.folder.as_posix())
        card.password.setText('secret')
        card.port.setValue(4456)
        card.autoRecord.setChecked(True)
        # A directory in place of config.json forces a real write error.
        with patch.object(cfg, 'file', self.folder):
            card.applyButton.click()
            self.assertIn("Could not save", card.card.contentLabel.text())
            self.assertFalse(cfg.get(cfg.obsEnabled))
            self.assertFalse(cfg.get(cfg.obsAutoRecord))
            self.assertEqual(cfg.get(cfg.obsPort), 4455)
            self.assertEqual(self.changes, [])
        card.applyButton.click()
        with patch.object(cfg, 'file', self.folder):
            card.disableButton.click()
            self.assertIn("Disabled for this session", card.card.contentLabel.text())
            self.assertFalse(cfg.get(cfg.obsEnabled))
            self.assertEqual(self.changes, ['secret', ''])
            self.assertEqual(card.password.text(), '')

    def test_expanded_card_fits_its_page(self):
        page = ObsPage()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        self.assertCardFits(page)

    def assertCardFits(self, page):
        page.resize(1000, 800)
        page.show()
        self.app.processEvents()
        card = page.card
        card.setExpand(True)
        card.expandAni.setCurrentTime(card.expandAni.duration())
        self.app.processEvents()
        edit = card.port.lineEdit()
        self.assertGreaterEqual(edit.width(), edit.fontMetrics().horizontalAdvance('65535') + 4)
        self.assertGreater(edit.x(), 0)
        card.port.setValue(65535)
        self.assertEqual(edit.text(), '65535')
        self.assertTrue(card.port.rect().contains(edit.geometry()))
        self.assertFalse(edit.geometry().intersects(card.port.upButton.geometry()))
        for widget in (card.setupButton, card.guide, card.tipsButton, card.tipsHint, card.password, card.port, card.folder, card.browse,
                       card.autoRecord, card.autoHint, card.rename,
                       card.disableButton, card.applyButton):
            with self.subTest(widget=type(widget).__name__):
                self.assertGreaterEqual(widget.width(), widget.minimumSizeHint().width())
                topLeft = widget.mapTo(card.viewport(), widget.rect().topLeft())
                self.assertTrue(card.viewport().rect().contains(widget.rect().translated(topLeft)))

    def test_translated_card_on_its_page(self):
        translator = QTranslator()
        self.assertTrue(translator.load('Seraphine.zh_CN', './app/resource/i18n'))
        self.app.installTranslator(translator)
        self.addCleanup(self.app.removeTranslator, translator)
        page = ObsPage()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        card = page.card
        self.assertCardFits(page)
        self.assertEqual(card.card.titleLabel.text(), 'OBS 录像')
        self.assertEqual(card.setupButton.text(), '一键配置 OBS')
        self.assertEqual(card.autoRecord.text(), '自动录制对局')
        self.assertIn('训练模式', card.autoHint.text())
        self.assertIn('5 秒', card.autoHint.text())
        self.assertEqual(card.applyButton.text(), '保存并连接')
        signalBus.obsStatusChanged.emit('recording', '')
        self.assertEqual(card.card.contentLabel.text(), 'OBS 正在录制。')
        signalBus.obsStatusChanged.emit('linked', 'a.mp4')
        self.assertEqual(card.card.contentLabel.text(), '已关联 · a.mp4')
