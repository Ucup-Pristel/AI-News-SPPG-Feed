"""Collect RSS, screen reports and reconcile previously published incidents."""

import json
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus
from urllib.request import urlopen

from .collector import canonical_url, collect
from .incidents import assign_incident_keys, withdraw_denied
from .gemini import fingerprint
from .privacy import safe_article
from .models import Article
from .relevance import OFF_TOPIC, classify, is_correction, location_label, strict_fallback
from .storage import PUBLISHABLE

SUMMARY_LIMIT = 400  # enough for a lede; the public repo never stores article bodies
WIB = timezone(timedelta(hours=7))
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
                                 backoff=1.0, sleep=sleep, keep_revisions=True)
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


def _screened(article, publishers):
    """The scheduled path only stores content that may be shared publicly."""
    if publishers is None:
        return article
    publisher = publishers(article.url)
    if not publisher:
        return None
    return safe_article(replace(article, publisher=publisher, image_url=None, image_provenance=None))


def _forget(store, aid):
    with store.db:
        store.db.execute("DELETE FROM classifications WHERE article_id=?", (aid,))
        store.db.execute("DELETE FROM articles WHERE id=?", (aid,))


def _promoted(raw, screened):
    """Omitting a caveat must not turn a disputed report into a publishable one."""
    return (raw.summary != screened.summary and classify(screened).decision == "relevant"
            and classify(raw).decision != "relevant")


def _withdraw_known(store, urls):
    """Use only pre-existing exact links and their assigned groups, never private text."""
    if not urls:
        return 0
    rows = store.rows()
    groups = {r["incident_key"] for r in rows if r["canonical_url"] in urls and r["incident_key"]}
    count = 0
    for row in rows:
        if not row["withdrawn"] and (row["canonical_url"] in urls or row["incident_key"] in groups):
            count += row["review_status"] in PUBLISHABLE
            store.set_fields(row["id"], withdrawn="1", review_status="retracted")
    return count


def _sanitize_archive(store, publishers):
    """Apply today's policy to rows imported from older public snapshots."""
    removed = 0
    for row in store.rows():
        raw = Article(row["title"], row["url"], row["summary"] or "")
        article = _screened(raw, publishers)
        if (not article or article.url != row["url"] or row["canonical_url"] != canonical_url(row["url"])
                or _promoted(raw, article)):
            removed += int(row["review_status"] in ("approved", "auto_approved"))
            _forget(store, row["id"])
            continue
        store.update_content(row["id"], article.title, article.summary)
        # Legacy exports included photos, referral links and copies of raw excerpts.
        with store.db:
            store.db.execute(
                """UPDATE articles SET publisher=?, source_url=url, image_url=NULL, image_provenance=NULL,
                   evidence_references='[]', supporting_sources='[]', listing_url=NULL WHERE id=?""",
                (article.publisher, row["id"]),
            )
    return removed


