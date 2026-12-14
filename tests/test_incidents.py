"""Synthetic examples only. All URLs are on the reserved .example domain."""

import json

import pytest

from ai_news_sppg.incidents import assign_incident_keys, withdraw_denied
from ai_news_sppg.state import export_state, import_state
from ai_news_sppg.storage import Store


@pytest.fixture
def store():
    db = Store(":memory:")
    yield db
    db.close()


def add(store, title, day=8, summary="", district=None, denied=False):
    aid = store.ingest({"title": title, "url": f"https://news.example/{len(store.rows())}",
                        "summary": summary, "published": f"2026-12-{day:02d}T00:00:00Z",
                        "location_region": None if denied else "Kabupaten Bandung Barat",
                        "location_district": district,
                        "review_status": "unreviewed" if denied else "auto_approved"})
    store.classify(aid, "uncertain" if denied else "relevant")
    return aid


@pytest.mark.parametrize(("text", "expected"), [
    ("Peristiwa tersebut terjadi pada Senin, 7 Desember 2026.", "2026-12-07"),
    ("Siswa keracunan usai santap MBG, Senin (7/12/2026).", "2026-12-07"),
    ("Pada Senin, 07 Des 2026, siswa mengalami gejala mual.", "2026-12-07"),
    ("Keracunan terjadi pada 2026-12-07.", "2026-12-07"),
    ("Dinkes memberi keterangan pada 8 Desember 2026. Kejadian terjadi 7-12-2026.", "2026-12-07"),
    ("BANDUNG, 8 Desember 2026 - Siswa mengalami keracunan.", None),
    ("Siswa keracunan. Dinkes menyampaikan keterangan, 8 Desember 2026.", None),
    ("Korban keracunan bertambah pada 8 Desember 2026.", None),
    ("Korban keracunan masih dirawat hingga 8 Desember 2026.", None),
    ("Peristiwa ini terjadi pada 31 November 2026.", None),
    ("Peristiwa ini terjadi pada 15 Desember 2026.", None),
    ("Kejadian terjadi 6 Desember 2026. Keracunan terjadi 7 Desember 2026.", None),
])
def test_event_dates_require_occurrence_context(store, text, expected):
    add(store, "Siswa di Bandung Barat keracunan MBG", summary=text)
    assign_incident_keys(store)
    assert store.rows()[0]["incident_date"] == expected


def test_dates_use_local_day(store):
    aid = add(store, "Siswa keracunan MBG pada 9 Desember 2026")
    store.db.execute("UPDATE articles SET published='2026-12-08T18:00:00Z' WHERE id=?", (aid,))
    assign_incident_keys(store)
    assert store.rows()[0]["incident_date"] == "2026-12-09"


def test_separate_schools_and_dates_even_in_same_district(store):
    for school, day in [("SDN 01", 6), ("SDN 02", 6), ("SDN 01", 7), ("SMPN 1", 6)]:
        add(store, f"Siswa {school} keracunan MBG pada {day} Desember 2026", district="Padalarang")
    add(store, "Update siswa SD Negeri 1, keracunan MBG terjadi pada 6 Desember 2026", 25, district="Padalarang")
    assert assign_incident_keys(store) == 5
    keys = [r["incident_key"] for r in store.rows()]
    assert len(set(keys[:4])) == 4 and keys[-1] == keys[0]
    assert assign_incident_keys(store) == 0


def test_broad_region_and_similar_publication_are_insufficient(store):
    add(store, "Belasan siswa keracunan MBG di Bandung Barat")
    add(store, "Puluhan siswa diduga keracunan MBG di Bandung Barat", day=9)
    assign_incident_keys(store)
    assert len({r["incident_key"] for r in store.rows()}) == 2


def test_undated_updates_cannot_chain_beyond_four_days(store):
    for day in (2, 6, 10):
        add(store, "Update siswa SDN Harapan keracunan MBG di Bandung Barat", day=day)
    assign_incident_keys(store)
    a, b, c = store.rows()
    assert a["incident_key"] == b["incident_key"] != c["incident_key"]


def test_deny_whole_group_and_later_updates_after_reload(store, tmp_path):
    add(store, "Siswa SDN 1 keracunan MBG di Padalarang", district="Padalarang")
    add(store, "Korban SD Negeri 1 bertambah di Padalarang", day=9, district="Padalarang")
    other = add(store, "Siswa SDN 2 keracunan MBG di Padalarang", district="Padalarang")
    denial = add(store, "Dinkes: keracunan SDN 1 di Padalarang bukan dari MBG", day=10, denied=True)
    assign_incident_keys(store)
    assert withdraw_denied(store, {denial}) == 2
    assert withdraw_denied(store, {denial}) == 0
    assert all(r["withdrawn"] == "1" and r["review_status"] == "retracted"
               for r in store.rows() if r["id"] != other)
    path = tmp_path / "state.jsonl"
    export_state(store, path)
    fresh = Store(":memory:")
    import_state(fresh, path)
    add(fresh, "Siswa SDN 1 keracunan MBG di Padalarang", day=11, district="Padalarang")
    assign_incident_keys(fresh)
    assert withdraw_denied(fresh, set()) == 1
    assert [r["id"] for r in fresh.rows(approved_only=True)] == [other]
    fresh.close()


