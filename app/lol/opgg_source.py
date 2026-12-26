"""
Player pages without a League client: a player's profile, rank, recent games and full
games from OP.GG's public MCP endpoint (opgg_history.URL), converted to the shapes the
League client returns so that the existing parsers can paint them.

    data = await fetchPlayer('na', 'Name', 'TAG')   # summoner, rank, match list, row fields
    game = await fetchDetail(gameId, data['summoner']['puuid'])   # one full game

A player from OP.GG has the id 'opgg:<region>:<gameName>#<tagLine>' (playerId), used
wherever the client path uses a puuid, and a game the id 'opgg:<region>:<OP.GG game id>'.
Neither is ever sent to the League client or to Riot.

A request carries the looked-up player's Riot ID and region, or a game id of OP.GG.
created_at of an OP.GG game is the time the game ended (see opgg_history).
Importing this module makes no request and creates no file or folder.
"""
import asyncio
import datetime
import re
import time
from collections import OrderedDict
from urllib.parse import quote

import aiohttp

from app.common.config import cfg
from app.common.logger import logger
from app.lol import opgg_history
from app.lol.opgg_history import APEX, CACHE_TTL, DIVISIONS, REGIONS, TIERS

TAG = "OpggSource"

PREFIX = 'opgg:'
# the 17 region codes OP.GG accepts, lower case
LOOKUP_REGIONS = tuple(sorted(code.lower() for code in REGIONS.values()))

PROFILE_TOOL = "lol_get_summoner_profile"
MATCHES_TOOL = "lol_list_summoner_matches"
DETAIL_TOOL = "lol_get_summoner_game_detail"
PROFILE_FIELDS = [
    "data.summoner.{game_name,tagline,puuid,level,profile_image_url,updated_at}",
    "data.summoner.league_stats[].{game_type,win,lose}",
    "data.summoner.league_stats[].tier_info.{tier,division,lp}",
    "data.summoner.previous_season_tiers[].season_id",
    "data.summoner.previous_season_tiers[].rank_entries[].game_type",
    "data.summoner.previous_season_tiers[].rank_entries[].rank_info.{tier,division,lp,created_at}",
    "data.summoner.current_season_high_tiers.season_id",
    "data.summoner.current_season_high_tiers.rank_entries[].game_type",
    "data.summoner.current_season_high_tiers.rank_entries[].high_rank_info.{tier,division,lp}",
]
MATCHES_FIELDS = ["data.game_history"]
DETAIL_FIELDS = [
    "data.game_detail.{id,created_at,game_type,game_length_second,game_map}",
    "data.game_detail.teams[].{key,banned_champions[]}",
    "data.game_detail.teams[].game_stat.{baron_kill,champion_kill,dragon_kill,horde_kill,"
    "inhibitor_kill,is_win,rift_herald_kill,tower_kill}",
    "data.game_detail.teams[].participants[].{champion_id,items[],spells[],position,team_key}",
    "data.game_detail.teams[].participants[].summoner.{game_name,tagline,puuid}",
    "data.game_detail.teams[].participants[].rune.{primary_rune_id,primary_page_id,"
    "secondary_page_id}",
    "data.game_detail.teams[].participants[].stats.{assist,champion_level,death,gold_earned,"
    "kill,largest_multi_kill,minion_kill,neutral_minion_kill,op_score,op_score_rank,result,"
    "total_damage_dealt_to_champions,total_damage_taken,vision_wards_bought_in_game,ward_place}",
]

# requests to OP.GG running at the same time
MAX_REQUESTS = 4
# seconds without any request after OP.GG answered HTTP 403 or 429
PAUSE = 10 * 60
# full games kept for the session (oldest dropped first)
DETAIL_CACHE_SIZE = 100
# The rank of the newest earlier season is the "Last season" rank only when OP.GG recorded
# it at most this many days ago. OP.GG records a season's final rank on the day the next
# season starts, and a season lasts about a year. So last season's rank is at most about
# 366 days old during the whole current season, and the rank of a player who had none last
# season is at least about a year older than that
LAST_SEASON_DAYS = 380

