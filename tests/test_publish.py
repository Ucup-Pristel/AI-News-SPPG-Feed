import hashlib
import json
import os
from datetime import datetime, timezone

import pytest

from ai_news_sppg.publish import publish, render, validate
from ai_news_sppg.storage import Store


AS_OF = datetime(2026, 3, 10, tzinfo=timezone.utc)


def row(store, title, url, published, *, decision="relevant", approved=True, **extra):
    data = {
        "title": title,
        "url": url,
        "source_url": url,
        "publisher": "News Example",
        "published": published,
        "incident_status": "reported_unverified",
        **extra,
    }
    aid = store.ingest(data, "news-example")
    store.classify(aid, decision, ("report",))
    if approved:
        store.approve(aid)
    return aid


@pytest.fixture
def store(tmp_path):
    value = Store(str(tmp_path / "news.sqlite3"))
    yield value
    value.close()


def seed(store, count=1):
    return [row(store, f"Incident {i}", f"https://news.example/{i}", "2026-03-09T00:00:00+00:00") for i in range(count)]


def test_dry_run_is_deterministic_and_writes_nothing(store, tmp_path):
    seed(store)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    first = publish(store, str(tmp_path / "site"), AS_OF, dry_run=True)
    second = publish(store, str(tmp_path / "site"), AS_OF, dry_run=True)
    assert first == second
    assert len(first) == 16
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before


def test_release_manifest_layout_hash_and_mode(store, tmp_path):
    seed(store)
    output = tmp_path / "site"
    release_id = publish(store, str(output), AS_OF)
    release = output / "releases" / release_id
    release_json = release / "top5.json"
    manifest = output / "manifest.json"
    assert release_json.is_file()
    assert manifest.is_file()
    assert json.loads(manifest.read_text())["release"] == f"releases/{release_id}/top5.json"
    assert json.loads(release_json.read_text())["schema_version"] == "1.2"
    assert hashlib.sha256(release_json.read_bytes()).hexdigest()[:16] == release_id
    assert os.stat(release_json).st_mode & 0o777 == 0o644
    assert os.stat(manifest).st_mode & 0o777 == 0o644


def test_identical_republish_has_same_id_and_no_temp_files(store, tmp_path):
    seed(store)
    output = tmp_path / "site"
    release_id = publish(store, str(output), AS_OF)
    first = sorted(p.name for p in output.rglob("*.tmp"))
    assert publish(store, str(output), AS_OF) == release_id
    assert sorted(p.name for p in output.rglob("*.tmp")) == first == []


@pytest.mark.parametrize("url", ["http://127.0.0.1/a", "http://10.0.0.1/a", "file:///tmp/a", "https://user:pass@news.example/a"])
def test_unsafe_urls_fail_before_writes(store, tmp_path, url):
    seed(store)
    payload = render(store, AS_OF)
    payload["articles"][0]["url"] = url
    with pytest.raises(ValueError):
        validate(payload)
    assert list(tmp_path.iterdir()) == [tmp_path / "news.sqlite3"]


def test_validate_rejects_bad_order_duplicates_and_shapes(store):
    seed(store, 2)
    row(store, "Earlier", "https://news.example/earlier", "2026-03-08T00:00:00+00:00")
    payload = render(store, AS_OF)
    with pytest.raises(ValueError):
        validate({**payload, "articles": list(reversed(payload["articles"]))})
    with pytest.raises(ValueError):
        validate({**payload, "articles": payload["articles"] * 2})
    bad = dict(payload["articles"][0])
    for key, value in (("title", 3), ("url", "bad"), ("supporting_sources", [1])):
        with pytest.raises(ValueError):
            validate({**payload, "articles": [{**bad, key: value}]})


def test_only_eligible_approved_relevant_cards_rendered_max_five(store):
    seed(store, 7)
    row(store, "Rejected", "https://news.example/rejected", "2026-03-09T00:00:00+00:00", approved=False)
    row(store, "Irrelevant", "https://news.example/irrelevant", "2026-03-09T00:00:00+00:00", decision="irrelevant")
    row(store, "Old", "https://news.example/old", "2020-03-09T00:00:00+00:00")
    cards = render(store, AS_OF, days=365)["articles"]
    assert len(cards) == 5
    assert all(card["url"].startswith("https://news.example/") for card in cards)
    assert "Rejected" not in {card["title"] for card in cards}


def test_supports_use_incident_window_and_are_sorted_deduped(store):
    incident = "same-incident"
    row(store, "Primary", "https://news.example/primary", "2026-03-09T00:00:00+00:00", incident_key=incident)
    row(store, "Newest", "https://news.example/newest", "2026-03-10T00:00:00+00:00", incident_key=incident)
    row(store, "Cutoff", "https://news.example/cutoff", "2025-03-10T00:00:00+00:00", incident_key=incident)
    row(store, "Old", "https://news.example/old", "2025-03-09T23:59:59+00:00", incident_key=incident)
    row(store, "Future", "https://news.example/future", "2026-03-11T00:00:00+00:00", incident_key=incident)
    row(store, "Malformed", "https://news.example/malformed", "not-a-date", incident_key=incident)
    row(store, "Pending", "https://news.example/pending", "2026-03-08T00:00:00+00:00", incident_key=incident, approved=False)
    row(store, "Irrelevant support", "https://news.example/irrelevant-support", "2026-03-07T00:00:00+00:00", incident_key=incident, decision="irrelevant")
    row(store, "Other incident", "https://news.example/other", "2026-03-06T00:00:00+00:00", incident_key="other")
    # A second sighting of a known URL is the same article: it keeps its first-seen date and title.
    row(store, "Duplicate URL", "https://news.example/newest", "2026-03-08T00:00:00+00:00", incident_key=incident)
    # The other incident is newer by first report, even after a follow-up.
    card = render(store, AS_OF, days=365)["articles"][1]
    assert card["url"] == "https://news.example/newest"
    assert [source["url"] for source in card["supporting_sources"]] == [
        "https://news.example/primary", "https://news.example/cutoff"
    ]


def test_tampered_release_is_immutable_and_preserves_manifest(store, tmp_path):
    seed(store)
    output = tmp_path / "site"
    release_id = publish(store, str(output), AS_OF)
    artifact = output / "releases" / release_id / "top5.json"
    manifest = output / "manifest.json"
    old_manifest = manifest.read_bytes()
    artifact.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="immutable release collision"):
        publish(store, str(output), AS_OF)
    assert artifact.read_bytes() == b"tampered"
    assert manifest.read_bytes() == old_manifest
    assert list(output.rglob("*.tmp")) == []


def test_atomic_manifest_failure_keeps_previous_files(store, tmp_path, monkeypatch):
    seed(store)
    output = tmp_path / "site"
    release_id = publish(store, str(output), AS_OF)
    old_manifest = (output / "manifest.json").read_bytes()
    old_releases = sorted(p.relative_to(output) for p in (output / "releases").rglob("*"))
    old_tmp = sorted(p.relative_to(output) for p in output.rglob("*.tmp"))
    import ai_news_sppg.publish as module
    original = module._atomic
    calls = 0

    def fail_once(path, data):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("manifest failure")
        return original(path, data)

    monkeypatch.setattr(module, "_atomic", fail_once)
    with pytest.raises(OSError):
        publish(store, str(output), AS_OF)
    assert (output / "manifest.json").read_bytes() == old_manifest
    assert (output / "releases" / release_id).is_dir()
    assert sorted(p.relative_to(output) for p in (output / "releases").rglob("*")) == old_releases
    assert sorted(p.relative_to(output) for p in output.rglob("*.tmp")) == old_tmp
