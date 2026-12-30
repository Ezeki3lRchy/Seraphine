import unittest

from app.lol import jungle


def framesThrough(minute):
    return [{"timestamp": i * 60_000, "participantFrames": {}, "events": []} for i in range(minute + 1)]


def kill(timestamp, x, y, killer=1, **extra):
    return {"type": "CHAMPION_KILL", "timestamp": timestamp, "killerId": killer, "position": {"x": x, "y": y}, **extra}


def monster(kind, timestamp, killer, **extra):
    return {"type": "ELITE_MONSTER_KILL", "monsterType": kind, "timestamp": timestamp, "killerId": killer, **extra}


def game(frames, pid=1, team=100):
    return {"timeline": {"frames": frames}, "participantId": pid, "teamId": team}


class GeometryTests(unittest.TestCase):
    def test_nearest_start_camp(self):
        for x, y, camp, side in [
            (3830, 7880, "blue", "blue"), (3801, 6440, "wolves", "blue"),
            (7760, 4011, "red", "blue"), (6970, 5460, "raptors", "blue"),
            (10990, 7000, "blue", "red"), (11021, 8440, "wolves", "red"),
            (7061, 10870, "red", "red"), (7850, 9420, "raptors", "red"),
        ]:
            with self.subTest(x=x, y=y):
                self.assertEqual(jungle.detectStartCamp(x, y), (camp, side))

    def test_camp_is_unknown_far_from_camps_or_in_between(self):
        for x, y in [(500, 500), (14000, 14000), (7500, 7500), (3815, 7160),
                     (3800, 5539)]:
            with self.subTest(x=x, y=y):
                self.assertIsNone(jungle.detectStartCamp(x, y))
        self.assertEqual(jungle.detectStartCamp(3800, 5540), ('wolves', 'blue'))

    def test_zone_and_lane_borders(self):
        for x, y, zone, lane in [
            (4999, 9001, "top", "top"), (9001, 4999, "bot", "bot"),
            (5000, 9001, "top", None), (4999, 9000, "top", None),
            (9000, 4999, "bot", None), (9001, 5000, "bot", None),
            (6000, 9500, "mid", "mid"), (6000, 9501, "top", "mid"),
            (9500, 6000, "mid", "mid"), (9501, 6000, "bot", "mid"),
            (6000, 9999, "top", "mid"), (6000, 10000, "top", None),
            (3000, 3000, "mid", None), (3001, 3001, "mid", "mid"),
            (11999, 11999, "mid", "mid"), (12000, 12000, "mid", None),
        ]:
            with self.subTest(x=x, y=y):
                self.assertEqual(jungle.classifyMapZone(x, y), zone)
                self.assertEqual(jungle.classifyGankLane(x, y), lane)

    def test_jungle_game_requires_rift_and_role_or_smite(self):
        self.assertTrue(jungle.isJungleGame(11, "JUNGLE", [4, 7]))
        self.assertTrue(jungle.isJungleGame(11, "TOP", [4, 11]))
        self.assertFalse(jungle.isJungleGame(11, "TOP", [4, 7]))
        self.assertFalse(jungle.isJungleGame(12, "JUNGLE", [11, 4]))