# OP.GG's queue names of the two ranked queues -> the client's
RANK_QUEUES = {'SOLORANKED': 'RANKED_SOLO_5x5', 'FLEXRANKED': 'RANKED_FLEX_SR'}
# game_type -> (the client's queueId, mapId). The first five were seen in real match lists;
# the others are paired with the client's queues by their names
GAME_TYPES = {
    'SOLORANKED': (420, 11), 'FLEXRANKED': (440, 11), 'NORMAL': (400, 11), 'ARAM': (450, 12),
    'ARENA': (1700, 30),
    'RANKED5S': (710, 11), 'ARAM_MAYHEM': (2400, 12), 'ARAM_MAYHEM_CLASSIC': (2450, 12),
    'CLASH': (700, 11), 'URF': (1900, 11), 'NEXUS_BLITZ': (1300, 21), 'BOT': (870, 11),
}
# game_map -> mapId of a game without a queue (CUSTOM and unknown game types)
GAME_MAPS = {'SUMMONERS_RIFT': 11, 'HOWLING_ABYSS': 12}
ARENA_QUEUES = (1700, 1710)
TEAM_IDS = {'BLUE': 100, 'RED': 200}
# OP.GG's position names -> the client's, in the order of the participant ids
POSITIONS = {'TOP': 'TOP', 'JUNGLE': 'JUNGLE', 'MID': 'MIDDLE', 'ADC': 'BOTTOM',
             'SUPPORT': 'UTILITY'}
POSITION_ORDER = tuple(POSITIONS.values())
# position -> timeline lane and role, the way formatting.getPositionKey reads them
TIMELINES = {'TOP': ('TOP', 'SOLO'), 'JUNGLE': ('JUNGLE', 'NONE'), 'MIDDLE': ('MIDDLE', 'SOLO'),
             'BOTTOM': ('BOTTOM', 'CARRY'), 'UTILITY': ('BOTTOM', 'SUPPORT'),
             None: ('NONE', 'NONE')}
# the client's values for a bot, and the default profile icon (OP.GG gives none in a game)
BOT_PUUID = '00000000-0000-0000-0000-000000000000'
DEFAULT_ICON = 29

_ICON = re.compile(r'profileIcon(\d+)\.')

# (kind, region, name, tag) -> (monotonic time, value, limit); kind is 'profile' or 'matches',
# name and tag in casefold
_cache = {}
# (region, name, tag) of a profile's own Riot ID -> the keys it was asked under
_aliases = {}
# OP.GG player id -> client puuid, for the session
_links = {}
# OP.GG player id -> OP.GG's puuid of that profile, for the session
_puuids = {}
# game id -> created_at as OP.GG wrote it (the full-game request needs it), for the session
_createdAt = {}
# game id -> the raw full game
_details = OrderedDict()
# time.monotonic() until which no request is sent
_pausedUntil = 0.0
# (event loop, its semaphore of MAX_REQUESTS)
_slots = None


class PlayerNotFound(Exception):
    """OP.GG answered "Summoner not found" (unknown Riot ID or wrong region)"""


class OpggError(Exception):
    """Every other failure of a lookup; its text is the cause's type name or a short
    reason word, never a player name"""


# ---------------------------------------------------------------- ids and regions

def playerId(region, gameName, tagLine):
    """the id of a player shown from OP.GG: 'opgg:<region>:<gameName>#<tagLine>'"""
    return f"{PREFIX}{region.lower()}:{gameName}#{tagLine}"


def parsePlayerId(text):
    """
    (region, gameName, tagLine) of an OP.GG player id, else None. The text is split at its
    first two ':' and at its last '#'
    """
    if not isinstance(text, str) or not text.startswith(PREFIX):
        return None
    parts = text.split(':', 2)
    if len(parts) != 3:
        return None
    gameName, sep, tagLine = parts[2].rpartition('#')
    if not (parts[1] and sep and gameName and tagLine):
        return None
    return parts[1], gameName, tagLine


def isPlayerId(text):
    return parsePlayerId(text) is not None


def _gameIdParts(gameId):
    """(region, OP.GG game id) of 'opgg:<region>:<OP.GG game id>', else None"""
    if not isinstance(gameId, str) or not gameId.startswith(PREFIX):
        return None
    parts = gameId.split(':', 2)
    if len(parts) != 3 or not parts[1] or not parts[2] or '#' in parts[2]:
        return None
    return parts[1], parts[2]


def isGameId(gameId):
    """True for the gameId of a game shown from OP.GG (the client's game ids are ints)"""
    return _gameIdParts(gameId) is not None


def regionOfServer(server):
    """connector.server -> OP.GG region code in lower case; None for any other server"""
    code = REGIONS.get((server or '').upper())
    return code.lower() if code else None


def webUrl(region, gameName, tagLine):
    """the player's page on the OP.GG web site"""
    return (f"https://op.gg/lol/summoners/{region.lower()}/"
            f"{quote(gameName + '-' + tagLine, safe='')}")


