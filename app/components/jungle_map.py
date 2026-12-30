"""An original schematic of the Rift with selectable historical position and event markers."""

import math
from dataclasses import dataclass

from PySide6.QtCore import Qt, QEvent, QPointF, QRectF, QSize, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF, QRadialGradient)
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QToolTip, QWidget


_WORLD = 15000
_ARTWORK = 400
_INK = QColor('#09292c')
_MINT = QColor('#7ef4cc')
_PAPER = QColor('#f0fff9')
_AMBER = QColor('#ffcb75')
_BLUE = QColor('#78beff')
_RED = QColor('#ff8c7e')
_LAVENDER = QColor('#d0abff')
_PINK = QColor('#ffa6cb')
_BACKGROUND = QColor('#102e33')
_WOODS = QColor('#164038')
_BANK = QColor('#0d2e30')
_WALL = QColor('#386159')
_RIVER = QColor('#215761')
_LANE = QColor('#586c5a')
_FOG = QColor('#a5c9bb')
_EVENT_COLORS = {'kill': _MINT, 'dragon': _AMBER, 'grub': _LAVENDER, 'herald': _BLUE, 'baron': _PINK}
_MARKER_COLORS = {'start': _AMBER, 'pin': _MINT, 'point': _PAPER, **_EVENT_COLORS}

_TERRAIN = (
    ((44, 111), (66, 100), (87, 117), (76, 133), (79, 146), (61, 149), (57, 140), (40, 144)),
    ((41, 151), (54, 154), (46, 175), (54, 194), (74, 185), (83, 203), (78, 223), (60, 235), (44, 227)),
    ((88, 141), (105, 131), (112, 139), (109, 158), (122, 173), (116, 181), (106, 175), (87, 180), (83, 164)),
    ((124, 150), (142, 147), (155, 158), (151, 170), (160, 183), (146, 193), (128, 181), (135, 171)),
    ((87, 202), (111, 204), (124, 217), (113, 224), (99, 216), (85, 223)),
    ((79, 247), (95, 242), (113, 250), (94, 270), (79, 263)),
    ((42, 245), (60, 242), (72, 257), (64, 280), (43, 286)),
    ((115, 313), (136, 297), (161, 315), (147, 335), (124, 337)),
    ((131, 281), (157, 254), (168, 261), (159, 281), (171, 294), (157, 300)),
    ((169, 238), (181, 222), (206, 232), (199, 243), (186, 240), (177, 249)),
    ((174, 272), (191, 266), (203, 246), (215, 244), (222, 269), (214, 278), (199, 271), (183, 285)),
    ((177, 295), (190, 301), (212, 311), (213, 325), (189, 334), (172, 323)),
    ((220, 284), (239, 278), (245, 290), (238, 301), (260, 315), (253, 330), (240, 326), (233, 311), (224, 310)),
    ((257, 307), (276, 298), (292, 305), (308, 335), (263, 344), (272, 324)),
)
_TOWERS = ((26, 320), (29, 258), (28, 177), (64, 336), (108, 292), (158, 242), (80, 372), (137, 370), (224, 372))
_BLUE_CAMPS = ((102, 190), (101, 229), (207, 293), (186, 254), (226, 329), (62, 174))
_RED_CAMPS = ((293, 213), (294, 175), (188, 110), (209, 149), (170, 70), (336, 226))


def _pen(color, width):
    return QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


def _polygon(points):
    return QPolygonF([QPointF(x, y) for x, y in points])


def _path(painter, path, color, width):
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(_pen(color, width))
    painter.drawPath(path)


def _diamond(painter, center, radius):
    x, y = center.x(), center.y()
    painter.drawPolygon(_polygon(((x, y - radius), (x + radius, y), (x, y + radius), (x - radius, y))))


def _woods(painter):
    painter.setBrush(_BANK)
    painter.setPen(_pen(_WALL, 1.2))
    for points in _TERRAIN:
        painter.drawPolygon(_polygon(points))
    painter.setPen(_pen(_WALL, 3.6))
    for points in _TERRAIN:
        painter.drawPolyline(_polygon(points[:3]))


