"""Exercise opt-in limits with disposable files and a fake system trash."""
import asyncio
from dataclasses import replace
import os
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from app.common.signals import signalBus
from app.lol import recording_library as lib, recording_review as review
from app.lol import recording_retention as storage, recordings as service
from app.lol.auto_recording import AutoRecording
from app.lol.recording_retention import CleanupRequest, RetentionLibrary
from tests.test_recording_review import MATCH, PROFILE, ReviewFixture


class RetentionFixture(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.library = RetentionLibrary(self.folder)
        self.bin = self.root / 'mock-trash'
        self.bin.mkdir()
        self.moves = []
        self.move = Mock(side_effect=self._move)
        self.qt_file = self.enterContext(patch.object(review, 'QFile'))
        self.qt_file.supportsMoveToTrash.return_value = True
        self.qt_file.side_effect = lambda path: Mock(moveToTrash=lambda: self.move(Path(path)))

    def _move(self, path):
        self.assertEqual(path.parent.parent, self.folder)
        self.assertTrue(path.parent.name.startswith(storage.RECOVERY_PREFIX))
        path.rename(self.bin / path.name)
        self.moves.append(self.folder / path.name)
        return True

    def recovery_folders(self):
        return tuple(self.folder.glob(storage.RECOVERY_PREFIX + '*'))

    def video(self, name, *, auto=True, size=10, match=None, incomplete=False, remux=False, rename=False):
        self.count += 1
        path = self.folder / (name + '.mkv')
        path.write_bytes(b'x' * size)
        stopped = self.now + self.count
        os.utime(path, (stopped, stopped))
        match = match or replace(MATCH, game_id=MATCH.game_id + self.count)
        rec = lib.Recording(path, stopped - 100, stopped, (match,), incomplete, remux, automatic=auto)
        rec = self.library.observe(rec)
        self.assertIn(self.library.remember(rec, rename), ('linked', 'waiting', 'uncertain', 'remux'))
        return rec

    def trigger(self, current):
        match, = current.matches
        return CleanupRequest(self.folder, match, current.stamp, Event())

    def enable(self, limit):
        preview = self.library.preview(PROFILE, limit)
        self.library.configure(PROFILE, limit, preview)
        return preview


class CleanupTest(RetentionFixture):
    def test_off_by_default_and_preview_only_moves_oldest_after_next_stop(self):
        oldest, middle, newest = (self.video(name) for name in ('oldest', 'middle', 'newest'))
        self.assertEqual(self.library.limit(PROFILE), 0)
        self.assertFalse(self.library.cleanup(self.trigger(newest)).removed)
        self.move.assert_not_called()
        preview = self.enable(22)
        self.assertEqual((preview.total, preview.count, preview.eligible, preview.projected), (30, 3, 2, 20))
        self.assertEqual([x.item.clip.path for x in preview.candidates], [oldest.path])
        self.move.assert_not_called()
        self.assertEqual(self.library.limit(PROFILE), 22)
        self.assertEqual(self.library.limit(replace(PROFILE, account='other')), 0)

        report = self.library.cleanup(self.trigger(newest))
        self.assertEqual(report.removed, oldest.matches)
        self.assertEqual(report.bytes_moved, 10)
        self.assertFalse(report.over_limit)
        self.assertFalse(report.problem)
        self.assertEqual(self.moves, [oldest.path])
        self.assertEqual(self.library.clips(oldest.matches[0]), ())
        self.assertTrue(middle.path.exists())
        self.assertTrue(newest.path.exists())
        self.library.configure(PROFILE, 0)
        self.assertEqual(self.library.limit(PROFILE), 0)
        self.library.cleanup(self.trigger(self.video('future')))
        self.move.assert_called_once()
        self.assertEqual(self.move.call_args.args[0].name, oldest.path.name)
        self.assertEqual(self.recovery_folders(), ())

    def test_legacy_metadata_removal_and_id_reuse_clear_or_replace_provenance(self):
        automatic = self.video('made by OBS automation')
        rowid = self.item(automatic.matches[0]).clip.id

        def legacy_delete():
            with self.library.connection(write=True) as db:
                db.execute("DELETE FROM recording_matches WHERE recording=?", (rowid,))
                db.execute("DELETE FROM recordings WHERE id=?", (rowid,))

        def provenance():
            with self.library.connection() as db:
                return [row[0] for row in db.execute(
                    "SELECT stamp FROM recording_automatic WHERE recording=?", (rowid,))]

        legacy_delete()
        self.assertEqual(provenance(), [automatic.stamp])
        self.assertEqual(self.library.remember(replace(automatic, automatic=False), False), 'linked')
        self.assertEqual(self.item(automatic.matches[0]).clip.id, rowid)
        self.assertEqual(provenance(), [])

        legacy_delete()
        self.assertEqual(self.library.remember(automatic, False), 'linked')
        legacy_delete()
        replacement = self.video('new automatic clip')
        self.assertEqual(self.item(replacement.matches[0]).clip.id, rowid)
        self.assertEqual(provenance(), [replacement.stamp])

    def test_legacy_insert_trigger_protects_manual_import_of_same_file_identity(self):
        automatic = self.video('prior auto')
        item = self.item(automatic.matches[0])
        with self.library.connection(write=True) as db:
            db.execute("DELETE FROM recording_matches WHERE recording=?", (item.clip.id,))
            db.execute("DELETE FROM recordings WHERE id=?", (item.clip.id,))
            row = db.execute("""INSERT INTO recordings(folder,source,started,stopped,stamp,state)
                                VALUES(?,?,?,?,?,'linked')""",
                             (str(self.folder), automatic.path.name,
                              automatic.started, automatic.stopped, automatic.stamp))
            self.assertEqual(row.lastrowid, item.clip.id)
            self.assertFalse(db.execute("SELECT 1 FROM recording_automatic").fetchone())

    def test_preview_and_cleanup_protect_user_notes_offsets_imports_and_unverified_videos(self):
        oldest = self.video('eligible')
        manual = self.video('manual', auto=False)
        remux = self.video('remux', remux=True)
        uncertain = self.video('uncertain', incomplete=True)
        linked_pending = self.video('pending', rename=True)
        favorite = self.video('favorite')
        self.library.change(self.item(favorite.matches[0]), None, review.Note(100, 'Keep', favorite=True))
        clip = self.video('range')
        self.library.change(self.item(clip.matches[0]), None, review.Note(100, '', end_ms=200))
        annotated = self.video('annotated')
        self.library.change(self.item(annotated.matches[0]), None, review.Note(100, 'Setup', 'private'))
        offset = self.video('offset')
        self.library.adjust(self.item(offset.matches[0]), 123)
        local = self.folder / 'user-picked.mp4'
        local.write_bytes(b'one own video')
        self.library.add_local(local)
        untracked = self.folder / 'untracked.mkv'
        untracked.write_bytes(b'outside the index')
        other = self.video('other', match=replace(MATCH, account='other', game_id=42))
        newest = self.video('newest automatic')
        preview = self.enable(1)
        self.assertEqual(preview.eligible, 1)
        self.assertEqual(preview.count, 12)
        self.assertGreater(preview.projected, preview.limit)
        report = self.library.cleanup(self.trigger(newest))
        self.assertEqual(report.removed, oldest.matches)
        self.assertTrue(report.over_limit)
        self.assertEqual(self.moves, [oldest.path])
        for rec in (manual, remux, uncertain, linked_pending, favorite, clip, annotated, offset, other, newest):
            self.assertTrue(rec.path.is_file())
        self.assertTrue(local.is_file())
        self.assertTrue(untracked.is_file())

    def test_skips_files_shared_between_profiles_or_multiple_games(self):
        alias = self.video('alias')
        multi = self.video('multi')
        same_profile = self.video('multiple games')
        newest = self.video('newest')
        with self.library.connection(write=True) as db:
            db.execute("""INSERT INTO recordings(folder,source,started,stopped,stamp,state)
                          VALUES(?, 'shared.mkv', 0, 1, ?, 'linked')""",
                       (str(self.root / 'other'), alias.stamp))
            db.execute("INSERT INTO recording_matches VALUES(?,?,?,?)",
                       (self.item(multi.matches[0]).clip.id, MATCH.server, 81, 'other'))
            db.execute("INSERT INTO recording_matches VALUES(?,?,?,?)",
                       (self.item(same_profile.matches[0]).clip.id, MATCH.server, 82, MATCH.account))
        self.assertEqual(self.enable(1).eligible, 0)
        self.assertTrue(self.library.cleanup(self.trigger(newest)).over_limit)
        self.move.assert_not_called()
        for rec in (alias, multi, same_profile, newest):
            self.assertTrue(rec.path.is_file())

    def test_does_not_trash_changed_file(self):
        changed = self.video('changed')
        newest = self.video('newest')
        self.assertEqual(self.enable(1).eligible, 1)
        changed.path.write_bytes(b'new contents')
        report = self.library.cleanup(self.trigger(newest))
        self.assertFalse(report.removed)
        self.assertTrue(report.over_limit)
        self.assertEqual(changed.path.read_bytes(), b'new contents')
        self.move.assert_not_called()

    def test_does_not_follow_a_replacement_symlink(self):
        symlink = self.video('symbolic link')
        newest = self.video('newest')
        self.enable(1)
        symlink.path.rename(self.root / 'real.mkv')
        try:
            symlink.path.symlink_to(self.root / 'real.mkv')
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable: {type(exc).__name__}")
        report = self.library.cleanup(self.trigger(newest))
        self.assertFalse(report.removed)
        self.assertTrue(report.over_limit)
        self.assertEqual(symlink.path.read_bytes(), b'x' * 10)
        self.move.assert_not_called()

    def test_replaced_folder_invalidates_preview_and_enabled_policy(self):
        self.video('eligible')
        newest = self.video('newest')
        preview = self.enable(1)
        previous = self.root / 'previous folder'
        self.folder.rename(previous)
        self.folder.mkdir()
        with self.assertRaises(ValueError):
            self.library.configure(PROFILE, 1, preview)
        self.assertFalse(self.library.cleanup(self.trigger(newest)).removed)
        self.assertEqual(self.library.limit(PROFILE), 0)
        self.move.assert_not_called()

    def test_cancel_between_files_stops_without_retrying(self):
        oldest, middle, newest = (self.video(name) for name in ('oldest', 'middle', 'newest'))
        self.enable(1)
        request = self.trigger(newest)

        def move(path):
            self._move(path)
            request.cancelled.set()
            return True

        self.move.side_effect = move
        report = self.library.cleanup(request)
        self.assertEqual(report.removed, oldest.matches)
        self.assertFalse(report.problem)
        self.assertEqual(self.moves, [oldest.path])
        self.assertTrue(middle.path.exists())

    def test_partial_trash_failure_leaves_affected_index_and_reports_first_move(self):
        oldest, middle, next_, newest = (self.video(name) for name in ('oldest', 'middle', 'next', 'newest'))
        self.enable(1)

        def move(path):
            return self._move(path) if path.name == oldest.path.name else False

        self.move.side_effect = move
        report = self.library.cleanup(self.trigger(newest))
        self.assertEqual((report.removed, report.bytes_moved, report.problem), (oldest.matches, 10, 'trash'))
        self.assertEqual(self.moves, [oldest.path])
        self.assertEqual(self.move.call_count, 2)
        self.assertTrue(self.library.clips(middle.matches[0]))
        self.assertTrue(self.library.clips(next_.matches[0]))
        self.assertTrue(self.library.clips(newest.matches[0]))

    def test_source_replaced_just_before_rename_restores_replacement_without_trashing_it(self):
        oldest, newest = (self.video(name) for name in ('older', 'newest'))
        self.enable(1)
        displaced = self.root / 'renamed-by-another-process.mkv'
        real_move = storage._move_exclusive

        def race(source, target):
            if source == oldest.path:
                source.rename(displaced)
                source.write_bytes(b'replacement')
            return real_move(source, target)

        with patch.object(storage, '_move_exclusive', side_effect=race):
            report = self.library.cleanup(self.trigger(newest))
        self.assertEqual(report.problem, 'changed')
        self.assertFalse(report.removed)
        self.assertEqual(oldest.path.read_bytes(), b'replacement')
        self.assertEqual(displaced.read_bytes(), b'x' * 10)
        self.assertEqual(self.recovery_folders(), ())
        self.move.assert_not_called()

    def test_source_recreated_after_stage_keeps_both_files_and_pauses_future_cleanup(self):
        oldest, other, newest = (self.video(name) for name in ('older', 'other', 'newest'))
        self.enable(1)
        real_move = storage._move_exclusive

        def recreate(source, target):
            real_move(source, target)
            if source == oldest.path:
                source.write_bytes(b'new recording')

        with patch.object(storage, '_move_exclusive', side_effect=recreate):
            report = self.library.cleanup(self.trigger(newest))
        self.assertEqual(report.problem, 'recovery')
        recovery, = self.recovery_folders()
        self.assertEqual((recovery / oldest.path.name).read_bytes(), b'x' * 10)
        self.assertEqual(oldest.path.read_bytes(), b'new recording')
        self.assertEqual(self.library.cleanup(self.trigger(newest)).problem, 'recovery')
        self.move.assert_not_called()
        self.assertTrue(other.path.is_file())

        # Simulate recovering the clip to a new name outside the staging area.
        (recovery / oldest.path.name).rename(self.root / 'recovered video.mkv')
        done = self.library.cleanup(self.trigger(newest))
        self.assertEqual(done.removed, other.matches)
        self.assertEqual(self.moves, [other.path])
        self.assertTrue(recovery.is_dir())  # earlier, user-visible folders are never removed

    def test_cancellation_after_stage_restores_original_before_any_trash_call(self):
        oldest, newest = (self.video(name) for name in ('older', 'newest'))
        self.enable(1)
        request = self.trigger(newest)
        real_move = storage._move_exclusive

        def cancel(source, target):
            real_move(source, target)
            if source == oldest.path:
                request.cancelled.set()

        with patch.object(storage, '_move_exclusive', side_effect=cancel):
            report = self.library.cleanup(request)
        self.assertFalse(report.problem)
        self.assertFalse(report.removed)
        self.assertEqual(oldest.path.read_bytes(), b'x' * 10)
        self.assertTrue(self.library.clips(oldest.matches[0]))
        self.assertEqual(self.recovery_folders(), ())
        self.move.assert_not_called()

    def test_cancellation_just_before_system_trash_restores_original(self):
        oldest, newest = (self.video(name) for name in ('older', 'newest'))
        self.enable(1)
        request = self.trigger(newest)
        make_file = self.qt_file.side_effect

        def cancel_at_handoff(path):
            request.cancelled.set()
            return make_file(path)

        self.qt_file.side_effect = cancel_at_handoff
        report = self.library.cleanup(request)
        self.assertFalse(report.problem)
        self.assertFalse(report.removed)
        self.assertEqual(oldest.path.read_bytes(), b'x' * 10)
        self.assertEqual(self.recovery_folders(), ())
        self.move.assert_not_called()

    def test_trash_failure_with_recreated_source_cannot_overwrite_it(self):
        oldest, newest = (self.video(name) for name in ('older', 'newest'))
        self.enable(1)

        def fail(_path):
            oldest.path.write_bytes(b'fresher content')
            return False

        self.move.side_effect = fail
        report = self.library.cleanup(self.trigger(newest))
        self.assertEqual(report.problem, 'recovery')
        self.assertFalse(report.removed)
        recovery, = self.recovery_folders()
        self.assertEqual((recovery / oldest.path.name).read_bytes(), b'x' * 10)
        self.assertEqual(oldest.path.read_bytes(), b'fresher content')
        with self.library.connection() as db:
            self.assertTrue(db.execute("SELECT 1 FROM recordings WHERE stamp=?", (oldest.stamp,)).fetchone())

    def test_interrupted_staging_is_discovered_and_left_for_recovery(self):
        class SimulatedInterrupt(BaseException):
            pass

        oldest, newest = (self.video(name) for name in ('older', 'newest'))
        self.enable(1)
        real_move = storage._move_exclusive

        def interrupt(source, target):
            real_move(source, target)
            raise SimulatedInterrupt()

        with patch.object(storage, '_move_exclusive', side_effect=interrupt):
            with self.assertRaises(SimulatedInterrupt):
                self.library.cleanup(self.trigger(newest))
        report = self.library.cleanup(self.trigger(newest))
        self.assertEqual(report.problem, 'recovery')
        self.assertFalse(report.removed)
        recovery, = self.recovery_folders()
        self.assertEqual((recovery / oldest.path.name).read_bytes(), b'x' * 10)
        self.assertFalse(oldest.path.exists())
        self.move.assert_not_called()

    def test_unavailable_system_trash_and_unverified_trigger_fail_closed(self):
        self.video('eligible')
        newest = self.video('newest')
        self.qt_file.supportsMoveToTrash.return_value = False
        with self.assertRaises(review.TrashError):
            self.enable(1)
        self.assertEqual(self.library.limit(PROFILE), 0)
        self.qt_file.supportsMoveToTrash.return_value = True
        self.enable(1)
        self.qt_file.supportsMoveToTrash.return_value = False
        self.assertEqual(self.library.cleanup(self.trigger(newest)).problem, 'trash')
        self.qt_file.supportsMoveToTrash.return_value = True
        request = self.trigger(newest)
        self.assertEqual(self.library.cleanup(replace(request, stamp='other')).problem, 'changed')
        self.move.assert_not_called()

    def test_preview_required_and_notes_added_after_planning_protect_candidate(self):
        oldest = self.video('eligible')
        newest = self.video('newest')
        with self.assertRaises(ValueError):
            self.library.configure(PROFILE, 1)
        self.enable(1)

        def before_remove(removal, **kwargs):
            self.library.change(removal.item, None, review.Note(100, 'Added after planning'))
            return real_remove(removal, **kwargs)

        real_remove = self.library.remove_recording
        with patch.object(self.library, 'remove_recording', side_effect=before_remove):
            report = self.library.cleanup(self.trigger(newest))
        self.assertEqual(report.problem, 'changed')
        self.assertTrue(self.library.clips(oldest.matches[0]))
        self.move.assert_not_called()


class TriggerTest(RetentionFixture):
    def _flow(self):
        recording = service.RecordingService(lambda: {}, Mock())
        recording.timeline.game('InProgress', MATCH)
        recording._auto = AutoRecording(Mock())
        return recording

    def _start(self, control):
        control.observed('idle')
        control.game('GameStart', MATCH)
        self.assertEqual(control.take(False), 'StartRecord')
        control.observed('start')
        control.reply('StartRecord', True)

    def test_only_owned_stop_for_the_same_game_marks_automatic_origin(self):
        for kind in ('complete', 'reply first', 'rejected', 'timeout', 'manual', 'practice', 'disconnect', 'disabled', 'different game'):
            with self.subTest(kind=kind):
                recording = self._flow()
                control = recording._auto
                with patch.object(asyncio, 'get_running_loop'):
                    self._start(control)
                    recording._capture('start', '')
                    if kind == 'practice':
                        control.game('InProgress', MATCH, practice=True)
                    elif kind == 'disconnect':
                        control.disconnected()
                    elif kind != 'manual':
                        control.game('EndOfGame', None)
                        control._finish()
                    if kind not in ('manual', 'disconnect'):
                        self.assertEqual(control.take(True), 'StopRecord')
                    if kind == 'disabled':
                        recording._cancel()
                        recording.timeline.game('InProgress', MATCH)
                        recording._capture('start', '')
                    if kind == 'different game':
                        recording.timeline.game('InProgress', replace(MATCH, game_id=MATCH.game_id + 1))
                    recording.timeline.game('EndOfGame')
                    if kind == 'reply first':
                        control.reply('StopRecord', True)
                    control.observed('stop')
                    revision, capture = recording._capture('stop', str(self.folder / 'verified.mkv'))
                    self.assertFalse(capture.automatic)
                    if kind == 'timeout':
                        control.disconnected()
                        control.reply('StopRecord', True)  # late reply after session loss
                    elif kind not in ('reply first', 'manual', 'disconnect'):
                        control.reply('StopRecord', kind != 'rejected')
                self.assertTrue(capture)
                self.assertIs(recording._confirmed(revision, capture).automatic, kind in ('complete', 'reply first'))
                self.assertFalse(recording._confirmed(revision - 1, capture).automatic)

    def test_index_emits_guarded_request_for_current_confirmed_stop_only(self):
        async def check():
            rec = self.video('newest')
            other = (rec.matches[0].account, rec.matches[0].server)
            recording = self._flow()
            recording._auto.finished_match = rec.matches[0]
            requests = []
            handle = signalBus.recordingRetentionRequested.connect(requests.append)
            try:
                async def index(kind, state, revision=0):
                    inbox = asyncio.Queue()
                    observed = asyncio.get_running_loop().create_future()
                    observed.set_result(rec)
                    await inbox.put((revision, observed, kind))
                    await inbox.put(None)
                    library = Mock(folder=self.folder)
                    library.remember.return_value = state
                    await recording._index(library, False, inbox)

                with patch.object(recording, '_account', return_value=other):
                    await index('remux', 'remux')
                    await index('stop', 'linked', revision=-1)
                    await index('stop', 'uncertain')
                    self.assertFalse(requests)
                    await index('stop', 'waiting')
                    self.assertEqual(len(requests), 1)
                    request, = requests
                    self.assertEqual((request.folder, request.match, request.stamp),
                                     (self.folder, rec.matches[0], rec.stamp))
                    self.assertFalse(request.cancelled.is_set())
                    recording._capture('start', '')
                    self.assertTrue(request.cancelled.is_set())
            finally:
                signalBus.recordingRetentionRequested.disconnect(handle)

        asyncio.run(check())
