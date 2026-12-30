"""Summarise the performance log files that app/common/perf_log.py writes. Stdlib only.

Usage: python tools/perf_report.py [--events] <perf-*.jsonl> [...]

Reads every file (only a file's last line may be incomplete, as when the app ended while
writing it; that line is skipped and counted; any other unreadable line stops the report
with exit 1) and prints, over all files given:
  runs        each file's header, length and line count
  requests    per host and endpoint class: count, first / repeat, errors, answers outside
              2xx, the largest pool wait, wait and ans p50 / p90 / max in seconds; the
              probe's own requests on rows of their own
  phases      requests made in each gameflow phase (the latest phase line before them)
  websocket   events per uri and type
  screens     per milestone (screen, milestone, phase, count): how many; for the ones the
              user was looking at that screen, wait = max(0, shown - look) p50 / p90 / max,
              where look is the latest look at that screen with no switch away from it
              since (a "load" look, a page loading a player in place, counts only while its
              page is in front); "elsewhere" (another screen was in front) and "no look" (no
              look line yet) are counted without a wait; the waits taken while the window was
              inactive or hidden ("unseen") have their own p50 / p90 / max, apart from the
              seen ones. Beside it, for every milestone, the seconds since the current
              gameflow phase began (the app paints the game info page before it switches to
              it, so there the phase is the better start).
              --events lists every milestone
  probe       answers by status, size and secs p50 / p90, each group's wall time beside
              the sum of its single times, the union of the field names per level
  sessions    connect / disconnect pairs
  login       My accounts stages, in seconds since the corresponding click
Percentiles are nearest-rank over the measured values; nothing is divided by an assumed
value.
"""
import json
import math
import os
import sys
from collections import Counter, OrderedDict

# looks after which the user is looking at their page; "load" only while its page is in front
LOOKING = ('start', 'page', 'show', 'activate', 'app-active', 'click', 'load')


class ReportError(Exception):
    pass


def load(path):
    """(records, skipped): the file's JSON objects in order; skipped = 1 when its last line
    is incomplete. Any other unreadable line raises ReportError"""
    with open(path, encoding='utf-8') as f:
        lines = f.read().split('\n')
    if lines and lines[-1] == '':
        lines.pop()
    records, skipped = [], 0
    for number, line in enumerate(lines, 1):
        try:
            record = json.loads(line)
        except ValueError:
            if number == len(lines):
                skipped = 1
                continue
            raise ReportError(f"{path}: line {number} is not JSON")
        if not isinstance(record, dict) or 'kind' not in record or 't' not in record:
            raise ReportError(f"{path}: line {number} is not a perf log record")
        records.append(record)
    return records, skipped


def percentile(values, p):
    """Nearest-rank percentile, None for no values"""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def spread(values):
    return {'p50': percentile(values, 50), 'p90': percentile(values, 90),
            'max': max(values) if values else None}


