"""Champ-select automation and other client control: auto pick / ban / swap / trade / complete,
the OP.GG build window and the LCU window fix. Reads ``cfg``, drives the client through
``connector`` and emits ``signalBus`` signals."""
import ctypes
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace

import asyncio

from ..common.config import cfg
from .aram_bench import AramBenchSwap
from .connector import connector
from ..common.signals import signalBus
from ..common import platform


class ChampionSelection:
    def __init__(self):
        self.isChampionShowed = False
        self.isChampionBanned = False
        self.isChampionPicked = False
        self.isChampionPickedCompleted = False
        self.isSkinPicked = False
        self.opggShowChampionId = None

        # 自己亮着的, 或 autoPick 选上的英雄
        self.shownChampionId = None
        # 最近一次 session 事件中双方 ban 掉的英雄
        self.bans = set()
        # 每次 reset 都会更换: 等待结束后与等待前的不同, 说明已经是另一次选人了,
        # 此时不再执行操作, 并返回 True 让旧事件到此为止
        self.token = object()
        self.aramBench = AramBenchSwap()

    def reset(self):
        self.aramBench.stop()
        self.__init__()

    def updateAramBench(self, session):
        self.aramBench.update(session, connector)

    @staticmethod
    def getBans(session):
        """
        双方 ban 掉的英雄

        排位和普通征召里 `session['bans']` 一直是空的, 只有 `actions` 里有; 部分自定义对局才会填 `bans`
        """
        bans = {*session['bans']['myTeamBans'], *session['bans']['theirTeamBans']}

        for actionGroup in session['actions']:
            for action in actionGroup:
                if action['type'] == 'ban' and action['completed']:
                    bans.add(action['championId'])

        return bans

    @contextmanager
    def attempt(self, flag):
        """
        执行一次自动操作: 进入时就置位 `flag`, 等待期间的 session 事件不会重复执行;
        退出时 `done` 不为 True (出错 / 取消 / 没有执行) 则复位, 由之后的事件重试
        """
        token = self.token
        action = SimpleNamespace(done=False)
        setattr(self, flag, True)

        try:
            yield action
        finally:
            if not action.done and self.token is token:
                setattr(self, flag, False)


async def autoSwap(data, selection: ChampionSelection):
    """
    选用顺序交换请求发生时，自动接受
    """

    if not cfg.get(cfg.autoAcceptCeilSwap):
        return

    for pickOrderSwap in data['pickOrderSwaps']:
        if 'RECEIVED' == pickOrderSwap['state']:
            token = selection.token
            await asyncio.sleep(0.5)

            if selection.token is not token:
                return True

            await connector.acceptSwap(pickOrderSwap['id'])

            if selection.token is token:
                selection.isChampionPickedCompleted = False

            return True


async def autoTrade(data, selection):
    """
    英雄交换请求发生时，自动接受
    """
    if not cfg.get(cfg.autoAcceptChampTrade):
        return False

    for trade in data['trades']:
        if 'RECEIVED' == trade['state']:
            token = selection.token
            await asyncio.sleep(0.5)

            if selection.token is not token:
                return True

            await connector.acceptTrade(trade['id'])

            return True

    return False


async def showOpggBuild(data, selection: ChampionSelection):
    cellId = data['localPlayerCellId']

    # 只有在英雄已经选定后才会尝试刷新 OPGG 界面
    for actionGroup in data['actions']:
        # 这里必须遍历完所有的 actorCellId == cellId 的所有 action
        for action in actionGroup:
            if not action['actorCellId'] == cellId:
                continue

            if action['type'] != 'pick':
                continue

            if not action['completed']:
                return False

    # 拿一下位置和英雄 ID
    for player in data['myTeam']:
        if player['cellId'] == cellId:
            position = player.get('assignedPosition', "")
            championId = player['championId'] or player['championPickIntent']
            break

    # 大乱斗模式下，即使锁定了也可能会换英雄，这里判断一下
    if championId == selection.opggShowChampionId:
        return False

    map = {
        'top': "TOP",
        'jungle': "JUNGLE",
        'middle': "MID",
        'bottom': "ADC",
        'utility': "SUPPORT",
    }

    position = map.get(position, "")

    if championId == 0:
        return False

    # 只有召唤师峡谷的征召模式才有分路
    if position:
        mode = 'ranked'
    # 判断一下是不是大乱斗
    elif data.get('benchEnabled'):
        mode = "aram"
    # 不知道怎么判断斗魂竞技场，用这种方式判断一下吧
    elif len(data['myTeam']) == 2:
        mode = 'arena'
    else:
        mode = ""

    selection.opggShowChampionId = championId

    signalBus.toOpggBuildInterface.emit(championId, mode, position)

    return True


