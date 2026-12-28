"""tools/update_e2e.py: a new release installed over the previous one by the real
Windows updater scripts (the C9 snapshots of v1.4.6 and v1.4.8 and the new script).

Windows only (runs PowerShell). Synthetic previous / new trees packed as .7z; the
delta is built by tools/make_delta.py. Reverse cases: a new package corrupted after
its manifest was written, and a delta that lacks one changed file, each exit 1.
Unit tests read the committed snapshots only; the release gate itself runs the
tool with real `git show` of every self-updating tag (verify_update_windows.yml).
"""
import hashlib
import io
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import py7zr

from tests.test_make_delta import DELTA_NAME, NEW, PREV, make_delta, writeTree

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, 'tools', 'update_e2e.py')
LEGACY = os.path.join(ROOT, 'tests', 'fixtures', 'legacy')
SCRIPTS = ['--script', 'v1.4.6=' + os.path.join(LEGACY, 'update_v1_4_6.py.txt'),
           '--script', 'v1.4.8=' + os.path.join(LEGACY, 'update_v1_4_8.py.txt')]
USER = {'_internal\\app\\resource\\game\\cache.png': b'user-cache'}  # in no filelist


class VariantSelectionTest(unittest.TestCase):
    """Exercise the CLI's plan on every platform without invoking PowerShell."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location('update_e2e', TOOL)
        self.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.tool)
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.prev = writeTree(os.path.join(self.root, 'prev'), PREV)
        self.new = writeTree(os.path.join(self.root, 'new'), NEW)
        self.delta = writeTree(os.path.join(self.root, 'delta'), NEW)
        self.summary = os.path.join(self.root, 'summary.md')
        self.enterContext(mock.patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': self.summary}))

    def run_plan(self, *args):
        calls = []

        def apply(script, prev, *_args):
            manifest = os.path.join(prev, self.tool.MANIFEST)
            if os.path.isfile(manifest):
                with open(manifest, encoding='utf-8-sig') as f:
                    variant = 'mismatching' if '0' * 64 in f.read() else 'normal'
            else:
                variant = 'missing'
            calls.append((hashlib.sha256(script.encode('utf-8')).hexdigest(), variant))
            return True, 'ok', 0.0

        with mock.patch.object(self.tool, 'applyOnce', side_effect=apply), \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            rc = self.tool.main(['--prev-package', self.prev, '--new-package', self.new,
                                 *SCRIPTS, *args])
        return rc, out.getvalue() + err.getvalue(), calls

    def test_each_shard_runs_every_script_and_the_union_equals_the_default(self):
        rc, out, all_calls = self.run_plan()
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(all_calls), 9)
        shards = []
        for selector in ('normal', 'missing', 'mismatching'):
            with self.subTest(selector=selector):
                with mock.patch.object(shutil, 'copytree', wraps=shutil.copytree) as copy:
                    rc, out, calls = self.run_plan('--leg', 'full', '--install-variant', selector)
                self.assertEqual(rc, 0, out)
                from_previous = [call for call in copy.call_args_list if call.args[0] == self.prev]
                self.assertEqual(len(from_previous), int(selector != 'normal'))
                self.assertEqual([variant for _, variant in calls], [selector] * 3)
                self.assertEqual(len({script for script, _ in calls}), 3)
                shards.extend(calls)
        self.assertCountEqual(shards, all_calls)

    def test_release_checks_decode_the_actual_packages_and_reuse_the_extracted_trees(self):
        archive = os.path.join(self.root, 'new.7z')
        delta = os.path.join(self.root, DELTA_NAME)
        make_delta.pack(self.new, archive)
        make_delta.build(self.prev, self.new, delta)
        self.new = archive
        real = self.tool.make_delta.checkExisting
        checks = []

        def verify(prev, new, change):
            self.assertTrue(os.path.isdir(prev) and os.path.isdir(new))
            checks.append(change)
            return real(prev, new, change)

        with (mock.patch.object(self.tool.make_delta, 'checkExisting', verify),
              mock.patch.object(self.tool, 'extractCandidate', wraps=self.tool.extractCandidate) as extract):
            rc, out, calls = self.run_plan('--verify-artifacts', '--delta', delta, '--leg', 'delta')
            self.assertEqual(rc, 0, out)
            self.assertEqual(checks, [delta])
            self.assertEqual([c.args[0] for c in extract.call_args_list], [archive, delta])
            self.assertEqual(len(calls), 3)
            self.assertIn('previous + delta == new release', out)
            extract.reset_mock()
            rc, out, calls = self.run_plan('--verify-artifacts', '--leg', 'full', '--install-variant', 'normal')
            self.assertEqual(rc, 0, out)
            self.assertEqual(len(calls), 3)
            extract.assert_called_once()
            self.assertEqual(extract.call_args.args[0], archive)

    def test_bad_delta_or_decoder_failure_stops_before_any_install(self):
        archive = os.path.join(self.root, 'new.7z')
        delta = os.path.join(self.root, DELTA_NAME)
        make_delta.pack(self.new, archive)
        make_delta.pack(self.prev, delta)  # readable but does not reconstruct the new release
        self.new = archive
        rc, out, calls = self.run_plan('--verify-artifacts', '--delta', delta, '--leg', 'delta')
        self.assertEqual((rc, calls), (1, []), out)
        self.assertIn('check FAILED', out)
        with open(archive, 'wb') as f:
            f.write(b'invalid archive')
        rc, out, calls = self.run_plan('--verify-artifacts', '--leg', 'full')
        self.assertEqual((rc, calls), (1, []), out)
        self.assertIn('cannot unpack', out)

    def test_full_normal_shard_rejects_an_incomplete_app_extraction_even_without_manifest(self):
        root = self.new
        unpack = self.tool.extractCandidate

        def missing_file(path, folder):
            tree = unpack(path, folder)
            os.remove(os.path.join(tree, '_internal', 'same.dll'))
            return tree

        for manifest in (True, False):
            with self.subTest(manifest=manifest):
                if not manifest:
                    os.remove(os.path.join(root, self.tool.MANIFEST))
                self.new = os.path.join(self.root, f'new-{manifest}.7z')
                make_delta.pack(root, self.new)
                args = ('--verify-artifacts', '--leg', 'full', '--install-variant', 'normal')
                with mock.patch.object(self.tool, 'extractCandidate', missing_file):
                    rc, out, calls = self.run_plan(*args)
                self.assertEqual((rc, calls), (1, []), out)
                self.assertIn('same.dll', out)
                rc, out, calls = self.run_plan(*args)
                self.assertEqual((rc, len(calls)), (0, 3), out)

    def test_baseline_without_manifest_always_runs_normal_and_marks_other_shards(self):
        os.remove(os.path.join(self.prev, self.tool.MANIFEST))
        rc, out, calls = self.run_plan('--install-variant', 'normal')
        self.assertEqual(rc, 0, out)
        self.assertEqual([variant for _, variant in calls], ['missing'] * 3)
        for selector in ('missing', 'mismatching'):
            with self.subTest(selector=selector):
                rc, out, calls = self.run_plan('--install-variant', selector)
                self.assertEqual(rc, 0, out)
                self.assertIn('SKIPPED: %s' % selector, out)
                self.assertIn('no root filemanifest.txt', out)
                self.assertNotIn('OK: 0 runs', out)
                self.assertEqual(calls, [])
        with open(self.summary, encoding='utf-8') as summary:
            self.assertIn('SKIPPED: mismatching is inapplicable', summary.read())

        rc, out, calls = self.run_plan('--install-variant', 'missing', '--script',
                                       'unavailable=' + os.path.join(self.root, 'unavailable.py'))
        self.assertEqual(rc, 1, out)
        self.assertIn('cannot read script', out)
        self.assertEqual(calls, [])

    def test_delta_and_all_keep_the_existing_variants(self):
        rc, out, delta = self.run_plan('--delta', self.delta, '--leg', 'delta')
        self.assertEqual(rc, 0, out)
        self.assertEqual([variant for _, variant in delta], ['normal', 'missing', 'mismatching'])
        rc, out, all_calls = self.run_plan('--delta', self.delta, '--leg', 'all')
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(all_calls), 12)
        self.assertEqual(all_calls[-3:], delta)
        for leg in ('all', 'delta'):
            with self.subTest(leg=leg), self.assertRaises(SystemExit) as error:
                self.run_plan('--delta', self.delta, '--leg', leg, '--install-variant', 'normal')
            self.assertEqual(error.exception.code, 2)

    def test_snapshots_are_the_recorded_bytes(self):
        # the files this test runs are the C9 snapshots (LF bytes of git show)
        for name, sha in (('update_v1_4_6.py.txt',
                           'be01edd0264cca0b937b4a6437a8b92fc6cd735280749cae05fe2c404df34464'),
                          ('update_v1_4_8.py.txt',
                           '1b1aed03114ff366f6d9056b5fc1e25ecaa0c6c278c892478ac3ad51cd19dbcb')):
            with open(os.path.join(LEGACY, name), 'rb') as f:
                data = f.read()
            self.assertNotIn(b'\r', data)
            self.assertEqual(hashlib.sha256(data).hexdigest(), sha)


@unittest.skipUnless(sys.platform == 'win32', 'runs the PowerShell updater scripts')
class UpdateE2eTest(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="seraphine e2e's é")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.prevTree = writeTree(os.path.join(self.root, 'prev'), PREV, withManifest=False)
        self.newTree = writeTree(os.path.join(self.root, 'new'), NEW)
        self.prev7z = os.path.join(self.root, 'prev.7z')
        self.new7z = os.path.join(self.root, 'Seraphine.7z')
        make_delta.pack(self.prevTree, self.prev7z)
        make_delta.pack(self.newTree, self.new7z)
        self.delta = os.path.join(self.root, 'Seraphine-1.0.0-to-1.0.1.delta')

    def run_tool(self, *args):
        r = subprocess.run([sys.executable, TOOL, '--prev-package', self.prev7z, '--version', '1.0.1']
                           + list(args), capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=900)
        return r.returncode, r.stdout + r.stderr

    def test_full_and_delta_legs_pass(self):
        with redirect_stdout(io.StringIO()) as made:
            self.assertEqual(make_delta.main([self.prevTree, self.newTree, self.delta]), 0)
        self.assertIn('previous + delta == new release', made.getvalue())
        rc, out = self.run_tool('--new-package', self.new7z, '--delta', self.delta, *SCRIPTS)
        self.assertEqual(rc, 0, out)
        for line in ('update_e2e: full  v1.4.6: OK', 'update_e2e: full  v1.4.8: OK',
                     'update_e2e: full  new: OK', 'update_e2e: delta new: OK',
                     'update_e2e: OK: 4 runs'):
            self.assertIn(line, out)
        self.assertIn("v1.4.8 has no '# seraphine-updater: manifest 1' line", out)

    def test_install_with_untouched_user_file_and_new_tree_dir(self):
        # a previous install that has a file in no filelist: every script must leave it
        prev = os.path.join(self.root, 'prev-user')
        shutil.copytree(self.prevTree, prev)
        for rel, data in USER.items():
            path = os.path.join(prev, *rel.split('\\'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as f:
                f.write(data)
        want = os.path.join(self.root, 'want')
        shutil.copytree(self.newTree, want)
        shutil.copytree(os.path.join(prev, '_internal', 'app'), os.path.join(want, '_internal', 'app'))
        r = subprocess.run([sys.executable, TOOL, '--prev-package', prev, '--new-package', self.new7z,
                            '--new-tree', want] + SCRIPTS, capture_output=True, text=True, timeout=900)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('update_e2e: OK: 3 runs', r.stdout)

    def test_previous_install_with_a_manifest_runs_every_variant(self):
        # a manual install from a package with filemanifest.txt keeps it at the root;
        # a self-updated one has none; a stale one matches nothing
        prev = writeTree(os.path.join(self.root, 'prev-manifest'), PREV)
        prev7z = os.path.join(self.root, 'prev-manifest.7z')
        make_delta.pack(prev, prev7z)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(make_delta.main([prev, self.newTree, self.delta]), 0)
        r = subprocess.run([sys.executable, TOOL, '--prev-package', prev7z, '--new-package', self.new7z,
                            '--delta', self.delta, '--version', '1.0.1'] + SCRIPTS,
                           capture_output=True, text=True, timeout=900)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        self.assertIn('update_e2e: OK: 12 runs', out)  # (3 full + 1 delta) x 3 installs
        for label in ('full  new [install without filemanifest.txt]: OK',
                      'full  v1.4.6 [install with a mismatching filemanifest.txt]: OK',
                      'delta new [install without filemanifest.txt]: OK',
                      'delta new [install with a mismatching filemanifest.txt]: OK'):
            self.assertIn('update_e2e: ' + label, out)

    def test_mismatching_manifest_shard_runs_all_real_updater_scripts(self):
        prev = writeTree(os.path.join(self.root, 'prev-manifest'), PREV)
        r = subprocess.run([sys.executable, TOOL, '--prev-package', prev, '--new-package', self.new7z,
                            '--leg', 'full', '--install-variant', 'mismatching', *SCRIPTS],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        for script in ('v1.4.6', 'v1.4.8', 'new'):
            self.assertIn(f'update_e2e: full  {script} [install with a mismatching filemanifest.txt]: OK', out)
        self.assertIn('update_e2e: OK: 3 runs (full)', out)

    def test_reverse_corrupted_new_package(self):
        # one byte flipped after filemanifest.txt was written
        with open(os.path.join(self.newTree, '_internal', 'changed.dll'), 'r+b') as f:
            f.write(b'Z')
        make_delta.pack(self.newTree, self.new7z)
        rc, out = self.run_tool('--new-package', self.new7z, *SCRIPTS)
        self.assertEqual(rc, 1, out)
        self.assertIn('update_e2e: FAILED: 3 of 3 runs', out)
        self.assertIn('the install differs from the package manifest in _internal\\changed.dll', out)
        self.assertIn('result failed:9', out)  # the new script refuses it before changing anything

    def test_reverse_delta_missing_a_changed_file(self):
        bad = os.path.join(self.root, 'bad delta')
        for rel in ('Seraphine.exe', '_internal\\new\\added.dll', 'filelist.txt', 'filemanifest.txt'):
            dst = os.path.join(bad, *rel.split('\\'))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(self.newTree, *rel.split('\\')), dst)
        make_delta.pack(bad, self.delta)
        with py7zr.SevenZipFile(self.delta, 'r') as z:
            self.assertNotIn('_internal/changed.dll', z.getnames())
        rc, out = self.run_tool('--new-package', self.new7z, '--delta', self.delta, '--leg', 'delta')
        self.assertEqual(rc, 1, out)
        self.assertIn('update_e2e: delta new: FAILED', out)
        self.assertIn('result failed:9', out)

    def test_script_that_cannot_be_read_fails_the_run(self):
        rc, out = self.run_tool('--new-package', self.new7z,
                                '--script', 'v9=' + os.path.join(self.root, 'missing.py'))
        self.assertEqual(rc, 1, out)
        self.assertIn('cannot read script', out)

    def test_new_script_must_carry_the_marker(self):
        legacy = os.path.join(LEGACY, 'update_v1_4_8.py.txt')
        rc, out = self.run_tool('--new-package', self.new7z, '--new-script', legacy)
        self.assertEqual(rc, 1, out)
        self.assertIn('the new script lacks the line', out)



if __name__ == '__main__':
    unittest.main()
