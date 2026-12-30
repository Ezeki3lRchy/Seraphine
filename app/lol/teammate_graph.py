"""Same-team observations from match history on one server."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations

from .history_filter import BOT_PUUID
from .jungle import PVE_QUEUES
from .premade import isArena


@dataclass(frozen=True)
class Roster:
    gameId: str
    timestamp: int
    players: dict[str, str]
    partial: bool = False


def _positiveInt(value):
    return type(value) is int and value > 0


def _gameId(value):
    if _positiveInt(value):
        return str(value)
    return value.strip() if isinstance(value, str) and value.strip() not in ("", "0") else ""


def _localDate(timestamp):
    if not _positiveInt(timestamp) or timestamp >= 32_503_680_000_000:
        return None
    try:
        return date.fromtimestamp(timestamp // 1000)
    except (OSError, OverflowError, ValueError):
        return None


def _puuid(value):
    return (isinstance(value, str) and bool(value) and not any(c.isspace() for c in value)
            and value.casefold() not in (BOT_PUUID, "0", "bot", "none", "null", "undefined"))


def _bot(player):
    return (player.get("puuid") == BOT_PUUID or player.get("bot") is True or player.get("playerType") == "BOT"
            or player.get("isBot") is True)


def _record(value):
    return value if isinstance(value, dict) else {}


def _rows(value):
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    return []


def _match(game):
    game = _record(game)
    return _record(game["json"]) if "json" in game else game


def _remake(stats):
    return any(stats.get(key) is True for key in
               ("teamEarlySurrendered", "gameEndedInEarlySurrender", "remake", "isRemake"))


def isExcludedGame(game):
    """Identify matches excluded even when their roster details are unavailable."""
    game = _match(game)
    queue = game.get("queueId")
    if isinstance(queue, str) and queue.isascii() and queue.isdecimal() and len(queue) <= 8:
        game = {**game, "queueId": int(queue)}
        queue = game["queueId"]
    result = game.get("endOfGameResult")
    if (isArena(game) or (type(queue) is int and (queue == 0 or queue in PVE_QUEUES))
            or game.get("gameType") in ("CUSTOM_GAME", "BOT_GAME")
            or game.get("gameMode") in ("PRACTICETOOL", "TUTORIAL")
            or (isinstance(result, str) and result.startswith("Abort_")) or _remake(game)):
        return True
    for participant in _rows(game.get("participants")):
        stats = _record(participant.get("stats"))
        if _remake(participant) or _remake(stats) or _bot(participant):
            return True
    return any(_bot(_record(row.get("player"))) for row in _rows(game.get("participantIdentities")))


def _name(player):
    name = player.get("gameName") or player.get("riotIdGameName") or player.get("summonerName")
    tag = player.get("tagLine") or player.get("riotIdTagline") or player.get("riotIdTagLine")
    if not isinstance(name, str) or not name.strip():
        return ""
    return f"{name.strip()}#{tag.strip()}" if isinstance(tag, str) and tag.strip() else name.strip()


def rosterFromGame(game, owner: str) -> Roster | None:
    """Read the owner's side from a full LCU game or an SGP game."""
    game = _match(game)
    gameId = _gameId(game.get("gameId"))
    timestamp = game.get("gameCreation")
    if not gameId or _localDate(timestamp) is None or not _puuid(owner) or isExcludedGame(game):
        return None
    identities = {}
    if "participantIdentities" in game:
        for row in _rows(game["participantIdentities"]):
            participantId = row.get("participantId")
            if not _positiveInt(participantId):
                continue
            if participantId in identities:
                return None
            identities[participantId] = _record(row.get("player"))

    teams = defaultdict(dict)
    slots = Counter()
    seen = set()
    for row in _rows(game.get("participants")):
        team = row.get("teamId")
        if type(team) is not int or team not in (100, 200):
            continue
        slots[team] += 1
        participantId = row.get("participantId")
        player = row
        if "participantIdentities" in game:
            player = identities.get(participantId, {}) if _positiveInt(participantId) else {}
        puuid = player.get("puuid")
        if not _puuid(puuid):
            continue
        if puuid in seen:
            return None
        seen.add(puuid)
        teams[team][puuid] = _name(player)

    for team, players in teams.items():
        if owner in players and len(players) > 1:
            # A match list can include just a few participants. Count known
            # teammates, but ask for the detail before treating a side as complete.
            five = (game.get('gameMode') in ('CLASSIC', 'ARAM') or
                    str(game.get('queueId')) in ('400', '420', '430', '440', '450', '490', '700', '720', '2400'))
            expected = max(slots[team], 5 if five else 2)
            return Roster(gameId, timestamp, players, partial=len(players) < expected)
    return None


