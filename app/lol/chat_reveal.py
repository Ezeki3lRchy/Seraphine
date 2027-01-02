"""Reveal hidden champ-select teammates — pure merge logic, stdlib only.

In ranked champ select Riot marks teammates ``nameVisibilityType == 'HIDDEN'``
in ``/lol-champ-select/v1/session`` ``myTeam`` (``summonerId`` 0, ``puuid``
usually empty). The Riot Client's own chat API still lists every member of the
team chat room with a full puuid (see ``connector.getChampSelectChatParticipants``).
This module merges that participant list back into ``myTeam``:

* visible slots are kept as they are (shallow-copied, input never mutated);
* a hidden slot whose ``puuid`` matches a participant is revealed IN PLACE
  (keeps ``cellId`` / ``assignedPosition`` / ``championId``);
* remaining participants become SYNTHESIZED slots (``cellId`` 100+, no
  champion, no position), capped by the number of unmatched hidden slots so
  the merged list can never exceed the team size (the panel drops lists > 5);
* BOT slots are never touched.

A hidden slot also carries its player's puuid in an encoded form (``obfuscatedPuuid``).
``pairHiddenSlots`` ties the slots to the participants with it, and ``revealSlots`` names
them in a session, so role, champion and player belong together without a guess.

Revealed items carry ``revealed=True`` (and ``synthesized=True`` for the
made-up ones) and ``nameVisibilityType='VISIBLE'`` so the per-summoner parsers
in tools.py stop returning ``None`` for them.
"""

from uuid import UUID

SYNTH_CELL_BASE = 100
# The number the client encoded puuids with on the Chinese servers on 2026-10-01. Only a first try:
# like every other number it has to be confirmed by the chat room, see pairHiddenSlots.
SEEN_KEY = 0x817076a9f451509b95986813ce9117e7


def isHiddenSlot(item):
    """A champ-select ``myTeam`` entry Riot refuses to name.

    ``HIDDEN`` visibility, or a zero/missing ``summonerId`` that is not a BOT.
    Items this module already revealed are never hidden again.
    """
    if not isinstance(item, dict):
        return False
    if item.get('playerType') == 'BOT':
        return False
    if item.get('revealed'):
        return False
    if item.get('nameVisibilityType') == 'HIDDEN':
        return True
    return not item.get('summonerId')


def _number(puuid):
    """The id as a number, 0 for a slot without the id or with one in another form."""
    try:
        return UUID(puuid).int
    except (TypeError, ValueError, AttributeError):
        return 0


def hiddenPlayers(myTeam, participants, currentPuuid):
    """The puuids in the chat room that no visible slot names, without the local player."""
    named = {slot.get('puuid') for slot in myTeam if isinstance(slot, dict) and not isHiddenSlot(slot)}
    return {p['puuid'] for p in participants
            if isinstance(p, dict) and p.get('puuid')} - named - {currentPuuid}


def pairHiddenSlots(myTeam, participants, currentPuuid):
    """
    ``{obfuscatedPuuid: puuid}`` of the hidden slots, empty while it cannot be told. A hidden
    slot that carries its puuid is ``{puuid: puuid}`` once that player is in the room.

    The client encodes the puuid of every slot with the same number (XOR). A number counts
    only when it turns hidden slots into people who are in the chat room. One of them proves
    ``SEEN_KEY`` and the number of a slot that shows both ids. Without these, each way to pair
    the first hidden slot with somebody in the room gives a number to try. That takes three
    people: two slots can always be swapped as well, with another number that fits both.
    """
    slots = [slot for slot in myTeam or [] if isinstance(slot, dict)]
    players = hiddenPlayers(slots, participants, currentPuuid)
    pairs = {slot['puuid']: slot['puuid'] for slot in slots if isHiddenSlot(slot) and slot.get('puuid') in players}
    hidden = {slot['obfuscatedPuuid']: code for slot in slots if isHiddenSlot(slot) and not slot.get('puuid')
              and (code := _number(slot.get('obfuscatedPuuid')))}
    room = {code for puuid in players if (code := _number(puuid))}
    if not hidden or not room:
        return pairs

    shown = {real ^ code for slot in slots if (real := _number(slot.get('puuid')))
             and (code := _number(slot.get('obfuscatedPuuid')))}
    first = next(iter(hidden.values()))
    for keys, needed in ((shown | {SEEN_KEY}, 1), ({first ^ player for player in room}, 3)):
        for key in keys:
            if sum(code ^ key in room for code in hidden.values()) >= needed:
                return pairs | {encoded: str(UUID(int=code ^ key)) for encoded, code in hidden.items()}
    return pairs


