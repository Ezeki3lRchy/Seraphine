"""
Opt-in performance log for a measuring session: what the client requests wait for and how
long they take, whether Riot's match server answers for other players outside China, and how
long the user waits after looking at a screen.

Switch: cfg.perfLog ("Debug": {"PerfLog": true} in config.json under config_dir(), no settings
card), read once by start() when the main window is built; a change needs a restart.
Off: no file, no directory, every function here returns at once, semaphore() is a plain
asyncio.Semaphore and traceConfigs() is None.

On: <config_dir()>/perf/perf-YYYYmmdd-HHMMSS.jsonl, its own file (never the app log), one JSON
object per line, flushed after every line. Each line has "t" (seconds since the file was
opened, time.monotonic) and "kind"; durations are measured with time.perf_counter:
  header      version, platform, frozen, apiConcurrency, debug (every "Debug" config switch)
  req         one HTTP request on a connector session (traceConfigs): cls (endpoint class,
              CLASSES), host (lcu / match / sgp / rc), method, wait (seconds this task waited
              for the connector's request semaphore just before the request, 0 if it did not
              wait for it), pool (seconds waiting for a free connection under the session's
              own connection limit), ans (seconds from the start of the request to the
              response headers, minus pool: connecting is included, the body download is
              not), status (int or null), err (exception type name or null), repeat (this
              class and path were requested before in this run), probe (only on the probe's
              own requests)
  ws          a websocket event the connector dispatched: uri (the subscription's), type
  phase       a gameflow phase
  login       one fixed step of a My accounts login, without any account or client data
  connect     the connector started: server, cn; disconnect: it closed after a connect
  look        the user looks at a screen or stops: what (start, page, activate, deactivate,
              app-active, app-inactive, show, hide, click, load: the page starts loading a
              player, also in place), page (class name of the page), and on "start" active
              / visible
  shown       data appears on a screen: screen (page class name), milestone, phase, count;
              written when the widgets receive the data (the paint follows in the same turn
              of the event loop)
  probe       one answer of Riot's match server for another ally (probeAllies), written as
              it arrives: g (group), status, size, secs (including the body), err, fields
              (key names only)
  probe-group g, n (answers received, also when cancelled), wall (seconds from the start of
              the group's requests to the last answer, or to the cancel; null when nothing
              was asked), cancelled
Never written: request paths, query strings, puuids, summoner ids, game ids, Riot IDs or
names. "repeat" comes from hashes of class + path kept in memory only.
A write failure ends the log for the rest of the run after one line in the app log.
"""
import asyncio
import contextvars
import json
import os
import re
import sys
import threading
import time
from collections import namedtuple

import aiohttp
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication

from app.common import platform
from app.common.config import cfg, VERSION
from app.common.logger import logger
from app.common.qfluentwidgets import ConfigItem

TAG = "PerfLog"

