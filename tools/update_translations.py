"""Refresh Qt Linguist sources or compile the completed Seraphine catalogs."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import PySide6


ROOT = Path(__file__).resolve().parents[1]
I18N = ROOT / "app/resource/i18n"
QT = Path(PySide6.__file__).parent


def extra_sources():
    """lupdate sees neither the client's mode strings nor Fluent's own controls."""
    modes = json.loads((I18N / "gamemodes.json").read_text(encoding="utf-8"))
    messages = {
        "GameMode": [*modes.values(), "Special map", "Summoner's Rift", "Howling Abyss",
                     "Draft", "Solo/Duo", "Blind", "Flex", "Swiftplay", "Quickplay",
                     "Ranked 5s", "ARAM Clash", "ARURF", "URF", "Practice"],
        "SwitchSettingCard": ["On", "Off"],
        "SwitchButton": ["On", "Off"],
        "NavigationPanel": ["Back", "Close Navigation", "Open Navigation"],
        "EditMenu": ["Cut", "Copy", "Paste", "Cancel", "Select all"],
        "LabelContextMenu": ["Copy", "Select all"],
        "MessageBox": ["OK", "Cancel"],
        "MessageBoxBase": ["OK", "Cancel"],
        "ColorDialog": ["OK", "Cancel", "Edit Color", "Red", "Green", "Blue", "Opacity"],
        "ColorPickerButton": ["Choose "],
        "PipsPager": ["Next Page", "Previous Page"],
    }
    return "\n".join(f"QT_TRANSLATE_NOOP({json.dumps(context)}, {json.dumps(source)})"
                     for context, sources in messages.items() for source in sources)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compile", action="store_true", help="compile .qm files instead of extracting text")
    args = parser.parse_args()
    catalogs = sorted(I18N.glob("Seraphine.*.ts"))
    suffix = ".exe" if sys.platform == "win32" else ""
    if args.compile:
        subprocess.run([QT / ("lrelease" + suffix), *catalogs], check=True)
        return

    sources = sorted((ROOT / "app").rglob("*.py"))
    with tempfile.TemporaryDirectory() as folder:
        extra = Path(folder) / "extra.py"
        extra.write_text(extra_sources(), encoding="utf-8")
        for catalog in catalogs:
            # Chinese uses the client's original labels and Fluent's bundled translation.
            inputs = [] if catalog.name == "Seraphine.zh_CN.ts" else [extra, "-locations", "none"]
            subprocess.run([QT / ("lupdate" + suffix), *sources, *inputs, "-ts", catalog], check=True)


if __name__ == "__main__":
    main()
