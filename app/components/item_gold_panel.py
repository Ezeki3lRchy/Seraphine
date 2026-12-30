"""Live item value rankings and team lead history on the game info page.
The overlay shares the ranking, price scale, colours and cached champion portraits.
"""
import asyncio

from PySide6.QtCore import QCoreApplication, QEvent, QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPixmap, QPen
from PySide6.QtWidgets import QWidget, QSizePolicy

from app.common.signals import signalBus
from app.common.config import cfg
from app.common.logger import logger
from app.components.design_tokens import numberFont, textFont, resultColor, tint
from app.components.rich_tooltip import RichToolTip
from app.components.gold_display import RIGHT, drawChart, fitNumber, goldText, teamColors, textWidth
from app.components.gold_display import diffText as diffText
from app.components.paint import drawText, drawChampion, drawRoundedPixmap
from app.components.scoreboard import cachedContent
from app.lol.live_client import resolveChampionId

TAG = "ItemGoldPanel"

PAD = 10
CONTENT_H = 178
ANIMATION_MS = 180


def diffColor(diff, neutral):
    """The one colour rule: zero -> neutral, ahead -> win colour, behind -> lose colour"""
    diff = int(round(diff or 0))
    if diff == 0:
        return QColor(neutral)
    return resultColor('win' if diff > 0 else 'lose')


