import argparse
from .stage import stage
import json
import sys
from datetime import datetime, timedelta, timezone

from . import __version__, status_message
from .collector import collect
from .discovery import discover
from .exporter import export
from .publish import publish
from .relevance import classify
from .sources import load_sources
from .storage import Store
from .curation import load as load_curation


def _date(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _discover(args, store):
    if not args.live:
        raise SystemExit("discover requires --live")
    if not args.source_id:
        raise SystemExit("discover requires --source")
    source = next((s for s in load_sources(args.sources_file) if s.id == args.source_id), None)
    if source is None or not source.enabled:
        raise SystemExit("source missing or disabled")
    if source.access_type not in ("search", "tag"):
        raise SystemExit("source access_type must be search or tag")
    if args.query and args.query not in source.queries:
        raise SystemExit("query must match configured source query")
    query = args.query or (source.queries[0] if source.queries else "")
    fetch_errors = []
    records = discover(source, query, pages=min(2, max(1, args.pages)), on_error=lambda url, msg: fetch_errors.append((url, msg)))
    for url, message in fetch_errors:
        store.collection_error(url, message)
    cutoff = _date(args.since)
    if cutoff is None and args.days is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=args.days)
    counts = {"found": len(records), "stored": 0, "skipped_date": 0, "irrelevant": 0, "uncertain": 0, "errors": len(fetch_errors)}
    for record in records:
        article = record["article"]
        published = article.published
        if published is not None:
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            if cutoff and published < cutoff:
                counts["skipped_date"] += 1
                continue
        result = classify(article)
        if result.decision == "irrelevant":
            counts["irrelevant"] += 1
            continue
        if result.decision == "uncertain":
            counts["uncertain"] += 1
        values = vars(article).copy()
        values.update(record.get("provenance", {}))
        values["published"] = published.isoformat() if published else None
        values["source_id"] = source.id
        values["review_status"] = "unreviewed"
        aid = store.ingest(values, source.id)
        store.classify(aid, result.decision, result.evidence)
        counts["stored"] += 1
    print(json.dumps(counts))
    return 0

def _curate(args, store):
    inserted = duplicates = errors = 0
    try:
        records = load_curation(args.file)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"inserted": 0, "duplicates": 0, "errors": 1, "message": str(exc)}))
        return 1
    for record in records:
        before = store.db.execute("SELECT 1 FROM articles WHERE canonical_url=?", (record["url"],)).fetchone()
        aid = store.ingest(record, record["source_id"])
        store.classify(aid, "relevant", record["evidence_references"])
        if before: duplicates += 1
        else: inserted += 1
        print(json.dumps({"inserted": inserted, "duplicates": duplicates, "errors": errors}))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--message")
    sub = parser.add_subparsers(dest="cmd")
    commands = ("doctor", "sources", "collect", "run", "export", "top5", "publish", "stage", "stats", "approve", "reject", "backfill", "discover", "curate")
    for name in commands:
        p = sub.add_parser(name)
        p.add_argument("--db")
        p.add_argument("--sources", dest="sources_file")
        p.add_argument("--source", dest="source_id")
        p.add_argument("--live", action="store_true")
        p.add_argument("--offline-fixture")
        p.add_argument("--output", required=name == "stage")
        if name == "stage":
            p.add_argument("--input", required=True)
        p.add_argument("--internal", action="store_true")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--as-of")
        p.add_argument("--since")
        p.add_argument("--days", type=int, default=365)
        p.add_argument("--top5", action="store_true")
    sub.choices["discover"].add_argument("--query")
    sub.choices["discover"].add_argument("--pages", type=int, default=1)
    sub.choices["curate"].add_argument("--file", required=True)
    for name in ("approve", "reject"):
        sub.choices[name].add_argument("id")
    args = parser.parse_args(argv)
    if args.message:
        print(status_message(args.message)); return 0
    if not args.cmd:
        parser.print_help(); return 0
    if args.cmd == "sources":
        print(json.dumps([s.__dict__ for s in load_sources(args.sources_file)])); return 0
    if args.cmd == "stage":
        try:
            stage(args.input, args.output)
            print(json.dumps({"staged": args.output}))
            return 0
        except (ValueError, OSError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
    if not args.db:
        raise SystemExit("--db required")
    store = Store(args.db)
    try:
        if args.cmd == "discover": return _discover(args, store)
        if args.cmd == "curate": return _curate(args, store)
        if args.cmd in ("export", "top5"):
            try:
                export(store, args.output or "approved.json", internal=args.internal, top5=args.cmd == "top5", now=_date(args.as_of), days=args.days)
            except ValueError as exc:
                print(exc, file=sys.stderr); return 1
            return 0
        if args.cmd == "publish":
            try:
                rid = publish(store, args.output or "site", _date(args.as_of), args.days, args.dry_run)
                print(json.dumps({"release": rid, "dry_run": args.dry_run})); return 0
            except (ValueError, OSError) as exc:
                print(exc, file=sys.stderr); return 1
        if args.cmd == "stats":
            print(json.dumps({"articles": len(store.rows()), "approved": len(store.rows(True))})); return 0
        if args.cmd in ("approve", "reject"):
            changed = store.approve(args.id, args.cmd == "approve") if args.cmd == "approve" else store.reject(args.id)
            if not changed: raise SystemExit("unknown ID")
            return 0
        if args.cmd in ("collect", "run"):
            source = load_sources(args.sources_file)[0]
            if not args.offline_fixture:
                raise SystemExit("collect requires --offline-fixture")
            payload = open(args.offline_fixture, "rb").read()
            class Response:
                def read(self, size=-1):
                    return payload
            articles, errors = collect("offline://fixture", source=source.id,
                                       fetch=lambda request, timeout=10: Response())
            for article in articles:
                aid = store.ingest(vars(article), source.id)
                result = classify(article)
                store.classify(aid, result.decision, result.evidence)
            if args.cmd == "run":
                export(store, args.output or "approved.json")
            print(json.dumps({"collected": len(articles), "errors": len(errors), "auto_approved": 0}))
            return 0
        raise SystemExit("unsupported command")
    finally:
        store.close()


if __name__ == "__main__":
    main()
