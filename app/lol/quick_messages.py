"""Prepare one player-approved line from the existing game summary or saved text."""
from dataclasses import dataclass
import math
import unicodedata


MAX_LINES = 12
MAX_BYTES = 240
PLAYING = ('GameStart', 'InProgress', 'Reconnect')
SIDES = ('ally', 'enemy')
ROLES = ('TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'UTILITY')
PRESETS = ('objective', 'regroup', 'score', 'items', 'player', 'custom')


def chat_text(text):
    """Use a single printable message, with no leading slash command."""
    if not isinstance(text, str):
        return ''
    text = ''.join(' ' if ch.isspace() else ch for ch in text
                   if ch.isspace() or unicodedata.category(ch)[0] != 'C')
    return ' '.join(text.split())


def custom_lines(text):
    if not isinstance(text, str):
        raise ValueError("Expected text")
    lines = tuple(line for raw in text.splitlines() if (line := chat_text(raw)))
    if (len(lines) > MAX_LINES
            or any(line.startswith('/') or len(line.encode('utf-8')) > MAX_BYTES for line in lines)):
        raise ValueError("Invalid chat lines")
    return lines


def _counts(row):
    return tuple(value if type(value := row.get(k)) is int and value >= 0 else 0
                 for k in ('kills', 'deaths', 'assists'))


def _items(value):
    return value if type(value) is int and value >= 0 else 0


@dataclass(frozen=True)
class Player:
    champion: str
    role: str
    kda: tuple[int, int, int]
    item_value: int


@dataclass(frozen=True)
class Game:
    time: str
    allies: tuple[Player, ...]
    enemies: tuple[Player, ...]
    ally_value: int
    enemy_value: int

    @classmethod
    def from_summary(cls, summary):
        """Drop all player identifiers before storing the summary for chat."""
        if not isinstance(summary, dict) or not summary.get('localKnown'):
            return None

        def players(key):
            return tuple(Player(chat_text(row.get('championName'))[:64], row.get('position', ''),
                                _counts(row), _items(row.get('value')))
                         for row in summary.get(key, ()) if isinstance(row, dict))

        allies, enemies = players('allyPlayers'), players('enemyPlayers')
        if not allies or not enemies:
            return None
        elapsed = summary.get('gameTime')
        if type(elapsed) not in (float, int) or elapsed < 0 or not math.isfinite(elapsed):
            return None
        minutes, seconds = divmod(int(elapsed), 60)
        return cls(f'{minutes}:{seconds:02}', allies, enemies,
                   _items(summary.get('allyTotal')), _items(summary.get('enemyTotal')))

    def player(self, side, role):
        if side not in SIDES or role not in ROLES:
            return None
        players = self.allies if side == 'ally' else self.enemies
        matches = tuple(player for player in players if player.role == role and player.champion)
        return matches[0] if len(matches) == 1 else None

    def team_kills(self):
        return sum(row.kda[0] for row in self.allies), sum(row.kda[0] for row in self.enemies)


class MessageCycle:
    """One explicit copy per line, pausing at the end until an explicit reset."""
    def __init__(self):
        self.index = 0

    def reset(self):
        self.index = 0

    def position(self, lines):
        return self.index if len(lines) > 1 else 0

    def copy(self, lines, write):
        index = self.position(lines)
        if index >= len(lines):
            return None
        write(lines[index])
        if len(lines) > 1:
            self.index += 1
        return index + 1, len(lines)