def _base(painter, color):
    painter.setPen(Qt.PenStyle.NoPen)
    glaze = QColor(color)
    glaze.setAlphaF(.16)
    painter.setBrush(glaze)
    painter.drawPolygon(_polygon(((0, 292), (39, 292), (108, 361), (108, 400), (0, 400))))

    painter.setPen(_pen(color, 2))
    painter.setBrush(_BACKGROUND)
    fountain = QPointF(36, 364)
    painter.drawEllipse(fountain, 17, 17)
    painter.setBrush(color)
    _diamond(painter, fountain, 10)
    for x, y in _TOWERS:
        painter.setBrush(_BACKGROUND)
        _diamond(painter, QPointF(x, y), 5)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(x, y), 1.1, 1.1)


def _camps(painter, camps):
    for i, (x, y) in enumerate(camps):
        if i in (0, 2):
            color = _BLUE if i == 0 else _RED
            painter.setBrush(_BACKGROUND)
            painter.setPen(_pen(color, 1.8))
            painter.drawPolygon(_polygon(((x, y - 7), (x + 7, y - 3), (x + 6, y + 5),
                                          (x, y + 8), (x - 6, y + 5), (x - 7, y - 3))))
            painter.setBrush(color)
            _diamond(painter, QPointF(x, y), 2)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_FOG)
            painter.drawEllipse(QPointF(x, y), 3.3, 3.3)
            painter.drawEllipse(QPointF(x - 5, y + 4), 1.6, 1.6)
            painter.drawEllipse(QPointF(x + 5, y + 4), 1.6, 1.6)


def _paintTerrain(painter, compact):
    """Paint the low-detail schematic behind route data, in 400 by 400 artwork coordinates."""
    glow = QRadialGradient(200, 200, 255)
    glow.setColorAt(0, _WOODS)
    glow.setColorAt(1, _BACKGROUND)
    painter.fillRect(QRectF(0, 0, _ARTWORK, _ARTWORK), glow)
    if not compact:
        # A shallow texture gives the obstacles a visible boundary without competing with routes.
        painter.setPen(_pen(QColor(56, 97, 89, 75), 1.25))
        for y in range(0, _ARTWORK, 18):
            for x in range(3, _ARTWORK, 17):
                painter.drawPolyline(_polygon(((x, y + 9), (x + 3, y + 5), (x + 6, y + 9))))
                painter.drawPolyline(_polygon(((x + 9, y + 16), (x + 11, y + 13), (x + 14, y + 16))))

    river = QPainterPath(QPointF(4, 7))
    river.cubicTo(56, 55, 104, 123, 162, 163)
    river.lineTo(239, 237)
    river.cubicTo(290, 267, 328, 345, 396, 393)
    _path(painter, river, _BANK, 35)
    _path(painter, river, _RIVER, 28)

    painter.save()
    _woods(painter)
    painter.translate(_ARTWORK, _ARTWORK)
    painter.rotate(180)
    _woods(painter)
    painter.restore()

    lanes = QPainterPath(QPointF(33, 366))
    lanes.quadTo(25, 312, 27, 241)
    lanes.lineTo(27, 92)
    lanes.quadTo(27, 28, 85, 28)
    lanes.lineTo(271, 28)
    lanes.quadTo(323, 25, 368, 35)
    lanes.moveTo(33, 366)
    lanes.lineTo(366, 34)
    lanes.moveTo(34, 366)
    lanes.quadTo(77, 375, 129, 372)
    lanes.lineTo(314, 372)
    lanes.quadTo(373, 372, 373, 313)
    lanes.lineTo(373, 153)
    lanes.quadTo(376, 84, 366, 35)
    _path(painter, lanes, _BANK, 22)
    _path(painter, lanes, _LANE, 13)

    painter.save()
    _base(painter, _BLUE)
    painter.translate(_ARTWORK, _ARTWORK)
    painter.rotate(180)
    _base(painter, _RED)
    painter.restore()
    painter.setBrush(_BACKGROUND)
    painter.setPen(_pen(_WALL, 4))
    painter.drawEllipse(QPointF(132, 120), 19, 19)
    painter.drawEllipse(QPointF(262, 282), 19, 19)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_LAVENDER)
    for x, y in ((132, 114), (126, 124), (138, 124)):
        painter.drawEllipse(QPointF(x, y), 3.3, 3.3)
    painter.setBrush(_AMBER)
    painter.drawPolygon(_polygon(((262, 289), (253, 275), (261, 279), (266, 272), (271, 277))))
    _camps(painter, _BLUE_CAMPS)
    _camps(painter, _RED_CAMPS)