class SingleJungleTests(unittest.TestCase):
    def test_pathing_uses_frame_time_and_string_key_first(self):
        frames = framesThrough(15)
        top = {"position": {"x": 4000, "y": 10000}}
        bot = {"position": {"x": 10000, "y": 4000}}
        frames[0]["participantFrames"] = {1: bot}
        frames[1]["participantFrames"] = {1: bot, "1": top}
        frames[2]["participantFrames"] = {2: top}
        frames[3]["participantFrames"] = {"1": {"level": 3}}
        frames[14]["timestamp"] += 500
        frames[14]["participantFrames"] = {1: bot}
        frames[15]["participantFrames"] = {"1": top}
        result = jungle.singleJungle(frames, 1)
        self.assertEqual(result["minutePositions"], [
            {"x": 4000, "y": 10000, "lane": "top", "minute": 1},
            {"x": 10000, "y": 4000, "lane": "bot", "minute": 14},
        ])
        self.assertEqual(result["totalZoneWeightSum"], 2)
        self.assertIsNone(result["startCamp"])  # The start near top lane is far from any known camp.
        frames[1]["participantFrames"] = {"1": {"level": 1}}
        self.assertIsNone(jungle.singleJungle(frames, 1)["startCamp"])

    def test_sparse_minute_frames_and_game_end_snapshot(self):
        def frame(time, x, y, events=()):
            return {"timestamp": time, "participantFrames": {1: {"position": {"x": x, "y": y}}},
                    "events": events}

        frames = [
            frame(181_500, 5000, 10000),
            frame(60_010, 7760, 4010),
            frame(60_800, 7060, 10870),  # Ignore a duplicate farther from the minute.
            frame(239_350, 7000, 7000, [{'type': 'GAME_END', 'timestamp': 239_350},
                                      kill(239_300, 6000, 9000)]),
            frame(294_000, 5000, 11000),  # A partial frame far from the minute.
        ]
        result = jungle.singleJungle(frames, 1)
        self.assertEqual(result["startCamp"], {"camp": "red", "side": "blue"})
        self.assertEqual(result["minutePositions"], [
            {"x": 7760, "y": 4010, "lane": "bot", "minute": 1},
            {"x": 5000, "y": 10000, "lane": "top", "minute": 3},
        ])
        self.assertEqual(result['takedowns'][0]['seconds'], 239.3)

    def test_fountain_has_position_and_unknown_opening(self):
        for x, y in [(600, 600), (14000, 14000)]:
            with self.subTest(x=x, y=y):
                frames = framesThrough(1)
                frames[1]["participantFrames"] = {"1": {"position": {"x": x, "y": y}}}
                result = jungle.singleJungle(frames, 1)
                self.assertEqual(result["minutePositions"], [{"x": x, "y": y, "lane": "base", "minute": 1}])
                self.assertIsNone(result["startCamp"])
                self.assertEqual(result["totalZoneWeightSum"], 0)

    def test_takedown_evidence_survives_malformed_neighbors(self):
        frames = framesThrough(4)
        frames[0] = None
        frames[1]["participantFrames"] = {"1": {"position": {"x": float('nan'), "y": 9000}}}
        frames[2]["participantFrames"] = []
        frames[3]["participantFrames"] = {"1": {"level": 3, "jungleMinionsKilled": 15,
                                               "damageStats": {}, "championStats": {}}}
        frames[3]["events"] = [
            [],
            kill(180_395, 10000, 4000, killer=2, assistingParticipantIds=[1]),
            {"type": "CHAMPION_KILL", "timestamp": 179_950, "killerId": 1},
            kill(180_000, 1200, 6100),
            {"type": "CHAMPION_KILL", "timestamp": float('inf'), "killerId": 1},
            kill(180_500, 7000, 7000, killer=5, assistingParticipantIds="1"),
        ]
        frames[4]["participantFrames"] = {"1": {"level": 4, "damageStats": [], "championStats": {}}}
        result = jungle.singleJungle(frames, 1)
        self.assertEqual(result["minutePositions"], [])
        self.assertTrue(result["level3GankDetected"])
        self.assertTrue(result["level4GankDetected"])
        self.assertEqual(result["takedowns"], [
            {"x": None, "y": None, "lane": None, "seconds": 179.95, "assist": False},
            {"x": 1200, "y": 6100, "lane": "top", "seconds": 180, "assist": False},
            {"x": 10000, "y": 4000, "lane": "bot", "seconds": 180.395, "assist": True},
        ])
        self.assertEqual(result["totalZoneWeightSum"], 2 * jungle.KILL_WEIGHT)

    def test_kill_weight_and_event_cutoffs(self):
        frames = framesThrough(15)
        frames[1]["participantFrames"] = {1: {"position": {"x": 7000, "y": 7000}}}
        frames[2]["events"] = [
            kill(120_000, 1000, 6000),
            kill(120_000, 4000, 10000, killer=2),
        ]
        frames[15]["events"] = [
            kill(840_000, 10000, 4000, killer=2, assistingParticipantIds=[1]),
            kill(840_001, 4000, 10000),
        ]
        result = jungle.singleJungle(frames, 1)
        self.assertEqual([result[k] for k in ("topZoneWeightSum", "midZoneWeightSum", "botZoneWeightSum",
                                              "totalZoneWeightSum")], [5, 1, 5, 11])
        self.assertEqual([result[k] for k in ("topGanks", "midGanks", "botGanks")], [0, 0, 1])
        self.assertEqual(result["gankPositions"], [{"x": 10000, "y": 4000, "lane": "bot"}])
        self.assertEqual(result["level3KillPositions"], [{"x": 1000, "y": 6000, "lane": "top"}])
        self.assertFalse(result["level3GankDetected"])

    def test_lcu_level3_requires_cs_level_and_takedown_by_three_minutes(self):
        for cs, level, timestamp, detected in [
            (11, 3, 180_000, False), (12, 3, 180_000, True), (19, 3, 180_000, True),
            (20, 3, 180_000, False), (15, 2, 180_000, False), (15, 4, 180_000, False),
            (15, 3, 180_001, False), (15, 3, None, False),
        ]:
            with self.subTest(cs=cs, level=level, timestamp=timestamp):
                frames = framesThrough(4)
                frames[3]["participantFrames"][1] = {"level": level, "minionsKilled": 2, "jungleMinionsKilled": cs - 2}
                if timestamp is not None:
                    frames[4]["events"].append(kill(timestamp, 7000, 7000, killer=2, assistingParticipantIds=[1]))
                self.assertEqual(jungle.singleJungle(frames, 1)["level3GankDetected"], detected)

    def test_sgp_level3_uses_damage_only_when_both_stats_keys_exist(self):
        for stats, takedown, detected in [
            ({"damageStats": {"totalDamageDoneToChampions": 1}, "championStats": {}}, False, True),
            ({"damageStats": {"totalDamageDoneToChampions": 0}, "championStats": {}}, True, False),
            ({"damageStats": {"totalDamageDoneToChampions": 1}}, False, False),
            ({"championStats": {}}, True, True),
        ]:
            with self.subTest(stats=stats, takedown=takedown):
                frames = framesThrough(3)
                frames[3]["participantFrames"] = {"1": {"level": 3, "jungleMinionsKilled": 12, **stats}}
                if takedown:
                    frames[3]["events"] = [kill(179_999, 7000, 7000)]
                self.assertEqual(jungle.singleJungle(frames, 1)["level3GankDetected"], detected)

    def test_level4_window_requires_both_participant_frames(self):
        frames = framesThrough(5)
        frames[4]["events"] = [
            kill(180_000, 4000, 10000), kill(180_001, 7000, 7000),
            kill(240_000, 10000, 4000), kill(240_001, 4000, 10000),
        ]
        for present3, present4 in [(True, True), (True, False), (False, True)]:
            with self.subTest(present3=present3, present4=present4):
                frames[3]["participantFrames"] = {1: {"level": 2}} if present3 else {}
                frames[4]["participantFrames"] = {1: {"level": 3}} if present4 else {}
                result = jungle.singleJungle(frames, 1)
                self.assertEqual(result["level4GankDetected"], present3 and present4)
                self.assertEqual(result["level4KillPositions"], [
                    {"x": 7000, "y": 7000, "lane": "mid"}, {"x": 10000, "y": 4000, "lane": "bot"},
                ])

    def test_sgp_level4_uses_damage_increase_or_takedown(self):
        frames = framesThrough(4)
        for damage, timestamp, detected in [(5, None, False), (6, None, True), (5, 240_000, True), (5, 240_001, False)]:
            with self.subTest(damage=damage, timestamp=timestamp):
                for minute, value in [(3, 5), (4, damage)]:
                    frames[minute]["participantFrames"] = {1: {"championStats": {}, "damageStats": {
                        "totalDamageDoneToChampions": value,
                    }}}
                frames[4]["events"] = [] if timestamp is None else [kill(timestamp, 7000, 7000)]
                self.assertEqual(jungle.singleJungle(frames, 1)["level4GankDetected"], detected)