def dayCount(times):
    """Count dates in the computer's local time zone."""
    return len({_localDate(timestamp) for timestamp in times} - {None})


@dataclass(frozen=True)
class Graph:
    gameCount: int
    names: dict[str, str]
    playerCounts: dict[str, int]
    edges: dict[tuple[str, str], tuple[int, ...]]
    firstTime: int
    lastTime: int
    _times: dict[tuple[str, str], tuple[int, ...]] = field(repr=False)
    _teams: dict[str, frozenset[frozenset[str]]] = field(repr=False)

    def times(self, a, b) -> tuple[int, ...]:
        return self._times.get(tuple(sorted((a, b))), ())

    def _nameKey(self, player):
        return self.names.get(player, "").casefold(), player

    def peers(self, puuid, byDays=False) -> list[str]:
        def rank(item):
            peer, times = item
            metrics = (-dayCount(times), -len(times)) if byDays else (-len(times), -dayCount(times))
            return (*metrics, *self._nameKey(peer))

        peers = [(b if a == puuid else a, times)
                 for (a, b), times in self.edges.items() if puuid in (a, b)]
        return [peer for peer, _ in sorted(peers, key=rank)]

    def thirds(self, a, b) -> list[tuple[str, int]]:
        # Only the selected pair needs this breakdown. Each game counts once,
        # even when two saved players supplied the same or overlapping rosters.
        counts = Counter()
        for sides in self._teams.values():
            shared = {p for side in sides if a in side and b in side for p in side if p not in (a, b)}
            counts.update(shared)
        return sorted(counts.items(), key=lambda item: (-item[1], *self._nameKey(item[0])))


def buildGraph(rosters, saved: dict[str, str]) -> Graph:
    """Count each game once and use its observed sides independently."""
    observed = defaultdict(list)
    named = {}
    for roster in rosters:
        if not isinstance(roster, Roster) or not isinstance(roster.players, dict):
            continue
        gameId = _gameId(roster.gameId)
        if not gameId or _localDate(roster.timestamp) is None:
            continue
        players = frozenset(p for p in roster.players if _puuid(p))
        if len(players) < 2 or players.isdisjoint(saved):
            continue
        observed[gameId].append((roster.timestamp, players))
        for player in players:
            name = roster.players[player]
            if isinstance(name, str) and name.strip():
                candidate = (roster.timestamp, name.strip())
                if candidate > named.get(player, (0, "")):
                    named[player] = candidate

    names = {p: name for p, (_, name) in sorted(named.items())}
    for player, name in sorted(saved.items()):
        if isinstance(name, str) and name.strip():
            names[player] = name.strip()
    playerCounts = Counter()
    gameTimes = []
    pairTimes = defaultdict(list)
    teams = {}
    for gameId, sides in observed.items():
        timestamp = max(t for t, _ in sides)
        gameTimes.append(timestamp)
        players = set()
        pairs = set()
        teams[gameId] = frozenset(side for _, side in sides)
        for side in teams[gameId]:
            players.update(side)
            pairs.update(combinations(sorted(side), 2))
        playerCounts.update(players)
        for pair in pairs:
            pairTimes[pair].append(timestamp)
    names = {p: names.get(p, "") for p in sorted(playerCounts.keys() | saved.keys())}
    times = {pair: tuple(sorted(values)) for pair, values in sorted(pairTimes.items())}
    return Graph(len(gameTimes), names, dict(sorted(playerCounts.items())),
                 {pair: values for pair, values in times.items() if len(values) >= 2},
                 min(gameTimes, default=0), max(gameTimes, default=0), times, teams)