def _point(coords):
    """Normalize finite, in-bounds game coordinates and preserve absent positions as gaps."""
    try:
        x, y = coords
        if math.isfinite(x) and math.isfinite(y) and 0 <= x <= _WORLD and 0 <= y <= _WORLD:
            return QPointF(x / _WORLD, 1 - y / _WORLD)
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _drawMarker(painter, center, kind, label='', *, selected=False, focused=False, compact=False):
    color = _MARKER_COLORS[kind]
    if compact:
        radius = 3.7 if kind in ('pin', 'start') else 2.25
        painter.setPen(_pen(_INK, 1.1))
        painter.setBrush(color)
        if kind == 'start':
            _diamond(painter, center, radius)
        else:
            painter.drawEllipse(center, radius, radius)
        return

    if kind == 'point':
        painter.setBrush(_PAPER)
        painter.setPen(_pen(_INK, 1.35))
        painter.drawEllipse(center, 3.8, 3.8)
        return

    painter.setPen(_pen(_INK, 1.6))
    if kind == 'pin':
        fill = _MINT if selected or not focused else _PAPER
        painter.setBrush(fill)
        painter.drawEllipse(center, 11.8, 11.8)
        font = QFont(painter.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        painter.setPen(_INK)
        painter.drawText(QRectF(center.x() - 12, center.y() - 12, 24, 24),
                         Qt.AlignmentFlag.AlignCenter, label)
    elif kind == 'start':
        painter.setBrush(_INK)
        painter.drawEllipse(center, 10, 10)
        painter.setBrush(color)
        _diamond(painter, center, 7.5)
        painter.setBrush(_INK)
        painter.drawEllipse(center, 2, 2)
    else:
        painter.setPen(_pen(color, 1.35))
        painter.setBrush(_INK)
        painter.drawEllipse(center, 9, 9)
        painter.setBrush(color)
        x, y = center.x(), center.y()
        if kind == 'kill':
            painter.setPen(_pen(color, 2.15))
            painter.drawLine(QPointF(x - 3.2, y - 3.2), QPointF(x + 3.2, y + 3.2))
            painter.drawLine(QPointF(x - 3.2, y + 3.2), QPointF(x + 3.2, y - 3.2))
        elif kind == 'dragon':
            _diamond(painter, center, 4.7)
        elif kind == 'herald':
            painter.drawPolygon(_polygon(((x, y - 4.4), (x + 4.4, y + 3.7), (x - 4.4, y + 3.7))))
        elif kind == 'baron':
            painter.drawRect(QRectF(x - 3.6, y - 3.6, 7.2, 7.2))
        else:
            painter.drawEllipse(center, 3.6, 3.6)

    if selected:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(_pen(color, 1.8))
        painter.drawEllipse(center, 15.3, 15.3)
    if focused and not selected:
        focusPen = _pen(_PAPER, 1.5)
        focusPen.setDashPattern([2, 2])
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(focusPen)
        painter.drawEllipse(center, 15.3, 15.3)


@dataclass(frozen=True)
class _Marker:
    point: QPointF
    kind: str
    label: str
    key: int | None
    tip: str


class _MarkerButton(QAbstractButton):
    def __init__(self, key, parent):
        super().__init__(parent)
        self._key = key
        self._kind = 'pin'
        self._selected = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: parent.selected.emit(self._key))

    def setMarker(self, marker, selected):
        self._kind = marker.kind
        self._selected = selected
        self.setText(marker.label)
        self.setAccessibleName(marker.tip or marker.label)
        self.setToolTip(marker.tip)
        self.update()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.isAutoRepeat():
            event.accept()
            self.click()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        _drawMarker(painter, QRectF(self.rect()).center(), self._kind, self.text(),
                    selected=self._selected or self.isDown(), focused=self.hasFocus())


