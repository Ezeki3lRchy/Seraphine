"""Player score and tag text, shared by the match list, scoreboard and player cards."""
from decimal import Decimal, ROUND_HALF_UP

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from .match_widgets import MULTI_KILL_TAGS


_PARTS = {
    'kda': "KDA",
    'win': QT_TRANSLATE_NOOP("PlayerRating", "Win rate"),
    'damage': QT_TRANSLATE_NOOP("PlayerRating", "Damage"),
    'taken': QT_TRANSLATE_NOOP("PlayerRating", "Taken"),
    'heal': QT_TRANSLATE_NOOP("PlayerRating", "Healing"),
    'cs': QT_TRANSLATE_NOOP("PlayerRating", "CS"),
    'gold': QT_TRANSLATE_NOOP("PlayerRating", "Gold"),
    'kp': QT_TRANSLATE_NOOP("PlayerRating", "Participation"),
    'vision': QT_TRANSLATE_NOOP("PlayerRating", "Vision"),
}

# The first rows remain visible when space is limited.
_RECENT = {
    'csPerMinute': (QT_TRANSLATE_NOOP("PlayerRating", "CS/m %1"),
                    QT_TRANSLATE_NOOP("PlayerRating", "CS per minute")),
    'damageShare': (QT_TRANSLATE_NOOP("PlayerRating", "Dmg %1"),
                    QT_TRANSLATE_NOOP("PlayerRating", "Share of team damage to champions")),
    'takenShare': (QT_TRANSLATE_NOOP("PlayerRating", "Taken %1"),
                   QT_TRANSLATE_NOOP("PlayerRating", "Share of team damage taken")),
    'missingPings': (QT_TRANSLATE_NOOP("PlayerRating", "? %1"),
                     QT_TRANSLATE_NOOP("PlayerRating", "Enemy missing pings per match")),
    'visionScore': (QT_TRANSLATE_NOOP("PlayerRating", "Vision %1"),
                    QT_TRANSLATE_NOOP("PlayerRating", "Vision score per match")),
    'extraordinary': (QT_TRANSLATE_NOOP("PlayerRating", "Exceptional"),
                      QT_TRANSLATE_NOOP("PlayerRating", "Score of 8 or more over at least 8 matches")),
    'outstanding': (QT_TRANSLATE_NOOP("PlayerRating", "Outstanding"),
                    QT_TRANSLATE_NOOP("PlayerRating", "Score of 6.5 or more over at least 5 matches")),
    'highWinRate': (QT_TRANSLATE_NOOP("PlayerRating", "High WR"),
                    QT_TRANSLATE_NOOP("PlayerRating", "Won at least 85% of 16 or more matches")),
    'flashPosition': (QT_TRANSLATE_NOOP("PlayerRating", "Flash D/F"),
                      QT_TRANSLATE_NOOP("PlayerRating", "Flash on D in %1 matches and on F in %2")),
    'soloKills': (QT_TRANSLATE_NOOP("PlayerRating", "Solo %1"),
                  QT_TRANSLATE_NOOP("PlayerRating", "Solo kills per match")),
    'goldShare': (QT_TRANSLATE_NOOP("PlayerRating", "Gold %1"),
                  QT_TRANSLATE_NOOP("PlayerRating", "Share of team gold")),
    'damageGoldEfficiency': (QT_TRANSLATE_NOOP("PlayerRating", "Dmg/gold %1"),
                             QT_TRANSLATE_NOOP("PlayerRating", "Champion damage divided by gold earned")),
    'killDamageHigh': (QT_TRANSLATE_NOOP("PlayerRating", "More kills"),
                       QT_TRANSLATE_NOOP("PlayerRating", "Kill share divided by damage share exceeds 135%")),
    'killDamageLow': (QT_TRANSLATE_NOOP("PlayerRating", "More damage"),
                      QT_TRANSLATE_NOOP("PlayerRating", "Kill share divided by damage share is below 65%")),
    'hardGank': (QT_TRANSLATE_NOOP("PlayerRating", "Hard to gank"),
                 QT_TRANSLATE_NOOP("PlayerRating", "Deaths involving the enemy jungler by 15:00 per match")),
    'easyGank': (QT_TRANSLATE_NOOP("PlayerRating", "Easy to gank"),
                 QT_TRANSLATE_NOOP("PlayerRating", "Deaths involving the enemy jungler by 15:00 per match")),
    'veryEasyGank': (QT_TRANSLATE_NOOP("PlayerRating", "Very easy to gank"),
                     QT_TRANSLATE_NOOP("PlayerRating", "Deaths involving the enemy jungler by 15:00 per match")),
}

