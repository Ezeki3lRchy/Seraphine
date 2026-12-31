"""Exercise the editor, panel and game lifecycle with fake input and fake game data."""
import asyncio
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app.common.config import cfg
from app.common.quick_message_input import Result
from app.common.qfluentwidgets import Theme, qconfig, setTheme
from app.common.signals import signalBus
from app.lol.live_client import LiveClientPoller
from app.view.quick_messages import Preferences, QuickMessages
from tests.layout_case import LayoutTestCase, LOCALES
from tests.test_live_client import load as live_payload
from tests.test_quick_messages import live_summary


class OneClickChatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(cfg.set, cfg.quickMessages, cfg.get(cfg.quickMessages), save=False)
        self.addCleanup(cfg.set, cfg.streamPrivacy, cfg.get(cfg.streamPrivacy), save=False)
        cfg.set(cfg.streamPrivacy, False, save=False)
        self.config = dict(enabled=True, text='先撤\n回城😀\n等我', oneClick=True, preset='score')
        cfg.set(cfg.quickMessages, self.config, save=False)
        self.window = QWidget()
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.native = Mock()
        self.native.register.return_value = True
        self.register = Mock(return_value=self.native)
        self.foreground = Mock(return_value=42)
        self.submit = Mock(return_value=Result.REQUESTED)
        self.clipboard = Mock()
        self.messages = QuickMessages(self.window, registrar=self.register, foreground=self.foreground,
                                      clipboard=self.clipboard, submit=self.submit)
        self.addCleanup(self.messages.close)

    def start(self, game_id=1):
        self.messages.setPhase('InProgress', {'gameData': {'gameId': game_id}})
        self.messages.sample(live_summary())
        signalBus.livePlayerSampled.emit(True, time.perf_counter())

    def press(self):
        self.register.call_args.args[1]()
        self.app.processEvents()

    def openPanel(self):
        self.start()
        self.press()
        panel = self.messages._panel
        self.assertTrue(panel.isVisible())
        return panel

    def test_no_upgrade_opt_in_and_malformed_setting_cannot_select_chat(self):
        for v in (None, 1, 'true', {}, ['enabled']):
            self.assertFalse(Preferences.read({'enabled': True, 'oneClick': v}).oneClick)
        cfg.set(cfg.quickMessages, {'enabled': True, 'preset': 'custom', 'text': 'copy me'}, save=False)
        self.start()
        self.press()
        self.clipboard.setText.assert_called_once_with('copy me')
        self.submit.assert_not_called()
        self.assertIsNone(self.messages._panel)

    def test_shortcut_only_toggles_and_each_distinct_click_selects_immediately(self):
        p = self.openPanel()
        self.submit.assert_not_called()
        self.assertEqual(self.messages.lines(), ('先撤', '回城😀', '等我'))
        QTest.mouseClick(p.rows[1], Qt.LeftButton)
        self.submit.assert_called_once_with(42, '回城😀')
        self.assertTrue(p.isVisible())
        self.assertTrue(all(row.isEnabled() for row in p.rows))
        QTest.mouseClick(p.rows[1], Qt.LeftButton)
        QTest.mouseClick(p.rows[2], Qt.LeftButton)
        self.press()
        self.assertFalse(p.isVisible())
        self.press()
        q = self.messages._panel
        self.assertEqual(self.submit.call_count, 3)
        QTest.mouseClick(q.rows[0], Qt.LeftButton)
        self.app.processEvents()
        self.assertEqual([c.args for c in self.submit.call_args_list],
                         [(42, '回城😀'), (42, '回城😀'), (42, '等我'), (42, '先撤')])
        self.assertFalse(self.clipboard.mock_calls)

    def test_hidden_panel_invalid_rows_and_reconfiguration_do_not_send(self):
        p = self.openPanel()
        p.selected.emit(-1)
        p.selected.emit(3)
        p.hide()
        p.selected.emit(0)
        self.press()
        active = self.messages._panel
        cfg.set(cfg.quickMessages, dict(self.config, text='不同的话'), save=False)
        active.selected.emit(0)
        self.assertFalse(active.isVisible())
        self.submit.assert_not_called()

    def test_save_then_ctrl_shift_f8_during_game_start_only_opens_the_panel(self):
        cfg.set(cfg.quickMessages, {}, save=False)
        self.foreground.return_value = None
        self.messages.setPhase('GameStart', {'gameData': {'gameId': 1}})
        self.messages.edit()
        d = self.messages._dialog
        d.action.setCurrentIndex(d.action.findData('panel'))
        d.editor.setPlainText('Group mid')
        d.enable.setChecked(True)
        d.save.click()
        self.assertIsNone(self.messages._dialog)
        self.assertTrue(self.messages._watch.isActive())
        self.native.register.assert_not_called()
        self.foreground.return_value = 42
        self.messages._onAppStateChanged(Qt.ApplicationInactive)
        self.app.processEvents()
        self.native.register.assert_called_once_with('F8', 'shift')
        self.press()
        panel = self.messages._panel
        self.assertTrue(panel.isVisible())
        self.assertEqual(panel.rows[0].text, 'Group mid')
        signalBus.livePlayerSampled.emit(True, time.perf_counter())
        self.assertFalse(panel.rows[0].isEnabled())
        panel.selected.emit(0)
        self.messages.setPhase('InProgress', None)
        self.assertTrue(panel.isVisible())
        self.assertFalse(panel.rows[0].isEnabled())
        signalBus.livePlayerSampled.emit(True, time.perf_counter())
        self.assertTrue(panel.rows[0].isEnabled())
        self.submit.assert_not_called()
        self.assertFalse(self.clipboard.mock_calls)
        self.press()
        self.assertFalse(panel.isVisible())

    def test_reopened_unchanged_editor_does_not_swallow_the_game_shortcut(self):
        self.start()
        self.foreground.return_value = None
        self.messages._updateShortcut()
        self.messages.edit()
        self.foreground.return_value = 42
        self.messages._updateShortcut()
        self.press()
        self.assertIsNone(self.messages._dialog)
        self.assertTrue(self.messages._panel.isVisible())
        self.submit.assert_not_called()

    def test_editor_dismissal_cannot_open_the_panel_after_a_focus_change(self):
        self.start()
        self.messages.edit()
        self.messages._dialog.finished.connect(lambda: setattr(self.foreground, 'return_value', None))
        self.press()
        self.assertIsNone(self.messages._dialog)
        self.assertIsNone(self.messages._panel)
        self.submit.assert_not_called()

    def test_pending_focus_check_respects_privacy_replay_and_match_end(self):
        for action in ('privacy', 'replay', 'end'):
            with self.subTest(action=action):
                self.foreground.return_value = None
                cfg.set(cfg.streamPrivacy, False, save=False)
                self.messages.setPhase('GameStart', {'gameData': {'gameId': 1}})
                self.messages._onAppStateChanged(Qt.ApplicationInactive)
                self.foreground.return_value = 42
                if action == 'privacy':
                    cfg.set(cfg.streamPrivacy, True, save=False)
                elif action == 'replay':
                    self.messages.setPhase('GameStart', {'gameData': {'isReplay': True}})
                else:
                    self.messages.setPhase('EndOfGame', None)
                self.app.processEvents()
                self.assertFalse(self.messages._watch.isActive())
                self.native.register.assert_not_called()
                self.assertIsNone(self.messages._panel)
        self.submit.assert_not_called()

    def test_shortcut_keeps_a_draft_or_preview_local_and_explains_why(self):
        self.start()
        self.messages.edit()
        d = self.messages._dialog
        self.messages._feedback = Mock()
        d.tryPanel.click()
        self.press()
        self.assertTrue(d._previewPanel.isVisible())
        self.messages._feedback.assert_called_once()
        self.assertIsNone(self.messages._panel)
        d.editor.setPlainText('Unsaved')
        self.messages._feedback.reset_mock()
        self.press()
        self.messages._feedback.assert_called_once()
        self.assertTrue(d.isVisible())
        self.assertEqual(d.editor.toPlainText(), 'Unsaved')
        self.assertEqual(self.messages.preferences.text, self.config['text'])
        self.assertIsNone(self.messages._panel)
        self.submit.assert_not_called()
        self.assertFalse(self.clipboard.mock_calls)

    def test_temporary_shortcut_conflict_recovers_in_the_same_game_without_repeated_toasts(self):
        self.messages._feedback = Mock()
        self.native.register.side_effect = [False, False, True]
        now = time.perf_counter()
        with patch('app.view.quick_messages.time.perf_counter', return_value=now) as clock:
            self.messages.setPhase('InProgress', None)
            self.messages._updateShortcut()
            self.native.register.assert_called_once_with('F8', 'shift')
            self.assertIsNone(self.messages._registered)
            for step in (1, 2):
                clock.return_value = now + 5 * step
                self.messages._updateShortcut()
        self.messages._feedback.assert_called_once()
        self.assertEqual(self.messages._registered, 42)
        self.assertIsNone(self.messages._panel)
        self.press()
        self.assertTrue(self.messages._panel.isVisible())
        self.submit.assert_not_called()

    def test_save_and_open_on_return_does_not_depend_on_a_registered_shortcut(self):
        self.foreground.return_value = None
        self.native.register.return_value = False
        self.start()
        self.messages.edit()
        d = self.messages._dialog
        self.assertTrue(d.openInGame.isVisible())
        d.enable.setChecked(False)
        self.assertFalse(d.openInGame.isEnabled())
        d.enable.setChecked(True)
        d.editor.setPlainText('A new line')
        d.openInGame.click()
        self.assertIsNone(self.messages._dialog)
        self.assertIsNone(self.messages._panel)
        self.foreground.return_value = 42
        self.messages._updateShortcut()
        self.assertIsNone(self.messages._registered)
        panel = self.messages._panel
        self.assertTrue(panel.isVisible())
        self.assertEqual(panel.rows[0].text, 'A new line')
        self.assertFalse(panel.rows[0].isEnabled())  # sample predated the first known process
        panel.selected.emit(0)
        self.submit.assert_not_called()
        signalBus.livePlayerSampled.emit(True, time.perf_counter())
        self.assertTrue(panel.rows[0].isEnabled())
        QTest.mouseClick(panel.rows[0], Qt.LeftButton)
        self.submit.assert_called_once_with(42, 'A new line')
        self.submit.reset_mock()
        self.native.register.return_value = True
        self.messages._retryAt = 0
        self.messages._updateShortcut()
        self.assertIs(self.messages._panel, panel)
        self.assertTrue(panel.isVisible())
        self.press()
        self.assertFalse(panel.isVisible())
        self.foreground.return_value = None
        self.messages._updateShortcut()
        self.foreground.return_value = 42
        self.messages._updateShortcut()
        self.assertIsNone(self.messages._panel)
        self.submit.assert_not_called()

    def test_open_request_survives_a_transient_loss_of_focus_during_registration(self):
        self.foreground.return_value = None
        self.start()
        self.messages.edit()
        self.messages._dialog.openInGame.click()
        self.foreground.side_effect = [42, None, 42, 42]
        self.messages._updateShortcut()
        self.assertIsNone(self.messages._panel)
        self.messages._updateShortcut()
        self.assertTrue(self.messages._panel.isVisible())
        self.submit.assert_not_called()

    def test_delayed_open_request_expires_or_is_cancelled_when_the_context_changes(self):
        self.foreground.return_value = None
        self.messages.edit()
        self.assertFalse(self.messages._dialog.openInGame.isVisible())
        self.messages._dialog.reject()
        for reason in ('timeout', 'privacy', 'match', 'spectator', 'editor', 'disabled'):
            with self.subTest(reason=reason):
                self.messages.setPhase('Lobby', None)
                self.foreground.return_value = None
                cfg.set(cfg.quickMessages, self.config, save=False)
                self.start()
                self.messages.edit()
                self.messages._dialog.openInGame.click()
                if reason == 'privacy':
                    cfg.set(cfg.streamPrivacy, True, save=False)
                    cfg.set(cfg.streamPrivacy, False, save=False)
                elif reason == 'match':
                    self.start(game_id=2)
                elif reason == 'spectator':
                    self.messages.setPhase('InProgress', {'isSpectating': True})
                    self.messages.setPhase('InProgress', {'isSpectating': False})
                elif reason == 'editor':
                    self.messages.edit()
                    self.messages._dialog.reject()
                elif reason == 'disabled':
                    cfg.set(cfg.quickMessages, {}, save=False)
                    cfg.set(cfg.quickMessages, self.config, save=False)
                self.foreground.return_value = 42
                elapsed = 60 if reason == 'timeout' else 0
                with patch('app.view.quick_messages.time.perf_counter', return_value=time.perf_counter() + elapsed):
                    self.messages._updateShortcut()
                self.assertIsNone(self.messages._panel)
                self.submit.assert_not_called()

    def test_custom_or_ai_game_hotkey_works_before_a_two_team_scoreboard_exists(self):
        for queue in (0, 830, 840, 850, 3140):
            with self.subTest(queue=queue):
                self.messages.setPhase('Lobby', None)
                self.messages.setPhase('InProgress', {'gameData': {'queue': {'id': queue}}})
                self.assertEqual(self.messages._registered, 42)
                self.assertIsNone(self.messages.game)
                self.press()
                p = self.messages._panel
                self.assertTrue(p.isVisible())
                self.assertFalse(p.rows[0].isEnabled())
                p.selected.emit(0)
                self.submit.assert_not_called()
                signalBus.livePlayerSampled.emit(True, time.perf_counter())
                self.assertTrue(p.rows[0].isEnabled())
                self.submit.assert_not_called()
                QTest.mouseClick(p.rows[0], Qt.LeftButton)
                self.submit.assert_called_once_with(42, '先撤')
                self.submit.reset_mock()

    def test_a_nested_dispatch_cannot_reenter_the_os_writer(self):
        p = self.openPanel()
        def nested(pid, line):
            p.selected.emit(2)
            return Result.REQUESTED
        self.submit.side_effect = nested
        p.selected.emit(0)
        self.submit.assert_called_once_with(42, '先撤')
        p.selected.emit(1)
        self.assertEqual(self.submit.call_count, 2)

    def test_recheck_foreground_on_click_and_on_watcher_tick(self):
        p = self.openPanel()
        self.foreground.return_value = 43
        p.selected.emit(0)
        self.assertFalse(p.isVisible())
        self.messages._updateShortcut()
        self.press()
        self.foreground.return_value = None
        self.messages._updateShortcut()
        self.assertIsNone(self.messages._panel)
        self.submit.assert_not_called()

    def test_a_replacement_game_process_needs_its_own_live_player_sample(self):
        self.openPanel()
        self.foreground.return_value = None
        self.messages._updateShortcut()
        self.foreground.return_value = 42
        self.messages._updateShortcut()
        self.press()
        self.assertTrue(self.messages._panel.rows[0].isEnabled())
        self.foreground.return_value = 43
        self.messages._updateShortcut()
        self.press()
        replacement = self.messages._panel
        self.assertTrue(replacement.isVisible())
        self.assertFalse(replacement.rows[0].isEnabled())
        replacement.selected.emit(0)
        self.submit.assert_not_called()
        signalBus.livePlayerSampled.emit(True, time.perf_counter())
        QTest.mouseClick(replacement.rows[0], Qt.LeftButton)
        self.submit.assert_called_once_with(43, '先撤')

    def test_pending_player_request_cannot_verify_a_replacement_process(self):
        self.openPanel()
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)

        async def scenario():
            started, resume = asyncio.Event(), asyncio.Event()

            async def fetch():
                started.set()
                await resume.wait()
                return live_payload()

            delivered = asyncio.Event()

            def summary(data):
                self.messages.sample(data)
                delivered.set()

            poller = LiveClientPoller(fetch=fetch, onPlayer=signalBus.livePlayerSampled.emit,
                                      onData=summary, interval=60)
            poller.start()
            try:
                await asyncio.wait_for(started.wait(), 5)
                self.foreground.return_value = 43
                self.messages._updateShortcut()
                self.press()
                p = self.messages._panel
                self.assertFalse(p.rows[0].isEnabled())
                resume.set()
                await asyncio.wait_for(delivered.wait(), 5)
                self.assertFalse(p.rows[0].isEnabled())
                p.selected.emit(0)
                self.submit.assert_not_called()
            finally:
                await poller.aclose()

        loop.run_until_complete(scenario())

    def test_a_poll_on_the_exact_process_boundary_cannot_confirm_a_player(self):
        p = self.openPanel()
        signalBus.livePlayerSampled.emit(True, self.messages._playerSince)
        self.assertFalse(p.rows[0].isEnabled())
        p.selected.emit(0)
        self.submit.assert_not_called()

    def test_discard_pending_shortcut_and_hide_panel_on_privacy_or_new_game(self):
        p = self.openPanel()
        self.register.call_args.args[1]()
        cfg.set(cfg.streamPrivacy, True, save=False)
        self.assertFalse(p.isVisible())
        p.selected.emit(0)
        cfg.set(cfg.streamPrivacy, False, save=False)
        self.app.processEvents()
        self.assertIsNone(self.messages._panel)
        self.press()
        current = self.messages._panel
        self.messages.setPhase('InProgress', {'gameData': {'gameId': 2}})
        self.assertFalse(current.isVisible())
        current.selected.emit(0)
        self.press()
        self.assertFalse(self.messages._panel.rows[0].isEnabled())
        self.submit.assert_not_called()

    def test_spectating_reconnect_and_shutdown_invalidate_clicks(self):
        for action in ('spectating', 'reconnect', 'end', 'close'):
            with self.subTest(action=action):
                p = self.openPanel()
                if action == 'spectating':
                    self.messages.setPhase('InProgress', {'isSpectating': True})
                    self.messages.setPhase('InProgress', None)
                    signalBus.livePlayerSampled.emit(True, time.perf_counter())
                elif action == 'reconnect':
                    self.messages.setPhase('Reconnect', None)
                elif action == 'end':
                    self.messages.setPhase('EndOfGame', None)
                else:
                    self.messages.close()
                self.assertFalse(p.isVisible())
                p.selected.emit(0)
                self.assertFalse(self.messages._watch.isActive())
        self.submit.assert_not_called()

    def test_sample_loss_keeps_the_panel_visible_but_suspends_input(self):
        p = self.openPanel()
        signalBus.livePlayerSampled.emit(False, time.perf_counter())
        self.assertTrue(p.isVisible())
        self.assertFalse(p.rows[0].isEnabled())
        p.selected.emit(0)
        self.submit.assert_not_called()
        signalBus.livePlayerSampled.emit(True, time.perf_counter())
        self.assertTrue(p.rows[0].isEnabled())
        self.submit.assert_not_called()

    def test_old_live_sample_cannot_authorize_input(self):
        p = self.openPanel()
        self.messages._lastSample -= 60
        p.selected.emit(0)
        self.assertFalse(p.rows[0].isEnabled())
        self.submit.assert_not_called()

    def test_reconnect_requires_a_new_sample_in_active_play(self):
        self.openPanel()
        self.messages.setPhase('Reconnect', None)
        self.messages.sample(live_summary())
        signalBus.livePlayerSampled.emit(True, time.perf_counter())
        self.messages.setPhase('InProgress', None)
        self.press()
        p = self.messages._panel
        self.assertFalse(p.rows[0].isEnabled())
        p.selected.emit(0)
        self.messages.sample(live_summary())
        signalBus.livePlayerSampled.emit(True, time.perf_counter())
        self.assertEqual(self.messages._registered, 42)
        self.assertTrue(p.rows[0].isEnabled())
        self.submit.assert_not_called()

    def test_no_retry_or_lockout_after_partial_failure_or_modifiers(self):
        p = self.openPanel()
        self.submit.return_value = Result.MODIFIERS
        p.selected.emit(0)
        self.assertTrue(p.rows[0].isEnabled())
        self.submit.return_value = Result.PERMISSION
        p.selected.emit(0)
        self.submit.return_value = Result.BLOCKED
        p.selected.emit(2)
        self.app.processEvents()
        self.assertEqual(self.submit.call_count, 3)
        self.assertTrue(p.rows[2].isEnabled())
        self.submit.return_value = Result.REQUESTED
        QTest.mouseClick(p.rows[2], Qt.LeftButton)
        self.assertEqual(self.submit.call_count, 4)
        self.assertFalse(self.clipboard.mock_calls)

    def test_editor_preview_is_inert_and_privacy_clears_visible_content(self):
        self.start()
        self.messages.edit()
        d = self.messages._dialog
        self.assertFalse(d.preset.isVisible())
        self.assertTrue(d.editor.isVisible())
        self.assertTrue(d.tryPanel.isVisible())
        self.assertFalse(d.copy.isVisible())
        d.tryPanel.click()
        panel = d._previewPanel
        self.assertTrue(panel.isVisible())
        QTest.mouseClick(panel.rows[1], Qt.LeftButton)
        self.assertIn('回城😀', d.preview.text())
        self.press()
        self.assertIsNone(self.messages._panel)
        cfg.set(cfg.streamPrivacy, True, save=False)
        self.assertFalse(panel.isVisible())
        self.assertFalse(d.editor.toPlainText())
        self.assertNotIn('回城', d.preview.text())
        self.assertFalse(d.tryPanel.isEnabled())
        cfg.set(cfg.streamPrivacy, False, save=False)
        self.assertEqual(d.editor.toPlainText(), self.config['text'])
        for text in ('/all test', '／all test', 'safe\n/mute all'):
            d.editor.setPlainText(text)
            self.assertFalse(d.save.isEnabled())
            self.assertFalse(d.tryPanel.isEnabled())
        self.submit.assert_not_called()
        self.assertFalse(self.clipboard.mock_calls)

    def test_switching_action_keeps_draft_and_setting_until_save(self):
        self.addCleanup(setTheme, qconfig.themeMode.value, save=False)
        cfg.set(cfg.quickMessages, {'enabled': True, 'preset': 'custom', 'text': 'line 1\nline 2'}, save=False)
        self.messages.edit()
        d = self.messages._dialog
        d.action.setCurrentIndex(1)
        self.assertTrue(d.tryPanel.isVisible())
        self.assertFalse(d.enable.isChecked())
        self.app.processEvents()
        for combo in (d.action, d.modifier, d.key):
            self.assertGreaterEqual(combo.height(), 32)
        self.assertLess(d.editor.geometry().bottom(), d.preview.geometry().top())
        d.editor.setPlainText('更改\n草稿')
        for theme in (Theme.LIGHT, Theme.DARK):
            setTheme(theme, save=False)
            d.action.setCurrentIndex(0)
            self.assertTrue(d.copy.isVisible())
            self.assertTrue(d.enable.isChecked())
            d.action.setCurrentIndex(1)
            self.assertEqual(d.editor.toPlainText(), '更改\n草稿')
        self.assertFalse(self.messages.preferences.oneClick)
        d.enable.setChecked(True)
        d.save.click()
        self.assertTrue(self.messages.preferences.oneClick)
        self.assertEqual(self.messages.lines(), ('更改', '草稿'))
        self.submit.assert_not_called()

    def test_new_panel_has_editable_defaults_and_cancel_keeps_off(self):
        cfg.set(cfg.quickMessages, {}, save=False)
        self.messages.edit()
        d = self.messages._dialog
        d.action.setCurrentIndex(1)
        self.assertGreaterEqual(len(d.editor.toPlainText().splitlines()), 3)
        d.enable.setChecked(True)
        d.editor.clear()
        self.assertFalse(d.save.isEnabled())
        d.reject()
        self.assertEqual(self.messages.preferences, Preferences())

    def test_a_panel_click_after_rebinding_cannot_target_a_new_line(self):
        p = self.openPanel()
        QTest.mousePress(p.rows[0], Qt.LeftButton)
        cfg.set(cfg.quickMessages, dict(self.config, text='new content', key='F9'), save=False)
        QTest.mouseRelease(p.rows[0], Qt.LeftButton)
        self.assertIsNone(self.messages._panel)
        self.submit.assert_not_called()

    def test_configured_panel_preview_works_without_a_match_and_its_editor_remains_local(self):
        self.messages.edit()
        d = self.messages._dialog
        d.tryPanel.click()
        q = d._previewPanel
        QTest.mouseClick(q.rows[0], Qt.LeftButton)
        self.assertIn('先撤', d.preview.text())
        d.editor.setPlainText('updated')
        self.assertFalse(q.isVisible())
        self.assertIsNone(d._previewPanel)
        d.reject()
        self.assertEqual(self.messages.preferences.text, self.config['text'])
        self.submit.assert_not_called()
        self.assertFalse(self.clipboard.mock_calls)

    def test_long_preview_echo_fits_while_the_panel_keeps_the_whole_line(self):
        self.messages.edit()
        d = self.messages._dialog
        self.app.processEvents()
        for line in ('a' * 240, '小' * 80, 'two ' * 59 + 'one'):
            d.editor.setPlainText(line)
            self.app.processEvents()
            d.tryPanel.click()
            p = d._previewPanel
            self.app.processEvents()
            QTest.mouseClick(p.rows[0], Qt.LeftButton)
            self.app.processEvents()
            self.assertEqual(p.rows[0].accessibleName(), line)
            self.assertIn('1/1', d.preview.text())
            self.assertLessEqual(d.preview.fontMetrics().horizontalAdvance(d.preview.text()), d.preview.width())
            self.assertLess(d.preview.geometry().bottom(), d.save.geometry().top())
        self.submit.assert_not_called()