class JungleMap(QWidget):
    """Square route map for an expanded card, or decorative miniature for its trigger.

    Routes are ordered world-coordinate pairs with None for a gap. Marker keys are
    unique within each view. A keyed marker emits selected when clicked or activated
    with the keyboard. Markers without keys are drawn at their sampled position.
    """

    selected = Signal(int)

    def __init__(self, parent=None, *, compact=False):
        super().__init__(parent)
        self._compact = compact
        self._routes = ()
        self._markers = ()
        self._buttons = {}
        self._leaders = ()
        self._terrain = QPixmap()
        self._terrainSize = ()
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        if compact:
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def sizeHint(self):
        return QSize(70, 70) if self._compact else QSize(372, 372)

    def minimumSizeHint(self):
        return QSize(44, 44) if self._compact else QSize(192, 192)

    def heightForWidth(self, width):
        return width

    def setRoutes(self, routes, markers, *, active=None):
        self._routes = tuple(tuple(_point(coords) for coords in route) for route in routes)
        self._markers = tuple(
            _Marker(point, row['kind'], row.get('label') or '', row.get('key'), row.get('tip') or '')
            for row in markers
            if row.get('kind') in _MARKER_COLORS and (point := _point((row.get('x'), row.get('y')))) is not None
        )
        keyed = {} if self._compact else {m.key: m for m in self._markers if m.key is not None}
        for key in self._buttons.keys() - keyed.keys():
            button = self._buttons.pop(key)
            button.hide()
            button.deleteLater()
        previous = None
        for key, marker in keyed.items():
            button = self._buttons.get(key)
            if button is None:
                button = self._buttons[key] = _MarkerButton(key, self)
                button.show()
            button.setMarker(marker, key == active)
            if previous is not None:
                QWidget.setTabOrder(previous, button)
            previous = button
        self._placeButtons()
        self.update()

    def resizeEvent(self, event):
        self._placeButtons()
        super().resizeEvent(event)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip and not self._compact:
            # Keyed markers get native tooltips from their buttons. Check the small
            # noninteractive marks here as well, since their labels can be crowded out.
            square = self._square()
            hover = QPointF(event.pos())
            for marker in reversed(self._markers):
                pos = self._screen(marker.point, square)
                if marker.key is None and marker.tip and (hover - pos).manhattanLength() <= 13:
                    QToolTip.showText(event.globalPos(), marker.tip, self)
                    return True
        return super().event(event)

    def _square(self):
        size = min(self.width(), self.height())
        return QRectF((self.width() - size) / 2, (self.height() - size) / 2, size, size)

    @staticmethod
    def _screen(point, square):
        return square.topLeft() + point * square.width()

    @staticmethod
    def _buttonRect(origin, square, occupied, extent):
        radius = extent / 2
        safe = square.adjusted(radius + 2, radius + 2, -radius - 2, -radius - 2)

        def candidate(x, y):
            return QRectF(max(safe.left(), min(x, safe.right())) - radius,
                          max(safe.top(), min(y, safe.bottom())) - radius, extent, extent).toRect()

        def free(rect):
            return not any(QRectF(rect).adjusted(-1, -1, 1, 1).intersects(taken) for taken in occupied)

        first = candidate(origin.x(), origin.y())
        if free(first):
            return first
        for distance in range(16, 101, 8):
            for index in range(16):
                angle = index * math.tau / 16
                rect = candidate(origin.x() + distance * math.cos(angle),
                                 origin.y() + distance * math.sin(angle))
                if free(rect):
                    return rect
        # Dense histories can put every point at the same position. Fill remaining empty
        # cells before allowing overlap, so displaced markers stay keyboard and mouse reachable.
        for y in range(math.ceil(safe.top()), int(safe.bottom()) + 1, extent + 3):
            for x in range(math.ceil(safe.left()), int(safe.right()) + 1, extent + 3):
                rect = candidate(x, y)
                if free(rect):
                    return rect
        return first

    def _placeButtons(self):
        if not self._buttons:
            self._leaders = ()
            return
        square = self._square()
        if square.width() < 44:
            return
        occupied = []
        for marker in self._markers:
            if marker.key is None and marker.kind != 'point':
                pos = self._screen(marker.point, square)
                occupied.append(QRectF(pos.x() - 11, pos.y() - 11, 22, 22))
        leaders = []
        extent = 34
        for marker in self._markers:
            if marker.key not in self._buttons:
                continue
            pos = self._screen(marker.point, square)
            rect = self._buttonRect(pos, square, occupied, extent)
            self._buttons[marker.key].setGeometry(rect)
            occupied.append(QRectF(rect))
            center = QRectF(rect).center()
            if (center - pos).manhattanLength() > 3:
                leaders.append((pos, center))
        self._leaders = tuple(leaders)

    def _drawRoutes(self, painter, square):
        width = .95 if self._compact else 1.85
        route = _pen(QColor(126, 244, 204, 218), width)
        route.setDashPattern([1.65, 2.6])
        shadow = _pen(QColor(9, 41, 44, 180), width + 1.7)
        arrow = _pen(_MINT, 1.55)
        for segment in self._routes:
            for first, second in zip(segment, segment[1:]):
                if first is None or second is None:
                    continue
                a, b = self._screen(first, square), self._screen(second, square)
                dx, dy = b.x() - a.x(), b.y() - a.y()
                length = math.hypot(dx, dy)
                if length < 3:
                    continue
                painter.setPen(shadow)
                painter.drawLine(a, b)
                painter.setPen(route)
                painter.drawLine(a, b)
                if self._compact or length < 36:
                    continue
                angle = math.degrees(math.atan2(dy, dx))
                painter.save()
                painter.translate(a + (b - a) * .55)
                painter.rotate(angle)
                painter.setPen(arrow)
                painter.drawPolyline(_polygon(((-4, -3), (0, 0), (-4, 3))))
                painter.restore()

    def _drawLabels(self, painter, square):
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        occupied = [QRectF(widget.geometry()) for widget in self._buttons.values()]
        for marker in self._markers:
            if marker.kind != 'point' and marker.key is None:
                p = self._screen(marker.point, square)
                occupied.append(QRectF(p.x() - 11, p.y() - 11, 22, 22))
        for marker in self._markers:
            if marker.kind != 'start' or not marker.label:
                continue
            p = self._screen(marker.point, square)
            label = metrics.elidedText(marker.label, Qt.TextElideMode.ElideRight, square.width() * .46)
            w, h = math.ceil(metrics.horizontalAdvance(label)) + 10, 20
            placements = ((p.x() + 15, p.y() - h / 2), (p.x() - w - 15, p.y() - h / 2),
                          (p.x() - w / 2, p.y() + 15), (p.x() - w / 2, p.y() - h - 15))
            for x, y in placements:
                rect = QRectF(x, y, w, h)
                if not square.adjusted(4, 4, -4, -4).contains(rect):
                    continue
                if any(rect.adjusted(-2, -2, 2, 2).intersects(other) for other in occupied):
                    continue
                occupied.append(rect)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_INK)
                painter.drawRoundedRect(rect, 4, 4)
                painter.setPen(_AMBER)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
                break

    def _mapBackground(self, size):
        dpr = self.devicePixelRatioF()
        pixels = round(size * dpr)
        if (pixels, dpr) == self._terrainSize:
            return self._terrain
        self._terrain = QPixmap(pixels, pixels)
        self._terrain.setDevicePixelRatio(dpr)
        self._terrain.fill(_BACKGROUND)
        painter = QPainter(self._terrain)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(pixels / dpr / _ARTWORK, pixels / dpr / _ARTWORK)
        _paintTerrain(painter, self._compact)
        painter.end()
        self._terrainSize = pixels, dpr
        return self._terrain

    def paintEvent(self, event):
        square = self._square()
        if square.width() <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        clip = QPainterPath()
        radius = 6 if self._compact else 10
        clip.addRoundedRect(square, radius, radius)
        painter.setClipPath(clip)
        painter.drawPixmap(square.topLeft(), self._mapBackground(square.width()))
        self._drawRoutes(painter, square)
        for origin, button in self._leaders:
            painter.setPen(_pen(QColor(240, 255, 249, 175), 1.05))
            painter.drawLine(origin, button)
            painter.setPen(_pen(_INK, 1))
            painter.setBrush(_MINT)
            painter.drawEllipse(origin, 3, 3)
        for marker in self._markers:
            if self._compact or marker.key is None:
                _drawMarker(painter, self._screen(marker.point, square), marker.kind, marker.label,
                            compact=self._compact)
        if not self._compact:
            self._drawLabels(painter, square)
