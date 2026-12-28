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
MINUTE_MS = 60_000
# Real minute frames are a little off the clock. An end-of-game frame can fall anywhere.
MINUTE_TOLERANCE_MS = 2_000
START_CAMP_RADIUS = 900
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


def detectStartCamp(x, y) -> tuple[str, str] | None:
    """Estimate the opening camp when exactly one recognized camp is close to the sample."""
    nearby = [camp for camp in BLUE_SIDE_CAMPS + RED_SIDE_CAMPS
              if (x - camp['x']) ** 2 + (y - camp['y']) ** 2 <= START_CAMP_RADIUS ** 2]
    if len(nearby) == 1:
        return nearby[0]['camp'], nearby[0]['side']
    return None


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
    participants = frame.get('participantFrames')
    if not isinstance(participants, dict):
        return None
    key = str(participantId)
    participant = participants.get(key, participants.get(participantId))
    return participant if isinstance(participant, dict) else None


def _number(value, low=0, high=2 ** 53):
    return type(value) in (int, float) and low <= value <= high


def _position(data):
    position = data.get('position')
    if not isinstance(position, dict):
        return None
    x, y = position.get('x'), position.get('y')
    if _number(x, 0, 15000) and _number(y, 0, 15000):
        return x, y
    return None


def _basePosition(x, y):
    # The fountains are in the southwest and northeast corners of the minimap.
    return (x < 2000 and y < 2000) or (x > 13_000 and y > 13_000)


def _frameEvents(frame):
    events = frame.get('events')
    if isinstance(events, (list, tuple)):
        return (event for event in events if isinstance(event, dict))
    return ()


def _events(frames, eventType):
    events = [event for frame in frames if isinstance(frame, dict)
              for event in _frameEvents(frame)
              if event.get('type') == eventType and _number(event.get('timestamp'))]
    return sorted(events, key=lambda event: event['timestamp'])


def _minuteParticipants(frames, participantId):
    minutes = {}
    offsets = {}
    for frame in frames:
        if not isinstance(frame, dict):
            continue
        timestamp = frame.get('timestamp')
        if not _number(timestamp):
            continue
        minute = round(timestamp / MINUTE_MS)
        offset = abs(timestamp - minute * MINUTE_MS)
        if (not 1 <= minute <= ANALYSIS_MINUTES
                or offset > MINUTE_TOLERANCE_MS
                or offset >= offsets.get(minute, float('inf'))):
            continue
        if any(event.get('type') == 'GAME_END' for event in _frameEvents(frame)):
            continue
        participant = _participantFrame(frame, participantId)
        if participant is not None:
            minutes[minute] = participant
            offsets[minute] = offset
    return minutes


def _championDamage(frame):
    damage = frame.get('damageStats')
    if isinstance(damage, dict) and 'championStats' in frame:
        value = damage.get('totalDamageDoneToChampions')
        if _number(value):
            return value
    return None


def _earlyGanks(minutes, kills3, kills4):
    frame3 = minutes.get(3)
    if frame3 is None:
        return False, False

    counts = (frame3.get(key) for key in ('minionsKilled', 'jungleMinionsKilled'))
    cs = sum(count for count in counts if _number(count))
    damage3 = _championDamage(frame3)
    fought3 = bool(kills3) if damage3 is None else damage3 > 0
    detected3 = 12 <= cs < 20 and frame3.get('level') == 3 and fought3

    frame4 = minutes.get(4)
    if frame4 is None:
        return detected3, False
    # Minute four needs new damage or a takedown, regardless of the player's level.
    damage4 = _championDamage(frame4)
    detected4 = bool(kills4) or (damage4 is not None and damage4 > (damage3 or 0))
    return detected3, detected4


def _assistIds(event):
    ids = event.get('assistingParticipantIds')
    return ids if isinstance(ids, (list, tuple)) else ()


def _teamForParticipant(participantId):
    if type(participantId) is int and 1 <= participantId <= 10:
        return 100 if participantId <= 5 else 200
    return None


