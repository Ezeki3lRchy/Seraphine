"""Local media catalogue and user edits. Call on a worker thread, never on a paint path."""
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
import hashlib
import json
from pathlib import Path
import re
import secrets
from uuid import uuid4

from PySide6.QtCore import QFile

from .recording_events import KINDS, MAX_MS, Marker, Span, Track
from .recording_library import Clip, RecordingLibrary, _SCHEMA, _identity, _label, _stamp, valid_folder
from .recording_match import Match


PAGE_SIZE = 60
SHIFT_LIMIT = 300_000
_NAME = "CASE WHEN r.state='saved' THEN r.target ELSE r.source END"
_FINAL = "r.state IN ('saved', 'linked', 'remux')"
_JOIN = "recordings r CROSS JOIN recording_matches m ON m.recording=r.id"
_SCOPE = f"{_FINAL} AND r.folder=? AND m.account=? AND m.server=?"
_NOTE_SCOPE = "n.recording=r.id AND n.game_id=m.game_id"
_NOTE_KIND = {'clips': 'n.end_ms IS NOT NULL', 'favorites': 'n.favorite=1', 'mistakes': 'n.mistake=1'}
# The result a recording was renamed with, or the one looked up later for a file that kept its name
_GAMES = " LEFT JOIN recording_games g ON g.server=m.server AND g.game_id=m.game_id AND g.account=m.account"
_RESULT = "COALESCE(r.result, g.result)"
_DEPENDENTS = ('review_notes', 'review_offsets', 'recording_tracks', 'recording_automatic')


@dataclass(frozen=True)
class Profile:
    account: str
    server: str


LOCAL = Profile('local', '')

# The name recording_library.filename() gives a file, also after it was copied to another computer
GAME_NAME = re.compile(
    r'(\d{4}-\d\d-\d\d) (\d\d)-(\d\d)-\d\d \[([^\]]+)\] \[([^\]]+)\] (.+) '
    r'(\d+)-(\d+)-(\d+) (\d+)m(\d\d)s( \(\d+\))?')
# Results are stored as text, in the language Seraphine had at that time
WON = frozenset(('Victory', '胜利', '勝利', '승리', 'Victoire'))
LOST = frozenset(('Defeat', '失败', '敗北', '패배', 'Défaite'))


@dataclass(frozen=True)
class Game:
    champion: str
    mode: str
    outcome: str
    kda: tuple[int, int, int]
    duration: int

    @property
    def won(self):
        return True if self.outcome in WON else False if self.outcome in LOST else None


def read_game(result, name):
    """The game of a recording from its stored result or its file name, None when neither tells it."""
    if result:
        data = json.loads(result)
        # The same spelling as in a file name, which has no / or :
        return Game(_label(data['champion']), _label(data['mode']), data['outcome'], tuple(data['kda']), data['duration'])
    match = GAME_NAME.fullmatch(Path(name).stem)
    if match:
        mode, outcome, champion, *numbers = match.groups()[3:11]
        k, d, a, minutes, seconds = map(int, numbers)
        return Game(champion, mode, outcome, (k, d, a), minutes * 60 + seconds)
    return None


def _words(result, name):
    game = read_game(result, name)
    return ' '.join((name, game.champion, game.mode, game.outcome) if game else (name,)).casefold()


@dataclass(frozen=True)
class GameFilter:
    """An empty champion or mode and a result of None accept every game."""
    champion: str = ''
    won: bool | None = None
    mode: str = ''

    def accepts(self, game):
        return (game is not None and self.champion in ('', game.champion) and self.mode in ('', game.mode)
                and (self.won is None or self.won is game.won))


ANY_GAME = GameFilter()


@dataclass(frozen=True)
class Games:
    """What the entries of a profile can be filtered by: (name, entries), the most frequent first.

    Each count is what choosing that name would list next to the other choices of the filter.
    known and unknown count all entries with and without a game."""
    champions: tuple[tuple[str, int], ...] = ()
    modes: tuple[tuple[str, int], ...] = ()
    won: int = 0
    lost: int = 0
    known: int = 0
    unknown: int = 0


