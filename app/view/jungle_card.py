"""The small Game Information trigger and the historical positions it previews."""
from collections import Counter
from html import escape
from math import floor

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy

from app.components.design_tokens import palette, textFont, tint
from app.components.jungle_map import JungleMap
from app.components.paint import drawText
from app.lol.jungle import aggregateJungle
from app.lol.jungle_routes import RouteHistory, firstDragonRecord
from .jungle_labels import allChampions, campName, eventName, gameCount, gameName, sideName, zoneName


def marker(xy, kind, label='', key=None, tip=''):
    return {'x': xy[0], 'y': xy[1], 'kind': kind, 'label': label, 'key': key, 'tip': tip}


def openingMap(widget, history, names):
    """A long history stays readable by drawing only the last three samples after 4:00."""
    end = history.minute
    start = 1 if end <= 4 else end - 2
    routes, starts, positions, pins = [], {}, [], []
    for game in history.games:
        routes.append(game.path(start, end))
        if 1 in game.positions:
            point = game.positions[1]
            # Multiple starts around one camp share one label, not one invented coordinate.
            distinct = game.camp not in starts
            label = campName(game.camp) if distinct and game.camp != 'unknown' else ''
            starts.setdefault(game.camp, []).append(marker(point.xy, 'start', label,
                                                          tip=gameName(game, names) + ' · ' + campName(game.camp)))
        for minute in range(max(2, start), end):
            if minute in game.positions:
                positions.append(marker(game.positions[minute].xy, 'point'))
        if end in game.positions:
            text = f"{gameName(game, names)} · {end}:00 · {eventName(game.positions[end])}"
            pins.append(marker(game.positions[end].xy, 'pin', str(game.number), game.number, text))
    widget.setRoutes(routes, positions + [s for group in starts.values() for s in group] + pins)


def _percent(fraction):
    return f"{floor(100 * fraction + .5)}%"


