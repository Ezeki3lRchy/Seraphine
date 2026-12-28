"""The recording player's progress bar, keys, mouse actions, volume, repeated part and full screen."""
import os
import time
import unittest
from unittest.mock import call, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QEnterEvent, QKeySequence, QMouseEvent, QResizeEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from shiboken6 import isValid

from app.common.config import cfg
from app.common.qfluentwidgets import ToolTipFilter
from app.common.signals import signalBus
from app.lol.recording_review import Note
from app.view import review_screen
from app.view.review_player import LEAD
from tests import test_media_interface as media
from tests.layout_case import LayoutTestCase


def send_mouse(widget, kind, x, y=29, button=Qt.LeftButton, buttons=Qt.LeftButton):
    point = QPointF(x, y)
    QApplication.sendEvent(widget, QMouseEvent(kind, point, QPointF(widget.mapToGlobal(point.toPoint())), button,
                                               buttons, Qt.NoModifier))


def turn_wheel(widget, amount):
    QApplication.sendEvent(widget, QWheelEvent(QPointF(9, 9), QPointF(9, 9), QPoint(), QPoint(0, amount),
                                               Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))


class PlayerTests(LayoutTestCase, media.MediaTests):
    """Uses the media library's setup: a 120 s recording with one death, whose marker plays from 0"""

    async def asyncSetUp(self):
        # The first clean-up runs last: the page stores its volume when it closes
        self.addCleanup(cfg.set, cfg.reviewVolume, cfg.get(cfg.reviewVolume), save=False)
        await super().asyncSetUp()
        cfg.set(cfg.reviewVolume, 100)
        self.add()
        self.p = await self.open_one()
        # On a slow computer no timer runs out between two lines of a test
        self.p._landing.setInterval(60000)
        self.p._keepVolume.setInterval(60000)
        self.view.activateWindow()
        self.app.processEvents()
        self.show(0)

    def show(self, ms, end=None):
        """The picture of this position arrives, or one with this start and end"""
        self.p.surface.show_picture(ms, end)

    def until(self, done):
        """Wait for a short timer, which can come late on a slow computer"""
        end = time.monotonic() + 20
        while not done() and time.monotonic() < end:
            QTest.qWait(5)
        self.assertTrue(done())

    def press(self, key, modifiers=Qt.NoModifier, widget=None):
        QTest.keyClick(widget or self.p, key, modifiers)

    def at(self, ms):
        """Go there and let its picture arrive"""
        self.p.seek(ms)
        self.show(ms)

    async def test_the_audio_output_was_disconnected_once(self):
        """Without it, the end of the first recording can freeze the application"""
        self.assertIn('volumeChanged', [bytes(name).decode() for name in self.p.audio.disconnected])

    async def test_jump_keys(self):
        self.assertIs(self.app.focusWidget(), self.p)
        for key, modifiers, expected in (
                (Qt.Key_Right, Qt.NoModifier, 61000), (Qt.Key_Left, Qt.NoModifier, 59000),
                (Qt.Key_Right, Qt.ControlModifier, 90000), (Qt.Key_Left, Qt.ControlModifier, 30000),
                (Qt.Key_Right, Qt.ShiftModifier, 120000), (Qt.Key_Left, Qt.ShiftModifier, 0),
                (Qt.Key_Right, Qt.ControlModifier | Qt.AltModifier, 120000),
                (Qt.Key_Left, Qt.ControlModifier | Qt.AltModifier, 0), (Qt.Key_Backspace, Qt.NoModifier, 0)):
            with self.subTest(key=key, modifiers=modifiers):
                self.at(60000)
                self.press(key, modifiers)
                self.assertEqual(self.p.media.position(), expected)

    async def test_jump_buttons_in_the_player_and_full_screen(self):
        p = self.p
        for full in (False, True):
            if full:
                p.fullScreen()
                self.assertTrue(QTest.qWaitForWindowActive(p.full))
            for button, label, hint, position in (
                    (p.rewind, '−5 s', 'Back 5 seconds', 55000),
                    (p.rewindOne, '−1 s', 'Back 1 second (←)', 59000),
                    (p.forwardOne, '+1 s', 'Forward 1 second (→)', 61000),
                    (p.forward, '+5 s', 'Forward 5 seconds', 65000)):
                with self.subTest(full=full, button=label):
                    self.assertTrue(button.isVisible())
                    self.assertEqual((button.text(), button.toolTip(), button.accessibleName()), (label, hint, hint))
                    self.at(60000)
                    QTest.mouseClick(button, Qt.LeftButton)
                    self.assertEqual(p.media.position(), position)

    async def test_jump_controls_fit_the_offline_player_and_long_recordings(self):
        p = self.p
        cases = ((QSize(880, 620), 120000, 10000, '00:10 / 02:00'),
                 (QSize(1030, 672), 7320000, 3670000, '1:01:10 / 2:02:00'))
        for size, duration, position, elapsed in cases:
            with self.subTest(size=size):
                p.duration = duration
                self.at(position)
                self.view.resize(size)
                self.app.processEvents()
                self.assertEqual(self.view.size(), size)
                self.assertEqual(p.elapsed.text(), elapsed)
                self.assertGreaterEqual(p.elapsed.width(), p.elapsed.sizeHint().width())
                for button in (p.rewind, p.rewindOne, p.forwardOne, p.forward):
                    self.assertTrue(button.isVisible())
                    self.assertTrue(p.controls.rect().contains(button.geometry()))
                    self.assertGreaterEqual(button.width(), button.minimumSizeHint().width())

    async def test_space_and_speed_keys(self):
        p = self.p
        self.press(Qt.Key_Space)
        self.assertTrue(p.media.isPlaying())
        self.press(Qt.Key_Space)
        self.assertFalse(p.media.isPlaying())
        self.press(Qt.Key_C)
        self.assertEqual(p.media.rate, 1.5)
        self.press(Qt.Key_Z)
        self.assertEqual(p.media.rate, 1)
        self.press(Qt.Key_Z)
        self.assertEqual(p.media.rate, 1.5)
        for _ in range(9):
            self.press(Qt.Key_X)
        self.assertEqual(p.media.rate, 0.25)
        for _ in range(9):
            self.press(Qt.Key_C)
        self.assertEqual(p.media.rate, 2)

    async def test_keys_are_letters_while_a_note_is_written(self):
        p = self.p
        self.at(60000)
        p.edit()
        self.app.processEvents()
        p.editor.note.setFocus()
        for key in (Qt.Key_M, Qt.Key_F, Qt.Key_Space, Qt.Key_D):
            self.press(key, widget=p.editor.note)
        self.press(Qt.Key_Left, widget=p.editor.note)
        self.press(Qt.Key_Return, widget=p.editor.note)
        self.assertEqual(p.editor.note.toPlainText(), 'mf \nd')
        self.assertEqual(p.media.position(), 60000)
        self.assertFalse(p.audio.isMuted())
        self.assertFalse(p.media.isPlaying())
        self.assertIsNone(p.full)

    async def test_quick_jumps_wait_for_a_picture_and_only_the_last_is_kept(self):
        p = self.p
        self.at(60000)
        with patch.object(p.media, 'setPosition', wraps=p.media.setPosition) as moves:
            for _ in range(4):
                self.press(Qt.Key_Right)
            self.assertEqual([c.args[0] for c in moves.call_args_list], [61000])
            self.assertEqual(p.scrubber.position, 64000)
            self.assertIn('01:04', p.elapsed.text())
            # Playback going on does not move the bar back
            p.media.positionChanged.emit(61040)
            self.assertEqual(p.scrubber.position, 64000)
            self.show(60000)  # a picture from before the jump
            self.assertEqual(moves.call_count, 1)
            self.show(61000)
            self.assertEqual([c.args[0] for c in moves.call_args_list], [61000, 64000])
            self.show(64000)
            self.assertEqual(moves.call_count, 2)

    async def test_a_lost_picture_does_not_hold_the_keys(self):
        p = self.p
        p._landing.setInterval(1)
        self.at(60000)
        self.press(Qt.Key_Right)
        self.press(Qt.Key_Right)
        self.until(lambda: p.media.position() == 62000)

    async def test_dragging_the_bar(self):
        p, bar = self.p, self.p.scrubber
        self.at(0)
        p.media.play()
        with patch.object(p.media, 'setPosition', wraps=p.media.setPosition) as moves:
            send_mouse(bar, QEvent.MouseButtonPress, bar._x(30000))
            self.show(30000)
            for ms in (40000, 50000, 60000, 70000):
                send_mouse(bar, QEvent.MouseMove, bar._x(ms))
                self.assertAlmostEqual(bar.position, ms, delta=200)
            self.assertEqual(moves.call_count, 2)
            self.assertFalse(p.media.isPlaying())
            self.show(moves.call_args.args[0])
            self.assertEqual(moves.call_count, 3)
            self.assertAlmostEqual(moves.call_args.args[0], 70000, delta=200)
            send_mouse(bar, QEvent.MouseMove, bar._x(80000))
            send_mouse(bar, QEvent.MouseButtonRelease, bar._x(80000), buttons=Qt.NoButton)
            self.assertAlmostEqual(moves.call_args.args[0], 80000, delta=200)
        self.assertTrue(p.media.isPlaying())
        self.assertFalse(bar.held)
        p.media.pause()
        send_mouse(bar, QEvent.MouseButtonPress, bar._x(30000))
        send_mouse(bar, QEvent.MouseMove, bar._x(50000))
        send_mouse(bar, QEvent.MouseButtonRelease, bar._x(50000), buttons=Qt.NoButton)
        self.assertFalse(p.media.isPlaying())

    async def test_a_click_that_trembles_stays_on_its_marker(self):
        p, bar = self.p, self.p.scrubber
        ms = bar.points[0][1]
        send_mouse(bar, QEvent.MouseButtonPress, bar._x(ms) + 3, 13)
        send_mouse(bar, QEvent.MouseMove, bar._x(ms) + 5, 13)
        send_mouse(bar, QEvent.MouseButtonRelease, bar._x(ms) + 5, 13, buttons=Qt.NoButton)
        self.assertEqual(p.media.position(), ms)

    async def test_single_pictures(self):
        p = self.p
        self.at(60000)
        p.media.play()
        self.press(Qt.Key_F)
        self.assertFalse(p.media.isPlaying())
        self.assertEqual(p.media.position(), 60024)  # just over the border of the shown 20 ms
        self.show(60024)
        self.press(Qt.Key_D)
        self.assertEqual(p.media.position(), 60016)
        # Quick presses add up while the picture is awaited
        for _ in range(4):
            self.press(Qt.Key_F)
        self.press(Qt.Key_D)
        self.assertEqual(p.media.position(), 60016)
        self.show(60016)
        self.assertEqual(p.media.position(), 60070)
        # A step right after a jump starts from the new place
        self.show(60070)
        self.press(Qt.Key_Right)
        self.press(Qt.Key_F)
        self.assertEqual(p.media.position(), 61070)
        self.show(61070)
        self.assertEqual(p.media.position(), 61084)
        self.show(61084)
        self.press(Qt.Key_Right)
        self.press(Qt.Key_Right)
        self.press(Qt.Key_F)
        self.show(62084)
        self.show(63084)
        self.assertEqual(p.media.position(), 63104)
        self.at(20)
        self.press(Qt.Key_D)
        self.press(Qt.Key_D)
        self.show(16)
        self.assertEqual((p.media.position(), p._steps), (16, 0))

    async def test_single_pictures_of_different_length(self):
        p = self.p
        p.seek(60000)
        self.show(60000, 62000)  # a still part
        self.press(Qt.Key_F)
        self.assertEqual(p.media.position(), 62004)
        self.show(62000, 62016)
        self.press(Qt.Key_D)
        self.assertEqual(p.media.position(), 61996)
        self.show(60000, 62000)
        self.assertEqual(p._picture, (60000, 62000))

    async def test_single_pictures_over_a_gap(self):
        """In a file that names no end of a picture, Qt shows the next picture for a place without one"""
        p = self.p
        p.seek(60000)
        self.show(60000, 60016)
        self.press(Qt.Key_F)
        self.press(Qt.Key_F)
        self.show(62000, 62016)
        self.assertEqual(p.media.position(), 62020)  # the second step starts at the picture after the gap
        self.show(62016, 62032)
        self.press(Qt.Key_D)
        self.press(Qt.Key_D)
        self.show(62000, 62016)
        places = []
        while p._picture is None and p.media.position() > 60016 and len(places) < 30:
            places.append(p.media.position())
            self.show(62000, 62016)
        self.assertEqual(places[:4], [61996, 61980, 61964, 61946])
        self.assertLess(len(places), 15)
        self.show(59984, 60000)
        self.assertEqual(p._picture, (59984, 60000))
        # The next picture before a longer part without one is out of reach: the shown one stays
        self.at(70000)
        self.press(Qt.Key_D)
        for _ in range(30):
            if p._picture is None:
                self.show(70000)
        self.assertEqual((p._picture, p.media.position()), ((70000, 70020), 70001))
        # Playback ends the search
        self.at(62000)
        self.press(Qt.Key_D)
        self.press(Qt.Key_Space)
        self.show(62000)
        self.assertEqual((p.media.position(), p.media.isPlaying()), (61996, True))
        p.media.pause()
        # Nothing is before the first picture
        p.seek(0)
        p._landing.setInterval(1)
        self.show(500, 516)  # refused as one from before the jump, until no other comes
        self.assertIsNone(p._picture)
        self.until(lambda: p._picture == (500, 516))
        p._landing.setInterval(60000)
        self.press(Qt.Key_D)
        for _ in range(30):
            if p._picture is None:
                self.show(500, 516)
        self.assertEqual((p._picture, p.media.position()), ((500, 516), 0))

    async def test_a_step_back_during_playback(self):
        """One or two pictures of the playback still arrive after it, and are no sign of a gap"""
        p = self.p
        self.at(60000)
        p.media.play()
        self.press(Qt.Key_D)
        self.show(60020)
        self.show(60040)
        self.assertEqual((p.media.position(), p._picture), (59996, None))
        self.show(59980)
        self.assertEqual((p.media.position(), p._picture), (59996, (59980, 60000)))

    async def test_a_slow_jump_during_playback(self):
        """A picture from before the jump never counts as the one of the new place"""
        p = self.p
        self.at(60000)
        p.media.play()
        p.seek(20000)
        self.show(60020)
        self.show(60300)  # a slow computer leaves pictures out
        p._waited()
        self.assertEqual((p._picture, p._place()), (None, 20000))
        with patch.object(p.media, 'setPosition', wraps=p.media.setPosition) as moves:
            self.press(Qt.Key_Space)
        self.assertEqual(moves.mock_calls, [call(20000)])
        self.show(20000)
        self.assertEqual(p._picture, (20000, 20020))
        # A click on a note pauses before it jumps
        self.at(60000)
        p.media.play()
        p.media.pause()
        p.seek(30000)
        self.show(60020)
        self.show(60040)
        p._waited()
        self.assertIsNone(p._picture)
        self.press(Qt.Key_F)
        self.show(30000)
        self.assertEqual(p.media.position(), 30024)

    async def test_a_step_back_that_reaches_a_later_picture(self):
        """In some files Qt finds only key pictures"""
        p = self.p
        self.at(60000)
        self.press(Qt.Key_D)
        self.show(61500)
        self.assertEqual((p.media.position(), p._picture), (59976, None))
        self.show(58000)
        p._waited()
        self.assertEqual(p._picture, (58000, 58020))

    async def test_jumps_over_a_part_without_pictures(self):
        """The next picture is shown there, but each jump starts at the asked place"""
        p = self.p
        p._landing.setInterval(1)
        for place in (59000, 58000, 57000):
            p.seek(place + 1000)
            self.show(63000)
            self.until(lambda: p._picture == (63000, 63020))
            self.press(Qt.Key_Left)
            self.assertEqual(p.media.position(), place)

    async def test_a_pause_right_after_a_jump_asks_for_the_picture_again(self):
        p = self.p
        self.at(60000)
        p.media.play()
        self.press(Qt.Key_Right)
        with patch.object(p.media, 'setPosition', wraps=p.media.setPosition) as moves:
            self.press(Qt.Key_Space)
            self.assertEqual([c.args[0] for c in moves.call_args_list], [61000])
            self.assertFalse(p.media.isPlaying())
            self.show(61000)
            self.press(Qt.Key_Space)
            self.press(Qt.Key_Space)
            self.assertEqual(moves.call_count, 1)

    async def test_playback_goes_on_after_quick_single_pictures(self):
        p = self.p
        self.db.change(p.review.item, None, Note(30000, 'clip', end_ms=35000))
        p.refresh(self.db.review(p.review.item))
        event = p.review.markers(p.duration)[0]
        for name, action, place, end in (
                ('space', lambda: self.press(Qt.Key_Space), 60024, None), ('event', lambda: p.jump(event), 0, None),
                ('clips', p.reel.click, 30000, 35000), ('bar', lambda: p.seek(20000), 20000, None)):
            with self.subTest(name):
                p.media.pause()
                self.at(60000)
                for _ in range(3):
                    self.press(Qt.Key_F)
                action()
                self.show(p.media.position())
                self.assertEqual((p.media.position(), p.media.isPlaying(), p.clipEnd), (place, name != 'bar', end))
        # At the very end there is no next picture to wait for
        p.media.pause()
        self.at(119960)
        self.press(Qt.Key_F)
        self.press(Qt.Key_F)
        self.show(119990)
        self.assertEqual((p.media.position(), p._steps), (119984, 0))

    async def test_a_single_step_behind_the_last_picture_stays_on_it(self):
        p = self.p
        self.at(119900)
        self.press(Qt.Key_F)
        self.show(-1)  # the sound is longer than the video
        self.assertEqual(p.media.position(), 119910)
        self.show(119910)
        # Known now, the last picture is not left again, which would show black for a moment
        with patch.object(p.media, 'setPosition', wraps=p.media.setPosition) as moves:
            for _ in range(3):
                self.press(Qt.Key_F)
            moves.assert_not_called()
        self.press(Qt.Key_D)
        self.assertEqual(p.media.position(), 119896)
        # A picture behind it shows that there are more.
        # Quick steps over the end look for the last picture, here the one before 119960
        self.at(119925)
        self.at(119890)
        self.press(Qt.Key_F)
        for _ in range(7):
            self.press(Qt.Key_F)
        self.show(119910)
        for place in (119990, 119970, 119950):
            self.assertEqual(p.media.position(), place)
            self.show(119950 if place == 119950 else -1)
        self.assertEqual((p.media.position(), p._picture), (119950, (119940, 119960)))

    async def test_a_step_back_while_the_last_picture_is_looked_for(self):
        p = self.p
        self.at(119900)
        self.press(Qt.Key_F)
        self.press(Qt.Key_D)
        self.show(-1)
        self.assertEqual(p.media.position(), 119910)
        self.show(119910)
        self.show(119896)
        self.assertEqual((p.media.position(), p._picture), (119896, (119880, 119900)))
        # The same at the end of the playback
        p.media.play()
        p.media.end()
        self.press(Qt.Key_D)
        p.media.end()
        self.show(119600)
        self.assertEqual((p.media.position(), p._steps), (119596, 0))

    async def test_a_late_picture(self):
        """It arrives after the time a jump waits for it"""
        p = self.p
        p._landing.setInterval(1)
        self.at(10000)
        p.media.play()
        p.seek(100000)
        self.until(lambda: not p._landing.isActive())
        with patch.object(p.media, 'setPosition', wraps=p.media.setPosition) as moves:
            self.press(Qt.Key_Space)
            self.assertEqual([c.args[0] for c in moves.call_args_list], [100000])
            self.until(lambda: not p._landing.isActive())
            self.press(Qt.Key_F)
            self.assertEqual(moves.call_count, 1)
            self.show(100000)
            self.assertEqual(p.media.position(), 100024)

    async def test_a_jump_right_after_one_to_the_end(self):
        p = self.p
        self.at(60000)
        self.press(Qt.Key_Right, Qt.ShiftModifier)
        self.press(Qt.Key_Left)
        self.show(-1)
        self.assertEqual((p.media.position(), p.media.isPlaying()), (119000, False))
        self.show(119000)
        p.media.play()
        self.press(Qt.Key_Right)
        self.press(Qt.Key_Left, Qt.ControlModifier)
        p.media.end()
        self.assertEqual((p.media.position(), p.media.isPlaying()), (90000, True))
        # Without sound the end is reported after a paused jump too, and playback stays paused
        self.show(90000)
        self.press(Qt.Key_Space)
        for key, modifier in ((Qt.Key_Right, Qt.ShiftModifier), (Qt.Key_Right, Qt.NoModifier),
                              (Qt.Key_Left, Qt.NoModifier)):
            self.press(key, modifier)
        p.media.end()
        self.assertEqual((p.media.position(), p.media.isPlaying()), (119000, False))

    async def test_an_empty_picture_does_not_black_the_video(self):
        p, sink = self.p, self.p.surface.sink
        self.at(60000)
        last = sink.frame
        p.seek(120000)
        for place in (119800, 119600, 119200):  # the sound is much longer than the video
            self.show(-1)
            self.assertEqual((p.media.position(), sink.frame), (place, last))
        self.show(119200)
        self.assertEqual((p._picture, p._ended), ((119200, 119220), True))
        # Reported late, it does not replace a newer picture
        newer = sink.frame = media.FakeFrame(119220)
        sink.videoFrameChanged.emit(media.FakeFrame(-1))
        self.assertIs(sink.frame, newer)
        p.release()
        self.show(-1)
        self.assertFalse(sink.frame.isValid())
        self.assertIsNone(p._frame)

    async def test_the_empty_picture_of_an_earlier_jump(self):
        p = self.p
        self.at(60000)
        p.seek(120000)
        p.seek(30000)  # an event, right after the jump to the end
        self.show(-1)
        self.assertEqual((p.media.position(), p._ended), (30000, False))
        self.show(30000)
        self.assertEqual(p._picture, (30000, 30020))

    async def test_clips_that_end_with_the_recording(self):
        p = self.p
        for start in (100000, 110000):
            self.db.change(p.review.item, None, Note(start, 'clip', end_ms=120000))
        p.refresh(self.db.review(p.review.item))
        p.playClips()
        self.show(100000)
        p.media.end()
        self.assertEqual((p.media.position(), p.media.isPlaying(), p.clipEnd), (110000, True, 120000))
        self.show(110000)
        p.media.end()
        self.assertEqual((p.media.position(), p.media.isPlaying(), p.clipEnd), (119800, False, None))

    async def test_a_note_and_a_favorite_get_the_time_the_bar_shows(self):
        p = self.p
        made = []
        p.changeNote.disconnect()
        p.changeNote.connect(lambda before, note: made.append(note.position_ms))
        self.at(20000)
        for _ in range(4):
            self.press(Qt.Key_Right)
        self.assertEqual((p.media.position(), p.scrubber.position), (21000, 24000))
        self.press(Qt.Key_P)
        self.assertEqual(made, [24000])
        p.add.click()
        self.assertEqual(p.editor.start.text(), '00:24.000')

    async def test_a_favorite_after_a_pause_is_the_shown_picture(self):
        p = self.p
        made = []
        p.changeNote.disconnect()
        p.changeNote.connect(lambda before, note: made.append(note.position_ms))
        self.at(20000)
        self.press(Qt.Key_Space)
        self.show(20060)  # the position is reported only now and then
        self.press(Qt.Key_P)
        self.press(Qt.Key_Space)
        self.press(Qt.Key_P)
        self.assertEqual(made, [20000, 20061])

    async def test_keys_after_a_saved_note_a_moved_timing_and_a_click_beside_the_player(self):
        p = self.p

        def note():
            p.add.click()
            p.editor.tag.setText('vision')
            QTest.mouseClick(p.editor.save, Qt.LeftButton)

        def timing():
            button = next(b for b in p.sync.findChildren(QPushButton) if b.text() == '+1 s')
            button.setFocus()
            QTest.mouseClick(button, Qt.LeftButton)

        for action in (note, timing, lambda: QTest.mouseClick(self.view.viewport(), Qt.LeftButton, pos=QPoint(5, 5))):
            with self.subTest(action=action):
                action()
                await self.drain()
                before = p.volume.value()
                self.assertIs(self.app.focusWidget(), p)
                self.press(Qt.Key_Down, widget=self.app.focusWidget())
                self.assertEqual(p.volume.value(), before - 5)
        self.assertEqual((len(p.review.notes), p.review.shift_ms), (1, 1000))

    async def test_a_click_on_the_video_leaves_the_cursor_in_the_note(self):
        p = self.p
        p.add.click()
        p.editor.note.setFocus()
        QTest.mouseClick(p.surface, Qt.LeftButton)
        self.assertTrue(p.media.isPlaying())
        self.assertIs(self.app.focusWidget(), p.editor.note)
        p._cancelEdit()
        self.assertEqual(p.focusPolicy(), Qt.StrongFocus)

    async def test_volume_by_keys_wheel_and_slider(self):
        p = self.p
        self.assertEqual((p.volume.value(), p.audio.level), (100, 1))
        self.press(Qt.Key_Down)
        self.press(Qt.Key_Down)
        self.assertEqual(p.volume.value(), 90)
        self.assertLess(p.audio.level, 0.9)
        turn_wheel(p.surface, 120)
        self.assertEqual(p.volume.value(), 95)
        turn_wheel(p.surface, -60)
        self.assertEqual(p.volume.value(), 95)
        turn_wheel(p.surface, -60)
        self.assertEqual(p.volume.value(), 90)
        self.press(Qt.Key_M)
        self.assertTrue(p.audio.isMuted())
        p.volume.setValue(40)
        self.assertFalse(p.audio.isMuted())
        self.assertIn('40%', p.volume.toolTip())
        self.assertEqual(cfg.get(cfg.reviewVolume), 100)
        p._keepVolume.setInterval(1)
        self.press(Qt.Key_Up)
        self.until(lambda: cfg.get(cfg.reviewVolume) == 45)
        p._keepVolume.setInterval(60000)
        p.volume.setValue(40)
        self.view.hide()
        self.assertEqual(cfg.get(cfg.reviewVolume), 40)
        from app.view.review_player import ReviewPlayer
        again = ReviewPlayer()
        self.addCleanup(again.deleteLater)
        self.assertEqual(again.volume.value(), 40)
        self.assertEqual(again.audio.level, p.audio.level)

    async def test_mouse_on_the_video(self):
        p = self.p
        QTest.mouseClick(p.surface, Qt.LeftButton)
        self.assertTrue(p.media.isPlaying())
        QTest.mouseClick(p.surface, Qt.RightButton)
        self.assertTrue(p.media.isPlaying())
        self.double_click()
        self.assertIsNotNone(p.full)
        self.assertTrue(p.media.isPlaying())
        self.double_click()
        self.assertIsNone(p.full)
        self.assertTrue(p.media.isPlaying())
        # The end stays the end
        p.media.end()
        self.show(119800)
        self.double_click()
        self.assertIsNotNone(p.full)
        self.assertEqual((p.media.position(), p.media.isPlaying()), (119800, False))
        self.press(Qt.Key_Space, widget=p.full)
        self.assertEqual((p.media.position(), p.media.isPlaying()), (0, True))

    def double_click(self):
        for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick,
                     QEvent.MouseButtonRelease):
            send_mouse(self.p.surface, kind, 20,
                       buttons=Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton)

    async def test_repeated_part(self):
        p = self.p
        self.press(Qt.Key_Backslash)
        self.press(Qt.Key_BracketRight)  # the end is the start: nothing to repeat
        self.assertFalse(p.looping)
        self.at(20000)
        self.press(Qt.Key_BracketLeft)
        self.assertEqual(p.scrubber.loop, (20000, 20000))
        self.at(30000)
        self.press(Qt.Key_BracketRight)
        self.assertEqual((p.media.position(), p.scrubber.loop), (20000, (20000, 30000)))
        p.media.play()
        p.media.setPosition(29990)
        p.media.setPosition(30010)
        self.assertEqual(p.media.position(), 20000)
        # A place outside it plays on
        self.at(50000)
        p.media.setPosition(50040)
        self.assertEqual(p.media.position(), 50040)
        self.at(25000)
        self.press(Qt.Key_Backslash)
        self.assertIsNone(p.scrubber.loop)
        p.media.setPosition(30010)
        self.assertEqual(p.media.position(), 30010)
        # Switched on behind the part, it plays on; inside, it repeats
        p.media.setPosition(50000)
        self.press(Qt.Key_Backslash)
        p.media.setPosition(50040)
        self.assertEqual(p.media.position(), 50040)
        self.press(Qt.Key_Backslash)
        p.media.setPosition(29990)
        self.press(Qt.Key_Backslash)
        p.media.setPosition(30010)
        self.assertEqual(p.media.position(), 20000)
        self.at(110000)
        self.press(Qt.Key_BracketLeft)  # behind the old end
        self.assertEqual((p.loop, p.looping), ([110000, None], False))
        p.media.setPosition(120000)
        self.press(Qt.Key_BracketRight)
        p.media.play()
        p.media.stop()
        p.media.mediaStatusChanged.emit(p.media.MediaStatus.EndOfMedia)
        self.assertEqual((p.media.position(), p.media.isPlaying()), (110000, True))
        p.release()
        self.assertEqual((p.loop, p.looping, p.scrubber.loop), ([None, None], False, None))

    async def test_the_end_keeps_a_picture_and_space_starts_again(self):
        p = self.p
        paused = p.media.PlaybackState.PausedState
        p.media.play()
        p.media.end()
        self.assertEqual((p.media.position(), p.media.playbackState()), (119800, paused))
        # No picture there: the sound is longer than the video
        p.media.end()
        self.assertEqual(p.media.position(), 119600)
        self.show(119600)
        self.press(Qt.Key_Space)
        self.assertEqual((p.media.position(), p.media.isPlaying()), (0, True))
        p.media.end()
        self.assertEqual(p.media.position(), 119800)
        self.show(119800)
        self.press(Qt.Key_Left)
        self.assertEqual(p.media.position(), 118800)
        self.press(Qt.Key_Space)
        self.assertEqual((p.media.position(), p.media.isPlaying()), (118800, True))
        self.show(118800)
        # The same before the picture at the end arrived
        p.media.end()
        self.press(Qt.Key_Left)
        self.press(Qt.Key_Space)
        self.show(119800)
        self.assertEqual((p.media.position(), p.media.isPlaying()), (118800, True))
        self.show(118800)
        p.media.pause()
        self.press(Qt.Key_Right, Qt.ShiftModifier)
        self.assertEqual(p.media.position(), 120000)
        self.show(-1)
        self.assertEqual((p.media.position(), p.media.playbackState()), (119800, paused))
        # A video without any picture is not searched for ever
        with patch.object(p.media, 'setPosition', wraps=p.media.setPosition) as moves:
            for _ in range(50):
                p.media.mediaStatusChanged.emit(p.media.MediaStatus.EndOfMedia)
            self.assertLess(moves.call_count, 15)

    async def test_next_and_previous_marker(self):
        p = self.p
        item = p.review.item
        for ms in (40000, 80000):
            self.db.change(item, None, Note(ms, str(ms)))
        p.refresh(self.db.review(item))
        event = max(0, p.review.markers(p.duration)[0].video_ms - LEAD)
        self.at(event)
        p.media.play()
        self.press(Qt.Key_PageDown, Qt.ShiftModifier)
        self.assertEqual((p.media.position(), p.media.isPlaying()), (40000, True))
        self.press(Qt.Key_PageDown, Qt.ShiftModifier)
        self.press(Qt.Key_PageDown, Qt.ShiftModifier)
        self.assertEqual(p.media.position(), 80000)
        p.media.pause()
        p.media.setPosition(81000)
        self.press(Qt.Key_PageUp, Qt.ShiftModifier)
        self.assertEqual((p.media.position(), p.media.isPlaying()), (40000, False))
        self.press(Qt.Key_PageUp, Qt.ShiftModifier)
        self.assertEqual(p.media.position(), event)

    async def test_a_clicked_event_leaves_the_keys_to_the_player(self):
        p = self.p
        row = p.list.visualItemRect(p.list.item(0)).center()
        QTest.mouseClick(p.list.viewport(), Qt.LeftButton, pos=row)
        self.assertIs(self.app.focusWidget(), p)
        self.press(Qt.Key_Down)
        self.assertEqual(p.volume.value(), 95)
        # Reached with Tab it keeps its own keys
        p.list.setFocus(Qt.TabFocusReason)
        self.press(Qt.Key_Down, widget=p.list)
        self.assertEqual(p.volume.value(), 95)
        p.media.pause()
        self.press(Qt.Key_Return, widget=p.list)
        self.assertTrue(p.media.isPlaying())
        self.assertIsNone(p.full)
        self.press(Qt.Key_Space, widget=p.list)
        self.assertFalse(p.media.isPlaying())

    async def test_full_screen_and_back(self):
        p = self.p
        for leave in (lambda full: self.press(Qt.Key_Escape, widget=full),
                      lambda full: self.press(Qt.Key_Return, widget=full), lambda full: p.whole.click(),
                      lambda full: full.close(), lambda full: signalBus.recordingContext.emit('GameStart', None),
                      lambda full: self.view.hide()):
            with self.subTest(leave=leave):
                self.view.show()
                self.view.activateWindow()
                self.assertTrue(QTest.qWaitForWindowActive(self.view))
                self.press(Qt.Key_Return)
                full = p.full
                self.assertTrue(QTest.qWaitForWindowActive(full))
                self.assertTrue(full.isFullScreen())
                self.assertIs(p.surface.window(), full)
                self.assertIs(p.controls.window(), full.bar)
                self.assertTrue(full.bar.isVisible())
                self.at(60000)
                self.press(Qt.Key_Right, widget=full)
                self.assertEqual(p.media.position(), 61000)
                self.show(61000)
                self.press(Qt.Key_Left, widget=full)
                self.assertEqual(p.media.position(), 60000)
                leave(full)
                self.assertIsNone(p.full)
                self.assertFalse(full.isVisible())
                self.assertFalse(full.bar.isVisible())
                self.assertIs(p.video.currentWidget(), p.surface)
                self.assertIs(p.left.itemAt(1).widget(), p.controls)
                self.assertIs(p.controls.window(), self.view)
                self.app.sendPostedEvents(full, QEvent.DeferredDelete)
                self.view.show()
                self.assertTrue(p.surface.isVisible() and p.controls.isVisible())

    async def test_a_note_or_another_account_leaves_the_full_screen(self):
        p = self.p
        p.fullScreen()
        # Hiding the main window to the tray closes it as the last visible window
        self.assertFalse(p.full.testAttribute(Qt.WA_QuitOnClose))
        self.assertEqual(p.message.text(), '')
        self.assertEqual(p.whole.accessibleName(), p.whole.toolTip())
        p.edit()
        self.assertIsNone(p.full)
        p._cancelEdit()
        p.fullScreen()
        p.release()
        self.assertIsNone(p.full)

    async def test_the_focus_comes_back_only_from_an_active_full_screen(self):
        p = self.p
        for active in (True, False):
            with self.subTest(active=active):
                p.fullScreen()
                with (patch.object(p.full, 'isActiveWindow', return_value=active), patch.object(p, 'setFocus') as focus,
                      patch.object(self.view, 'activateWindow') as activate):
                    p.leaveFullScreen()
                self.assertEqual((focus.called, activate.called), (active, active))

    async def test_a_held_enter_switches_once(self):
        p = self.p
        p.fullScreen()
        for shortcuts in (p._pageShortcuts, p._shortcuts):
            enter = [s for s in shortcuts if s.key() in (QKeySequence(Qt.Key_Return), QKeySequence(Qt.Key_Enter))]
            self.assertEqual([s.autoRepeat() for s in enter], [False, False])

    async def test_windows_sizes_the_full_screen_while_it_is_built(self):
        class Video(QWidget):
            """On Windows the native video makes its new window native at once, which sends that window a size"""

            def event(self, event):
                if event.type() == QEvent.ParentChange and self.parent() is not None:
                    self.window().resizeEvent(QResizeEvent(QSize(640, 480), QSize()))
                return super().event(event)

        full = review_screen.FullScreen(Video(), QWidget(), self.p.screen())
        self.addCleanup(self.app.sendPostedEvents, full, QEvent.DeferredDelete)
        self.addCleanup(full.deleteLater)
        self.assertEqual(full.geometry(), self.p.screen().geometry())
        self.assertTrue(full.geometry().contains(full.bar.geometry()))

    async def test_tooltips_after_the_full_screen(self):
        p = self.p
        hint = p.sound.findChild(ToolTipFilter)
        hint.setToolTipDelay(0)

        def hover():
            self.app.sendEvent(p.sound, QEvent(QEvent.Leave))
            point = QPointF(5, 5)
            self.app.sendEvent(p.sound, QEnterEvent(point, point, point))
            self.until(lambda: hint._tooltip is not None and hint._tooltip.isVisible())
            self.assertIs(hint._tooltip.parent(), p.sound.window())

        hover()
        p.fullScreen()
        full = p.full
        hover()
        p.leaveFullScreen()
        self.app.sendPostedEvents(full, QEvent.DeferredDelete)
        self.assertFalse(isValid(full))
        hover()

    async def test_a_shown_tooltip_follows_the_volume(self):
        p = self.p
        hint = p.volume.findChild(ToolTipFilter)
        hint.setToolTipDelay(0)
        point = QPointF(5, 5)
        self.app.sendEvent(p.volume, QEnterEvent(point, point, point))
        self.until(lambda: hint._tooltip is not None and hint._tooltip.isVisible())
        p._louder(-5)
        self.assertIn('95%', hint._tooltip.text())

    async def test_full_screen_controls_hide_and_come_back(self):
        p = self.p
        p.fullScreen()
        full = p.full
        self.assertTrue(p.list.isVisible())
        with patch.object(review_screen, 'QCursor') as cursor, patch.object(review_screen.time, 'monotonic') as clock:
            cursor.pos.return_value = QPoint(5, 5)
            clock.return_value = 100
            full._look()
            clock.return_value = 102
            full._look()
            self.assertTrue(full.bar.isVisible())
            clock.return_value = 103
            full._look()
            self.assertFalse(full.bar.isVisible())
            self.assertEqual(full.cursor().shape(), Qt.BlankCursor)
            cursor.pos.return_value = QPoint(6, 5)
            full._look()
            self.assertTrue(full.bar.isVisible())
            self.assertNotEqual(full.cursor().shape(), Qt.BlankCursor)
            # The bar stays while the pointer is on it
            cursor.pos.return_value = full.bar.geometry().center()
            full._look()
            clock.return_value = 200
            full._look()
            self.assertTrue(full.bar.isVisible())
            cursor.pos.return_value = QPoint(5, 5)
            full._look()
            clock.return_value = 300
            full._look()
            self.assertFalse(full.bar.isVisible())
            self.press(Qt.Key_Down, widget=full)
            self.assertTrue(full.bar.isVisible())
            # It stays while a button is held or the speed list is open
            clock.return_value = 400
            with patch.object(review_screen.QApplication, 'mouseButtons', return_value=Qt.LeftButton):
                full._look()
            with patch.object(review_screen.QApplication, 'activePopupWidget', return_value=p.speed):
                full._look()
            self.assertTrue(full.bar.isVisible())
            full._look()
            self.assertFalse(full.bar.isVisible())
            turn_wheel(p.surface, 120)
            self.assertTrue(full.bar.isVisible())
            # A pointer that moves on another screen or over another window does not bring it back
            clock.return_value = 500
            for place, front in ((QPoint(full.geometry().right() + 200, 300), None), (QPoint(300, 300), self.view)):
                cursor.pos.return_value = place
                with patch.object(review_screen.QApplication, 'topLevelAt', return_value=front):
                    full._look()
                self.assertFalse(full.bar.isVisible())
        p.leaveFullScreen()

    async def test_no_full_screen_without_a_playable_video(self):
        p = self.p
        p.fullScreen()
        p.media.errorOccurred.emit()
        self.assertIsNone(p.full)
        self.assertIs(p.video.currentWidget(), p.message)
        p.fullScreen()
        self.assertIsNone(p.full)
        self.double_click()
        self.assertIsNone(p.full)


# The inherited tests of the media library run in their own module
for name in list(vars(media.MediaTests)):
    if name.startswith('test_'):
        setattr(PlayerTests, name, None)

if __name__ == '__main__':
    unittest.main()