def linkClientPuuid(playerId, puuid):
    """remembers, for the session, that this OP.GG player is the client's `puuid`"""
    _links[playerId] = puuid


def clientPuuidOf(playerId):
    return _links.get(playerId)


# ---------------------------------------------------------------- remembered account

def rememberAccount(summoner, server):
    """
    Saves the signed-in player (the client's summoner dict) as the remembered account:
    name, tag, OP.GG region and client puuid. Does nothing on a server OP.GG does not cover
    """
    region = regionOfServer(server)
    if region is None:
        return
    cfg.set(cfg.opggAccount, {'gameName': summoner['gameName'], 'tagLine': summoner['tagLine'],
                              'region': region, 'puuid': summoner['puuid']})


def rememberedAccount():
    """{'gameName', 'tagLine', 'region', 'puuid'} of the remembered account, or None"""
    saved = cfg.get(cfg.opggAccount)
    if not isinstance(saved, dict):
        return None
    account = {key: saved.get(key) for key in ('gameName', 'tagLine', 'region', 'puuid')}
    if (any(not isinstance(value, str) or not value for value in account.values())
            or account['region'] not in LOOKUP_REGIONS):
        return None
    return account


def lastLookupRegion():
    """the region of the last player lookup made with the client closed, or None"""
    region = cfg.get(cfg.opggLookupRegion)
    return region if region in LOOKUP_REGIONS else None


def setLastLookupRegion(region):
    region = region.lower()
    if region not in LOOKUP_REGIONS:
        raise ValueError("not an OP.GG region")
    cfg.set(cfg.opggLookupRegion, region)


# ---------------------------------------------------------------- requests

def _slot():
    """the semaphore of MAX_REQUESTS of the running event loop"""
    global _slots
    loop = asyncio.get_running_loop()
    if _slots is None or _slots[0] is not loop:
        _slots = loop, asyncio.Semaphore(MAX_REQUESTS)
    return _slots[1]


async def _post(payload):
    """
    Sends one JSON-RPC request the way opgg_history._fetch does (own session, no proxy,
    opgg_history.TIMEOUT): (HTTP status, decoded body or None when the status is not 200)
    """
    headers = {"Accept": "application/json, text/event-stream"}
    timeout = aiohttp.ClientTimeout(total=opgg_history.TIMEOUT)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(opgg_history.URL, json=payload, headers=headers,
                                proxy=None) as res:
            if res.status != 200:
                return res.status, None
            return res.status, await res.json(content_type=None)


def _failed(what, reason):
    """logs one line (the reason word only) and returns the OpggError to raise"""
    logger.warning(f"{what} failed: {reason}", TAG)
    return OpggError(reason)


async def _answer(tool, arguments):
    global _pausedUntil
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": tool, "arguments": {**arguments, "client_app": "Seraphine"}}}
    async with _slot():
        # checked inside the slot: a request that waited here while another one was
        # answered 403 / 429 is not sent
        if time.monotonic() < _pausedUntil:
            raise OpggError('Paused')
        status, body = await _post(payload)
        if status in (403, 429):
            _pausedUntil = time.monotonic() + PAUSE
            logger.warning(f"OP.GG answered HTTP {status}: no request for {PAUSE} s", TAG)
    if status != 200:
        raise _failed(tool, f"HTTP {status}")

    if not isinstance(body, dict):
        raise _failed(tool, 'BadAnswer')
    error = body.get('error')
    if error is not None:
        if isinstance(error, dict) and error.get('message') == "Summoner not found":
            raise PlayerNotFound()
        raise _failed(tool, 'RpcError')
    result = body.get('result')
    if not isinstance(result, dict):
        raise _failed(tool, 'BadAnswer')
    if result.get('isError'):
        raise _failed(tool, 'ToolError')
    text = next((c.get('text') for c in result.get('content') or []
                 if isinstance(c, dict) and c.get('type') == 'text'), None)
    if not text:
        raise _failed(tool, 'NoText')
    return opgg_history.parseText(text)


async def _call(tool, arguments):
    """
    One tool call: the parsed text of OP.GG's answer. Raises PlayerNotFound when OP.GG
    answers "Summoner not found" and OpggError for every other failure
    """
    try:
        return await _answer(tool, arguments)
    except (PlayerNotFound, OpggError):
        raise
    except Exception as e:
        raise _failed(tool, type(e).__name__) from None


def _converted(what, convert, *args):
    """convert(*args); an answer that does not have the expected shape raises OpggError"""
    try:
        return convert(*args)
    except Exception as e:
        raise _failed(what, type(e).__name__) from None