async def autoPick(data, selection: ChampionSelection):
    """
    自动选用英雄
    """

    if not cfg.get(cfg.enableAutoSelectChampion):
        return

    localPlayerCellId = data['localPlayerCellId']
    # 等待过 autoBanDelay 的事件, data 里的 ban 可能已经不是最新的
    bans = selection.getBans(data) | selection.bans

    for player in data['myTeam']:
        if player["cellId"] != localPlayerCellId:
            continue

        shown = player['championId'] or player['championPickIntent']
        if shown and shown not in bans:
            selection.shownChampionId = shown
            selection.isChampionPicked = True

        break

    # 已经选过了, 除非选过的英雄之后被 ban, 才换下一个
    if selection.isChampionPicked and selection.shownChampionId not in bans:
        return

    # 自动 ban 还没完成, 由 ban 完之后的事件再选
    if selection.isChampionBanned and any(
            action['actorCellId'] == localPlayerCellId and action['type'] == 'ban' and action['isInProgress']
            for actionGroup in data['actions'] for action in actionGroup):
        return

    pos = next(filter(lambda x: x['cellId'] ==
               localPlayerCellId, data['myTeam']), None)
    pos = pos.get('assignedPosition')

    if pos == 'top':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionTop))
    elif pos == 'jungle':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionJug))
    elif pos == 'middle':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionMid))
    elif pos == 'bottom':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionBot))
    elif pos == 'utility':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionSup))
    else:
        candidates = []

    candidates.extend(cfg.get(cfg.autoSelectChampion))

    candidates = [x for x in candidates if x not in bans]

    if not candidates:
        selection.isChampionPicked = True
        return

    championId = candidates[0]

    for actionGroup in reversed(data['actions']):
        for action in actionGroup:
            if (action["actorCellId"] == localPlayerCellId
                    and action['type'] == "pick"):

                selection.shownChampionId = championId
                with selection.attempt('isChampionPicked') as attempt:
                    await connector.selectChampion(action['id'], championId)
                    attempt.done = True

                return True


async def autoComplete(data, selection: ChampionSelection):
    """
    超时自动选定（当前选中英雄）
    """
    isAutoCompleted = cfg.get(cfg.enableAutoSelectTimeoutCompleted)
    if not isAutoCompleted or selection.isChampionPickedCompleted:
        return

    if (localPlayerCellId := data.get('localPlayerCellId', None)) is None:
        return

    for actionGroup in reversed(data['actions']):
        for action in actionGroup:
            if action['actorCellId'] != localPlayerCellId:
                continue

            if action['type'] != 'pick':
                continue

            if not action['isInProgress']:
                return False

            if action['completed']:
                selection.isChampionPickedCompleted = True
                return False

            break

    selection.isChampionPickedCompleted = True

    token = selection.token
    sleepTime = int(data['timer']['adjustedTimeLeftInPhase'] / 1000) - 2
    await asyncio.sleep(sleepTime)

    data = await connector.getChampSelectSession()

    if selection.token is not token:
        return True

    # 有人秒退, 已经不在选人
    if not data.get('myTeam'):
        return

    # 双方选过的英雄
    cantSelect = []

    championIntent = 0
    for actionGroup in data['actions']:
        for action in actionGroup:
            if (action['type'] == 'pick' and action['completed']
                    and action['actorCellId'] != localPlayerCellId):
                cantSelect.append(action['championId'])

            if action['actorCellId'] != localPlayerCellId:
                continue

            if action['type'] != 'pick':
                continue

            if action['completed']:
                return

            # 现在亮着的英雄
            championIntent = action['championId']
            actionId = action['id']

    if not championIntent:
        return

    cantSelect.extend(selection.getBans(data))

    if championIntent not in cantSelect:
        await connector.selectChampion(actionId, championIntent, True)
        return True

    pos = next(filter(lambda x: x['cellId'] ==
               localPlayerCellId, data['myTeam']), None)
    pos = pos.get('assignedPosition')

    if pos == 'top':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionTop))
    elif pos == 'jungle':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionJug))
    elif pos == 'middle':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionMid))
    elif pos == 'bottom':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionBot))
    elif pos == 'utility':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionSup))
    else:
        candidates = []

    candidates.extend(cfg.get(cfg.autoSelectChampion))

    candidates = [x for x in candidates if x not in cantSelect]

    if len(candidates) == 0:
        return

    await connector.selectChampion(actionId, candidates[0], True)

    return True


