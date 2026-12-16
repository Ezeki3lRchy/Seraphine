"""Exercise only temporary OBS settings and synthetic process lists."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.lol import obs_setup as setup


class ObsSetupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / 'config.json'
        self.config = dict(first_load=False, server_port=4777, server_enabled=False, auth_required=True,
                           server_password='synthetic-password', alerts_enabled=True, extra={'future': '值'})
        self.enterContext(patch.object(setup, '_config_path', return_value=self.path))
        self.processes = self.enterContext(patch.object(setup.psutil, 'process_iter', return_value=[]))

    def write(self, **kwargs):
        raw = json.dumps({**self.config, **kwargs}, ensure_ascii=False, indent=3).encode('utf-8-sig') + b'\r\n'
        self.path.write_bytes(raw)
        return raw

    def error(self, code, action=setup.enable_server):
        with self.assertRaises(setup.SetupError) as raised:
            action()
        self.assertEqual(raised.exception.code, code)
        self.assertNotIn('synthetic-password', str(raised.exception))

    def test_enables_only_switch_then_reads_without_writing(self):
        raw = self.write()
        first = setup.enable_server()
        self.assertTrue(first.changed)
        self.assertEqual(first.port, 4777)
        self.assertEqual(first.password, 'synthetic-password')
        self.assertNotIn(first.password, repr(first))
        expected = raw.replace(b'"server_enabled": false', b'"server_enabled": true')
        self.assertEqual(self.path.read_bytes(), expected)
        self.processes.reset_mock()
        for action in (setup.enable_server, setup.read_connection):
            self.assertEqual(action(), setup.Connection(4777, first.password))
        self.processes.assert_not_called()
        self.assertEqual(self.path.read_bytes(), expected)
        backup, = self.root.glob('config.seraphine-*.bak')
        self.assertEqual(backup.read_bytes(), raw)
        self.assertEqual(set(self.root.iterdir()), {self.path, backup})
        if os.name != 'nt':
            self.assertEqual(backup.stat().st_mode & 0o077, 0)
            self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_startup_respects_disabled_server_and_password_changes(self):
        raw = self.write()
        self.error('disabled', setup.read_connection)
        self.assertEqual(self.path.read_bytes(), raw)
        self.write(server_enabled=True, server_password='rotated', server_port=12345)
        self.assertEqual(setup.read_connection(), setup.Connection(12345, 'rotated'))
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_never_enables_without_authentication(self):
        for settings in ({'auth_required': False}, {'server_password': ''}, {'server_password': '  '}):
            with self.subTest(settings=settings):
                raw = self.write(**settings)
                self.error('unsafe')
                self.assertEqual(self.path.read_bytes(), raw)
        raw = self.write(auth_required=False, server_enabled=True)
        self.assertEqual(setup.enable_server(), setup.Connection(4777, ''))
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_unknown_or_incomplete_config_left_untouched(self):
        self.error('missing')
        self.assertFalse(self.path.exists())
        for data in (b'{}', b'\xff', b'{"invalid"', b'[]', b'x' * 65537,
                     self.write()[:-3] + b',"server_enabled": false}'):
            with self.subTest(prefix=data[:10]):
                self.path.write_bytes(data)
                self.error('invalid')
                self.assertEqual(self.path.read_bytes(), data)
        for values in ({'first_load': True}, {'server_port': True}, {'server_port': 65536}, {'server_port': 0},
                       {'server_port': '4455'}, {'auth_required': 0}, {'server_enabled': 'false'},
                       {'server_password': None}, {'server_password': 'bad\0password'}, {'extra': float('nan')},
                       {'extra': {'server_enabled': False}}):
            with self.subTest(values=values):
                data = self.write(**values)
                self.error('invalid')
                self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_live_obs_blocks_enable_only(self):
        for name in ('obs64.exe', 'OBS32.exe', 'OBS'):
            with self.subTest(name=name):
                self.processes.return_value = [SimpleNamespace(info={'name': name})]
                raw = self.write()
                self.error('running')
                self.assertEqual(self.path.read_bytes(), raw)
                self.write(server_enabled=True)
                self.assertFalse(setup.enable_server().changed)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_launch_during_backup_does_not_overwrite(self):
        self.processes.side_effect = [[], [SimpleNamespace(info={'name': 'obs64.exe'})]]
        raw = self.write()
        self.error('running')
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertFalse(list(self.root.glob('*.tmp')))

    def test_external_update_before_replace_wins(self):
        self.write()
        other = b'{"other":"external edit"}'
        with patch.object(setup, '_require_closed') as check:
            check.side_effect = lambda: self.path.write_bytes(other) if check.call_count == 2 else None
            self.error('write')
        self.assertEqual(self.path.read_bytes(), other)
        self.assertFalse(list(self.root.glob('*.tmp')))

    def test_changed_backup_or_staged_config_does_not_replace_original(self):
        for suffix in ('.tmp', '.bak'):
            with self.subTest(suffix=suffix), patch.object(setup, '_require_closed') as check:
                raw = self.write()
                previous = set(self.root.iterdir())

                def change_file():
                    if check.call_count == 2:
                        new_file, = set(self.root.glob('config.seraphine-*' + suffix)) - previous
                        new_file.write_bytes(b'{}')

                check.side_effect = change_file
                self.error('write')
                self.assertEqual(self.path.read_bytes(), raw)
                self.assertFalse(list(self.root.glob('*.tmp')))

    def test_restoring_original_backup_disables_automatic_connection(self):
        raw = self.write()
        setup.enable_server()
        backup, = self.root.glob('config.seraphine-*.bak')
        self.path.write_bytes(backup.read_bytes())
        self.error('disabled', setup.read_connection)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(list(self.root.glob('*.bak')), [backup])

    def test_backup_failure_aborts_write(self):
        raw = self.write()
        with patch.object(setup.os, 'fsync', side_effect=OSError):
            self.error('write')
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), raw)

    def test_failed_replace_preserves_original_and_complete_backups(self):
        raw = self.write()
        old = self.root / 'config.seraphine-previous.bak'
        old.write_bytes(b'old')
        with patch.object(setup.os, 'replace', side_effect=PermissionError):
            self.error('write')
        self.assertEqual(old.read_bytes(), b'old')
        self.assertEqual(self.path.read_bytes(), raw)
        backup, = set(self.root.iterdir()) - {self.path, old}
        self.assertEqual(backup.suffix, '.bak')
        self.assertEqual(backup.read_bytes(), raw)

    def test_linked_or_redirected_files_rejected(self):
        raw = self.write()
        link = self.root / 'alias'
        link.hardlink_to(self.path)
        self.error('invalid')
        link.unlink()
        with patch.object(Path, 'resolve', return_value=link):
            self.error('invalid')
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(list(self.root.iterdir()), [self.path])


class ObsPathTests(unittest.TestCase):
    def test_standard_profile_only(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base)
            relative = Path('obs-studio/plugin_config/obs-websocket/config.json')
            with patch.object(setup.sys, 'platform', 'win32'), patch.dict(os.environ, APPDATA=base):
                self.assertEqual(setup._config_path(), root / relative)
                os.environ['APPDATA'] = 'relative'
                with self.assertRaises(setup.SetupError):
                    setup._config_path()
            with patch.object(setup.sys, 'platform', 'darwin'), patch.object(Path, 'home', return_value=root):
                self.assertEqual(setup._config_path(), root / 'Library/Application Support' / relative)
