"""Select public incidents and write local JSON previews."""

import json
import os
import re
import tempfile
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urlsplit

from .collector import canonical_url
from .storage import PUBLISHABLE

WIB = timezone(timedelta(hours=7))
SCHEMA_VERSION = "1.2"
STATUSES = ("reported", "suspected", "under_investigation")
CARD_KEYS = ("incident_id", "title", "publisher", "published", "url", "source_url",
             "incident_date", "first_reported", "location", "status", "supporting_sources")
SUPPORT_KEYS = ("url", "publisher", "published")


def _utc(value):
    if value is None:
        return datetime.now(timezone.utc)
    if not isinstance(value, datetime):
        raise ValueError("datetime required")
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _instant(value):
    if not isinstance(value, str):
        raise ValueError("timestamp required")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return stamp.astimezone(timezone.utc)


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("invalid incident date")
    return date.fromisoformat(value)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _external(value):
    """Keep article links on HTTP(S) publisher domains, even for offline previews."""
    if not _text(value) or re.search(r"[\s\x00-\x1f\x7f\\]", value):
        return False
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if parsed.scheme not in ("http", "https") or parsed.username is not None or parsed.port == 0:
            return False
    except ValueError:
        return False
    return (bool(re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", host))
            and not host.endswith((".invalid", ".localhost", ".local")))


def _publisher(row, publishers):
    """All URLs must be safe. When a registry is supplied it alone names the publisher."""
    urls = {row.get(key) for key in ("url", "source_url", "canonical_url") if row.get(key)}
    if not row.get("url") or not all(_external(url) for url in urls):
        return None
    if publishers is None:
        return row.get("publisher") or urlsplit(row["url"]).hostname
    names = {publishers(url) for url in urls}
    return names.pop() if len(names) == 1 else None


def _incident_id(row):
    return row.get("incident_key") or row["id"]


def _approved_rows(store, allowed, publishers):
    # A retraction can be on a row which is itself no longer approved (e.g. a denial).
    rows = store.rows(approved_only=False)
    withdrawn = {_incident_id(r) for r in rows
                 if r.get("withdrawn") == "1" or r.get("review_status") == "retracted"}
    for row in rows:
        if row.get("review_status") not in PUBLISHABLE or _incident_id(row) in withdrawn:
            continue
        text = " ".join(str(row.get(k) or "") for k in ("title", "summary", "source_id", "source_url")).lower()
        if not _text(row.get("title")) or any(token in text for token in ("fixture", "test-only", "test only")):
            continue
        publisher = _publisher(row, publishers)
        if _text(publisher) and (allowed is None or allowed(row)):
            yield dict(row, publisher=publisher, source_url=row.get("source_url") or row["url"])


def _rank(card):
    """A known event day starts at midnight WIB. Otherwise rank by its first report."""
    first = _instant(card["first_reported"])
    when = card["incident_date"]
    start = datetime.combine(_day(when), time.min, WIB) if when is not None else first
    return start, first, card["incident_id"]


def rolling_rows(store, now=None, days=None, allowed=None, publishers=None):
    """Latest representative and supporting sources for the five newest eligible incidents."""
    if days is not None and (not isinstance(days, int) or isinstance(days, bool) or days <= 0):
        raise ValueError("days must be positive integer")
    now = _utc(now)
    cutoff = now - timedelta(days=days) if days else None
    reports = []
    for row in _approved_rows(store, allowed, publishers):
        if row.get("decision") != "relevant":
            continue
        try:
            published = _instant(row.get("published"))
            if published > now or (cutoff and published < cutoff):
                continue
            when = row.get("incident_date")
            if when is not None and _day(when) > published.astimezone(WIB).date():
                continue
        except (ValueError, OverflowError):
            continue
        reports.append((published, row))

    # The stable tiebreaker also keeps state imports (ordered by id) from churning releases.
    reports.sort(key=lambda pair: (pair[0], pair[1]["id"]), reverse=True)
    groups = defaultdict(list)
    seen = set()
    for _, row in reports:
        links = {canonical_url(row[key]) for key in ("url", "source_url")}
        if links & seen:
            continue
        seen.update(links)
        groups[_incident_id(row)].append(row)

    cards = []
    for key, group in groups.items():
        lead = group[0]
        status = lead.get("incident_status")
        # Old grouped records may disagree. An ambiguous occurrence date is unknown.
        dates = {r["incident_date"] for r in group if r.get("incident_date")}
        event = dates.pop() if len(dates) == 1 else None
        if event and _day(event) > _instant(group[-1]["published"]).astimezone(WIB).date():
            event = None
        supports = [{"url": r["source_url"], "publisher": r["publisher"], "published": r["published"]}
                    for r in group[1:]]
        cards.append(dict(lead, incident_id=key, first_reported=group[-1]["published"],
                          incident_date=event,
                          location=next((r["location_label"] for r in group if r.get("location_label")), None),
                          status=status if status in STATUSES else "reported", supporting_sources=supports))
    return sorted(cards, key=_rank, reverse=True)[:5]


def render(store, as_of=None, days=None, allowed=None, publishers=None):
    now = _utc(as_of)
    rows = rolling_rows(store, now, days, allowed, publishers)
    return {"schema_version": SCHEMA_VERSION, "generated_at": now.isoformat(),
            "articles": [{k: row[k] for k in CARD_KEYS} for row in rows]}


def export(store, path, internal=False, top5=False, now=None, days=None, allowed=None, publishers=None):
    if top5:
        payload = render(store, now, days, allowed, publishers)
    else:
        # Legacy article export is separate from the public incident contract.
        rows = store.rows() if internal else _approved_rows(store, allowed, publishers)
        keys = ("id", "title", "publisher", "published", "url", "source_url", "incident_status", "incident_key")
        articles = []
        for row in rows:
            evidence = row.get("class_evidence") or row.get("evidence_references")
            if isinstance(evidence, str):
                try:
                    evidence = json.loads(evidence)
                except json.JSONDecodeError:
                    pass
            item = {k: row.get(k) for k in keys}
            if not internal and item["incident_status"] not in STATUSES:
                item["incident_status"] = "reported"
            item.update(evidence=evidence, supporting_sources=row.get("supporting_sources", []) if internal else [])
            articles.append(item)
        payload = {"schema_version": "1.0", "generated_at": _utc(now).isoformat(), "articles": articles}

    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
