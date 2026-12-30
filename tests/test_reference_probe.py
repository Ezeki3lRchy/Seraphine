"""Exercise reference checks and their local reports from disposable sources."""
from contextlib import redirect_stdout
from http.client import IncompleteRead
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock
from urllib.error import HTTPError, URLError

from tools import reference_probe as probe


AKARI_HOME = 'https://github.com/LeagueAkari/LeagueAkari'
AKARI_API = probe.GITHUB + probe.AKARI
OUTPLAYED_HOME = 'https://www.overwolf.com/app/overwolf-outplayed'
DRAGON_HOME = 'https://www.communitydragon.org/docs/assets'
FIRST_SHA, SECOND_SHA, THIRD_SHA = 'a' * 40, 'b' * 40, 'c' * 40
CRASH_COMMIT = 'feat(diagnostics): capture local crash dumps'
HTML_NOTES = '''
<html><body>
<nav><h1>Current: Version 190</h1></nav>
<script>document.write("<h1>Version 123</h1>")</script>
<h1>Current: Version <strong>180</strong></h1>
<p>Version 180 is now live.</p>
<ul><li>New &amp; improved highlight browsing.</li></ul>
<h1>Previous</h1>
<h2>Version 178.5</h2>
<ul><li>Fixes delayed notification text.</li></ul>
</body></html>
'''


def table(*rows):
    body = '\n'.join(f'| [{name}]({url}) | {note} |' for name, url, note in rows)
    return f'# Repo\n\n{probe.START}\n\n| Project | Notes |\n| --- | --- |\n{body}\n\n{probe.END}\n'


def commit(sha, message=CRASH_COMMIT):
    return {'sha': sha, 'commit': {'message': message}}


class Feed:
    """Exact URL matching fails if the probe tries an unintended source."""

    def __init__(self):
        self.calls = []
        self.responses = {
            AKARI_API + '/commits?per_page=1': [commit(FIRST_SHA)],
            AKARI_API + '/releases/latest': {'tag_name': 'v1.5.1', 'body': 'Local native crash dumps.'},
            probe.OUTPLAYED: HTML_NOTES,
            probe.DRAGON: {'version': '16.24.8469498+branch.releases-16-24.content.release'},
        }

    def __call__(self, url):
        self.calls.append(url)
        if url not in self.responses:
            raise AssertionError(f'Unexpected fetch {url}')
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        return response

    def revision(self, base, head, message=CRASH_COMMIT, *, total_commits=1):
        self.responses[AKARI_API + '/commits?per_page=1'] = [commit(head)]
        url = AKARI_API + f'/compare/{base}...{head}?per_page=100'
        self.responses[url] = {'status': 'ahead', 'commits': [commit(head, message)],
                               'total_commits': total_commits}
        return url


class ReferenceProbeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.folder = self.root / probe.FOLDER
        self.feed = Feed()
        self.put('readme.md', table(
            ('League Akari', AKARI_HOME, '[ignored link](https://example.invalid)'),
            ('Outplayed', OUTPLAYED_HOME, 'Release notes'),
            ('CommunityDragon', DRAGON_HOME, 'Asset data'),
        ))
        self.put('app/common/exit_diagnostics.py', 'def watch_session(): pass\n')

    def put(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def read(self, name):
        return (self.folder / name).read_text(encoding='utf-8')

    def state(self, name='pending.json'):
        return json.loads(self.read(name))

    def check(self):
        with redirect_stdout(StringIO()):
            return probe.check(self.root, self.feed)

    def accept(self, token=None):
        with redirect_stdout(StringIO()):
            probe.accept(self.root, token or probe.digest(self.state())[:16])

    def baseline(self):
        self.assertEqual(self.check(), 0)
        self.accept()

    def result_for(self, key, result=None):
        result = result if result is not None else self.state()
        return next(row for row in result['rows'] if row['key'] == key)

    def test_first_check_leaves_private_roadmap_and_review_baseline_alone(self):
        self.feed.responses[probe.OUTPLAYED] = HTML_NOTES.replace('highlight browsing', 'public link sharing')
        custom = self.put('docs/ideas/feature-backlog.md', '# Roadmap\n\nKeep this text.\n')
        original = custom.read_bytes()
        self.assertEqual(self.check(), 0)
        result = self.state()
        self.assertEqual([row['status'] for row in result['rows']], ['First observation'] * 3)
        self.assertEqual(result['topics'], [])
        self.assertEqual(custom.read_bytes(), original)
        self.assertFalse((self.folder / 'reviewed.json').exists())
        self.assertIn('No open candidates.', self.read('roadmap.md'))
        self.assertEqual(self.feed.calls, [AKARI_API + '/commits?per_page=1',
                                           AKARI_API + '/releases/latest', probe.OUTPLAYED, probe.DRAGON])
        self.accept()
        self.assertEqual(self.state('reviewed.json'), result['observed'])
        self.assertEqual(self.check(), 0)
        self.assertEqual([row['status'] for row in self.state()['rows']], ['Unchanged'] * 3)

    def test_same_release_new_commit_emits_one_linked_proposal_and_dedupes_reruns(self):
        self.baseline()
        compare = self.feed.revision(FIRST_SHA, SECOND_SHA)
        self.assertEqual(self.check(), 0)
        row = self.result_for(probe.AKARI)
        self.assertEqual(row['status'], 'Changed')
        self.assertEqual(row['before'], 'v1.5.1 · aaaaaaaa')
        self.assertEqual(row['after'], 'v1.5.1 · bbbbbbbb')
        self.assertIn(compare, self.feed.calls)
        self.assertEqual([item['url'] for item in row['evidence']], [f'{AKARI_HOME}/commit/{SECOND_SHA}'])
        topic, = self.state()['topics']
        self.assertEqual(topic['id'], 'REF-diagnostics')
        self.assertEqual(topic['local'], 'Related code found')
        self.assertIn('technical-review.md#ref-diagnostics', self.read('roadmap.md'))
        self.assertIn('app/common/exit_diagnostics.py', self.read('technical-review.md'))
        self.assertIn('**Acceptance**', self.read('technical-review.md'))
        previous_history = sorted((self.folder / 'history').glob('*.md'))
        first_pending = self.state()
        self.assertEqual(self.check(), 0)
        self.assertEqual(self.state(), first_pending)
        self.assertEqual(sorted((self.folder / 'history').glob('*.md')), previous_history)
        self.assertEqual(self.read('roadmap.md').count('| REF-diagnostics |'), 1)

    def test_same_github_and_outplayed_versions_with_edited_notes_count_as_changes(self):
        self.baseline()
        self.feed.responses[AKARI_API + '/releases/latest']['body'] += '\nFix local crash dump output.'
        self.feed.responses[probe.OUTPLAYED] = HTML_NOTES.replace('highlight browsing', 'public link sharing')
        result = probe.inspect(self.root, self.feed)
        akari = self.result_for(probe.AKARI, result)
        outplayed = self.result_for('outplayed', result)
        self.assertEqual(akari['status'], 'Changed')
        self.assertEqual(outplayed['status'], 'Changed')
        self.assertEqual(akari['before'], akari['after'])
        self.assertEqual(outplayed['before'], outplayed['after'])
        self.assertEqual(akari['evidence'][0]['url'], AKARI_HOME + '/releases/tag/v1.5.1')
        self.assertEqual(outplayed['evidence'][0]['url'], probe.OUTPLAYED)
        self.assertEqual({item['id'] for item in result['topics']}, {'REF-diagnostics', 'REF-sharing'})

    def test_failed_feeds_keep_baselines_when_success_is_acknowledged(self):
        self.baseline()
        reviewed = self.state('reviewed.json')
        self.feed.responses[probe.OUTPLAYED] = IncompleteRead(b'<h1>Current: Version 181</h1>', 100)
        self.feed.responses[AKARI_API + '/commits?per_page=1'] = URLError('offline')
        self.feed.responses[probe.DRAGON] = {'version': '16.25.9052290+branch.release'}
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.result_for(probe.AKARI)['status'], 'Check failed')
        self.assertEqual(self.result_for('outplayed')['status'], 'Check failed')
        self.assertEqual(self.result_for('communitydragon')['status'], 'Changed')
        self.assertEqual(self.state('reviewed.json'), reviewed)
        self.accept()
        self.assertEqual(self.state('reviewed.json'), reviewed | {
            'communitydragon': {'version': '16.25.9052290+branch.release'},
        })

    def test_incomplete_compare_cannot_advance_baseline(self):
        self.baseline()
        reviewed = self.state('reviewed.json')
        self.feed.revision(FIRST_SHA, SECOND_SHA, total_commits=2)
        self.assertEqual(self.check(), 1)
        self.assertTrue(self.result_for(probe.AKARI)['warning'])
        self.assertNotIn(probe.AKARI, self.state()['observed'])
        self.accept()
        self.assertEqual(self.state('reviewed.json')[probe.AKARI], reviewed[probe.AKARI])

    def test_second_comparison_page_can_supply_change_and_advance_baseline(self):
        self.baseline()
        compare = self.feed.revision(FIRST_SHA, SECOND_SHA, total_commits=101)
        self.feed.responses[compare]['commits'] = [
            commit(f'{index:040x}', 'chore: tooling cleanup') for index in range(1, 101)
        ]
        second_page = compare + '&page=2'
        self.feed.responses[second_page] = {
            'status': 'ahead', 'total_commits': 101, 'commits': [commit(SECOND_SHA)]
        }
        self.assertEqual(self.check(), 0)
        self.assertIn(second_page, self.feed.calls)
        self.assertEqual(len(self.result_for(probe.AKARI)['evidence']), 101)
        self.assertEqual([idea['id'] for idea in self.state()['topics']], ['REF-diagnostics'])
        self.assertIn('/commit/' + SECOND_SHA, self.read('technical-review.md'))
        self.accept()
        self.assertEqual(self.state('reviewed.json')[probe.AKARI]['head'], SECOND_SHA)

    def test_outplayed_gap_cannot_advance_baseline(self):
        self.baseline()
        self.feed.responses[probe.OUTPLAYED] = HTML_NOTES.replace('180', '182').replace('178.5', '181')
        self.assertEqual(self.check(), 1)
        self.assertTrue(self.result_for('outplayed')['warning'])
        self.assertNotIn('outplayed', self.state()['observed'])
        self.accept()
        self.assertEqual(self.state('reviewed.json')['outplayed']['version'], '180')

    def test_stale_scan_and_changed_reviewed_baseline_are_rejected(self):
        self.baseline()
        self.feed.revision(FIRST_SHA, SECOND_SHA)
        self.assertEqual(self.check(), 0)
        first_token = probe.digest(self.state())[:16]
        self.feed.revision(FIRST_SHA, THIRD_SHA)
        self.assertEqual(self.check(), 0)
        with self.assertRaisesRegex(ValueError, 'pending check has changed'):
            self.accept(first_token)
        latest_token = probe.digest(self.state())[:16]
        previous = self.state('reviewed.json')
        previous[probe.AKARI]['head'] = SECOND_SHA
        probe.save(self.folder / 'reviewed.json', previous)
        with self.assertRaisesRegex(ValueError, 'reviewed baseline has changed'):
            self.accept(latest_token)
        self.assertEqual(self.state('reviewed.json'), previous)

    def test_imports_previous_private_pointer_only_until_locally_recorded(self):
        private = '# Private comparison\n\nLast checked commit: ' + FIRST_SHA + '\n'
        path = self.put('docs/ideas/league-akari-comparison.md', private)
        compare = self.feed.revision(FIRST_SHA, SECOND_SHA)
        self.assertEqual(self.check(), 0)
        self.assertEqual(self.result_for(probe.AKARI)['status'], 'Changed')
        self.assertEqual(self.feed.calls.count(compare), 1)
        self.accept()
        self.assertEqual(path.read_text(encoding='utf-8'), private)
        path.write_text('Duplicate pointer deliberately added.\n' + private * 2, encoding='utf-8')
        self.assertEqual(self.check(), 0)
        self.assertEqual(self.result_for(probe.AKARI)['status'], 'Unchanged')

    def test_duplicate_private_review_pointers_abort_before_network(self):
        line = f'Last checked commit: {FIRST_SHA}\n'
        self.put('docs/ideas/league-akari-comparison.md', line + line)
        with self.assertRaisesRegex(ValueError, 'no unique review pointer'):
            self.check()
        self.assertEqual(self.feed.calls, [])

    def test_evidence_persists_across_commits_for_same_candidate(self):
        self.baseline()
        self.feed.revision(FIRST_SHA, SECOND_SHA)
        self.assertEqual(self.check(), 0)
        self.accept()
        self.feed.revision(SECOND_SHA, THIRD_SHA, 'fix(diagnostics): retain native crash dumps')
        self.assertEqual(self.check(), 0)
        self.assertEqual(self.read('roadmap.md').count('| REF-diagnostics |'), 1)
        self.assertIn('/commit/' + SECOND_SHA, self.read('technical-review.md'))
        self.assertIn('/commit/' + THIRD_SHA, self.read('technical-review.md'))

    def test_reviewed_decisions_hide_previously_suggested_ideas_and_prevent_resurrection(self):
        self.baseline()
        self.feed.revision(FIRST_SHA, SECOND_SHA)
        self.assertEqual(self.check(), 0)
        self.assertIn('REF-diagnostics', self.read('roadmap.md'))
        self.accept()
        self.feed.revision(SECOND_SHA, THIRD_SHA, 'fix(diagnostics): write local crash dumps')
        for status in ('declined', 'DROPPED', 'paused', 'released'):
            with self.subTest(status=status):
                self.put('docs/ideas/feature-backlog.md',
                         f'# Roadmap\n\n| REF-diagnostics | {status} | Crash notes | Outcome |\n')
                self.assertEqual(self.check(), 0)
                self.assertNotIn('REF-diagnostics', self.read('roadmap.md'))
                self.assertNotIn('REF-diagnostics', self.read('technical-review.md'))
                self.assertEqual(self.state()['topics'], [])
                self.assertTrue(self.result_for(probe.AKARI)['evidence'])

    def test_rejects_malformed_or_mismatched_watch_tables_before_network(self):
        good = table(('Akari', AKARI_HOME, ''))
        cases = (good.replace(probe.START, ''), good + good,
                 good.replace(AKARI_HOME, 'https://example.invalid/repo'),
                 table(('A', AKARI_HOME, ''), ('B', AKARI_HOME.lower(), '')))
        for markdown in cases:
            with self.subTest(markdown=markdown):
                self.put('readme.md', markdown)
                with self.assertRaises(ValueError):
                    self.check()
        self.put('readme.md', good)
        self.put('readme.zh-CN.md', table(('游戏资源', DRAGON_HOME, '')))
        with self.assertRaisesRegex(ValueError, 'reference tables differ'):
            self.check()
        self.assertEqual(self.feed.calls, [])

    def test_outplayed_ignores_navigation_scripts_and_rejects_ambiguous_sections(self):
        result = probe.inspect(self.root, self.feed)
        self.assertEqual(self.result_for('outplayed', result)['after'], '180')
        cases = ('<html><p>Redirected</p></html>', '<h1>Current: Version 180</h1><p>Short page</p>',
                 HTML_NOTES + '<h2>Version 180</h2><p>Duplicate</p>')
        for markup in cases:
            with self.subTest(markup=markup):
                self.feed.responses[probe.OUTPLAYED] = markup
                result = probe.inspect(self.root, self.feed)
                self.assertEqual(self.result_for('outplayed', result)['status'], 'Check failed')
                self.assertNotIn('outplayed', result['observed'])

    def test_remote_titles_and_notes_cannot_embed_markup_in_generated_docs(self):
        self.baseline()
        unsafe = ('feat: native crash dumps <img src="https://example.invalid/pixel"/> '
                  '![open](https://example.invalid/image)\n\n| Inconsistent | row |')
        self.feed.revision(FIRST_SHA, SECOND_SHA, unsafe)
        self.assertEqual(self.check(), 0)
        for name in ('latest.md', 'pending.json', 'roadmap.md', 'technical-review.md'):
            with self.subTest(name=name):
                doc = self.read(name)
                self.assertIn(f'{AKARI_HOME}/commit/{SECOND_SHA}', doc)
                for payload in ('<img ', '![open]', '](https://example.invalid', '| Inconsistent | row |'):
                    self.assertNotIn(payload, doc)

    @unittest.skipUnless(shutil.which('git'), 'git is needed to check ignored private files')
    def test_link_docs_edits_ignored_notes_idempotently_and_never_creates_missing_notes(self):
        self.baseline()
        subprocess.run(['git', 'init', '--quiet'], cwd=self.root, check=True, capture_output=True)
        self.put('.gitignore', '/docs/ideas/feature-backlog.md\n/docs/update-advice-*.md\n')
        roadmap = self.put('docs/ideas/feature-backlog.md', '# My own roadmap\n\nPrior notes.\n')
        upgrade = self.put('docs/update-advice-2026-12-30.md', '# Upgrade advice\n')
        original = roadmap.read_bytes()
        with redirect_stdout(StringIO()):
            probe.link_docs(self.root)
            after = roadmap.read_bytes()
            probe.link_docs(self.root)
        self.assertEqual(roadmap.read_bytes(), after)
        self.assertTrue(after.startswith(original))
        self.assertIn(b'](reference-updates/roadmap.md)', after)
        self.assertIn(b'](ideas/reference-updates/technical-review.md)', upgrade.read_bytes())
        self.assertFalse((self.root / 'docs/ideas/league-akari-comparison.md').exists())
        shared = self.put('docs/ideas/outplayed-comparison.md', 'Existing tracked note.\n')
        subprocess.run(['git', 'add', '--', str(shared)], cwd=self.root, check=True, capture_output=True)
        with self.assertRaisesRegex(ValueError, 'ignored, untracked'):
            probe.link_docs(self.root)
        self.assertEqual(shared.read_text(encoding='utf-8'), 'Existing tracked note.\n')

    def test_deliberate_review_finds_a_previous_feature_without_reporting_new_activity(self):
        self.feed.responses[probe.OUTPLAYED] = HTML_NOTES.replace(
            'New &amp; improved highlight browsing.', 'Slow game starts - avoid a recording startup timeout')
        self.baseline()
        self.assertEqual(self.check(), 0)
        self.assertEqual(self.state()['topics'], [])
        with redirect_stdout(StringIO()):
            self.assertEqual(probe.check(self.root, self.feed, ['outplayed']), 0)
        self.assertEqual(self.result_for('outplayed')['status'], 'Unchanged')
        self.assertEqual([idea['id'] for idea in self.state()['topics']], ['REF-slow-start'])
        self.assertIn('release review', self.read('technical-review.md'))
        self.assertIn('Slow game starts', self.read('roadmap.md'))
        self.assertIn('Extra release reviews', self.read('latest.md'))
        self.assertNotIn('REF-diagnostics', self.read('roadmap.md'))
        with redirect_stdout(StringIO()):
            self.assertEqual(probe.check(self.root, self.feed, [probe.AKARI]), 0)
        self.assertIn('REF-diagnostics', self.read('roadmap.md'))
        self.assertIn('REF-slow-start', self.read('roadmap.md'))
        self.feed.calls.clear()
        with self.assertRaisesRegex(ValueError, 'Choose a listed'):
            probe.check(self.root, self.feed, ['https://unlisted.invalid'])
        self.assertEqual(self.feed.calls, [])

    @unittest.skipUnless(shutil.which('git'), 'git is needed to check ignored private files')
    def test_add_one_candidate_to_ignored_backlog_preserves_notes_and_human_decisions(self):
        self.baseline()
        self.feed.revision(FIRST_SHA, SECOND_SHA)
        self.assertEqual(self.check(), 0)
        subprocess.run(['git', 'init', '--quiet'], cwd=self.root, check=True, capture_output=True)
        self.put('.gitignore', '/docs/ideas/feature-backlog.md\n')
        before = ('# Private plan\r\n\r\n| # | Status | Feature | What the user sees | Source | Size | Area |\r\n'
                  '|:--|---|----|--|---|:--:|---:|\r\n| 72 | paused | Example | keep | us | S | A |\r\n')
        after = '\r\n## Decisions\r\n\r\nKeep my comments.\r\n'
        path = self.put('docs/ideas/feature-backlog.md', '')
        path.write_bytes((before + after).encode())
        with redirect_stdout(StringIO()):
            probe.add_to_backlog(self.root, 'REF-diagnostics')
            updated = path.read_bytes()
            probe.add_to_backlog(self.root, 'REF-diagnostics')
        self.assertEqual(updated, path.read_bytes())
        self.assertTrue(updated.startswith(before.encode()))
        self.assertTrue(updated.endswith(after.encode()))
        self.assertEqual(updated.count(b'| REF-diagnostics | candidate |'), 1)
        self.assertIn(b'reference-updates/proposals/REF-diagnostics.md', updated)
        details = self.read('proposals/REF-diagnostics.md')
        self.assertIn(SECOND_SHA, details)
        self.assertIn('Acceptance', details)
        path.write_bytes(updated.replace(b'| candidate |', b'| paused |'))
        with self.assertRaisesRegex(ValueError, 'open candidate'):
            probe.add_to_backlog(self.root, 'REF-diagnostics')
        self.check()
        self.assertNotIn('REF-diagnostics', self.read('roadmap.md'))
        self.assertEqual(self.read('proposals/REF-diagnostics.md'), details)
        path.write_bytes(b'# Existing roadmap\n')
        with self.assertRaisesRegex(ValueError, 'seven-column'):
            probe.add_to_backlog(self.root, 'REF-diagnostics')
        self.assertEqual(path.read_bytes(), b'# Existing roadmap\n')
        subprocess.run(['git', 'add', '-f', '--', str(path)], cwd=self.root, check=True, capture_output=True)
        with self.assertRaisesRegex(ValueError, 'ignored, untracked'):
            probe.add_to_backlog(self.root, 'REF-diagnostics')
        self.assertEqual(path.read_bytes(), b'# Existing roadmap\n')