@dataclass(frozen=True)
class Item:
    match: Match
    clip: Clip
    started: float
    notes: int
    clips: int
    favorites: int
    first_ms: int | None = None
    game: Game | None = None

    @property
    def key(self):
        return self.clip.id, self.match.game_id


@dataclass(frozen=True)
class Removal:
    item: Item
    matches: tuple[Match, ...]
    can_trash: bool
    _snapshot: bytes = field(default=b'', repr=False)


class TrashError(RuntimeError):
    """The original's move to system trash could not be confirmed. Keep the index."""


class RemovalCommitError(RuntimeError):
    """The video moved to trash, but the index transaction failed."""


def _original_available(folder, clip):
    try:
        if not valid_folder(folder):
            return False
        info = _stamp(clip.path)
        return bool(info.st_ino) and _identity(info) == clip.stamp
    except (OSError, ValueError, RuntimeError):
        # A missing, replaced or inaccessible video may still have obsolete metadata.
        return False


def _trash_original(folder, clip, *, allowed=None):
    try:
        video = QFile(str(clip.path))
        if not _original_available(folder, clip):
            raise TrashError("Could not trash recording")
        if allowed is not None and not allowed():
            raise InterruptedError("Recording cleanup invalidated")
        if video.moveToTrash() is not True:
            raise TrashError("Could not trash recording")
        # A Windows shell operation can report success even when aborted.
        # Only a missing source confirms the move. exists() can hide access errors.
        try:
            clip.path.lstat()
        except FileNotFoundError:
            return
    except (TrashError, InterruptedError):
        raise
    except Exception as exc:
        raise TrashError("Could not confirm recording move") from exc
    raise TrashError("Recording still present")


@dataclass(frozen=True)
class Note:
    position_ms: int
    tag: str = ''
    note: str = ''
    end_ms: int | None = None
    favorite: bool = False
    mistake: bool = False
    id: str = ''


@dataclass(frozen=True)
class Moment:
    item: Item
    note: Note

    @property
    def key(self):
        return self.note.id


@dataclass(frozen=True)
class Review:
    item: Item
    track: Track
    shift_ms: int
    notes: tuple[Note, ...]

    def markers(self, duration_ms):
        return tuple(replace(event, video_ms=event.video_ms + self.shift_ms)
                     for event in self.track.events if 0 <= event.video_ms + self.shift_ms <= duration_ms)

    def start_ms(self):
        if self.item.first_ms is not None:
            return self.item.first_ms
        if self.track.spans:
            return max(0, self.track.spans[0].video_ms + self.shift_ms)
        return 0


@dataclass(frozen=True)
class Pattern:
    tag: str
    games: int
    count: int
    recent: int
    previous: int

    @property
    def key(self):
        return self.tag


def _time(value, limit=MAX_MS):
    return type(value) is int and 0 <= value <= limit


def check_note(note, duration=MAX_MS):
    if (not _time(duration) or not _time(note.position_ms, duration)
            or note.end_ms is not None and (not _time(note.end_ms, duration) or note.end_ms <= note.position_ms)
            or type(note.favorite) is not bool or type(note.mistake) is not bool
            or not isinstance(note.tag, str) or len(note.tag) > 48 or not isinstance(note.note, str)
            or len(note.note) > 4000 or not isinstance(note.id, str)
            or note.id and not re.fullmatch('[0-9a-f]{32}', note.id)
            or re.search(r'[\x00-\x1f\u202a-\u202e\u2066-\u2069]', note.tag) or '\x00' in note.note):
        raise ValueError("Invalid annotation")
    tag, body = note.tag.strip(), note.note.strip()
    if (note.mistake and not tag) or not (tag or body or note.favorite or note.end_ms is not None):
        raise ValueError("Missing note or tag")
    return replace(note, tag=tag, note=body)


