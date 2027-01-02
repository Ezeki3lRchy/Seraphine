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

NATIVE = """
import asyncio, os, sys
from unittest.mock import Mock, patch
os.environ['QT_API'] = 'pyside6'
from qasync import QApplication, QEventLoop
import qframelesswindow
from qframelesswindow.titlebar import TitleBar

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
"""

QUIET = """
from app.view import main_window as main
quiet = (patch.object(main.MainWindow, '_MainWindow__initListener'), patch.object(main, 'SystemThemeListener'),
         patch.object(main.autostart, 'repair'), patch.object(main, 'getLoLPathByScan', return_value=''),
         patch.object(main, 'getLoLPathByRegistry', return_value=''), patch.object(main, 'find_riot_league', return_value=''))
for p in quiet:
    p.start()
"""

START = NATIVE + """
app = QApplication([])
assert app.platformName() == 'offscreen'
loop = QEventLoop(app)
asyncio.set_event_loop(loop)
""" + QUIET + """
from app.common.config import cfg
from app.common.window_size import WINDOW_SIZES
window = main.MainWindow()
for p in quiet:
    p.stop()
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
from app.common.qfluentwidgets import NavigationItemHeader, NavigationTreeWidget, PushSettingCard
from PySide6.QtTest import QTest
contents = [scroll.itemAt(i).widget() for i in range(scroll.count())]
texts = [w.text() for w in contents if isinstance(w, (NavigationItemHeader, NavigationTreeWidget))]
assert texts == ['Players and matches', 'Start', 'Career', 'Search', 'Saved players',
                 'Match tools', 'Game Information', 'Quick messages', 'Overlays', 'Automation',
                 'Recordings and tools', 'Media library', 'Game settings', 'Client tools'], texts

# No client or prior visit to Overlays needed. Closing leaves the current page and settings alone.
nav = window.navigationInterface
entry = nav.widget('quickMessages')
assert entry.isVisible() and entry.isEnabled() and entry.toolTip() == entry.accessibleName() == 'Quick messages'
before = cfg.get(cfg.quickMessages)
entry.click()
app.processEvents()
dialog = window.quickMessages._dialog
assert dialog.isVisible() and dialog.windowTitle() == entry.text()
assert window.stackedWidget.currentWidget() is settings and not window.overlaysInterface.groups
entry.click()
assert window.quickMessages._dialog is dialog
dialog.reject()
assert window.quickMessages._dialog is None and cfg.get(cfg.quickMessages) == before

headers = [w for w in contents if isinstance(w, NavigationItemHeader)]
def check_sidebar(show_headers):
    QTest.qWait(300)  # wait for the navigation rail's expand/collapse animation
    assert all(w.isVisible() == show_headers for w in headers)
    assert all(w.font().pixelSize() == 14 for w in headers)
    assert nav.panel.scrollArea.verticalScrollBar().maximum() == 0
    assert entry.isVisible() and nav.widget('settingInterface').isVisible()
window.setFixedSize(WINDOW_SIZES[1])
nav.expand(useAni=False)
check_sidebar(True)
window.setFixedSize(1280, 672)
check_sidebar(False)
nav.panel.collapse()
check_sidebar(False)
assert entry.isCompacted
entry.click()
assert window.quickMessages._dialog.isVisible() and window.stackedWidget.currentWidget() is settings
window.quickMessages._dialog.reject()
nav.expand(useAni=False)
check_sidebar(False)
window.setFixedSize(WINDOW_SIZES[1])
check_sidebar(True)

for name in ('automation', 'overlays', 'clientTools'):
    page = getattr(window, f'{name}Interface')
    assert not page.groups, name
    items[f'{name}Interface'].widget.clicked.emit(True)
    app.processEvents()
    assert window.stackedWidget.currentWidget() is page and page.groups[0].isVisible(), name

# The old Game chat card still opens the very same editor and controller.
legacy = next(card for card in window.overlaysInterface.findChildren(PushSettingCard)
              if card.titleLabel.text() == entry.text())
legacy.button.click()
opened = window.quickMessages._dialog
assert opened.isVisible() and opened.messages is window.quickMessages
entry.click()
assert window.quickMessages._dialog is opened
opened.reject()

# Media library starts a disk read when shown. Use the same running loop as the app.
async def check_media():
    media = window.mediaInterface
    async def visit(page):
        items[page.objectName()].widget.clicked.emit(True)
        await asyncio.sleep(0)
    await visit(media)
    media.catalog.obs.click()
    window._MainWindow__autoShowGameInfo()
    assert window.stackedWidget.currentWidget() is media and media.obs.isVisible()
    window.hide()
    window.show()
    await asyncio.sleep(0)
    assert media.obs.isVisible()
    await visit(window.overlaysInterface)
    await visit(media)
    assert media.catalog.isVisible()
    window._MainWindow__autoShowGameInfo()
    assert window.stackedWidget.currentWidget() is media and media.catalog.isVisible()
    # A direct selection (including the tray action) can still leave the library.
    window.checkAndSwitchTo(window.gameInfoInterface)
    await asyncio.sleep(0)
    assert window.stackedWidget.currentWidget() is window.gameInfoInterface
    await visit(media)

    window.setFixedSize(1280, 672)  # a 1280 x 720 screen with a taskbar
    for _ in range(3):
        await asyncio.sleep(0)
    hidden = window.navigationInterface.panel.scrollArea.verticalScrollBar().maximum()
    assert hidden == 0, hidden
    await media.aclose()

loop.run_until_complete(check_media())
print('pages opened', flush=True)
os._exit(0)
"""

