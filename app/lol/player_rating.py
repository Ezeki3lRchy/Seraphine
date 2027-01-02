"""Player ratings and match tags adapted from League Akari, commit 4a4ff00.

Source: https://github.com/LeagueAkari/LeagueAkari/tree/4a4ff006869a9ca11f806ba7c48c515f6441fad8
Copyright (c) 2026 Hanxven, MIT License.
"""
from collections import defaultdict
from math import sqrt

from .jungle import isAnalyzableGame
from .premade import isArena


MAX_RATING = 17
FLASH = 4
_MULTIKILLS = (('penta', 5), ('quadra', 4), ('triple', 3), ('double', 2))
_FIELDS = {
    'kills': 'kills', 'deaths': 'deaths', 'assists': 'assists',
    'damage': 'totalDamageDealtToChampions', 'taken': 'totalDamageTaken',
    'heal': 'totalHeal', 'tower': 'damageDealtToTurrets',
    'shield': 'totalDamageShieldedOnTeammates', 'gold': 'goldEarned',
    'vision': 'visionScore', 'cc': 'timeCCingOthers', 'missingPings': 'enemyMissingPings',
}
_CHALLENGES = {
    'solo': 'soloKills', 'csAdvantage': 'maxCsAdvantageOnLaneOpponent',
    'knockUp': 'knockEnemyIntoTeamAndKill', 'dive': 'killsNearEnemyTurret',
    'under': 'killsUnderOwnTurret',
}
# Priority for the game leader and the team leader. CS has one tag for the game leader.
_LEADERS = (
    ('damage', 1800, 1750), ('taken', 1400, 1350), ('heal', 1600, 1550),
    ('tower', 900, 850), ('shield', 1500, 1450), ('gold', 700, 650),
    ('damageGoldEfficiency', 1800, 930), ('cs', 600, None),
    ('kills', 1200, 1150), ('kp', 1100, 1050), ('cc', 1750, 1700),
)
_TAG_ORDER = {kind: i for i, kind in enumerate((
    'penta', 'quadra', 'triple', 'double', 'dive', 'under', 'damage', 'taken', 'heal', 'tower',
    'shield', 'solo', 'gold', 'damageGoldEfficiency', 'cs', 'csAdvantage', 'kills', 'kp', 'knockUp', 'cc',
))}


def _number(value):
    # The upper bound also rejects infinities and matches JavaScript's exact integer range.
    return value if type(value) in (int, float) and 0 <= value <= (1 << 53) - 1 else None


def _count(value):
    return value if type(value) is int and value >= 0 else 0


def _validMatch(game, remake=False):
    queue = game.get('queueId')
    result = game.get('endOfGameResult')
    return (type(queue) is int and queue > 0 and not isArena(game)
            and game.get('source') != 'opgg' and 'opggScores' not in game
            and not str(game.get('gameId', '')).startswith('opgg:')
            and (result is None or isinstance(result, str))
            and isAnalyzableGame(game.get('gameType'), queue, result, remake))


def _won(stats):
    return stats['win'] and not stats.get('teamEarlySurrendered')


def _linear(value, low, high, weight):
    return (min(max(value, low), high) - low) / (high - low) * weight


def _kda(kills, deaths, assists):
    return min(sqrt(max((kills + assists) / (deaths or 1) - 2, 0)) * (3 / 7), 1)


def _parts(player, totals, visionAvailable):
    required = ('kills', 'deaths', 'assists', 'damage', 'taken', 'heal', 'gold', 'csPerMinute', 'kp')
    if (any(player[key] is None for key in required)
            or any(totals[key] is None for key in ('damage', 'taken', 'gold')) or not visionAvailable):
        return {}

    def contribution(key, cap, weight):
        return _linear(player[key] / (totals[key] or 1) * 5, 1, cap, weight)

    return {
        'kda': _kda(player['kills'], player['deaths'], player['assists']),
        'win': float(player['win']),
        'damage': contribution('damage', 2, 3),
        'taken': contribution('taken', 2, 2),
        'heal': _linear(player['heal'] / (totals['taken'] / 5 or 1), .2, 1.4, 2),
        'cs': _linear(player['csPerMinute'], 5, 10, 2),
        'gold': contribution('gold', 1.5, 2),
        'kp': _linear(player['kp'], .3, 1, 2),
        'vision': contribution('vision', 2, 2) if totals['vision'] is not None else 0,
    }


def _tag(kind, value, scope='', **more):
    return {'kind': kind, 'value': value, 'scope': scope, **more}


def _maxima(players, keys):
    out = {}
    for key in keys:
        values = [player[key] for player in players]
        if None not in values:
            out[key] = max(values)
    return out


def _totals(players):
    out = {}
    for key in ('kills', 'damage', 'taken', 'heal', 'tower', 'shield', 'gold', 'vision'):
        values = [player[key] for player in players]
        out[key] = sum(values) if None not in values else None
    return out


def _ratio(value, denominator):
    return value / (denominator or 1) if value is not None and denominator is not None else None


