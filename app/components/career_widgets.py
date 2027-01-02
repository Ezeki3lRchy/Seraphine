"""
生涯页控件 ("赛后记分表" 风格): 段位卡, 近期对局概况 (胜负环 / KDA / 参团率 / 常用英雄 / 分路 /
近期走势条), 以及单局战绩行. 全部自绘, 颜色与字体见 design_tokens.py.
"""
import time
from collections import OrderedDict
from weakref import ref

from PySide6.QtCore import Qt, QPointF, QRectF, QRect, QEvent, QCoreApplication
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QFontMetrics, QPixmap, QPolygonF
from PySide6.QtWidgets import QFrame, QSizePolicy

from app.components.rich_tooltip import RichToolTip

from app.common.qfluentwidgets import isDarkTheme
from app.common.signals import signalBus
from app.components.animation_frame import ColorAnimationFrame
from app.components.design_tokens import (palette, numberFont, textFont, resultColor, tint,
                                          opScoreColor, deathsColor, kdaColor)
from app.components.match_detail_widgets import TABLE_MIN_W
from app.components.match_widgets import (rankEmblemPath, gameTags, itemTooltipHtml, TAG_COLORS,
                                          tierText, rankMiniPixmap, seasonRankTexts, peakTip)
from app.components.paint import drawCard, drawText, drawRuns, drawRoundedPixmap, drawChampion
from app.components.rating_text import matchRatingTip, matchTags, recentTags, scoreLabel, scoreTip
from app.components.scoreboard import drawTag, durationText
from app.lol.activity import activityByHour, activityByWeekday, winRate
from app.lol.connector import connector
from app.lol.player_rating import recentRating
from app.lol.tools import summarizeGames


def timeAgo(timeStamp):
    """毫秒时间戳 -> '3 minutes ago' / '2 hours ago' / '5 days ago'"""
    secs = max(time.time() - timeStamp / 1000, 0)

    for size, one, many in (
            (86400, QCoreApplication.translate("TimeText", "%1 day ago"),
             QCoreApplication.translate("TimeText", "%1 days ago")),
            (3600, QCoreApplication.translate("TimeText", "%1 hour ago"),
             QCoreApplication.translate("TimeText", "%1 hours ago")),
            (60, QCoreApplication.translate("TimeText", "%1 minute ago"),
             QCoreApplication.translate("TimeText", "%1 minutes ago"))):
        if secs >= size:
            n = int(secs // size)
            return (one if n == 1 else many).replace("%1", str(n))

    return QCoreApplication.translate("TimeText", "just now")


def resultType(game):
    if game.get('remake'):
        return 'remake'
    return 'win' if game.get('win') else 'lose'


def contrast(a, b):
    """两种不透明色的 WCAG 对比度"""
    def luminance(c):
        ch = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
              for v in (c.redF(), c.greenF(), c.blueF())]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2] + 0.05

    la, lb = luminance(a), luminance(b)
    return max(la, lb) / min(la, lb)


class RankCard(QFrame):
    """
    段位卡:

        Ranked Solo/Duo
        [徽章]  Diamond II               455W 462L
                55 LP              ▬▬▬▬▬▬▭▭▭ 50%
        Peak  Master 412 LP      Last season  Diamond I 62 LP
    """

    HEIGHT = 132

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.title = title
        self.entry = {}
        self.emblem = QPixmap()
        self.peakRect = QRect()

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            tip = peakTip(self.entry) if self.peakRect.contains(e.pos()) else ""
            if tip:
                RichToolTip.showText(e.globalPos(), tip, self, self.peakRect)
            else:
                RichToolTip.hideText()
                e.ignore()
            return True
        return super().event(e)

    def updateRank(self, entry: dict):
        """entry: LCU ranked-stats 的 queueMap 某一项 (可为空), 赛季最高 / 上赛季的 LP 由 peak_rank.withLp 补上"""
        self.entry = entry or {}
        tier = tierText(self.entry.get('tier'), self.entry.get('division'))
        self.emblem = QPixmap(rankEmblemPath(self.entry.get('tier') if tier else ''))
        self.update()

    def paintEvent(self, e):
        pal = palette()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                         | QPainter.TextAntialiasing)
        drawCard(p, self.rect(), pal)

        w, entry = self.width(), self.entry
        drawText(p, QRectF(18, 12, 300, 20), self.title, textFont(14, True), pal['ink'])

        if not self.emblem.isNull():
            p.drawPixmap(QRectF(10, 30, 80, 80).toRect(), self.emblem)

        tier = tierText(entry.get('tier'), entry.get('division'))
        wins, losses = entry.get('wins', 0), entry.get('losses', 0)
        record = f"{wins}W {losses}L" if losses else (f"{wins}W" if wins else "")
        right = w - 18
        recordFont = numberFont(15, 400)
        tierW = right - 98 - QFontMetrics(recordFont).horizontalAdvance(record) - 10
        title = tier or self.tr("Unranked")
        font = numberFont(26)
        if QFontMetrics(font).horizontalAdvance(title) > tierW:
            font = numberFont(22)
        drawText(p, QRectF(98, 40, tierW, 32),
                 QFontMetrics(font).elidedText(title, Qt.ElideRight, tierW), font, pal['ink'])
        if tier:
            drawText(p, QRectF(99, 72, 200, 20), f"{entry.get('leaguePoints', 0)} LP",
                     numberFont(14, 400), pal['muted'])

        # 赛季胜负 + 胜率条 (其他玩家 LCU 常把负场给 0, 那时只写胜场, 不画会误导的条)
        if record:
            drawText(p, QRectF(right - 200, 40, 200, 22), record,
                     recordFont, pal['ink'], Qt.AlignRight | Qt.AlignVCenter)
        if losses:
            rate = wins / (wins + losses)
            rateText = f"{round(rate * 100)}%"
            rateFont = numberFont(15)
            rateW = QFontMetrics(rateFont).horizontalAdvance(rateText)
            drawText(p, QRectF(right - rateW, 64, rateW, 20), rateText, rateFont, pal['ink'],
                     Qt.AlignRight | Qt.AlignVCenter)
            bar = QRectF(right - rateW - 10 - 120, 71, 120, 6)
            p.setPen(Qt.NoPen)
            p.setBrush(pal['hairline'])
            p.drawRoundedRect(bar, 3, 3)
            p.setBrush(resultColor('win'))
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * rate, bar.height()),
                              3, 3)

        # 赛季最高 / 上赛季: 标签 + 数值 + 放不下时的短写 (胜点不省略), 不用点号串起来
        x = 18
        peak, last = seasonRankTexts(entry)
        runs = [(label + "  ", value, short) for label, (value, short) in
                ((self.tr("Peak"), peak), (self.tr("Last season"), last)) if value]
        labelFont, valueFont = textFont(14), textFont(14, True)
        labels, values = QFontMetrics(labelFont), QFontMetrics(valueFont)
        used = sum(labels.horizontalAdvance(label) + values.horizontalAdvance(value) for label, value, _ in runs)
        gap = min(right - x - used, 28)
        # When both season records need their own line, start beside the emblem.
        stacked = len(runs) == 2 and gap < 8
        self.peakRect = QRect()
        for index, (label, value, short) in enumerate(runs):
            if stacked:
                x = 98
            left = x
            y = 91 + index * 19 if stacked else 104
            room = right - x - labels.horizontalAdvance(label)
            if values.elidedText(value, Qt.ElideRight, room + 1) != value:
                value = values.elidedText(short, Qt.ElideRight, room + 1)
            x = drawRuns(p, x, y, 19, ((label, labelFont, pal['muted']),
                                        (value, valueFont, pal['ink']))) + gap
            if peak[0] and index == 0:
                self.peakRect = QRect(int(left), y, int(x - gap - left), 19)

        p.end()


