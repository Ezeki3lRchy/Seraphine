"""The account list on the Start page: real widgets, made-up accounts, no client and no switch."""
import asyncio
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app.common.signals import signalBus
from app.lol import account_switch, accounts
from app.lol.account_switch import SwitchError, SwitchStopped
from app.lol.accounts import AccountStore, Login
from app.view import account_panel as view
from app.view import start_interface
from tests.layout_case import LOCALES, PAGE_WIDTH, LayoutTestCase
from tests.test_accounts import FIRST, SECOND, fakeProtection


class FakeSwitch:
    """Blocks in its worker thread until the test lets it end."""
    last = None

    def __init__(self, store, client, report):
        self.report, self.stopped = report, False
        self.go, self.outcome, self.entry = threading.Event(), None, None
        FakeSwitch.last = self

    def run(self, entry):
        self.entry = entry
        self.report(account_switch.SIGNING)
        if not self.go.wait(10):
            raise RuntimeError("never let go")
        if self.stopped:
            raise SwitchStopped()
        if self.outcome:
            raise self.outcome

    def stop(self):
        self.stopped = True
        self.go.set()


async def until(check):
    async with asyncio.timeout(10):
        while not check():
            await asyncio.sleep(0.01)


class AccountPanelTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise RuntimeError("run with QT_QPA_PLATFORM=offscreen")

    def setUp(self):
        self.protection = fakeProtection(self)
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = AccountStore(self.folder)
        self.one = self.store.add(Login("one", "secret"))
        self.two = self.store.add(puuid=SECOND, name="Second", tag="NA1")
        self.enterContext(patch.object(account_switch, "AccountSwitch", FakeSwitch))
        self.bar = self.enterContext(patch.object(view, "InfoBar"))
        self.logger = self.enterContext(patch.object(view, "logger"))
        self.window = QWidget()
        self.panel = view.AccountPanel(self.store, self.window)
        self.window.resize(900, 700)
        self.window.show()
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)

    def row(self, entry):
        return next(row for row in self.panel.rows if row.entryId == entry)

    def names(self):
        return [row.nameText.fullText for row in self.panel.rows]

    async def test_last_used_refresh_reads_once_and_reuses_unchanged_rows(self):
        for i in range(3):
            self.store.add(Login("saved" + str(i), "synthetic"))
        with patch.object(self.store, "_load", wraps=self.store._load) as load:
            self.panel.rebuild()
            self.assertEqual(load.call_count, 1)
        before = self.panel.rows[:]
        self.store.used(self.one, now=12345678)
        with (patch.object(self.store, "_load", wraps=self.store._load) as load,
              patch.object(accounts, "_unseal", side_effect=AssertionError("unnecessary decryption"))):
            self.panel.rebuild()
            self.assertEqual(load.call_count, 1)
        self.assertEqual(before, self.panel.rows)
        self.assertEqual(self.row(self.one).entry["lastUsed"], 12345678)
        self.assertEqual(self.names()[0], "one")

    async def test_reused_row_updates_identity_rank_and_newly_cached_icon(self):
        row = self.row(self.one)
        self.store.identify(self.one, FIRST, "First", "AB")
        self.store.refresh(FIRST, icon=42, rank=("GOLD", "II", 45))
        with patch.object(view, "profileIconPath", return_value=None):
            self.panel.rebuild()
        self.assertIs(row, self.row(self.one))
        self.assertEqual(row.nameText.fullText, "First#AB")
        self.assertEqual(row.rankLabel.text(), "Gold II 45 LP")
        with (patch.object(view, "profileIconPath", return_value="available.jpg"),
              patch.object(row.icon, "setIcon") as replace):
            self.panel.rebuild()
            replace.assert_called_once_with("available.jpg")
        self.store.setLogin(self.one, Login("another", "synthetic"))
        self.panel.rebuild()
        self.assertEqual(row.nameText.fullText, "another")
        self.assertEqual(row.rankLabel.text(), "")

    async def test_success_notifies_discovery_once_and_cancel_does_not(self):
        opened = []
        self.panel.leagueOpened.connect(lambda: opened.append(True))
        for stop in (True, False):
            self.row(self.one).button.click()
            await until(self.panel.isBusy)
            if stop:
                self.row(self.one).stopButton.click()
            else:
                FakeSwitch.last.go.set()
            await until(lambda: not self.panel.isBusy())
            self.assertEqual(len(opened), int(not stop))

    async def test_login_reports_only_stages_for_performance_measurement(self):
        with patch.object(view.perf_log, 'accountStep') as measure:
            self.row(self.one).button.click()
            await until(lambda: self.row(self.one).stateText.fullText == "Signing in...")
            FakeSwitch.last.go.set()
            await until(lambda: not self.panel.isBusy())
            self.assertEqual([call.args for call in measure.call_args_list],
                             [('click',), ('signing',), ('opened',)])
            measure.reset_mock()
            self.row(self.one).button.click()
            await until(lambda: self.row(self.one).stateText.fullText == "Signing in...")
            self.row(self.one).stopButton.click()
            await until(lambda: not self.panel.isBusy())
            self.assertEqual([call.args for call in measure.call_args_list],
                             [('click',), ('signing',), ('cancelled',)])

    async def test_late_stage_during_cancellation_leaves_cancel_disabled(self):
        self.row(self.one).button.click()
        await until(self.panel.isBusy)
        self.row(self.one).stopButton.click()
        self.panel._onStage(FakeSwitch.last, account_switch.LEAGUE)
        self.assertFalse(self.row(self.one).stopButton.isEnabled())
        await until(lambda: not self.panel.isBusy())

    async def test_cancelling_the_slot_keeps_other_logins_locked_until_the_worker_exits(self):
        started, release = threading.Event(), threading.Event()

        def worker(switch, entry):
            started.set()
            if not release.wait(10):
                raise AssertionError("worker never released")
            raise SwitchStopped()

        with patch.object(FakeSwitch, "run", worker):
            task = self.panel.logIn(self.one)
            await until(started.is_set)
            first = FakeSwitch.last
            try:
                for _ in range(2):
                    task.cancel()
                    await asyncio.sleep(0)
                    self.assertTrue(first.stopped)
                    self.assertTrue(self.panel.isBusy())
                    self.assertFalse(task.done())
                await self.panel.logIn(self.two)
                self.assertIs(FakeSwitch.last, first)
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
            self.assertTrue(task.cancelled())
            self.assertFalse(self.panel.isBusy())

    async def test_a_switch_shows_its_steps_and_locks_the_rest(self):
        busy = []
        self.panel.busyChanged.connect(busy.append)
        first_state = []
        self.panel.busyChanged.connect(lambda active: first_state.append(self.row(self.one).stateText.fullText))
        self.row(self.one).button.click()
        await until(lambda: self.row(self.one).stateText.fullText == "Signing in...")
        self.assertEqual(FakeSwitch.last.entry, self.one)
        self.assertTrue(self.row(self.one).stopButton.isVisible())
        self.assertFalse(self.row(self.one).button.isVisible())
        self.assertFalse(self.row(self.two).button.isEnabled())
        self.assertFalse(self.row(self.two).menuButton.isEnabled())
        self.assertFalse(self.panel.addButton.isEnabled())
        first = FakeSwitch.last
        await self.panel.logIn(self.two)  # a second one does not start
        self.assertIs(FakeSwitch.last, first)
        # a new name from the client does not rebuild the list under the Cancel button
        row = self.row(self.one)
        signalBus.accountsChanged.emit()
        self.assertIs(self.row(self.one), row)
        self.store.identify(self.one, FIRST, "First", "EUW")
        first.go.set()
        await until(lambda: not self.panel.isBusy())
        self.assertEqual(self.names(), ["First#EUW", "Second#NA1"])
        self.assertTrue(self.row(self.two).button.isEnabled() and self.panel.addButton.isEnabled())
        self.assertEqual(busy, [True, False])
        self.assertEqual(first_state[0], "Checking the client...")
        self.bar.error.assert_not_called()

    async def test_cancel(self):
        self.row(self.one).button.click()
        await until(lambda: self.panel.isBusy() and FakeSwitch.last.entry == self.one)
        self.row(self.one).stopButton.click()
        self.assertFalse(self.row(self.one).stopButton.isEnabled())
        await until(lambda: not self.panel.isBusy())
        self.assertTrue(FakeSwitch.last.stopped)
        self.bar.error.assert_not_called()

    async def doubleClick(self, entry):
        """Both clicks go to whatever button is at that place of the row."""
        row = self.row(entry)
        self.app.processEvents()
        shown = row.button if row.button.isVisible() else row.stopButton
        place = shown.mapTo(self.window, shown.rect().center())
        for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
                     QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease):
            await asyncio.sleep(0.05)
            self.app.processEvents()
            target = self.window.childAt(place)
            button = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
            self.app.sendEvent(target, QMouseEvent(
                kind, QPointF(target.mapFrom(self.window, place)),
                QPointF(self.window.mapToGlobal(place)), Qt.LeftButton, button, Qt.NoModifier))

    async def test_a_double_click_does_not_press_the_button_that_takes_its_place(self):
        await self.doubleClick(self.one)
        await until(lambda: self.panel.isBusy() and FakeSwitch.last.entry == self.one)
        self.assertFalse(FakeSwitch.last.stopped)
        first = FakeSwitch.last
        await self.doubleClick(self.one)
        await until(lambda: not self.panel.isBusy())
        self.assertTrue(first.stopped)
        self.assertIs(FakeSwitch.last, first)

    async def test_a_list_that_cannot_be_read_or_saved(self):
        with patch.object(self.store, "entries", side_effect=PermissionError):
            late = view.AccountPanel(self.store, self.window)  # as when the app starts
            late.show()
            self.assertEqual(late.rows, [])
            self.assertEqual(late.emptyLabel.text(), late.errorText("list"))
            self.panel.rebuild()
            self.assertEqual(self.names(), ["one", "Second#NA1"])  # as it was read last
            self.panel.editLogin(self.one)
            self.bar.error.assert_called_once()
        signalBus.recordingOwnerChanged.emit(None)  # each reads it again
        self.assertEqual(len(late.rows), 2)
        self.assertFalse(late.isUnreadable or self.panel.isUnreadable)
        self.bar.reset_mock()
        with patch.object(self.store, "remove", side_effect=PermissionError), \
                patch.object(view.MessageBox, "exec", return_value=True):
            self.panel.removeAccount(self.one)
        self.assertEqual(self.bar.error.call_args.kwargs["content"], self.panel.errorText("list"))
        self.assertEqual(len(self.panel.rows), 2)
        # changed, but the list cannot be read afterwards
        self.bar.reset_mock()
        with patch.object(self.store, "entries", side_effect=PermissionError), \
                patch.object(self.store, "remove"), \
                patch.object(view.MessageBox, "exec", return_value=True):
            self.panel.removeAccount(self.one)
        self.bar.error.assert_called_once()
        self.assertEqual(self.bar.error.call_args.kwargs["content"], self.panel.errorText("list"))
        # a second Seraphine window removed it meanwhile
        AccountStore(self.folder).remove(self.one)
        with self.answering(lambda box: (box.nameEdit.setText("n"), box.passwordEdit.setText("p"))):
            self.panel.editLogin(self.one)
        self.assertEqual(self.bar.error.call_args.kwargs["content"], self.panel.errorText("gone"))
        self.assertEqual(self.names(), ["Second#NA1"])

    async def test_the_list_stays_where_it_is_during_a_switch(self):
        for n in range(4):
            self.store.add(Login(f"more{n}", "x"))
        self.panel.rebuild()
        self.window.resize(900, 300)
        self.panel.resize(view.PANEL_WIDTH, 260)
        self.window.activateWindow()
        bar = self.panel.scrollArea.verticalScrollBar()
        for index in (0, 5):
            self.app.processEvents()
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum() if index else 0)
            place, row = bar.value(), self.panel.rows[index]
            row.button.setFocus()  # as a click does
            QTest.keyClick(row.button, Qt.Key_Space)
            await until(lambda: self.panel.isBusy() and FakeSwitch.last.entry == row.entryId)
            self.app.processEvents()
            self.assertEqual(bar.value(), place)
            # a second press of Space does not cancel; Cancel is the next stop of Tab
            QTest.keyClick(self.app.focusWidget(), Qt.Key_Space)
            self.assertFalse(FakeSwitch.last.stopped)
            QTest.keyClick(self.app.focusWidget(), Qt.Key_Tab)
            self.assertTrue(row.stopButton.hasFocus())
            QTest.keyClick(row.stopButton, Qt.Key_Space)
            await until(lambda: not self.panel.isBusy())
            for _ in range(3):
                self.app.processEvents()
            self.assertEqual(bar.value(), place)

    async def test_an_error_is_told_and_logged_by_its_code(self):
        for code in ("busy", "league"):
            self.bar.reset_mock()
            self.row(self.one).button.click()
            await until(lambda: self.panel.isBusy() and FakeSwitch.last.entry == self.one)
            FakeSwitch.last.outcome = SwitchError(code)
            FakeSwitch.last.go.set()
            await until(lambda: not self.panel.isBusy())
            self.assertEqual(self.bar.error.call_args.kwargs["content"], self.panel.errorText(code))
        self.assertNotIn(self.one, str(self.logger.mock_calls))

    async def test_who_is_signed_in(self):
        signalBus.recordingOwnerChanged.emit({"puuid": SECOND})
        self.assertFalse(self.row(self.two).button.isEnabled())
        self.assertEqual(self.row(self.two).stateText.fullText, "Signed in now")
        self.assertTrue(self.row(self.one).button.isEnabled())
        signalBus.recordingOwnerChanged.emit(None)
        self.assertTrue(self.row(self.two).button.isEnabled())

    async def test_taking_the_account_that_is_signed_in(self):
        for account, names in ((None, ["one", "Second#NA1"]),
                               ((SECOND, "Second", "NA1"), ["one", "Second#NA1"]),
                               ((FIRST, "First", "EUW"), ["one", "Second#NA1", "First#EUW"])):
            with patch.object(view, "_signedInAccount", return_value=account):
                await self.panel.addSignedIn()
            self.assertEqual(self.names(), names)
        self.bar.warning.assert_called_once()
        self.bar.error.assert_called_once()
        self.assertTrue(self.panel.addButton.isEnabled())

    def answering(self, fill):
        """Every AccountBox is filled in by `fill` and saved when that is possible"""
        def answer(box):
            fill(box)
            return box.yesButton.isEnabled()

        return patch.object(view.AccountBox, "exec", answer)

    async def test_adding_editing_and_removing(self):
        with self.answering(lambda box: box.nameEdit.setText(" three ")):
            self.panel.addLogin()  # no password: Save cannot be pressed
        self.assertEqual(len(self.panel.rows), 2)

        def new(box):
            box.nameEdit.setText(" three ")
            box.passwordEdit.setText(" p ")

        with self.answering(new):
            self.panel.addLogin()
            self.assertEqual(self.names(), ["one", "Second#NA1", "three"])
            self.assertEqual(self.store.login(self.panel.rows[2].entryId).password, " p ")
            self.panel.addLogin()  # the same name again
            self.assertEqual(self.bar.error.call_args.kwargs["content"],
                             self.panel.errorText("same-name"))
        shown = []

        def rename(box):
            self.assertEqual(box.titleLabel.text(), "Edit account")
            shown.append((box.nameEdit.text(), box.passwordEdit.text(),
                          box.passwordEdit.placeholderText()))
            box.nameEdit.setText("uno")

        with self.answering(rename):
            self.panel.editLogin(self.one)
            saved = self.store.login(self.one)
            self.assertEqual((saved.username, saved.password), ("uno", "secret"))
            self.assertNotIn("secret", str(shown))
            # one that this Windows user cannot read has to be entered whole
            self.protection.user = b"other"
            self.panel.editLogin(self.one)
            self.assertEqual(shown[-1], ("", "", ""))
        # no dialog stays behind with what was typed into it
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertEqual(self.window.findChildren(view.AccountBox), [])
        with patch.object(view.MessageBox, "exec", return_value=False):
            self.panel.removeAccount(self.one)
            self.assertIsNotNone(self.store.find(self.one))
        with patch.object(view.MessageBox, "exec", return_value=True):
            self.panel.removeAccount(self.one)
        self.assertIsNone(self.store.find(self.one))
        self.assertEqual(len(self.panel.rows), 2)

    async def test_the_password_is_shown_as_dots(self):
        box = view.AccountBox("one", True, isNew=False, parent=self.window)
        self.addCleanup(box.deleteLater)
        self.assertFalse(box.passwordEdit.isPasswordVisible())
        self.assertTrue(box.yesButton.isEnabled())
        box.nameEdit.setText(" ")
        self.assertFalse(box.yesButton.isEnabled())

    async def test_every_code_and_stage_has_a_text(self):
        for code in ("gone", "busy", "missing", "silent", "close", "file", "start", "client",
                     "sign-in", "other-account", "unconfirmed", "same-account", "list", "league", "full",
                     "same-name"):
            self.assertTrue(self.panel.errorText(code))
        for stage in (account_switch.CHECKING, account_switch.IDENTIFYING,
                      account_switch.CLOSING, account_switch.STARTING, account_switch.FILLING,
                      account_switch.SIGNING, account_switch.CHECK, account_switch.MANUAL,
                      account_switch.LEAGUE):
            self.assertTrue(self.panel.stageText(stage))