class ReaderTest(unittest.TestCase):
    def test_excludes_unknown_hosts_and_stops_reads_after_github_rate_limit(self):
        reader = probe.Reader()
        reader.opener = Mock()
        with self.assertRaisesRegex(ValueError, 'Unexpected feed'):
            reader('https://example.invalid/api')
        reader.opener.open.assert_not_called()
        reader.opener.open.side_effect = HTTPError(AKARI_API, 429, 'Too Many Requests', None, None)
        with self.assertRaises(HTTPError):
            reader(AKARI_API + '/commits?per_page=1')
        self.assertTrue(reader.opener.open.side_effect.closed)
        with self.assertRaisesRegex(ValueError, 'quota exhausted'):
            reader(AKARI_API + '/releases/latest')
        reader.opener.open.assert_called_once()

    def test_refuses_truncated_payload_even_if_prefix_is_valid_json(self):
        reader = probe.Reader()
        reader.opener = MagicMock()
        reply = reader.opener.open.return_value.__enter__.return_value
        reply.headers = {'Content-Length': '4'}
        reply.read.return_value = b'[]'
        with self.assertRaisesRegex(ValueError, 'Incomplete network response'):
            reader(AKARI_API + '/commits?per_page=1')

    def test_refuses_oversized_payloads(self):
        reader = probe.Reader()
        reader.opener = MagicMock()
        reply = reader.opener.open.return_value.__enter__.return_value
        reply.headers = {}
        reply.read.return_value = b' ' * (probe.LIMIT + 1)
        with self.assertRaisesRegex(ValueError, 'read limit'):
            reader(AKARI_API + '/commits?per_page=1')
        reply.read.assert_called_once_with(probe.LIMIT + 1)
