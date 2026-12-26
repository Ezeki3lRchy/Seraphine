"""Exercise the real recording database with temporary files, including upgrades from R2."""
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import xml.etree.ElementTree as ET
import tempfile
import time
import unittest
from unittest.mock import patch

from app.lol import recording_library as lib
from app.lol.recording_events import Marker, Span, Track
from app.lol.recording_match import Match, account_key
from app.lol.recording_review import (LOCAL, LOST, PAGE_SIZE, WON, Game, GameFilter, Games, Note, Pattern,
                                      Profile, ReviewLibrary, check_note, decode_track, read_game)


PROFILE = Profile(account_key('reviewer'), 'NA1')
MATCH = Match(PROFILE.server, 121, PROFILE.account)


def track(match=MATCH, start=0):
    return Track(match, (Span(start, 90000, 100000),), (Marker(start + 3200, 93200, 'death'),))


def result(champion='亚索', outcome='胜利', mode='单双排'):
    return {'mode': mode, 'champion': champion, 'outcome': outcome, 'kda': [12, 3, 8], 'duration': 1925}


class ReviewFixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / 'OBS 录像'
        self.folder.mkdir()
        self.enterContext(patch.object(lib, 'config_dir', return_value=str(self.root)))
        self.library = ReviewLibrary(self.folder)
        self.now = time.time()
        self.count = 0

    def add(self, match=MATCH, *, name='', tracks=None, rename=False):
        self.count += 1
        path = self.folder / (name or f'Game-{self.count}.mkv')
        path.write_bytes(b'original recorded content' + bytes(str(self.count), 'ascii'))
        tracks = tracks if tracks is not None else (track(match),)
        matches = tuple(t.match for t in tracks) or (match,)
        rec = lib.Recording(path, self.now - 2000 + self.count, time.time(), matches, False, False, tracks=tracks)
        return self.library.remember(rec, rename)

    def item(self, match=MATCH):
        return self.library.items(Profile(match.account, match.server), game_id=match.game_id)[0]


