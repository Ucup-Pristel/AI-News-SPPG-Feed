import subprocess
import sys
import json
import sqlite3

from pathlib import Path


def test_offline_run_is_idempotent_and_export_contract(tmp_path: Path) -> None:
    db = tmp_path / "state.sqlite3"
    output = tmp_path / "approved.json"
    fixture = Path(__file__).parent / "fixtures" / "synthetic_rss.xml"
    base = [sys.executable, "-m", "ai_news_sppg"]

    subprocess.run(base + ["run", "--offline-fixture", str(fixture), "--db", str(db)], check=True)
    first = subprocess.run(base + ["stats", "--db", str(db)], capture_output=True, text=True, check=True)
    first_count = json.loads(first.stdout)["articles"]
    subprocess.run(base + ["run", "--offline-fixture", str(fixture), "--db", str(db)], check=True)
    stats = subprocess.run(base + ["stats", "--db", str(db)], capture_output=True, text=True, check=True)
    count = json.loads(stats.stdout)["articles"]
    assert count == first_count
    with sqlite3.connect(db) as connection:
        assert count == connection.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        article_id = connection.execute("SELECT id FROM articles LIMIT 1").fetchone()[0]

    subprocess.run(base + ["approve", article_id, "--db", str(db)], check=True)
    subprocess.run(base + ["export", "--db", str(db), "--output", str(output)], check=True)
    exported = json.loads(output.read_text())
    assert set(exported) == {"schema_version", "generated_at", "articles"}
    assert exported["schema_version"] == "1.0"
    assert exported["articles"] == []

from ai_news_sppg import status_message


def test_status_message_default_and_custom() -> None:
    assert status_message() == "AI-News-SPPG is ready."
    assert status_message("test") == "test"


def test_module_help() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "ai_news_sppg", "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "usage:" in result.stdout
    assert "--message" in result.stdout


def test_module_message() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "ai_news_sppg", "--message", "hello"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "hello"
