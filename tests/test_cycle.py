"""Exercise hourly runs through the JSONL archive and the staged release, entirely offline."""

import json
from datetime import datetime, timedelta, timezone
from html import escape
from io import BytesIO
from unittest.mock import Mock

import pytest

from ai_news_sppg.cycle import cycle
from ai_news_sppg.gemini import Gemini
from ai_news_sppg.models import SourceConfig
from ai_news_sppg.monitor import Blocklist
from ai_news_sppg.publish import read_release

NOW = datetime(2025, 1, 2, tzinfo=timezone.utc)
URL = "https://news.example/berita/1"
TITLE = "Puluhan Siswa di Kota Cimahi Diduga Keracunan MBG"
SOURCES = [SourceConfig(name, "Kabar", f"https://{name}.example/rss", enabled=True)
           for name in ("primary", "secondary")]


def publisher(url):
    return "Kabar Contoh" if url.startswith("https://news.example/berita/") else None


def item(title=TITLE, summary="", url=URL):
    return (f"<item><link>{escape(url)}</link><title>{escape(title)}</title>"
            f"<description>{escape(summary)}</description>"
            "<pubDate>2025-01-01T00:00:00Z</pubDate></item>")


@pytest.fixture
def hourly(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "offline-dummy")
    monkeypatch.setattr("ai_news_sppg.gemini.INTERVAL", 0)
    state, output = tmp_path / "state", tmp_path / "public"

    def poll(first, second="", *, hour=0, verdict="relevant", audit=None):
        feeds = {SOURCES[0].url: first, SOURCES[1].url: second}

        def fetch(request, timeout):
            items = feeds[request.full_url]
            if items is None:
                raise TimeoutError("private diagnostics")
            return BytesIO(f"<rss><channel>{items}</channel></rss>".encode())

        def reply(article):
            assert "private" not in repr(article)
            if verdict is None:
                raise TimeoutError("private diagnostics")
            evidence = [s for s in (article.title, article.summary) if s]
            text = json.dumps({"decision": verdict, "evidence": evidence})
            return {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]}

        ai = Gemini()
        ai._request = Mock(side_effect=reply)
        status = cycle(state, output, sources=SOURCES, publishers=publisher, blocklist=Blocklist(),
                       ai=ai, fetch=fetch, sleep=lambda _: None, now=NOW + timedelta(hours=hour), audit=audit)
        assert status == json.loads((output / "status.json").read_text())
        assert status["gemini"]["requests"] == ai._request.call_count
        manifest, feed = read_release(output, publisher)
        assert manifest["sha256"] == status["release_sha256"]
        assert len(feed["articles"]) == status["counts"]["displayed"]
        assert not (output / "articles.jsonl").exists()
        return status, feed["articles"]

    return poll


def test_duplicate_sightings_and_reloads_only_charge_for_changed_evidence(hourly):
    first, cards = hourly(item(), item(url=URL + "?utm_source=mirror"))
    assert first["counts"]["found"] == 2 and first["counts"]["new"] == 1
    assert first["gemini"]["requests"] == 1
    assert len(cards) == 1 and cards[0]["status"] == "suspected"
    cached, same = hourly(item(), item(), hour=1)
    assert cached["gemini"]["requests"] == 0 and cached["counts"]["ai_cached"] == 1
    assert same == cards
    edited, changed = hourly(item(summary="Sampel makanan diperiksa."), hour=2)
    assert edited["counts"]["updated"] == edited["gemini"]["requests"] == 1
    assert len(changed) == 1 and changed[0]["status"] == "under_investigation"
    assert changed[0]["incident_id"] == cards[0]["incident_id"]


def test_uncertain_verdict_is_cached_even_when_strict_fallback_would_publish(hourly):
    status, cards = hourly(item(), verdict="uncertain")
    assert status["gemini"]["successes"] == 1 and status["counts"]["fallback"] == 0
    assert not cards
    again, cards = hourly(item(), hour=1)
    assert again["gemini"]["requests"] == 0 and not cards


@pytest.mark.parametrize("report, displayed", [
    (item(), 1),
    (item("Puluhan Siswa Diduga Keracunan MBG", "Sampel makanan dari sekolah di Kota Cimahi diperiksa."), 0),
])
def test_timeout_allows_only_strict_fallback_then_retries_archived_report(hourly, report, displayed):
    failed, cards = hourly(report, verdict=None)
    assert failed["gemini"]["errors"] == failed["counts"]["fallback"] == 1
    assert len(cards) == displayed
    recovered, cards = hourly("", hour=1)
    assert recovered["gemini"]["successes"] == 1
    assert [card["url"] for card in cards] == [URL]


def test_partial_then_offline_keep_last_good_release_and_last_response_time(hourly, tmp_path):
    first, cards = hourly(item())
    assert first["health"] == "healthy" and first["last_success_at"] == NOW.isoformat()
    partial, _ = hourly("", None, hour=1)
    offline, latest = hourly(None, None, hour=2)
    assert partial["health"] == "partial" and offline["health"] == "offline"
    assert offline["last_success_at"] == partial["last_success_at"] == (NOW + timedelta(hours=1)).isoformat()
    assert offline["checked_at"] == (NOW + timedelta(hours=2)).isoformat()
    assert partial["release_sha256"] == offline["release_sha256"] == first["release_sha256"]
    assert latest == cards and len(cards) == 1
    assert "private diagnostics" not in (tmp_path / "public/status.json").read_text()


def test_cold_start_offline_does_not_stage_empty_feed(hourly, tmp_path):
    with pytest.raises(RuntimeError):
        hourly(None, None)
    assert not (tmp_path / "public").exists()


