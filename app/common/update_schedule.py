"""Hourly update check while Seraphine keeps running (MainWindow's ``updateCheckTimer``).

The start-up check runs once; an app left open (tray, launch at startup) would only
see a new release at its next start. Every ``INTERVAL_MS`` MainWindow asks GitHub again,
but only where the answer leads to the quiet background path: "Check for updates" and
"Download updates automatically" on, a packaged build, no game known to run, and no
other check or download busy. A release found that way is passed on only when the
background path takes it and it is not staged already, so the hourly check never opens
the update dialog and never shows the "ready" bar again for an update the user put off
with "Later" (the Settings card still offers the restart). A failed check says nothing:
the next one comes an hour later.

No Qt here: the two rules are pure functions for the tests.
"""

INTERVAL_MS = 60 * 60 * 1000


def shouldCheck(enabled, autoDownload, packaged, gaming, busy):
    """``gaming``: True / False / None (unknown); a game in progress skips the check."""
    return bool(enabled and autoDownload and packaged and gaming is not True and not busy)


def shouldOffer(eligible, staged, busy):
    """``eligible``: the background path takes the release (MainWindow's rule);
    ``staged``: it is staged already; ``busy``: a download is running."""
    return bool(eligible and not staged and not busy)
