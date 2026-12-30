"""
对局详情 "出装" 视图的纯数据解析 (不依赖 Qt / connector, 便于单测):

- 时间线 (match-v5 事件格式) -> 每名玩家按分钟分组的购买记录 (同组同物品叠加计数, 卖出的标记 sold,
  撤销的购买直接去掉) 与技能加点顺序 (逐级序列 + 主升顺序);
- 对局详情 participant.stats 的 perk0..5 / perkPrimaryStyle / perkSubStyle -> 符文页 (主系 4 行 +
  副系 3 行, 选中与否; 有 statPerk0..2 时再加属性碎片 3 行).

- 时间线每分钟一帧的 participantFrames -> 每名玩家的经济 / 经验 / 补刀 (/ 对英雄伤害) 曲线
  ("图表" 视图); 时间线的击杀 / 野怪 / 建筑事件 -> "图表" 视图下方的事件条.

注意: 目前 LCU 的 /lol-match-history/v1/game-timelines/{gameId} 实测只有 CHAMPION_KILL /
ELITE_MONSTER_KILL / BUILDING_KILL 事件, 没有 ITEM_* / SKILL_LEVEL_UP; 这时改用 Riot 对局服务器
(SGP) 的完整时间线 (connector.getGameTimelineViaSgpQuietly), 其 participantId 用
remapTimelineParticipants 按 puuid 对到对局详情的 participantId. 都拿不到时界面显示 "无出装数据".
事件字段按 match-v5 (ITEM_UNDO 的 beforeId / afterId) 兼容 LCU 旧格式 (只有 itemId).
LCU 对局详情也没有属性碎片, 碎片取自 Riot 对局服务器的 SUMMARY (statPerksFromSummary).
"""

from collections import Counter
from dataclasses import dataclass


SKILL_KEYS = {1: 'Q', 2: 'W', 3: 'E', 4: 'R'}
MAX_LEVEL = 18

BUILD_EVENT_TYPES = ('ITEM_PURCHASED', 'ITEM_SOLD', 'ITEM_UNDO', 'SKILL_LEVEL_UP')

# statPerk0..2 依次对应 perkstyles 的 slots[4:7] (Offense / Flex / Defense)
SHARD_KEYS = ('offense', 'flex', 'defense')


# The newer teamfight fields can be filtered differently. Select only one per direction.
_DAMAGE_FIELDS = {
    'damageReceived': ('victimDamageReceived', 'victimTeamfightDamageReceived'),
    'damageDealt': ('victimDamageDealt', 'victimTeamfightDamageDealt'),
}
_DAMAGE_TYPES = ('physicalDamage', 'magicDamage', 'trueDamage')


@dataclass(frozen=True)
class IncidentDamage:
    participant: int | None
    name: str
    kind: str
    amounts: tuple[int | None, int | None, int | None]


@dataclass(frozen=True)
class DamageBreakdown:
    rows: tuple[IncidentDamage, ...]
    partial: bool
    teamfight: bool


def _text(value):
    return value.strip() if isinstance(value, str) else ''


def _positiveId(value):
    return value if type(value) is int and value > 0 else None


def _eventPosition(value):
    if not isinstance(value, dict):
        return None
    x, y = value.get('x'), value.get('y')
    if type(x) is int and type(y) is int:
        return x, y
    return None


def _eventDamage(event, fields):
    fallback = None
    for index, field in enumerate(fields):
        damage = event.get(field)
        if not isinstance(damage, list):
            continue
        groups, partial = {}, False
        for hit in damage:
            if not isinstance(hit, dict):
                partial = True
                continue
            values = (hit.get(key) for key in _DAMAGE_TYPES)
            amounts = tuple(v if type(v) is int and v >= 0 else None for v in values)
            partial |= any(v is None for v in amounts)
            if all(v is None for v in amounts):
                continue
            pid = _positiveId(hit.get('participantId'))
            name, kind = _text(hit.get('name')), _text(hit.get('type'))
            key = (pid, '', '') if pid is not None else (None, name, kind)
            if key in groups:
                previous = groups[key]
                amounts = tuple(a + b if a is not None and b is not None else None
                                for a, b in zip(previous.amounts, amounts))
                name, kind = previous.name or name, previous.kind or kind
            groups[key] = IncidentDamage(pid, name, kind, amounts)
        rows = tuple(sorted(groups.values(), key=lambda row: -sum(v or 0 for v in row.amounts)))
        result = DamageBreakdown(rows, partial, bool(index))
        if rows:
            return result
        if fallback is None:
            fallback = result
    return fallback