def drawRankings(p, rect, summary, icons, pal, *, columns=1):
    """Rank order runs down the first column and continues at the top of the next."""
    players = summary['rankings']
    compact = columns > 1
    rowCount = max(1, (len(players) + columns - 1) // columns)
    columnGap = 26 if compact else 0
    colWidth = (rect.width() - columnGap) / columns
    rowHeight = rect.height() / rowCount
    colors = teamColors(pal)
    number = numberFont(15 if compact else 17, 600)
    rankFont = numberFont(13 if compact else 15, 600)
    iconSize = min(20 if compact else 26, rowHeight - 4)
    nameFont = QFont(textFont(12 if compact else 13))
    if not compact:
        nameFont.setWeight(QFont.DemiBold)
    badgeFont = textFont(10, True)
    you = QCoreApplication.translate("ItemGoldContent", "You")
    badgeWidth = textWidth(badgeFont, you) + 8
    nameX = (23 if compact else 26) + iconSize + (7 if compact else 11)
    valueWidth = max(50 if compact else 60, textWidth(number, "88,888") + 2)
    # Reserve enough room for the widest champion including the local badge, then
    # give the rest to a common bar scale. Long names elide before the badge.
    nameWidth = max((textWidth(nameFont, player['championName']) +
                     (badgeWidth + 6 if player['isLocal'] else 0) for player in players), default=0)
    nameWidth = min(max(nameWidth + 3, 56), 98, colWidth - nameX - valueWidth - 52)
    nameWidth = max(nameWidth, badgeWidth + 16)
    barLeft = nameX + nameWidth + 10
    barWidth = colWidth - valueWidth - (9 if compact else 21) - barLeft
    maximum = max(players[0]['value'], 1) if players else 1
    private = cfg.get(cfg.streamPrivacy)
    rows = []
    for i, player in enumerate(players):
        col, index = divmod(i, rowCount)
        x = rect.x() + col * (colWidth + columnGap)
        y = rect.y() + index * rowHeight
        row = QRectF(x, y, colWidth, rowHeight)
        rows.append(row)
        cy = row.center().y()
        team = colors[0 if player['isAlly'] else 1]
        local = player['isLocal']
        if local:
            p.setPen(Qt.NoPen)
            p.setBrush(tint(team, 40))
            p.drawRoundedRect(row.adjusted(-7, 1, 7, -1), 6, 6)
            p.setBrush(team)
            p.drawRoundedRect(QRectF(x - 8, cy - 10, 3, 20), 1.5, 1.5)
        elif index and not players[i - 1]['isLocal']:
            p.setPen(QPen(pal['hairline'], .65))
            p.drawLine(row.topLeft(), row.topRight())

        color = pal['gold'] if i == 0 else pal['muted']
        if not compact and i in (1, 2):
            color = QColor('#CFD9E7' if i == 1 else '#EBAC83')
        drawText(p, QRectF(x - 2, y, 20, rowHeight), str(i + 1), rankFont, color, Qt.AlignCenter)

        icon = QRectF(x + (23 if compact else 26), cy - iconSize / 2, iconSize, iconSize)
        name = player['championName'] or ("" if private else player['name']) or "?"
        pixmap = icons.get(player['championName'])
        p.save()
        if player['isDead']:
            p.setOpacity(.45)
        if pixmap is None or pixmap.isNull():
            p.setPen(QPen(team, 1))
            p.setBrush(pal['hairline'])
            p.drawRoundedRect(icon, 5, 5)
            drawText(p, icon, name[0], nameFont, pal['ink'], Qt.AlignCenter)
        elif compact:
            drawChampion(p, pixmap, icon, team, ring=1, crop=4)
        else:
            drawRoundedPixmap(p, pixmap, icon, 5)
            p.setPen(QPen(team, 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(icon, 5, 5)
        p.restore()

        available = nameWidth - (badgeWidth + 6 if local else 0)
        display = QFontMetrics(nameFont).elidedText(name, Qt.ElideRight, int(available))
        drawText(p, QRectF(x + nameX, y, available, rowHeight), display, nameFont,
                 pal['muted'] if player['isDead'] else pal['ink'])
        if local:
            badge = QRectF(x + nameX + textWidth(nameFont, display) + 5, cy - 8, badgeWidth, 16)
            p.setPen(Qt.NoPen)
            p.setBrush(tint(team, 66))
            p.drawRoundedRect(badge, 4, 4)
            drawText(p, badge, you, badgeFont, pal['ink'], Qt.AlignCenter)

        value = player['value']
        if barWidth >= 8:
            height = 5 if compact else 6.5
            track = QRectF(x + barLeft, cy - height / 2, barWidth, height)
            p.setPen(Qt.NoPen)
            p.setBrush(pal['hairline'])
            p.drawRoundedRect(track, 2.5, 2.5)
            if value > 0:
                track.setWidth(max(1, barWidth * value / maximum))
                gradient = QLinearGradient(track.topLeft(), track.topRight())
                gradient.setColorAt(0, team.darker(120))
                gradient.setColorAt(1, team)
                p.setBrush(gradient)
                p.drawRoundedRect(track, 2.5, 2.5)
        valueText = fitNumber(goldText(value), goldText(value, True), number, valueWidth)
        drawText(p, QRectF(row.right() - valueWidth, y, valueWidth, rowHeight), valueText,
                 number, pal['gold'] if not compact and not i else pal['ink'], RIGHT)
    return rows


def drawRankHeader(p, rect, count, pal, compact=False):
    title = QCoreApplication.translate("ItemGoldContent", "Rankings")
    countText = QCoreApplication.translate("ItemGoldContent", "%1 players").replace("%1", str(count))
    titleFont = textFont(13 if compact else 15, True)
    drawText(p, rect, title, titleFont, pal['ink'])
    x = rect.x() + textWidth(titleFont, title) + 10
    drawText(p, QRectF(x, rect.y(), 110, rect.height()), countText, textFont(12), pal['muted'])
    valueText = QCoreApplication.translate("ItemGoldContent", "Item value")
    font = textFont(12, True)
    drawText(p, rect.adjusted(0, 0, -15, 0), valueText, font, pal['ink'], RIGHT)
    x, cy = rect.right() - 26 - textWidth(font, valueText), rect.center().y()
    p.setBrush(pal['gold'])
    p.setPen(QPen(pal['sheet'], .75))
    for dy in (4, 1, -2):
        p.drawEllipse(QPointF(x, cy + dy), 6.5, 2.7)
    p.setPen(QPen(pal['muted'], 1.4))
    x = rect.right() - 5
    p.drawLine(QPointF(x, cy - 5), QPointF(x, cy + 5))
    for d in (-4, 4):
        p.drawLine(QPointF(x, cy + 5), QPointF(x + d, cy + 1))


def tipOwnedBy(widget):
    tip = RichToolTip._instance
    return tip is not None and tip.isVisible() and tip._owner is widget


class ItemGoldPanel(QWidget):
    """Container that animates its height; the painting is done by `content`"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.content = ItemGoldContent(self)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(CONTENT_H)
        self.setVisible(False)

        self.ani = QVariantAnimation(self)
        self.ani.setDuration(ANIMATION_MS)
        self.ani.setEasingCurve(QEasingCurve.OutCubic)
        self.ani.valueChanged.connect(lambda v: self.setFixedHeight(int(v)))
        self.ani.finished.connect(self.__onAnimationFinished)

        signalBus.liveGameDataChanged.connect(self.setSummary)

    @property
    def summary(self):
        return self.content.summary

    def setSummary(self, summary):
        try:
            self.content.setSummary(summary)
            if summary is not None and (self.isHidden() or self.ani.endValue() == 0):
                if self.isHidden():
                    self.setFixedHeight(0)
                    self.setVisible(True)
                self.__animateTo(CONTENT_H)
            elif summary is None and not self.isHidden():
                self.__animateTo(0)
        except Exception as e:
            logger.error(f"item gold panel update failed: {type(e).__name__}", TAG)

    def __animateTo(self, height):
        self.ani.stop()
        self.ani.setStartValue(self.height())
        self.ani.setEndValue(height)
        self.ani.start()

    def __onAnimationFinished(self):
        if self.ani.endValue() == 0 and self.content.summary is None:
            self.setVisible(False)

    def resizeEvent(self, e):
        self.content.setGeometry(0, 0, self.width(), CONTENT_H)
        super().resizeEvent(e)


class ItemGoldContent(QWidget):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.summary = None
        self.icons = {}          # championName -> QPixmap
        self._requested = set()  # championNames whose icon is loaded or loading
        self._tasks = set()      # keep icon tasks referenced until done
        self._version = 0
        self.tips = []
        self.setFixedHeight(CONTENT_H)
        cfg.streamPrivacy.valueChanged.connect(self._syncStreamPrivacy)

    def _syncStreamPrivacy(self):
        self.tips.clear()
        if tipOwnedBy(self):
            RichToolTip.hideText()
        self._version += 1
        self.update()

    # ---------------- data ----------------

    def setSummary(self, summary):
        self.summary = summary
        self._version += 1
        if summary is None:
            if tipOwnedBy(self):
                RichToolTip.hideText()
            return
        self.__loadIcons()
        self.update()

    def __loadIcons(self):
        players = self.summary['rankings']
        for name in {p.get('championName') for p in players}:
            if not name or name in self._requested:
                continue
            try:
                task = asyncio.get_running_loop().create_task(self.__loadIcon(name))
            except RuntimeError:  # no event loop (offscreen scripts)
                continue
            self._requested.add(name)
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def __loadIcon(self, name):
        try:
            from app.lol.connector import connector
            manager = getattr(connector, 'manager', None)
            championId = resolveChampionId(name, getattr(manager, 'champs', None))
            pixmap = QPixmap(await connector.getChampionIcon(championId)) \
                if championId is not None else None
            if pixmap is None or pixmap.isNull():
                self._requested.discard(name)  # retry on a later update
                return
            self.icons[name] = pixmap
            signalBus.liveChampionIconLoaded.emit(name, pixmap)
            self._version += 1
            self.update()
        except Exception as e:
            self._requested.discard(name)
            logger.warning(f"champion icon load failed: {type(e).__name__}", TAG)

    # ---------------- painting ----------------

    def paintEvent(self, e):
        if self.summary is None:
            return
        try:
            pixmap = cachedContent(self, self.__draw, (self._version,))
            with QPainter(self) as p:
                p.drawPixmap(0, 0, pixmap)
        except Exception as e:
            logger.error(f"item gold panel paint failed: {type(e).__name__}", TAG)

    def __draw(self, p, pal):
        summary = self.summary
        chartWidth = min(340, max(264, self.width() * .32))
        chartRect = QRectF(PAD + 4, 7, chartWidth, self.height() - 14)
        p.setPen(QPen(pal['hairline'], 1))
        p.setBrush(pal['sheet'])
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 8, 8)
        drawChart(p, chartRect, summary, pal, compact=True)

        divider = chartRect.right() + 14
        p.setPen(QPen(pal['hairline'], 1))
        p.drawLine(QPointF(divider, PAD), QPointF(divider, self.height() - PAD))
        x = divider + 17
        w = self.width() - x - 17
        players = summary['rankings']
        drawRankHeader(p, QRectF(x, 5, w, 24), len(players), pal, compact=True)
        rows = drawRankings(p, QRectF(x, 32, w, self.height() - 41), summary, self.icons, pal, columns=2)

        lines = [self.tr("Item value: total cost of the items each player holds "
                         "(not gold earned)."),
                 self.tr("Enemy items are what the scoreboard shows (last seen). "
                         "Unspent gold of other players is not available.")]
        if summary['localKnown']:
            teams = self.tr("Your team"), self.tr("Enemy team")
        else:
            teams = self.tr("Blue team"), self.tr("Red team")
            lines.append(self.tr("You are not on either team (spectating?): "
                                 "the difference is blue minus red."))
        for label, key in zip(teams, ('allyTotal', 'enemyTotal')):
            lines.append(f"{label}: {goldText(summary[key])}")
        if summary.get('currentGold') is not None:
            lines.append(self.tr("Your unspent gold: {0}").format(goldText(summary['currentGold'])))
        self.tips = [(chartRect.toRect(), "\n".join(lines))]
        private = cfg.get(cfg.streamPrivacy)
        for row, player in zip(rows, players):
            team = teams[0 if player['isAlly'] else 1]
            label = player['championName'] or "?"
            if not private:
                label += f" ({player['name']})"
            tip = [team, f"{label}: {goldText(player['value'])}"]
            if player['isDead']:
                tip.append(self.tr("{0} is dead (dimmed)").format(player['championName']))
            self.tips.append((row.toRect(), "\n".join(tip)))

    # ---------------- interaction ----------------

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            for rect, text in self.tips:
                if rect.contains(e.pos()) and text:
                    RichToolTip.showText(e.globalPos(), text, self, rect)
                    return True
            if tipOwnedBy(self):
                RichToolTip.hideText()
            e.ignore()
            return True
        return super().event(e)
