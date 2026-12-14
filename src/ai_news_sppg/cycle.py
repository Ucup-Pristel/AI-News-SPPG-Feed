"""Run one validated hourly publication or a local, isolated 24-hour observation."""

import argparse
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from .gemini import Gemini
from .monitor import Blocklist, run
from .publish import current_release, publish, read_release
from .publishers import PublisherList
from .sources import load_sources
from .stage import stage
from .state import export_state, import_state
from .storage import Store


def health(stats, previous):
    sources = stats["sources"]
    any_response = any(s["requests"] > s["failed_requests"] for s in sources)
    if not any_response:
        return "offline", previous
    mode = "healthy" if all(s["ok"] for s in sources) else "partial"
    return mode, stats["checked_at"]


def _write(path, payload):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    temporary.chmod(0o644)
    temporary.replace(path)


def cycle(state, output, *, sources, publishers, blocklist, ai, **monitor_options):
    started = time.monotonic()
    state.mkdir(parents=True, exist_ok=True)
    archive, releases = state / "articles.jsonl", state / "site"
    status_path = state / "status.json"
    previous = json.loads(status_path.read_text()) if status_path.exists() else {}
    last = current_release(releases, publishers)
    if last and last[1]["articles"] and (not archive.exists() or not archive.stat().st_size):
        raise ValueError("arsip hilang, rilis aktif dipertahankan")
    with tempfile.TemporaryDirectory() as work:
        store = Store(str(Path(work) / "work.sqlite3"))
        try:
            if archive.exists():
                count = import_state(store, archive)
                if not count and last and last[1]["articles"]:
                    raise ValueError("arsip kosong, rilis aktif dipertahankan")
            stats = run(store, sources, publishers=publishers, blocklist=blocklist, ai=ai, **monitor_options)
            mode, success = health(stats, previous.get("last_success_at"))
            if mode == "offline" and not last and not store.rows():
                raise RuntimeError("tidak ada sumber yang dapat diakses atau arsip yang dapat dipulihkan")
            if last and last[1]["articles"] and not store.rows(True) and not stats["retracted"] and not stats["blocked"]:
                raise ValueError("arsip kosong tanpa penarikan, rilis aktif dipertahankan")
            publish(store, releases, allowed=lambda r: not blocklist.blocks(r), publishers=publishers)
            manifest, payload = read_release(releases, publishers)
            stats["publishable_incidents"] = len({r["incident_key"] or r["id"] for r in store.rows(True)
                                                  if r["decision"] == "relevant" and not blocklist.blocks(r)})
            stats["displayed"] = len(payload["articles"])
            status = {"schema_version": "1.2", "checked_at": stats.pop("checked_at"),
                      "last_success_at": success, "health": mode, "sources": stats.pop("sources"),
                      "gemini": ai.stats, "counts": stats, "release_sha256": manifest["sha256"],
                      "duration_seconds": round(time.monotonic() - started, 2)}
            export_state(store, archive)
            _write(status_path, status)
            stage(releases, output, publishers=publishers)
            _write(output / "status.json", status)
            return status
        finally:
            store.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("state", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--observe", action="store_true", help="log 25 hourly observations across 24 hours")
    args = parser.parse_args()
    config = dict(sources=load_sources(os.getenv("SOURCES", "config/sources.json")),
                  publishers=PublisherList.load(os.getenv("PUBLISHERS", "config/publishers.json")),
                  blocklist=Blocklist.load(os.getenv("BLOCKLIST", "config/blocklist.json")))
    if args.state.resolve().is_relative_to(args.output.resolve()) or args.output.resolve().is_relative_to(args.state.resolve()):
        parser.error("gunakan direktori terpisah untuk arsip dan hasil publik")
    args.state.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    for hour in range(25 if args.observe else 1):
        time.sleep(max(0, start + hour * 3600 - time.monotonic()))
        try:
            result = cycle(args.state, args.output, ai=Gemini(), **config)
        except Exception as exc:
            if not args.observe:
                raise
            result = {"health": "failed", "error": type(exc).__name__,
                      "checked_at": datetime.now(timezone.utc).isoformat()}
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if args.observe:
            with (args.state / "observations.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
