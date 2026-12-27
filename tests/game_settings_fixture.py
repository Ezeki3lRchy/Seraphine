"""Made-up settings files in the layout League writes them, for the game settings tests."""
import json
import os
import tempfile

PERSISTED = "PersistedSettings.json"

ACCOUNT = {
    "Game.cfg": {
        "Accessibility": {"ColorGamma": "0.5000"},
        "Chat": {"EnableChatFilter": "1"},
        "General": {"CameraMode": "0", "CfgVersion": "16.24.1", "GameMouseSpeed": "10"},
        "HUD": {"MinimapScale": "1.8000", "Movement Mode": "0", "ShowTimestamps": "0"},
        "Volume": {"MasterMute": "0", "MasterVolume": "0.7500"},
    },
    "Input.ini": {
        "GameEvents": {"evtCastSpell1": "[q]", "evtCastSpell2": "[w]", "evtOpenShop": "[p]",
                       "evtSelectSelf": "[F1],[,]", "evtToggleSomething": "[<Unbound>]"},
        "Quickbinds": {"evtCastSpell1smart": "0"},
        "WASD": {"MoveUp": "[w]"},
    },
}

GAME_CFG = "\r\n".join((
    "", "[General]", "GameMouseSpeed=10", "WindowMode=2", "Width=1920", "Height=1080",
    "NewKeyOfAPatch=a=b", "", "[HUD]", "MinimapScale=1.8000", "Movement Mode=0", "",
    "[Performance]", "ShadowQuality=2", "FrameCapType=5", "", "[Voice]",
    "InputDevice=Somebody's microphone", "InputVolume=0.7500", "", "[Mobile]", "UserId=12345"))

INPUT_INI = "\r\n".join((
    "[GameEvents]", "evtCastSpell1=[q]", "evtOpenShop=[p]", "evtSelectSelf=[F1],[,]", "",
    "[Quickbinds]", "evtCastSpell1smart=0"))


def persisted(files=None, indent=4):
    files = ACCOUNT if files is None else files
    return json.dumps({"description": "Editing it is not recommended.", "files": [
        {"name": file, "sections": [
            {"name": section, "settings": [{"name": n, "value": v} for n, v in values.items()]}
            for section, values in sections.items()]}
        for file, sections in files.items()]}, indent=indent, ensure_ascii=False)


TEXTS = {PERSISTED: persisted(), "game.cfg": GAME_CFG, "input.ini": INPUT_INI}


def notRunning():
    return False


class Folders:
    """Mixin for TestCase: ``self.lol`` is an install folder with the three files in its
    ``Config`` folder (``self.folder``), ``self.root`` the app's own empty config folder."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = os.path.realpath(tmp.name)
        self.root = os.path.join(base, "app")
        self.lol = os.path.join(base, "League of Legends")
        self.folder = os.path.join(self.lol, "Config")
        os.makedirs(self.folder)
        # a read-only file cannot be removed on Windows
        self.addCleanup(self.unlockAll)
        for name, text in TEXTS.items():
            self.write(name, text)

    def unlockAll(self):
        for folder, _, names in os.walk(self.lol):
            for name in names:
                os.chmod(os.path.join(folder, name), 0o644)

    def path(self, name):
        return os.path.join(self.folder, name)

    def write(self, name, text):
        with open(self.path(name), "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))

    def read(self, name):
        with open(self.path(name), "rb") as f:
            return f.read().decode("utf-8", "surrogateescape")

    def texts(self):
        return {name: self.read(name) for name in sorted(os.listdir(self.folder))}
