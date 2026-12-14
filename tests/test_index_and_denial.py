"""Two cards of the first scheduled run were wrong: a tag page, and a report that the case was *not* from MBG."""
from datetime import datetime, timezone

import pytest

from ai_news_sppg.models import Article, SourceConfig
from ai_news_sppg.monitor import refresh, run
from ai_news_sppg.publish import render
from ai_news_sppg.relevance import DENIAL, INDEX_PAGE, OFF_TOPIC, classify, denies_programme, is_index_page
from ai_news_sppg.storage import Store

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    value = Store(str(tmp_path / "work.sqlite3"))
    yield value
    value.close()


@pytest.mark.parametrize("url", [
    "https://www.liputan6.com/tag/keracunan-massal",
    "https://www.detik.com/tag/keracunan-makanan",
    "https://www.tribunnews.com/topic/keracunan-mbg",
    "https://www.bbc.com/indonesia/topics/c2dwq2nd40xt",
    "https://www.tempo.co/indeks",
    "https://news.example/",
    "https://www.bing.com/news/search?q=mbg",
])
def test_tag_topic_search_and_front_pages_are_index_pages(url):
    assert is_index_page(url)


@pytest.mark.parametrize("url", [
    "https://regional.kompas.com/read/2026/09/15/144112478/33-orang-diduga-keracunan-mbg-di-padalarang-sampel-makanan-diperiksa",
    "https://www.msn.com/id-id/berita/nasional/korban-keracunan-mbg-kota-cimahi-dari-murid-tk-sampai-guru/ar-AA1X48q5",
    "https://www.bbc.com/indonesia/articles/c4gj7pjyy4no",
    "https://news.example/tagihan-listrik-naik",    # a segment must match exactly, not start with "tag"
    "https://news.example/2026/09/12/tag-sekolah",
    "",                                             # no URL at all says nothing about the page
])
def test_article_links_are_not_index_pages(url):
    assert not is_index_page(url)


@pytest.mark.parametrize("text", [
    "Mensos: Bukan akibat MBG",
    "bukan berasal dari program Makan Bergizi Gratis",
    "Dinkes: siswa sakit bukan karena MBG",
    "keracunan di Lembang tidak terkait MBG",
    "tak ada kaitannya dengan program MBG",
    "tidak bersumber dari menu MBG",
    "penyebabnya bukan MBG, melainkan jajanan",
    "korban bukan penerima MBG",
    "Kemensos Bantah Keracunan Siswa Sekolah Rakyat Akibat MBG",
    "BGN bantah kasus di Lembang berasal dari dapur SPPG",
])
def test_explicit_denials_are_detected(text):
    assert denies_programme(text)


@pytest.mark.parametrize("text", [
    "30 Siswa Sakit Usai Santap MBG, SPPG Padalarang: Penyajian Sudah Sesuai SOP",
    "43 Siswa dan Guru Keracunan MBG di Cimahi, SPPG Minta Maaf",
    "Bukan kali pertama, siswa di Cipongkor keracunan MBG lagi",
    "Ini bukan keracunan MBG pertama di Bandung Barat",
    "Tidak hanya siswa, guru juga keracunan MBG",
    "tidak ada korban jiwa dalam keracunan MBG",
    "siswa yang tidak makan bergizi gratis hari itu tidak sakit",
    "Puluhan Siswa Keracunan MBG, SPPG Bantah Menu Basi",
    "Orang tua membantah anaknya makan jajanan, keracunan diduga dari MBG",
    "Dinkes belum bisa memastikan apakah keracunan bersumber dari makanan MBG",
])
def test_reports_and_other_negations_are_not_denials(text):
    assert not denies_programme(text)


