"""The steps of a switch with a stand-in client, a stand-in login page and a clock of its own."""
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.lol import account_switch as flow
from app.lol import riot_login_form as form
from app.lol.account_switch import AccountSwitch, SwitchError, SwitchStopped
from app.lol.accounts import AccountStore, Login
from app.lol.riot_client import SIGNED_IN, SIGNED_OUT, STARTING, RiotClientError, signInOwner
from tests.test_accounts import FIRST, SECOND, fakeProtection
from tests.test_riot_client import signInFile

THIRD = "33333333-3333-4333-8333-333333333333"


class FakeClient:
    """Signs in with the file it is given while Riot (`valid`) accepts it."""

    def __init__(self, case):
        self.case = case
        self.puuid, self.file = None, None
        self.valid = {FIRST, SECOND, THIRD}
        self.names = {}
        self.open = False
        self.league = False
        self.leagueOpens = True
        self.busy = False
        self.boot = 1    # seconds until it can say who is signed in
        self.ready = 0
        self.log = []

    def executable(self):
        return "exe"

    def isBusy(self, wait):
        return self.busy

    def isLeagueRunning(self):
        return self.league

    def signIn(self):
        if not self.open or self.case.now < self.ready:
            return STARTING
        return SIGNED_IN if self.puuid else SIGNED_OUT

    def account(self):
        return self.puuid, *self.names.get(self.puuid, ("", ""))

    def accountId(self):
        return self.puuid

    def close(self, wait):
        wait(1)
        self.log.append("close")
        self.open = self.league = False

    def start(self, exe):
        self.log.append("start")
        self.open, self.ready = True, self.case.now + self.boot
        owner = signInOwner(self.file) if self.file else None
        self.puuid = owner if owner in self.valid else None

    def openLeague(self, exe, wait):
        self.log.append("league")
        self.league = self.leagueOpens

    def windows(self, exe):
        return [1]

    def readSignIn(self):
        self.case.assertFalse(self.open, "the file is only touched while the client is closed")
        return self.file

    def writeSignIn(self, data):
        self.case.assertFalse(self.open, "the file is only touched while the client is closed")
        self.file = data


class FakeForm:
    def __init__(self, case):
        self.case = case
        self.logins = []
        self.right = {"one": FIRST, "two": SECOND}
        self.presses = True
        self.late = False

    def signIn(self, windows, login, wait, signedIn, missing):
        self.case.assertEqual(windows(), [1])
        self.logins.append((login.username, login.password))
        if self.late:
            missing()
        client = self.case.client
        if self.presses and login.username in self.right:
            client.puuid = self.right[login.username]
            client.file = signInFile(client.puuid)
        return self.presses


class AccountSwitchTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.protection = fakeProtection(self)
        self.store = AccountStore(self.enterContext(tempfile.TemporaryDirectory()))
        self.one = self.store.add(Login("one", "x"))
        self.two = self.store.add(Login("two", "y"))
        self.client, self.form = FakeClient(self), FakeForm(self)
        self.logger = self.enterContext(patch.object(flow, "logger"))
        self.after = {}  # second -> what happens then

    def switch(self, entry):
        self.stages = []
        self.form.logins.clear()
        self.client.log.clear()
        self.current = AccountSwitch(self.store, self.client, self.stages.append, self.form,
                                     clock=lambda: self.now)

        def wait(seconds):
            self.now += seconds
            for when in [when for when in self.after if when <= self.now]:
                self.after.pop(when)()
            if self.current._stop.is_set():
                raise SwitchStopped()

        self.current._wait = wait
        return self.current.run(entry)

    def fails(self, code, entry):
        with self.assertRaises(SwitchError) as caught:
            self.switch(entry)
        self.assertEqual(caught.exception.code, code)

    def test_the_password_is_used_once_and_then_the_saved_sign_ins(self):
        self.client.names[FIRST] = "First", "NA1"
        self.assertFalse(self.switch(self.one))
        self.assertEqual(self.form.logins, [("one", "x")])
        self.assertEqual(self.stages, [flow.CLOSING, flow.STARTING, flow.FILLING, flow.SIGNING,
                                       flow.LEAGUE])
        self.assertEqual(self.client.log, ["close", "start", "league"])
        account = self.store.find(self.one)
        self.assertEqual([account[k] for k in ("puuid", "name", "tag")], [FIRST, "First", "NA1"])
        self.assertGreater(account["lastUsed"], 0)

        self.switch(self.two)
        self.assertEqual(self.form.logins, [("two", "y")])
        self.assertEqual(self.store.session(self.one), signInFile(FIRST))
        for entry, puuid in ((self.one, FIRST), (self.two, SECOND), (self.one, FIRST)):
            self.switch(entry)
            self.assertEqual(self.client.puuid, puuid)
            self.assertEqual(self.form.logins, [])
            self.assertNotIn(flow.FILLING, self.stages)

    def test_the_account_that_is_signed_in_only_opens_league(self):
        self.switch(self.one)
        self.assertTrue(self.switch(self.one))
        self.assertEqual((self.client.log, self.stages), ([], []))
        self.client.league = False
        self.assertTrue(self.switch(self.one))
        self.assertEqual(self.client.log, ["league"])

    def test_already_signed_in_does_not_need_a_display_name_lookup(self):
        self.store.identify(self.one, FIRST, "First", "NA1")
        self.client.open, self.client.puuid = True, FIRST
        with patch.object(self.client, "account", side_effect=AssertionError("redundant alias lookup")):
            self.assertTrue(self.switch(self.one))
        self.assertEqual(self.client.log, ["league"])

    def test_new_entry_does_not_query_the_old_login_before_closing(self):
        original = self.client.signIn

        def check():
            self.assertIn("start", self.client.log)
            return original()

        self.client.signIn = check
        self.switch(self.one)
        self.assertEqual(self.client.puuid, FIRST)

    def test_identity_lookup_overlaps_the_full_auto_launch_window(self):
        self.store.identify(self.one, FIRST)
        self.client.file = signInFile(FIRST)
        times = {}
        original = self.client.openLeague

        def identify():
            times.setdefault('signed_in', self.now)
            return (FIRST, "First", "NA1") if self.now - times['signed_in'] >= 2 else (None, "", "")

        def launch(exe, wait):
            times['launch'] = self.now
            original(exe, wait)

        self.client.account = identify
        self.client.openLeague = launch
        self.switch(self.one)
        self.assertAlmostEqual(times['launch'] - times['signed_in'], 4)
        self.assertEqual(self.client.log.count('league'), 1)
        self.assertEqual(self.stages.count(flow.IDENTIFYING), 1)

    def test_cancel_during_shutdown_leaves_the_sign_in_file_alone(self):
        self.client.close = lambda wait: self.current.stop()
        self.client.readSignIn = Mock(side_effect=AssertionError("already cancelled"))
        with self.assertRaises(SwitchStopped):
            self.switch(self.one)
        self.assertEqual(self.client.log, [])

    def test_launch_acknowledgement_gets_a_prompt_recheck_without_faster_idle_polling(self):
        self.store.identify(self.one, FIRST)
        self.client.open, self.client.puuid = True, FIRST
        self.client.openLeague = lambda exe, wait: self.after.update({
            self.now + .1: lambda: setattr(self.client, "league", True)})
        self.assertTrue(self.switch(self.one))
        self.assertLessEqual(self.now, .25)
        self.assertEqual(flow.POLL, .5)

    def test_auto_launch_at_the_end_of_the_window_wins_even_with_a_slow_identity(self):
        self.store.identify(self.one, FIRST)
        self.client.file = signInFile(FIRST)

        def identify():
            self.after[self.now + 3.99] = lambda: setattr(self.client, "league", True)
            self.current._wait(1.23)
            return FIRST, "First", "NA1"

        self.client.account = identify
        self.switch(self.one)
        self.assertEqual(self.client.log, ["close", "start"])

    def test_cancelling_during_identity_does_not_launch_even_after_the_deadline(self):
        self.client.file = signInFile(FIRST)
        self.store.identify(self.one, FIRST)

        def identify():
            self.now += 5
            self.current.stop()
            return FIRST, "", ""

        self.client.account = identify
        with self.assertRaises(SwitchStopped):
            self.switch(self.one)
        self.assertEqual(self.client.log, ["close", "start"])
        self.assertFalse(self.store.find(self.one)["lastUsed"])

    def test_slow_identity_mismatch_still_blocks_league_after_the_deadline(self):
        self.client.file = signInFile(FIRST)
        self.store.identify(self.one, FIRST)

        def identify():
            self.now += 6
            return SECOND, "", ""

        self.client.account = identify
        self.fails("other-account", self.one)
        self.assertEqual(self.client.log, ["close", "start"])

    def test_cancellation_during_launch_or_process_check_cannot_report_success(self):
        self.store.identify(self.one, FIRST)
        self.client.open, self.client.puuid = True, FIRST

        def launch(exe, wait):
            self.current.stop()
            self.client.league = True

        def running():
            self.current.stop()
            return True

        with patch.object(self.client, "openLeague", launch), self.assertRaises(SwitchStopped):
            self.switch(self.one)
        with patch.object(self.client, "isLeagueRunning", running), self.assertRaises(SwitchStopped):
            self.switch(self.one)

    def test_a_refused_sign_in_falls_back_to_the_password(self):
        self.switch(self.one)
        self.switch(self.two)
        self.client.valid.remove(FIRST)
        self.switch(self.one)
        self.assertEqual(self.form.logins, [("one", "x")])
        self.assertEqual(self.client.puuid, FIRST)

    def test_the_sign_in_of_an_account_that_is_not_in_the_list(self):
        """It is not kept anywhere, and the next account does not start with it."""
        self.client.file, self.client.puuid, self.client.open = signInFile(THIRD), THIRD, True
        self.switch(self.one)
        self.assertEqual(self.form.logins, [("one", "x")])
        self.assertFalse(self.store.hasSession(self.one) or self.store.hasSession(self.two))

    def test_a_client_that_signs_in_by_itself_is_not_taken_for_the_account(self):
        self.client.writeSignIn = lambda data: None
        self.client.file, self.client.puuid = signInFile(THIRD), THIRD
        self.fails("other-account", self.one)
        self.assertIsNone(self.store.find(self.one)["puuid"])
        self.assertEqual(self.form.logins, [])

    def test_a_client_that_says_signed_out_before_it_signs_in_by_itself(self):
        self.client.writeSignIn = lambda data: None
        self.client.file = signInFile(THIRD)
        self.client.valid.clear()
        self.after[4] = lambda: setattr(self.client, "puuid", THIRD)
        self.fails("other-account", self.one)
        self.assertIsNone(self.store.find(self.one)["puuid"])

    def test_an_entry_that_gets_the_login_of_another_account(self):
        self.switch(self.one)
        self.switch(self.two)
        self.store.setLogin(self.one, Login("three", "z"))
        self.form.right["three"] = THIRD
        self.switch(self.one)
        self.assertEqual(self.form.logins, [("three", "z")])
        self.assertEqual((self.client.puuid, self.store.find(self.one)["puuid"]), (THIRD, THIRD))

    def test_a_file_of_the_list_that_stays_locked(self):
        self.switch(self.one)
        with patch.object(self.store, "saveSession", side_effect=PermissionError):
            self.fails("list", self.two)
        self.assertEqual(self.client.file, signInFile(FIRST))  # the only copy
        self.assertIn("PermissionError", str(self.logger.mock_calls))
        with patch.object(self.store, "used", side_effect=PermissionError):
            self.switch(self.two)  # the time of the last use is not worth an error
        self.assertTrue(self.client.league)

    def test_another_account_than_the_chosen_one(self):
        self.switch(self.one)
        self.switch(self.two)
        self.client.valid.clear()
        self.form.right["one"] = THIRD
        self.fails("other-account", self.one)
        self.assertEqual(self.store.find(self.one)["puuid"], FIRST)

    def test_two_entries_for_one_account(self):
        self.switch(self.one)
        self.form.right["two"] = FIRST
        self.fails("same-account", self.two)
        self.assertIsNone(self.store.find(self.two)["puuid"])

    def test_what_stops_it_before_anything_is_closed(self):
        self.client.busy = True
        self.fails("busy", self.one)
        self.fails("gone", "0" * 32)
        self.client.busy = False
        with patch.object(self.client, "executable", side_effect=RiotClientError("missing")):
            self.fails("missing", self.one)
        self.assertEqual((self.client.log, self.stages), ([], []))

    def test_a_page_that_asks_for_more_is_left_to_the_user(self):
        self.form.right.clear()
        self.after[60] = lambda: setattr(self.client, "puuid", FIRST)
        self.switch(self.one)
        self.assertEqual(self.stages[2:], [flow.FILLING, flow.SIGNING, flow.CHECK, flow.LEAGUE])
        self.assertEqual(len(self.form.logins), 1)
        # nobody comes
        self.form.right.clear()
        self.fails("sign-in", self.two)
        self.assertEqual(len(self.form.logins), 1)

    def test_signing_in_by_hand(self):
        entry = self.store.add(puuid=THIRD)
        for prepare in (lambda: None,                                        # no password saved
                        lambda: setattr(self.form, "presses", False),        # the page is another one
                        lambda: setattr(self.protection, "user", b"other")):  # from another PC
            prepare()
            self.client.file = self.client.puuid = None
            self.after[self.now + 20] = lambda: setattr(self.client, "puuid", THIRD)
            self.switch(entry)
            self.assertEqual(self.stages[-2:], [flow.MANUAL, flow.LEAGUE])
            self.assertNotIn(flow.CHECK, self.stages)
            self.store.setLogin(entry, Login("three", "z"))

    def test_a_late_login_page(self):
        self.form.late = True
        self.switch(self.one)
        self.assertEqual(self.stages[2:], [flow.FILLING, flow.MANUAL, flow.SIGNING, flow.LEAGUE])

    def test_a_client_that_updates_itself_first(self):
        self.client.boot = 100
        self.switch(self.one)
        self.assertEqual(self.client.puuid, FIRST)
        self.client.boot = 1000
        self.fails("client", self.two)

    def test_an_account_the_client_does_not_name(self):
        self.client.account = lambda: (None, "", "")
        self.switch(self.one)
        self.assertIsNone(self.store.find(self.one)["puuid"])

    def test_a_known_account_must_be_confirmed_before_explicit_launch_or_last_use(self):
        self.store.identify(self.one, FIRST)
        self.client.file = signInFile(FIRST)
        self.client.account = lambda: (None, "", "")
        self.fails("unconfirmed", self.one)
        self.assertEqual(self.client.log, ["close", "start"])
        self.assertEqual(self.stages.count(flow.IDENTIFYING), 1)
        self.assertEqual(self.store.find(self.one)["lastUsed"], 0)
        self.assertEqual(self.store.find(self.one)["puuid"], FIRST)

    def test_league_that_opens_by_itself_is_not_asked_for(self):
        self.after[7] = lambda: setattr(self.client, "league", True)
        self.switch(self.one)
        self.assertEqual(self.stages[-1], flow.LEAGUE)
        self.assertEqual(self.client.log, ["close", "start"])

    def test_league_that_does_not_open(self):
        self.client.leagueOpens = False
        self.fails("league", self.one)
        self.assertEqual(self.client.log.count("league"), flow.LEAGUE_ATTEMPTS)
        self.assertGreater(self.store.find(self.one)["lastUsed"], 0)

    def test_stopping(self):
        self.after[1] = lambda: self.current.stop()
        with self.assertRaises(SwitchStopped):
            self.switch(self.one)
        self.assertEqual((self.client.log, self.form.logins), ([], []))
        stages = []
        switch = AccountSwitch(self.store, self.client, stages.append, self.form)
        switch.stop()
        with self.assertRaises(SwitchStopped):
            switch.run(self.one)
        self.assertEqual(stages, [])  # it did not come as far as asking the client to close

    def test_nothing_private_is_logged(self):
        self.client.names[FIRST] = "First", "NA1"
        self.switch(self.one)
        self.client.valid.clear()
        self.switch(self.two)
        self.switch(self.one)
        logged = str(self.logger.mock_calls)
        self.assertIn("login page", logged)
        for private in (FIRST, SECOND, "First", "'one'", "'two'", self.one):
            self.assertNotIn(private, logged)


