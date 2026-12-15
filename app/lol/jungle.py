"""Compute jungle paths, early ganks, and team objective statistics from match timelines.
Ported from League Akari (https://github.com/LeagueAkari/LeagueAkari, MIT License, Copyright (c) 2026 Hanxven), src/shared/data-adapter/analysis/player at commit 17178c9.
"""

# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

ANALYSIS_MINUTES = 14
FIRST_CLEAR_FRAME = 1
KILL_WEIGHT = 5
SMITE_SPELL_ID = 11
SUMMONERS_RIFT_MAP_ID = 11
CAMPS = ('red', 'blue', 'wolves', 'raptors')

BLUE_SIDE_CAMPS = (
    {'x': 3830, 'y': 7880, 'camp': 'blue', 'side': 'blue'},
    {'x': 3800, 'y': 6440, 'camp': 'wolves', 'side': 'blue'},
    {'x': 7760, 'y': 4010, 'camp': 'red', 'side': 'blue'},
    {'x': 6970, 'y': 5460, 'camp': 'raptors', 'side': 'blue'},
)
RED_SIDE_CAMPS = (
    {'x': 10990, 'y': 7000, 'camp': 'blue', 'side': 'red'},
    {'x': 11020, 'y': 8440, 'camp': 'wolves', 'side': 'red'},
    {'x': 7060, 'y': 10870, 'camp': 'red', 'side': 'red'},
    {'x': 7850, 'y': 9420, 'camp': 'raptors', 'side': 'red'},
)

_LANES = ('top', 'mid', 'bot')
_OBJECTIVES = {
    'DRAGON': ('dragons', 'firstDragonTime'),
    'HORDE': ('voidgrubs', 'firstVoidgrubTime'),
    'RIFTHERALD': ('heralds', 'firstHeraldTime'),
    'BARON_NASHOR': ('barons', 'firstBaronTime'),
}


def detectStartCamp(x, y) -> tuple[str, str]:
    nearest = min(BLUE_SIDE_CAMPS + RED_SIDE_CAMPS,
                  key=lambda camp: (x - camp['x']) ** 2 + (y - camp['y']) ** 2)
    return nearest['camp'], nearest['side']


def classifyMapZone(x, y) -> str:
    if x < 5000 and y > 9000:
        return 'top'
    if x > 9000 and y < 5000:
        return 'bot'
    if abs(y - x) <= 3500:
        return 'mid'
    return 'top' if y > x else 'bot'


def classifyGankLane(x, y) -> str | None:
    if x < 5000 and y > 9000:
        return 'top'
    if x > 9000 and y < 5000:
        return 'bot'
    if abs(y - x) < 4000 and 3000 < (x + y) / 2 < 12000:
        return 'mid'
    return None


# Akari's isPveQueue (src/shared/types/league-client/match-history.ts): bots, tutorials, PvE events
PVE_QUEUES = frozenset({
    31, 32, 33, 34, 35, 36, 52, 800, 801, 810, 820, 830, 831, 832, 840, 841, 842, 850, 851, 852, 860,
    870, 880, 890, 2000, 2010, 2020,
    90, 91, 92, 950, 951, 960, 961,
    981, 982, 990,
    1030, 1031, 1032, 1040, 1041, 1050, 1051, 1060, 1061, 1070, 1071,
    1800, 1810, 1820, 1830, 1840, 1850, 1860, 1870, 1880, 1890,
    4210, 4220, 4240, 4250, 4260,  # Doom Bots
})


def isAnalyzableGame(gameType, queueId, endOfGameResult, remake) -> bool:
    """Akari's default game filters: a matched game outside the PvE queues, neither aborted nor remade."""
    if gameType != 'MATCHED_GAME' or queueId in PVE_QUEUES:
        return False
    if endOfGameResult and endOfGameResult.startswith('Abort_'):
        return False
    return not remake


def isJungleGame(mapId, position, spellIds) -> bool:
    """Summoner's Rift, and the match server's teamPosition is JUNGLE or the player took Smite.
    Akari has no position for games from the local client (None)."""
    return mapId == SUMMONERS_RIFT_MAP_ID and (position == 'JUNGLE' or SMITE_SPELL_ID in spellIds)


