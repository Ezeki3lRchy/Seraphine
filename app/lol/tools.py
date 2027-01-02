"""Async orchestrators of the data layer: they tie connector calls into per-player and per-game
results (summoner data, ally / enemy / lobby / gameflow game info, SGP history, build data). The
helpers they use live in formatting / payloads / scoring / champ_select and are re-exported here."""
import time
import traceback

import asyncio

from .batch import fetchIndexed, gatherOrCancel
from .exceptions import SummonerRankInfoNotFound
from .static_source import StaticDataError
from .premade import isArena
from .player_rating import rateMatch
from .rating_sources import detailRatings, rowRating
from .history_filter import sgpHistoryParticipants
from .jungle import (SMITE_SPELL_ID, isAnalyzableGame, isJungleGame, jungleSample,
                     aggregateJungle)
from .chat_reveal import (hiddenPlayers, isHiddenSlot, mergeHiddenTeammates, pairHiddenSlots,
                          revealSlots, revealStats)
from .match_build import (parseGameBuilds, buildItemIds, hasBuildEvents, participantIdsByPuuid,
                          remapTimelineParticipants, statPerksFromSummary,
                          parseTimelineSeries, parseTimelineEvents, timelineCoversDetail,
                          mergeTimelineRecaps)
from ..common.config import cfg
from ..common.logger import logger
from ..lol.connector import connector
from . import opscore as opscoreModel
from .formatting import (
    SERVERS_NAME as SERVERS_NAME,
    SERVERS_SUBSET as SERVERS_SUBSET,
    ToolsTranslator as ToolsTranslator,
    translateTier as translateTier,
    timeStampToStr as timeStampToStr,
    timeStampToShortStr as timeStampToShortStr,
    secsToStr as secsToStr,
    getPositionKey as getPositionKey,
    translatePositionKey as translatePositionKey,
)
from .payloads import (
    getTeammates as getTeammates,
    getRecentChampions as getRecentChampions,
    parseRankInfo as parseRankInfo,
    parseRankInfoFromSGP as parseRankInfoFromSGP,
    parseDetailRankInfo as parseDetailRankInfo,
    visibleEnemies as visibleEnemies,
    splitCustomLobbyTeams as splitCustomLobbyTeams,
    parseSummonerOrder as parseSummonerOrder,
    sortedSummonersByGameRole as sortedSummonersByGameRole,
    getAllyOrderByGameRole as getAllyOrderByGameRole,
    getTeamColor as getTeamColor,
    separateTeams as separateTeams,
    mergeQueuePage as mergeQueuePage,
    getTeammatesFromSGPGame as getTeammatesFromSGPGame,
    getNameTagLineFromGame as getNameTagLineFromGame,
)
from .scoring import (
    cancelledMatch,
    GAME_SCORE_WEIGHTS as GAME_SCORE_WEIGHTS,
    OP_SCORE_SLOPE as OP_SCORE_SLOPE,
    OP_SCORE_OFFSET as OP_SCORE_OFFSET,
    opScore as opScore,
    scoreGameParticipants as scoreGameParticipants,
    _pickScore as _pickScore,
    lcuDetailPlayers as lcuDetailPlayers,
    getGameScoreFromLcuDetail as getGameScoreFromLcuDetail,
    getGameScoreFromSgpGame as getGameScoreFromSgpGame,
    summarizeGames as summarizeGames,
    MAIN_CHAMPION_POINTS as MAIN_CHAMPION_POINTS,
    MAIN_CHAMPION_SHARE as MAIN_CHAMPION_SHARE,
    MAIN_CHAMPION_MIN_GAMES as MAIN_CHAMPION_MIN_GAMES,
    STREAK_MIN as STREAK_MIN,
    playerInsights as playerInsights,
)
from .champ_select import (
    ChampionSelection as ChampionSelection,
    autoSwap as autoSwap,
    autoTrade as autoTrade,
    showOpggBuild as showOpggBuild,
    autoPick as autoPick,
    autoComplete as autoComplete,
    autoBan as autoBan,
    autoShow as autoShow,
    rollAndSwapBack as rollAndSwapBack,
    fixLCUWindowViaExe as fixLCUWindowViaExe,
)

TAG = "Tools"


async def getRecentTeammates(games, puuid, details=None, onGame=None):
    """
    @param details: 与 games 对齐的完整对局 (attachGameScores 的返回值, 失败处为 None);
        有就直接复用, 只为缺的局补拉
    """
    if details is None or len(details) != len(games):
        details = [None] * len(games)
    details = list(details)

    async def recover(i):
        game = games[i]
        details[i] = await connector.getGameDetailByGameId(game['gameId'])
        if onGame is not None:
            players = _lcuParticipants(details[i])
            if players:
                game['filterParticipants'] = players
                onGame(game)

    await asyncio.gather(*(recover(i) for i, detail in enumerate(details) if detail is None))

    summoners = {}
    iconIds = {}

    for game in details:
        teammates = getTeammates(game, puuid)

        for p in teammates['summoners']:
            if p['summonerId'] == 0:
                continue

            if p['puuid'] not in summoners:
                iconIds[p['puuid']] = p['icon']
                summoners[p['puuid']] = {
                    "name": p['name'], 'tagLine': p.get('tagLine', ''), 'icon': None,
                    "total": 0, "wins": 0, "losses": 0, "puuid": p["puuid"]}

            summoners[p['puuid']]['total'] += 1

            if not teammates['remake']:
                if teammates['win']:
                    summoners[p['puuid']]['wins'] += 1
                else:
                    summoners[p['puuid']]['losses'] += 1

    ret = {"puuid": puuid, "summoners": [
        item for item in summoners.values()]}

    ret['summoners'] = sorted(ret['summoners'],
                              key=lambda x: x['total'], reverse=True)[:5]

    # 只为显示的人取头像, 同一头像只取一次 (getProfileIcon 并发写同一文件会冲突)
    uniqueIconIds = list(dict.fromkeys(iconIds[s['puuid']] for s in ret['summoners']))
    icons = dict(zip(uniqueIconIds, await asyncio.gather(
        *[connector.getProfileIcon(iconId) for iconId in uniqueIconIds])))
    for s in ret['summoners']:
        s['icon'] = icons[iconIds[s['puuid']]]

    return ret


async def parseSummonerData(summoner, rankTask, gameTask):
    iconId = summoner['profileIconId']
    icon = await connector.getProfileIcon(iconId)
    level = summoner['summonerLevel']
    xpSinceLastLevel = summoner['xpSinceLastLevel']
    xpUntilNextLevel = summoner['xpUntilNextLevel']

    try:
        gamesInfo = await gameTask
    except asyncio.CancelledError:
        raise
    except BaseException as e:  # the app's own exceptions (app/lol/exceptions.py) subclass BaseException
        logger.warning(f"parseSummonerData: games unavailable: {type(e).__name__}", TAG)
        champions = []
        games = {}
    else:
        games = {
            "gameCount": gamesInfo["gameCount"],
            "wins": 0,
            "losses": 0,
            "kills": 0,
            "deaths": 0,
            "assists": 0,
            "games": [],
        }
        for info in await parseGamesDataConcurrently(gamesInfo["games"]):
            if time.time() - info["timeStamp"] / 1000 > 60 * 60 * 24 * 365:
                continue
            if not info["remake"] and info["queueId"] != 0:
                games["kills"] += info["kills"]
                games["deaths"] += info["deaths"]
                games["assists"] += info["assists"]
                if info["win"]:
                    games["wins"] += 1
                else:
                    games["losses"] += 1
            games["games"].append(info)

        # MVP / SVP / 名次 / 参团率与每局 10 名玩家来自完整对局 (每局一个请求), 由生涯页在
        # 战绩行显示后补 (attachCareerDetails), 不让页面等这些请求
        champions = getRecentChampions(games['games'])

    try:
        rankInfo = await rankTask
    except SummonerRankInfoNotFound:
        rankInfo = {}

    return {
        'name': summoner.get("gameName") or summoner['displayName'],
        'icon': icon,
        'iconId': iconId,
        'level': level,
        'xpSinceLastLevel': xpSinceLastLevel,
        'xpUntilNextLevel': xpUntilNextLevel,
        'puuid': summoner['puuid'],
        'rankInfo': rankInfo,
        'games': games,
        'champions': champions,
        'isPublic': summoner['privacy'] == "PUBLIC",
        'tagLine': summoner.get("tagLine"),
    }


def _premadeTeams(game):
    """SGP includes PUUIDs directly. LCU joins them by participant ID, not list order.
    A single-player LCU match list entry has no teammates to infer from.
    """
    participants = game.get('participants', [])
    if len(participants) < 2 or isArena(game):
        return {}
    identities = {i['participantId']: i.get('player', {}).get('puuid')
                  for i in game.get('participantIdentities', []) if 'participantId' in i}
    teams = {}
    for p in participants:
        puuid = p.get('puuid') or identities.get(p.get('participantId'))
        teamId = p.get('teamId')
        if puuid and teamId is not None:
            teams.setdefault(teamId, []).append(puuid)
    return teams


