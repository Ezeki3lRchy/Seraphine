"""Detect an interrupted primary app session without reading logs or collecting a dump."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile


MARKER = 'running-session.json'
_FORMAT = '%Y-%m-%d %H:%M:%S UTC'


@dataclass(frozen=True)
class Session:
    version: str
    platform: str
    started: str


def _previous(path, current):
    # Never show arbitrary text from a file. In particular, ignore a marker left
    # by a different version during an upgrade, or copied from another system.
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open('rb') as stream:
            raw = stream.read(513)
        if len(raw) > 512:
            return None
        data = json.loads(raw.decode('utf-8'))
        started = datetime.strptime(data['started'], _FORMAT)
        previous = Session(current.version, current.platform, started.strftime(_FORMAT))
        if data == asdict(previous):
            return previous
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return None


def _write(path, session):
    # Never follow a link while writing. Replacing a private temporary file in
    # the same directory also keeps a partial write out of the next startup.
    tmp = None
    try:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            return False
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.session-', delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(json.dumps(asdict(session)).encode('utf-8'))
        tmp.replace(path)
        return True
    except OSError:
        if tmp is not None:
            _discard(tmp)
        return False


def _discard(path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        # The config directory can disappear or become read-only while running.
        pass


@contextmanager
def watch_session(folder, version):
    """Called only by the lock owner. A clean exit, including a restart, removes the marker."""
    path = Path(folder) / MARKER
    system = {'win32': 'Windows', 'darwin': 'macOS'}.get(sys.platform, sys.platform)
    current = Session(version, system, datetime.now(timezone.utc).strftime(_FORMAT))
    previous = _previous(path, current)
    # Replace the old summary before notifying. A read-only directory must not
    # prevent startup or present the same notice again and again.
    if not _write(path, current):
        yield None
        return

    clean = False
    try:
        yield previous
        clean = True
    except SystemExit as exc:
        clean = exc.code in (None, 0)
        raise
    finally:
        if clean and _previous(path, current) == current:
            _discard(path)
