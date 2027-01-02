"""Linked historical jungle views, independent of the client and the UI.

Game numbers follow the original newest-first sample list. Filters never renumber them.
A position is a snapshot. Neither a takedown nor a team objective locates the jungler.
"""
from collections import Counter
from dataclasses import dataclass
from statistics import median

from .jungle import ANALYSIS_MINUTES, detectStartCamp

PERIODS = ((0, 4), (4, 8), (8, ANALYSIS_MINUTES))
ZONES = ('top', 'mid', 'bot', 'base', 'missing')
OBJECTIVES = {'dragon': 'firstDragonTime', 'grub': 'firstVoidgrubTime',
              'herald': 'firstHeraldTime', 'baron': 'firstBaronTime'}
RESOURCE_MINUTES = 30


def phaseOf(seconds):
    return 0 if seconds <= 240 else 1 if seconds <= 480 else 2


# Approximate pit centers for location labels and objective symbols, never player positions.
PITS = {'dragon': (9825, 4425), 'upper': (4995, 10485)}


def landmark(event):
    """Prefer a recognizable part of the map to a broad sector when the point is close."""
    if event.xy is None or event.area in ('base', 'missing'):
        return None
    x, y = event.xy
    for name, (px, py) in PITS.items():
        if (px - x)**2 + (py - y)**2 <= 600**2:
            return name
    if abs(x+y-15000) <= 1100:
        if y-x > 2400 and x > 2050 and y < 13000:
            return 'topRiver'
        if x-y > 2400 and y > 2050 and x < 13000:
            return 'botRiver'
    if event.area == 'top' and (x <= 1950 or y >= 13050):
        return 'topLane'
    if event.area == 'bot' and (y <= 1950 or x >= 13050):
        return 'botLane'
    if abs(y-x) < 750 and 3400 < x < 11600:
        return 'midLane'
    return None


def _camp(start, blue):
    if not start:
        return 'unknown'
    own = (start['side'] == 'blue') == blue
    return start['camp'] if own else 'invade:' + start['camp']


@dataclass(frozen=True)
class Event:
    seconds: float
    kind: str
    xy: tuple | None = None
    area: str | None = None


class RouteGame:
    def __init__(self, number, row):
        self.number = number
        self.gameId = row.get('gameId')
        self.date = row.get('shortTime') or ''
        self.champion = row['championId']
        sample = row['sample']
        self.blue = sample['isBlue']
        data = sample['jungle']
        self.camp = _camp(data['startCamp'], self.blue)
        self.positions = {p['minute']: Event(60 * p['minute'], 'position', (p['x'], p['y']), p['lane'])
                          for p in data['minutePositions']}
        self.fights = [Event(t['seconds'], 'assist' if t['assist'] else 'kill',
                             None if t['x'] is None else (t['x'], t['y']), t['lane'])
                       for t in data['takedowns']]
        objectives = sample['objectives']
        self.firstDragon = objectives['gotFirstDragon']
        self.resources = sorted((Event(seconds, kind) for kind, key in OBJECTIVES.items()
                                 if (seconds := objectives[key]) is not None and seconds <= RESOURCE_MINUTES * 60),
                                key=lambda e: e.seconds)

    def zone(self, minute):
        return self.positions[minute].area if minute in self.positions else 'missing'

    def campNear(self, event):
        """Name nearby camps only at sampled positions, never at a takedown site."""
        if event.kind != 'position' or not event.xy:
            return None
        hit = detectStartCamp(*event.xy)
        return _camp({'camp': hit[0], 'side': hit[1]}, self.blue) if hit else None

    def foughtIn(self, minute):
        """Count a game once, even if there were several takedowns in the same area."""
        zone = self.zone(minute)
        return any(e.area == zone and phaseOf(e.seconds) == phaseOf(60 * minute) for e in self.fights)

    def path(self, start, end):
        return [self.positions[m].xy if self.zone(m) not in ('missing', 'base') else None
                for m in range(start, end + 1)]

    def log(self, phase):
        start, end = PERIODS[phase]
        entries = [self.positions.get(m, Event(m * 60, 'position', area='missing'))
                   for m in range(start + 1, end + 1)]
        entries.extend(e for e in self.fights + self.resources
                       if phaseOf(e.seconds) == phase and e.seconds <= ANALYSIS_MINUTES * 60)
        return sorted(entries, key=lambda e: e.seconds)

    def milestones(self):
        return sorted(self.fights[:1] + self.resources, key=lambda e: e.seconds)

    def firstObjective(self):
        return self.resources[0].kind if self.resources else None


def objectiveMedian(games, kind):
    values = [e.seconds for game in games for e in game.resources if e.kind == kind]
    return (int(median(values) + .5), len(values)) if values else (None, 0)


def firstDragonRecord(games):
    known = [g.firstDragon for g in games if g.firstDragon is not None]
    return sum(known), len(known)


class RouteHistory:
    """One player's loaded games. Side → champion → opening → position → single game.

    ``blue`` is today's side. It gives way when every game on ``champion`` was on the other one.
    ``missing`` is that champion when no game was on it.
    """

    def __init__(self, samples, champion=0, blue=None):
        self.history = [RouteGame(i, row) for i, row in enumerate(samples, 1)]
        if not self.history:
            raise ValueError('A route history needs at least one timeline')
        self.minute = 3
        self._preferredChampion = champion or None
        self.current = self.history[0]
        onChampion = [g for g in self.history if g.champion == champion]
        self.missing = None if onChampion else self._preferredChampion
        preferred = onChampion or self.history
        if not any(g.blue == blue for g in preferred):
            blue = Counter(g.blue for g in preferred).most_common(1)[0][0]
        self.pickSide(blue)

    def hasSide(self, blue):
        return any(g.blue == blue for g in self.history)

    def pickSide(self, blue):
        if not self.hasSide(blue):
            return
        self.blue = blue
        self.sideGames = [g for g in self.history if g.blue == blue]
        self.champions = Counter(g.champion for g in self.sideGames)
        self._applyChampion(self._preferredChampion if self._preferredChampion in self.champions else None)

    def pickChampion(self, champion):
        if champion is not None and champion not in self.champions:
            return
        self._preferredChampion = champion
        self._applyChampion(champion)

    def _applyChampion(self, champion):
        self.champion = champion
        self.pool = [g for g in self.sideGames if champion is None or champion == g.champion]
        self.camps = dict(Counter(g.camp for g in self.pool).most_common())
        # When no opening dominates, show all instead of presenting an arbitrary winner.
        counts = list(self.camps.values())
        top = next(iter(self.camps))
        self.pickCamp(top if len(counts) == 1 or (counts[0] > counts[1] and top != 'unknown') else None)

    def pickCamp(self, camp):
        if camp is not None and camp not in self.camps:
            return
        self.camp = camp
        self.fromCamp = [g for g in self.pool if camp is None or g.camp == camp]
        self.pickArea(None)

    def pickMinute(self, minute):
        if 2 <= minute <= ANALYSIS_MINUTES:
            self.minute = minute
            self.pickArea(None)

    def at(self, area):
        return [g for g in self.fromCamp if g.zone(self.minute) == area]

    def pickArea(self, area):
        subset = self.at(area) if area else self.fromCamp
        if not subset:
            return
        self.area = area
        self.games = subset
        if self.current not in subset:
            self.current = subset[0]

    def pickGame(self, number):
        self.current = next((g for g in self.games if g.number == number), self.current)
