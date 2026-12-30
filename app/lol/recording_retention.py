"""Opt-in storage limits for recordings with verified automatic OBS provenance."""
from dataclasses import dataclass, replace
import os
from pathlib import Path
import re
import stat
import tempfile
from threading import Event

from app.common.logger import logger
from . import recording_review
from .recording_library import Clip, _identity, _move_exclusive, _stamp, valid_folder
from .recording_match import Match
from .recording_review import Item, LOCAL, Profile, RemovalCommitError, ReviewLibrary, TrashError


GIB = 1 << 30
MAX_GIB = 16 * 1024
DEFAULT_GIB = 50
_FINAL = ('linked', 'saved')
RECOVERY_PREFIX = 'Seraphine-Recovery-'


@dataclass(frozen=True)
class CleanupRequest:
    folder: Path
    match: Match
    stamp: str
    cancelled: Event


@dataclass(frozen=True)
class _Policy:
    directory: tuple[str, str]
    limit: int


@dataclass(frozen=True)
class Candidate:
    item: Item
    size: int


@dataclass(frozen=True)
class Preview:
    profile: Profile
    directory: tuple[str, str]
    limit: int
    total: int
    count: int
    eligible: int
    candidates: tuple[Candidate, ...]

    @property
    def projected(self):
        return self.total - sum(candidate.size for candidate in self.candidates)


@dataclass(frozen=True)
class CleanupReport:
    removed: tuple[Match, ...]
    bytes_moved: int
    over_limit: bool = False
    problem: str = ''


def _check_limit(limit):
    if type(limit) is not int or not 0 < limit <= MAX_GIB * GIB:
        raise ValueError("Invalid storage limit")


class _RecoveryNeeded(RuntimeError):
    """A staging folder needs inspection before more files can move."""


def _directory_identity(path):
    if not valid_folder(path):
        raise ValueError("Recording folder changed")
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or not info.st_ino
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("Unsafe recording folder")
    return str(info.st_dev), str(info.st_ino)


