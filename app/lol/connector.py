import asyncio
import functools
import inspect
import json
import logging
import os
import re
import subprocess
import threading
import time
from asyncio import CancelledError
from collections import OrderedDict, deque
from urllib.parse import quote

import aiohttp
import requests
from PySide6.QtCore import QCoreApplication, QObject

from app.common.config import cfg, isChineseText
from app.common.logger import logger
from app.common.signals import signalBus
from app.common import platform
from app.common import perf_log
from app.lol import static_source
from app.lol.automation_controller import AutomationController, TOPICS, BALLOT
from app.common.util import (getPortTokenServerByPid, getPortTokenServer, getTasklistPath, getLolClientPid,
                             getRiotClientPortToken)
from app.lol.exceptions import (SummonerNotFound, SummonerGamesNotFound, SummonerRankInfoNotFound,
                                SummonerNotInGame, RetryMaximumAttempts)

requests.packages.urllib3.disable_warnings()

TAG = "Connector"

# seconds, connect and read each: getLoginSummonerByPid runs on the UI thread
LOGIN_SUMMONER_TIMEOUT = 1.5

# Timeouts of the LCU, Riot Client and SGP sessions. aiohttp's default is 300 s per
# request, so a hung client held a semaphore slot that long per attempt. The local client
# answers in milliseconds to a few seconds, but match history is fetched from Riot's
# servers through it and is slow under load (hence the ...Slowly variant). None of these
# calls streams or long-polls; the websocket has its own session, not this one.
# sock_read (60 s of silence) rather than a total: a total would also count the wait for
# a pooled connection (lcuSess caps it at 8, the semaphore allows up to 100 calls), which
# is not a hang. Deliberately generous: it only has to end a hang, never a slow answer.
CLIENT_REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=60)


class PastRequest:
    def __init__(self, func: str, params_dict, kwargs):
        self.func = func  # 此处需要 func.__name__ 而不是 func 本身的 obj
        self.params_dict = params_dict
        self.kwargs = kwargs
        self.response = None
        self.timestamp = time.time()

    def __str__(self):
        # 如果是 None 的成员, 不会被打印; 没打印 response 就是没有响应;
        # A failed call's response is the exception: summarised, never its repr (an
        # aiohttp error's repr carries the request headers, i.e. the login token)
        attrs = [f"{k}={errorSummary(v) if isinstance(v, BaseException) else repr(v)}"
                 for k, v in self.__dict__.items() if v is not None]
        return f"PastRequest({', '.join(attrs)})"


def errorSummary(e):
    """An exception for a log line or message: its type and HTTP status, if any. Never
    its repr or str: for aiohttp errors those carry the request (headers with the token)"""
    status = getattr(e, 'status', None)
    return type(e).__name__ if status is None else f"{type(e).__name__}(status={status})"


# Set by @retry on the exception it raises after showing "LCU request error" for it
# (lcuApiExceptionRaised), so the uncaught-exception policy does not show it a second time
REPORTED_ATTR = '_seraphineReported'


def isReported(e):
    return getattr(e, REPORTED_ATTR, False) is True


class RunePageError(Exception):
    """The client refused a step ("create" / "delete") of setRunePage"""

    def __init__(self, step, status):
        super().__init__(f"{step} rune page: HTTP {status}")
        self.step = step
        self.status = status


def needLcu():
    def decorator(func):
        async def wrapper(*args, **kwargs):
            if connector.lcuSess is None:
                raise ReferenceError

            return await func(*args, **kwargs)

        return wrapper

    return decorator


def clientGone(func):
    """A request that close() overtakes fails with the quiet ReferenceError of needLcu: its
    semaphore is None by then (TypeError) or its session closed (RuntimeError)."""
    @functools.wraps(func)
    async def wrapper(self, *args, **kwargs):
        try:
            return await func(self, *args, **kwargs)
        except (TypeError, RuntimeError):
            if self.stateSemaphore is None or self.lcuSess is None or self.lcuSess.closed:
                raise ReferenceError from None
            raise

    return wrapper


REDACTED = '<redacted>'
# getGameDetailByGameIdQuietly's cache: a Career page of up to 100 games plus the game info
# page's ten players
GAME_DETAIL_CACHE_SIZE = 200
GAME_SUMMARY_CACHE_SIZE = 600
# LCU events whose payload is a credential: never logged
SECRET_URIS = ('/entitlements/v1/token',)

# @retry lane -> the connector attribute holding the semaphore its calls wait on
LANE_SEMAPHORES = {'history': 'semaphore', 'state': 'stateSemaphore', 'icon': 'iconSemaphore'}


def laneSemaphore(lane):
    """
    The semaphore a @retry call of `lane` waits on: the connector attribute LANE_SEMAPHORES
    names. None while the connector is closed or not started
    """
    return getattr(connector, LANE_SEMAPHORES[lane])


def retry(count=5, retry_sep=0, secret=False, lane='history'):
    """
    secret: the result is a credential (e.g. getSGPtoken); it is neither kept in callStack
    (the crash report dumps it) nor written to the debug log
    lane: the request slot the call waits on (laneSemaphore): 'history' (connector.semaphore,
    shared by match history and every call without a lane), 'state' (stateSemaphore:
    champ-select actions and client-state reads) or 'icon' (iconSemaphore: icon downloads).
    start() makes the state and icon slots their own one-slot semaphores while
    cfg.separateSlots is on, else the same object as semaphore
    """
    if lane not in LANE_SEMAPHORES:
        raise ValueError(f"unknown retry lane {lane!r}")

    def decorator(func):
        # 获取函数的参数信息 (装饰时计算一次, 而非每次调用)
        all_param_names = list(inspect.signature(func).parameters.keys())
        has_self = bool(all_param_names) and all_param_names[0] == "self"
        param_names = all_param_names[1:] if has_self else all_param_names

        async def wrapper(*args, **kwargs):
            # 默认日志级别为 ERROR: 未启用的级别不拼接日志字符串
            if logger.logger.isEnabledFor(logging.INFO):
                logger.info("call %s" % func.__name__, TAG)

            # args[0] 是 self(connector) 的实例, 兼容静态方法
            tmp_args = args[1:] if has_self else args

            # 构建参数字典，将参数名与对应的实参值一一对应
            params_dict = {param: arg for param,
                           arg in zip(param_names, tmp_args)}

            if logger.logger.isEnabledFor(logging.DEBUG):
                logger.debug(f"args = {params_dict}|kwargs = {kwargs}", TAG)
            # logger.debug(f"args = {args[1:]}|kwargs = {kwargs}", TAG)

            with connector.dqLock:
                req_obj = PastRequest(
                    func.__name__,
                    params_dict,
                    kwargs
                )
                connector.callStack.append(req_obj)

            exce = None
            closed = False
            for attempt in range(count):
                if attempt:
                    # await (not blocking time.sleep): this runs on the shared
                    # qasync loop+UI thread, so a blocking sleep freezes the GUI.
                    # Only between attempts: not after the last one, nor before a raise
                    await asyncio.sleep(retry_sep)
                semaphore = laneSemaphore(lane)
                if semaphore is None:
                    # closed by close() (also between two attempts) or not started yet:
                    # the client is gone, so the quiet not-ready ReferenceError (see
                    # needLcu), not retried; a request still in flight keeps its own semaphore
                    exce = ReferenceError()
                    closed = True
                    break
                try:
                    async with semaphore:
                        res = await func(*args, **kwargs)
                except CancelledError:
                    # Fix: 使用 task.cancel() 偶尔会停不下 task -- By Hpero4
                    #   在调用 cancel() 时, 会从调用栈的最底抛出 CancelledError, 最终传递到 loop 终止 task;
                    #   由于 CancelledError 是 BaseException 的子类,
                    #   若 task 恰好跑到被 retry 装饰的函数中, 会被 retry 中的 BaseException 捕获并吞掉, 从而无事发生
                    raise
                except (KeyboardInterrupt, SystemExit, GeneratorExit):
                    # interpreter-level exits are never retried; the app's own exceptions
                    # (app/lol/exceptions.py) subclass BaseException, hence the catch-all below
                    raise
                except BaseException as e:
                    exce = e

                    # SummonerNotFound 再重试会报 429 (限流)
                    if isinstance(e, SummonerNotFound):
                        with connector.dqLock:
                            req_obj.response = e
                        raise e

                    if laneSemaphore(lane) is None:
                        # close() ran while this request was in flight: same as above
                        exce = ReferenceError()
                        closed = True
                        break

                    continue
                else:
                    exce = None
                    break
            else:
                # 有异常抛异常, 没异常抛 RetryMaximumAttempts
                exce = exce or RetryMaximumAttempts("Exceeded maximum retry attempts.")

            if exce is not None:
                # ReferenceError 为 LCU 未就绪仍有请求发送时抛出, 直接吞掉不用提示
                # 其余异常弹一个提示
                if type(exce) is not ReferenceError:
                    signalBus.lcuApiExceptionRaised.emit(
                        func.__name__, exce)
                # ReferenceError too: it is kept silent on purpose. Some types refuse
                # attributes (no __dict__); those simply stay unmarked
                try:
                    setattr(exce, REPORTED_ATTR, True)
                except (AttributeError, TypeError):
                    pass

                with connector.dqLock:
                    req_obj.response = exce

                if closed:
                    # client closed / not started: expected, one short line and no traceback
                    logger.warning(f"exit {func.__name__}: client not connected", TAG)
                else:
                    logger.exception(f"exit {func.__name__}", exce, TAG)

                raise exce

            with connector.dqLock:
                req_obj.response = REDACTED if secret else res

            if logger.logger.isEnabledFor(logging.INFO):
                logger.info(f"exit {func.__name__}", TAG)
            if logger.logger.isEnabledFor(logging.DEBUG):
                logger.debug(f"result = {REDACTED if secret else res}", TAG)

            return res

        return wrapper

    return decorator


def iconFastPath(pathOf, assetOf=None):
    """
    图标磁盘缓存命中时直接返回路径, 不进入 retry / semaphore (否则命中缓存的图标
    也要排在慢速的战绩请求后面). 未命中时走原有的 retry 下载路径.

    只查磁盘 (非空文件) 判定, 不做内存缓存: 设置页 "删除缓存" 会在运行时删文件,
    内存缓存会过期. semaphore 为 None (未连接 / 已 close) 时不走快路径,
    保持原有的异常行为.

    Without client data (hasClientData is False) and with static_source.manager as the
    manager, a getter that has assetOf returns the local path when that file is there and
    not empty, else it downloads the icon from the mirror (static_source.downloadIcon) and
    returns the path; no client request, retry or semaphore. With any other manager the
    mirror is not used.

    @param pathOf: 与被装饰函数参数相同, 返回该图标的本地路径
    @param assetOf: (manager, the getter's arguments) -> the icon's game asset path, the
        manager method the getter body uses; None for a getter the mirror does not serve
    """
    def decorator(func):
        async def wrapper(self, *args, **kwargs):
            if (assetOf is not None and not self.hasClientData and self.manager is not None
                    and self.manager is static_source.manager):
                path = pathOf(*args, **kwargs)
                if not (os.path.isfile(path) and os.path.getsize(path) > 0):
                    await static_source.downloadIcon(assetOf(self.manager, *args, **kwargs), path)
                return path

            if self.semaphore is not None:
                try:
                    path = pathOf(*args, **kwargs)
                except Exception:
                    # 参数异常交给原路径处理 (retry + 异常信号), 行为不变
                    path = None
                # getsize > 0: an empty file is not taken as a cached icon (a download
                # renames the complete file onto the path, see __downloadIcon)
                try:
                    if path is not None and os.path.getsize(path) > 0:
                        return path
                except OSError:
                    pass

            return await func(self, *args, **kwargs)

        return wrapper

    return decorator


