import json
from collections import Counter
from datetime import datetime, timezone
from html import escape
from pathlib import Path

import pytest

from ai_news_sppg.collector import canonical_url, parse_feed, unwrap_link
from ai_news_sppg.models import SourceConfig
from ai_news_sppg.monitor import Blocklist, refresh, run
from ai_news_sppg.publish import publish, render
from ai_news_sppg.state import export_state, import_state
from ai_news_sppg.storage import Store

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)
BING = SourceConfig("bing-news", "Bing News", "https://bing.example/news/search?q={query}&format=rss", "search_rss",
                    True, queries=("keracunan MBG Bandung", "keracunan MBG Cimahi"))
PUBLISHER = SourceConfig("contoh-jabar", "Contoh Jabar", "https://jabar.example/rss", "rss", True)


class Response:
    def __init__(self, payload): self.payload = payload
    def read(self, size=-1): return self.payload


def fetcher(routes, calls=None):
    def fetch(request, timeout=10):
        if calls is not None:
            calls.append(request.full_url)
        for prefix, payload in routes.items():
            if request.full_url.startswith(prefix):
                if isinstance(payload, Exception):
                    raise payload
                return Response(payload)
        raise OSError(f"unexpected URL {request.full_url}")
    return fetch


ROUTES = {"https://bing.example/": (FIX / "bing_news.xml").read_bytes(),
          "https://jabar.example/rss": (FIX / "publisher_rss.xml").read_bytes()}


@pytest.fixture
def store(tmp_path):
    value = Store(str(tmp_path / "work.sqlite3"))
    yield value
    value.close()


def monitor(store, routes=ROUTES, blocklist=None, sources=(BING, PUBLISHER)):
    return run(store, list(sources), fetch=fetcher(routes), sleep=lambda s: None, now=NOW, blocklist=blocklist)


def test_bing_items_point_to_publisher_and_name_the_real_publisher():
    items = parse_feed((FIX / "bing_news.xml").read_bytes(), "bing-news", "Bing News")
    first = items[0]
    assert first.url == "https://news.example/jabar/cipongkor-1"  # tracking redirect and utm_* removed
    assert first.publisher == "Kabar Contoh"
    assert first.image_url is None  # Bing thumbnails are not publisher media
    assert unwrap_link("https://www.bing.com/news/apiclick.aspx?url=javascript%3aalert(1)") .startswith("https://www.bing.com")


def test_page_and_single_views_are_the_same_article():
    assert canonical_url("https://news.example/berita/1?page=2") == "https://news.example/berita/1"
    assert canonical_url("https://news.example/berita/1?single=1") == "https://news.example/berita/1"
    assert canonical_url("https://blog.example/?p=123") == "https://blog.example/?p=123"  # WordPress article id
    bing = ("http://www.bing.com/news/apiclick.aspx?ref=FexRss&aid=&tid=B1"
            "&url=https%3a%2f%2fnews.example%2fberita%2f1%3fpage%3d2&c=1&mkt=id-id")
    assert canonical_url(unwrap_link(bing)) == "https://news.example/berita/1"
    feed = ("<rss><channel>"
            f"<item><title>Halaman 2</title><link>{escape(bing)}</link></item>"
            "<item><title>Halaman 1</title><link>https://news.example/berita/1</link></item>"
            "</channel></rss>").encode()
    assert [a.url for a in parse_feed(feed, "bing-news")] == ["https://news.example/berita/1"]


def test_publisher_rss_uses_configured_name_and_unescapes_text():
    items = parse_feed((FIX / "publisher_rss.xml").read_bytes(), "contoh-jabar", "Contoh Jabar")
    assert items[0].publisher == "Contoh Jabar"
    assert "mual & muntah" in items[0].summary
    assert items[0].image_url == "https://img.example/jatinangor.jpg"


