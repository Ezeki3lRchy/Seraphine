"""
生涯页段位卡上「赛季最高」的 LP. 客户端 (LCU) 只给最高段位的名字, LP 来自 OP.GG
(opgg_history.fetchSeasonHighs). 两边的最高段位不同时 (OP.GG 还没更新) 不显示 LP.
"""
from app.common.logger import logger
from app.lol import opgg_history
from app.lol.connector import connector

TAG = "PeakRank"


def withLp(entry, high=None):
    """
    entry: queueMap 的一项; high: OP.GG 的 (tier, division, lp).
    返回 entry 的副本, 两边的最高段位相同时加上 'highestLp'
    """
    entry = dict(entry or {})

    def isPeak(tier, division):
        return tier == entry.get('highestTier') and (
            tier in opgg_history.APEX or division == entry.get('highestDivision'))

    if high and isPeak(*high[:2]):
        lp = high[2]
        if isPeak(entry.get('tier'), entry.get('division')):
            # 刚打出的新高, OP.GG 可能还没更新
            lp = max(lp, entry.get('leaguePoints') or 0)
        entry['highestLp'] = lp
    return entry


async def fetchHighs(riotId):
    """OP.GG 上 (gameName, tagLine) 本赛季的最高段位 {queue: high}; 没有这个大区或请求失败时为 {}"""
    name, tagLine = riotId
    region = opgg_history.opggRegion(getattr(connector, 'server', None))
    if not name or not tagLine or not region:
        return {}
    try:
        return await opgg_history.fetchSeasonHighs(name, tagLine, region)
    except Exception as e:
        logger.warning(f"OP.GG season highs failed: {type(e).__name__}", TAG)
        return {}
