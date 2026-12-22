"""ARAM balance card: the build tool on wiki-shaped pages, the bundled data, AramBuff and the
card shown over a champion portrait in Game Information. No request is made."""
import html
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import tempfile
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPointF
from PySide6.QtGui import QEnterEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from app.components import profile_level_icon_widget as plw
from app.lol import aram
from app.lol.aram import AramBuff
from app.view import game_info_interface as gi
from tests.test_premade_cards import player

ROOT = pathlib.Path(__file__).resolve().parent.parent
AATROX, AKALI, KINDRED = 266, 84, 203
NEUTRAL = {'damageDealt': 100, 'damageReceived': 100, 'healing': 100, 'shielding': 100,
           'attackSpeed': 100, 'energyRegeneration': 100, 'abilityHaste': 0, 'tenacity': 0}

LUA = '''-- <pre>
return {
  ["Aatrox"] = {
    ["id"]         = 266,
    ["title"]      = "The \\"Darkin\\" Blade",
    ["stats"] = {
      ["hp_lvl"]   = 84+1000/17,
      ["range"]    = 175,--see his passive, ["aram"] = {
      ["aram"] = {
        ["dmg_dealt"] = 1.05,
        ["dmg_taken"] = 1,
      },
      ["urf"] = {
        ["dmg_dealt"] = 1.15,
      },
    },
    ["role"]       = {"Juggernaut", "Diver"},
    ["skill_i"]    = {[1] = "Deathbringer Stance"}
  },
  ["Kai'Sa"] = {
  	["id"]         = 145,
    ["stats"] = {
      ["aram"] = {
        ["total_as"] = 1.025,
        ["energyregen_mod"] = 1.2,
        ["healing"] = 0.90,
        ["shielding"] = 1.1,
        ["tenacity"] = 1.2,
        ["ability_haste"] = -10,
      },
    },
  },
  ["Kled"] = {
    ["id"]         = 240,
    ["stats"] = {
      ["hp_base"]  = 410,
      --["aram"] = { this is pointless
        --["dmg_dealt"] = 1.05
      --},
    },
  },
  ["Kled & Skaarl"] = {
    ["id"]         = 240.1,
    ["stats"] = {},
  },
}
-- </pre>
-- [[Category:Lua]]
'''


