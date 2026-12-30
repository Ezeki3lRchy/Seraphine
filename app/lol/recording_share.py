"""Prepare the exact file chosen for sharing, without mutating the recording or its index."""
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from .recording_library import VIDEO_SUFFIXES, _identity, _move_exclusive, _stamp, valid_folder
from .recording_review import Item, Note, ReviewLibrary, check_note


class ExportError(RuntimeError):
    pass


@dataclass(frozen=True)
class Video:
    path: Path
    stamp: str

    def verify(self):
        if self.path.suffix.lower() not in VIDEO_SUFFIXES or not valid_folder(self.path.parent):
            raise ValueError("Invalid video path")
        info = _stamp(self.path)
        if self.stamp != _identity(info):
            raise ValueError("Video changed")
        return info.st_size

    @contextmanager
    def open(self):
        self.verify()
        with self.path.open('rb') as stream:
            self._check_open_file(stream)
            yield stream

    def _check_open_file(self, stream):
        info = os.fstat(stream.fileno())
        if info.st_nlink != 1 or _identity(info) != self.stamp:
            raise ValueError("Video changed during transfer")

    def read_block(self, stream, size):
        # A video editor can rewrite an already-open file. Discard a changed
        # block before returning its bytes to either network transport.
        data = stream.read(size)
        self._check_open_file(stream)
        return data


def ffmpeg_path():
    # A bundled GUI often lacks Homebrew's path. Never search the working directory.
    dirs = [p for p in os.get_exec_path() if os.path.isabs(p) and Path(p) != Path.cwd()]
    if sys.platform == 'darwin':
        dirs += ['/opt/homebrew/bin', '/usr/local/bin']
    name = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
    return next((found for d in dirs if (found := shutil.which(str(Path(d) / name)))), None)


@dataclass(frozen=True)
class Selection:
    item: Item
    duration: int
    note: Note | None

    def _source(self):
        clip = self.item.clip
        current = ReviewLibrary(clip.path.parent).review(self.item)
        if self.note is not None:
            check_note(self.note, self.duration)
            if not self.note.id or self.note.end_ms is None or self.note not in current.notes:
                raise ValueError("Clip changed")
        return Video(clip.path, clip.stamp)

    def ready(self, exported=None):
        source = self._source()
        if self.note is None:
            return source
        if not exported or exported.path == source.path or exported.path.suffix.lower() != '.mp4':
            raise ValueError("Export this clip first")
        exported.verify()
        return exported

    def export(self, target, mute, cancelled):
        """Seek on the verified descriptor, re-encode across key frames, then publish exclusively."""
        if not self.note or target.suffix.lower() != '.mp4' or not valid_folder(target.parent):
            raise ValueError("Invalid clip or destination")
        if os.path.lexists(target):
            raise FileExistsError("Destination exists")
        encoder = ffmpeg_path()
        if not encoder:
            raise ExportError("FFmpeg unavailable")
        source = self._source()
        start = self.note.position_ms
        length = self.note.end_ms - start
        with tempfile.TemporaryDirectory(prefix='.seraphine-', dir=target.parent) as folder:
            staged = Path(folder) / 'clip.mp4'
            args = [encoder, '-hide_banner', '-loglevel', 'error', '-nostdin', '-n', '-xerror',
                    '-ss', f'{start / 1000:.3f}', '-protocol_whitelist', 'fd', '-i', 'fd:',
                    '-t', f'{length / 1000:.3f}', '-abort_on', 'empty_output', '-map', '0:v:0',
                    '-map_metadata', '-1', '-map_chapters', '-1', '-c:v', 'libx264', '-preset', 'veryfast',
                    '-crf', '20', '-pix_fmt', 'yuv420p', '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2']
            args += ['-an'] if mute else ['-map', '0:a:0?', '-c:a', 'aac']
            args += ['-movflags', '+faststart', str(staged)]
            if cancelled.is_set():
                raise InterruptedError
            with source.open() as stream, subprocess.Popen(
                    args, stdin=stream, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
                while process.poll() is None:
                    if cancelled.wait(.1):
                        process.kill()
                        raise InterruptedError
                if process.returncode:
                    raise ExportError("Encoding failed")
            self._source()
            stamp = _identity(_stamp(staged))
            if cancelled.is_set():
                raise InterruptedError
            _move_exclusive(staged, target)
            video = Video(target, stamp)
            video.verify()
            return video
