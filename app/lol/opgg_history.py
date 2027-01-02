"""
OP.GG 战绩里每局的平均段位 (打那局时的段位, OP.GG 收录对局时记下的).

来源: OP.GG 公开的 MCP 接口 https://mcp-api.op.gg/mcp 的 `lol_list_summoner_matches`
(JSON-RPC `tools/call`, 不需要密钥), 字段 `data.game_history[].average_tier_info.{tier,division}`.
一次请求给出该玩家最近 5 ~ 20 局, 没有翻页; 腾讯服务器 (国服) 不在 OP.GG 上.
请求里带着被查看玩家的 Riot ID 和大区.

响应的正文不是 JSON, 而是一段 "类定义 + 构造表达式" 的文本 (parseText):

    class LolListSummonerMatches: data
    class Data: game_history
    class GameHistory: id,created_at,game_length_second,average_tier_info,participants
    class AverageTierInfo: tier,division
    ...

    LolListSummonerMatches(Data([GameHistory("m_ea..","2026-10-17T01:53:14+09:00",1011,
        AverageTierInfo("GRANDMASTER",1),[Participant(3)])]))

同一接口的 `lol_get_summoner_profile` 给出单双排 / 灵活排位本赛季的最高段位和 LP, 以及上赛季结束时的段位和 LP
(fetchSeasonRanks). 最高段位的 created_at 是 OP.GG 建立这条记录的时间, 不是打到最高分的时间: 之后最高分变了日期也不变
(2026-12-23 查 178 名玩家的 274 条记录, 没有一条低于玩家当前或近几天的 LP).

OP.GG 的对局 id / puuid 都是它自己的, 与客户端的 gameId 对不上, 所以按
"同一个英雄 + 开始时间相差不超过 MATCH_WINDOW 秒" 把它的对局配到战绩行上 (matchEntry).
A game's created_at is the time the game ended, so the game started at
created_at - game_length_second (2026-12-25: on 133 games this is, to the second, the start time
that deeplol.gg and mobalytics.gg give; the op.gg web page labels created_at as startTime).
A row that carries its length is paired only with a game whose length is at most
DURATION_TOLERANCE seconds away from it.
"""
import datetime
import json
import re
import time

import aiohttp

TAG = "opggHistory"

URL = "https://mcp-api.op.gg/mcp"
TOOL = "lol_list_summoner_matches"
FIELDS = ["data.game_history[].average_tier_info.{division,tier}",
          "data.game_history[].{created_at,game_length_second}",
          "data.game_history[].participants[].{champion_id}"]
PROFILE_TOOL = "lol_get_summoner_profile"
PROFILE_FIELDS = [
    "data.summoner.current_season_high_tiers.rank_entries[].game_type",
    "data.summoner.current_season_high_tiers.rank_entries[].high_rank_info.{created_at,division,lp,tier}",
    "data.summoner.current_season_high_tiers.season_id",
    "data.summoner.previous_season_tiers[].season_id",
    "data.summoner.previous_season_tiers[].rank_entries[].game_type",
    "data.summoner.previous_season_tiers[].rank_entries[].rank_info.{created_at,division,lp,tier}"]
# OP.GG 的队列名 -> LCU queueMap 的队列名; 5 人排位它不给赛季最高
QUEUES = {'SOLORANKED': 'RANKED_SOLO_5x5', 'FLEXRANKED': 'RANKED_FLEX_SR'}
LIMIT = 20
TIMEOUT = 12
MATCH_WINDOW = 10 * 60
# seconds the length of a row may differ from the length of its OP.GG game (matchEntry)
DURATION_TOLERANCE = 120
CACHE_TTL = 3 * 60
# seconds without any request, from here or from opgg_source, after OP.GG answered HTTP 403 or 429
PAUSE = 10 * 60
# The rank of the newest earlier season is the "Last season" rank only when OP.GG recorded
# it at most this many days ago. OP.GG records a season's final rank on the day the next
# season starts, and a season lasts about a year. So last season's rank is at most about
# 366 days old during the whole current season, and the rank of a player who had none last
# season is at least about a year older than that
LAST_SEASON_DAYS = 380

