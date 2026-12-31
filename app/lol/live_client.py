"""
Riot's Live Client Data API (served by the game process on https://127.0.0.1:2999 while a
game is in progress; self-signed certificate, no auth). Used for the in-game item gold
panel and overlay.

Documented at https://developer.riotgames.com/docs/lol ("Game Client API"). The docs give
the field names (allPlayers[].items[] has canUse / consumable / count / displayName /
itemID / price / slot; team "ORDER" in the sample; activePlayer.currentGold) but do not
define `price` or `count`. Assumptions made here, stated so they can be revisited:

- `price` is NOT the item's full cost. Observed in real games: it is the item's own
  combine (recipe) cost, so it equals the full cost only for basic items (Boots 300,
  Long Sword 350, Doran's Blade 450), while built items report much less (Vampiric Scepter
  550 instead of 900, Tiamat 500 instead of 1200). Each item is therefore valued at its full
  price from the game client's own item data (items.json `priceTotal`, loaded by the
  connector), passed in as a `fullPrice(itemId)` lookup; `price` is only the fallback when
  that lookup has no answer. Trinkets cost 0 in both, so they contribute nothing without a
  special case.
- `count` is the stack size of stackable consumables (potions, control wards). For
  non-consumable items it is treated as 1, so a stack counter on a non-consumable item
  (if the game ever reports one) cannot multiply its price.
- Enemy items are what the scoreboard shows (last seen); unspent gold is only known for
  the local player (activePlayer.currentGold) and is not part of the item value.

Data only: no view imports. UI updates go through signalBus.liveGameDataChanged.
"""
import asyncio
from collections import deque
import math
import re
import time
from typing import NamedTuple

import aiohttp

from app.common.logger import logger
from app.common.signals import signalBus

TAG = "LiveClient"

BASE_URL = "https://127.0.0.1:2999"
ALL_GAME_DATA = "/liveclientdata/allgamedata"

ORDER, CHAOS = "ORDER", "CHAOS"
LANES = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")

_RAW_CHAMPION_PREFIX = 'game_character_displayname_'
_SPELL_KEY = re.compile(r'^GeneratedTip_SummonerSpell_(.+)_DisplayName$')

POLL_INTERVAL = 3.0
REQUEST_TIMEOUT = 2.0

# gameData.gameMode values that are not one team against another: Arena, TFT, Swarm.
# UNVERIFIED: taken from community reports, not from Riot's docs
EXCLUDED_MODES = {"CHERRY", "TFT", "STRAWBERRY"}

# A difference counts as even below max(EVEN_GOLD, EVEN_SHARE x the larger side).
# One rule for the team headline and every lane
EVEN_GOLD = 150
EVEN_SHARE = 0.03


# ---------------- pure functions ----------------

