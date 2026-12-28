"""An OBS clock and live game clock can start, pause and advance independently."""
import asyncio
import unittest

from app.lol.live_client import LiveClientPoller
from app.lol.recording_events import CaptureClock, Marker
from app.lol.recording_match import Match
from app.lol.recordings import Timeline


OWNER = {'gameName': 'Local', 'tagLine': 'NA1'}
GAME = Match('NA1', 121, 'account')


def live(seconds, *events):
    return {
        'activePlayer': {'riotId': 'Local#NA1', 'summonerName': 'Local'},
        'allPlayers': [{'riotId': 'Local#NA1', 'summonerName': 'Local', 'team': 'ORDER'},
                       {'riotId': 'Other#NA1', 'summonerName': 'Other', 'team': 'CHAOS'}],
        'gameData': {'gameTime': seconds},
        'events': {'Events': list(events)},
    }


def event(seconds, kind='ChampionKill', **values):
    return dict(values, EventTime=seconds, EventName=kind)


class ClockTest(unittest.TestCase):
    def setUp(self):
        self.clock = CaptureClock(100)
        self.clock.transition(GAME, 100)

    def sample(self, seconds, recorded, *events):
        self.clock.sample(live(seconds, *events), OWNER, 100 + recorded, 100 + recorded)

    def events(self):
        return self.clock.freeze()[0].events

    def test_mid_game_recording_uses_game_time_not_poll_arrival(self):
        feed = [event(5, 'GameStart'), event(89.9, VictimName='Local'), event(93.125, VictimName='Local'),
                event(93.5, KillerName='LOCAL#na1'), event(94, Assisters=['Other', 'Local']),
                event(94.5, KillerName='Other'), event(95, 'DragonKill')]
        self.clock.sample(live(95, *feed), OWNER, 104.8, 105.2)
        self.sample(98, 8, *feed)
        self.assertEqual(self.events(), (Marker(3125, 93125, 'death'), Marker(3500, 93500, 'kill'),
                                         Marker(4000, 94000, 'assist'), Marker(5000, 95000, 'dragon')))

    def test_pause_skips_unrecorded_events_and_resume_preserves_time(self):
        flow = Timeline()
        flow.game('InProgress', GAME)
        flow.event('start', '', 50, 100)
        feed = [event(0, 'GameStart'), event(1, VictimName='Local')]
        flow.clock.sample(live(2, *feed), OWNER, 102, 102)
        flow.event('pause', '', 53, 103)
        feed.append(event(5, KillerName='Local'))
        flow.clock.sample(live(6, *feed), OWNER, 106, 106)
        flow.event('resume', '', 61, 111)
        flow.clock.sample(live(11, *feed), OWNER, 110.9, 111.1)
        feed.append(event(12, 'BaronKill'))
        flow.clock.sample(live(13, *feed), OWNER, 113, 113)
        frozen = flow.event('stop', 'file.mkv', 64, 114)
        self.assertEqual(frozen.tracks[0].events, (Marker(0, 0, 'start'), Marker(1000, 1000, 'death'),
                                                   Marker(4000, 12000, 'baron')))
        self.assertIsNone(flow.clock)

    def test_identity_disagreement_and_ambiguous_names_are_never_personal_markers(self):
        data = live(1, event(1, VictimName='Local'), event(1, 'DragonKill'))
        self.clock.sample(data, dict(OWNER, tagLine='OTHER'), 101, 101)
        self.clock.sample(data, dict(OWNER, gameName='Else'), 101, 101)
        self.clock.sample(dict(data, activePlayer={}), OWNER, 101, 101)
        self.assertEqual(self.clock.freeze(), ())
        data['allPlayers'].append({'riotId': 'Local#KR'})
        self.clock.sample(data, OWNER, 101, 101)
        self.assertEqual(self.events(), (Marker(1000, 1000, 'dragon'),))

    def test_legacy_riot_id_and_structured_fields_agree_before_using_short_name(self):
        data = live(3, event(1, KillerName='Local'), event(2, VictimName='Local#NA1'))
        data['activePlayer'] = {'summonerName': 'Local#NA1'}
        data['allPlayers'][0] = {'riotIdGameName': 'Local', 'riotIdTagLine': 'NA1'}
        self.clock.sample(data, OWNER, 103, 103)
        self.assertEqual(self.events(), (Marker(1000, 1000, 'kill'), Marker(2000, 2000, 'death')))
        other = CaptureClock(100)
        other.transition(GAME, 100)
        data['activePlayer'] = {'summonerName': 'Local'}
        data['allPlayers'][0]['riotIdTagLine'] = 'DIFFERENT'
        other.sample(data, OWNER, 103, 103)
        self.assertFalse(other.freeze())

    def test_bad_data_no_backfill_across_unobserved_gap(self):
        for t in (None, [], -1, True, float('inf'), float('nan'), 10**100):
            self.clock.sample(live(t), OWNER, 101, 101)
        self.clock.sample(live(4), OWNER, 100, 104)
        self.assertEqual(self.clock.freeze(), ())
        self.sample(1, 1, None, {}, event(None), event(0, []))
        self.sample(40, 40, None, {}, event(None), event(0, []), event(33, 'DragonKill'))
        self.assertEqual(self.events(), ())
        self.sample(41, 41, event(40, 'DragonKill'))
        self.assertEqual(self.events(), (Marker(40000, 40000, 'dragon'),))

    def test_unmatched_resume_freezes_earlier_markers(self):
        self.sample(1, 1, event(1, 'GameStart'))
        self.clock.pause(False, 102)
        self.sample(3, 3, event(1, 'GameStart'), event(3, 'DragonKill'))
        self.assertEqual(self.events(), (Marker(1000, 1000, 'start'),))

    def test_multiple_games_and_late_sample(self):
        self.sample(2, 2, event(0, 'GameStart'))
        self.clock.transition(None, 103)
        self.sample(3, 4, event(3, 'GameEnd'))
        self.clock.transition(Match('NA1', 122, 'account'), 110)
        self.clock.sample(live(9, event(9, 'DragonKill')), OWNER, 109, 110)
        self.sample(2, 12, event(0, 'GameStart'), event(1, 'TurretKilled'))
        first, second = self.clock.freeze()
        self.assertEqual(first.events, (Marker(0, 0, 'start'),))
        self.assertEqual(second.events, (Marker(10000, 0, 'start'), Marker(11000, 1000, 'turret')))

    def test_repeated_history_processed_once_even_with_late_event(self):
        first = event(1, 'GameStart')
        future = event(4, 'HeraldKill')
        self.sample(2, 2, first, future)
        first['EventName'] = 'DragonKill'
        self.sample(5, 5, first, future)
        self.assertEqual(self.events(), (Marker(1000, 1000, 'start'), Marker(4000, 4000, 'herald')))


class PollTest(unittest.IsolatedAsyncioTestCase):
    async def test_sample_failure_cannot_break_existing_live_view_or_cause_more_requests(self):
        output = []
        received = asyncio.Event()
        samples = []

        def broken(raw, start, end):
            samples.append((raw, start, end))
            raise RuntimeError()

        def view(summary):
            output.append(summary)
            received.set()

        poller = LiveClientPoller(fetch=lambda: asyncio.sleep(0, result=live(17)), onData=view, interval=3600)
        poller.onSample = broken
        poller.start()
        try:
            await asyncio.wait_for(received.wait(), 20)
            self.assertEqual(output[0]['gameTime'], 17)
            self.assertEqual(len(samples), 1)
            self.assertLessEqual(samples[0][1], samples[0][2])
        finally:
            await poller.aclose()