# 客户端的 rso_platform_id -> OP.GG 的大区代码; 不在表里的 (国服, PBE ...) 不查
REGIONS = {'KR': 'KR', 'NA1': 'NA', 'EUW1': 'EUW', 'EUN1': 'EUNE', 'BR1': 'BR',
           'LA1': 'LAN', 'LA2': 'LAS', 'OC1': 'OCE', 'TR1': 'TR', 'RU': 'RU', 'JP1': 'JP',
           'SG2': 'SG', 'PH2': 'PH', 'TH2': 'TH', 'TW2': 'TW', 'VN2': 'VN', 'ME1': 'ME'}

TIERS = ('IRON', 'BRONZE', 'SILVER', 'GOLD', 'PLATINUM', 'EMERALD', 'DIAMOND',
         'MASTER', 'GRANDMASTER', 'CHALLENGER')
APEX = ('MASTER', 'GRANDMASTER', 'CHALLENGER')
DIVISIONS = {1: 'I', 2: 'II', 3: 'III', 4: 'IV'}

_NAME = re.compile(r'[A-Za-z_]\w*')
_HEADER = re.compile(r'^class (\w+):(.*)$')
_decoder = json.JSONDecoder()

# (region, name, tag) -> (monotonic 时间, entries); 失败不缓存
_cache = {}
_rankCache = {}
# time.monotonic() until which no request is sent
_pausedUntil = 0.0


def paused():
    return time.monotonic() < _pausedUntil


def notePause(status):
    """Starts the pause when `status` is OP.GG's refusal; returns whether it is"""
    global _pausedUntil
    if status not in (403, 429):
        return False
    _pausedUntil = time.monotonic() + PAUSE
    return True


def opggRegion(server):
    """connector.server -> OP.GG 大区代码, OP.GG 没有的服务器返回 None"""
    return REGIONS.get((server or '').upper())


class _Parser:
    def __init__(self, text, classes):
        self.text, self.classes, self.pos = text, classes, 0

    def skip(self):
        while self.pos < len(self.text) and self.text[self.pos] in ' \t\r\n':
            self.pos += 1

    def items(self, close):
        """逗号分隔的值, 直到 close; 进来时 pos 在开括号之后"""
        out = []
        self.skip()
        if self.text[self.pos] == close:
            self.pos += 1
            return out
        while True:
            out.append(self.value())
            self.skip()
            ch = self.text[self.pos]
            self.pos += 1
            if ch == close:
                return out
            if ch != ',':
                raise ValueError("unexpected character")

    def value(self):
        self.skip()
        ch = self.text[self.pos]
        if ch == '[':
            self.pos += 1
            return self.items(']')

        name = _NAME.match(self.text, self.pos)
        if not name:
            # 字符串 / 数字: 与 JSON 相同
            value, self.pos = _decoder.raw_decode(self.text, self.pos)
            return value

        self.pos = name.end()
        word = name.group()
        if self.pos < len(self.text) and self.text[self.pos] == '(':
            self.pos += 1
            args = self.items(')')
            fields = self.classes.get(word)
            if fields is None or len(fields) < len(args):
                raise ValueError("unknown class")
            return dict(zip(fields, args))
        if word in ('None', 'null'):
            return None
        if word in ('True', 'true', 'False', 'false'):
            return word.lower() == 'true'
        raise ValueError("unexpected word")


