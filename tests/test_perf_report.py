"""tools/perf_report.py on a synthetic performance log (stdlib only; the tool is loaded by
file path, as it is run). Every number checked below is worked out by hand from FILE."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, 'tools', 'perf_report.py')


def _load():
    spec = importlib.util.spec_from_file_location('perf_report_under_test', PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pr = _load()


def req(t, cls, wait, ans, status=200, repeat=False, host='lcu', err=None, pool=0.0,
        probe=False):
    record = {'t': t, 'kind': 'req', 'cls': cls, 'host': host, 'method': 'GET', 'wait': wait,
              'pool': pool, 'ans': ans, 'status': status, 'err': err, 'repeat': repeat}
    if probe:
        record['probe'] = True
    return record


FIELDS_A = {'top': ['games'], 'game': ['json'], 'json': ['gameId'], 'participant': ['kills']}
FIELDS_B = {'top': ['games', 'nextIndex'], 'game': ['json', 'metadata'], 'json': ['gameId'],
            'participant': ['puuid']}

FILE = [
    {'t': 0.0, 'kind': 'header', 'version': '1.4.20', 'platform': 'darwin', 'frozen': True,
     'apiConcurrency': 1, 'debug': {'PerfLog': True}},
    {'t': 0.1, 'kind': 'look', 'what': 'start', 'page': 'StartInterface', 'active': True,
     'visible': True},
    req(0.5, 'game-data', 0.0, 0.2),
    {'t': 1.0, 'kind': 'connect', 'server': 'NA1', 'cn': False},
    {'t': 1.1, 'kind': 'phase', 'phase': 'None'},
    req(1.2, 'summoner', 0.0, 0.01),
    {'t': 2.0, 'kind': 'look', 'what': 'page', 'page': 'CareerInterface'},
    req(3.5, 'history-list', 0.5, 1.5),
    req(4.0, 'history-list', 0.0, 2.5, repeat=True),
    {'t': 4.5, 'kind': 'shown', 'screen': 'CareerInterface', 'milestone': 'match-list',
     'phase': 'None', 'count': 20},                                   # wait 2.5
    {'t': 5.0, 'kind': 'look', 'what': 'page', 'page': 'SearchInterface'},
    {'t': 6.0, 'kind': 'shown', 'screen': 'CareerInterface', 'milestone': 'rows-complete',
     'phase': 'None', 'count': 20},                                   # elsewhere
    {'t': 7.0, 'kind': 'ws', 'uri': '/lol-gameflow/v1/gameflow-phase', 'type': 'Update'},
    {'t': 7.0, 'kind': 'phase', 'phase': 'Lobby'},
    req(7.1, 'lobby', 0.0, 0.05, status=404),
    {'t': 7.2, 'kind': 'ws', 'uri': '/lol-gameflow/v1/gameflow-phase', 'type': 'Update'},
    {'t': 7.3, 'kind': 'ws', 'uri': '/lol-lobby/v2/lobby', 'type': 'Update'},
    {'t': 8.0, 'kind': 'look', 'what': 'deactivate', 'page': 'SearchInterface'},
    {'t': 8.5, 'kind': 'shown', 'screen': 'SearchInterface', 'milestone': 'match-detail',
     'phase': 'Lobby'},                                               # wait 3.5, unseen
    {'t': 9.0, 'kind': 'look', 'what': 'activate', 'page': 'SearchInterface'},
    {'t': 10.0, 'kind': 'look', 'what': 'click', 'page': 'SearchInterface'},
    {'t': 12.0, 'kind': 'shown', 'screen': 'SearchInterface', 'milestone': 'match-detail',
     'phase': 'Lobby'},                                               # wait 2.0
    {'t': 12.5, 'kind': 'shown', 'screen': 'SearchInterface', 'milestone': 'match-detail',
     'phase': 'Lobby'},                                               # wait 2.5
    {'t': 13.0, 'kind': 'phase', 'phase': 'ChampSelect'},
    # the game info page is painted first and switched to after
    {'t': 13.2, 'kind': 'shown', 'screen': 'GameInfoInterface', 'milestone': 'ally-columns',
     'phase': 'ChampSelect', 'count': 1},                             # elsewhere, 0.2 into phase
    {'t': 13.25, 'kind': 'look', 'what': 'page', 'page': 'GameInfoInterface'},
    {'t': 13.3, 'kind': 'phase', 'phase': 'ChampSelect'},             # the same phase again
    req(13.4, 'riot-history', 0.0, 0.4, host='match', probe=True),
    {'t': 13.6, 'kind': 'shown', 'screen': 'GameInfoInterface', 'milestone': 'ally-columns',
     'phase': 'ChampSelect', 'count': 2},                             # wait 0.35, 0.6 into phase
    {'t': 14.0, 'kind': 'probe', 'g': 1, 'status': 200, 'size': 1000, 'secs': 0.5, 'err': None,
     'fields': FIELDS_A},
    {'t': 14.1, 'kind': 'probe', 'g': 1, 'status': 200, 'size': 3000, 'secs': 1.5, 'err': None,
     'fields': FIELDS_B},
    {'t': 14.2, 'kind': 'probe-group', 'g': 1, 'n': 2, 'wall': 1.6, 'cancelled': False},
    {'t': 15.0, 'kind': 'probe', 'g': 2, 'status': None, 'size': 0, 'secs': 0.3,
     'err': 'ClientConnectorError', 'fields': None},
    {'t': 15.1, 'kind': 'probe', 'g': 2, 'status': 429, 'size': 10, 'secs': 0.4, 'err': None,
     'fields': None},
    {'t': 15.2, 'kind': 'probe-group', 'g': 2, 'n': 2, 'wall': 0.8, 'cancelled': False},
    {'t': 20.0, 'kind': 'disconnect'},
    {'t': 21.0, 'kind': 'connect', 'server': None, 'cn': False},
]
# the app ended while writing its last line
TRUNCATED = '{"t":22.0,"kind":"pha'


class ReportTest(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='seraphine-perf-report-')
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = self.write('perf-20261209-210000.jsonl', FILE, TRUNCATED)

    def write(self, name, records, tail=''):
        path = os.path.join(self.dir, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(''.join(json.dumps(r) + '\n' for r in records) + tail)
        return path

    def test_runs(self):
        (run,) = pr.analyse([self.path])['runs']
        self.assertEqual((run['version'], run['platform'], run['frozen'], run['apiConcurrency'],
                          run['debug'], run['lines'], run['skipped'], run['seconds']),
                         ('1.4.20', 'darwin', True, 1, {'PerfLog': True}, len(FILE), 1, 21.0))

    def test_requests_per_class(self):
        requests = pr.analyse([self.path])['requests']
        self.assertEqual(set(requests), {('lcu', 'game-data', False), ('lcu', 'summoner', False),
                                         ('lcu', 'history-list', False), ('lcu', 'lobby', False),
                                         ('match', 'riot-history', True)})
        history = requests[('lcu', 'history-list', False)]
        self.assertEqual((history['n'], history['first'], history['repeat'], history['err'],
                          history['non2xx']), (2, 1, 1, 0, 0))
        self.assertEqual(history['waitSpread'], {'p50': 0.0, 'p90': 0.5, 'max': 0.5})
        self.assertEqual(history['ansSpread'], {'p50': 1.5, 'p90': 2.5, 'max': 2.5})
        self.assertEqual(requests[('lcu', 'lobby', False)]['non2xx'], 1)

    def test_requests_per_phase(self):
        self.assertEqual(dict(pr.analyse([self.path])['phases']),
                         {'(none)': 1, 'None': 3, 'Lobby': 1, 'ChampSelect': 1})

    def test_websocket_counts(self):
        self.assertEqual(dict(pr.analyse([self.path])['sockets']),
                         {('/lol-gameflow/v1/gameflow-phase', 'Update'): 2,
                          ('/lol-lobby/v2/lobby', 'Update'): 1})

    def test_waits_after_a_look(self):
        result = pr.analyse([self.path])
        self.assertEqual([(e['screen'], e['milestone'], e['state'], e['look'], e['wait'],
                           e['unseen'], e['sincePhase']) for e in result['events']],
                         [('CareerInterface', 'match-list', 'looking', 2.0, 2.5, False, 3.4),
                          ('CareerInterface', 'rows-complete', 'elsewhere', None, None, False,
                           4.9),
                          ('SearchInterface', 'match-detail', 'looking', 5.0, 3.5, True, 1.5),
                          ('SearchInterface', 'match-detail', 'looking', 10.0, 2.0, False, 5.0),
                          ('SearchInterface', 'match-detail', 'looking', 10.0, 2.5, False, 5.5),
                          ('GameInfoInterface', 'ally-columns', 'elsewhere', None, None, False,
                           0.2),
                          ('GameInfoInterface', 'ally-columns', 'looking', 13.25, 0.35, False,
                           0.6)])
        detail = result['screens'][('SearchInterface', 'match-detail', 'Lobby', None)]
        self.assertEqual((detail['n'], detail['unseen'], detail['elsewhere'], detail['noLook']),
                         (3, 1, 0, 0))
        # the wait taken while the window was inactive is apart from the seen ones
        self.assertEqual(detail['waitSpread'], {'p50': 2.0, 'p90': 2.5, 'max': 2.5})
        self.assertEqual(detail['unseenSpread'], {'p50': 3.5, 'p90': 3.5, 'max': 3.5})
        rows = result['screens'][('CareerInterface', 'rows-complete', 'None', 20)]
        self.assertEqual((rows['n'], rows['waits'], rows['elsewhere']), (1, [], 1))
        first = result['screens'][('GameInfoInterface', 'ally-columns', 'ChampSelect', 1)]
        self.assertEqual((first['elsewhere'], first['phaseSpread']['max']), (1, 0.2))
        second = result['screens'][('GameInfoInterface', 'ally-columns', 'ChampSelect', 2)]
        self.assertEqual((second['waits'], second['phaseSpread']['max']), ([0.35], 0.6))

    def test_a_milestone_before_any_look_has_no_wait(self):
        path = self.write('perf-b.jsonl', [
            {'t': 0.0, 'kind': 'header'},
            {'t': 1.0, 'kind': 'shown', 'screen': 'CareerInterface', 'milestone': 'match-list',
             'phase': None, 'count': 3},
            {'t': 2.0, 'kind': 'look', 'what': 'page', 'page': 'CareerInterface'},
            # data shown at the moment of the look: a wait of 0
            {'t': 2.0, 'kind': 'shown', 'screen': 'CareerInterface', 'milestone': 'match-list',
             'phase': None, 'count': 3},
        ])
        events = pr.analyse([path])['events']
        self.assertEqual([(e['state'], e['wait'], e['sincePhase']) for e in events],
                         [('no look', None, None), ('looking', 0.0, None)])

    def test_a_page_loaded_in_place_is_measured_from_the_load(self):
        def shown(t, screen, milestone):
            return {'t': t, 'kind': 'shown', 'screen': screen, 'milestone': milestone,
                    'phase': None, 'count': 20}

        def look(t, what, page):
            return {'t': t, 'kind': 'look', 'what': what, 'page': page}

        path = self.write('perf-c.jsonl', [
            {'t': 0.0, 'kind': 'header'},
            {'t': 0.1, 'kind': 'look', 'what': 'start', 'page': 'StartInterface', 'active': True,
             'visible': True},
            look(2.0, 'page', 'CareerInterface'),
            look(2.0, 'load', 'CareerInterface'),
            shown(4.0, 'CareerInterface', 'match-list'),                   # wait 2.0
            # refreshed in place: no page switch
            look(300.0, 'load', 'CareerInterface'),
            shown(304.0, 'CareerInterface', 'match-list'),                 # wait 4.0, not 302.0
            shown(330.0, 'CareerInterface', 'avg-ranks'),                  # wait 30.0
            # a load while another page is in front changes nothing on that page
            look(350.0, 'page', 'SearchInterface'),
            look(400.0, 'load', 'CareerInterface'),
            shown(402.0, 'CareerInterface', 'match-list'),                 # elsewhere
            shown(403.0, 'SearchInterface', 'match-detail'),               # wait 53.0
            look(410.0, 'page', 'CareerInterface'),
            shown(412.0, 'CareerInterface', 'avg-ranks'),                  # wait 2.0
        ])
        result = pr.analyse([path])
        self.assertEqual([(e['milestone'], e['state'], e['look'], e['wait'])
                          for e in result['events']],
                         [('match-list', 'looking', 2.0, 2.0),
                          ('match-list', 'looking', 300.0, 4.0),
                          ('avg-ranks', 'looking', 300.0, 30.0),
                          ('match-list', 'elsewhere', None, None),
                          ('match-detail', 'looking', 350.0, 53.0),
                          ('avg-ranks', 'looking', 410.0, 2.0)])
        matchList = result['screens'][('CareerInterface', 'match-list', None, 20)]
        self.assertEqual((matchList['waitSpread'], matchList['elsewhere']),
                         ({'p50': 2.0, 'p90': 4.0, 'max': 4.0}, 1))

    def test_probe(self):
        probe = pr.analyse([self.path])['probe']
        self.assertEqual(dict(probe['status']), {200: 2, 'ClientConnectorError': 1, 429: 1})
        self.assertEqual(probe['size'], {'p50': 10, 'p90': 3000, 'max': 3000})
        self.assertEqual(probe['secs'], {'p50': 0.4, 'p90': 1.5, 'max': 1.5})
        self.assertEqual([(g['g'], g['n'], g['wall'], round(g['sum'], 6)) for g in probe['groups']],
                         [(1, 2, 1.6, 2.0), (2, 2, 0.8, 0.7)])
        self.assertEqual(probe['fields'], {'top': ['games', 'nextIndex'],
                                           'game': ['json', 'metadata'], 'json': ['gameId'],
                                           'participant': ['kills', 'puuid']})

    def test_sessions(self):
        self.assertEqual([(s['start'], s['server'], s['cn'], s['end'])
                          for s in pr.analyse([self.path])['sessions']],
                         [(1.0, 'NA1', False, 20.0), (21.0, None, False, None)])

    def test_login_milestones_are_relative_to_each_click_within_its_file(self):
        def step(t, stage):
            return {'t': t, 'kind': 'login', 'stage': stage}

        a = self.write('a.jsonl', [step(2, 'click'), step(2.75, 'starting'), step(6, 'opened'),
                                   step(8, 'click'), step(8.25, 'cancelled'), step(9, 'click')])
        b = self.write('b.jsonl', [step(.2, 'league'), step(.5, 'click'), step(.6, 'failed')])
        result = pr.analyse([a, b])
        self.assertEqual([(row['stage'], row['elapsed']) for row in result['logins']],
                         [('click', 0), ('starting', .75), ('opened', 4), ('click', 0),
                          ('cancelled', .25), ('click', 0), ('click', 0), ('failed', .1)])
        self.assertIn('== account login', pr.render(result))
        self.assertNotIn('== account login', pr.render(pr.analyse([self.path])))

    def test_several_files_add_up(self):
        second = self.write('perf-20261209-230000.jsonl', FILE)
        result = pr.analyse([self.path, second])
        self.assertEqual([r['skipped'] for r in result['runs']], [1, 0])
        self.assertEqual(result['requests'][('lcu', 'history-list', False)]['n'], 4)
        self.assertEqual(len(result['sessions']), 4)

    def test_percentile_is_nearest_rank(self):
        self.assertIsNone(pr.percentile([], 50))
        self.assertEqual(pr.percentile([3, 1, 2], 50), 2)
        self.assertEqual(pr.percentile([1, 2, 3, 4], 50), 2)
        self.assertEqual(pr.percentile(list(range(1, 11)), 90), 9)
        self.assertEqual(pr.percentile([5], 90), 5)

    def test_an_unreadable_line_before_the_last_stops_the_report(self):
        path = os.path.join(self.dir, 'bad.jsonl')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{"t":0,"kind":"header"}\nnot json\n{"t":1,"kind":"phase","phase":"Lobby"}\n')
        with self.assertRaises(pr.ReportError):
            pr.analyse([path])

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(pr.main([path]), 1)
        self.assertIn('line 2', err.getvalue())

    def test_command_line(self):
        out = subprocess.run([sys.executable, '-B', PATH, '--events', self.path],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        for title in ('== runs', '== requests', '== requests per phase', '== websocket events',
                      '== screens: wait after a look', '== screens: every milestone',
                      'unseen p50', 'since phase p50',
                      '== match server probe', '== sessions'):
            self.assertIn(title, out.stdout)
        self.assertIn('history-list', out.stdout)
        self.assertIn('riot-history [probe]', out.stdout)
        self.assertIn('fields participant (2): kills puuid', out.stdout)

        usage = subprocess.run([sys.executable, '-B', PATH], capture_output=True, text=True,
                               timeout=60)
        self.assertEqual(usage.returncode, 2)
        self.assertIn('Usage', usage.stderr)


if __name__ == '__main__':
    unittest.main()
