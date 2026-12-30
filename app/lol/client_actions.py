"""User-requested actions on the connected League client.

The paths and response fields match League Akari v1.5.1's chat, mission and
event-hub adapters. Each dialog owns a snapshot of the app's loopback session.
A write is sent at most once and only after rechecking the active account.
"""

import asyncio
from dataclasses import dataclass
import re
from typing import Literal

import aiohttp


_SUMMONER = '/lol-summoner/v1/current-summoner'
_FRIENDS = '/lol-chat/v1/friends'
_GROUPS = '/lol-chat/v1/friend-groups'
_MISSIONS = '/lol-missions/v1/missions'
_EVENTS = '/lol-event-hub/v1/events'
_HISTORY = '/lol-match-history/v1/products/lol'
_RECENT_COUNT = 20
_ID = re.compile(r'[A-Za-z0-9_.:@~-]{1,200}\Z', re.ASCII)
_WRITE_ERRORS = (aiohttp.ClientError, TimeoutError, OSError)


class ClientToolsError(Exception):
    """Client response could not be used, without the request or its headers."""


class ClientChanged(ClientToolsError):
    """The connection or the signed-in account changed."""


class ClientRejected(ClientToolsError):
    """The client returned an unsuccessful HTTP status."""

    def __init__(self, status):
        self.status = status
        super().__init__(status)


@dataclass(frozen=True)
class Choice:
    key: str
    label: str


@dataclass(frozen=True)
class Reward:
    kind: Literal['mission', 'event']
    key: str
    name: str
    choices: tuple[Choice, ...]
    minimum: int
    maximum: int


@dataclass(frozen=True)
class Friend:
    key: str
    puuid: str
    name: str
    group: str
    latest: int | None = None


@dataclass(frozen=True)
class FriendList:
    entries: tuple[Friend, ...]
    # None means that no match data was available. A short count is a partial sample.
    recent_games: int | None


@dataclass(frozen=True)
class RewardList:
    entries: tuple[Reward, ...]
    incomplete: bool


@dataclass(frozen=True)
class ActionResult:
    name: str
    status: Literal['ok', 'changed', 'failed', 'unconfirmed']


def _identifier(value):
    return value if isinstance(value, str) and _ID.fullmatch(value) and value not in ('.', '..') else ''


def _label(value):
    return ' '.join(value.split())[:160] if isinstance(value, str) else ''


def _rows(value):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ClientToolsError
    return value


def _flagged(row):
    return any(row.get(flag) is True for flag in ('requiresPurchase', 'locked', 'premiumReward'))


def _unique_by_key(entries):
    result = {}
    duplicate = set()
    for entry in entries:
        key = (entry.kind, entry.key) if isinstance(entry, Reward) else entry.key
        if key in result:
            duplicate.add(key)
        else:
            result[key] = entry
    return tuple(value for key, value in result.items() if key not in duplicate)


def _missions(rows):
    offerings = []
    for row in _rows(rows):
        if row.get('status') != 'SELECT_REWARDS':
            continue
        key = _identifier(row.get('id'))
        name = _label(row.get('title')) or _label(row.get('description'))
        metadata = row.get('metadata')
        pack = metadata.get('npeRewardPack') if isinstance(metadata, dict) else None
        if not key or not name or _flagged(row) or isinstance(pack, dict) and _flagged(pack):
            continue
        rewards = row.get('rewards')
        if not isinstance(rewards, list):
            continue
        groups = {}
        excluded = set()
        for reward in rewards:
            if not isinstance(reward, dict):
                groups = {}
                break
            group = _identifier(reward.get('rewardGroup'))
            title = _label(reward.get('description'))
            if not group or not title:
                groups = {}
                break
            if reward.get('rewardFulfilled') or reward.get('rewardGroupSelected') or _flagged(reward):
                excluded.add(group)
                continue
            groups.setdefault(group, []).append(title)
        # A reward group can contain several items. Submit each group only once.
        choices = tuple(Choice(group, ' · '.join(labels)) for group, labels in groups.items()
                        if group not in excluded)
        strategy = row.get('rewardStrategy')
        if not isinstance(strategy, dict):
            continue
        low, high = strategy.get('selectMinGroupCount'), strategy.get('selectMaxGroupCount')
        if type(low) is not int or type(high) is not int or not 1 <= low <= high:
            continue
        if low <= len(choices):
            offerings.append(Reward('mission', key, name, choices, low, min(high, len(choices))))
    return _unique_by_key(offerings)


def _event_meta(rows):
    result = {}
    seen = set()
    for row in _rows(rows):
        key = _identifier(row.get('eventId'))
        info = row.get('eventInfo')
        if not key or not isinstance(info, dict):
            continue
        if key in seen:
            result.pop(key, None)
            continue
        seen.add(key)
        name, count = _label(info.get('eventName')), info.get('unclaimedRewardCount')
        if name and type(count) is int and count > 0:
            result[key] = name, count
    return result