# (host, pattern matched at the start of the URL path, class); the first match wins, else
# "other". The match server and Tencent's gateway serve the same paths, hence the host
CLASSES = (
    ('lcu', r'/lol-match-history/v1/products/lol/[^/]+/matches', 'history-list'),
    ('lcu', r'/lol-match-history/v1/games/', 'full-game'),
    ('lcu', r'/lol-match-history/v1/game-timelines/', 'timeline'),
    ('lcu', r'/lol-ranked/', 'rank'),
    ('lcu', r'/lol-summoner/', 'summoner'),
    ('lcu', r'/lol-champion-mastery/', 'mastery'),
    # the start-up tables (items, spells, perks, champions, skins, augments, queues)
    ('lcu', r'/lol-game-data/assets/v1/[^/]+\.json$', 'game-data'),
    ('lcu', r'/lol-game-queues/', 'game-data'),
    ('lcu', r'/lol-game-data/assets/', 'icon'),
    ('lcu', r'/lol-champ-select/', 'champ-select'),
    ('lcu', r'/lol-gameflow/', 'gameflow'),
    ('lcu', r'/lol-honor(-v2)?/', 'honor'),
    ('lcu', r'/lol-pre-end-of-game/', 'pre-end-of-game'),
    ('lcu', r'/lol-matchmaking/v1/search', 'matchmaking'),
    ('lcu', r'/lol-matchmaking/', 'ready-check'),
    ('lcu', r'/lol-lobby/', 'lobby'),
    ('lcu', r'/lol-chat/', 'chat'),
    ('lcu', r'/lol-game-settings/|/lol-settings/', 'game-settings'),
    ('lcu', r'/entitlements/', 'entitlements'),
    ('lcu', r'/lol-platform-config/', 'platform-config'),
    ('rc', r'/chat/v5/participants', 'chat-participants'),
    ('match', r'/match-history-query/v1/products/lol/player/[^/]+/SUMMARY', 'riot-history'),
    ('match', r'/match-history-query/v1/products/lol/[^/]+/(SUMMARY|DETAILS)', 'riot-game'),
    ('sgp', r'/match-history-query/v1/products/lol/player/[^/]+/SUMMARY', 'sgp-history'),
    ('sgp', r'/match-history-query/v1/products/lol/[^/]+/(SUMMARY|DETAILS)', 'sgp-game'),
    ('sgp', r'/gsm/v1/ledge/spectator/', 'sgp-spectator'),
    ('sgp', r'/leagues-ledge/', 'sgp-rank'),
    ('sgp', r'/summoner-ledge/', 'sgp-summoner'),
)
_CLASSES = tuple((host, re.compile(pattern), cls) for host, pattern, cls in CLASSES)

# a phase, server or method written as it is; anything else becomes "other"
_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,31}')
_METHOD = re.compile(r'[A-Z]{1,10}')
_EVENT_TYPES = ('Create', 'Update', 'Delete')
# a key that looks like a field name; ids and free text used as keys are left out
_FIELD = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}')

# in these phases nothing is probed and a running probe is cancelled
_GAME_PHASES = ('GameStart', 'InProgress', 'Reconnect')
# games asked per ally, and allies per group
PROBE_GAMES = 11
PROBE_ALLIES = 4
# answers after which the probe stops for the rest of the run
PROBE_STOP_STATUSES = (403, 429)

ProbeAnswer = namedtuple('ProbeAnswer', 'status size seconds fields err')

# (id of the task that waited, seconds) of the last semaphore acquire, until the task's
# next request takes it or the hold ends
_queueWait = contextvars.ContextVar('seraphinePerfQueueWait', default=None)
# set inside the probe's tasks: their requests carry "probe": true
_probing = contextvars.ContextVar('seraphinePerfProbing', default=False)


class _Run:
    """One run's open file and what the hooks remember during the run"""

    def __init__(self, file, path):
        self.file = file
        self.path = path
        self.t0 = time.monotonic()
        self.lock = threading.Lock()
        self.seen = set()  # hash((host, cls, path)) of the requests made so far
        self.phase = None
        self.connected = False
        self.watcher = None
        self.probeStopped = False
        self.probedThisChampSelect = False
        self.probeGroup = 0
        self.probeTasks = set()


_run = None


def enabled():
    return _run is not None


def start(window=None, directory=None):
    """
    Reads cfg.perfLog (once per run: the main window calls this while it is built). When it
    is on, opens this run's file under `directory` (default <config_dir()>/perf), writes the
    header and, given the main window, records where the user looks. Returns the file's path,
    None when the log is off or the file cannot be opened (one line in the app log)
    """
    global _run
    if _run is not None or not cfg.get(cfg.perfLog):
        return None

    directory = directory or os.path.join(platform.config_dir(), 'perf')
    try:
        os.makedirs(directory, exist_ok=True)
        file, path = _openNew(directory)
    except OSError as e:
        logger.error(f"perf log not started ({type(e).__name__})", TAG)
        return None

    _run = _Run(file, path)
    _write('header', {
        'version': VERSION,
        'platform': sys.platform,
        'frozen': bool(getattr(sys, 'frozen', False)),
        'apiConcurrency': cfg.get(cfg.apiConcurrencyNumber),
        'debug': debugSwitches(),
    })
    if window is not None and _run is not None:
        _run.watcher = _WindowWatcher(window, _run)
        look('start', _pageName(window), active=window.isActiveWindow(),
             visible=window.isVisible())
    return path


