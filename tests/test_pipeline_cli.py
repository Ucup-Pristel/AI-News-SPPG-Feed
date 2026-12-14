import json
import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ai_news_sppg.cli import main
from ai_news_sppg.publish import current_release, publish
from ai_news_sppg.stage import INDEX, stage
from ai_news_sppg.storage import Store

ROOT = Path(__file__).parents[1]
FIX = Path(__file__).parent / "fixtures"
AS_OF = datetime(2026, 12, 10, tzinfo=timezone.utc)


def seed(store, title="Siswa di Kota Cimahi keracunan MBG", url="https://news.example/a", when=AS_OF - timedelta(days=1)):
    aid = store.ingest({"title": title, "url": url, "publisher": "Contoh", "published": when.isoformat()}, "s")
    store.classify(aid, "relevant", ["mbg"])
    store.approve(aid)
    return aid


def test_publish_keeps_release_when_only_the_timestamp_changes(tmp_path):
    store = Store(str(tmp_path / "db.sqlite3"))
    seed(store)
    site = tmp_path / "site"
    first = publish(store, str(site), AS_OF)
    assert publish(store, str(site), AS_OF + timedelta(hours=3)) == first
    assert len(list((site / "releases").iterdir())) == 1
    seed(store, "Siswa di Kota Bandung keracunan MBG", "https://news.example/b")
    second = publish(store, str(site), AS_OF + timedelta(hours=6))
    assert second != first and current_release(str(site))[0] == second
    store.close()


def test_stage_only_serves_current_release_and_escapes_feed_text(tmp_path):
    store = Store(str(tmp_path / "db.sqlite3"))
    seed(store, '<img src=x onerror=alert(1)> Siswa di Kota Cimahi keracunan MBG')
    site = tmp_path / "site"
    old = publish(store, str(site), AS_OF)
    seed(store, "Siswa di Kota Bandung keracunan MBG", "https://news.example/b")
    new = publish(store, str(site), AS_OF + timedelta(hours=1))
    (site / "releases" / "broken").mkdir()
    (site / "releases" / "broken" / "top5.json").write_text("{}")
    out = tmp_path / "_site"
    stage(str(site), str(out))
    assert [p.name for p in (out / "releases").iterdir()] == [new]
    assert (site / "releases" / old / "top5.json").is_file()
    assert json.loads((out / "manifest.json").read_text())["release"] == f"releases/{new}/top5.json"
    assert b"innerHTML" not in INDEX and b"textContent" in INDEX
    store.close()


def test_stage_output_is_world_readable_whatever_the_umask(tmp_path):
    # GitHub Pages rejects an artifact that "others" cannot read (deployment_perms_error), and the staging
    # folder comes from TemporaryDirectory, which is 0700 whatever the umask.
    store = Store(str(tmp_path / "db.sqlite3"))
    seed(store)
    site = tmp_path / "site"
    release = publish(store, str(site), AS_OF)
    store.close()
    out = tmp_path / "_site"
    previous = os.umask(0o077)
    try:
        stage(str(site), str(out))
    finally:
        os.umask(previous)
    modes = {}
    for directory, _, files in os.walk(out):
        for path in [directory, *(os.path.join(directory, name) for name in files)]:
            modes[Path(path).relative_to(out).as_posix()] = oct(stat.S_IMODE(os.stat(path).st_mode))
    folders = (".", "releases", f"releases/{release}")
    files = ("index.html", ".nojekyll", "manifest.json", f"releases/{release}/top5.json")
    assert modes == {**dict.fromkeys(folders, "0o755"), **dict.fromkeys(files, "0o644")}


def test_cli_backfill_publish_stage_and_state(tmp_path, capsys):
    db, state, site, out = tmp_path / "w.sqlite3", tmp_path / "state" / "articles.jsonl", tmp_path / "site", tmp_path / "_site"
    status = tmp_path / "status.json"
    assert main(["backfill", "--db", str(db), "--offline-fixture", str(FIX / "publisher_rss.xml"),
                 "--source", "contoh-jabar", "--status-output", str(status), "--days", "3650"]) == 0
    report = json.loads(status.read_text())
    assert report["counts"]["relevant"] >= 1 and report["sources"][0]["ok"] is True
    assert main(["publish", "--db", str(db), "--output", str(site), "--blocklist", str(ROOT / "config/blocklist.json")]) == 0
    assert main(["stage", "--input", str(site), "--output", str(out)]) == 0
    assert main(["state-export", "--db", str(db), "--output", str(state)]) == 0
    assert main(["state-import", "--db", str(tmp_path / "copy.sqlite3"), "--input", str(state)]) == 0
    capsys.readouterr()
    assert main(["stats", "--db", str(tmp_path / "copy.sqlite3")]) == 0
    assert json.loads(capsys.readouterr().out)["approved"] >= 1


def test_cli_audit_output_lists_screened_items(tmp_path):
    audit = tmp_path / "out" / "audit.json"
    assert main(["backfill", "--db", str(tmp_path / "w.sqlite3"), "--offline-fixture", str(FIX / "publisher_rss.xml"),
                 "--source", "contoh-jabar", "--audit-output", str(audit), "--days", "3650"]) == 0
    report = json.loads(audit.read_text(encoding="utf-8"))
    assert report["schema_version"] == "1.0" and datetime.fromisoformat(report["checked_at"]).tzinfo
    assert [(i["decision"], i["source_id"]) for i in report["items"]] == [("relevant", "contoh-jabar")] * 2
    assert "Persib Menang 2-0 di Kandang" not in {i["title"] for i in report["items"]}


def test_cli_monitor_requires_live_flag(tmp_path):
    with pytest.raises(SystemExit, match="--live"):
        main(["monitor", "--db", str(tmp_path / "x.sqlite3")])


def test_doctor_accepts_the_production_config(capsys):
    assert main(["doctor", "--sources", str(ROOT / "config/sources.json"), "--blocklist", str(ROOT / "config/blocklist.json")]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert set(report["sources"]["enabled"]) == {"bing-news", "antara-jabar", "detik-jabar", "tribun-jabar", "google-news"}


def test_doctor_flags_a_broken_blocklist(tmp_path, capsys):
    bad = tmp_path / "blocklist.json"
    bad.write_text('{"entries": [{"reason": "missing url"}]}')
    assert main(["doctor", "--blocklist", str(bad)]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
