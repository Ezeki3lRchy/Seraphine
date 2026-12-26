"""The sizes the main window can have, all 16:9 like the League client's own window.

With the navigation expanded, every one of them leaves the recording player a 16:9 picture
area (tests/test_media_interface.py)."""
from PySide6.QtCore import QSize

WINDOW_SIZES = (QSize(1280, 720), QSize(1440, 810), QSize(1600, 900), QSize(1920, 1080))
DEFAULT_WINDOW_SIZE = WINDOW_SIZES[1]


def fits(size: QSize, area: QSize) -> bool:
    return size.boundedTo(area) == size


def fittingSize(wanted: QSize, area: QSize) -> QSize:
    """
    The wanted size, or the largest smaller one that the screen area holds. An area too small
    for all of them gets the smallest one, cut to the area.
    """
    held = [size for size in WINDOW_SIZES if size.width() <= wanted.width() and fits(size, area)]
    return held[-1] if held else WINDOW_SIZES[0].boundedTo(area)
