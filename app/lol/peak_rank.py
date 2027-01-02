"""
生涯页和对局信息页的段位卡上「赛季最高」和「上赛季」的 LP. 客户端 (LCU) 只给这两个段位的名字, LP 来自 OP.GG
(opgg_history.fetchSeasonRanks), 本机记下的段位 (rank_history) 和玩家现在的段位.
"""
import asyncio

from app.common.logger import logger
from app.lol import opgg_history
from app.lol.connector import connector

TAG = "PeakRank"

# the Game Information page asks for both teams at once
MAX_REQUESTS = 4
# (event loop, its semaphore of MAX_REQUESTS)
_slots = None
# {(region, name, tagLine): the request on its way}
_pending = {}

DIVISIONS = ('IV', 'III', 'II', 'I')


def _rank(tier, division, lp=0):
    """(tier, division, lp) with '' as the division from Master up, or None when it is no rank with LP"""
    if type(lp) is not int:
        return None
    if tier in opgg_history.APEX:
        return tier, '', lp
    return (tier, division, lp) if tier in opgg_history.TIERS and division in DIVISIONS else None


def _order(rank):
    """a key that sorts ranks from low to high"""
    tier, division, lp = rank
    return opgg_history.TIERS.index(tier), DIVISIONS.index(division) if division else 0, lp


def withLp(entry, ranks=None, points=()):
    """
    A copy of `entry` (one queue of the client's queueMap) with the LP of its season ranks.

    ranks: OP.GG's ranks of the queue (opgg_history.seasonRanksFromText), None when OP.GG gave none.
    When OP.GG's highest rank is above the client's peak, or the client has no peak yet, it is of an
    earlier season, so none of its ranks are used.
    points: the stored ranks of the queue (rank_history.history). Only those recorded after OP.GG
    opened its record of this season are used, as the store does not know when a season starts.

    'highestLp' is the highest LP recorded at the peak rank. 'highestLpAtLeast' is True when the peak
    may have been higher: OP.GG has no record at that rank, or a lower one than the store has of a
    player who has left the rank.
    When no record gives the LP of the peak rank, 'highestRecorded' is the best (tier, division, lp)
    OP.GG or the store has, if it is above the player's current rank. That includes Master to
    Challenger: their limits move, so the LP at one of them says nothing about another.
    'previousSeasonEndLp' is OP.GG's LP of the last season, when both name the same rank.
    """
    entry, ranks = dict(entry or {}), ranks or {}
    peak, high = _rank(entry.get('highestTier'), entry.get('highestDivision')), ranks.get('high')
    if high and (not peak or _order(high)[:2] > _order(peak)[:2]):
        ranks, high = {}, None

    last, season = ranks.get('last'), _rank(entry.get('previousSeasonEndTier'), entry.get('previousSeasonEndDivision'))
    if last and season and last[:2] == season[:2]:
        entry['previousSeasonEndLp'] = last[2]

    if 'highestLp' in entry or not peak:
        return entry

    current = _rank(entry.get('tier'), entry.get('division'), entry.get('leaguePoints'))
    records = [current, high]
    if ranks.get('since') is not None:
        records += [_rank(*point[1:]) for point in points if point[0] >= ranks['since']]
    records = [rank for rank in records if rank and _order(rank)[:2] <= _order(peak)[:2]]

    def atPeak(rank):
        return bool(rank) and rank[:2] == peak[:2]

    lps = [rank[2] for rank in records if atPeak(rank)]
    if lps:
        entry['highestLp'] = max(lps)
        entry['highestLpAtLeast'] = not (atPeak(high) and (atPeak(current) or high[2] == max(lps)))
    elif records:
        best = max(records, key=_order)
        if not current or _order(best) > _order(current):
            entry['highestRecorded'] = best
    return entry


def ofPlayer(rank, ranks=None, points=()):
    """withLp for one queue of payloads.parseRankInfo (a player of the Game Information page)"""
    return withLp({'tier': rank.get('tierKey'), 'division': rank.get('division'), 'leaguePoints': rank.get('lp'),
                   'highestTier': rank.get('highestTier'), 'highestDivision': rank.get('highestDivision'),
                   'previousSeasonEndTier': rank.get('previousTier'),
                   'previousSeasonEndDivision': rank.get('previousDivision')}, ranks, points)


def lookup(riotId):
    """(region, name, tagLine) to ask OP.GG for, None when it has no data for this player's server"""
    name, tagLine = riotId
    # a client found through its lockfile (macOS) gives a platform id in place of the server name
    server = getattr(connector, 'server', None) or getattr(connector, 'clientPlatformId', None)
    region = opgg_history.opggRegion(server)
    return (region, name, tagLine) if name and tagLine and region else None


async def fetchRanks(riotId):
    """OP.GG 上 (gameName, tagLine) 的赛季段位 {queue: ranks}; 没有这个大区或请求失败时为 {}"""
    key = lookup(riotId)
    if key is None:
        return {}
    request = _pending.get(key)
    if request is None:
        request = _pending[key] = asyncio.ensure_future(_request(*key))
        request.add_done_callback(lambda _: _pending.pop(key, None))
    # a caller that stops waiting does not stop the request for the others
    return await asyncio.shield(request)


async def _request(region, name, tagLine):
    global _slots
    loop = asyncio.get_running_loop()
    if _slots is None or _slots[0] is not loop:
        _slots = loop, asyncio.Semaphore(MAX_REQUESTS)
    try:
        async with _slots[1]:
            return await opgg_history.fetchSeasonRanks(name, tagLine, region)
    except Exception as e:
        logger.warning(f"OP.GG season ranks failed: {type(e).__name__}", TAG)
        return {}