def close():
    """Ends the run: the file is closed and every hook is off again (the app keeps the log
    open until it exits; tests end each run)"""
    global _run
    run, _run = _run, None
    if run is None:
        return
    for task in list(run.probeTasks):
        task.cancel()
    if run.watcher is not None:
        run.watcher.detach()
    with run.lock:
        run.file.close()


def _openNew(directory):
    stamp = time.strftime('%Y%m%d-%H%M%S')
    for i in range(100):
        name = f"perf-{stamp}.jsonl" if i == 0 else f"perf-{stamp}-{i}.jsonl"
        path = os.path.join(directory, name)
        try:
            return open(path, 'x', encoding='utf-8'), path
        except FileExistsError:
            continue
    raise FileExistsError(path)


def debugSwitches():
    """{name: value} of every config item in the "Debug" group"""
    switches = {}
    for name in dir(type(cfg)):
        item = getattr(type(cfg), name)
        if isinstance(item, ConfigItem) and item.group == 'Debug':
            switches[item.name] = item.serialize()
    return switches


def _write(kind, fields):
    run = _run
    if run is None:
        return
    record = {'t': round(time.monotonic() - run.t0, 4), 'kind': kind}
    record.update(fields)
    line = json.dumps(record, separators=(',', ':')) + '\n'
    with run.lock:
        if _run is not run:
            return
        try:
            run.file.write(line)
            run.file.flush()
        except (OSError, ValueError) as e:
            _fail(run, e)


def _fail(run, error):
    """A write failed: the log is off for the rest of the run (called under run.lock)"""
    global _run
    _run = None
    logger.error(f"perf log stopped after a write failure ({type(error).__name__})", TAG)
    for task in list(run.probeTasks):
        task.cancel()
    try:
        run.file.close()
    except OSError:
        pass  # the file is given up either way


def _name(value):
    return value if isinstance(value, str) and _NAME.fullmatch(value) else 'other'


def _seconds(value):
    return round(value, 4)


# ---- requests -------------------------------------------------------------------------------

def classify(host, path):
    """The endpoint class of a request path on a connector session (CLASSES), else "other" """
    for h, pattern, cls in _CLASSES:
        if h == host and pattern.match(path):
            return cls
    return 'other'


def _taskId():
    return id(asyncio.current_task())


class TimedSemaphore(asyncio.Semaphore):
    """asyncio.Semaphore that keeps how long the current task waited in acquire(), for that
    task's next request (read by the request trace) until the hold ends"""

    async def acquire(self):
        begin = time.perf_counter()
        await super().acquire()
        _queueWait.set((_taskId(), time.perf_counter() - begin))
        return True

    def release(self):
        _queueWait.set(None)
        super().release()


def semaphore(value):
    """The connector's request semaphore: timed while the log is on"""
    return TimedSemaphore(value) if _run is not None else asyncio.Semaphore(value)


def _takeQueueWait():
    held = _queueWait.get()
    if held is None:
        return 0.0
    _queueWait.set(None)
    return held[1] if held[0] == _taskId() else 0.0


def traceConfigs(host):
    """trace_configs for a connector session (host: lcu / match / sgp / rc): a "req" line
    per request while the log is on, None while it is off"""
    if _run is None:
        return None

    async def onStart(session, ctx, params):
        _requestStart(ctx, host, params)

    async def onQueued(session, ctx, params):
        ctx.perfQueued = time.perf_counter()

    async def onDequeued(session, ctx, params):
        queued = getattr(ctx, 'perfQueued', None)
        if queued is not None:
            ctx.perfPool = getattr(ctx, 'perfPool', 0.0) + time.perf_counter() - queued

    async def onEnd(session, ctx, params):
        _requestDone(ctx, params.response.status, None)

    async def onException(session, ctx, params):
        _requestDone(ctx, None, type(params.exception).__name__)

    config = aiohttp.TraceConfig()
    config.on_request_start.append(onStart)
    config.on_connection_queued_start.append(onQueued)
    config.on_connection_queued_end.append(onDequeued)
    config.on_request_end.append(onEnd)
    config.on_request_exception.append(onException)
    return [config]


