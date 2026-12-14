"""Public incident selection, trust and release transitions. All URLs are synthetic."""

import hashlib
import json
from datetime import datetime, timezone

import pytest

from ai_news_sppg.exporter import rolling_rows
from ai_news_sppg.publish import current_release, publish, render, validate
from ai_news_sppg.stage import stage
from ai_news_sppg.storage import Store

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path / "state.sqlite3")
    yield db
    db.close()


def add(store, slug, published, key=None, **fields):
    aid = store.ingest(dict(title=slug, url="https://news.example/" + slug, published=published,
                            publisher="Unverified label", incident_key=key, **fields), "local")
    store.classify(aid, "relevant")
    store.approve(aid)
    return aid


def trusted(url):
    return "Trusted" if url.startswith("https://news.example/") else None


def test_event_day_wib_then_first_publication_never_latest_follow_up(store):
    add(store, "old", "2021-02-05T00:00:00Z", "older")
    add(store, "old-update", "2026-12-09T23:59:59Z", "older")
    add(store, "new", "2026-12-01T17:00:00Z", "dated", incident_date="2026-12-02")
    add(store, "new-update", "2026-12-09T00:00:00Z", "dated")
    add(store, "before-midnight", "2026-12-01T23:59:59+07:00", "before")
    add(store, "after-midnight", "2026-12-02T00:00:01+07:00", "after")
    add(store, "recent-coverage", "2026-12-08T00:00:00Z", "earlier", incident_date="2025-02-02")
    payload = render(store, NOW)
    validate(payload)
    cards = payload["articles"]
    assert [r["incident_id"] for r in cards] == ["after", "dated", "before", "earlier", "older"]
    assert cards[1]["incident_date"] == "2026-12-02"
    assert cards[1]["title"] == "new-update"
    assert cards[-1]["first_reported"] == "2021-02-05T00:00:00Z"
    assert cards[-1]["published"] == "2026-12-09T23:59:59Z"
    add(store, "sixth", "2026-12-06T00:00:00Z", "sixth")
    assert [r["incident_id"] for r in rolling_rows(store, NOW)] == ["sixth", "after", "dated", "before", "earlier"]


@pytest.mark.parametrize("withdrawal", [{"review_status": "retracted"}, {"withdrawn": "1"}])
def test_withdrawal_of_one_member_replaces_whole_card_and_retires_old_pages(store, tmp_path, withdrawal):
    for n in range(1, 7):
        add(store, f"report-{n}", f"2026-12-0{n}T00:00:00Z", str(n))
    other = add(store, "other", "2026-12-07T00:00:00Z", "6")
    add(store, "blocked", "2026-12-08T00:00:00Z", "blocked")
    add(store, "untrusted", "2026-12-08T00:00:00Z", "bad", source_url="https://other.example/x")
    site, pages = tmp_path / "site", tmp_path / "pages"

    def release():
        rid = publish(store, site, NOW, allowed=lambda r: r["title"] != "blocked", publishers=trusted)
        stage(site, pages, publishers=trusted)
        return rid, current_release(pages)[1]["articles"]

    first, cards = release()
    assert [r["incident_id"] for r in cards] == list("65432")
    store.set_fields(other, **withdrawal)
    second, cards = release()
    assert [r["incident_id"] for r in cards] == list("54321")
    assert first != second
    assert [p.name for p in (pages / "releases").iterdir()] == [second]
    assert (site / "releases" / first / "top5.json").exists()
    assert release()[0] == second


def test_lead_and_support_require_safe_direct_links_and_trusted_names(store):
    add(store, "latest", "2026-12-07T00:00:00Z", "group")
    add(store, "earlier", "2026-12-02T00:00:00Z", "group")
    add(store, "duplicate", "2026-12-01T00:00:00Z", "group", source_url="https://news.example/earlier?utm_source=x")
    add(store, "bad-support", "2026-12-03T00:00:00Z", "group", source_url="https://other.example/b")
    add(store, "bad-primary", "2026-12-08T00:00:00Z", "group", source_url="https://other.example/a")
    add(store, "unsafe", "2026-12-09T00:00:00Z", "group", source_url="http://127.0.0.1/")
    payload = render(store, NOW, publishers=trusted)
    validate(payload, publishers=trusted)
    card, = payload["articles"]
    assert (card["title"], card["publisher"]) == ("latest", "Trusted")
    assert card["supporting_sources"] == [
        {"url": "https://news.example/earlier", "publisher": "Trusted", "published": "2026-12-02T00:00:00Z"}
    ]
    card["supporting_sources"][0]["url"] = "https://other.example/c"
    with pytest.raises(ValueError, match="untrusted publisher"):
        validate(payload, publishers=trusted)


@pytest.mark.parametrize("bad", [
    {"status": "confirmed"}, {"location": False}, {"image_url": None},
    {"incident_date": "2026-12-02T00:00:00Z"}, {"incident_date": "2026-12-08"},
    {"first_reported": "2026-01-01T00:00:00Z"}, {"source_url": "https://user@news.example/x"},
])
def test_invalid_public_card_rejected_before_replacing_manifest(store, tmp_path, monkeypatch, bad):
    add(store, "ok", "2026-12-07T00:00:00Z")
    publish(store, tmp_path, NOW)
    manifest = (tmp_path / "manifest.json").read_bytes()
    payload = render(store, NOW)
    payload["articles"][0].update(bad)
    monkeypatch.setattr("ai_news_sppg.publish.render", lambda *args: payload)
    with pytest.raises(ValueError):
        publish(store, tmp_path, NOW)
    assert (tmp_path / "manifest.json").read_bytes() == manifest


def test_old_schema_not_staged_even_when_digest_is_valid(store, tmp_path):
    site = tmp_path / "site"
    data = json.dumps({"schema_version": "1.1", "generated_at": NOW.isoformat(), "articles": []}).encode()
    digest = hashlib.sha256(data).hexdigest()
    path = f"releases/{digest[:16]}/top5.json"
    (site / path).parent.mkdir(parents=True)
    (site / path).write_bytes(data)
    (site / "manifest.json").write_text(json.dumps({"sha256": digest, "release": path}))
    assert current_release(site) is None
    with pytest.raises(ValueError, match="invalid payload"):
        stage(site, tmp_path / "pages")
    rid = publish(store, site, NOW)
    stage(site, tmp_path / "pages")
    assert not (tmp_path / "pages" / path).exists()
    assert current_release(tmp_path / "pages") == (rid, render(store, NOW))
