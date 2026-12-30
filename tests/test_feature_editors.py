"""Numeric values must remain visible after the Fluent style is applied on Qt 6.12."""
from pathlib import Path

from app.components.history_filters import AdvancedHistoryDialog
from app.view.review_retention import RetentionDialog
from tests.layout_case import LayoutTestCase


class NumericEditorTests(LayoutTestCase):
    def check_editor(self, dialog, field):
        self.addCleanup(dialog.reject)
        dialog.show()
        self.app.processEvents()
        field.setValue(field.maximum())
        editor = field.lineEdit()
        self.assertTrue(editor.isVisible())
        self.assertGreaterEqual(editor.width(), editor.fontMetrics().horizontalAdvance(field.text()))

    def test_match_count_visible(self):
        dialog = AdvancedHistoryDialog(None, {}, {}, True)
        self.check_editor(dialog, dialog.count)

    def test_storage_limit_and_units_visible(self):
        dialog = RetentionDialog(Path('Videos'), 0, None)
        self.check_editor(dialog, dialog.size)
