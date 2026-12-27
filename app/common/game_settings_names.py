"""The game's own names of its settings, in the app's language (``app/resource/options/
names.json``, built by ``tools/build_game_settings_names.py``)."""
import json
import os
from functools import lru_cache

from app.common.config import cfg

# next to this package, not the working directory (frozen: <_MEIPASS>/app/resource/...)
PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    'resource', 'options', 'names.json')
# read once: a language chosen in Settings counts for the whole app after a restart
LANGUAGE = cfg.language.value.locale().name()


@lru_cache(maxsize=1)
def _names():
    with open(PATH, encoding='utf-8') as f:
        return json.load(f)['names']


def nameOf(label):
    """The text for a label of ``game_settings_catalog``."""
    return _names()[LANGUAGE][label]