OBS = NATIVE + """
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
assert app.platformName() == 'offscreen'
loop = QEventLoop(app)
asyncio.set_event_loop(loop)
""" + QUIET + """
from app.common import obs_launch
from app.common.config import cfg
from app.view import obs_launcher

async def check():
    with (patch.object(obs_launch, 'launch_obs', return_value='shown') as launch,
          patch.object(obs_launch, 'obs_running', return_value=False),
          patch.object(obs_launcher, 'QDesktopServices') as desktop):
        desktop.openUrl.return_value = True
        window = main.MainWindow()
        window.setFixedSize(1280, 672)
        window.navigationInterface.expand(useAni=False)
        for _ in range(4):
            await asyncio.sleep(0)
        action = window.startObsAction
        sidebar = window.navigationInterface.widget('startOBS')
        steam = window.navigationInterface.widget('startOBSSteam')
        page = window.stackedWidget.currentWidget()
        assert action in window.trayMenu.actions() and action.text() == sidebar.text() == 'Start OBS'
        assert action.viaSteam in window.trayMenu.actions()
        assert action.viaSteam.text() == steam.text() == 'Start OBS via Steam'
        assert sidebar.isVisible() and sidebar.isEnabled()
        assert steam.isVisible() and steam.isEnabled() and steam.y() >= sidebar.y() + sidebar.height()
        assert window.navigationInterface.panel.scrollArea.verticalScrollBar().maximum() == 0
        launch.assert_not_called()
        desktop.openUrl.assert_not_called()
        sidebar.click()
        assert not sidebar.isEnabled() and not window.mediaInterface.obs.start.isEnabled()
        assert not steam.isEnabled() and not window.mediaInterface.obs.startViaSteam.isEnabled()
        await action._task
        assert window.stackedWidget.currentWidget() is page
        assert sidebar.isEnabled() and window.mediaInterface.obs.start.isEnabled()
        assert steam.isEnabled() and window.mediaInterface.obs.startViaSteam.isEnabled()
        steam.click()
        assert not action.isEnabled() and not sidebar.isEnabled()
        await action._task
        assert window.stackedWidget.currentWidget() is page
        assert desktop.openUrl.call_count == 1 and desktop.openUrl.call_args.args[0].toString() == 'steam://run/1905180'
        action._delay.stop()
        action._delay.timeout.emit()
        print('sidebar')
        window.hide()
        action.trigger()
        await action._task
        assert not window.isVisible()
        assert launch.call_count == 2 and not cfg.get(cfg.obsEnabled)
        action.viaSteam.trigger()
        await action._task
        assert not window.isVisible() and desktop.openUrl.call_count == 2 and launch.call_count == 2
        print('tray')
        window.closing.emit()
        action.trigger()
        action.viaSteam.trigger()
        assert launch.call_count == 2 and desktop.openUrl.call_count == 2 and action._task is None
        print('closed', flush=True)

loop.run_until_complete(check())
os._exit(0)
"""