def analyse(paths):
    """Everything the report prints, as data"""
    runs = []
    requests = OrderedDict()   # (host, cls, probe) -> lists
    phases = Counter()
    sockets = Counter()
    screens = OrderedDict()    # (screen, milestone, phase, count) -> dict
    events = []
    probeStatus = Counter()
    probeSizes, probeSecs = [], []
    groups = []
    fields = {}
    sessions = []
    logins = []

    for path in paths:
        records, skipped = load(path)
        header = next((r for r in records if r['kind'] == 'header'), {})
        runs.append({'file': os.path.basename(path), 'lines': len(records), 'skipped': skipped,
                     'seconds': records[-1]['t'] if records else 0,
                     'version': header.get('version'), 'platform': header.get('platform'),
                     'frozen': header.get('frozen'),
                     'apiConcurrency': header.get('apiConcurrency'),
                     'debug': header.get('debug')})

        phase = phaseSince = None
        page = None
        lookAt = {}          # page -> t of the latest look at it, while it stays in front
        active = visible = None
        probeSums = OrderedDict()  # group -> sum of its answers' secs
        connect = None
        loginAt = None

        for r in records:
            kind = r['kind']
            if kind == 'phase':
                if r['phase'] != phase:
                    phaseSince = r['t']
                phase = r['phase']
            elif kind == 'req':
                key = (r['host'], r['cls'], bool(r.get('probe')))
                row = requests.setdefault(key, {'n': 0, 'repeat': 0, 'err': 0, 'non2xx': 0,
                                                'wait': [], 'ans': [], 'pool': []})
                row['n'] += 1
                row['repeat'] += bool(r['repeat'])
                row['err'] += r['err'] is not None
                status = r['status']
                row['non2xx'] += status is not None and not 200 <= status < 300
                row['wait'].append(r['wait'])
                row['ans'].append(r['ans'])
                row['pool'].append(r.get('pool', 0))
                phases[phase or '(none)'] += 1
            elif kind == 'ws':
                sockets[(r['uri'], r['type'])] += 1
            elif kind == 'look':
                what = r['what']
                if what == 'start':
                    active, visible = r.get('active'), r.get('visible')
                elif what in ('activate', 'deactivate'):
                    active = what == 'activate'
                elif what in ('show', 'hide'):
                    visible = what == 'show'
                if what == 'load':
                    if r['page'] == page:
                        lookAt[page] = r['t']
                elif what in LOOKING:
                    if r['page'] != page:
                        lookAt = {}
                    page = r['page']
                    lookAt[page] = r['t']
            elif kind == 'shown':
                screen = r['screen']
                event = {'file': os.path.basename(path), 't': r['t'], 'screen': screen,
                         'milestone': r['milestone'], 'phase': r.get('phase'),
                         'count': r.get('count'), 'look': None, 'wait': None, 'state': None,
                         'unseen': False,
                         'sincePhase': None if phaseSince is None
                         else round(r['t'] - phaseSince, 4)}
                if screen in lookAt and page == screen:
                    event['look'] = lookAt[screen]
                    event['wait'] = round(max(0.0, r['t'] - lookAt[screen]), 4)
                    event['state'] = 'looking'
                    event['unseen'] = active is False or visible is False
                elif page is not None and page != screen:
                    event['state'] = 'elsewhere'
                else:
                    event['state'] = 'no look'
                events.append(event)
                key = (screen, r['milestone'], r.get('phase'), r.get('count'))
                row = screens.setdefault(key, {'n': 0, 'waits': [], 'unseenWaits': [],
                                               'elsewhere': 0, 'noLook': 0, 'sincePhase': []})
                row['n'] += 1
                if event['sincePhase'] is not None:
                    row['sincePhase'].append(event['sincePhase'])
                if event['state'] == 'looking':
                    row['unseenWaits' if event['unseen'] else 'waits'].append(event['wait'])
                elif event['state'] == 'elsewhere':
                    row['elsewhere'] += 1
                else:
                    row['noLook'] += 1
            elif kind == 'probe':
                probeStatus[r['status'] if r['err'] is None else r['err']] += 1
                probeSizes.append(r['size'])
                probeSecs.append(r['secs'])
                probeSums[r['g']] = probeSums.get(r['g'], 0.0) + r['secs']
                for level, names in (r.get('fields') or {}).items():
                    fields.setdefault(level, set()).update(names)
            elif kind == 'probe-group':
                groups.append({'file': os.path.basename(path), 'g': r['g'], 'n': r['n'],
                               'wall': r['wall'], 'sum': probeSums.get(r['g'], 0.0),
                               'cancelled': bool(r.get('cancelled'))})
            elif kind == 'login':
                if r['stage'] == 'click':
                    loginAt = r['t']
                if loginAt is not None:
                    logins.append({'file': os.path.basename(path), 't': r['t'], 'stage': r['stage'],
                                   'elapsed': round(r['t'] - loginAt, 4)})
                    if r['stage'] in ('opened', 'failed', 'cancelled'):
                        loginAt = None
            elif kind == 'connect':
                if connect is not None:
                    sessions.append(dict(connect, end=None))
                connect = {'file': os.path.basename(path), 'start': r['t'],
                           'server': r.get('server'), 'cn': r.get('cn')}
            elif kind == 'disconnect':
                if connect is not None:
                    sessions.append(dict(connect, end=r['t']))
                    connect = None
        if connect is not None:
            sessions.append(dict(connect, end=None))

    for row in requests.values():
        row['first'] = row['n'] - row['repeat']
        row['waitSpread'] = spread(row['wait'])
        row['ansSpread'] = spread(row['ans'])
        row['poolMax'] = max(row['pool']) if row['pool'] else None
    for row in screens.values():
        row['unseen'] = len(row['unseenWaits'])
        row['waitSpread'] = spread(row['waits'])
        row['unseenSpread'] = spread(row['unseenWaits'])
        row['phaseSpread'] = spread(row['sincePhase'])

    return {'runs': runs, 'requests': requests, 'phases': phases, 'sockets': sockets,
            'screens': screens, 'events': events,
            'probe': {'status': probeStatus, 'size': spread(probeSizes),
                      'secs': spread(probeSecs), 'groups': groups,
                      'fields': {level: sorted(names) for level, names in fields.items()}},
            'sessions': sessions, 'logins': logins}


def _num(value, digits=3):
    if value is None:
        return '-'
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _table(headers, rows):
    rows = [[_num(c) for c in row] for row in rows]
    widths = [max(len(str(h)), *(len(r[i]) for r in rows)) if rows else len(str(h))
              for i, h in enumerate(headers)]
    lines = ['  '.join(str(h).ljust(w) for h, w in zip(headers, widths))]
    lines += ['  '.join(c.ljust(w) for c, w in zip(row, widths)) for row in rows]
    return '\n'.join(line.rstrip() for line in lines)