def decode_track(match, spans, events):
    if not all(isinstance(items, list) and len(items) <= 4096 for items in (spans, events)):
        raise ValueError("Invalid timeline")
    windows = []
    for values in spans:
        if not isinstance(values, list) or len(values) != 3 or not all(_time(x) for x in values):
            raise ValueError("Invalid clock span")
        s = Span(*values)
        if (s.game_ms > s.until_ms or s.position(s.until_ms) > MAX_MS or windows and
                (s.video_ms <= windows[-1].position(windows[-1].until_ms) or s.game_ms <= windows[-1].until_ms)):
            raise ValueError("Clock overlap")
        windows.append(s)
    markers = []
    i = 0
    for values in events:
        if (not isinstance(values, list) or len(values) != 3 or not _time(values[0]) or not _time(values[1])
                or not isinstance(values[2], str) or values[2] not in KINDS):
            raise ValueError("Invalid marker")
        marker = Marker(*values)
        while i < len(windows) and windows[i].until_ms < marker.game_ms:
            i += 1
        if (i == len(windows) or windows[i].position(marker.game_ms) != marker.video_ms
                or markers and markers[-1] >= marker):
            raise ValueError("Marker outside clock")
        markers.append(marker)
    return Track(match, tuple(windows), tuple(markers))


def _note(row):
    return Note(row['position_ms'], row['tag'], row['note'], row['end_ms'],
                bool(row['favorite']), bool(row['mistake']), row['id'])


def _put_note(db, key, note):
    db.execute("""INSERT INTO review_notes
                  (id,recording,game_id,position_ms,end_ms,tag,note,favorite,mistake)
                  VALUES(?,?,?,?,?,?,?,?,?)""",
               (note.id, *key, note.position_ms, note.end_ms, note.tag, note.note, note.favorite, note.mistake))