class ReviewTest(ReviewFixture):
    def test_no_database_until_needed_and_upgrade_keeps_old_links_and_pending_plans(self):
        self.assertEqual(self.library.profiles(), ())
        self.assertEqual(self.library.items(PROFILE), ())
        self.assertEqual(self.library.patterns(PROFILE), ((), 0))
        self.assertFalse(self.library.db.exists())
        self.add(tracks=())
        self.add(tracks=(), rename=True)
        with closing(self.library._open()) as db, db:
            for table in ('review_notes', 'review_offsets', 'recording_tracks', 'recording_games'):
                db.execute('DROP TABLE ' + table)
            before = db.execute("SELECT * FROM recordings").fetchall()
        self.assertEqual(self.library.profiles(), (PROFILE,))
        self.assertEqual(len(self.library.items(PROFILE)), 1)
        self.assertEqual(len(self.library.pending(PROFILE.account, PROFILE.server)), 1)
        self.assertEqual(self.library.review(self.item()).track, Track(MATCH, (), ()))
        with closing(self.library._open()) as db:
            self.assertEqual(before, db.execute("SELECT * FROM recordings").fetchall())

    def test_edit_survives_reanalysis_and_calibration_never_moves_manual_notes(self):
        self.add()
        item = self.item()
        saved = self.library.change(item, None, Note(3200, '  Vision ', '  Ward first  ', 9800, True, True))
        self.assertEqual((saved.tag, saved.note), ('Vision', 'Ward first'))
        self.library.adjust(item, 2000)
        with self.library.connection(write=True) as db:
            lib.save_track(db, item.clip.id, replace(track(), events=(Marker(1500, 91500, 'kill'),)))
        review = ReviewLibrary(self.folder).review(item)
        self.assertEqual(review.notes, (saved,))
        self.assertEqual(review.markers(10000), (Marker(3500, 91500, 'kill'),))
        self.assertEqual(review.markers(3000), ())
        updated = self.library.change(item, saved, replace(saved, note='Updated'))
        with self.assertRaises(ValueError):
            self.library.change(item, saved, None)
        self.assertEqual(self.library.review(item).notes, (updated,))
        self.library.change(item, updated, None)
        self.assertFalse(self.library.review(item).notes)
        self.assertEqual(item.clip.path.read_bytes(), b'original recorded content1')

    def test_same_file_has_distinct_matches_and_annotation_scopes(self):
        next_game = replace(MATCH, game_id=122)
        self.assertEqual(self.add(tracks=(track(), track(next_game, 30000)), rename=True), 'linked')
        first, second = self.item(), self.item(next_game)
        self.assertEqual(first.clip, second.clip)
        self.assertEqual(self.library.review(second).start_ms(), 30000)
        saved = self.library.change(second, None, Note(32000, '龙坑', mistake=True))
        self.assertFalse(self.library.review(first).notes)
        self.assertEqual(self.library.items(PROFILE, '龙坑')[0].first_ms, 32000)
        with self.assertRaises(ValueError):
            self.library.change(first, saved, None)
        self.assertEqual(self.library.review(second).notes, (saved,))
        self.assertFalse(self.library.pending(PROFILE.account, PROFILE.server))

    def test_mixed_owner_overlap_and_missing_clocks_remain_uncertain(self):
        for other, when in ((replace(MATCH, account='other'), 20000),
                            (replace(MATCH, server='EUW1'), 20000), (replace(MATCH, game_id=122), 5000)):
            self.assertEqual(self.add(tracks=(track(), track(other, when))), 'uncertain')
        self.assertFalse(self.library.items(PROFILE))
        self.assertFalse(self.library.profiles())

    def test_refuse_stale_identity_other_server_account_directory_and_replaced_file(self):
        self.add()
        item = self.item()
        for stale in (replace(item, match=replace(MATCH, server='KR')),
                      replace(item, match=replace(MATCH, account='other')),
                      replace(item, match=replace(MATCH, game_id=122)),
                      replace(item, clip=replace(item.clip, path=self.root / item.clip.path.name))):
            with self.assertRaises(ValueError):
                self.library.review(stale)
        self.assertFalse(ReviewLibrary(self.root).items(PROFILE))
        item.clip.path.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.library.review(item)
        with self.assertRaises(ValueError):
            self.library.change(item, None, Note(100, 'tag'))
        with self.assertRaises(ValueError):
            self.library.adjust(item, 1)

    def test_invalid_intervals_fields_and_offsets_are_atomic(self):
        self.add()
        item = self.item()
        base = Note(100, 'tag')
        for values in (dict(position_ms=True), dict(position_ms=999), dict(position_ms=-1), dict(end_ms=100),
                       dict(end_ms=501), dict(mistake=1), dict(favorite=1), dict(tag='  '), dict(tag=' ' * 49),
                       dict(note='x' * 4001), dict(tag='wrong\nfield'), dict(note='\x00'),
                       dict(tag='', note='review', mistake=True), dict(id='a' * 32)):
            with self.assertRaises(ValueError, msg=str(values)[:60]):
                self.library.change(item, None, replace(base, **values), 500)
        for offset in (1.5, True, -300001, 300001):
            with self.assertRaises(ValueError):
                self.library.adjust(item, offset)
        self.assertFalse(self.library.review(item).notes)
        self.assertEqual(check_note(Note(0, favorite=True)), Note(0, favorite=True))
        for args in (([[0, 1, 4], [2, 5, 6]], []), ([[0, 0, 1]], [[2, 1, 'death']]),
                     ([], [[1, 1, 'kill']]), ([[0, 0, 1]], [[1, 1, '<html>']])):
            with self.assertRaises(ValueError):
                decode_track(MATCH, *args)

    def games(self):
        """Four games of 121..124: a stored result, a telling file name, a looked-up result and nothing known."""
        matches = [replace(MATCH, game_id=MATCH.game_id + i) for i in range(4)]
        self.add(matches[0])
        with self.library.connection(write=True) as db:
            db.execute("UPDATE recordings SET result=?", (json.dumps(result()),))
        self.add(matches[1], name=lib.filename(self.now, result("Kai'Sa", 'Defeat', 'ARAM'), '.mkv'))
        self.add(matches[2])
        self.library.save_result(matches[2], result('亚索', 'Défaite'))
        self.add(matches[3])
        return matches

    def listed(self, search='', **chosen):
        return [i.match.game_id for i in self.library.items(PROFILE, search, games=GameFilter(**chosen))]

    def test_games_are_filtered_by_champion_result_and_mode_from_every_source(self):
        matches = self.games()
        self.assertEqual(self.library.games(PROFILE), Games(
            (('亚索', 2), ("Kai'Sa", 1)), (('单双排', 2), ('ARAM', 1)), won=1, lost=2, known=3, unknown=1))
        # each count leaves its own list's choice out and keeps the others'
        self.assertEqual(self.library.games(PROFILE, chosen=GameFilter('亚索', won=False)), Games(
            (("Kai'Sa", 1), ('亚索', 1)), (('单双排', 1),), won=1, lost=1, known=3, unknown=1))
        for chosen, found in (({}, [124, 123, 122, 121]), ({'champion': '亚索'}, [123, 121]),
                              ({'won': True}, [121]), ({'won': False}, [123, 122]), ({'mode': 'ARAM'}, [122]),
                              ({'champion': '亚索', 'won': False}, [123]),
                              ({'champion': "Kai'Sa", 'mode': '单双排'}, []), ({'champion': 'Yasuo'}, [])):
            with self.subTest(chosen=chosen):
                self.assertEqual(self.listed(**chosen), found)
        self.assertEqual(self.item(matches[2]).game, Game('亚索', '单双排', 'Défaite', (12, 3, 8), 1925))
        self.assertIsNone(self.item(matches[3]).game)
        # the search finds a champion that the file name does not have, alone and within a filter
        self.assertEqual(self.listed('亚索'), [123, 121])
        self.assertEqual(self.listed("KAI'SA"), [122])
        self.assertEqual(self.listed('亚索', won=True), [121])
        self.assertEqual(self.library.without_result(PROFILE), (matches[3],))

    def test_filters_of_clips_and_favorites_count_the_saved_entries(self):
        matches = self.games()
        for match, note in ((matches[0], Note(1000, 'a', end_ms=2000)), (matches[0], Note(3000, 'b', end_ms=4000)),
                            (matches[1], Note(1000, 'c', favorite=True)), (matches[3], Note(1000, 'd', end_ms=2000))):
            self.library.change(self.item(match), None, note)
        self.assertEqual(self.library.games(PROFILE, 'clips'), Games((('亚索', 2),), (('单双排', 2),), won=2, known=2, unknown=1))
        self.assertEqual(self.library.games(PROFILE, 'favorites'), Games((("Kai'Sa", 1),), (('ARAM', 1),), lost=1, known=1))

        def tags(mode, search='', **chosen):
            return [m.note.tag for m in self.library.moments(PROFILE, mode, search, games=GameFilter(**chosen))]

        self.assertEqual(tags('clips'), ['d', 'a', 'b'])
        self.assertEqual(tags('clips', champion='亚索'), ['a', 'b'])
        self.assertEqual(tags('clips', '亚索'), ['a', 'b'])
        self.assertEqual(tags('clips', won=False), [])
        self.assertEqual(tags('favorites', won=False), ['c'])

    def test_filtered_pages_hold_only_the_chosen_games(self):
        for i in range(PAGE_SIZE + 5):
            match = replace(MATCH, game_id=1000 + i)
            self.add(match)
            self.library.save_result(match, result('亚索' if i % 2 else 'Ahri'))
        chosen = GameFilter('亚索')
        self.assertEqual(len(self.library.items(PROFILE, games=chosen)), (PAGE_SIZE + 5) // 2)
        self.assertEqual(len(self.library.items(PROFILE)), PAGE_SIZE + 1)
        self.assertEqual(len(self.library.items(PROFILE, games=chosen, offset=30)), 2)

    def test_a_result_is_read_from_the_file_name_that_seraphine_gives(self):
        for name in ('亚索', "Kai'Sa", 'Dr. Mundo', 'Nunu & Willump'):
            data = result(name, 'Victory', 'Ranked Solo/Duo')
            with self.subTest(name=name):
                game = read_game(None, lib.filename(self.now, data, '.mkv'))
                self.assertEqual((game.champion, game.won, game.kda, game.duration), (name, True, (12, 3, 8), 1925))
                self.assertEqual(game, read_game(json.dumps(data), 'kept.mkv'))
        self.assertIsNone(read_game(None, '2026-12-26 20-15-03.mkv'))

    def test_the_results_of_every_language_are_known(self):
        for path in Path('app/resource/i18n').glob('*.ts'):
            context = next(c for c in ET.parse(path).iter('context') if c.findtext('name') == 'GameTitleBar')
            texts = {m.findtext('source'): m.findtext('translation') for m in context.iter('message')}
            with self.subTest(path=path.name):
                self.assertIn(texts['Victory'], WON)
                self.assertIn(texts['Defeat'], LOST)
        self.assertFalse(WON & LOST)

    def test_a_looked_up_result_goes_with_the_last_recording_of_its_game(self):
        self.add()
        self.add()
        self.library.save_result(MATCH, result())
        for left in (1, 0):
            item = self.library.items(PROFILE)[0]
            self.library.remove_recording(self.library.prepare_removal(item))
            self.assertEqual(self.looked_up(), left)
        # the answer to a request that was under way while the recording was deleted
        self.library.save_result(MATCH, result())
        self.assertEqual(self.looked_up(), 0)

    def looked_up(self):
        with closing(self.library._open()) as db:
            return db.execute("SELECT COUNT(*) FROM recording_games").fetchone()[0]

    def test_a_result_belongs_to_one_account_on_one_server(self):
        others = (replace(MATCH, account='other'), replace(MATCH, server='EUW1'))
        for match in (MATCH, *others):
            self.add(match)
        self.library.save_result(MATCH, result())
        self.assertEqual(self.library.games(PROFILE).known, 1)
        for match in others:
            profile = Profile(match.account, match.server)
            self.assertEqual(self.library.games(profile), Games(unknown=1))
            self.assertEqual(self.library.without_result(profile), (match,))
            self.assertIsNone(self.library.items(profile)[0].game)

    def test_patterns_group_only_explicit_mistakes_by_distinct_reviewed_games(self):
        for number in range(12):
            match = replace(MATCH, game_id=200 + number)
            self.add(match)
            item = self.item(match)
            self.library.change(item, None, Note(1, 'positive'))
            if number in (0, 10, 11):
                self.library.change(item, None, Note(2, 'vision', mistake=True))
        self.add(match)
        self.library.change(self.item(match), None, Note(27, 'ViSion', mistake=True))
        patterns, reviewed = self.library.patterns(PROFILE)
        self.assertEqual(reviewed, 12)
        self.assertEqual(patterns, (Pattern('vision', 3, 4, 2, 1),))
        self.assertFalse(self.library.patterns(replace(PROFILE, account='other'))[0])
        self.assertEqual(len(self.library.items(PROFILE, mode='mistakes', tag='VISION')), 4)

    def test_mistakes_order_matches_by_recording_sequence_when_ids_run_backwards(self):
        tracks = tuple(track(replace(MATCH, game_id=400 - i), i * 20000) for i in range(11))
        self.add(tracks=tracks)
        for i, t in enumerate(tracks):
            self.library.change(self.item(t.match), None, Note(i * 20000 + 200, 'Vision', mistake=i == 0))
        self.assertEqual(self.library.patterns(PROFILE), ((Pattern('Vision', 1, 1, 0, 1),), 11))

    def test_literal_search_pagination_and_first_matching_position_do_not_scan_video_folder(self):
        for _ in range(PAGE_SIZE + 2):
            self.add()
        item = self.item()
        self.library.change(item, None, Note(2, 'vision', '50%_rotations', 7))
        self.library.change(item, None, Note(1, 'Map', favorite=True))
        with patch.object(Path, 'iterdir', side_effect=AssertionError), patch.object(lib, '_stamp', side_effect=AssertionError):
            self.assertEqual(len(self.library.items(PROFILE)), PAGE_SIZE + 1)
            self.assertEqual(len(self.library.items(PROFILE, offset=PAGE_SIZE)), 2)
            self.assertEqual(self.library.items(PROFILE, '%_')[0].first_ms, 2)
            self.assertEqual(self.library.items(PROFILE, mode='clips')[0].first_ms, 2)
            self.assertEqual(self.library.items(PROFILE, mode='favorites')[0].first_ms, 1)
            self.assertFalse(self.library.items(PROFILE, 'vision', mode='favorites'))
            self.assertEqual(len(self.library.items(PROFILE, 'game-1.mkv')), 1)
            self.assertEqual(len(self.library.items(PROFILE, '121')), PAGE_SIZE + 1)

    def test_explicit_local_file_never_steals_a_game_link_or_creates_a_rename(self):
        path = self.folder / 'archive.mp4'
        path.write_bytes(b'tiny test video')
        item = self.library.add_local(path)
        self.assertEqual(self.library.add_local(path), item)
        self.assertEqual(item.match.account, LOCAL.account)
        self.library.change(item, None, Note(1, 'review'))
        self.assertTrue(self.library.review(item).notes)
        self.assertFalse(self.library.pending(LOCAL.account, LOCAL.server))
        self.add()
        for bad in (self.item().clip.path, self.root / 'x.mp4', self.folder / 'not-video.bat'):
            with self.assertRaises(ValueError):
                self.library.add_local(bad)
        self.assertEqual(len(self.library.items(LOCAL)), 1)

    def test_reselecting_a_renamed_local_video_reattaches_its_notes_without_touching_either_file(self):
        first = self.folder / 'random.mkv'
        first.write_bytes(b'first video')
        before = self.library.add_local(first)
        saved = self.library.change(before, None, Note(1500, 'Vision', mistake=True))
        renamed = first.rename(self.folder / 'river.mkv')
        first.write_bytes(b'unrelated replacement')
        current = self.library.add_local(renamed)
        self.assertEqual(current.clip.path, renamed)
        self.assertEqual(current.key, before.key)
        self.assertEqual(self.library.review(current).notes, (saved,))
        with self.assertRaises(ValueError):
            self.library.review(before)
        other = self.library.add_local(first)
        self.assertFalse(self.library.review(other).notes)
        self.assertEqual(first.read_bytes(), b'unrelated replacement')
        self.assertEqual(renamed.read_bytes(), b'first video')
        self.assertFalse(self.library.pending(LOCAL.account, LOCAL.server))

    def test_match_page_uses_the_game_index_regardless_of_age(self):
        self.add()
        source = self.item()
        with self.library.connection(write=True) as db:
            db.executemany("""INSERT INTO recordings(id,folder,source,started,stopped,stamp,state)
                              VALUES(?,?,'later.mkv',?,?,?,'linked')""",
                           ((i, str(self.folder), self.now + i, self.now + i, str(i)) for i in range(2, 5002)))
            db.executemany("INSERT INTO recording_matches VALUES(?,?,?,?)",
                           ((i, MATCH.server, 5000 + i, MATCH.account) for i in range(2, 5002)))
        db = self.library._open()
        db.set_progress_handler(lambda: 1, 1000)
        with patch.object(self.library, '_open', return_value=db):
            self.assertEqual(self.library.items(PROFILE, game_id=MATCH.game_id), (source,))

    def test_disk_lock_does_not_drop_a_note(self):
        self.add()
        item = self.item()
        note = self.library.change(item, None, Note(100, 'Vision'))
        with closing(self.library._open()) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaises(sqlite3.OperationalError):
                self.library.change(item, note, None)
        self.assertEqual(self.library.review(item).notes, (note,))
