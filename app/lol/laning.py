"""
对线得分 (OP.GG 的 "Laning 30 : 70"): 开局前 14 分钟与同位置对手相比的对线优势.

公式 (laningScore):
    取第 14 分钟的时间线帧 (按 timestamp 取最接近 14:00 的一帧), 对每项指标算
    份额 = 自己 / (自己 + 对手); 得分 = round(100 * Σ 权重 * 份额), 对手得分 = 100 - 得分.
        权重: 金币 50%, 经验 30%, 补刀 (小兵 + 野怪) 20%;
        辅助 (UTILITY) 不算补刀: 金币 60%, 经验 40%.
    双方某项都是 0 时去掉该项, 其余权重按比例放大.

对手判定:
    - 自选征召 / 单双排 / 灵活排位 (400 / 420 / 440): 两队各 5 人时 participantId 1-5 与 6-10
      按 上 / 野 / 中 / 下 / 辅 排列 (实测与 Riot 对局服务器的 teamPosition 一致),
      对手 = participantId ± 5. 不另发请求.
    - 其他召唤师峡谷模式: 用 Riot 对局服务器的对局结果 (teamPosition) 找同位置对手.
    - 不足 15 分钟 / 重开 / 非召唤师峡谷 (大乱斗, 斗魂竞技场 ...) / 找不到唯一对手: 不显示.

LCU 对局详情里的 timeline.lane / role 不可靠 (常见整队 NONE / SUPPORT 或两个 JUNGLE), 不用.
"""
import asyncio
from dataclasses import dataclass
from weakref import ref

from ..common.logger import logger
from .connector import connector
from .jungle import MINUTE_MS, MINUTE_TOLERANCE_MS, SMITE_SPELL_ID, isAnalyzableGame
from .premade import isArena

TAG = "laning"

