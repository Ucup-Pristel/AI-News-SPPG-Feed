from pathlib import Path
from datetime import datetime, timedelta, timezone
import json

import pytest

from ai_news_sppg.discovery import discover, parse_listing
from ai_news_sppg.exporter import export
from ai_news_sppg.models import Article, SourceConfig
from ai_news_sppg.storage import Store
from ai_news_sppg import cli


def test_antara_fixture_parses_deduped_urls_and_dates():
    payload = (Path(__file__).parent / "fixtures" / "antara_listing.html").read_bytes()
    rows = parse_listing(payload, "antara-search", "https://example.test", "q")
    assert rows
    urls = [r["article"].url for r in rows]
    assert len(urls) == len(set(urls))
    published = next(r["article"].published for r in rows if r["article"].published)
    assert published.tzinfo is not None
    assert published.utcoffset() == timedelta(0)
    assert any(r["article"].published is None for r in rows)


def test_parse_listing_never_needs_network():
    assert parse_listing(b"<a href='/berita/foo'>X</a>", "antara-search", "https://example.test", "q")


class Response:
    def __init__(self, payload): self.payload = payload
    def read(self, size=-1): return self.payload


def test_discover_dedupes_and_injects_fetch_sleep_with_retry():
    calls, sleeps = [], []
    payload = b'<a href="/berita/a">A 1 Januari 2026</a><a href="/berita/a">A 1 Januari 2026</a>'
    def fetcher(request, timeout=10):
        calls.append(request.full_url)
        if len(calls) == 1: raise OSError("temporary")
        return Response(payload)
    rows = discover(SourceConfig("s", "S", "https://example.test/search", "search"), "q",
                    fetcher=fetcher, sleep=sleeps.append, max_retries=1)
    assert len(rows) == 1
    assert sleeps == [1]
    assert len(calls) == 2


def test_discover_exhausts_bounded_retries_and_reports_error():
    calls, sleeps, errors = [], [], []
    def fetcher(request, timeout=10):
        calls.append(request.full_url)
        raise OSError("down")
    rows = discover(SourceConfig("s", "S", "https://example.test/search", "search"), "q",
                    fetcher=fetcher, sleep=sleeps.append, max_retries=2,
                    on_error=lambda url, msg: errors.append((url, msg)))
    assert rows == []
    assert len(calls) == 3 and sleeps == [1, 2]
    assert errors and errors[0][1] == "down"


def test_cli_discovery_stores_windowed_provenance_pending_and_export_excludes(monkeypatch, tmp_path, capsys):
    source = SourceConfig("s", "S", "https://example.test/search", "search", True, queries=("q",))
    dated = Article("Keracunan MBG Kota Bandung", "https://example.test/berita/dated", published=datetime.now(timezone.utc), source="s")
    stale = Article("stale", "https://example.test/berita/stale", published=datetime(2020, 1, 2, tzinfo=timezone.utc), source="s")
    undated = Article("undated", "https://example.test/berita/undated", source="s")
    records = [{"article": a, "provenance": {"discovery_method": "listing", "discovery_query": "q",
        "listing_url": "https://example.test/search?query=q", "observed_at": "2026-01-03T00:00:00+00:00"}}
        for a in (dated, stale, undated)]
    monkeypatch.setattr(cli, "load_sources", lambda _: [source])
    monkeypatch.setattr(cli, "discover", lambda *args, **kwargs: records)
    db = tmp_path / "x.sqlite"
    store = Store(db)
    args = type("Args", (), {"live": True, "source_id": "s", "sources_file": None, "query": "q",
        "pages": 2, "since": "2025-01-01T00:00:00+00:00", "days": 1000})()
    assert cli._discover(args, store) == 0
    counts = json.loads(capsys.readouterr().out)
    assert counts["stored"] == 1
    assert counts["skipped_date"] == 1
    rows = store.rows()
    assert len(rows) == 1
    candidate = rows[0]
    assert not candidate["url"].split("/", 3)[2].endswith(".invalid")
    for value in (candidate["title"], candidate["summary"], candidate["source_id"]):
        assert not any(marker in value.lower() for marker in ("fixture", "test-only", "test only"))
    assert candidate["review_status"] == "unreviewed"
    assert all(r["discovery_method"] == "listing" and r["discovery_query"] == "q" for r in rows)
    assert all(r["listing_url"] and r["observed_at"] for r in rows)
    assert store.rows(True) == []
    output = tmp_path / "public.json"
    export(store, output)
    assert json.loads(output.read_text())["articles"] == []
    store.close()


def test_cli_rejects_disallowed_query(monkeypatch, tmp_path):
    source = SourceConfig("s", "S", "https://example.test/search", "search", True, queries=("allowed",))
    monkeypatch.setattr(cli, "load_sources", lambda _: [source])
    store = Store(tmp_path / "x.sqlite")
    args = type("Args", (), {"live": True, "source_id": "s", "sources_file": None, "query": "nope", "pages": 1, "since": None, "days": 1})()
    with pytest.raises(SystemExit, match="query must match"):
        cli._discover(args, store)
    store.close()
