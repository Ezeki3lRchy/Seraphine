"""Recent, same-side rosters for Saved players. No client work until Graph opens."""
import json
import os
import time
from dataclasses import dataclass

from app.common.logger import logger
from app.lol import opgg_source, saved_players
from app.lol.teammate_graph import Roster, buildGraph
from app.lol.teammate_history import fetchRosters


MAX_MATCHES = 20
FRESH_SECONDS = 15 * 60
TAG = 'TeammateGraph'


@dataclass(frozen=True)
class Sample:
    server: str
    updated: int
    rosters: tuple[Roster, ...]
    partial: bool = False

    def fresh(self):
        return not self.partial and 0 <= time.time() - self.updated < FRESH_SECONDS


def onServer(entry, server, previous=None):
    """Old saved entries may only have an OP.GG region or no location at all."""
    if entry.get('server'):
        return entry['server'] == server
    if 'region' in entry and entry['region'] != (opgg_source.regionOfServer(server) or ''):
        return False
    return not previous or previous.server == server


def _read(entry):
    owner = entry['puuid']
    path = saved_players.teammatePath(owner)
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(data, dict) or data.get('version') != 1 or data.get('owner') != owner
            or not isinstance(data.get('server'), str) or not data['server']
            or type(data.get('updated')) is not int or not 0 < data['updated'] < 32_503_680_000
            or not isinstance(data.get('rosters'), list)
            or len(data['rosters']) > MAX_MATCHES):
        raise ValueError('Invalid teammate history')
    if data.get('added') != entry.get('added') or not onServer(entry, data['server']):
        return None
    rosters = []
    for item in data['rosters']:
        row = Roster(**item)
        if (not isinstance(row.gameId, str) or not row.gameId or not isinstance(row.timestamp, int)
                or not 0 < row.timestamp < 32_503_680_000_000 or not isinstance(row.players, dict)
                or owner not in row.players or not 2 <= len(row.players) <= 10
                or not all(p and isinstance(n, str) for p, n in row.players.items())):
            raise ValueError('Invalid teammate roster')
        rosters.append(row)
    return Sample(data['server'], data['updated'], tuple(rosters), bool(data.get('partial')))


def readSamples(entries):
    """Read only accounts still saved. The caller reports any damaged samples."""
    samples, failed = {}, set()
    for entry in entries:
        try:
            sample = _read(entry)
        except (OSError, ValueError, TypeError) as exc:
            logger.warning(f"Cannot read teammate sample: {type(exc).__name__}", TAG)
            failed.add(entry['puuid'])
        else:
            if sample is not None:
                samples[entry['puuid']] = sample
    return samples, failed


def saveSample(entry, sample):
    """Commit one finished account atomically, before moving to the next one."""
    owner = entry['puuid']
    path = saved_players.teammatePath(owner)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {'version': 1, 'owner': owner, 'added': entry.get('added'), 'server': sample.server,
            'updated': sample.updated, 'partial': sample.partial,
            'rosters': [vars(row) for row in sample.rosters]}
    temp = path.with_suffix('.tmp')
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


async def fetchSample(owner, server, previous):
    """Reuse the saved side of a finished match, never the other team's roster."""
    known = {}
    if previous and previous.server == server:
        known = {r.gameId: r for r in previous.rosters if owner in r.players}
    result = await fetchRosters(owner, known, limit=MAX_MATCHES)
    if result is None:
        return None
    rosters, partial = result
    if partial and not rosters:
        return None
    return Sample(server, int(time.time()), tuple(rosters), partial)


def graphFor(entries, samples, server):
    """Keep game identifiers and player samples within the selected server."""
    saved = {entry['puuid']: entry.get('name') or '' for entry in entries
             if onServer(entry, server, samples.get(entry['puuid']))}
    rosters = (game for owner, sample in samples.items() if sample.server == server and owner in saved
               for game in sample.rosters)
    return buildGraph(rosters, saved)
