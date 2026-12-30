"""Identify the local player's game without polling or fetching a history page."""
from dataclasses import dataclass
import hashlib

from PySide6.QtCore import QCoreApplication

from app.common.config import isChineseText
from .connector import connector


@dataclass(frozen=True)
class Match:
    server: str
    game_id: int
    account: str  # hashed PUUID; never put player names or IDs in filenames


def account_key(puuid):
    if not isinstance(puuid, str) or not puuid.strip() or puuid == '00000000-0000-0000-0000-000000000000':
        return ''
    return hashlib.sha256(puuid.encode()).hexdigest()


def spectator_or_replay(session):
    if not isinstance(session, dict):
        return False
    return any(obj.get(key) for obj in (session, session.get('gameData')) if isinstance(obj, dict)
               for key in ('isSpectator', 'isSpectating', 'isReplay'))


def practice_tool(session):
    """True for Practice Tool, False for a known other mode, None for a partial snapshot."""
    if not isinstance(session, dict):
        return None
    data = session.get('gameData')
    data = data if isinstance(data, dict) else {}
    queue = data.get('queue')
    queue = queue if isinstance(queue, dict) else {}
    ids = (str(queue.get('id')), str(data.get('queueId')))
    modes = [obj['gameMode'].strip().upper() for obj in (session.get('map'), queue, data)
             if isinstance(obj, dict) and isinstance(obj.get('gameMode'), str)]
    if 'PRACTICETOOL' in modes or '3140' in ids:
        return True
    # Custom/unknown queue placeholders alone don't identify the game mode.
    if any(modes) or any(q.isdecimal() and q != '0' for q in ids):
        return False
    return None


def candidate(session, summoner):
    """Identify a session worth checking. This alone never establishes participation."""
    if not isinstance(session, dict) or not isinstance(summoner, dict):
        return None
    data = session.get('gameData')
    if not isinstance(data, dict) or spectator_or_replay(session):
        return None
    game_id = data.get('gameId')
    account = account_key(summoner.get('puuid'))
    if not account or type(game_id) is not int or not 0 < game_id < 2**63:
        return None
    # Lockfile-based connections on macOS may not expose a server.
    return Match((connector.server or '').upper(), game_id, account)


def identify(session, summoner):
    """Use the same gameflow snapshot as the in-game page, including for reconnects."""
    match = candidate(session, summoner)
    if not match:
        return None
    data = session['gameData']
    for side in ('teamOne', 'teamTwo'):
        roster = data.get(side)
        if not isinstance(roster, list):
            continue
        for player in roster:
            if not isinstance(player, dict):
                continue
            # A client can omit PUUID in a roster. A contradictory PUUID never matches.
            if player.get('puuid'):
                local = player['puuid'] == summoner['puuid']
            else:
                local = summoner.get('summonerId') and player.get('summonerId') == summoner['summonerId']
            if local:
                return match
    return None


def _participant(data, match):
    """LCU joins two arrays by participantId. SGP has flat participants."""
    if not isinstance(data, dict) or data.get('gameId') != match.game_id:
        return None
    if match.server and data.get('platformId') and data['platformId'].upper() != match.server:
        return None
    players = data.get('participants') or []
    if 'participantIdentities' in data:
        ids = [item.get('participantId') for item in data['participantIdentities']
               if account_key(item.get('player', {}).get('puuid')) == match.account]
        if len(ids) != 1 or not ids[0]:
            return None
        matches = [p for p in players if p.get('participantId') == ids[0]]
    else:
        matches = [p for p in players if account_key(p.get('puuid')) == match.account]
    if len(matches) != 1:
        return None
    player = matches[0]
    if player.get('puuid') and account_key(player['puuid']) != match.account:
        return None
    return player


def _result(data, match):
    player = _participant(data, match)
    if not player:
        return None
    stats = player.get('stats', player)
    kda = [stats.get(key) for key in ('kills', 'deaths', 'assists')]
    duration = data.get('gameDuration')
    won = stats.get('win')
    if (type(won) is not bool or type(duration) is not int or duration <= 0
            or any(type(v) is not int or v < 0 for v in kda)):
        return None
    manager = connector.manager
    champion = manager.getChampionNameById(player['championId'])
    mode = manager.getNameMapByQueueId(data['queueId'])['name']
    if not champion or not mode:
        return None
    # Use the same localized result as the match header, including regional locales.
    if isChineseText():
        outcome = '胜利' if won else '失败'
    else:
        outcome = QCoreApplication.translate('GameTitleBar', 'Victory' if won else 'Defeat')
    result = {'mode': mode, 'champion': champion, 'outcome': outcome, 'kda': kda, 'duration': duration}
    if data.get('gameCreation'):
        result['created'] = data['gameCreation'] / 1000
    return result


async def result_for(match):
    """Try the exact game only, never assume the latest game is the recorded one."""
    local = connector.getGameDetailByGameIdQuietly
    for lookup in (local, connector.getGameSummaryViaSgpQuietly):
        if not connector.hasClientData or (connector.server or '').upper() != match.server:
            return None
        data = await lookup(match.game_id)
        if not connector.hasClientData or (connector.server or '').upper() != match.server:
            return None
        try:
            result = _result(data, match)
        except (AttributeError, TypeError, KeyError, ValueError):
            # Partial match responses are common while game history is being populated.
            result = None
        if result is not None:
            return result
        if lookup is local and data is not None:
            # A fresh 200 can have participants but no stats. Discard only that
            # object before awaiting SGP, which may time out or be cancelled.
            cache = getattr(connector, 'gameDetails', None)
            key = str(match.game_id)
            if cache is not None and cache.get(key) is data:
                del cache[key]
    return None
