"""
对局详情的 "图表" 视图, 仿 OP.GG 对局的 Etc. 页: 每名英雄每分钟的经济 / 经验 / 补刀 (/ 对英雄伤害)
曲线. 数据为 app.lol.match_build.parseTimelineSeries 的结果. 下方的事件条 (EventCard) 画
match_build.parseTimelineEvents 的击杀 / 目标, 横轴与折线图对齐.

- 指标切换 (分段) + 两队各 5 个英雄头像开关, 头像开关同时就是图例;
- 未选中的英雄画成淡灰的背景线 (看得出所选英雄在全场的位置); 选中的最多 3 个, 用校验过色盲
  区分度的 3 种颜色 (dataviz validate_palette, 浅色 / 深色底各一套). 颜色跟着英雄走: 选中时占一个
  空闲色位, 取消时释放, 其他人不变色; 已满 3 个时再选, 换掉最早选的 (默认选中的当前玩家最后才换);
- 线尾在右侧留白处直接标注: 英雄头像 + 数值, 挨得太近时上下推开, 用引线连回线尾;
- 悬浮: 竖线吸附到最近的一帧, 标出所选英雄在该帧的点, 读数框列出各英雄的数值 (按大小排).
底图 (坐标轴 / 线 / 标注 / 开关) 缓存成 pixmap, 悬浮层每次画在缓存之上, 鼠标移动不重画底图.
"""
import html
import math

from PySide6.QtCore import Qt, QRectF, QPointF, QEvent, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QFontMetrics, QPixmap
from PySide6.QtWidgets import QWidget, QVBoxLayout, QSizePolicy

from app.components.rich_tooltip import RichToolTip

from app.common.qfluentwidgets import PushButton, isDarkTheme
from app.components.design_tokens import (numberFont, textFont, tint, palette, resultColor,
                                         deathsColor)
from app.components.match_build_widgets import MessageCard, drawCard, PAD, TITLE_H
from app.components.kill_recap import KillRecapDialog
from app.components.paint import drawText, drawRoundedPixmap, drawChampion
from app.components.scoreboard import cachedContent

# 选中英雄的颜色 (色位 0 / 1 / 2). 全部两两组合在两种底色上都过了 CVD / 常规视觉 / 对比度检查
SERIES_COLORS = {
    False: (QColor('#C98500'), QColor('#2A78D6'), QColor('#D55181')),
    True: (QColor('#C98500'), QColor('#3987E5'), QColor('#D55181')),
}
MAX_SELECTED = len(SERIES_COLORS[False])


def compactNumber(value):
    """1234 -> 1.2K, 16052 -> 16.1K, 222 -> 222"""
    if value >= 1000:
        text = f"{value / 1000:.1f}".rstrip('0').rstrip('.')
        return f"{text}K"
    return str(int(value))


def niceTicks(maxValue, target=4):
    """0 起的整齐刻度 (步长 1 / 2 / 5 x 10^k) 与顶端值"""
    if maxValue <= 0:
        return [0, 1], 1
    raw = maxValue / target
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(m * magnitude for m in (1, 2, 5, 10) if m * magnitude >= raw)
    step = max(step, 1)
    top = math.ceil(maxValue / step) * step
    return [i * step for i in range(int(round(top / step)) + 1)], top


def clockText(minutes):
    secs = int(round(minutes * 60))
    return f"{secs // 60}:{secs % 60:02d}"