def _cacheKey(kind, region, gameName, tagLine):
    return kind, region, gameName.casefold(), tagLine.casefold()


def _cacheGet(key, limit=None):
    entry = _cache.get(key)
    if entry and time.monotonic() - entry[0] < CACHE_TTL and entry[2] == limit:
        return entry[1]
    return None


def _cachePut(key, value, limit=None):
    now = time.monotonic()
    for old in [k for k, entry in _cache.items() if now - entry[0] >= CACHE_TTL]:
        del _cache[old]
    _cache[key] = now, value, limit


def forget(playerId):
    """drops the cached profile and match list of that player"""
    parsed = parsePlayerId(playerId)
    if parsed is None:
        return
    own = parsed[0], parsed[1].casefold(), parsed[2].casefold()
    for region, gameName, tagLine in _aliases.pop(own, set()) | {own}:
        _cache.pop(('profile', region, gameName, tagLine), None)
        _cache.pop(('matches', region, gameName, tagLine), None)


def _checkedProfile(data):
    """the 'summoner' dict of a profile answer, with its Riot ID and OP.GG puuid present"""
    profile = data['data']['summoner']
    for key in ('game_name', 'tagline', 'puuid'):
        if not isinstance(profile[key], str) or not profile[key]:
            raise ValueError("incomplete profile")
    return profile


async def fetchProfile(region, gameName, tagLine, force=False):
    """
    The parsed OP.GG profile of a Riot ID (the 'summoner' dict of the answer; do not change
    it). 'game_name' and 'tagline' are the Riot ID as OP.GG writes it: build the player id
    from them. An answer of the last CACHE_TTL seconds is used again unless `force`; an
    answer that cannot be converted to the client's shapes is not kept and raises OpggError.
    Raises PlayerNotFound or OpggError
    """
    region = region.lower()
    key = _cacheKey('profile', region, gameName, tagLine)
    profile = None if force else _cacheGet(key)
    if profile is None:
        data = await _call(PROFILE_TOOL, {
            "game_name": gameName, "tag_line": tagLine, "region": region.upper(),
            "desired_output_fields": PROFILE_FIELDS})
        profile = _converted(PROFILE_TOOL, _checkedProfile, data)
        # an answer is kept only when it converts without an error
        _converted(PROFILE_TOOL, _player, region, profile)
        own = _cacheKey('profile', region, profile['game_name'], profile['tagline'])
        _cachePut(key, profile)
        _cachePut(own, profile)
        _aliases.setdefault(own[1:], set()).add(key[1:])
        _puuids[playerId(region, profile['game_name'], profile['tagline'])] = profile['puuid']
    return profile


async def _fetchMatches(region, gameName, tagLine, limit, force):
    """the raw game_history list of a player, cached like the profile"""
    key = _cacheKey('matches', region, gameName, tagLine)
    history = None if force else _cacheGet(key, limit)
    if history is None:
        data = await _call(MATCHES_TOOL, {
            "game_name": gameName, "tag_line": tagLine, "region": region.upper(),
            "limit": limit, "desired_output_fields": MATCHES_FIELDS})
        history = _converted(MATCHES_TOOL, lambda: list(data['data']['game_history']))
        _cachePut(key, history, limit)
    return history


def _aliasMatches(region, gameName, tagLine, profile):
    """keeps the cached match list of a lookup also under the profile's own Riot ID"""
    entry = _cache.get(_cacheKey('matches', region, gameName, tagLine))
    own = _cacheKey('matches', region, profile['game_name'], profile['tagline'])
    if entry is not None and (own not in _cache or _cache[own][0] < entry[0]):
        _cache[own] = entry


async def _matchesOrNone(region, gameName, tagLine, limit, force):
    try:
        return await _fetchMatches(region, gameName, tagLine, limit, force)
    except (OpggError, PlayerNotFound):
        # the page is painted from the profile alone
        return None


