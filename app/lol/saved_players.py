"""
Saved players: a short local list of players the user wants to open again with one click.

    saved_players.json (in the same folder as config.json):
    {"version": 1, "players": [{"puuid": ..., "name": "gameName#tagLine", "icon": 4567,
                                "note": "duo", "added": 1730000000, "rank": ["GOLD", "II", 45],
                                "unreachable": false, "region": "na"}, ...]}

- Keyed on the client's puuid (it survives renames), never on an OP.GG player id; list
  order is the display order, newest saved first.
- `name`, `icon` and `rank` are a display cache, refreshed whenever the player's Career
  page loads; `rank` also while the Saved players list is open (saved_ranks.py). `rank` is the
  Solo/Duo [tier, division, lp] (without the LP in an entry stored before v1.4.67), [] for
  unranked, or None while it is not known (saved from Search, or the rank request failed);
  `unreachable` is set when the
  current client could not find the player (another server, or a deleted account).
- `region` is the OP.GG region code of the client the player was last saved or refreshed
  with, or "" when that client's server is one OP.GG does not cover. An entry that no
  client has saved or refreshed since regions are stored has no `region` key, and nothing
  is stored while the client's server is not known (clientRegion). With no client
  connected, the player's page is looked up on OP.GG in this region.
- At most MAX_PLAYERS entries.
- The graph keeps a separate sample for each saved account. The client server
  distinguishes platforms that have no OP.GG region.
Data module: no view layer. It reads the connected client's server from the connector.
"""
import hashlib
import json
import os
from pathlib import Path
import time

from app.common.platform import config_dir
from app.lol import opgg_source
from app.lol.connector import connector

MAX_PLAYERS = 100
MAX_NOTE = 24

# Tests point this at another path
storePath = os.path.join(config_dir(), 'saved_players.json')

_data = None
_dataPath = None


def _load():
    global _data, _dataPath
    if _data is not None and _dataPath == storePath:
        return _data

    data = None
    exists = os.path.exists(storePath)
    if exists:
        # an OSError (locked, no permission) is raised: the file may be fine
        with open(storePath, encoding='utf-8') as f:
            try:
                data = json.load(f)
            except ValueError:
                pass
    if not isinstance(data, dict) or not isinstance(data.get('players'), list):
        if exists:
            # Corrupt file: keep it under a new backup name and start empty
            os.replace(storePath, f"{storePath}.{int(time.time())}.bak")
        data = {'version': 1, 'players': []}
    data['players'] = [p for p in data['players']
                       if isinstance(p, dict) and isinstance(p.get('puuid'), str)]

    _data, _dataPath = data, storePath
    return data


def _save(data):
    os.makedirs(os.path.dirname(storePath), exist_ok=True)
    tmp = storePath + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, storePath)


def _find(puuid):
    for entry in _load()['players']:
        if entry['puuid'] == puuid:
            return entry
    return None


def entries():
    """All saved players in display order (copies; edit through the functions below)"""
    return [dict(entry) for entry in _load()['players']]


def count():
    return len(_load()['players'])


def isSaved(puuid):
    return _find(puuid) is not None


def isFull():
    return count() >= MAX_PLAYERS


def clientServer():
    if not connector.hasClientData:
        return None
    server = connector.server or connector.clientPlatformId
    return server.upper() if server else None


def clientRegion():
    """
    The region to store on an entry: the OP.GG code of the connected client's server, ''
    when OP.GG does not cover that server. The server is the client's server name or, for
    a client found without one, the platform id the connector holds. None (store no
    region) when no client is connected and while neither is known
    """
    server = clientServer()
    if not server:
        return None
    return opgg_source.regionOfServer(server) or ''


def _location(region):
    """Use the connected platform only when the player came from that client."""
    if region is None:
        server = clientServer()
        return {'server': server, 'region': clientRegion()} if server else {}
    if region != '' and region not in opgg_source.LOOKUP_REGIONS:
        raise ValueError("not an OP.GG region")
    return {'region': region}


