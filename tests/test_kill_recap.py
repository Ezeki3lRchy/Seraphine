"""Kill recap uses only historical data already requested by the match detail."""
import asyncio
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.components.match_graph_widgets import EventCard, MatchGraphView
from app.lol import match_build as mb


AT = 123456


def timeline(*events, players=()):
    return {'frames': [{'timestamp': AT + 1, 'events': list(events)}],
            'participants': [{'participantId': pid, 'puuid': id_} for pid, id_ in players]}


def kill(killer=1, victim=6, time=AT, **data):
    return {'type': 'CHAMPION_KILL', 'timestamp': time, 'killerId': killer, 'victimId': victim, **data}


def hit(pid, physical, magic, true, *, name='', kind='OTHER'):
    return {'participantId': pid, 'name': name, 'type': kind, 'physicalDamage': physical,
            'magicDamage': magic, 'trueDamage': true}


def plate(team=200, lane='TOP_LANE', killer=0, time=AT):
    return {'type': 'TURRET_PLATE_DESTROYED', 'timestamp': time, 'killerId': killer,
            'teamId': team, 'laneType': lane, 'position': {'x': 2900, 'y': 6200}}


def detail(players, mapId=11):
    return {'mapId': mapId, 'participants': [{'participantId': pid} for pid, _ in players],
            'participantIdentities': [{'participantId': pid, 'player': {'puuid': id_}}
                                      for pid, id_ in players]}


