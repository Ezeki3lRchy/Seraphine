"""A small, static network of completed matches. Layout changes only with the graph."""
from html import escape
from itertools import combinations
import math

from PySide6.QtCore import QEvent, QLineF, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from app.components.design_tokens import numberFont, textFont


_BACKGROUND = QColor('#0b1117')
_HIGHLIGHT = QColor('#65e3e5')


def _distance(x, y, a, b):
    """Distance from a point to a finite line segment."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / length)) if length else 0
    return math.hypot(x - (a[0] + t * dx), y - (a[1] + t * dy))


def _layout(names, weights):
    """Place frequent partners close together without a continuously moving simulation."""
    n = len(names)
    if n < 2:
        return dict.fromkeys(names, (.5, .5))
    order = sorted(names, key=lambda key: (-sum(w for pair, w in weights.items() if key in pair),
                                          names[key].casefold(), key))
    if n == 2:
        return dict(zip(order, ((.25, .55), (.75, .45))))

    # A few central positions for highly connected players and the rest on an ellipse.
    inner = 0 if n < 4 else 1 if n < 6 else 2 if n < 10 else 3
    slots = ([], [(.47, .48)], [(.34, .55), (.65, .40)],
             [(.29, .42), (.55, .64), (.69, .32)])[inner]
    for i in range(n - inner):
        angle = 2 * math.pi * i / (n - inner) + .095
        slots.append((.5 + .49 * math.cos(angle), .5 + .49 * math.sin(angle)))

    # Penalize links that pass through a third marker, even on a dense graph.
    costs = {}
    for i, j in combinations(range(n), 2):
        a, b = slots[i], slots[j]
        near = min(_distance(*p, a, b) for k, p in enumerate(slots) if k not in (i, j))
        length = math.hypot(1.45 * (a[0] - b[0]), a[1] - b[1])
        costs[i, j] = costs[j, i] = length + 16 * max(0, .12 - near)
    indices = {key: i for i, key in enumerate(order)}
    links = [(a, b, math.sqrt(w)) for (a, b), w in weights.items()]

    def score():
        return sum(costs[indices[a], indices[b]] * w for a, b, w in links)

    best = score()
    for _ in range(4):
        changed = False
        for a, b in combinations(order, 2):
            indices[a], indices[b] = indices[b], indices[a]
            candidate = score()
            if candidate < best - 1e-6:
                best, changed = candidate, True
            else:
                indices[a], indices[b] = indices[b], indices[a]
        if not changed:
            break
    return {key: slots[i] for key, i in indices.items()}


class TeammateMap(QWidget):
    playerSelected = Signal(str)
    pairSelected = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(220, 175)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.names = {}
        self.weights = {}
        self._slots = {}
        self.points = {}
        self.labels = {}
        self.numbers = {}
        self._lines = {}
        self._hover = self._pressed = None
        self._focus = ''
        self._pair = ()
        self._saved = set()

    def sizeHint(self):
        return QSize(620, 365)

    def setGraph(self, names, saved, weights, player, mate):
        if self.names.keys() != names.keys():
            self._slots = _layout(names, weights)
        self.names, self._saved, self.weights = names, saved, weights
        self._pair = (player, mate)
        self._focus = player
        self._hover = self._pressed = None
        self.setAccessibleName(', '.join(names.values()))
        self._arrange()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self):
        self.labels, self.numbers = {}, {}
        left = min(78, self.width() * .16)
        top = min(44, self.height() * .16)
        self.points = {k: QPointF(left + x * (self.width() - 2 * left),
                                  top + y * (self.height() - 2 * top))
                       for k, (x, y) in self._slots.items()}
        self._lines = {pair: QLineF(self.points[pair[0]], self.points[pair[1]]) for pair in self.weights}
        bounds = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        used = [QRectF(p.x() - 19, p.y() - 19, 38, 38) for p in self.points.values()]

        def free(rect):
            return bounds.contains(rect) and not any(box.intersects(rect) for box in used)

        # A short name can fit on a side where the full name would cross a marker.
        for key in dict.fromkeys((*self._pair, *self.points)):
            if key not in self.points:
                continue
            p = self.points[key]
            direction = -1 if p.x() < bounds.center().x() else 1
            vertical = -1 if p.y() < bounds.center().y() else 1
            metrics = QFontMetricsF(textFont(14, True))
            name = ('★ ' if key in self._saved else '') + self.names[key]
            directions = [(direction, 0), (0, vertical), (0, -vertical), (-direction, 0),
                          (direction, vertical), (-direction, vertical),
                          (direction, -vertical), (-direction, -vertical)]
            choices = []
            for maxWidth in (140, 86, 55):
                label = metrics.elidedText(name, Qt.ElideMiddle, maxWidth)
                width, height = math.ceil(metrics.horizontalAdvance(label)) + 6, math.ceil(metrics.height()) + 2
                for dx, dy in directions:
                    box = QRectF(0, 0, width, height)
                    box.moveCenter(p + QPointF(dx * (width / 2 + 21), dy * (height / 2 + 21)))
                    if not free(box):
                        continue
                    hits = sum(self._crosses(line, box) for line in self._lines.values())
                    choices.append((hits, box, label))
                    if not hits:
                        break
                if choices and choices[-1][0] == 0:
                    break
            if choices:
                _, box, text = min(choices, key=lambda choice: choice[0])
                used.append(box)
                self.labels[key] = box, text

        metrics = QFontMetricsF(numberFont(14))
        for pair in sorted(self.weights, key=lambda k: (set(k) != set(self._pair),
                                                       self._focus not in k, -self.weights[k], k)):
            width = max(20, math.ceil(metrics.horizontalAdvance(str(self.weights[pair]))) + 8)
            box = QRectF(0, 0, width, 20)
            line = self._lines[pair]
            for fraction in (.5, .4, .6, .3, .7):
                box.moveCenter(line.pointAt(fraction))
                if free(box):
                    self.numbers[pair] = box
                    used.append(box)
                    break

    @staticmethod
    def _crosses(line, box):
        a, b, c, d = box.topLeft(), box.topRight(), box.bottomRight(), box.bottomLeft()
        return any(line.intersects(QLineF(p, q))[0] == QLineF.BoundedIntersection
                   for p, q in ((a, b), (b, c), (c, d), (d, a)))

    def _hit(self, point):
        for key, p in self.points.items():
            if QLineF(point, p).length() <= 16 or (key in self.labels and self.labels[key][0].contains(point)):
                return key
        for pair, rect in self.numbers.items():
            if rect.contains(point):
                return pair
        closest, nearest = None, 7
        for pair, line in self._lines.items():
            d = _distance(point.x(), point.y(), line.p1().toTuple(), line.p2().toTuple())
            if d < nearest:
                closest, nearest = pair, d
        return closest

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            hit = self._hit(event.pos())
            if hit:
                text = (self.names[hit] if isinstance(hit, str) else
                        f"{self.names[hit[0]]} · {self.names[hit[1]]}  ({self.weights[hit]})")
                QToolTip.showText(event.globalPos(), '<qt>' + escape(text) + '</qt>', self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def mouseMoveEvent(self, event):
        hit = self._hit(event.position())
        if hit != self._hover:
            self._hover = hit
            self.setCursor(Qt.PointingHandCursor if hit else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, event):
        self._hover = None
        self.unsetCursor()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._pressed = self._hit(event.position())
            if self._pressed:
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, None
        if event.button() == Qt.LeftButton and pressed and pressed == self._hit(event.position()):
            if isinstance(pressed, str):
                self.playerSelected.emit(pressed)
            else:
                self.pairSelected.emit(*pressed)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        step = {Qt.Key_Right: 1, Qt.Key_Down: 1, Qt.Key_Left: -1, Qt.Key_Up: -1}.get(event.key())
        if step and self.points:
            keys = sorted(self.points, key=lambda k: (self.points[k].x(), self.points[k].y()))
            self._focus = keys[(keys.index(self._focus) + step) % len(keys)]
            self.update()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self._focus:
            self.playerSelected.emit(self._focus)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), _BACKGROUND)
            if not self.points:
                return
            painter.setPen(QColor('#21303a'))
            for y in range(10, self.height(), 22):
                painter.drawPoints([QPointF(x, y) for x in range(10, self.width(), 22)])
            painter.setRenderHint(QPainter.Antialiasing)
            player, mate = self._pair
            active = tuple(sorted(self._pair))
            peak = max(self.weights.values(), default=1)
            for pair in sorted(self.weights, key=lambda k: (k == active, player in k, self.weights[k])):
                highlight = pair == active or self._hover == pair
                ratio = self.weights[pair] / peak
                ink = QColor('#4aabb6' if player in pair else '#718d9c')
                ink.setAlphaF(.55 + .36 * ratio)
                painter.setPen(QPen(_HIGHLIGHT if highlight else ink, .9 + 2.45 * ratio))
                painter.drawLine(self._lines[pair])
            for pair, box in self.numbers.items():
                highlight = pair == active or self._hover == pair
                painter.fillRect(box, _BACKGROUND)
                painter.setPen(_HIGHLIGHT if highlight else QColor('#a3c2ce' if player in pair else '#a8bac6'))
                painter.setFont(numberFont(14 if highlight else 13))
                painter.drawText(box, Qt.AlignCenter, str(self.weights[pair]))
            for key, point in self.points.items():
                focus = key == player
                lit = key in self._pair or self._hover == key or (self.hasFocus() and key == self._focus)
                neighbor = tuple(sorted((player, key))) in self.weights
                color = _HIGHLIGHT if lit else QColor('#83c6cd' if neighbor else '#a5b9c6')
                radius = 8 if focus else (7 if key in self._saved else 5)
                painter.setPen(Qt.NoPen)
                painter.setBrush(_BACKGROUND)
                pad = 15 if focus else radius + (5 if lit else 3)
                painter.drawEllipse(point, pad, pad)
                if lit:
                    painter.setPen(QPen(_HIGHLIGHT if focus else QColor('#4f9eaa'), 1.2))
                    painter.drawEllipse(point, pad, pad)
                    if focus:
                        for delta in (QPointF(1, 0), QPointF(-1, 0), QPointF(0, 1), QPointF(0, -1)):
                            painter.drawLine(point + delta * 16, point + delta * 20)
                painter.setPen(Qt.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(point, radius, radius)
                if key in self.labels:
                    box, text = self.labels[key]
                    painter.fillRect(box, _BACKGROUND)
                    painter.setPen(_HIGHLIGHT if lit else QColor('#d6e3eb'))
                    painter.setFont(textFont(14, focus))
                    painter.drawText(box, Qt.AlignCenter, text)
