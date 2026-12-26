"""
对局平均段位 (OP.GG 战绩行里的 "Gold 4"): 一局所有玩家段位的平均. 对局数据 (LCU / SGP)
本身不带段位, 按下面的顺序找, 结果写在 game['avgRank'] = {'tier', 'division', 'source', ...}:

1. 'opgg': OP.GG 记下的打那局时的平均段位 (opgg_history.py, 每名玩家一次请求, 最近 20 局).
   OP.GG 没有的服务器 (国服) / 没收录的对局 / 请求失败时没有.
2. 'snapshot': Seraphine 自己在对局开始时记下的 10 人段位 (snapshotGame, 存在
   <config_dir()>/game_ranks.json, 只存段位数值, 不存玩家). 只有开着 Seraphine 打的局才有.
3. 'estimate': 玩家**当前**段位的平均 (LCU ranked-stats), 不是打那局时的段位, 界面上标 "≈".

2 / 3 的算法 (averageRank):
    段位 -> 数值: 黑铁 IV = 0, 每个小段 +1 (黑铁 I = 3, 黄铜 IV = 4 ... 钻石 I = 27),
    大师 = 28, 宗师 = 32, 王者 = 36 (每档按 4 个小段算). 未定级 / 取不到的玩家不计入;
    平均值四舍五入后换回段位. 一名有段位的玩家也算 (用户的选择).
    灵活排位 (440) 用灵活组排段位, 其他一律用单双排段位 (与 OP.GG 相同).
    不算: 重开, 自定义 / 训练模式 / 人机 / 新手教程, 只有一方的对局, 以及带机器人的对局.
    (OP.GG 给了数值的局照 OP.GG 显示, 它连重开的局也给.)

算出的结果存在 <config_dir()>/game_avg_ranks.json (最多 MAX_STORED_RANKS 局, 按写入时间丢最旧的;
只存段位和人数, 不存玩家): 1 的值, 以及每名玩家都查到了的 3 (没人有段位的局记一个无段位标记).
有玩家没查到的估算照样显示但不存, 下次打开再查. 2 已在 game_ranks.json 里, 不重复存.
打开生涯页时存下的局先画出来, 不等 OP.GG: 'opgg' 是定论; 'estimate' 在有 OP.GG 的服务器上照样问
OP.GG, OP.GG 有这局时换成 OP.GG 的值 (界面和存的都换).
A stored 'opgg' value carries 'rule': OPGG_RULE; one without it is dropped when the file is read,
and its game is looked up again like a game that is not in the file.

请求量: 每名玩家每个会话只查一次 (_ranks 缓存 RANK_TTL 秒, 同时进行的重复查询合并);
一页 18 局 x 10 人第一次全走估算时约 160 次本机 LCU 请求, 自带并发上限, 不占满 connector 的
信号量; 存下的局之后 (重开 Seraphine 也一样) 不再查.
"""
import asyncio
import json
import os
import time

from ..common.logger import logger
from ..common.platform import config_dir
from . import opgg_history
from .connector import connector

TAG = "avgRank"

TIERS = ('IRON', 'BRONZE', 'SILVER', 'GOLD', 'PLATINUM', 'EMERALD', 'DIAMOND')
DIVISIONS = ('IV', 'III', 'II', 'I')
APEX = {'MASTER': 28, 'GRANDMASTER': 32, 'CHALLENGER': 36}
QUEUE_KEYS = ('RANKED_SOLO_5x5', 'RANKED_FLEX_SR')

FLEX_QUEUE = 440
# 自定义 (0 / 3100), 训练模式 (3140), 新手教程 (2000 ~ 2020)
EXCLUDED_QUEUES = frozenset((0, 3100, 3140, 2000, 2010, 2020))
EXCLUDED_MODES = frozenset(('PRACTICETOOL', 'TUTORIAL', 'TUTORIAL_MODULE_1',
                            'TUTORIAL_MODULE_2', 'TUTORIAL_MODULE_3'))
