"""Which teammate jungles while ranked champion select hides who is who. Pure logic, stdlib only.

The client's session names every slot's role, champion and spells but not its player. The chat room
names the players, and ``chat_reveal.pairHiddenSlots`` ties them to their slots. When it cannot,
``likelyJunglers`` weighs every way to seat these players in the hidden slots by what each of them
played recently and by the key they keep Flash on.
"""
from collections import Counter
from dataclasses import dataclass
from itertools import permutations

from .chat_reveal import isHiddenSlot
from .jungle import PVE_QUEUES, SMITE_SPELL_ID, SUMMONERS_RIFT_MAP_ID

FLASH_SPELL_ID = 4
POSITIONS = ('TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'UTILITY')
# In these queues the client numbers each team's players Top, Jungle, Mid, Bot, Support.
DRAFT_QUEUES = (400, 420, 440)
LIKELY = .6
# A possible jungler has at least this many times the chance of an even split between the players.
POSSIBLE = 1.2
# Weight of a role or a champion that the recent games do not show.
UNSEEN_GAMES = 1
UNSEEN_CHAMPION = .1
# Weight of the Flash key that the recent games do not show. Players practically never change it.
UNSEEN_FLASH_KEY = .05


@dataclass(frozen=True)
class JungleGuess:
    championId: int     # of the slot, 0 before a pick
    chance: float       # 1 when the client itself ties the player to the slot

    @property
    def certain(self):
        return self.chance == 1

    @property
    def likely(self):
        return self.chance >= LIKELY


def slotChampion(slot):
    return slot.get('championId') or slot.get('championPickIntent') or 0


def slotPosition(slot):
    position = (slot.get('assignedPosition') or '').upper()
    if position in POSITIONS:
        return position
    return 'JUNGLE' if SMITE_SPELL_ID in (slot.get('spell1Id'), slot.get('spell2Id')) else None


def isJungleSlotHidden(team):
    return any(isHiddenSlot(slot) and not slot.get('puuid') and slotPosition(slot) == 'JUNGLE' for slot in team)


def playedPosition(game):
    """The role of one parsed history row, None when it is only known that it was not jungle."""
    if SMITE_SPELL_ID in game['spellIds']:
        return 'JUNGLE'
    position = game['junglePosition']
    if position is None and game['queueId'] in DRAFT_QUEUES:
        seat, team = game['participantId'], game['teamId']
        if type(seat) is int and 1 <= seat <= 10 and team == (100 if seat <= 5 else 200):
            position = POSITIONS[(seat - 1) % 5]
            if position == 'JUNGLE':
                return None
    return position if position in POSITIONS else None


def flashKey(spellIds):
    """0 when Flash is the first summoner spell (D), 1 for the second (F), None without Flash."""
    return list(spellIds).index(FLASH_SPELL_ID) if FLASH_SPELL_ID in spellIds else None


class _Habits:
    def __init__(self, info):
        games = [game for game in info.get('gamesInfo') or []
                 if game and game['mapId'] == SUMMONERS_RIFT_MAP_ID
                 and game['queueId'] not in PVE_QUEUES and not game['remake']]
        self.games = len(games)
        self.positions = Counter(playedPosition(game) for game in games)
        self.champions = Counter(game['championId'] for game in games)
        self.flashKeys = Counter(key for game in games if (key := flashKey(game['spellIds'])) is not None)
        self.mastery = {championId: entry['points'] for championId, entry in (info.get('mastery') or {}).items()}
        self.masteryTotal = sum(self.mastery.values())

    def weight(self, slot):
        result = 1.
        position = slotPosition(slot)
        if position is not None:
            count = self.positions[position]
            if position != 'JUNGLE':
                count += self.positions[None] / 4
            result *= (count + UNSEEN_GAMES) / (self.games + 5 * UNSEEN_GAMES)
        championId = slotChampion(slot)
        if championId:
            shares = []
            if self.games:
                shares.append(self.champions[championId] / self.games)
            if self.masteryTotal:
                shares.append(self.mastery.get(championId, 0) / self.masteryTotal)
            result *= UNSEEN_CHAMPION + (sum(shares) / len(shares) if shares else 0)
        key = flashKey((slot.get('spell1Id'), slot.get('spell2Id')))
        if key is not None:
            result *= (self.flashKeys[key] + UNSEEN_FLASH_KEY) / (self.flashKeys.total() + 2 * UNSEEN_FLASH_KEY)
        return result


def likelyJunglers(team, players):
    """
    ``{puuid: JungleGuess}`` of the players who may hold a hidden jungle slot.

    @param team: the session's ``myTeam``
    @param players: the loaded players (``puuid``, ``gamesInfo``, ``mastery``) of this team. Players
        the session names are left out here
    """
    slots = [slot for slot in team if isHiddenSlot(slot)]
    named = {slot.get('puuid') for slot in team if slot.get('puuid')}
    tied = {slot['puuid']: slot for slot in slots if slot.get('puuid')}
    guesses = {player['puuid']: JungleGuess(slotChampion(tied[player['puuid']]), 1)
               for player in players
               if player['puuid'] in tied and slotPosition(tied[player['puuid']]) == 'JUNGLE'}

    slots = [slot for slot in slots if not slot.get('puuid')]
    players = [player for player in players if player['puuid'] not in named]
    jungle = [index for index, slot in enumerate(slots) if slotPosition(slot) == 'JUNGLE']
    if len(jungle) != 1 or not players or len(players) > len(slots):
        return guesses

    habits = [_Habits(player) for player in players]
    weights = [[habit.weight(slot) for slot in slots] for habit in habits]
    total, chances = 0., [0.] * len(players)
    for seats in permutations(range(len(slots)), len(players)):
        weight = 1.
        for index, seat in enumerate(seats):
            weight *= weights[index][seat]
        total += weight
        if jungle[0] in seats:
            chances[seats.index(jungle[0])] += weight
    # While teammates are still loading, a weak guess would only name whoever came first.
    enough = min(LIKELY, POSSIBLE / len(slots)) if len(players) == len(slots) else LIKELY
    for player, chance in zip(players, chances, strict=True):
        if chance / total >= enough:
            guesses[player['puuid']] = JungleGuess(slotChampion(slots[jungle[0]]), min(chance / total, .99))
    return guesses