class KillDataTest(unittest.TestCase):
    def parse(self, *events):
        return mb.parseTimelineEvents(timeline(*events))

    def test_parses_exact_kill_time_and_combines_reported_damage_per_source(self):
        item, = self.parse(kill(
            assistingParticipantIds=[9, 9, None],
            position={'x': 8000, 'y': 4000},
            victimDamageReceived=[hit(1, 800, 40, 25), hit(1, 10, 20, 0), hit(0, 100, 0, 0, name='Tower')],
            victimDamageDealt=[hit(2, 75, 10, 0), hit(1, 10, 1, 2)]))
        self.assertEqual((item['timeMs'], item['position'], item['assists']), (AT, (8000, 4000), [9]))
        received, dealt = item['damageReceived'], item['damageDealt']
        self.assertFalse(received.partial)
        self.assertFalse(received.teamfight)
        self.assertEqual([(r.participant, r.name, r.amounts) for r in received.rows],
                         [(1, '', (810, 60, 25)), (None, 'Tower', (100, 0, 0))])
        self.assertEqual([(r.participant, r.amounts) for r in dealt.rows], [(2, (75, 10, 0)), (1, (10, 1, 2))])

    def test_teamfight_data_is_used_separately_and_unknown_amounts_are_preserved(self):
        item, = self.parse(kill(
            victimDamageReceived=[hit(9, 800, 0, 0)],
            victimTeamfightDamageReceived=[hit(9, 12, 3, 4)],
            victimTeamfightDamageDealt=[hit(8, 30, None, 45), hit(8, 4, 5, 6), 'invalid']))
        self.assertEqual(item['damageReceived'].rows[0].amounts, (800, 0, 0))
        self.assertFalse(item['damageReceived'].teamfight)
        self.assertTrue(item['damageDealt'].teamfight)
        self.assertTrue(item['damageDealt'].partial)
        self.assertEqual(item['damageDealt'].rows[0].amounts, (34, None, 51))

    def test_missing_bad_and_empty_data_are_safe(self):
        events = self.parse(kill(time='oops'), kill(time=float('nan')), kill(time=-1), kill(time=True),
                            kill(position={'x': True, 'y': 1000}, assistingParticipantIds={'1': 1}),
                            kill(victimDamageReceived=[], victimDamageDealt=[None]))
        self.assertEqual(len(events), 2)
        item = events[0]
        self.assertIsNone(item['position'])
        self.assertIsNone(item['damageReceived'])
        self.assertIsNone(item['damageDealt'])
        self.assertEqual(item['assists'], [])
        self.assertEqual(events[1]['damageReceived'].rows, ())
        self.assertTrue(events[1]['damageDealt'].partial)

    def test_remaps_participants_inside_all_damage_variants_without_mutation(self):
        damage = [hit(1, 5, 0, 0), hit(3, 5, 0, 0, name='Unmatched'), hit(0, 100, 0, 0, name='Tower')]
        row = kill(1, 2, assistingParticipantIds=[3],
                   victimDamageReceived=damage, victimTeamfightDamageDealt=damage)
        original = timeline(row, players=((1, 'a'), (2, 'b'), (3, 'c')))
        updated = mb.remapTimelineParticipants(original, detail(((2, 'a'), (1, 'b'))))
        event, = mb.parseTimelineEvents(updated)
        self.assertEqual((event['killer'], event['victim'], event['assists']), (2, 1, []))
        for key in ('damageReceived', 'damageDealt'):
            self.assertEqual([(r.participant, r.name) for r in event[key].rows],
                             [(None, 'Tower'), (2, ''), (None, 'Unmatched')])
        self.assertEqual([s['participantId'] for s in damage], [1, 3, 0])

    def test_enriches_only_unambiguous_deaths_and_does_not_replace_local_position(self):
        local = self.parse(kill(position={'x': 25, 'y': 30}), kill(2, 7), kill(3, 8), kill(4, 9), kill(4, 9),
                           kill(5, 10))
        server = self.parse(kill(position={'x': 46, 'y': 62}, victimDamageReceived=[hit(1, 700, 0, 0)]),
                            kill(5, 7, victimDamageReceived=[hit(5, 7, 0, 0)]),
                            kill(3, 8, AT + 1, victimDamageReceived=[hit(3, 800, 0, 0)]),
                            kill(4, 9, victimDamageReceived=[hit(4, 900, 0, 0)]),
                            kill(5, 10, victimDamageReceived=[hit(5, 999, 0, 0)]),
                            kill(5, 10, victimDamageReceived=[hit(5, 100, 0, 0)]),
                            kill(6, 1, victimDamageReceived=[hit(6, 120, 0, 0)]))
        out = mb.mergeTimelineRecaps(local, server)
        self.assertEqual(len(out), len(local))
        self.assertEqual(out[0]['damageReceived'].rows[0].amounts, (700, 0, 0))
        self.assertEqual(out[0]['position'], (25, 30))
        self.assertTrue(all(k['damageReceived'] is None for k in out[1:]))
        self.assertIsNone(local[0]['damageReceived'])

    def test_turret_plates_are_sorted_and_keep_local_multiplicity(self):
        local = self.parse(kill(time=AT + 4), plate(), plate(time=AT + 1))
        server = self.parse(plate(), plate(time=AT + 1), plate(time=AT + 1), plate(killer=4, time=AT + 23))
        out = mb.mergeTimelineRecaps(local, server)
        self.assertEqual([e['kind'] for e in out], ['plate', 'plate', 'plate', 'kill', 'plate'])
        self.assertEqual((out[0]['team'], out[0]['lane'], out[-1]['killer']), (100, 'TOP_LANE', 4))


