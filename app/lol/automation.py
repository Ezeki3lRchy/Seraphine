"""Decisions on LCU snapshots, independent of the client, clock and UI.

Ported from League Akari (MIT, Copyright (c) 2026 Hanxven)
"""

PLAY_DELAYS = {'WaitingForStats': 10, 'PreEndOfGame': 3.25, 'EndOfGame': 1.575}


def playDelay(phase, ballot):
    if ballot and ballot.get('gameId'):
        return None
    return PLAY_DELAYS.get(phase)


def shouldHonor(ballot, lastGame):
    return bool(ballot and ballot.get('gameId') and ballot['gameId'] != lastGame
                and not ballot['honoredPlayers'] and ballot['votePool']['votes'] > 0)


def honorTargets(ballot, party, sample):
    """Draw without replacement within each group, preserving ballot order."""
    members = set(party['eogPlayers'] + party['leftPlayers'] + party['readyPlayers'])
    allies = [p['puuid'] for p in ballot['eligibleAllies'] if not p['botPlayer']]
    opponents = [p['puuid'] for p in ballot['eligibleOpponents'] if not p['botPlayer']]
    chosen = []
    for group in ([p for p in allies if p in members],
                  [p for p in allies if p not in members],
                  [p for p in opponents if p not in members]):
        remaining = ballot['votePool']['votes'] - len(chosen)
        if remaining <= 0:
            break
        pool = list(dict.fromkeys(p for p in group if p and p not in chosen))
        indices = sample(range(len(pool)), min(len(pool), remaining))
        chosen.extend(pool[i] for i in sorted(indices))
    return chosen


def activityStatus(lobby, session, summoner, search, minimum, ignoreInvitees):
    if not lobby or not summoner or (session and session['gameData']['isCustomGame']):
        return 'unavailable'
    me = next((m for m in lobby['members'] if m['puuid'] == summoner['puuid']), None)
    if not me:
        return 'unavailable'
    if not me['isLeader']:
        return 'not-the-leader'
    if search:
        if any(error['penaltyTimeRemaining'] > 0 for error in search['errors']):
            return 'waiting-for-penalty-time'
        if search['isCurrentlyInQueue']:
            return 'cannot-start-activity'
    if not ignoreInvitees and any(i['state'] == 'Pending' for i in lobby['invitations']):
        return 'waiting-for-invitees'
    if len(lobby['members']) < minimum:
        return 'insufficient-members'
    return 'can-start-activity' if lobby['canStartActivity'] else 'cannot-start-activity'


def stopSearch(search, penalty, strategy, duration):
    if not search or search['searchState'] != 'Searching' or not search['isCurrentlyInQueue']:
        return False
    elapsed = search['timeInQueue'] - penalty
    return ((strategy == 'fixed-duration' and elapsed >= duration)
            or (strategy == 'estimated-duration' and elapsed >= search['estimatedQueueTime']))


def awayReply(message, summoner, chat, text):
    if (text and chat and chat.get('availability') == 'away' and summoner and summoner.get('summonerId')
            and message and message.get('type') == 'chat' and not message.get('isHistorical')
            and message.get('fromSummonerId') and str(message['fromSummonerId']) != str(summoner['summonerId'])):
        return text
    return None


def aramSide(session, selection, conversation):
    if not conversation or not session or not selection or not selection.get('benchEnabled'):
        return None
    if session['map']['gameMode'] not in ('ARAM', 'KIWI'):
        return None
    cell = selection.get('localPlayerCellId')
    if cell is None:
        return None
    for player in selection['myTeam']:
        if player['cellId'] == cell and player.get('team') in (1, 2):
            return player['team']
    return None


def sideMessage(text, visible):
    return (text, 'chat') if visible else ('[Seraphine] ' + text, 'celebration')
