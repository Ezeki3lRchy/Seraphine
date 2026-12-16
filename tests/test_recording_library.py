"""Real SQLite and no-clobber moves in temporary directories only."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from app.lol import recording_library as lib
from app.lol.recording_match import Match


RESULT = {'mode': '单双排', 'outcome': '胜利', 'champion': '亚索', 'kda': [12, 3, 8], 'duration': 1925}
MATCH = Match('NA1', 987, 'account')


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / 'OBS 录像'
        self.folder.mkdir()
        self.enterContext(patch.object(lib, 'config_dir', return_value=str(self.root)))
        self.library = lib.RecordingLibrary(self.folder)
        self.path = self.folder / 'random.MKV'
        self.path.write_bytes(b'original')
        now = time.time()
        self.rec = lib.Recording(self.path, now - 60, now, (MATCH,), False, False)
        self.target = self.folder / lib.filename(self.rec.started, RESULT, self.path.suffix)

    def rows(self, table):
        with closing(sqlite3.connect(self.library.db)) as db:
            db.row_factory = sqlite3.Row
            return db.execute(f'SELECT * FROM {table}').fetchall()

    def pending(self):
        return self.library.pending(MATCH.account, MATCH.server)

    def add(self):
        self.assertEqual(self.library.remember(self.rec, True), 'waiting')
        return self.pending()[0]

    def test_exact_filename_and_original_file_identity(self):
        before = self.path.stat()
        job = self.add()
        self.assertEqual(self.library.finish(job, RESULT), ('saved', self.target.name))
        self.assertFalse(self.path.exists())
        self.assertRegex(self.target.name, r'^\d{4}-\d\d-\d\d \d\d-\d\d-\d\d \[单双排\] \[胜利\] 亚索 12-3-8 32m05s.MKV$')
        self.assertEqual(self.target.read_bytes(), b'original')
        self.assertTrue(os.path.samestat(before, self.target.stat()))
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.rows('recordings')[0]['target'], self.target.name)
        self.assertEqual(self.rows('recording_matches')[0]['game_id'], 987)
        self.assertEqual(self.library.finish(job, RESULT)[0], 'uncertain')

    def test_no_filename_injection(self):
        result = dict(RESULT, champion='../\x00hello:*/?<>|"\u202e', mode='Solo/Duo\\Ranked')
        name = lib.filename(0, result, '.mp4')
        self.assertIn('Solo Duo Ranked', name)
        self.assertIn('hello', name)
        self.assertNotRegex(name, r'[\x00-\x1f/\\|:<>?"*\u202e]')

    def test_scope_and_non_video(self):
        for candidate in (self.root / 'outside.mkv', Path('relative.mp4'), self.folder / 'x.exe',
                          self.folder / '..' / 'wt.mkv', self.folder / 'secret:ads.mp4',
                          self.folder / 'nested' / 'a.mkv'):
            result = self.library.remember(replace(self.rec, path=candidate), True)
            self.assertEqual(result, 'folder')
        self.assertFalse(self.library.db.exists())

    def test_no_link_for_wrong_match_or_stale_path(self):
        for rec in (replace(self.rec, matches=()), replace(self.rec, started=time.time() + 500),
                    replace(self.rec, stopped=time.time() - 50)):
            self.assertEqual(self.library.remember(rec, True), 'uncertain')
        self.assertFalse(self.library.db.exists())

    def test_reject_hard_links_and_empty_files(self):
        other = self.folder / 'alias.mkv'
        os.link(self.path, other)
        with self.assertRaises(ValueError):
            self.library.remember(self.rec, True)
        empty = self.folder / 'empty.mp4'
        empty.touch()
        with self.assertRaises(ValueError):
            self.library.remember(replace(self.rec, path=empty), True)

    def test_ambiguous_recording_preserves_all_matches(self):
        rec = replace(self.rec, matches=(MATCH, Match('NA1', 988, 'account')))
        self.assertEqual(self.library.remember(rec, True), 'uncertain')
        self.assertEqual([r['game_id'] for r in self.rows('recording_matches')], [987, 988])
        self.assertEqual(self.pending(), [])
        self.assertTrue(self.path.exists())

    def test_confirmed_link_only(self):
        self.assertEqual(self.library.remember(self.rec, False), 'linked')
        self.assertEqual(self.library.remember(self.rec, True), 'uncertain')
        self.assertEqual(len(self.rows('recordings')), 1)
        self.assertEqual(self.pending(), [])

    def test_remux_never_scheduled(self):
        self.assertEqual(self.library.remember(replace(self.rec, remux=True), True), 'remux')
        self.assertEqual(self.pending(), [])

    def test_stale_game_and_unsafe_replacement_leave_queue(self):
        self.assertEqual(self.library.finish(self.add(), dict(RESULT, created=time.time() - 86400))[0], 'uncertain')
        self.assertTrue(self.path.exists())
        self.path.write_bytes(b'another video')
        job = self.add()
        self.path.write_bytes(b'')
        self.assertEqual(self.library.finish(job, RESULT)[0], 'uncertain')
        self.assertFalse(self.pending())

    def test_only_same_account_server_and_folder_can_resume(self):
        job = self.add()
        self.assertEqual(self.library.pending('other', MATCH.server), [])
        self.assertEqual(self.library.pending(MATCH.account, 'KR'), [])
        self.assertEqual(lib.RecordingLibrary(self.root).pending(MATCH.account, MATCH.server), [])
        self.assertEqual(lib.RecordingLibrary(self.folder).pending(MATCH.account, MATCH.server), [job])

    def test_empty_queue_does_not_walk_thousands_of_completed_games(self):
        self.library.remember(self.rec, False)
        with closing(self.library._open()) as db, db:
            db.executemany(
                "INSERT INTO recordings(id,folder,source,started,stopped,stamp,state) VALUES(?,?,'x',1,2,?,'saved')",
                ((n, str(self.folder), f'old-{n}') for n in range(2, 5002)))
            db.executemany("INSERT INTO recording_matches VALUES(?,?,?,?)",
                           ((n, MATCH.server, n, MATCH.account) for n in range(2, 5002)))
        # Count SQLite operations, not wall time. A table or same-server index
        # scan will exceed this budget even before visiting a fraction of the rows.
        db = self.library._open()
        db.set_progress_handler(lambda: 1, 1000)
        with patch.object(self.library, '_open', return_value=db):
            self.assertEqual(self.pending(), [])

    def test_existing_file_and_concurrent_conflict_never_overwritten(self):
        job = self.add()
        self.target.write_bytes(b'existing video')
        second = self.target.with_stem(self.target.stem + ' (2)')
        third = self.target.with_stem(self.target.stem + ' (3)')
        move = lib._move_exclusive

        def race(source, dest):
            if dest == second:
                second.write_bytes(b'another video')
            move(source, dest)

        with patch.object(lib, '_move_exclusive', side_effect=race):
            self.assertEqual(self.library.finish(job, RESULT), ('saved', third.name))
        self.assertEqual(self.target.read_bytes(), b'existing video')
        self.assertEqual(second.read_bytes(), b'another video')
        self.assertEqual(third.read_bytes(), b'original')

    def test_replaced_source_and_growing_file(self):
        job = self.add()
        before = self.path.stat()
        self.path.rename(self.folder / 'moved.mkv')
        self.path.write_bytes(b'replaced')
        os.utime(self.path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(self.library.finish(job, RESULT)[0], 'uncertain')
        self.assertEqual(self.path.read_bytes(), b'replaced')
        new_job = self.add()
        with self.path.open('ab') as stream:
            stream.write(b'still recording')
        self.assertEqual(self.library.finish(new_job, RESULT)[0], 'uncertain')
        self.assertFalse(self.target.exists())

    def test_collision_during_retry_preserves_correct_destination(self):
        job = self.add()
        second = self.target.with_stem(self.target.stem + ' (2)')
        self.target.write_bytes(b'existing video')
        with patch.object(lib, '_move_exclusive', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.library.finish(job, RESULT)
        self.assertEqual(self.rows('recordings')[0]['target'], second.name)
        self.target.rename(self.folder / 'elsewhere.mkv')
        move = lib._move_exclusive

        def race(source, target):
            if target == self.target:
                target.write_bytes(b'other')
            move(source, target)

        with patch.object(lib, '_move_exclusive', side_effect=race):
            self.assertEqual(self.library.finish(job, RESULT), ('saved', second.name))
        self.assertEqual(self.rows('recordings')[0]['target'], second.name)
        self.assertEqual(second.read_bytes(), b'original')
        self.assertEqual(self.target.read_bytes(), b'other')

    def test_busy_then_retry_and_crash_after_move(self):
        job = self.add()
        with patch.object(lib, '_move_exclusive', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.library.finish(job, RESULT)
        self.assertTrue(self.path.exists())
        self.assertEqual(self.pending(), [replace(job, result=RESULT)])
        move = lib._move_exclusive

        def crash(source, dest):
            move(source, dest)
            raise RuntimeError("interruption before database commit")

        with patch.object(lib, '_move_exclusive', side_effect=crash):
            with self.assertRaises(RuntimeError):
                self.library.finish(job, RESULT)
        reopened = lib.RecordingLibrary(self.folder)
        self.assertEqual(reopened.pending(MATCH.account, MATCH.server), [])
        self.assertEqual(self.rows('recordings')[0]['state'], 'saved')
        self.assertEqual(self.target.read_bytes(), b'original')

    def test_busy_retries_do_not_rewrite_the_committed_plan(self):
        job = self.add()
        sql = []
        open_db = self.library._open

        def trace():
            db = open_db()
            db.set_trace_callback(sql.append)
            return db

        with patch.object(self.library, '_open', side_effect=trace):
            with patch.object(lib, '_move_exclusive', side_effect=PermissionError):
                for _ in range(3):
                    with self.assertRaises(PermissionError):
                        self.library.finish(job, RESULT)
            self.assertEqual(self.library.finish(job, RESULT), ('saved', self.target.name))
        self.assertEqual(sum(s.startswith('UPDATE recordings SET target=') for s in sql), 1)

    def test_lock_after_move_recovers_without_moving_again(self):
        job = self.add()
        move = lib._move_exclusive

        def crash(source, target):
            move(source, target)
            raise sqlite3.OperationalError('database is locked')

        with patch.object(lib, '_move_exclusive', side_effect=crash) as exclusive:
            with self.assertRaises(sqlite3.OperationalError):
                self.library.finish(job, RESULT)
            self.assertEqual(self.library.finish(job, RESULT), ('saved', self.target.name))
            exclusive.assert_called_once()
        self.assertEqual(self.rows('recordings')[0]['state'], 'saved')

    if os.name == 'nt':
        def test_windows_read_lock_then_release(self):
            job = self.add()
            with self.path.open('rb') as reader:
                with self.assertRaises(PermissionError):
                    self.library.finish(job, RESULT)
                self.assertEqual(reader.read(), b'original')
            self.assertEqual(self.pending()[0].result, RESULT)
            self.assertEqual(self.library.finish(job, RESULT), ('saved', self.target.name))
            self.assertEqual(self.target.read_bytes(), b'original')
