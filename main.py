# coding:utf-8
import os
import sys
os.environ['QT_API'] = 'pyside6'
os.chdir(os.path.dirname(os.path.abspath(__file__)))

# --version / -v: 只需要版本号, 不导入界面 (MainWindow 会连带导入整个应用)
if __name__ == '__main__' and len(sys.argv) == 2 and sys.argv[1] in ['--version', '-v']:
    from app.common.config import VERSION, BETA
    print(BETA or VERSION)
    sys.exit(0)


def _selftest():
    """Release smoke test (hidden --selftest): import the whole app graph, create a
    QApplication, load all shipped translations and check bundled resources. Builds no
    window, starts no thread/timer/event loop, makes no request, writes no config.
    Exit code 0 on success, 1 on any failure (traceback printed)."""
    try:
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import QTranslator
        import qasync
        from qasync import QApplication
        from app.common.qfluentwidgets import FluentTranslator
        from app.common.config import VERSION, BETA, Language
        from app.common import platform
        from app.view.main_window import MainWindow  # noqa: F401
        from app.common import smooth_scroll  # noqa: F401  (imported lazily by main())

        if not qasync.QtCore.__name__.startswith('PySide6'):
            raise RuntimeError('qasync is not bound to PySide6')

        # Modules the app imports lazily inside functions (found by an AST scan of
        # app/); PyInstaller only bundles them via hiddenimports/analysis, so a
        # missing one would pass everything above and fail at runtime.
        #   qfluentwidgets smooth_scroll/scroll_bar: smooth_scroll.install()
        #   py7zr: update_stage._extract, used only for the Windows .7z update
        #       (macOS updates via .dmg and never imports it)
        #   win32*/pywintypes/winreg: app.common.platform (Windows only,
        #       pywin32 is installed only on win32)
        # Left out: PySide6.QtGui / os / pathlib (already loaded or stdlib).
        import importlib
        lazy = ['qfluentwidgets.common.smooth_scroll',
                'qfluentwidgets.components.widgets.scroll_bar',
                'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets',
                'app.view.review_player', 'app.lol.recording_transfer',
                'app.view.jungle_dialog', 'app.view.client_actions_dialogs',
                'app.lol.recording_lan', 'app.common.exit_diagnostics']
        if platform.IS_MACOS:
            # Foreground app detection is loaded only when Quick messages is enabled.
            from Cocoa import NSWorkspace  # noqa: F401
        if platform.IS_WINDOWS:
            lazy += ['py7zr', 'app.common.update_archive', 'win32api', 'win32gui', 'win32con', 'win32crypt', 'win32process',
                     'pywintypes', 'winreg']
        for name in lazy:
            importlib.import_module(name)

        app = QApplication([sys.argv[0]])

        for language in Language:
            if language in (Language.ENGLISH, Language.AUTO):
                continue
            locale = language.locale()
            translator = QTranslator()
            if not translator.load(locale, "Seraphine", ".", "./app/resource/i18n"):
                raise RuntimeError(f'could not load Seraphine.{language.code}.qm')
            if translator.language() != language.code or not translator.translate("MainWindow", "Settings"):
                raise RuntimeError(f'invalid translation in Seraphine.{language.code}.qm')
            FluentTranslator(locale)

        resources = [
            'app/resource/i18n/gamemodes.json',
            'app/resource/images/logo.png',
            'app/resource/images/game.png',
            'app/resource/icons/Alert_black.svg',
            'app/resource/qss/light/jungle_routes.qss',
            'app/resource/qss/dark/jungle_routes.qss',
            # the cooldown ledger's database and lane icons
            'app/resource/ledger/ledger_baseline.json',
            # the ARAM balance numbers
            'app/resource/aram/aram_buffs.json',
            # the names of the in-game settings
            'app/resource/options/names.json',
        ] + [f'app/resource/images/icon-position-{lane}.svg'
             for lane in ('top', 'jng', 'mid', 'bot', 'sup')]
        if platform.IS_WINDOWS:
            resources.append('app/resource/bin/fix_lcu_window.exe')
        missing = [r for r in resources if not os.path.exists(r)]
        if missing:
            raise RuntimeError('missing bundled resources: ' + ', '.join(missing))

        del app
        print(f'selftest OK {BETA or VERSION}')
        sys.exit(0)
    except SystemExit:
        raise
    except BaseException:
        import traceback
        text = traceback.format_exc()
        stream = sys.stderr or sys.stdout
        if stream is not None:
            stream.write(text)
        sys.exit(1)


