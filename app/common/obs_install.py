"""Find local OBS Studio installations on Windows."""
import os
from pathlib import Path
import re

from app.common import platform


_STEAM_OBS = Path("steamapps", "common", "OBS Studio")
_OBS_PROGRAMS = (Path("bin", "64bit", "obs64.exe"), Path("bin", "32bit", "obs32.exe"))
_OBS_NAMES = {program.name for program in _OBS_PROGRAMS}
_VDF_LIMIT = 4 * 1024 * 1024
_VDF_TOKEN = re.compile(r'//[^\r\n]*|"(?:[^"\\\r\n]|\\[^\r\n])*"|[{}]|\S')


def _local_path(value):
    if not isinstance(value, (str, os.PathLike)):
        return None
    raw = os.fspath(value)
    if (not isinstance(raw, str) or raw.replace("\\", "/").startswith("//")
            or any(c in raw for c in '\0\r\n"<>|?*')):
        return None
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts or any(":" in part for part in path.parts[1:]):
        return None
    return path if platform.is_local_drive(path) else None


def _existing_local_path(path):
    try:
        return _local_path(path.resolve(strict=True))
    except (OSError, RuntimeError, ValueError):
        return None


def resolve_windows_obs(path) -> Path | None:
    """Return the local program itself so its working directory contains OBS's data."""
    candidate = _local_path(path)
    if candidate is None or candidate.name.casefold() not in _OBS_NAMES:
        return None
    actual = _existing_local_path(candidate)
    if actual is None or actual.name.casefold() not in _OBS_NAMES:
        return None
    try:
        return actual if actual.is_file() else None
    except OSError:
        return None


def is_steam_install(exe: Path) -> bool:
    """Whether the program path uses Steam's OBS installation layout."""
    parts = tuple(part.casefold() for part in exe.parts)
    for program in _OBS_PROGRAMS:
        suffix = tuple(part.casefold() for part in (_STEAM_OBS / program).parts)
        if parts[-len(suffix):] == suffix:
            return True
    return False


def _parse_library_paths(text):
    """Read the paths from Steam's numbered slots in current and older VDF files."""
    tokens = (token[0] for token in _VDF_TOKEN.finditer(text) if not token[0].startswith("//"))
    if next(tokens, "").casefold() != '"libraryfolders"' or next(tokens, "") != "{":
        return ()
    sections, paths = ["libraryfolders"], []
    key = None
    for token in tokens:
        if token == "}":
            if key is not None:
                return ()
            sections.pop()
            if not sections:
                return tuple(paths) if next(tokens, None) is None else ()
        elif key is None:
            if not token.startswith('"') or len(token) < 2:
                return ()
            key = token[1:-1]
        elif token == "{":
            sections.append(key)
            key = None
        elif token.startswith('"') and len(token) >= 2:
            if ((len(sections) == 2 and sections[-1].isdecimal() and key.casefold() == "path")
                    or (len(sections) == 1 and key.isdecimal())):
                paths.append(token[1:-1].replace("\\\\", "\\"))
            key = None
        else:
            return ()
    return ()


def _library_paths(source):
    actual = _existing_local_path(source)
    if actual is None:
        return ()
    try:
        if not actual.is_file():
            return ()
        with actual.open("rb") as data:
            raw = data.read(_VDF_LIMIT + 1)
        if len(raw) <= _VDF_LIMIT:
            return _parse_library_paths(raw.decode("utf-8-sig"))
    except (OSError, UnicodeError):
        pass
    return ()


def _steam_roots(program_files):
    try:
        entry = platform.hkcu_get_value(r"Software\Valve\Steam", "SteamPath")
    except OSError:
        entry = None
    roots = (_local_path(entry[0]) if entry else None, *(folder / "Steam" for folder in program_files))
    seen = set()
    for root in roots:
        if root is None or root in seen:
            continue
        seen.add(root)
        yield root
        for location in ("steamapps", "config"):
            for value in _library_paths(root / location / "libraryfolders.vdf"):
                library = _local_path(value)
                if library is not None and library not in seen:
                    seen.add(library)
                    yield library


def _find_obs(roots):
    for root in roots:
        for program in _OBS_PROGRAMS:
            executable = root / program
            if resolve_windows_obs(executable) is not None:
                return executable
    return None


def find_windows_obs() -> Path | None:
    """Look for Steam OBS first, then registered and default standalone installs."""
    if not platform.IS_WINDOWS:
        return None
    program_files = tuple(dict.fromkeys(path for name in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")
                                       if (path := _local_path(os.getenv(name))) is not None))
    steam = _find_obs(root / _STEAM_OBS for root in _steam_roots(program_files))
    if steam is not None:
        return steam
    try:
        registered = _local_path(platform.obs_install_root())
    except OSError:
        registered = None
    defaults = tuple(folder / "obs-studio" for folder in program_files)
    return _find_obs(((registered,) if registered else ()) + defaults)