def test_legacy_approvals_are_filtered_and_sanitized_before_reuse(hourly, tmp_path):
    archive = tmp_path / "state/articles.jsonl"
    archive.parent.mkdir()
    old = dict(published="2025-01-01T00:00:00Z", review_status="approved",
               summary="Korban mengalami mual. Kontak private@example.org",
               image_url="https://private.example/photo", publisher="private",
               evidence_references=["private"], supporting_sources=["private"])
    records = []
    for number, (url, title) in enumerate([
        (URL, TITLE), ("https://private.example/berita/2", TITLE), (URL + "3", TITLE + " private@example.org"),
    ]):
        article = dict(old, id=str(number), url=url, canonical_url=url, title=title)
        records.append(json.dumps({"v": 1, "article": article}))
    archive.write_text("\n".join(records) + "\n")
    status, cards = hourly("")
    assert status["gemini"]["requests"] == 1
    assert [(c["url"], c["publisher"]) for c in cards] == [(URL, "Kabar Contoh")]
    [retained] = archive.read_text().splitlines()
    assert "private" not in retained and "mual" in json.loads(retained)["article"]["summary"]
    for artifact in (tmp_path / "public").rglob("*.json"):
        assert "private" not in artifact.read_text()


def test_same_url_correction_survives_stale_sighting_after_reload(hourly, tmp_path):
    _, published = hourly(item())
    assert len(published) == 1
    correction = item("Dinkes: Siswa di Kota Cimahi Keracunan Bukan Akibat MBG")
    status, withdrawn = hourly(correction, item(), hour=1)
    assert status["counts"]["retracted"] == 1 and not withdrawn
    stale, cards = hourly(item(), hour=2)
    assert not cards and stale["gemini"]["requests"] == 0
    assert json.loads((tmp_path / "state/articles.jsonl").read_text())["article"]["withdrawn"] == "1"
    assert len(list((tmp_path / "public/releases").glob("*/top5.json"))) == 1


REPORT = "14 Siswa di Kota Cimahi Diduga Keracunan MBG"
PRIVATE_CORRECTION = "Dinkes: 14 Siswa Kelas 5 di Kota Cimahi Keracunan Bukan Akibat MBG"


@pytest.mark.parametrize("newer_first", [False, True])
def test_private_correction_beats_an_old_version_in_the_same_rss_document(hourly, newer_first):
    assert len(hourly(item(REPORT))[1]) == 1
    revisions = [item(REPORT), item(PRIVATE_CORRECTION)]
    if newer_first:
        revisions.reverse()
    status, cards = hourly("".join(revisions), hour=1)
    assert not cards and status["counts"]["retracted"] == 1
    assert not hourly(item(REPORT), hour=2)[1]


@pytest.mark.parametrize("correction", [
    item(PRIVATE_CORRECTION),
    item(REPORT, "Kontak private@example.org. Dinkes: MBG bukanlah penyebab."),
])
def test_private_correction_only_withdraws_known_group_and_survives_reload(hourly, tmp_path, correction):
    reports = item(REPORT) + item("14 Siswa di Kota Cimahi Keracunan MBG", url=URL + "2")
    _, cards = hourly(reports)
    assert len(cards) == 1 and len(cards[0]["supporting_sources"]) == 1
    archive = tmp_path / "state/articles.jsonl"
    original = [json.loads(line)["article"] for line in archive.read_text().splitlines()]
    audit = []
    status, cards = hourly(reports, correction, hour=1, audit=audit)
    assert not cards and status["counts"]["retracted"] == 2
    assert status["gemini"]["requests"] == 0 and status["counts"]["skipped_policy"] == 1
    assert len(audit) == 2 and "Kelas" not in repr(audit) and "private" not in repr(audit)
    stale, cards = hourly(reports, hour=2)
    assert not cards and not stale["counts"]["retracted"] and not stale["gemini"]["requests"]
    assert [json.loads(line)["article"] for line in archive.read_text().splitlines()] == [
        dict(row, withdrawn="1", review_status="retracted") for row in original]


def test_private_corrections_from_other_urls_cannot_retract_a_similar_group(hourly):
    _, original = hourly(item(REPORT))
    status, cards = hourly(item(PRIVATE_CORRECTION, url=URL + "9"),
                           item(PRIVATE_CORRECTION, url="https://other.example/berita/1"), hour=1)
    assert len(original) == 1 and cards == original
    assert status["counts"]["skipped_policy"] == 2 and not status["counts"]["retracted"]


def test_masking_a_private_caveat_cannot_create_a_publishable_report(hourly, tmp_path):
    audit = []
    status, cards = hourly(item(REPORT, "Kelas 5. Belum terbukti."), audit=audit)
    assert not cards and not audit and not status["gemini"]["requests"]
    assert not (tmp_path / "state/articles.jsonl").read_text()


@pytest.mark.parametrize("broken", [None, "", "  \n", '{"v":1,"article":'])
def test_bad_archive_cannot_replace_last_good_release(hourly, tmp_path, broken):
    first, cards = hourly(item())
    archive = tmp_path / "state/articles.jsonl"
    if broken is None:
        archive.unlink()
    else:
        archive.write_text(broken)
    with pytest.raises(ValueError):
        hourly(item(url=URL + "-baru"), hour=1)
    for path in (tmp_path / "public", tmp_path / "state/site"):
        manifest, feed = read_release(path, publisher)
        assert manifest["sha256"] == first["release_sha256"] and feed["articles"] == cards
    assert (archive.read_text() if archive.exists() else None) == broken
