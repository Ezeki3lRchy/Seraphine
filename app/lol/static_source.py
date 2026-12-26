"""
Game data without a League client: the item, spell, rune, queue, champion and augment
tables and the icons that the client serves while it runs, read from the Community Dragon
mirror of the client's files.

    await ensureLoaded()      -> static_source.manager is a connector.JsonManager
    await downloadIcon(a, p)  -> the icon of game asset path `a` is in the file `p`

The seven table files are kept in <config_dir()>/static/<locale>/ next to their etag
(<name>.etag). A copy younger than MAX_AGE is used without a request; an older one is
asked again with If-None-Match, and a 304 answer keeps it for another MAX_AGE. When the
mirror cannot be reached the saved copy is used; without one StaticDataError is raised.
An answer is saved only after the manager was built from it. An answer of another shape
than the manager reads counts as no answer and is not saved. When a load fails because a
file could not be fetched, the answers of the other files are kept in memory and the next
load asks the mirror only for the missing files. A 304 answer for a copy that clearCache()
deleted while the request was running counts as a file that could not be fetched.
Importing this module makes no request and creates no file or folder.
"""
import asyncio
import json
import os
import shutil
import time

import aiohttp

from app.common.config import cfg
from app.common.logger import logger
from app.common.platform import config_dir

TAG = "StaticSource"

BASE = "https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/"
FILES = ('items.json', 'summoner-spells.json', 'perks.json', 'perkstyles.json',
         'queues.json', 'champion-summary.json', 'cherry-augments.json')
# interface language (QLocale name) -> folder of the mirror; any other language: 'default'
LOCALES = {'zh_CN': 'zh_cn', 'ja_JP': 'ja_jp', 'ko_KR': 'ko_kr', 'fr_FR': 'fr_fr'}
ASSET_PREFIX = '/lol-game-data/assets/'
# seconds a request to the mirror may take
TIMEOUT = 12
# seconds a saved copy is used without asking the mirror
MAX_AGE = 24 * 3600
# icon downloads running at the same time
MAX_DOWNLOADS = 8
# The queues the manager holds, with their map: queues.json of the mirror has no mapId.
# These are the queues opgg_source.GAME_TYPES can give, plus 430, 480, 490, 720, 900, 1710
QUEUE_MAPS = {400: 11, 420: 11, 430: 11, 440: 11, 450: 12, 480: 11, 490: 11, 700: 11,
              710: 11, 720: 12, 870: 11, 900: 11, 1300: 21, 1700: 30, 1710: 30, 1900: 11,
              2400: 12, 2450: 12}
# champion-summary.json repeats champion names under ids from 60001 on
MAX_CHAMPION_ID = 10000
# what building the manager raises when a table file has another shape than it reads
SHAPE_ERRORS = (LookupError, TypeError, AttributeError)

# a connector.JsonManager built from the mirror, None until ensureLoaded() succeeded
manager = None

# (locale, file name) -> (parsed content, body, etag): the answers of a load that failed
# because another file could not be fetched, until a manager is built from them
_held = {}
# key -> (task, callers) of the work in flight: 'load' and the target paths of icon downloads
_pending = {}
# the session of the icon downloads in flight, closed when the last one ends
_session = None
# (event loop, its semaphore of MAX_DOWNLOADS)
_slots = None


class StaticDataError(Exception):
    """The game data could not be read from the mirror and no saved copy exists, or an icon
    request failed; its text is the cause's type name or the HTTP status"""


def assetUrl(assetPath):
    """
    The mirror's URL of a game asset path ('/lol-game-data/assets/...'): that prefix is
    dropped and the rest, in lower case, is appended to the 'default' folder
    """
    if not assetPath.startswith(ASSET_PREFIX):
        raise ValueError("not a game asset path")
    return BASE + 'default/' + assetPath[len(ASSET_PREFIX):].lower()


def _locale():
    """the mirror folder of the interface language ("Auto" resolves to the system language)"""
    return LOCALES.get(cfg.language.value.locale().name(), 'default')


def _folder(locale):
    return os.path.join(config_dir(), 'static', locale)


def _newSession():
    """a session for requests to the mirror"""
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT))