class Control:
    def __init__(self, page, password=False, takes=True):
        self.page, self.password, self.takes = page, password, takes
        self.value = ""

    def isPassword(self):
        return self.password

    def isSame(self, other):
        self.page.touch()
        return self is other

    def setText(self, text):
        self.page.touch()
        if self.takes:
            self.value = text

    def text(self):
        if self.password:
            raise AssertionError("the password is never read back")
        return self.value

    def textLength(self):
        return len(self.value.encode("utf-16-le")) // 2

    def isOn(self):
        return self.page.remember

    def toggle(self):
        self.page.remember = not self.page.remember


class Button:
    def __init__(self, page, classes, enabled=lambda: True):
        self.page, self.names, self.isEnabled = page, classes, enabled

    def classes(self):
        return self.names.split()

    def press(self):
        self.page.pressed.append(self.names)
        if self.page.pressFails:
            raise form.AutomationError("Invoke: 0x1")


class Page:
    """A login page; `failures` calls into it fail first."""

    def __init__(self, **options):
        self.remember = False
        self.pressed, self.pressFails, self.failures = [], False, 0
        self.controls = {form.USERNAME: Control(self, takes=options.get("takes", True)),
                         form.PASSWORD: Control(self, password=options.get("dots", True)),
                         form.REMEMBER: Control(self)}

    def touch(self):
        if self.failures:
            self.failures -= 1
            raise form.AutomationError("SetValue: 0x1")

    def find(self, name):
        return self.controls.get(name)

    def buttons(self):
        ready = lambda: bool(self.controls[form.USERNAME].value and self.controls[form.PASSWORD].value)
        return [Button(self, "facebook"), Button(self, "mobile icon-button", ready)]


