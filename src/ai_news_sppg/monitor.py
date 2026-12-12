"""Scheduled monitoring: fetch every enabled source, screen, store, and apply the publication policy.

Policy (decided for this project): publication is fully automatic. An article is published only when the
deterministic classifier marks it ``relevant``; ``uncertain`` articles are stored for audit but never
published, and ``irrelevant`` ones are not stored. Entries in the blocklist are never published.
Manually curated records keep their manual review status.
"""

import json
import re
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus
from urllib.request import urlopen

from .collector import canonical_url, collect
from .discovery import discover
from .models import Article
from .relevance import OFF_TOPIC, classify, location_label

SUMMARY_LIMIT = 400  # enough for a lede; the public repo never stores article bodies
WIB = timezone(timedelta(hours=7))
INCIDENT_WINDOW = timedelta(days=4)
MANUAL = "manual_curation"


class Blocklist:
    """Articles that must never be published, by state id or article URL."""

    def __init__(self, ids=(), urls=()):
        self.ids = set(ids)
        self.urls = {canonical_url(u) for u in urls}

    @classmethod
    def load(cls, path):
        if not path:
            return cls()
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        entries = data.get("entries", []) if isinstance(data, dict) else None
        if not isinstance(entries, list) or not all(isinstance(e, dict) and (e.get("id") or e.get("url")) for e in entries):
            raise ValueError("blocklist must be {\"entries\": [{\"url\" or \"id\": ..., \"reason\": ...}]}")
        return cls([e["id"] for e in entries if e.get("id")], [e["url"] for e in entries if e.get("url")])

    def blocks(self, row):
        if row.get("id") in self.ids:
            return True
        return any(canonical_url(row.get(k) or "") in self.urls for k in ("canonical_url", "url", "source_url") if row.get(k))

    def __len__(self):
        return len(self.ids) + len(self.urls)


def _published(value):
    if not value:
        return None
    try:
        date = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return date if date.tzinfo else date.replace(tzinfo=timezone.utc)


def _feed_url(source, query):
    return source.url.replace("{query}", quote_plus(query))


def gather(source, fetch=urlopen, sleep=time.sleep, delay=1.5, retries=2):
    """Fetch one source. Returns (records, errors, requests, failed_requests)."""
    records, errors, requests, failed = [], [], 0, 0

    def feed(url, provenance):
        nonlocal requests, failed
        requests += 1
        articles, errs = collect(url, source=source.id, publisher=source.publisher, fetch=fetch, retries=retries,
                                 backoff=1.0, sleep=sleep)
        if len(errs) > retries:
            failed += 1
            errors.append((url, errs[-1]))
        records.extend((a, dict(provenance, listing_url=url)) for a in articles)

    if source.access_type in ("rss", "atom"):
        feed(source.url, {"discovery_method": source.access_type})
    elif source.access_type == "search_rss":
        for index, query in enumerate(source.queries):
            if index:
                sleep(delay)
            feed(_feed_url(source, query), {"discovery_method": "search_rss", "discovery_query": query})
    elif source.access_type in ("search", "tag"):
        for index, query in enumerate(source.queries or ("",)):
            if index:
                sleep(delay)
            requests += 1
            errs = []
            found = discover(source, query, pages=2, fetcher=fetch, sleep=sleep, on_error=lambda u, m: errs.append((u, m)))
            if errs and not found:
                failed += 1
            errors.extend(errs)
            records.extend((r["article"], r["provenance"]) for r in found)
    else:
        requests, failed = 1, 1
        errors.append((source.url, f"unsupported access_type {source.access_type!r}"))
    return records, errors, requests, failed


def audit_item(source, article, published, result):
    """How the screening read one item of this run, for the public audit file."""
    location = result.location_label if result.decision == "relevant" else location_label(article)
    return {"title": article.title, "url": article.url, "publisher": article.publisher or source.publisher,
            "published": published.isoformat(), "source_id": source.id, "decision": result.decision,
            "reasons": list(result.reasons), "location": location}