async def parseGameData(game):
    timeStamp = game["gameCreation"]  # 毫秒级时间戳
    time = timeStampToStr(game['gameCreation'])
    shortTime = timeStampToShortStr(game['gameCreation'])
    gameId = game['gameId']
    duration = secsToStr(game['gameDuration'])
    queueId = game['queueId']

    nameAndMap = connector.manager.getNameMapByQueueId(queueId)
    modeName = nameAndMap['name']

    if queueId != 0:
        mapName = nameAndMap['map']
    else:
        mapName = connector.manager.getMapNameById(game['mapId'])

    participant = game['participants'][0]
    championId = participant['championId']
    championIcon = await connector.getChampionIcon(championId)
    spell1Id = participant['spell1Id']
    spell2Id = participant['spell2Id']
    spell1Icon = await connector.getSummonerSpellIcon(spell1Id)
    spell2Icon = await connector.getSummonerSpellIcon(spell2Id)
    stats = participant['stats']

    champLevel = stats['champLevel']
    kills = stats['kills']
    deaths = stats['deaths']
    assists = stats['assists']
    itemIds = [
        stats['item0'],
        stats['item1'],
        stats['item2'],
        stats['item3'],
        stats['item4'],
        stats['item5'],
        stats['item6'],
    ]

    itemIcons = [await connector.getItemIcon(itemId) for itemId in itemIds]
    runeId = stats['perk0']
    runeIcon = await connector.getRuneIcon(runeId)

    cs = stats['totalMinionsKilled'] + stats['neutralMinionsKilled']
    gold = stats['goldEarned']
    damage = stats.get('totalDamageDealtToChampions', 0)
    visionScore = stats.get('visionScore', 0)
    multiKill = stats.get('largestMultiKill', 0)
    remake = stats['gameEndedInEarlySurrender']
    win = stats['win']

    timeline = participant['timeline']
    positionKey = getPositionKey(queueId, timeline['lane'], timeline['role'])
    position = translatePositionKey(positionKey)

    return {
        'queueId': queueId,
        'gameId': gameId,
        'premadeTeams': _premadeTeams(game),
        'time': time,
        'shortTime': shortTime,
        'name': modeName,
        'map': mapName,
        'mapId': game['mapId'],
        'duration': duration,
        'durationSecs': game['gameDuration'],
        'remake': remake,
        'teamEarlySurrendered': stats.get('teamEarlySurrendered', False),
        'win': win,
        'championId': championId,
        'championIcon': championIcon,
        # jungle pathing: the timeline of this game is read with this source's participant ids;
        # the local client has no reliable position (Akari: none)
        'source': 'lcu',
        'participantId': participant['participantId'],
        'teamId': participant['teamId'],
        'spellIds': [spell1Id, spell2Id],
        'junglePosition': None,
        'gameType': game['gameType'],
        'endOfGameResult': game.get('endOfGameResult'),
        'spell1Icon': spell1Icon,
        'spell2Icon': spell2Icon,
        'champLevel': champLevel,
        'kills': kills,
        'deaths': deaths,
        'assists': assists,
        'itemIcons': itemIcons,
        'itemIds': itemIds,
        'runeIcon': runeIcon,
        'cs': cs,
        'gold': gold,
        'damage': damage,
        'visionScore': visionScore,
        'multiKill': multiKill,
        'gameMode': game.get('gameMode'),
        'timeStamp': timeStamp,
        'position': position,
        'positionKey': positionKey,
    }


def detailRankInfo(rankStats, queueId):
    """
    对局详情表一名玩家的段位 (tierKey, tier, division, lp, rankIcon), 按本局队列取对应段位;
    数据异常时返回 None (该玩家不显示段位, 不影响整张表)
    """
    try:
        rank = rankStats.get('queueMap') or {}

        if queueId == 1700 and 'CHERRY' in rank:
            return "", "", "", rank['CHERRY'].get('ratedRating', ''), ""

        rankInfo = rank.get({440: 'RANKED_FLEX_SR', 710: 'RANKED_PREMADE_5x5'}.get(
            queueId, 'RANKED_SOLO_5x5')) or {}
        tier = rankInfo.get('tier') or ''
        division = rankInfo.get('division') or ''
        lp = rankInfo.get('leaguePoints', '')

        if tier in ('', 'NONE', 'UNRANKED'):
            return "", "", "", lp, 'app/resource/images/unranked.png'

        return (tier, translateTier(tier, True), '' if division == 'NA' else division, lp,
                f'app/resource/images/{tier.lower()}.png')
    except Exception as e:
        logger.warning(f"detailRankInfo: bad rank data: {type(e).__name__}", TAG)
        return None


_BOT_PUUID = '00000000-0000-0000-0000-000000000000'


async def _detailResources(game, *, overview=False):
    """Fetch each resource once per expansion, within the LCU connection limit."""
    async def optionalRune(key):
        try:
            return await connector.getRuneIcon(key)
        except Exception:
            return None

    puuids = [p['player']['puuid'] for p in game['participantIdentities']
              if p['player']['puuid'] != _BOT_PUUID]
    if overview:
        # Two-team rows navigate by puuid. Only Arena's name buttons use privacy.
        puuids = []
    players = game['participants']
    bans = [ban['championId'] for team in game['teams'] for ban in team['bans']]
    return await fetchIndexed(
        (connector.getSummonerByPuuid, puuids),
        (connector.getRankedStatsByPuuidQuietly, puuids),
        (connector.getChampionIcon, bans + [p['championId'] for p in players]),
        (connector.getSummonerSpellIcon, (p[k] for p in players for k in ('spell1Id', 'spell2Id'))),
        (connector.getRuneIcon, (p['stats']['perk0'] for p in players)),
        (optionalRune, (p['stats'].get('perkSubStyle') or 0 for p in players)),
        (connector.getItemIcon, (p['stats'][f'item{i}'] for p in players for i in range(7))),
    )


async def fillDetailRanks(game, onRank):
    """Fill optional ranks after the two-team scoreboard is visible."""
    if not game or game["queueId"] == 1700:
        return
    players = [s for team in game["teams"].values() for s in team["summoners"]
               if s.get("puuid") and s["puuid"] != _BOT_PUUID]
    if not players:
        return
    ranks, = await fetchIndexed((connector.getRankedStatsByPuuidQuietly,
                                (s["puuid"] for s in players)))
    for player in players:
        stats = ranks.get(player["puuid"])
        rank = detailRankInfo(stats, game["queueId"]) if stats else None
        if rank:
            tierKey, tier, division, lp, rankIcon = rank
            player.update(rankInfo=True, tierKey=tierKey, tier=tier, division=division,
                          lp=lp, rankIcon=rankIcon)
    onRank()


