"""Infer premade groups for the current game from recent team rosters.
Ported from League Akari (MIT, Copyright (c) 2026 Hanxven)
"""
from collections import defaultdict
from itertools import combinations
from string import ascii_uppercase


MIN_GAMES = 5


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
        # Akari flattens teams in numeric teamId order, then keys by gameId alone.
        # This keeps the last multi-player team, even before filtering to current players.
        for _, roster in sorted(game.get('premadeTeams', {}).items()):
            if len(roster) > 1:
                matches[str(game['gameId'])] = roster

    together = defaultdict(set)
    for gameId, roster in matches.items():
        for pair in combinations((p for p in players if p in roster), 2):
            together[pair].add(gameId)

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
                key = frozenset(ids)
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
    groups = removeSubsets(group for group in live + inferred if len(group) > 1)
    letters = iter(ascii_uppercase)
    result = {}
    for group in groups:
        if len({sideOf[p] for p in group}) == 1:
            result.update(dict.fromkeys(group, next(letters)))
    return result
