"""One Seraphine per user: a second start shows the window of the running one and ends.

``claim()`` runs before the settings are read, because a Seraphine that is just closing may
still write them. The first process holds a locked file in the config directory; the system
releases it when the process ends, also after a crash. A process that does not get the lock
asks the running one, over a local socket, to show its window (``Listener``). It keeps
trying both for ``PATIENCE`` seconds: the running one may still be starting, and one that is
closing no longer answers but gives the lock back when it is gone.
"""
import hashlib
import os
import sys
import time

from PySide6.QtCore import QObject, Qt
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from app.common import platform

TAG = "SingleInstance"

LOCK_NAME = "running.lock"
SHOWN = b"shown"
PATIENCE = 15  # s
PAUSE = 0.1  # s

_lock = None  # the descriptor that holds the lock, kept until the process ends


def _serverName():
    # Windows names are shared by all users of the PC
    folder = os.path.normcase(os.path.abspath(platform.config_dir()))
    return "Seraphine-" + hashlib.sha256(folder.encode("utf-8")).hexdigest()[:16]


def ownsLock():
    """A write error in claim() may let us start without exclusive access."""
    return _lock is not None


def claim():
    """True when this process is the Seraphine to run. False when another one runs: its
    window was shown, or the user was told that it does not answer."""
    global _lock
    platform.allow_foreground()
    path = os.path.join(platform.config_dir(), LOCK_NAME)
    end = time.monotonic() + PATIENCE
    while True:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _lock = platform.lock_file(path)
        except OSError as e:
            # a config directory that cannot be written is no reason not to start
            from app.common.logger import logger
            logger.error(f"cannot tell whether Seraphine runs: {type(e).__name__}", TAG)
            return True
        if _lock is not None:
            return True
        left = end - time.monotonic()
        if left <= 0:
            _tellNoAnswer()
            return False
        if _askToShow(left):
            return False
        time.sleep(PAUSE)


def _askToShow(wait):
    wait = max(1, int(wait * 1000))
    socket = QLocalSocket()
    socket.connectToServer(_serverName())
    shown = (socket.waitForConnected(wait) and socket.waitForReadyRead(wait)
             and socket.readAll().data() == SHOWN)
    socket.abort()
    return shown


def _tellNoAnswer():
    from PySide6.QtCore import QCoreApplication, QTranslator
    from PySide6.QtWidgets import QApplication, QMessageBox

    from app.common.config import cfg

    app = QApplication(sys.argv)
    translator = QTranslator()
    translator.load(cfg.get(cfg.language).locale(), "Seraphine", ".", "./app/resource/i18n")
    app.installTranslator(translator)
    QMessageBox.warning(None, "Seraphine", QCoreApplication.translate(
        "SingleInstance", "Seraphine is already running, but it does not answer. Wait a moment, "
                          "or end it in the Task Manager (Activity Monitor on a Mac) and start it again."))


class Listener(QObject):
    """In the running Seraphine: shows `window` when Seraphine is started again."""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._window = window
        self._server = QLocalServer(self)
        # without it a Seraphine started as administrator cannot be reached by one that was not
        self._server.setSocketOptions(QLocalServer.UserAccessOption)
        self._server.newConnection.connect(self._answer)
        QLocalServer.removeServer(_serverName())  # left behind by a crash (macOS)
        if not self._server.listen(_serverName()):
            from app.common.logger import logger
            logger.error(f"a second start will not be answered: {self._server.serverError()}", TAG)

    def _answer(self):
        while (socket := self._server.nextPendingConnection()) is not None:
            socket.disconnected.connect(socket.deleteLater)
            window = self._window
            window.setWindowState(window.windowState() & ~Qt.WindowMinimized)
            window.show()
            window.raise_()
            window.activateWindow()
            socket.write(SHOWN)
            socket.flush()

    def close(self):
        """Seraphine is closing: one that is started now waits and then runs itself."""
        self._server.close()