def _event(key, title, count, items):
    choices = []
    for row in items:
        options = _rows(row.get('rewardOptions'))
        available = [option for option in options
                     if option.get('state') == 'Unselected' and option.get('selected') is False]
        if len(available) > 1:
            # Claim-all makes no provision for previewing which alternative it picks.
            return None
        if available:
            option = available[0]
            reward = _identifier(option.get('rewardGroupId'))
            name = _label(option.get('rewardName'))
            if not reward or not name or _flagged(option) or _flagged(row):
                return None
            choices.append(Choice(reward, name))
    if len(choices) != count:
        return None
    return Reward('event', key, title, tuple(choices), count, count)


def _friends(rows, groups):
    entries = []
    for row in _rows(rows):
        key, puuid = _identifier(row.get('id')), _identifier(row.get('puuid'))
        name = _label(row.get('gameName')) or _label(row.get('name'))
        tag = _label(row.get('gameTag'))
        group_id = row.get('groupId')
        group = _label(row.get('displayGroupName')) or (groups.get(group_id, '') if type(group_id) is int else '')
        if key and puuid and name:
            entries.append(Friend(key, puuid, name + ('#' + tag if tag else ''), group))
    return tuple(sorted(_unique_by_key(entries), key=lambda friend: friend.name.casefold()))


def _shared_game(game, owner):
    """Only use a roster that explicitly includes the current player's PUUID."""
    identities = game.get('participantIdentities')
    if not isinstance(identities, list):
        return None
    puuids = set()
    for row in identities:
        player = row.get('player') if isinstance(row, dict) else None
        puuid = _identifier(player.get('puuid')) if isinstance(player, dict) else ''
        if puuid:
            puuids.add(puuid)
    stamp = game.get('gameCreation')
    if owner in puuids and len(puuids) > 1 and type(stamp) is int and 0 < stamp <= 253402300799999:
        return puuids - {owner}, stamp
    return None


async def _send_once(request, handler):
    """Prevent aiohttp from replaying PUT and DELETE after a lost response."""
    try:
        return await handler(request)
    except (aiohttp.ClientOSError, aiohttp.ServerDisconnectedError):
        # The client may have acted already. Surface an ordinary connection
        # failure to _write without triggering aiohttp's transparent retry.
        raise aiohttp.ClientConnectionError from None