def render(result, listEvents=False):
    out = []

    out.append('== runs')
    out.append(_table(['file', 'version', 'platform', 'frozen', 'concurrency', 'debug',
                       'seconds', 'lines', 'incomplete'],
                      [[r['file'], r['version'], r['platform'], r['frozen'],
                        r['apiConcurrency'], json.dumps(r['debug']), r['seconds'], r['lines'],
                        r['skipped']] for r in result['runs']]))

    out.append('\n== requests (seconds)')
    rows = []
    for (host, cls, probe), r in sorted(result['requests'].items()):
        w, a = r['waitSpread'], r['ansSpread']
        rows.append([host, cls + (' [probe]' if probe else ''), r['n'], r['first'],
                     r['repeat'], r['err'], r['non2xx'], r['poolMax'],
                     w['p50'], w['p90'], w['max'], a['p50'], a['p90'], a['max']])
    out.append(_table(['host', 'class', 'n', 'first', 'repeat', 'err', 'non-2xx', 'pool max',
                       'wait p50', 'wait p90', 'wait max', 'ans p50', 'ans p90', 'ans max'],
                      rows))

    out.append('\n== requests per phase')
    out.append(_table(['phase', 'requests'], sorted(result['phases'].items())))

    out.append('\n== websocket events')
    out.append(_table(['uri', 'type', 'events'],
                      [[uri, kind, n] for (uri, kind), n in sorted(result['sockets'].items())]))

    out.append('\n== screens: wait after a look (seconds)')
    rows = []
    def order(item):
        screen, milestone, phase, count = item[0]
        return screen, milestone, str(phase), -1 if count is None else count

    for (screen, milestone, phase, count), r in sorted(result['screens'].items(), key=order):
        s, u, f = r['waitSpread'], r['unseenSpread'], r['phaseSpread']
        rows.append([screen, milestone, phase, count, r['n'], len(r['waits']), r['unseen'],
                     r['elsewhere'], r['noLook'], s['p50'], s['p90'], s['max'],
                     u['p50'], u['p90'], u['max'], f['p50'], f['p90'], f['max']])
    out.append(_table(['screen', 'milestone', 'phase', 'count', 'n', 'seen', 'unseen',
                       'elsewhere', 'no look', 'wait p50', 'wait p90', 'wait max',
                       'unseen p50', 'unseen p90', 'unseen max',
                       'since phase p50', 'since phase p90', 'since phase max'], rows))

    if listEvents:
        out.append('\n== screens: every milestone')
        out.append(_table(['file', 't', 'screen', 'milestone', 'phase', 'count', 'state',
                           'look', 'wait', 'unseen', 'since phase'],
                          [[e['file'], e['t'], e['screen'], e['milestone'], e['phase'],
                            e['count'], e['state'], e['look'], e['wait'], e['unseen'],
                            e['sincePhase']]
                           for e in result['events']]))

    probe = result['probe']
    out.append('\n== match server probe')
    out.append(_table(['status / error', 'answers'],
                      sorted(([str(k), n] for k, n in probe['status'].items()))))
    out.append(_table(['', 'p50', 'p90', 'max'],
                      [['size (bytes)', probe['size']['p50'], probe['size']['p90'],
                        probe['size']['max']],
                       ['secs', probe['secs']['p50'], probe['secs']['p90'],
                        probe['secs']['max']]]))
    out.append(_table(['file', 'group', 'answers', 'wall', 'sum of singles', 'cancelled'],
                      [[g['file'], g['g'], g['n'], g['wall'], g['sum'], g['cancelled']]
                       for g in probe['groups']]))
    for level in ('top', 'game', 'json', 'participant'):
        names = probe['fields'].get(level)
        if names is not None:
            out.append(f"fields {level} ({len(names)}): {' '.join(names)}")

    if result['logins']:
        out.append('\n== account login (seconds after click, opened = League process detected)')
        out.append(_table(['file', 't', 'stage', 'elapsed'],
                          [[s['file'], s['t'], s['stage'], s['elapsed']] for s in result['logins']]))

    out.append('\n== sessions')
    out.append(_table(['file', 'connect', 'server', 'cn', 'disconnect', 'seconds'],
                      [[s['file'], s['start'], s['server'], s['cn'], s['end'],
                        None if s['end'] is None else s['end'] - s['start']]
                       for s in result['sessions']]))
    return '\n'.join(out) + '\n'


def main(argv):
    args = list(argv)
    listEvents = '--events' in args
    paths = [a for a in args if a != '--events']
    if not paths:
        sys.stderr.write(__doc__)
        return 2
    try:
        result = analyse(paths)
    except (OSError, ReportError) as e:
        sys.stderr.write(f"perf_report: {e}\n")
        return 1
    sys.stdout.write(render(result, listEvents))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
