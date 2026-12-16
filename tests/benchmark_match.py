"""Time one ten-player detail with the connector's actual history gate and fake transport."""
import argparse
import asyncio
from copy import deepcopy
from statistics import median
from time import perf_counter
from unittest.mock import patch

from tests.benchmark import LocalAPI, match
from app.lol import tools
from app.lol.connector import connector


def tenPlayers():
    game = match()
    player = game["participants"][0]
    game["participants"] = []
    game["participantIdentities"] = []
    for i in range(1, 11):
        row = deepcopy(player)
        row.update(participantId=i, championId=i, teamId=100 if i <= 5 else 200)
        row["stats"]["win"] = i <= 5
        row["stats"]["item0"] = 1000 + i
        game["participants"].append(row)
        game["participantIdentities"].append(dict(participantId=i, player=dict(puuid=str(i), gameName=str(i))))
    game["teams"].append(dict(game["teams"][0], teamId=200, win=False))
    return game


async def run(args):
    game = tenPlayers()
    api = LocalAPI(args.delay_ms / 1000)
    gate = asyncio.Semaphore(args.slots)
    icons = set()

    class Reply:
        status = 200

        async def json(self):
            return {"privacy": "PUBLIC", "queues": []}

    async def transport(url):
        await api.request()
        return Reply()

    def icon(kind):
        async def load(key):
            if (kind, key) not in icons:
                async with gate:
                    if (kind, key) not in icons:
                        await api.request()
                        icons.add((kind, key))
            return "app/resource/images/champion-0.png"
        return load

    samples = {"cold": [], "icons cached": [], "repeat": []}
    with patch.multiple(connector, semaphore=gate, manager=api, _LolClientConnector__get=transport,
                        getChampionIcon=icon("champion"), getItemIcon=icon("item"),
                        getRuneIcon=icon("rune"), getSummonerSpellIcon=icon("spell")), \
            patch.object(tools, "lcuDetailPlayers", return_value=[]):
        for _ in range(args.runs):
            icons.clear()
            for label in samples:
                if label != "repeat" or args.eager:
                    connector._displayRanks.clear()
                api.calls = 0
                start = perf_counter()
                detail = await tools.parseGameDetailData("1", game, overview=not args.eager)
                first = 1000 * (perf_counter() - start)
                if not args.eager:
                    await tools.fillDetailRanks(detail, lambda: None)
                elapsed = 1000 * (perf_counter() - start)
                assert len(detail["teams"][200]["summoners"]) == 5
                samples[label].append((first, elapsed, api.calls))
    for label, results in samples.items():
        print(label, "overview", round(median(t[0] for t in results), 2), "ms",
              "with ranks", round(median(t[1] for t in results), 2), "ms", results[-1][2], "requests")


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--slots", type=int, default=1)
    args.add_argument("--delay-ms", type=float, default=16)
    args.add_argument("--runs", type=int, default=5)
    args.add_argument("--eager", action="store_true", help="wait for profiles and ranks on every visit")
    asyncio.run(run(args.parse_args()))
