import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ai_news_sppg.cli import _curate, main
from ai_news_sppg.curation import load
from ai_news_sppg.exporter import export
from ai_news_sppg.storage import Store


EXAMPLE = Path(__file__).parents[1] / "examples/cimahi_mbg_2026_curation.json"


def test_official_example_has_two_valid_records():
    rows = load(EXAMPLE)
    assert len(rows) == 2
    assert all(row["source_id"] == "cimahi-kota" for row in rows)


@pytest.mark.parametrize("mutate", [
    lambda value: {},
    lambda value: {**value, "title": None},
    lambda value: {**value, "source_url": "http://example.invalid/news"},
    lambda value: {**value, "publication_timestamp": "2026-03-05"},
    lambda value: {**value, "evidence_references": ["weak evidence"]},
])
def test_curation_rejects_unsafe_or_incomplete_records(tmp_path, mutate):
    row = json.loads(EXAMPLE.read_text())[0]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps([mutate(row)]))
    with pytest.raises(ValueError):
        load(path)


def test_curate_is_pending_idempotent_and_preserves_provenance(tmp_path, capsys):
    db = tmp_path / "curation.sqlite3"
    args = type("Args", (), {"file": str(EXAMPLE)})()
    store = Store(str(db))
    assert _curate(args, store) == 0
    assert json.loads(capsys.readouterr().out) == {"inserted": 2, "duplicates": 0, "errors": 0}
    rows = store.rows()
    assert {row["decision"] for row in rows} == {"relevant"}
    assert {row["review_status"] for row in rows} == {"unreviewed"}
    assert {row["incident_key"] for row in rows} == {"cimahi-mbg-2026-02-25"}
    assert {row["discovery_method"] for row in rows} == {"manual_curation"}
    assert all("suspected MBG poisoning" in row["class_evidence"] for row in rows)
    out = tmp_path / "public.json"
    export(store, str(out))
    assert json.loads(out.read_text())["articles"] == []
    assert _curate(args, store) == 0
    assert json.loads(capsys.readouterr().out) == {"inserted": 0, "duplicates": 2, "errors": 0}
    assert len(store.rows()) == 2
    store.close()


def test_approved_incident_top5_groups_representatives(tmp_path):
    store = Store(str(tmp_path / "approved.sqlite3"))
    for row in load(EXAMPLE):
        aid = store.ingest(row, row["source_id"])
        store.classify(aid, "relevant", row["evidence_references"])
        assert store.approve(aid)
    path = tmp_path / "top5.json"
    export(store, str(path), top5=True, now=datetime(2026, 3, 6, tzinfo=timezone.utc))
    result = json.loads(path.read_text())
    assert len(result["articles"]) == 1
    assert "2026-03-05" in result["articles"][0]["published"]
    assert len(store.rows()) == 2
    store.close()


def test_curate_cli_imports_example_without_network(tmp_path, capsys):
    db = tmp_path / "cli.sqlite3"
    main(["curate", "--file", str(EXAMPLE), "--db", str(db)])
    assert json.loads(capsys.readouterr().out) == {"inserted": 2, "duplicates": 0, "errors": 0}
    main(["stats", "--db", str(db)])
    assert json.loads(capsys.readouterr().out) == {"articles": 2, "approved": 0}
