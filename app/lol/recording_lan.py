"""Short-lived, explicitly started download of one verified file on a selected private subnet."""
import asyncio
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
import re
import secrets
import socket

import psutil
from aiohttp import web

from .recordings import _disk


_PRIVATE = tuple(IPv4Network(value) for value in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
_LIFETIME = 600
_BLOCK = 256 * 1024


def _interfaces():
    active = psutil.net_if_stats()
    available = {}
    for name, entries in psutil.net_if_addrs().items():
        if name not in active or not active[name].isup:
            continue
        for entry in entries:
            if entry.family != socket.AF_INET or not entry.netmask or entry.ptp:
                continue
            try:
                local = IPv4Interface((entry.address, entry.netmask))
            except ValueError:
                continue
            group = local.network
            if (group.prefixlen > 30 or local.ip in (group.network_address, group.broadcast_address)
                    or not any(group.subnet_of(block) for block in _PRIVATE)):
                continue
            # The same IP on two different networks is ambiguous.
            address = str(local.ip)
            available[address] = group if address not in available else None
    return {ip: network for ip, network in available.items() if network is not None}


def addresses():
    return tuple(sorted(_interfaces(), key=IPv4Address))


def _range(value, size):
    if value is None:
        return 0, size
    match = re.fullmatch(r'bytes=([0-9]{0,20})-([0-9]{0,20})', value)
    if match:
        first, last = match.groups()
        start = int(first) if first else max(0, size - int(last or 0))
        end = min(size, int(last) + 1) if first and last else size
        if 0 <= start < end:
            return start, end
    raise web.HTTPRequestRangeNotSatisfiable(headers={'Content-Range': f'bytes */{size}'})


class _Share:
    def __init__(self, video, address, network):
        self._video = video
        self._address = address
        self._network = network
        self._path = '/' + secrets.token_urlsafe(32) + '/video' + video.path.suffix.lower()
        self._host = None
        self._active = set()
        self._closing = self._timer = None
        self._deadline = asyncio.get_running_loop().time() + _LIFETIME
        app = web.Application(client_max_size=1024)
        app.router.add_get(self._path, self._download)
        self._runner = web.AppRunner(app, access_log=None, keepalive_timeout=5, shutdown_timeout=1)

    @property
    def url(self):
        return 'http://' + self._host + self._path

    async def start(self):
        await self._runner.setup()
        try:
            site = web.TCPSite(self._runner, self._address, 0, backlog=8, reuse_address=False)
            await site.start()
            (bound,) = self._runner.addresses
            if bound[0] != self._address:
                raise OSError('Unexpected listener address')
            self._host = self._address + ':' + str(bound[1])
            self._timer = asyncio.get_running_loop().call_at(self._deadline, self._stop)
        except BaseException:
            await self.close()
            raise

    def _stop(self):
        if not self._closing:
            self._host = None
            if self._timer:
                self._timer.cancel()
            for transport in tuple(self._active):
                transport.abort()
            self._closing = asyncio.create_task(self._runner.cleanup())
        return self._closing

    async def close(self):
        await asyncio.shield(self._stop())

    async def _download(self, request):
        transport = request.transport
        peer = transport.get_extra_info('peername') if transport else None
        if (not self._host or not peer or IPv4Address(peer[0]) not in self._network
                or request.headers.getall('Host', []) != [self._host]
                or request.raw_path != self._path or request.can_read_body
                or asyncio.get_running_loop().time() >= self._deadline):
            raise web.HTTPNotFound()
        if len(self._active) >= 3:
            raise web.HTTPServiceUnavailable()
        self._active.add(transport)
        response = None
        try:
            # A changed interface must never extend access to another network.
            if (await _disk(_interfaces)).get(self._address) != self._network:
                raise web.HTTPNotFound()
            video = self._video
            size = await _disk(video.verify)
            ranges = request.headers.getall('Range', [])
            start, end = _range(','.join(ranges) if ranges else None, size)
            headers = {'Cache-Control': 'private, no-store', 'Accept-Ranges': 'bytes',
                       'Content-Length': str(end - start), 'Content-Type': 'application/octet-stream',
                       'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff',
                       'Content-Disposition': 'attachment; filename="video' + video.path.suffix.lower() + '"'}
            if ranges:
                headers['Content-Range'] = f'bytes {start}-{end - 1}/{size}'
            response = web.StreamResponse(status=206 if ranges else 200, headers=headers)
            response.force_close()
            with video.open() as stream:
                stream.seek(start)
                await response.prepare(request)
                remaining = 0 if request.method == 'HEAD' else end - start
                while remaining:
                    block = await _disk(video.read_block, stream, min(remaining, _BLOCK))
                    if not block or self._closing:
                        raise OSError('Download stopped')
                    await response.write(block)
                    remaining -= len(block)
                await response.write_eof()
            return response
        except (OSError, ValueError):
            if response is None or not response.prepared:
                raise web.HTTPNotFound() from None
            transport.abort()
            return response
        finally:
            self._active.discard(transport)


async def start_share(video, address):
    network = (await _disk(_interfaces)).get(address)
    if not network:
        raise ValueError('Choose a current private LAN address')
    if not await _disk(video.verify):
        raise ValueError('Empty video')
    share = _Share(video, address, network)
    await share.start()
    return share
