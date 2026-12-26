"""Offscreen checks for long values at the narrowest supported page sizes."""
from unittest.mock import patch

from PySide6.QtCore import QPoint, QSignalBlocker, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QSpinBox, QStyle, QStyleOptionButton

from app.common import game_settings
from app.components.multi_lol_path_setting import PathDraggableWidget
from app.lol.recording_review import Games, Profile
from app.view.auxiliary_interface import AuxiliaryInterface
from app.view.review_catalog import ReviewCatalog
from app.view.setting_interface import SettingInterface
from app.view.start_interface import StartInterface
from tests.layout_case import LOCALES, PAGE_WIDTH, LayoutTestCase

FOLDER = "D:/Games & Clients/" + "League of Legends/" * 10 + "Live"


class SettingsMediaLayoutTest(LayoutTestCase):
    def test_client_path_keeps_both_ends_and_launch_value(self):
        page = StartInterface()
        page._setFolders(["C:/Games", FOLDER])
        self.show(page, PAGE_WIDTH)
        combo = page.pathComboBox
        combo.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(page.width(), PAGE_WIDTH)
        self.assertTrue(page.rect().contains(combo.geometry()))
        self.assertEqual(combo.currentText(), FOLDER)
        option = QStyleOptionButton()
        combo.initStyleOption(option)
        width = combo.style().subElementRect(QStyle.SE_PushButtonContents, option, combo).width()
        self.assertEqual(option.text.replace("&&", "&"), combo.fontMetrics().elidedText(FOLDER, Qt.ElideMiddle, width))
        self.assertTrue(option.text.startswith("D:/Games &&"))
        self.assertTrue(option.text.endswith("Live"))

    def test_folder_editor_never_saves_or_reopens_a_shortened_path(self):
        picker = PathDraggableWidget([FOLDER])
        self.show(picker, 450)
        row = picker.items[0]
        self.assertNotEqual(row.label.text(), FOLDER)
        self.assertTrue(row.label.text().endswith("Live"))
        self.assertEqual(picker.getCurrentPaths(), [FOLDER])
        changed = FOLDER + "2"
        with patch("app.components.multi_lol_path_setting.QFileDialog.getExistingDirectory", return_value=changed) as pick:
            row.editButton.click()
        self.assertEqual(pick.call_args.args[-1], FOLDER)
        self.assertEqual(picker.getCurrentPaths(), [changed])
        self.assertTrue(row.label.text().endswith("Live2"))
        self.assertIn("Live2", row.label.toolTip())

    def test_numeric_values_fit_after_expansion_and_restyling(self):
        settings, auxiliary = SettingInterface(), AuxiliaryInterface()
        self.show(settings, PAGE_WIDTH)
        self.show(auxiliary, PAGE_WIDTH)
        for page, section, names, count in (
            (settings, "functions", ("apiConcurrencyCount", "careerGamesCount", "obsCard"), 3),
            (auxiliary, "bp", ("autoAcceptMatchingCard", "autoBanChampionsCard"), 2),
            (auxiliary, "game", ("autoMatchmakingCard",), 3),
        ):
            page.tabs.setCurrentItem(section)
            self.app.processEvents()
            boxes = []
            for name in names:
                card = getattr(page, name)
                card.setExpand(True)
                card.expandAni.setCurrentTime(card.expandAni.duration())
                self.app.processEvents()
                boxes.extend(card.findChildren(QSpinBox))
            self.assertEqual(len(boxes), count)
            for index, box in enumerate(boxes):
                for restyle in (False, True):
                    with self.subTest(section=section, index=index, restyle=restyle):
                        if restyle:
                            box.setStyle(self.app.style())
                            self.app.processEvents()
                        edit = box.lineEdit()
                        self.assertTrue(edit.isVisible())
                        self.assertGreaterEqual(edit.width(), edit.fontMetrics().horizontalAdvance(str(box.maximum())) + 4)
                        self.assertTrue(box.rect().contains(edit.geometry()))
                        self.assertFalse(edit.geometry().intersects(box.upButton.geometry()))
                        self.assertFalse(edit.geometry().intersects(box.downButton.geometry()))
            if section == "functions":
                box = settings.apiConcurrencyCount.lineEdit
                box.selectAll()
                QTest.keyClicks(box, "17")
                box.interpretText()
                self.assertEqual(box.value(), 17)
                self.assertEqual(box.lineEdit().text(), "17")

    def test_long_backup_keeps_actions_onscreen_and_translated_header_readable(self):
        self.enterContext(self.translated("fr_FR"))
        name = "W" * game_settings.MAX_NAME
        page = AuxiliaryInterface()
        self.show(page, PAGE_WIDTH)
        with patch.object(game_settings, "listBackups", return_value=[dict(name=name, time=1700000000, auto=False)]):
            page.tabs.setCurrentItem("client")
        card = page.gameSettingsBackupCard
        self.app.processEvents()
        card.setExpand(True)
        card.expandAni.setCurrentTime(card.expandAni.duration())
        self.app.processEvents()
        label = card.card.contentLabel
        self.assertTrue(label.wordWrap())
        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        self.assertGreaterEqual(card.backupButton.width(), card.backupButton.sizeHint().width())
        row = card.rows[0]
        self.assertEqual(row.name, name)
        for button in (row.importButton, row.deleteButton):
            topLeft = button.mapTo(card.viewport(), QPoint())
            self.assertTrue(card.viewport().rect().contains(button.rect().translated(topLeft)))
        self.assertLess(row.nameLabel.geometry().right(), row.timeLabel.x())
        self.assertEqual(card.horizontalScrollBar().maximum(), 0)

    def test_media_path_refits_when_the_filter_changes_without_a_window_resize(self):
        catalog = ReviewCatalog()
        self.show(catalog, 820 - 56)  # offline review window minus the two margins
        profile = Profile("player", "EUW1")
        catalog.setProfiles((profile,), profile, profile)
        catalog.setLocation(FOLDER)
        self.app.processEvents()
        self.assertGreaterEqual(catalog.source.width(), catalog.source.sizeHint().width())
        location = catalog.location
        for width, tag in ((764, "vision"), (764, ""), (1500, ""), (764, "vision")):
            catalog.resize(width, 570)
            catalog.tag = tag
            catalog.render(())
            self.app.processEvents()
            self.assertEqual(location.text(), location.fontMetrics().elidedText(
                FOLDER, Qt.ElideMiddle, location.contentsRect().width()))
            self.assertTrue(location.text().endswith("Live"))

    def test_media_filters_fit_beside_the_search_in_every_language(self):
        profile = Profile("player", "EUW1")
        games = Games((("Aurelion Sol, " * 4, 12), ("Ahri", 3)), (("Ranked Solo/Duo " * 4, 15),), 8, 7, 15, 2)
        for code in LOCALES:
            with self.subTest(code=code), self.translated(code):
                catalog = ReviewCatalog()
                self.show(catalog, 820 - 56)  # offline review window minus the two margins
                catalog.setProfiles((profile,), profile, profile)
                catalog.setGames(games)
                catalog.render(())
                self.app.processEvents()
                self.assertEqual(catalog.width(), 820 - 56)
                row = (catalog.champion, catalog.outcome, catalog.queue, catalog.search)
                for index in (0, 1):
                    for box in row[:3]:
                        with QSignalBlocker(box):
                            box.setCurrentIndex(index)
                    self.app.processEvents()
                    self.assertTrue(all(w.isVisible() and catalog.rect().contains(w.geometry()) for w in row))
                    for left, right in zip(row, row[1:]):
                        self.assertLess(left.geometry().right(), right.x())
                    if index == 0:
                        for box in row[:3]:
                            self.assertGreaterEqual(box.width(), box.sizeHint().width())
