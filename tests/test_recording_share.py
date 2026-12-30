"""A saved range stays a range. No remote service, user library or clipboard is touched."""
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
from threading import Event
from unittest.mock import patch

from app.lol.recording_cloud import CloudError, Nextcloud
from app.lol.recording_review import Note
from app.lol.recording_share import Selection, ExportError
from app.lol import recording_share as sharing
from tests.test_recording_review import ReviewFixture


class LocalShareTests(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.add(name='my-game.mp4')
        self.game = self.item()
        self.note = self.library.change(self.game, None, Note(1225, 'a saved clip', end_ms=2135))
        self.selection = Selection(self.game, 6000, self.note)

    def test_full_video_must_still_be_the_reviewed_file(self):
        full = replace(self.selection, note=None)
        original = full.ready()
        self.assertEqual(original.path, self.game.clip.path)
        with original.open() as stream:
            self.assertTrue(stream.read().startswith(b'original'))
        original.path.write_bytes(b'another file')
        with self.assertRaises(ValueError):
            full.ready()
        with self.assertRaises(ValueError):
            with original.open():
                self.fail('Stale file was opened')

    def test_stale_unknown_invalid_and_point_notes_never_expand_to_whole_file(self):
        for note in [self.note, replace(self.note, end_ms=None), replace(self.note, end_ms=6001),
                     replace(self.note, id='f' * 32)]:
            with self.subTest(note=note.id), self.assertRaises(ValueError):
                replace(self.selection, note=note).ready()
        original = replace(self.selection, note=None).ready()
        with self.assertRaises(ValueError):
            self.selection.ready(original)
        self.library.change(self.game, self.note, None)
        with self.assertRaises(ValueError), patch.object(sharing, 'ffmpeg_path', return_value='test-encoder'):
            self.selection.export(self.root / 'out.mp4', False, Event())

    def test_export_enforces_exact_interval_no_overwrite_and_cancellation(self):
        target = self.root / 'out.mp4'
        cancelled = Event()
        with patch.object(sharing, 'ffmpeg_path', return_value='test-encoder'), \
                patch.object(sharing.subprocess, 'Popen') as factory:
            def run(args, **kw):
                self.assertEqual(kw['stdin'].name, str(self.game.clip.path))
                self.assertEqual(args[args.index('-i') + 1], 'fd:')
                self.assertEqual(args[args.index('-protocol_whitelist') + 1], 'fd')
                self.assertEqual(args[args.index('-ss') + 1], '1.225')
                self.assertEqual(args[args.index('-t') + 1], '0.910')
                self.assertIn('-an', args)
                self.assertNotIn('copy', args)
                self.assertNotIn(str(self.game.clip.path), args)
                Path(args[-1]).write_bytes(b'export')
                return factory.return_value

            factory.side_effect = run
            process = factory.return_value.__enter__.return_value
            process.returncode = 0
            cancelled.set()
            with self.assertRaises(InterruptedError):
                self.selection.export(target, True, cancelled)
            factory.assert_not_called()
            cancelled.clear()
            exported = self.selection.export(target, True, cancelled)
            self.assertEqual(self.selection.ready(exported).path.read_bytes(), b'export')
            with self.assertRaises(FileExistsError):
                self.selection.export(target, True, cancelled)
            with self.assertRaises(ValueError):
                self.selection.export(self.root / 'no.mov', True, cancelled)
            target.write_bytes(b'replaced')
            with self.assertRaises(ValueError):
                self.selection.ready(exported)
            self.assertEqual(factory.call_count, 1)

    def test_missing_encoder_and_partial_outputs_leave_source_and_destination_intact(self):
        path = self.root / 'no.mp4'
        with patch.object(sharing, 'ffmpeg_path', return_value=None), self.assertRaises(ExportError):
            self.selection.export(path, False, Event())
        with patch.object(sharing, 'ffmpeg_path', return_value='test-encoder'), \
                patch.object(sharing.subprocess, 'Popen') as proc:
            proc.return_value.__enter__.return_value.returncode = 2
            with self.assertRaises(ExportError):
                self.selection.export(path, False, Event())
        self.assertFalse(path.exists())
        self.assertFalse(list(self.root.glob('.seraphine-*')))
        self.assertEqual(self.library.review(self.game).notes, (self.note,))

    def test_recheck_an_open_descriptor_after_reading_before_sending_any_changed_bytes(self):
        video = replace(self.selection, note=None).ready()
        with video.open() as stream:
            self.assertEqual(video.read_block(stream, 3), b'ori')
            with video.path.open('ab') as editor:
                editor.write(b'edited')
            with self.assertRaises(ValueError):
                video.read_block(stream, 3)

    def test_linked_file_cannot_be_read_for_upload(self):
        original = replace(self.selection, note=None).ready()
        try:
            os.link(original.path, self.root / 'alias.mp4')
        except OSError:
            self.skipTest('No hard links')
        with self.assertRaises(ValueError):
            original.verify()


class Reply:
    def __init__(self, status, payload=None, stream=None):
        self.status, self.payload, self.stream = status, payload, stream
        self.received = bytearray()
        self.content = self

    async def iter_chunked(self, size):
        body = json.dumps(self.payload).encode()
        yield body[:10]
        yield body[10:]

    async def __aenter__(self):
        if self.stream and self.status == 201:
            async for part in self.stream:
                self.received.extend(part)
        return self

    async def __aexit__(self, *args):
        pass


class Cloud:
    def __init__(self, url='https://cloud.invalid/share/key', upload=201, status=100):
        self.data = {'url': url, 'id': 428, 'permissions': 1, 'share_type': 3}
        self.calls = []
        self.status = status
        self.upload = upload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    def put(self, url, **kwargs):
        self.calls.append(('PUT', url, kwargs))
        self.reply = Reply(self.upload, stream=kwargs['data'])
        return self.reply

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return Reply(200, {'ocs': {'meta': {'status': 'ok', 'statuscode': self.status}, 'data': self.data}})


class CloudShareTests(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.add(name='private-account-game.mp4')
        self.video = Selection(self.item(), 8000, None).ready()
        self.account = Nextcloud('https://cloud.invalid/services/', 'user@home', 'app-secret')

    def publish(self, cloud):
        self.names, self.progress = [], []
        with patch.object(Nextcloud, '_session', return_value=cloud):
            return asyncio.run(self.account.publish(
                self.video, link_password='link-password', prepared=self.names.append,
                progress=lambda n, total: self.progress.append((n, total))))

    def test_https_auth_does_not_reuse_client_tokens_or_system_proxies(self):
        for server in ('http://server.invalid', 'https://user:pwd@cloud.invalid', 'https://invalid/?token=1',
                       'https://cloud.invalid/#fragment', 'https://cloud.invalid/../admin', '//invalid',
                       'https://cloud.invalid\\@not.invalid', 'https://cloud.invalid/\n'):
            with self.subTest(server=server), self.assertRaises(ValueError):
                Nextcloud(server, 'user', 'secret')
        for user in ('', '.', '..', 'a:b', 'a/b', 'user\n'):
            with self.assertRaises(ValueError):
                replace(self.account, user_id=user)
        async def create_session():
            return self.account._session()

        with patch('app.lol.recording_cloud.aiohttp.ClientSession') as session:
            asyncio.run(create_session())
            options = session.call_args.kwargs
            self.assertIs(options['trust_env'], False)
            self.assertEqual(set(options['headers']), {'Authorization'})
            self.assertTrue(options['headers']['Authorization'].startswith('Basic '))
        self.assertNotIn('app-secret', repr(self.account))
        self.assertNotIn('user@home', repr(self.account))

    def test_upload_under_opaque_name_readonly_expiring_link_and_revoke_only_link(self):
        cloud = Cloud()
        link = self.publish(cloud)
        with patch.object(Nextcloud, '_session', return_value=cloud):
            asyncio.run(self.account.revoke(link))
        put, post, delete = cloud.calls
        self.assertEqual([call[0] for call in cloud.calls], ['PUT', 'POST', 'DELETE'])
        self.assertTrue(all(not call[2]['allow_redirects'] for call in cloud.calls))
        self.assertEqual(put[1], 'https://cloud.invalid/services/remote.php/dav/files/user%40home/' + link.filename)
        self.assertRegex(link.filename, r'^Seraphine-[0-9a-f]{24}\.mp4$')
        self.assertEqual(self.names, [link.filename])
        self.assertEqual(put[2]['headers']['If-None-Match'], '*')
        self.assertEqual(int(put[2]['headers']['Content-Length']), self.video.verify())
        self.assertEqual(cloud.reply.received, self.video.path.read_bytes())
        self.assertEqual(self.progress[-1], (len(cloud.reply.received),) * 2)
        self.assertEqual(post[2]['headers']['OCS-APIRequest'], 'true')
        self.assertEqual(post[2]['data'], {'permissions': '1', 'shareType': '3', 'path': '/' + link.filename,
                                          'expireDate': link.expires.isoformat(), 'password': 'link-password'})
        self.assertTrue(delete[1].endswith('/shares/428?format=json'))
        self.assertNotIn(link.url, repr(link))
        self.assertNotIn('private-account', str(cloud.calls))

    def test_failed_put_redirect_cross_origin_unsafe_permissions_and_failure_metadata(self):
        for upload in (204, 301, 401, 412):
            cloud = Cloud(upload=upload)
            with self.assertRaises(CloudError):
                self.publish(cloud)
            self.assertEqual([c[0] for c in cloud.calls], ['PUT'])
        for cloud in (Cloud(url='https://unrelated.invalid/path'), Cloud(url='file:///secret'),
                      Cloud(status=403), Cloud(url='https://user@cloud.invalid/path')):
            with self.assertRaises(CloudError):
                self.publish(cloud)
        for key, value in (('permissions', 31), ('share_type', '0'), ('id', '../files')):
            cloud = Cloud()
            cloud.data[key] = value
            with self.assertRaises(CloudError):
                self.publish(cloud)

    def test_changed_block_never_reaches_cloud_or_creates_a_share(self):
        cloud = Cloud()
        read = type(self.video).read_block

        def change(video, stream, size):
            with video.path.open('ab') as editor:
                editor.write(b'edited')
            return read(video, stream, size)

        with patch.object(type(self.video), 'read_block', change), self.assertRaises(CloudError):
            self.publish(cloud)
        self.assertEqual([call[0] for call in cloud.calls], ['PUT'])
        self.assertEqual(cloud.reply.received, b'')

    def test_stale_source_stops_before_creating_a_session(self):
        self.video.path.write_bytes(b'replaced')
        with self.assertRaises(CloudError):
            self.publish(Cloud())
        self.assertEqual(self.names, [])
