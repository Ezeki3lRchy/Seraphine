"""Resolve one selected League installation and ask the OS to open its launcher."""

import json
import os
from pathlib import Path
import subprocess

from app.common import platform


def _riot_records():
    """Riot's list of what is installed ({} when there is none: local launchers work without)."""
    program_data = os.getenv("PROGRAMDATA")
    if not program_data or not Path(program_data).is_absolute():
        return {}
    source = Path(program_data) / "Riot Games" / "RiotClientInstalls.json"
    try:
        data = json.loads(source.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def find_riot_client():
    """The path of the installed RiotClientServices.exe, or None."""
    records = _riot_records()
    for key in ("rc_default", "rc_live"):
        path = Path(records[key]) if isinstance(records.get(key), str) else None
        if (path and path.is_absolute() and path.name.lower() == "riotclientservices.exe"
                and path.is_file()):
            return path
    return None


def _riot_installs():
    """Riot may be on a different drive from League. Ignore unrelated products."""
    clients = _riot_records().get("associated_client")
    if not isinstance(clients, dict):
        return
    for directory, executable in clients.items():
        if not isinstance(executable, str):
            continue
        game, launcher = Path(directory), Path(executable)
        if (game.is_absolute() and launcher.is_absolute()
                and launcher.name.lower() == "riotclientservices.exe"):
            yield game, launcher


def riot_arguments(patchline="live"):
    return f"--launch-product=league_of_legends --launch-patchline={patchline}"


def start_riot_client(exe):
    """Start the Riot Client and have it open League once an account is signed in."""
    os.startfile(str(exe), "open", arguments=riot_arguments(), cwd=str(exe.parent))


def find_riot_league():
    """Find an installed live League folder when there is no configured client."""
    for game, launcher in _riot_installs():
        # Discovery is optional. An inaccessible old install must not break startup.
        if ("pbe" not in game.name.lower() and os.path.isfile(game / "LeagueClient.exe")
                and os.path.isfile(launcher)):
            return game.as_posix()
    return ""


def _windows_client(folder):
    if not folder or not Path(folder).is_absolute():
        return None
    game = Path(os.path.normpath(folder))
    if not game.is_dir():
        return None

    # CN installs may be saved as the game root, TCLS or the LCU's own folder.
    if game.name.lower() in ("leagueclient", "game"):
        tcls = game.parent / "TCLS" / "Client.exe"
        if tcls.is_file():
            return tcls, "tencent", ""
    if game.name.lower() == "game" and (game.parent / "LeagueClient.exe").is_file():
        game = game.parent
    for client in (game / "Client.exe", game / "TCLS" / "Client.exe"):
        if client.is_file():
            return client, "tencent", ""

    league = game / "LeagueClient.exe"
    riot = "RiotClientServices.exe"
    candidates = [game / riot, game / "Riot Client" / riot]
    if league.is_file():
        candidates.extend(exe for path, exe in _riot_installs() if path == game)
        candidates.append(game.parent / "Riot Client" / riot)
    for client in candidates:
        if client.is_file():
            patchline = "pbe" if "pbe" in game.name.lower() else "live"
            return client, "riot", riot_arguments(patchline)

    if league.is_file():
        return league, "league", ""
    return None


def launch_client(folder):
    """Return the launcher type on dispatch or None for a missing installation.

    OS errors propagate to the caller. Only the process listener can confirm a
    connection. Run off the Qt thread, including the filesystem checks.
    """
    if platform.IS_WINDOWS:
        target = _windows_client(folder)
        if not target:
            return None
        exe, kind, arguments = target
        # ShellExecute keeps paths out of the command interpreter, handles UAC
        # and runs relative resource lookups in the launcher's own directory.
        os.startfile(str(exe), "open", arguments=arguments, cwd=str(exe.parent))
        return kind

    bundle = platform.mac_lol_app_path(folder)
    if bundle:
        subprocess.run(["open", bundle], check=True, timeout=15)
        return "mac"
    return None