def teammatePath(puuid):
    """An account ID never supplies a path component directly."""
    key = hashlib.sha256(puuid.encode('utf-8')).hexdigest()
    return Path(storePath).with_suffix('.teams') / (key + '.json')


def find(puuid):
    """The saved player with this puuid (a copy), or None"""
    entry = _find(puuid)
    return None if entry is None else dict(entry)


def add(puuid, name, icon, rank=None, now=None, region=None):
    """Save a player at the top of the list. Returns False when the list is full;
    a player who is already saved stays where they are (returns True).
    `puuid` is a client puuid: an OP.GG player id raises ValueError.
    `region` is an OP.GG region code or ''; None takes the connected client's
    (clientRegion), and with no client, or a client whose server is not known yet, the
    entry gets no region."""
    if puuid.startswith(opgg_source.PREFIX):
        raise ValueError("an OP.GG player id is not a saved players key")
    if isSaved(puuid):
        return True
    if isFull():
        return False

    entry = {
        'puuid': puuid,
        'name': name,
        'icon': icon,
        'note': '',
        'added': int(now if now is not None else time.time()),
        'rank': None if rank is None else list(rank),
        'unreachable': False,
    }
    entry.update(_location(region))
    data = _load()
    data['players'].insert(0, entry)
    _save(data)
    return True


def remove(puuid):
    """Returns True when the player was saved"""
    data = _load()
    players = [entry for entry in data['players'] if entry['puuid'] != puuid]
    if len(players) == len(data['players']):
        return False
    teammatePath(puuid).unlink(missing_ok=True)
    data['players'] = players
    _save(data)
    return True


def setNote(puuid, note):
    """Store a trimmed note (at most MAX_NOTE characters). Returns True when it changed."""
    entry = _find(puuid)
    note = note.strip()[:MAX_NOTE]
    if entry is None or entry.get('note', '') == note:
        return False
    entry['note'] = note
    _save(_load())
    return True


def reorder(puuids):
    """Put the saved players in the order of `puuids`. Saved players missing from it keep
    their relative order after the given ones; unknown puuids are ignored."""
    data = _load()
    byPuuid = {entry['puuid']: entry for entry in data['players']}
    ordered = [byPuuid.pop(puuid) for puuid in puuids if puuid in byPuuid]
    ordered += [entry for entry in data['players'] if entry['puuid'] in byPuuid]
    if [e['puuid'] for e in ordered] == [e['puuid'] for e in data['players']]:
        return False
    data['players'] = ordered
    _save(data)
    return True


def refresh(puuid, name, icon, rank, region=None):
    """A saved player was loaded: update the display cache and clear `unreachable`.
    rank None (not known this time) keeps the stored rank. `region` as in add(): with no
    region given and none known from the client, the stored region stays as it is. Returns
    True when anything changed (nothing happens for a player who is not saved)."""
    entry = _find(puuid)
    if entry is None:
        return False

    new = {'name': name, 'icon': icon, 'unreachable': False}
    if rank is not None:
        new['rank'] = list(rank)
    new.update(_location(region))
    if 'region' in new and 'server' not in new and entry.get('region') != new['region']:
        entry.pop('server', None)
    if all(entry.get(key) == value for key, value in new.items()):
        return False
    entry.update(new)
    _save(_load())
    return True


def setRank(puuid, rank):
    """Store the current Solo/Duo rank, () for unranked. Returns True when it changed."""
    entry = _find(puuid)
    if entry is None or entry.get('rank') == list(rank):
        return False
    entry['rank'] = list(rank)
    _save(_load())
    return True


def markUnreachable(puuid):
    """The current client could not load a saved player. Returns True when it changed."""
    entry = _find(puuid)
    if entry is None or entry.get('unreachable'):
        return False
    entry['unreachable'] = True
    _save(_load())
    return True


def matches(entry, text):
    """Filter: the text appears in the name or the note (case-insensitive)"""
    text = text.strip().lower()
    return not text or text in entry.get('name', '').lower() \
        or text in entry.get('note', '').lower()