# main.py itself, and Quit in the tray menu; `case` says what is on the screen
QUIT = NATIVE + """
import main as program
""" + QUIET + """
from PySide6.QtCore import QTimer
from app.common.config import cfg
from app.view import client_tools_interface as tools

class Window(main.MainWindow):
    def __init__(self):
        super().__init__()
        self.closing.connect(lambda: print('closing', flush=True))
        QTimer.singleShot(500, getattr(self, case))

    def quit(self):
        self.trayMenu.actions()[-1].trigger()

    def tray(self):
        assert QApplication.platformName() == 'offscreen'
        cfg.set(cfg.enableCloseToTray, True)
        self.close()
        assert not self.isVisible()
        self.quit()

    def tray_and_never_asked(self):
        self.hide()
        self.quit()

    def dialog(self):
        box, = self.findChildren(main.MessageBox)
        assert box.isVisible()
        return box

    def quit_dialog(self):
        assert self.dialog()
        self.quit()

    def question(self, then):
        async def work():
            for _ in range(20):
                await asyncio.sleep(0.05)
        job = asyncio.ensure_future(work())
        main.liveClientPoller.aclose = lambda: job  # the end waits for work that goes on meanwhile
        QTimer.singleShot(300, then)
        self.close()

    def question_open(self):
        self.question(self.quit_dialog)

    def question_exit(self):
        self.question(lambda: self.dialog().cancelButton.click())

    def signed_skin(self):
        card = tools.ProfileBackgroundCard('', '', parent=self.clientToolsInterface)
        card.chosenSkinId = 1
        QTimer.singleShot(300, self.quit_dialog)
        tools.connector.manager = Mock()
        card._ProfileBackgroundCard__onApplyButtonClicked()

main.MainWindow = Window
program.main()
print('answer:', cfg.get(cfg.enableCloseToTray))
print('ended', flush=True)
os._exit(0)
"""


class MainWindowStartTest(unittest.TestCase):
    def run_it(self, code, *lines):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, QT_QPA_PLATFORM='offscreen', SERAPHINE_CONFIG_DIR=home, APPDATA=home,
                       HOME=home, USERPROFILE=home, PYTHONIOENCODING='utf-8')
            r = subprocess.run([sys.executable, '-X', 'faulthandler', '-c', code], cwd=ROOT, env=env,
                               capture_output=True, encoding='utf-8', errors='replace', timeout=120)
        self.assertEqual(r.stdout.splitlines()[-3:], list(lines), r.stdout[-2000:] + r.stderr[-4000:])
        self.assertEqual(r.returncode, 0, r.stderr[-4000:])
        self.assertNotIn('Traceback (most recent call last)', r.stderr, r.stderr[-4000:])

    def test_the_main_window_starts_and_takes_a_size_and_opens_its_pages(self):
        self.run_it(START, 'started', 'size chosen', 'pages opened')

    def test_start_obs_from_the_sidebar_or_tray_without_switching_pages(self):
        self.run_it(OBS, 'sidebar', 'tray', 'closed')

    def test_quit_in_the_tray_menu_ends_seraphine(self):
        for case, answer in (('tray', True), ('tray_and_never_asked', None), ('question_open', None),
                             ('question_exit', False), ('signed_skin', None)):
            with self.subTest(case=case):
                self.run_it(f'case = {case!r}\n' + QUIT, 'closing', f'answer: {answer}', 'ended')


if __name__ == '__main__':
    unittest.main()