class AccountPanelLayoutTests(LayoutTestCase):
    def test_every_text_fits_in_every_language(self):
        fakeProtection(self)
        store = AccountStore(self.enterContext(tempfile.TemporaryDirectory()))
        for n in range(accounts.MAX_ACCOUNTS):
            entry = store.add(Login(f"user{n}", "x"))
            store.identify(entry, FIRST[:-2] + f"{n:02}", "夜雨 Borealis Aurora", "12345")
            store.refresh(FIRST[:-2] + f"{n:02}", rank=("GRANDMASTER", "NA", 1234))
        for locale in LOCALES:
            with self.subTest(locale=locale), self.translated(locale):
                page = QWidget()
                page.setMinimumWidth(PAGE_WIDTH)
                panel = view.AccountPanel(store, page)
                self.show(page, PAGE_WIDTH)
                panel.adjustSize()
                self.app.processEvents()
                row = panel.rows[0]
                for stage in (None, account_switch.CHECKING, account_switch.IDENTIFYING,
                              account_switch.CLOSING, account_switch.STARTING,
                              account_switch.FILLING, account_switch.SIGNING, account_switch.CHECK,
                              account_switch.MANUAL, account_switch.LEAGUE):
                    panel.switching = row.entryId if stage else None
                    panel._showStates(stage)
                    self.app.processEvents()
                    self.assertEqual(row.stateLabel.text(), row.stateText.fullText)
                    self.assertGreaterEqual(row.rankLabel.width() if not stage else 999,
                                            row.rankLabel.sizeHint().width() if not stage else 0)
                self.assertEqual(panel.scrollArea.height(), 5 * 52 + 4 * 6)
                self.assertGreaterEqual(panel.settingsLink.width(),
                                        panel.settingsLink.sizeHint().width())


    def test_the_start_page_reaches_every_account_in_a_low_window(self):
        fakeProtection(self)
        store = AccountStore(self.enterContext(tempfile.TemporaryDirectory()))
        for n in range(view.SHOWN_ROWS):
            store.add(Login(f"user{n}", "x"))
        with patch.object(accounts, "store", store), \
                patch.object(view.AccountPanel, "isSupported", return_value=True):
            page = start_interface.StartInterface()
        self.show(page, PAGE_WIDTH)
        # the page of a 1280x720 window, then with Windows' or our own zoom on a 1080p screen
        for height in (672, 624, 521, 468):
            with self.subTest(height=height):
                page.resize(PAGE_WIDTH, height)
                self.app.processEvents()
                panel = page.accountPanel
                area, link = panel.scrollArea, panel.settingsLink
                hidden = area.widget().height() - area.viewport().height()
                self.assertEqual(area.verticalScrollBar().maximum(), max(0, hidden))
                self.assertGreaterEqual(area.height(), 2 * view.ROW_HEIGHT + view.ROW_SPACING)
                self.assertLessEqual(area.geometry().bottom(), link.geometry().top())
                self.assertLessEqual(link.mapTo(page, link.rect().bottomLeft()).y(), height)
                if height == 672:
                    self.assertEqual(hidden, 0)


if __name__ == "__main__":
    unittest.main()
