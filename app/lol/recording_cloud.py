"""Opt-in uploads to the player's own Nextcloud. Credentials live only in the open dialog."""
import asyncio
from dataclasses import dataclass, field
from datetime import date, timedelta
import json
import re
import secrets
from urllib.parse import quote, urlsplit

import aiohttp

from .recordings import _disk


_SHARES = '/ocs/v2.php/apps/files_sharing/api/v1/shares'
_RESPONSE_LIMIT = 256 * 1024
_LINK_TIMEOUT = 30


class CloudError(RuntimeError):
    """Deliberately contains no response body, credentials, local path or public URL."""


def _https(value):
    if (not value.isascii() or not value.isprintable() or any(c in value for c in '\\?#@ ')
            or re.search(r'%(?![0-9a-fA-F]{2})', value)):
        raise ValueError('Invalid address')
    parts = urlsplit(value)
    if (parts.scheme != 'https' or not parts.hostname or parts.port == 0
            or any(p in ('.', '..') for p in parts.path.split('/'))):
        raise ValueError('Invalid address')
    return parts


@dataclass(frozen=True)
class PublicLink:
    url: str = field(repr=False)
    share_id: str
    filename: str
    expires: date


@dataclass(frozen=True)
class Nextcloud:
    server: str
    user_id: str = field(repr=False)
    app_password: str = field(repr=False)

    def __post_init__(self):
        parts = _https(self.server)
        if ('%' in parts.path or '//' in parts.path or not self.user_id or self.user_id in ('.', '..')
                or not self.user_id.isprintable() or re.search(r'[/\\:]', self.user_id)
                or not self.app_password or not self.app_password.isprintable()):
            raise ValueError('Invalid account')

    def _session(self):
        # No shared cookies, client tokens, .netrc credentials, proxies or redirects.
        return aiohttp.ClientSession(
            headers={'Authorization': aiohttp.encode_basic_auth(self.user_id, self.app_password, 'utf-8')},
            cookie_jar=aiohttp.DummyCookieJar(), trust_env=False,
            timeout=aiohttp.ClientTimeout(total=3600, sock_connect=20, sock_read=90))

    async def _share(self, session, method, suffix, data=None):
        url = self.server.rstrip('/') + _SHARES + suffix + '?format=json'
        async with session.request(method, url, data=data, allow_redirects=False,
                                   headers={'OCS-APIRequest': 'true', 'Accept': 'application/json'}) as reply:
            if reply.status not in (200, 201):
                raise CloudError
            body = bytearray()
            async for part in reply.content.iter_chunked(16384):
                body.extend(part)
                if len(body) > _RESPONSE_LIMIT:
                    raise CloudError
            ocs = json.loads(body)['ocs']
            if ocs['meta']['status'] != 'ok' or str(ocs['meta']['statuscode']) not in ('100', '200'):
                raise CloudError
            return ocs.get('data')

    async def publish(self, video, *, link_password, progress, prepared, creating=None):
        """Upload under a fresh neutral name. Only share a verified, newly created file."""
        try:
            size = await _disk(video.verify)
            filename = 'Seraphine-' + secrets.token_hex(12) + video.path.suffix.lower()
            url = self.server.rstrip('/') + '/remote.php/dav/files/' + quote(self.user_id, safe='') + '/' + filename
            headers = {'If-None-Match': '*', 'Content-Type': 'application/octet-stream', 'Content-Length': str(size)}
            prepared(filename)
            async with self._session() as session:
                with video.open() as stream:
                    sent = 0

                    async def blocks():
                        nonlocal sent
                        while sent < size:
                            block = await _disk(video.read_block, stream, min(1024 * 1024, size - sent))
                            if not block:
                                raise CloudError
                            sent += len(block)
                            yield block
                            progress(sent, size)

                    async with session.put(url, data=blocks(), headers=headers, allow_redirects=False) as reply:
                        if reply.status != 201 or sent != size:
                            raise CloudError
                await _disk(video.verify)
                expires = date.today() + timedelta(days=7)
                form = {'path': '/' + filename, 'shareType': '3', 'permissions': '1', 'expireDate': expires.isoformat()}
                if link_password:
                    form['password'] = link_password
                # Once sent, the request may take effect even if the connection
                # drops. Do not present cancellation as a way to revoke a link.
                if creating is not None:
                    creating()
                async with asyncio.timeout(_LINK_TIMEOUT):
                    data = await self._share(session, 'POST', '', form)
                public = data['url']
                link_id = str(data['id'])
                addr = _https(public)
                if (addr.netloc.lower() != urlsplit(self.server).netloc.lower() or not addr.path.strip('/')
                        or not re.fullmatch('[1-9][0-9]{0,18}', link_id)
                        or str(data.get('permissions', 1)) != '1' or str(data.get('share_type', 3)) != '3'):
                    raise CloudError
                return PublicLink(public, link_id, filename, expires)
        except Exception:
            raise CloudError from None

    async def revoke(self, link):
        """Only revoke the public link. Leave the owner's copy untouched."""
        if not re.fullmatch('[1-9][0-9]{0,18}', link.share_id):
            raise ValueError('Invalid link ID')
        try:
            async with self._session() as session, asyncio.timeout(_LINK_TIMEOUT):
                await self._share(session, 'DELETE', '/' + link.share_id)
        except Exception:
            raise CloudError from None