def _participantFrame(frame, participantId):
    participants = frame['participantFrames']
    key = str(participantId)
    if key in participants:
        return participants[key]
    return participants.get(participantId)


def _detailed(frame):
    return 'damageStats' in frame and 'championStats' in frame


def _earlyGanks(frames, participantId, kills3, kills4):
    if len(frames) <= 3:
        return False, False
    frame3 = _participantFrame(frames[3], participantId)
    if frame3 is None:
        return False, False

    cs = (frame3.get('minionsKilled') or 0) + (frame3.get('jungleMinionsKilled') or 0)
    damage3 = 0
    if _detailed(frame3):
        damage3 = frame3['damageStats']['totalDamageDoneToChampions']
        fought3 = damage3 > 0
    else:
        fought3 = bool(kills3)
    detected3 = 12 <= cs < 20 and frame3.get('level') == 3 and fought3

    detected4 = False
    if len(frames) > 4:
        frame4 = _participantFrame(frames[4], participantId)
        if frame4 is not None:
            # Minute four needs new damage or a takedown, regardless of the player's level.
            detected4 = bool(kills4) or (
                _detailed(frame4) and frame4['damageStats']['totalDamageDoneToChampions'] > damage3
            )
    return detected3, detected4


def singleJungle(frames, participantId) -> dict:
    weights = dict.fromkeys(_LANES, 0)
    ganks = dict.fromkeys(_LANES, 0)
    minutePositions = []
    startCamp = None
    for minute in range(1, min(len(frames), ANALYSIS_MINUTES + 1)):
        participant = _participantFrame(frames[minute], participantId)
        if participant is None or participant.get('position') is None:
            continue
        position = participant['position']
        x, y = position['x'], position['y']
        zone = classifyMapZone(x, y)
        weights[zone] += 1
        minutePositions.append({'x': x, 'y': y, 'lane': zone, 'minute': minute})
        if minute == FIRST_CLEAR_FRAME:
            camp, side = detectStartCamp(x, y)
            startCamp = {'camp': camp, 'side': side}

    level3KillPositions = []
    level4KillPositions = []
    gankPositions = []
    timeLimit = ANALYSIS_MINUTES * 60_000
    for frame in frames:
        for event in frame.get('events') or ():
            if event['type'] != 'CHAMPION_KILL' or event['timestamp'] > timeLimit:
                continue
            if event['killerId'] != participantId and participantId not in (event.get('assistingParticipantIds') or ()):
                continue
            position = event['position']
            x, y = position['x'], position['y']
            zone = classifyMapZone(x, y)
            weights[zone] += KILL_WEIGHT
            lane = classifyGankLane(x, y)
            if lane is not None:
                ganks[lane] += 1
                gankPositions.append({'x': x, 'y': y, 'lane': lane})
            if event['timestamp'] <= 240_000:
                positions = level3KillPositions if event['timestamp'] <= 180_000 else level4KillPositions
                positions.append({'x': x, 'y': y, 'lane': lane or zone})

    level3, level4 = _earlyGanks(frames, participantId, level3KillPositions, level4KillPositions)
    return {
        'topZoneWeightSum': weights['top'],
        'midZoneWeightSum': weights['mid'],
        'botZoneWeightSum': weights['bot'],
        'totalZoneWeightSum': sum(weights.values()),
        'topGanks': ganks['top'],
        'midGanks': ganks['mid'],
        'botGanks': ganks['bot'],
        'startCamp': startCamp,
        'level3GankDetected': level3,
        'level4GankDetected': level4,
        'level3KillPositions': level3KillPositions,
        'level4KillPositions': level4KillPositions,
        'gankPositions': gankPositions,
        'minutePositions': minutePositions,
    }


def singleObjectives(frames, participantId, teamId) -> dict:
    result = {'gotFirstDragon': None, 'soloDragons': 0}
    for count, firstTime in _OBJECTIVES.values():
        result[count] = 0
        result[firstTime] = None

    for frame in frames:
        for event in frame.get('events') or ():
            if event['type'] != 'ELITE_MONSTER_KILL' or event['monsterType'] not in _OBJECTIVES:
                continue
            killerTeam = event.get('killerTeamId')
            if killerTeam is None:
                killerTeam = 100 if 1 <= event['killerId'] <= 5 else 200
            isDragon = event['monsterType'] == 'DRAGON'
            if isDragon and result['gotFirstDragon'] is None:
                result['gotFirstDragon'] = killerTeam == teamId
            if killerTeam != teamId:
                continue
            count, firstTime = _OBJECTIVES[event['monsterType']]
            result[count] += 1
            if result[firstTime] is None:
                result[firstTime] = event['timestamp'] / 1000
            if isDragon and event['killerId'] == participantId and not event.get('assistingParticipantIds'):
                result['soloDragons'] += 1
    return result


