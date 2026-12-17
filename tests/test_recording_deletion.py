"""Deletion uses only disposable videos and a stand-in for the OS trash."""
from contextlib import closing
from dataclasses import FrozenInstanceError, replace
import os
from pathlib import Path
import sqlite3
import stat
from types import SimpleNamespace
from unittest.mock import patch

from app.lol import recording_library as lib, recording_review as review
from tests.test_recording_library import RESULT
from tests.test_recording_review import MATCH, PROFILE, ReviewFixture, track


class RemovalTest(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.qt_file = self.enterContext(patch.object(review, 'QFile'))
        self.qt_file.supportsMoveToTrash.return_value = True
        self.move = self.qt_file.return_value.moveToTrash
        self.move.side_effect = AssertionError("Unexpected trash request")
        self.bin = self.root / 'mock-trash'

    def move_to_bin(self, item):
        def move():
            self.qt_file.assert_called_once_with(str(item.clip.path))
            self.assertEqual(item.clip.path.parent, self.folder)
            item.clip.path.rename(self.bin)
            return True

        self.move.side_effect = move

    def metadata(self, item):
        with self.library.connection() as db:
            return tuple(tuple(tuple(row) for row in db.execute(
                f"SELECT * FROM {table} WHERE {key}=? ORDER BY rowid", (item.clip.id,)))
                for table, key in (('recordings', 'id'), ('recording_matches', 'recording'),
                                   ('recording_tracks', 'recording'), ('review_offsets', 'recording'),
                                   ('review_notes', 'recording')))

    def test_whole_recording_across_matches_but_not_neighbor_or_file(self):
        second = replace(MATCH, game_id=MATCH.game_id - 1)
        self.add(tracks=(track(), track(second, 30000)))
        first, item = self.item(), self.item(second)
        self.library.change(first, None, review.Note(100, 'vision', favorite=True))
        self.library.change(item, None, review.Note(32000, 'fight', end_ms=35000, mistake=True))
        self.library.adjust(item, 200)
        plan = self.library.prepare_removal(item)
        self.assertEqual(plan.matches, (MATCH, second))
        self.assertTrue(plan.can_trash)
        with self.assertRaises(FrozenInstanceError):
            plan.can_trash = False
        self.add()
        neighbor = self.item()
        self.library.change(neighbor, None, review.Note(123, 'other'))
        before = self.metadata(neighbor)
        self.assertEqual(tuple(map(len, self.metadata(item))), (1, 2, 2, 1, 2))
        self.assertEqual(self.library.remove_recording(plan), plan.matches)
        self.assertFalse(any(self.metadata(item)))
        self.assertEqual(self.metadata(neighbor), before)
        self.assertEqual(self.library.clips(MATCH), (neighbor.clip,))
        self.assertEqual(item.clip.path.read_bytes(), b'original recorded content1')
        self.qt_file.assert_not_called()

    def test_mixed_owners_refused_before_and_after_confirmation(self):
        for other in (replace(MATCH, account='other'), replace(MATCH, server='KR', game_id=122)):
            with self.subTest(other=other):
                self.add()
                item = self.item()
                self.library.change(item, None, review.Note(100, 'vision'))
                plan = self.library.prepare_removal(item)
                with self.library.connection(write=True) as db:
                    db.execute("INSERT INTO recording_matches VALUES(?,?,?,?)",
                               (item.clip.id, other.server, other.game_id, other.account))
                before = self.metadata(item)
                for selected in (item, self.item(other)):
                    with self.assertRaises(ValueError):
                        self.library.prepare_removal(selected)
                for trash in (False, True):
                    with self.assertRaises(ValueError):
                        self.library.remove_recording(plan, trash=trash)
                self.assertEqual(self.metadata(item), before)
                self.assertTrue(item.clip.path.is_file())
        self.qt_file.assert_not_called()

    def test_local_only_item_reused_id_rejects_the_previous_selection_and_plan(self):
        path = self.folder / 'one.mp4'
        path.write_bytes(b'local')
        item = self.library.add_local(path)
        old = self.library.prepare_removal(item)
        self.library.remove_recording(old)
        current = self.library.add_local(path)
        self.assertEqual(current.clip.id, item.clip.id)
        self.assertNotEqual(current.match, item.match)
        with self.assertRaises(ValueError):
            self.library.prepare_removal(item)
        with self.assertRaises(ValueError):
            self.library.remove_recording(old, trash=True)
        self.assertEqual(self.library.review(current).item, current)
        self.move.assert_not_called()

    def test_saved_only_trashes_confirmed_target_not_reused_source(self):
        self.add(rename=True)
        job, = self.library.pending(PROFILE.account, PROFILE.server)
        state, name = self.library.finish(job, RESULT)
        self.assertEqual(state, 'saved')
        source = self.folder / 'Game-1.mkv'
        source.write_bytes(b'unrelated')
        item = self.item()
        self.assertEqual(item.clip.path, self.folder / name)
        self.move_to_bin(item)
        plan = self.library.prepare_removal(item)
        self.assertEqual(self.library.remove_recording(plan, trash=True), (MATCH,))
        self.assertEqual(source.read_bytes(), b'unrelated')
        self.assertEqual(self.bin.read_bytes(), b'original recorded content1')
        self.assertFalse(any(self.metadata(item)))
        with self.assertRaises(ValueError):
            self.library.remove_recording(plan, trash=True)
        self.move.assert_called_once_with()

    def test_remux_uses_indexed_source_only_without_guessing_a_second_extension(self):
        path = self.folder / 'record.mkv'
        other = path.with_suffix('.mp4')
        path.write_bytes(b'indexed')
        other.write_bytes(b'other')
        rec = lib.Recording(path, self.now - 20, self.now, (MATCH,), False, True)
        self.assertEqual(self.library.remember(rec, True), 'remux')
        item = self.item()
        self.move_to_bin(item)
        self.library.remove_recording(self.library.prepare_removal(item), trash=True)
        self.assertEqual(self.bin.read_bytes(), b'indexed')
        self.assertEqual(other.read_bytes(), b'other')

    def test_missing_replaced_empty_directory_or_hard_link_all_allow_metadata_only(self):
        for kind in ('missing', 'replaced', 'empty', 'directory', 'hard link'):
            with self.subTest(kind=kind):
                self.add()
                item = self.item()
                path = item.clip.path
                original = path.rename(self.root / path.name)
                if kind == 'replaced':
                    path.write_bytes(b'substitute')
                elif kind == 'empty':
                    path.touch()
                elif kind == 'directory':
                    path.mkdir()
                elif kind == 'hard link':
                    os.link(original, path)
                plan = self.library.prepare_removal(item)
                self.assertFalse(plan.can_trash)
                with self.assertRaises(ValueError):
                    self.library.remove_recording(plan, trash=True)
                self.library.remove_recording(plan)
                self.assertFalse(any(self.metadata(item)))
                self.assertTrue(original.is_file())
                if kind == 'replaced':
                    self.assertEqual(path.read_bytes(), b'substitute')
        self.move.assert_not_called()

    def test_link_reparse_or_weak_file_identity_disables_trash(self):
        self.add()
        item = self.item()
        original = item.clip.path.lstat()
        for mode, flags, ino in ((stat.S_IFLNK, 0, original.st_ino), (stat.S_IFREG, stat.FILE_ATTRIBUTE_REPARSE_POINT,
                                original.st_ino), (stat.S_IFREG, 0, 0)):
            fake = SimpleNamespace(st_mode=mode, st_file_attributes=flags, st_size=original.st_size,
                                   st_nlink=1, st_ino=ino, st_mtime_ns=original.st_mtime_ns, st_dev=original.st_dev)
            real_lstat = Path.lstat
            with patch.object(Path, 'lstat', lambda p: fake if p == item.clip.path else real_lstat(p)):
                self.assertFalse(self.library.prepare_removal(item).can_trash)
        self.move.assert_not_called()

    def test_unsafe_name_unfinished_state_and_wrong_selection_fail_before_trash(self):
        self.add()
        item = self.item()
        for wrong in (replace(item, match=replace(MATCH, account='wrong')),
                      replace(item, match=replace(MATCH, server='KR')),
                      replace(item, match=replace(MATCH, game_id=9)),
                      replace(item, started=item.started + 1),
                      replace(item, clip=replace(item.clip, stamp='stale')),
                      replace(item, clip=replace(item.clip, path=self.root / 'different.mkv'))):
            with self.assertRaises(ValueError):
                self.library.prepare_removal(wrong)
        plan = self.library.prepare_removal(item)
        with self.assertRaises(ValueError):
            review.ReviewLibrary(self.root).remove_recording(plan, trash=True)
        for state in ('waiting', 'uncertain', 'active', 'recording'):
            with self.library.connection(write=True) as db:
                db.execute("UPDATE recordings SET state=?", (state,))
            with self.assertRaises(ValueError):
                self.library.prepare_removal(item)
            with self.assertRaises(ValueError):
                self.library.remove_recording(plan, trash=True)
        for name in ('../out.mp4', 'out:video.mp4', 'out.exe', 'nested/out.mp4', 'out\u202e.mp4'):
            with self.library.connection(write=True) as db:
                db.execute("UPDATE recordings SET state='linked', source=?", (name,))
            with self.assertRaises(ValueError):
                self.library.prepare_removal(replace(item, clip=replace(item.clip, path=self.folder / name)))
        self.move.assert_not_called()
        self.assertTrue(item.clip.path.is_file())

    def test_scope_state_offset_timeline_and_same_count_note_changes_require_new_confirmation(self):
        self.add()
        item = self.item()
        self.library.change(item, None, review.Note(400, 'old'))
        for sql in ("UPDATE review_notes SET tag='new'",
                    "UPDATE recording_tracks SET markers='[]'",
                    "INSERT INTO review_offsets VALUES(1,121,10)",
                    "UPDATE recordings SET stopped=stopped+1",
                    "UPDATE recordings SET state='remux'",
                    "INSERT INTO recording_matches SELECT recording,server,122,account FROM recording_matches",
                    "UPDATE recording_matches SET game_id=123 WHERE game_id=122"):
            plan = self.library.prepare_removal(item)
            with self.library.connection(write=True) as db:
                db.execute(sql)
            before = self.metadata(item)
            with self.assertRaises(ValueError, msg=sql):
                self.library.remove_recording(plan, trash=True)
            self.assertEqual(self.metadata(item), before)
        self.move.assert_not_called()

    def test_shared_stamp_and_unsupported_trash_allow_only_metadata(self):
        self.add()
        item = self.item()
        self.qt_file.supportsMoveToTrash.return_value = False
        self.assertFalse(self.library.prepare_removal(item).can_trash)
        self.qt_file.supportsMoveToTrash.return_value = True
        plan = self.library.prepare_removal(item)
        with self.library.connection(write=True) as db:
            db.execute("""INSERT INTO recordings(folder,source,started,stopped,stamp,state)
                          SELECT ?,source,started,stopped,stamp,state FROM recordings""", (str(self.root),))
        with self.assertRaises(ValueError):
            self.library.remove_recording(plan, trash=True)
        plan = self.library.prepare_removal(item)
        self.assertFalse(plan.can_trash)
        self.library.remove_recording(plan)
        self.assertTrue(item.clip.path.is_file())
        self.move.assert_not_called()

    def test_change_before_confirmation_or_immediately_before_move_cannot_touch_replacement(self):
        self.add()
        item = self.item()
        plan = self.library.prepare_removal(item)
        path = item.clip.path
        old = path.rename(self.root / 'old.mkv')
        path.write_bytes(b'replacement')
        with self.assertRaises(ValueError):
            self.library.remove_recording(plan, trash=True)
        path.rename(self.root / 'replacement.mkv')
        old.rename(path)

        def swap(_):
            path.rename(old)
            path.write_bytes(b'replacement')
            return self.qt_file.return_value

        self.qt_file.side_effect = swap
        with self.assertRaises(review.TrashError):
            self.library.remove_recording(plan, trash=True)
        self.assertEqual(path.read_bytes(), b'replacement')
        self.assertEqual(self.item(), item)
        self.move.assert_not_called()

    def test_false_static_tuple_exception_and_noop_keep_every_row_without_retry(self):
        self.add()
        item = self.item()
        self.library.change(item, None, review.Note(100, 'tag'))
        self.library.adjust(item, 500)
        plan = self.library.prepare_removal(item)
        before = self.metadata(item)
        for result in (False, (False, ''), PermissionError(), True):
            with self.subTest(result=result):
                self.move.reset_mock()
                self.move.side_effect = [result]
                with self.assertRaises(review.TrashError):
                    self.library.remove_recording(plan, trash=True)
                self.move.assert_called_once_with()
                self.assertTrue(item.clip.path.exists())
                self.assertEqual(self.metadata(item), before)

    def test_busy_reader_and_aborted_sql_do_not_reach_the_filesystem(self):
        self.add()
        item = self.item()
        self.library.change(item, None, review.Note(100, 'tag'))
        plan = self.library.prepare_removal(item)
        before = self.metadata(item)
        with closing(self.library._open()) as other:
            other.execute("BEGIN")
            other.execute("SELECT * FROM recordings").fetchall()
            with self.assertRaises(sqlite3.OperationalError):
                self.library.remove_recording(plan, trash=True)
        with self.library.connection(write=True) as db:
            db.execute("""CREATE TRIGGER refuse BEFORE DELETE ON recordings
                          BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.library.remove_recording(plan, trash=True)
        self.assertEqual(self.metadata(item), before)
        self.move.assert_not_called()

    def test_post_move_access_error_is_not_proof_of_trash_success(self):
        self.add()
        item = self.item()
        plan = self.library.prepare_removal(item)
        before = self.metadata(item)
        real_lstat = Path.lstat

        def inaccessible(path):
            if self.move.called and path == item.clip.path:
                raise PermissionError()
            return real_lstat(path)

        self.move.side_effect = [True]
        with patch.object(Path, 'lstat', inaccessible):
            with self.assertRaises(review.TrashError):
                self.library.remove_recording(plan, trash=True)
        self.assertEqual(self.metadata(item), before)
        self.move.assert_called_once_with()

    def test_deferred_commit_failure_after_confirmed_move_is_reported_separately(self):
        self.add()
        item = self.item()
        plan = self.library.prepare_removal(item)
        before = self.metadata(item)
        db = self.library._open()
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("CREATE TABLE guard(id REFERENCES recordings(id) DEFERRABLE INITIALLY DEFERRED)")
            db.execute("INSERT INTO guard VALUES(?)", (item.clip.id,))
        self.move_to_bin(item)
        with patch.object(self.library, '_open', return_value=db):
            with self.assertRaises(review.RemovalCommitError) as error:
                self.library.remove_recording(plan, trash=True)
        self.assertIsInstance(error.exception.__cause__, sqlite3.IntegrityError)
        self.move.assert_called_once_with()
        self.assertTrue(self.bin.exists())
        self.assertEqual(self.metadata(item), before)

    def test_pending_job_cannot_rename_or_keep_a_new_waiting_file_with_same_id_game_and_stop(self):
        def queue(name):
            path = self.folder / name
            path.write_bytes(b'isolated')
            rec = lib.Recording(path, self.now - 30, self.now, (MATCH,), False, False)
            self.assertEqual(self.library.remember(rec, True), 'waiting')
            job, = self.library.pending(PROFILE.account, PROFILE.server)
            return job

        stale = queue('first.mkv')
        self.library.keep(stale)
        self.library.remove_recording(self.library.prepare_removal(self.item()))
        current = queue('second.mkv')
        self.assertEqual((stale.id, stale.match, stale.stopped), (current.id, current.match, current.stopped))
        self.assertNotEqual(stale.stamp, current.stamp)
        for wrong in (stale, replace(current, match=replace(MATCH, server='KR')),
                      replace(current, match=replace(MATCH, account='unrelated')),
                      replace(current, match=replace(MATCH, game_id=999)),
                      replace(current, stopped=current.stopped + 1)):
            self.library.keep(wrong)
            self.assertEqual(self.library.finish(wrong, RESULT), ('uncertain', ''))
            self.assertEqual(self.library.pending(PROFILE.account, PROFILE.server), [current])
        self.assertTrue((self.folder / 'second.mkv').is_file())
        legacy = lib.Job(current.id, current.match, current.stopped, current.result)
        self.assertEqual(self.library.finish(legacy, RESULT)[0], 'saved')
        self.move.assert_not_called()

    def test_pending_recovery_cannot_mark_a_reused_id_as_saved(self):
        self.add(rename=True)
        job, = self.library.pending(PROFILE.account, PROFILE.server)
        with patch.object(lib, '_move_exclusive', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.library.finish(job, RESULT)
        with self.library.connection() as db:
            target = db.execute("SELECT target FROM recordings").fetchone()[0]
        (self.folder / 'Game-1.mkv').rename(self.folder / target)
        other = review.ReviewLibrary(self.folder)

        def interleave(row):
            self.assertTrue(other._moved(row))
            self.assertEqual(other.finish(job, RESULT), ('saved', target))
            item, = other.items(PROFILE)
            other.remove_recording(other.prepare_removal(item))
            self.add(rename=True)
            # Give the new file the same plan and game, isolating the stamp guard.
            with other.connection(write=True) as db:
                db.execute("UPDATE recordings SET target=?, stopped=?", (target, job.stopped))
            return True

        recovered = set()
        with patch.object(self.library, '_moved', side_effect=interleave):
            self.assertEqual(self.library.pending(PROFILE.account, PROFILE.server, recovered), [])
        self.assertFalse(recovered)
        current, = other.pending(PROFILE.account, PROFILE.server)
        self.assertEqual(current.id, job.id)
        self.assertNotEqual(current.stamp, job.stamp)

    def test_finish_rechecks_after_committing_rename_plan(self):
        self.add(rename=True)
        job, = self.library.pending(PROFILE.account, PROFILE.server)
        other = review.ReviewLibrary(self.folder)

        class Interleaved(sqlite3.Connection):
            def commit(connection):
                super().commit()
                other.keep(job)
                item, = other.items(PROFILE)
                other.remove_recording(other.prepare_removal(item))
                path = self.folder / 'new.mkv'
                path.write_bytes(b'new recording')
                rec = lib.Recording(path, self.now - 30, job.stopped, (MATCH,), False, False)
                self.assertEqual(other.remember(rec, True), 'waiting')

        db = sqlite3.connect(self.library.db, factory=Interleaved)
        db.row_factory = sqlite3.Row
        with patch.object(self.library, '_open', return_value=db), patch.object(lib, '_move_exclusive') as move:
            self.assertEqual(self.library.finish(job, RESULT), ('uncertain', ''))
            move.assert_not_called()
        current, = other.pending(PROFILE.account, PROFILE.server)
        self.assertEqual(current.id, job.id)
        self.assertNotEqual(current.stamp, job.stamp)
        self.assertTrue((self.folder / 'Game-1.mkv').is_file())
