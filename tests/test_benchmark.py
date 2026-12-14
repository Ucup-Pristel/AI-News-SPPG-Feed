"""Regression gate for the test-only RSS assessment set."""

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "tests/fixtures/relevance_cases.json").read_text(encoding="utf-8"))


def test_assessment_contains_distinct_labeled_metadata_only():
    feed, synthetic = CASES["feed"], CASES["synthetic"]
    rows = feed + synthetic
    assert len(feed) >= 20 and len(rows) >= 100
    assert len({r["id"] for r in rows}) == len(rows)
    assert len({r["title"].casefold().strip() for r in rows}) == len(rows)
    assert all(r["id"].startswith("synthetic-") for r in synthetic)
    assert all(not r["id"].startswith("synthetic-") for r in feed)
    assert {r["label"] for r in synthetic} == set(CASES["labels"]) == {
        "incident", "outside", "ambiguous", "tag", "denial", "prevention", "other",
    }
    for row in rows:
        assert row.keys() <= {"id", "label", "title", "snippet", "path"}
        assert "://" not in str(row) and "@" not in str(row)
        assert ("path" in row) == (row["label"] == "tag")
        if "path" in row:
            assert row["path"].startswith("/") and not row["path"].startswith("//")
    positive = " ".join(f"{r['title']} {r.get('snippet', '')}" for r in synthetic if r["label"] == "incident")
    for place in ("Kota Bandung", "Kabupaten Bandung", "KBB", "Cimahi",
                  "Jatinangor", "Cimanggung", "Sukasari", "Tanjungsari", "Pamulihan"):
        assert place in positive


def test_relevance_benchmark():
    run = subprocess.run(
        [sys.executable, "scripts/benchmark.py"], cwd=ROOT, text=True, capture_output=True,
    )
    assert run.stdout, run.stderr
    report = json.loads(run.stdout)
    assert run.returncode == 0 and report["passed"] is True, run.stdout
    for result in (report, report["fallback"]):
        check_thresholds(result)


def check_thresholds(report):
    for name, rows in (("feed", CASES["feed"]), ("synthetic", CASES["synthetic"]),
                       ("overall", CASES["feed"] + CASES["synthetic"])):
        scores = report[name]
        assert scores["n"] == len(rows)
        assert scores["tp"] + scores["fn"] == sum(r["label"] == "incident" for r in rows)
        assert scores["tn"] + scores["fp"] == sum(r["label"] != "incident" for r in rows)
    overall = report["overall"]
    assert overall["fp"] + overall["fn"] == len(report["errors"])
    assert report["critical_leaks"] == [], report["errors"]
    assert all(e["label"] not in {"ambiguous", "outside", "tag", "denial"} for e in report["errors"])
    assert overall["precision"] == overall["tp"] / (overall["tp"] + overall["fp"]) >= 0.95, report["errors"]
    assert overall["recall"] == overall["tp"] / (overall["tp"] + overall["fn"]) >= 0.85, report["errors"]
    assert report["passed"] is True
