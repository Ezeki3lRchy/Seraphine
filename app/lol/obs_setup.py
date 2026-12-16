"""Opt-in configuration for the standard OBS 5.x WebSocket plug-in, off the UI thread."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import NamedTemporaryFile

import psutil


class SetupError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Connection:
    port: int
    password: str = field(repr=False)
    changed: bool = False


def _config_path():
    if sys.platform == 'win32':
        root = Path(os.environ.get('APPDATA', ''))
    elif sys.platform == 'darwin':
        root = Path.home() / 'Library' / 'Application Support'
    else:
        raise SetupError('missing')
    if not root.is_absolute() or '..' in root.parts or str(root).startswith(('\\\\', '//')):
        raise SetupError('missing')
    return root / 'obs-studio' / 'plugin_config' / 'obs-websocket' / 'config.json'


def _snapshot(path):
    # Do not follow redirected plug-in directories, linked files or special files.
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or path.resolve(strict=True) != path):
        raise SetupError('invalid')
    with path.open('rb') as source:
        if not os.path.samestat(info, os.fstat(source.fileno())):
            raise SetupError('invalid')
        raw = source.read(65537)
        if len(raw) != info.st_size:
            raise SetupError('invalid')
        return (info.st_dev, info.st_ino, info.st_mtime_ns), raw


def _unique_fields(pairs):
    config = dict(pairs)
    if len(config) != len(pairs):
        raise SetupError('invalid')
    return config


def _reject_constant(_):
    # Python accepts NaN and infinity by default. OBS expects valid JSON.
    raise SetupError('invalid')


def _load():
    try:
        path = _config_path()
        info, raw = _snapshot(path)
        config = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_fields, parse_constant=_reject_constant)
    except FileNotFoundError:
        raise SetupError('missing') from None
    except (ValueError, OSError, RuntimeError):
        raise SetupError('invalid') from None

    # Require an initialized plug-in config. Never invent defaults for another schema.
    if (not isinstance(config, dict) or config.get('first_load') is not False
            or type(config.get('server_enabled')) is not bool or type(config.get('auth_required')) is not bool
            or type(config.get('server_port')) is not int or not 1 <= config['server_port'] <= 65535
            or not isinstance(config.get('server_password'), str)):
        raise SetupError('invalid')
    password = config['server_password'] if config['auth_required'] else ''
    if '\x00' in password or re.search(r'[\ud800-\udfff]', password):
        raise SetupError('invalid')
    if config['auth_required'] and not password.strip():
        raise SetupError('unsafe')
    return path, info, raw, config, Connection(config['server_port'], password)


def read_connection():
    """Read only. Respect a server disabled by the user after pairing."""
    _, _, _, config, connection = _load()
    if not config['server_enabled']:
        raise SetupError('disabled')
    return connection


def _require_closed():
    for process in psutil.process_iter(['name']):
        if (process.info['name'] or '').lower() in {'obs64.exe', 'obs32.exe', 'obs.exe', 'obs'}:
            raise SetupError('running')


def _save(directory, suffix, data):
    file = NamedTemporaryFile(dir=directory, prefix='config.seraphine-', suffix=suffix, delete=False)
    path = Path(file.name)
    try:
        with file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return path


def enable_server():
    """Called only on explicit opt-in. Already-enabled servers require no disk writes."""
    path, info, raw, config, connection = _load()
    if config['server_enabled']:
        return connection
    if not connection.password:
        raise SetupError('unsafe')

    # Preserve original whitespace, unknown fields, number precision and UTF-8 BOM.
    updated, count = re.subn(rb'("server_enabled"\s*:\s*)false', rb'\g<1>true', raw)
    if count != 1 or json.loads(updated) != {**config, 'server_enabled': True}:
        raise SetupError('invalid')

    try:
        _require_closed()
        # Both writes are exclusive and in the same private directory as the original.
        backup = _save(path.parent, '.bak', raw)
        pending = _save(path.parent, '.tmp', updated)
        try:
            _require_closed()
            # Do not commit if the recovery copy or the candidate changed after fsync.
            if (_snapshot(backup)[1] != raw or _snapshot(pending)[1] != updated
                    or _snapshot(path) != (info, raw)):
                raise SetupError('write')
            os.replace(pending, path)
        except (OSError, RuntimeError, SetupError, psutil.Error):
            pending.unlink(missing_ok=True)
            raise
    except (OSError, psutil.Error, RuntimeError):
        raise SetupError('write') from None
    return Connection(connection.port, connection.password, changed=True)
