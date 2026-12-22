"""Build app/resource/aram/aram_buffs.json, the ARAM balance changes the app shows per champion.

Source (one read-only GET; used by this tool only, never by the app at runtime): the page
Module:ChampionData/data of the League of Legends Wiki, CC BY-SA 3.0. The wiki's robots.txt
disallows `?action=` and `api.php` addresses, so the tool reads the ordinary page, whose HTML holds
the module's Lua source. When the wiki answers the request with a browser check (HTTP 403), open
the page in a browser, save its HTML and pass the file with `--html`. The patch is Data Dragon's
current version.

Every champion gets all FIELDS, neutral when the wiki lists no change:
- damageDealt, damageReceived, healing, shielding, attackSpeed, energyRegeneration: percent of
  the normal value, 100 = no change
- abilityHaste: flat haste, 0 = no change
- tenacity: percent added, 0 = no change

Entries with a fractional id (Mega Gnar 150.2) are forms of a champion the client knows by its
whole id, and are left out.

The tool exits 1 on a page it cannot read in full: no Lua source, a champion without an id, an
ARAM key it does not know, a value that is not a number, or fewer than MIN_CHAMPIONS champions.
The output is written atomically, sorted, so the same inputs give the same bytes. Stdlib only;
imports nothing from app/.

    python tools/build_aram_buffs.py [--html <saved page>] [--version 16.24.1]
"""
import argparse
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from decimal import Decimal

URL = 'https://wiki.leagueoflegends.com/en-us/Module:ChampionData/data'
VERSIONS = 'https://ddragon.leagueoflegends.com/api/versions.json'
HEADERS = {'User-Agent': 'Mozilla/5.0'}

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'app', 'resource', 'aram', 'aram_buffs.json')

MIN_CHAMPIONS = 150


def _percent(value):
    return value * 100


def _percentAdded(value):
    return value * 100 - 100


def _flat(value):
    return value


# The wiki's key -> (field, neutral value, conversion)
FIELDS = {
    'dmg_dealt': ('damageDealt', 100, _percent),
    'dmg_taken': ('damageReceived', 100, _percent),
    'healing': ('healing', 100, _percent),
    'shielding': ('shielding', 100, _percent),
    'total_as': ('attackSpeed', 100, _percent),
    'energyregen_mod': ('energyRegeneration', 100, _percent),
    'ability_haste': ('abilityHaste', 0, _flat),
    'tenacity': ('tenacity', 0, _percentAdded),
}

TOKEN = re.compile(r'''
    (?P<skip>\s+|--\[\[.*?\]\]|--[^\n]*)
  | (?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
  | (?P<number>\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)
  | (?P<name>[A-Za-z_]\w*)
  | (?P<symbol>[\[\]{}=,;+\-*/])
''', re.X | re.S)


class SourceError(Exception):
    """The page does not hold what the tool expects"""


def luaSource(page):
    """The module's Lua source from the wiki page's HTML"""
    blocks = re.findall(r'<div[^>]*\bmw-highlight\b[^>]*>(.*?)</div>', page, re.S)
    if not blocks:
        raise SourceError('no Lua source found in the page')
    return html.unescape(re.sub(r'<[^>]+>', '', max(blocks, key=len)))


class LuaTable:
    """Parser of a `return { ... }` module of constants. Numbers become Decimal, arithmetic such as
    `84+1000/17` becomes the string 'expression'"""

    def __init__(self, source):
        self.source = source
        self.tokens = []
        self.index = 0
        pos = 0
        while pos < len(source):
            match = TOKEN.match(source, pos)
            if match is None:
                self._fail(source[pos], pos)
            if match.lastgroup != 'skip':
                self.tokens.append((match.lastgroup, match.group(), pos))
            pos = match.end()

    def parse(self):
        self._expect('return')
        table = self._value()
        if self.index != len(self.tokens) or not isinstance(table, dict):
            raise SourceError('the Lua source is not one returned table')
        return table

    def _peek(self):
        return self.tokens[self.index][1] if self.index < len(self.tokens) else None

    def _next(self):
        if self.index == len(self.tokens):
            raise SourceError('the Lua source ends early')
        self.index += 1
        return self.tokens[self.index - 1]

    def _fail(self, text, pos):
        line = self.source.count('\n', 0, pos) + 1
        raise SourceError(f'line {line} of the Lua source: unexpected {text!r}')

    def _expect(self, wanted):
        _, text, pos = self._next()
        if text != wanted:
            self._fail(text, pos)

    def _value(self):
        kind, text, pos = self._next()
        negative = text == '-'
        if negative:
            kind, text, pos = self._next()
        if kind == 'number':
            value = -Decimal(text) if negative else Decimal(text)
        elif negative:
            self._fail(text, pos)
        elif text == '{':
            value = self._table()
        elif kind == 'string':
            value = text[1:-1]
        elif text in ('true', 'false', 'nil'):
            value = {'true': True, 'false': False, 'nil': None}[text]
        else:
            self._fail(text, pos)
        if self._peek() in ('+', '-', '*', '/'):
            self._next()
            self._value()
            return 'expression'
        return value

    def _table(self):
        table, position = {}, 0
        while self._peek() != '}':
            if self._peek() == '[':
                self._next()
                key = self._value()
                self._expect(']')
                self._expect('=')
            else:
                position += 1
                key = position
            table[key] = self._value()
            if self._peek() not in (',', ';'):
                break
            self._next()
        self._expect('}')
        return table