def _num(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return 0


def _fullPrice(item, fullPrice):
    """Full price of the entry's item from `fullPrice(itemId)`, or None when unknown. Never
    raises: an exception or a non-numeric / non-positive answer counts as unknown. 0 is
    unknown too, so a positive payload price wins over it; a real 0-cost item (trinket) has
    payload price 0 as well, so the fallback values it at 0 anyway"""
    if fullPrice is None:
        return None
    try:
        value = fullPrice(item.get('itemID'))
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
            return None
        return int(value)
    except Exception:
        return None


def itemValue(item, fullPrice=None) -> int:
    """Gold value of one inventory entry: the item's full price (`fullPrice(itemId)`,
    falling back to the payload's `price`), times count for stackable consumables"""
    if not isinstance(item, dict):
        return 0
    price = _fullPrice(item, fullPrice)
    if price is None:
        price = max(_num(item.get('price')), 0)
    count = max(_num(item.get('count')), 1) if item.get('consumable') else 1
    return price * count


def playerItemValue(player, fullPrice=None) -> int:
    items = (player or {}).get('items') or []
    return sum(itemValue(item, fullPrice) for item in items)


def playerName(player) -> str:
    player = player or {}
    return (player.get('riotIdGameName') or player.get('riotId')
            or player.get('summonerName') or "")


def _riotId(player):
    name, tag = player.get('riotIdGameName'), player.get('riotIdTagLine')
    return player.get('riotId') or (f"{name}#{tag}" if name and tag else "")


def _localPlayer(data):
    """Match the full Riot ID first. A shared game name alone must never mark two players."""
    active = (data or {}).get('activePlayer') or {}
    players = [p for p in (data or {}).get('allPlayers') or []
               if isinstance(p, dict) and p.get('team') in (ORDER, CHAOS)]
    riotId = _riotId(active)
    for key in (riotId, active.get('summonerName'), active.get('riotIdGameName'), riotId.split('#')[0]):
        if not key:
            continue
        matches = [p for p in players if any(key.casefold() == name.casefold() for name in
                   (_riotId(p), p.get('summonerName'), p.get('riotIdGameName')) if name)]
        if len(matches) == 1:
            player = matches[0]
            candidate = _riotId(player)
            if '#' in riotId and '#' in candidate and candidate.casefold() != riotId.casefold():
                continue
            return player
    return None


def localTeam(data):
    """The local team, or None when spectating or identity is ambiguous."""
    return (_localPlayer(data) or {}).get('team')


def splitTeams(data):
    team = localTeam(data) or ORDER
    players = [p for p in (data or {}).get('allPlayers') or [] if isinstance(p, dict)]
    return _splitTeams(players, team)


def _splitTeams(players, team):
    return ([p for p in players if p.get('team') == team],
            [p for p in players if p.get('team') in (ORDER, CHAOS) and p.get('team') != team])


def teamTotal(players, fullPrice=None) -> int:
    return sum(playerItemValue(p, fullPrice) for p in players or [])


def _assignLanes(players):
    """Five lane slots: players with a known, unique position go to that lane, the rest
    fill the empty slots in list order"""
    slots = [None] * len(LANES)
    rest = []
    for player in players[:len(LANES) * 2]:
        position = (player.get('position') or "").upper()
        if position in LANES and slots[LANES.index(position)] is None:
            slots[LANES.index(position)] = player
        else:
            rest.append(player)
    for i in range(len(slots)):
        if slots[i] is None and rest:
            slots[i] = rest.pop(0)
    return slots


def _laneSlots(ally, enemy):
    allySlots, enemySlots = _assignLanes(list(ally or [])), _assignLanes(list(enemy or []))
    for lane, a, e in zip(LANES, allySlots, enemySlots):
        if a is None and e is None:
            continue
        known = any(((p or {}).get('position') or "").upper() == lane for p in (a, e))
        yield lane if known else "", a, e


def pairLanes(ally, enemy, fullPrice=None):
    """Pair the original players by lane, using list order for any unknown positions."""
    return [{'position': lane, 'ally': a, 'enemy': e,
             'diff': playerItemValue(a, fullPrice) - playerItemValue(e, fullPrice)}
            for lane, a, e in _laneSlots(ally, enemy)]


def isEven(diff, a, b):
    """True when a - b == diff is small next to the values compared (see EVEN_GOLD)"""
    return abs(diff) < max(EVEN_GOLD, EVEN_SHARE * max(abs(a or 0), abs(b or 0)))


def _playerSummary(player, fullPrice=None):
    if player is None:
        return None
    scores = player.get('scores') or {}
    return {
        'championName': player.get('championName') or "",
        'name': playerName(player),
        'position': (player.get('position') or "").upper(),
        'value': playerItemValue(player, fullPrice),
        'level': _num(player.get('level')),
        'isDead': bool(player.get('isDead')),
        'kills': _num(scores.get('kills')),
        'deaths': _num(scores.get('deaths')),
        'assists': _num(scores.get('assists')),
    }


def spellKey(spell):
    """Summoner spell entry of the payload -> its key from rawDisplayName
    (GeneratedTip_SummonerSpell_<key>_DisplayName, e.g. SummonerFlash,
    S12_SummonerTeleportUpgrade), or "" when absent or not of that shape"""
    raw = spell.get('rawDisplayName') if isinstance(spell, dict) else None
    match = _SPELL_KEY.match(raw) if isinstance(raw, str) else None
    return match.group(1) if match else ""


def _lane(player):
    """The player's position upper-cased, or "" when it is not one of LANES"""
    position = (player.get('position') or "").upper()
    return position if position in LANES else ""


def _rawChampionName(player):
    """The payload's rawChampionName without its game_character_displayname_ prefix (the English
    champion name, unlike the localized championName), or "" when missing or not of that form"""
    raw = player.get('rawChampionName')
    if isinstance(raw, str) and raw.startswith(_RAW_CHAMPION_PREFIX):
        return raw[len(_RAW_CHAMPION_PREFIX):]
    return ""


def _rosterEntry(player, index, positionCounts):
    """One enemy for the cooldown ledger. Only values that change rarely (items, spells,
    level, position): nothing per-poll (gold, scores, respawn) and no player names, so the
    summary's display key stays stable between polls"""
    position = _lane(player)
    spells = player.get('summonerSpells')
    spells = spells if isinstance(spells, dict) else {}
    items = [i for i in player.get('items') or [] if isinstance(i, dict)]
    items.sort(key=lambda i: _num(i.get('slot')))
    return {
        'key': position if position and positionCounts[position] == 1 else f'#{index}',
        'championName': player.get('championName') or "",
        'rawChampionName': _rawChampionName(player),
        'position': position,
        'level': _num(player.get('level')),
        'items': [_num(i.get('itemID')) for i in items],
        'spells': [spellKey(spells.get('summonerSpellOne')),
                   spellKey(spells.get('summonerSpellTwo'))],
        'runeTrees': _runeTrees(player),
    }


def _runeTrees(player):
    """[primary, secondary] rune tree ids of a player (all the payload gives for other players
    besides the keystone), 0 for one that is missing"""
    runes = player.get('runes')
    runes = runes if isinstance(runes, dict) else {}
    trees = []
    for name in ('primaryRuneTree', 'secondaryRuneTree'):
        tree = runes.get(name)
        treeId = tree.get('id') if isinstance(tree, dict) else None
        trees.append(treeId if isinstance(treeId, int) and not isinstance(treeId, bool) else 0)
    return trees


def _enemyRoster(team, enemy):
    if team is None:
        return []
    counts = {}
    for player in enemy:
        position = _lane(player)
        counts[position] = counts.get(position, 0) + 1
    return [_rosterEntry(p, i, counts) for i, p in enumerate(enemy)]


def summarizeGameData(data, fullPrice=None):
    """
    allgamedata payload -> the plain dict the panel and overlay draw, or None when the
    payload has no players. All values are from the local player's team perspective.
    `fullPrice(itemId) -> int | None` gives each item's full price (see itemValue)
    """
    if not isinstance(data, dict):
        return None
    players = [p for p in data.get('allPlayers') or [] if isinstance(p, dict)]
    if not players:
        return None

    local = _localPlayer(data)
    team = local['team'] if local is not None else None
    ally, enemy = _splitTeams(players, team or ORDER)
    gameData = data.get('gameData') or {}
    gameMode = str(gameData.get('gameMode') or "").upper()
    if gameMode in EXCLUDED_MODES:
        return None
    # only two teams of players make sense here
    if not ally or not enemy or len(ally) + len(enemy) != len(players):
        return None

    # Price each inventory once so every view uses the same values for this poll.
    def rows(side, isAlly):
        return [dict(_playerSummary(p, fullPrice), isLocal=p is local, isAlly=isAlly) for p in side]

    allyRows, enemyRows = rows(ally, True), rows(enemy, False)
    rankings = allyRows + enemyRows
    # Ties stay put even when the API returns players in a different order.
    rankings.sort(key=lambda p: (-p['value'], p['championName'], p['name'], not p['isAlly']))
    allies = [p for p in rankings if p['isAlly']]
    enemies = [p for p in rankings if not p['isAlly']]
    allyTotal = sum(p['value'] for p in allies)
    enemyTotal = sum(p['value'] for p in enemies)
    active = data.get('activePlayer') or {}
    gold = active.get('currentGold')

    # Preserve the lane fields for existing consumers without changing rank order.
    lanes = []
    for lane, a, e in _laneSlots(allyRows, enemyRows):
        av, ev = (a or {}).get('value', 0), (e or {}).get('value', 0)
        lanes.append({'position': lane, 'diff': av - ev, 'even': isEven(av - ev, av, ev),
                      'ally': a, 'enemy': e})

    gameTime = float(gameData.get('gameTime') or 0)
    if not math.isfinite(gameTime):
        return None

    return {
        'team': team or ORDER,
        'localKnown': team is not None,
        'gameMode': gameMode,
        'mapNumber': _num(gameData.get('mapNumber')),
        'enemyRoster': _enemyRoster(team, enemy),
        'gameTime': max(gameTime, 0.0),
        'allyTotal': allyTotal,
        'enemyTotal': enemyTotal,
        'diff': allyTotal - enemyTotal,
        'even': isEven(allyTotal - enemyTotal, allyTotal, enemyTotal),
        # lane rows only mean something when the game reported every position
        'hasLanes': bool(lanes) and all(lane['position'] for lane in lanes),
        'lanes': lanes,
        'rankings': rankings,
        'allyPlayers': allies,
        'enemyPlayers': enemies,
        'currentGold': float(gold) if isinstance(gold, (int, float)) else None,
    }


def resolveChampionId(championName, champs):
    """championName from the live API -> championId via the connector's {id: name} map"""
    if not championName or not champs:
        return None
    low = championName.lower()
    for championId, name in champs.items():
        if isinstance(name, str) and name.lower() == low:
            return championId
    return None


class GoldCandle(NamedTuple):
    start: int
    open: int
    high: int
    low: int
    close: int


class GoldHistory:
    """Observed team item-value differences, grouped by game time, never wall time."""

    INTERVAL = 30

    def __init__(self):
        self.candles = deque(maxlen=240)  # up to two hours of samples
        self.lastTime = 0
        self.perspective = None

    def sample(self, summary):
        now, value = summary['gameTime'], summary['diff']
        perspective = (summary['team'], summary['gameMode'], summary['mapNumber'])
        if now < self.lastTime or perspective != self.perspective:
            self.candles.clear()
        self.lastTime, self.perspective = now, perspective
        start = int(now) // self.INTERVAL * self.INTERVAL
        if self.candles and self.candles[-1].start == start:
            c = self.candles[-1]
            self.candles[-1] = GoldCandle(start, c.open, max(value, c.high), min(value, c.low), value)
        else:
            # First sample of a new interval. Do not backfill missing intervals.
            self.candles.append(GoldCandle(start, value, value, value, value))
        return tuple(self.candles)


# ---------------- network ----------------

class LiveClient:
    """GET the live game data; any failure (game not running, loading screen, timeout,
    bad JSON) returns None quietly"""

    def __init__(self, baseUrl=BASE_URL, timeout=REQUEST_TIMEOUT):
        self.baseUrl = baseUrl
        self.timeout = timeout
        self.session = None

    async def allGameData(self):
        try:
            if self.session is None or self.session.closed:
                self.session = aiohttp.ClientSession(
                    base_url=self.baseUrl,
                    timeout=aiohttp.ClientTimeout(total=self.timeout),
                    connector=aiohttp.TCPConnector(limit=1))
            async with self.session.get(ALL_GAME_DATA, ssl=False, proxy=None) as res:
                if res.status != 200:
                    return None
                return await res.json(content_type=None)
        except asyncio.CancelledError:
            raise
        except Exception:
            # not logged: refused on every poll until the game's live API is up (loading screen)
            return None

    async def close(self):
        # detach first: a fetch running meanwhile opens a fresh session instead of
        # reusing the one being closed
        session, self.session = self.session, None
        if session is not None:
            try:
                await session.close()
            except Exception as e:
                logger.warning(f"live client session close failed: {type(e).__name__}", TAG)


def _activePlayer(data, summary):
    """A player can be in a match without a second team to compare."""
    if summary is not None:
        return summary.get('localKnown') is True
    game = data.get('gameData') if isinstance(data, dict) else None
    if not isinstance(game, dict) or str(game.get('gameMode', '')).upper() in EXCLUDED_MODES:
        return False
    clock = game.get('gameTime')
    return (type(clock) in (int, float) and math.isfinite(clock) and clock >= 0
            and localTeam(data) is not None)


def _displayKey(summary):
    """the summary as the panel and overlay show it: game time as whole seconds (m:ss)
    and unspent gold as whole gold, so a poll that changes neither fraction is skipped"""
    if summary is None:
        return None
    key = dict(summary, gameTime=int(summary['gameTime']))
    if key.get('currentGold') is not None:
        key['currentGold'] = int(round(key['currentGold']))
    return key


class LiveClientPoller:
    """
    Polls the live game data every `interval` seconds while started. One poll at a time
    (the next sleep starts only after the previous fetch returned), a failing fetch or
    callback never ends the loop, and nothing raises into the Qt loop. Each changed
    summary (or None when the data goes away) is passed to `onData`, by default
    signalBus.liveGameDataChanged.emit. `fullPrice(itemId) -> int | None` (settable later
    as the attribute) gives full item prices to summarizeGameData; None uses payload prices
    """

    def __init__(self, fetch=None, onData=None, interval=POLL_INTERVAL, fullPrice=None, onPlayer=None):
        self.client = LiveClient()
        self.fetch = fetch or self.client.allGameData
        self.onData = onData or signalBus.liveGameDataChanged.emit
        self.onPlayer = onPlayer
        self.interval = interval
        self.fullPrice = fullPrice
        self.onSample = None  # optional recording clock, independent of display deduplication
        self.task = None
        self.last = None
        self.history = GoldHistory()

    @property
    def running(self):
        return self.task is not None and not self.task.done()

    def start(self):
        if self.running:
            return
        self.last = None
        self.history = GoldHistory()
        self.task = asyncio.ensure_future(self.__loop())

    def stop(self):
        """Cancel polling and clear whatever is displayed"""
        task, self.task = self.task, None
        if task is not None and not task.done():
            task.cancel()
        if self.client.session is not None:
            try:
                asyncio.ensure_future(self.client.close())
            except RuntimeError:  # no event loop (shutdown)
                pass
        self.history = GoldHistory()
        self.__publish(None)

    async def aclose(self):
        """stop() for the app's async shutdown: also waits for the session to close"""
        task, self.task = self.task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except BaseException:
                pass
        await self.client.close()
        self.history = GoldHistory()
        self.__publish(None)

    async def __loop(self):
        try:
            while True:
                active = False
                # Python 3.12 on Windows can give consecutive requests and
                # foreground changes the same coarse monotonic clock tick.
                # Keep the recording clock separate and unchanged.
                playerStart = time.perf_counter()
                before = time.monotonic()
                try:
                    data = await self.fetch()
                    if self.onSample is not None and data:
                        try:
                            self.onSample(data, before, time.monotonic())
                        except Exception as exc:
                            logger.warning(f"recording sample: {type(exc).__name__}", TAG)
                    summary = summarizeGameData(data, self.fullPrice)
                    if self.onPlayer is not None:
                        active = _activePlayer(data, summary)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.warning(f"live client poll failed: {type(e).__name__}, "
                                   f"status={getattr(e, 'status', None)}", TAG)
                    summary = None
                self.__publish(summary, active, playerStart)
                await asyncio.sleep(self.interval)
        except asyncio.CancelledError:
            pass

    def __publish(self, summary, active=False, started=0.0):
        # A stationary clock or a missing scoreboard must not suppress the
        # local-player signal. A failed poll, stop or close revokes it.
        if self.onPlayer is not None:
            try:
                self.onPlayer(active, started)
            except Exception as e:
                logger.error(f"live player update failed: {type(e).__name__}", TAG)
        key = _displayKey(summary)
        if key == self.last:
            return
        self.last = key
        try:
            # Keep history separate from the display key and previous snapshots.
            if summary is not None and 'diff' in summary:
                summary = dict(summary, candles=self.history.sample(summary))
            self.onData(summary)
        except Exception as e:
            logger.error(f"live client update failed: {type(e).__name__}", TAG)


liveClientPoller = LiveClientPoller(onPlayer=signalBus.livePlayerSampled.emit)
