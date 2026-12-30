"""Load recent teammate rosters from the connected client's match history."""

from .batch import gatherOrCancel
from .connector import connector
from .history_filter import BOT_PUUID
from .teammate_graph import Roster, isExcludedGame, rosterFromGame


async def fetchRosters(owner: str, known: dict[str, Roster], *, limit=20) -> tuple[list[Roster], bool] | None:
    """Return newest rosters and whether any eligible match lacked a usable roster.

    An unavailable list returns None so the caller can keep its local snapshot.
    Successful lists bound the result to the games they contain.
    """
    games = await connector.getSummonerGamesByPuuidQuietly(owner, 0, limit - 1)
    if games is None:
        return None

    rosters = []
    needsDetail = []
    seen = set()
    partial = False
    for game in games[:limit]:
        if not isinstance(game, dict):
            partial = True
            continue
        if isExcludedGame(game):
            continue
        gameId = game.get("gameId")
        if type(gameId) not in (int, str) or not gameId or str(gameId).strip() in ('', '0'):
            partial = True
            continue
        key = str(gameId)
        if key in seen:
            continue
        seen.add(key)

        cached = known.get(key)
        if (cached is not None and not cached.partial and cached.gameId == key
                and cached.timestamp == game.get("gameCreation")
                and owner in cached.players and len(cached.players) > 1
                and BOT_PUUID not in cached.players):
            rosters.append(cached)
            continue

        roster = rosterFromGame(game, owner)
        if roster is not None and not roster.partial:
            rosters.append(roster)
        else:
            needsDetail.append(game)

    async def fetchDetail(game: dict) -> tuple[Roster | None, bool]:
        gameId = game["gameId"]
        detail = await connector.getGameDetailByGameIdQuietly(gameId)
        if not isinstance(detail, dict) or str(detail.get("gameId")) != str(gameId):
            return None, True

        # The connector shares its cached detail with Career and other callers.
        merged = detail.copy()
        for key in ("gameCreation", "queueId", "gameMode", "gameType"):
            listed = game.get(key)
            actual = detail.get(key)
            if actual is None:
                merged[key] = listed
            elif listed is not None and str(listed) != str(actual):
                return None, True

        if isExcludedGame(merged):
            return None, False
        roster = rosterFromGame(merged, owner)
        return roster, roster is None or roster.partial

    pending = iter(needsDetail)

    async def fetchPending() -> None:
        nonlocal partial
        for game in pending:
            roster, missing = await fetchDetail(game)
            if roster is not None:
                rosters.append(roster)
            partial |= missing

    await gatherOrCancel(*(fetchPending() for _ in range(min(2, len(needsDetail)))))
    return sorted(rosters, key=lambda roster: (roster.timestamp, roster.gameId), reverse=True), partial