def _eventTime(value):
    """Validate milliseconds before using the value for ordering or chart geometry."""
    return value if type(value) in (int, float) and 0 <= value <= 86_400_000 else None


def timelineEvents(timeline):
    """所有帧的事件按时间排序 (同一时间保持原顺序)"""
    if not isinstance(timeline, dict):
        return []

    frames = (frame for frame in timeline.get('frames') or [] if isinstance(frame, dict))
    events = [event for frame in frames if isinstance(frame.get('events'), list)
              for event in frame['events'] if isinstance(event, dict)]
    return sorted(events, key=lambda event: _eventTime(event.get('timestamp')) or 0)


def hasBuildEvents(timeline):
    """时间线里是否有出装 / 加点事件 (LCU 目前的时间线没有)"""
    return any(event.get('type') in BUILD_EVENT_TYPES for event in timelineEvents(timeline))


def _participantIdsByPuuid(detail):
    """LCU 对局详情 participantIdentities: {puuid: participantId}"""
    ids = {}
    for identity in (detail or {}).get('participantIdentities') or []:
        if isinstance(identity, dict):
            puuid = (identity.get('player') or {}).get('puuid')
            if puuid:
                ids[puuid] = identity.get('participantId')
    return ids


def remapTimelineParticipants(timeline, detail):
    """
    SGP 时间线 (participants: [{participantId, puuid}]) 的 participantId 按 puuid 换成 LCU 对局详情
    (participantIdentities) 里的 participantId: 事件的 participantId / killerId / victimId /
    assistingParticipantIds 与每帧 participantFrames 的键都换. 对不上的玩家变成 None (助攻里直接去掉),
    编号 0 (系统事件, 小兵 / 防御塔击杀) 保持 0, 对不上的帧数据丢掉.
    返回新的时间线, 不修改输入
    """
    if not isinstance(timeline, dict) or not isinstance(detail, dict):
        return timeline

    sgpByPuuid = {p.get('puuid'): p.get('participantId')
                  for p in timeline.get('participants') or [] if isinstance(p, dict)}
    mapping = {}
    for puuid, lcuId in _participantIdsByPuuid(detail).items():
        sgpId = sgpByPuuid.get(puuid)
        if sgpId:
            mapping[sgpId] = lcuId

    if not mapping or all(k == v for k, v in mapping.items()):
        return timeline

    def remapId(pid):
        # 对不上的玩家: 不能留着原编号, 否则会被算到同号的另一个人身上
        return mapping.get(pid) if pid else pid

    frames = []
    for frame in timeline.get('frames') or []:
        events = []
        for event in frame.get('events') or []:
            changes = {key: remapId(event[key]) for key in ('participantId', 'killerId', 'victimId')
                       if event.get(key)}
            if isinstance(event.get('assistingParticipantIds'), list):
                changes['assistingParticipantIds'] = [
                    mapping[pid] for pid in event['assistingParticipantIds'] if pid in mapping]
            for fields in _DAMAGE_FIELDS.values():
                for key in fields:
                    if isinstance(event.get(key), list):
                        changes[key] = [
                            dict(hit, participantId=remapId(hit['participantId']))
                            if isinstance(hit, dict) and _positiveId(hit.get('participantId')) else hit
                            for hit in event[key]]
            events.append(dict(event, **changes) if changes else event)
        frame = dict(frame, events=events)

        participantFrames = frame.get('participantFrames')
        if isinstance(participantFrames, dict):
            remapped = {}
            for key, value in participantFrames.items():
                lcuId = mapping.get(_intOrNone(key))
                if lcuId is not None:
                    remapped[str(lcuId)] = dict(value, participantId=lcuId) \
                        if isinstance(value, dict) else value
            frame['participantFrames'] = remapped

        frames.append(frame)

    return dict(timeline, frames=frames)


