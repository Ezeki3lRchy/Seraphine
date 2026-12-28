"""Run from the repository root with python -m tests.benchmark. No client or network."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication
from app.lol import live_client, opgg, season_stats, tools
from app.lol.ledger_data import LedgerDatabase
from app.view.automation_interface import AutomationInterface
from app.view.client_tools_interface import ClientToolsInterface
from app.view.overlays_interface import OverlaysInterface
from app.view.career_interface import CareerInterface, CareerGameRow
from app.view.game_info_interface import GameInfoInterface
from app.view.opgg_build_interface import BuildInterface
from app.view.opgg_tier_interface import TierInterface
from app.view.search_interface import SearchInterface
from app.view.saved_players_interface import SavedPlayersInterface
from app.view.setting_interface import SettingInterface
from app.view.start_interface import StartInterface
from tests.test_detail_loading import match


def fixture(name):
    return json.loads((Path(__file__).parent / "fixtures" / name).read_text(encoding="utf8"))


class LocalAPI:
    """Synthetic latency, no retries. Count calls separately from wall time."""
    def __init__(self, delay):
        self.delay = delay
        self.manager = self
        self.calls = 0

    def getNameMapByQueueId(self, queue):
        return dict(name="Solo", map="Rift")

    def getChampionNameById(self, key):
        return str(key)

    def getMapIconByMapId(self, *args):
        return ""

    def getPerkStyles(self):
        return None

    async def request(self, *args):
        self.calls += 1
        await asyncio.sleep(self.delay)

    async def icon(self, key):
        await self.request()
        return "app/resource/images/champion-0.png"

    getItemIcon = getChampionIcon = getRuneIcon = getSummonerSpellIcon = icon
    getGameSummaryViaSgpQuietly = getGameDetailByGameIdQuietly = request
    getRankedStatsByPuuid = getRankedStatsByPuuidViaSGP = getRankedStatsByPuuidQuietly = request
    getChampionMasteryQuietly = request

    async def getSummonerById(self, key):
        await self.request()
        return dict(puuid=str(key), id=key, gameName="Player", level=1, expPoints=0, expToNextLevel=1,
                    summonerLevel=1, xpSinceLastLevel=0, xpUntilNextLevel=1, privacy="PUBLIC")

    getSummonerByPuuidViaSGP = getSummonerByPuuid = getSummonerById

    async def getSummonerGamesByPuuid(self, *args):
        await self.request()
        return {"games": []}

    getSummonerGamesByPuuidViaSGP = getSummonerGamesByPuuid

    async def getGameTimelineQuietly(self, key):
        await self.request()
        return {"frames": [{"events": [dict(type="ITEM_PURCHASED", itemId=1001+i,
                                           participantId=i % 10 + 1, timestamp=i*1000) for i in range(40)]}]}


async def run(args):
    api = LocalAPI(args.delay_ms / 1000)
    live = fixture("liveclient_allgamedata.json")
    build = fixture("opgg_build_ranked_adc.json")
    tier = {"data": [dict(id=i, positions=[dict(name="TOP", stats=dict(tier_data=dict(rank=i)),
                         counters=[dict(champion_id=(i+j) % 100) for j in range(3)])]) for i in range(100)]}
    game = dict(match(), gameType="MATCHED_GAME")
    game["participants"][0]["timeline"] = dict(lane="TOP", role="SOLO")
    players = [dict(summonerId=i, puuid=str(i), championId=i) for i in range(1, 6)]

    async def measure(name, fn, count=None):
        samples = []
        for _ in range(count or args.runs):
            api.calls = 0
            start = perf_counter()
            result = fn()
            if asyncio.iscoroutine(result):
                result = await result
            samples.append(1000 * (perf_counter() - start))
            for widget in result if isinstance(result, list) else [result]:
                if hasattr(widget, "deleteLater"):
                    widget.deleteLater()
            QApplication.processEvents()
        print(f"{name:24} {median(samples):9.2f} {max(samples):9.2f} {api.calls:6}", flush=True)

    print("scenario                 median_ms    max_ms  calls")
    await measure("selftest subprocess", lambda: subprocess.run(
        [sys.executable, "main.py", "--selftest"], check=True, stdout=subprocess.DEVNULL))
    for view in (StartInterface, CareerInterface, SearchInterface, GameInfoInterface,
                 AutomationInterface, OverlaysInterface, ClientToolsInterface, SettingInterface):
        await measure(view.__name__, view)

    async def team(fetch):
        return await asyncio.gather(*(fetch(p, None, 1) for p in players))

    with patch.object(tools, "connector", api), patch.object(opgg, "connector", api), \
            patch.object(tools, "lcuDetailPlayers", return_value=[]):
        await measure("LCU team metadata", lambda: team(tools.parseSummonerGameInfo))
        await measure("SGP team metadata", lambda: team(tools.getSummonerGamesInfoViaSGP))
        await measure("match overview", lambda: tools.parseGameDetailData("a", game, overview=True))
        await measure("match detail eager", lambda: tools.parseGameDetailData("a", game))
        await measure("build and graphs", lambda: tools.loadGameBuildData(1))
        await measure("ranked tier list", lambda: opgg.OpggDataParser.parseRankedTierList(tier))
        await measure("ranked build", lambda: opgg.OpggDataParser.parseOtherChampionBuild(build, "ADC"))
        api.delay = 0
        games = [dict(game, gameId=i) for i in range(20)]
        await measure("history parse 20", lambda: tools.parseGamesDataConcurrently(games))
        rows = await tools.parseGamesDataConcurrently(games)
        await measure("career rows 20", lambda: [CareerGameRow(g) for g in rows])
        await measure("season stats 1000", lambda: season_stats.aggregate(rows * 50))
        await measure("live summary", lambda: live_client.summarizeGameData(live))
    for view in (SavedPlayersInterface, TierInterface, BuildInterface):
        await measure(view.__name__, view)
    await measure("ledger data", lambda: LedgerDatabase().load())
    page = SettingInterface()
    page.resize(1024, 720)
    page.show()
    QApplication.processEvents()

    def cycle():
        for section in ("history", "appearance", "update", "general"):
            page.tabs.setCurrentItem(section)
            QApplication.processEvents()
            page.grab()

    await measure("first 4 tabs + paint", cycle, 1)
    await measure("repeat 4 tabs + paint", cycle)
    page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--delay-ms", type=float, default=5)
    app = QApplication([])
    asyncio.run(run(parser.parse_args()))
