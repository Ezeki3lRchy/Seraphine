"""Portable review data. An import never schedules a rename or replaces a local edit."""
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
import re
import tempfile
import uuid

from .recording_events import MAX_MS
from .recording_library import _identity, _move_exclusive, _stamp, save_track, valid_folder
from .recording_match import Match
from .recording_review import (LOCAL, SHIFT_LIMIT, Note, Profile, _JOIN, _NAME, _SCOPE, _note, _put_note,
                               check_note, decode_track)


_MAX_BYTES = 32 * 1024 * 1024
_BLOCK = 64 * 1024
_FORMAT = 'seraphine.review.v1'


@dataclass(frozen=True)
class Transfer:
    profile: Profile
    videos: int
    notes: int
    skipped: int


def _write(path, data, suffix):
    if (path.suffix.lower() != suffix or ':' in path.name or not valid_folder(path.parent)
            or len(data) > _MAX_BYTES):
        raise ValueError("Invalid export")
    if os.path.lexists(path):
        raise FileExistsError()
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix='.review-', delete=False)
    try:
        with temp:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        _move_exclusive(temp.name, path)
    finally:
        if os.path.lexists(temp.name):
            os.unlink(temp.name)


def _sample(path, stamp):
    """Bound I/O to 192 KiB per recording. This is a relinking hint, not a whole-file checksum."""
    info = _stamp(path)
    if _identity(info) != stamp:
        raise ValueError("Recording changed")
    digest = hashlib.sha256()
    with path.open('rb') as src:
        if not os.path.samestat(info, os.fstat(src.fileno())):
            raise ValueError("Recording replaced")
        if info.st_size <= _BLOCK * 3:
            digest.update(src.read(info.st_size))
        else:
            for start in (0, (info.st_size - _BLOCK) // 2, info.st_size - _BLOCK):
                src.seek(start)
                digest.update(src.read(_BLOCK))
    if _identity(_stamp(path)) != stamp:
        raise ValueError("Recording changed")
    return digest.hexdigest()


def backup(library, profile, destination):
    if not valid_folder(library.folder):
        raise ValueError("Invalid folder")
    params = str(library.folder), profile.account, profile.server
    videos = {}
    notes = defaultdict(list)
    with library.connection() as db:
        for r in db.execute(f"""SELECT n.* FROM review_notes n JOIN recordings r ON n.recording=r.id
                JOIN recording_matches m ON n.recording=m.recording AND n.game_id=m.game_id WHERE {_SCOPE}
                ORDER BY n.position_ms,n.id""", params):
            notes[r['recording'], r['game_id']].append(asdict(_note(r)))
        rows = db.execute(f"""SELECT r.id,r.stamp,r.started,r.stopped,{_NAME} AS name,m.game_id,
                       t.spans,t.markers,o.shift_ms FROM {_JOIN}
                       LEFT JOIN recording_tracks t ON t.recording=r.id AND t.game_id=m.game_id
                       LEFT JOIN review_offsets o ON o.recording=r.id AND o.game_id=m.game_id
                       WHERE {_SCOPE} ORDER BY r.id,m.rowid""", params)
        for r in rows:
            video = videos.setdefault(r['id'], dict(name=r['name'], started=r['started'], stopped=r['stopped'],
                                                    stamp=r['stamp'], games=[]))
            video['games'].append(dict(gameId=str(r['game_id']), shift=r['shift_ms'] or 0,
                                       spans=json.loads(r['spans'] or '[]'), events=json.loads(r['markers'] or '[]'),
                                       notes=notes.get((r['id'], r['game_id']), [])))
    if not videos:
        raise ValueError("No recordings")
    skipped = 0
    for video in videos.values():
        stamp = video.pop('stamp')
        video['size'] = int(stamp.split('/')[2])
        try:
            video['sample'] = _sample(library._path(video['name']), stamp)
        except (OSError, ValueError):
            # Preserve the notes even for missing files. Never relink without a sample.
            video['sample'] = None
            skipped += 1
    payload = dict(format=_FORMAT, profile=asdict(profile), videos=list(videos.values()))
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    _write(destination, raw, '.json')
    return Transfer(profile, len(videos), sum(map(len, notes.values())), skipped)


def _read(source, owner):
    if (source.suffix.lower() != '.json' or ':' in source.name or not valid_folder(source.parent)
            or _stamp(source).st_size > _MAX_BYTES):
        raise ValueError("Invalid backup")
    with source.open('rb') as stream:
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("Backup too large")
    payload = json.loads(data.decode('utf-8'))
    if not isinstance(payload, dict) or payload.get('format') != _FORMAT:
        raise ValueError("Unknown format")
    profile = Profile(**payload['profile'])
    if profile != LOCAL and (not re.fullmatch('[a-f0-9]{64}', profile.account)
                             or not re.fullmatch('[A-Z0-9_-]{0,40}', profile.server)
                             or owner and owner != profile):
        raise ValueError("Different profile")
    videos = payload['videos']
    if not isinstance(videos, list) or not 0 < len(videos) <= 100000:
        raise ValueError("No recordings")
    return profile, videos


def _games(profile, video, ids):
    games = video['games']
    if (not isinstance(games, list) or not 0 < len(games) <= 500 or profile == LOCAL and len(games) != 1
            or type(video['size']) is not int or video['size'] <= 0
            or not all(type(video[k]) in (int, float) for k in ('started', 'stopped'))
            or not 0 < video['started'] <= video['stopped'] < 2**34):
        raise ValueError("Invalid video")
    result = {}
    previous = -1
    for game in games:
        number = game['gameId']
        if not re.fullmatch('[1-9][0-9]{0,18}', number) or int(number) >= 2**63 or int(number) in result:
            raise ValueError("Invalid game reference")
        match = Match(profile.server, int(number), profile.account)
        track = decode_track(match, game['spans'], game['events'])
        if len(games) > 1:
            if not track.spans or track.spans[0].video_ms <= previous:
                raise ValueError("Overlapping games")
            last = track.spans[-1]
            previous = last.position(last.until_ms)
        if (type(game['shift']) is not int or abs(game['shift']) > SHIFT_LIMIT
                or not isinstance(game['notes'], list)):
            raise ValueError("Invalid review")
        notes = []
        for data in game['notes']:
            note = check_note(Note(**data))
            if not note.id or note.id in ids:
                raise ValueError("Duplicate note")
            ids.add(note.id)
            notes.append(note)
        result[match.game_id] = (track, game['shift'], notes)
    return result


def _merge_note(db, key, note):
    existing = db.execute("SELECT * FROM review_notes WHERE id=?", (note.id,)).fetchone()
    if existing and (existing['recording'], existing['game_id']) != key:
        # A second folder can hold a copy of this video. Re-importing it is idempotent.
        note = replace(note, id=uuid.uuid5(uuid.UUID(note.id), str(key)).hex)
        existing = db.execute("SELECT * FROM review_notes WHERE id=?", (note.id,)).fetchone()
    if existing is None:
        _put_note(db, key, note)
        return 1, 0
    return 0, int(_note(existing) != note or (existing['recording'], existing['game_id']) != key)


def restore(library, source, owner=None):
    if not valid_folder(library.folder):
        raise ValueError("Invalid folder")
    profile, videos = _read(source, owner)
    ids, names = set(), set()
    prepared = []
    skipped = 0
    for video in videos:
        name = video['name']
        if (not isinstance(name, str) or not name or '/' in name or '\\' in name
                or any(ord(c) < 32 for c in name)):
            raise ValueError("Invalid filename")
        path = library._path(name)
        games = _games(profile, video, ids)
        digest = video['sample']
        # A recycled filename can have several missing predecessors in our own
        # backup. Keep their notes in JSON but allow only one verifiable claim.
        if digest is None:
            skipped += 1
            continue
        if path in names or not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError("Invalid or duplicate file sample")
        names.add(path)
        try:
            info = _stamp(path)
            stamp = _identity(info)
            if info.st_size != video['size'] or _sample(path, stamp) != digest:
                skipped += 1
                continue
        except (OSError, ValueError):
            skipped += 1
            continue
        prepared.append((path, stamp, video, games))
    if not prepared:
        return Transfer(profile, 0, 0, skipped)
    added = count = 0
    with library.connection(create=True, write=True) as db:
        for path, stamp, video, games in prepared:
            if not valid_folder(library.folder) or _identity(_stamp(path)) != stamp:
                raise ValueError("Recording changed")
            row = db.execute("SELECT id FROM recordings WHERE folder=? AND stamp=?",
                             (str(library.folder), stamp)).fetchone()
            if row:
                recording = row['id']
                current = {r[0] for r in db.execute(f"""SELECT m.game_id FROM {_JOIN} WHERE {_SCOPE}
                           AND r.id=? AND {_NAME}=?""",
                           (str(library.folder), profile.account, profile.server, recording, path.name))}
                if profile == LOCAL and len(current) == 1:
                    # Manually adding a copied video before importing its backup creates a
                    # new local ID. The verified video, not that synthetic ID, is the anchor.
                    identifier = next(iter(current))
                    track, shift, notes = next(iter(games.values()))
                    games = {identifier: (replace(track, match=replace(track.match, game_id=identifier)), shift, notes)}
                elif current != set(games):
                    skipped += 1
                    continue
            else:
                recording = db.execute("""INSERT INTO recordings(folder,source,started,stopped,stamp,state)
                              VALUES(?,?,?,?,?,'linked')""",
                              (str(library.folder), path.name, video['started'], video['stopped'], stamp)).lastrowid
                db.executemany("INSERT INTO recording_matches VALUES(?,?,?,?)",
                               [(recording, profile.server, game, profile.account) for game in games])
            count += 1
            for game, (track, shift, notes) in games.items():
                key = recording, game
                if track.spans and not db.execute(
                        "SELECT 1 FROM recording_tracks WHERE recording=? AND game_id=?", key).fetchone():
                    save_track(db, recording, track)
                db.execute("INSERT OR IGNORE INTO review_offsets VALUES(?,?,?)", (*key, shift))
                for note in notes:
                    new, conflict = _merge_note(db, key, note)
                    added += new
                    skipped += conflict
    return Transfer(profile, count, added, skipped)


def _timecode(ms):
    minutes, ms = divmod(ms, 60000)
    hours, minutes = divmod(minutes, 60)
    seconds, ms = divmod(ms, 1000)
    return f'{hours:02}:{minutes:02}:{seconds:02},{ms:03}'


def subtitles(review, labels, path, duration=MAX_MS):
    """Export visible event labels and tags only. Note text stays private."""
    marks = defaultdict(list)
    for event in review.markers(duration):
        marks[event.video_ms].append(labels[event.kind])
    for note in review.notes:
        if note.tag and note.position_ms < duration:
            tag = re.sub(r'[<>{}]', '', note.tag).strip()
            if tag:
                marks[note.position_ms].append(tag)
    starts = sorted(time for time in marks if time < duration)
    if not starts:
        raise ValueError("No labels")
    lines = []
    for i, start in enumerate(starts):
        end = min(start + 3000, starts[i + 1] if i + 1 < len(starts) else duration)
        lines += [str(i + 1), f'{_timecode(start)} --> {_timecode(end)}', ' · '.join(marks[start]), '']
    _write(path, ('\r\n'.join(lines) + '\r\n').encode('utf-8-sig'), '.srt')