# The word lists of both rules, written out again on purpose instead of imported: a word that is dropped from
# relevance.py, or a bound that moves, must fail a test here.
SEGMENTS = ("tag", "tags", "topik", "topic", "topics", "label", "search", "cari", "pencarian", "indeks")
LINKS = ("ada", "berasal", "bersumber", "disebabkan", "diakibatkan", "kaitan", "kaitannya", "hubungan", "hubungannya",
         "terkait", "berkaitan", "berhubungan", "akibat", "karena", "dari", "oleh", "dengan")
FILLERS = ("program", "makanan", "menu", "dapur", "paket", "konsumsi", "mengonsumsi", "menyantap", "santap", "penerima")
CAUSES = ("akibat", "karena", "dari", "berasal dari", "bersumber dari", "disebabkan", "disebabkan oleh", "diakibatkan")
PROGRAMMES = ("mbg", "makan bergizi gratis", "makanan bergizi gratis", "makan bergizi", "sppg",
              "satuan pelayanan pemenuhan gizi")
REBUTTALS = ("bantah", "membantah", "dibantah", "bantahan")


@pytest.mark.parametrize("segment", SEGMENTS)
def test_every_listed_segment_marks_an_index_page(segment):
    assert is_index_page(f"https://news.example/{segment}/keracunan-mbg")
    assert is_index_page(f"https://news.example/Kanal/{segment.upper()}/")      # any position, lower-cased first
    assert not is_index_page(f"https://news.example/berita/{segment}-keracunan-mbg")    # the whole segment only
    assert not is_index_page(f"https://{segment}.example/berita/keracunan?{segment}=mbg#{segment}")   # the path only


def test_index_page_edge_cases():
    assert is_index_page("https://news.example")            # no path at all
    assert is_index_page("  https://news.example/tag/mbg\n")
    for nothing in (None, "", "   "):
        assert not is_index_page(nothing)
    assert not is_index_page("http://[::1/tag/keracunan")   # not a URL: left to the other rules


@pytest.mark.parametrize("link", LINKS)
def test_every_linking_word_carries_a_denial(link):
    assert denies_programme(f"keracunan itu bukan {link} MBG")
    assert denies_programme(f"keracunan itu tidak {link} MBG")
    assert denies_programme(f"keracunan itu tak {link} MBG")


@pytest.mark.parametrize("filler", FILLERS)
def test_every_filler_word_may_precede_the_programme(filler):
    assert denies_programme(f"keracunan itu bukan dari {filler} MBG")
    assert denies_programme(f"keracunan itu tidak terkait {filler} SPPG")
    assert denies_programme(f"Dinkes bantah keracunan akibat {filler} MBG")


@pytest.mark.parametrize("programme", PROGRAMMES)
def test_every_programme_term_can_be_denied(programme):
    assert denies_programme(f"keracunan itu bukan akibat {programme}")
    assert denies_programme(f"Keracunan itu tidak terkait {programme.upper()}, kata Dinkes")
    assert denies_programme(f"Dinkes bantah keracunan berasal dari {programme}.")


@pytest.mark.parametrize("rebuttal", REBUTTALS)
@pytest.mark.parametrize("cause", CAUSES)
def test_every_rebuttal_form_with_every_cause_word(rebuttal, cause):
    # Four words in between, the most the pattern allows, so that "berasal dari" cannot pass as "berasal" + "dari".
    assert denies_programme(f"Dinkes {rebuttal} keracunan puluhan siswa itu {cause} MBG")