async def fetchPlayer(region, gameName, tagLine, limit=20, force=False):
    """
    Profile and newest `limit` (5 to 20) games of a Riot ID, asked at the same time, in the
    client's shapes:

        {'summoner': the client's summoner dict; its 'puuid' is the OP.GG player id built
                     from the profile's own name and tag,
         'rank': {'queueMap': {...}},
         'games': {'gameCount': n, 'games': [client match-list game, ...]}, newest first,
                  or None when the list request failed,
         'rows': {gameId: fields to put on the parsed row of that game},
         'skipped': number of listed games that could not be converted,
         'updatedAt': ms of OP.GG's last update of the profile, or None,
         'region': 'na', 'url': the player's OP.GG web page}

    Raises PlayerNotFound or OpggError when the profile cannot be loaded
    """
    if not 5 <= limit <= 20:
        raise ValueError("limit must be 5 to 20")
    region = region.lower()
    tasks = [asyncio.ensure_future(fetchProfile(region, gameName, tagLine, force)),
             asyncio.ensure_future(_matchesOrNone(region, gameName, tagLine, limit, force))]
    try:
        profile, history = await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        raise
    _aliasMatches(region, gameName, tagLine, profile)

    summoner, rank, updatedAt = _converted(PROFILE_TOOL, _player, region, profile)
    viewerId = summoner['puuid']
    result = {'summoner': summoner, 'rank': rank, 'games': None, 'rows': {}, 'skipped': 0,
              'updatedAt': updatedAt, 'region': region,
              'url': webUrl(region, summoner['gameName'], summoner['tagLine'])}
    if history is None:
        return result

    games = []
    for raw in history:
        try:
            game, row = _listGame(region, raw, viewerId)
        except Exception as e:
            # one bad game must not empty the page: left out and counted
            result['skipped'] += 1
            gameType = raw.get('game_type') if isinstance(raw, dict) else None
            logger.warning(f"a listed game was left out: {type(e).__name__} "
                           f"(game_type {str(gameType)[:30]})", TAG)
            continue
        games.append(game)
        result['rows'][game['gameId']] = row
        _createdAt[game['gameId']] = raw['created_at']
    result['games'] = {'gameCount': len(games), 'games': games}
    return result


async def fetchDetail(gameId, viewerId):
    """
    The full game of a listed game in the client's shape, plus 'opggScores'
    ({participantId: OP.GG's op_score}) and 'opggRanks' ({participantId: OP.GG's
    op_score_rank}), both None for a remake, and 'otherMode' (True, only for a game type
    that is neither in GAME_TYPES nor CUSTOM). `viewerId` is the OP.GG player id of the
    page's player: that participant's identity carries exactly this id. The raw answer is
    kept for the session once it was converted without an error. Raises OpggError when the
    game was not listed by fetchPlayer, the viewer's profile was not fetched, the request
    fails or the answer cannot be converted
    """
    parts = _gameIdParts(gameId)
    if parts is None or gameId not in _createdAt or _puuids.get(viewerId) is None:
        raise _failed(DETAIL_TOOL, 'NotListed')
    region, opggGameId = parts
    raw = _details.get(gameId)
    asked = raw is None
    if asked:
        data = await _call(DETAIL_TOOL, {
            "region": region.upper(), "game_id": opggGameId, "created_at": _createdAt[gameId],
            "desired_output_fields": DETAIL_FIELDS})
        raw = _converted(DETAIL_TOOL, lambda: data['data']['game_detail'])
    game = _converted(DETAIL_TOOL, _fullGame, region, raw, viewerId, _puuids[viewerId])
    if asked:
        # an answer is kept only when it converts without an error
        _details[gameId] = raw
        while len(_details) > DETAIL_CACHE_SIZE:
            _details.popitem(last=False)
    return game


# ---------------------------------------------------------------- conversion

def _number(value):
    """a number OP.GG must give; anything else makes the conversion of that answer fail"""
    if type(value) not in (int, float):
        raise TypeError("not a number")
    return value


def _tierDivision(info):
    """
    (tier, division) of an OP.GG tier dict: ('', '') without a tier; the division is a
    Roman numeral, '' from Master up
    """
    tier = (info or {}).get('tier')
    if tier is None:
        return '', ''
    if tier not in TIERS:
        raise ValueError("unknown tier")
    return tier, '' if tier in APEX else DIVISIONS[info['division']]


def _milliseconds(isoTime):
    return int(datetime.datetime.fromisoformat(isoTime).timestamp() * 1000)


def _entryOf(entries, gameType):
    """the entry of one ranked queue in a list of {'game_type', ...}, {} when absent"""
    return next((e for e in entries or [] if e.get('game_type') == gameType), {})


def _previousSeason(seasons, currentId):
    """
    The newest entry before the current season in a list of {'season_id', ...}: the one
    with the largest season_id below `currentId`, or with the largest of all when the
    profile gives no current season id (None); {} when there is none. OP.GG gives every
    season and split its own id, and a newer one a larger id. It leaves out a season in
    which the player had no rank, so this entry can be older than last season
    """
    older = [s for s in seasons or []
             if currentId is None or _number(s['season_id']) < currentId]
    return max(older, key=lambda s: _number(s['season_id']), default={})