def revealSlots(myTeam, pairs, players=None):
    """
    ``myTeam`` with the hidden slots named that ``pairs`` (see ``pairHiddenSlots``) knows.

    @param players: ``{puuid: loaded player}``, gives a named slot its ``summonerId``
    """
    team = []
    for slot in myTeam or []:
        puuid = pairs.get(slot.get('puuid') or slot.get('obfuscatedPuuid')) if isHiddenSlot(slot) else None
        if puuid:
            slot = _revealSlot(slot, {'puuid': puuid})
            slot['summonerId'] = slot['summonerId'] or ((players or {}).get(puuid) or {}).get('summonerId') or 0
        team.append(slot)
    return team


def _revealSlot(slot, participant):
    item = dict(slot)
    item['puuid'] = participant['puuid']
    item['summonerId'] = slot.get('summonerId') or 0
    item['nameVisibilityType'] = 'VISIBLE'
    item['gameName'] = participant.get('game_name') or item.get('gameName') or ''
    item['tagLine'] = participant.get('game_tag') or item.get('tagLine') or ''
    item['revealed'] = True
    item['synthesized'] = False
    return item


def _synthSlot(participant, index):
    return {
        'puuid': participant['puuid'],
        'summonerId': 0,
        'championId': 0,
        'cellId': SYNTH_CELL_BASE + index,
        'selectedPosition': None,
        'assignedPosition': '',
        'nameVisibilityType': 'VISIBLE',
        'gameName': participant.get('game_name') or '',
        'tagLine': participant.get('game_tag') or '',
        'revealed': True,
        'synthesized': True,
    }


def mergeHiddenTeammates(myTeam, participants, currentPuuid):
    """Merge Riot Client chat participants into champ-select ``myTeam``.

    @param myTeam: ``session['myTeam']`` list of dicts
    @param participants: ``connector.getChampSelectChatParticipants()`` result
        (dicts with at least ``puuid``; ``game_name`` / ``game_tag`` optional)
    @param currentPuuid: the local player's puuid (never revealed as a teammate)
    @return: a NEW list; same length as ``myTeam`` plus any synthesized slots.
        With no hidden slot or no participants it is an equal copy of the input.
    """
    team = [dict(it) if isinstance(it, dict) else it for it in (myTeam or [])]

    hiddenIdx = [i for i, it in enumerate(team) if isHiddenSlot(it)]
    if not hiddenIdx or not participants:
        return team

    visiblePuuids = {
        it.get('puuid') for i, it in enumerate(team)
        if i not in hiddenIdx and isinstance(it, dict) and it.get('puuid')}

    # candidates: ordered, de-duplicated, not already visible, not myself
    pending = []
    seen = set()
    for p in participants:
        if not isinstance(p, dict):
            continue
        puuid = p.get('puuid')
        if not puuid or puuid in seen or puuid in visiblePuuids or puuid == currentPuuid:
            continue
        seen.add(puuid)
        pending.append(p)

    # pass 1: pair hidden slots with participants by puuid (keeps the slot)
    unmatched = []
    for i in hiddenIdx:
        slotPuuid = team[i].get('puuid')
        match = None
        if slotPuuid:
            match = next((p for p in pending if p['puuid'] == slotPuuid), None)
        if match is None:
            unmatched.append(i)
            continue
        pending.remove(match)
        team[i] = _revealSlot(team[i], match)

    # pass 2: synthesize slots for the rest, never more than the hidden slots left
    for index, p in enumerate(pending[:len(unmatched)]):
        team.append(_synthSlot(p, index))

    return team


def revealStats(merged):
    """``(visible, revealed, synthesized, hiddenLeft)`` counts for the log line."""
    visible = revealed = synthesized = hiddenLeft = 0
    for it in merged:
        if not isinstance(it, dict):
            continue
        if it.get('synthesized'):
            synthesized += 1
        elif it.get('revealed'):
            revealed += 1
        elif isHiddenSlot(it):
            hiddenLeft += 1
        else:
            visible += 1
    return visible, revealed, synthesized, hiddenLeft
