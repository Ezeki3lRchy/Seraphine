import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.components.history_filters import FilterPicker, Flyout


class HistoryPickerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.picker = FilterPicker('Played with')
        self.addCleanup(self.picker.deleteLater)
        self.picker.setOptions({'old': 'Old', 'same': 'Same'})

    def openPicker(self):
        self.picker.click()
        popup, = [w for w in self.picker.findChildren(Flyout) if w.isVisible()]
        return popup

    def test_refresh_closes_picker_and_stops_appending_to_old_list(self):
        popup = self.openPicker()
        self.addCleanup(popup.close)
        self.picker.addOption('late', 'Late')
        self.assertEqual(popup.view.items.count(), 3)
        popup.view.items.item(2).setCheckState(Qt.Checked)
        self.picker.setOptions({})
        self.picker.addOption('new', 'New')
        self.assertFalse(popup.isVisible())
        self.assertEqual(popup.view.items.count(), 3)
        self.assertEqual(self.picker.options, {'late': 'Late', 'new': 'New'})

    def test_stale_items_cannot_change_reopened_picker_even_for_reused_keys(self):
        old = self.openPicker()
        self.picker.setOptions({'same': 'Renamed'})
        old.close()
        # The old list survives until Qt processes its deferred deletion.
        current = self.openPicker()
        self.addCleanup(current.close)
        old.view.items.item(1).setCheckState(Qt.Checked)
        self.assertFalse(self.picker.selected)
        old.view.items.item(0).setCheckState(Qt.Checked)
        self.assertFalse(self.picker.selected)
        current.view.items.item(0).setCheckState(Qt.Checked)
        self.assertEqual(self.picker.selected, {'same'})
        self.picker.setOptions({})
        self.assertEqual(self.picker.toolTip(), 'Renamed')

    def test_returning_player_updates_open_picker_search_and_tooltip(self):
        self.openPicker().view.items.item(0).setCheckState(Qt.Checked)
        self.picker.setOptions({})
        popup = self.openPicker()
        self.addCleanup(popup.close)
        popup.view.search.setText('new')
        item = popup.view.items.item(0)
        self.assertTrue(item.isHidden())
        self.picker.addOption('old', 'New#NA1')
        self.assertEqual(self.picker.toolTip(), 'New#NA1')
        self.assertEqual(popup.view.items.count(), 1)
        self.assertEqual(item.text(), 'New#NA1')
        self.assertFalse(item.isHidden())
        self.assertEqual(item.checkState(), Qt.Checked)
        item.setCheckState(Qt.Unchecked)
        self.assertEqual(self.picker.options, {'old': 'New#NA1'})

    def test_clear_removes_only_absent_players(self):
        items = self.openPicker().view.items
        items.item(0).setCheckState(Qt.Checked)
        items.item(1).setCheckState(Qt.Checked)
        self.picker.setOptions({})
        self.picker.addOption('same', 'Same')
        self.picker.clear()
        self.assertEqual(self.picker.options, {'same': 'Same'})
        self.assertFalse(self.picker.toolTip())
        self.picker.setOptions({})
        self.assertFalse(self.picker.isEnabled())

    def test_unchecking_absent_player_removes_option_until_they_return(self):
        self.openPicker().view.items.item(0).setCheckState(Qt.Checked)
        self.picker.setOptions({'same': 'Same'})
        popup = self.openPicker()
        self.addCleanup(popup.close)
        items = popup.view.items
        stale = items.item(0)
        stale.setCheckState(Qt.Unchecked)
        self.assertEqual(self.picker.options, {'same': 'Same'})
        self.assertEqual(items.count(), 1)
        self.picker.addOption('old', 'Returned')
        self.assertEqual(items.count(), 2)
        stale.setCheckState(Qt.Checked)
        self.assertFalse(self.picker.selected)
        items.item(1).setCheckState(Qt.Checked)
        self.assertEqual(self.picker.toolTip(), 'Returned')