def run(store, sources, *, fetch=urlopen, sleep=time.sleep, now=None, days=None, blocklist=None,
        delay=1.5, audit=None, publishers=None, ai=None):
    """Count sightings per source. Classification for publication runs once per distinct URL."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days) if days is not None else None
    stats = {"checked_at": now.isoformat(), "sources": [], "found": 0, "skipped_old": 0,
             "skipped_undated": 0, "skipped_future": 0, "skipped_policy": 0,
             "relevant": 0, "uncertain": 0, "irrelevant": 0, "new": 0, "updated": 0}
    removed = _sanitize_archive(store, publishers) if publishers else 0
    # At startup and once per WIB day, look beyond the regular recent headlines.
    # Only RSS results with direct, approved publisher URLs are eligible.
    backfill = publishers and (not store.rows() or now.astimezone(WIB).hour == 1)
    candidates = {}
    private_corrections = set()
    for source in sources:
        if not source.enabled:
            continue
        if stats["sources"]:
            sleep(delay)
        if backfill and source.id == "bing-news":
            extra = tuple(f'keracunan MBG Bandung {year}' for year in range(2025, now.year + 1))
            source = replace(source, queries=tuple(source.queries) + extra)
        records, errors, requests, failed = gather(source, fetch, sleep, delay)
        for url, message in errors:
            store.collection_error(url, message)
        stats["sources"].append({"id": source.id, "publisher": source.publisher, "ok": failed == 0,
                                 "requests": requests, "failed_requests": failed, "items": len(records),
                                 "errors": [m[:160] for _, m in errors][:5] if not publishers else []})
        for article, provenance in records:
            stats["found"] += 1
            published = article.published
            if published is None:
                stats["skipped_undated"] += 1
                continue
            published = published if published.tzinfo else published.replace(tzinfo=timezone.utc)
            if published > now:
                stats["skipped_future"] += 1
                continue
            if cutoff and published < cutoff:
                stats["skipped_old"] += 1
                continue
            raw = article
            article = _screened(replace(raw, summary=(raw.summary or "")[:SUMMARY_LIMIT]), publishers)
            if publishers and (not article or raw.summary != article.summary):
                # A private correction can veto its own known URL without ever being
                # stored, audited, sent to the model or matched by geographic similarity.
                if publishers(raw.url):
                    correction = is_correction(raw)
                    if correction and (not article or not is_correction(article)):
                        private_corrections.add(canonical_url(raw.url))
                        article = None
                    elif article and (_promoted(raw, article) or (not correction and is_correction(article))):
                        article = None
            if not article:
                stats["skipped_policy"] += 1
                continue
            result = classify(article)
            stats[result.decision] += 1
            if audit is not None and OFF_TOPIC not in result.reasons:
                audit.append(audit_item(source, article, published, result))
            url = canonical_url(article.url)
            # A correction wins over an older search result for the same URL.
            priority = (is_correction(article), published, source.access_type != "search_rss", len(article.summary))
            if url not in candidates or priority > candidates[url][0]:
                candidates[url] = (priority, article, source, provenance, result)

    removed += _withdraw_known(store, private_corrections)
    for url, ((_, published, *_), article, source, provenance, result) in candidates.items():
        if url in private_corrections:
            continue
        known = store.db.execute("SELECT * FROM articles WHERE canonical_url=?", (url,)).fetchone()
        if known:
            if known["discovery_method"] == MANUAL or known["withdrawn"]:
                continue
            if publishers:
                prior = Article(known["title"], url, known["summary"] or "")
                if is_correction(prior) and not is_correction(article):
                    continue
                if not is_correction(article) and published < (_published(known["published"]) or published):
                    continue
                stats["updated"] += store.update_content(known["id"], article.title, article.summary)
            continue
        if result.decision == "irrelevant" and not is_correction(article):
            continue
        # Keep only plausible candidates in the public archive. General health RSS is noisy.
        if publishers and result.decision == "uncertain" and any(
                r.startswith(("tidak menyebut MBG", "tidak ada indikasi")) for r in result.reasons):
            continue
        if publishers:
            provenance.pop("listing_url", None)
        store.ingest({"title": article.title, "url": article.url, "source_url": article.url,
                      "summary": article.summary, "published": published.isoformat(),
                      "publisher": article.publisher or source.publisher, "image_url": article.image_url,
                      "image_provenance": article.image_provenance, "observed_at": now.isoformat(),
                      "collected_at": now.isoformat(), **provenance}, source.id)
        stats["new"] += 1
    stats.update(refresh(store, blocklist, ai=ai))
    stats["retracted"] += removed
    return stats


def _hybrid(store, row, article, result, ai, counts):
    # Gemini may veto a plausible report. It can never override scope, privacy or a denial.
    signature = fingerprint(article)
    verdict = row.get("ai_verdict") if row.get("ai_fingerprint") == signature else None
    if verdict:
        counts["ai_cached"] += 1
    else:
        verdict = ai.classify(article)
        if verdict:
            store.set_fields(row["id"], ai_fingerprint=signature, ai_verdict=verdict)
    if verdict == "relevant":
        return result
    if verdict is None:
        counts["fallback"] += 1
        if strict_fallback(article):
            return result
    return replace(result, decision="uncertain", reasons=("bukti belum cukup untuk publikasi otomatis",))


def refresh(store, blocklist=None, *, ai=None):
    """Reapply local rules even on cached AI decisions and retract contradicted reports."""
    blocklist = blocklist or Blocklist()
    counts = {"auto_approved": 0, "blocked": 0, "retracted": 0, "ai_cached": 0, "fallback": 0}
    denials = set()
    for row in sorted(store.rows(), key=lambda r: r.get("published") or "", reverse=True):
        article = Article(row["title"] or "", row["url"] or "", row["summary"] or "")
        status = row.get("review_status")
        if is_correction(article):
            denials.add(row["id"])
        if row.get("withdrawn"):
            continue
        result = classify(article)
        if row.get("discovery_method") == MANUAL and ai is None:
            store.set_fields(row["id"], location_region=result.region, location_district=result.district,
                             location_label=result.location_label)
            if blocklist.blocks(row):
                counts["blocked"] += 1
            continue
        blocked = blocklist.blocks(row)
        if result.decision == "relevant" and ai is not None and not blocked:
            result = _hybrid(store, row, article, result, ai, counts)
        store.classify(row["id"], result.decision, result.evidence, reasons=result.reasons)
        fields = dict(location_region=result.region, location_district=result.district,
                      location_label=result.location_label)
        new = status
        if result.decision == "relevant" and status != "rejected":
            fields["incident_status"] = result.incident_status
            new = "blocked" if blocked else "auto_approved"
        elif status in ("auto_approved", "approved"):
            new = "unreviewed"
        if status in ("auto_approved", "approved") and new not in ("auto_approved", "approved"):
            counts["retracted"] += 1
        if new == "blocked":
            counts["blocked"] += 1
        store.set_fields(row["id"], review_status=new, **fields)
    counts["incident_keys_assigned"] = assign_incident_keys(store)
    counts["retracted"] += withdraw_denied(store, denials)
    counts["auto_approved"] = sum(r["review_status"] == "auto_approved" for r in store.rows(approved_only=True))
    return counts