def _managerAsset(method):
    """assetOf of iconFastPath for one JsonManager method (the class is defined below)"""
    def assetOf(manager, *args, **kwargs):
        return getattr(manager, method)(*args, **kwargs)
    return assetOf


async def _gatherOrCancel(*coros):
    """
    asyncio.gather, 但任一失败即取消其余任务: 与原先逐个 await 一致, 首个异常后
    不再继续请求 (否则剩余的 retry 失败会各自弹一次 lcuApiExceptionRaised)
    """
    tasks = [asyncio.ensure_future(c) for c in coros]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            t.cancel()
        raise


def _runeIconPath(runeId):
    if runeId == 0:
        return "app/resource/images/rune-0.png"
    return f"app/resource/game/rune icons/{runeId}.png"


def _profileIconPath(iconId):
    return f"./app/resource/game/profile icons/{iconId}.jpg"


def _itemIconPath(iconId):
    if iconId == 0:
        return "app/resource/images/item-0.png"
    return f"app/resource/game/item icons/{iconId}.png"


def _augmentIconPath(augmentId):
    return f"app/resource/game/augment icons/{augmentId}.png"


def _championSplashesPath(skinInfo, isCentered):
    suffix = "centered" if isCentered else "uncentered"
    return f"app/resource/game/splashes/{skinInfo['skinId']}_{suffix}.jpg"


def _summonerSpellIconPath(spellId):
    return f"app/resource/game/summoner spell icons/{spellId}.png"


def _championIconPath(championId):
    if championId in [-1, 0]:
        return "app/resource/images/champion-0.png"
    return f"app/resource/game/champion icons/{championId}.png"


def manualLobbyReturn(request):
    """Hold the automatic timer across all attempts of one manual return."""
    async def wrapper(self):
        automation = self.listener and self.listener.automation
        if not automation:
            return await request(self)
        automatic = automation.returning or automation.playTask
        joining = automatic is not None and not automatic.done()
        async with automation.returnLock:
            # If the automatic POST won the race and succeeded during this click,
            # reuse its response. A failure still gets the full manual retry path.
            if joining and automatic.done() and not automatic.cancelled() and automatic.exception() is None:
                return automatic.result()
            if joining and not automation.inPostGame():
                # The Lobby event can confirm success before the HTTP response.
                return
            result = await request(self)
            automation.cancelPlayAgain()
            return result

    return wrapper


class LcuWebSocket():
    def __init__(self, port, token, automation=None):
        self.port = port
        self.token = token
        self.automation = automation

        self.events = []
        self.subscribes = []
        self._callbackTasks = set()
        self.session = None
        self.ws = None
        self.task = None

    def subscribe(self, event: str, uri: str = '', type: tuple = ('Update', 'Create', 'Delete')):
        def wrapper(func):
            self.events.append(event)
            self.subscribes.append({
                'uri': uri,
                'type': type,
                'callable': func
            })
            return func

        return wrapper

    def matchUri(self, data):
        # Automation consumes Create/Update/Delete in arrival order, including nested
        # conversations. Keep message bodies and matchmaking tokens out of debug logs.
        if self.automation:
            try:
                self.automation.onEvent(data)
            except Exception as error:
                logger.warning(f"Automation event failed: {type(error).__name__}", TAG)
        for s in self.subscribes:
            # If the 'uri' or 'type' is empty, it matches any event.
            if not (s.get('uri') or s.get('type')) or (
                    data.get('uri') == s['uri'] and data.get('eventType') in s['type']):
                logger.info(s['uri'], TAG)
                logger.debug(REDACTED if data.get('uri') in SECRET_URIS else data, TAG)
                perf_log.ws(s['uri'], data.get('eventType'))
                # 保存 task 引用并捕获回调异常: 否则单个回调报错会被静默丢弃,
                # 且无引用的 task 可能被 GC 提前回收
                task = asyncio.create_task(self.__runCallback(s['callable'], data))
                self._callbackTasks.add(task)
                task.add_done_callback(self._callbackTasks.discard)
                # return

    async def __runCallback(self, callback, data):
        try:
            await callback(data)
        except Exception as e:
            logger.exception("LCU event callback failed", e, TAG)

    async def runWs(self):
        started = False
        # runWs 由 start() 以 create_task 发射, 若不在此捕获异常, ws_connect 失败等
        # 错误会被静默丢弃, 监听器无声死亡
        try:
            self.session = aiohttp.ClientSession(
                auth=aiohttp.BasicAuth('riot', self.token),
                headers={
                    'Content-type': 'application/json',
                    'Accept': 'application/json'
                }
            )
            address = f'wss://127.0.0.1:{self.port}/'
            self.ws = await self.session.ws_connect(address, ssl=False)

            # see: https://hextechdocs.dev/getting-started-with-the-lcu-websocket/
            for event in self.events:
                await self.ws.send_json([5, event])
            if self.automation:
                self.automation.start()
                started = True

            while True:
                msg = await self.ws.receive()

                if msg.type == aiohttp.WSMsgType.TEXT and msg.data != '':
                    # 畸形帧不应打断监听: 解析失败或结构不符时跳过该帧
                    try:
                        payload = json.loads(msg.data)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(payload, list) and len(payload) >= 3:
                        self.matchUri(payload[2])
                elif msg.type in (aiohttp.WSMsgType.CLOSED,
                                  aiohttp.WSMsgType.CLOSING):
                    logger.info("WebSocket closed", TAG)
                    break
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    logger.warning(
                        "WebSocket error frame, stopping listener", TAG)
                    break
        except Exception as e:
            logger.exception("LCU websocket listener crashed", e, TAG)
        finally:
            if started:
                await self.automation.close()
            if self.session:
                await self.session.close()

    async def start(self):
        if "OnJsonApiEvent" in self.events:
            raise AssertionError(
                "You should not use OnJsonApiEvent to subscribe to all events. If you wish to debug "
                "the program, comment out this line.")
        # 防止阻塞 connector.start()
        self.task = asyncio.create_task(self.runWs())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        if self.session:
            await self.session.close()


