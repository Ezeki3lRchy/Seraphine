"""Lightweight Rift schematic for historical timeline coordinates. No game assets."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF


def world_point(rect, x, y):
    """Timeline y increases northward. Never flip red-side games onto blue side."""
    return QPointF(rect.left() + x * rect.width() / 15000, rect.bottom() - y * rect.height() / 15000)


def draw_rift(painter, rect):
    """Static reference geometry. Overlay events and their labels in the caller."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(rect.topLeft())
    painter.scale(rect.width() / 300, rect.height() / 300)
    frame = QPainterPath()
    frame.addRoundedRect(QRectF(0, 0, 300, 300), 10, 10)
    painter.setClipPath(frame, Qt.IntersectClip)
    painter.fillPath(frame, QColor('#122631'))

    def line(points, color, width):
        painter.setPen(QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))

    def disk(x, y, radius, fill, stroke=None):
        painter.setPen(QPen(QColor(stroke), 1.2) if stroke else Qt.NoPen)
        painter.setBrush(QColor(fill))
        painter.drawEllipse(QPointF(x, y), radius, radius)

    # The three lanes, river bends and pits anchor even a small kill marker.
    river = [(8, 8), (60, 57), (88, 94), (117, 110), (150, 150),
             (183, 190), (212, 206), (240, 243), (292, 292)]
    line(river, '#193c4a', 29)
    line(river, '#214f61', 20)
    outer = [(23, 277), (22, 68), (27, 40), (41, 27), (68, 22), (277, 23)]
    for path in (outer, [(300 - x, 300 - y) for x, y in outer], [(22, 278), (278, 22)]):
        line(path, '#112430', 18)
        line(path, '#354a50', 10)
        line(path, '#576262', 1.2)
    for side, border, base in ((0, '#70befb', '#1d4363'), (1, '#ff9294', '#633844')):
        painter.save()
        if side:
            painter.translate(300, 300)
            painter.rotate(180)
        for path in (
            [(39, 84), (49, 90), (50, 115), (65, 120)],
            [(74, 110), (88, 121), (91, 136)],
            [(48, 141), (56, 152), (69, 152)],
            [(44, 166), (57, 181), (74, 183)],
            [(86, 166), (98, 157), (107, 138)],
            [(82, 200), (105, 177), (119, 181)],
            [(115, 205), (126, 197), (130, 185)],
            [(125, 241), (137, 223), (150, 233)],
            [(151, 199), (151, 181), (140, 178)],
            [(172, 227), (175, 211), (166, 197)],
            [(184, 236), (215, 236), (219, 255)],
            [(126, 260), (152, 260), (159, 249)],
        ):
            line(path, '#0f202a', 10)
            line(path, '#28504b', 7)
        # Curved openings of the upper and lower neutral-objective pits.
        pit = QRectF(82, 68, 35, 35)
        painter.setPen(QPen(QColor('#668989'), 3, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawArc(pit, -32 * 16, 247 * 16)
        disk(99.5, 85.5, 4, '#7f9ba7')
        for x, y in ((47, 132), (76, 171), (140, 191), (167, 246)):
            disk(x, y, 2.4, '#89a699')
        for x, y, color in ((76.6, 142.4, '#69aff1'), (155.2, 219.8, '#fc887c')):
            disk(x, y, 5.3, '#122631', color)
            disk(x, y, 2.1, color)
        painter.setBrush(QColor(base))
        painter.setPen(QPen(QColor(border), 1.4))
        painter.drawPolygon(QPolygonF([QPointF(0, 223), QPointF(39, 223), QPointF(77, 261),
                                      QPointF(77, 300), QPointF(0, 300)]))
        for x, y in ((22, 215), (22, 193), (22, 126), (61, 239), (84, 216),
                     (115, 185), (86, 278), (105, 278), (182, 278)):
            disk(x, y, 2.8, base, border)
        disk(26, 274, 7, base, border)
        disk(26, 274, 3, border)
        painter.restore()
    painter.restore()