def _now():
    """the current time; the tests replace this function"""
    return datetime.datetime.now(datetime.timezone.utc)


def _recordedAt(info):
    """
    The time OP.GG recorded a rank_info (its created_at), or None when it has no usable
    one: no text, no ISO time, or a time without a UTC offset
    """
    created = (info or {}).get('created_at')
    if not isinstance(created, str):
        return None
    try:
        recorded = datetime.datetime.fromisoformat(created)
    except ValueError:
        return None
    return None if recorded.utcoffset() is None else recorded


def _lastSeasonRank(entries, gameType):
    """
    The rank_info of one ranked queue in the rank_entries of _previousSeason's entry when
    OP.GG recorded it at most LAST_SEASON_DAYS days ago, else None: an older rank is that
    of a season before last season. A rank_info without a usable created_at counts as no
    rank
    """
    info = _entryOf(entries, gameType).get('rank_info')
    recorded = _recordedAt(info)
    if recorded is None or _now() - recorded > datetime.timedelta(days=LAST_SEASON_DAYS):
        return None
    return info


def _player(region, profile):
    """OP.GG profile -> (the client's summoner dict, ranked stats, updatedAt in ms or None)"""
    gameName, tagLine = profile['game_name'], profile['tagline']
    summoner = {
        'gameName': gameName,
        'tagLine': tagLine,
        'puuid': playerId(region, gameName, tagLine),
        'profileIconId': int(_ICON.search(profile['profile_image_url']).group(1)),
        'summonerLevel': _number(profile['level']),
        'xpSinceLastLevel': 0,
        'xpUntilNextLevel': 1,
        'privacy': 'PUBLIC',
    }

    current = profile.get('current_season_high_tiers') or {}
    highs = current.get('rank_entries')
    previousEntries = _previousSeason(profile.get('previous_season_tiers'),
                                      current.get('season_id')).get('rank_entries')
    queueMap = {}
    for gameType, queue in RANK_QUEUES.items():
        stat = _entryOf(profile.get('league_stats'), gameType)
        info = stat.get('tier_info') or {}
        tier, division = _tierDivision(info)
        high = _entryOf(highs, gameType).get('high_rank_info') or {}
        highestTier, highestDivision = _tierDivision(high)
        previousTier, previousDivision = _tierDivision(_lastSeasonRank(previousEntries, gameType))
        entry = {
            'tier': tier, 'division': division,
            'leaguePoints': info.get('lp') or 0,
            'wins': stat.get('win') or 0, 'losses': stat.get('lose') or 0,
            'highestTier': highestTier, 'highestDivision': highestDivision,
            'previousSeasonEndTier': previousTier,
            'previousSeasonEndDivision': previousDivision,
        }
        for key in ('leaguePoints', 'wins', 'losses'):
            if type(entry[key]) is not int:
                raise TypeError("not an int")
        if highestTier and type(high.get('lp')) is int:
            entry['highestLp'] = high['lp']
        queueMap[queue] = entry

    updatedAt = profile.get('updated_at')
    return summoner, {'queueMap': queueMap}, None if updatedAt is None else _milliseconds(updatedAt)


def _queueAndMap(raw):
    """(queueId, mapId, otherMode) of an OP.GG game"""
    gameType = raw['game_type']
    if gameType in GAME_TYPES:
        return GAME_TYPES[gameType] + (False,)
    return 0, GAME_MAPS.get(raw.get('game_map'), -1), gameType != 'CUSTOM'


def _gameHeader(region, raw):
    """the top-level fields of a client game that a list row and a full game share"""
    if not isinstance(raw['id'], str) or not raw['id']:
        raise TypeError("not a game id")
    length = _number(raw['game_length_second'])
    ended = datetime.datetime.fromisoformat(raw['created_at']).timestamp()
    queueId, mapId, otherMode = _queueAndMap(raw)
    return {
        'gameId': f"{PREFIX}{region}:{raw['id']}",
        # created_at is the end of the game
        'gameCreation': int((ended - length) * 1000),
        'gameDuration': int(length),
        'queueId': queueId,
        'mapId': mapId,
        'gameType': 'MATCHED_GAME',
    }, otherMode


def _remake(part):
    result = part['stats']['result']
    if result not in ('WIN', 'LOSE', 'UNKNOWN'):
        raise ValueError("unknown result")
    return result == 'UNKNOWN'


