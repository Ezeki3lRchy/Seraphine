"""Measure offscreen widget creation, first paint, and repeat visits separately."""
import argparse
import cProfile
import os
import pstats
from statistics import median
from time import perf_counter

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from app.view.setting_interface import SettingInterface
from app.view.automation_interface import AutomationInterface
from app.view.client_tools_interface import ClientToolsInterface
from app.view.overlays_interface import OverlaysInterface
from app.view.career_interface import CareerInterface
from app.view.search_interface import GameDetailView


def sample(view):
    start = perf_counter()
    page = view()
    created = perf_counter()
    page.resize(1024, 720)
    page.show()
    QApplication.processEvents()
    page.grab()
    painted = perf_counter()
    page.hide()
    QApplication.processEvents()
    again = perf_counter()
    page.show()
    QApplication.processEvents()
    page.grab()
    end = perf_counter()
    page.close()
    page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    QApplication.processEvents()
    return [1000 * t for t in (created-start, painted-created, painted-start, end-again)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=9)
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()
    app = QApplication([])
    print("median ms                 create   paint    total   repeat")
    for view in (SettingInterface, AutomationInterface, OverlaysInterface, ClientToolsInterface,
                 CareerInterface, GameDetailView):
        sample(view)
        samples = [sample(view) for _ in range(args.runs)]
        print(f"{view.__name__:24}", *(f"{median(values):7.2f}" for values in zip(*samples)), flush=True)
        if args.profile:
            profiler = cProfile.Profile()
            profiler.runcall(sample, view)
            pstats.Stats(profiler).strip_dirs().sort_stats("tottime").print_stats(12)

    for view, keys in ((SettingInterface, ("history", "appearance", "update", "general")),):
        page = view()
        page.resize(1024, 720)
        page.show()
        app.processEvents()
        times = {key: [] for key in keys}
        for _ in range(args.runs + 1):
            for key in keys:
                start = perf_counter()
                page.tabs.setCurrentItem(key)
                app.processEvents()
                page.grab()
                times[key].append(1000 * (perf_counter() - start))
        print(view.__name__, "first / repeat (ms)")
        for key, (first, *repeat) in times.items():
            print(f"{key:24} {first:7.2f} {median(repeat):7.2f}")
        page.close()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
