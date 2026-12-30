"""Prefer a champion on the shared ARAM bench after a stable waiting period."""
import asyncio
from dataclasses import dataclass
import time

from ..common.config import cfg
from ..common.logger import logger
from .exceptions import RetryMaximumAttempts


# Riot's public queue catalog: ARAM, ARAM Clash, and ARAM: Mayhem.
_ARAM_QUEUES = frozenset((450, 720, 2400))
_PENDING = frozenset(('RECEIVED', 'SENT', 'PENDING', 'REQUESTED', 'IN_PROGRESS', 'INPROGRESS'))
_REQUEST_MARGIN_SECONDS = 0.5


def _positive(value):
    return type(value) is int and value > 0


def championPreferences(value):
    if not isinstance(value, list):
        return ()
    return tuple(dict.fromkeys(champion for champion in value if _positive(champion)))[:6]


def _settings():
    if cfg.get(cfg.enableAramBenchSwap) is not True:
        return None
    order = championPreferences(cfg.get(cfg.aramBenchChampions))
    delay = cfg.get(cfg.aramBenchSwapDelay)
    if order and type(delay) is int and 1 <= delay <= 10:
        return order, delay


@dataclass(frozen=True)
class _Bench:
    identity: int | str
    queue: int | None
    cell: int
    current: int
    eligible: frozenset[int]
    deadline: float


def _items(snapshot, key):
    value = snapshot.get(key)
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _bench(snapshot):
    if not isinstance(snapshot, dict) or snapshot.get('benchEnabled') is not True:
        return None
    if snapshot.get('isCustomGame') or snapshot.get('isSpectating'):
        return None

    game_id = snapshot.get('gameId')
    identity = game_id if _positive(game_id) else snapshot.get('id')
    queue = snapshot.get('queueId')
    # If the session omits its queue, verify it through gameflow using the game ID.
    if queue is None:
        if not _positive(game_id):
            return None
    elif type(queue) is not int or queue not in _ARAM_QUEUES:
        return None
    if not (_positive(identity) or type(identity) is str and identity.strip()):
        return None

    cell = snapshot.get('localPlayerCellId')
    if type(cell) is not int or cell < 0:
        return None
    allies = _items(snapshot, 'myTeam')
    me = [player for player in allies if player.get('cellId') == cell]
    if len(me) != 1 or not _positive(current := me[0].get('championId')):
        return None

    # In newer ARAM modes a user may choose their initial champion from a private
    # pool. Start from the locked champion and only consider the final shared bench.
    timer = snapshot.get('timer')
    if not isinstance(timer, dict) or timer.get('phase') != 'FINALIZATION':
        return None
    remaining = timer.get('adjustedTimeLeftInPhase')
    if not _positive(remaining):
        return _Bench(identity, queue, cell, current, frozenset(), 0)
    timestamp = timer.get('internalNowInEpochMs')
    if _positive(timestamp):
        remaining -= max(0, time.time() * 1000 - timestamp)
    deadline = time.monotonic() + remaining / 1000
    involved = any(str(item.get('state')) in _PENDING
                   for field in ('trades', 'pickOrderSwaps', 'positionSwaps')
                   for item in _items(snapshot, field))
    chosen = me[0].get('championPickIntent')
    if involved or (_positive(chosen) and chosen != current):
        return _Bench(identity, queue, cell, current, frozenset(), deadline)

    occupied = {value for player in allies + _items(snapshot, 'theirTeam')
                for key in ('championId', 'championPickIntent')
                if _positive(value := player.get(key))}
    eligible = frozenset(champion for entry in _items(snapshot, 'benchChampions')
                         if _positive(champion := entry.get('championId'))
                         and champion not in occupied and entry.get('isPickable') is not False
                         and entry.get('disabled') is not True)
    return _Bench(identity, queue, cell, current, eligible, deadline)


