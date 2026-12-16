"""Shared drawing for the match panel and the floating item value chart."""
import math

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QLinearGradient, QPen, QPolygonF

from app.common.config import cfg
from app.components.design_tokens import numberFont, resultColor, textFont, tint
from app.components.paint import drawText
from app.lol.live_client import GoldHistory

RIGHT = Qt.AlignRight | Qt.AlignVCenter


def goldText(value, compact=False):
    value = int(round(value or 0))
    if compact and abs(value) >= 1000:
        return f"{value / 1000:.1f}k"
    return f"{value:,}"


def diffText(diff, compact=False):
    diff = int(round(diff or 0))
    sign = "+" if diff > 0 else "−" if diff < 0 else ""
    return sign + goldText(abs(diff), compact)


def textWidth(font, text):
    fm = QFontMetrics(font)
    return max(fm.horizontalAdvance(text), fm.boundingRect(text).width())


def fitNumber(full, compact, font, width):
    """Prefer an exact amount. Never truncate a number to an ellipsis."""
    return full if textWidth(font, full) <= width else compact


def teamColors(pal):
    # Respect custom team colours. Lift them on the dark overlay for the thin wicks.
    win, lose = resultColor('win'), resultColor('lose')
    if pal['sheet'].lightness() < 128:
        win = QColor('#62B5FF') if win.rgb() == cfg.winCardColor.defaultValue.rgb() else win.lighter(130)
        lose = QColor('#FF7786') if lose.rgb() == cfg.loseCardColor.defaultValue.rgb() else lose.lighter(135)
    return win, lose


def _triangle(p, x, y, direction, color):
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawPolygon(QPolygonF([QPointF(x, y - direction * 4), QPointF(x - 4.5, y + direction * 3),
                             QPointF(x + 4.5, y + direction * 3)]))


def _header(p, w, summary, pal, colors, compact):
    ink, muted = pal['ink'], pal['muted']
    cy, ly = (10, 31) if compact else (13, 38)
    for i, (y, height) in enumerate(((0, 7), (-5, 9), (-8, 6))):
        x = 3 + i * 6
        p.setPen(QPen(colors[i % 2], 1.2))
        p.drawLine(QPointF(x, cy + y - 3), QPointF(x, cy + y + height + 3))
        p.setPen(Qt.NoPen)
        p.setBrush(colors[i % 2])
        p.drawRoundedRect(QRectF(x - 1.85, cy + y, 3.7, height), .65, .65)

    title = QCoreApplication.translate("GoldChart", "Team gold difference")
    minutes, seconds = divmod(int(summary['gameTime']), 60)
    clock = f"{minutes}:{seconds:02d}"
    clockFont = numberFont(13 if compact else 16, 500)
    clockX = w - textWidth(clockFont, clock) - 14
    titleFont = textFont(14 if compact else 17, True)
    if textWidth(titleFont, title) > clockX - 40:
        titleFont = textFont(12 if compact else 15, True)
    drawText(p, QRectF(27, cy - 12, clockX - 36, 24), title, titleFont, ink)
    drawText(p, QRectF(0, cy - 11, w, 22), clock, clockFont, ink, RIGHT)
    p.setPen(QPen(muted, 1.15))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(clockX, cy), 6, 6)
    p.drawLine(QPointF(clockX, cy - 3.5), QPointF(clockX, cy))
    p.drawLine(QPointF(clockX, cy), QPointF(clockX + 2.8, cy + 1.7))

    if summary['localKnown']:
        labels = (QCoreApplication.translate("GoldChart", "Allies ahead"),
                  QCoreApplication.translate("GoldChart", "Enemies ahead"))
    else:
        labels = (QCoreApplication.translate("GoldChart", "Blue ahead"),
                  QCoreApplication.translate("GoldChart", "Red ahead"))
    interval = QCoreApplication.translate("GoldChart", "30s candles")
    font = textFont(11 if compact else 12, True)
    durationFont = textFont(11 if compact else 12)
    space = w - textWidth(durationFont, interval) - 32
    if sum(textWidth(font, label) for label in labels) + 16 > space:
        font = textFont(10 if compact else 11)
    gap = min(22, (space - sum(textWidth(font, label) for label in labels)) / 2)
    x = 0
    for i, label in enumerate(labels):
        _triangle(p, x + 5, ly, 1 if not i else -1, colors[i])
        width = textWidth(font, label)
        drawText(p, QRectF(x + 15, ly - 9, width + 2, 18), label, font, colors[i])
        x += width + 15 + gap
    drawText(p, QRectF(0, ly - 9, w, 18), interval, durationFont, muted, RIGHT)


def _scale(peak):
    """Symmetric bounds keep the zero line fixed even as the lead changes hands."""
    step = 100 if peak <= 1000 else 500 if peak <= 5000 else 1000 if peak <= 10000 else 2500
    return max(500, math.ceil(peak / step) * step)


