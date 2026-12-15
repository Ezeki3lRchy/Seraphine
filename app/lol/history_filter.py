"""Simple filters for parsed Career matches.
Ported from League Akari (MIT, Copyright (c) 2026 Hanxven)
"""

from dataclasses import dataclass

from .jungle import isAnalyzableGame


BOT_PUUID = '00000000-0000-0000-0000-000000000000'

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


def sgpHistoryParticipants(players):
    """Keep only the SGP fields used by Career filters."""
    return [
        {'puuid': p.get('puuid'), 'championId': p.get('championId'),
         'name': p.get('riotIdGameName') or p.get('summonerName') or '',
         'tagLine': p.get('riotIdTagline') or ''}
        for p in players
    ]


def historyParticipants(game):
    """Recovered rosters need no row icons or timeline IDs."""
    return game.get('participants') or game.get('filterParticipants', ())


def matchesHistory(game: dict, state: HistoryFilter, nowMs: int) -> bool:
    """Test one match. Result and position refer to the player whose Career is open.

    Win/Loss follows the displayed result, while Akari excludes aborted games from both filters.
    """
    if state.timeRange != 'all':
        start = nowMs - _HOURS[state.timeRange] * 3_600_000
        if not start <= game['timeStamp'] <= nowMs:
            return False
    if state.cleanSamples:
        if not 600 <= game['durationSecs'] <= 999999:
            return False
        if not isAnalyzableGame(game['gameType'], game['queueId'], game['endOfGameResult'], game['remake']):
            return False
    if state.winLoss != 'all':
        # Match the Career row. Only Clean samples independently excludes aborts.
        if game['remake'] or state.winLoss != ('win' if game['win'] else 'loss'):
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