def parseText(text):
    """OP.GG MCP 的文本响应 -> 嵌套的 dict / list (格式见模块说明); 格式不对抛 ValueError"""
    classes, lines = {}, text.splitlines()
    index = 0
    for index, line in enumerate(lines):
        header = _HEADER.match(line.strip())
        if header:
            classes[header.group(1)] = [f.strip() for f in header.group(2).split(',')
                                        if f.strip()]
        elif line.strip():
            break
    else:
        raise ValueError("no data")

    parser = _Parser("\n".join(lines[index:]), classes)
    try:
        value = parser.value()
        parser.skip()
    except (IndexError, RecursionError):
        raise ValueError("truncated") from None
    if parser.pos != len(parser.text):
        raise ValueError("trailing data")
    return value


def _timestamp(createdAt):
    try:
        return datetime.datetime.fromisoformat(createdAt).timestamp()
    except (TypeError, ValueError):
        return None


def entriesFromText(text):
    """
    文本响应 -> [{'createdAt' (秒), 'duration', 'championIds', 'tier', 'division'}];
    没有平均段位 / 时间的对局不要. division 为罗马数字, 大师以上为 ''.
    'createdAt' is the time the game ended and 'duration' its length, both in seconds; a game
    whose length is not a number is left out too
    """
    parsed = parseText(text)
    try:
        history = parsed['data']['game_history']
    except (TypeError, KeyError):
        raise ValueError("no game history") from None

    entries = []
    for game in history or []:
        if not isinstance(game, dict):
            continue
        info = game.get('average_tier_info')
        info = info if isinstance(info, dict) else {}
        tier = str(info.get('tier') or '').upper()
        createdAt = _timestamp(game.get('created_at'))
        duration = game.get('game_length_second')
        if tier not in TIERS or createdAt is None or type(duration) not in (int, float):
            continue
        division = '' if tier in APEX else DIVISIONS.get(info.get('division'), '')
        champions = [p.get('champion_id') for p in game.get('participants') or []
                     if isinstance(p, dict)]
        entries.append({'createdAt': createdAt, 'duration': duration,
                        'championIds': champions, 'tier': tier, 'division': division})
    return entries


def matchEntry(entries, game):
    """
    战绩行 (parseGameData / parseGamesDataFromSGP 的结果) 对应的 OP.GG 对局, 没有返回 None.
    The row's timeStamp is the client's gameCreation, which can be earlier than the start of the
    game (18 to 93 s in the ten real games of tests/fixtures/opscore_opgg_games.json). It is
    compared with the start of each OP.GG game, createdAt - duration; among the games on the
    row's champion that are at most MATCH_WINDOW seconds away, the nearest one is returned.
    When the row's durationSecs is a number, an OP.GG game whose length differs from it by more
    than DURATION_TOLERANCE seconds is not the row's game, so a row does not get the value of a
    remake on the same champion that started a few minutes earlier; a row without a length is
    matched by time and champion alone. The client's length and OP.GG's length come from the
    same Riot value, but no pair was measured, so the tolerance is wide on purpose
    """
    stamp = game.get('timeStamp')
    if not stamp:
        return None
    created = stamp / 1000
    length = game.get('durationSecs')
    hasLength = type(length) in (int, float)
    best = None
    for entry in entries or []:
        gap = abs(entry['createdAt'] - entry['duration'] - created)
        if gap > MATCH_WINDOW:
            continue
        if hasLength and abs(entry['duration'] - length) > DURATION_TOLERANCE:
            continue
        # 这个接口只给被查看的玩家一个人的数据: 英雄要对得上
        if entry['championIds'] and game.get('championId') not in entry['championIds']:
            continue
        if best is None or gap < best[0]:
            best = (gap, entry)
    return best[1] if best else None


async def fetchAverageTiers(gameName, tagLine, region, session=None):
    """
    该玩家最近 LIMIT 局的平均段位 (见 entriesFromText). 网络 / 格式出错时抛异常,
    由调用方记录 (只记异常类型名). 结果缓存 CACHE_TTL 秒
    """
    return await _fetch(_cache, (region, gameName, tagLine), TOOL,
                        {"limit": LIMIT, "desired_output_fields": FIELDS}, entriesFromText, session)


