"""Filters for parsed Career matches.
Ported from League Akari (MIT, Copyright (c) 2026 Hanxven)
"""

from dataclasses import dataclass

from .jungle import isAnalyzableGame


BOT_PUUID = '00000000-0000-0000-0000-000000000000'
HISTORY_POSITIONS = frozenset({'TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'UTILITY'})

_HOURS = {
    'last3Hours': 3,
    'last12Hours': 12,
    'last24Hours': 24,
    'last3Days': 3 * 24,
    'last7Days': 7 * 24,
    'last30Days': 30 * 24,
}


@dataclass(frozen=True)
class HistoryFilter:
    winLoss: str = 'all'
    timeRange: str = 'all'
    positions: frozenset[str] = frozenset()
    championIds: frozenset[int] = frozenset()
    summonerPuuids: frozenset[str] = frozenset()
    cleanSamples: bool = False


@dataclass(frozen=True)
class HistoryGroup:
    """Conditions within a group must all hold. Selections within a field are alternatives."""
    exclude: bool = False
    winLoss: str = 'all'
    positions: frozenset[str] = frozenset()
    playedChampions: frozenset[int] = frozenset()
    enemyChampions: frozenset[int] = frozenset()
    cleanSamples: bool = False

    @property
    def hasConditions(self):
        return bool(self.winLoss != 'all' or self.positions or self.playedChampions
                    or self.enemyChampions or self.cleanSamples)


@dataclass(frozen=True)
class AdvancedHistoryFilter:
    groups: tuple[HistoryGroup, ...] = ()
    requireAll: bool = False


def sgpHistoryParticipants(players):
    """Keep only the SGP fields used by Career filters."""
    return [
        {'puuid': p.get('puuid'), 'championId': p.get('championId'), 'teamId': p.get('teamId'),
         'name': p.get('riotIdGameName') or p.get('summonerName') or '',
         'tagLine': p.get('riotIdTagline') or ''}
        for p in players
    ]


def historyParticipants(game):
    """Recovered rosters need no row icons or timeline IDs."""
    return game.get('participants') or game.get('filterParticipants', ())


def _matchesResultAndSample(game, winLoss, cleanSamples):
    if cleanSamples:
        if not 600 <= game['durationSecs'] <= 999999:
            return False
        if not isAnalyzableGame(game['gameType'], game['queueId'], game['endOfGameResult'], game['remake']):
            return False
    return winLoss == 'all' or (not game['remake'] and winLoss == ('win' if game['win'] else 'loss'))


def matchesHistory(game: dict, state: HistoryFilter, nowMs: int) -> bool:
    """Test one match. Result and position refer to the player whose Career is open.

    Win/Loss follows the displayed result, while Akari excludes aborted games from both filters.
    """
    if state.timeRange != 'all':
        start = nowMs - _HOURS[state.timeRange] * 3_600_000
        if not start <= game['timeStamp'] <= nowMs:
            return False
    if not _matchesResultAndSample(game, state.winLoss, state.cleanSamples):
        return False
    if state.positions and game['junglePosition'] not in state.positions:
        return False

    # Each selected champion and player must appear somewhere on either team.
    # The subject's champion is known even before the LCU detail arrives.
    participants = historyParticipants(game)
    if state.championIds:
        champions = {game['championId']}
        champions.update(p['championId'] for p in participants)
        if not state.championIds.issubset(champions):
            return False
    if state.summonerPuuids:
        players = {p['puuid'] for p in participants}
        players.add(game.get('puuid'))
        players.discard(BOT_PUUID)
        return state.summonerPuuids.issubset(players)
    return True


def _enemyMatches(game, champions):
    """Return None when team data cannot establish presence or absence."""
    team = game.get('teamId')
    # The two-team representation does not identify Arena subteams.
    if team not in (100, 200) or game.get('queueId') in (1700, 1710):
        return None
    enemy = 200 if team == 100 else 100
    # An absence requires all five opponents. A partial roster can still prove presence.
    for roster in (game.get('participants') or (), game.get('filterParticipants') or ()):
        foes = [p for p in roster if p.get('teamId') == enemy]
        if any(p.get('championId') in champions for p in foes):
            return True
        if len(foes) == 5 and all(p.get('championId') for p in foes):
            return False
    return None


def _matchesGroup(game, group):
    if not _matchesResultAndSample(game, group.winLoss, group.cleanSamples):
        return False
    if group.playedChampions and game['championId'] not in group.playedChampions:
        return False
    position = game.get('junglePosition')
    if group.positions and position in HISTORY_POSITIONS and position not in group.positions:
        return False
    enemy = _enemyMatches(game, group.enemyChampions) if group.enemyChampions else True
    if enemy is False:
        return False
    if group.positions and position not in HISTORY_POSITIONS:
        return None
    return enemy


def matchesAdvancedHistory(game: dict, state: AdvancedHistoryFilter) -> bool | None:
    """An unresolved exclusion cannot qualify a row. An independent match can resolve a union."""
    included, excluded = [], []
    for group in state.groups:
        if group.hasConditions:
            (excluded if group.exclude else included).append(_matchesGroup(game, group))
    if True in excluded:
        return False
    if included:
        if state.requireAll and False in included:
            return False
        if not state.requireAll and all(result is False for result in included):
            return False
    if None in excluded:
        return None
    if not included:
        return True
    if not state.requireAll and True in included:
        return True
    return None if None in included else True