BOT_PUUID = '00000000-0000-0000-0000-000000000000'

RANK_TTL = 15 * 60
CONCURRENCY = 6

# puuid -> (monotonic 时间, {'RANKED_SOLO_5x5': 数值或 None, 'RANKED_FLEX_SR': ...}); 失败不缓存
_ranks = {}
# puuid -> 进行中的查询 (同一名玩家出现在多局里只查一次)
_pending = {}
_semaphore = None

# 对局开始时的段位记录; 可在测试里改成别的路径
storePath = os.path.join(config_dir(), 'game_ranks.json')
MAX_SNAPSHOTS = 500
_store = None
_storeLoadedFrom = None

# 算出过的对局平均段位 (OP.GG / 完整的估算), 键见 rankKey; 可在测试里改成别的路径
rankStorePath = os.path.join(config_dir(), 'game_avg_ranks.json')
MAX_STORED_RANKS = 500
STORED_SOURCES = ('opgg', 'estimate')
# 存下的字段 = 战绩行画的字段 (另加写入时间 't')
RANK_FIELDS = ('tier', 'division', 'players', 'total', 'source')
# Stored as 'rule' on every 'opgg' entry: the number of the rule that pairs an OP.GG game with a
# row (opgg_history.matchEntry: by the start of the game). An 'opgg' entry with any other 'rule',
# or with none, is not used
OPGG_RULE = 2
_rankStore = None
_rankStoreLoadedFrom = None


def rankValue(tier, division):
    """LCU 原始段位 -> 数值 (见模块说明); 未定级 / 不认识的段位返回 None"""
    tier = (tier or '').upper()
    if tier in APEX:
        return APEX[tier]
    if tier not in TIERS:
        return None
    division = (division or '').upper()
    # 有段位但小段缺失 / 异常: 按该段位最低的小段算
    step = DIVISIONS.index(division) if division in DIVISIONS else 0
    return TIERS.index(tier) * 4 + step


def rankFromValue(value):
    """数值 -> (tier, division); 大师及以上 division 为 ''"""
    value = max(0, round(value))
    for tier, base in sorted(APEX.items(), key=lambda item: -item[1]):
        if value >= base:
            return tier, ''
    return TIERS[value // 4], DIVISIONS[value % 4]


def queueRankKey(queueId):
    """这局该看 ranked-stats queueMap 里的哪个队列"""
    return 'RANKED_FLEX_SR' if queueId == FLEX_QUEUE else 'RANKED_SOLO_5x5'


def rankValues(rankStats):
    """ranked-stats 响应 -> {'RANKED_SOLO_5x5': 数值或 None, 'RANKED_FLEX_SR': ...}"""
    queueMap = (rankStats or {}).get('queueMap')
    queueMap = queueMap if isinstance(queueMap, dict) else {}
    values = {}
    for key in QUEUE_KEYS:
        entry = queueMap.get(key)
        entry = entry if isinstance(entry, dict) else {}
        values[key] = rankValue(entry.get('tier'), entry.get('division'))
    return values


def gamePuuids(game):
    """这局要查段位的玩家 (去重, 保持顺序); 不适用的对局返回 [] (只看战绩里已有的字段)"""
    if not game or game.get('remake'):
        return []
    queueId = game.get('queueId')
    # 人机 (830 ~ 899) 没有意义; queueId 缺失时无法判断是不是自定义
    if queueId is None or queueId in EXCLUDED_QUEUES or 830 <= queueId <= 899:
        return []
    if game.get('gameMode') in EXCLUDED_MODES:
        return []

    players = game.get('participants') or []
    if len({player.get('teamId') for player in players}) < 2:
        return []  # 只有一方 (单人训练之类) 不是一场对局

    puuids = []
    for player in players:
        puuid = player.get('puuid')
        if not puuid or puuid == BOT_PUUID:
            return []  # 带机器人 / 匿名玩家的局不算
        if puuid not in puuids:
            puuids.append(puuid)
    return puuids


def averageRank(values):
    """
    values: 每名玩家的段位数值 (None = 未定级 / 没取到). 返回
    {'tier', 'division', 'players' (计入的人数), 'total'}; 没有人有段位时返回 None
    """
    values = list(values)
    ranked = [v for v in values if v is not None]
    if not ranked:
        return None
    tier, division = rankFromValue(sum(ranked) / len(ranked))
    return {'tier': tier, 'division': division, 'players': len(ranked), 'total': len(values)}


async def _fetch(puuid):
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(CONCURRENCY)
    try:
        async with _semaphore:
            stats = await connector.getRankedStatsByPuuidQuietly(puuid)
        if not stats:
            return None
        values = rankValues(stats)
        _ranks[puuid] = (time.monotonic(), values)
        return values
    finally:
        _pending.pop(puuid, None)


async def _playerRanks(puuid):
    """一名玩家各队列的段位数值; 查询失败返回 None"""
    cached = _ranks.get(puuid)
    if cached and time.monotonic() - cached[0] < RANK_TTL:
        return cached[1]

    task = _pending.get(puuid)
    if task is None:
        task = _pending[puuid] = asyncio.ensure_future(_fetch(puuid))
    # shield: 这一页被取消 (换人 / 刷新) 时不连带取消别的对局也在等的同一个查询
    return await asyncio.shield(task)


# ---------------- 存盘 (两个文件同一格式: {'version': 1, 'games': {键: 一局}}) ----------------

def _readGames(path):
    """文件里的 games; 文件不存在 / 不是这个格式时返回 {}"""
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict) and isinstance(data.get('games'), dict):
        return data['games']
    return {}


