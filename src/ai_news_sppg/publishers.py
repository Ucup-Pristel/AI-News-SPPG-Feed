"""Identify an approved publisher from a direct article URL, never from a feed label."""

import json
import re
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from .relevance import is_index_page


# Match publisher article routes, not arbitrary URLs at an approved host. An
# unrecognized new URL format stays out until its route has been reviewed.
_ARTICLE_ROUTES = {
    "kompas.com": r"/(?:read|amp)/\d+(?:/\d+)*/[^/]+",
    "detik.com": r"/d-\d+/[^/]+",
    "tempo.co": r"/(?:read/\d+/[^/]+|[^/]+-\d+)",
    "antaranews.com": r"/berita/\d+/[^/]+",
    "jabar.tribunnews.com": r"/(?:\d{4}/\d{1,2}/\d{1,2}|[\w-]+/\d+)/[^/]+",
    "pikiran-rakyat.com": r"/pr-\d+/[^/]+",
    "beritasatu.com": r"/[\w-]+/\d+/[^/]+",
    "cnnindonesia.com": r"/\d+-\d+-\d+/[^/]+",
    "liputan6.com": r"/read/\d+/[^/]+",
}
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")
_REDIRECT_PARAMS = {"url", "next", "target", "redirect", "redirect_uri", "redirect_url", "return", "goto", "dest"}


class PublisherList:
    def __init__(self, publishers):
        if not isinstance(publishers, dict) or not publishers:
            raise ValueError("Expected a nonempty publisher domain map")
        self.publishers = {}
        for domain, name in publishers.items():
            if domain not in _ARTICLE_ROUTES or not isinstance(name, str) or not name.strip():
                raise ValueError(f"Invalid publisher configuration for {domain!r}")
            self.publishers[domain] = name.strip()

    @classmethod
    def load(cls, path):
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def __call__(self, url):
        if not isinstance(url, str) or re.search(r"[\x00-\x20\x7f\\]", url):
            return None
        try:
            parsed = urlsplit(url)
            host = parsed.hostname or ""
            if (parsed.scheme != "https" or not _HOST.fullmatch(host)
                    or parsed.netloc.lower() not in (host, host + ":443")):
                return None
            path = unquote(parsed.path, errors="strict").lower().rstrip("/")
        except (ValueError, UnicodeError):
            return None
        if (re.search(r"[\x00-\x20\x7f%\\?#;]", path) or "//" in path
                or {".", ".."} & set(path.split("/")) or is_index_page(url)
                or any(k.lower() in _REDIRECT_PARAMS for k, _ in parse_qsl(parsed.query))
                or re.search(r"\.(?:jpg|jpeg|svg|png|gif|webp|pdf|mp4|xml|json|rss)$", path)):
            return None
        for domain, name in self.publishers.items():
            if host == domain or host.endswith("." + domain):
                return name if re.search(_ARTICLE_ROUTES[domain] + r"$", path) else None
        return None
