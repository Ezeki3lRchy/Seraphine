"""
The Solo/Duo rank and LP of saved players (saved_players.py), asked while the Saved players list
is open. A player of the connected client's server is asked from the client. OP.GG is asked only
for the LP of any other player whose region is known and whose stored rank has none. Its profile
can be older than the stored rank, which came from a client, so its LP is taken only for that rank.
"""
import asyncio

from app.common.logger import logger
from app.lol import opgg_source, rank_history, saved_players
from app.lol.connector import connector
from app.lol.teammate_samples import onServer

TAG = "SavedRanks"


def soloRank(queueMap):
    """The Solo/Duo rank of a client queueMap as the saved lists store it: (tier, division, lp), () for unranked"""
    solo = queueMap.get('RANKED_SOLO_5x5') or {}
    if not rank_history.isRanked(solo.get('tier')):
        return ()
    return solo['tier'], solo.get('division') or '', solo.get('leaguePoints') or 0


def source(entry):
    """Where the current rank of a saved player can be asked: 'client', 'opgg' or None"""
    if entry.get('unreachable'):
        return None
    server = saved_players.clientServer()
    if server and onServer(entry, server):
        return 'client'
    rank = entry.get('rank')
    needsLp = rank is None or len(rank) == 2
    return 'opgg' if needsLp and entry.get('region') and '#' in entry.get('name', '') else None


def _name(rank):
    """(tier, division); Master and above have the division 'NA' from the client"""
    tier, division = rank[:2]
    return tier, '' if division == 'NA' else division


async def _fromClient(entry):
    server = saved_players.clientServer()
    stats = await connector.getRankedStatsByPuuidQuietly(entry['puuid'])
    if not stats or 'queueMap' not in stats or saved_players.clientServer() != server:
        return None
    rank = soloRank(stats['queueMap'])
    if not rank and not entry.get('server') and not entry.get('region'):
        # saved before Seraphine stored servers: the player may be one of another server
        return None
    return rank


async def _fromOpgg(entry):
    name, tagLine = entry['name'].rsplit('#', 1)
    rank = soloRank((await opgg_source.fetchRank(entry['region'], name, tagLine))['queueMap'])
    stored = entry.get('rank')
    if stored is None:
        return rank or None
    return rank if rank and _name(rank) == _name(stored) else None


async def fetch(entry):
    """The current rank of a saved player as soloRank gives it, None to keep the stored one"""
    ask = {'client': _fromClient, 'opgg': _fromOpgg}.get(source(entry))
    if ask is None:
        return None
    try:
        return await ask(entry)
    except (asyncio.CancelledError, KeyboardInterrupt, SystemExit, GeneratorExit):
        raise
    except BaseException as e:  # the connector's own exceptions subclass BaseException
        logger.warning(f"saved player rank failed: {type(e).__name__}", TAG)
        return None
