import json
import os
from functools import lru_cache

# next to this package, not the working directory (frozen: <_MEIPASS>/app/resource/...)
DATA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         'resource', 'aram', 'aram_buffs.json')


class AramBuff:
    """
    ARAM balance changes per champion, from the bundled `app/resource/aram/aram_buffs.json`
    (built by tools/build_aram_buffs.py, which describes the fields).
    Data: League of Legends Wiki, CC BY-SA 3.0
    """

    @staticmethod
    @lru_cache(maxsize=1)
    def _load() -> dict:
        with open(DATA_PATH, encoding='utf-8') as f:
            data = json.load(f)

        return {championId: {**entry, 'championId': int(championId), 'patch': data['patch']}
                for championId, entry in data['champions'].items()}

    @classmethod
    def getInfoByChampionId(cls, championId):
        """The champion's changes, with its `championId` and the data's `patch`; None when unknown"""
        return cls._load().get(str(championId))