async def parseGameDetailData(puuid, game, *, overview=False):
    queueId = game['queueId']
    mapId = game['mapId']

    names = connector.manager.getNameMapByQueueId(queueId)
    modeName = names['name']
    if queueId != 0:
        mapName = names['map']
    else:
        mapName = connector.manager.getMapNameById(mapId)

    def origTeam(teamId):
        return {
            'win': None,
            'bans': [],
            'baronKills': 0,
            'baronIcon': f"app/resource/images/baron-{teamId}.png",
            'dragonKills': 0,
            'dragonIcon': f'app/resource/images/dragon-{teamId}.png',
            'riftHeraldKills': 0,
            'riftHeraldIcon': f'app/resource/images/herald-{teamId}.png',
            'inhibitorKills': 0,
            'inhibitorIcon': f'app/resource/images/inhibitor-{teamId}.png',
            'hordeKills': 0,
            'towerKills': 0,
            'towerIcon': f'app/resource/images/tower-{teamId}.png',
            'kills': 0,
            'deaths': 0,
            'assists': 0,
            'gold': 0,
            'summoners': []
        }

    teams = {
        100: origTeam("100"),
        200: origTeam("200"),
        300: origTeam("100"),
        400: origTeam("200"),
        500: origTeam("100"),
        600: origTeam("200"),
        700: origTeam("100"),
        800: origTeam("200"),
    }

    cherryResult = None
    win = None
    overview = overview and queueId != 1700
    profiles, rankStats, champions, spells, runes, styles, items = await _detailResources(game, overview=overview)
    ranks = {p: detailRankInfo(r, queueId) for p, r in rankStats.items() if r}

    for team in game['teams']:
        teamId = team['teamId']

        if teamId == 0:
            teamId = 200

        teams[teamId]['win'] = team['win']
        teams[teamId]['bans'] = [
            champions[item['championId']]
            for item in team['bans']
        ]
        teams[teamId]['baronKills'] = team['baronKills']
        teams[teamId]['dragonKills'] = team['dragonKills']
        teams[teamId]['riftHeraldKills'] = team['riftHeraldKills']
        teams[teamId]['hordeKills'] = team['hordeKills']
        teams[teamId]['towerKills'] = team['towerKills']
        teams[teamId]['inhibitorKills'] = team['inhibitorKills']

    for participant in game['participantIdentities']:
        participantId = participant['participantId']
        summonerName = participant['player'].get(
            'gameName') or participant['player'].get('summonerName')  # 兼容外服
        tagLine = participant['player'].get('tagLine') or ''
        summonerPuuid = participant['player']['puuid']
        isCurrent = (summonerPuuid == puuid)

        isPublic = summonerPuuid == _BOT_PUUID or (
            None if overview else profiles[summonerPuuid].get("privacy") == "PUBLIC")

        for summoner in game['participants']:
            if summoner['participantId'] == participantId:
                stats = summoner['stats']

                if queueId != 1700:
                    subteamPlacement = None
                    tid = summoner['teamId']
                else:
                    subteamPlacement = stats['subteamPlacement']
                    tid = subteamPlacement * 100

                if isCurrent:
                    remake = stats['gameEndedInEarlySurrender']
                    win = stats['win']

                    if queueId == 1700:
                        cherryResult = subteamPlacement

                championId = summoner['championId']
                championIcon = champions[championId]

                spell1Id = summoner['spell1Id']
                spell1Icon = spells[spell1Id]
                spell2Id = summoner['spell2Id']
                spell2Icon = spells[spell2Id]

                kills = stats['kills']
                deaths = stats['deaths']
                assists = stats['assists']
                gold = stats['goldEarned']

                # 斗魂竞技场(1700) tid = subteamPlacement*100; 远端给出 0 或 >8 的
                # 异常 placement 时 tid 落在 teams(100..800) 之外, 跳过聚合避免 KeyError
                if tid in teams:
                    teams[tid]['kills'] += kills
                    teams[tid]['deaths'] += deaths
                    teams[tid]['assists'] += assists
                    teams[tid]['gold'] += gold

                runeIcon = runes[stats['perk0']]
                subStyleIcon = styles[stats.get('perkSubStyle') or 0]

                itemIds = [
                    stats['item0'],
                    stats['item1'],
                    stats['item2'],
                    stats['item3'],
                    stats['item4'],
                    stats['item5'],
                    stats['item6'],
                ]

                itemIcons = [items[itemId] for itemId in itemIds]

                # 详情表总是显示段位 (段位已在循环前并发取好, 取不到就不显示)
                rankInfo = ranks.get(summonerPuuid)
                getRankInfo = rankInfo is not None
                tierKey, tier, division, lp, rankIcon = rankInfo or ("", "", "", "", "")

                item = {
                    'summonerName': summonerName,
                    'tagLine': tagLine,
                    'puuid': summonerPuuid,
                    'isCurrent': isCurrent,
                    'championIcon': championIcon,
                    'rankInfo': getRankInfo,
                    'tier': tier,
                    'division': division,
                    'lp': lp,
                    'rankIcon': rankIcon,
                    'spell1Icon': spell1Icon,
                    'spell2Icon': spell2Icon,
                    'itemIcons': itemIcons,
                    'itemIds': itemIds,
                    'kills': kills,
                    'deaths': deaths,
                    'assists': assists,
                    'cs': stats['totalMinionsKilled'] + stats['neutralMinionsKilled'],
                    'gold': gold,
                    'runeIcon': runeIcon,
                    'champLevel': stats['champLevel'],
                    'demage': stats['totalDamageDealtToChampions'],
                    'subteamPlacement': subteamPlacement,
                    'isPublic': isPublic,
                    # OP.GG 风格详情表用
                    'participantId': participantId,
                    'tierKey': tierKey,
                    'subStyleIcon': subStyleIcon,
                    'damageTaken': stats.get('totalDamageTaken', 0),
                    'controlWards': stats.get('visionWardsBoughtInGame', 0),
                    'wardsPlaced': stats.get('wardsPlaced', 0),
                    'wardsKilled': stats.get('wardsKilled', 0),
                    'visionScore': stats.get('visionScore', 0),
                    'multiKill': stats.get('largestMultiKill', 0),
                }
                # 同 teams[tid] 聚合守卫: 异常 placement 的 tid 不在 teams 内则跳过
                if tid in teams:
                    teams[tid]['summoners'].append(item)

                break

    mapIcon = connector.manager.getMapIconByMapId(mapId, win)

    if win == None:
        return None

    # 评分 / 名次 / MVP SVP / 参团率 (与战绩页同一套评分); 斗魂竞技场不评
    players = lcuDetailPlayers(game)
    if players and not isArena(game):
        remake = cancelledMatch(game)
        modelRanks = None
        summary = {}
        if 'opggScores' in game:
            # an OP.GG game carries OP.GG's own scores and score ranks (None for a remake):
            # no model request
            modelScores = game['opggScores']
            modelRanks = game.get('opggRanks')
        else:
            try:
                modelScores = await opscoreModel.scoresForLcuDetail(game, onSummary=summary.update)
            except Exception:
                modelScores = None
        scores = scoreGameParticipants(players, modelScores, modelRanks)
        ratings = detailRatings(game, summary)
        for team in teams.values():
            for summoner in team['summoners']:
                result = scores.get(summoner['participantId'])
                if summoner['participantId'] in ratings:
                    summoner['rating'] = ratings[summoner['participantId']]
                if result:
                    summoner['score'] = result['score']
                    summoner['opScore'] = None if remake else result['opScore']
                    summoner['scoreRank'] = result['scoreRank']
                    summoner['kp'] = result['kp']
                    summoner['badge'] = None if remake else result['badge']

    return {
        'gameId': game['gameId'],
        'mapIcon': mapIcon,
        'gameCreation': timeStampToStr(game['gameCreation']),
        'gameDuration': secsToStr(game['gameDuration']),
        'durationSecs': game['gameDuration'],
        'modeName': modeName,
        'mapName': mapName,
        'queueId': queueId,
        'win': win,
        'cherryResult': cherryResult,
        'remake': remake,
        'teams': teams,
    }


def parseGames(games, targetId=0):
    f"""
    解析 Games 数据

    @param targetId: 需要查询的游戏模式, 不传则收集所有模式的数据
    @param games: 由 @see: {parseGameData} 获取到的games数据
    @return: hitGame, K, D, A, win, loss
    @rtype: tuple[list, int, int, int, int, int, int]
    """

    kills, deaths, assists, wins, losses = 0, 0, 0, 0, 0
    hitGames = []

    for game in games:
        if not targetId or game['queueId'] == targetId:
            hitGames.append(game)

            if not game['remake']:
                kills += game['kills']
                deaths += game['deaths']
                assists += game['assists']

                if game['win']:
                    wins += 1
                else:
                    losses += 1

    return hitGames, kills, deaths, assists, wins, losses


def _lcuParticipants(detail):
    """Extract identities and champions independently of the row's icon downloads."""
    if not detail:
        return []

    identities = {pi['participantId']: pi.get('player', {})
                  for pi in detail.get('participantIdentities', [])}

    players = []
    for p in detail.get('participants', []):
        player = identities.get(p.get('participantId'), {})
        players.append({
            'teamId': p.get('teamId') or 0,
            'championId': p.get('championId'),
            'name': player.get('gameName') or player.get('summonerName') or '',
            'tagLine': player.get('tagLine') or '',
            'puuid': player.get('puuid'),
            'participantId': p.get('participantId'),  # 对线得分 (laning.py) 用
            'spellIds': [p.get('spell1Id'), p.get('spell2Id')],
        })

    players.sort(key=lambda x: x['teamId'])
    return players


async def gameParticipantsFromLcuDetail(detail):
    """Build the Career row with a null pixmap for an unavailable icon."""
    players = _lcuParticipants(detail)
    for player in players:
        icon = await _quietly(connector.getChampionIcon(player['championId'] or 0), "game player icon")
        player['championIcon'] = icon or ''
    return players


async def _quietly(coro, what):
    """await coro; a failure becomes None (the app's own exceptions subclass BaseException)"""
    try:
        return await coro
    except (asyncio.CancelledError, KeyboardInterrupt, SystemExit, GeneratorExit):
        raise
    except BaseException as e:
        logger.warning(f"{what} failed: {type(e).__name__}", TAG)
        return None


def _applyCareerSummary(game, puuid, info, detail):
    """Use the ranked summary for this player without mixing SGP and LCU participant IDs."""
    if info.get('gameId', game['gameId']) != game['gameId'] or info.get('queueId', game['queueId']) != game['queueId']:
        return
    players = info.get('participants')
    if not isinstance(players, list) or any(not isinstance(p, dict) for p in players):
        return
    me = next((p for p in players if p.get('puuid') == puuid), None)
    if not me or me.get('championId', game['championId']) != game['championId']:
        return
    if me.get('teamPosition') in opscoreModel.POSITIONS:
        game['junglePosition'] = me['teamPosition']
    if not detail or not detail.get('participants'):
        game['filterParticipants'] = sgpHistoryParticipants(players)


async def attachGameScores(gamesInfo, puuid, onDetail=None, limit=None):
    """
    为 parseGameData 得到的每局补上 MVP / SVP 徽章, 评分排名与参团率
    (LCU 战绩列表只有自己的数据, 需逐局拉完整对局). 拉取失败的局不显示徽章.

    @param onDetail: 可选的 async onDetail(game, detail), 每局算完 (detail 失败为 None) 就调一次,
        界面可以逐行刷新; 它的异常只记日志
    @param limit: 同时在等完整对局的局数上限 (按 gamesInfo 顺序), None 为全部一起. LCU 请求排在
        connector.semaphore 后面: 一次全排进去, 换人时新的请求要等旧的排完
    @return: 与 gamesInfo 对齐的完整对局列表 (失败处为 None), 供调用方复用
    """
    # 排位局的模型评分要 Riot 对局服务器的 SUMMARY (LCU 详情缺字段), 与完整对局同时拉
    # (结果进 opscore 的缓存, 不走 LCU 的信号量); 其他局不发请求
    summaries = {
        game['gameId']: asyncio.ensure_future(
            _quietly(opscoreModel.getSummary(game['gameId']), "game summary"))
        for game in gamesInfo if game.get('queueId') in opscoreModel.MODEL_QUEUES}
    gate = asyncio.Semaphore(limit) if limit else None

    async def fetch(gameId):
        return await _quietly(connector.getGameDetailByGameIdQuietly(gameId), "game detail")

    async def one(game):
        if gate is None:
            detail = await fetch(game['gameId'])
        else:
            async with gate:
                detail = await fetch(game['gameId'])
        detail = detail if isinstance(detail, dict) else None

        summary = summaries.get(game['gameId'])
        info = await summary if summary is not None else None
        if not isinstance(info, dict) or info.get('gameId', game['gameId']) != game['gameId']:
            info = None
        if info and onDetail is not None:
            _applyCareerSummary(game, puuid, info, detail)
        model = None
        if info and detail and opscoreModel.matchesLcuDetail(info, detail):
            model = opscoreModel.scoreSummary(info, detail.get('queueId'))
        score = getGameScoreFromLcuDetail(detail, puuid, model)
        if score:
            if game.get('remake') or str(game.get('endOfGameResult') or '').startswith('Abort_'):
                score.update(badge=None, opScore=None)
            game.update(score)
        rating = rowRating(game, puuid, detail, info)
        if rating is not None:
            game['rating'] = rating

        if onDetail is not None:
            await _quietly(onDetail(game, detail), "attachGameScores onDetail")
        return detail

    try:
        return list(await asyncio.gather(*[one(game) for game in gamesInfo]))
    finally:
        # cancelled (another summoner opened): its summaries are not needed any more
        for summary in summaries.values():
            summary.cancel()