def singleJungle(frames, participantId) -> dict:
    weights = dict.fromkeys(_LANES, 0)
    ganks = dict.fromkeys(_LANES, 0)
    minutePositions = []
    startCamp = None
    minutes = _minuteParticipants(frames, participantId)
    for minute, participant in sorted(minutes.items()):
        position = _position(participant)
        if position is None:
            continue
        x, y = position
        zone = 'base' if _basePosition(x, y) else classifyMapZone(x, y)
        if zone != 'base':
            weights[zone] += 1
        minutePositions.append({'x': x, 'y': y, 'lane': zone, 'minute': minute})
        if minute == 1 and zone != 'base':
            nearby = detectStartCamp(x, y)
            if nearby is not None:
                startCamp = {'camp': nearby[0], 'side': nearby[1]}

    level3KillPositions = []
    level4KillPositions = []
    gankPositions = []
    takedowns = []
    fought3 = fought4 = False
    for event in _events(frames, 'CHAMPION_KILL'):
        timestamp = event['timestamp']
        if timestamp > ANALYSIS_MINUTES * MINUTE_MS:
            break
        killer = event.get('killerId') == participantId
        if not killer and participantId not in _assistIds(event):
            continue
        fought3 |= timestamp <= 3 * MINUTE_MS
        fought4 |= 3 * MINUTE_MS < timestamp <= 4 * MINUTE_MS
        position = _position(event)
        if position is None:
            takedowns.append({'x': None, 'y': None, 'lane': None,
                              'seconds': timestamp / 1000, 'assist': not killer})
            continue
        x, y = position
        zone = classifyMapZone(x, y)
        takedowns.append({'x': x, 'y': y, 'lane': zone,
                          'seconds': timestamp / 1000, 'assist': not killer})
        weights[zone] += KILL_WEIGHT
        lane = classifyGankLane(x, y)
        if lane is not None:
            ganks[lane] += 1
            gankPositions.append({'x': x, 'y': y, 'lane': lane})
        if timestamp <= 4 * MINUTE_MS:
            positions = level3KillPositions if timestamp <= 3 * MINUTE_MS else level4KillPositions
            positions.append({'x': x, 'y': y, 'lane': lane or zone})

    level3, level4 = _earlyGanks(minutes, fought3, fought4)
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
        'takedowns': takedowns,
    }


def singleObjectives(frames, participantId, teamId) -> dict:
    result = {'gotFirstDragon': None, 'soloDragons': 0}
    for count, firstTime in _OBJECTIVES.values():
        result[count] = 0
        result[firstTime] = None

    seenDragon = False
    for event in _events(frames, 'ELITE_MONSTER_KILL'):
        monster = event.get('monsterType')
        if not isinstance(monster, str) or monster not in _OBJECTIVES:
            continue
        killer = event.get('killerId')
        killerTeam = event.get('killerTeamId')
        if killerTeam not in (100, 200):
            killerTeam = _teamForParticipant(killer)
        isDragon = monster == 'DRAGON'
        if isDragon and not seenDragon:
            if killerTeam is not None:
                result['gotFirstDragon'] = killerTeam == teamId
            seenDragon = True
        if killerTeam is None or killerTeam != teamId:
            continue
        count, firstTime = _OBJECTIVES[monster]
        result[count] += 1
        if result[firstTime] is None:
            result[firstTime] = event['timestamp'] / 1000
        if isDragon and killer == participantId and not event.get('assistingParticipantIds'):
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
    if teamId not in (100, 200):
        # LCU can omit the side. Use the same Rift participant slots as for objective events.
        teamId = _teamForParticipant(participantId)
    return {
        'jungle': singleJungle(frames, participantId),
        'objectives': singleObjectives(frames, participantId, teamId),
        'isBlue': teamId == 100,
    }


def analyzeJungle(games) -> dict | None:
    return aggregateJungle([jungleSample(game['timeline']['frames'], game['participantId'], game['teamId'])
                            for game in games])
