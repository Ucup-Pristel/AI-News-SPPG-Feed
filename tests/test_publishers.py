"""Offline fixtures. The placeholder paths below do not describe incidents."""

import base64
from html import escape
from pathlib import Path
from urllib.parse import quote

import pytest

from ai_news_sppg.collector import canonical_url, collect, parse_feed, unwrap_link
from ai_news_sppg.models import Article
from ai_news_sppg.privacy import safe_article
from ai_news_sppg.publishers import PublisherList
from ai_news_sppg.relevance import classify, is_correction, strict_fallback
from ai_news_sppg.sources import load_sources

CONFIG = Path(__file__).resolve().parents[1] / "config"
PUBLISHERS = PublisherList.load(CONFIG / "publishers.json")
DIRECT = "https://regional.kompas.com/read/2026/01/01/123/contoh"
GOOGLE = "https://news.google.com/rss/articles/opaque"


@pytest.mark.parametrize("address,name", [
    (DIRECT, "Kompas.com"),
    ("https://www.detik.com/jabar/berita/d-123/contoh", "detik.com"),
    ("https://www.tempo.co/politik/contoh-123", "Tempo.co"),
    ("https://jabar.antaranews.com/berita/123/contoh", "ANTARA"),
    ("https://jabar.tribunnews.com/2026/01/01/contoh", "Tribun Jabar"),
    ("https://jabar.tribunnews.com/jawa-barat/123/contoh", "Tribun Jabar"),
    ("https://www.pikiran-rakyat.com/news/pr-01234/contoh", "Pikiran Rakyat"),
    ("https://www.beritasatu.com/jabar/123/contoh", "BeritaSatu"),
    ("https://www.cnnindonesia.com/nasional/20260101123000-20-123/contoh", "CNN Indonesia"),
    ("https://www.liputan6.com/news/read/123/contoh", "Liputan6.com"),
])
def test_article_routes(address, name):
    assert PUBLISHERS(address) == name


@pytest.mark.parametrize("url", [
    "https://www.tribunnews.com/jabar/123/contoh", "https://www.liputan6.com/tag/topik",
    "https://www.kompas.com/", "https://kompas.com/regional", "https://www.detik.com/jabar/rss",
    "https://kompas.com.example.org/read/123/contoh", "https://bukan-kompas.com/read/123/contoh",
    "https://foo@kompas.com/read/123/contoh", "https://kompas.com:444/read/123/contoh",
    "https://kompas.com/%74ag/read/123/contoh", "https://kompas.com/read/123/contoh.pdf",
    "https://kompas.com/../read/123/contoh", "https://kompas.com/read/123/contoh?url=https://example.org/",
    "https://kompas.com/read/123/abc\\def", "http://kompas.com/read/123/contoh", "https://[bad",
    GOOGLE, "https://www.bing.com/news/apiclick.aspx", "javascript:alert(1)", "",
])
def test_invalid_or_unverified_even_after_normalization(url):
    assert PUBLISHERS(url) is None
    assert PUBLISHERS(canonical_url(url)) is None


def item(link, extra=""):
    return (f"<item><title>Contoh</title><link>{escape(link)}</link>"
            f'<source url="https://regional.kompas.com">Kompas.com</source>{extra}</item>')


def test_aggregator_urls_need_explicit_unambiguous_evidence():
    data = DIRECT.encode()
    encoded = base64.urlsafe_b64encode(b'\x08\x13\x22' + bytes([len(data)]) + data).decode().rstrip("=")
    links = [item("https://news.google.com/rss/articles/" + encoded),
             item(GOOGLE + "?url=" + quote(DIRECT)), item(GOOGLE, f"<origLink>{DIRECT}</origLink>"),
             item(GOOGLE, f'<guid isPermaLink="true">{DIRECT}</guid>'),
             item(GOOGLE, f'<link rel="canonical" href="{DIRECT}"/>'),
             item(DIRECT + "?utm_source=rss")]
    for single in links:
        assert parse_feed(f"<rss>{single}</rss>")[0].url == DIRECT
    assert len(parse_feed("<rss>" + "".join(links) + "</rss>")) == 1
    for extra in ("", f'<guid isPermaLink="false">{DIRECT}</guid>',
                  f"<origLink>{DIRECT}</origLink><guid>{DIRECT}-other</guid>"):
        article, = parse_feed(f"<rss>{item(GOOGLE, extra)}</rss>")
        assert PUBLISHERS(article.url) is None
        assert classify(article).decision != "relevant"
    fake = "https://notbing.com/news/apiclick.aspx?url=" + quote(DIRECT)
    assert unwrap_link(fake) == fake