LANING_MINUTE = 14
MIN_DURATION_SECS = 15 * 60
EARLY_DEATH_LIMIT_MS = MIN_DURATION_SECS * 1000
ORDERED_QUEUES = (400, 420, 440)
POSITIONS = ('TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'UTILITY')

WEIGHTS = {'gold': 0.5, 'xp': 0.3, 'cs': 0.2}
SUPPORT_WEIGHTS = {'gold': 0.6, 'xp': 0.4}

_snapshots = {}
_snapshotSession = None
# gameId -> {puuid: teamPosition} (Riot 对局服务器的对局结果)
_positions = {}
_semaphore = None


@dataclass(frozen=True)
class _LaneTimeline:
    snapshot: dict[int, dict[str, int]] | None
    earlyKills: tuple[tuple[int, frozenset[int]], ...] | None


def _earlyKillCredits(timeline):
    """Keep each early kill's victim and credits when the full 15-minute window is present."""
    if not timeline or not isinstance(timeline.get('frames'), list):
        return None
    credits = []
    last = None
    for frame in timeline['frames']:
        if not isinstance(frame, dict):
            return None
        time = frame.get('timestamp')
        if type(time) is not int or time < 0:
            return None
        if last is None:
            if time > MINUTE_TOLERANCE_MS:
                return None
        elif not 0 < time - last <= MINUTE_MS + 2 * MINUTE_TOLERANCE_MS:
            return None
        events = frame.get('events')
        if not isinstance(events, list):
            return None
        for event in events:
            if not isinstance(event, dict) or not isinstance(event.get('type'), str):
                return None
            if event['type'] != 'CHAMPION_KILL':
                continue
            stamp = event.get('timestamp')
            if type(stamp) is not int or stamp < 0:
                return None
            if stamp > EARLY_DEATH_LIMIT_MS:
                continue
            victim, killer = event.get('victimId'), event.get('killerId')
            assists = event.get('assistingParticipantIds', [])
            if (type(victim) is not int or not 1 <= victim <= 10 or type(killer) is not int
                    or not 0 <= killer <= 10
                    or not isinstance(assists, list)
                    or any(type(seat) is not int or not 1 <= seat <= 10 for seat in assists)):
                return None
            credits.append((victim, frozenset((killer, *assists))))
        if time >= EARLY_DEATH_LIMIT_MS:
            return tuple(credits)
        last = time
    return None


def _earlyDeaths(game, puuid, positions, credits):
    """Count deaths with enemy jungler participation from the existing lane timeline."""
    queue = game.get('queueId')
    result = game.get('endOfGameResult')
    if (credits is None or game.get('mapId') != 11 or game.get('gameMode') != 'CLASSIC'
            or type(queue) is not int or queue <= 0 or isArena(game)
            or (result is not None and not isinstance(result, str))
            or not isAnalyzableGame(game.get('gameType'), queue, result, game.get('remake'))):
        return None
    players = game['participants']
    if len(players) != 10 or len({p.get('participantId') for p in players}) != 10:
        return None
    own = [p for p in players if p.get('puuid') == puuid]
    if len(own) != 1:
        return None
    me = own[0]
    enemies = [p for p in players if p.get('teamId') != me.get('teamId')]
    if me.get('teamId') not in (100, 200) or len(enemies) != 5 or any(
            p.get('teamId') not in (100, 200) for p in enemies):
        return None

    def position(player):
        return (positions or {}).get(player.get('puuid')) or player.get('teamPosition')

    def spells(player):
        values = player.get('spellIds')
        if isinstance(values, (list, tuple)) and len(values) == 2:
            return tuple(values) if all(type(spell) is int and spell > 0 for spell in values) else ()
        return ()

    myPosition = position(me) or game.get('junglePosition')
    mySpells = spells(me)
    if (myPosition == 'JUNGLE' or SMITE_SPELL_ID in mySpells
            or (myPosition not in POSITIONS and not mySpells)):
        return None
    junglers = {p['participantId'] for p in enemies if position(p) == 'JUNGLE'}
    if not junglers and all(spells(p) for p in enemies):
        junglers = {p['participantId'] for p in enemies if SMITE_SPELL_ID in spells(p)}
    if junglers:
        seat = me['participantId']
        return sum(victim == seat and bool(assisted & junglers) for victim, assisted in credits)
    return None


def laningScore(mine, theirs, position=None):
    """
    mine / theirs: {'gold', 'xp', 'cs'} (第 14 分钟). 返回 (自己, 对手), 两数和为 100;
    所有指标双方都是 0 时返回 None. 公式见模块说明
    """
    weights = SUPPORT_WEIGHTS if position == 'UTILITY' else WEIGHTS
    total = share = 0.0
    for metric, weight in weights.items():
        a, b = max(mine.get(metric) or 0, 0), max(theirs.get(metric) or 0, 0)
        if a + b <= 0:
            continue
        total += weight
        share += weight * a / (a + b)

    if total <= 0:
        return None

    score = round(100 * share / total)
    return score, 100 - score


def laningSnapshot(timeline, minute=LANING_MINUTE):
    """时间线 -> 最接近第 minute 分钟那一帧的 {participantId: {'gold', 'xp', 'cs'}}, 没有帧返回 None"""
    frames = [frame for frame in (timeline or {}).get('frames') or []
              if isinstance(frame, dict) and isinstance(frame.get('participantFrames'), dict)
              and frame['participantFrames']]
    if not frames:
        return None

    target = minute * 60000
    frame = min(frames, key=lambda f: abs((f.get('timestamp') or 0) - target))
    snapshot = {}
    for key, data in frame['participantFrames'].items():
        try:
            pid = int(key)
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict):
            snapshot[pid] = {
                'gold': data.get('totalGold') or 0,
                'xp': data.get('xp') or 0,
                'cs': (data.get('minionsKilled') or 0) + (data.get('jungleMinionsKilled') or 0)}
    return snapshot or None


def isLaningCandidate(game):
    """这局有没有可能算对线得分 (只看战绩列表里已有的字段, 不发请求)"""
    return bool(game and not game.get('remake')
                and (game.get('durationSecs') or 0) >= MIN_DURATION_SECS
                and game.get('gameMode') == 'CLASSIC'
                and game.get('queueId') not in (1700, 1710)
                and game.get('participants'))