class LolClientConnector(QObject):

    def __init__(self):
        super().__init__()
        self.__reset()

    def __reset(self):
        # 重置连接器状态. 注意: 这里不能调用 super().__init__(),
        # 否则 PySide6 会抛出 "initialize QObject twice" 异常 (close() 会复用本方法).
        self.maxRefCnt = cfg.get(cfg.apiConcurrencyNumber)

        self.semaphore = None
        # the request slots of retry's 'state' and 'icon' lanes, set by start()
        self.stateSemaphore = None
        self.iconSemaphore = None
        self.lcuSess = None
        self.sgpSess = None
        # getGameDetailByGameIdQuietly: finished games never change, so a detail is fetched
        # once per connection (gameId -> detail, oldest dropped first)
        self.gameDetails = OrderedDict()
        self._pendingGameDetails = {}  # gameId -> (shared request, number of callers)
        self.gameSummaries = OrderedDict()
        self._pendingGameSummaries = {}
        # The row's average rank and its expanded table often ask for the same players.
        self._displayRanks = OrderedDict()
        self._pendingDisplayRanks = {}
        self._summarySemaphore = asyncio.Semaphore(8)
        self.port = None
        self.token = None
        self.sgpToken = None
        self.server = None
        # the platform id the client itself reported, for a client found without a
        # server name (see getPlatformIdQuietly)
        self.clientPlatformId = None
        self.inTencent = False

        # Riot Client (RiotClientServices) 本地接口, 仅用于 reveal-hidden;
        # 发现失败时三者保持 None, 功能静默关闭
        self.rcPort = None
        self.rcToken = None
        self.rcSess = None

        # Riot 对局服务器 (SGP), 仅用于对局详情 "出装" 视图的完整时间线 (本地 LCU 时间线
        # 没有购买 / 加点事件). 国服沿用 sgpSess; 其他服按需创建
        self.matchSgpSess = None
        self.matchSgpHost = None
        self.platformId = None
        # the client's access token for those requests: cached until a 401 / token event
        self.matchSgpToken = None

        # True from the moment start() has the client's own manager until the next
        # __reset; False means self.manager is the static one or None
        self.hasClientData = False
        self.manager = static_source.manager
        self.perksStyleCache = None
        self.listener = None

        self.dqLock = threading.Lock()
        self.callStack = deque(maxlen=10)

    async def autoStart(self):
        '''
        只是为了 debug 的时候省事罢了
        '''
        path = getTasklistPath()
        pid = getLolClientPid(path)

        await self.start(pid)

    async def start(self, pid):
        self.pid = pid

        try:
            # macOS: lockfile-primary discovery (psutil-cmdline fallback inside);
            # Windows/other: unchanged psutil(+wmic) cmdline behavior.
            lolFolder = (cfg.get(cfg.lolFolder) or [None])[0]
            self.port, self.token, self.server = getPortTokenServer(pid, lolFolder)
        except:
            signalBus.getCmdlineError.emit()
            return

        self.semaphore = perf_log.semaphore(self.maxRefCnt)
        if cfg.get(cfg.separateSlots):
            # one slot each: champ-select actions and icon downloads never queue behind
            # the match history requests waiting on semaphore
            self.stateSemaphore = perf_log.semaphore(1)
            self.iconSemaphore = perf_log.semaphore(1)
        else:
            self.stateSemaphore = self.iconSemaphore = self.semaphore

        await self.__initSessions()
        await self.__initManager()
        self.hasClientData = True
        self.__initFolder()
        await self.__runListener()
        await self.__initRuneStyle()

        logger.critical(f"connector started, server: {self.server}", TAG)
        perf_log.connected(self.server, self.inTencent)

    def adoptStaticManager(self):
        """
        Takes static_source.manager as the manager while no client data is loaded. For
        code that has awaited static_source.ensureLoaded(); a connected client keeps its
        own manager
        """
        if not self.hasClientData:
            self.manager = static_source.manager

    async def __runListener(self):
        self.listener = LcuWebSocket(self.port, self.token, AutomationController(self))

        @self.listener.subscribe(event='OnJsonApiEvent_lol-summoner_v1_current-summoner',
                                 uri='/lol-summoner/v1/current-summoner',
                                 type=('Update',))
        async def onCurrentSummonerProfileChanged(event):
            signalBus.currentSummonerProfileChanged.emit(event['data'])

        @self.listener.subscribe(event='OnJsonApiEvent_lol-gameflow_v1_gameflow-phase',
                                 uri='/lol-gameflow/v1/gameflow-phase',
                                 type=('Update',))
        async def onGameFlowPhaseChanged(event):
            signalBus.gameStatusChanged.emit(event['data'])

        @self.listener.subscribe(event='OnJsonApiEvent_lol-champ-select_v1_session',
                                 uri='/lol-champ-select/v1/session',
                                 type=('Update',))
        async def onChampSelectChanged(event):
            signalBus.champSelectChanged.emit(event)

        @self.listener.subscribe(event="OnJsonApiEvent_entitlements_v1_token",
                                 uri='/entitlements/v1/token',
                                 type=("Update",))
        async def onSGPTokenChanged(event):
            self.sgpToken = event['data']['accessToken']
            # the match server path fetches it again on its next request
            self.matchSgpToken = None

        @self.listener.subscribe(event="OnJsonApiEvent_lol-lobby_v2_lobby",
                                 uri='/lol-lobby/v2/lobby',
                                 type=("Update",))
        async def onLobbyChanged(event):
            signalBus.lobbyChanged.emit(event)

        # @self.listener.subscribe(event='OnJsonApiEvent', type=())
        # async def onDebugListen(event):
        #     print(event)

        for uri in TOPICS:
            topic = 'OnJsonApiEvent' + uri.replace('/', '_')
            if topic not in self.listener.events:
                self.listener.events.append(topic)
        await self.listener.start()

    async def close(self):
        perf_log.disconnected()
        # 即使某个资源关闭失败, 也必须保证 __reset() 执行, 否则连接器会卡在
        # 半初始化状态, 导致下一次 start() 异常.
        try:
            if self.listener:
                try:
                    await self.listener.close()
                except Exception:
                    pass

            if self.lcuSess:
                try:
                    await self.lcuSess.close()
                except Exception:
                    pass

            if self.sgpSess:
                try:
                    await self.sgpSess.close()
                except Exception:
                    pass

            if self.rcSess:
                try:
                    await self.rcSess.close()
                except Exception:
                    pass

            if self.matchSgpSess:
                try:
                    await self.matchSgpSess.close()
                except Exception:
                    pass
                self.matchSgpSess = None
        finally:
            self.__reset()

    async def __initSessions(self):
        self.__initPlatformInfo()
        self.lcuSess = aiohttp.ClientSession(
            base_url=f'https://127.0.0.1:{self.port}',
            auth=aiohttp.BasicAuth('riot', self.token),
            # Cap concurrent connections to the local LCU. The team-scout fan-out
            # (up to ~10 players x ~11 games x ~11 icons in flight at once)
            # otherwise floods loopback TLS with a thundering herd that makes the
            # single qasync loop thrash scheduling hundreds of callbacks on
            # Windows. Per-request ssl=False still overrides the connector's TLS.
            connector=aiohttp.TCPConnector(limit=8),
            timeout=CLIENT_REQUEST_TIMEOUT,
            trace_configs=perf_log.traceConfigs('lcu'),
        )

        # Riot Client (RiotClientServices) 本地接口: 第二个会话, 只用于读取选人
        # 聊天房参与者 (reveal-hidden). 端口/令牌来自 LeagueClientUx 命令行或
        # Riot Client lockfile; 发现绝不抛出, 失败则 rcSess 保持 None, 功能静默关闭.
        self.rcPort, self.rcToken = getRiotClientPortToken(
            getattr(self, 'pid', None))

        if self.rcPort and self.rcToken:
            self.rcSess = aiohttp.ClientSession(
                base_url=f'https://127.0.0.1:{self.rcPort}',
                auth=aiohttp.BasicAuth('riot', self.rcToken),
                connector=aiohttp.TCPConnector(limit=2),
                timeout=CLIENT_REQUEST_TIMEOUT,
                trace_configs=perf_log.traceConfigs('rc'),
            )
        else:
            logger.error(
                "reveal-hidden: riot client port/token not found, feature disabled", TAG)

        # Only Tencent requests use this gateway. Other regions fetch their
        # match service token on demand via getSGPtokenQuietly().
        if not self.inTencent:
            return

        if self.server.lower() in ('hn1', 'hn10', 'bgp2'):
            url = f'https://{self.server.lower()}-k8s-sgp.lol.qq.com:21019'
        else:
            url = f'https://{self.server.lower()}-sgp.lol.qq.com:21019'

        self.sgpSess = aiohttp.ClientSession(
            base_url=url, timeout=CLIENT_REQUEST_TIMEOUT,
            trace_configs=perf_log.traceConfigs('sgp'),
        )

        self.sgpToken = await self.getSGPtoken()

    def __initFolder(self):
        if not os.path.exists("app/resource/game"):
            os.mkdir("app/resource/game")

        for folder in [
            "champion icons",
            "item icons",
            "profile icons",
            "rune icons",
            "summoner spell icons",
            "augment icons",
            "splashes",
        ]:
            p = f"app/resource/game/{folder}"
            if not os.path.exists(p):
                os.mkdir(p)

    async def __initManager(self):
        # 互不依赖, 且 __json_retry_get 不经过 semaphore, 并发拉取 (gather 保持结果顺序)
        (items, spells, runes, perks, queues, champions, skins,
         augments) = await _gatherOrCancel(
            self.__json_retry_get("/lol-game-data/assets/v1/items.json"),
            self.__json_retry_get(
                "/lol-game-data/assets/v1/summoner-spells.json"),
            self.__json_retry_get("/lol-game-data/assets/v1/perks.json"),
            self.__json_retry_get("/lol-game-data/assets/v1/perkstyles.json"),
            self.__json_retry_get("/lol-game-queues/v1/queues"),
            self.__json_retry_get(
                "/lol-game-data/assets/v1/champion-summary.json"),
            self.__json_retry_get("/lol-game-data/assets/v1/skins.json"),
            self.__json_retry_get(
                "/lol-game-data/assets/v1/cherry-augments.json"),
        )

        self.manager = JsonManager(
            items, spells, runes, queues, champions, skins, perks, augments)

    def __initPlatformInfo(self):
        self.inTencent = (self.server or '').lower() in {
            'tj100', 'hn1', 'cq100', 'gz100', 'nj100', 'hn10', 'tj101', 'bgp2'}

    async def __initRuneStyle(self):
        res = {}

        # 先并发取全部图标 (多数命中磁盘缓存走快路径), 再按原顺序组装
        runeIds = []
        for item in self.manager.perks['styles']:
            for s in item['slots']:
                runeIds.extend(s['perks'])
            runeIds.append(item['id'])
        runeIds = list(dict.fromkeys(runeIds))
        icons = dict(zip(runeIds, await _gatherOrCancel(
            *[self.getRuneIcon(runeId) for runeId in runeIds])))

        for item in self.manager.perks['styles']:
            id = item['id']
            name = item['name']

            slots = []

            for s in item['slots']:
                perks = [{
                    "runeId": perk,
                    "icon": icons[perk],
                    "name": self.manager.getRuneName(perk),
                    "desc": self.manager.getRuneDesc(perk),
                } for perk in s['perks']
                ]

                slots.append(perks)

            res[id] = {
                "name": name,
                "icon": icons[id],
                "slots": slots
            }

        self.manager.perkStyles = res

    async def __json_retry_get(self, url, max_retries=5):
        """
        根据 httpStatus 字段值, retry 获取数据

        用于软件初始化阶段

        @param url:
        @param max_retries:
        @return: json
        @rtype: dict
        """
        retries = 0
        while retries < max_retries:
            try:
                result = await self.__get(url)
                result = await result.json()

            # 客户端刚打开, Service 正在初始化
            # 有部分请求可能会 ConnectionError, 直接忽略重试
            except aiohttp.ClientConnectorError:
                retries += 1
                await asyncio.sleep(.5)
                continue

            if type(result) is list:
                return result

            # 如果有才判定, 有部分相应成功时没有 httpStatus
            # 标量 / 非 dict 响应体没有 .get, 归入 else 直接返回, 避免 AttributeError
            elif isinstance(result, dict) and result.get("httpStatus") and result.get("httpStatus") != 200:
                await asyncio.sleep(.5)
                retries += 1
            else:
                return result

        # 最大重试次数, 抛异常
        raise RetryMaximumAttempts("Exceeded maximum retry attempts.")

    async def __downloadIcon(self, url, path):
        """
        Downloads one image of the client to `path`, for the icon getters (under their
        @retry). A non-200 answer or an empty body writes nothing and logs one warning line
        (the status only): the getter still returns its path, the widget shows a blank icon
        and the next call downloads again. A transport error or a body cut short raises (the
        getter's @retry tries again). Otherwise the whole body is read, written to
        <path>.part and renamed onto `path`, so `path` is never a partial or empty file, and
        a failed write removes the .part file
        """
        res = await self.__get(url)
        if res.status != 200:
            res.release()
            logger.warning(f"icon download answered {res.status}, nothing written", TAG)
            return
        data = await res.read()
        if not data:
            logger.warning("icon download answered 200 with an empty body, nothing written", TAG)
            return

        part = path + '.part'
        try:
            with open(part, "wb") as f:
                f.write(data)
            os.replace(part, path)
        except BaseException:
            if os.path.exists(part):
                os.remove(part)
            raise

    @iconFastPath(_runeIconPath, _managerAsset('getRuneIconPath'))
    @retry(lane='icon')
    async def getRuneIcon(self, runeId):
        if runeId == 0:
            return "app/resource/images/rune-0.png"

        icon = f"app/resource/game/rune icons/{runeId}.png"
        if not os.path.exists(icon):
            path = self.manager.getRuneIconPath(runeId)
            await self.__downloadIcon(path, icon)

        return icon

    @retry()
    async def getCurrentSummoner(self):
        res = await self.__get("/lol-summoner/v1/current-summoner")
        res = await res.json()

        if not "summonerId" in res:
            raise ReferenceError()

        return res

    @retry()
    async def getInstallFolder(self):
        res = await self.__get("/data-store/v1/install-dir")
        return await res.json()

    @iconFastPath(_profileIconPath, _managerAsset('getSummonerProfileIconPath'))
    @retry(lane='icon')
    async def getProfileIcon(self, iconId):
        icon = f"./app/resource/game/profile icons/{iconId}.jpg"

        if not os.path.exists(icon):
            path = self.manager.getSummonerProfileIconPath(iconId)
            await self.__downloadIcon(path, icon)

        return icon

    @iconFastPath(_itemIconPath, _managerAsset('getItemIconPath'))
    @retry(lane='icon')
    async def getItemIcon(self, iconId):
        if iconId == 0:
            return "app/resource/images/item-0.png"

        icon = f"app/resource/game/item icons/{iconId}.png"

        if not os.path.exists(icon):
            path = self.manager.getItemIconPath(iconId)
            await self.__downloadIcon(path, icon)

        return icon

    @iconFastPath(_augmentIconPath, _managerAsset('getAugmentsIconPath'))
    @retry(lane='icon')
    async def getAugmentIcon(self, augmentId):
        icon = f"app/resource/game/augment icons/{augmentId}.png"

        if not os.path.exists(icon):
            path = self.manager.getAugmentsIconPath(augmentId)
            await self.__downloadIcon(path, icon)

        return icon

    @iconFastPath(_championSplashesPath)
    @retry(lane='icon')
    async def getChampionSplashes(self, skinInfo, isCentered: bool):
        """
        :param skinInfo:
            {
                'skinId': 9000,
                'splashPath': '/lol-game-data/.../xxxx.jpg',
                'uncenteredSplashPath': '/lol-game-data/.../xxxx.jpg'
            }
        :param isCentered: True or False, 表示是否居中

        注, splashPath获取到的原画是居中的;
        如果你希望获取居中原画(如BP或生涯中看到的样式), 请使用'splashPath'

        反之, 'uncenteredSplashPath'获取到的原画则是非居中的;
        """
        splashesId = skinInfo["skinId"]

        if isCentered:
            image = f"app/resource/game/splashes/{splashesId}_centered.jpg"
            url = skinInfo["splashPath"]
        else:
            image = f"app/resource/game/splashes/{splashesId}_uncentered.jpg"
            url = skinInfo["uncenteredSplashPath"]

        if not os.path.exists(image):
            await self.__downloadIcon(url, image)

        return image

    @iconFastPath(_summonerSpellIconPath, _managerAsset('getSummonerSpellIconPath'))
    @retry(lane='icon')
    async def getSummonerSpellIcon(self, spellId):
        icon = f"app/resource/game/summoner spell icons/{spellId}.png"

        if not os.path.exists(icon):
            path = self.manager.getSummonerSpellIconPath(spellId)
            await self.__downloadIcon(path, icon)

        return icon

    @iconFastPath(_championIconPath, _managerAsset('getChampionIconPath'))
    @retry(lane='icon')
    async def getChampionIcon(self, championId) -> str:
        """
        @param championId:
        @return: path
        @rtype: str
        """

        if championId in [-1, 0]:
            return "app/resource/images/champion-0.png"

        icon = f"app/resource/game/champion icons/{championId}.png"

        if not os.path.exists(icon):
            path = self.manager.getChampionIconPath(championId)
            await self.__downloadIcon(path, icon)

        return icon

    @retry()
    async def getSummonerByName(self, name):
        params = {"name": name}
        res = await self.__get("/lol-summoner/v1/summoners", params)
        res = await res.json()

        return res

    @retry()
    async def getSummonerByPuuid(self, puuid):
        res = await self.__get(f"/lol-summoner/v2/summoners/puuid/{puuid}")

        # Like getSummonerByName / getSummonerById: an error answer (any status, with or
        # without httpStatus) is returned as it is, and callers treat a body with
        # "errorCode" as "not found" (search page message, career page notice, reveal
        # lookups skip the slot). Raising SummonerNotFound here escaped their handlers.
        return await res.json()

    @retry(5, 1)
    async def getSummonerGamesByPuuidSlowly(self, puuid, begIndex=0, endIndex=4):
        """
        Retrieves a list of summoner games by puuid using a slow and retry mechanism.

        Parameters:
            puuid (str): The puuid of the summoner.
            begIndex (int): The beginning index of the games to retrieve. Default is 0.
            endIndex (int): The ending index of the games to retrieve. Default is 4.

        Returns:
            list: A list of summoner games.

        Raises:
            SummonerGamesNotFound: If the summoner games are not found.
        """
        params = {"begIndex": begIndex, "endIndex": endIndex}
        res = await self.__get(
            f"/lol-match-history/v1/products/lol/{puuid}/matches", params
        )
        res = await res.json()

        if "games" not in res:
            raise SummonerGamesNotFound()

        return res["games"]

    @retry()
    async def getSummonerGamesByPuuid(self, puuid, begIndex=0, endIndex=4):
        """
        Retrieves a list of summoner games by PUUID.

        Args:
            puuid (str): The PUUID of the summoner.
            begIndex (int, optional): The starting index of the games to retrieve. Defaults to 0.
            endIndex (int, optional): The ending index of the games to retrieve. Defaults to 4.

        Returns:
            list: A list of summoner games.

        Raises:
            SummonerGamesNotFound: If the summoner games are not found.
        """
        params = {"begIndex": begIndex, "endIndex": endIndex}
        res = await self.__get(
            f"/lol-match-history/v1/products/lol/{puuid}/matches", params
        )
        res = await res.json()

        if "games" not in res:
            raise SummonerGamesNotFound()

        return res["games"]

    @retry()
    async def getGameDetailByGameId(self, gameId):
        res = await self.__get(f"/lol-match-history/v1/games/{gameId}")
        res = await res.json()

        # an error body is not a game: fail like the match-history list does (retried,
        # then the "abnormal content" notice), never hand it on as the detail
        if not isinstance(res, dict) or "errorCode" in res:
            raise SummonerGamesNotFound()

        return res

    async def getChampionMasteryQuietly(self, puuid):
        '''
        任意玩家的英雄成就 (熟练度), {championId: {'level', 'points'}}.
        对局信息页展示用, 与 getGameDetailByGameIdQuietly 一样不重试不弹窗, 失败返回 {}
        '''
        try:
            async with self.semaphore:
                res = await self.__get(
                    f"/lol-champion-mastery/v1/{puuid}/champion-mastery")
                if res.status != 200:
                    res.release()
                    return {}

                data = await res.json()
        except Exception as e:
            logger.warning(
                f"getChampionMasteryQuietly failed: {errorSummary(e)}", TAG)
            return {}

        if not isinstance(data, list):
            return {}

        return {item['championId']: {'level': item.get('championLevel', 0),
                                     'points': item.get('championPoints', 0)}
                for item in data
                if isinstance(item, dict) and 'championId' in item}

    async def getGameDetailByGameIdQuietly(self, gameId):
        '''
        与 getGameDetailByGameId 相同, 但只给可有可无的展示 (MVP / SVP 徽章) 用:
        不走 @retry (失败不重试, 也不弹 lcuApiExceptionRaised), 任何失败返回 None.
        Callers on this connection share both pending requests and cached games.
        They must not modify the returned dict.
        '''
        key = str(gameId)
        cached = self.gameDetails.get(key)
        if cached is not None:
            self.gameDetails.move_to_end(key)
            return cached

        return await self.__shareGameRequest(self._pendingGameDetails, key, self.__fetchGameDetail, self.gameDetails)

    @staticmethod
    async def __shareGameRequest(pending, gameId, fetch, cache):
        """Share one in-flight request until it finishes or its last caller leaves."""
        key = str(gameId)
        task, callers = pending.get(key, (None, 0))
        if task is None:
            task = asyncio.create_task(fetch(gameId, cache))
        pending[key] = task, callers + 1
        try:
            return await asyncio.shield(task)
        finally:
            # Changing pages cancels only that caller. Release the request slot
            # if nobody else still needs the result.
            _, callers = pending[key]
            if callers == 1:
                del pending[key]
                if not task.done():
                    task.cancel()
            else:
                pending[key] = task, callers - 1

    async def __fetchGameDetail(self, gameId, cache):
        try:
            async with self.semaphore:
                # A reconnect replaces the cache. Don't use the new session for
                # old queued requests or publish an old answer to the new cache.
                if cache is not self.gameDetails:
                    return None
                res = await self.__get(f"/lol-match-history/v1/games/{gameId}")
                if res.status != 200:
                    res.release()
                    return None

                data = await res.json()
        except Exception as e:
            logger.warning(
                f"getGameDetailByGameIdQuietly({gameId}) failed: {errorSummary(e)}", TAG)
            return None

        if cache is not self.gameDetails or not (isinstance(data, dict) and data.get('participants')):
            return None
        cache[gameId] = data
        while len(cache) > GAME_DETAIL_CACHE_SIZE:
            cache.popitem(last=False)
        return data

    async def getSummonerGamesByPuuidQuietly(self, puuid, begIndex=0, endIndex=19):
        '''
        与 getSummonerGamesByPuuid 相同, 但给生涯页后台的赛季统计翻页用: 不重试不弹窗,
        任何失败返回 None, 成功返回 games 列表
        '''
        try:
            async with self.semaphore:
                res = await self.__get(
                    f"/lol-match-history/v1/products/lol/{puuid}/matches",
                    {"begIndex": begIndex, "endIndex": endIndex})
                if res.status != 200:
                    res.release()
                    return None

                data = await res.json()
        except Exception as e:
            logger.warning(
                f"getSummonerGamesByPuuidQuietly({begIndex}-{endIndex}) failed: {errorSummary(e)}", TAG)
            return None

        games = (data.get('games') or {}).get('games') if isinstance(data, dict) else None
        return games if isinstance(games, list) else None

    async def __matchSgpTarget(self):
        """
        (Riot 对局服务器地址, 平台 ID), 取不到为 (None, None). 不硬编码地区表:
        平台 ID 来自客户端 (/lol-chat/v1/me, 例如 NA1), 服务器分片来自客户端自己的配置
        (PlayerPreferences 服务地址 player-preferences-<分片>.pp.sgp.pvp.net, 例如 usw2),
        对局服务器为 https://<分片>-red.pp.sgp.pvp.net
        """
        if self.matchSgpHost and self.platformId:
            return self.matchSgpHost, self.platformId

        try:
            async with self.semaphore:
                if self.matchSgpHost and self.platformId:   # found while this one waited
                    return self.matchSgpHost, self.platformId
                res = await self.__get("/lol-chat/v1/me")
                platformId = (await res.json(content_type=None)).get('platformId')

                res = await self.__get("/lol-platform-config/v1/namespaces/PlayerPreferences")
                prefs = await res.json(content_type=None) if res.status == 200 else {}
        except Exception as e:
            logger.warning(f"match SGP target lookup failed: {errorSummary(e)}", TAG)
            return None, None

        endpoint = (prefs or {}).get('ServiceEndpoint') or ''
        match = re.search(r'player-preferences-([a-z0-9]+)\.pp\.sgp\.pvp\.net', endpoint)
        if not platformId or not match:
            logger.warning(f"match SGP target not found (platform={platformId!r}, "
                           f"endpoint={endpoint!r})", TAG)
            return None, None

        self.platformId = platformId
        self.matchSgpHost = f"https://{match.group(1)}-red.pp.sgp.pvp.net"
        return self.matchSgpHost, self.platformId

    async def getPlatformIdQuietly(self):
        """
        The platform id the client reports for its own server (/lol-chat/v1/me, for example
        NA1): the same value and form as the server name of the command line, for a client
        that was found without one (macOS lockfile: self.server is None). The first answer
        is kept in clientPlatformId until the client session ends. None while the client
        has no platform id yet (the first seconds after its start; nothing is logged then),
        when the request fails (one warning line with the error's type) and with no client.
        No retry, no error popup, not recorded in callStack
        """
        if self.clientPlatformId:
            return self.clientPlatformId
        session = self.lcuSess
        if self.semaphore is None or session is None:
            return None
        try:
            async with self.semaphore:
                res = await self.__get("/lol-chat/v1/me")
                data = await res.json(content_type=None)
        except Exception as e:
            logger.warning(f"platform id lookup failed: {errorSummary(e)}", TAG)
            return None
        platformId = data.get('platformId') if isinstance(data, dict) else None
        if not isinstance(platformId, str) or not platformId:
            return None
        if session is not self.lcuSess:
            # the client session ended while the request ran: its answer is not kept
            return None
        self.clientPlatformId = platformId
        signalBus.clientPlatformReady.emit()
        return platformId

    async def getSGPtokenQuietly(self, fresh=False):
        """
        The client's access token for Riot's match server paths: no retry, no error popup, not
        recorded in callStack and never logged. Cached until fresh=True (after a 401) or the
        client's token event; None on any failure (client closed, not logged in ...)
        """
        if self.matchSgpToken and not fresh:
            return self.matchSgpToken
        if self.semaphore is None or self.lcuSess is None:
            return None
        try:
            async with self.semaphore:
                if self.matchSgpToken and not fresh:    # fetched while this one waited
                    return self.matchSgpToken
                res = await self.__get("/entitlements/v1/token")
                data = await res.json(content_type=None)
        except Exception as e:
            logger.warning(f"match SGP: no client token ({type(e).__name__})", TAG)
            return None
        token = data.get('accessToken') if isinstance(data, dict) else None
        self.matchSgpToken = token if isinstance(token, str) and token else None
        return self.matchSgpToken

    async def __matchSgpGet(self, host, path, **kwargs):
        """
        GET on Riot's match server with the cached token; after a 401 the token is fetched
        again and the request sent once more. None when there is no token
        """
        for fresh in (False, True):
            token = await self.getSGPtokenQuietly(fresh)
            if not token:
                return None
            if self.matchSgpSess is None:
                self.matchSgpSess = aiohttp.ClientSession(
                    base_url=host, timeout=aiohttp.ClientTimeout(total=15),
                    trace_configs=perf_log.traceConfigs('match'))
            res = await self.matchSgpSess.get(
                path, headers={"Authorization": f"Bearer {token}"}, **kwargs)
            if res.status != 401 or fresh:
                return res
            res.release()

    async def __matchSgpJsonQuietly(self, gameId, kind):
        """
        Riot 对局服务器上一局的 match-v5 数据 (kind 为 'DETAILS' 时间线 / 'SUMMARY' 对局结果)
        的 'json' 部分. 用客户端自己的登录令牌 (/entitlements/v1/token), 只发给 Riot 的服务器.
        不重试不弹窗, 任何失败返回 None
        """
        try:
            if self.inTencent and self.sgpSess and self.server:
                res = await self.__sgp__get(
                    f"/match-history-query/v1/products/lol/{self.server.upper()}_{gameId}/{kind}")
            else:
                host, platformId = await self.__matchSgpTarget()
                if not host:
                    return None

                res = await self.__matchSgpGet(
                    host, f"/match-history-query/v1/products/lol/{platformId}_{gameId}/{kind}")
                if res is None:
                    return None

            if res.status != 200:
                logger.warning(f"match SGP {kind}({gameId}) -> {res.status}", TAG)
                res.release()
                return None

            # a full timeline is large: parse it off the Qt event loop
            data = (await asyncio.to_thread(json.loads, await res.read()) if kind == 'DETAILS'
                    else await res.json(content_type=None))
        except Exception as e:
            logger.warning(f"match SGP {kind}({gameId}) failed: {errorSummary(e)}", TAG)
            return None

        data = data.get('json') if isinstance(data, dict) else None
        return data if isinstance(data, dict) else None

    async def getGameTimelineViaSgpQuietly(self, gameId):
        """
        Riot 对局服务器上的完整时间线 (含 ITEM_* / SKILL_LEVEL_UP 事件与 participants 的 puuid),
        本地 LCU 时间线缺这些事件时 "出装" 视图用. 任何失败返回 None
        """
        timeline = await self.__matchSgpJsonQuietly(gameId, 'DETAILS')
        return timeline if timeline and timeline.get('frames') else None

    async def getGameSummaryViaSgpQuietly(self, gameId):
        """
        Riot 对局服务器上的对局结果 (match-v5 info: participants 带 puuid 与
        perks.statPerks 属性碎片, LCU 对局详情没有碎片). 任何失败返回 None
        """
        summary = await self.__matchSgpJsonQuietly(gameId, 'SUMMARY')
        return summary if summary and summary.get('participants') else None

    async def getRankedSummary(self, gameId):
        """Ranked score requests share successful summaries and pending reads per connection."""
        key = str(gameId)
        if key in self.gameSummaries:
            self.gameSummaries.move_to_end(key)
            return self.gameSummaries[key]
        return await self.__shareGameRequest(
            self._pendingGameSummaries, gameId, self.__fetchRankedSummary, self.gameSummaries)

    async def __fetchRankedSummary(self, gameId, cache):
        async with self._summarySemaphore:
            if cache is not self.gameSummaries:
                return None
            summary = await self.getGameSummaryViaSgpQuietly(gameId)
        if cache is not self.gameSummaries:
            return None
        if summary:
            cache[str(gameId)] = summary
            while len(cache) > GAME_SUMMARY_CACHE_SIZE:
                cache.popitem(last=False)
        return summary

    async def getMatchHistoryViaSgpQuietly(self, puuid, startIndex=0, count=50, seconds=30):
        """
        Non-CN servers: one page of a player's history from Riot's match server
        (/match-history-query/v1/products/lol/player/{puuid}/SUMMARY), the same service as
        getGameSummaryViaSgpQuietly. Newest first, each game {'metadata', 'json'} where 'json'
        is the full match-v5 info (all participants). Same token discipline: the client's own
        token only goes to Riot's server. No retry, no LCU semaphore for the page itself;
        any failure (CN, no target, non-200, bad body, no answer within `seconds`) returns None,
        an empty list past the end
        """
        if self.inTencent:
            return None
        try:
            host, _ = await self.__matchSgpTarget()
            if not host:
                return None

            # cached token (one fetch per season sample, not per page), refreshed on a 401
            res = await self.__matchSgpGet(
                host, f"/match-history-query/v1/products/lol/player/{puuid}/SUMMARY",
                params={'startIndex': startIndex, 'count': count},
                timeout=aiohttp.ClientTimeout(total=seconds))
            if res is None:
                return None
            if res.status != 200:
                logger.warning(f"match SGP history({startIndex}+{count}) -> {res.status}", TAG)
                res.release()
                return None

            # ~120 KB per game: parse off the Qt event loop
            data = await asyncio.to_thread(json.loads, await res.read())
        except Exception as e:
            logger.warning(f"match SGP history({startIndex}+{count}) failed: {errorSummary(e)}", TAG)
            return None

        games = data.get('games') if isinstance(data, dict) else None
        return games if isinstance(games, list) else None

    async def probeReady(self):
        """
        Non-CN servers: looks up the match server and the client's token (both cached
        afterwards), so the match server requests that follow wait for neither. True when
        both are there; never raises except CancelledError
        """
        if self.inTencent:
            return False
        host, _ = await self.__matchSgpTarget()
        return bool(host) and bool(await self.getSGPtokenQuietly())

    async def probeMatchHistoryViaSgp(self, puuid, count):
        """
        Non-CN servers, for the performance log's probe (perf_log.probeAllies) only: asks Riot's
        match server for one player's latest `count` games, the request
        getMatchHistoryViaSgpQuietly makes, and returns how it answered:
        perf_log.ProbeAnswer(status, size of the body in bytes, seconds from the request to the
        end of the body, perf_log.fieldNames of a 200 answer or None, exception type name or
        None). The match server and token are looked up before the clock starts. None when
        there is nothing to ask (CN, no match server, no token); raises only CancelledError
        """
        if self.inTencent:
            return None
        host, _ = await self.__matchSgpTarget()
        if not host or not await self.getSGPtokenQuietly():
            return None

        begin = time.perf_counter()
        status, size = None, 0
        try:
            res = await self.__matchSgpGet(
                host, f"/match-history-query/v1/products/lol/player/{puuid}/SUMMARY",
                params={'startIndex': 0, 'count': count},
                timeout=aiohttp.ClientTimeout(total=30))
            if res is None:
                return None
            status = res.status
            body = await res.read()
            size = len(body)
        except Exception as e:
            return perf_log.ProbeAnswer(status, size, time.perf_counter() - begin, None,
                                        type(e).__name__)
        seconds = time.perf_counter() - begin

        if status != 200:
            return perf_log.ProbeAnswer(status, size, seconds, None, None)
        try:
            data = await asyncio.to_thread(json.loads, body)
        except ValueError as e:
            return perf_log.ProbeAnswer(status, size, seconds, None, type(e).__name__)
        return perf_log.ProbeAnswer(status, size, seconds, perf_log.fieldNames(data), None)

    async def getGameTimelineQuietly(self, gameId):
        '''
        对局时间线 ({'frames': [{'events', 'participantFrames', 'timestamp'}]}), 对局详情的
        "出装" 视图用. 与 getGameDetailByGameIdQuietly 一样不重试不弹窗, 任何失败返回 None
        '''
        try:
            async with self.semaphore:
                res = await self.__get(
                    f"/lol-match-history/v1/game-timelines/{gameId}")
                if res.status != 200:
                    res.release()
                    return None

                data = await res.json()
        except Exception as e:
            logger.warning(
                f"getGameTimelineQuietly({gameId}) failed: {errorSummary(e)}", TAG)
            return None

        return data if isinstance(data, dict) and data.get('frames') else None

    async def getRankedStatsByPuuidQuietly(self, puuid):
        '''
        与 getRankedStatsByPuuid 相同, 但只给可有可无的展示 (对局详情表的段位) 用:
        不走 @retry (失败不重试, 也不弹 lcuApiExceptionRaised), 任何失败返回 None.
        '''
        cache = self._displayRanks
        entry = cache.get(puuid)
        if self.semaphore is not None and entry and time.monotonic() - entry[0] < 60:
            return entry[1]
        return await self.__shareGameRequest(
            self._pendingDisplayRanks, puuid, self.__fetchDisplayRank, cache)

    async def __fetchDisplayRank(self, puuid, cache):
        try:
            async with self.semaphore:
                res = await self.__get(f"/lol-ranked/v1/ranked-stats/{puuid}")
                if res.status != 200:
                    res.release()
                    return None

                data = await res.json()
        except Exception as e:
            logger.warning(
                f"getRankedStatsByPuuidQuietly failed: {errorSummary(e)}", TAG)
            return None

        if not isinstance(data, dict) or "errorCode" in data:
            return None
        if data and cache is self._displayRanks:
            cache[puuid] = (time.monotonic(), data)
            cache.move_to_end(puuid)
            if len(cache) > 256:
                cache.popitem(last=False)
        return data

    @retry()
    async def getRankedStatsByPuuid(self, puuid):
        res = await self.__get(f"/lol-ranked/v1/ranked-stats/{puuid}")

        res = await res.json()

        if "errorCode" in res:
            raise SummonerRankInfoNotFound()

        return res

    @retry()
    async def setProfileBackground(self, skinId):
        data = {
            "key": "backgroundSkinId",
            "value": skinId,
        }

        res = await self.__post(
            "/lol-summoner/v1/current-summoner/summoner-profile", data=data
        )

        return await res.json()

    @retry()
    async def setProfileBackgroundAugments(self, contentId):
        data = {
            'key': 'backgroundSkinAugments',
            'value': contentId
        }

        res = await self.__post(
            "/lol-summoner/v1/current-summoner/summoner-profile", data=data
        )

        return await res.json()

    @retry()
    async def setOnlineStatus(self, message):
        data = {"statusMessage": message}
        res = await self.__put("/lol-chat/v1/me", data=data)

        return await res.json()

    @retry()
    async def setTierShowed(self, queue, tier, division):
        data = {
            "lol": {
                "rankedLeagueQueue": queue,
                "rankedLeagueTier": tier,
                "rankedLeagueDivision": division,
            }
        }

        res = await self.__put("/lol-chat/v1/me", data=data)

        return await res.json()

    @retry()
    async def reconnect(self):
        return await self.__post("/lol-gameflow/v1/reconnect")

    @retry()
    async def removeTokens(self):
        reference = await self.__get("/lol-chat/v1/me")
        reference = await reference.json()

        banner = reference['lol'].get('bannerIdSelected')

        data = {
            "challengeIds": [],
            "bannerAccent": banner,
        }

        res = await self.__post(
            "/lol-challenges/v1/update-player-preferences/", data=data
        )

        return await res.read()

    @retry()
    async def setProfileIcon(self, iconId):
        data = {"profileIconId": iconId}
        url = "/lol-summoner/v1/current-summoner/icon"

        res = await self.__put(url, data)
        return await res.json()

    @retry()
    async def getChatMe(self):
        res = await self.__get("/lol-chat/v1/me")
        return await res.json()

    @retry()
    async def getCurrentSummonerProfile(self):
        url = "/lol-summoner/v1/current-summoner/summoner-profile"

        res = await self.__get(url)
        return await res.json()

    @retry()
    async def removePrestigeCrest(self):
        ref = await self.__get('/lol-regalia/v2/current-summoner/regalia')
        ref = await ref.json()
        bannerType = ref.get("preferredBannerType")

        data = {
            "preferredCrestType": "prestige",
            "preferredBannerType": bannerType,
            'selectedPrestigeCrest': 22
        }

        res = await self.__put('/lol-regalia/v2/current-summoner/regalia', data=data)
        return await res.json()

    async def getLobby(self):
        '''
        获取当前组队大厅信息 (未在大厅时返回的 json 不含 members)
        '''
        res = await self.__get("/lol-lobby/v2/lobby")
        return await res.json()

    # one attempt: a replay after the client already created the lobby tears it down for a new one
    @retry(1)
    async def create5v5PracticeLobby(self, lobbyName, password):
        data = {
            "customGameLobby": {
                "configuration": {
                    "gameMode": "PRACTICETOOL",
                    "gameMutator": "",
                    "gameServerRegion": "",
                    "mapId": 11,
                    "mutators": {"id": 1},
                    "spectatorPolicy": "AllAllowed",
                    "teamSize": 5,
                },
                "lobbyName": lobbyName,
                "lobbyPassword": password,
            },
            "isCustom": True,
        }
        res = await self.__post("/lol-lobby/v2/lobby", data=data)
        return await res.json()

    @retry(lane='state')
    async def setOnlineAvailability(self, availability):
        data = {"availability": availability}

        res = await self.__put("/lol-chat/v1/me", data=data)
        return res

    @retry(lane='state')
    async def acceptMatchMaking(self):
        res = await self.__post("/lol-matchmaking/v1/ready-check/accept")
        return res

    @retry(lane='state')
    async def showClientUx(self):
        """Show the client's window and bring it to the front (also from minimized)"""
        res = await self.__post("/riotclient/ux-show")
        return res

    @retry(lane='state')
    async def getGameflowSession(self):
        # FIXME
        # 若刚进行完一场对局, 随后开启一盘自定义, 玩家在红色方且蓝色方没人时,
        # 该接口会返回上一局中蓝色方的队员信息 (teamOne or teamTwo)
        res = await self.__get("/lol-gameflow/v1/session")
        return await res.json()

    async def getGameflowSessionQuietly(self):
        """One optional refresh for a recording whose initial roster was incomplete."""
        try:
            async with self.stateSemaphore:
                res = await self.__get("/lol-gameflow/v1/session")
                if res.status != 200:
                    res.release()
                    return None
                return await res.json()
        except Exception as exc:
            logger.warning(f"gameflow snapshot: {errorSummary(exc)}", TAG)
            return None

    @retry(lane='state')
    async def getChampSelectSession(self):
        res = await self.__get("/lol-champ-select/v1/session")
        return await res.json()

    async def getChampSelectChatParticipants(self):
        '''
        Riot Client 本地接口 (非 LCU): 当前选人聊天房的全部参与者, 包括被 Riot 标为
        HIDDEN 的队友 (字段 puuid / game_name / game_tag / cid ...). 仅供 reveal-hidden.

        rcSess 为 None、非 200、任何异常都返回 [] —— 调用方把空列表当作
        "什么都揭示不了", 绝不影响原有选人流程. 故意不走 @retry:
        失败要静默, 不弹 lcuApiExceptionRaised.
        '''
        if self.rcSess is None:
            return []

        # 首选按聊天房过滤的接口; 非 200 或返回空名单 (实测会 200 + 空列表)
        # 再退到 reveal 实际使用的全量接口并按 cid 过滤
        participants = await self.__getChatParticipants(
            '/chat/v5/participants/champ-select')

        if not participants:
            logger.error(
                "reveal-hidden: /chat/v5/participants/champ-select empty or failed, "
                "falling back to /chat/v5/participants", TAG)
            participants = await self.__getChatParticipants('/chat/v5/participants')

        return [p for p in participants
                if isinstance(p, dict) and 'champ-select' in str(p.get('cid', 'champ-select'))]

    async def __getChatParticipants(self, path):
        '''Riot Client 聊天参与者列表; 非 200 / 异常 / 格式不对都返回 [].'''
        try:
            res = await self.rcSess.get(path, ssl=False)

            if res.status != 200:
                logger.error(f"reveal-hidden: {path} -> {res.status}", TAG)
                res.release()
                return []

            data = await res.json(content_type=None)
        except Exception as e:
            logger.error(
                f"reveal-hidden: {path} request failed: {errorSummary(e)}", TAG)
            return []

        participants = data.get('participants') if isinstance(data, dict) else None
        return participants if isinstance(participants, list) else []

    # 同意交换英雄
    @retry(lane='state')
    async def acceptTrade(self, id):
        await self.__post(f"/lol-champ-select/v1/session/trades/{id}/accept")
        await self.__post(f"/lol-champ-select/v1/ongoing-trade/{id}/clear")

    # 同意交换楼层
    @retry(lane='state')
    async def acceptSwap(self, id):
        await self.__post(f"/lol-champ-select/v1/session/swaps/{id}/accept")
        await self.__post(f"/lol-champ-select/v1/ongoing-swap/{id}/clear")

    @retry(1, lane='state')
    async def getBenchPickableChampions(self):
        async with await self.__get("/lol-champ-select/v1/pickable-champions") as res:
            return await res.json() if res.status == 200 else []

    # One POST only. A retry may replace a champion the player just chose by hand.
    async def benchSwap(self, championId):
        if type(championId) is not int or championId <= 0:
            raise ValueError("Invalid champion ID")
        async with await self.__post(f"/lol-champ-select/v1/session/bench/swap/{championId}") as res:
            return 200 <= res.status < 300

    # 获取当前选择英雄
    @retry(lane='state')
    async def getCurrentChampion(self):
        res = await self.__get("/lol-champ-select/v1/current-champion")
        return await res.json()

    # 摇骰子
    # one attempt: a replay rerolls again (spends another reroll, loses the new champion)
    @retry(1, lane='state')
    async def reroll(self):
        res = await self.__post("/lol-champ-select/v1/session/my-selection/reroll")
        return await res.json()

    # 选择英雄
    @retry(lane='state')
    async def selectChampion(self, actionsId, championId, completed=None):
        data = {
            "championId": championId,
            'type': 'pick',
        }

        if completed:
            data['completed'] = True

        res = await self.__patch(
            f"/lol-champ-select/v1/session/actions/{actionsId}", data=data)

        return await res.read()

    # 禁用英雄
    @retry(lane='state')
    async def banChampion(self, actionsId, championId, completed=None):
        data = {
            "championId": championId,
            'type': 'ban',
        }

        if completed:
            data['completed'] = completed

        res = await self.__patch(
            f"/lol-champ-select/v1/session/actions/{actionsId}", data=data)

        return await res.read()

    # 空ban：选 "None"(championId=-1) 完成 ban action
    # 已验证：该 PATCH 返回 204，等价于客户端里选 "None" 后锁定，即不 ban 任何英雄
    @retry(lane='state')
    async def emptyBan(self, actionsId):
        data = {
            "championId": -1,
            "type": "ban",
            "completed": True,
        }
        res = await self.__patch(
            f"/lol-champ-select/v1/session/actions/{actionsId}", data=data)

        return await res.read()

    # 获取皮肤轮盘
    @retry()
    async def getSkinCarousel(self):
        # res = await self.__get("/lol-champ-select/v1/pickable-skin-ids") //这个是所有可用的皮肤，不是自己可用的皮肤--!
        res = await self.__get("/lol-champ-select/v1/skin-carousel-skins")
        return await res.json()

    # 选皮肤、召唤师技能
    @retry()
    async def selectConfig(self, skinId, spell1Id=None, spell2Id=None, wardSkinId=None):
        data = {
            "selectedSkinId": skinId
        }

        # 4-点燃 12-闪现 14-传送 **推测未验证**
        if spell1Id:
            data["spell1Id"] = spell1Id
        if spell2Id:
            data["spell2Id"] = spell2Id
        if wardSkinId:
            # 不知道是什么，默认-1
            data["wardSkinId"] = wardSkinId

        res = await self.__patch("/lol-champ-select/v1/session/my-selection", data)
        return await res.json()

    @retry()
    async def getSummonerById(self, summonerId):
        res = await self.__get(f"/lol-summoner/v1/summoners/{summonerId}")

        return await res.json()

    # @retry()
    async def getGameStatus(self, *, fallback='None'):
        """Use the idle phase by default. Callers that need a confirmed phase can pass fallback=None."""
        res = await self.__get("/lol-gameflow/v1/gameflow-phase")
        status = res.status
        res = await res.text()

        # A phase is a JSON string. The client may answer with an error object while starting.
        if status != 200 or len(res) < 2 or not (res.startswith('"') and res.endswith('"')):
            logger.warning(f"gameflow phase answered {status}, using fallback", TAG)
            return fallback

        return res[1:-1]

    @retry(lane='state')
    async def getMapSide(self):
        res = await self.__get("/lol-champ-select/v1/pin-drop-notification")
        res = await res.json()

        return res.get("mapSide", "")

    @retry(lane='state')
    async def getReadyCheckStatus(self):
        res = await self.__get("/lol-matchmaking/v1/ready-check")

        return await res.json()

    async def __createRunePage(self, page):
        res = await self.__post("/lol-perks/v1/pages", data=page)
        res.release()
        if not res.ok:
            raise RunePageError("create", res.status)

    async def __deleteRunePage(self, id):
        res = await self.__delete(f"/lol-perks/v1/pages/{id}")
        res.release()
        # 404: the page is gone (aiohttp sends a DELETE again after a dropped connection)
        if not res.ok and res.status != 404:
            raise RunePageError("delete", res.status)

    # one attempt: a replay after the client already created the page makes a duplicate
    @retry(1, lane='state')
    async def setRunePage(self, name, primaryId, secondaryId, perks):
        """
        Replaces the current rune page. The old page is deleted once the new one exists. If the
        client refuses the new one with a 4xx status (every page slot is in use), the old page is
        deleted first, and created again when the new one still fails
        """
        res = await self.__get("/lol-perks/v1/currentpage")
        old = await res.json() if res.status == 200 else None
        if old is not None and not old['isDeletable']:
            old = None

        page = {
            "name": name,
            "primaryStyleId": primaryId,
            "subStyleId": secondaryId,
            "selectedPerkIds": perks,
            "current": True
        }

        try:
            await self.__createRunePage(page)
        except RunePageError as e:
            # 5xx: the client cannot create pages now, so it could not restore the old one either
            if old is None or e.status >= 500:
                raise
        else:
            if old is not None:
                try:
                    await self.__deleteRunePage(old['id'])
                except Exception as e:
                    logger.warning(f"old rune page not deleted: {errorSummary(e)}", TAG)
            return

        backup = {key: old[key] for key in page if key != "current"}
        backup["current"] = True

        try:
            await self.__deleteRunePage(old['id'])
            await self.__createRunePage(page)
        except (Exception, CancelledError) as e:
            # a refused delete left the old page in place
            if not (isinstance(e, RunePageError) and e.step == "delete"):
                try:
                    await self.__createRunePage(backup)
                except Exception as err:
                    logger.error(f"old rune page not restored: {errorSummary(err)}", TAG)
            raise

    async def spectate(self, summonerName):
        info = await self.getSummonerByName(summonerName)
        puuid = info.get('puuid')

        if not puuid:
            raise SummonerNotFound()

        data = {
            'allowObserveMode': 'ALL',
            'dropInSpectateGameId': summonerName,
            'gameQueueType': "",
            'puuid': puuid,
        }

        res = await self.__post(
            "/lol-spectator/v1/spectate/launch", data=data)

        res = await res.read()

        if res != b'':
            raise SummonerNotInGame()

        return res

    def canSpectateDirectly(self):
        """Only the connected Tencent gateway can supply command-line spectator credentials."""
        return bool(self.inTencent and self.server and self.sgpSess and self.sgpToken)

    async def spectateDirectly(self, summonerName):
        if not self.canSpectateDirectly():
            return False
        session = self.sgpSess
        info = await self.getSummonerByName(summonerName)
        puuid = info.get('puuid') if isinstance(info, dict) else None

        if not puuid:
            raise SummonerNotFound()

        # The client can disconnect or switch regions while either lookup is in flight.
        if self.sgpSess is not session or not self.canSpectateDirectly():
            return False
        info = await self.getSummonerGamingInfoByPuuidViaSgp(puuid)
        if self.sgpSess is not session or not self.canSpectateDirectly():
            return False

        credentials = info.get('playerCredentials') if isinstance(info, dict) else None
        if not isinstance(credentials, dict):
            raise SummonerNotInGame()

        # 观战参数被拼进单个进程 argv; 远程 SGP 凭据若含空白字符会注入额外命令行
        # token, 这里校验各字段非空且不含空白
        for _k in ('observerServerIp', 'observerServerPort',
                   'observerEncryptionKey', 'gameId'):
            value = credentials.get(_k)
            if not value or any(c.isspace() or c == '\0' for c in str(value)):
                logger.error(f"invalid spectator credential {_k}", TAG)
                raise SummonerNotInGame()

        params = (f"spectator {credentials['observerServerIp']}"
                  f":{credentials['observerServerPort']}"
                  f" {credentials['observerEncryptionKey']}"
                  f" {credentials['gameId']}"
                  f" {self.server}")

        # The first saved installation may belong to a different client or region.
        lolFolder = await self.getInstallFolder()
        if self.sgpSess is not session or not self.canSpectateDirectly():
            return False
        if not isinstance(lolFolder, str) or not lolFolder:
            folders = cfg.get(cfg.lolFolder)
            lolFolder = folders[0] if isinstance(folders, (list, tuple)) and len(folders) == 1 else ""
        try:
            if platform.IS_WINDOWS:
                gameBinary = platform.win_game_exe_path(lolFolder)
                if not gameBinary:
                    raise FileNotFoundError()
                # The game needs this working directory, but the Qt process must keep its own.
                subprocess.Popen([gameBinary, params], cwd=os.path.dirname(gameBinary))
            else:
                appPath = platform.mac_lol_app_path(lolFolder)
                gameDir = platform.mac_game_dir_from_folder(appPath or lolFolder)
                gameBinary = os.path.join(gameDir, "League of Legends")
                if not os.path.isabs(gameBinary) or not os.path.isfile(gameBinary):
                    raise FileNotFoundError()
                subprocess.Popen([gameBinary, params])
        except (OSError, ValueError) as e:
            logger.error(f"spectateDirectly launch failed: {errorSummary(e)}", TAG)
            return False
        return True

    async def dodge(self):
        data = {
            "destination": 'lcdsServiceProxy',
            "method": 'call',
            "args": '["", "teambuilder-draft", "quitV2", ""]'
        }

        res = await self.__post("/lol-login/v1/session/invoke", data=data)

        return await res.json()

    async def getConversations(self):
        res = await self.__get("/lol-chat/v1/conversations")

        return await res.json()

    async def getHelp(self):
        res = await self.__get("/help")

        return await res.json()

    @retry()
    async def sendFriendRequest(self, name):
        summoner = await self.getSummonerByName(name)
        # an unknown name answers with an error body (no summonerId); SummonerNotFound is not retried
        if not isinstance(summoner, dict) or not summoner.get('summonerId'):
            raise SummonerNotFound()

        data = {
            "name": name,
        }

        await self.__post('/lol-chat/v1/friend-requests', data=data)

    @retry()
    def sendNotificationMsg(self, title, content):
        data = {
            "critical": True,
            "data": {
                "details": content,
                "title": title,
            },
            "detailKey": 'pre_translated_details',
            "dismissible": True,
            "id": 0,
            "state": 'toast',
            "titleKey": 'pre_translated_title',
            "type": 'ranked_summary',
        }

        res = self.__post(
            "/player-notifications/v1/notifications", data=data).json()

        return res

    async def automationSnapshot(self, uri):
        """An absent resource (e.g. no open ballot) is a normal startup state."""
        async with self.stateSemaphore:
            res = await self.__get(uri + '/' if uri == BALLOT else uri)
            if res.status == 404:
                await res.read()
                return None
            res.raise_for_status()
            return await res.json()

    async def getEogStatus(self):
        return await self.automationSnapshot('/lol-lobby/v2/party/eog-status')

    @clientGone
    async def getGameOptions(self):
        """The in-game settings the client holds, ``{'game': {section: {name: value}}, 'input':
        {...}}`` with typed values; None while it is still loading them after the login."""
        if not await self.automationSnapshot('/lol-game-settings/v1/ready'):
            return None
        return {kind: await self.automationSnapshot(f'/lol-game-settings/v1/{kind}-settings')
                for kind in ('game', 'input')}

    @clientGone
    async def patchGameOptions(self, kind, data):
        """Change some in-game settings of the logged-in account; the request the client's own
        settings page sends. ``kind``: 'game' or 'input'."""
        async with self.stateSemaphore:
            res = await self.__patch(f'/lol-settings/v2/account/GamePreferences/{kind}-settings',
                                     {'schemaVersion': 1, 'data': data})
            res.raise_for_status()
            await res.read()

    @clientGone
    async def saveGameOptions(self):
        """Have the client write its in-game settings to its files and the account."""
        await self._automationPost('/lol-game-settings/v1/save')

    @clientGone
    async def reloadGameOptions(self):
        """Have the client read the settings files again, as it does after a game."""
        await self._automationPost('/lol-game-settings/v1/reload-post-game')

    async def _automationPost(self, path, data=None, valid=None, onSubmit=None):
        # Never retry a write or retain a chat message in the crash report's call stack.
        async with self.stateSemaphore:
            if valid and not valid():
                return
            # Reserve at dispatch. Only a failure to establish a connection proves
            # the client never saw this POST. A lost response must not undo it.
            undo = onSubmit() if onSubmit else None
            try:
                res = await self.__post(path, data)
            except (ConnectionRefusedError, aiohttp.ClientConnectorError, aiohttp.ConnectionTimeoutError):
                if undo:
                    undo()
                raise
            res.raise_for_status()
            return await res.read()

    async def honor(self, puuid, valid, onSubmit):
        await self._automationPost('/lol-honor/v1/honor', {'honorType': 'HEART', 'recipientPuuid': puuid},
                                   valid, onSubmit)

    async def finishBallot(self, valid):
        await self._automationPost('/lol-honor/v1/ballot', valid=valid)

    async def completeMissions(self):
        await self._automationPost('/lol-pre-end-of-game/v1/complete/missions-celebration')

    async def startSearch(self, onSubmit=None):
        await self._automationPost('/lol-lobby/v2/lobby/matchmaking/search', onSubmit=onSubmit)

    async def cancelSearch(self):
        async with self.stateSemaphore:
            res = await self.__delete('/lol-lobby/v2/lobby/matchmaking/search')
            res.raise_for_status()
            await res.read()

    async def sendChat(self, conversation, body, kind='chat', onSubmit=None):
        await self._automationPost(f"/lol-chat/v1/conversations/{quote(conversation, safe='')}/messages", {
            'body': body, 'fromPid': '', 'fromSummonerId': 0, 'id': conversation,
            'isHistorical': False, 'timestamp': '', 'type': kind,
        }, onSubmit=onSubmit)

    async def autoPlayAgain(self, onSubmit):
        return await self._automationPost("/lol-lobby/v2/play-again", onSubmit=onSubmit)

    @manualLobbyReturn
    @retry()
    async def playAgain(self):
        res = await self.__post("/lol-lobby/v2/play-again")
        res.raise_for_status()
        return await res.read()

    @retry()
    async def getClientZoom(self):
        res = await self.__get("/riotclient/zoom-scale")

        return await res.json()

    async def getGameReplay(self, gameId):
        data = {"componentType": "replay-button_match-history", "gameId": gameId}
        res = await self.__post(f"/lol-replays/v1/rofls/{gameId}/download", data=data)

        return res

    async def getReplayMetadata(self, gameId):
        res = await self.__get(f"/lol-replays/v1/metadata/{gameId}")

        return await res.json()

    async def getReplayPath(self):
        res = await self.__get("/lol-replays/v1/rofls/path")

        return await res.json()

    @retry(secret=True)
    async def getSGPtoken(self):
        res = await self.__json_retry_get("/entitlements/v1/token")

        if 'accessToken' not in res:
            raise ReferenceError()

        return res['accessToken']

    async def restartClient(self):
        res = await self.__post("/riotclient/kill-and-restart-ux")

        return res

    async def getSummonerGamesByPuuidViaSGP(self, puuid, begIdx, endIdx):
        logger.debug(
            f"getSummonerGamesByPuuidViaSGP called, {puuid = }", TAG)

        url = f"/match-history-query/v1/products/lol/player/{puuid}/SUMMARY"
        params = {
            'startIndex': begIdx,
            'count': endIdx - begIdx + 1,
        }

        res = await self.__sgp__get(url, params)
        return await res.json()

    async def getSummonerGamingInfoByPuuidViaSgp(self, puuid):
        logger.debug("getSummonerGamingInfoByPuuidViaSgp called", TAG)

        url = f"/gsm/v1/ledge/spectator/region/{self.server.lower()}/puuid/{puuid}"
        res = await self.__sgp__get(url)
        return await res.json()

    async def getRankedStatsByPuuidViaSGP(self, puuid):
        logger.debug(
            f"getRankedStatsByPuuidViaSGP called, {puuid = }", TAG)

        url = f'/leagues-ledge/v2/rankedStats/puuid/{puuid}'
        res = await self.__sgp__get(url)
        res = await res.json()

        if "errorCode" in res:
            raise SummonerRankInfoNotFound()

        return res

    async def getSummonerByPuuidViaSGP(self, puuid):
        """
        该接口的返回值与 `self.getSummonerByPuuid()` 相比，拿不到召唤师的 `tagLine`
        即数字编号信息
        """
        logger.debug(
            f"getSummonerByPuuidViaSGP called, {puuid = }", TAG)

        url = f"/summoner-ledge/v1/regions/{self.server.lower()}/summoners/puuid/{puuid}"

        res = await self.__sgp__get(url)
        return await res.json()

    def isInTencent(self):
        return self.inTencent

    @needLcu()
    async def __get(self, path, params=None):
        return await self.lcuSess.get(path, params=params, ssl=False)

    @needLcu()
    async def __post(self, path, data=None):
        headers = {"Content-type": "application/json"}
        return await self.lcuSess.post(path, json=data, headers=headers, ssl=False)

    @needLcu()
    async def __put(self, path, data=None):
        return await self.lcuSess.put(path, json=data, ssl=False)

    @needLcu()
    async def __delete(self, path):
        return await self.lcuSess.delete(path, ssl=False)

    @needLcu()
    async def __patch(self, path, data=None):
        return await self.lcuSess.patch(path, json=data, ssl=False)

    async def __sgp__get(self, path, params=None):
        assert self.inTencent

        headers = {
            "Authorization": f"Bearer {self.sgpToken}"
        }

        return await self.sgpSess.get(path, params=params, headers=headers)

    def getLoginSummonerByPid(self, pid):
        """
        Synchronous (called while building the change-client dialog): a short timeout keeps a
        hung or just-closed client from freezing the UI. Returns None when the client does not
        answer or answers with an error.
        """
        try:
            port, token, _ = getPortTokenServerByPid(pid)
            res = requests.get(f'https://127.0.0.1:{port}/lol-summoner/v1/current-summoner',
                               auth=('riot', token), verify=False,
                               timeout=LOGIN_SUMMONER_TIMEOUT)
            summoner = res.json() if res.ok else None
        except Exception as e:
            logger.warning(f"getLoginSummonerByPid failed: {type(e).__name__}", TAG)
            return None

        return summoner if isinstance(summoner, dict) else None