def _requestStart(ctx, host, params):
    run = _run
    if run is None:
        return
    path = params.url.path
    cls = classify(host, path)
    key = hash((host, cls, path))
    with run.lock:
        repeat = key in run.seen
        run.seen.add(key)
    fields = {'cls': cls, 'host': host,
              'method': params.method if _METHOD.fullmatch(params.method or '') else 'OTHER',
              'wait': _seconds(_takeQueueWait())}
    if _probing.get():
        fields['probe'] = True
    ctx.perfFields = fields
    ctx.perfRepeat = repeat
    ctx.perfBegin = time.perf_counter()


def _requestDone(ctx, status, err):
    fields = getattr(ctx, 'perfFields', None)
    if fields is None or _run is None:
        return
    pool = getattr(ctx, 'perfPool', 0.0)
    answer = time.perf_counter() - ctx.perfBegin - pool
    record = dict(fields)
    record.update({'pool': _seconds(pool), 'ans': _seconds(max(0.0, answer)),
                   'status': int(status) if status is not None else None, 'err': err,
                   'repeat': ctx.perfRepeat})
    _write('req', record)


# ---- client events --------------------------------------------------------------------------

def accountStep(stage):
    """Record only a fixed step label, never an account, response or error text."""
    if _run is not None and stage in ('click', 'closing', 'starting', 'filling', 'signing', 'check',
                                      'manual', 'identifying', 'league', 'opened', 'failed', 'cancelled'):
        _write('login', {'stage': stage})


def ws(uri, eventType):
    """A websocket event the connector dispatched (its subscription's uri; nothing of the
    payload but the event type)"""
    if _run is None:
        return
    _write('ws', {'uri': uri, 'type': eventType if eventType in _EVENT_TYPES else 'other'})


def phase(status):
    """A gameflow phase. Entering champ select allows one probe; a game cancels a running one"""
    run = _run
    if run is None:
        return
    name = _name(status)
    if name == 'ChampSelect' and run.phase != 'ChampSelect':
        run.probedThisChampSelect = False
    if name in _GAME_PHASES:
        for task in list(run.probeTasks):
            task.cancel()
    run.phase = name
    _write('phase', {'phase': name})


def connected(server, cn):
    """The connector started (server may be None on macOS)"""
    run = _run
    if run is None:
        return
    run.connected = True
    _write('connect', {'server': None if server is None else _name(server), 'cn': bool(cn)})


def disconnected():
    """The connector closed; written only after a connect"""
    run = _run
    if run is None or not run.connected:
        return
    run.connected = False
    _write('disconnect', {})


# ---- screens --------------------------------------------------------------------------------

def look(what, page, active=None, visible=None):
    """The user looks at a screen (page: its class name) or stops looking"""
    if _run is None:
        return
    fields = {'what': what, 'page': page}
    if active is not None:
        fields['active'] = bool(active)
    if visible is not None:
        fields['visible'] = bool(visible)
    _write('look', fields)


def shown(screen, milestone, count=None):
    """Data appears on a screen (screen: the page's class name, as in "look")"""
    run = _run
    if run is None:
        return
    fields = {'screen': screen, 'milestone': milestone, 'phase': run.phase}
    if count is not None:
        fields['count'] = int(count)
    _write('shown', fields)


def _pageName(window):
    return type(window.stackedWidget.currentWidget()).__name__


_WINDOW_LOOKS = {
    QEvent.Type.WindowActivate: 'activate',
    QEvent.Type.WindowDeactivate: 'deactivate',
    QEvent.Type.Show: 'show',
    QEvent.Type.Hide: 'hide',
}


class _WindowWatcher(QObject):
    """Writes a "look" line when the main window's page changes, the window is activated,
    deactivated, shown or hidden, and when the application becomes active or inactive"""

    def __init__(self, window, run):
        super().__init__(window)
        self.window = window
        self.run = run
        window.installEventFilter(self)
        window.stackedWidget.currentChanged.connect(self.onPage)
        app = QGuiApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self.onAppState)

    def detach(self):
        self.window.removeEventFilter(self)

    def eventFilter(self, obj, e):
        what = _WINDOW_LOOKS.get(e.type())
        if what is not None and obj is self.window and _run is self.run:
            look(what, _pageName(self.window))
        return False

    def onPage(self, index):
        if _run is self.run:
            look('page', _pageName(self.window))

    def onAppState(self, state):
        if _run is self.run:
            active = state == Qt.ApplicationState.ApplicationActive
            look('app-active' if active else 'app-inactive', _pageName(self.window))