def run(store, sources, *, fetch=urlopen, sleep=time.sleep, now=None, days=365, blocklist=None, delay=1.5, audit=None):
    """One monitor pass over ``sources``; returns the counts for status.json.

    When ``audit`` is a list, every screened item that names MBG/SPPG or a health problem is appended to it
    (see audit_item), whatever the decision; items that name neither are left out.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    blocklist = blocklist or Blocklist()
    stats = {"checked_at": now.isoformat(), "sources": [], "found": 0, "skipped_old": 0, "skipped_undated": 0,
             "relevant": 0, "uncertain": 0, "irrelevant": 0, "new": 0}
    first = True
    for source in sources:
        if not source.enabled:
            continue
        if not first:
            sleep(delay)
        first = False
        records, errors, requests, failed = gather(source, fetch, sleep, delay)
        for url, message in errors:
            store.collection_error(url, message)
        stats["sources"].append({"id": source.id, "publisher": source.publisher, "ok": failed < requests,
                                 "requests": requests, "failed_requests": failed, "items": len(records),
                                 "errors": [m[:160] for _, m in errors][:5]})
        for article, provenance in records:
            stats["found"] += 1
            published = article.published
            if published is None:
                stats["skipped_undated"] += 1
                continue
            published = published if published.tzinfo else published.replace(tzinfo=timezone.utc)
            if published < cutoff:
                stats["skipped_old"] += 1
                continue
            article = replace(article, summary=(article.summary or "")[:SUMMARY_LIMIT])
            result = classify(article)
            stats[result.decision] += 1
            if audit is not None and OFF_TOPIC not in result.reasons:
                audit.append(audit_item(source, article, published, result))
            if result.decision == "irrelevant":
                continue
            values = {"title": article.title, "url": article.url, "source_url": article.url,
                      "summary": article.summary, "published": published.isoformat(),
                      "publisher": article.publisher or source.publisher, "image_url": article.image_url,
                      "image_provenance": article.image_provenance, "observed_at": now.isoformat(),
                      "collected_at": now.isoformat(), **provenance}
            known = store.db.execute("SELECT 1 FROM articles WHERE canonical_url=?",
                                     (canonical_url(article.url),)).fetchone()
            store.ingest(values, source.id)
            stats["new"] += 0 if known else 1
    # Classification is stored by refresh() from the stored text only, so a second sighting with a slightly
    # different title cannot flip the stored decision back and forth between runs.
    stats.update(refresh(store, blocklist))
    return stats


def refresh(store, blocklist=None):
    """Re-screen stored rows with the current rules and apply the automatic publication policy.

    Re-screening every run means a rule change applies to older rows too, including retracting an
    automatic approval that the stricter rules no longer support.
    """
    blocklist = blocklist or Blocklist()
    counts = {"auto_approved": 0, "blocked": 0, "retracted": 0}
    for row in store.rows():
        status = row.get("review_status")
        result = classify(Article(row.get("title") or "", row.get("url") or "", row.get("summary") or ""))
        if row.get("discovery_method") == MANUAL:
            # A curator decided on this record; only the display location is derived from its title.
            store.set_fields(row["id"], location_region=result.region, location_district=result.district,
                             location_label=result.location_label)
            if blocklist.blocks(row):
                counts["blocked"] += 1
            continue
        store.classify(row["id"], result.decision, result.evidence, reasons=result.reasons)
        fields = {"location_region": result.region, "location_district": result.district,
                  "location_label": result.location_label}
        if result.decision == "relevant":
            fields["incident_status"] = result.incident_status
        new = status
        if result.decision == "relevant" and status in ("unreviewed", "auto_approved", "blocked", None):
            new = "blocked" if blocklist.blocks(row) else "auto_approved"
        elif result.decision != "relevant" and status == "auto_approved":
            new = "unreviewed"
            counts["retracted"] += 1
        if new != status:
            fields["review_status"] = new
        store.set_fields(row["id"], **fields)
        if new == "auto_approved":
            counts["auto_approved"] += 1
        elif new == "blocked":
            counts["blocked"] += 1
    counts["incident_keys_assigned"] = assign_incident_keys(store)
    return counts


def _slug(value):
    return re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-") or "lokasi"


def _regions_match(region, regions):
    if not region or not regions:
        return True
    bandung = {"Bandung", "Kota Bandung", "Kabupaten Bandung"}
    if region == "Bandung":
        return bool(regions & bandung)
    return region in regions or ("Bandung" in regions and region in bandung)


def assign_incident_keys(store, window=INCIDENT_WINDOW):
    """Group published articles about the same incident: same place, published within a few days.

    Keys are assigned once and never rewritten, so a card does not jump between incidents across runs.
    """
    rows = [r for r in store.rows(approved_only=True) if r.get("decision") == "relevant" and _published(r.get("published"))]
    clusters = {}

    def add(key, row):
        cluster = clusters.setdefault(key, {"dates": [], "districts": set(), "regions": set()})
        cluster["dates"].append(_published(row["published"]))
        if row.get("location_district"):
            cluster["districts"].add(row["location_district"])
        if row.get("location_region"):
            cluster["regions"].add(row["location_region"])

    for row in rows:
        if row.get("incident_key"):
            add(row["incident_key"], row)
    assigned = 0
    pending = sorted((r for r in rows if not r.get("incident_key")), key=lambda r: (_published(r["published"]), r["id"]))
    for row in pending:
        place = row.get("location_district") or row.get("location_region")
        if not place:
            continue
        when = _published(row["published"])
        best = None
        for key, cluster in clusters.items():
            gap = min(abs(when - d) for d in cluster["dates"])
            if gap > window:
                continue
            district = row.get("location_district")
            if district and cluster["districts"] and district not in cluster["districts"]:
                continue
            if not district and len(cluster["districts"]) > 1:
                continue
            if not _regions_match(row.get("location_region"), cluster["regions"]):
                continue
            if best is None or gap < best[0]:
                best = (gap, key)
        if best:
            key = best[1]
        else:
            base = f"{_slug(place)}-{when.astimezone(WIB):%Y%m%d}"
            key, n = base, 2
            while key in clusters:
                key, n = f"{base}-{n}", n + 1
        store.set_fields(row["id"], incident_key=key)
        row["incident_key"] = key
        add(key, row)
        assigned += 1
    return assigned