class AramBenchSwap:
    def __init__(self):
        self.identity = None
        self.current = None
        self.expected = None
        self.manual = False
        self.posting = False
        self.attempted = set()
        self.plan = None
        self.task = None
        self.latest = None
        self.client = None

    def stop(self):
        if self.task is not None:
            self.task.cancel()
            self.task = None
        self.plan = self.latest = None

    def update(self, snapshot, client):
        settings = _settings()
        state = _bench(snapshot) if settings or self.identity is not None else None
        if state is not None:
            if state.identity != self.identity:
                self.stop()
                self.__init__()
                self.identity = state.identity
            self._observeChampion(state.current)
        self.latest = state
        self.client = client
        if not self.posting:
            self._schedule(settings)

    def _observeChampion(self, current):
        if self.current is not None and self.current != current:
            if current != self.expected:
                self.manual = True
            self.expected = None
        self.current = current

    def _candidates(self, state, settings):
        order, _ = settings
        better = order[:order.index(state.current)] if state.current in order else order
        return tuple(champion for champion in better if champion in state.eligible
                     and (state.current, champion) not in self.attempted)

    def _schedule(self, settings):
        if self.manual or self.expected is not None or self.latest is None or not settings:
            self.stop()
            return
        state = self.latest
        targets = self._candidates(state, settings)
        plan = (state.identity, state.queue, state.cell, state.current, targets, settings)
        if self.plan == plan and self.task is not None:
            # Ordinary refreshes must neither restart the wait nor require time
            # for another full countdown when the existing one is near expiry.
            return
        if not targets or state.deadline - time.monotonic() <= settings[1] + _REQUEST_MARGIN_SECONDS:
            self.stop()
            return
        if self.task is not None:
            self.task.cancel()
        self.plan = plan
        self.task = asyncio.create_task(self._swap(plan, self.client))

    async def _swap(self, plan, client):
        identity, queue, cell, current, targets, settings = plan

        def currentPlan():
            return (self.plan == plan and self.task is asyncio.current_task() and not self.manual
                    and _settings() == settings)

        submitted = False
        try:
            await asyncio.sleep(settings[1])
            if not currentPlan():
                return
            if queue is None:
                flow = await client.getGameflowSessionQuietly()
                if not currentPlan() or not isinstance(flow, dict) or flow.get('phase') != 'ChampSelect':
                    return
                game = flow.get('gameData') or {}
                checked_queue = (game.get('queue') or {}).get('id')
                if (game.get('gameId') != identity or game.get('isCustomGame')
                        or type(checked_queue) is not int or checked_queue not in _ARAM_QUEUES):
                    return
            else:
                checked_queue = queue

            pickable = await client.getBenchPickableChampions()
            if not currentPlan() or not isinstance(pickable, list):
                return
            available = {champion for champion in pickable if _positive(champion)}
            if not available.intersection(targets):
                return

            # Fetch the session last. The client has no compare-and-swap API for this write.
            latest = _bench(await client.getChampSelectSession())
            if (not currentPlan() or latest is None or latest.identity != identity
                    or latest.queue not in (None, checked_queue) or latest.cell != cell):
                return
            self._observeChampion(latest.current)
            if self.manual or latest.current != current or latest.deadline - time.monotonic() <= _REQUEST_MARGIN_SECONDS:
                return
            if self._candidates(latest, settings) != targets:
                return
            target = next(champion for champion in targets if champion in available)
            self.expected = target
            self.attempted.add((current, target))
            self.posting = submitted = True
            accepted = await client.benchSwap(target)
            if not accepted and self.expected == target and self.task is asyncio.current_task():
                self.expected = None
        except (Exception, RetryMaximumAttempts) as exc:
            # A transport error after POST can mean a successful swap. Await a champion
            # update before trying another one, and never repeat this request.
            logger.warning(f"ARAM bench swap: {type(exc).__name__}", "Automation")
        finally:
            if self.task is asyncio.current_task():
                self.task = self.plan = None
                self.posting = False
                if submitted and self.expected is None and self.current != current:
                    self._schedule(_settings())
