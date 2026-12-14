import json
from datetime import datetime, timezone, timedelta

import pytest

from ai_news_sppg.cli import main
from ai_news_sppg.exporter import export, rolling_rows
from ai_news_sppg.storage import Store


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def add(store, title, published, *, incident_key=None, url=None, decision="relevant",
        approved=True):
    aid = store.ingest({
        "title": title, "url": url or f"https://news.example.org/{title.lower().replace(' ', '-')}",
        "summary": "Public report about local infrastructure and response.",
        "published": published.isoformat() if isinstance(published, datetime) else published,
        "incident_key": incident_key,
    }, "news")
    store.classify(aid, decision, evidence=["public report"])
    if approved:
        store.approve(aid)
    return aid


def test_rolling_filters_sorts_limits_and_keeps_sixth(tmp_path):
    s = Store(tmp_path / "state.sqlite3")
    for i in range(6):
        add(s, f"Incident report {i}", NOW - timedelta(days=i))
    add(s, "Not approved", NOW)
    s.approve(s.rows()[-1]["id"], False)
    add(s, "Not relevant", NOW - timedelta(days=1), decision="irrelevant")
    rows = rolling_rows(s, NOW)
    assert [r["title"] for r in rows] == [f"Incident report {i}" for i in range(5)]
    assert len(s.rows()) == 8
    s.close()


def test_rolling_distinct_incident_keys_keep_same_title_and_same_key_collapses(tmp_path):
    s = Store(tmp_path / "state.sqlite3")
    add(s, "Same normalized title", NOW - timedelta(days=3), incident_key="incident-a", url="https://a.example.org/a-old")
    add(s, "Same normalized title", NOW - timedelta(days=2), incident_key="incident-a", url="https://a.example.org/a-new")
    add(s, "Same normalized title", NOW - timedelta(days=1), incident_key="incident-b", url="https://b.example.org/b")

    rows = rolling_rows(s, NOW)

    assert [(row["incident_key"], row["url"]) for row in rows] == [
        ("incident-b", "https://b.example.org/b"),
        ("incident-a", "https://a.example.org/a-new"),
    ]
    assert len(s.rows()) == 3
    s.close()


def test_rolling_cutoff_future_missing_malformed_and_days_zero(tmp_path):
    s = Store(tmp_path / "state.sqlite3")
    add(s, "At cutoff", NOW - timedelta(days=365))
    add(s, "Too old", NOW - timedelta(days=366))
    add(s, "Future", NOW + timedelta(seconds=1))
    add(s, "Missing date", None)
    add(s, "Malformed date", "not-a-date")
    assert [r["title"] for r in rolling_rows(s, NOW)] == ["At cutoff", "Too old"]
    assert [r["title"] for r in rolling_rows(s, NOW, days=365)] == ["At cutoff"]
    with pytest.raises(ValueError, match="days must be positive integer"):
        rolling_rows(s, NOW, 0)
    s.close()


def test_incident_dedup_and_null_keys(tmp_path):
    s = Store(tmp_path / "state.sqlite3")
    add(s, "Shared incident early", NOW - timedelta(days=2), incident_key="same")
    add(s, "Shared incident late", NOW - timedelta(days=1), incident_key="same")
    add(s, "Separate incident", NOW - timedelta(days=3), incident_key=None)
    add(s, "Separate incident newer", NOW - timedelta(days=1), incident_key=None)
    add(s, "Similar incident alpha", NOW - timedelta(days=4), incident_key="alpha")
    add(s, "Similar incident beta", NOW - timedelta(days=5), incident_key="beta")
    rows = rolling_rows(s, NOW)
    assert len(rows) == 5
    assert "Shared incident late" in [r["title"] for r in rows]
    assert "Shared incident early" not in [r["title"] for r in rows]
    assert len({r["id"] for r in rows}) == 5
    s.close()


def test_export_idempotent_and_cli_top5(tmp_path, capsys):
    db = tmp_path / "state.sqlite3"
    s = Store(db)
    for i in range(3):
        add(s, f"CLI report {i}", NOW - timedelta(days=i))
    out = tmp_path / "approved.json"
    export(s, out, top5=True, now=NOW)
    first = out.read_bytes()
    export(s, out, top5=True, now=NOW)
    assert out.read_bytes() == first
    s.close()
    assert main(["top5", "--db", str(db), "--output", str(out), "--as-of", NOW.isoformat(), "--days", "365"]) == 0
    payload = json.loads(out.read_text())
    assert len(payload["articles"]) == 3
    assert [a["title"] for a in payload["articles"]] == ["CLI report 0", "CLI report 1", "CLI report 2"]
    assert main(["top5", "--db", str(db), "--output", str(out), "--as-of", NOW.isoformat(), "--days", "0"]) == 1
    assert "days must be positive integer" in capsys.readouterr().err