async def autoBan(data, selection: ChampionSelection):
    """
    自动禁用英雄
    """
    isAutoBan = cfg.get(cfg.enableAutoBanChampion)
    isEmptyBan = cfg.get(cfg.enableEmptyBan)

    if not isAutoBan and not isEmptyBan:
        return

    # 正在等待 autoBanDelay 的那次调用要用最新的 ban
    selection.bans = selection.getBans(data)

    if selection.isChampionBanned:
        return

    token = selection.token
    localPlayerCellId = data['localPlayerCellId']
    for actionGroup in data['actions']:
        for action in actionGroup:
            if (action["actorCellId"] == localPlayerCellId
                    and action['type'] == 'ban'
                    and action["isInProgress"]):

                # 空ban：到自己的 ban 位时，延迟后选 "None"(championId=-1) 完成 ban
                # championId=0 的 PATCH 与 /complete 均被客户端拒绝，故改用 -1 并打日志确认
                # 优先级高于按英雄自动 ban
                if isEmptyBan:
                    with selection.attempt('isChampionBanned') as attempt:
                        await asyncio.sleep(cfg.get(cfg.autoBanDelay))

                        if selection.token is not token:
                            return True

                        await connector.emptyBan(action['id'])
                        attempt.done = True

                    return True

                pos = next(
                    filter(lambda x: x['cellId'] == localPlayerCellId, data['myTeam']), None)
                pos = pos.get('assignedPosition')

                if pos == 'top':
                    candidates = deepcopy(cfg.get(cfg.autoBanChampionTop))
                elif pos == 'jungle':
                    candidates = deepcopy(cfg.get(cfg.autoBanChampionJug))
                elif pos == 'middle':
                    candidates = deepcopy(cfg.get(cfg.autoBanChampionMid))
                elif pos == 'bottom':
                    candidates = deepcopy(cfg.get(cfg.autoBanChampionBot))
                elif pos == 'utility':
                    candidates = deepcopy(cfg.get(cfg.autoBanChampionSup))
                else:
                    candidates = []

                candidates.extend(cfg.get(cfg.autoBanChampion))

                with selection.attempt('isChampionBanned') as attempt:
                    # 给队友一点预选的时间
                    await asyncio.sleep(cfg.get(cfg.autoBanDelay))

                    isFriendly = cfg.get(cfg.pretentBan)
                    if isFriendly:
                        session = await connector.getChampSelectSession()

                    if selection.token is not token:
                        return True

                    bans = selection.bans

                    if isFriendly:
                        myTeam = session.get("myTeam")

                        if not myTeam:
                            return

                        bans = selection.getBans(session)
                        intents = [player["championPickIntent"]
                                   for player in myTeam]
                        candidates = [x for x in candidates if x not in intents]

                    candidates = [x for x in candidates if x not in bans]

                    if not candidates:
                        return

                    championId = candidates[0]
                    await connector.banChampion(action['id'], championId, True)
                    attempt.done = True

                return True


async def autoShow(data, selection: ChampionSelection):
    '''在 B/P 前展示英雄'''
    if selection.isChampionShowed:
        return

    if not cfg.get(cfg.enableAutoSelectChampion):
        return

    cellId = data['localPlayerCellId']

    for player in data['myTeam']:
        if player['cellId'] != cellId:
            continue

        if (player['championId'] != 0
                or player['championPickIntent'] != 0):
            selection.isChampionShowed = True
            return

        pos = player.get("assignedPosition", None)

        break

    if pos == 'top':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionTop))
    elif pos == 'jungle':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionJug))
    elif pos == 'middle':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionMid))
    elif pos == 'bottom':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionBot))
    elif pos == 'utility':
        candidates = deepcopy(cfg.get(cfg.autoSelectChampionSup))
    else:
        candidates = []

    default = deepcopy(cfg.get(cfg.autoSelectChampion))
    candidates.extend(default)

    if len(candidates) == 0:
        selection.isChampionShowed = True
        return

    championId = candidates[0]
    for actionGroup in reversed(data['actions']):
        for action in actionGroup:
            if (action['actorCellId'] == cellId and
                    action['type'] == 'pick'):

                with selection.attempt('isChampionShowed') as attempt:
                    await connector.selectChampion(action['id'], championId)
                    attempt.done = True

                return True


async def rollAndSwapBack():
    """
    摇骰子并切换回之前的英雄
    todo: 界面
    """
    championId = await connector.getCurrentChampion()

    await connector.reroll()
    await connector.benchSwap(championId)


async def fixLCUWindowViaExe():
    # 仅 Windows 可用: 调用 fix_lcu_window.exe (ctypes.windll 在非 Windows 不存在).
    # macOS 上作为 no-op 优雅降级 (documented degradation #1, spec:48). 调用方不消费返回值.
    if not platform.IS_WINDOWS:
        return

    zoom = await connector.getClientZoom()

    ctypes.windll.shell32.ShellExecuteW(
        None, "runas", "app\\resource\\bin\\fix_lcu_window.exe", f"{zoom}", None, 0)