def laneOpponent(game, puuid, positions=None):
    """
    (自己的 participantId, 对手的 participantId, 位置), 判断不了返回 None.
    game['participants'] 来自 gameParticipantsFromLcuDetail (含 participantId / teamId / puuid);
    positions 为 {puuid: teamPosition} (Riot 对局服务器), 只在非 ORDERED_QUEUES 时需要
    """
    players = [p for p in game.get('participants') or [] if p.get('participantId')]
    me = next((p for p in players if p.get('puuid') == puuid), None)
    if not me:
        return None

    if game.get('queueId') in ORDERED_QUEUES:
        ids = {p['participantId']: p.get('teamId') for p in players}
        if sorted(ids) != list(range(1, 11)) or any(
                ids[i] != ids[1] for i in range(1, 6)) or any(
                ids[i] != ids[6] or ids[i] == ids[1] for i in range(6, 11)):
            return None
        myId = me['participantId']
        oppId = myId + 5 if myId <= 5 else myId - 5
        return myId, oppId, POSITIONS[(myId - 1) % 5]

    if not positions:
        return None
    position = positions.get(puuid)
    if position not in POSITIONS:
        return None
    opponents = [p for p in players if p.get('teamId') != me.get('teamId')
                 and positions.get(p.get('puuid')) == position]
    if len(opponents) != 1:
        return None
    return me['participantId'], opponents[0]['participantId'], position


async def _limited(coro):
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(4)
    async with _semaphore:
        return await coro


async def _getPositions(gameId, session):
    if gameId not in _positions:
        summary = await _limited(connector.getGameSummaryViaSgpQuietly(gameId))
        if connector.lcuSess is not session or not summary or summary.get('mapId') not in (11, None):
            return None
        _positions[gameId] = {p.get('puuid'): p.get('teamPosition') or ''
                              for p in summary.get('participants') or [] if p.get('puuid')}
    return _positions[gameId]


def _setCacheSession(session):
    global _snapshotSession
    current = ref(session) if session is not None else None
    if (current is None and _snapshotSession is None) or (
            current is not None and _snapshotSession is not None and _snapshotSession() is session):
        return
    _snapshots.clear()
    _positions.clear()
    _snapshotSession = current


async def _getTimelineSummary(gameId, session):
    if gameId not in _snapshots:
        timeline = await _limited(connector.getGameTimelineQuietly(gameId))
        if connector.lcuSess is not session:
            return None
        summary = _LaneTimeline(laningSnapshot(timeline), _earlyKillCredits(timeline))
        if not summary.snapshot and summary.earlyKills is None:
            return None
        _snapshots[gameId] = summary
    return _snapshots[gameId]


async def getLaningScore(game, puuid):
    """Return one game's lane score and attach early-death evidence when available."""
    if not isLaningCandidate(game):
        return None

    session = connector.lcuSess
    _setCacheSession(session)
    gameId = game['gameId']
    positions = None
    if game.get('queueId') not in ORDERED_QUEUES:
        positions = await _getPositions(gameId, session)
    lane = laneOpponent(game, puuid, positions)
    if not lane:
        return None

    timeline = await _getTimelineSummary(gameId, session)
    if timeline is None:
        return None
    deaths = _earlyDeaths(game, puuid, positions, timeline.earlyKills)
    if deaths is not None:
        game['earlyDeathsWithEnemyJunglerInvolved'] = deaths
    snapshot = timeline.snapshot
    myId, oppId, position = lane
    if not snapshot or myId not in snapshot or oppId not in snapshot:
        return None

    score = laningScore(snapshot[myId], snapshot[oppId], position)
    if not score:
        return None
    return {'mine': score[0], 'theirs': score[1], 'position': position}


async def attachLaningScores(games, puuid, onGame=None):
    """
    生涯页第二阶段: 战绩行显示后再逐局补上 game['laning'] (见 getLaningScore), 每算完一局
    调一次 onGame(game). 已算过 / 已检查过的局跳过; 任何失败都只是不显示
    """
    async def one(game):
        try:
            laning = await getLaningScore(game, puuid)
        except Exception as e:
            logger.warning(f"laning score {game.get('gameId')} failed: {e!r}", TAG)
            laning = None
        game['laningChecked'] = True
        if laning:
            game['laning'] = laning
            if onGame is not None:
                onGame(game)

    await asyncio.gather(*[one(game) for game in games
                           if game and not game.get('laningChecked')])
