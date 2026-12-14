import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone

from . import __version__, status_message
from .collector import collect
from .curation import load as load_curation
from .discovery import discover
from .exporter import export
from .models import SourceConfig
from .monitor import Blocklist, run as run_monitor
from .publish import publish
from .publishers import PublisherList
from .gemini import Gemini
from .relevance import classify
from .sources import load_sources
from .stage import stage
from .state import export_state, import_state
from .storage import Store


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
        store.classify(aid, result.decision, result.evidence, reasons=result.reasons)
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
        aid = store.ingest(record, record["source_id"], overwrite=True)
        store.classify(aid, "relevant", record["evidence_references"])
        if before: duplicates += 1
        else: inserted += 1
    print(json.dumps({"inserted": inserted, "duplicates": duplicates, "errors": errors}))
    return 0


def _blocklist(args):
    try:
        return Blocklist.load(args.blocklist)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(f"invalid blocklist: {exc}")


def _write_json(path, payload):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1, sort_keys=True)
        handle.write("\n")


def _monitor(args, store, sources, fetch=None):
    blocklist = _blocklist(args)
    kwargs = {"fetch": fetch} if fetch else {}
    audit = [] if args.audit_output else None
    publishers = _publishers(args)
    ai = Gemini() if args.cmd == "monitor" else None
    stats = run_monitor(store, sources, days=args.days, blocklist=blocklist, audit=audit,
                        publishers=publishers, ai=ai, **kwargs)
    if args.audit_output:
        _write_json(args.audit_output, {"schema_version": "1.0", "checked_at": stats["checked_at"], "items": audit})
    published = len({(r.get("incident_key") or r["id"]) for r in store.rows(approved_only=True)
                     if r.get("decision") == "relevant" and not blocklist.blocks(r)})
    status = {"schema_version": "1.0", "checked_at": stats.pop("checked_at"), "sources": stats.pop("sources"),
              "counts": dict(stats, publishable_incidents=published)}
    if ai is not None:
        status["gemini"] = ai.stats
    if args.status_output:
        _write_json(args.status_output, status)
    print(json.dumps(status, ensure_ascii=False))
    return 0


def _publishers(args):
    return PublisherList.load(args.publishers) if args.publishers else None


def _doctor(args):
    checks = {"python": sys.version.split()[0], "python_ok": sys.version_info >= (3, 12), "version": __version__}
    ok = checks["python_ok"]
    try:
        if args.publishers:
            checks["publishers"] = len(_publishers(args).publishers)
        sources = load_sources(args.sources_file)
        enabled = [s for s in sources if s.enabled]
        checks["sources"] = {"total": len(sources), "enabled": [s.id for s in enabled]}
        bad = [s.id for s in enabled if s.access_type not in ("rss", "atom", "search_rss")
               or (s.access_type == "search_rss" and ("{query}" not in s.url or not s.queries))]
        if bad:
            checks["sources"]["invalid"] = bad; ok = False
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        checks["sources"] = {"error": str(exc)}; ok = False
    try:
        checks["blocklist_entries"] = len(Blocklist.load(args.blocklist))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        checks["blocklist_error"] = str(exc); ok = False
    if args.db:
        try:
            Store(args.db).close(); checks["db"] = "ok"
        except Exception as exc:  # report any storage failure as a failed check
            checks["db"] = str(exc); ok = False
    checks["ok"] = ok
    print(json.dumps(checks))
    return 0 if ok else 1


def _offline_fetch(path):
    payload = open(path, "rb").read()

    class Response:
        def read(self, size=-1):
            return payload

    return lambda request, timeout=10: Response()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ai-news-sppg")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--message")
    sub = parser.add_subparsers(dest="cmd")
    commands = ("doctor", "sources", "collect", "run", "export", "top5", "publish", "stage", "stats", "approve",
                "reject", "backfill", "discover", "curate", "monitor", "state-export", "state-import")
    for name in commands:
        p = sub.add_parser(name)
        p.add_argument("--db")
        p.add_argument("--sources", dest="sources_file")
        p.add_argument("--source", dest="source_id")
        p.add_argument("--live", action="store_true")
        p.add_argument("--offline-fixture")
        p.add_argument("--output", required=name in ("stage", "state-export"))
        p.add_argument("--input", required=name in ("stage", "state-import"))
        p.add_argument("--internal", action="store_true")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--as-of")
        p.add_argument("--since")
        p.add_argument("--days", type=int)
        p.add_argument("--publishers", default="config/publishers.json" if name == "monitor" else None)
        p.add_argument("--top5", action="store_true")
        p.add_argument("--blocklist")
        p.add_argument("--status-output")
        p.add_argument("--audit-output")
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
    if args.cmd == "doctor":
        return _doctor(args)
    if args.cmd == "stage":
        try:
            stage(args.input, args.output, publishers=_publishers(args))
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
        if args.cmd == "state-export":
            print(json.dumps({"articles": export_state(store, args.output)})); return 0
        if args.cmd == "state-import":
            try:
                print(json.dumps({"articles": import_state(store, args.input)})); return 0
            except (OSError, ValueError) as exc:
                print(exc, file=sys.stderr); return 1
        if args.cmd == "monitor":
            if not args.live:
                raise SystemExit("monitor requires --live (it fetches the configured sources)")
            return _monitor(args, store, load_sources(args.sources_file))
        if args.cmd == "backfill":
            if not args.offline_fixture:
                raise SystemExit("backfill requires --offline-fixture")
            configured = load_sources(args.sources_file)
            base = next((s for s in configured if s.id == args.source_id), None) if args.source_id else None
            source = SourceConfig(base.id if base else (args.source_id or "offline"),
                                  base.publisher if base else "", "offline://fixture", "rss", True)
            return _monitor(args, store, [source], fetch=_offline_fetch(args.offline_fixture))
        if args.cmd in ("export", "top5"):
            try:
                export(store, args.output or "approved.json", internal=args.internal, top5=args.cmd == "top5", now=_date(args.as_of), days=args.days, publishers=_publishers(args))
            except ValueError as exc:
                print(exc, file=sys.stderr); return 1
            return 0
        if args.cmd == "publish":
            blocklist = _blocklist(args)
            try:
                rid = publish(store, args.output or "site", _date(args.as_of), args.days, args.dry_run,
                              allowed=lambda row: not blocklist.blocks(row), publishers=_publishers(args))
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
            articles, errors = collect("offline://fixture", source=source.id, publisher=source.publisher,
                                       fetch=_offline_fetch(args.offline_fixture))
            for article in articles:
                aid = store.ingest(vars(article), source.id)
                result = classify(article)
                store.classify(aid, result.decision, result.evidence, reasons=result.reasons)
            if args.cmd == "run":
                export(store, args.output or "approved.json")
            print(json.dumps({"collected": len(articles), "errors": len(errors), "auto_approved": 0}))
            return 0
        raise SystemExit("unsupported command")
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