def _writeGames(path, games):
    """先写 <path>.tmp 再替换, 中途失败不会留下写了一半的文件; 失败抛 OSError"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'version': 1, 'games': games}, f, separators=(',', ':'))
    os.replace(tmp, path)


# ---------------- 对局开始时的段位记录 ----------------

def _loadStore():
    global _store, _storeLoadedFrom
    if _store is None or _storeLoadedFrom != storePath:
        _store, _storeLoadedFrom = _readGames(storePath), storePath
    return _store


def saveSnapshot(gameId, ranks, now=None):
    """
    记下一局开始时各玩家的段位. ranks: 每名玩家的 rankValues 结果 (没查到的为 None).
    只保留最近 MAX_SNAPSHOTS 局; 写盘失败只是这局没有记录
    """
    values = {key: [r.get(key) if r else None for r in ranks] for key in QUEUE_KEYS}
    games = _loadStore()
    games[str(gameId)] = {'t': int(now if now is not None else time.time()), **values}
    for old in sorted(games, key=lambda g: games[g].get('t') or 0)[:-MAX_SNAPSHOTS]:
        del games[old]

    try:
        _writeGames(storePath, games)
    except OSError as e:
        logger.warning(f"game rank snapshot not saved: {type(e).__name__}", TAG)


def snapshotRank(game):
    """这局开始时记下的平均段位 (见 averageRank), 没有记录返回 None"""
    try:
        entry = _loadStore().get(str(game.get('gameId')))
        values = entry.get(queueRankKey(game.get('queueId'))) if entry else None
        if not isinstance(values, list):
            return None
        return averageRank(v if isinstance(v, int) else None for v in values)
    except Exception as e:
        logger.warning(f"game rank snapshot unreadable: {type(e).__name__}", TAG)
        return None


async def snapshotGame(session):
    """
    对局开始时 (gameflow session 里已有双方玩家) 查一遍所有玩家的段位并记下来, 之后这局的
    平均段位就是打这局时的. 任何失败都只是没有记录; 自定义 / 人机等不记
    """
    try:
        data = (session or {}).get('gameData') or {}
        gameId = data.get('gameId')
        queueId = (data.get('queue') or {}).get('id')
        teams = [data.get('teamOne') or [], data.get('teamTwo') or []]
        game = {'queueId': queueId, 'participants': [
            {'puuid': player.get('puuid'), 'teamId': index}
            for index, team in enumerate(teams) for player in team]}
        puuids = gamePuuids(game)
        if not gameId or not puuids or str(gameId) in _loadStore():
            return

        ranks = await asyncio.gather(*[_playerRanks(p) for p in puuids])
        if all(r is None for r in ranks):
            return
        saveSnapshot(gameId, ranks)
    except Exception as e:
        logger.warning(f"game rank snapshot failed: {type(e).__name__}", TAG)


# ---------------- 算出过的平均段位 ----------------

def rankKey(game):
    """存平均段位用的键: 有 platformId 时 '<platformId>_<gameId>', 否则 gameId; 没有 gameId 返回 None"""
    gameId = game.get('gameId')
    if gameId is None:
        return None
    platformId = game.get('platformId')
    return f"{platformId}_{gameId}" if platformId else str(gameId)


def _validRank(entry):
    """
    存下的一局能不能用: 认识的段位, 或估算后没人有段位的标记 (tier 为 None).
    An 'opgg' entry is usable only with 'rule' equal to OPGG_RULE
    """
    if not isinstance(entry, dict) or entry.get('source') not in STORED_SOURCES:
        return False
    if entry['source'] == 'opgg' and entry.get('rule') != OPGG_RULE:
        return False
    if not isinstance(entry.get('t'), (int, float)):
        return False
    tier, division = entry.get('tier'), entry.get('division')
    if tier is None:
        return entry['source'] == 'estimate'
    if not isinstance(tier, str):
        return False
    if tier in APEX:
        return division == ''
    return tier in TIERS and division in DIVISIONS


def _loadRankStore():
    """存下的平均段位; 用不了的条目读的时候就丢掉, 下次写盘时不再写回"""
    global _rankStore, _rankStoreLoadedFrom
    if _rankStore is None or _rankStoreLoadedFrom != rankStorePath:
        games = _readGames(rankStorePath)
        _rankStore = {key: entry for key, entry in games.items() if _validRank(entry)}
        _rankStoreLoadedFrom = rankStorePath
    return _rankStore


def _shownRank(entry):
    """存下的一局 -> game['avgRank'] (每次一个新 dict); 无段位标记返回 None"""
    if entry['tier'] is None:
        return None
    return {key: entry[key] for key in RANK_FIELDS if key in entry}


def saveRanks(ranks, now=None):
    """
    ranks: {rankKey: game['avgRank'] 或 None (估算后没人有段位)}, 并入已存的; 只保留写入时间
    最新的 MAX_STORED_RANKS 局. 写盘失败只是这次没存下.
    A value with source 'opgg' is stored with 'rule': OPGG_RULE
    """
    if not ranks:
        return
    t = int(now if now is not None else time.time())
    games = _loadRankStore()
    for key, rank in ranks.items():
        if rank:
            games[key] = {**{k: rank[k] for k in RANK_FIELDS if k in rank}, 't': t}
            if rank.get('source') == 'opgg':
                games[key]['rule'] = OPGG_RULE
        else:
            games[key] = {'source': 'estimate', 'tier': None, 't': t}
    for old in sorted(games, key=lambda key: games[key]['t'])[:-MAX_STORED_RANKS]:
        del games[old]

    try:
        _writeGames(rankStorePath, games)
    except OSError as e:
        logger.warning(f"average ranks not saved: {type(e).__name__}", TAG)


# ---------------- 战绩行 ----------------

async def _estimate(game):
    """estimateRank 的结果再加一项: 是否每名玩家都查到了 (不适用的对局为 False, 没什么可存)"""
    puuids = gamePuuids(game)
    if not puuids:
        return None, True, False

    ranks = await asyncio.gather(*[_playerRanks(p) for p in puuids])
    if all(r is None for r in ranks):
        return None, False, False

    key = queueRankKey(game.get('queueId'))
    rank = averageRank([r.get(key) if r else None for r in ranks])
    return rank, True, all(r is not None for r in ranks)


async def estimateRank(game):
    """
    按玩家当前段位估算的平均段位 (见 averageRank). 返回 (结果或 None, 是否已有定论):
    不适用的对局 / 查到了但没人有段位 -> (None, True); 所有查询都失败 -> (None, False), 下次再试
    """
    rank, settled, _ = await _estimate(game)
    return rank, settled


async def _opggEntries(riotId):
    """被查看玩家在 OP.GG 上最近对局的平均段位; 不适用 / 失败返回 []"""
    name, tagLine = riotId or (None, None)
    region = opgg_history.opggRegion(getattr(connector, 'server', None))
    if not name or not tagLine or not region:
        return []
    try:
        return await opgg_history.fetchAverageTiers(name, tagLine, region)
    except Exception as e:
        logger.warning(f"OP.GG average tiers failed: {type(e).__name__}", TAG)
        return []


async def attachAverageRanks(games, onGame=None, riotId=None):
    """
    生涯页第二阶段: 战绩行显示后再逐局补上 game['avgRank'] (来源顺序见模块说明), 每补上一局
    (或换成 OP.GG 的值) 调一次 onGame(game). 已有定论的局跳过; 任何失败都只是不显示.
    存下的局在第一次 await 之前就画出来; 这次新得到的 OP.GG 值和完整的估算在结束时存一次,
    页面被取消 (换人) 时也存已经算完的局.
    riotId: 被查看玩家的 (gameName, tagLine), 给了才问 OP.GG
    """
    games = [game for game in games if game and not game.get('avgRankChecked')]
    if not games:
        return

    def show(game, rank):
        # rank 每次是新 dict: 战绩行按相等比较决定要不要重画
        game['avgRank'] = rank
        if onGame is not None:
            onGame(game)

    def done(game, rank, source):
        game['avgRankChecked'] = True
        if rank:
            show(game, {**rank, 'source': source})

    stored = _loadRankStore()
    estimated = []   # 存着估算 (或无段位标记) 的局: 先画, OP.GG 有这局时换掉
    rest = []
    for game in games:
        key = rankKey(game)
        entry = stored.get(key) if key is not None else None
        if entry is None:
            rest.append(game)
            continue
        rank = _shownRank(entry)
        if entry['source'] == 'opgg':
            done(game, rank, 'opgg')
            continue
        if rank:
            show(game, rank)
        estimated.append(game)
    if not estimated and not rest:
        return

    found = {}   # 这次新得到的, 结束时存: rankKey -> game['avgRank'] 或 None (没人有段位)

    def opgg(game, entries):
        entry = opgg_history.matchEntry(entries, game)
        if not entry:
            return False
        done(game, {'tier': entry['tier'], 'division': entry['division']}, 'opgg')
        key = rankKey(game)
        if key is not None:
            found[key] = game['avgRank']
        return True

    async def one(game):
        try:
            rank, settled, complete = await _estimate(game)
        except Exception as e:
            logger.warning(
                f"average rank {game.get('gameId')} failed: {type(e).__name__}", TAG)
            return
        if settled:
            done(game, rank, 'estimate')
        else:
            game['avgRankChecked'] = False
        key = rankKey(game)
        if complete and key is not None:
            found[key] = {**rank, 'source': 'estimate'} if rank else None

    try:
        entries = await _opggEntries(riotId)
        for game in estimated:
            opgg(game, entries)
            game['avgRankChecked'] = True

        pending = []
        for game in rest:
            if opgg(game, entries):
                continue
            rank = snapshotRank(game)
            if rank:
                done(game, rank, 'snapshot')
            else:
                pending.append(game)

        await asyncio.gather(*[one(game) for game in pending])
    finally:
        saveRanks(found)