if __name__ == '__main__' and len(sys.argv) == 2 and sys.argv[1] == '--selftest':
    _selftest()

from app.common import single_instance

# before the settings are read (see the module)
if __name__ == '__main__' and not single_instance.claim():
    sys.exit(0)

from PySide6.QtGui import QFont
from PySide6.QtCore import QLocale, Qt, QTranslator
from app.common.qfluentwidgets import FluentTranslator

# Ensure qasync bound to PySide6 (qfluentwidgets.py transiently sets
# sys.stdout=None, so never print here; raise to surface failures).
import qasync
if not qasync.QtCore.__name__.startswith('PySide6'):
    raise RuntimeError(
        "qasync is not bound to PySide6 (bound to "
        f"{qasync.QtCore.__name__!r}); ensure os.environ['QT_API']='pyside6' "
        "is set before any Qt import."
    )

from qasync import QApplication, QEventLoop
import asyncio
from app.common.config import BETA, VERSION, cfg
from app.common import platform
from app.common.error_policy import handleLoopException


def main():
    if sys.argv[1:] == ['--review'] or not single_instance.ownsLock():
        return _run()

    from app.common.exit_diagnostics import watch_session
    with watch_session(platform.config_dir(), BETA or VERSION) as previous:
        return _run(previous)


def _run(previous=None):
    if cfg.get(cfg.dpiScale) == "Auto":
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    else:
        os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
        os.environ["QT_SCALE_FACTOR"] = str(cfg.get(cfg.dpiScale))
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)

    font = QFont()
    font.setStyleStrategy(QFont.PreferAntialias)
    font.setHintingPreference(QFont.PreferFullHinting)
    QApplication.setFont(font)

    app = QApplication(sys.argv)
    app.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings)

    if platform.IS_MACOS:
        # The UI hardcodes Windows fonts (Segoe UI / Microsoft YaHei) in QSS and
        # QFont(...) calls; macOS lacks them, so Qt would fall back to an arbitrary
        # family with different metrics. Map them to native equivalents so spacing
        # and weight match. Windows is unaffected (these fonts exist there).
        for winFont, macFonts in (
            ('Segoe UI', ['SF Pro Text', '.AppleSystemUIFont', 'Helvetica Neue']),
            ('Microsoft YaHei', ['PingFang SC', 'Heiti SC']),
            ('Microsoft YaHei Light', ['PingFang SC', 'Heiti SC']),
            ('Microsoft YaHei UI', ['PingFang SC', 'Heiti SC']),
        ):
            QFont.insertSubstitutions(winFont, macFonts)

    eventLoop = QEventLoop(app)
    asyncio.set_event_loop(eventLoop)
    # Failed fire-and-forget tasks (and the app's own BaseException errors from an
    # @asyncSlot) end up here, not in sys.excepthook: route them through the same policy
    eventLoop.set_exception_handler(handleLoopException)

    appCloseEvent = asyncio.Event()
    app.aboutToQuit.connect(appCloseEvent.set)

    locale = cfg.get(cfg.language).locale()
    fluentTranslator = FluentTranslator(locale)
    seraphineTranslator = QTranslator()
    if locale.language() != QLocale.English and not seraphineTranslator.load(
            locale, "Seraphine", ".", "./app/resource/i18n"):
        from app.common.logger import logger
        logger.error(f"Could not load Seraphine.{locale.name()}.qm, using English", "main")

    app.installTranslator(fluentTranslator)
    app.installTranslator(seraphineTranslator)

    # 高刷新率平滑滚动 (替换 qfluentwidgets 的 60fps 滚动), 须在创建任何滚动区之前
    from app.common.smooth_scroll import install as installHighRefreshScroll
    installHighRefreshScroll()

    try:
        if sys.argv[1:] == ['--review']:
            from app.view.media_interface import reviewOffline
            eventLoop.run_until_complete(reviewOffline(app, appCloseEvent))
        else:
            from app.view.main_window import MainWindow
            w = MainWindow()
            w.show()
            if previous is not None:
                w.showPreviousExit(previous)
            listener = single_instance.Listener(w)
            w.closing.connect(listener.close)
            eventLoop.run_until_complete(appCloseEvent.wait())
    finally:
        eventLoop.close()


if __name__ == '__main__':
    main()
