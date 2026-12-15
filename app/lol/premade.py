"""Infer premade groups for the current game from recent team rosters.
Detection uses only the games the page already loads (up to 11 per player).
Ported from League Akari (MIT, Copyright (c) 2026 Hanxven)
"""
from collections import defaultdict
from itertools import combinations
from string import ascii_uppercase


MIN_GAMES = 5


def isArena(game):
    """Arena's ordinary team IDs combine multiple opposing subteams."""
    return game.get('queueId') in (1700, 1710, 1750) or game.get('gameMode') == 'CHERRY'


def removeSubsets(groups):
    """Keep maximal groups, preserving the first occurrence of equal groups."""
    unique = dict.fromkeys(map(frozenset, groups))
    return [group for group in unique if not any(group < other for other in unique)]


def mergeOverlappingSets(groups):
    """Join connected groups, retaining the order of their first appearance."""
    merged = []
    for group in map(set, groups):
        overlaps = [other for other in merged if not group.isdisjoint(other)]
        if not overlaps:
            merged.append(group)
            continue
        first, *rest = overlaps
        first.update(group, *rest)
        for other in rest:
            merged.remove(other)
    return merged


def calculateTogetherTimes(games, players):
    """Return groups whose least frequent pair played together at least five times."""
    matches = {}
    for game in games:
        if isArena(game):
            continue
        for teamId, roster in game.get('premadeTeams', {}).items():
            if len(roster) > 1:
                matches[str(game['gameId']), teamId] = roster

    # Count distinct games per pair, retaining the team so opposing duos
    # with identical game histories do not collapse into one group.
    together = defaultdict(dict)
    for (gameId, teamId), roster in matches.items():
        for pair in combinations((p for p in players if p in roster), 2):
            together[pair][gameId] = teamId

    # Walk combinations in roster order, pruning when a pair misses the threshold.
    # Akari keys each group by the game IDs of its first least frequent pair.
    groups = {}

    def visit(prefix, remaining):
        for i, player in enumerate(remaining):
            candidate = prefix + (player,)
            if prefix:
                ids = min((together[pair] for pair in combinations(candidate, 2)), key=len)
                if len(ids) < MIN_GAMES:
                    continue
                key = frozenset(ids.items())
                group = frozenset(candidate)
                if key not in groups or groups[key] < group:
                    groups[key] = group
            visit(candidate, remaining[i + 1:])

    visit((), list(players))
    return groups.values()


def premadeTeamMap(sides, games, participationGroups=()):
    """Map visible PUUIDs to group letters, excluding groups spanning both sides."""
    sideOf = {p: index for index, side in enumerate(sides) for p in side if p}
    calculated = calculateTogetherTimes(games, sideOf.keys())
    inferred = mergeOverlappingSets(removeSubsets(calculated))
    live = [sideOf.keys() & group for group in participationGroups]
    live = removeSubsets(group for group in live if len(group) > 1 and len({sideOf[p] for p in group}) == 1)
    # Never split a confirmed party or expand it with historical teammates.
    confirmed = set().union(*live)
    groups = live + [group for group in inferred if group.isdisjoint(confirmed)]
    letters = iter(ascii_uppercase)
    result = {}
    for group in groups:
        if len({sideOf[p] for p in group}) == 1:
            result.update(dict.fromkeys(group, next(letters)))
    return result
