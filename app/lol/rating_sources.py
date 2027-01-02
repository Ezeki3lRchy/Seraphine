"""Map a rating to the right player without requesting a second match history."""
from .player_rating import rateMatch


def _sameGame(row, other):
    return (isinstance(other, dict)
            and all(other.get(key, row.get(key)) == row.get(key)
                    for key in ('queueId', 'gameId', 'mapId', 'gameType', 'gameMode')
                    if row.get(key) is not None))


def _identityMap(detail):
    rows = detail.get('participantIdentities')
    if not isinstance(rows, list):
        return {}
    identities = {}
    for item in rows:
        if not isinstance(item, dict) or not isinstance(item.get('player'), dict):
            return {}
        puuid, seat = item['player'].get('puuid'), item.get('participantId')
        if (not isinstance(puuid, str) or not puuid or puuid in identities
                or type(seat) is not int or seat in identities.values()):
            return {}
        identities[puuid] = seat
    return identities


def _withServerStats(detail, summary, identities):
    """Join by PUUID, not the order or seat number used by another match service."""
    if not _sameGame(detail, summary) or len(identities) != 10:
        return detail
    players = summary.get('participants')
    if not isinstance(players, list) or len(players) != 10:
        return detail
    bySeat = {}
    for player in players:
        if not isinstance(player, dict) or not isinstance(player.get('puuid'), str):
            return detail
        seat = identities.get(player['puuid'])
        if seat is None or seat in bySeat:
            return detail
        bySeat[seat] = player

    if not isinstance(detail.get('participants'), list):
        return detail
    roster = []
    for p in detail['participants']:
        if (not isinstance(p, dict) or type(p.get('participantId')) is not int
                or not isinstance(p.get('stats'), dict)):
            return detail
        extra = bySeat.get(p.get('participantId'))
        if (not extra or extra.get('championId') != p.get('championId')
                or extra.get('teamId') != p.get('teamId')
                or extra.get('win') != p['stats'].get('win')
                or extra.get('gameEndedInEarlySurrender')):
            return detail
        # Both inputs can belong to the shared per-connection caches.
        stats = {**extra, **{key: value for key, value in p['stats'].items() if value is not None}}
        if isinstance(extra.get('challenges'), dict) and isinstance(p['stats'].get('challenges'), dict):
            stats['challenges'] = {**extra['challenges'],
                                   **{k: v for k, v in p['stats']['challenges'].items() if v is not None}}
        roster.append(dict(p, stats=stats))
    return dict(detail, participants=roster)


def detailRatings(detail, summary=None):
    """Key by the detail's participant IDs, as used by the scoreboard."""
    if isinstance(detail, dict) and summary and 'opggScores' not in detail:
        detail = _withServerStats(detail, summary, _identityMap(detail))
    return rateMatch(detail)


def rowRating(row, puuid, detail, summary):
    """The list can carry metadata missing from its LCU detail. No rating for a remake."""
    if row.get('remake') or row.get('source') == 'opgg' or not puuid:
        return None
    if detail and _sameGame(row, detail):
        identities = _identityMap(detail)
        seat = identities.get(puuid)
        if seat is None:
            return None
        full = {'gameDuration': row.get('durationSecs'), 'gameType': row.get('gameType'),
                'mapId': row.get('mapId'), 'gameMode': row.get('gameMode'),
                'endOfGameResult': row.get('endOfGameResult'), **detail}
        roster = full.get('participants')
        if not isinstance(roster, list) or any(not isinstance(p, dict) or not isinstance(p.get('stats'), dict)
                                               for p in roster):
            return None
        me = next((p for p in roster if p.get('participantId') == seat), None)
        if not me or (row.get('championId') and row['championId'] != me.get('championId')):
            return None
        if len(roster) >= 10 or me['stats'].get('gameEndedInEarlySurrender'):
            return rateMatch(_withServerStats(full, summary, identities), only=seat).get(seat)
    if (_sameGame(row, summary) and summary.get('gameId') == row.get('gameId')
            and summary.get('queueId') == row.get('queueId')):
        players = summary.get('participants')
        if not isinstance(players, list):
            return None
        matches = [p for p in players if isinstance(p, dict) and p.get('puuid') == puuid]
        if (len(matches) == 1 and type(matches[0].get('participantId')) is int
                and matches[0].get('championId') == row.get('championId')):
            seat = matches[0]['participantId']
            return rateMatch(summary, only=seat).get(seat)
    return None