def test_denial_patterns_keep_their_bounds():
    # 1. "bukan" + 0-4 linking words + 0-2 filler words + programme
    assert denies_programme("bukan MBG")
    assert denies_programme("bukan ada kaitannya dengan dari MBG")
    assert not denies_programme("bukan ada kaitannya dengan dari oleh MBG")
    assert denies_programme("bukan dari program menu MBG")
    assert not denies_programme("bukan dari program menu dapur MBG")
    # 2. "tidak"/"tak" + 1-4 linking words + 0-2 filler words + programme
    assert not denies_programme("tidak MBG") and not denies_programme("tak menu MBG")
    assert denies_programme("tidak ada kaitannya dengan dari MBG")
    assert not denies_programme("tidak ada kaitannya dengan dari oleh MBG")
    assert denies_programme("tak terkait program menu MBG")
    assert not denies_programme("tak terkait program menu dapur MBG")
    # 3. rebuttal + 0-4 words of any kind + cause word + 0-2 filler words + programme
    assert denies_programme("Dinkes bantah akibat MBG")
    assert denies_programme("Dinkes bantah satu dua tiga empat akibat MBG")
    assert not denies_programme("Dinkes bantah satu dua tiga empat lima akibat MBG")
    assert denies_programme("Dinkes bantah keracunan akibat program menu MBG")
    assert not denies_programme("Dinkes bantah keracunan akibat program menu dapur MBG")


@pytest.mark.parametrize("text", [
    "Puluhan siswa keracunan usai santap nasi kotak dari dapur SPPG",   # "tak" inside "kotak" is not a negation
    "Siswa mual setelah kontak dengan makanan MBG",
    "Tidak semua siswa keracunan MBG dirawat",                          # the words after "tidak" must be linking words
    "Siswa yang tidak menyantap menu MBG tidak mengalami gejala",       # filler words alone do not link
    "Keracunan itu bukan akibat MBGX",                                  # a longer word is not the programme
])
def test_words_are_matched_whole_and_in_their_own_slot(text):
    assert not denies_programme(text)


# Synthetic listing: the title and snippet alone read like a report from Bandung Raya.
LISTING = ("Keracunan Massal",
           "Kumpulan berita keracunan massal usai menyantap menu MBG di Kabupaten Bandung Barat.")


def test_index_page_is_irrelevant_however_relevant_its_text_reads():
    article = classify(Article(LISTING[0], "https://news.example/berita/keracunan-massal", LISTING[1]))
    assert (article.decision, article.location_label) == ("relevant", "Kab. Bandung Barat")
    listing = classify(Article(LISTING[0], "https://news.example/tag/keracunan-massal", LISTING[1]))
    assert (listing.decision, listing.reasons) == ("irrelevant", (INDEX_PAGE,))
    assert INDEX_PAGE == "halaman tag/indeks, bukan artikel"
    assert listing.location_label is None
    # Even when another rule would also have turned it down.
    outside = classify(Article("Keracunan MBG di Garut", "https://news.example/tag/garut"))
    assert outside.reasons == (INDEX_PAGE,)
    # An item that is off topic anyway keeps that reason, so the audit file still leaves it out.
    off_topic = classify(Article("Persib Menang 2-0 di Kandang", "https://news.example/tag/persib"))
    assert (off_topic.decision, off_topic.reasons) == ("irrelevant", (OFF_TOPIC,))


def test_denial_turns_a_would_be_relevant_item_uncertain():
    url = "https://news.example/berita/sekolah-rakyat"
    report = classify(Article("Kasus Keracunan Siswa di Kota Bandung, Dinkes: Diduga Akibat MBG", url))
    assert (report.decision, report.location_label) == ("relevant", "Kota Bandung")
    denied = classify(Article("Kasus Keracunan Siswa di Kota Bandung, Dinkes: Bukan Akibat MBG", url))
    assert (denied.decision, denied.reasons) == ("uncertain", (DENIAL,))
    assert DENIAL == "ada bantahan: kasus disebut bukan dari MBG"
    assert denied.location_label is None
    # The denial may also sit in the lede, after the dateline.
    lede = classify(Article("Puluhan Siswa di Kota Bandung Keracunan Usai Makan Siang", url,
                            "BANDUNG, KABAR.example - Dinas Kesehatan menegaskan gangguan pencernaan itu tidak "
                            "bersumber dari menu MBG."))
    assert (lede.decision, lede.reasons) == ("uncertain", (DENIAL,))
    # Checked last: an item that was not going to be published keeps its own reason.
    elsewhere = classify(Article("Keracunan Siswa di Garut Bukan Akibat MBG", url))
    assert (elsewhere.decision, elsewhere.reasons) == ("irrelevant", ("lokasi di luar Bandung Raya: Garut",))
    nowhere = classify(Article("Dinkes: Siswa Keracunan Bukan Akibat MBG", url))
    assert (nowhere.decision, nowhere.reasons) == ("uncertain", ("lokasi kejadian tidak disebut",))