def _participant(part, participantId, teamId):
    """one OP.GG participant -> the client's participant (match-v4 shape)"""
    source = part['stats']
    remake = _remake(part)
    items = [_number(item) for item in part['items']]
    if len(items) > 6:
        raise ValueError("more than six items")
    rune = part.get('rune') or {}
    position = POSITIONS.get(part.get('position'))
    lane, role = TIMELINES[position]
    stats = {
        'champLevel': _number(source['champion_level']),
        'kills': _number(source['kill']),
        'deaths': _number(source['death']),
        'assists': _number(source['assist']),
        'totalMinionsKilled': _number(source['minion_kill']),
        'neutralMinionsKilled': _number(source['neutral_minion_kill']),
        'goldEarned': _number(source['gold_earned']),
        'totalDamageDealtToChampions': _number(source['total_damage_dealt_to_champions']),
        'perk0': rune.get('primary_rune_id') or 0,
        'perkPrimaryStyle': rune.get('primary_page_id') or 0,
        'perkSubStyle': rune.get('secondary_page_id') or 0,
        'win': source['result'] == 'WIN',
        'gameEndedInEarlySurrender': remake,
        'teamEarlySurrendered': remake,
    }
    # empty slots are not in items[]; the trinket slot (item6) is never given
    for slot in range(7):
        stats[f'item{slot}'] = items[slot] if slot < len(items) else 0
    for key, name in (('totalDamageTaken', 'total_damage_taken'),
                      ('largestMultiKill', 'largest_multi_kill'),
                      ('visionWardsBoughtInGame', 'vision_wards_bought_in_game'),
                      ('wardsPlaced', 'ward_place')):
        if source.get(name) is not None:
            stats[key] = _number(source[name])
    spell1Id, spell2Id = part['spells']
    return {
        'participantId': participantId,
        'teamId': teamId,
        'championId': _number(part['champion_id']),
        'spell1Id': _number(spell1Id),
        'spell2Id': _number(spell2Id),
        'stats': stats,
        'timeline': {'lane': lane, 'role': role},
    }


def _listGame(region, raw, viewerId):
    """one row of OP.GG's match list -> (client match-list game, row fields)"""
    game, otherMode = _gameHeader(region, raw)
    part = raw['participants'][0]
    source = part['stats']
    position = POSITIONS.get(part.get('position'))
    # Arena teams have other keys: the row is put on the blue side
    teamId = TEAM_IDS.get(part['team_key'], 100)
    # the id the full game gives this player when every position of the team is known
    participantId = 0
    if position is not None:
        participantId = POSITION_ORDER.index(position) + (1 if teamId == 100 else 6)
    game['participants'] = [_participant(part, participantId, teamId)]
    summoner = part.get('summoner') or {}
    game['participantIdentities'] = [{'participantId': participantId, 'player': {
        'puuid': viewerId, 'gameName': summoner.get('game_name') or '',
        'tagLine': summoner.get('tagline') or ''}}]

    stats = game['participants'][0]['stats']
    team = next(t for t in raw['teams'] if t['key'] == part['team_key'])
    teamKills = _number(team['game_stat']['champion_kill'])
    rank = _number(source['op_score_rank'])
    scored = not stats['gameEndedInEarlySurrender'] and rank != 0
    row = {
        'source': 'opgg',
        'junglePosition': position,
        'avgRankChecked': True,
        'laningChecked': True,
        'opScore': _number(source['op_score']) if scored else None,
        'scoreRank': rank if scored else None,
        'scorePlayers': 10,
        # an Arena game has no kill participation, as on a page from the client
        'kp': (None if game['queueId'] in ARENA_QUEUES
               else (stats['kills'] + stats['assists']) / max(teamKills, 1)),
        # the best score of the game: MVP on the winning side, SVP on the losing side
        'badge': ('MVP' if stats['win'] else 'SVP') if scored and rank == 1 else None,
    }
    average = raw.get('average_tier_info') or {}
    if average.get('tier') in TIERS:
        tier, division = _tierDivision(average)
        row['avgRank'] = {'tier': tier, 'division': division, 'source': 'opgg'}
    if otherMode:
        row['otherMode'] = True
    return game, row


def _teamOrder(parts):
    """
    A team's participants in the order of their ids: Top, Jungle, Mid, Bot, Support when
    every position is known and no two are the same, else OP.GG's order
    """
    positions = [POSITIONS.get(part.get('position')) for part in parts]
    if None in positions or len(set(positions)) != len(positions):
        return list(parts)
    return [part for _, part in sorted(zip(positions, parts),
                                       key=lambda pair: POSITION_ORDER.index(pair[0]))]