def test_monitor_publishes_only_strict_matches_and_groups_incidents(store):
    stats = monitor(store)
    rows = {r["title"]: r for r in store.rows()}
    assert stats["skipped_old"] == 2  # the fixture answers both Bing queries; the 2025 item is seen twice
    assert stats["irrelevant"] >= 2  # Cirebon and the football story are not stored
    assert not any("Cirebon" in t or "Persib" in t for t in rows)
    assert rows["Cegah Keracunan MBG, Pemkot Bandung Perketat Pengawasan Dapur SPPG"]["review_status"] == "unreviewed"
    approved = {r["title"]: r for r in store.rows(approved_only=True)}
    assert set(approved) == {
        "Puluhan Siswa SD di Cipongkor Diduga Keracunan Usai Santap MBG",
        "Korban Keracunan MBG di Cipongkor Bertambah, Sampel Makanan Diperiksa",
        "Sejumlah Siswa dan Guru di Kota Cimahi Diduga Alami Keracunan MBG",
        "Belasan Siswa di Jatinangor Keracunan Usai Santap MBG, Sampel Diperiksa Labkesda",
    }
    assert all(r["review_status"] == "auto_approved" for r in approved.values())
    cipongkor = {r["incident_key"] for t, r in approved.items() if "Cipongkor" in t}
    assert len(cipongkor) == 1 and cipongkor != {None}
    assert len({r["incident_key"] for r in approved.values()}) == 3
    # The same article seen through Bing and the publisher feed is one row with Bing's real publisher name.
    assert sum(1 for r in store.rows() if r["canonical_url"] == "https://news.example/jabar/cipongkor-1") == 1

    payload = render(store, NOW)
    # Newest incident first: the Cipongkor follow-up (05:30 UTC) is newer than Jatinangor (10:00 WIB = 03:00 UTC).
    assert [c["location"] for c in payload["articles"]] == [
        "Cipongkor, Kab. Bandung Barat", "Jatinangor, Kab. Sumedang", "Kota Cimahi"]
    cipongkor_card = payload["articles"][0]
    assert cipongkor_card["status"] == "under_investigation"
    assert [s["url"] for s in cipongkor_card["supporting_sources"]] == ["https://news.example/jabar/cipongkor-1"]
    assert payload["articles"][1]["image_url"] == "https://img.example/jatinangor.jpg"


# One incident (Desa Cipeundeuy, Kec. Padalarang) reported over four days, as in the first live crawl. The 13 Sep
# lede names "Ngamprah" only as its dateline; it used to split the incident into two cards.
PADALARANG = [
    ("2026-09-12T02:37:00+00:00", "Diduga Keracunan MBG, 14 Siswa SD di Bandung Barat Dilarikan ke RS",
     "Kadinkes Bandung Barat mengecek siswa SD yang dirawat di rumah sakit karena diduga keracunan.",
     "https://satu.example/jabar/14-siswa"),
    ("2026-09-13T07:42:00+00:00", "Dugaan Keracunan MBG di Bandung Barat, 6 Pasien Masih Dirawat di RS",
     "Sejumlah warga Cipeundeuy, Kabupaten Bandung Barat, dirawat di puskesmas setelah diduga keracunan menu MBG. "
     "(Beritasatu.com/Aep) Ngamprah, Beritasatu.com - Enam pasien dugaan keracunan MBG di Bandung Barat masih dirawat "
     "di rumah sakit.", "https://satu.example/jabar/6-pasien"),
    ("2026-09-14T11:25:00+00:00", "30 Siswa Sakit Usai Santap MBG, SPPG Padalarang: Penyajian Sudah Sesuai SOP",
     "BANDUNG BARAT, KABAR.example - Dapur SPPG Padalarang Cipeundeuy, Kabupaten Bandung Barat, mengeklaim "
     "penyajian sesuai SOP.", "https://kabar.example/30-siswa"),
    ("2026-09-15T07:41:00+00:00", "33 Orang Diduga Keracunan MBG di Padalarang, Sampel Makanan Diperiksa",
     "BANDUNG BARAT, KABAR.example - Sampel makanan dari dapur MBG di Desa Cipeundeuy, Kecamatan Padalarang, "
     "Kabupaten Bandung Barat, dibawa ke laboratorium.", "https://kabar.example/33-orang"),
]