_MATCH = {
    **_PARTS,
    'kills': QT_TRANSLATE_NOOP("PlayerRating", "Kills"),
    'tower': QT_TRANSLATE_NOOP("PlayerRating", "Turret damage"),
    'shield': QT_TRANSLATE_NOOP("PlayerRating", "Ally shields"),
    'damageGoldEfficiency': QT_TRANSLATE_NOOP("PlayerRating", "Dmg/gold"),
    'cc': QT_TRANSLATE_NOOP("PlayerRating", "Crowd control"),
    'solo': QT_TRANSLATE_NOOP("PlayerRating", "Solo kills"),
    'csAdvantage': QT_TRANSLATE_NOOP("PlayerRating", "CS lead"),
    'knockUp': QT_TRANSLATE_NOOP("PlayerRating", "Displacement kills"),
    'dive': QT_TRANSLATE_NOOP("PlayerRating", "Tower dives"),
    'under': QT_TRANSLATE_NOOP("PlayerRating", "Under own turret"),
}
_MULTI = {'double': 2, 'triple': 3, 'quadra': 4, 'penta': 5}
_PERCENT = {'damageShare', 'takenShare', 'goldShare', 'damageGoldEfficiency',
            'highWinRate', 'killDamageHigh', 'killDamageLow', 'kp'}


def _tr(text):
    return QCoreApplication.translate("PlayerRating", text)


def _points(value):
    """Match toFixed(2), including halfway values such as 6.125."""
    return str(Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def scoreLabel(sample):
    if not sample or sample.get('total') is None:
        return ""
    return QCoreApplication.translate("PlayerRating", "Score %1").replace('%1', _points(sample['total']))


def _breakdown(sample, title):
    parts = sample['parts']
    items = [f"{_tr(label)} {_points(parts[key])}" for key, label in _PARTS.items() if key in parts]
    return "\n".join([title] + ["  ·  ".join(items[i:i + 3]) for i in range(0, len(items), 3)])


def _games(count):
    return QCoreApplication.translate("PlayerRating", "Matches: %1").replace('%1', str(count))


def scoreTip(sample):
    title = scoreLabel(sample)
    if not title:
        return ""
    return _breakdown(sample, f"{title}   ·   {_games(sample['count'])}")


def recentTags(sample):
    """Return (short label, evidence) pairs. An unavailable stat has no tag."""
    tags = {tag['kind']: tag for tag in sample.get('tags', [])} if sample else {}
    result = []
    for kind, (short, detail) in _RECENT.items():
        if kind not in tags:
            continue
        tag = tags[kind]
        value = tag['value']
        if kind in _PERCENT:
            text = f"{value:.0%}"
        elif kind == 'csPerMinute':
            text = f"{value:.1f}"
        else:
            text = f"{value:.1f}".removesuffix('.0')
        label = _tr(short).replace('%1', text)
        if kind == 'flashPosition':
            tip = _tr(detail).replace('%1', str(tag['flashOnD'])).replace('%2', str(tag['flashOnF']))
        else:
            tip = f"{_tr(detail)}  ·  {text}"
        result.append((label, tip + "\n" + _games(tag['count'])))
    return result


def _matchTagContent(tag):
    kind, value = tag['kind'], tag['value']
    if kind in _MULTI:
        name = QCoreApplication.translate("GameTags", MULTI_KILL_TAGS[_MULTI[kind]])
    else:
        name = _tr(_MATCH[kind])
    if not tag['scope']:
        return (f"{name} ×{value:.0f}" if value > 1 else name), "", ""

    text = f"{value:.1%}" if kind in _PERCENT else f"{value:,.0f}"
    if kind == 'cc':
        text = QCoreApplication.translate("PlayerRating", "%1 s").replace('%1', text)
    share = ""
    if tag.get('share') is not None:
        share = QCoreApplication.translate("PlayerRating", "%1 of team total").replace(
            '%1', f"{tag['share']:.1%}")
    return name, text, share


def _matchScope(scope):
    return (QCoreApplication.translate("PlayerRating", "Match high") if scope == 'game'
            else QCoreApplication.translate("PlayerRating", "Team high"))


def matchTags(sample):
    """A star means the whole match. Other leader tags refer to this player's team."""
    result = []
    for tag in sample.get('tags', []) if sample else ():
        name, text, share = _matchTagContent(tag)
        scope = tag['scope']
        if not scope:
            result.append((name, name))
            continue

        label = '★ ' + name if scope == 'game' else name
        tip = f"{_matchScope(scope)}  ·  {name}  {text}"
        if share:
            tip += '  ·  ' + share
        result.append((label, tip))
    return result


def matchRatingTip(sample):
    if not sample:
        return ""
    lines = []
    if sample.get('total') is not None:
        title = QCoreApplication.translate("PlayerRating", "Performance this match %1")
        lines.append(_breakdown(sample, title.replace('%1', _points(sample['total']))))
    groups = {'': [], 'game': [], 'team': []}
    for tag in sample.get('tags', []):
        name, text, share = _matchTagContent(tag)
        entry = f"{name} {text}" if text else name
        if share:
            entry += f" ({share})"
        # A translated label and its value form one unit even in CJK text.
        groups[tag['scope']].append('\u2060'.join(entry.replace(' ', '\u00a0')))
    for scope, entries in groups.items():
        if entries:
            heading = [_matchScope(scope)] if scope else []
            lines.append("  ·  ".join(heading + entries))
    return "\n".join(lines)