async def _shared(key, start):
    """
    Runs start() once for all callers that ask for `key` at the same time and gives each
    its result or its exception. The work is cancelled when its last caller leaves
    """
    task, callers = _pending.get(key, (None, 0))
    if task is None:
        task = asyncio.ensure_future(start())
    _pending[key] = task, callers + 1
    try:
        return await asyncio.shield(task)
    finally:
        _, callers = _pending[key]
        if callers == 1:
            del _pending[key]
            if not task.done():
                task.cancel()
        else:
            _pending[key] = task, callers - 1


async def ensureLoaded():
    """
    Makes `manager` a JsonManager built from the mirror's files. Does nothing when it is
    already there; callers at the same time share one load; after a failure
    (StaticDataError) the next call tries again, and asks the mirror only for the files
    whose answer the failed load did not get
    """
    if manager is None:
        await _shared('load', _load)


async def _load():
    global manager
    locale = _locale()
    names = [name for name in FILES if (locale, name) not in _held]
    async with _newSession() as session:
        tasks = [asyncio.ensure_future(_file(session, locale, name)) for name in names]
        try:
            # every request runs to its end, so that the answers of the other files are
            # there to keep when one file cannot be fetched
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        except BaseException:
            for task in tasks:
                task.cancel()
            raise

    results = {name: outcome for name, outcome in zip(names, outcomes)
               if not isinstance(outcome, BaseException)}
    for name, (_, _, answer) in results.items():
        if answer:
            _held[locale, name] = answer
    failure = next((o for o in outcomes if isinstance(o, BaseException)), None)
    if failure is not None:
        raise failure

    causes = sorted({cause for _, cause, _ in results.values() if cause})
    if causes:
        count = sum(1 for _, cause, _ in results.values() if cause)
        logger.warning(f"mirror not reachable ({', '.join(causes)}): "
                       f"using the saved copy of {count} files", TAG)

    # the saved copy of a file that was not asked again is read from disk
    copies = {name: results[name][0] if name in results
              else _readCopy(os.path.join(_folder(locale), name)) for name in FILES}
    answers = {name: _held[locale, name] for name in FILES if (locale, name) in _held}
    # the kept answers are saved below or, when the build fails, asked again
    _held.clear()
    try:
        built = _buildManager({**copies, **{name: data for name, (data, _, _) in answers.items()}})
    except SHAPE_ERRORS as e:
        # An answer of another shape is no usable answer. No answer of this load is saved,
        # and the saved copies stand in when every answered file has one
        cause = type(e).__name__
        if not answers or any(copies[name] is None for name in answers):
            raise StaticDataError(cause) from None
        try:
            built = _buildManager(copies)
        except SHAPE_ERRORS as again:
            raise StaticDataError(type(again).__name__) from None
        logger.warning(f"answer of the mirror not usable ({cause}): "
                       f"using the saved copy of {len(answers)} files", TAG)
    else:
        for name, (_, body, etag) in answers.items():
            _save(os.path.join(_folder(locale), name), body, etag)
    manager = built


def _buildManager(files):
    # imported here: connector imports this module when it is loaded
    from app.lol.connector import JsonManager

    queues = [{'id': queue['id'], 'name': queue['name'], 'mapId': QUEUE_MAPS[queue['id']]}
              for queue in files['queues.json'] if queue['id'] in QUEUE_MAPS]
    champions = [champion for champion in files['champion-summary.json']
                 if champion['id'] < MAX_CHAMPION_ID]
    # JsonManager keeps perkstyles.json as it is and reads these keys when the icon of a rune
    # style is asked. They are read here, so a file of another shape fails the build
    for style in files['perkstyles.json']['styles']:
        if type(style['id']) is not int or type(style['iconPath']) is not str:
            raise TypeError("rune style")
    return JsonManager(files['items.json'], files['summoner-spells.json'], files['perks.json'],
                       queues, champions, {}, files['perkstyles.json'],
                       files['cherry-augments.json'])


def _readCopy(path):
    """the parsed saved copy, or None when there is none or it cannot be read"""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        logger.warning(f"saved copy of {os.path.basename(path)} not readable "
                       f"({type(e).__name__}), asking the mirror", TAG)
        return None


def _readEtag(path):
    """
    The saved etag of the copy at `path`. None when there is none, and when the file cannot
    be read or holds anything but printable ASCII text, which no request header may carry:
    the mirror is then asked without an etag
    """
    if not os.path.isfile(path + '.etag'):
        return None
    try:
        with open(path + '.etag', encoding='utf-8') as f:
            etag = f.read().strip()
        if not (etag.isascii() and etag.isprintable()):
            raise ValueError("not an etag")
    except (OSError, ValueError) as e:
        logger.warning(f"etag of {os.path.basename(path)} not readable "
                       f"({type(e).__name__}), asking the mirror without it", TAG)
        return None
    return etag or None