async def attachCareerDetails(games, puuid, onGame=None, limit=None):
    """
    生涯页第二阶段: 战绩行先按 LCU 战绩列表显示, 再逐局拉完整对局补上 MVP / SVP / 评分 /
    参团率 (attachGameScores) 与右侧的 10 名玩家 game['participants'] (取不到为 []);
    每补完一局调一次 onGame(game).

    @return: 与 games 对齐的完整对局 (失败处为 None), 近期队友复用
    """
    async def withPlayers(game, detail):
        game['puuid'] = puuid
        players = await _quietly(gameParticipantsFromLcuDetail(detail), "game players")
        game['participants'] = players or []
        if onGame is not None:
            onGame(game)

    return await attachGameScores(games, puuid, withPlayers, limit)


async def gatherProgressively(coros, onPartial=None, build=None):
    """
    与 asyncio.gather 相同 (按原顺序返回结果), 但每完成一个就把目前的结果交给 onPartial
    (未完成的位置为 None; 先经 build 加工). 冷启动时客户端逐个向服务器拉战绩, 一个人要
    两秒多, 这样面板可以每到一个人就先显示一个, 不用等最慢的那个.
    """
    results = [None] * len(coros)

    async def run(index, coro):
        results[index] = await coro
        if onPartial is not None:
            try:
                onPartial(build(list(results)) if build else list(results))
            except Exception as e:
                logger.error(f"partial update failed: {type(e).__name__}", TAG)

    await asyncio.gather(*[run(i, c) for i, c in enumerate(coros)])
    return results


def applyLastGameRelation(summoner, detail, currentSummonerId):
    """由该玩家上一局的完整对局判断上把和当前召唤师是队友还是对手 (fateFlag, 名字着色),
    以及上把用的英雄 (recentlyChampionName, 名字悬浮提示)"""
    if not detail:
        return

    try:
        teammates = getTeammates(detail, summoner['puuid'])
    except Exception as e:
        logger.warning(f"applyLastGameRelation failed: {type(e).__name__}", TAG)
        return

    if currentSummonerId in [t['summonerId'] for t in teammates['summoners']]:
        summoner['fateFlag'] = "ally"
    elif currentSummonerId in [t['summonerId'] for t in teammates['enemies']]:
        summoner['fateFlag'] = "enemy"

    championId = max(teammates.get('championId', -1), 0)  # 自定义对局等取不到时是 -1
    summoner['recentlyChampionName'] = connector.manager.champs.get(championId) or ""


def needsScores(summoner):
    """该玩家的近期对局里还有没算过 MVP / SVP 的 (LCU 战绩; SGP 战绩解析时已算好)
    最近一局没算过时, 上一局关系 (fateFlag) 也还没判断"""
    return any(game and 'scoreRank' not in game and not game.get('scoreChecked')
               for game in (summoner or {}).get('gamesInfo') or [])


async def attachSummonerScores(summoners):
    """
    对局信息页第二阶段: 面板先按基础战绩显示, 再为每名玩家近期对局补上 MVP / SVP / 名次 /
    参团率 (每局一个完整对局请求). 直接修改 gamesInfo 里的对局字典, 界面随后重画即可.
    取不到的局标记为已检查, 不会反复请求.
    """
    async def one(summoner):
        allGames = summoner.get('gamesInfo') or []
        games = [game for game in allGames
                 if game and 'scoreRank' not in game and not game.get('scoreChecked')]
        if not games:
            return

        details = await attachGameScores(games, summoner['puuid'])
        for game, detail in zip(games, details, strict=True):
            game['scoreChecked'] = True
            # Reuse the full games already fetched for scores, even if scoring was unavailable.
            if detail and not game.get('premadeTeams'):
                game['premadeTeams'] = _premadeTeams(detail)

        # 最近一局的完整对局顺便判断上把是不是队友 / 对手
        if allGames and games[0] is allGames[0] and summoner.get('relationTo'):
            applyLastGameRelation(summoner, details[0], summoner['relationTo'])

    await asyncio.gather(*[one(s) for s in summoners if s])


# Teammates join the chat room during the first seconds of champion select: pauses between two looks
CHAT_ROOM_WAITS = (.25, .25, .5, .5)


async def revealHiddenAllies(myTeam, currentPuuid, pairs=None):
    '''
    排位选人里 Riot 把队友标成 HIDDEN (summonerId 0), 原逻辑直接放弃这些槽位.
    这里用 Riot Client 聊天房名单 (connector.getChampSelectChatParticipants) 把
    他们补回来, 合并规则见 chat_reveal.mergeHiddenTeammates. 任何失败都退回原 myTeam.
    @param pairs: filled with ``{obfuscatedPuuid: puuid}`` once each hidden slot is tied to its player
    '''
    try:
        hidden = sum(isHiddenSlot(item) for item in myTeam)
        if not hidden:
            return myTeam

        pairs = {} if pairs is None else pairs
        for wait in (*(CHAT_ROOM_WAITS if connector.rcSess else ()), None):
            participants = await connector.getChampSelectChatParticipants()
            pairs.update(pairHiddenSlots(myTeam, participants, currentPuuid))
            if len(pairs) >= hidden or wait is None or len(hiddenPlayers(myTeam, participants, currentPuuid)) >= hidden:
                break
            await asyncio.sleep(wait)
        merged = mergeHiddenTeammates(revealSlots(myTeam, pairs), participants, currentPuuid)

        visible, revealed, synthesized, hiddenLeft = revealStats(merged)
        logger.critical(
            f"reveal-hidden: 可见 {visible}/揭示 {revealed}/合成 {synthesized}"
            f" (仍隐藏 {hiddenLeft}, 名单 {len(participants)})", TAG)
        return merged
    except Exception as e:
        # type, status and the stack frames (code only): the message can carry request
        # headers (aiohttp) or player data, so it is left out
        logger.error(
            f"reveal-hidden: merge failed, using original myTeam: {type(e).__name__}, "
            f"status={getattr(e, 'status', None)}\n"
            + "".join(traceback.format_tb(e.__traceback__)), TAG)
        return myTeam


async def fillRevealedSummonerIds(team):
    '''
    LCU 路径 (parseSummonerGameInfo) 按 summonerId 取数, 而揭示出来的槽位只有 puuid;
    这里用 /lol-summoner/v2/summoners/puuid/{puuid} 补上 summonerId. 补不上就保持 0,
    下游会像原来一样返回 None (该槽位不显示), 不影响其他人. 未揭示过的 team 是 no-op.
    '''
    async def fill(item):
        try:
            summoner = await connector.getSummonerByPuuid(item['puuid'])
            item['summonerId'] = summoner.get('summonerId') or 0
            item['summoner'] = summoner     # the record parseSummonerGameInfo would ask for again
        except Exception as e:
            logger.error(
                f"reveal-hidden: summonerId lookup failed: {type(e).__name__}, "
                f"status={getattr(e, 'status', None)}", TAG)

    tasks = [fill(item) for item in team
             if item.get('revealed') and not item.get('summonerId')]
    if tasks:
        await asyncio.gather(*tasks)


