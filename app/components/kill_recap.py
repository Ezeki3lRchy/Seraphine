"""Postgame details for one kill, using the already loaded event timeline."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QHeaderView, QHBoxLayout, QLabel, QTabWidget, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from app.components.rift_diagram import draw_rift, world_point


def killTime(event):
    milliseconds = int(event.get('timeMs', round(event['minute'] * 60000)))
    minutes, part = divmod(milliseconds, 60000)
    seconds, milliseconds = divmod(part, 1000)
    return f"{minutes}:{seconds:02d}.{milliseconds:03d}"


def plainLabel():
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


class KillLocation(QWidget):
    def __init__(self):
        super().__init__()
        self.position = None
        self.setFixedSize(216, 216)
        self.setAccessibleName(self.tr("Summoner's Rift kill location"))

    def paintEvent(self, _event):
        if self.position is None:
            return
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            bounds = QRectF(self.rect()).adjusted(8, 8, -8, -8)
            draw_rift(painter, bounds)
            point = world_point(bounds, *self.position)
            painter.setPen(QPen(QColor('#15242d'), 2.5))
            painter.setBrush(QColor('#ffdb76'))
            painter.drawEllipse(point, 7, 7)
            painter.setPen(QPen(QColor('#15242d'), 2))
            painter.drawEllipse(point, 2, 2)
        finally:
            painter.end()


class KillDamage(QWidget):
    def __init__(self, direction, label, playerName):
        super().__init__()
        self.playerName = playerName
        self.summary = plainLabel()
        self.table = QTableWidget(0, 4)
        self.table.setAccessibleName(label)
        who = self.tr("Source") if direction == 'damageReceived' else self.tr("Target")
        self.table.setHorizontalHeaderLabels(
            [who, self.tr("Physical"), self.tr("Magic"), self.tr("True")])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in range(1, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)

        layout = QVBoxLayout(self)
        layout.addWidget(self.summary)
        layout.addWidget(self.table)

    def setBreakdown(self, breakdown):
        rows = breakdown.rows if breakdown else ()
        self.table.setRowCount(len(rows))
        self.table.setVisible(bool(rows))
        if not rows:
            self.summary.setText(self.tr("No damage details were reported for this kill."))
            self.summary.show()
            return

        notes = []
        if breakdown.teamfight:
            notes.append(self.tr("Only teamfight damage is included in this timeline."))
        if breakdown.partial:
            notes.append(self.tr("Some damage values are unavailable."))
        self.summary.setText(" ".join(notes))
        self.summary.setVisible(bool(notes))
        for index, row in enumerate(rows):
            name = self.playerName(row.participant, default='') or row.name or row.kind or self.tr("Unknown")
            self.table.setItem(index, 0, QTableWidgetItem(name))
            for column, amount in enumerate(row.amounts, 1):
                item = QTableWidgetItem("—" if amount is None else f"{amount:,}")
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(index, column, item)


class KillRecapDialog(QDialog):
    def __init__(self, kills, players, mapId, selected, parent=None):
        super().__init__(parent)
        self.kills, self.players, self.mapId = kills, players, mapId
        self.setWindowTitle(self.tr("Kill details"))
        self.setWindowModality(Qt.WindowModal)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(710, 400)

        layout = QVBoxLayout(self)
        self.chooser = QComboBox()
        self.chooser.setAccessibleName(self.tr("Choose a kill"))
        self.chooser.setMaxVisibleItems(14)
        for index, event in enumerate(kills, 1):
            self.chooser.addItem(f"{index} · {killTime(event)} · {self.killText(event)}")
        layout.addWidget(self.chooser)

        self.assists = plainLabel()
        layout.addWidget(self.assists)

        body = QHBoxLayout()
        location = QVBoxLayout()
        location.setContentsMargins(0, 0, 0, 0)
        self.map = KillLocation()
        self.coordinates = plainLabel()
        self.coordinates.setMaximumWidth(self.map.width())
        location.addWidget(self.map)
        location.addWidget(self.coordinates)
        location.addStretch(1)
        body.addLayout(location)

        self.damage = QTabWidget()
        self.damage.setAccessibleName(self.tr("Damage breakdown for the victim"))
        self.damageViews = {}
        for key, label in (('damageReceived', self.tr("Received by victim")),
                           ('damageDealt', self.tr("Dealt by victim"))):
            view = KillDamage(key, label, self.playerName)
            self.damage.addTab(view, label)
            self.damageViews[key] = view
        body.addWidget(self.damage, 1)
        layout.addLayout(body, 1)

        controls = QDialogButtonBox(QDialogButtonBox.Close)
        controls.button(QDialogButtonBox.Close).setText(self.tr("Close"))
        controls.button(QDialogButtonBox.Close).setAutoDefault(False)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)
        self.chooser.setCurrentIndex(selected)
        self.showKill(selected)
        self.chooser.currentIndexChanged.connect(self.showKill)
        self.chooser.setFocus()

    def playerName(self, participant, default=None):
        if default is None:
            default = self.tr("Unknown player")
        return self.players.get(participant) or default

    def killText(self, event):
        victim = self.playerName(event['victim'])
        killer = event['killer']
        if killer > 0:
            return self.tr("{0} killed {1}").format(self.playerName(killer), victim)
        if killer == 0:
            return self.tr("{0} was executed").format(victim)
        return self.tr("{0} was killed").format(victim)

    def showKill(self, index):
        if not 0 <= index < len(self.kills):
            return
        event = self.kills[index]
        assists = ", ".join(self.playerName(pid) for pid in event['assists'])
        self.assists.setText(self.tr("Assists: {0}").format(assists) if assists
                             else self.tr("No assists were reported."))

        position = event.get('position')
        draw = self.mapId == 11 and position is not None and all(0 <= value <= 15000 for value in position)
        self.map.position = position if draw else None
        self.map.setVisible(draw)
        if position is None:
            message = self.tr("Kill location was not reported.")
        else:
            message = self.tr("Position ({0}, {1})").format(*position)
            if draw:
                message += "\n" + self.tr("Summoner's Rift schematic")
            else:
                message += "\n" + self.tr("A map preview is unavailable for this location.")
        self.coordinates.setText(message)
        self.map.setAccessibleDescription(message)
        self.map.update()
        for key, view in self.damageViews.items():
            view.setBreakdown(event.get(key))