class LoginFormTests(unittest.TestCase):
    LOGIN = Login("some.user", "p\U0001f600")

    def setUp(self):
        self.pages = {}
        case = self

        class FakeAutomation:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def window(self, hwnd):
                if case.pages[hwnd] is None:
                    raise form.AutomationError("ElementFromHandle: 0x1")
                return case.pages[hwnd]

        self.now = 0.0
        self.events = {}
        self.missing = Mock()
        self.enterContext(patch.object(form, "Automation", FakeAutomation))
        self.enterContext(patch.object(form.time, "monotonic", lambda: self.now))
        self.platform = self.enterContext(patch.object(form, "platform"))
        self.logger = self.enterContext(patch.object(form, "logger"))

    def wait(self, seconds):
        self.now += seconds
        for when in [when for when in self.events if when <= self.now]:
            self.events.pop(when)()

    def signIn(self, signedIn=lambda: False):
        return form.signIn(lambda: list(self.pages), self.LOGIN, self.wait, signedIn, self.missing)

    def test_it_fills_in_ticks_and_presses_once(self):
        page = Page()
        self.pages = {1: None, 2: page}
        self.assertTrue(self.signIn())
        self.assertEqual([page.controls[n].value for n in (form.USERNAME, form.PASSWORD)],
                         ["some.user", "p\U0001f600"])
        self.assertEqual((page.pressed, page.remember), (["mobile icon-button"], True))
        self.platform.bring_to_front.assert_called_once_with(2)
        self.assertNotIn("some.user", str(self.logger.mock_calls))

    def test_a_ticked_box_stays_ticked(self):
        self.pages = {1: Page()}
        self.pages[1].remember = True
        self.signIn()
        self.assertTrue(self.pages[1].remember)

    def test_it_waits_for_the_page_and_starts_over_when_it_is_drawn_again(self):
        page = Page()
        for failures in range(1, 5):  # at each of the calls into it
            page.pressed.clear()
            page.failures = failures
            self.pages.clear()
            self.events[self.now + 10] = lambda: self.pages.update({1: page})
            self.assertTrue(self.signIn())
            self.assertEqual(len(page.pressed), 1)
        self.missing.assert_not_called()

    def test_a_late_page_is_told_and_still_filled_in(self):
        page = Page()
        self.events[form.PAGE_LATE + 20] = lambda: self.pages.update({1: page})
        self.assertTrue(self.signIn())
        self.missing.assert_called_once_with()
        self.assertEqual(len(page.pressed), 1)

    def test_a_box_that_would_show_the_password_gets_none(self):
        page = self.pages[1] = Page(dots=False)
        page.controls[form.PASSWORD].text = lambda: ""
        self.assertFalse(self.signIn())
        self.assertEqual(page.controls[form.PASSWORD].value, "")
        self.assertGreaterEqual(self.now, form.PAGE_TIMEOUT)

    def test_a_page_that_does_not_take_the_text_is_not_sent(self):
        page = self.pages[1] = Page(takes=False)
        self.assertFalse(self.signIn())
        self.assertEqual(page.pressed, [])
        self.platform.bring_to_front.assert_called_once_with(1)

    def test_a_failed_press_is_not_repeated(self):
        page = self.pages[1] = Page()
        page.pressFails = True
        self.assertTrue(self.signIn())
        self.assertEqual(len(page.pressed), 1)

    def test_nothing_is_filled_in_once_signed_in_or_stopped(self):
        page = self.pages[1] = Page()
        self.assertFalse(self.signIn(signedIn=lambda: True))

        def stop(_):
            raise SwitchStopped()

        self.wait = stop
        with self.assertRaises(SwitchStopped):
            self.signIn()
        self.assertEqual(page.controls[form.USERNAME].value, "")


if __name__ == "__main__":
    unittest.main()