async def parseAllyGameInfo(session, currentSummonerId, useSGP=False, currentPuuid=None,
                            cache=None, onPartial=None, queueId=None, pairs=None):
    '''
    @param pairs: see revealHiddenAllies
    @param queueId: 这次选人的队列 (选人 session 里不一定有, 由调用方从 gameflow 取);
        战绩按它过滤, 见 historyQueueFilter
    @param cache: {puuid: summoner_dict} 同一次选人内复用; 队友陆续进入聊天房后重新解析时
        (见 MainWindow.__refreshHiddenAllies), 只为新揭示的队友发请求
    '''
    if cache is None:
        cache = {}

    queueFilter = historyQueueFilter(queueId)

    myTeam = session['myTeam']

    # 排位里被 Riot 隐藏的队友: 用 Riot Client 聊天房名单补回 (开关关则跳过)
    if cfg.get(cfg.revealHiddenTeammates):
        myTeam = await revealHiddenAllies(myTeam, currentPuuid, pairs)
    # the jungler's requests go first: the routes wait for that player's history
    myTeam = sorted(myTeam, key=lambda item: not isCurrentJungler(item))

    def cached(fetch):
        async def resolve(item):
            puuid = item.get('puuid')
            if puuid and cache.get(puuid):
                summoner = dict(cache[puuid])
                summoner['cellId'] = item.get('cellId')
                summoner['selectedPosition'] = item.get('selectedPosition')
                summoner['isJungler'] = isCurrentJungler(item)
                championId = item.get('championId') or 0
                if championId != summoner['championId']:
                    summoner['championId'] = championId
                    summoner['icon'] = await connector.getChampionIcon(championId)
                return summoner

            summoner = await fetch(item, queueFilter, currentSummonerId)
            if summoner and summoner.get('puuid'):
                cache[summoner['puuid']] = summoner
            return summoner

        return resolve

    async def fromClient(item, *args):
        await fillRevealedSummonerIds([item])
        return await parseSummonerGameInfo(item, *args)

    def build(summoners):
        summoners = [summoner for summoner in summoners if summoner]

        # 按照楼层排序
        summoners = sorted(
            summoners, key=lambda x: x["cellId"])

        champions = {summoner['summonerId']: summoner['championId']
                     for summoner in summoners}
        order = [summoner['summonerId'] for summoner in summoners]

        return {'summoners': summoners, 'champions': champions, 'order': order,
                "isAram": session.get('benchEnabled', False)}

    if useSGP and connector.isInTencent():
        # 如果是国服就优先尝试 SGP
        try:
            resolve = cached(getSummonerGamesInfoViaSGP)
            summoners = await gatherProgressively(
                [resolve(item) for item in myTeam], onPartial, build)
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # the app's own exceptions (app/lol/exceptions.py) subclass BaseException
            logger.warning(
                f"parseAllyGameInfo: SGP failed, falling back to LCU: {type(e).__name__}, status={getattr(e, 'status', None)}", TAG)
            resolve = cached(fromClient)
            summoners = await gatherProgressively(
                [resolve(item) for item in myTeam], onPartial, build)

    else:
        resolve = cached(fromClient)
        summoners = await gatherProgressively(
                [resolve(item) for item in myTeam], onPartial, build)

    return build(summoners)


async def parseEnemyChampSelectInfo(session, currentSummonerId, useSGP=False, cache=None,
                                    onPartial=None, queueId=None):
    """
    选人阶段的敌方战绩 (只含能看到身份的敌方, 见 visibleEnemies), 返回值同 parseAllyGameInfo.
    @param cache: {puuid: summoner_dict} 同一次选人内复用, 选人事件反复触发时不重复请求
    @param queueId: 这次选人的队列, 战绩按它过滤 (见 historyQueueFilter)
    """
    if cache is None:
        cache = {}

    queueFilter = historyQueueFilter(queueId)

    async def resolve(item):
        puuid = item.get('puuid')
        if puuid and cache.get(puuid):
            summoner = dict(cache[puuid])
            summoner['cellId'] = item.get('cellId')
            championId = item.get('championId') or 0
            if championId != summoner['championId']:
                summoner['championId'] = championId
                summoner['icon'] = await connector.getChampionIcon(championId)
            return summoner

        if useSGP and connector.isInTencent() and puuid:
            try:
                summoner = await getSummonerGamesInfoViaSGP(item, queueFilter, currentSummonerId)
            except Exception:
                summoner = None
        else:
            if not item.get('summonerId') and puuid:
                # 只有 puuid 时补上 summonerId (LCU 战绩路径按 summonerId 取召唤师)
                try:
                    found = await connector.getSummonerByPuuid(puuid)
                    item = dict(item, summonerId=found.get('summonerId') or 0)
                except Exception as e:
                    logger.warning(f"summoner lookup by puuid failed: {type(e).__name__}", TAG)
                    return None
            summoner = await parseSummonerGameInfo(item, queueFilter, currentSummonerId)

        if summoner and summoner.get('puuid'):
            cache[summoner['puuid']] = summoner
        return summoner

    def build(summoners):
        summoners = sorted([s for s in summoners if s], key=lambda x: x["cellId"])
        return {'summoners': summoners,
                'champions': {s['summonerId']: s['championId'] for s in summoners},
                'order': [s['summonerId'] for s in summoners]}

    summoners = await gatherProgressively(
        [resolve(item) for item in visibleEnemies(session)], onPartial, build)

    return build(summoners)


def lobbyHistoryQueueFilter(lobby):
    """historyQueueFilter for a lobby; custom lobbies (queueId 3120 etc.) are never filtered"""
    config = (lobby or {}).get('gameConfig') or {}
    if config.get('isCustom'):
        return None

    return historyQueueFilter(config.get('queueId', -1))


async def parseLobbyGameInfo(lobby, currentSummonerId, useSGP=False, cache=None,
                             onPartial=None, members=None):
    '''
    解析组队大厅成员战绩, 复用选人阶段的 per-summoner 取数逻辑。

    @param lobby: connector.getLobby() 的返回值
    @param cache: {puuid: summoner_dict} 复用缓存, 只查询新加入的成员 (避免 SGP 刷爆)
    @param members: members to resolve, in display order (one custom-lobby team, see
                    splitCustomLobbyTeams); defaults to lobby['members']
    @return: 与 @see: parseAllyGameInfo 一致的 {summoners, champions, order, isAram}, 另加 isLobby 标记
    '''
    if cache is None:
        cache = {}

    if members is None:
        members = lobby.get('members') or []
    queueId = (lobby.get('gameConfig') or {}).get('queueId', -1)
    queueFilter = lobbyHistoryQueueFilter(lobby)

    # 国服优先 SGP, 否则走 LCU
    fetch = getSummonerGamesInfoViaSGP if (
        useSGP and connector.isInTencent()) else parseSummonerGameInfo

    async def resolve(idx, member):
        puuid = member.get('puuid')

        # 已查询过的成员直接复用缓存, 仅更新楼层顺序 (只对新成员发起请求)
        if puuid and cache.get(puuid):
            summoner = dict(cache[puuid])
            summoner['cellId'] = idx
            return summoner

        # 用大厅成员合成 champ-select 风格的 item, 复用现成 helper
        item = {
            'puuid': puuid,
            'summonerId': member.get('summonerId'),
            'championId': 0,
            'cellId': idx,
            'selectedPosition': None,
        }
        summoner = await fetch(item, queueFilter, currentSummonerId)
        if summoner and puuid:
            cache[puuid] = summoner
        return summoner

    def build(summoners):
        summoners = [s for s in summoners if s]
        summoners = sorted(summoners, key=lambda x: x["cellId"])

        champions = {s['summonerId']: s['championId'] for s in summoners}
        order = [s['summonerId'] for s in summoners]

        return {'summoners': summoners, 'champions': champions, 'order': order,
                "isAram": queueId == 450, "isLobby": True}

    summoners = await gatherProgressively(
        [resolve(idx, m) for idx, m in enumerate(members)], onPartial, build)

    return build(summoners)


def isCurrentJungler(item):
    """
    Whether this player jungles in the current game, Akari's rule: the assigned position is
    jungle, or the player takes Smite. ``item`` is a champ-select ``myTeam`` entry
    (``assignedPosition``, ``spell1Id`` / ``spell2Id``) or an in-game ``teamOne`` / ``teamTwo``
    entry (``selectedPosition``, plus ``spellIds`` from ``withSessionSpells``)
    """
    if item.get('nameVisibilityType') == 'HIDDEN':
        return False
    position = item.get('selectedPosition') or item.get('assignedPosition') or ''
    spells = item.get('spellIds') or (item.get('spell1Id'), item.get('spell2Id'))
    return position.upper() == 'JUNGLE' or SMITE_SPELL_ID in spells


def currentJunglers(team):
    """
    ``isCurrentJungler`` for a whole roster. In a game the spells are final: whoever took Smite
    jungles, and a player who swapped roles away from the jungle no longer does
    """
    roles = [isCurrentJungler(item) for item in team]
    smite = [role and SMITE_SPELL_ID in (item.get('spellIds') or ()) for role, item in zip(roles, team, strict=True)]
    return smite if any(smite) else roles


def withSessionSpells(gameData, team):
    """
    The in-game team entries carry no summoner spells; ``playerChampionSelections`` of the
    gameflow session does. Returns copies of the entries with ``spellIds`` added by puuid, and
    with the champion of that list where an entry has none
    """
    selections = {selection['puuid']: selection
                  for selection in gameData.get('playerChampionSelections') or ()
                  if selection.get('puuid')}

    def merged(item):
        selection = selections.get(item.get('puuid'))
        if selection is None:
            return {**item, 'spellIds': None}
        return {**item, 'spellIds': [selection['spell1Id'], selection['spell2Id']],
                'championId': item.get('championId') or selection.get('championId')}

    return [merged(item) for item in team]


def jungleGames(gamesInfo):
    """
    The past games the jungle pathing reads, Akari's rules: matched games outside the PvE
    queues, not aborted or remade, on Summoner's Rift where the player jungled
    """
    return [game for game in gamesInfo
            if game and isAnalyzableGame(game['gameType'], game['queueId'],
                                         game['endOfGameResult'], game['remake'])
            and isJungleGame(game['mapId'], game['junglePosition'], game['spellIds'])]


# the last 100 games are searched for the champion a player jungles with now
OLDER_PAGES = 4
OLDER_PAGE_SIZE = 25
OLDER_WAIT_SECS = 6


def _jungleFields(game, participant):
    """What the jungle pathing reads of one match server game, see ``jungleGames`` and ``loadJungleSamples``"""
    return {
        'gameId': game['gameId'],
        'shortTime': timeStampToShortStr(game['gameCreation']),
        'queueId': game['queueId'],
        'mapId': game['mapId'],
        'gameType': game['gameType'],
        'endOfGameResult': game.get('endOfGameResult'),
        'remake': participant['gameEndedInEarlySurrender'],
        'championId': participant['championId'],
        # the timeline of this game is read with this source's participant ids
        'source': 'sgp',
        'participantId': participant['participantId'],
        'teamId': participant['teamId'],
        'spellIds': [participant['spell1Id'], participant['spell2Id']],
        'junglePosition': participant['teamPosition'],
    }