def _rankOf(info):
    """OP.GG 的段位 -> (tier, division, lp): division 为罗马数字, 大师以上为 ''; 没有段位 / LP 时为 None"""
    info = info or {}
    tier, lp = str(info.get('tier') or '').upper(), info.get('lp')
    division = '' if tier in APEX else DIVISIONS.get(info.get('division'))
    if tier not in TIERS or division is None or type(lp) is not int:
        return None
    return tier, division, lp


def seasonRanksFromText(text, now=None):
    """
    文本响应 -> {queue: {'high': (tier, division, lp), 'since': 秒, 'last': (tier, division, lp)}}.
    'high': the highest rank of this season; 'since': when OP.GG opened that record, a time within
    this season (None when it gives none); 'last': the rank at the end of last season, left out when
    the newest earlier season is an older one (LAST_SEASON_DAYS). A rank without LP is left out.
    now: the current time in seconds (tests)
    """
    parsed = parseText(text)
    out = {}
    try:
        summoner = parsed['data']['summoner']
        current = summoner.get('current_season_high_tiers') or {}
        for entry in current.get('rank_entries') or []:
            queue, info = QUEUES.get(entry.get('game_type')), entry.get('high_rank_info')
            rank = _rankOf(info)
            if queue and rank:
                out[queue] = {'high': rank, 'since': _timestamp(info.get('created_at'))}
        seasonId = current.get('season_id')
        # an entry that cannot be read is left out, so that it does not cost the season highs
        earlier = [s for s in summoner.get('previous_season_tiers') or []
                   if isinstance(s, dict) and type(s.get('season_id')) is int
                   and (seasonId is None or s['season_id'] < seasonId)]
        last = max(earlier, key=lambda s: s['season_id'], default={})
        oldest = (time.time() if now is None else now) - LAST_SEASON_DAYS * 86400
        for entry in last.get('rank_entries') or []:
            if not isinstance(entry, dict):
                continue
            queue, info = QUEUES.get(entry.get('game_type')), entry.get('rank_info') or {}
            rank, recorded = _rankOf(info), _timestamp(info.get('created_at'))
            if queue and rank and recorded is not None and recorded >= oldest:
                out.setdefault(queue, {})['last'] = rank
    except (TypeError, KeyError, AttributeError):
        raise ValueError("no season ranks") from None
    return out


async def fetchSeasonRanks(gameName, tagLine, region, session=None):
    """该玩家本赛季的最高段位与上赛季段位 (见 seasonRanksFromText); 出错与缓存同 fetchAverageTiers"""
    return await _fetch(_rankCache, (region, gameName, tagLine), PROFILE_TOOL,
                        {"desired_output_fields": PROFILE_FIELDS}, seasonRanksFromText, session)


async def _fetch(cache, key, tool, arguments, parse, session):
    cached = cache.get(key)
    if cached and time.monotonic() - cached[0] < CACHE_TTL:
        return cached[1]

    if paused():
        raise ValueError("paused")

    region, gameName, tagLine = key
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": tool, "arguments": {
            "game_name": gameName, "tag_line": tagLine, "region": region,
            "client_app": "Seraphine", **arguments}}}
    headers = {"Accept": "application/json, text/event-stream"}

    own = session is None
    if own:
        session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT))
    try:
        async with session.post(URL, json=payload, headers=headers, proxy=None) as res:
            notePause(res.status)
            if res.status != 200:
                raise ValueError("bad status")
            body = await res.json(content_type=None)
    finally:
        if own:
            await session.close()

    result = body.get('result') if isinstance(body, dict) else None
    if not isinstance(result, dict) or result.get('isError'):
        raise ValueError("tool error")
    text = next((c.get('text') for c in result.get('content') or []
                 if isinstance(c, dict) and c.get('type') == 'text'), None)
    if not text:
        raise ValueError("no text")

    value = parse(text)
    cache[key] = (time.monotonic(), value)
    return value
