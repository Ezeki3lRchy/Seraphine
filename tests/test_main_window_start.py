"""Builds the real MainWindow in a child process, as main.py does at start-up.

Always offscreen, with a temporary config; no listener, no thread, no request. The offscreen
platform has no native windows, so the native half of the frameless window is replaced.
"""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

START = """
import asyncio, os, sys
from unittest.mock import Mock, patch
os.environ['QT_API'] = 'pyside6'
from qasync import QApplication, QEventLoop
import qframelesswindow
from qframelesswindow.titlebar import TitleBar

app = QApplication([])
assert app.platformName() == 'offscreen'
asyncio.set_event_loop(QEventLoop(app))

def frameless(window):
    window.windowEffect = Mock()
    window.titleBar = TitleBar(window)
    window._isResizeEnabled = True

native = next(c for c in qframelesswindow.FramelessWindow.__mro__ if c.__name__.endswith('FramelessWindowBase'))
native._initFrameless = frameless
for name in ('updateFrameless', '_updateSystemTitleBar', 'setSystemTitleBarButtonVisible'):
    if hasattr(native, name):
        setattr(native, name, lambda *args: None)
if sys.platform == 'win32':
    # asked at every change of the window state, with a handle Windows does not know
    from qframelesswindow.utils import win32_utils
    win32_utils.isMaximized = lambda handle: False

from app.common.config import cfg
from app.common.window_size import WINDOW_SIZES
from app.view import main_window as main
with (patch.object(main.MainWindow, '_MainWindow__initListener'), patch.object(main, 'SystemThemeListener'),
      patch.object(main.autostart, 'repair'), patch.object(main, 'getLoLPathByScan', return_value=''),
      patch.object(main, 'getLoLPathByRegistry', return_value=''), patch.object(main, 'find_riot_league', return_value='')):
    window = main.MainWindow()
sys.excepthook = sys.__excepthook__
print('started')

# the window size is chosen on a tab that is built when it is opened
settings = window.settingInterface
window.stackedWidget.setCurrentWidget(settings, False)
settings.tabs.setCurrentItem('appearance')
app.processEvents()
card = settings.windowSizeCard
assert card.isVisible() and card.window() is window
with patch.object(main.WindowFitter, 'fit') as fit:
    card.comboBox._onItemClicked(0)
fit.assert_called_once_with()
assert cfg.get(cfg.windowSize) == WINDOW_SIZES[0], cfg.get(cfg.windowSize)
print('size chosen', flush=True)

# every page is in the sidebar, in this order, and opens
items = window.navigationInterface.panel.items
scroll = window.navigationInterface.panel.scrollLayout
texts = [w.text() for i in range(scroll.count()) if hasattr(w := scroll.itemAt(i).widget(), 'text')]
assert texts == ['Start', 'Career', 'Search', 'Saved players', 'Game Information', 'Media library',
                 'Automation', 'Overlays', 'Game settings', 'Client tools'], texts
for name in ('automation', 'overlays', 'clientTools'):
    page = getattr(window, f'{name}Interface')
    assert not page.groups, name
    items[f'{name}Interface'].widget.clicked.emit(True)
    app.processEvents()
    assert window.stackedWidget.currentWidget() is page and page.groups[0].isVisible(), name

# the OBS page stays while the window is in the tray; after another page the sidebar opens the recordings
media = window.mediaInterface
def visit(page):
    items[page.objectName()].widget.clicked.emit(True)
    app.processEvents()
visit(media)
media.catalog.obs.click()
window.hide()
window.show()
app.processEvents()
assert media.obs.isVisible()
visit(window.overlaysInterface)
visit(media)
assert media.catalog.isVisible()

window.setFixedSize(1280, 672)  # a 1280 x 720 screen with a taskbar
for _ in range(3):
    app.processEvents()
hidden = window.navigationInterface.panel.scrollArea.verticalScrollBar().maximum()
assert hidden == 0, hidden
print('pages opened', flush=True)
os._exit(0)
"""


class MainWindowStartTest(unittest.TestCase):
    def test_the_main_window_starts_and_takes_a_size_and_opens_its_pages(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, QT_QPA_PLATFORM='offscreen', SERAPHINE_CONFIG_DIR=home, APPDATA=home,
                       HOME=home, USERPROFILE=home, PYTHONIOENCODING='utf-8')
            r = subprocess.run([sys.executable, '-X', 'faulthandler', '-c', START], cwd=ROOT, env=env,
                               capture_output=True, encoding='utf-8', errors='replace', timeout=120)
        self.assertEqual(r.stdout.splitlines()[-3:], ['started', 'size chosen', 'pages opened'], r.stdout[-2000:] + r.stderr[-4000:])
        self.assertEqual(r.returncode, 0, r.stderr[-4000:])


if __name__ == '__main__':
    unittest.main()