def _fullGame(region, raw, viewerId, viewerPuuid):
    """
    OP.GG full game -> the client's full game (match-v4 shape) plus 'opggScores',
    'opggRanks' and, for an unknown mode, 'otherMode'
    """
    game, otherMode = _gameHeader(region, raw)
    game.update(teams=[], participants=[], participantIdentities=[])
    scores, ranks = {}, {}
    remake = viewerSeen = False
    for team in sorted(raw['teams'], key=lambda t: TEAM_IDS[t['key']]):
        teamId = TEAM_IDS[team['key']]
        stat = team['game_stat']
        game['teams'].append({
            'teamId': teamId,
            'win': 'Win' if stat['is_win'] else 'Fail',
            'bans': [{'championId': championId, 'pickTurn': turn + 1}
                     for turn, championId in enumerate(team.get('banned_champions') or [])],
            'baronKills': stat.get('baron_kill') or 0,
            'dragonKills': stat.get('dragon_kill') or 0,
            'riftHeraldKills': stat.get('rift_herald_kill') or 0,
            'hordeKills': stat.get('horde_kill') or 0,
            'towerKills': stat.get('tower_kill') or 0,
            'inhibitorKills': stat.get('inhibitor_kill') or 0,
        })
        for part in _teamOrder(team['participants']):
            participantId = len(game['participants']) + 1
            game['participants'].append(_participant(part, participantId, teamId))
            remake = remake or _remake(part)
            scores[participantId] = _number(part['stats']['op_score'])
            # as OP.GG gives it: the scoreboard uses the ranks only when they are 1 to N
            ranks[participantId] = part['stats'].get('op_score_rank')

            summoner = part.get('summoner') or {}
            gameName, tagLine = summoner.get('game_name'), summoner.get('tagline')
            if not gameName or not tagLine:
                player = {'puuid': BOT_PUUID, 'gameName': '', 'tagLine': '', 'summonerId': 0}
            else:
                isViewer = summoner.get('puuid') == viewerPuuid
                viewerSeen = viewerSeen or isViewer
                player = {'puuid': viewerId if isViewer else playerId(region, gameName, tagLine),
                          'gameName': gameName, 'tagLine': tagLine, 'summonerId': participantId}
            player['profileIcon'] = DEFAULT_ICON
            game['participantIdentities'].append({'participantId': participantId,
                                                  'player': player})
    if not viewerSeen:
        raise ValueError("the viewed player is not in this game")
    for participant in game['participants']:
        participant['stats']['teamEarlySurrendered'] = remake
        participant['stats']['gameEndedInEarlySurrender'] = remake
    game['opggScores'] = None if remake else scores
    game['opggRanks'] = None if remake else ranks
    if otherMode:
        game['otherMode'] = True
    return game


def seasonStats(game, row):
    """
    One converted list game and its row fields (fetchPlayer's 'games' and 'rows') -> the
    keys of season_stats.rawSgpGameStats, for the season views. What OP.GG does not give is
    None: vision, wards killed, lane opponent, lane lead, damage share, game version and the
    multi-kill counts. The row of an Arena game has no kill participation, as in
    rawSgpGameStats. A game without a queue (custom or unknown mode) counts as custom.
    None when `game` has no participant or `row` is empty
    """
    if not row or not game.get('participants'):
        return None
    me = game['participants'][0]
    stats = me['stats']
    player = game['participantIdentities'][0]['player']
    return {
        'championId': me['championId'],
        'teamId': me['teamId'],
        'damage': stats['totalDamageDealtToChampions'],
        'gold': stats['goldEarned'],
        'cs': stats['totalMinionsKilled'] + stats['neutralMinionsKilled'],
        'vision': None,
        'doubleKills': None,
        'tripleKills': None,
        'quadraKills': None,
        'pentaKills': None,
        'wardsPlaced': stats.get('wardsPlaced'),
        'wardsKilled': None,
        'controlWards': stats.get('visionWardsBoughtInGame'),
        'position': row['junglePosition'],
        'filterParticipants': [{'puuid': player['puuid'], 'championId': me['championId'],
                                'name': player['gameName'], 'tagLine': player['tagLine']}],
        'custom': game['queueId'] == 0,
        'mapId': game['mapId'],
        'opponentId': None,
        'laneLead': None,
        'score': row['opScore'],
        'damageShare': None,
        'gameId': game['gameId'],
        'queueId': game['queueId'],
        'timeStamp': game['gameCreation'],
        'version': None,
        'kills': stats['kills'],
        'deaths': stats['deaths'],
        'assists': stats['assists'],
        'win': stats['win'],
        'remake': stats['gameEndedInEarlySurrender'],
        'durationSecs': game['gameDuration'],
        'kp': row['kp'],
    }