async def olderJungleGames(puuid):
    """
    Outside China: the jungle games among the last 100 games of ``puuid``, newest first, for the
    champions their listed games do not have. Empty when Riot's match server does not answer:
    the client would need minutes for as many games
    """
    if not await connector.probeReady():
        return []
    pages = await asyncio.gather(*(
        connector.getMatchHistoryViaSgpQuietly(puuid, page * OLDER_PAGE_SIZE, OLDER_PAGE_SIZE, OLDER_WAIT_SECS)
        for page in range(OLDER_PAGES)))
    rows = {}
    for game in (game['json'] for page in pages for game in page or () if game.get('json')):
        me = next((p for p in game['participants'] if p['puuid'] == puuid), None)
        if me is not None:
            rows[game['gameId']] = _jungleFields(game, me)
    return jungleGames(rows.values())


# the match server answers several timelines at once; a request it leaves open goes to the client
TIMELINES_AT_ONCE = 6
TIMELINE_WAIT_SECS = 6
# a load shows what it has each time this many more games are in
PARTIAL_GAMES = 3


async def loadJungleSamples(games, puuid, onPartial=None, championId=0):
    """
    Per-game jungle pathing samples (``app/lol/jungle.py``, ported from League Akari) of the
    games of ``puuid`` that ``jungleGames`` picked, one timeline per game. A game with no usable
    evidence is left out.

    The client answers one history request at a time, after every full game the score badges
    wait for, so outside China a timeline comes from Riot's match server when that is reachable,
    and from the client otherwise. The two may number the participants differently, so the
    player's id is looked up by ``puuid`` where the row comes from the other source. In China
    match server rows ('sgp') have no other source.

    @param onPartial: called with the samples so far while more are on their way
    @param championId: the games on this champion load first, and nothing shows before one of them
    Returns ``[{'gameId', 'championId', 'shortTime', 'sample'}]``. ``jungleSummary`` aggregates them.
    """
    gate = asyncio.Semaphore(TIMELINES_AT_ONCE)
    samples = [None] * len(games)
    shown = 0
    order = sorted(range(len(games)), key=lambda i: (games[i] or {}).get('championId') != championId)
    awaited = championId if order and (games[order[0]] or {}).get('championId') == championId else None
    inChina = connector.isInTencent()
    serverReady = not inChina and bool(games) and await connector.probeReady()

    async def ask(fetch, gameId, wait=None):
        nonlocal serverReady
        try:
            data = await asyncio.wait_for(fetch(gameId), wait)
        except asyncio.TimeoutError:
            serverReady = False  # the games still waiting go straight to the client
            return {}
        except Exception as e:
            logger.warning(f"jungle timeline request failed: {type(e).__name__}", TAG)
            return {}
        return data if isinstance(data, dict) else {}

    def sampleOf(game, data, participantId):
        frames = data.get('frames')
        if not isinstance(frames, (list, tuple)) or not frames:
            return None
        sample = jungleSample(frames, participantId, game.get('teamId'))
        route = sample['jungle']
        objectives = sample['objectives']
        hasObjective = (objectives['gotFirstDragon'] is not None
                        or any(value is not None for key, value in objectives.items() if key.startswith('first')))
        if not (route['minutePositions'] or route['takedowns'] or hasObjective
                or route['level3GankDetected'] or route['level4GankDetected']):
            return None
        return {'gameId': game['gameId'], 'championId': game['championId'],
                'shortTime': game.get('shortTime') or '', 'sample': sample}

    async def load(index, game):
        nonlocal shown
        if not isinstance(game, dict):
            return
        gameId = game.get('gameId')
        source = game.get('source')
        participantId = game.get('participantId')
        if (not gameId or source not in ('lcu', 'sgp') or game.get('championId') is None
                or type(participantId) is not int or not 1 <= participantId <= 10):
            return
        if source == 'sgp' and inChina:
            async with gate:
                data = await ask(connector.getGameTimelineViaSgpQuietly, gameId)
            samples[index] = sampleOf(game, data, participantId)
        else:
            async with gate:
                data = await ask(connector.getGameTimelineViaSgpQuietly, gameId, TIMELINE_WAIT_SECS) \
                    if serverReady else {}
            seat = next((p.get('participantId') for p in data.get('participants') or ()
                         if isinstance(p, dict) and p.get('puuid') == puuid), None)
            if seat:
                samples[index] = sampleOf(game, data, seat)
            if samples[index] is None:
                seat = participantId if source == 'lcu' else participantIdsByPuuid(
                    await ask(connector.getGameDetailByGameIdQuietly, gameId)).get(puuid)
                if seat:
                    samples[index] = sampleOf(game, await ask(connector.getGameTimelineQuietly, gameId), seat)
        done = [sample for sample in samples if sample is not None]
        if (onPartial is not None and len(done) >= shown + PARTIAL_GAMES
                and (awaited is None or any(sample['championId'] == awaited for sample in done))):
            shown = len(done)
            onPartial(done)

    await asyncio.gather(*(load(index, games[index]) for index in order))
    return [sample for sample in samples if sample is not None]


def jungleSummary(samples, championId):
    """
    ``{'all': analysis, 'champion': analysis}`` from ``loadJungleSamples``, ``'champion'``
    over the games on ``championId`` only (Akari shows both); an analysis is None without games
    """
    return {'all': aggregateJungle([s['sample'] for s in samples]),
            'champion': aggregateJungle([s['sample'] for s in samples
                                         if s['championId'] == championId])}


async def parseGameInfoByGameflowSession(session, currentSummonerId, side, useSGP=False,
                                         onPartial=None):
    data = session['gameData']
    queueId = data['queue']['id']

    if queueId in (1700, 1090, 1100, 1110, 1130, 1160):  # 斗魂 云顶匹配 (排位)
        return None

    isRank = queueId in (420, 440)
    queueFilter = historyQueueFilter(queueId)

    if side == 'enemy':
        _, team = separateTeams(data, currentSummonerId)
    else:
        team, _ = separateTeams(data, currentSummonerId)
    team = withSessionSpells(data, team)

    def build(summoners):
        summoners = [summoner for summoner in summoners if summoner]

        if isRank:
            s = sortedSummonersByGameRole(summoners)

            if s != None:
                summoners = s

        champions = {summoner['summonerId']: summoner['championId']
                     for summoner in summoners}
        order = [summoner['summonerId'] for summoner in summoners]

        return {'summoners': summoners, 'champions': champions, 'order': order}

    if useSGP and connector.isInTencent():
        # 如果是国服就优先尝试 SGP
        try:
            summoners = await gatherProgressively(
                [getSummonerGamesInfoViaSGP(item, queueFilter, currentSummonerId) for item in team],
                onPartial, build)

        except asyncio.CancelledError:
            raise
        except BaseException as e:  # the app's own exceptions (app/lol/exceptions.py) subclass BaseException
            logger.warning(
                f"parseGameInfoByGameflowSession: SGP failed, falling back to LCU: {type(e).__name__}, status={getattr(e, 'status', None)}", TAG)
            summoners = await gatherProgressively(
                [parseSummonerGameInfo(item, queueFilter, currentSummonerId) for item in team],
                onPartial, build)

    else:
        summoners = await gatherProgressively(
            [parseSummonerGameInfo(item, queueFilter, currentSummonerId) for item in team],
            onPartial, build)

    return build(summoners)


async def parseGamesDataConcurrently(games):
    tasks = [parseGameData(game) for game in games]
    return await asyncio.gather(*tasks)


async def parseListedGames(games):
    """
    Rows of the listed games of an OP.GG page: (rows in list order, number left out).
    A game whose parsing raises is left out and counted, so one bad game does not empty
    the page. Missing static data (StaticDataError) is not a bad game: it is raised
    """
    async def parse(game):
        try:
            return await parseGameData(game)
        except StaticDataError:
            raise
        except Exception as e:
            logger.warning(f"a listed game was left out: {type(e).__name__}", TAG)
            return None

    rows = await gatherOrCancel(*(parse(game) for game in games))
    kept = [row for row in rows if row is not None]
    return kept, len(rows) - len(kept)


def historyQueueFilter(queueId):
    """
    对局信息页的战绩该按哪个队列过滤: 开关 (cfg.gameInfoFilter) 打开且当前是匹配队列时
    返回该 queueId (单双只看单双, 灵活只看灵活, 大乱斗只看大乱斗 ...), 否则 None (不过滤).
    自定义 / 训练模式 (queueId 0 / -1) 不过滤
    """
    if not cfg.get(cfg.gameInfoFilter):
        return None

    return queueId if isinstance(queueId, int) and queueId > 0 else None


async def collectQueueGames(firstPage, fetchPage, key, queueId, step, want=11):
    """
    只留 queueId 队列的对局: 第一页 (最近 15 局) 不够 want 局就继续往前翻, 最多翻到第 95 局.

    @param fetchPage: async (begIdx, endIdx) -> 一页对局
    @param step: 每页跨度 (LCU 5, SGP 10)
    @return: 该队列的对局. 排位 (420 / 440) 一局都没有就返回空; 其他队列一局都没有时
             (比如刚上线的轮换模式) 退回第一页的全部对局, 免得面板全空
    """
    games, seen = [], set()
    mergeQueuePage(games, firstPage, seen, key, queueId)

    begIdx = 15
    while len(games) < want and begIdx <= 95:
        endIdx = begIdx + step
        page = await fetchPage(begIdx, endIdx)

        # 超出历史范围时 LCU 会重复返回已拿到的对局: 去重, 整页都是旧的就停
        if not mergeQueuePage(games, page, seen, key, queueId):
            break

        begIdx = endIdx + 1

    if not games and queueId not in (420, 440):
        return firstPage

    return games


