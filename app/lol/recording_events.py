"""Align game ticks with recorded time. Never retain a roster or a raw live payload."""
from collections import Counter
from dataclasses import dataclass
import math

from .recording_match import Match


MAX_MS = 7 * 24 * 3600 * 1000
OBJECTIVES = {
    'DragonKill': 'dragon', 'BaronKill': 'baron', 'HeraldKill': 'herald',
    'TurretKilled': 'turret', 'InhibKilled': 'inhibitor',
}
KINDS = frozenset((*OBJECTIVES.values(), 'start', 'kill', 'death', 'assist', 'end'))
_MAX_EVENTS = 4096
_MAX_GAP = 12_000


@dataclass(frozen=True, order=True)
class Marker:
    video_ms: int
    game_ms: int
    kind: str


@dataclass(frozen=True)
class Span:
    """A continuous piece of the game clock, cut on OBS pauses and clock jumps."""
    video_ms: int
    game_ms: int
    until_ms: int

    def position(self, game_ms):
        if self.game_ms <= game_ms <= self.until_ms:
            return self.video_ms + game_ms - self.game_ms
        return None


@dataclass(frozen=True)
class Track:
    match: Match
    spans: tuple[Span, ...]
    events: tuple[Marker, ...]


def _milliseconds(value):
    if type(value) in (float, int) and 0 <= value <= MAX_MS / 1000 and math.isfinite(value):
        return round(value * 1000)
    return None


def _key(value):
    return value.strip().casefold() if isinstance(value, str) else ''


def _riot_id(player):
    # Depending on the client build a Riot ID may arrive as a pair, a single
    # string, or the compatibility value in the old summonerName field.
    direct = _key(player.get('riotId'))
    if '#' in direct:
        return direct
    game_name, tag = _key(player.get('riotIdGameName')), _key(player.get('riotIdTagLine'))
    if game_name and tag:
        return f'{game_name}#{tag}'
    legacy = _key(player.get('summonerName'))
    return legacy if '#' in legacy else ''


def _names(player):
    names = {_key(player.get(k)) for k in ('riotId', 'riotIdGameName', 'summonerName')}
    full = _riot_id(player)
    if full:
        names.update((full, full.split('#')[0]))
    return names - {''}


def _local_aliases(raw, summoner):
    """Require one active player and remove every ambiguous short name."""
    active, roster = raw.get('activePlayer'), raw.get('allPlayers')
    if not isinstance(active, dict) or not isinstance(roster, list) or not 1 <= len(roster) <= 64:
        return None
    if not all(isinstance(p, dict) for p in roster):
        return None
    expected = _key(summoner.get('gameName'))
    tag = _key(summoner.get('tagLine'))
    full = _riot_id(active)
    if expected and (expected not in _names(active) or (tag and '#' in full and full != f'{expected}#{tag}')):
        return None
    aliases = [_names(p) for p in roster]
    active_names = _names(active)
    if not active_names:
        return None
    if full and any(_riot_id(p) for p in roster):
        candidates = [i for i, p in enumerate(roster) if _riot_id(p) == full]
    else:
        candidates = [i for i, names in enumerate(aliases) if names & active_names]
    if len(candidates) != 1:
        return None
    identified = _riot_id(roster[candidates[0]])
    if expected and tag and identified and identified != f'{expected}#{tag}':
        return None
    common = Counter(name for names in aliases for name in names)
    return {name for name in aliases[candidates[0]] if common[name] == 1}


def _kind(event, aliases):
    name = event.get('EventName')
    if not isinstance(name, str):
        return None
    if name == 'ChampionKill':
        if _key(event.get('VictimName')) in aliases:
            return 'death'
        if _key(event.get('KillerName')) in aliases:
            return 'kill'
        assists = event.get('Assisters')
        if isinstance(assists, list) and any(_key(a) in aliases for a in assists):
            return 'assist'
        return None
    if name == 'GameStart':
        return 'start'
    if name == 'GameEnd':
        return 'end'
    return OBJECTIVES.get(name)


class CaptureClock:
    """One per OBS start. Times are monotonic seconds, independent of file dates."""

    def __init__(self, start):
        self.origin = start
        self.since = start
        self.paused = None
        self.match = None
        self._tracks = {}
        self._cursor = 0
        self._last = None
        self._broken = False

    def transition(self, match, now):
        if match != self.match:
            self.match = match
            self.since = now
            self._last = None
            self._cursor = 0

    def pause(self, paused, now):
        if paused and self.paused is None:
            self.paused = now
        elif not paused and self.paused is not None:
            self.origin += now - self.paused
            self.paused = None
            self.since = now
            self._last = None
        else:
            # Timing after an unmatched OBS transition cannot be reconstructed.
            self._broken = True

    def sample(self, raw, summoner, before, after):
        if (self._broken or not self.match or self.paused is not None or before < self.since
                or not 0 <= after - before <= 2 or not isinstance(raw, dict)):
            return
        game = raw.get('gameData')
        game_ms = _milliseconds(game.get('gameTime')) if isinstance(game, dict) else None
        video_ms = _milliseconds((before + after) / 2 - self.origin)
        if game_ms is None or video_ms is None or not isinstance(summoner, dict):
            return
        aliases = _local_aliases(raw, summoner)
        if aliases is None:
            return

        spans, markers = self._tracks.setdefault(self.match, ([], set()))
        if self._last is not None and game_ms < self._last[0]:
            # A clock reset can mean a new game before the LCU changed phase.
            return
        if len(spans) >= _MAX_EVENTS:
            return
        if (self._last is not None and video_ms - self._last[1] <= _MAX_GAP
                and abs(spans[-1].video_ms + game_ms - spans[-1].game_ms - video_ms) <= 750):
            prev = spans[-1]
            spans[-1] = Span(prev.video_ms, prev.game_ms, game_ms)
        else:
            # Only a short first-sample lookback is safe. Do not fill in missing polls.
            lead = min(game_ms, video_ms - round((self.since - self.origin) * 1000), _MAX_GAP)
            if spans:
                lead = min(lead, game_ms - spans[-1].until_ms - 1,
                           video_ms - spans[-1].position(spans[-1].until_ms) - 1)
            if self._last is not None:
                lead = min(lead, 0)
            if lead < 0:
                return
            spans.append(Span(video_ms - lead, game_ms - lead, game_ms))
        self._last = game_ms, video_ms
        feed = raw.get('events')
        events = feed.get('Events') if isinstance(feed, dict) else None
        if not isinstance(events, list) or len(events) > 16_384:
            return
        if len(events) < self._cursor:
            self._cursor = 0
        # Live Client returns the entire history each time. Inspect only new entries.
        for i in range(self._cursor, len(events)):
            event = events[i]
            if not isinstance(event, dict) or len(markers) >= _MAX_EVENTS:
                continue
            tick = _milliseconds(event.get('EventTime'))
            if tick is None:
                continue
            if tick > game_ms:
                self._cursor = i
                return
            kind = _kind(event, aliases)
            if kind:
                for span in reversed(spans):
                    position = span.position(tick)
                    if position is not None:
                        markers.add(Marker(position, tick, kind))
                        break
                    if span.game_ms <= tick:
                        break
        self._cursor = len(events)

    def freeze(self):
        return tuple(Track(m, tuple(spans), tuple(sorted(markers)))
                     for m, (spans, markers) in self._tracks.items() if spans)
