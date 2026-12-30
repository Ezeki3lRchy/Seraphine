"""Local recording index. All operations run off the Qt thread.

Only a path explicitly reported by OBS is accepted. No directory scan, video
reads, overwrite, or copy-and-delete fallback, even after a failed rename.
"""
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
from typing import Optional

from app.common.logger import logger
from app.common.platform import config_dir
from .recording_events import Track
from .recording_match import Match


VIDEO_SUFFIXES = {'.mkv', '.mp4', '.mov', '.flv', '.ts', '.m4v', '.mpeg', '.webm', '.avi'}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER PRIMARY KEY,
    folder TEXT NOT NULL,
    source TEXT NOT NULL,
    started REAL NOT NULL,
    stopped REAL NOT NULL,
    stamp TEXT NOT NULL,
    state TEXT NOT NULL,
    target TEXT,
    result TEXT,
    UNIQUE(folder, stamp)
);
CREATE INDEX IF NOT EXISTS pending ON recordings(folder, stopped) WHERE state='waiting';
CREATE INDEX IF NOT EXISTS recording_by_stamp ON recordings(stamp);
CREATE TABLE IF NOT EXISTS recording_matches (
    recording INTEGER NOT NULL REFERENCES recordings(id),
    server TEXT NOT NULL,
    game_id INTEGER NOT NULL,
    account TEXT NOT NULL,
    PRIMARY KEY(recording, server, game_id, account)
);
CREATE INDEX IF NOT EXISTS by_game ON recording_matches(server, game_id, account);
CREATE INDEX IF NOT EXISTS by_owner ON recording_matches(account, server, recording);
CREATE INDEX IF NOT EXISTS shelf ON recordings(folder, started DESC, id DESC)
    WHERE state IN ('saved', 'linked', 'remux');