class ObjectiveTests(unittest.TestCase):
    def test_first_objective_times_resolve_by_event_time(self):
        frames = framesThrough(1)
        frames[0]["events"] = [monster("DRAGON", 715_000, 1), monster("BARON_NASHOR", 1_280_000, 1)]
        frames[1]["events"] = [
            monster("DRAGON", 303_125, 6), monster("DRAGON", 415_725, 2),
            monster("BARON_NASHOR", 1_231_500, 1),
            monster([], 1000, 1), monster("DRAGON", "319000", 1),
        ]
        result = jungle.singleObjectives(frames, 1, 100)
        self.assertFalse(result['gotFirstDragon'])
        self.assertEqual(result['firstDragonTime'], 415.725)
        self.assertEqual(result['firstBaronTime'], 1231.5)
        self.assertEqual(result['dragons'], 2)

    def test_unknown_first_dragon_credit_stays_unknown_and_does_not_invent_team_events(self):
        frame = {'events': [monster("DRAGON", 300_001, 0),
                            monster("DRAGON", 628_456, 7, killerTeamId=0),
                            monster("RIFTHERALD", 922_000, None),
                            monster("HORDE", 506_000, 0, killerTeamId=200)]}
        red = jungle.singleObjectives([frame], 7, 200)
        blue = jungle.singleObjectives([frame], 2, 100)
        self.assertIsNone(red['gotFirstDragon'])
        self.assertIsNone(blue['gotFirstDragon'])
        self.assertEqual(red['firstDragonTime'], 628.456)
        self.assertIsNone(red['firstHeraldTime'])
        self.assertEqual(red['firstVoidgrubTime'], 506)
        self.assertIsNone(blue['firstDragonTime'])

    def test_lcu_missing_player_team_uses_the_rift_participant_slot(self):
        frame = {'events': [monster('DRAGON', 320_000, 7), monster('DRAGON', 620_000, 1)]}
        self.assertEqual(jungle.jungleSample([frame], 7, 0), jungle.jungleSample([frame], 7, 200))
        self.assertEqual(jungle.jungleSample([frame], 1, 0), jungle.jungleSample([frame], 1, 100))

    def test_first_dragon_team_solo_dragons_and_objective_times(self):
        frames = framesThrough(1)
        frames[0]["events"] = [monster("DRAGON", 310_250, 6, killerTeamId=100)]
        frames[1]["events"] = [
            monster("HORDE", 360_500, 5), monster("HORDE", 362_000, 1),
            monster("DRAGON", 610_750, 6), monster("DRAGON", 911_000, 1),
            monster("DRAGON", 1212_000, 1, assistingParticipantIds=[2]),
            monster("RIFTHERALD", 1000_500, 5), monster("BARON_NASHOR", 1500_750, 5),
        ]
        self.assertEqual(jungle.singleObjectives(frames, 1, 100), {
            "gotFirstDragon": True, "dragons": 3, "soloDragons": 1, "firstDragonTime": 310.25,
            "voidgrubs": 2, "firstVoidgrubTime": 360.5, "heralds": 1, "firstHeraldTime": 1000.5,
            "barons": 1, "firstBaronTime": 1500.75,
        })
        self.assertEqual(jungle.singleObjectives(frames, 6, 200), {
            "gotFirstDragon": False, "dragons": 1, "soloDragons": 1, "firstDragonTime": 610.75,
            "voidgrubs": 0, "firstVoidgrubTime": None, "heralds": 0, "firstHeraldTime": None,
            "barons": 0, "firstBaronTime": None,
        })