async def _rankOrNone(fetch, puuid):
    try:
        return await fetch(puuid)
    except SummonerRankInfoNotFound:
        return None


async def _historyGames(page, queueId, *, sgp):
    """The newest games, of one queue when queueId is given. page(begin, end) includes both ends."""
    def key(game):
        data = game['json'] if sgp else game
        return data["queueId"], data["gameId"]

    first = await page(0, 14)
    games = first if queueId is None else await collectQueueGames(first, page, key, queueId, 10 if sgp else 5)
    return first, games


def _historyEncounters(first, games, puuid, *, sgp):
    """Identify shared matches without using the display's queue filter or summoner IDs."""
    def records(rows):
        for row in rows:
            if isinstance(row, dict):
                game = row.get('json') if sgp else row
                if isinstance(game, dict):
                    yield game

    firstCount = len(first)
    first = list(records(first))

    def positiveId(game):
        gid = game.get('gameId')
        return gid if type(gid) is int and gid > 0 else None

    # A newer record with no ID still prevents an older encounter being called the last match.
    if not first or len(first) != firstCount:
        newest = {}
    elif all(type(game.get('gameCreation')) is int for game in first):
        newest = max(first, key=lambda game: game['gameCreation'])
    else:
        newest = first[0]
    teams = {}
    for game in (*first, *records(games)):
        gid = positiveId(game)
        if not gid or gid in teams or isArena(game):
            continue
        identity = None
        identities = game.get('participantIdentities')
        if not sgp and isinstance(identities, list):
            ids = [row.get('participantId') for row in identities if isinstance(row, dict)
                   and isinstance(row.get('player'), dict) and row['player'].get('puuid') == puuid]
            if len(ids) == 1 and type(ids[0]) is int:
                identity = ids[0]
        roster = game.get('participants')
        if not isinstance(roster, list):
            continue
        matches = [p for p in roster if isinstance(p, dict) and
                   (p.get('puuid') == puuid if sgp else
                    identity is not None and p.get('participantId') == identity)]
        if len(matches) == 1 and matches[0].get('teamId') in (100, 200):
            teams[gid] = matches[0]['teamId']
    return positiveId(newest), teams


async def _historyRows(games, puuid, *, sgp):
    return await gatherOrCancel(*(parseGamesDataFromSGP(game, puuid) if sgp else parseGameData(game)
                                  for game in games[:11]))


async def _playerHistory(puuid, queueId, *, sgp):
    """Keep an unavailable history local to one player, without swallowing cancellation."""
    fetch = connector.getSummonerGamesByPuuidViaSGP if sgp else connector.getSummonerGamesByPuuid

    async def page(begin, end):
        return (await fetch(puuid, begin, end))["games"]

    try:
        first, games = await _historyGames(page, queueId, sgp=sgp)
    except (asyncio.CancelledError, KeyboardInterrupt, SystemExit, GeneratorExit):
        raise
    except BaseException as e:
        source = "getSummonerGamesInfoViaSGP" if sgp else "parseSummonerGameInfo"
        logger.warning(
            f"{source}: games fetch failed: {type(e).__name__}, status={getattr(e, 'status', None)}", TAG)
        return [], [], (None, {})

    return games, await _historyRows(games, puuid, sgp=sgp), _historyEncounters(first, games, puuid, sgp=sgp)


# a match server page that takes longer is asked from the client instead
HISTORY_WAIT_SECS = 4


async def _matchServerHistory(puuid, queueId, currentSummonerId):
    """
    Outside China: (rows, fateFlag, champion of the last game, encounters) from Riot's match
    server, None when it has no usable answer. It answers for several players at once, while the
    client loads one history at a time. Its games carry all ten players, so the rows come with
    their scores and roles and need no further request.
    """
    if not await connector.probeReady():
        return None

    async def page(begin, end):
        games = await connector.getMatchHistoryViaSgpQuietly(
            puuid, begin, end - begin + 1, HISTORY_WAIT_SECS)
        if games is None:
            raise ConnectionError
        return games

    try:
        first, games = await _historyGames(page, queueId, sgp=True)
        rows = await _historyRows(games, puuid, sgp=True)
    except Exception as e:
        logger.warning(f"match server history: {type(e).__name__}, asking the client", TAG)
        return None

    encounters = _historyEncounters(first, games, puuid, sgp=True)
    try:
        return rows, *_lastGameRelation(games, puuid, currentSummonerId), encounters
    except KeyError as e:   # only the color of the name needs the ids, the history is complete
        logger.warning(f"match server history: last game without player ids: {type(e).__name__}", TAG)
        return rows, None, "", encounters


def _lastGameRelation(games, puuid, currentSummonerId):
    """(fateFlag, champion name) of a player's newest match server game: were we in it, on which side"""
    if not games:  # 太久没有打游戏的玩家或新号
        return None, ""
    last = getTeammatesFromSGPGame(games[0], puuid)
    fateFlag = None
    if currentSummonerId in [t['summonerId'] for t in last['summoners']]:
        fateFlag = "ally"  # 上把队友
    elif currentSummonerId in [t['summonerId'] for t in last['enemies']]:
        fateFlag = "enemy"  # 上把对面
    # 取不到时是 -1, 置为 0
    return fateFlag, connector.manager.champs.get(max(last['championId'], 0))


async def parseSummonerGameInfo(item, queueId, currentSummonerId):
    '''
    @param queueId: 只取这个队列的战绩 (见 historyQueueFilter); None 为不过滤
    '''
    summonerId = item.get('summonerId', None)

    if item.get('nameVisibilityType') == 'HIDDEN':
        return None

    if summonerId == 0 or summonerId == None:
        return None

    championId = item.get('championId') or 0

    async def profile():
        return item.get('summoner') or await connector.getSummonerById(summonerId)

    summoner, icon = await gatherOrCancel(profile(), connector.getChampionIcon(championId))

    puuid = summoner.get("puuid", None)

    if puuid == "00000000-0000-0000-0000-000000000000" or not puuid:
        return None

    isSelf = summonerId == currentSummonerId
    isPublic = summoner["privacy"] == "PUBLIC"

    async def history():
        # a private profile shows what the client shows
        answer = await _matchServerHistory(puuid, queueId, currentSummonerId) if isPublic or isSelf else None
        if answer is not None:
            return answer
        _, rows, encounters = await _playerHistory(puuid, queueId, sgp=False)
        return rows, None, "", encounters

    mastery, origRankInfo, (gamesInfo, fateFlag, recentlyChampionName, encounters) = await gatherOrCancel(
        connector.getChampionMasteryQuietly(puuid),
        _rankOrNone(connector.getRankedStatsByPuuid, puuid),
        history())
    rankInfo = parseRankInfo(origRankInfo)

    # 上一局是不是队友 / 对手 (名字着色) 和各局的 MVP / SVP 都要完整对局, 冷启动时每个请求
    # 要几秒; 先返回基础战绩让面板显示, 由界面在后台补 (attachSummonerScores)
    _, kill, deaths, assists, wins, losses = parseGames(gamesInfo)

    return {
        "name": summoner.get("gameName") or summoner.get("internalName"),
        'tagLine': summoner.get("tagLine"),
        "icon": icon,
        'championId': championId,
        "level": summoner["summonerLevel"],
        "rankInfo": rankInfo,
        "gamesInfo": gamesInfo,
        "xpSinceLastLevel": summoner["xpSinceLastLevel"],
        "xpUntilNextLevel": summoner["xpUntilNextLevel"],
        "puuid": puuid,
        "summonerId": summonerId,
        "isSelf": isSelf,
        "kda": [kill, deaths, assists],
        "wins": wins,
        "losses": losses,
        "remakes": sum(1 for g in gamesInfo if g and g.get('remake')),
        "totalGames": sum(1 for g in gamesInfo if g),
        "cellId": item.get("cellId"),
        "selectedPosition": item.get("selectedPosition"),
        "isJungler": isCurrentJungler(item),
        "fateFlag": fateFlag,
        "encounters": encounters,
        # 上一局关系 (fateFlag) 相对于谁; 由 attachSummonerScores 在后台补
        "relationTo": currentSummonerId,
        "isPublic": isPublic,
        # 最近游戏的英雄 (用于上一局与与同一召唤师游玩之后显示)
        "recentlyChampionName": recentlyChampionName,
        # {championId: {'level', 'points'}}
        "mastery": mastery,
    }