def test_only_feed_requested_for_opaque_id():
    calls = []

    class Response:
        def read(self, size):
            return f"<rss>{item(GOOGLE)}</rss>".encode()

    def fetch(request, timeout):
        calls.append(request.full_url)
        return Response()

    url = "https://news.google.com/rss/search?q=MBG"
    articles, errors = collect(url, fetch=fetch)
    assert calls == [url] and not errors and PUBLISHERS(articles[0].url) is None


def test_hourly_sources_and_nonduplicate_queries():
    sources = load_sources(CONFIG / "sources.json")
    assert {s.id for s in sources if s.access_type == "search_rss"} == {"google-news", "bing-news"}
    assert any(s.access_type == "rss" for s in sources)
    for source in sources:
        assert source.enabled and source.poll_interval == 3600
        assert len(source.queries) == len(set(source.queries))


@pytest.mark.parametrize("title,correction", [
    ("Keracunan MBG pada siswa di Bandung dibantah Dinkes", True),
    ("Kabar siswa keracunan MBG di Bandung ditepis Dinkes", True),
    ("Siswa di Bandung keracunan MBG, Dinkes bantah", True),
    ("Dinkes: Keracunan MBG pada siswa di Bandung belum terbukti", False),
    ("Dinkes: Siswa di Padalarang tidak keracunan MBG", True),
    ("Dinkes: Tidak ada kasus keracunan MBG di Padalarang", True),
    ("Dinkes: Siswa di Padalarang mungkin tidak keracunan MBG", False),
    ("Dinkes: Siswa di Padalarang belum terbukti keracunan MBG", False),
    ("Siswa di Padalarang tidak keracunan MBG", False),
])
def test_disputed_headlines_are_withheld_but_only_clear_corrections_retract(title, correction):
    article = safe_article(Article(title, DIRECT, "Sampel diperiksa."))
    assert article is not None
    assert classify(article).decision == "uncertain"
    assert not strict_fallback(article)
    assert is_correction(article) is correction


@pytest.mark.parametrize("title,snippet,expected", [
    ("Siswa keracunan MBG", "Peristiwa itu terjadi di Kabupaten Bandung.", True),
    ("Dugaan keracunan di Padalarang", "Pelajar mual setelah makan MBG.", True),
    ("Keracunan MBG di Cimahi", "Dua siswa mengalami muntah.", True),
    ("Dugaan keracunan MBG", "Empat siswa di Cimahi dirawat.", True),
    ("Siswa di Tanjungsari keracunan MBG", "Kasus itu terjadi di Kabupaten Sumedang.", True),
    ("Siswa di Bandung keracunan MBG, SPPG bantah menu basi", "", True),
    ("Siswa keracunan MBG", "Dinkes Kota Bandung periksa sampel.", False),
    ("Siswa keracunan MBG", "Pasien dirawat di RS Bandung.", False),
    ("Siswa keracunan MBG", "Kejadian di Cimahi dan Garut.", False),
    ("Siswa di Padalarang sakit", "Petugas periksa menu MBG.", False),
    ("Siswa di Padalarang sakit setelah jajan, guru pulang usai makan MBG", "", False),
    ("Usai makan MBG, siswa di Padalarang mual", "", True),
    ("Keracunan MBG di Cimahi", "Siswa menerima menu MBG.", False),
    ("Keracunan MBG di Padalarang", "Orang tua minta penjelasan.", False),
])
def test_fallback_checks_incident_context_across_sanitized_rss_fields(title, snippet, expected):
    article = safe_article(Article(title, DIRECT, snippet))
    assert article is not None
    assert strict_fallback(article) is expected