def _matchTags(player, teamMax, gameMax, totals, mapId, minutes):
    priorities = []
    streaks = player['streaks']
    if all(value is None for value in streaks):
        streaks = tuple(1 if size <= player['largestMultiKill'] else 0 for _, size in _MULTIKILLS)
    larger = 0
    for (kind, _), cumulative in zip(_MULTIKILLS, streaks):
        if cumulative is None:
            break
        count = max(cumulative - larger, 0)
        if count:
            priority = {'penta': 20000, 'quadra': 1300, 'triple': 300 + 15 * count,
                        'double': 100 + 10 * count}[kind]
            priorities.append((priority, _tag(kind, count)))
        larger += count

    for kind, gamePriority, teamPriority in _LEADERS:
        value = player[kind]
        if not value:
            continue
        if gameMax.get(kind) == value:
            scope, priority = 'game', gamePriority
        elif teamPriority is not None and teamMax.get(kind) == value:
            scope, priority = 'team', teamPriority
        else:
            continue
        share = _ratio(value, totals.get(kind))
        details = {'share': share} if share is not None and kind != 'kills' else {}
        priorities.append((priority, _tag(kind, value, scope, **details)))

    for kind, minimum, priority in (('solo', 2, 1700), ('csAdvantage', 40, 750), ('knockUp', 6, 660)):
        value = player[kind]
        if value and value >= minimum:
            priorities.append((priority + (10 * value if kind == 'csAdvantage' else 0),
                               _tag(kind, value)))
    if mapId in (11, 12):
        for kind, interval, priority in (('dive', 5, 1660), ('under', 6, 1640)):
            value = player[kind]
            if value and value >= minutes / (interval if mapId == 11 else 1.5):
                priorities.append((priority, _tag(kind, value)))
    return [tag for _, tag in sorted(priorities, key=lambda item: (-item[0], _TAG_ORDER[item[1]['kind']]))]


def _participantStats(participant, stats):
    player = {key: _number(stats.get(field)) for key, field in _FIELDS.items()}
    challenges = stats.get('challenges')
    challenges = challenges if isinstance(challenges, dict) else {}
    player.update({key: _number(challenges.get(field)) for key, field in _CHALLENGES.items()})
    lane, jungle = (_number(stats.get(key)) for key in ('totalMinionsKilled', 'neutralMinionsKilled'))
    player['cs'] = lane + jungle if lane is not None and jungle is not None else None
    player['win'] = _won(stats)
    player['streaks'] = tuple(_number(stats.get(kind + 'Kills')) for kind, _ in _MULTIKILLS)
    player['largestMultiKill'] = _count(stats.get('largestMultiKill'))
    spells = (participant.get('spell1Id'), participant.get('spell2Id'))
    player['flashOnD'], player['flashOnF'] = (int(spell == FLASH) for spell in spells)
    return player


def rateMatch(game, *, only=None):
    """Return a rating and any supported tags for each participant in a complete 5v5.

    Accept a full LCU match with nested stats or a flat SGP match summary.
    For one history row, compare everyone but only build the selected participant's tags.
    """
    if not isinstance(game, dict) or not _validMatch(game):
        return {}
    duration = _number(game.get('gameDuration'))
    roster = game.get('participants')
    if not duration or not isinstance(roster, list) or len(roster) != 10:
        return {}

    teams, ids = defaultdict(dict), set()
    for participant in roster:
        if not isinstance(participant, dict):
            return {}
        ident, team = participant.get('participantId'), participant.get('teamId')
        stats = participant.get('stats', participant)
        if (type(ident) is not int or ident <= 0 or ident in ids
                or type(team) is not int or team <= 0 or not isinstance(stats, dict)
                or stats.get('gameEndedInEarlySurrender') or stats.get('playerSubteamId')
                or type(stats.get('win')) is not bool):
            return {}
        ids.add(ident)
        teams[team][ident] = _participantStats(participant, stats)

    results = [{player['win'] for player in team.values()} for team in teams.values()]
    if sorted(map(len, teams.values())) != [5, 5] or {frozenset(outcome) for outcome in results} != {
            frozenset((True,)), frozenset((False,))}:
        return {}

    minutes = duration / 60
    totalsByTeam = {team: _totals(players.values()) for team, players in teams.items()}
    for team, players in teams.items():
        totals = totalsByTeam[team]
        for player in players.values():
            player['csPerMinute'] = _ratio(player['cs'], minutes)
            takedowns = (player['kills'] + player['assists']
                         if player['kills'] is not None and player['assists'] is not None else None)
            player['kp'] = _ratio(takedowns, totals['kills'])
            player['damageGoldEfficiency'] = _ratio(player['damage'], player['gold'])

    leaderKeys = [kind for kind, _, _ in _LEADERS]
    gameMax = _maxima([player for team in teams.values() for player in team.values()], leaderKeys)
    rated = {}
    for team, players in teams.items():
        if only is not None and only not in players:
            continue
        totals = totalsByTeam[team]
        teamMax = _maxima(players.values(), leaderKeys)
        # Akari assigns zero where a mode reports no vision. With a partial vision
        # record, team-relative vision cannot be measured without inflating known values.
        visionAvailable = totals['vision'] is not None or all(p['vision'] is None for p in players.values())
        for ident, player in players.items():
            if only is not None and only != ident:
                continue
            parts = _parts(player, totals, visionAvailable)
            tags = _matchTags(player, teamMax, gameMax, totals, game.get('mapId'), minutes)
            metrics = {key: player[key] for key in ('kills', 'deaths', 'assists', 'solo',
                       'vision', 'csPerMinute', 'damageGoldEfficiency', 'missingPings', 'flashOnD', 'flashOnF')}
            for key in ('damage', 'taken', 'gold'):
                metrics[key + 'Share'] = _ratio(player[key], totals[key])
            kills, damage = totals['kills'], totals['damage']
            metrics['killDamageEfficiency'] = (
                1 if kills == 0 or damage == 0 else
                (player['kills'] / kills) / metrics['damageShare']
                if kills is not None and player['kills'] is not None and metrics['damageShare'] else None
            )
            rated[ident] = {'total': sum(parts.values()) if parts else None, 'parts': parts,
                            'count': int(bool(parts)), 'tags': tags, 'metrics': metrics}
    return rated


