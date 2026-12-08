import hashlib
import ipaddress
import json
import os
import tempfile
from datetime import datetime, timezone
from urllib.parse import urlparse

from .exporter import _eligible, _public_image, _utc, rolling_rows

CARD_KEYS = {"title", "publisher", "published", "url", "source_url", "image_url", "status", "supporting_sources"}
SUPPORT_KEYS = {"url", "publisher", "published"}


def _instant(value):
    date = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if date.tzinfo is None or date.utcoffset() is None:
        raise ValueError("timestamp must UTC-aware")
    return date.astimezone(timezone.utc)


def _external(value, nullable=False):
    if value is None:
        return nullable
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        return False
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        return not parsed.hostname.lower().endswith(".invalid")
    return not (address.is_private or address.is_loopback or address.is_link_local or address.is_reserved or address.is_unspecified)


def render(store, as_of=None, days=365):
    now = _utc(as_of)
    approved = store.rows(approved_only=True)
    articles = []
    for row in rolling_rows(store, now, days)[:5]:
        cutoff = now.timestamp() - days * 86400
        candidates = []
        for other in approved:
            if (other.get("incident_key") != row.get("incident_key") or other.get("id") == row.get("id")
                    or other.get("decision") != "relevant" or not _eligible(other)):
                continue
            try:
                published = _instant(other.get("published"))
            except (TypeError, ValueError, OverflowError):
                continue
            if cutoff <= published.timestamp() <= now.timestamp():
                candidates.append((published, other))
        candidates.sort(key=lambda item: item[0], reverse=True)
        supports = []
        seen = set()
        for _, other in candidates:
            url = other.get("source_url") or other.get("url")
            if url in seen or url == row.get("url"):
                continue
            seen.add(url)
            supports.append({"url": url, "publisher": other.get("publisher"), "published": other.get("published")})
        articles.append({"title": row.get("title"), "publisher": row.get("publisher"), "published": row.get("published"),
                         "url": row.get("url"), "source_url": row.get("source_url"), "image_url": _public_image(row),
                         "status": row.get("incident_status"), "supporting_sources": supports})
    return {"schema_version": "1.0", "generated_at": now.isoformat(), "articles": articles}


def validate(payload):
    if not isinstance(payload, dict) or set(payload) != {"schema_version", "generated_at", "articles"} or payload["schema_version"] != "1.0":
        raise ValueError("invalid payload")
    generated = _instant(payload["generated_at"])
    if not isinstance(payload["articles"], list):
        raise ValueError("invalid articles")
    dates, seen = [], set()
    for card in payload["articles"]:
        if not isinstance(card, dict) or set(card) != CARD_KEYS:
            raise ValueError("invalid card")
        if not all(isinstance(card[k], str) for k in ("title", "publisher", "published", "url", "source_url", "status")) or not (card["image_url"] is None or isinstance(card["image_url"], str)):
            raise ValueError("invalid card types")
        date = _instant(card["published"]); dates.append(date)
        if not _external(card["url"]) or not _external(card["source_url"]) or not _external(card["image_url"], True):
            raise ValueError("unsafe URL")
        key = (card["title"], card["url"])
        if key in seen: raise ValueError("duplicate article")
        seen.add(key)
        if not isinstance(card["supporting_sources"], list): raise ValueError("invalid supporting sources")
        for source in card["supporting_sources"]:
            if not isinstance(source, dict) or set(source) != SUPPORT_KEYS or not all(isinstance(source[k], str) for k in SUPPORT_KEYS) or not _external(source["url"]):
                raise ValueError("unsafe supporting source")
            _instant(source["published"])
    if generated.tzinfo is None or any(dates[i] < dates[i + 1] for i in range(len(dates) - 1)):
        raise ValueError("top5 ordering")


def _atomic(path, data):
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data); handle.flush(); os.fsync(handle.fileno())
        os.chmod(tmp, 0o644); os.replace(tmp, path); tmp = None
    finally:
        if tmp and os.path.exists(tmp): os.unlink(tmp)


def publish(store, output, as_of=None, days=365, dry_run=False):
    payload = render(store, as_of, days); validate(payload)
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    rid = hashlib.sha256(data).hexdigest()[:16]
    if dry_run: return rid
    root = os.path.abspath(output); release = os.path.join(root, "releases", rid); os.makedirs(release, exist_ok=True)
    artifact = os.path.join(release, "top5.json")
    if os.path.exists(artifact) and open(artifact, "rb").read() != data: raise ValueError(f"immutable release collision: {rid}")
    if not os.path.exists(artifact): _atomic(artifact, data)
    manifest = {"release": f"releases/{rid}/top5.json", "sha256": hashlib.sha256(data).hexdigest()}
    _atomic(os.path.join(root, "manifest.json"), json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode())
    return rid