# ---- match server probe ---------------------------------------------------------------------

def fieldNames(data):
    """Sorted key names (never values) of a match server history page: the top level,
    games[0], games[0]['json'] and its participants[0]; a missing level is an empty list"""
    def keys(obj):
        if not isinstance(obj, dict):
            return []
        return sorted(k for k in obj if isinstance(k, str) and _FIELD.fullmatch(k))

    def first(items):
        return items[0] if isinstance(items, list) and items else None

    game = first(data.get('games')) if isinstance(data, dict) else None
    info = game.get('json') if isinstance(game, dict) else None
    participant = first(info.get('participants')) if isinstance(info, dict) else None
    return {'top': keys(data), 'game': keys(game), 'json': keys(info),
            'participant': keys(participant)}


def probeAllies(connector, info, me):
    """
    After the allies are shown in champ select, once per champ select, outside China and only
    while the log is on: in a task of its own, looks up the match server and the token once
    (connector.probeReady), then asks Riot's match server for up to PROBE_ALLIES other allies'
    latest PROBE_GAMES games at the same time (connector.probeMatchHistoryViaSgp, one task
    per ally) and writes each answer as it arrives, then the group's wall time. A 403 or 429
    stops the probe for the rest of the run as soon as it arrives; a game phase cancels a
    running one, whose group line counts the answers received before it
    """
    run = _run
    if (run is None or run.probeStopped or run.probedThisChampSelect
            or run.phase != 'ChampSelect' or connector.inTencent):
        return

    mine = me.get('puuid') if isinstance(me, dict) else None
    puuids = []
    for summoner in (info or {}).get('summoners') or []:
        puuid = summoner.get('puuid') if isinstance(summoner, dict) else None
        if puuid and puuid != mine and puuid not in puuids:
            puuids.append(puuid)
    if not puuids:
        return

    run.probedThisChampSelect = True
    run.probeGroup += 1
    task = asyncio.ensure_future(_probe(run, connector, puuids[:PROBE_ALLIES], run.probeGroup))
    run.probeTasks.add(task)
    task.add_done_callback(run.probeTasks.discard)


async def _probe(run, connector, puuids, group):
    _probing.set(True)
    begin = None
    tasks = []  # one per ally, in the order asked
    taken = set()
    answers = []

    def take(task):
        # one ally's answer as it arrives: its line, and the stop rule at once
        taken.add(task)
        if task.cancelled():
            return
        answer = task.result()
        if answer is None:
            return
        answers.append(answer)
        if answer.status in PROBE_STOP_STATUSES:
            run.probeStopped = True
        if _run is run:
            _write('probe', {'g': group, 'status': answer.status, 'size': answer.size,
                             'secs': _seconds(answer.seconds), 'err': answer.err,
                             'fields': answer.fields})

    try:
        # the match server and the token first, so the group's clock covers the server only
        if await connector.probeReady():
            begin = time.perf_counter()
            tasks = [asyncio.ensure_future(connector.probeMatchHistoryViaSgp(puuid, PROBE_GAMES))
                     for puuid in puuids]
            pending = set(tasks)
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in tasks:
                    if task in done:
                        take(task)
    except asyncio.CancelledError:
        # answers that arrived while the group was being cancelled count as well
        for task in tasks:
            if task.done() and task not in taken:
                take(task)
        if _run is run:
            wall = None if begin is None else _seconds(time.perf_counter() - begin)
            _write('probe-group', {'g': group, 'n': len(answers), 'wall': wall, 'cancelled': True})
        raise
    finally:
        for task in tasks:
            task.cancel()
    wall = None if begin is None else _seconds(time.perf_counter() - begin)
    if _run is run:
        _write('probe-group', {'g': group, 'n': len(answers), 'wall': wall, 'cancelled': False})