CREATE TABLE IF NOT EXISTS recording_tracks (
    recording INTEGER NOT NULL REFERENCES recordings(id),
    game_id INTEGER NOT NULL,
    spans TEXT NOT NULL,
    markers TEXT NOT NULL,
    PRIMARY KEY(recording, game_id)
);
CREATE TABLE IF NOT EXISTS review_offsets (
    recording INTEGER NOT NULL REFERENCES recordings(id),
    game_id INTEGER NOT NULL,
    shift_ms INTEGER NOT NULL,
    PRIMARY KEY(recording, game_id)
);
CREATE TABLE IF NOT EXISTS review_notes (
    id TEXT PRIMARY KEY,
    recording INTEGER NOT NULL REFERENCES recordings(id),
    game_id INTEGER NOT NULL,
    position_ms INTEGER NOT NULL,
    end_ms INTEGER,
    tag TEXT NOT NULL,
    note TEXT NOT NULL,
    favorite INTEGER NOT NULL DEFAULT 0,
    mistake INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS notes_by_game ON review_notes(recording, game_id, position_ms);
CREATE TABLE IF NOT EXISTS recording_games (
    server TEXT NOT NULL,
    game_id INTEGER NOT NULL,
    account TEXT NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY(server, game_id, account)
);
CREATE TABLE IF NOT EXISTS recording_automatic (
    recording INTEGER PRIMARY KEY REFERENCES recordings(id),
    stamp TEXT NOT NULL
);
-- Older releases can leave an orphaned provenance row after deleting a recording.
-- Clear it when the id is allocated again, including by an older release.
CREATE TRIGGER IF NOT EXISTS clear_new_recording_provenance AFTER INSERT ON recordings
BEGIN
    DELETE FROM recording_automatic WHERE recording=NEW.id;
END;
CREATE TABLE IF NOT EXISTS recording_limits (
    folder TEXT NOT NULL,
    account TEXT NOT NULL,
    server TEXT NOT NULL,
    device TEXT NOT NULL,
    inode TEXT NOT NULL,
    limit_bytes INTEGER NOT NULL,
    PRIMARY KEY(folder, account, server)
);
"""


@dataclass(frozen=True)
class Recording:
    path: Path
    started: float
    stopped: float
    matches: tuple[Match, ...]
    incomplete: bool
    remux: bool
    stamp: str = ''
    tracks: tuple[Track, ...] = ()
    automatic: bool = False


@dataclass(frozen=True)
class Job:
    id: int
    match: Match
    stopped: float
    result: Optional[dict]
    blocked: bool = False
    stamp: str = ''


@dataclass(frozen=True)
class Clip:
    id: int
    path: Path
    stamp: str


def valid_folder(folder):
    return (folder.is_absolute() and '..' not in folder.parts and not str(folder).startswith(('//', '\\\\'))
            and folder.is_dir() and folder.resolve(strict=True) == folder)


def _stamp(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size == 0 or info.st_nlink != 1
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("Unsafe recording file")
    return info


def _identity(info):
    return f"{info.st_dev}/{info.st_ino}/{info.st_size}/{info.st_mtime_ns}"


def _label(name):
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*\u202a-\u202e\u2066-\u2069]+', ' ', name)
    return ' '.join(name.split())[:24].strip('. ')


def filename(started, result, suffix):
    timestamp = datetime.fromtimestamp(started).strftime('%Y-%m-%d %H-%M-%S')
    mode, champion, outcome = (_label(result[k]) for k in ('mode', 'champion', 'outcome'))
    if not all((mode, champion, outcome)):
        raise ValueError("Empty recording label")
    kda = '-'.join(map(str, result['kda']))
    mins, secs = divmod(result['duration'], 60)
    name = f'{timestamp} [{mode}] [{outcome}] {champion} {kda} {mins}m{secs:02}s{suffix}'
    if len(name.encode('utf-8')) > 250:
        raise ValueError("Recording name too long")
    return name


def _move_exclusive(source, target):
    # A check-then-rename would silently replace a racing destination on macOS.
    if os.name == 'nt':
        os.rename(source, target)
    elif sys.platform == 'darwin':
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renamex_np(os.fsencode(source), os.fsencode(target), 0x00000004):  # RENAME_EXCL
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
    else:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1):  # RENAME_NOREPLACE
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))


def _separate_games(rec):
    """A continuous file needs independent, ordered clock evidence for each match."""
    if (len(rec.matches) < 2 or tuple(t.match for t in rec.tracks) != rec.matches
            or len({(m.server, m.account) for m in rec.matches}) != 1):
        return False
    last = -1
    for track in rec.tracks:
        if not track.spans or track.spans[0].video_ms <= last:
            return False
        span = track.spans[-1]
        last = span.position(span.until_ms)
    return True


def save_track(db, recording, track):
    db.execute("""INSERT INTO recording_tracks VALUES(?,?,?,?)
                  ON CONFLICT(recording,game_id) DO UPDATE SET spans=excluded.spans, markers=excluded.markers""",
               (recording, track.match.game_id,
                json.dumps([(s.video_ms, s.game_ms, s.until_ms) for s in track.spans]),
                json.dumps([(e.video_ms, e.game_ms, e.kind) for e in track.events])))


class RecordingLibrary:
    def __init__(self, folder):
        self.folder = folder
        self.db = Path(config_dir()) / 'recordings' / 'library.sqlite3'

    def _open(self):
        db = sqlite3.connect(self.db, timeout=0.25)
        db.row_factory = sqlite3.Row
        return db

    def _path(self, name):
        path = self.folder / name
        if (path.name != name or ':' in name or path.suffix.lower() not in VIDEO_SUFFIXES
                or path.parent != self.folder):
            raise ValueError("Invalid recording name")
        return path

    def _in_scope(self, path):
        return (path.parent == self.folder and ':' not in path.name
                and path.suffix.lower() in VIDEO_SUFFIXES and valid_folder(self.folder))

    def observe(self, rec):
        """Pin the identity before a profile request or a busy database can delay indexing."""
        if not rec.matches:
            return rec
        if not self._in_scope(rec.path):
            return None
        return replace(rec, stamp=_identity(_stamp(rec.path)))

    def remember(self, rec, rename):
        if not rec.matches:
            return 'uncertain'
        if not self._in_scope(rec.path):
            return 'folder'
        info = _stamp(rec.path)
        if rec.stamp and rec.stamp != _identity(info):
            return 'uncertain'
        # Reject stale paths (e.g. failed recording with a previous outputPath).
        if (info.st_mtime < rec.started - 3 or info.st_mtime > rec.stopped + 3
                or rec.started > rec.stopped):
            return 'uncertain'
        if (rec.incomplete or not info.st_ino
                or getattr(info, 'st_birthtime', rec.started) < rec.started - 5):
            state = 'uncertain'
        elif len(rec.matches) > 1:
            state = 'linked' if _separate_games(rec) else 'uncertain'
        elif rec.remux:
            state = 'remux'
        else:
            state = 'waiting' if rename else 'linked'
        self.db.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as db, db:
            db.executescript(_SCHEMA)
            cursor = db.execute(
                'INSERT OR IGNORE INTO recordings(folder,source,started,stopped,stamp,state) VALUES(?,?,?,?,?,?)',
                (str(self.folder), rec.path.name, rec.started, rec.stopped, _identity(info), state))
            if cursor.rowcount == 0:
                return 'uncertain'
            db.executemany('INSERT INTO recording_matches VALUES(?,?,?,?)',
                           [(cursor.lastrowid, m.server, m.game_id, m.account) for m in rec.matches])
            if rec.automatic and state in ('waiting', 'linked') and len(rec.matches) == 1:
                db.execute("INSERT INTO recording_automatic VALUES(?,?)", (cursor.lastrowid, _identity(info)))
            if state != 'uncertain':
                for track in rec.tracks:
                    if track.match in rec.matches:
                        save_track(db, cursor.lastrowid, track)
        return state

    def pending(self, account, server, recovered=None):
        if not self.db.is_file():
            return []
        with closing(self._open()) as db, db:
            # CROSS JOIN fixes the SQLite loop order: visit only pending files first,
            # then their associations, even when all stored games share a server.
            rows = db.execute(
                """SELECT r.id, r.stopped, r.target, r.stamp, r.result, m.game_id FROM recordings r
                   CROSS JOIN recording_matches m ON r.id=m.recording
                   WHERE r.folder=? AND r.state='waiting' AND m.account=? AND m.server=?
                   ORDER BY r.stopped DESC""", (str(self.folder), account, server))
            jobs = []
            for row in rows.fetchall():
                # The move can survive a crash immediately before the final SQL commit.
                match = Match(server, row['game_id'], account)
                blocked = False
                if row['target']:
                    try:
                        moved = self._moved(row)
                    except PermissionError:
                        # The rename may already have succeeded. Keep its plan
                        # until the destination can be verified independently.
                        blocked = True
                    else:
                        if moved:
                            # A different process could have completed and removed this
                            # recording while we checked the target outside a transaction.
                            saved = db.execute("""UPDATE recordings SET state='saved'
                                WHERE id=? AND folder=? AND state='waiting' AND stamp=? AND target=? AND stopped=?
                                AND EXISTS (SELECT 1 FROM recording_matches WHERE recording=recordings.id
                                            AND server=? AND game_id=? AND account=?)""",
                                (row['id'], str(self.folder), row['stamp'], row['target'], row['stopped'],
                                 server, row['game_id'], account))
                            if saved.rowcount == 1 and recovered is not None:
                                recovered.add(match)
                            continue
                result = json.loads(row['result']) if row['result'] else None
                jobs.append(Job(row['id'], match, row['stopped'], result, blocked, row['stamp']))
            return jobs

    def _moved(self, row):
        try:
            return _identity(_stamp(self._path(row['target']))) == row['stamp']
        except (FileNotFoundError, ValueError):
            return False

    def clips(self, match, clip_id=None):
        """Only expose final, unchanged videos for this account and selected directory."""
        if not self.db.is_file() or not valid_folder(self.folder):
            return ()
        query = """SELECT r.id, r.stamp, CASE WHEN r.state='saved' THEN r.target ELSE r.source END AS name
                   FROM recording_matches m JOIN recordings r ON r.id=m.recording
                   WHERE m.server=? AND m.game_id=? AND m.account=? AND r.folder=?
                     AND r.state IN ('saved', 'linked', 'remux')"""
        params = (match.server, match.game_id, match.account, str(self.folder))
        if clip_id is None:
            query += ' ORDER BY r.started, r.id'
        else:
            # A click revalidates one selected file, including its current match membership.
            query += ' AND r.id=?'
            params += (clip_id,)
        with closing(self._open()) as db:
            rows = db.execute(query, params).fetchall()
        clips = []
        for row in rows:
            try:
                path = self._path(row['name'])
                if _identity(_stamp(path)) == row['stamp']:
                    clips.append(Clip(row['id'], path, row['stamp']))
            except (FileNotFoundError, ValueError):
                # Moved, replaced, or no longer a regular video.
                continue
            except OSError as exc:
                if clip_id is not None:
                    raise
                # A locked file should not suppress other clips of this game.
                logger.warning(f"recording access: {type(exc).__name__}", "OBS")
        return tuple(clips)

    def _waiting(self, db, job):
        # SQLite may reuse the highest id after a completed recording is removed.
        # A job captured by another process must still identify this game and file.
        return db.execute("""SELECT r.* FROM recordings r JOIN recording_matches m ON m.recording=r.id
                             WHERE r.id=? AND r.folder=? AND r.state='waiting' AND r.stopped=?
                               AND m.server=? AND m.game_id=? AND m.account=? AND (?='' OR r.stamp=?)""",
                          (job.id, str(self.folder), job.stopped, job.match.server, job.match.game_id,
                           job.match.account, job.stamp, job.stamp)).fetchone()

    def keep(self, job):
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._waiting(db, job) is not None:
                db.execute("UPDATE recordings SET state='linked' WHERE id=?", (job.id,))

    def finish(self, job, result, cancelled=None):
        """Commit the intended destination first, so a crash after the move is recoverable."""
        if not valid_folder(self.folder):
            return 'folder', ''
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._waiting(db, job)
            if row is None:
                return 'uncertain', ''
            # A lock can interrupt the final commit after the move. A retry
            # of this same job must not try to move the missing source again.
            if row['target'] and self._moved(row):
                db.execute("UPDATE recordings SET state='saved' WHERE id=?", (job.id,))
                return 'saved', row['target']
            try:
                source = self._path(row['source'])
                move = self._rename(db, row, source, result, cancelled, job)
                if move is None:
                    return 'uncertain', ''
                state, name = move
            except (ValueError, FileNotFoundError):
                state, name = 'uncertain', ''
            if state == 'paused':
                return state, name
            db.execute("UPDATE recordings SET state=? WHERE id=?", (state, job.id))
            return state, name

    def _rename(self, db, row, source, result, cancelled, job):
        if _identity(_stamp(source)) != row['stamp']:
            return 'uncertain', ''
        # Both APIs give gameCreation in milliseconds. Reject an impossible overlap
        # if gameflow was stale, allowing some slack for local clock skew.
        created = result.get('created')
        if created and (row['stopped'] < created - 60 or row['started'] > created + result['duration'] + 900):
            return 'uncertain', ''

        base = self._path(filename(row['started'], result, source.suffix))
        planned = row['target'] if row['result'] else None
        for index in range(1, 101):
            target = base if index == 1 else base.with_stem(f'{base.stem} ({index})')
            if target == source:
                return 'linked', source.name
            if os.path.lexists(target):
                continue
            # A busy file already has a durable plan. Only write again if a
            # competing file has forced a different destination.
            if target.name != planned:
                db.execute("UPDATE recordings SET target=?,result=? WHERE id=?",
                           (target.name, json.dumps(result, ensure_ascii=False), row['id']))
                db.commit()
                planned = target.name
                # The durable plan briefly released our write lock.
                db.execute("BEGIN IMMEDIATE")
                current = self._waiting(db, job)
                if current is None or current['stamp'] != row['stamp'] or current['target'] != planned:
                    return None
            if _identity(_stamp(source)) != row['stamp']:
                return 'uncertain', ''
            if cancelled is not None and cancelled.is_set():
                return 'paused', ''
            try:
                _move_exclusive(source, target)
            except FileExistsError:
                continue
            return 'saved', target.name
        raise FileExistsError("No free recording name")