def _timeTicks(first, last, width):
    # Display the newest bucket at the right. Only label actual game time.
    span = max(last - first, 150)
    minimum = span / max(1, int(width / 44))
    steps = (30, 60, 90, 120, 180, 240, 300, 450, 600, 900, 1200, 1800, 3600)
    step = next((t for t in steps if t >= minimum), math.ceil(minimum / 3600) * 3600)
    for t in range(max(0, last - span + step - 1) // step * step, last, step):
        if (last - t) * width / span >= 39:
            yield t
    yield last


def _drawCandle(p, x, ys, width, color, hollow, bg):
    start, high, low, close = ys
    p.setPen(QPen(color, min(1, width)))
    p.drawLine(QPointF(x, high), QPointF(x, low))
    if abs(start - close) < 1.3:
        p.drawLine(QPointF(x - width / 2, close), QPointF(x + width / 2, close))
        return
    p.setBrush(bg if hollow and width > 1.8 else color)
    p.drawRect(QRectF(x - width / 2, min(start, close), width, abs(start - close)))


def drawChart(p, rect, summary, pal, compact=False):
    """Draw both views from the same immutable poller snapshot."""
    w, h = rect.width(), rect.height()
    colors = teamColors(pal)
    p.save()
    p.translate(rect.topLeft())
    _header(p, w, summary, pal, colors, compact)
    bars = summary.get('candles') or ()
    now = int(summary['gameTime'])
    diff = summary['diff']
    peak = max((max(abs(c.high), abs(c.low)) for c in bars), default=abs(diff))
    limit = _scale(peak)
    top, bottom = (50 if compact else 63), h - 25
    mid = (top + bottom) / 2
    font = numberFont(11 if compact else 12, 500)
    flagFont = numberFont(11 if compact else 12, 600)
    flag = fitNumber(diffText(diff), diffText(diff, True), flagFont, 56)
    flagWidth = max(41, textWidth(flagFont, flag) + 9)
    axisLabel = f"{limit / 1000:g}k" if limit >= 1000 else str(limit)
    left = max(30, textWidth(font, "−" + axisLabel) + 7)
    right = w - flagWidth - 6
    first = bars[0].start if bars else now
    last = bars[-1].start if bars else now
    span = max(last - first, 150)
    dx = (right - left) / span

    def at(t):
        return right - dx * (last - t)

    def level(value):
        return mid - value * (mid - top) / limit

    grid = QPen(pal['hairline'], .8)
    for value in (limit, limit / 2, 0, -limit / 2, -limit):
        y = level(value)
        p.setPen(grid if value else QPen(tint(pal['muted'], 180), 1, Qt.DashLine))
        p.drawLine(QPointF(left, y), QPointF(w, y))
        if abs(value) != limit / 2:
            label = ("+" if value > 0 else "−") + axisLabel if value else "0"
            drawText(p, QRectF(0, y - 8, left - 6, 16), label, font, pal['muted'], RIGHT)
    for t in _timeTicks(first, last, right - left):
        x = at(t)
        p.setPen(QPen(pal['hairline'], .7, Qt.DotLine))
        p.drawLine(QPointF(x, top), QPointF(x, bottom))
        drawText(p, QRectF(x - 23, h - 17, 46, 16), f"{t // 60}:{t % 60:02d}",
                 font, pal['muted'], Qt.AlignCenter)

    # Clip at zero so a single candle crossing sides shows the lead changing hands.
    width = min(5, max(.65, dx * GoldHistory.INTERVAL * .68))
    for side, color in enumerate(colors):
        p.save()
        p.setClipRect(QRectF(left - 4, mid if side else top - 3, right - left + 8, mid - top + 3))
        gradient = QLinearGradient(0, mid, 0, bottom if side else top)
        gradient.setColorAt(0, tint(color, 5))
        gradient.setColorAt(1, tint(color, 54))
        p.setPen(Qt.NoPen)
        p.setBrush(gradient)
        for prev, cur in zip(bars, bars[1:]):
            if cur.start - prev.start == GoldHistory.INTERVAL:
                x0, x1 = at(prev.start), at(cur.start)
                p.drawPolygon(QPolygonF([QPointF(x0, mid), QPointF(x0, level(prev.close)),
                                         QPointF(x1, level(cur.close)), QPointF(x1, mid)]))
        for c in bars:
            if (c.high < 0 and not side) or (c.low > 0 and side):
                continue
            ys = level(c.open), level(c.high), level(c.low), level(c.close)
            stroke = pal['muted'] if c.high == c.low == 0 else color
            _drawCandle(p, at(c.start), ys, width, stroke, abs(c.close) < abs(c.open), pal['sheet'])
        p.restore()

    y = level(diff)
    accent = colors[0] if diff > 0 else colors[1] if diff < 0 else pal['muted']
    p.setPen(Qt.NoPen)
    p.setBrush(accent)
    p.drawPolygon(QPolygonF([QPointF(right + 1, y), QPointF(right + 8, y - 5),
                             QPointF(right + 8, y + 5)]))
    badge = QRectF(w - flagWidth, y - 8.5, flagWidth, 17)
    p.drawRoundedRect(badge, 4, 4)
    drawText(p, badge, flag, flagFont, QColor('#0B1723' if accent.lightness() > 145 else '#FFFFFF'),
             Qt.AlignCenter)
    p.restore()
