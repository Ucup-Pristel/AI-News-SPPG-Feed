import json
from collections.abc import Mapping

from .models import SourceConfig

ANTARA = SourceConfig("antara-jabar", "ANTARA News Jawa Barat", "https://jabar.antaranews.com/rss/terkini.xml", "rss", False, 3600, "Jawa Barat")
ANTARA_SEARCH = SourceConfig("antara-search", "ANTARA News", "https://www.antaranews.com/search", "search", False, 3600, "Indonesia", queries=("keracunan MBG Cimahi", "keracunan makanan SPPG Bandung"))
ANTARA_TAG = SourceConfig("antara-tag", "ANTARA News", "https://www.antaranews.com/tag/keracunan-mbg", "tag", False, 3600, "Indonesia")
DEFAULT_SOURCES = (ANTARA, ANTARA_SEARCH, ANTARA_TAG)


def load_sources(path=None):
    if not path:
        return list(DEFAULT_SOURCES)
    with open(path, encoding="utf8") as handle:
        data = json.load(handle)
    if isinstance(data, Mapping):
        data = data["sources"] if set(data) == {"sources"} else [data]
    if not isinstance(data, list):
        raise ValueError("source config must be a source object, list, or {'sources': [...]} wrapper")
    if not data:
        raise ValueError("source config must contain at least one source")
    sources = []
    for index, item in enumerate(data):
        if not isinstance(item, Mapping):
            raise ValueError(f"source config item {index} must be an object")
        try:
            sources.append(SourceConfig(**item))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid source config item {index}: {exc}") from exc
    return sources
