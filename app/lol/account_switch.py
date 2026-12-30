"""
Switching the Riot Client to another of the user's own accounts and opening League (Windows).

run() blocks: the view calls it on a worker thread. In short: close the client, keep the sign-in
it saved for the account it leaves, give it the one of the chosen account, start it again. When
Riot no longer accepts that sign-in, or there is none yet, the saved user name and password are
put into the client's own login page (riot_login_form.py). What that page then asks for, such as
a picture puzzle or a code, is always left to the user.

Never log an account, a user name, a password or what the client's sign-in file holds.
"""
import threading
import time

from app.common.logger import logger
from app.lol import riot_login_form
from app.lol.accounts import AccountError
from app.lol.riot_client import SIGNED_IN, SIGNED_OUT, RiotClientError, signInOwner, withoutSignIn

TAG = "AccountSwitch"

# stages, for the progress text
CHECKING = "checking"  # before closing anything
IDENTIFYING = "identifying"  # signed in, waiting for an account ID
CLOSING = "closing"    # League and the Riot Client
STARTING = "starting"  # the Riot Client
FILLING = "filling"    # the login page
SIGNING = "signing"    # waiting for Riot
CHECK = "check"        # still waiting: the client may show a question or a refused password
MANUAL = "manual"      # the user signs in by hand
LEAGUE = "league"      # League opens

POLL = 0.5
CLIENT_TIMEOUT = 180   # the client may update itself before it can say who is signed in
REFUSED_AFTER = 3      # seconds signed out until the client wants a login: it can say so for a
                       # moment before it signs in with what it saved
SIGNING_TIMEOUT = 15   # then the text asks the user to look at the client
SIGN_IN_TIMEOUT = 300
IDENTITY_TIMEOUT = 10  # the client can name the account a moment after the sign-in
LEAGUE_SETTLE = 4      # the client was started to open League and does so by itself; right after a
                       # sign-in it can ignore a request
LEAGUE_ATTEMPTS = 3
LEAGUE_TIMEOUT = 15


class SwitchError(Exception):
    """`code`: "gone" (the account was removed), "busy" (a game or champion select), "missing",
    "silent", "close", "file", "start" (see RiotClientError), "client" (it never became ready),
    "sign-in" (nobody signed in in time), "other-account" (somebody else is signed in),
    "unconfirmed" (Riot did not identify the previously known account),
    "same-account" (the login belongs to another entry), "list" (a file of the store cannot be
    read or written), "league" (signed in, but League does not open)"""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class SwitchStopped(Exception):
    """The user pressed Cancel, or Seraphine closes."""