def _aggregateObjectives(objectives):
    firstDragons = [o['gotFirstDragon'] for o in objectives if o['gotFirstDragon'] is not None]
    dragons = sum(o['dragons'] for o in objectives)
    soloDragons = sum(o['soloDragons'] for o in objectives)
    result = {
        'firstDragonRate': sum(firstDragons) / len(firstDragons) if firstDragons else 0,
        'soloDragonRate': soloDragons / dragons if dragons else 0,
    }
    for count, firstTime in _OBJECTIVES.values():
        timeTotal = 0.0
        timeCount = 0
        for objective in objectives:
            if objective[firstTime] is not None:
                # Match the order of floating-point additions in Akari's average.
                timeTotal += objective[firstTime]
                timeCount += 1
        result['avg' + count.capitalize()] = sum(o[count] for o in objectives) / len(objectives)
        result['avg' + firstTime[0].upper() + firstTime[1:]] = timeTotal / timeCount if timeCount else None
    return result


def _aggregateEarlyGanks(jungles):
    result = {}
    for level in ('level3', 'level4'):
        count = sum(j[level + 'GankDetected'] for j in jungles)
        positions = level + 'KillPositions'
        result[level + 'GankCount'] = count
        result[level + 'GankRate'] = count / len(jungles) if jungles else 0
        result[positions] = [point for j in jungles for point in j[positions]]
    return result


def aggregateJungle(samples) -> dict | None:
    if not samples:
        return None
    jungles = [sample['jungle'] for sample in samples]
    games = len(jungles)
    totalWeight = sum(j['totalZoneWeightSum'] for j in jungles)
    result = {'gamesAnalyzed': games, 'totalZoneWeightSum': totalWeight}
    for lane in _LANES:
        weight = sum(j[lane + 'ZoneWeightSum'] for j in jungles)
        ganks = sum(j[lane + 'Ganks'] for j in jungles)
        result[lane + 'ZoneWeightSum'] = weight
        result['avg' + lane.capitalize() + 'ZonePercentage'] = weight / totalWeight if totalWeight else 0
        result['total' + lane.capitalize() + 'Ganks'] = ganks
        result['avg' + lane.capitalize() + 'Ganks'] = ganks / games

    firstClear = {}
    byTeam = {}
    for side, isBlue in (('blue', True), ('red', False)):
        team = [s['jungle'] for s in samples if s['isBlue'] == isBlue]
        own = dict.fromkeys(CAMPS, 0)
        invades = dict.fromkeys(CAMPS, 0)
        starts = [j['startCamp'] for j in team if j['startCamp'] is not None]
        for start in starts:
            counts = own if start['side'] == side else invades
            counts[start['camp']] += 1
        firstClear[side] = own
        firstClear[side + 'Invade'] = invades
        firstClear[side + 'Games'] = len(starts)

        byTeam[side + 'Games'] = len(team)
        for key, value in _aggregateEarlyGanks(team).items():
            byTeam[side + key[0].upper() + key[1:]] = value

    result['earlyGank'] = _aggregateEarlyGanks(jungles)
    result['earlyGank']['byTeam'] = byTeam
    result['firstClearCamp'] = firstClear
    result['objectives'] = _aggregateObjectives([sample['objectives'] for sample in samples])
    for key in ('gankPositions', 'minutePositions'):
        result[key] = [point for j in jungles for point in j[key]]
    return result


def jungleSample(frames, participantId, teamId) -> dict:
    """One game's input to aggregateJungle."""
    return {
        'jungle': singleJungle(frames, participantId),
        'objectives': singleObjectives(frames, participantId, teamId),
        'isBlue': teamId == 100,
    }


def analyzeJungle(games) -> dict | None:
    return aggregateJungle([jungleSample(game['timeline']['frames'], game['participantId'], game['teamId'])
                            for game in games])