def timelineCoversDetail(timeline, detail):
    """Riot 对局服务器时间线的 participants 是否包含对局详情的每名玩家 (按 puuid); 只有这样换过编号的
    击杀事件才不会算错人. 对局详情里有玩家没有 puuid (例如人机) 时无法确认, 返回 False"""
    if not isinstance(timeline, dict) or not isinstance(detail, dict):
        return False
    clientGame, serverGame = detail.get('gameId'), timeline.get('gameId')
    if clientGame and serverGame and str(clientGame) != str(serverGame):
        return False

    identities = detail.get('participantIdentities') or []
    local = _participantIdsByPuuid(detail)
    if (not local or len(local) != len(identities) or len(set(local.values())) != len(local)
            or not all(_positiveId(pid) for pid in local.values())):
        return False

    players = timeline.get('participants') or []
    if not all(isinstance(p, dict) and _positiveId(p.get('participantId')) for p in players):
        return False
    if len({p['participantId'] for p in players}) != len(players):
        return False
    matched = [p.get('puuid') for p in players if p.get('puuid') in local]
    return len(matched) == len(local) and set(matched) == local.keys()


def _intOrNone(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def statPerksFromSummary(summary, detail):
    """
    Riot 对局服务器 SUMMARY 的 participants[].perks.statPerks ({offense, flex, defense}) 按 puuid
    对到 LCU 对局详情的 participantId: {participantId: [offense, flex, defense]} (即 statPerk0..2)
    """
    if not isinstance(summary, dict):
        return {}

    ids = _participantIdsByPuuid(detail)
    result = {}
    for participant in summary.get('participants') or []:
        if not isinstance(participant, dict):
            continue
        pid = ids.get(participant.get('puuid'))
        statPerks = (participant.get('perks') or {}).get('statPerks') or {}
        shards = [statPerks.get(key) for key in SHARD_KEYS]
        if pid is not None and any(shards):
            result[pid] = shards
    return result


def _participantEvents(timeline, participantId):
    return [event for event in timelineEvents(timeline)
            if event.get('participantId') == participantId]


def parsePurchases(timeline, participantId):
    """
    一名玩家的购买记录 [{'itemId', 'timestamp', 'sold'}] (按时间):
    - ITEM_PURCHASED: 新增一条;
    - ITEM_SOLD: 把这件物品最近一条未卖出的购买标为 sold;
    - ITEM_UNDO: beforeId (或旧格式的 itemId) 非 0 时撤销这件物品最近一次购买; 只有 afterId 时是
      撤销卖出, 把最近一条已卖出的恢复;
    - ITEM_DESTROYED (合成 / 消耗) 不影响展示.
    """
    purchases = []

    def latest(itemId, sold, before=None):
        for purchase in reversed(purchases):
            if purchase['itemId'] == itemId and purchase['sold'] == sold and \
                    (before is None or purchase['timestamp'] <= before):
                return purchase
        return None

    for event in _participantEvents(timeline, participantId):
        kind = event.get('type')
        timestamp = event.get('timestamp') or 0

        if kind == 'ITEM_PURCHASED':
            if event.get('itemId'):
                purchases.append({'itemId': event['itemId'], 'timestamp': timestamp,
                                  'sold': False})

        elif kind == 'ITEM_SOLD':
            purchase = latest(event.get('itemId'), False, timestamp)
            if purchase:
                purchase['sold'] = True

        elif kind == 'ITEM_UNDO':
            undone = event.get('beforeId') or event.get('itemId')
            if undone:
                purchase = latest(undone, False, timestamp)
                if purchase:
                    purchases.remove(purchase)
            elif event.get('afterId'):
                purchase = latest(event['afterId'], True, timestamp)
                if purchase:
                    purchase['sold'] = False

    return purchases


def groupPurchases(purchases):
    """
    按分钟分组: [{'minute', 'items': [{'itemId', 'count', 'sold'}]}].
    同一组里同一物品 (且卖出状态相同) 叠成一个, count 计数, 位置取第一次出现
    """
    groups = []
    for purchase in purchases:
        minute = purchase['timestamp'] // 60000
        if not groups or groups[-1]['minute'] != minute:
            groups.append({'minute': minute, 'items': []})

        items = groups[-1]['items']
        for item in items:
            if item['itemId'] == purchase['itemId'] and item['sold'] == purchase['sold']:
                item['count'] += 1
                break
        else:
            items.append({'itemId': purchase['itemId'], 'count': 1,
                          'sold': purchase['sold']})

    return groups


def parseItemGroups(timeline, participantId):
    return groupPurchases(parsePurchases(timeline, participantId))


def parseSkillOrder(timeline, participantId):
    """
    {'sequence': ['Q', 'E', 'W', ...] (最多 18 级), 'order': ['Q', 'E', 'W'] (主升顺序)}.
    进化 (levelUpType == 'EVOLVE') 不占等级. 主升顺序: 先点满 5 级的在前; 没点满的按点数多少,
    再按第一次加点的先后
    """
    sequence = []
    for event in _participantEvents(timeline, participantId):
        if event.get('type') != 'SKILL_LEVEL_UP' or event.get('levelUpType') == 'EVOLVE':
            continue
        key = SKILL_KEYS.get(event.get('skillSlot'))
        if key and len(sequence) < MAX_LEVEL:
            sequence.append(key)

    stats = {}
    for level, key in enumerate(sequence):
        if key == 'R':
            continue
        count, first, maxed = stats.get(key, (0, level, None))
        count += 1
        if count == 5:
            maxed = level
        stats[key] = (count, first, maxed)

    inf = MAX_LEVEL + 1
    order = sorted(stats, key=lambda k: (stats[k][2] if stats[k][2] is not None else inf,
                                         -stats[k][0], stats[k][1]))
    return {'sequence': sequence, 'order': order}


def _runeEntry(perk, selected):
    return {'id': perk.get('runeId'), 'name': perk.get('name', ''), 'icon': perk.get('icon'),
            'desc': perk.get('desc', ''), 'selected': selected}


def parseRunePage(stats, perkStyles):
    """
    符文页. perkStyles 为 connector.manager.perkStyles 的结构:
        {styleId: {'name', 'icon', 'slots': [[{'runeId', 'icon', 'name', 'desc'}, ...], ...]}}
    其中 slots[0] 为基石, slots[1:4] 为普通符文行, slots[4:7] 为属性碎片行.

    返回 {'primary': {'id', 'name', 'icon', 'rows'}, 'secondary': {... 'rows'} | None,
          'shards': rows} 或 None (没有符文数据 / 未知系别); rows 为 [[rune, ...], ...],
    rune 带 'selected'. 选中判断按 perk0..5 是否在该行 (不按下标)
    """
    if not isinstance(stats, dict) or not perkStyles:
        return None

    primary = perkStyles.get(stats.get('perkPrimaryStyle'))
    if not primary:
        return None

    chosen = {stats.get(f'perk{i}') for i in range(6)} - {None, 0}

    def tree(styleId, style, slots):
        return {'id': styleId, 'name': style.get('name', ''), 'icon': style.get('icon'),
                'rows': [[_runeEntry(perk, perk.get('runeId') in chosen) for perk in slot]
                         for slot in slots]}

    page = {'primary': tree(stats['perkPrimaryStyle'], primary, primary['slots'][:4])}

    subId = stats.get('perkSubStyle')
    sub = perkStyles.get(subId)
    page['secondary'] = tree(subId, sub, sub['slots'][1:4]) if sub else None

    # 属性碎片: 每行各自判断 (同一碎片可能出现在多行)
    shardIds = [stats.get(f'statPerk{i}') for i in range(3)]
    shardSlots = primary['slots'][4:7]
    if any(shardIds) and len(shardSlots) == 3:
        page['shards'] = [[_runeEntry(perk, perk.get('runeId') == shardId) for perk in slot]
                          for slot, shardId in zip(shardSlots, shardIds)]
    else:
        page['shards'] = []

    return page


def parseGameBuilds(detail, timeline, perkStyles, statPerks=None):
    """
    整局 (按 participantId): {participantId: {'itemGroups', 'skills', 'runes'}}.
    时间线没有出装 / 加点事件时 itemGroups / skills 为 None; detail 缺失时 runes 为 None.
    statPerks 为 statPerksFromSummary 的结果, detail 自己没有 statPerk0..2 时用它补上属性碎片
    """
    hasEvents = hasBuildEvents(timeline)

    participantIds = set()
    statsById = {}
    if isinstance(detail, dict):
        for participant in detail.get('participants') or []:
            pid = participant.get('participantId')
            if pid is not None:
                participantIds.add(pid)
                stats = participant.get('stats')
                shards = (statPerks or {}).get(pid)
                if shards and isinstance(stats, dict) and \
                        not any(stats.get(f'statPerk{i}') for i in range(3)):
                    stats = dict(stats, **{f'statPerk{i}': shard
                                           for i, shard in enumerate(shards)})
                statsById[pid] = stats

    if hasEvents:
        participantIds |= {event.get('participantId') for event in timelineEvents(timeline)
                           if event.get('type') in BUILD_EVENT_TYPES and event.get('participantId')}

    return {pid: {'itemGroups': parseItemGroups(timeline, pid) if hasEvents else None,
                  'skills': parseSkillOrder(timeline, pid) if hasEvents else None,
                  'runes': parseRunePage(statsById.get(pid), perkStyles)}
            for pid in participantIds}


SERIES_METRICS = ('gold', 'xp', 'cs', 'damage')


def _frameValues(frame):
    """一帧里一名玩家的 {gold, xp, cs, damage}; damage (对英雄伤害) 只有 Riot 对局服务器的帧有"""
    damage = (frame.get('damageStats') or {}).get('totalDamageDoneToChampions')
    return {'gold': frame.get('totalGold') or 0,
            'xp': frame.get('xp') or 0,
            'cs': (frame.get('minionsKilled') or 0) + (frame.get('jungleMinionsKilled') or 0),
            'damage': damage}


def parseTimelineSeries(timeline):
    """
    时间线每分钟一帧的成长曲线 (对局详情的 "图表" 视图):
        {'minutes': [0.0, 1.0, ..., 21.3], 'metrics': ['gold', 'xp', 'cs'(, 'damage')],
         'series': {participantId: {'gold': [...], 'xp': [...], 'cs': [...](, 'damage': [...])}}}
    横轴取帧的 timestamp (分钟, 浮点; 最后一帧是对局结束的时刻, 不是整分钟); participantFrames 的
    键就是 participantId. 某帧缺了某名玩家时沿用他上一帧的值; damage 只要有一帧缺就整项不提供.
    少于 2 帧 (画不出线) 返回 None
    """
    if not isinstance(timeline, dict):
        return None

    frames = sorted((frame for frame in timeline.get('frames') or []
                     if isinstance(frame, dict) and isinstance(frame.get('participantFrames'), dict)
                     and frame['participantFrames']),
                    key=lambda frame: frame.get('timestamp') or 0)
    if len(frames) < 2:
        return None

    ids = sorted({pid for frame in frames for pid in map(_intOrNone, frame['participantFrames'])
                  if pid})
    series = {pid: {metric: [] for metric in SERIES_METRICS} for pid in ids}
    hasDamage = True
    for frame in frames:
        participantFrames = frame['participantFrames']
        for pid in ids:
            data = participantFrames.get(str(pid), participantFrames.get(pid))
            values = series[pid]
            if isinstance(data, dict):
                current = _frameValues(data)
            else:
                # 缺帧: 沿用上一帧 (第一帧缺就从 0 开始)
                current = {metric: values[metric][-1] if values[metric] else 0
                           for metric in SERIES_METRICS}
            if current['damage'] is None:
                hasDamage = False
            for metric in SERIES_METRICS:
                values[metric].append(current[metric])

    metrics = [metric for metric in SERIES_METRICS if metric != 'damage' or hasDamage]
    for values in series.values():
        if not hasDamage:
            del values['damage']

    return {'minutes': [(frame.get('timestamp') or 0) / 60000 for frame in frames],
            'metrics': metrics, 'series': series}


def parseTimelineEvents(timeline):
    """
    时间线里的击杀与目标 ("图表" 视图下方的事件条), 按时间排序:
        {'kind': 'kill', 'minute', 'timeMs', 'killer', 'victim', 'assists': [participantId],
         'position': (x, y) or None, 'damageReceived', 'damageDealt'}
        {'kind': 'monster', 'minute', 'killer', 'team', 'monster', 'subType'}
        {'kind': 'building', 'minute', 'killer', 'team', 'building'}
        {'kind': 'plate', 'minute', 'timeMs', 'killer', 'team', 'lane', 'position'}
    minute 为分钟 (浮点). killer 0 = 没有玩家参与 (被处决 / 小兵推掉的塔); -1 = 击杀者不明 (缺这个字段,
    或换编号时对不上, remapTimelineParticipants 把它记成 None).
    team 是拿下目标的一方 (100 / 200): 野怪取 killerTeamId, 没有时为 None (交给界面按 killer 所在队伍
    判断); 建筑的 teamId 是被推掉的一方, 换成对面. 没有可用事件返回 []
    """
    def killerOf(event):
        killer = event.get('killerId')
        return killer if type(killer) is int and killer >= 0 else -1

    out = []
    for event in timelineEvents(timeline):
        kind, timestamp = event.get('type'), _eventTime(event.get('timestamp'))
        if timestamp is None:
            continue
        minute = timestamp / 60000
        if kind == 'CHAMPION_KILL':
            victim = _positiveId(event.get('victimId'))
            if victim is None:
                continue
            rawAssists = event.get('assistingParticipantIds')
            assists = list(dict.fromkeys(pid for pid in rawAssists if _positiveId(pid))) \
                if isinstance(rawAssists, list) else []
            out.append({'kind': 'kill', 'minute': minute, 'timeMs': timestamp, 'killer': killerOf(event),
                        'victim': victim, 'assists': assists, 'position': _eventPosition(event.get('position')),
                        **{name: _eventDamage(event, fields) for name, fields in _DAMAGE_FIELDS.items()}})
        elif kind == 'ELITE_MONSTER_KILL' and event.get('monsterType'):
            team = event.get('killerTeamId')
            out.append({'kind': 'monster', 'minute': minute, 'killer': killerOf(event),
                        'team': team if team in (100, 200) else None,
                        'monster': event['monsterType'], 'subType': event.get('monsterSubType')})
        elif kind == 'BUILDING_KILL' and event.get('teamId') in (100, 200):
            out.append({'kind': 'building', 'minute': minute, 'killer': killerOf(event),
                        'team': 300 - event['teamId'],
                        'building': event.get('buildingType') or 'TOWER_BUILDING'})
        elif kind == 'TURRET_PLATE_DESTROYED':
            team = event.get('teamId')
            out.append({'kind': 'plate', 'minute': minute, 'timeMs': timestamp, 'killer': killerOf(event),
                        'team': 300 - team if team in (100, 200) else None,
                        'lane': _text(event.get('laneType')), 'position': _eventPosition(event.get('position'))})
    return out


def mergeTimelineRecaps(local, server):
    """Enrich local events from an already matched and remapped server timeline.

    Only unique deaths at the same time may share detail. If both sources identify
    a killer, their ids must agree. Keep the local event count and roster.
    """
    if not local:
        return server

    def killKey(event):
        return event['timeMs'], event['victim']

    def plateKey(event):
        return event['timeMs'], event['lane'], event['team']

    kills = {killKey(e): e for e in server if e['kind'] == 'kill'}
    serverCounts = Counter(killKey(e) for e in server if e['kind'] == 'kill')
    localCounts = Counter(killKey(e) for e in local if e['kind'] == 'kill')
    localPlates = Counter(plateKey(e) for e in local if e['kind'] == 'plate')
    result = []
    for event in local:
        if event['kind'] == 'kill':
            key = killKey(event)
            if serverCounts[key] == localCounts[key] == 1:
                extra = kills[key]
                if event['killer'] == extra['killer'] or min(event['killer'], extra['killer']) < 0:
                    changes = {}
                    if event['position'] is None:
                        changes['position'] = extra['position']
                    for field in _DAMAGE_FIELDS:
                        current, incoming = event[field], extra[field]
                        if incoming and incoming.rows and (not current or not current.rows or
                                                           current.partial and not incoming.partial):
                            changes[field] = incoming
                    event = dict(event, **changes)
        result.append(event)

    for event in server:
        if event['kind'] == 'plate':
            key = plateKey(event)
            if localPlates[key] > 0:
                localPlates[key] -= 1
            else:
                result.append(event)
    return sorted(result, key=lambda event: event['minute'])


def buildItemIds(builds):
    """所有玩家时间线里出现过的物品 id (预取图标用)"""
    return {item['itemId'] for build in builds.values() for group in build.get('itemGroups') or []
            for item in group['items']}
