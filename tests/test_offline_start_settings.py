"""The Start page's line about looking players up with no client, and "Delete cache" in
Settings, which also deletes the game data kept for player pages without a client.

Built offscreen; the icon folders and the config folder are temp folders."""
import contextlib
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.lol import static_source
from app.view import setting_interface as settings
from app.view import start_interface as start

LINE = "With the client closed you can still look up players on the Career page."


class StartPageLineTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(cfg.set, cfg.lolFolder, cfg.get(cfg.lolFolder), save=False)
        cfg.set(cfg.lolFolder, [], save=False)
        self.page = start.StartInterface()
        self.addCleanup(QApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)

    def connect(self):
        with mock.patch.object(start, 'connector', mock.Mock(pid=1, port=2, token='t')):
            self.page.hideLoadingPage()

    def test_line_is_shown_only_while_no_client_is_connected(self):
        label = self.page.offlineLabel
        self.assertEqual(label.text(), LINE)
        self.assertFalse(label.isHidden())
        self.connect()
        self.assertTrue(label.isHidden())
        self.page.showLoadingPage()
        self.assertFalse(label.isHidden())
        self.assertEqual(label.text(), LINE)

    def test_line_sits_under_the_other_texts_and_wraps(self):
        self.page.resize(900, 600)
        self.page.show()
        QApplication.processEvents()
        label = self.page.offlineLabel
        self.assertTrue(label.isVisible())
        self.assertTrue(label.wordWrap())
        for above in (self.page.label1, self.page.pushButton, self.page.label3,
                      self.page.label2, self.page.pathComboBox):
            self.assertGreater(label.geometry().top(), above.geometry().bottom())
        self.assertLessEqual(label.geometry().right(), self.page.width())

    def test_connected_layout_is_the_one_without_the_line(self):
        self.page.resize(900, 600)
        self.page.show()
        self.connect()
        QApplication.processEvents()
        with_line = [w.geometry() for w in (self.page.label1, self.page.pushButton, self.page.label2)]

        # the same page with the label taken out of the layout
        self.page.vBoxLayout.removeWidget(self.page.offlineLabel)
        self.page.vBoxLayout.activate()
        QApplication.processEvents()
        without = [w.geometry() for w in (self.page.label1, self.page.pushButton, self.page.label2)]
        self.assertEqual(with_line, without)

    def test_both_themes_give_the_line_a_text_colour(self):
        for theme in ('light', 'dark'):
            with self.subTest(theme=theme):
                with open(f'app/resource/qss/{theme}/start_interface.qss', encoding='utf-8') as f:
                    sheet = f.read()
                rule = sheet[sheet.index('QLabel#offlineLabel'):]
                rule = rule[:rule.index('}')]
                self.assertIn('color:', rule)


class DeleteCacheTest(unittest.TestCase):

    delete = staticmethod(settings.SettingInterface._SettingInterface__onDeleteButtonClicked)

    def setUp(self):
        # the handler deletes icon files under the working folder: give it its own
        self.root = tempfile.mkdtemp(prefix='seraphine-delete-cache-')
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.chdir(self.root))
        self.icon = os.path.join(self.root, 'app', 'resource', 'game', 'item icons', '1001.png')
        os.makedirs(os.path.dirname(self.icon))
        with open(self.icon, 'wb') as f:
            f.write(b'png')

    def test_delete_cache_also_clears_the_mirror_copies(self):
        with mock.patch.object(settings.static_source, 'clearCache') as clear:
            self.delete(None)
        clear.assert_called_once_with()
        self.assertFalse(os.path.exists(self.icon))

    def test_the_saved_game_data_is_gone_and_the_manager_forgotten(self):
        config = tempfile.mkdtemp(prefix='seraphine-delete-cache-config-')
        copy = os.path.join(config, 'static', 'default', 'items.json')
        os.makedirs(os.path.dirname(copy))
        with open(copy, 'w', encoding='utf-8') as f:
            f.write('[]')
        other = os.path.join(config, 'saved_players.json')
        with open(other, 'w', encoding='utf-8') as f:
            f.write('{}')
        with mock.patch.object(static_source, 'config_dir', lambda: config), \
                mock.patch.object(static_source, 'manager', object()):
            self.delete(None)
            self.assertIsNone(static_source.manager)
        self.assertFalse(os.path.exists(os.path.join(config, 'static')))
        self.assertTrue(os.path.exists(other))
        self.assertFalse(os.path.exists(self.icon))


if __name__ == '__main__':
    unittest.main()