class GraphCard(QWidget):
    """指标切换 + 英雄开关 + 折线图, 一张自绘卡片"""

    # 最近选中的英雄 (都取消时为默认的当前玩家), 事件条跟着它
    focusChanged = Signal(object)

    SEG_Y, SEG_H = 14, 30
    LABEL_Y = 60
    TILE_Y, TILE, TILE_GAP = 82, 34, 10
    TEAM_GAP = 48
    PLOT_TOP, PLOT_H = 146, 270
    AXIS_W = 54            # 纵轴刻度文字
    GUTTER = 104           # 线尾标注
    X_LABEL_H = 22
    END_ICON = 22
    LABEL_SEP = 26         # 线尾标注之间的最小间距

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setFixedHeight(self.PLOT_TOP + self.PLOT_H + self.X_LABEL_H + PAD)
        self.setMouseTracking(True)

        self.metricLabels = {'gold': self.tr("Gold earned"), 'xp': self.tr("Experience"),
                             'cs': self.tr("CS"), 'damage': self.tr("Damage to champions")}
        self.metricKey = 'gold'
        self.series = None
        self.teams = ([], [])         # [(participantId, QPixmap, name)] x 2
        self.teamLabels = ("", "")
        self.defaultPid = None
        self.slots = {}               # participantId -> 色位
        self.order = []               # 选中的先后
        self.hover = None             # ('metric', key) | ('player', pid) | None
        self.hoverIndex = None        # 悬浮所在的帧
        self._cache = self._cacheKey = None

    # ---------------- 数据 ----------------

    def setPlayers(self, team1, team2, labels, currentPid):
        def players(summoners):
            return [(s.get('participantId'), QPixmap(s.get('championIcon') or ''),
                     s.get('summonerName') or '') for s in summoners]

        self.teams = (players(team1), players(team2))
        self.teamLabels = labels
        self.defaultPid = currentPid
        self.slots, self.order = {}, []
        if currentPid is not None:
            self.slots[currentPid] = 0
            self.order.append(currentPid)
        self.hoverIndex = None
        self.refresh()

    def setSeries(self, series):
        self.series = series
        if series and self.metricKey not in series['metrics']:
            self.metricKey = 'gold'
        self.hoverIndex = None
        self.refresh()

    def refresh(self):
        self._cacheKey = None
        self.update()

    def availableMetrics(self):
        return list(self.series['metrics']) if self.series else ['gold', 'xp', 'cs']

    def values(self, pid):
        if not self.series:
            return None
        return (self.series['series'].get(pid) or {}).get(self.metricKey)

    def players(self):
        return [player for team in self.teams for player in team]

    def color(self, pid):
        return SERIES_COLORS[isDarkTheme()][self.slots[pid]]

    def toggle(self, pid):
        if pid in self.slots:
            del self.slots[pid]
            self.order.remove(pid)
        else:
            if len(self.slots) >= MAX_SELECTED:
                # 换掉最早选的; 当前玩家 (默认选中) 留到最后
                others = [p for p in self.order if p != self.defaultPid]
                drop = others[0] if others else self.order[0]
                del self.slots[drop]
                self.order.remove(drop)
            used = set(self.slots.values())
            self.slots[pid] = next(s for s in range(MAX_SELECTED) if s not in used)
            self.order.append(pid)
        self.refresh()
        self.focusChanged.emit(self.order[-1] if self.order else self.defaultPid)

    # ---------------- 几何 ----------------

    def metricRects(self):
        metrics = QFontMetrics(textFont(14, True))
        x, y = PAD + 3, self.SEG_Y + 3
        rects = []
        for key in self.availableMetrics():
            w = metrics.horizontalAdvance(self.metricLabels[key]) + 28
            rects.append((key, QRectF(x, y, w, self.SEG_H - 6)))
            x += w
        return rects

    def teamX(self):
        groupW = 5 * self.TILE + 4 * self.TILE_GAP
        return PAD, PAD + max(groupW + self.TEAM_GAP, (self.width() - 2 * PAD) / 2)

    def tileRects(self):
        rects = []
        for x, team in zip(self.teamX(), self.teams):
            for i, (pid, _, _) in enumerate(team):
                rects.append((pid, QRectF(x + i * (self.TILE + self.TILE_GAP), self.TILE_Y,
                                          self.TILE, self.TILE)))
        return rects

    def plotRect(self):
        left = PAD + self.AXIS_W
        right = self.width() - PAD - self.GUTTER
        return QRectF(left, self.PLOT_TOP, max(right - left, 10), self.PLOT_H)

    def scale(self):
        """(纵轴刻度, 顶端值, x(minute), y(value)); 纵轴按全部 10 人取最大, 换选中不跳"""
        plot = self.plotRect()
        minutes = self.series['minutes']
        span = max(minutes[-1], 1e-6)
        peak = max((max(self.values(pid) or [0]) for pid, _, _ in self.players()), default=0)
        ticks, top = niceTicks(peak)

        def x(minute):
            return plot.left() + minute / span * plot.width()

        def y(value):
            return plot.bottom() - value / top * plot.height()

        return ticks, top, x, y

    def hitTest(self, pos):
        for key, rect in self.metricRects():
            if rect.contains(pos):
                return ('metric', key)
        for pid, rect in self.tileRects():
            if rect.adjusted(-3, -3, 3, 3).contains(pos):
                return ('player', pid)
        return None

    def frameIndexAt(self, pos):
        if not self.series:
            return None
        plot = self.plotRect()
        if not plot.adjusted(-8, -8, 8, 8).contains(pos):
            return None
        _, _, x, _ = self.scale()
        minutes = self.series['minutes']
        return min(range(len(minutes)), key=lambda i: abs(x(minutes[i]) - pos.x()))

    # ---------------- 交互 ----------------

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            hit = self.hitTest(QPointF(e.pos()))
            if hit and hit[0] == 'player':
                for pid, _, name in self.players():
                    if pid == hit[1] and name:
                        RichToolTip.showText(e.globalPos(), name, self)
                        return True
            RichToolTip.hideText()
            e.ignore()
            return True
        return super().event(e)

    def mouseMoveEvent(self, e):
        pos = e.position()
        hit = self.hitTest(pos)
        self.setCursor(Qt.PointingHandCursor if hit and hit != ('metric', self.metricKey)
                       else Qt.ArrowCursor)
        index = self.frameIndexAt(pos)
        if hit != self.hover:
            self.hover = hit
            self.update()
        if index != self.hoverIndex:
            self.hoverIndex = index
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        if self.hover is not None or self.hoverIndex is not None:
            self.hover = self.hoverIndex = None
            self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        e.accept()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(e)

        hit = self.hitTest(e.position())
        if hit and hit[0] == 'metric' and hit[1] != self.metricKey:
            self.metricKey = hit[1]
            self.refresh()
        elif hit and hit[0] == 'player':
            self.toggle(hit[1])
        e.accept()

    # ---------------- 绘制 ----------------

    def paintEvent(self, e):
        p = QPainter(self)
        key = (self.metricKey, tuple(sorted(self.slots.items())), self.hover, id(self.series))
        p.drawPixmap(0, 0, cachedContent(self, self.__draw, key))
        if self.series and self.hoverIndex is not None:
            p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                             | QPainter.SmoothPixmapTransform)
            self.drawHover(p)
        p.end()

    def __draw(self, p, pal):
        drawCard(p, self.rect(), pal)
        self.drawMetricBar(p, pal)
        self.drawTiles(p, pal)
        if self.series:
            self.drawPlot(p, pal)

    def drawMetricBar(self, p, pal):
        dark = isDarkTheme()
        rects = self.metricRects()
        if not rects:
            return
        track = QRectF(PAD, self.SEG_Y, rects[-1][1].right() + 3 - PAD, self.SEG_H)
        p.setPen(Qt.NoPen)
        p.setBrush(pal['hairline'])
        p.drawRoundedRect(track, 7, 7)
        for key, rect in rects:
            selected = key == self.metricKey
            if selected:
                p.setPen(Qt.NoPen if dark else QPen(tint(pal['ink'], 22), 1))
                p.setBrush(QColor('#474E5B') if dark else pal['sheet'])
                p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
            color = pal['ink'] if selected or self.hover == ('metric', key) else pal['muted']
            drawText(p, rect, self.metricLabels[key], textFont(14, selected), color,
                     Qt.AlignCenter)

    def drawTiles(self, p, pal):
        for x, label in zip(self.teamX(), self.teamLabels):
            drawText(p, QRectF(x, self.LABEL_Y, 260, 18), label, textFont(14, True),
                     pal['muted'])

        icons = {pid: pix for pid, pix, _ in self.players()}
        for pid, rect in self.tileRects():
            selected = pid in self.slots
            if selected:
                p.setPen(QPen(self.color(pid), 2.5))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(rect.adjusted(-3.5, -3.5, 3.5, 3.5), 9, 9)
            p.setOpacity(1 if selected else (0.8 if self.hover == ('player', pid) else 0.42))
            drawRoundedPixmap(p, icons.get(pid), rect, 6)
            p.setOpacity(1)

    def drawPlot(self, p, pal):
        plot = self.plotRect()
        ticks, top, x, y = self.scale()
        minutes = self.series['minutes']

        # 纵轴: 发丝线网格 + 左侧刻度
        for value in ticks:
            yy = round(y(value)) + 0.5
            p.setPen(QPen(pal['hairline'], 1))
            p.drawLine(QPointF(plot.left(), yy), QPointF(plot.right(), yy))
            drawText(p, QRectF(PAD, yy - 9, self.AXIS_W - 10, 18), compactNumber(value),
                     numberFont(14, 500), pal['muted'], Qt.AlignRight | Qt.AlignVCenter)

        # 横轴: 整分钟刻度, 间距不小于 48px
        pxPerMin = plot.width() / max(minutes[-1], 1e-6)
        step = next((s for s in (1, 2, 5, 10) if s * pxPerMin >= 48), 10)
        for minute in range(0, int(minutes[-1]) + 1, step):
            xx = x(minute)
            drawText(p, QRectF(xx - 24, plot.bottom() + 4, 48, 18), f"{minute}m",
                     numberFont(14, 500), pal['muted'], Qt.AlignCenter)

        # 背景线 (未选中的英雄), 再画选中的 (色位 0 在最上)
        context = tint(pal['muted'], 80 if isDarkTheme() else 70)
        for pid, _, _ in self.players():
            values = self.values(pid)
            if values and pid not in self.slots:
                self.drawLine(p, values, x, y, QPen(context, 1.2, Qt.SolidLine, Qt.RoundCap,
                                                    Qt.RoundJoin))
        for pid in sorted(self.slots, key=lambda pid: -self.slots[pid]):
            values = self.values(pid)
            if values:
                self.drawLine(p, values, x, y, QPen(self.color(pid), 2, Qt.SolidLine,
                                                    Qt.RoundCap, Qt.RoundJoin))

        if not self.slots:
            drawText(p, QRectF(plot.left() + 12, plot.top() + 6, plot.width() - 24, 18),
                     self.tr("Pick champions above to compare them."), textFont(14),
                     pal['muted'])
            return

        self.drawEndLabels(p, pal, plot, x, y)

    def drawLine(self, p, values, x, y, pen):
        minutes = self.series['minutes']
        path = QPainterPath(QPointF(x(minutes[0]), y(values[0])))
        for minute, value in zip(minutes[1:], values[1:]):
            path.lineTo(QPointF(x(minute), y(value)))
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def endLabelCenters(self, plot, ends):
        """[(pid, 线尾 y)] -> {pid: 标注中心 y}: 按 y 排开, 间距不小于 LABEL_SEP, 不出图"""
        ends = sorted(ends, key=lambda item: item[1])
        lo, hi = plot.top() + self.END_ICON / 2, plot.bottom() - self.END_ICON / 2
        centers = []
        for _, yy in ends:
            c = min(max(yy, lo), hi)
            if centers:
                c = max(c, centers[-1] + self.LABEL_SEP)
            centers.append(c)
        for i in range(len(centers) - 1, -1, -1):
            limit = hi if i == len(centers) - 1 else centers[i + 1] - self.LABEL_SEP
            centers[i] = min(centers[i], limit)
        return {pid: c for (pid, _), c in zip(ends, centers)}

    def drawEndLabels(self, p, pal, plot, x, y):
        minutes = self.series['minutes']
        icons = {pid: pix for pid, pix, _ in self.players()}
        ends = [(pid, y(self.values(pid)[-1])) for pid in self.slots if self.values(pid)]
        centers = self.endLabelCenters(plot, ends)
        endX = x(minutes[-1])
        labelX = plot.right() + 16

        for pid, yy in ends:
            color, c = self.color(pid), centers[pid]
            # 引线: 线尾 -> 标注
            p.setPen(QPen(color, 1))
            p.drawLine(QPointF(endX + 5, yy), QPointF(labelX - 3, c))
            icon = QRectF(labelX, c - self.END_ICON / 2, self.END_ICON, self.END_ICON)
            drawChampion(p, icons.get(pid), icon, color, 2, crop=3)
            drawText(p, QRectF(icon.right() + 6, c - 9, self.GUTTER - self.END_ICON - 22, 18),
                     compactNumber(self.values(pid)[-1]), numberFont(14, 600), pal['ink'])
            self.drawDot(p, QPointF(endX, yy), color, pal)

    def drawDot(self, p, center, color, pal):
        """r=4 的点 + 2px 纸面色描边 (压在线上也看得清)"""
        p.setPen(QPen(pal['sheet'], 2))
        p.setBrush(color)
        p.drawEllipse(center, 5, 5)

    def drawHover(self, p):
        pal = palette()
        plot = self.plotRect()
        _, _, x, y = self.scale()
        i = self.hoverIndex
        minute = self.series['minutes'][i]
        cx = x(minute)

        p.setPen(QPen(tint(pal['muted'], 150), 1))
        p.drawLine(QPointF(cx, plot.top()), QPointF(cx, plot.bottom()))

        rows = []
        for pid in self.slots:
            values = self.values(pid)
            if values:
                self.drawDot(p, QPointF(cx, y(values[i])), self.color(pid), pal)
                rows.append((values[i], pid))
        if not rows:
            return
        rows.sort(key=lambda row: -row[0])

        # 读数框: 时间 + 每名英雄一行 (颜色短线 + 数值 + 名字); 数值在前, 名字次要
        names = {pid: name for pid, _, name in self.players()}
        valueFont, nameFont, headFont = numberFont(14, 600), textFont(14), textFont(14, True)
        vm, nm = QFontMetrics(valueFont), QFontMetrics(nameFont)
        valueW = max(vm.horizontalAdvance(f"{value:,}") for value, _ in rows)
        nameTexts = {pid: nm.elidedText(names.get(pid, ''), Qt.ElideRight, 130)
                     for _, pid in rows}
        nameW = max(nm.horizontalAdvance(text) for text in nameTexts.values())
        rowH, headH = 20, 24
        w = 12 + 14 + 8 + valueW + 10 + nameW + 12
        h = headH + len(rows) * rowH + 8
        bx = cx + 14 if cx + 14 + w <= self.width() - PAD else cx - 14 - w
        box = QRectF(bx, plot.top() + 4, w, h)

        p.setPen(QPen(pal['hairline'], 1))
        p.setBrush(QColor('#2B3039') if isDarkTheme() else pal['sheet'])
        p.drawRoundedRect(box, 6, 6)
        drawText(p, QRectF(box.left() + 12, box.top() + 4, w - 24, 20), clockText(minute),
                 headFont, pal['muted'])
        for n, (value, pid) in enumerate(rows):
            ry = box.top() + headH + n * rowH
            p.setPen(QPen(self.color(pid), 2.5, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(box.left() + 13, ry + rowH / 2),
                       QPointF(box.left() + 25, ry + rowH / 2))
            vx = box.left() + 12 + 14 + 8
            drawText(p, QRectF(vx, ry, valueW, rowH), f"{value:,}", valueFont, pal['ink'],
                     Qt.AlignRight | Qt.AlignVCenter)
            drawText(p, QRectF(vx + valueW + 10, ry, nameW + 4, rowH), nameTexts[pid], nameFont,
                     pal['muted'])


def packLevels(xs, gap, levels):
    """
    按 x 从小到大排好的标记 -> 每个标记放第几层 (0 起): 放进第一个与上一个标记相距不少于 gap 的层;
    都放不下时放进最后一个标记最靠左的层 (允许重叠, 层数不再增加)
    """
    last = [None] * levels
    out = []
    for x in xs:
        level = next((i for i, prev in enumerate(last) if prev is None or x - prev >= gap), None)
        if level is None:
            level = min(range(levels), key=lambda i: last[i])
        last[level] = x
        out.append(level)
    return out


def teamGoldDiff(series, team1, team2, minute):
    """minute 时刻 team1 减 team2 的总经济 (相邻两帧之间线性插值); 没有曲线数据返回 None"""
    if not series or not series.get('minutes'):
        return None
    minutes = series['minutes']

    def gold(pid):
        values = (series['series'].get(pid) or {}).get('gold')
        if not values:
            return 0
        if minute <= minutes[0]:
            return values[0]
        for i in range(1, len(minutes)):
            if minute <= minutes[i]:
                span = minutes[i] - minutes[i - 1]
                t = (minute - minutes[i - 1]) / span if span > 0 else 1
                return values[i - 1] + (values[i] - values[i - 1]) * t
        return values[-1]

    return round(sum(gold(pid) for pid in team1) - sum(gold(pid) for pid in team2))


# 事件条的蓝 / 红色方 (取自目标图标 tower-100 / tower-200 的主色)
SIDE_COLORS = {100: QColor('#0A96AA'), 200: QColor('#BE1E37')}

OBJECTIVE_IMAGES = {'DRAGON': 'dragon', 'BARON_NASHOR': 'baron', 'RIFTHERALD': 'herald',
                    'TOWER_BUILDING': 'tower', 'INHIBITOR_BUILDING': 'inhibitor'}


class EventCard(QWidget):
    """
    图表卡下方的事件条, 横轴与折线图对齐 (同样的左右留白):
    - 所选玩家一行 (图表里最近选中的英雄, 默认当前玩家): 他的击杀 / 阵亡 / 助攻, 画成对方英雄的头像 (击杀与助攻是被击杀者, 阵亡是击杀者),
      描边颜色区分三种; 挨得太近时上下错开;
    - 全场击杀一行: 每次击杀一个点, 蓝方在中线上方, 红方在下方;
    - 目标一行: 龙 / 男爵 / 先锋 / 塔 / 水晶 (其它野怪画成带字母的圆点), 同样按队伍分在中线两侧.
    悬浮标记显示时间, 涉及的玩家, 以及那一刻两队的经济差.
    """

    ICON, LEVEL, PLAYER_LEVELS = 20, 23, 3
    DOT_R, DOT_STEP, DOT_LEVELS = 3.5, 8, 3
    OBJ, OBJ_STEP, OBJ_LEVELS = 18, 20, 2
    LABEL_H, ROW_GAP, X_LABEL_H = 20, 10, 22
    _pixmaps = {}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.events = []
        self.series = None
        self.focus = None
        self.players = {}            # participantId -> (QPixmap, name)
        self.teamOf = {}             # participantId -> 100 / 200
        self.teamNames = {100: self.tr("Blue team"), 200: self.tr("Red team")}
        self._markers = self._markersKey = None
        self._cache = self._cacheKey = None
        self.mapId = None
        self._recap = None
        self._pressedKill = None
        self.reviewKills = PushButton(self.tr("Review kills"), self)
        self.reviewKills.clicked.connect(lambda: self.openRecap())
        self.reviewKills.hide()
        self.setFixedHeight(self.contentHeight())

    # ---------------- 数据 ----------------

    def setPlayers(self, team1, team2, currentPid):
        self.players, self.teamOf = {}, {}
        for teamId, summoners in ((100, team1), (200, team2)):
            for s in summoners:
                pid = s.get('participantId')
                self.players[pid] = (QPixmap(s.get('championIcon') or ''),
                                     s.get('summonerName') or '')
                self.teamOf[pid] = teamId
        self.setFocusPlayer(currentPid)

    def setFocusPlayer(self, pid):
        """第一行画谁的击杀 / 阵亡 / 助攻 (不在这局里的编号 = 不画这一行)"""
        self.focus = pid if pid in self.players else None
        self.refresh()

    def setData(self, events, series, mapId=None):
        self.closeRecap()
        self._pressedKill = None
        self.events = list(events or [])
        self.series = series
        self.mapId = mapId
        self.reviewKills.setVisible(any(e['kind'] == 'kill' for e in self.events))
        self._positionReviewButton()
        self.refresh()

    def _positionReviewButton(self):
        self.reviewKills.adjustSize()
        self.reviewKills.move(self.width() - PAD - self.reviewKills.width(),
                              (TITLE_H - self.reviewKills.height()) // 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._positionReviewButton()

    def hideEvent(self, event):
        self.closeRecap()
        super().hideEvent(event)

    def closeRecap(self):
        if self._recap is not None:
            self._recap.reject()

    def openRecap(self, selected=None):
        kills = [e for e in self.events if e['kind'] == 'kill']
        if not kills or self._recap is not None:
            return
        index = next((i for i, event in enumerate(kills) if event is selected), 0)
        names = {pid: name for pid, (_, name) in self.players.items()}
        RichToolTip.hideText()
        dialog = KillRecapDialog(kills, names, self.mapId, index, self)
        self._recap = dialog
        dialog.finished.connect(self._clearRecap)
        dialog.open()

    def _clearRecap(self, _result):
        self._recap = None

    def refresh(self):
        self.setFixedHeight(self.contentHeight())
        self._markersKey = self._cacheKey = None
        self.update()

    def duration(self):
        if self.series and self.series.get('minutes'):
            return max(self.series['minutes'][-1], 1e-6)
        return max((e['minute'] for e in self.events), default=1) or 1

    @staticmethod
    def teamColor(teamId):
        """按蓝 / 红色方着色, 与目标图标 (dragon-100 / -200 等) 的颜色一致, 不随胜负变"""
        return SIDE_COLORS[teamId]

    def eventTeam(self, event):
        """拿下这次击杀 / 目标的一方, 不知道时为 None"""
        if event['kind'] == 'kill':
            team = self.teamOf.get(event['killer'])
            if team is None and event['victim'] in self.teamOf:
                team = 300 - self.teamOf[event['victim']]   # 被处决 / 击杀者不明: 算在对面
            return team
        if event['kind'] == 'plate':
            return self.teamOf.get(event['killer']) or event.get('team')
        return event.get('team') or self.teamOf.get(event['killer'])

    # ---------------- 几何 ----------------

    def rows(self):
        """[(key, 标签, 带高)], 从上到下"""
        rows = []
        if self.focus is not None:
            rows.append(('player', self.players[self.focus][1], self.PLAYER_LEVELS * self.LEVEL))
        rows.append(('kills', self.tr("Champion kills"), 2 * self.DOT_LEVELS * self.DOT_STEP + 4))
        rows.append(('objectives', self.tr("Objectives"), 2 * self.OBJ_LEVELS * self.OBJ_STEP))
        return rows

    def bands(self):
        """{key: (标签矩形 y, 带的 QRectF)}"""
        plot = self.plotSpan()
        y, out = TITLE_H, {}
        for key, _, height in self.rows():
            band = QRectF(plot[0], y + self.LABEL_H, plot[1] - plot[0], height)
            out[key] = (y, band)
            y = band.bottom() + self.ROW_GAP
        return out

    def contentHeight(self):
        """卡片高度只取决于有几行 (所选玩家那行可能没有), 与宽度无关"""
        return int(list(self.bands().values())[-1][1].bottom() + self.X_LABEL_H + PAD)

    def plotSpan(self):
        left = PAD + GraphCard.AXIS_W
        right = self.width() - PAD - GraphCard.GUTTER
        return left, max(right, left + 10)

    def xOf(self, minute):
        left, right = self.plotSpan()
        return left + min(max(minute / self.duration(), 0), 1) * (right - left)

    def markers(self):
        """[(kind, QRectF, event, extra)] 按绘制顺序; 宽度或数据变化时重算"""
        key = (self.width(), id(self.events), self.focus, id(self.series))
        if self._markersKey == key:
            return self._markers

        bands = self.bands()
        out = []

        if 'player' in bands:
            band = bands['player'][1]
            mine = []
            for event in self.events:
                if event['kind'] != 'kill':
                    continue
                if event['killer'] == self.focus:
                    mine.append((event, 'kill', event['victim']))
                elif event['victim'] == self.focus:
                    mine.append((event, 'death', event['killer']))
                elif self.focus in event['assists']:
                    mine.append((event, 'assist', event['victim']))
            levels = packLevels([self.xOf(e['minute']) for e, _, _ in mine], self.ICON + 2,
                                self.PLAYER_LEVELS)
            for (event, role, other), level in zip(mine, levels):
                cx = self.xOf(event['minute'])
                cy = band.top() + level * self.LEVEL + self.LEVEL / 2
                rect = QRectF(cx - self.ICON / 2, cy - self.ICON / 2, self.ICON, self.ICON)
                out.append(('player', rect, event, (role, other)))

        for bandKey, size, step, levels in (('kills', 2 * self.DOT_R, self.DOT_STEP, self.DOT_LEVELS),
                                            ('objectives', self.OBJ, self.OBJ_STEP, self.OBJ_LEVELS)):
            band = bands[bandKey][1]
            mid = band.center().y()
            kinds = ('kill',) if bandKey == 'kills' else ('monster', 'building', 'plate')
            for teamId, sign in ((100, -1), (200, 1)):
                items = [e for e in self.events
                         if e['kind'] in kinds and (self.eventTeam(e) or 100) == teamId]
                xs = [self.xOf(e['minute']) for e in items]
                for event, cx, level in zip(items, xs, packLevels(xs, size + 1, levels)):
                    cy = mid + sign * (level * step + step / 2)
                    hit = max(size, 10)
                    rect = QRectF(cx - hit / 2, cy - hit / 2, hit, hit)
                    out.append((bandKey, rect, event, teamId if self.eventTeam(event) else None))

        self._markers, self._markersKey = out, key
        return out

    # ---------------- 提示 ----------------

    def name(self, pid):
        return html.escape(self.players.get(pid, (None, ''))[1] or '?')

    def tooltip(self, event):
        lines = [f"<b>{clockText(event['minute'])}</b>"]
        if event['kind'] == 'kill':
            if event['killer'] > 0:
                lines.append(self.tr("{0} killed {1}").format(self.name(event['killer']),
                                                              self.name(event['victim'])))
            elif event['killer'] == 0:
                lines.append(self.tr("{0} was executed").format(self.name(event['victim'])))
            else:
                lines.append(self.tr("{0} was killed").format(self.name(event['victim'])))
            if event['assists']:
                lines.append(self.tr("Assists: {0}").format(
                    ", ".join(self.name(pid) for pid in event['assists'])))
            lines.append(self.tr("Click to open kill details."))
        else:
            what = self.objectiveName(event)
            team = self.eventTeam(event)
            who = "" if event['kind'] == 'plate' and event['killer'] <= 0 else self.teamNames.get(team, "")
            if event['killer'] > 0:
                who = f"{who} · {self.name(event['killer'])}" if who else self.name(event['killer'])
            lines.append(f"{what} · {who}" if who else what)

        team1 = [pid for pid, team in self.teamOf.items() if team == 100]
        team2 = [pid for pid, team in self.teamOf.items() if team == 200]
        diff = teamGoldDiff(self.series, team1, team2, event['minute'])
        if diff is not None:
            if diff == 0:
                lines.append(self.tr("Gold: even"))
            else:
                leader = self.teamNames[100 if diff > 0 else 200]
                lines.append(self.tr("Gold: {0} +{1}").format(leader, compactNumber(abs(diff))))
        return "<br>".join(lines)

    def objectiveName(self, event):
        if event['kind'] == 'building':
            return self.tr("Inhibitor destroyed") if event['building'] == 'INHIBITOR_BUILDING' \
                else self.tr("Tower destroyed")
        if event['kind'] == 'plate':
            lanes = {'TOP_LANE': self.tr("Top lane"), 'MID_LANE': self.tr("Mid lane"),
                     'BOT_LANE': self.tr("Bot lane")}
            lane = lanes.get(event.get('lane'))
            return self.tr("Turret plate · {0}").format(lane) if lane else self.tr("Turret plate")
        names = {'DRAGON': self.tr("Dragon"), 'BARON_NASHOR': self.tr("Baron Nashor"),
                 'RIFTHERALD': self.tr("Rift Herald"), 'HORDE': self.tr("Voidgrub"),
                 'ATAKHAN': self.tr("Atakhan")}
        return names.get(event['monster'],
                         html.escape(str(event['monster']).replace('_', ' ').title()))

    def markerAt(self, pos):
        hits = [m for m in self.markers() if m[1].adjusted(-2, -2, 2, 2).contains(pos)]
        return min(hits, key=lambda m: (m[1].center() - pos).manhattanLength(), default=None)

    def mouseMoveEvent(self, event):
        marker = self.markerAt(event.position())
        self.setCursor(Qt.PointingHandCursor if marker and marker[2]['kind'] == 'kill' else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            marker = self.markerAt(event.position())
            self._pressedKill = marker[2] if marker and marker[2]['kind'] == 'kill' else None
            if self._pressedKill is not None:
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            pressed, self._pressedKill = self._pressedKill, None
            marker = self.markerAt(event.position()) if pressed is not None else None
            if marker and marker[2] is pressed:
                self.openRecap(pressed)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            marker = self.markerAt(QPointF(e.pos()))
            if marker:
                _, rect, event, _ = marker
                RichToolTip.showText(e.globalPos(), self.tooltip(event), self, rect.toRect())
                return True
            RichToolTip.hideText()
            e.ignore()
            return True
        return super().event(e)

    # ---------------- 绘制 ----------------

    @classmethod
    def objectivePixmap(cls, image, teamId):
        path = f"app/resource/images/{image}-{teamId}.png"
        if path not in cls._pixmaps:
            cls._pixmaps[path] = QPixmap(path)
        return cls._pixmaps[path]

    def paintEvent(self, e):
        p = QPainter(self)
        key = (id(self.events), self.focus, id(self.series))
        p.drawPixmap(0, 0, cachedContent(self, self.__draw, key))
        p.end()

    def roleColor(self, role, pal):
        if role == 'kill':
            return resultColor('win')
        if role == 'death':
            return deathsColor()
        return pal['muted']

    def __draw(self, p, pal):
        drawCard(p, self.rect(), pal)
        drawText(p, QRectF(PAD, 14, 300, 20), self.tr("Timeline"), textFont(14, True), pal['ink'])

        bands = self.bands()
        if 'player' in bands:
            self.drawLegend(p, pal)

        # 整分钟竖线, 间距不小于 48px (与折线图一致)
        left, right = self.plotSpan()
        duration = self.duration()
        pxPerMin = (right - left) / duration
        step = next((s for s in (1, 2, 5, 10) if s * pxPerMin >= 48), 10)
        top = list(bands.values())[0][1].top()
        bottom = list(bands.values())[-1][1].bottom()
        for minute in range(0, int(duration) + 1, step):
            xx = round(self.xOf(minute)) + 0.5
            p.setPen(QPen(pal['hairline'], 1))
            p.drawLine(QPointF(xx, top), QPointF(xx, bottom))
            drawText(p, QRectF(xx - 24, bottom + 4, 48, 18), f"{minute}m", numberFont(14, 500),
                     pal['muted'], Qt.AlignCenter)

        labels = {key: label for key, label, _ in self.rows()}
        font = textFont(14, True)
        metrics = QFontMetrics(font)
        for key, (labelY, band) in bands.items():
            drawText(p, QRectF(band.left(), labelY, band.width(), self.LABEL_H - 2),
                     metrics.elidedText(labels[key], Qt.ElideRight, 240),
                     font, pal['muted'])
            if key != 'player':
                p.setPen(QPen(pal['hairline'], 1))
                mid = round(band.center().y()) + 0.5
                p.drawLine(QPointF(band.left(), mid), QPointF(band.right(), mid))

        for kind, rect, event, extra in self.markers():
            if kind == 'player':
                role, other = extra
                pixmap = self.players.get(other, (None, ''))[0]
                if pixmap is not None and not pixmap.isNull():
                    drawChampion(p, pixmap, rect, self.roleColor(role, pal), 2, crop=3)
                else:
                    p.setPen(QPen(self.roleColor(role, pal), 2))
                    p.setBrush(pal['hairline'])
                    p.drawEllipse(rect.adjusted(1, 1, -1, -1))
            elif kind == 'kills':
                color = self.teamColor(extra) if extra else pal['muted']
                p.setPen(Qt.NoPen)
                p.setBrush(color)
                p.drawEllipse(rect.center(), self.DOT_R, self.DOT_R)
            else:
                self.drawObjective(p, pal, rect.center(), event, extra)

    def drawObjective(self, p, pal, center, event, teamId):
        image = OBJECTIVE_IMAGES.get(event.get('monster') or event.get('building'))
        rect = QRectF(center.x() - self.OBJ / 2, center.y() - self.OBJ / 2, self.OBJ, self.OBJ)
        pixmap = self.objectivePixmap(image, teamId) if image and teamId else None
        if pixmap is not None and not pixmap.isNull():
            p.drawPixmap(rect.toRect(), pixmap)
            return
        # 没有图标的野怪 (虚空巢虫 / 阿塔坎 / 不认识的): 队伍色圆点 + 首字母
        p.setPen(Qt.NoPen)
        p.setBrush(self.teamColor(teamId) if teamId else pal['muted'])
        if event['kind'] == 'plate':
            p.drawRoundedRect(rect.adjusted(4, 2, -4, -2), 2, 2)
            p.setPen(QPen(QColor(255, 255, 255), 1.5, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(rect.center().x() - 1.8, rect.center().y()),
                       QPointF(rect.center().x() + 1.8, rect.center().y()))
            return
        p.drawEllipse(rect.adjusted(2, 2, -2, -2))
        drawText(p, rect, (event.get('monster') or '?')[:1], numberFont(10, 700),
                 QColor(255, 255, 255), Qt.AlignCenter)

    def drawLegend(self, p, pal):
        font = textFont(14)
        metrics = QFontMetrics(font)
        items = [(self.tr("Kill"), 'kill'), (self.tr("Death"), 'death'),
                 (self.tr("Assist"), 'assist')]
        x = self.width() - PAD if self.reviewKills.isHidden() else self.reviewKills.x() - 12
        if x < PAD + 120 + sum(metrics.horizontalAdvance(label) + 30 for label, _ in items):
            return
        for label, role in reversed(items):
            w = metrics.horizontalAdvance(label)
            x -= w
            drawText(p, QRectF(x, 14, w + 2, 20), label, font, pal['muted'])
            x -= 16
            p.setPen(QPen(self.roleColor(role, pal), 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(x + 5, 24), 5, 5)
            x -= 14


class MatchGraphView(QWidget):
    """图表视图: 提示卡 (加载中 / 没有数据) 或图表卡 + 事件条. 数据为 loadGameBuildData 的返回值"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.vBoxLayout = QVBoxLayout(self)
        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.vBoxLayout.setSpacing(12)
        self.messageCard = MessageCard()
        self.graphCard = GraphCard()
        self.eventCard = EventCard()
        self.graphCard.focusChanged.connect(self.eventCard.setFocusPlayer)
        for card in (self.messageCard, self.graphCard, self.eventCard):
            self.vBoxLayout.addWidget(card)
            card.setVisible(False)

    def setPlayers(self, team1, team2, labels, currentPid):
        self.graphCard.setPlayers(team1, team2, labels, currentPid)
        self.eventCard.setPlayers(team1, team2, currentPid)

    def setLoading(self):
        self.graphCard.setVisible(False)
        self.eventCard.setVisible(False)
        self.messageCard.setMessage(self.tr("Loading graphs..."), quiet=True)
        self.messageCard.setVisible(True)

    def setData(self, data):
        series = (data or {}).get('series')
        events = (data or {}).get('events') or []
        self.graphCard.setSeries(series)
        self.eventCard.setData(events, series, (data or {}).get('mapId'))
        if series:
            self.messageCard.setVisible(False)
        else:
            self.messageCard.setMessage(self.tr("Graphs aren't available for this game."),
                                        self.tr("The match timeline has no per-minute data."))
            self.messageCard.setVisible(True)
        self.graphCard.setVisible(bool(series))
        self.eventCard.setVisible(bool(events))