def test_reports_of_one_incident_become_one_card(store):
    for published, title, summary, url in PADALARANG:
        store.ingest({"title": title, "url": url, "summary": summary, "published": published,
                      "publisher": "Kabar Contoh"}, "bing-news")
    refresh(store)
    rows = store.rows(approved_only=True)
    assert len(rows) == 4 and {r["decision"] for r in rows} == {"relevant"}
    assert len({r["incident_key"] for r in rows}) == 1
    assert next(r for r in rows if r["url"].endswith("6-pasien"))["location_label"] == "Kab. Bandung Barat"
    cards = render(store, datetime(2026, 9, 16, tzinfo=timezone.utc))["articles"]
    assert len(cards) == 1
    assert cards[0]["title"] == "33 Orang Diduga Keracunan MBG di Padalarang, Sampel Makanan Diperiksa"
    assert cards[0]["location"] == "Padalarang, Kab. Bandung Barat"
    assert [s["url"] for s in cards[0]["supporting_sources"]] == [
        "https://kabar.example/30-siswa", "https://satu.example/jabar/6-pasien", "https://satu.example/jabar/14-siswa"]


def test_audit_lists_every_screened_item_about_mbg_or_health(store):
    audit = []
    stats = run(store, [BING, PUBLISHER], fetch=fetcher(ROUTES), sleep=lambda s: None, now=NOW, audit=audit)
    assert all(set(item) == {"title", "url", "publisher", "published", "source_id", "decision", "reasons", "location"}
               for item in audit)
    # One entry per sighting (each Bing query finds the same stories), so the counts match status.json,
    # except that items naming neither MBG/SPPG nor a health problem are left out.
    decisions = Counter(item["decision"] for item in audit)
    assert decisions["relevant"] == stats["relevant"] == 8 and decisions["uncertain"] == stats["uncertain"] == 2
    assert decisions["irrelevant"] == 2 and stats["irrelevant"] == 3
    titles = {item["title"] for item in audit}
    assert "Persib Menang 2-0 di Kandang" not in titles
    assert "Siswa di Bandung Barat Keracunan MBG pada Tahun Lalu" not in titles  # too old, never screened
    assert next(item for item in audit if item["url"] == "https://news.example/pencegahan") == {
        "title": "Cegah Keracunan MBG, Pemkot Bandung Perketat Pengawasan Dapur SPPG",
        "url": "https://news.example/pencegahan", "publisher": "Kabar Contoh",
        "published": "2026-12-09T07:00:00+00:00", "source_id": "bing-news", "decision": "uncertain",
        "reasons": ["pencegahan/kebijakan/riset, bukan laporan kejadian"], "location": "Kota Bandung"}
    cirebon = next(item for item in audit if "Cirebon" in item["title"])
    assert cirebon["reasons"] == ["lokasi di luar Bandung Raya: Cirebon"] and cirebon["location"] is None
    jatinangor = next(item for item in audit if item["source_id"] == "contoh-jabar" and "Jatinangor" in item["title"])
    assert jatinangor["decision"] == "relevant" and jatinangor["location"] == "Jatinangor, Kab. Sumedang"
    assert jatinangor["publisher"] == "Contoh Jabar"


def test_rerun_is_idempotent_for_state(store, tmp_path):
    monitor(store)
    export_state(store, tmp_path / "a.jsonl")
    monitor(store)
    export_state(store, tmp_path / "b.jsonl")
    assert (tmp_path / "a.jsonl").read_text() == (tmp_path / "b.jsonl").read_text()


def test_blocklist_keeps_an_article_off_the_feed(store, tmp_path):
    blocked = "https://warta.example/cimahi-1"
    monitor(store, blocklist=Blocklist(urls=[blocked]))
    row = next(r for r in store.rows() if r["url"] == blocked)
    assert row["review_status"] == "blocked"
    assert blocked not in {c["url"] for c in render(store, NOW)["articles"]}
    # Removing the entry restores automatic publication on the next run.
    monitor(store, blocklist=Blocklist())
    assert next(r for r in store.rows() if r["url"] == blocked)["review_status"] == "auto_approved"


