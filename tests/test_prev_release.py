"""tools/prev_release.py (C8): the previous release with a Windows package, from gh output.

gh is replaced by a fake that returns two release pages without using the network.
The tool is loaded by file path, like CI runs it.
"""
import contextlib
import importlib.util
import io
import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, 'tools', 'prev_release.py')


def _load():
    spec = importlib.util.spec_from_file_location('prev_release_under_test', PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pr = _load()

# tag -> (isDraft, isPrerelease, asset names); deliberately unsorted
RELEASES = {
    'v1.4.9': (False, False, ['Seraphine.dmg', 'Seraphine.7z']),
    'v1.4.10': (False, False, ['Seraphine.7z', 'Seraphine.dmg']),
    'v1.4.5': (False, False, ['Seraphine.7z']),
    'v1.4.8': (False, False, ['Seraphine.dmg']),            # Windows shipped nothing
    'v1.4.7': (False, False, ['Seraphine.7z']),
    'v1.4.6': (False, False, ['Seraphine.7z']),
    'v1.4.11': (False, False, ['Seraphine.7z']),            # the version being released
    'v1.5.0': (True, False, ['Seraphine.7z']),              # draft
    'v1.4.12': (False, True, ['Seraphine.7z']),             # prerelease
    'v1.4.9-win': (False, False, ['Seraphine.7z']),         # not vX.Y.Z
    '1.4.9': (False, False, ['Seraphine.7z']),
}


class FakeGh:
    def __init__(self, releases=RELEASES, fail=None):
        self.releases = releases
        self.fail = fail
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        if self.fail:
            raise pr.GhError('gh api failed (exit 1)')
        releases = [{'tag_name': t, 'draft': d, 'prerelease': p,
                     'assets': [{'name': n} for n in assets]}
                    for t, (d, p, assets) in self.releases.items()]
        return json.dumps([releases[:3], releases[3:]] if len(releases) > 3 else [releases])


def run(argv, gh=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = pr.main(argv, gh=gh or FakeGh())
    return rc, out.getvalue(), err.getvalue()


class PrevReleaseTest(unittest.TestCase):

    def test_previous_is_the_highest_lower_release_with_the_7z(self):
        self.assertEqual(run(['--version', '1.4.11']), (0, '1.4.10\n', ''))
        self.assertEqual(run(['--version', '1.4.10']), (0, '1.4.9\n', ''))
        # 1.4.8 has no Seraphine.7z: skipped
        self.assertEqual(run(['--version', '1.4.9']), (0, '1.4.7\n', ''))
        # numeric, not string, order: 1.4.10 > 1.4.9
        self.assertEqual(run(['--version', '2.0.0']), (0, '1.4.11\n', ''))

    def test_all_self_updating(self):
        rc, out, err = run(['--version', '1.4.11', '--all-self-updating'])
        self.assertEqual((rc, err), (0, ''))
        self.assertEqual(out.splitlines(), ['1.4.6', '1.4.7', '1.4.9', '1.4.10'])

    def test_none_found_exits_1_with_nothing_on_stdout(self):
        for argv in (['--version', '1.4.5'], ['--version', '1.4.6', '--all-self-updating'],
                     ['--version', '0.0.1']):
            with self.subTest(argv=argv):
                rc, out, err = run(argv)
                self.assertEqual((rc, out), (1, ''))
                self.assertIn('no release below', err)

    def test_gh_failure_and_bad_input_exit_1(self):
        rc, out, err = run(['--version', '1.4.11'], gh=FakeGh(fail=True))
        self.assertEqual((rc, out), (1, ''))
        self.assertIn('failed', err)
        rc, out, err = run(['--version', '1.4'])
        self.assertEqual((rc, out), (1, ''))
        self.assertIn('not an X.Y.Z version', err)

        def garbage(args):
            return 'not json'
        rc, out, err = run(['--version', '1.4.11'], gh=garbage)
        self.assertEqual((rc, out), (1, ''))
        self.assertIn('unexpected gh output', err)

    def test_default_version_is_config_version(self):
        reader = pr._load('rv', os.path.join(ROOT, 'tools', 'read_version.py'))
        version = reader.read_version()
        gh = FakeGh(releases={'v0.0.1': (False, False, ['Seraphine.7z'])})
        rc, out, _ = run([], gh=gh)
        self.assertEqual((rc, out), (0, '0.0.1\n'))
        self.assertTrue(pr.parseVersion(version))

    def test_only_reads(self):
        gh = FakeGh()
        rc, _, _ = run(['--repo', 'some-owner/some_repo', '--version', '1.4.11',
                        '--all-self-updating'], gh=gh)
        self.assertEqual(rc, 0)
        self.assertEqual(gh.calls, [['api', '--method', 'GET', '--paginate', '--slurp',
                                    'repos/some-owner/some_repo/releases?per_page=100']])

    def test_candidates_past_the_old_1000_release_limit_are_considered(self):
        releases = {f'v2.0.{i}': (False, False, ['Seraphine.dmg']) for i in range(1000)}
        releases['v1.4.48'] = (False, False, ['Seraphine.7z'])
        gh = FakeGh(releases)
        self.assertEqual(run(['--version', '2.1.0'], gh=gh), (0, '1.4.48\n', ''))
        self.assertEqual(len(gh.calls), 1)

    def test_incorrect_asset_names_do_not_count(self):
        gh = FakeGh(releases={'v1.4.9': (False, False, ['Seraphine.7z']),
                             'v1.4.10': (False, False, ['Seraphine.dmg', 'Other.7z',
                                                         'seraphine.7z', 'Seraphine-1.4.9-to-1.4.10.delta'])})
        self.assertEqual(run(['--version', '1.4.11'], gh=gh), (0, '1.4.9\n', ''))

    def test_malformed_later_pages_fail_without_printing_an_earlier_candidate(self):
        first = json.loads(FakeGh()([]))[0]
        release = first[0]
        for malformed in ({'message': 'sensitive output'}, [None], [dict(release, draft='false')],
                          [dict(release, assets=[{}])], [dict(release, assets=None)],
                          [{k: v for k, v in release.items() if k != 'assets'}]):
            with self.subTest(malformed=malformed):
                rc, out, err = run(['--version', '1.4.11'], gh=lambda args: json.dumps([first, malformed]))
                self.assertEqual((rc, out), (1, ''))
                self.assertIn('unexpected gh output', err)
                self.assertNotIn('sensitive output', err)

    def test_nonzero_gh_discards_partial_output_and_keeps_stderr_private(self):
        from unittest.mock import patch
        from subprocess import CompletedProcess

        partial = FakeGh()([])
        with patch.object(pr.subprocess, 'run', return_value=CompletedProcess(
                ['gh'], 1, stdout=partial, stderr='sensitive output')):
            rc, out, err = run(['--version', '1.4.11'], gh=pr._gh)
        self.assertEqual((rc, out), (1, ''))
        self.assertIn('exit 1', err)
        self.assertNotIn('sensitive output', err)

    def test_gh_errors_give_a_safe_reason(self):
        from unittest.mock import patch
        from subprocess import CompletedProcess

        for message, hint in (('unknown flag: --slurp', 'upgrade gh'),
                              ('API rate limit exceeded', 'rate limit'),
                              ('HTTP 401', 'authentication')):
            with self.subTest(hint=hint), patch.object(
                    pr.subprocess, 'run', return_value=CompletedProcess(
                        ['gh'], 1, stdout='', stderr=message + ' sensitive text')):
                rc, out, err = run(['--version', '1.4.11'], gh=pr._gh)
                self.assertEqual((rc, out), (1, ''))
                self.assertIn(hint, err)
                self.assertNotIn('sensitive text', err)


if __name__ == '__main__':
    unittest.main()