class ClientActions:
    def __init__(self, client):
        self.client = client
        self.session = client.lcuSess
        self.account = None

    def _check_connection(self):
        if (self.session is None or self.session.closed or self.client.lcuSess is not self.session):
            raise ClientChanged

    async def _request(self, method, path, *, params=None, body=None):
        self._check_connection()
        # lcuSess belongs to the connector's existing app-owned 127.0.0.1 session.
        # Do not forward LCU credentials to a redirected route or another origin.
        try:
            async with self.session.request(method, path, params=params, json=body,
                                            ssl=False, allow_redirects=False,
                                            middlewares=None if method == 'GET' else (_send_once,)) as response:
                if not 200 <= response.status < 300:
                    raise ClientRejected(response.status)
                if method == 'GET':
                    try:
                        return await response.json()
                    except ValueError:
                        raise ClientToolsError from None
                await response.read()
        except RuntimeError:
            self._check_connection()
            raise

    async def _same_account(self):
        row = await self._request('GET', _SUMMONER)
        puuid = _identifier(row.get('puuid')) if isinstance(row, dict) else ''
        self._check_connection()
        if not puuid or self.account is not None and puuid != self.account:
            raise ClientChanged
        self.account = puuid

    async def _groups(self):
        try:
            rows = _rows(await self._request('GET', _GROUPS))
        except (ClientToolsError, *_WRITE_ERRORS):
            return {}
        return {row['id']: _label(row.get('name')) for row in rows if type(row.get('id')) is int}

    async def _recent(self):
        try:
            data = await self._request('GET', f'{_HISTORY}/{self.account}/matches',
                                       params={'begIndex': 0, 'endIndex': _RECENT_COUNT - 1})
            page = data.get('games') if isinstance(data, dict) else None
            games = _rows(page.get('games') if isinstance(page, dict) else None)[:_RECENT_COUNT]
        except (ClientToolsError, *_WRITE_ERRORS):
            return {}, None
        latest, seen, read = {}, set(), 0
        for game in games:
            game_id = game.get('gameId')
            if type(game_id) is not int or game_id <= 0 or game_id in seen:
                continue
            seen.add(game_id)
            shared = _shared_game(game, self.account)
            if shared is None:
                try:
                    self._check_connection()
                    detail = await self.client.getGameDetailByGameIdQuietly(game_id)
                    self._check_connection()
                except (ClientToolsError, *_WRITE_ERRORS):
                    break
                if isinstance(detail, dict) and detail.get('gameId') == game_id:
                    shared = _shared_game(detail, self.account)
            if shared is not None:
                read += 1
                players, stamp = shared
                for puuid in players:
                    latest[puuid] = max(stamp, latest.get(puuid, 0))
        return latest, read if read or not games else None

    async def friends(self, *, include_recent=False):
        await self._same_account()
        rows = await self._request('GET', _FRIENDS)
        groups = await self._groups()
        entries = _friends(rows, groups)
        recent_games = None
        if include_recent and entries:
            try:
                async with asyncio.timeout(10):
                    latest, recent_games = await self._recent()
            except TimeoutError:
                latest = {}
            entries = tuple(Friend(f.key, f.puuid, f.name, f.group, latest.get(f.puuid)) for f in entries)
        await self._same_account()
        return FriendList(entries, recent_games)

    async def _event_offering(self, key, title, count):
        track = f'{_EVENTS}/{key}/reward-track'
        items = _rows(await self._request('GET', f'{track}/items'))
        extras = _rows(await self._request('GET', f'{track}/bonus-items'))
        return _event(key, title, count, items + extras)

    async def rewards(self):
        await self._same_account()
        entries = []
        incomplete = False
        try:
            entries.extend(_missions(await self._request('GET', _MISSIONS)))
        except (ClientToolsError, *_WRITE_ERRORS):
            incomplete = True
        try:
            events = _event_meta(await self._request('GET', _EVENTS))
        except (ClientToolsError, *_WRITE_ERRORS):
            events = {}
            incomplete = True
        for key, (title, count) in events.items():
            try:
                entry = await self._event_offering(key, title, count)
            except (ClientToolsError, *_WRITE_ERRORS):
                entry = None
                incomplete = True
            if entry is not None:
                entries.append(entry)
            else:
                incomplete = True
        await self._same_account()
        return RewardList(tuple(entries), incomplete)

    async def _write(self, method, path, name, body=None, *, keep_going=lambda: True):
        try:
            await self._same_account()
        except ClientChanged:
            return ActionResult(name, 'changed')
        except (ClientToolsError, *_WRITE_ERRORS):
            return ActionResult(name, 'failed')
        if not keep_going():
            return ActionResult(name, 'changed')
        try:
            await self._request(method, path, body=body)
        except ClientRejected as error:
            return ActionResult(name, 'unconfirmed' if error.status >= 500 else 'failed')
        except (ClientChanged, *_WRITE_ERRORS):
            # The client may have applied the action before the connection dropped.
            return ActionResult(name, 'unconfirmed')
        return ActionResult(name, 'ok')

    async def claim(self, entry, choices, *, keep_going=lambda: True):
        if self.account is None:
            return ActionResult(entry.name, 'changed')
        try:
            await self._same_account()
            if entry.kind == 'mission':
                entries = _missions(await self._request('GET', _MISSIONS))
                actual = next((item for item in entries if item.key == entry.key), None)
            elif entry.kind == 'event':
                events = _event_meta(await self._request('GET', _EVENTS))
                meta = events.get(entry.key)
                actual = await self._event_offering(entry.key, *meta) if meta else None
            else:
                raise ValueError('Unknown reward kind')
        except ClientChanged:
            return ActionResult(entry.name, 'changed')
        except (ClientToolsError, *_WRITE_ERRORS):
            return ActionResult(entry.name, 'failed')
        if actual != entry:
            return ActionResult(entry.name, 'changed')
        if entry.kind == 'event':
            if choices:
                raise ValueError('Event rewards are claimed as a group')
            return await self._write('POST', f'{_EVENTS}/{entry.key}/reward-track/claim-all', entry.name,
                                     keep_going=keep_going)
        wanted = set(choices)
        if (len(wanted) != len(choices) or not entry.minimum <= len(wanted) <= entry.maximum
                or not wanted <= {option.key for option in entry.choices}):
            raise ValueError('Invalid reward choice')
        return await self._write('PUT', f'/lol-missions/v1/player/{entry.key}', entry.name,
                                 {'rewardGroups': list(choices)}, keep_going=keep_going)

    async def remove_friends(self, selected, keep_going=lambda: True):
        if not selected or self.account is None:
            return tuple(ActionResult(friend.name, 'changed') for friend in selected)
        try:
            await self._same_account()
            current = {friend.key: friend for friend in _friends(await self._request('GET', _FRIENDS), {})}
        except ClientChanged:
            return tuple(ActionResult(friend.name, 'changed') for friend in selected)
        except (ClientToolsError, *_WRITE_ERRORS):
            return tuple(ActionResult(friend.name, 'failed') for friend in selected)
        results = []
        selected = _unique_by_key(selected)
        for index, friend in enumerate(selected):
            if not keep_going():
                results.extend(ActionResult(remaining.name, 'changed') for remaining in selected[index:])
                break
            latest = current.get(friend.key)
            if latest is None or latest.puuid != friend.puuid:
                results.append(ActionResult(friend.name, 'changed'))
                continue
            result = await self._write('DELETE', f'{_FRIENDS}/{latest.key}', friend.name, keep_going=keep_going)
            results.append(result)
            if result.status == 'unconfirmed':
                # Changes made before a lost reply remain listed. Require a refresh
                # and a new preview before proceeding with the remaining selections.
                results.extend(ActionResult(remaining.name, 'changed')
                               for remaining in selected[index + 1:])
                break
        return tuple(results)