def test_publish_time_blocklist_also_covers_manual_approvals(store, tmp_path):
    monitor(store)
    target = next(r for r in store.rows(approved_only=True) if "Cimahi" in r["title"])
    store.approve(target["id"])
    blocklist = Blocklist(ids=[target["id"]])
    publish(store, str(tmp_path / "site"), NOW, allowed=lambda r: not blocklist.blocks(r))
    manifest = json.loads((tmp_path / "site" / "manifest.json").read_text())
    cards = json.loads((tmp_path / "site" / manifest["release"]).read_text())["articles"]
    assert target["url"] not in {c["url"] for c in cards}


def test_failed_source_is_reported_and_others_still_run(store):
    routes = {"https://bing.example/": OSError("timeout"), "https://jabar.example/rss": ROUTES["https://jabar.example/rss"]}
    stats = run(store, [BING, PUBLISHER], fetch=fetcher(routes), sleep=lambda s: None, now=NOW)
    status = {s["id"]: s for s in stats["sources"]}
    assert status["bing-news"]["ok"] is False and status["bing-news"]["failed_requests"] == 2
    assert status["contoh-jabar"]["ok"] is True
    assert any("Jatinangor" in r["title"] for r in store.rows(approved_only=True))
    assert store.db.execute("SELECT COUNT(*) FROM collection_errors").fetchone()[0] == 2


def test_stricter_rules_retract_an_automatic_approval(store):
    monitor(store)
    row = next(r for r in store.rows(approved_only=True) if "Cimahi" in r["title"])
    store.db.execute("UPDATE articles SET title=?, summary=? WHERE id=?",
                     ("Kasus keracunan MBG di Cimahi dan Garut", "", row["id"]))
    store.db.commit()
    assert refresh(store)["retracted"] == 1
    assert next(r for r in store.rows() if r["id"] == row["id"])["review_status"] == "unreviewed"


def test_manual_curation_is_not_touched_by_the_automatic_policy(store):
    from ai_news_sppg.curation import load
    for record in load(Path(__file__).parents[1] / "examples/cimahi_mbg_2026_curation.json"):
        aid = store.ingest(record, record["source_id"])
        store.classify(aid, "relevant", record["evidence_references"])
    refresh(store)
    assert {r["review_status"] for r in store.rows()} == {"unreviewed"}
    assert {r["incident_key"] for r in store.rows()} == {"cimahi-mbg-2026-02-25"}


def test_reingest_never_resets_review_or_first_seen_fields(store):
    first = {"title": "Asli", "url": "https://news.example/x", "published": "2026-12-01T00:00:00+00:00",
             "observed_at": "2026-12-01T00:00:00+00:00"}
    aid = store.ingest(first, "s")
    store.approve(aid)
    store.ingest({**first, "title": "Judul lain", "published": "2026-12-05T00:00:00+00:00",
                  "observed_at": "2026-12-05T00:00:00+00:00", "review_status": "unreviewed"}, "s")
    row = store.rows()[0]
    assert (row["review_status"], row["title"], row["published"], row["observed_at"]) == (
        "approved", "Asli", "2026-12-01T00:00:00+00:00", "2026-12-01T00:00:00+00:00")


def test_state_roundtrip(store, tmp_path):
    monitor(store)
    path = tmp_path / "state" / "articles.jsonl"
    count = export_state(store, path)
    assert count == len(store.rows())
    lines = path.read_text().splitlines()
    assert [json.loads(l)["article"]["id"] for l in lines] == sorted(r["id"] for r in store.rows())
    copy = Store(str(tmp_path / "copy.sqlite3"))
    assert import_state(copy, path) == count
    export_state(copy, tmp_path / "again.jsonl")
    assert (tmp_path / "again.jsonl").read_text() == path.read_text()
    assert render(copy, NOW) == render(store, NOW)
    copy.close()


def test_state_import_rejects_unknown_records(tmp_path, store):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"v": 99, "article": {"id": "x"}}\n')
    with pytest.raises(ValueError, match="bad.jsonl:1"):
        import_state(store, path)