def _number(value):
    return int(value) if value == int(value) else float(value)


def aramFields(name, champion):
    """All FIELDS of one champion of the module"""
    if not isinstance(champion.get('stats'), dict):
        raise SourceError(f'{name}: no stats')
    aram = champion['stats'].get('aram', {})
    if not isinstance(aram, dict):
        raise SourceError(f'{name}: the aram entry is not a table')
    entry = {field: neutral for field, neutral, _ in FIELDS.values()}
    for key, value in aram.items():
        if key not in FIELDS:
            raise SourceError(f'{name}: unknown aram key {key!r}')
        if not isinstance(value, Decimal):
            raise SourceError(f'{name}: aram {key} is not a number')
        field, _, convert = FIELDS[key]
        entry[field] = _number(convert(value))
    return entry


def buildChampions(page):
    """({champion id: {'name', FIELDS...}}, [names of the forms left out]) from the page's HTML"""
    champions, forms = {}, []
    for name, champion in LuaTable(luaSource(page)).parse().items():
        championId = champion.get('id') if isinstance(champion, dict) else None
        if not isinstance(championId, Decimal):
            raise SourceError(f'{name}: no champion id')
        if championId != int(championId):
            if 'aram' in champion.get('stats', {}):
                raise SourceError(f'{name}: a form with an aram entry of its own')
            forms.append(name)
            continue
        championId = int(championId)
        if championId in champions:
            raise SourceError(f"{name}: same id as {champions[championId]['name']}")
        champions[championId] = {'name': name, **aramFields(name, champion)}
    if len(champions) < MIN_CHAMPIONS:
        raise SourceError(f'{len(champions)} champions, expected at least {MIN_CHAMPIONS}')
    return champions, forms


def dump(patch, champions):
    """The file's text: JSON with one line per champion"""
    def line(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)

    source = {'name': 'League of Legends Wiki', 'url': URL, 'license': 'CC BY-SA 3.0',
              'licenseUrl': 'https://creativecommons.org/licenses/by-sa/3.0/',
              'changes': 'Only the ARAM values; multipliers converted to percentages, ability haste '
                         'unchanged; neutral values added where the wiki lists no change'}
    rows = ',\n'.join(f'  "{championId}": {line(champions[championId])}' for championId in sorted(champions))
    return f'{{\n "champions": {{\n{rows}\n }},\n "patch": {line(patch)},\n "source": {line(source)}\n}}\n'


def writeAtomic(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=60) as res:
        return res.read().decode('utf-8')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--html', help='read this saved copy of the wiki page instead of downloading it')
    ap.add_argument('--version', help='Data Dragon version (default: the latest)')
    ap.add_argument('--out', default=OUT)
    args = ap.parse_args(argv)

    try:
        if args.html:
            with open(args.html, encoding='utf-8') as f:
                page = f.read()
        else:
            page = get(URL)
        champions, forms = buildChampions(page)
    except urllib.error.HTTPError as e:
        print(f'{URL}: HTTP {e.code}; save the page from a browser and pass it with --html', file=sys.stderr)
        return 1
    except SourceError as e:
        print(f'{args.html or URL}: {e}', file=sys.stderr)
        return 1

    version = args.version or json.loads(get(VERSIONS))[0]
    patch = '.'.join(version.split('.')[:2])
    writeAtomic(args.out, dump(patch, champions))

    neutral = {field: value for field, value, _ in FIELDS.values()}
    changed = sum(any(entry[field] != value for field, value in neutral.items()) for entry in champions.values())
    print(f"patch {patch}: {len(champions)} champions, {changed} with ARAM changes; "
          f"forms left out: {', '.join(forms) or 'none'}")
    print(f'written {os.path.abspath(args.out)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
