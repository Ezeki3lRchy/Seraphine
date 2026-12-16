"""Language preferences and the catalogs loaded from source and packaged builds."""
from pathlib import Path
import re
import unittest
from xml.etree import ElementTree

from PySide6.QtCore import QLocale, QTranslator
from PySide6.QtWidgets import QApplication

from app.common.config import Language, cfg, isChineseText
from app.components.scoreboard import QUEUE_SHORT_NAMES, queueShortName
from app.lol.connector import JsonManager
from app.lol.formatting import translateTier


I18N = Path(__file__).resolve().parents[1] / "app/resource/i18n"
NEW_LANGUAGES = (Language.JAPANESE, Language.KOREAN, Language.FRENCH)


def messages(code):
    tree = ElementTree.parse(I18N / f"Seraphine.{code}.ts")
    return {(context.findtext("name"), message.findtext("source")): message.find("translation")
            for context in tree.iter("context") for message in context.iter("message")
            if message.find("translation").get("type") not in {"obsolete", "vanished"}}


class LanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_saved_preferences(self):
        self.assertIs(cfg.language.defaultValue, Language.ENGLISH)
        self.assertTrue(cfg.language.restart)
        serializer = cfg.language.serializer
        codes = ["en_US", "zh_CN", "ja_JP", "ko_KR", "fr_FR", "Auto"]
        self.assertEqual([serializer.serialize(item) for item in cfg.language.options], codes)
        for item in Language:
            self.assertIs(serializer.deserialize(serializer.serialize(item)), item)
        for invalid in (None, "", "unsupported", 12):
            self.assertIs(serializer.deserialize(invalid), Language.ENGLISH)

    def test_system_choice_resolves_to_a_supported_catalog(self):
        self.addCleanup(QLocale.setDefault, QLocale())
        self.addCleanup(setattr, cfg.language, "value", cfg.language.value)
        cfg.language.value = Language.AUTO
        for system, expected in (("fr_CA", "fr_FR"), ("ja_JP", "ja_JP"), ("ko_KR", "ko_KR"),
                                 ("zh_CN", "zh_CN"), ("de_DE", "en_US"), ("en_GB", "en_US")):
            with self.subTest(system=system):
                QLocale.setDefault(QLocale(system))
                self.assertEqual(Language.AUTO.locale().name(), expected)
                self.assertEqual(cfg.language.serialize(), "Auto")
                self.assertEqual(isChineseText(), expected == "zh_CN")
                self.assertEqual(Language.ENGLISH.locale().name(), "en_US")

    def test_compiled_catalogs_match_sources_and_preserve_fields(self):
        required = messages("zh_CN").keys()
        fields = re.compile(r"%\d+|\{[^}]*\}")
        for language in NEW_LANGUAGES:
            catalog = messages(language.code)
            self.assertFalse(required - catalog.keys(), language.code)
            translator = QTranslator()
            self.assertTrue(translator.load(language.locale(), "Seraphine", ".", str(I18N)))
            self.assertEqual(translator.language(), language.code)
            for (context, source), entry in catalog.items():
                key = language.code, context, source
                self.assertIsNone(entry.get("type"), key)
                self.assertTrue((entry.text or "").strip(), key)
                self.assertCountEqual(fields.findall(source), fields.findall(entry.text), key)
                self.assertEqual(source.count("\n"), entry.text.count("\n"), key)
                self.assertEqual(translator.translate(context, source), entry.text, key)

    def test_dynamic_game_labels(self):
        queues = [{"id": 420, "mapId": 11, "name": "排位赛 单排/双排"},
                  {"id": 440, "mapId": 11, "name": "Ranked Flex"},
                  {"id": 99999, "mapId": 11, "name": "Future mode"}]
        manager = JsonManager([], [], [], queues, [], {}, {}, [])
        self.addCleanup(setattr, cfg.language, "value", cfg.language.value)
        for language, diamond, rift, solo, flex in (
            (Language.JAPANESE, "ダイヤモンド", "サモナーズリフト", "ソロ／デュオ", "フレックス"),
            (Language.KOREAN, "다이아몬드", "소환사의 협곡", "솔로/듀오", "자유 랭크"),
            (Language.FRENCH, "Diamant", "Faille de l’invocateur", "Solo/Duo", "Flex"),
        ):
            with self.subTest(language=language):
                cfg.language.value = language
                translator = QTranslator()
                self.assertTrue(translator.load(language.locale(), "Seraphine", ".", str(I18N)))
                self.app.installTranslator(translator)
                try:
                    self.assertEqual(translateTier("DIAMOND"), diamond)
                    self.assertEqual(manager.getNameMapByQueueId(420), {"name": solo, "map": rift})
                    self.assertEqual(manager.getNameMapByQueueId(440)["name"], flex)
                    self.assertEqual(queueShortName(440, "Ranked Flex"), flex)
                    self.assertEqual(manager.getNameMapByQueueId(99999)["name"], "Future mode")
                    for source in [*manager.queueNames.values(), *QUEUE_SHORT_NAMES.values()]:
                        self.assertTrue(translator.translate("GameMode", source), source)
                finally:
                    self.app.removeTranslator(translator)