class AggregateTests(unittest.TestCase):
    def test_average_first_dragon_time_matches_sequential_addition(self):
        games = []
        for timestamp in (300_000, 300_002, 300_003):
            frames = framesThrough(6)
            frames[6]["events"] = [monster("DRAGON", timestamp, 1)]
            games.append(game(frames))
        self.assertEqual(jungle.analyzeJungle(games)["objectives"]["avgFirstDragonTime"], 300.0016666666666)

    def test_first_clear_own_side_and_invade_on_both_teams(self):
        games = []
        for team, pid, x, y in [(100, 2, 7760, 4010), (100, 2, 11020, 8440),
                                (200, 7, 7850, 9420), (200, 7, 3830, 7880)]:
            frames = framesThrough(1)
            frames[1]["participantFrames"] = {pid: {"position": {"x": x, "y": y}}}
            games.append(game(frames, pid, team))
        games.append(game(framesThrough(1)))
        result = jungle.analyzeJungle(games)
        zero = {"red": 0, "blue": 0, "wolves": 0, "raptors": 0}
        self.assertEqual(result["firstClearCamp"], {
            "blue": {**zero, "red": 1}, "blueInvade": {**zero, "wolves": 1}, "blueGames": 2,
            "red": {**zero, "raptors": 1}, "redInvade": {**zero, "blue": 1}, "redGames": 2,
        })
        self.assertEqual(result["earlyGank"]["byTeam"]["blueGames"], 3)

    def test_aggregation_pools_weights_and_uses_per_side_gank_denominators(self):
        blue = framesThrough(3)
        blue[1]["participantFrames"] = {1: {"position": {"x": 7000, "y": 7000}}}
        blue[3]["participantFrames"] = {1: {"level": 3, "jungleMinionsKilled": 12}}
        blue[3]["events"] = [kill(180_000, 4000, 10000), monster("DRAGON", 310_000, 1)]
        red = framesThrough(4)
        red[3]["participantFrames"] = {7: {"level": 2}}
        red[4]["participantFrames"] = {7: {"level": 3}}
        red[4]["events"] = [kill(235_000, 10000, 4000, killer=7), monster("DRAGON", 320_000, 3),
                            monster("DRAGON", 620_000, 7, assistingParticipantIds=[6]), monster("HORDE", 370_000, 6)]
        games = [game(blue), game(red, 7, 200), game(framesThrough(0))]
        samples = []
        for g in games:
            frames, pid, team = g["timeline"]["frames"], g["participantId"], g["teamId"]
            samples.append({"jungle": jungle.singleJungle(frames, pid),
                            "objectives": jungle.singleObjectives(frames, pid, team), "isBlue": team == 100})
        result = jungle.aggregateJungle(samples)
        self.assertEqual(result, jungle.analyzeJungle(games))
        self.assertEqual(result["gamesAnalyzed"], 3)
        self.assertEqual(result["totalZoneWeightSum"], 11)
        for zone, weight, ganks in [("Top", 5, 1), ("Mid", 1, 0), ("Bot", 5, 1)]:
            self.assertEqual(result[f"{zone.lower()}ZoneWeightSum"], weight)
            self.assertEqual(result[f"avg{zone}ZonePercentage"], weight / 11)
            self.assertEqual(result[f"total{zone}Ganks"], ganks)
            self.assertEqual(result[f"avg{zone}Ganks"], ganks / 3)
        top = {"x": 4000, "y": 10000, "lane": "top"}
        bot = {"x": 10000, "y": 4000, "lane": "bot"}
        self.assertEqual(result["gankPositions"], [top, bot])
        self.assertEqual(result["minutePositions"], [{"x": 7000, "y": 7000, "lane": "mid", "minute": 1}])
        self.assertEqual(result["earlyGank"], {
            "level3GankCount": 1, "level3GankRate": 1 / 3, "level3KillPositions": [top],
            "level4GankCount": 1, "level4GankRate": 1 / 3, "level4KillPositions": [bot],
            "byTeam": {
                "blueGames": 2, "redGames": 1,
                "blueLevel3GankCount": 1, "blueLevel3GankRate": 0.5, "blueLevel3KillPositions": [top],
                "blueLevel4GankCount": 0, "blueLevel4GankRate": 0, "blueLevel4KillPositions": [],
                "redLevel3GankCount": 0, "redLevel3GankRate": 0, "redLevel3KillPositions": [],
                "redLevel4GankCount": 1, "redLevel4GankRate": 1, "redLevel4KillPositions": [bot],
            },
        })
        self.assertEqual(result["objectives"], {
            "firstDragonRate": 0.5, "soloDragonRate": 0.5, "avgDragons": 2 / 3, "avgFirstDragonTime": 465,
            "avgVoidgrubs": 1 / 3, "avgFirstVoidgrubTime": 370,
            "avgHeralds": 0, "avgFirstHeraldTime": None, "avgBarons": 0, "avgFirstBaronTime": None,
        })

    def test_empty_samples_and_empty_timeline(self):
        self.assertIsNone(jungle.aggregateJungle([]))
        self.assertIsNone(jungle.analyzeJungle([]))
        self.assertIsNone(jungle.singleObjectives([], 1, 100)["gotFirstDragon"])
        result = jungle.analyzeJungle([game([])])
        self.assertEqual(result["gamesAnalyzed"], 1)
        self.assertEqual(result["avgMidZonePercentage"], 0)
        self.assertEqual(result["objectives"]["firstDragonRate"], 0)
        self.assertEqual(result["objectives"]["soloDragonRate"], 0)
        self.assertEqual(result["earlyGank"]["byTeam"]["redLevel3GankRate"], 0)
