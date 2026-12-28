"""Cancellation, bounded decompression and cleanup with a real temporary staging tree."""
import asyncio
import random
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

import py7zr
from py7zr.compressor import SevenZipDecompressor
from py7zr.exceptions import CrcError

from app.common import update_stage as stage
from tests.test_delta_staging import DELTA_URL, FULL_URL, DeltaMixin


class PauseStageTest(DeltaMixin, unittest.IsolatedAsyncioTestCase):
    def background(self):
        self.ready = []
        self.states = []
        self.serverCalls = self.server()

        async def replay(info, base, **kwargs):
            return await stage.stageRelease(info, base, session=self.serverCalls, installDir=self.install, **kwargs)

        updater = stage.BackgroundUpdater(self.ready.append, self.base, stage=replay, resumable=True,
                                          onProgress=lambda state, *args: self.states.append(state))
        updater.setGameStatus('Lobby')
        return updater

    async def test_repeated_game_status_waits_for_extractor_before_cleanup_and_resumes_once(self):
        updater = self.background()
        entered, release, exited = threading.Event(), threading.Event(), threading.Event()
        original = stage._extract
        cleared = []
        old = stage._clearStaging
        mainThread = threading.get_ident()

        def slow(archive, dest, stop=None):
            Path(dest).mkdir()
            entered.set()
            try:
                release.wait(10)
                (Path(dest) / 'last').write_bytes(b'done')
            finally:
                exited.set()

        def cleanup(*args, **kwargs):
            if entered.is_set():
                cleared.append((exited.is_set(), threading.get_ident()))
            return old(*args, **kwargs)

        with (mock.patch.object(stage, '_extract', slow), mock.patch.object(stage, '_clearStaging', cleanup)):
            updater.offer(self.info())
            job = updater.task
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                for phase in ('ChampSelect', 'GameStart', 'InProgress', 'Reconnect'):
                    updater.setGameStatus(phase)
                    await asyncio.sleep(0)
                # A second cancellation, even if it comes from elsewhere, must not unlock the directory.
                job.cancel()
                await asyncio.sleep(0)
                self.assertFalse(job.done())
                self.assertTrue(stage._stageLock().locked())
                self.assertFalse(cleared)
            finally:
                release.set()
                await asyncio.wait_for(job, 10)
                await asyncio.to_thread(exited.wait, 10)
        self.assertTrue(exited.is_set())
        self.assertTrue(cleared)
        self.assertTrue(all(done and thread != mainThread for done, thread in cleared))
        self.assertFalse(Path(self.base, 'package.part').exists())
        self.assertFalse(Path(self.base, 'staged.json').exists())
        self.assertEqual(self.ready, [])
        self.assertEqual(self.states.count('waiting'), 1)
        self.assertNotIn('failed', self.states)
        self.assertEqual(self.serverCalls.urls, [DELTA_URL])
        self.assertFalse(stage.deltaExcluded(self.info()['tag_name'][1:]))
        self.assertEqual(Path(self.base, 'Seraphine.delta.part').read_bytes(), self.deltaBytes)
        with mock.patch.object(stage, '_extract', wraps=original) as extract:
            updater.setGameStatus('EndOfGame')
            await asyncio.wait_for(updater.task, 15)
            extract.assert_called_once()
        self.assertEqual(self.serverCalls.urls, [DELTA_URL])
        self.assertEqual([m['kind'] for m in self.ready], ['delta'])
        self.assertFalse(stage._stageLock().locked())

    async def test_pause_before_first_turn_can_resume_immediately(self):
        updater = self.background()
        updater.offer(self.info(delta=False))
        updater.setGameStatus('GameStart')
        updater.setGameStatus('EndOfGame')
        async with asyncio.timeout(15):
            while updater.isBusy():
                await asyncio.sleep(.01)
        self.assertEqual(self.serverCalls.urls, [FULL_URL])
        self.assertEqual(len(self.ready), 1)

    async def test_game_ending_while_hash_stops_reuses_the_download(self):
        updater = self.background()
        entered, release = threading.Event(), threading.Event()
        real = stage.verifyAssetDigest
        signals = []

        def verify(path, asset, stop=None):
            if not entered.is_set():
                entered.set()
                release.wait(10)
                signals.append(stop is not None and stop.is_set())
            return real(path, asset)

        with mock.patch.object(stage, 'verifyAssetDigest', verify):
            updater.offer(self.info(delta=False))
            task = updater.task
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                updater.setGameStatus('GameStart')
                await asyncio.sleep(0)
                updater.setGameStatus('Lobby')
                self.assertIs(updater.task, task)
            finally:
                release.set()
            await asyncio.wait_for(task, 10)
            async with asyncio.timeout(15):
                while updater.isBusy():
                    await asyncio.sleep(.01)
        self.assertEqual(signals, [True])
        self.assertEqual(self.serverCalls.urls, [FULL_URL])
        self.assertEqual(len(self.ready), 1)
        self.assertEqual(self.states.count('verifying'), 2)

    async def test_cancelling_during_delta_checks_never_falls_back(self):
        updater = self.background()
        entered, release = threading.Event(), threading.Event()
        checks = []
        real = stage.deltaFits

        def check(package, install, stop=None):
            entered.set()
            release.wait(10)
            checks.append(stop is not None and stop.is_set())
            return real(package, install)

        with mock.patch.object(stage, 'deltaFits', check):
            updater.offer(self.info())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                updater.setGameStatus('InProgress')
                await asyncio.sleep(0)
            finally:
                release.set()
            await asyncio.wait_for(updater.task, 10)
        self.assertEqual(checks, [True])
        self.assertEqual(self.serverCalls.urls, [DELTA_URL])
        self.assertEqual(self.ready, [])
        self.assertNotIn('failed', self.states)
        self.assertFalse(stage.deltaExcluded(self.info()['tag_name'][1:]))
        self.assertFalse(Path(self.base, 'package.part').exists())
        self.assertTrue(Path(self.base, 'Seraphine.delta.part').is_file())

    async def test_cleanup_owns_the_stage_even_while_the_old_marker_still_matches(self):
        old = await self.stage(self.info(delta=False), self.server())
        entered, release = threading.Event(), threading.Event()
        real = stage._clearStaging

        def gate(*a, **kw):
            entered.set()
            release.wait(10)
            return real(*a, **kw)

        newer = dict(self.info(delta=False), tag_name='v99.0.0')
        with (mock.patch.object(stage, '_clearStaging', gate),
              mock.patch.object(stage, '_applyStagedUpdate', return_value=False) as launch):
            task = asyncio.create_task(self.stage(newer, self.server()))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                self.assertTrue(stage.markerApplicable(old, self.base))
                self.assertFalse(await asyncio.wait_for(stage.applyStagedUpdate(old, self.base), 2))
                launch.assert_not_called()
            finally:
                release.set()
                await asyncio.wait_for(task, 15)
        self.assertFalse(stage.markerApplicable(old, self.base))


class ArchiveReadTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / 'release.7z'
        self.output = self.root / 'output'

    def write(self, mode='w', filters=None, name='big.bin'):
        data = b'large compressible member' * 180000
        with py7zr.SevenZipFile(self.archive, mode, filters=filters) as z:
            z.writestr(data, name)
            z.writestr(b'last member', name + '.txt')
        return data

    def test_bounded_blocks_on_solid_and_multiple_streams(self):
        # Append a second folder. The first uses plain LZMA2, the second py7zr's default filters.
        first = self.write(filters=[{'id': py7zr.FILTER_LZMA2}])
        second = self.write(mode='a', name='other.bin')
        seen = []
        native = SevenZipDecompressor.decompress

        def observe(decoder, fp, max_length=-1):
            if fp.tell() < self.archive.stat().st_size:
                seen.append((decoder.block_size, max_length, threading.get_ident()))
            return native(decoder, fp, max_length)

        with py7zr.SevenZipFile(self.archive, 'r') as z:
            self.assertEqual(z.archiveinfo().blocks, 2)
        with mock.patch.object(SevenZipDecompressor, 'decompress', observe):
            stage._extract(self.archive, self.output)
        for name, data in (('big.bin', first), ('other.bin', second)):
            self.assertEqual((self.output / name).read_bytes(), data)
            self.assertEqual((self.output / (name + '.txt')).read_bytes(), b'last member')
        # Exclude header decoding. Both large members require at least four bounded reads.
        chunks = [(size, n, thread) for size, n, thread in seen if n >= 1024**2]
        self.assertGreaterEqual(len(chunks), 8)
        self.assertTrue(all(size <= 32 * 1024 and n <= 1024**2 and thread == threading.get_ident()
                            for size, n, thread in chunks))

    def test_cancel_between_decoded_chunks_of_one_member(self):
        self.write()
        stop = threading.Event()
        native = SevenZipDecompressor.decompress
        def observe(decoder, fp, max_length=-1):
            data = native(decoder, fp, max_length)
            if len(data) >= 1024**2:
                stop.set()
            return data
        with mock.patch.object(SevenZipDecompressor, 'decompress', observe):
            with self.assertRaises(InterruptedError):
                stage._extract(self.archive, self.output, stop)
        self.assertTrue(stop.is_set())
        self.assertLess((self.output / 'big.bin').stat().st_size, 2 * 1024**2)
        self.assertFalse((self.output / 'big.bin.txt').exists())

    def test_small_solid_members_do_not_buffer_the_entire_incompressible_tail(self):
        tail = random.Random(14).randbytes(2 * 1024**2)
        with py7zr.SevenZipFile(self.archive, 'w', filters=[{'id': py7zr.FILTER_LZMA2}]) as z:
            for i in range(200):
                z.writestr(b'x' * 65, f'tiny{i}.txt')
            z.writestr(tail, 'tail.bin')
        positions = []
        native = SevenZipDecompressor.decompress

        def observe(decoder, fp, max_length=-1):
            output = native(decoder, fp, max_length)
            if max_length == 65:
                positions.append(decoder.consumed)
            return output

        with mock.patch.object(SevenZipDecompressor, 'decompress', observe):
            stage._extract(self.archive, self.output)
        self.assertEqual((self.output / 'tail.bin').read_bytes(), tail)
        self.assertGreaterEqual(len(positions), 200)
        self.assertLess(max(positions), 64 * 1024)

    def test_member_crc_still_checked(self):
        self.write(filters=[{'id': py7zr.FILTER_COPY}])
        with self.archive.open('r+b') as f:
            f.seek(32)
            first = f.read(1)
            f.seek(32)
            f.write(bytes([first[0] ^ 1]))
        with self.assertRaises(CrcError):
            stage._extract(self.archive, self.output)