async def getSummonerGamesInfoViaSGP(item, queueId, currentSummonerId):
    '''
    使用 SGP 接口取战绩信息
    @param queueId: 只取这个队列的战绩 (见 historyQueueFilter); None 为不过滤
    '''
    puuid = item.get('puuid')

    if item.get('nameVisibilityType') == 'HIDDEN':
        return None

    if puuid == "00000000-0000-0000-0000-000000000000" or not puuid:
        return None

    championId = item.get('championId') or 0
    icon, summoner, mastery, origRankInfo, history = await gatherOrCancel(
        connector.getChampionIcon(championId),
        connector.getSummonerByPuuidViaSGP(puuid),
        connector.getChampionMasteryQuietly(puuid),
        _rankOrNone(connector.getRankedStatsByPuuidViaSGP, puuid),
        _playerHistory(puuid, queueId, sgp=True))
    rankInfo = parseRankInfoFromSGP(origRankInfo)
    games, gamesInfo, encounters = history
    nameTag = getNameTagLineFromGame(games[0], puuid) if games else None
    summonerName, tagLine = nameTag or (summoner.get("gameName"), summoner.get("tagLine"))

    _, kill, deaths, assists, wins, losses = parseGames(gamesInfo)

    try:
        fateFlag, recentlyChampionName = _lastGameRelation(games, puuid, currentSummonerId)
    except KeyError:
        fateFlag, recentlyChampionName = None, ""

    # 适用于 LCU API 返回值
    # return {
    #     "name": summoner.get("gameName"),
    #     'tagLine': summoner.get('tagLine'),
    #     "icon": icon,
    #     'championId': championId,
    #     "level": summoner["summonerLevel"],
    #     "rankInfo": rankInfo,
    #     "gamesInfo": gamesInfo,
    #     "xpSinceLastLevel": summoner["xpSinceLastLevel"],
    #     "xpUntilNextLevel": summoner["xpUntilNextLevel"],
    #     "puuid": puuid,
    #     "summonerId": summoner['summonerId'],
    #     "kda": [kill, deaths, assists],
    #     "cellId": item.get("cellId"),
    #     "selectedPosition": item.get("selectedPosition"),
    #     "fateFlag": fateFlag,
    #     "isPublic": summoner["privacy"] == "PUBLIC",
    #     # 最近游戏的英雄 (用于上一局与与同一召唤师游玩之后显示)
    #     "recentlyChampionName": recentlyChampionName
    # }

    # 适用于 SGP API 返回值
    return {
        "name": summonerName,
        'tagLine': tagLine,
        "icon": icon,
        'championId': championId,
        "level": summoner["level"],
        "rankInfo": rankInfo,
        "gamesInfo": gamesInfo,
        "xpSinceLastLevel": summoner["expPoints"],
        "xpUntilNextLevel": summoner["expToNextLevel"],
        "puuid": puuid,
        "summonerId": summoner['id'],
        "isSelf": summoner['id'] == currentSummonerId,
        "kda": [kill, deaths, assists],
        "wins": wins,
        "losses": losses,
        "remakes": sum(1 for g in gamesInfo if g and g.get('remake')),
        "totalGames": sum(1 for g in gamesInfo if g),
        "cellId": item.get("cellId"),
        "selectedPosition": item.get("selectedPosition"),
        "isJungler": isCurrentJungler(item),
        "fateFlag": fateFlag,
        "encounters": encounters,
        "isPublic": summoner["privacy"] == "PUBLIC",
        # 最近游戏的英雄 (用于上一局与与同一召唤师游玩之后显示)
        "recentlyChampionName": recentlyChampionName,
        # {championId: {'level', 'points'}}
        "mastery": mastery,
    }


async def parseGamesDataFromSGP(game, puuid):
    """
    解析由 SGP 接口得到的具体到某一局的对局记录信息
    """

    game = game['json']

    timeStamp = game["gameCreation"]  # 毫秒级时间戳
    time = timeStampToStr(game['gameCreation'])
    duration = secsToStr(game['gameDuration'])
    queueId = game['queueId']

    nameAndMap = connector.manager.getNameMapByQueueId(queueId)
    modeName = nameAndMap['name']

    if queueId != 0:
        mapName = nameAndMap['map']
    else:
        mapName = connector.manager.getMapNameById(game['mapId'])

    participant = None
    for p in game['participants']:
        if p['puuid'] == puuid:
            participant = p

    championId = participant['championId']
    championIcon = await connector.getChampionIcon(championId)
    spell1Id = participant['spell1Id']
    spell2Id = participant['spell2Id']
    spell1Icon = await connector.getSummonerSpellIcon(spell1Id)
    spell2Icon = await connector.getSummonerSpellIcon(spell2Id)

    champLevel = participant['champLevel']
    kills = participant['kills']
    deaths = participant['deaths']
    assists = participant['assists']

    itemIds = [
        participant['item0'],
        participant['item1'],
        participant['item2'],
        participant['item3'],
        participant['item4'],
        participant['item5'],
        participant['item6'],
    ]

    itemIcons = [await connector.getItemIcon(itemId) for itemId in itemIds]
    runeId = participant['perks']['styles'][0]['selections'][0]['perk']
    runeIcon = await connector.getRuneIcon(runeId)

    cs = participant['totalMinionsKilled'] + \
        participant['neutralMinionsKilled']
    gold = participant['goldEarned']
    damage = participant.get('totalDamageDealtToChampions', 0)
    visionScore = participant.get('visionScore', 0)
    multiKill = participant.get('largestMultiKill', 0)
    win = participant['win']

    positionKey = getPositionKey(
        queueId, participant['lane'], participant['role'])
    position = translatePositionKey(positionKey)

    # SGP 战绩本身带全部 10 人数据, MVP / SVP 不用额外请求
    score = getGameScoreFromSgpGame(game, puuid) or {}
    seat = participant['participantId']
    rating = rateMatch(game, only=seat).get(seat)
    if rating is not None:
        score['rating'] = rating

    return {
        **score,
        **_jungleFields(game, participant),
        'premadeTeams': _premadeTeams(game),
        'time': time,
        'name': modeName,
        'map': mapName,
        'duration': duration,
        'durationSecs': game['gameDuration'],
        'teamEarlySurrendered': participant.get('teamEarlySurrendered', False),
        'win': win,
        'championIcon': championIcon,
        'spell1Icon': spell1Icon,
        'spell2Icon': spell2Icon,
        'champLevel': champLevel,
        'kills': kills,
        'deaths': deaths,
        'assists': assists,
        'itemIcons': itemIcons,
        'itemIds': itemIds,
        'runeIcon': runeIcon,
        'cs': cs,
        'gold': gold,
        'damage': damage,
        'visionScore': visionScore,
        'multiKill': multiKill,
        'gameMode': game.get('gameMode'),
        'timeStamp': timeStamp,
        'position': position,
        'positionKey': positionKey,
    }


async def loadGameBuildData(gameId):
    """
    对局详情 "出装" / "图表" 视图的数据, 从不抛异常:
        {'builds': {participantId: {'itemGroups', 'skills', 'runes'}},
         'itemIcons': {itemId: 本地图标路径}, 'hasTimeline': 时间线里有出装 / 加点事件,
         'series': match_build.parseTimelineSeries 的结果 (每分钟的经济 / 经验 / 补刀) 或 None,
         'events': match_build.parseTimelineEvents 的结果 (击杀 / 野怪 / 建筑, 可能为空)}
    符文来自对局详情的 perk0..5 (总能拿到), 属性碎片来自 Riot 对局服务器的 SUMMARY (拿不到就不显示),
    出装 / 加点来自时间线 (LCU 的没有时用 Riot 对局服务器的)
    """
    # SUMMARY 与下面的请求并行, 不额外增加等待
    summaryTask = asyncio.ensure_future(connector.getGameSummaryViaSgpQuietly(gameId))
    detail, localTimeline = await asyncio.gather(
        connector.getGameDetailByGameIdQuietly(gameId),
        connector.getGameTimelineQuietly(gameId))

    # LCU 时间线没有购买 / 加点事件时, 改用 Riot 对局服务器的完整时间线
    timeline = localTimeline
    sgpTimeline = None
    sgpRequested = False
    if not hasBuildEvents(timeline):
        sgpTimeline = await connector.getGameTimelineViaSgpQuietly(gameId)
        sgpRequested = True
        if hasBuildEvents(sgpTimeline):
            timeline = remapTimelineParticipants(sgpTimeline, detail)

    summary = await summaryTask

    # 图表: Riot 对局服务器的帧多了对英雄伤害; 它的帧没能对上全部玩家时用本地时间线
    # (本地帧的键本来就是对局详情的 participantId)
    series = parseTimelineSeries(timeline) if timeline is not localTimeline else None
    playerIds = {p.get('participantId') for p in (detail or {}).get('participants') or []}
    if not series or (playerIds and set(series['series']) != playerIds):
        series = parseTimelineSeries(localTimeline) or series

    manager = connector.manager
    builds = parseGameBuilds(detail, timeline, manager.getPerkStyles() if manager else None,
                             statPerksFromSummary(summary, detail))

    limit = asyncio.Semaphore(8)
    itemIcons = {}

    async def loadIcon(itemId):
        try:
            async with limit:
                itemIcons[itemId] = await connector.getItemIcon(itemId)
        except Exception as e:
            # debug: connector's retry already reports it; removed items in old matches have no icon
            logger.debug(f"loadGameBuildData: item icon failed: {type(e).__name__}", TAG)

    await gatherOrCancel(*(loadIcon(itemId) for itemId in buildItemIds(builds)))

    # Keep the LCU events. Reuse the server timeline fetched above to fill recap fields
    # only if its roster maps to this match. Preserve the existing no-events fallback.
    events = parseTimelineEvents(localTimeline)
    if not events and not sgpRequested:
        sgpTimeline = await connector.getGameTimelineViaSgpQuietly(gameId)
    if timelineCoversDetail(sgpTimeline, detail):
        remapped = timeline if timeline is not localTimeline else remapTimelineParticipants(sgpTimeline, detail)
        events = mergeTimelineRecaps(events, parseTimelineEvents(remapped))

    return {'builds': builds, 'itemIcons': itemIcons, 'hasTimeline': hasBuildEvents(timeline),
            'series': series, 'events': events, 'mapId': (detail or {}).get('mapId')}