class LoadKillDataTest(unittest.TestCase):
    def load(self, local, server, gameDetail):
        from app.lol.tools import loadGameBuildData
        from app.lol.connector import connector
        attempts = []

        async def result(value):
            return value

        async def sgp(gameId):
            attempts.append(gameId)
            return server

        with patch.multiple(connector, getGameSummaryViaSgpQuietly=lambda _: result(None),
                            getGameTimelineQuietly=lambda _: result(local),
                            getGameDetailByGameIdQuietly=lambda _: result(gameDetail),
                            getGameTimelineViaSgpQuietly=sgp):
            return asyncio.run(loadGameBuildData(567)), attempts

    def test_normal_load_uses_single_fetch_and_matches_different_id_orders(self):
        local = timeline(kill())
        sgp = timeline(kill(6, 1, position={'x': 3210, 'y': 8877},
                             victimDamageReceived=[hit(6, 250, 3, 0)]),
                       plate(time=AT + 50), players=((6, 'a'), (1, 'b')))
        result, calls = self.load(local, sgp, detail(((1, 'a'), (6, 'b'))))
        self.assertEqual(calls, [567])
        self.assertEqual(result['mapId'], 11)
        killEvent, plateEvent = result['events']
        self.assertEqual((killEvent['killer'], killEvent['position']), (1, (3210, 8877)))
        self.assertEqual(killEvent['damageReceived'].rows[0].participant, 1)
        self.assertEqual(plateEvent['kind'], 'plate')

    def test_discard_server_payload_when_roster_cannot_be_proven(self):
        local = timeline(kill())
        sgp = timeline(kill(6, 1, victimDamageReceived=[hit(6, 250, 3, 0)]),
                       plate(), players=((6, 'a'), (1, 'stranger')))
        result, calls = self.load(local, sgp, detail(((1, 'a'), (6, 'b'))))
        self.assertEqual(calls, [567])
        self.assertEqual(len(result['events']), 1)
        self.assertIsNone(result['events'][0]['damageReceived'])

    def test_discard_server_payload_for_duplicate_ids_or_mismatched_game(self):
        expected = dict(detail(((1, 'a'), (6, 'b'))), gameId=567)
        for players, serverGame in ((((6, 'a'), (6, 'b')), 567), (((6, 'a'), (1, 'b')), 678)):
            with self.subTest(players=players, serverGame=serverGame):
                sgp = dict(timeline(kill(6, 1, victimDamageReceived=[hit(6, 250, 3, 0)]),
                                    players=players), gameId=serverGame)
                result, calls = self.load(timeline(kill()), sgp, expected)
                self.assertEqual(calls, [567])
                self.assertIsNone(result['events'][0]['damageReceived'])

    def test_when_client_supplies_build_data_and_events_no_new_request_is_made(self):
        local = timeline(kill(), {'type': 'SKILL_LEVEL_UP', 'participantId': 1,
                                  'timestamp': 3000, 'skillSlot': 1, 'levelUpType': 'NORMAL'})
        result, calls = self.load(local, None, detail(((1, 'a'), (6, 'b'))))
        self.assertEqual(calls, [])
        self.assertEqual(result['events'][0]['timeMs'], AT)


class KillRecapUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def card(self, mapId=11):
        card = EventCard()
        card.setPlayers([{'participantId': 1, 'summonerName': '<p1>'},
                         {'participantId': 2, 'summonerName': 'p2'}],
                        [{'participantId': i, 'summonerName': f'p{i}'} for i in range(6, 10)], 1)
        events = mb.parseTimelineEvents(timeline(
            kill(position={'x': 7500, 'y': 7500}, assistingParticipantIds=[2],
                 victimDamageReceived=[hit(1, 700, 5, None), hit(0, 60, 0, 0, name='Tower')],
                 victimDamageDealt=[hit(2, 10, 20, 30)]),
            kill(1, 7, position={'x': 1500, 'y': 11300}),
            kill(1, 8), kill(1, 9), plate()))
        card.setData(events, None, mapId)
        card.resize(840, card.height())
        card.show()
        self.addCleanup(card.close)
        self.app.processEvents()
        return card

    def test_mouse_selected_marker_links_to_correct_death_with_same_timestamp(self):
        card = self.card()
        markers = [m for m in card.markers() if m[0] == 'kills']
        self.assertIs(card.markers(), card.markers())
        self.assertEqual(len(markers), 4)
        _, marker, event, _ = markers[1]
        self.assertEqual(event['victim'], 7)
        QTest.mouseClick(card, Qt.LeftButton, pos=marker.center().toPoint())
        dialog = card._recap
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.chooser.currentIndex(), 1)
        self.assertIn("2:03.456", dialog.chooser.currentText())
        self.assertIn("<p1> killed p7", dialog.chooser.currentText())
        self.assertEqual(dialog.map.position, (1500, 11300))
        self.assertIn("(1500, 11300)", dialog.coordinates.text())

    def test_rift_map_renders_north_up_and_other_quadrants_have_no_pin(self):
        card = self.card()
        card.openRecap(card.events[1])
        mapWidget = card._recap.map
        image = mapWidget.grab().toImage()
        scale = image.devicePixelRatio()
        # Independent projected position for (1500, 11300) on the 200 px map.
        x = round((8 + 20 + 4) * scale)
        northY = round((8 + (15000 - 11300) * 200 / 15000) * scale)
        southY = round((8 + 11300 * 200 / 15000) * scale)
        self.assertEqual(image.pixelColor(x, northY).name(), "#ffdb76")
        self.assertNotEqual(image.pixelColor(x, southY).name(), "#ffdb76")

    def test_keyboard_button_and_dropdown_reach_overlapping_kills(self):
        card = self.card()
        card.reviewKills.setFocus()
        QTest.keyClick(card.reviewKills, Qt.Key_Space)
        dialog = card._recap
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.chooser.count(), 4)
        self.assertEqual(dialog.chooser.currentIndex(), 0)
        self.assertEqual(dialog.assists.text(), "Assists: p2")
        self.assertFalse(dialog.map.isHidden())
        QTest.keyClick(dialog.chooser, Qt.Key_End)
        self.assertEqual(dialog.chooser.currentIndex(), 3)
        self.assertIn("p9", dialog.chooser.currentText())
        self.assertTrue(dialog.map.isHidden())
        self.assertIn("not reported", dialog.coordinates.text())
        self.assertTrue(dialog.damageViews['damageReceived'].table.isHidden())
        self.assertFalse(dialog.damageViews['damageReceived'].summary.isHidden())
        QTest.keyClick(dialog, Qt.Key_Escape)
        self.assertIsNone(card._recap)

    def test_damage_labels_and_values_follow_selection(self):
        card = self.card()
        card.openRecap()
        dialog = card._recap
        received = dialog.damageViews['damageReceived']
        dealt = dialog.damageViews['damageDealt']
        self.assertEqual(received.table.horizontalHeaderItem(0).text(), 'Source')
        self.assertEqual(dealt.table.horizontalHeaderItem(0).text(), 'Target')
        self.assertEqual([received.table.item(0, col).text() for col in range(4)], ['<p1>', '700', '5', '—'])
        self.assertEqual([dealt.table.item(0, col).text() for col in range(4)], ['p2', '10', '20', '30'])
        self.assertIn("unavailable", received.summary.text())
        dialog.chooser.setCurrentIndex(1)
        self.assertEqual(received.table.rowCount(), 0)
        self.assertIn("No damage details", received.summary.text())

    def test_non_rift_keeps_coordinates_and_uses_no_rift_image(self):
        for mapId in (12, None):
            with self.subTest(mapId=mapId):
                card = self.card(mapId)
                card.openRecap()
                dialog = card._recap
                self.assertIsNone(dialog.map.position)
                self.assertTrue(dialog.map.isHidden())
                self.assertIn("(7500, 7500)", dialog.coordinates.text())
                self.assertIn("unavailable", dialog.coordinates.text())
                card.close()

    def test_loading_or_switching_data_closes_old_recap(self):
        view = MatchGraphView()
        view.setData({'events': mb.parseTimelineEvents(timeline(kill())), 'mapId': 11})
        view.show()
        self.addCleanup(view.close)
        view.eventCard.openRecap()
        self.assertIsNotNone(view.eventCard._recap)
        view.setLoading()
        self.assertIsNone(view.eventCard._recap)
        view.setData({'events': mb.parseTimelineEvents(timeline(plate())), 'mapId': 11})
        self.assertTrue(view.eventCard.reviewKills.isHidden())
        self.assertIn("Turret plate · Top lane", view.eventCard.tooltip(view.eventCard.events[0]))