class ReviewLibrary(RecordingLibrary):
    @contextmanager
    def connection(self, *, create=False, write=False, exclusive=False):
        if not create and not self.db.is_file():
            raise FileNotFoundError("Recording index unavailable")
        if create:
            self.db.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as db, db:
            # Upgrade an older library without changing existing rows or rename plans.
            if db.execute("""SELECT count(*) FROM sqlite_master
                             WHERE (type='table' AND name IN ('recording_games', 'recording_automatic', 'recording_limits'))
                                OR (type='trigger' AND name='clear_new_recording_provenance')""").fetchone()[0] != 4:
                db.executescript(_SCHEMA)
            db.create_function('fold', 1, str.casefold, deterministic=True)
            db.create_function('words', 2, _words, deterministic=True)
            db.execute('BEGIN EXCLUSIVE' if exclusive else 'BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    def _removal(self, db, item):
        clip = item.clip
        row = db.execute(f"""SELECT r.*,{_NAME} AS name FROM recordings r
                             WHERE r.id=? AND r.folder=? AND {_FINAL}""",
                         (clip.id, str(self.folder))).fetchone()
        if (row is None or row['started'] != item.started or row['stamp'] != clip.stamp
                or not isinstance(row['name'], str) or re.search(r'[\x00-\x1f/\\\u202a-\u202e\u2066-\u2069]', row['name'])
                or str(self._path(row['name'])) != str(clip.path)
                or not self.folder.is_absolute() or '..' in self.folder.parts
                or str(self.folder).startswith(('//', '\\\\'))):
            raise ValueError("Recording changed")
        matches = tuple(Match(*m) for m in db.execute(
            "SELECT server,game_id,account FROM recording_matches WHERE recording=? ORDER BY rowid", (clip.id,)))
        # A finalized recording belongs to one profile. Notes are keyed only by game
        # within a recording, so mixed owners cannot be disambiguated or authorized.
        if item.match not in matches or len({(m.server, m.account) for m in matches}) != 1:
            raise ValueError("Recording link changed")

        # Pin edits on every linked game, including changes that leave note counts unchanged.
        # Only the digest crosses the confirmation dialog, never the notes themselves.
        snapshot = hashlib.sha256(repr((str(self.db), tuple(row), item.match, matches)).encode())
        for table in _DEPENDENTS:
            snapshot.update(table.encode())
            for entry in db.execute(f"SELECT * FROM {table} WHERE recording=? ORDER BY rowid", (clip.id,)):
                snapshot.update(repr(tuple(entry)).encode())

        # UNIQUE(folder, stamp) can still admit the same file under two spellings of a folder.
        shared = db.execute("SELECT 1 FROM recordings WHERE stamp=? AND id<>? LIMIT 1",
                            (clip.stamp, clip.id)).fetchone()
        can_trash = shared is None and _original_available(self.folder, clip) and QFile.supportsMoveToTrash()
        return Removal(item, matches, can_trash, snapshot.digest())

    def prepare_removal(self, item: Item) -> Removal:
        """Preview the entire recording, including links outside the current filter."""
        with self.connection() as db:
            return self._removal(db, item)

    def remove_recording(self, removal: Removal, *, trash=False, authorize=None, cancelled=None,
                         trash_action=None) -> tuple[Match, ...]:
        """Execute one confirmed plan once. Never retry the filesystem operation."""
        if type(trash) is not bool or not isinstance(removal, Removal):
            raise ValueError("Invalid removal")
        moved = False
        try:
            # In rollback journal mode an existing reader can block COMMIT.
            # Obtain the exclusive lock before any irreversible external effect.
            with self.connection(write=True, exclusive=trash) as db:
                if self._removal(db, removal.item) != removal or (trash and not removal.can_trash):
                    raise ValueError("Recording changed")
                if authorize is not None and not authorize(db):
                    raise ValueError("Recording no longer eligible")
                clip = removal.item.clip
                for table in (*_DEPENDENTS, 'recording_matches'):
                    db.execute(f"DELETE FROM {table} WHERE recording=?", (clip.id,))
                if db.execute("DELETE FROM recordings WHERE id=?", (clip.id,)).rowcount != 1:
                    raise ValueError("Recording changed")
                # Another recording of the same game still needs its result.
                db.executemany("""DELETE FROM recording_games WHERE server=? AND game_id=? AND account=?
                                  AND NOT EXISTS (SELECT 1 FROM recording_matches m WHERE m.game_id=recording_games.game_id
                                                  AND m.server=recording_games.server AND m.account=recording_games.account)""",
                               [(m.server, m.game_id, m.account) for m in removal.matches])
                # Stage every SQL change first. A failed move rolls back all of them.
                if trash:
                    if cancelled is not None and cancelled.is_set():
                        raise ValueError("Recording removal cancelled")
                    if trash_action is None:
                        _trash_original(self.folder, clip)
                    else:
                        trash_action(clip)
                    moved = True
        except Exception as exc:
            if moved:
                raise RemovalCommitError("Recording moved to trash, index not committed") from exc
            raise
        return removal.matches

    def add_local(self, path):
        """Index one explicitly selected existing video. Do not scan, move or claim OBS files."""
        if not self._in_scope(path) or self._path(path.name) != path:
            raise ValueError("Invalid local video")
        info = _stamp(path)
        stamp = _identity(info)
        with self.connection(create=True, write=True) as db:
            if _identity(_stamp(path)) != stamp:
                raise ValueError("Recording changed")
            row = db.execute("SELECT id,source,state FROM recordings WHERE folder=? AND stamp=?",
                             (str(self.folder), stamp)).fetchone()
            if row:
                linked = db.execute(f"""SELECT m.game_id FROM {_JOIN} WHERE {_SCOPE} AND r.id=?""",
                                    (str(self.folder), LOCAL.account, LOCAL.server, row['id'])).fetchone()
                if not linked or row['state'] != 'linked':
                    raise ValueError("Already linked to OBS")
                # Explicitly selecting the same local file after a rename can repair
                # its index entry. Neither the old nor the new path is written to.
                if row['source'] != path.name:
                    db.execute("UPDATE recordings SET source=? WHERE id=?", (path.name, row['id']))
                game_id = linked[0]
            else:
                game_id = secrets.randbelow(2**63 - 1) + 1
                cursor = db.execute("""INSERT INTO recordings(folder,source,started,stopped,stamp,state)
                                       VALUES(?,?,?,?,?,'linked')""",
                                    (str(self.folder), path.name, info.st_mtime, info.st_mtime, stamp))
                db.execute("INSERT INTO recording_matches VALUES(?,?,?,?)",
                           (cursor.lastrowid, LOCAL.server, game_id, LOCAL.account))
        return self.items(LOCAL, game_id=game_id)[0]

    @classmethod
    def last_local_folder(cls):
        """Recover manually added videos when the user has never set an OBS directory."""
        library = cls(Path())
        if not library.db.is_file():
            return None
        with library.connection() as db:
            row = db.execute(f"""SELECT r.folder FROM recording_matches m JOIN recordings r ON m.recording=r.id
                             WHERE {_FINAL} AND m.account=? AND m.server=? ORDER BY m.recording DESC LIMIT 1""",
                             (LOCAL.account, LOCAL.server)).fetchone()
        if row:
            folder = Path(row['folder'])
            if folder.is_absolute() and '..' not in folder.parts and not str(folder).startswith(('//', '\\\\')):
                return folder
        return None

    def profiles(self):
        if not self.db.is_file():
            return ()
        with self.connection() as db:
            return tuple(Profile(*row) for row in db.execute(
                f"""SELECT m.account,m.server FROM {_JOIN} WHERE {_FINAL} AND r.folder=?
                    GROUP BY m.account,m.server ORDER BY MAX(r.started) DESC""", (str(self.folder),)))

    def games(self, profile, mode='all', chosen=ANY_GAME):
        """The champions, modes and results among the entries that items() or moments() list."""
        if not self.db.is_file():
            return Games()
        total = "1" if mode == 'all' else (
            f"(SELECT COUNT(*) FROM review_notes n WHERE {_NOTE_SCOPE} AND {_NOTE_KIND[mode]})")
        with self.connection() as db:
            rows = db.execute(f"SELECT {_RESULT} AS result,{_NAME} AS name,{total} AS entries FROM {_JOIN}{_GAMES} WHERE {_SCOPE}",
                              (str(self.folder), profile.account, profile.server)).fetchall()
        entries = [(read_game(row['result'], row['name']), row['entries']) for row in rows if row['entries']]

        def counted(part, everything):
            others, counts = replace(chosen, **{part: everything}), Counter()
            for game, count in entries:
                if others.accepts(game):
                    counts[getattr(game, part)] += count
            return counts

        def ranked(names):
            return tuple(sorted(names.items(), key=lambda entry: (-entry[1], entry[0].casefold())))

        outcomes = counted('won', None)
        return Games(ranked(counted('champion', '')), ranked(counted('mode', '')), outcomes[True], outcomes[False],
                     sum(count for game, count in entries if game), sum(count for game, count in entries if not game))

    def without_result(self, profile):
        """Matches whose champion and result neither the index nor the file name tells, newest first."""
        with self.connection() as db:
            rows = db.execute(f"""SELECT m.game_id,{_RESULT} AS result,{_NAME} AS name FROM {_JOIN}{_GAMES}
                                 WHERE {_SCOPE} ORDER BY r.started DESC,r.id DESC""",
                              (str(self.folder), profile.account, profile.server)).fetchall()
        return tuple(dict.fromkeys(Match(profile.server, row['game_id'], profile.account) for row in rows
                                   if read_game(row['result'], row['name']) is None))

    def save_result(self, match, result):
        key = match.server, match.game_id, match.account
        with self.connection(write=True) as db:
            # The recording may have been deleted during the lookup.
            db.execute("""INSERT OR REPLACE INTO recording_games SELECT ?,?,?,? WHERE EXISTS(
                              SELECT 1 FROM recording_matches WHERE server=? AND game_id=? AND account=?)""",
                       (*key, json.dumps(result, ensure_ascii=False), *key))

    def items(self, profile, search='', mode='all', tag='', game_id=None, offset=0, games=ANY_GAME):
        """A page of metadata. The actual file is checked only when selected."""
        if mode not in ('all', 'clips', 'favorites', 'mistakes') or type(offset) is not int or offset < 0:
            raise ValueError("Invalid filter")
        if not self.db.is_file():
            return ()
        params = [str(self.folder), profile.account, profile.server]
        where = _SCOPE
        join = _JOIN
        if game_id is not None:
            # A match-detail click should visit only this game via by_game, even for old recordings.
            join = "recording_matches m CROSS JOIN recordings r ON m.recording=r.id"
            where += " AND m.game_id=?"
            params.append(game_id)
        conditions = '' if mode == 'all' else ' AND ' + _NOTE_KIND[mode]
        terms = []
        if tag:
            conditions += " AND fold(n.tag)=?"
            terms.append(tag.casefold())
        if search.strip():
            conditions += " AND (instr(fold(n.tag),?) OR instr(fold(n.note),?))"
            needle = search.strip().casefold()
            terms.extend((needle, needle))
        first = "NULL"
        if conditions:
            clause = f"FROM review_notes n WHERE {_NOTE_SCOPE}{conditions}"
            first = f"(SELECT MIN(n.position_ms) {clause})"
            if mode == 'all' and not tag:
                where += f" AND (instr(words({_RESULT},{_NAME}),?) OR instr(CAST(m.game_id AS TEXT),?) OR EXISTS(SELECT 1 {clause}))"
                params.extend((needle, needle))
            else:
                where += f" AND EXISTS(SELECT 1 {clause})"
            params.extend(terms)
        if games != ANY_GAME:
            where += f" AND chosen({_RESULT},{_NAME})"
        query = f"""SELECT r.id,r.stamp,r.started,{_NAME} AS name,m.game_id,{_RESULT} AS result,
                      (SELECT COUNT(*) FROM review_notes n WHERE {_NOTE_SCOPE}) AS notes,
                      (SELECT COUNT(*) FROM review_notes n WHERE {_NOTE_SCOPE} AND n.end_ms IS NOT NULL) AS clips,
                      (SELECT COUNT(*) FROM review_notes n WHERE {_NOTE_SCOPE} AND n.favorite=1) AS favorites,
                      {first} AS first_ms
                    FROM {join}{_GAMES} WHERE {where} ORDER BY r.started DESC,r.id DESC,m.game_id LIMIT ? OFFSET ?"""
        with self.connection() as db:
            db.create_function('chosen', 2, lambda *source: games.accepts(read_game(*source)), deterministic=True)
            rows = db.execute(query, (*terms, *params, PAGE_SIZE + 1, offset)).fetchall()
        return tuple(Item(Match(profile.server, r['game_id'], profile.account),
                          Clip(r['id'], self._path(r['name']), r['stamp']), r['started'],
                          r['notes'], r['clips'], r['favorites'], r['first_ms'],
                          read_game(r['result'], r['name'])) for r in rows)

    def moments(self, profile, mode, search='', tag='', offset=0, games=ANY_GAME):
        """One row per saved range, favorite or mistake, even in a multi-match file."""
        condition = _NOTE_KIND[mode]
        if not self.db.is_file():
            return ()
        params = [str(self.folder), profile.account, profile.server]
        if tag:
            condition += " AND fold(n.tag)=?"
            params.append(tag.casefold())
        if search.strip():
            condition += f" AND (instr(fold(n.tag),?) OR instr(fold(n.note),?) OR instr(words({_RESULT},{_NAME}),?))"
            params.extend([search.strip().casefold()] * 3)
        if games != ANY_GAME:
            condition += f" AND chosen({_RESULT},{_NAME})"
        query = f"""SELECT n.*,r.stamp,r.started,{_NAME} AS name,{_RESULT} AS result
                    FROM {_JOIN} CROSS JOIN review_notes n ON {_NOTE_SCOPE}{_GAMES}
                    WHERE {_SCOPE} AND {condition}
                    ORDER BY r.started DESC,r.id DESC,n.position_ms,n.id LIMIT ? OFFSET ?"""
        with self.connection() as db:
            db.create_function('chosen', 2, lambda *source: games.accepts(read_game(*source)), deterministic=True)
            rows = db.execute(query, (*params, PAGE_SIZE + 1, offset)).fetchall()
        return tuple(Moment(Item(Match(profile.server, r['game_id'], profile.account),
                                 Clip(r['recording'], self._path(r['name']), r['stamp']), r['started'],
                                 0, 0, 0, r['position_ms'], read_game(r['result'], r['name'])),
                            _note(r)) for r in rows)

    def _verify(self, db, item):
        row = db.execute(f"""SELECT {_NAME} AS name,r.stamp FROM {_JOIN}
                             WHERE {_SCOPE} AND r.id=? AND m.game_id=?""",
                         (str(self.folder), item.match.account, item.match.server, *item.key)).fetchone()
        if (row is None or row['stamp'] != item.clip.stamp or self._path(row['name']) != item.clip.path
                or not valid_folder(self.folder) or _identity(_stamp(item.clip.path)) != item.clip.stamp):
            raise ValueError("Recording changed")

    def review(self, item):
        with self.connection() as db:
            self._verify(db, item)
            row = db.execute("SELECT * FROM recording_tracks WHERE recording=? AND game_id=?", item.key).fetchone()
            track = (decode_track(item.match, json.loads(row['spans']), json.loads(row['markers']))
                     if row else Track(item.match, (), ()))
            shift = db.execute("SELECT shift_ms FROM review_offsets WHERE recording=? AND game_id=?", item.key).fetchone()
            notes = tuple(_note(r) for r in db.execute(
                "SELECT * FROM review_notes WHERE recording=? AND game_id=? ORDER BY position_ms,id", item.key))
            return Review(item, track, shift[0] if shift else 0, notes)

    def adjust(self, item, shift_ms):
        if type(shift_ms) is not int or abs(shift_ms) > SHIFT_LIMIT:
            raise ValueError("Invalid offset")
        with self.connection(write=True) as db:
            self._verify(db, item)
            db.execute("""INSERT INTO review_offsets VALUES(?,?,?)
                          ON CONFLICT(recording,game_id) DO UPDATE SET shift_ms=excluded.shift_ms""",
                       (*item.key, shift_ms))

    def change(self, item, previous, updated, duration=MAX_MS):
        """Optimistic concurrency prevents a stale editor discarding someone else's note."""
        if updated is None and previous is None:
            raise ValueError("No edit")
        if updated is not None:
            updated = check_note(updated, duration)
            if updated.id != (previous.id if previous else ''):
                raise ValueError("Invalid edit")
        with self.connection(write=True) as db:
            self._verify(db, item)
            if previous is not None:
                row = db.execute("SELECT * FROM review_notes WHERE id=? AND recording=? AND game_id=?",
                                 (previous.id, *item.key)).fetchone()
                if row is None or _note(row) != previous:
                    raise ValueError("Stale edit")
                db.execute("DELETE FROM review_notes WHERE id=?", (previous.id,))
            if updated is not None:
                saved = replace(updated, id=updated.id or uuid4().hex)
                _put_note(db, item.key, saved)
                return saved
        return None

    def patterns(self, profile):
        """Compare the last ten annotated games with the previous ten for explicit mistake tags."""
        if not self.db.is_file():
            return (), 0
        with self.connection() as db:
            # Count each game once even if it has multiple recordings and repeated notes.
            # A continuous OBS file gives several games the same start time.
            # Their links are inserted in timeline order, independent of game ID.
            rows = db.execute(f"""SELECT m.game_id,MAX(r.started) AS latest,MAX(m.rowid) AS sequence,
                n.mistake,n.tag,COUNT(*) AS total
                FROM review_notes n JOIN recordings r ON r.id=n.recording
                JOIN recording_matches m ON m.recording=n.recording AND m.game_id=n.game_id
                WHERE {_SCOPE} GROUP BY m.game_id,n.mistake,fold(n.tag)""",
                              (str(self.folder), profile.account, profile.server)).fetchall()
        dates = {}
        for r in rows:
            game = r['game_id']
            dates[game] = max(dates.get(game, ()), (r['latest'], r['sequence']))
        order = {game: i for i, game in enumerate(sorted(dates, key=dates.get, reverse=True))}
        tags = {}
        for r in rows:
            if r['mistake']:
                pos = order[r['game_id']]
                tag = r['tag']
                values = tags.setdefault(tag.casefold(), [tag, 0, 0, 0, 0])
                values[1] += 1
                values[2] += r['total']
                values[3] += int(pos < 10)
                values[4] += int(10 <= pos < 20)
        ranked = sorted((Pattern(*v) for v in tags.values()), key=lambda p: (-p.games, -p.count, p.tag.casefold()))
        return tuple(ranked), len(order)