def _write(path, data):
    """`data` (bytes) to `path` through <path>.part, so `path` is never a partial file"""
    part = path + '.part'
    try:
        with open(part, 'wb') as f:
            f.write(data)
        os.replace(part, path)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise


def _save(path, body, etag):
    """`body`, an answer of the mirror, as the saved copy at `path`, next to its etag"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _write(path, body)
    if etag:
        _write(path + '.etag', etag.encode('utf-8'))
    elif os.path.exists(path + '.etag'):
        os.remove(path + '.etag')


async def _file(session, locale, name):
    """
    One table file as (saved copy, cause, answer). `saved copy` is the parsed copy on disk,
    None when there is none. `answer` is None when the saved copy is the content to use,
    else (parsed content, body, etag) of the mirror's new answer, which _load saves once the
    manager is built from it. `cause` is None, or why the mirror gave no usable answer when
    the saved copy is used in its place
    """
    path = os.path.join(_folder(locale), name)
    copy = _readCopy(path)
    if copy is not None and time.time() - os.path.getmtime(path) < MAX_AGE:
        return copy, None, None

    etag = _readEtag(path) if copy is not None else None
    headers = {'If-None-Match': etag} if etag else {}
    data = cause = None
    try:
        async with session.get(BASE + locale + '/v1/' + name, headers=headers,
                               proxy=None) as res:
            status = res.status
            newEtag = res.headers.get('ETag')
            body = await res.read() if status == 200 else b''
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        cause = type(e).__name__
    else:
        if status == 304 and etag:
            try:
                os.utime(path)
            except FileNotFoundError:
                # clearCache() deleted the saved copy while the request was running. The
                # file counts as not fetched: the load fails, and the next one finds no
                # copy and asks for the file without an etag
                raise StaticDataError('FileNotFoundError') from None
            return copy, None, None
        if status == 200:
            try:
                data = json.loads(body)
            except ValueError as e:
                cause = type(e).__name__
        else:
            cause = f"HTTP {status}"

    if cause:
        # the mirror gave no usable answer: the saved copy when there is one
        if copy is None:
            raise StaticDataError(cause)
        return copy, cause, None
    return copy, None, (data, body, newEtag)


def _slot():
    """the semaphore of MAX_DOWNLOADS of the running event loop"""
    global _slots
    loop = asyncio.get_running_loop()
    if _slots is None or _slots[0] is not loop:
        _slots = loop, asyncio.Semaphore(MAX_DOWNLOADS)
    return _slots[1]


async def downloadIcon(assetPath, filePath):
    """
    Downloads the icon of game asset path `assetPath` from the mirror to `filePath` and
    creates its folder. The whole body is written to <filePath>.part and renamed, so the
    file is never partial or empty. A non-200 answer or an empty body writes nothing and
    logs one warning line (the status only). A transport error or a timeout raises
    StaticDataError. Callers that ask for the same `filePath` at the same time share one
    download, and at most MAX_DOWNLOADS run at a time
    """
    global _session
    url = assetUrl(assetPath)
    try:
        await _shared(filePath, lambda: _download(url, filePath))
    finally:
        if _session is not None and not any(key != 'load' for key in _pending):
            session, _session = _session, None
            await session.close()


async def _download(url, filePath):
    global _session
    async with _slot():
        if _session is None:
            _session = _newSession()
        try:
            async with _session.get(url, proxy=None) as res:
                status = res.status
                data = await res.read() if status == 200 else b''
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise StaticDataError(type(e).__name__) from None

    if status != 200:
        logger.warning(f"icon download answered {status}, nothing written", TAG)
        return
    if not data:
        logger.warning("icon download answered 200 with an empty body, nothing written", TAG)
        return
    os.makedirs(os.path.dirname(filePath) or '.', exist_ok=True)
    _write(filePath, data)


def clearCache():
    """deletes the saved copies of every locale and forgets the manager and the kept answers"""
    global manager
    folder = os.path.join(config_dir(), 'static')
    if os.path.isdir(folder):
        shutil.rmtree(folder)
    _held.clear()
    manager = None