class RecentSummaryCard(QFrame):
    """
    近期对局概况:

        (胜负环)  Last 20 games       Most played            Roles (ranked)
                  7.1 / 9.1 / 5.4     (头) 56%  5W 4L ...      ▮ ▮ ▮ ▮ ▮
                  1.37:1 KDA
                  KP 48%
        Activity     AM ▢ ▢ ■ ▢ ...  ▮ ▮ ▮ ▮ ▮ ▮ ▮   (本地时间: 每小时一格, 深浅 = 场次;
                     PM ▢ ■ ■ ▢ ...  Mon ...    Sun    每天一柱, 高 = 场次, 颜色 = 胜率)
        Recent form  ■ ■ □ ■ □ ...   (每格一局, 最新在左; 悬停看本局, 点击打开详情)
    """

    HEIGHT = 260
    TILE = 22
    TILE_GAP = 4
    ROLES = [('TOP', 'top', 'Top'), ('JUNGLE', 'jng', 'Jungle'), ('MIDDLE', 'mid', 'Mid'),
             ('BOTTOM', 'bot', 'Bot'), ('UTILITY', 'sup', 'Support')]
    ACTIVITY_Y = 132
    FORM_Y = 214
    RATING_Y = 255
    RATING_HEIGHT = 58
    CELL = 22
    CELL_GAP = 3
    DAY_PITCH = 38
    DAY_BAR = 14

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setMouseTracking(True)

        self.games = []
        self.summary = None
        self.ratingLabel = ""
        self.ratingTip = ""
        self.ratingTags = []
        self.ratingTips = []
        self.championPixmaps = []
        self.roleIcons = {key: QPixmap(f"app/resource/images/icon-position-{icon}.svg")
                          for key, icon, _ in self.ROLES}
        self.tileRects = []
        self.rolesRect = QRect()

        self.hours = activityByHour([])
        self.days = activityByWeekday([])
        self.hourMax = self.dayMax = 1
        self.hourRects = []
        self.dayRects = []
        self.dayNames = [self.tr("Mon"), self.tr("Tue"), self.tr("Wed"), self.tr("Thu"),
                         self.tr("Fri"), self.tr("Sat"), self.tr("Sun")]

        self._cache = None
        self._cacheKey = None

    def updateGames(self, games):
        self.games = [g for g in games or [] if g]
        self.summary = summarizeGames(self.games, limit=3)
        rating = recentRating(self.games)
        self.ratingLabel = scoreLabel(rating)
        self.ratingTip = scoreTip(rating)
        self.ratingTags = recentTags(rating)
        self.ratingTips.clear()
        extra = self.RATING_HEIGHT if self.ratingLabel or self.ratingTags else 0
        self.setFixedHeight(self.HEIGHT + extra)
        self.championPixmaps = [QPixmap(item['icon']) if item.get('icon') else QPixmap()
                                for item in self.summary['topChampions']]
        self.hours = activityByHour(self.games)
        self.days = activityByWeekday(self.games)
        self.hourMax = max(max(h['games'] for h in self.hours), 1)
        self.dayMax = max(max(d['games'] for d in self.days), 1)
        self._cacheKey = None
        self.update()

    def clearPaintCache(self):
        self._cache = self._cacheKey = None

    # ---------------- 交互: 走势条每格 / 活跃时段 ----------------

    def __tileAt(self, pos):
        for rect, game in self.tileRects:
            if rect.contains(pos):
                return game
        return None

    def __activityTip(self, label, entry):
        """'18:00 - 3 games, 67% win rate'; 全是重开时不写胜率"""
        n = entry['games']
        rate = winRate(entry)
        if rate is None:
            text = self.tr("%1 game") if n == 1 else self.tr("%1 games")
        else:
            text = self.tr("%1 game, %2 win rate") if n == 1 else \
                self.tr("%1 games, %2 win rate")
        text = text.replace("%1", str(n))
        if rate is not None:
            text = text.replace("%2", f"{round(rate * 100)}%")
        return f"{label} - " + text

    def __activityAt(self, pos):
        """命中的小时格 / 星期柱 -> (区域, 提示文字)"""
        for rect, hour in self.hourRects:
            if rect.contains(pos):
                return rect, self.__activityTip(f"{hour:02d}:00", self.hours[hour])
        for rect, day in self.dayRects:
            if rect.contains(pos):
                return rect, self.__activityTip(self.dayNames[day], self.days[day])
        return None

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            for rect, tip in self.ratingTips:
                if rect.contains(e.pos()):
                    RichToolTip.showText(e.globalPos(), tip, self, rect)
                    return True
            game = self.__tileAt(e.pos())
            if game:
                name = connector.manager.champs.get(game['championId'], "") \
                    if getattr(connector, 'manager', None) else ""
                tip = f"{name}  {game['kills']}/{game['deaths']}/{game['assists']}\n" \
                      f"{game['name']}, {timeAgo(game['timeStamp'])}"
                RichToolTip.showText(e.globalPos(), tip.strip(), self)
                return True
            hit = self.__activityAt(e.pos()) if self.summary else None
            if hit:
                RichToolTip.showText(e.globalPos(), hit[1], self, hit[0])
                return True
            if self.rolesRect.contains(e.pos()) and self.summary:
                counts = dict(self.summary['positions'])
                names = {'TOP': self.tr("Top"), 'JUNGLE': self.tr("Jungle"),
                         'MIDDLE': self.tr("Mid"), 'BOTTOM': self.tr("Bot"),
                         'UTILITY': self.tr("Support")}
                RichToolTip.showText(e.globalPos(), "\n".join(
                    self.tr("%1: %2").replace("%1", names[key]).replace(
                        "%2", str(counts.get(key, 0))) for key, _, _ in self.ROLES), self)
                return True
            RichToolTip.hideText()
            e.ignore()
            return True
        return super().event(e)

    def mouseMoveEvent(self, e):
        self.setCursor(Qt.PointingHandCursor if self.__tileAt(e.position().toPoint())
                       else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        game = self.__tileAt(e.position().toPoint())
        if game:
            signalBus.careerGameBarClicked.emit(str(game['gameId']))
            return
        super().mouseReleaseEvent(e)

    # ---------------- 绘制 ----------------

    def paintEvent(self, e):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.__content())
        p.end()

    def __content(self):
        """整张卡画进缓存图, 滚动时只贴图; 尺寸 / 主题 / 胜负色 / 数据变了才重画"""
        dark = isDarkTheme()
        pal = palette(dark)
        winC, loseC = resultColor('win'), resultColor('lose')
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, dark, winC.rgba(), loseC.rgba())
        if key == self._cacheKey:
            return self._cache

        out = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.transparent)

        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                         | QPainter.TextAntialiasing)
        self.__paintCard(p, pal, winC, loseC)
        p.end()

        self._cache, self._cacheKey = out, key
        return out

    def __paintCard(self, p, pal, winC, loseC):
        drawCard(p, self.rect(), pal)

        if self.summary is None:
            return

        games = self.games
        counted = [g for g in games if not g.get('remake')]
        wins = sum(1 for g in counted if g['win'])
        losses = len(counted) - wins

        # 胜负环
        ring = QRectF(22, 20, 88, 88)
        pen = QPen(tint(loseC, 110) if counted else pal['hairline'], 9)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.drawArc(ring.adjusted(4.5, 4.5, -4.5, -4.5), 0, 360 * 16)
        if counted:
            pen.setColor(winC)
            p.setPen(pen)
            p.drawArc(ring.adjusted(4.5, 4.5, -4.5, -4.5), 90 * 16,
                      int(360 * 16 * wins / len(counted)))
        drawText(p, ring, f"{round(wins / len(counted) * 100)}%" if counted else "--",
                 numberFont(20), pal['ink'], Qt.AlignCenter)

        # KDA 汇总
        x = 132
        recent = self.tr("Last %1 games").replace("%1", str(len(games))) + f"   {wins}W {losses}L"
        recentWidth = QFontMetrics(textFont(14)).horizontalAdvance(recent)
        drawText(p, QRectF(x, 16, recentWidth + 2, 20), recent, textFont(14), pal['muted'])
        n = max(len(counted), 1)
        k = sum(g['kills'] for g in counted)
        d = sum(g['deaths'] for g in counted)
        a = sum(g['assists'] for g in counted)
        slash = numberFont(15, 400)
        drawRuns(p, x, 36, 22, ((f"{k / n:.1f}", numberFont(15), pal['ink']),
                                (" / ", slash, pal['muted']),
                                (f"{d / n:.1f}", numberFont(15), loseC),
                                (" / ", slash, pal['muted']),
                                (f"{a / n:.1f}", numberFont(15), pal['ink'])))
        kda = (k + a) / max(d, 1)
        end = drawRuns(p, x, 58, 34, ((f"{kda:.2f}:1", numberFont(26),
                                       kdaColor(kda) or pal['ink']),))
        drawText(p, QRectF(end + 6, 66, 60, 20), "KDA", textFont(14), pal['muted'])
        kps = [g['kp'] for g in counted if g.get('kp') is not None]
        if kps:
            drawRuns(p, x, 92, 20, ((self.tr("KP") + "  ", textFont(14), pal['muted']),
                                    (f"{round(sum(kps) / len(kps) * 100)}%",
                                     numberFont(15), pal['ink'])))

        # 常用英雄
        cx = max(330, x + recentWidth + 16)
        drawText(p, QRectF(cx, 16, 200, 20), self.tr("Most played"), textFont(14), pal['muted'])
        for i, item in enumerate(self.summary['topChampions']):
            y = 38 + i * 26
            drawChampion(p, self.championPixmaps[i], QRectF(cx, y, 22, 22), pal['gold'], 1.5)
            games_ = item['wins'] + item['losses']
            rate = round(item['wins'] / games_ * 100) if games_ else 0
            drawRuns(p, cx + 30, y + 1, 20, (
                (f"{rate}%", numberFont(14), winC if rate >= 60 else pal['ink']),
                (f"   {item['wins']}W {item['losses']}L", numberFont(14, 400), pal['muted']),
                (f"   {item['kda']:.2f} KDA", numberFont(14, 400), pal['muted'])))

        # 分路 (排位): 最常用的一路用海克斯金
        counts = dict(self.summary['positions'])
        total = max(sum(counts.values()), 1)
        top = max(counts, key=counts.get) if counts else None
        rw = len(self.ROLES) * 28
        rx = self.width() - 22 - rw
        drawText(p, QRectF(rx - 40, 16, rw + 40, 18), self.tr("Roles (ranked)"),
                 textFont(14), pal['muted'], Qt.AlignRight | Qt.AlignVCenter)
        for i, (key, _, _) in enumerate(self.ROLES):
            bx = rx + i * 28 + 8
            barTop, barH = 40, 56
            p.setPen(Qt.NoPen)
            p.setBrush(pal['hairline'])
            p.drawRoundedRect(QRectF(bx, barTop, 10, barH), 3, 3)
            h = barH * counts.get(key, 0) / total
            if h:
                p.setBrush(pal['gold'] if key == top else pal['muted'])
                p.drawRoundedRect(QRectF(bx, barTop + barH - h, 10, h), 3, 3)
            p.drawPixmap(QRectF(bx - 3, barTop + barH + 6, 16, 16).toRect(), self.roleIcons[key])
        self.rolesRect = QRect(int(rx), 36, rw, 84)

        self.__paintActivity(p, pal, self.ACTIVITY_Y, winC, loseC)

        # 近期走势: 每格一局, 最新在左
        y = self.FORM_Y
        label = self.tr("Recent form")
        drawText(p, QRectF(22, y, 110, self.TILE), label, textFont(14), pal['muted'])
        tx = 132
        self.tileRects = []
        for game in games:
            if tx + self.TILE > self.width() - 22:
                break
            t = resultType(game)
            rect = QRectF(tx, y, self.TILE, self.TILE)
            p.setPen(Qt.NoPen)
            p.setBrush(resultColor(t) if t != 'remake' else pal['hairline'])
            p.drawRoundedRect(rect, 4, 4)
            drawText(p, rect, {'win': "W", 'lose': "L", 'remake': "R"}[t], numberFont(14),
                     QColor(255, 255, 255) if t != 'remake' else pal['muted'], Qt.AlignCenter)
            self.tileRects.append((rect.toRect(), game))
            tx += self.TILE + self.TILE_GAP
        newest, newestFont = self.tr("Newest first"), textFont(14)
        newestWidth = QFontMetrics(newestFont).horizontalAdvance(newest)
        if games and tx + 6 + newestWidth <= self.width() - 22:
            drawText(p, QRectF(tx + 6, y, newestWidth, self.TILE), newest, newestFont, pal['muted'])

        if self.ratingLabel or self.ratingTags:
            self.__paintRatings(p, pal)

    def __paintRatings(self, p, pal):
        left, right, y = 22, self.width() - 22, self.RATING_Y
        gap, height = 6, 22
        p.setPen(QPen(pal['hairline'], 1))
        p.drawLine(left, y - 7, right, y - 7)
        self.ratingTips = []
        x = left
        if self.ratingLabel:
            font = textFont(16, True)
            width = QFontMetrics(font).horizontalAdvance(self.ratingLabel) + 20
            rect = QRect(x, y, width, height)
            p.setPen(Qt.NoPen)
            p.setBrush(tint(pal['gold'], 42))
            p.drawRoundedRect(rect, 6, 6)
            drawText(p, QRectF(rect), self.ratingLabel, font, pal['ink'], Qt.AlignCenter)
            self.ratingTips.append((rect, self.ratingTip))
            x += width + gap
        font = textFont(14)
        metrics = QFontMetrics(font)
        overflowRoom = metrics.horizontalAdvance(f"+{len(self.ratingTags)}") + 18 + gap
        for index, (label, tip) in enumerate(self.ratingTags):
            width = metrics.horizontalAdvance(label) + 18
            if x + width > right and y == self.RATING_Y:
                x, y = left, y + height + 4
            if y != self.RATING_Y and x + width > right - overflowRoom:
                hidden = self.ratingTags[index:]
                count = f"+{len(hidden)}"
                rect = QRect(right - overflowRoom + gap, y, overflowRoom - gap, height)
                drawTag(p, QRectF(rect), count, TAG_COLORS['rank'], font, pal)
                tip = "\n".join(detail or name for name, detail in hidden)
                self.ratingTips.append((rect, tip))
                break
            rect = QRect(x, y, width, height)
            drawTag(p, QRectF(rect), label, TAG_COLORS['rank'], font, pal)
            self.ratingTips.append((rect, tip or label))
            x += width + gap

    def __paintActivity(self, p, pal, y, winC, loseC):
        """
        活跃时段 (本地时间): 24 小时格分上午 / 下午两行, 填充深浅 = 该小时开始的场次,
        没有对局的小时只画发丝线框; 右侧周一 ~ 周日柱, 高 = 场次, 颜色 = 胜率
        (>= 50% 胜色, 否则负色, 离 50% 越远越不透明). 统计在 updateGames 里算好.
        """
        ink, muted, sheet = pal['ink'], pal['muted'], pal['sheet']
        labelFont, cellFont = textFont(14), numberFont(14, 500)
        cell, gap = self.CELL, self.CELL_GAP
        drawText(p, QRectF(22, y, 110, cell), self.tr("Activity"), labelFont, muted)

        halves = (self.tr("AM"), self.tr("PM"))
        metrics = QFontMetrics(labelFont)
        halfW = max(28, max(metrics.horizontalAdvance(label) for label in halves) + 6)
        cellsX = 132 + halfW
        self.hourRects = []
        for row, half in enumerate(halves):
            cy = y + row * (cell + 4)
            drawText(p, QRectF(132, cy, halfW, cell), half, labelFont, muted)
            for col in range(12):
                hour = row * 12 + col
                n = self.hours[hour]['games']
                rect = QRectF(cellsX + col * (cell + gap), cy, cell, cell)
                if n:
                    # 墨色按场次叠在纸面上; 数字取墨色 / 纸面色里与底色对比更强的
                    t = (60 + 170 * n / self.hourMax) / 255
                    fill = QColor.fromRgbF(*(i * t + s * (1 - t) for i, s in
                                             zip(ink.getRgbF()[:3], sheet.getRgbF()[:3])))
                    p.setPen(Qt.NoPen)
                    p.setBrush(fill)
                    p.drawRoundedRect(rect, 4, 4)
                    color = ink if contrast(fill, ink) >= contrast(fill, sheet) else sheet
                else:
                    p.setPen(QPen(pal['hairline'], 1))
                    p.setBrush(Qt.NoBrush)
                    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
                    color = muted
                drawText(p, rect, str(hour), cellFont, color, Qt.AlignCenter)
                self.hourRects.append((rect.toRect(), hour))

        # 星期柱: 与小时格同高, 下方写星期, 周末加粗
        hoursEnd = cellsX + 12 * (cell + gap) - gap
        pitch = min(self.DAY_PITCH, max(30, (self.width() - hoursEnd - 34) // 7))
        daysX = hoursEnd + max(12, min(36, self.width() - 22 - hoursEnd - 7 * pitch))
        barH = 2 * cell + 4
        boldFont = textFont(14, True)
        self.dayRects = []
        for day, entry in enumerate(self.days):
            sx = daysX + day * pitch
            bar = QRectF(sx + (pitch - self.DAY_BAR) / 2, y, self.DAY_BAR, barH)
            p.setPen(Qt.NoPen)
            p.setBrush(pal['hairline'])
            p.drawRoundedRect(bar, 3, 3)
            if entry['games']:
                h = max(barH * entry['games'] / self.dayMax, 4)
                rate = winRate(entry)
                if rate is None:
                    p.setBrush(muted)
                else:
                    p.setBrush(tint(winC if rate >= 0.5 else loseC,
                                    100 + int(155 * min(abs(rate - 0.5) / 0.3, 1))))
                p.drawRoundedRect(QRectF(bar.left(), bar.bottom() - h, bar.width(), h), 3, 3)
            weekend = day >= 5
            drawText(p, QRectF(sx, y + barH + 4, pitch, 20), self.dayNames[day],
                     boldFont if weekend else labelFont, ink if weekend else muted,
                     Qt.AlignCenter)
            self.dayRects.append((QRect(sx, y, pitch, barH + 24), day))


class CareerRowPaintCache:
    """Keep the most recently painted rows of one Career page in memory."""

    # Keep one default history page warm, even when more pages are appended.
    MAX_ROWS = 20

    def __init__(self):
        self._rows = OrderedDict()

    def touch(self, row):
        key = ref(row)
        self._rows[key] = None
        self._rows.move_to_end(key)
        if len(self._rows) > self.MAX_ROWS:
            oldest, _ = self._rows.popitem(last=False)
            self._clearRow(oldest())

    def discard(self, row):
        self._rows.pop(ref(row), None)
        self._clearRow(row)

    def clear(self):
        for key in self._rows:
            self._clearRow(key())
        self._rows.clear()

    @staticmethod
    def _clearRow(row):
        if row is not None:
            row._cache = row._cacheKey = None


class CareerGameRow(ColorAnimationFrame):
    """
    生涯页一局 (记分表一行), 整行自绘:

        ▌Ranked Solo/Duo  [英雄][技能][符文]  4 / 10 / 10   [物品 x 7]      KP 50%   玩家1 玩家6
        ▌34 minutes ago                       1.40:1 KDA    6.2 [4th]       CS 346   ...
        ▌Defeat  32m 59s                                                    Gold 18,199

    胜负由左侧实色边条 + 浅色底表达 (颜色取自设置里的卡片颜色), 数字用 Bahnschrift.
    物品详情 / 数据说明 / 点玩家名打开生涯靠命中测试. 最右一整条是展开对局详情的按钮.
    """

    HEIGHT = 104
    MARGIN = 18
    INFO_W = 132
    ICON = 56
    SMALL = 24
    KDA_W = 128
    ITEM = 26
    STATS_W = 130
    CHIP_W = 108
    EXPAND_W = 40
    RANK_ICON = 16
    # 数据列的行数 (3 行 + 对线得分 + 平均段位) -> (行距, 第一行到行中线的距离)
    STATS_LAYOUT = {3: (21, 30), 4: (18, 37), 5: (17, 44)}

    def __init__(self, game: dict, currentPuuid=None, parent=None, *, paintCache=None):
        type = resultType(game)

        super().__init__(type=type, parent=parent)
        self.setProperty('pressed', False)
        self.setMinimumWidth(TABLE_MIN_W)  # Same minimum as the expanded match below this row.
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setMouseTracking(True)

        self.game = game
        self.gameId = game['gameId']
        self.expanded = False
        self.expandHover = False
        self.resultType = type
        self.currentPuuid = currentPuuid
        self._paintCache = paintCache

        self.championPixmap = QPixmap(game["championIcon"])
        self.spells = [QPixmap(game["spell1Icon"]), QPixmap(game["spell2Icon"])]
        self.rune = QPixmap(game["runeIcon"]) if game.get("runeIcon") else QPixmap()
        itemIds = game.get('itemIds') or [0] * len(game['itemIcons'])
        self.items = [(QPixmap(icon) if itemId else QPixmap(), itemId)
                      for icon, itemId in zip(game['itemIcons'], itemIds)]
        secs = game.get('durationSecs') or 0
        cs = game.get('cs', 0)
        self.csValue = f"{cs}" + (f" ({cs / (secs / 60):.1f})" if secs >= 60 else "")
        self.goldValue = f"{game.get('gold', 0):,}"
        self.resultText = {'remake': self.tr("Remake"), 'win': self.tr("Victory"),
                           'lose': self.tr("Defeat")}[type]
        self.agoText = timeAgo(game['timeStamp'])
        self.durationText = durationText(secs)
        self.modeText = QFontMetrics(textFont(14, True)).elidedText(
            game.get('name') or '', Qt.ElideRight, self.INFO_W)

        # 命中区域, 绘制时按当前宽度算出
        self.itemRects = []
        self.playerRects = []
        self.statsRect = QRect()
        self.scoreRect = QRect()
        self.laningRect = QRect()
        self.avgRankRect = QRect()
        self.infoRect = QRect()
        self.ratingTagTips = []

        self._cache = None
        self._cacheKey = None

        self.refreshDetail()
        self.laning = None
        self.laningTip = ""
        self.refreshLaning()

        self.avgRank = None
        self.avgRankText = ""
        self.avgRankTip = ""
        self.avgRankPixmap = QPixmap()
        self.refreshAvgRank()

        self.clicked.connect(
            lambda: signalBus.careerGameBarClicked.emit(str(self.gameId)))

    def refreshDetail(self):
        """
        徽章 / 评分 / 参团率 / 右侧 10 名玩家来自完整对局 (tools.attachCareerDetails, 战绩行显示后
        逐局补上); 补上后调用一次重新取值
        """
        game = self.game
        self.tags = gameTags(game)
        fromOpgg = game.get('source') == 'opgg'
        rating = game.get('rating') if not game.get('remake') and not fromOpgg else None
        multi, other = [], []
        for tag in (rating or {}).get('tags', ()):
            target = multi if tag['kind'] in ('double', 'triple', 'quadra', 'penta') else other
            target.append(tag)
        self.ratingTags = [(label, tip, TAG_COLORS[color])
                           for group, color in ((multi, 'multiKill'), (other, 'rank'))
                           for label, tip in matchTags({'tags': group})]
        self.ratingTagTips.clear()

        teams = {}
        for player in game.get('participants') or []:
            teams.setdefault(player['teamId'], []).append(player)
        self.teams = [team[:5] for team in list(teams.values())[:2]]
        self.playerIcons = {id(p): QPixmap(p['championIcon'])
                            for team in self.teams for p in team}

        kp = game.get('kp')
        self.kpValue = f"{round(kp * 100)}%" if kp is not None else ""

        # OP Score (0 ~ 10, app/lol/tools.py opScore); 重开 / 评分没取到时为 None, 不画
        self.opScore = None if game.get('remake') else game.get('opScore')
        # a row from OP.GG carries OP.GG's own score and no vision score
        scoreTips = []
        if game.get('scoreRank'):
            score = "" if self.opScore is None else f"{self.opScore:.1f}  "
            ranked = score + f"(#{game['scoreRank']} / {game['scorePlayers']})"
            if fromOpgg:
                scoreTips.append(self.tr("OP.GG score: %1").replace("%1", ranked))
            else:
                scoreTips.append(self.tr("Match score: %1").replace("%1", ranked))
                scoreTips.append(self.tr(
                    "0-10 rating of kill participation, damage, KDA, damage taken, gold and "
                    "vision vs. everyone in the game; an average game is about 5.5."))
            scoreTips.append(self.tr(
                "MVP: best score on the winning team, SVP: best on the losing team"))
        ratingTip = matchRatingTip(rating)
        if ratingTip:
            scoreTips.append(ratingTip)
        self.scoreTip = "\n".join(scoreTips)
        statsTips = [self.tr("Damage: %1").replace("%1", f"{game.get('damage', 0):,}")]
        if not fromOpgg:
            statsTips.append(self.tr("Vision: %1").replace("%1", str(game.get('visionScore', 0))))
        self.statsTip = "\n".join(statsTips + scoreTips)

        self._cacheKey = None
        self.update()

    def refreshLaning(self):
        """game['laning'] (app/lol/laning.py, 战绩行显示后异步补上) 到了就多画一行 "对线 30 : 70" """
        laning = self.game.get('laning')
        if laning == self.laning:
            return

        self.laning = laning
        if laning:
            self.laningTip = "\n".join((
                self.tr("Laning: %1").replace("%1", f"{laning['mine']} : {laning['theirs']}"),
                self.tr("Laning score: your lane advantage over the opponent in the same "
                        "position during the first 14 minutes."),
                self.tr("Your share of the two players' gold (50%), XP (30%) and CS (20%) "
                        "at 14:00; supports: gold 60%, XP 40%.")))
        self._cacheKey = None
        self.update()

    def refreshAvgRank(self):
        """
        game['avgRank'] (app/lol/avg_rank.py, 战绩行显示后异步补上) 到了就多画一行 "[徽章] 黄金 IV";
        来源 (OP.GG / 开局时的记录 / 当前段位估算) 写在悬停提示里
        """
        avgRank = self.game.get('avgRank')
        if avgRank == self.avgRank:
            return

        self.avgRank = avgRank
        self.avgRankText = tierText(avgRank['tier'], avgRank['division']) if avgRank else ""
        if self.avgRankText:
            self.avgRankPixmap = rankMiniPixmap(avgRank['tier'], self.RANK_ICON)
            source = avgRank.get('source')
            if source == 'opgg':
                lines = [self.tr("Average rank of the players at the time of the game, "
                                 "from OP.GG.")]
            else:
                if source == 'snapshot':
                    line = self.tr("Average of the ranks Seraphine recorded when the game "
                                   "started (%1 of %2 players ranked).")
                else:
                    # 当前段位的估算: 不是打这局时的段位, 文字前标 "≈"
                    self.avgRankText = "≈ " + self.avgRankText
                    line = self.tr("Estimate from the players' current ranks (%1 of %2 players "
                                   "ranked): no rank from the time of the game is available "
                                   "for this game.")
                lines = [line.replace("%1", str(avgRank.get('players', '?')))
                         .replace("%2", str(avgRank.get('total', '?'))),
                         self.tr("Flex games use flex ranks, all other queues solo/duo ranks; "
                                 "unranked players are left out.")]
            self.avgRankTip = "\n".join(
                [self.tr("Average rank: %1").replace("%1", self.avgRankText)] + lines)
        self._cacheKey = None
        self.update()

    # ---------------- 命中测试 ----------------

    def __playerAt(self, pos):
        for rect, player in self.playerRects:
            if rect.contains(pos):
                return player
        return None

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            pos = e.pos()
            for rect, itemId in self.itemRects:
                if rect.contains(pos) and itemId:
                    html = itemTooltipHtml(itemId)
                    if html:
                        RichToolTip.showText(e.globalPos(), html, self, rect)
                        return True
            for rect, player in self.playerRects:
                if rect.contains(pos):
                    name = player['name'] or "?"
                    if player.get('tagLine'):
                        name += f"#{player['tagLine']}"
                    RichToolTip.showText(e.globalPos(), name, self, rect)
                    return True
            if self.laning and self.laningRect.contains(pos):
                RichToolTip.showText(e.globalPos(), self.laningTip, self, self.laningRect)
                return True
            if self.avgRankText and self.avgRankRect.contains(pos):
                RichToolTip.showText(e.globalPos(), self.avgRankTip, self, self.avgRankRect)
                return True
            if self.statsRect.contains(pos):
                RichToolTip.showText(e.globalPos(), self.statsTip, self, self.statsRect)
                return True
            if self.scoreTip and self.scoreRect.contains(pos):
                RichToolTip.showText(e.globalPos(), self.scoreTip, self, self.scoreRect)
                return True
            for rect, tip in self.ratingTagTips:
                if rect.contains(pos):
                    RichToolTip.showText(e.globalPos(), tip, self, rect)
                    return True
            if self.infoRect.contains(pos):
                tip = self.game.get('time', '')
                if self.modeText != (self.game.get('name') or ''):
                    tip = f"{self.game['name']}\n{tip}".strip()
                RichToolTip.showText(e.globalPos(), tip, self, self.infoRect)
                return True
            RichToolTip.hideText()
            e.ignore()
            return True

        return super().event(e)

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        player = self.__playerAt(pos)
        clickable = player and player.get('puuid') and player.get('puuid') != self.currentPuuid
        self.__setExpandHover(self.expandRect().contains(pos))
        self.setCursor(Qt.PointingHandCursor if clickable or self.expandHover else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self.__setExpandHover(False)
        super().leaveEvent(e)

    def __setExpandHover(self, hover):
        if hover != self.expandHover:
            self.expandHover = hover
            self.update()

    def expandRect(self):
        """the button at the right end, as high as the row"""
        return QRect(self.width() - self.EXPAND_W, 0, self.EXPAND_W, self.height())

    def mouseReleaseEvent(self, e):
        # 点玩家名打开其生涯, 不触发整行的点击 (打开对局详情)
        player = self.__playerAt(e.position().toPoint())
        if player and player.get('puuid'):
            self.setProperty('pressed', False)
            signalBus.toCareerInterface.emit(player['puuid'])
            e.accept()
            return

        super().mouseReleaseEvent(e)

    # ---------------- 绘制 ----------------

    def paintEvent(self, e):
        pal = palette()
        color = resultColor(self.resultType)
        hover = getattr(self, 'isHover', False)

        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)

        # 底: 纸面 + 结果色浅底 (悬停时稍深) + 左侧实色边条
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        p.setPen(QPen(pal['hairline'], 1))
        p.setBrush(pal['sheet'])
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(tint(color, 30 if hover else 15))
        p.drawPath(path)
        p.save()
        p.setClipPath(path)
        p.fillRect(QRectF(0, 0, 5, self.height()), color if self.resultType != 'remake'
                   else pal['muted'])
        button = QRectF(self.expandRect())
        p.fillRect(button, tint(color, 80 if self.expandHover else 40))
        p.restore()

        p.drawPixmap(0, 0, self.__content())
        if self._paintCache is not None:
            self._paintCache.touch(self)
        # 展开按钮的箭头: 收起时朝下, 展开后朝上
        p.setPen(QPen(pal['ink'], 2.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        dy = -4 if self.expanded else 4
        p.drawPolyline(QPolygonF([button.center() + QPointF(-8, -dy), button.center() + QPointF(0, dy),
                                  button.center() + QPointF(8, -dy)]))
        p.end()

    def __content(self):
        dark = isDarkTheme()
        pal = palette(dark)
        deaths = deathsColor()
        color = resultColor(self.resultType)
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, dark, deaths.rgba(), color.rgba(),
               resultColor('win').rgba(), resultColor('lose').rgba())
        if key == self._cacheKey:
            return self._cache

        ink, muted = pal['ink'], pal['muted']

        out = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.transparent)

        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                         | QPainter.TextAntialiasing)

        m, w, h = self.MARGIN, self.width(), self.height()

        # 左: 模式 / 多久前 / 结果 + 时长
        x = m
        drawText(p, QRectF(x, 14, self.INFO_W, 20), self.modeText, textFont(14, True), ink)
        drawText(p, QRectF(x, 34, self.INFO_W, 18), self.agoText, textFont(14), muted)
        end = drawRuns(p, x, 62, 22, ((self.resultText, textFont(14, True),
                                       color if self.resultType != 'remake' else muted),))
        drawText(p, QRectF(end + 8, 63, 100, 22), self.durationText, numberFont(14, 400), muted)
        self.infoRect = QRect(x, 14, self.INFO_W, 72)
        x += self.INFO_W + 8

        # 英雄头像 (金边) + 等级角标
        iconRect = QRectF(x, (h - self.ICON) / 2, self.ICON, self.ICON)
        drawChampion(p, self.championPixmap, iconRect, pal['gold'], 2, crop=6)
        level = QRectF(iconRect.right() - 18, iconRect.bottom() - 18, 22, 22)
        p.setPen(QPen(pal['gold'], 1.5))
        p.setBrush(pal['sheet'])
        p.drawEllipse(level)
        drawText(p, level, str(self.game['champLevel']), numberFont(14), ink, Qt.AlignCenter)
        x += self.ICON + 14

        # 召唤师技能 (竖排) + 基石符文
        top = (h - 2 * self.SMALL - 3) / 2
        for i, spell in enumerate(self.spells):
            drawRoundedPixmap(p, spell, QRectF(x, top + i * (self.SMALL + 3),
                                               self.SMALL, self.SMALL), 4)
        x += self.SMALL + 4
        if not self.rune.isNull():
            p.drawPixmap(QRectF(x, top, self.SMALL, self.SMALL).toRect(), self.rune)
        x += self.SMALL + 16

        # Budget for the roster before it arrives. On narrow rows, stack KDA,
        # items and badges in one column instead of moving stats over the items.
        itemsW = 7 * self.ITEM + 6 * 3
        right = w - self.EXPAND_W - 6
        playerRoom = right - self.STATS_W - 18 - 8
        preferredStatsX = playerRoom - 2 * self.CHIP_W
        compact = preferredStatsX < x + self.KDA_W + 8 + itemsW + 12
        itemsX = x if compact else x + self.KDA_W + 8
        statsX = max(itemsX + itemsW + 12, min(itemsX + itemsW + 27, preferredStatsX))

        kdaTop = 5 if compact else h / 2 - 24
        size = 18 if compact else 21
        bold, thin = numberFont(size), numberFont(size, 300)
        end = drawRuns(p, x, kdaTop, 28, ((str(self.game['kills']), bold, ink),
                                          (" / ", thin, muted),
                                          (str(self.game['deaths']), bold, deaths),
                                          (" / ", thin, muted),
                                          (str(self.game['assists']), bold, ink)))
        kda = (self.game['kills'] + self.game['assists']) / max(self.game['deaths'], 1)
        ratioX, ratioY = (end + 12, kdaTop + 6) if compact else (x, kdaTop + 30)
        drawRuns(p, ratioX, ratioY, 18, ((f"{kda:.2f}:1", numberFont(14), kdaColor(kda) or muted),
                                         ("  KDA", textFont(14), muted)))

        # 右: 本局 10 名玩家 (两队各一列)
        self.playerRects = []
        if self.teams:
            chipW = min(self.CHIP_W, (playerRoom - statsX) // 2)
            playersX = right - 2 * chipW - 8
            rowH = 18
            playersTop = (h - 5 * rowH) / 2
            for column, team in enumerate(self.teams):
                for row, player in enumerate(team):
                    px = playersX + column * (chipW + 8)
                    py = playersTop + row * rowH
                    drawRoundedPixmap(p, self.playerIcons[id(player)],
                                      QRectF(px, py + 1, 16, 16), 3)
                    isSelf = player.get('puuid') == self.currentPuuid
                    nameFont = textFont(14, isSelf)
                    # 只画名字, #tag 留给悬停提示
                    name = QFontMetrics(nameFont).elidedText(
                        player['name'] or "?", Qt.ElideRight, chipW - 22)
                    drawText(p, QRectF(px + 21, py, chipW - 21, rowH), name,
                             nameFont, ink if isSelf else muted)
                    self.playerRects.append(
                        (QRect(int(px), int(py), chipW, rowH), player))

        # 参团率 / 补刀 / 金币: 灰色标签 + 墨色数字
        # 有对线得分 (对线 30 : 70) / 平均段位 ([徽章] 黄金 IV) 时各多一行, 行距收紧
        pitch, above = self.STATS_LAYOUT[3 + bool(self.laning) + bool(self.avgRankText)]
        statsTop = h / 2 - above
        stats = ((self.tr("KP"), self.kpValue, 16), (self.tr("CS"), self.csValue, 14),
                 (self.tr("Gold"), self.goldValue, 14))
        metrics = QFontMetrics(textFont(14))
        labelW = max(40, max(metrics.horizontalAdvance(label) for label, _, _ in stats) + 6)
        for i, (label, value, size) in enumerate(stats):
            if not value:
                continue
            y = statsTop + i * pitch
            drawText(p, QRectF(statsX, y, labelW, 20), label, textFont(14), muted)
            drawText(p, QRectF(statsX + labelW, y, self.STATS_W - labelW, 20), value,
                     numberFont(size, 600 if i == 0 else 400), ink)
        self.statsRect = QRect(int(statsX), int(statsTop), self.STATS_W, 3 * pitch + 2)
        self.laningRect = QRect()
        if self.laning:
            y = statsTop + 3 * pitch
            label, labelFont = self.tr("Laning"), textFont(14)
            labelW = max(40, QFontMetrics(labelFont).horizontalAdvance(label) + 6)
            drawText(p, QRectF(statsX, y, labelW, 20), label, labelFont, muted)
            mine = self.laning['mine']
            mineColor = resultColor('win' if mine >= 50 else 'lose')
            drawRuns(p, statsX + labelW, y, 20, ((str(mine), numberFont(14, 600), mineColor),
                                                 (" : ", numberFont(14, 300), muted),
                                                 (str(self.laning['theirs']), numberFont(14, 400),
                                                  ink)))
            self.laningRect = QRect(int(statsX), int(y), self.STATS_W, 20)
        self.avgRankRect = QRect()
        if self.avgRankText:
            y = statsTop + (4 if self.laning else 3) * pitch
            icon = self.RANK_ICON
            p.drawPixmap(QRectF(statsX, y + (20 - icon) / 2, icon, icon).toRect(),
                         self.avgRankPixmap)
            drawText(p, QRectF(statsX + icon + 6, y, self.STATS_W - icon - 6, 20),
                     self.avgRankText, textFont(14), ink)
            self.avgRankRect = QRect(int(statsX), int(y), self.STATS_W, 20)

        # 物品 (空格画发丝线框) + 标签
        self.itemRects = []
        itemsTop = h / 2 - self.ITEM / 2 - 2 if compact else h / 2 - self.ITEM - 4
        for i, (pixmap, itemId) in enumerate(self.items):
            rect = QRectF(itemsX + i * (self.ITEM + 3), itemsTop, self.ITEM, self.ITEM)
            if itemId:
                drawRoundedPixmap(p, pixmap, rect, 5)
            else:
                p.setPen(QPen(pal['hairline'], 1))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
            self.itemRects.append((rect.toRect(), itemId))

        # 标签行: [8.7 MVP] 评分 + 名次 / 徽章为一组排最前, 多杀标签在后;
        # 窄窗口下放不下 (会压到右边数据列) 的标签不画
        tagX, tagY = itemsX, itemsTop + self.ITEM + 8
        tagLimit = statsX - 10
        pillFont = textFont(14, True)
        metrics = QFontMetrics(pillFont)
        isMulti = TAG_COLORS['multiKill']
        tags = sorted(self.tags, key=lambda t: t[1] == isMulti)
        if any(color == isMulti for _, _, color in self.ratingTags):
            tags = [(label, color) for label, color in tags if color != isMulti]
        self.scoreRect = QRect()
        self.ratingTagTips = []
        if self.opScore is not None:
            scoreFont = numberFont(20, 700)
            scoreText = f"{self.opScore:.1f}"
            scoreW = QFontMetrics(scoreFont).horizontalAdvance(scoreText)
            drawText(p, QRectF(tagX, tagY - 1, scoreW + 2, 24), scoreText, scoreFont,
                     opScoreColor(self.opScore, dark))
            self.scoreRect = QRect(int(tagX), int(tagY), int(scoreW), 22)
            tagX += scoreW + 6
        for i, (string, tagColor) in enumerate(tags):
            rect = QRectF(tagX, tagY, metrics.horizontalAdvance(string) + 18, 22)
            if rect.right() > tagLimit:
                break
            if i == 0 and tagColor != TAG_COLORS['multiKill']:
                self.scoreRect = self.scoreRect.united(rect.toRect())
            drawTag(p, rect, string, tagColor, pillFont, pal)
            tagX += rect.width() + 6
        more = False
        overflowRoom = 22
        for i, (label, tip, color) in enumerate(self.ratingTags):
            rect = QRectF(tagX, tagY, metrics.horizontalAdvance(label) + 18, 22)
            needsOverflow = more or i < len(self.ratingTags) - 1
            spare = overflowRoom if needsOverflow and color != isMulti else 0
            if rect.right() > tagLimit - spare:
                more = True
                continue
            drawTag(p, rect, label, color, pillFont, pal)
            self.ratingTagTips.append((rect.toRect(), tip or label))
            tagX += rect.width() + 6
        if more and tagX + overflowRoom <= tagLimit:
            rect = QRectF(tagX, tagY, overflowRoom, 22)
            drawTag(p, rect, "…", TAG_COLORS['rank'], pillFont, pal)
            self.ratingTagTips.append((rect.toRect(), self.scoreTip))

        p.end()

        self._cache, self._cacheKey = out, key
        return out
