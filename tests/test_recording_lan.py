"""Use only loopback sockets and temporary recordings. No LAN invitation or clipboard is needed."""
import asyncio
from ipaddress import IPv4Network
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

import aiohttp

from app.lol import recording_lan as lan
from app.lol.recording_library import _identity, _stamp
from app.lol.recording_share import Video


HOST = '127.0.0.1'
SUBNET = IPv4Network('127.0.0.0/8')


class AddressTest(unittest.TestCase):
    def test_only_unambiguous_up_private_subnets_are_offered(self):
        def entry(ip, mask='255.255.255.0', ptp=None):
            return Row(address=ip, family=socket.AF_INET, netmask=mask, ptp=ptp)

        rows = {
            'active': [entry(ip) for ip in (
                '10.0.2.3', '192.168.1.71', '172.20.1.2', '172.32.1.2', '8.8.8.8',
                '169.254.1.2', HOST, '192.168.1.255', '192.168.1.0', 'not-an-address')],
            'down': [entry('192.168.1.29')],
            'missing': [entry('192.168.1.19')],
            'other': [entry('10.0.2.3'), entry('10.2.4.5', '128.0.0.0'), entry('10.1.2.3', None),
                      entry('10.4.4.2', ptp='10.4.4.1'), entry('10.6.0.1', '255.255.255.255')],
        }
        stats = {key: Row(isup=key != 'down') for key in rows if key != 'missing'}
        with patch.object(lan.psutil, 'net_if_addrs', return_value=rows), \
                patch.object(lan.psutil, 'net_if_stats', return_value=stats):
            self.assertEqual(lan.addresses(), ('172.20.1.2', '192.168.1.71'))


class DownloadTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = folder / 'private-match-title.mp4'
        self.data = bytes(range(256)) * 2057
        self.path.write_bytes(self.data)
        self.video = Video(self.path, _identity(_stamp(self.path)))
        self.networks = self.enterContext(patch.object(lan, '_interfaces', return_value={HOST: SUBNET}))
        self.client = await self.enterAsyncContext(
            aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=4)))

    async def share(self):
        result = await lan.start_share(self.video, HOST)
        self.addAsyncCleanup(result.close)
        return result

    async def test_file_only_download_and_head(self):
        share = await self.share()
        self.assertTrue(share.url.startswith('http://127.0.0.1:'))
        self.assertNotIn('private-match-title', share.url)
        async with self.client.head(share.url) as head:
            self.assertEqual(head.status, 200)
            self.assertEqual(head.content_length, len(self.data))
            self.assertEqual(await head.read(), b'')
            self.assertNotIn('private-match-title', str(head.headers))
            self.assertIn('no-store', head.headers['Cache-Control'])
        async with self.client.get(share.url) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(await response.read(), self.data)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    async def test_only_one_requested_byte_range_and_no_read_past_end(self):
        share = await self.share()
        for value, expected in [('5-8', self.data[5:9]), ('-9', self.data[-9:]),
                                ('526590-', self.data[526590:]), ('526590-999999', self.data[526590:])]:
            async with self.client.get(share.url, headers={'Range': 'bytes=' + value}) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(await response.read(), expected)
                self.assertTrue(response.headers['Content-Range'].endswith('/' + str(len(self.data))))
        for value in ('bytes=10-1', 'bytes=1-4,8-10', 'bytes=-0', 'bytes=-', 'bytes=999999-', 'items=1-9'):
            async with self.client.get(share.url, headers={'Range': value}) as response:
                self.assertEqual(response.status, 416)
                self.assertEqual(response.headers['Content-Range'], f'bytes */{len(self.data)}')

    async def test_secret_path_and_selected_host_required_and_no_upload(self):
        share = await self.share()
        origin = share.url.partition('/video')[0].rsplit('/', 1)[0]
        for path in [origin, origin + '/video.mp4', share.url + '?name=a', share.url + 'x']:
            async with self.client.get(path) as reply:
                self.assertEqual(reply.status, 404)
        async with self.client.get(share.url, headers={'Host': 'example.invalid'}) as reply:
            self.assertEqual(reply.status, 404)
        async with self.client.post(share.url, data=b'no') as reply:
            self.assertEqual(reply.status, 405)
        self.assertEqual(self.path.read_bytes(), self.data)

    async def test_refuses_unlisted_address_replaced_file_and_changed_subnet(self):
        with self.assertRaises(ValueError):
            await lan.start_share(self.video, '0.0.0.0')
        share = await self.share()
        self.networks.return_value = {}
        async with self.client.get(share.url) as reply:
            self.assertEqual(reply.status, 404)
        self.networks.return_value = {HOST: SUBNET}
        self.path.write_bytes(b'not the selected file')
        async with self.client.get(share.url) as reply:
            self.assertEqual(reply.status, 404)
        with self.assertRaises(ValueError):
            await lan.start_share(self.video, HOST)

    async def test_session_closes_and_urls_are_not_reused(self):
        a, b = await self.share(), await self.share()
        url = a.url
        self.assertNotEqual(url.rsplit('/', 2)[1], b.url.rsplit('/', 2)[1])
        await asyncio.gather(a.close(), a.close())
        with self.assertRaises(aiohttp.ClientConnectionError):
            await self.client.get(url)
        async with self.client.head(b.url) as reply:
            self.assertEqual(reply.status, 200)

    async def test_modified_block_is_discarded_before_network_write(self):
        share = await self.share()
        read = Video.read_block
        seen = []

        def change(video, stream, size):
            seen.append(stream.tell())
            with video.path.open('ab') as editor:
                editor.write(b'edited')
            return read(video, stream, size)

        with patch.object(Video, 'read_block', change):
            with self.assertRaises((aiohttp.ClientPayloadError, aiohttp.ClientConnectionError)):
                async with self.client.get(share.url) as response:
                    await response.read()
        self.assertEqual(seen, [0])

    async def test_link_expires_even_without_a_qt_window(self):
        with patch.object(lan, '_LIFETIME', .15):
            share = await self.share()
        url = share.url
        await asyncio.sleep(.25)
        with self.assertRaises(aiohttp.ClientConnectionError):
            await self.client.get(url)