class JsonManager:
    def __init__(self, itemData, spellData, runeData, queueData, champions, skins, perks, augments):
        self.items = {item["id"]: item["iconPath"] for item in itemData}
        # 物品悬浮提示用: 名称 / 总价 / 描述 (描述是 LoL 自定义标签的富文本)
        self.itemInfo = {item["id"]: {"name": item.get("name", ""),
                                      "description": item.get("description", ""),
                                      "priceTotal": item.get("priceTotal", 0)}
                         for item in itemData}
        self.spells = {item["id"]: item["iconPath"] for item in spellData[:-3]}
        self.runes = {item["id"]: {"icon": item["iconPath"],
                                   'name': item['name'],
                                   'desc': item['longDesc']
                                   } for item in runeData}

        for item in self.runes.values():
            desc: str = item['desc']

            # 移除除了 <br>、<i>、</i>、<font color='xxx'> 和 </font> 以外的所有 html 标签
            partten = r"(?!<br\s*/?>|<i>|</i>|<b>|</b>|<font color='[^']+'>|</font>)(<[^>]+>)"
            desc = re.sub(partten, '', desc)

            # 移除末尾多余的换行
            item['desc'] = desc.strip().strip("<br>")

        self.champs = {item["id"]: item["name"] for item in champions}
        # Champion classes from champion-summary.json, e.g. ['mage', 'support'] (first = primary)
        self.champRoles = {item["id"]: item.get("roles") or [] for item in champions}

        self.champions = {item: {"skins": {}} for item in self.champs.values()}
        with open("app/resource/i18n/gamemodes.json", encoding="utf-8") as f:
            self.queueNames = json.load(f)
        self.queues = {
            item["id"]: {"mapId": item["mapId"], "name": item["name"]}
            for item in queueData
        }

        self.perks: dict = perks
        self.perkStyles: dict = None

        # 给高贵的名人堂皮肤一个专属于它们的成员变量（划掉）
        # 名人堂皮肤里有 augments 参数，使用它们可以让召唤师生涯背景带上签名^^_
        # ref: https://github.com/Hanxven/LeagueAkari
        self.skinAugments = {}

        for item in skins.values():
            championId = item["id"] // 1000
            champion = self.champions[self.champs[championId]]

            if 'questSkinInfo' in item:
                for tier in item['questSkinInfo']['tiers']:
                    champion["skins"][tier["name"]] = {
                        "skinId": tier["id"],
                        'splashPath': tier['splashPath'],
                        'uncenteredSplashPath': tier['uncenteredSplashPath']
                    }
                    champion["id"] = championId

                    if 'skinAugments' in tier and 'augments' in tier['skinAugments']:
                        contentId = tier['skinAugments']['augments'][0]['contentId']
                        self.skinAugments[tier['id']] = contentId
            else:
                champion["skins"][item["name"]] = {
                    "skinId": item["id"],
                    'splashPath': item['splashPath'],
                    'uncenteredSplashPath': item['uncenteredSplashPath']
                }
                champion["id"] = championId

                if 'skinAugments' in item and 'augments' in item['skinAugments']:
                    contentId = item['skinAugments']['augments'][0]['contentId']
                    self.skinAugments[item['id']] = contentId

        self.cherryAugments = {
            item['id']: item
            for item in augments}

    def getItemInfo(self, itemId):
        return self.itemInfo.get(itemId)

    def getItemIconPath(self, iconId):
        if iconId != 0:
            try:
                return self.items[iconId]
            except:
                logger.error(f"getItemIconPath, iconId: {iconId}", tag=TAG)

        return "/lol-game-data/assets/ASSETS/Items/Icons2D/gp_ui_placeholder.png"

    def getSummonerSpellIconPath(self, spellId):
        if spellId != 0:
            return self.spells[spellId]
        else:
            return "/lol-game-data/assets/data/spells/icons2d/summoner_empty.png"

    def getRuneIconPath(self, runeId):
        try:
            return self.runes[runeId]['icon']
        except:
            for item in self.perks['styles']:
                if item['id'] == runeId:
                    return item['iconPath']

    def getRuneName(self, runeId):
        return self.runes[runeId]['name']

    def getRuneDesc(self, runeId):
        return self.runes[runeId]['desc']

    def getSummonerProfileIconPath(self, iconId):
        return f"/lol-game-data/assets/v1/profile-icons/{iconId}.jpg"

    def getChampionIconPath(self, championId):
        return f"/lol-game-data/assets/v1/champion-icons/{championId}.png"

    def getMapNameById(self, mapId):
        maps = {
            -1: ("特殊地图", "Special map"),
            11: ("召唤师峡谷", "Summoner's Rift"),
            12: ("嚎哭深渊", "Howling Abyss"),
            21: ("极限闪击", "Nexus Blitz"),
            30: ("斗魂竞技场", "Arena"),
        }

        chinese, source = maps.get(mapId, maps[-1])
        return chinese if isChineseText() else QCoreApplication.translate("GameMode", source)

    def getNameMapByQueueId(self, queueId):
        # Custom games get their map from the match, not the queue.
        name = "自定义" if queueId == 0 else self.queues[queueId]["name"]
        if not isChineseText():
            # Normalize the CN client's labels to the catalog's English keys.
            source = self.queueNames.get(name, name)
            name = QCoreApplication.translate("GameMode", source)

        result = {"name": name}
        if queueId != 0:
            result["map"] = self.getMapNameById(self.queues[queueId]["mapId"])
        return result

    def getMapIconByMapId(self, mapId, win):
        result = "victory" if win else "defeat"
        if mapId == 11:
            mapName = "sr"
        elif mapId == 12:
            mapName = "ha"
        elif mapId == 30:
            mapName = "arena"
        else:
            mapName = "other"

        return f"app/resource/images/{mapName}-{result}.png"

    def getChampionList(self):
        return [item for item in self.champions.keys()]

    def getChampionIdList(self):
        return list(self.champs.keys())

    def getChampions(self):
        return self.champs

    def getSkinListByChampionName(self, championName):
        try:
            return [item for item in self.champions[championName]["skins"].items()]
        except:
            return []

    def getSkinIdByChampionAndSkinName(self, championName, skinName):
        return self.champions[championName]["skins"][skinName]["skinId"]

    def getChampionIdByName(self, championName):
        return self.champions[championName]["id"]

    def getChampionNameById(self, championId):
        for cid in self.champs.keys():
            if cid == championId:
                return self.champs[cid]

    def getSkinAugments(self, skinId):
        return self.skinAugments.get(skinId)

    def getPerkStyles(self):
        return self.perkStyles

    def getAugmentsIconPath(self, augmentId):
        try:
            return self.cherryAugments[augmentId]['augmentSmallIconPath']

        except:
            return "/lol-game-data/assets/ASSETS/Items/Icons2D/gp_ui_placeholder.png"

    def getAugmentsName(self, augmentId):
        return self.cherryAugments[augmentId]['nameTRA']


connector = LolClientConnector()