class RetentionLibrary(ReviewLibrary):
    def _directory(self):
        return _directory_identity(self.folder)

    def _check_recovery(self):
        """Never clear an interrupted staging directory on the user's behalf."""
        with os.scandir(self.folder) as entries:
            for entry in entries:
                if not entry.name.casefold().startswith(RECOVERY_PREFIX.casefold()):
                    continue
                try:
                    _directory_identity(Path(entry.path))
                    with os.scandir(entry.path) as files:
                        nonempty = next(files, None) is not None
                except (OSError, ValueError, RuntimeError) as exc:
                    raise _RecoveryNeeded("Check recording recovery folder") from exc
                if nonempty:
                    raise _RecoveryNeeded("Interrupted recording cleanup")

    def _trash_staged(self, clip, directory, cancelled):
        """Pin the source by an exclusive rename before handing a path to the OS."""
        if cancelled.is_set() or self._directory() != directory:
            raise ValueError("Recording cleanup invalidated")
        self._check_recovery()
        recovery = Path(tempfile.mkdtemp(prefix=f'{RECOVERY_PREFIX}{clip.id}-', dir=self.folder))
        staged = replace(clip, path=recovery / clip.path.name)
        staging_id = None
        moved = False

        def verify_stage():
            if self._directory() != directory or _directory_identity(recovery) != staging_id:
                raise ValueError("Recording recovery folder changed")

        def allowed_to_trash():
            verify_stage()
            try:
                clip.path.lstat()
            except FileNotFoundError:
                return not cancelled.is_set()
            return False

        try:
            staging_id = _directory_identity(recovery)
            verify_stage()
            if (staging_id[0] != directory[0] or cancelled.is_set()
                    or not recording_review._original_available(self.folder, clip)):
                raise ValueError("Recording cleanup invalidated")
            _move_exclusive(clip.path, staged.path)
            moved = True
            if not allowed_to_trash() or not recording_review._original_available(recovery, staged):
                raise ValueError("Recording changed during staging")
            # Check the staged file and cancellation again at the OS handoff.
            recording_review._trash_original(recovery, staged, allowed=allowed_to_trash)
        except Exception:
            if moved:
                try:
                    verify_stage()
                    _move_exclusive(staged.path, clip.path)
                except (OSError, ValueError, RuntimeError) as exc:
                    # The source name could have been reused. The exclusive
                    # restore leaves both files intact and stops further moves.
                    raise _RecoveryNeeded("Check recording recovery folder and system trash") from exc
            raise
        finally:
            if staging_id is not None:
                try:
                    verify_stage()
                    recovery.rmdir()  # only our verified directory, only when empty
                except (OSError, ValueError, RuntimeError):
                    pass

    def _key(self, profile):
        if not isinstance(profile, Profile) or profile == LOCAL or not profile.account:
            raise ValueError("Connect the recording profile")
        return str(self.folder), profile.account, profile.server

    def _policy(self, db, profile):
        row = db.execute("""SELECT device, inode, limit_bytes FROM recording_limits
                             WHERE folder=? AND account=? AND server=?""", self._key(profile)).fetchone()
        return _Policy((row['device'], row['inode']), row['limit_bytes']) if row else None

    def limit(self, profile):
        if not self.db.is_file():
            return 0
        with self.connection() as db:
            policy = self._policy(db, profile)
            return policy.limit if policy and policy.directory == self._directory() else 0

    def configure(self, profile, limit, preview=None, *, cancelled=None):
        """Apply a setting only. Cleanup requires a later verified automatic stop."""
        def active():
            if cancelled is not None and cancelled.is_set():
                raise InterruptedError("Storage settings invalidated")

        active()
        key = self._key(profile)
        if type(limit) is not int or limit < 0:
            raise ValueError("Invalid storage limit")
        if limit:
            _check_limit(limit)
            directory = self._directory()
            if (not isinstance(preview, Preview) or preview.directory != directory
                    or preview.profile != profile or preview.limit != limit):
                raise ValueError("Preview the storage limit again")
            if not recording_review.QFile.supportsMoveToTrash():
                raise TrashError("System trash is unavailable")
            with self.connection(create=True, write=True) as db:
                active()
                if self._directory() != directory or self._plan(db, profile, directory, limit) != preview:
                    raise ValueError("Preview the storage limit again")
                active()
                db.execute("""INSERT INTO recording_limits VALUES(?,?,?,?,?,?)
                              ON CONFLICT(folder, account, server) DO UPDATE SET
                              device=excluded.device, inode=excluded.inode, limit_bytes=excluded.limit_bytes""",
                           (*key, *directory, limit))
                active()
        elif self.db.is_file():
            with self.connection(write=True) as db:
                active()
                db.execute("DELETE FROM recording_limits WHERE folder=? AND account=? AND server=?", key)
                active()

    def preview(self, profile, limit):
        _check_limit(limit)
        self._key(profile)
        directory = self._directory()
        if not self.db.is_file():
            return Preview(profile, directory, limit, 0, 0, 0, ())
        with self.connection() as db:
            plan = self._plan(db, profile, directory, limit)
            if self._directory() != directory:
                raise ValueError("Recording folder changed")
            return plan

    def _plan(self, db, profile, directory, limit, request=None):
        folder, account, server = self._key(profile)
        rows = db.execute("""
            SELECT r.id, r.started, r.stopped, r.stamp, r.state,
                   CASE WHEN r.state='saved' THEN r.target ELSE r.source END AS name,
                   (SELECT min(x.game_id) FROM recording_matches x
                     WHERE x.recording=r.id AND x.account=? AND x.server=?) AS game_id,
                   a.stamp IS NOT NULL AS automatic,
                   (SELECT count(*) FROM recording_matches x WHERE x.recording=r.id) AS links,
                   EXISTS (SELECT 1 FROM review_notes n WHERE n.recording=r.id)
                     OR EXISTS (SELECT 1 FROM review_offsets o WHERE o.recording=r.id) AS edited,
                   EXISTS (SELECT 1 FROM recordings x WHERE x.stamp=r.stamp AND x.id<>r.id) AS shared
            FROM recordings r
            LEFT JOIN recording_automatic a ON a.recording=r.id AND a.stamp=r.stamp
            WHERE r.folder=?
            ORDER BY r.stopped DESC, r.id DESC
        """, (account, server, folder))

        total = count = 0
        eligible = []
        newest = None
        verified = request is None
        for row in rows:
            name = row['name']
            if not isinstance(name, str) or re.search(r'[\x00-\x1f/\\\u202a-\u202e\u2066-\u2069]', name):
                continue
            try:
                path = self._path(name)
                info = _stamp(path)
            except (ValueError, FileNotFoundError):
                continue
            stamp = row['stamp']
            if not info.st_ino or _identity(info) != stamp:
                continue
            total += info.st_size
            count += 1

            if not row['automatic'] or row['game_id'] is None:
                continue
            match = Match(profile.server, row['game_id'], profile.account)
            protected = request is not None and (request.stamp == stamp or request.match == match)
            if protected and request.stamp == stamp and request.match == match:
                verified = (row['links'] == 1 and not row['shared'] and row['state'] in (*_FINAL, 'waiting'))
            if newest is None and row['state'] in (*_FINAL, 'waiting'):
                newest = row['id']
            if (not protected and row['id'] != newest and row['state'] in _FINAL
                    and row['links'] == 1 and not row['edited'] and not row['shared']):
                clip = Clip(row['id'], path, stamp)
                eligible.append(Candidate(Item(match, clip, row['started'], 0, 0, 0), info.st_size))
        if not verified:
            raise ValueError("Automatic recording changed")

        to_move = []
        remaining = total
        for candidate in reversed(eligible):
            if remaining <= limit:
                break
            to_move.append(candidate)
            remaining -= candidate.size
        return Preview(profile, directory, limit, total, count, len(eligible), tuple(to_move))

    def cleanup(self, request):
        """Move oldest eligible files to system trash, rechecking consent and evidence per file."""
        if request.folder != self.folder or request.cancelled.is_set() or not self.db.is_file():
            return CleanupReport((), 0)
        profile = Profile(request.match.account, request.match.server)
        moved = []
        size = 0
        try:
            with self.connection() as db:
                policy = self._policy(db, profile)
            if policy is None or policy.directory != self._directory():
                return CleanupReport((), 0)
            _check_limit(policy.limit)
            while not request.cancelled.is_set():
                with self.connection() as db:
                    if self._policy(db, profile) != policy or self._directory() != policy.directory:
                        break
                    self._check_recovery()
                    plan = self._plan(db, profile, policy.directory, policy.limit, request)
                if not plan.candidates:
                    return CleanupReport(tuple(moved), size, plan.total > policy.limit)
                candidate = plan.candidates[0]
                removal = self.prepare_removal(candidate.item)
                if not removal.can_trash:
                    raise TrashError("System trash is unavailable")

                def still_first(db):
                    if (request.cancelled.is_set() or self._directory() != policy.directory
                            or self._policy(db, profile) != policy):
                        return False
                    updated = self._plan(db, profile, policy.directory, policy.limit, request)
                    return bool(updated.candidates and updated.candidates[0] == candidate)

                try:
                    matches = self.remove_recording(
                        removal, trash=True, authorize=still_first, cancelled=request.cancelled,
                        trash_action=lambda clip: self._trash_staged(clip, policy.directory, request.cancelled))
                except RemovalCommitError:
                    moved.extend(removal.matches)
                    size += candidate.size
                    raise
                moved.extend(matches)
                size += candidate.size
        except Exception as exc:
            logger.warning(f"recording cleanup: {type(exc).__name__}", "OBS")
            problem = ('recovery' if isinstance(exc, _RecoveryNeeded)
                       else 'index' if isinstance(exc, RemovalCommitError)
                       else 'trash' if isinstance(exc, TrashError)
                       else 'changed' if isinstance(exc, (ValueError, InterruptedError)) else 'error')
            return CleanupReport(tuple(moved), size, problem='' if problem == 'changed' and request.cancelled.is_set() else problem)
        return CleanupReport(tuple(moved), size)
