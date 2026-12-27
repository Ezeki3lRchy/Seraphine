"""Build app/resource/options/names.json, the names the Game settings page shows.

They are the game's own words: its string table in each of the app's languages, from Community
Dragon's mirror of the game files (one read-only GET per language, about 35 MB each; used by this
tool only, never by the app at runtime). Only the keys that `app/common/game_settings_catalog.py`
uses are kept. The patch is the one of the mirror's `latest`.

    python tools/build_game_settings_names.py [--tables <folder>]

`--tables` reads saved copies (`en_us.json`, `zh_cn.json`, ...) instead of downloading them.
The tool exits 1, and writes nothing, when a name is missing or empty in any language. The output
is sorted and written atomically. Stdlib only; loads the catalogue by its file path.
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import urllib.request

URL = 'https://raw.communitydragon.org/latest/game/{0}/data/menu/en_us/lol.stringtable.json'
PATCH_URL = 'https://raw.communitydragon.org/latest/content-metadata.json'
HEADERS = {'User-Agent': 'Mozilla/5.0'}

# the app's language code (`Language.code` in app/common/config.py) -> the game's
LANGUAGES = {'en_US': 'en_us', 'zh_CN': 'zh_cn', 'ja_JP': 'ja_jp', 'ko_KR': 'ko_kr',
             'fr_FR': 'fr_fr'}

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = os.path.join(ROOT, 'app', 'common', 'game_settings_catalog.py')
OUT = os.path.join(ROOT, 'app', 'resource', 'options', 'names.json')


def neededKeys():
    name = 'game_settings_catalog'
    spec = importlib.util.spec_from_file_location(name, CATALOG)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return sorted(module.labels())


def clean(text):
    """The words of an entry, without the markup the game draws ("<b>", "%i:cooldown%")"""
    text = re.sub(r'<[^>]*>|%i:\w+%', ' ', text)
    return re.sub(r'\s+', ' ', text).strip().rstrip(':：').strip()


def pick(table, keys):
    """`keys` -> their text in `table` (a string table file's content), and the keys it lacks"""
    entries = {k.lower(): v for k, v in table.get('entries', table).items()}
    names = {key: clean(entries.get(key, '')) for key in keys}
    return names, [key for key, text in names.items() if not text]


def download(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=300) as r:
        return json.load(r)


def write(path, data):
    temp = path + '.tmp'
    with open(temp, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write('\n')
    os.replace(temp, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--tables', help='folder with saved string tables')
    parser.add_argument('--version', help='game patch of the saved string tables')
    parser.add_argument('--out', default=OUT)
    args = parser.parse_args(argv)
    if bool(args.tables) != bool(args.version):
        parser.error('--tables and --version go together')

    keys = neededKeys()
    result, bad = {}, False
    for code, name in LANGUAGES.items():
        if args.tables:
            with open(os.path.join(args.tables, name + '.json'), encoding='utf-8') as f:
                table = json.load(f)
        else:
            table = download(URL.format(name))
        result[code], missing = pick(table, keys)
        for key in missing:
            print(f'{code}: no text for {key}', file=sys.stderr)
            bad = True
    if bad:
        return 1

    patch = args.version or '.'.join(download(PATCH_URL)['version'].split('.')[:2])
    write(args.out, {'patch': patch, 'names': result})
    print(f'{len(keys)} names in {len(result)} languages, patch {patch}: {args.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