@pytest.mark.parametrize("title,day", [
    ("Keracunan di Bandung Barat bukan akibat MBG", 9),
    ("Keracunan siswa SDN 3 di Padalarang bukan karena MBG", 9),
    ("Keracunan siswa di Padalarang bukan karena MBG", 9),  # two possible schools
    ("Keracunan siswa SDN 1 di Padalarang bukan karena MBG", 25),
    ("Keracunan siswa SDN 1 di Lembang bukan karena MBG", 9),
])
def test_unrelated_or_ambiguous_denial_has_no_effect(store, title, day):
    for number in (1, 2):
        add(store, f"Siswa SDN {number} keracunan MBG di Padalarang", district="Padalarang")
    denial = add(store, title, day=day, denied=True)
    assign_incident_keys(store)
    assert withdraw_denied(store, {denial}) == 0
    assert len(store.rows(approved_only=True)) == 2


def test_same_url_correction_retains_identity_and_withdraws_supports(store):
    aid = add(store, "Siswa SDN 1 keracunan MBG", district="Padalarang")
    add(store, "Korban SDN 1 bertambah", day=9, district="Padalarang")
    assign_incident_keys(store)
    store.set_fields(aid, ai_fingerprint="abc", ai_verdict="relevant")
    before = store.rows()[0]
    assert not store.update_content(aid, before["title"], before["summary"])
    assert store.rows()[0]["ai_fingerprint"] == "abc"
    assert store.update_content(aid, "Koreksi Dinkes", "Siswa sakit bukan karena MBG")
    after = store.rows()[0]
    assert all(after[k] == before[k] for k in ("id", "incident_key", "published", "collected_at"))
    assert after["ai_fingerprint"] is after["ai_verdict"] is None
    store.set_fields(aid, review_status="unreviewed")
    store.classify(aid, "uncertain")
    assert withdraw_denied(store, {aid}) == 1
    assert not store.rows(approved_only=True)


def test_old_state_imports_nulls_and_new_state_roundtrips(store, tmp_path):
    path = tmp_path / "state.jsonl"
    path.write_text('{"v":1,"article":{"id":"old","title":"old"}}\n')
    assert import_state(store, path) == 1
    fields = dict(incident_date="2026-11-01", ai_fingerprint="abc", ai_verdict="uncertain", withdrawn="1")
    assert all(store.rows()[0][k] is None for k in fields)
    store.set_fields("old", **fields)
    export_state(store, path)
    import_state(store, path)
    assert all(store.rows()[0][k] == v for k, v in fields.items())


@pytest.mark.parametrize("bad", [{"incident_date": "20260204"}, {"incident_date": "2026-02-30"},
                                 {"withdrawn": "0"}, {"ai_verdict": []}, {"ai_fingerprint": 1}])
def test_malformed_state_is_identified_by_line(store, tmp_path, bad):
    path = tmp_path / "bad.jsonl"
    path.write_text(json.dumps({"v": 1, "article": {"id": "bad", **bad}}))
    with pytest.raises(ValueError, match="bad.jsonl:1:"):
        import_state(store, path)


def test_stale_correction_cannot_preempt_a_new_case(store):
    denial = add(store, "Siswa SDN 1 di Padalarang sakit bukan karena MBG", day=6, denied=True)
    add(store, "Siswa SDN 1 keracunan MBG di Padalarang", day=9, district="Padalarang")
    assign_incident_keys(store)
    assert not withdraw_denied(store, {denial})
    assert len(store.rows(approved_only=True)) == 1


def test_late_correction_with_explicit_event_date(store):
    add(store, "Siswa SDN 1 Padalarang keracunan MBG pada 7 Desember 2026", district="Padalarang")
    add(store, "Siswa SDN 1 Padalarang keracunan MBG pada 8 Desember 2026", district="Padalarang")
    denial = add(store, "Dinkes: keracunan siswa SD Negeri 1 di Padalarang bukan akibat MBG",
                 day=28, summary="Kejadian ini terjadi pada 7 Desember 2026.", denied=True)
    assign_incident_keys(store)
    assert withdraw_denied(store, {denial}) == 1
    assert [r["incident_date"] for r in store.rows(approved_only=True)] == ["2026-12-08"]


def test_refresh_retracts_incident_from_a_different_publisher(store):
    from ai_news_sppg.monitor import refresh

    add(store, "Puluhan siswa SDN 1 di Padalarang keracunan usai santap MBG", district="Padalarang")
    add(store, "Korban keracunan MBG di Padalarang bertambah", day=9, district="Padalarang")
    assert refresh(store)["auto_approved"] == 2
    store.ingest({"title": "Dinkes: keracunan siswa SDN 1 di Padalarang bukan akibat MBG",
                  "published": "2026-12-10T00:00:00Z", "url": "https://other.example/article"})
    assert refresh(store)["retracted"] == 2
    assert not store.rows(approved_only=True)
    assert store.rows()[-1]["decision"] == "uncertain"
    assert refresh(store)["retracted"] == 0


def test_revised_occurrence_date_does_not_rekey_article(store):
    aid = add(store, "Siswa keracunan MBG pada 6 Desember 2026")
    assign_incident_keys(store)
    before = store.rows()[0]
    store.update_content(aid, "Siswa keracunan MBG", "Tanggal kejadian: 7 Desember 2026.")
    assert assign_incident_keys(store) == 0
    after = store.rows()[0]
    assert after["incident_key"] == before["incident_key"]
    assert after["incident_date"] == "2026-12-07"
