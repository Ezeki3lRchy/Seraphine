"""
Fills in the login page of the Riot Client with a login the user saved, ticks "Stay signed in"
and presses its button, once. Used by account_switch.py on a worker thread.

The page's controls are found by the ids the client gives them, as the author of AccountSwitcher
found them in client 143 (December 2026). A password is only ever written into a control that
shows dots, in a window of the installed Riot Client. A picture puzzle or a code that the page
asks for afterwards stays the user's.
"""
import time

from app.common import platform
from app.common.logger import logger
from app.common.ui_automation import Automation, AutomationError

TAG = "RiotLoginForm"

USERNAME, PASSWORD, REMEMBER = "username", "password", "remember-me"
SUBMIT_CLASS = "icon-button"  # the button has neither an id nor a name

PAGE_TIMEOUT = 120    # the client may still be updating itself
PAGE_LATE = 20        # then the user is told: Windows hides the page of a client with more rights
SETTLE = 0.3          # the page can be drawn once more right after it appears
TEXT_TIMEOUT = 3
BUTTON_TIMEOUT = 5


class _Page:
    def __init__(self, hwnd, root, username, password):
        self.hwnd, self.root, self.username, self.password = hwnd, root, username, password

    def isSame(self, other):
        return self.username.isSame(other.username) and self.password.isSame(other.password)


def _pageIn(automation, hwnd):
    """The login page in this window, or None"""
    platform.restore_window(hwnd)  # a minimized one shows no controls
    try:
        root = automation.window(hwnd)
        username, password = root.find(USERNAME), root.find(PASSWORD)
        if username is None or password is None or not password.isPassword():
            return None
    except AutomationError:
        return None  # closed or redrawn meanwhile; the caller looks again
    return _Page(hwnd, root, username, password)


def _find(automation, windows, wait):
    for hwnd in windows():
        page = _pageIn(automation, hwnd)
        if page is not None:
            wait(SETTLE)
            again = _pageIn(automation, hwnd)
            if again is not None and again.isSame(page):
                return again
    return None


def _until(check, timeout, wait):
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value or time.monotonic() >= deadline:
            return value
        wait(0.1)


def _submitButton(page):
    for button in page.root.buttons():
        if SUBMIT_CLASS in button.classes() and button.isEnabled():
            return button
    return None


def _fill(page, login, wait):
    """The button to press, or None when the page did not take the login."""
    wait(0)
    page.username.setText(login.username)
    wait(0)
    page.password.setText(login.password)
    length = len(login.password.encode("utf-16-le")) // 2
    if not _until(lambda: page.username.text() == login.username
                  and page.password.textLength() == length, TEXT_TIMEOUT, wait):
        return None
    remember = page.root.find(REMEMBER)
    if remember is not None and not remember.isOn():
        remember.toggle()
    # it can be pressed once the page has taken both texts
    return _until(lambda: _submitButton(page), BUTTON_TIMEOUT, wait)


def signIn(windows, login, wait, signedIn, missing):
    """True when the button was pressed, False when the user has to sign in by hand or
    `signedIn()` became true meanwhile. `windows()` lists the client's windows; `wait(seconds)`
    sleeps, and raises when the user stops the switch; `missing()` is called once when the page
    is late, and it is still filled in after that."""
    try:
        with Automation() as automation:
            return _signIn(automation, windows, login, wait, signedIn, missing)
    except AutomationError as e:
        logger.error(f"login page not filled in: {e}", TAG)
        return False


def _signIn(automation, windows, login, wait, signedIn, missing):
    begin, told = time.monotonic(), False
    while (passed := time.monotonic() - begin) < PAGE_TIMEOUT:
        if signedIn():
            return False
        if passed >= PAGE_LATE and not told:
            told = True
            missing()
        try:
            page = _find(automation, windows, wait)
            if page is None:
                wait(SETTLE)
                continue
            button = _fill(page, login, wait)
        except AutomationError as e:
            logger.warning(f"the login page changed: {e}", TAG)
            wait(SETTLE)
            continue
        platform.bring_to_front(page.hwnd)
        if button is None:
            return False
        wait(0)
        try:
            button.press()
        except AutomationError as e:
            # it may have been pressed all the same: never press twice
            logger.warning(f"pressing the button: {e}", TAG)
        return True
    logger.warning("no login page", TAG)
    return False
