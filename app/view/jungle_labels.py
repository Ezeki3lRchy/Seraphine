"""Shared display names for jungle history. Look up translations at display time."""
from PySide6.QtCore import QCoreApplication

from app.lol.jungle_routes import landmark


def clock(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes}:{seconds:02d}"


def gameName(game, championNames):
    name = championNames.get(game.champion) or str(game.champion)
    return f"#{game.number} · {name}" + (f" · {game.date}" if game.date else "")


def zoneName(area):
    return {
        "top": QCoreApplication.translate("JungleRoutes", "Top side"),
        "mid": QCoreApplication.translate("JungleRoutes", "Middle"),
        "bot": QCoreApplication.translate("JungleRoutes", "Bot side"),
        "base": QCoreApplication.translate("JungleRoutes", "Base"),
    }.get(area, QCoreApplication.translate("JungleRoutes", "No position"))


def campName(camp):
    if camp is None:
        return QCoreApplication.translate("JungleRoutes", "All starts")
    if camp == 'unknown':
        return QCoreApplication.translate("JungleRoutes", "Unknown start")
    name = {
        "red": QCoreApplication.translate("JungleSection", "Red buff"),
        "blue": QCoreApplication.translate("JungleSection", "Blue buff"),
        "wolves": QCoreApplication.translate("JungleSection", "Wolves"),
        "raptors": QCoreApplication.translate("JungleSection", "Raptors"),
    }[camp.removeprefix('invade:')]
    if camp.startswith('invade:'):
        return QCoreApplication.translate("JungleRoutes", "Enemy %1").replace("%1", name)
    return name


def objectiveName(kind):
    return {
        'dragon': QCoreApplication.translate("JungleRoutes", "Dragon"),
        'grub': QCoreApplication.translate("JungleRoutes", "Grubs"),
        'herald': QCoreApplication.translate("JungleRoutes", "Herald"),
        'baron': QCoreApplication.translate("JungleRoutes", "Baron"),
    }[kind]


def _location(event):
    point = landmark(event)
    if not point:
        return zoneName(event.area)
    return {
        'dragon': QCoreApplication.translate("JungleRoutes", "Dragon pit"),
        'upper': QCoreApplication.translate("JungleRoutes", "Baron pit"),
        'topRiver': QCoreApplication.translate("JungleRoutes", "Top river"),
        'botRiver': QCoreApplication.translate("JungleRoutes", "Bot river"),
        'topLane': QCoreApplication.translate("JungleRoutes", "Top lane"),
        'botLane': QCoreApplication.translate("JungleRoutes", "Bot lane"),
        'midLane': QCoreApplication.translate("JungleRoutes", "Mid lane"),
    }[point]


def eventName(event):
    if event.kind == 'position':
        return _location(event)
    if event.kind in ('kill', 'assist'):
        action = (QCoreApplication.translate("JungleRoutes", "Kill") if event.kind == 'kill'
                  else QCoreApplication.translate("JungleRoutes", "Assist"))
        return f"{action} · {_location(event)}"
    return objectiveName(event.kind)


def allChampions(history, championNames, count):
    """The games on every champion. It names the champion played now when none of them is on it."""
    missing = championNames.get(history.missing)
    if missing:
        return (QCoreApplication.translate("JungleRoutes", "No %1 · others: %2")
                .replace("%1", missing).replace("%2", str(count)))
    return QCoreApplication.translate("JungleSection", "All champions") + f" · {count}"


def sideName(blue):
    return (QCoreApplication.translate("JungleRoutes", "Blue side") if blue
            else QCoreApplication.translate("JungleRoutes", "Red side"))


def gameCount(n):
    if n == 1:
        return QCoreApplication.translate("JungleRoutes", "1 game")
    return QCoreApplication.translate("JungleRoutes", "%1 games").replace("%1", str(n))
