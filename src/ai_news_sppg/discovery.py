import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

from .collector import canonical_url
from .models import Article

MONTHS = {m.lower(): i for i, m in enumerate(("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"), 1)}

def _date(value):
    if not value:
        return None
    m = re.search(r"\b(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})\b", value)
    if m and m.group(2).lower() in MONTHS:
        return datetime(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)), tzinfo=timezone.utc)
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", value)
    return datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc) if m else None

class AntaraParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.items = []; self.href = None; self.text = []
    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href", "")
        if "/berita/" in href:
            self.href, self.text = href, []
    def handle_data(self, data):
        if self.href: self.text.append(data)
    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            text = " ".join(" ".join(self.text).split())
            self.items.append((text, self.href, _date(text))); self.href = None

def parse_listing(payload, source, listing_url, query, observed_at=None):
    parser = AntaraParser(); parser.feed(payload.decode("utf8", "replace") if isinstance(payload, bytes) else payload)
    seen, out = set(), []
    observed_at = observed_at or datetime.now(timezone.utc).isoformat()
    for title, href, published in parser.items:
        url = canonical_url(urljoin(listing_url, href))
        if url in seen: continue
        seen.add(url)
        out.append({"article": Article(title, url, published=published, source=source), "provenance": {"discovery_method": "listing", "discovery_query": query, "listing_url": listing_url, "observed_at": observed_at}})
    return out

def fetch(req, timeout=10): return urlopen(req, timeout=timeout)

def discover(source, query, pages=1, fetcher=fetch, on_error=None, sleep=time.sleep, max_retries=2, timeout=10, max_bytes=2_000_000):
    out, seen = [], set()
    for page in range(1, min(2, max(1, pages)) + 1):
        # Search endpoints use q; tag endpoints keep their existing pagination contract.
        params = {"q": query, "page": page} if source.access_type == "search" else {"page": page}
        url = source.url + ("?" if "?" not in source.url else "&") + urlencode(params)
        if page > 1: sleep(1)
        for attempt in range(max_retries + 1):
            try:
                response = fetcher(Request(url, headers={"User-Agent": "AI-News-SPPG/0.1"}), timeout=timeout)
                payload = response.read(max_bytes + 1)
                if len(payload) > max_bytes: raise ValueError("response exceeds size cap")
                items = parse_listing(payload, source.id, url, query)
                for item in items:
                    if item["article"].url not in seen: seen.add(item["article"].url); out.append(item)
                if not items and on_error:
                    on_error(url, f"HTTP 200 empty listing: url={url} query={query!r} bytes={len(payload)} parser returned no articles")
                break
            except Exception as exc:
                if attempt >= max_retries:
                    if on_error: on_error(url, str(exc)[:240])
                else: sleep(min(2 ** attempt, 4))
    return out