def loadTool():
    spec = importlib.util.spec_from_file_location('build_aram_buffs', ROOT / 'tools' / 'build_aram_buffs.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def highlighted(lua):
    """The module page as the wiki serves it: documentation first, then the source, each token in a span"""
    def span(match):
        return f'<span class="s2">{html.escape(match.group())}</span>'

    code = re.sub(r'"[^"\n]*"|[\w.]+|[^\w\s"]', span, lua)
    return ('<html><body><pre>[1] = "name", etc.</pre><hr />'
            '<div class="mw-script mw-highlight mw-highlight-lang-lua mw-content-ltr" dir="ltr">'
            f'<pre><span></span>{code}</pre></div><p>CC BY-SA</p></body></html>')


def filled(lua, count=150):
    """`lua` with enough unchanged champions for the tool to accept it"""
    extra = ''.join(f'  ["Champion {i}"] = {{ ["id"] = {1000 + i}, ["stats"] = {{}} }},\n' for i in range(count))
    return lua.replace('return {\n', 'return {\n' + extra, 1)


class BuildToolTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = loadTool()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='aram-tool-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.out = os.path.join(self.tmp, 'aram_buffs.json')

    def run_(self, page, *args):
        """(exit code, stderr) of the tool on a saved page"""
        path = os.path.join(self.tmp, 'page.html')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(page)
        with mock.patch('sys.stdout', new=io.StringIO()), mock.patch('sys.stderr', new=io.StringIO()) as err, \
                mock.patch.object(self.tool, 'get', side_effect=AssertionError('a request')):
            code = self.tool.main(['--html', path, '--version', '16.24.1', '--out', self.out, *args])
        return code, err.getvalue()

    def test_highlighted_page(self):
        code, err = self.run_(highlighted(filled(LUA)))
        self.assertEqual((code, err), (0, ''))
        with open(self.out, encoding='utf-8') as f:
            data = json.load(f)
        champions = data['champions']
        self.assertEqual(data['patch'], '16.24')
        self.assertEqual(data['source'], {
            'name': 'League of Legends Wiki', 'url': self.tool.URL, 'license': 'CC BY-SA 3.0',
            'licenseUrl': 'https://creativecommons.org/licenses/by-sa/3.0/',
            'changes': 'Only the ARAM values; multipliers converted to percentages, ability haste '
                       'unchanged; neutral values added where the wiki lists no change'})
        self.assertEqual(len(champions), 153)  # the form with a fractional id is left out
        self.assertEqual(champions['266'], {'name': 'Aatrox', **NEUTRAL, 'damageDealt': 105})
        self.assertEqual(champions['145'], {
            'name': "Kai'Sa", 'damageDealt': 100, 'damageReceived': 100, 'healing': 90, 'shielding': 110,
            'attackSpeed': 102.5, 'energyRegeneration': 120, 'abilityHaste': -10, 'tenacity': 20})
        # no aram entry (here: commented out) is "no change", not a missing champion
        self.assertEqual(champions['240'], {'name': 'Kled', **NEUTRAL})

    def test_same_input_gives_the_same_bytes(self):
        self.run_(highlighted(filled(LUA)))
        first = pathlib.Path(self.out).read_bytes()
        self.run_(highlighted(filled(LUA)))
        self.assertEqual(pathlib.Path(self.out).read_bytes(), first)
        self.assertEqual(sorted(os.listdir(self.tmp)), ['aram_buffs.json', 'page.html'])  # no .tmp left

    def test_a_page_not_read_in_full_exits_1_and_writes_nothing(self):
        good = filled(LUA)
        for name, page, message in (
            ('no source', '<html><body>Please wait</body></html>', 'no Lua source'),
            ('not a table', highlighted('return 5'), 'not one returned table'),
            ('cut short', highlighted(good[:len(good) // 2]), 'Lua source'),
            ('no id', highlighted(good.replace('["id"]         = 266,', '')), 'Aatrox: no champion id'),
            ('same id', highlighted(good.replace('= 145', '= 266')), "Kai'Sa: same id as Aatrox"),
            ('unknown key', highlighted(good.replace('total_as', 'move_speed')), "unknown aram key 'move_speed'"),
            ('text value', highlighted(good.replace('= 0.90', '= "0.90"')), 'healing is not a number'),
            ('expression', highlighted(good.replace('= 0.90', '= 1-0.1')), 'healing is not a number'),
            ('form with changes', highlighted(good.replace('["stats"] = {},\n  },\n}',
                                                           '["stats"] = {["aram"] = {}},\n  },\n}')),
             'Kled & Skaarl: a form with an aram entry'),
            ('few champions', highlighted(LUA), '3 champions, expected at least 150'),
        ):
            with self.subTest(name):
                code, err = self.run_(page)
                self.assertEqual(code, 1)
                self.assertIn(message, err)
                self.assertFalse(os.path.exists(self.out))

    def test_refused_request_names_the_offline_way(self):
        refused = self.tool.urllib.error.HTTPError(self.tool.URL, 403, 'Forbidden', None, None)
        with mock.patch.object(self.tool, 'get', side_effect=refused), \
                mock.patch('sys.stderr', new=io.StringIO()) as err:
            self.assertEqual(self.tool.main(['--out', self.out]), 1)
        self.assertIn('HTTP 403', err.getvalue())
        self.assertIn('--html', err.getvalue())
        self.assertFalse(os.path.exists(self.out))


class BundledDataTest(unittest.TestCase):
    def test_file(self):
        with open(aram.DATA_PATH, encoding='utf-8') as f:
            data = json.load(f)
        self.assertRegex(data['patch'], r'^\d+\.\d+$')
        # the packages carry this file without the README: it names its license itself
        self.assertEqual(data['source']['licenseUrl'], 'https://creativecommons.org/licenses/by-sa/3.0/')
        self.assertIn('converted', data['source']['changes'])
        self.assertGreaterEqual(len(data['champions']), 150)
        changed = 0
        for championId, entry in data['champions'].items():
            with self.subTest(entry.get('name')):
                self.assertTrue(championId.isdigit())
                self.assertEqual(entry.keys(), {'name', *NEUTRAL})
                self.assertTrue(entry['name'])
                for field, neutral in NEUTRAL.items():
                    self.assertIn(type(entry[field]), (int, float))
                    self.assertLessEqual(abs(entry[field] - neutral), 50, field)
            changed += any(entry[field] != neutral for field, neutral in NEUTRAL.items())
        self.assertGreater(changed, 100)

    def test_covers_the_champions_of_the_ledger(self):
        ledger = json.loads((ROOT / 'app/resource/ledger/ledger_baseline.json').read_text(encoding='utf-8'))
        missing = [name for name, row in ledger['champions'].items()
                   if AramBuff.getInfoByChampionId(row['championId']) is None]
        self.assertEqual(missing, [])

    def test_the_file_is_written_by_the_tool(self):
        text = pathlib.Path(aram.DATA_PATH).read_text(encoding='utf-8')
        data = json.loads(text)
        champions = {int(championId): entry for championId, entry in data['champions'].items()}
        self.assertEqual(loadTool().dump(data['patch'], champions), text)

    def test_the_former_source_is_gone(self):
        names = [b'jddld', 'jddld'.encode('utf-16-be')]  # a .qm holds its texts in UTF-16
        found = [str(path) for path in (ROOT / 'app').rglob('*')
                 if path.suffix in ('.py', '.ts', '.qm', '.qss', '.json')
                 and any(name in path.read_bytes() for name in names)]
        self.assertEqual(found, [])


class AramBuffTest(unittest.TestCase):
    def test_lookup(self):
        info = AramBuff.getInfoByChampionId(KINDRED)
        self.assertEqual((info['championId'], info['name']), (KINDRED, 'Kindred'))
        self.assertEqual(info.keys(), {'championId', 'name', 'patch', *NEUTRAL})
        self.assertIsNone(AramBuff.getInfoByChampionId(0))
        self.assertIsNone(AramBuff.getInfoByChampionId(999999))

    def test_a_missing_or_invalid_file_raises(self):
        self.addCleanup(AramBuff._load.cache_clear)
        tmp = tempfile.mkdtemp(prefix='aram-data-')
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, 'aram_buffs.json')
        with mock.patch.object(aram, 'DATA_PATH', path):
            AramBuff._load.cache_clear()
            with self.assertRaises(FileNotFoundError):
                AramBuff.getInfoByChampionId(AATROX)
            pathlib.Path(path).write_text('{"patch": "16.24"', encoding='utf-8')
            with self.assertRaises(ValueError):
                AramBuff.getInfoByChampionId(AATROX)


class CardTest(unittest.TestCase):
    ROWS = {'damageDealt': 'damageDealtValueLabel', 'damageReceived': 'damageReceivedValueLabel',
            'healing': 'healingIncreaseValueLabel', 'shielding': 'shieldIncreaseValueLabel',
            'abilityHaste': 'abilityHasteValueLabel', 'tenacity': 'tenacityValueLabel',
            'attackSpeed': 'attackSpeedValueLabel', 'energyRegeneration': 'energyRegenerationValueLabel'}

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        patcher = mock.patch.object(plw, 'connector', types.SimpleNamespace(manager=None))
        self.connector = patcher.start()
        self.addCleanup(patcher.stop)

    def info(self, championId=1, **changes):
        return {'championId': championId, 'name': 'Annie', 'patch': '16.24', **NEUTRAL, **changes}

    def shown(self, view):
        """{field: (text, colour type)} of the rows on the card"""
        rows = {}
        for field, name in self.ROWS.items():
            value = getattr(view, name)
            self.assertEqual(value.isHidden(), getattr(view, name.replace('Value', '')).isHidden(), field)
            if not value.isHidden():
                rows[field] = (value.text(), value.type)
        return rows

    def test_numbers_and_colours(self):
        view = plw.AramFlyoutView(self.info(damageDealt=105, damageReceived=110, healing=80, shielding=120,
                                            abilityHaste=-10, tenacity=20))
        self.addCleanup(view.deleteLater)
        self.assertEqual(self.shown(view), {
            'damageDealt': ('105%', 'win'), 'damageReceived': ('110%', 'lose'), 'healing': ('80%', 'lose'),
            'shielding': ('120%', 'win'), 'abilityHaste': ('-10', 'lose'), 'tenacity': ('20%', 'win')})
        self.assertEqual(view.powerByLabel.text(), 'Powered by: League of Legends Wiki (patch 16.24)')

    def test_title_is_the_clients_name(self):
        view = plw.AramFlyoutView(self.info())
        self.addCleanup(view.deleteLater)
        self.assertEqual(view.titleLabel.text(), 'Annie')  # not connected yet
        self.connector.manager = types.SimpleNamespace(champs={1: '黑暗之女'})
        view.updateInfo(self.info())
        self.assertEqual(view.titleLabel.text(), '黑暗之女')

    def test_every_row_follows_a_champion_change(self):
        neutral = {'damageDealt': ('100%', 'text'), 'damageReceived': ('100%', 'text'),
                   'healing': ('100%', 'text'), 'shielding': ('100%', 'text'),
                   'abilityHaste': ('0', 'text'), 'tenacity': ('0%', 'text')}
        view = plw.AramFlyoutView(self.info(attackSpeed=102.5))
        self.addCleanup(view.deleteLater)
        self.assertEqual(self.shown(view), {**neutral, 'attackSpeed': ('102.5%', 'win')})
        view.updateInfo(self.info(energyRegeneration=120, tenacity=20))
        self.assertEqual(self.shown(view), {**neutral, 'tenacity': ('20%', 'win'),
                                            'energyRegeneration': ('120%', 'win')})
        view.updateInfo(self.info())
        self.assertEqual(self.shown(view), neutral)

    def test_every_label_has_a_colour_in_both_themes(self):
        # without one a label turns white on the light card under macOS Dark Mode
        view = plw.AramFlyoutView(self.info())
        self.addCleanup(view.deleteLater)
        labels = {f'#{label.objectName()}' for label in view.findChildren(QLabel)}
        self.assertEqual(len(labels), 2 + 2 * len(self.ROWS))
        for theme in ('light', 'dark'):
            qss = (ROOT / f'app/resource/qss/{theme}/aram_flyout.qss').read_text(encoding='utf-8')
            coloured = {selector.strip() for selectors, body in re.findall(r'([^{}]+){([^{}]*)}', qss)
                        if re.search(r'(?m)^\s*color:', body) for selector in selectors.split(',')}
            self.assertEqual(labels - coloured, set(), theme)

    def avatar(self, info):
        avatar = plw.RoundLevelAvatar('app/resource/images/champion-0.png', 0, 1, 56, aramInfo=info)
        self.addCleanup(avatar.deleteLater)
        return avatar

    def hover(self, avatar):
        avatar.enterEvent(QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))
        self.app.processEvents()

    def test_open_card_follows_the_portrait(self):
        avatar = self.avatar(AramBuff.getInfoByChampionId(AATROX))
        self.hover(avatar)
        card = avatar.mFlyout
        QTest.qWait(card.inAniGroup.duration() + 100)  # the slide-in sets the position until it ends
        height = card.height()
        avatar.updateAramInfo(AramBuff.getInfoByChampionId(AKALI))
        self.assertEqual(card.view.titleLabel.text(), 'Akali')
        self.assertFalse(card.view.energyRegenerationLabel.isHidden())
        self.assertGreater(card.height(), height)
        self.assertEqual(card.size(), card.sizeHint())
        self.assertEqual(card.pos(), card.getPosition())
        avatar.updateAramInfo(AramBuff.getInfoByChampionId(AATROX))
        self.assertTrue(card.view.energyRegenerationLabel.isHidden())
        self.assertEqual(card.height(), height)  # the row's space goes with it

    def test_a_swap_to_an_unknown_champion_drops_the_previous_numbers(self):
        header = gi.PlayerHeader(dict(player(1), championId=AATROX), AramBuff.getInfoByChampionId(AATROX))
        self.addCleanup(header.deleteLater)
        self.hover(header.avatar)
        self.assertEqual(header.avatar.mFlyout.view.titleLabel.text(), 'Aatrox')
        header.updateChampion(999999, 'app/resource/images/champion-0.png', AramBuff.getInfoByChampionId(999999))
        self.assertIsNone(header.avatar.mFlyout)
        self.hover(header.avatar)
        self.assertIsNone(header.avatar.mFlyout)

    def test_the_card_closes_when_its_column_is_deleted(self):
        columns = gi.TeamColumnsView()
        self.addCleanup(columns.deleteLater)
        columns.updateSummoners([dict(player(1), championId=AATROX)], isAram=True)
        avatar = columns.items[1].header.avatar
        self.hover(avatar)
        card = avatar.mFlyout
        self.assertTrue(card.isVisible())
        columns.clear()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(card.isVisible())


if __name__ == '__main__':
    unittest.main()