class InGameEditorLayoutTest(LayoutTestCase):
    def test_translated_actions_fit_when_a_game_starts_with_the_editor_open(self):
        window = QWidget()
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(window.deleteLater)
        messages = QuickMessages(window, clipboard=Mock(), foreground=lambda: None, submit=Mock())
        self.addCleanup(messages.close)
        messages.preferences = Preferences(enabled=True, text='Group mid', oneClick=True)
        for code in LOCALES:
            with self.subTest(code=code), self.translated(code):
                messages.setPhase('Lobby', None)
                messages.edit()
                d = messages._dialog
                self.app.processEvents()
                self.assertFalse(d.openInGame.isVisible())
                messages.setPhase('InProgress', None)
                self.app.processEvents()
                self.assertTrue(d.openInGame.isVisible())
                if code != 'en_US':
                    self.assertNotEqual(d.openInGame.text(), 'Save and open in game')
                row = d._actions
                buttons = [row.itemAt(i).widget() for i in range(row.count())]
                right = -1
                for b in buttons:
                    if b is not None and b.isVisible():
                        self.assertLess(right, b.x())
                        self.assertTrue(d.rect().contains(b.geometry()))
                        self.assertGreaterEqual(b.width(), b.sizeHint().width())
                        right = b.geometry().right()
                d.reject()