class AccountSwitch:

    def __init__(self, store, client, report, form=riot_login_form, clock=time.monotonic):
        self._store = store
        self._client = client
        self._report = report
        self._form = form
        self._clock = clock
        self._stop = threading.Event()

    def stop(self):
        """From any thread: end at the next step. Nothing is filled in after that."""
        self._stop.set()

    def _wait(self, seconds):
        if self._stop.is_set() or (seconds and self._stop.wait(seconds)):
            raise SwitchStopped()

    def run(self, entry_id):
        """Raises SwitchError or SwitchStopped. True when the account was signed in already."""
        try:
            return self._run(entry_id)
        except RiotClientError as e:
            raise SwitchError(e.code) from None
        except OSError as e:  # of the store
            logger.error(f"account list: {type(e).__name__}", TAG)
            raise SwitchError("list") from None

    def _run(self, entry_id):
        self._wait(0)
        account = self._store.find(entry_id)
        if account is None:
            raise SwitchError("gone")
        exe = self._client.executable()
        if self._client.isBusy(self._wait):
            raise SwitchError("busy")

        already = (account["puuid"] is not None and self._client.signIn() == SIGNED_IN
                   and self._client.accountId() == account["puuid"])
        launch_after = self._clock()
        if not already:
            self._wait(0)
            self._report(CLOSING)
            self._client.close(self._wait)
            self._wait(0)
            restored = self._exchangeSignIn(account)
            self._wait(0)
            self._report(STARTING)
            self._client.start(exe)
            self._signIn(exe, entry_id, restored)
            # Riot can already be launching League while it supplies the
            # account details. Give it the full grace period only once.
            launch_after = self._clock() + LEAGUE_SETTLE
            self._identify(entry_id, account["puuid"])
        self._wait(0)
        try:
            self._store.used(entry_id)
        except OSError as e:  # only the time shown in the list
            logger.warning(f"last use not saved: {type(e).__name__}", TAG)
        self._openLeague(exe, launch_after)
        return already

    def _exchangeSignIn(self, account):
        """Keep the sign-in the client saved, then give it the one of `account`. The client is
        closed. False when it will start with its login page."""
        data = self._client.readSignIn()
        owner = signInOwner(data) if data else None
        if owner is not None:
            if owner == account["puuid"]:
                return True  # newer than any copy
            leaving = self._store.findByPuuid(owner)
            if leaving is not None:
                self._store.saveSession(leaving["id"], data)
        session = self._store.session(account["id"])
        if session is not None:
            self._client.writeSignIn(session)
            return True
        if data:
            cleared = withoutSignIn(data)
            if cleared != data:
                self._client.writeSignIn(cleared)
        return False

    def _isSignedIn(self):
        return self._client.signIn() == SIGNED_IN

    def _signIn(self, exe, entry_id, restored):
        if self._waitForClient():
            if not restored:  # nobody typed anything: it kept a sign-in it should not have
                raise SwitchError("other-account")
            return
        logger.info(f"login page needed (saved sign-in: {restored})", TAG)
        login = self._login(entry_id)
        if login is None:
            self._report(MANUAL)
        else:
            self._report(FILLING)
            pressed = self._form.signIn(lambda: self._client.windows(exe), login,
                                        wait=self._wait, signedIn=self._isSignedIn,
                                        missing=lambda: self._report(MANUAL))
            logger.info(f"login page filled in: {pressed}", TAG)
            self._report(SIGNING if pressed else MANUAL)
        begin = self._clock()
        asked = login is None or not pressed
        while not self._isSignedIn():
            waited = self._clock() - begin
            if waited >= SIGN_IN_TIMEOUT:
                raise SwitchError("sign-in")
            if waited >= SIGNING_TIMEOUT and not asked:
                asked = True
                self._report(CHECK)
            self._wait(POLL)

    def _login(self, entry_id):
        try:
            return self._store.login(entry_id)
        except AccountError:
            return None  # saved on another PC: the user signs in by hand

    def _waitForClient(self):
        """True once signed in, False once the client wants a login."""
        begin, refused = self._clock(), None
        while True:
            state, now = self._client.signIn(), self._clock()
            if state == SIGNED_IN:
                return True
            if state != SIGNED_OUT:
                refused = None
            elif refused is None:
                refused = now
            if refused is not None and now - refused >= REFUSED_AFTER:
                return False
            if now - begin >= CLIENT_TIMEOUT:
                raise SwitchError("client")
            self._wait(POLL)

    def _identify(self, entry_id, expected):
        begin = self._clock()
        waiting = False
        while True:
            puuid, name, tag = self._client.account()
            self._wait(0)
            if puuid is not None:
                break
            if self._clock() - begin >= IDENTITY_TIMEOUT:
                logger.warning("the client does not say who signed in", TAG)
                if expected is not None:
                    raise SwitchError("unconfirmed")
                return
            if not waiting:
                self._report(IDENTIFYING)
                waiting = True
            self._wait(POLL)
        if expected is not None and puuid != expected:
            raise SwitchError("other-account")
        try:
            self._store.identify(entry_id, puuid, name, tag)
        except AccountError:
            raise SwitchError("same-account") from None

    def _openLeague(self, exe, launch_after):
        self._wait(0)
        announced = False
        attempts = 0
        while True:
            running = self._client.isLeagueRunning()
            self._wait(0)
            if running:
                return
            if not announced:
                self._report(LEAGUE)
                announced = True
            remaining = launch_after - self._clock()
            if remaining > 0:
                # Split only the first half-second after an explicit launch.
                # The extra check replaces the old duplicate preflight scan.
                early = attempts == 1 and remaining > LEAGUE_TIMEOUT - POLL
                self._wait(min(POLL / 2 if early else POLL, remaining))
            elif attempts < LEAGUE_ATTEMPTS:
                self._wait(0)
                self._client.openLeague(exe, self._wait)
                self._wait(0)
                attempts += 1
                launch_after = self._clock() + LEAGUE_TIMEOUT
            else:
                raise SwitchError("league")