def seed_approved(store, title, url, summary=""):
    """A row as the older rules left it: screened as relevant and approved automatically."""
    aid = store.ingest({"title": title, "url": url, "summary": summary, "publisher": "Kabar Contoh",
                        "published": "2026-12-09T03:00:00+00:00"}, "bing-news")
    store.classify(aid, "relevant", ["mbg", "keracunan"])
    store.set_fields(aid, review_status="auto_approved")
    return aid


def test_refresh_retracts_cards_the_new_rules_no_longer_support(store):
    tag = seed_approved(store, LISTING[0], "https://news.example/tag/keracunan-massal", LISTING[1])
    denied = seed_approved(store, "Kasus Keracunan Siswa di Kota Bandung, Dinkes: Bukan Akibat MBG",
                           "https://news.example/berita/sekolah-rakyat")
    kept = seed_approved(store, "Puluhan Siswa di Kota Cimahi Keracunan MBG", "https://news.example/berita/cimahi")
    assert len(render(store, NOW)["articles"]) == 3
    counts = refresh(store)
    assert (counts["retracted"], counts["auto_approved"], counts["blocked"]) == (2, 1, 0)
    rows = {r["id"]: r for r in store.rows()}
    assert (rows[tag]["review_status"], rows[tag]["decision"]) == ("unreviewed", "irrelevant")
    assert INDEX_PAGE in rows[tag]["class_reasons"]
    assert (rows[denied]["review_status"], rows[denied]["decision"]) == ("unreviewed", "uncertain")
    assert DENIAL in rows[denied]["class_reasons"]
    assert rows[kept]["review_status"] == "auto_approved"
    assert [card["url"] for card in render(store, NOW)["articles"]] == ["https://news.example/berita/cimahi"]
    # A second pass has nothing left to retract.
    assert refresh(store)["retracted"] == 0


class Response:
    def __init__(self, payload): self.payload = payload
    def read(self, size=-1): return self.payload


def test_monitor_does_not_store_an_index_page_and_audits_it(store):
    def item(title, link, description):
        return (f"<item><title>{title}</title><link>{link}</link><description>{description}</description>"
                "<pubDate>Wed, 09 Dec 2026 03:00:00 GMT</pubDate></item>")
    feed = ("<rss><channel>"
            + item(LISTING[0], "https://news.example/tag/keracunan-massal", LISTING[1])
            + item("Persib Menang 2-0 di Kandang", "https://news.example/tag/persib", "Laga di Bandung.")
            + item("Puluhan Siswa di Kota Cimahi Keracunan MBG", "https://news.example/berita/cimahi", "")
            + "</channel></rss>").encode()
    source = SourceConfig("contoh", "Kabar Contoh", "https://news.example/rss", "rss", True)
    audit = []
    stats = run(store, [source], fetch=lambda request, timeout=10: Response(feed), sleep=lambda s: None, now=NOW,
                audit=audit)
    assert (stats["found"], stats["relevant"], stats["irrelevant"]) == (3, 1, 2)
    assert [r["url"] for r in store.rows()] == ["https://news.example/berita/cimahi"]
    assert {i["url"]: (i["decision"], i["reasons"]) for i in audit} == {
        "https://news.example/tag/keracunan-massal": ("irrelevant", [INDEX_PAGE]),
        "https://news.example/berita/cimahi": ("relevant", ["MBG + gangguan kesehatan + lokasi Bandung Raya"]),
    }