class JungleSection(QAbstractButton):
    """A single, keyboard-accessible hit target. The full report is built only on demand."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(96)
        self.map = JungleMap(self, compact=True)
        self.map.setGeometry(8, 27, 61, 61)
        self.dialog = None
        self.history = None
        self.samples = None
        self.guess = None       # app/lol/ally_roles.JungleGuess while the role is not confirmed
        self._later = None      # setSamples arguments that wait for the open report to close
        self.setFocusPolicy(Qt.StrongFocus)
        self.clicked.connect(self.showRoutes)
        self.setStatus(self.tr("Loading routes…"))

    def title(self):
        if self.guess is None or self.guess.certain:
            return self.tr("Jungle routes")
        return self.tr("Likely jungler") if self.guess.likely else self.tr("Possible jungler")

    def setGuess(self, guess):
        before = self.title()
        self.guess = guess
        if self.title() == before:
            return
        self.lines[0] = self.title()
        self._describe()

    def _describe(self):
        if self.history:
            self.setAccessibleName(' · '.join([sideName(self.history.blue), *self.lines]))
            self.setToolTip(self._details())
        else:
            self.setAccessibleName(' · '.join(self.lines))
        self.update()

    def dismiss(self):
        self._later = None
        if self.dialog is not None:
            self.dialog.close()
            self.dialog = None

    def clear(self):
        self.dismiss()
        self.samples = self.history = self.guess = None
        self.map.setRoutes([], [])
        self.hide()

    def loading(self):
        self.setStatus(self.tr("Loading routes…"))
        self.show()

    def setStatus(self, text):
        self.dismiss()
        self.history = self.samples = None
        self.setEnabled(False)
        self.unsetCursor()
        self.setFixedHeight(48)
        self.map.hide()
        self.lines = [self.title(), text]
        self.setToolTip(text)
        self._describe()

    def setSamples(self, samples, championId, names, player, blue=None):
        if not samples:
            self.setStatus(self.tr("No timeline of a recent jungle game"))
            return
        if self.samples is samples and self.championId == championId and self.preferredSide == blue:
            return
        if self.dialog is not None and self.championId == championId and self.samples is not samples:
            # More games arrived. The report being read keeps its games until it closes.
            self._later = samples, championId, names, player, blue
            return

        # A late side hint may update the preview, but never reset an open report's filters.
        if self.samples is not samples or self.championId != championId:
            self.dismiss()
        self.samples = samples
        self.championId = championId
        self.preferredSide = blue
        self.player = player
        self.names = {row['championId']: names.get(row['championId']) or str(row['championId'])
                      for row in samples}
        if championId in names:
            self.names[championId] = names[championId]
        self.history = h = RouteHistory(samples, championId, blue)
        openingMap(self.map, h, self.names)
        self.map.show()
        self.setFixedHeight(96)
        self.setEnabled(True)
        self.setCursor(Qt.PointingHandCursor)
        if h.camp is None:
            first = self.tr("Mixed starts")
        else:
            first = f"{campName(h.camp)}  {len(h.games)}/{len(h.pool)}"
        visits = Counter(g.zone(h.minute) for g in h.games)
        present = sum(visits.values()) - visits['missing']
        if present:
            visits.pop('missing', None)
            leaders = [k for k, n in visits.items() if n == max(visits.values())]
            destination = (f"{zoneName(leaders[0])}  {visits[leaders[0]]}/{present}"
                           if len(leaders) == 1 else self.tr("Mixed areas"))
        else:
            destination = zoneName('missing')
        name = self.names.get(h.champion)
        self.compactScope, scope = (f"{name} · {count}" if name else allChampions(h, self.names, count)
                                    for count in (len(h.pool), gameCount(len(h.pool))))
        self.lines = [self.title(), scope,
                      f"1:00  {first}", f"3:00  {destination}"]
        self._describe()

    def _details(self):
        """Keep the weighted Akari overview available without mixing it into position counts."""
        h = self.history
        stats = aggregateJungle([self.samples[g.number - 1]['sample'] for g in h.pool])
        parts = [f"{sideName(h.blue)} · {self.lines[1]}", self.lines[2], self.lines[3]]
        if h.missing in self.names:
            parts.insert(1, self.tr("No routes of a past %1 jungle game were found. These are from other champions.")
                         .replace("%1", self.names[h.missing]))
        if stats['totalZoneWeightSum']:
            shares = [f"{zoneName(k)} {_percent(stats['avg' + k.capitalize() + 'ZonePercentage'])}"
                      for k in ('top', 'mid', 'bot')]
            parts.append(self.tr("Activity · first 14 min") + "  " + " · ".join(shares))
            parts.append(self.tr("Each position counts once and each takedown counts five times."))
        early = stats['earlyGank']
        level3 = self.tr("Level 3")
        parts.append(self.tr("Possible early fights") +
                     f"  {level3} {early['level3GankCount']}/{len(h.pool)} · "
                     f"3:00–4:00 {early['level4GankCount']}/{len(h.pool)}")
        won, total = firstDragonRecord(h.pool)
        parts.append(self.tr("First dragon") + (f"  {won}/{total} · {_percent(won/total)}" if total else "  —"))
        parts.append(self.tr("Open historical routes"))
        if self.guess is not None and not self.guess.certain:
            # one literal: the translation tool reads it whole
            parts.append(self.tr("Ranked champion select hides who plays which role. This is a guess from recent games, mastery and the picked champion. It is checked when the game loads."))  # noqa: E501
        return '<qt>' + '<br>'.join(escape(part) for part in parts) + '</qt>'

    def showRoutes(self):
        if not self.history:
            return
        if self.dialog is None:
            from .jungle_dialog import JungleDialog
            # The compact preview keeps its original scope while the report is filtered.
            model = RouteHistory(self.samples, self.championId, self.preferredSide)
            self.dialog = JungleDialog(model, self.names, self.player, self)
            self.dialog.finished.connect(self._closed)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def _closed(self):
        self.dialog = None
        if self._later is not None:
            self.setSamples(*self._later)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.isAutoRepeat():
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = palette()
        dark = pal['sheet'].lightness() < 128
        accent = QColor('#81E2CD' if dark else '#006D64')
        hover = self.isEnabled() and (self.underMouse() or self.hasFocus())
        p.setPen(Qt.NoPen)
        p.setBrush(pal['sheet'])
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        p.setBrush(tint(accent, 44 if self.isDown() else 30 if hover else 16))
        p.setPen(QPen(accent if self.hasFocus() else tint(accent, 144 if hover else 70), 1.5 if hover else 1))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        for index, text in enumerate(self.lines):
            font = textFont(13 if not index else 12, index == 0)
            left = 78 if index and self.history else 9
            right = 87 if self.history and not index else 8
            rect = QRectF(left, 4 + index * 21, max(1, self.width() - left - right), 20)
            if self.history and index and QFontMetrics(font).horizontalAdvance(text) > rect.width():
                # Keep the count or fraction even on a narrow five-player layout.
                font = textFont(11)
                if index == 1 and QFontMetrics(font).horizontalAdvance(text) > rect.width():
                    text = self.compactScope
                printed = QFontMetrics(font).elidedText(text, Qt.ElideMiddle, int(rect.width()))
            else:
                printed = QFontMetrics(font).elidedText(text, Qt.ElideRight, int(rect.width()))
            drawText(p, rect, printed, font, accent if not index else pal['ink'])
        if self.history:
            side = sideName(self.history.blue)
            color = QColor(('#8FBFFF' if dark else '#2166A2') if self.history.blue
                           else ('#FFAEA1' if dark else '#AA3C47'))
            drawText(p, QRectF(self.width()-93, 4, 71, 20), side, textFont(11, True), color,
                     Qt.AlignRight | Qt.AlignVCenter)
            drawText(p, QRectF(self.width()-19, 2, 13, 22), '›', textFont(18, True), accent, Qt.AlignCenter)
        p.end()
