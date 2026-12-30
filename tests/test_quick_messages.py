import ctypes
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication, QWidget

from app.common.config import cfg
from app.common import quick_message_hotkey as hotkey
from app.common.qfluentwidgets import PushSettingCard
from app.common.signals import signalBus
from app.lol.quick_messages import Game, MessageCycle, custom_lines
from app.view.overlays_interface import OverlaysInterface
from app.view.quick_messages import Preferences, QuickMessageDialog, QuickMessages


def live_summary():
    return {
        'gameTime': 128.9, 'localKnown': True, 'allyTotal': 12000, 'enemyTotal': 11630,
        'allyPlayers': [
            {'name': 'BlueSecret#P1', 'position': 'TOP', 'championName': 'Poppy',
             'kills': 4, 'deaths': 2, 'assists': 1, 'value': 3500},
            {'name': 'BlueSecret#J1', 'position': 'JUNGLE', 'championName': 'Vi',
             'kills': 1, 'deaths': 2, 'assists': 3, 'value': 4110},
        ],
        'enemyPlayers': [
            {'name': 'RedSecret#J1', 'position': 'JUNGLE', 'championName': 'Lee Sin',
             'kills': 2, 'deaths': 0, 'assists': 1, 'value': 4200},
        ],
    }


class MessageModelTest(unittest.TestCase):
    def test_multiline_normalizes_whitespace_and_rejects_commands_or_oversize(self):
        self.assertEqual(custom_lines("  First  line \r\n\n 第二行\t \n Third"), ("First line", "第二行", "Third"))
        self.assertEqual(custom_lines("Push\tmid"), ("Push mid",))
        self.assertEqual(custom_lines("野" * 80), ("野" * 80,))
        for text in ("野" * 81, "x\n" * 13, " \u200f/all text", "/mute all"):
            with self.subTest(text=text[:30]), self.assertRaises(ValueError):
                custom_lines(text)

    def test_game_ignores_spectator_and_uncertain_role_and_never_stores_names(self):
        data = live_summary()
        self.assertIsNone(Game.from_summary(dict(data, localKnown=False)))
        self.assertIsNone(Game.from_summary(dict(data, gameTime=float('nan'))))
        data['enemyPlayers'].append(dict(data['enemyPlayers'][0], championName='Rammus'))
        game = Game.from_summary(data)
        self.assertEqual(game.time, "2:08")
        self.assertEqual(game.team_kills(), (5, 4))
        self.assertEqual(game.player('ally', 'TOP').kda, (4, 2, 1))
        self.assertIsNone(game.player('enemy', 'JUNGLE'))
        self.assertNotIn('Secret', repr(game))
        self.assertNotIn('#J1', repr(game))

    def test_cycle_writes_only_one_line_and_requires_reset_at_end(self):
        writer = Mock()
        cycle = MessageCycle()
        lines = ('a', 'b')
        self.assertEqual(cycle.copy(lines, writer), (1, 2))
        self.assertEqual(cycle.copy(lines, writer), (2, 2))
        self.assertIsNone(cycle.copy(lines, writer))
        self.assertEqual([x.args for x in writer.call_args_list], [('a',), ('b',)])
        cycle.reset()
        self.assertEqual(cycle.copy(lines, writer), (1, 2))

    def test_invalid_preferences_stay_disabled_and_within_the_picker_choices(self):
        prefs = Preferences.read({'enabled': 'yes', 'key': 'Esc', 'preset': {}, 'role': 99})
        self.assertEqual(prefs, Preferences())


class MacBindingTest(unittest.TestCase):
    def test_registry_checks_identity_and_releases_registration_and_handler(self):
        api = Mock()
        api.GetApplicationEventTarget.return_value = 77

        def install(_target, _callback, _count, event, _data, ref):
            spec = ctypes.cast(event, ctypes.POINTER(hotkey._EventSpec)).contents
            self.assertEqual((spec.event_class, spec.kind), (hotkey._fourcc('keyb'), 6))
            ctypes.cast(ref, ctypes.POINTER(ctypes.c_void_p))[0] = 88
            return 0

        def register(key, flags, identity, target, options, ref):
            self.assertEqual((key, flags, target, options), (0x64, (1 << 12) | (1 << 9), 77, 0))
            ctypes.cast(ref, ctypes.POINTER(ctypes.c_void_p))[0] = 99
            event_id = identity.identifier

            def extract(_event, name, param_type, _out_type, size, _actual_size, out):
                self.assertEqual((name, param_type), (hotkey._fourcc('----'), hotkey._fourcc('hkid')))
                self.assertEqual(size, ctypes.sizeof(hotkey._HotkeyID))
                out_id = ctypes.cast(out, ctypes.POINTER(hotkey._HotkeyID)).contents
                out_id.signature, out_id.identifier = identity.signature, event_id
                return 0

            api.GetEventParameter.side_effect = extract
            return 0

        api.InstallEventHandler.side_effect = install
        api.RegisterEventHotKey.side_effect = register
        notify = Mock()
        with patch.object(hotkey.ctypes, 'CDLL', return_value=api):
            binding = hotkey._MacHotkey(notify)
        self.assertTrue(binding.register('F8', 'shift'))
        self.assertEqual(binding._handle(None, 4, None), 0)
        notify.assert_called_once()
        binding.close()
        self.assertEqual(binding._handle(None, 4, None), binding._not_handled)
        notify.assert_called_once()
        api.RemoveEventHandler.assert_called_once()
        api.UnregisterEventHotKey.assert_called_once()


class QuickMessagesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.before = cfg.get(cfg.quickMessages)
        self.privacy = cfg.get(cfg.streamPrivacy)
        cfg.set(cfg.streamPrivacy, False, save=False)
        cfg.set(cfg.quickMessages, {'enabled': True, 'preset': 'custom', 'text': 'Push mid\nSet up vision'}, save=False)
        self.window = QWidget()
        self.clipboard = Mock()
        self.foreground = Mock(return_value=None)
        self.native = Mock()
        self.native.register.return_value = True
        self.factory = Mock(return_value=self.native)
        self.messages = QuickMessages(self.window, clipboard=self.clipboard,
                                      foreground=self.foreground, registrar=self.factory)

    def tearDown(self):
        self.messages.close()
        self.window.deleteLater()
        cfg.set(cfg.quickMessages, self.before, save=False)
        cfg.set(cfg.streamPrivacy, self.privacy, save=False)
        self.app.processEvents()

    def start(self, game_id=123):
        signalBus.recordingContext.emit('InProgress', {'gameData': {'gameId': game_id}})
        signalBus.liveGameDataChanged.emit(live_summary())

    def activate(self):
        self.factory.call_args.args[1]()
        QCoreApplication.processEvents()

    def test_live_foreground_registers_shortcut_and_press_copies_without_typing(self):
        self.start()
        self.factory.assert_not_called()
        self.foreground.return_value = 200
        self.messages._updateShortcut()
        self.native.register.assert_called_once_with('F8', 'shift')
        self.activate()
        self.clipboard.setText.assert_called_once_with('Push mid')
        self.activate()
        self.clipboard.setText.assert_called_with('Set up vision')
        self.activate()
        self.assertEqual(self.clipboard.setText.call_count, 2)

    def test_foreground_is_rechecked_in_queued_callback_before_copy(self):
        self.foreground.return_value = 200
        self.start()
        self.factory.call_args.args[1]()
        self.foreground.return_value = None
        QCoreApplication.processEvents()
        self.clipboard.setText.assert_not_called()
        self.messages._updateShortcut()
        self.native.close.assert_called_once()

    def test_after_match_change_pending_press_is_discarded_and_cycle_resets(self):
        self.foreground.return_value = 200
        self.start()
        self.activate()
        self.factory.call_args.args[1]()
        self.start(234)
        QCoreApplication.processEvents()
        self.assertEqual(self.clipboard.setText.call_count, 1)
        self.activate()
        self.assertEqual([x.args[0] for x in self.clipboard.setText.call_args_list], ['Push mid', 'Push mid'])

    def test_phase_exit_or_spectating_clears_the_shortcut_and_copy(self):
        self.foreground.return_value = 200
        self.start()
        self.native.register.assert_called_once()
        signalBus.liveGameDataChanged.emit(dict(live_summary(), localKnown=False))
        self.native.close.assert_called_once()
        self.assertIsNone(self.messages.copyNext())
        signalBus.recordingContext.emit('', None)
        signalBus.liveGameDataChanged.emit(live_summary())
        self.assertIsNone(self.messages.copyNext())
        self.clipboard.setText.assert_not_called()

    def test_stream_privacy_invalidates_queued_custom_message_and_clears_editor(self):
        self.foreground.return_value = 200
        self.start()
        dialog = QuickMessageDialog(self.messages, self.window)
        dialog.editor.setPlainText('sensitive unsaved text')
        self.factory.call_args.args[1]()
        cfg.set(cfg.streamPrivacy, True, save=False)
        QCoreApplication.processEvents()
        self.clipboard.setText.assert_not_called()
        self.native.close.assert_called_once()
        self.assertFalse(dialog.editor.toPlainText())
        self.assertNotIn('Push mid', dialog.preview.text())
        cfg.set(cfg.streamPrivacy, False, save=False)
        self.assertEqual(dialog.editor.toPlainText(), 'sensitive unsaved text')
        dialog.reject()

    def test_live_presets_report_both_teams_and_selected_champion_without_riot_id(self):
        self.start()
        config = {'enabled': True}
        for preset, needed in (
                ('score', ('5', '2')), ('items', ('12000', '11630')), ('player', ('Lee Sin', '2/0/1'))):
            cfg.set(cfg.quickMessages, dict(config, preset=preset), save=False)
            text, = self.messages.lines()
            self.assertIn('2:08', text)
            for value in needed:
                self.assertIn(value, text)
            self.assertNotIn('Secret', text)
            self.assertNotIn('#J1', text)

    def test_unavailable_native_registration_still_allows_copy_button(self):
        self.foreground.return_value = 200
        self.native.register.return_value = False
        self.start()
        self.messages._updateShortcut()
        self.native.register.assert_called_once()
        dialog = QuickMessageDialog(self.messages, self.window)
        self.assertTrue(dialog.copy.isEnabled())
        dialog.copy.click()
        self.clipboard.setText.assert_called_once_with('Push mid')
        self.assertIn('Set up vision', dialog.preview.text())
        dialog.reject()

    def test_overlays_navigation_opens_preview_with_correct_initial_controls(self):
        page = OverlaysInterface(self.window, quickMessages=self.messages)
        page.build()
        action = next(card for card in page.findChildren(PushSettingCard) if card.titleLabel.text() == "Quick messages")
        action.button.click()
        dialog = self.messages._dialog
        self.assertTrue(dialog.isVisible())
        self.assertIn('Push mid', dialog.preview.text())
        self.assertFalse(dialog.copy.isEnabled())
        self.assertIsNone(self.messages.copyNext())
        dialog.reject()
