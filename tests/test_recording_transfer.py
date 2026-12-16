"""Portable metadata is declarative. No absolute file paths, destructive merges or public notes."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
from unittest.mock import patch

from app.lol import recording_transfer as tx
from app.lol.recording_review import LOCAL, Note, ReviewLibrary
from tests.test_recording_review import MATCH, PROFILE, ReviewFixture, track


class TransferTest(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.other = self.root / 'Second folder'
        self.other.mkdir()
        self.archive = self.root / 'games.json'
        self.add(tracks=(track(), track(replace(MATCH, game_id=122), 30000)))
        self.first = self.item()
        self.note = self.library.change(self.first, None, Note(4500, '视野', 'private text', 7700, True, True))
        self.library.adjust(self.first, 1300)
        self.video = self.first.clip.path
        self.copy = self.other / self.video.name
        self.dest = ReviewLibrary(self.other)
        self.dest.db = self.root / 'fresh' / 'index.sqlite3'

    def export(self):
        report = tx.backup(self.library, PROFILE, self.archive)
        self.assertEqual(report, tx.Transfer(PROFILE, 1, 1, 0))
        self.assertNotIn(str(self.root), self.archive.read_text(encoding='utf-8'))
        return json.loads(self.archive.read_text(encoding='utf-8'))

    def test_migrate_to_fresh_db_preserve_both_tracks_adjustment_and_edits(self):
        shutil.copyfile(self.video, self.copy)
        payload = self.export()
        self.assertNotIn('stamp', payload['videos'][0])
        self.assertNotIn('folder', payload['videos'][0])
        self.assertEqual(tx.restore(self.dest, self.archive, PROFILE), tx.Transfer(PROFILE, 1, 1, 0))
        entries = self.dest.items(PROFILE)
        self.assertEqual([entry.match.game_id for entry in entries], [121, 122])
        self.assertEqual(self.dest.review(entries[0]).notes, (self.note,))
        self.assertEqual(self.dest.review(entries[1]).start_ms(), 30000)
        self.assertEqual(self.dest.review(entries[0]).shift_ms, 1300)
        self.assertFalse(self.dest.pending(PROFILE.account, PROFILE.server))
        self.assertEqual(tx.restore(self.dest, self.archive), tx.Transfer(PROFILE, 1, 0, 0))
        self.dest.adjust(entries[0], -2000)
        edit = self.dest.change(entries[0], self.note, replace(self.note, note='keep this'))
        self.assertEqual(tx.restore(self.dest, self.archive), tx.Transfer(PROFILE, 1, 0, 1))
        self.assertEqual(self.dest.review(entries[0]).notes, (edit,))
        self.assertEqual(self.dest.review(entries[0]).shift_ms, -2000)

    def test_second_copy_same_database_is_idempotent_without_changing_first(self):
        self.export()
        shutil.copyfile(self.video, self.copy)
        other = ReviewLibrary(self.other)
        self.assertEqual(tx.restore(other, self.archive).notes, 1)
        self.assertEqual(tx.restore(other, self.archive).notes, 0)
        self.assertEqual(self.library.review(self.first).notes, (self.note,))
        copied = other.review(other.items(PROFILE)[0]).notes
        self.assertEqual(len(copied), 1)
        self.assertNotEqual(copied[0].id, self.note.id)
        self.assertEqual(replace(copied[0], id=self.note.id), self.note)

    def test_reject_account_mismatch_and_skip_missing_or_equal_size_replacements(self):
        self.export()
        with self.assertRaises(ValueError):
            tx.restore(self.dest, self.archive, replace(PROFILE, server='KR'))
        self.assertEqual(tx.restore(self.dest, self.archive), tx.Transfer(PROFILE, 0, 0, 1))
        self.copy.write_bytes(b'x' * self.video.stat().st_size)
        self.assertEqual(tx.restore(self.dest, self.archive), tx.Transfer(PROFILE, 0, 0, 1))
        self.assertFalse(self.dest.db.exists())

    def test_no_overwrite_no_rename_no_untrusted_paths_or_corrupt_intervals(self):
        original = self.video.read_bytes()
        payload = self.export()
        with self.assertRaises(FileExistsError):
            tx.backup(self.library, PROFILE, self.archive)
        with self.assertRaises(ValueError):
            tx.backup(self.library, PROFILE, self.video)
        shutil.copyfile(self.video, self.copy)
        bad = self.root / 'bad.json'
        for name in ('../game.mkv', '..\\game.mkv', 'D:/evil.mkv', 'file.bat', 'video.mkv:bad.mkv', 'not\x00.mkv'):
            unsafe = dict(payload, videos=[dict(payload['videos'][0], name=name)])
            bad.write_text(json.dumps(unsafe), encoding='utf-8')
            with self.assertRaises(ValueError):
                tx.restore(self.dest, bad)
        payload['videos'][0]['games'][1]['notes'] = [dict(payload['videos'][0]['games'][0]['notes'][0], end_ms=0)]
        bad.write_text(json.dumps(payload), encoding='utf-8')
        with self.assertRaises(ValueError):
            tx.restore(self.dest, bad)
        self.assertFalse(self.dest.db.exists())
        self.assertEqual(self.video.read_bytes(), original)
        self.assertEqual(self.copy.read_bytes(), original)

    def test_database_rollback_if_second_note_fails(self):
        self.library.change(self.first, None, Note(600, 'early'))
        tx.backup(self.library, PROFILE, self.archive)
        shutil.copyfile(self.video, self.copy)
        put = tx._put_note

        def fail(db, key, note):
            if note.tag == '视野':
                raise OSError('simulated')
            return put(db, key, note)

        with patch.object(tx, '_put_note', side_effect=fail), self.assertRaises(OSError):
            tx.restore(self.dest, self.archive)
        self.assertEqual(self.dest.items(PROFILE), ())
        self.assertEqual(tx.restore(self.dest, self.archive).notes, 2)

    def test_missing_source_still_backs_up_notes_but_cannot_claim_an_unverified_video(self):
        self.video.rename(self.copy)
        report = tx.backup(self.library, PROFILE, self.archive)
        self.assertEqual(report.skipped, 1)
        self.assertIn('private text', self.archive.read_text(encoding='utf-8'))
        self.assertEqual(tx.restore(self.dest, self.archive).videos, 0)

    def test_filename_reuse_keeps_orphan_notes_in_backup_and_restores_only_the_verified_video(self):
        self.video.rename(self.root / 'original.mkv')
        other_match = replace(MATCH, game_id=123)
        self.add(other_match, name=self.video.name)
        latest = self.item(other_match)
        self.library.change(latest, None, Note(700, 'new game'))
        self.assertEqual(tx.backup(self.library, PROFILE, self.archive), tx.Transfer(PROFILE, 2, 2, 1))
        self.assertIn('private text', self.archive.read_text(encoding='utf-8'))
        shutil.copyfile(self.video, self.copy)
        self.assertEqual(tx.restore(self.dest, self.archive), tx.Transfer(PROFILE, 1, 1, 1))
        entries = self.dest.items(PROFILE)
        self.assertEqual([item.match for item in entries], [other_match])
        self.assertEqual([n.tag for n in self.dest.review(entries[0]).notes], ['new game'])
        self.assertEqual(tx.restore(self.dest, self.archive), tx.Transfer(PROFILE, 1, 0, 1))

    def test_two_claims_with_samples_for_the_same_name_are_still_rejected(self):
        data = self.export()
        game = dict(data['videos'][0]['games'][0], gameId='789', notes=[])
        data['videos'].append(dict(data['videos'][0], games=[game]))
        bad = self.root / 'duplicate.json'
        bad.write_text(json.dumps(data), encoding='utf-8')
        shutil.copyfile(self.video, self.copy)
        with self.assertRaises(ValueError):
            tx.restore(self.dest, bad)
        self.assertFalse(self.dest.db.exists())

    def test_manual_review_roundtrip_and_bounded_sample(self):
        path = self.folder / 'manual.mp4'
        path.write_bytes(bytes(range(256)) * 1536)
        item = self.library.add_local(path)
        self.library.change(item, None, Note(3, 'manual'))
        with patch.object(Path, 'read_bytes', side_effect=AssertionError):
            self.assertEqual(tx.backup(self.library, LOCAL, self.archive).skipped, 0)
        shutil.copyfile(path, self.other / path.name)
        self.assertEqual(tx.restore(self.dest, self.archive, PROFILE).notes, 1)
        self.assertEqual(self.dest.review(self.dest.items(LOCAL)[0]).notes[0].tag, 'manual')

    def test_local_video_added_before_restoration_keeps_both_sets_of_notes(self):
        path = self.folder / 'manual.mp4'
        path.write_bytes(b'local copy')
        old = self.library.add_local(path)
        self.library.change(old, None, Note(50, 'old'))
        tx.backup(self.library, LOCAL, self.archive)
        copied = self.other / path.name
        shutil.copyfile(path, copied)
        item = self.dest.add_local(copied)
        self.dest.change(item, None, Note(100, 'new'))
        self.assertEqual(tx.restore(self.dest, self.archive).notes, 1)
        self.assertEqual(tx.restore(self.dest, self.archive).notes, 0)
        self.assertEqual([n.tag for n in self.dest.review(item).notes], ['old', 'new'])
        self.assertEqual(len(self.dest.items(LOCAL)), 1)

    def test_backup_never_claims_another_profiles_existing_file(self):
        self.export()
        shutil.copyfile(self.video, self.copy)
        imported = self.dest.add_local(self.copy)
        self.assertEqual(tx.restore(self.dest, self.archive).skipped, 1)
        self.assertFalse(self.dest.items(PROFILE))
        self.assertEqual(self.dest.items(LOCAL), (imported,))

    def test_subtitles_merge_equal_times_and_never_expose_note_body(self):
        self.library.change(self.first, None, Note(5200, '后撤'))
        self.library.change(self.first, None, Note(6500, note='private note'))
        review = self.library.review(self.first)
        path = self.root / 'out.srt'
        tx.subtitles(review, {'death': '死亡'}, path, 5500)
        self.assertEqual(path.read_text(encoding='utf-8-sig'),
                         '1\n00:00:04,500 --> 00:00:05,200\n死亡 · 视野\n\n'
                         '2\n00:00:05,200 --> 00:00:05,500\n后撤\n\n')
        with self.assertRaises(FileExistsError):
            tx.subtitles(review, {'death': 'Death'}, path)
        with self.assertRaises(ValueError):
            tx.subtitles(review, {'death': 'Death'}, self.video)
        self.assertFalse(list(self.root.glob('.review-*')))

    def test_export_destination_race_never_overwrites_winner(self):
        move = tx._move_exclusive

        def race(src, dst):
            dst.write_bytes(b'other')
            move(src, dst)

        with patch.object(tx, '_move_exclusive', side_effect=race), self.assertRaises(FileExistsError):
            tx.backup(self.library, PROFILE, self.archive)
        self.assertEqual(self.archive.read_bytes(), b'other')
        self.assertFalse(list(self.root.glob('.review-*')))