def recentRating(games, *, isJungler=False):
    """Rate the supplied recent match rows and calculate tags from their known observations."""
    matches, seen = [], set()
    for game in games:
        if (not isinstance(game, dict) or not _validMatch(game, game.get('remake'))
                or type(game.get('win')) is not bool):
            continue
        gid = game.get('gameId')
        if gid is not None:
            if type(gid) not in (int, str) or str(gid) in seen:
                continue
            seen.add(str(gid))
        matches.append(game)
    if not matches:
        return None

    gamesWithRatings = [(game, game['rating']) for game in matches if isinstance(game.get('rating'), dict)]
    scored = [(game, rating) for game, rating in gamesWithRatings if rating.get('total') is not None]
    count = len(scored)
    parts = {}
    if scored:
        parts = {key: sum(rating['parts'][key] for _, rating in scored) / count
                 for key in ('damage', 'taken', 'heal', 'cs', 'gold', 'kp', 'vision')}
        kda = [sum(rating['metrics'][key] for _, rating in scored) for key in ('kills', 'deaths', 'assists')]
        parts['kda'] = _kda(*kda)
        parts['win'] = _linear(sum(_won(game) for game, _ in scored) / count, .5, 1, 1)
    total = sum(parts.values()) if parts else None

    tags = []
    sampleCount = len(matches)
    winRate = sum(_won(game) for game in matches) / sampleCount
    if sampleCount >= 16 and winRate >= .85:
        tags.append(_tag('highWinRate', winRate, count=sampleCount))
    if total is not None:
        if total >= 8 and count >= 8:
            tags.append(_tag('extraordinary', total, count=count))
        elif total >= 6.5 and count >= 5:
            tags.append(_tag('outstanding', total, count=count))

    flashOnD, flashOnF = 0, 0
    for game in matches:
        spells = game.get('spellIds')
        if isinstance(spells, (list, tuple)) and len(spells) >= 2:
            flashOnD += spells[0] == FLASH
            flashOnF += spells[1] == FLASH
        else:
            metrics = (game.get('rating') or {}).get('metrics', {})
            flashOnD += metrics.get('flashOnD', 0)
            flashOnF += metrics.get('flashOnF', 0)
    if flashOnD and flashOnF:
        tags.append(_tag('flashPosition', flashOnD + flashOnF, count=sampleCount,
                         flashOnD=flashOnD, flashOnF=flashOnF))

    if not isJungler:
        deaths = [value for game in matches
                  if (value := _number(game.get('earlyDeathsWithEnemyJunglerInvolved'))) is not None]
        if deaths:
            times = sum(deaths) / len(deaths)
            kind = ('veryEasyGank' if times > 2 else
                    'easyGank' if times >= 1.5 else 'hardGank' if times < 1 else None)
            if kind:
                tags.append(_tag(kind, times, count=len(deaths)))

    for kind, metric in (
        ('soloKills', 'solo'), ('damageShare', 'damageShare'), ('takenShare', 'takenShare'),
        ('goldShare', 'goldShare'), ('csPerMinute', 'csPerMinute'),
        ('damageGoldEfficiency', 'damageGoldEfficiency'), ('missingPings', 'missingPings'),
        ('visionScore', 'vision'), ('killDamage', 'killDamageEfficiency'),
    ):
        values = [value for _, rating in gamesWithRatings
                  if (value := rating.get('metrics', {}).get(metric)) is not None]
        if not values or (kind in ('soloKills', 'missingPings') and len(values) != sampleCount):
            continue
        avg = sum(values) / len(values)
        if kind == 'soloKills' and not avg:
            continue
        if kind == 'killDamage':
            if .65 <= avg <= 1.35:
                continue
            kind = 'killDamageHigh' if avg > 1.35 else 'killDamageLow'
        tags.append(_tag(kind, avg, count=len(values)))

    return {'total': total, 'parts': parts, 'count': count, 'sampleCount': sampleCount, 'tags': tags}
