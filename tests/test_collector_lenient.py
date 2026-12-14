"""Feeds that a strict XML parser rejects. Synthetic data only; hosts use the reserved .example TLD."""
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ai_news_sppg import collector
from ai_news_sppg.collector import collect, parse_feed
from ai_news_sppg.models import SourceConfig
from ai_news_sppg.monitor import run
from ai_news_sppg.storage import Store

FIX = Path(__file__).parent / "fixtures"


def feed(inner, declaration=b""):
    return (declaration + b"<rss version=\"2.0\"><channel><title>Contoh</title><item>" + inner
            + b"<link>https://news.example/a</link><pubDate>Wed, 09 Dec 2026 03:00:00 GMT</pubDate></item></channel></rss>")


def strict_error(payload):
    with pytest.raises(ET.ParseError) as caught:
        ET.fromstring(payload)
    return str(caught.value)


@pytest.mark.parametrize("inner,title", [
    (b"<title>Siswa\x0b Dirawat</title>", "Siswa Dirawat"),              # a character XML 1.0 does not allow
    (b"<title>Siswa & Guru Dirawat</title>", "Siswa & Guru Dirawat"),    # "&" that starts no reference
    (b"<title>Siswa&nbsp;Dirawat &copy; 2026</title>", "Siswa Dirawat © 2026"),   # HTML entities
    (b"<title>AT&T dan R&D;</title>", "AT&T dan R&D;"),                  # no ";" at all, and an unknown name
    (b"<title>Siswa &#x1F;&#11;Dirawat &#8211; &#xE9;</title>", "Siswa Dirawat – é"),   # references to invalid characters
])
def test_common_defects_are_repaired(inner, title):
    payload = feed(inner)
    strict_error(payload)       # the parser really rejects it
    assert [a.title for a in parse_feed(payload)] == [title]


def test_one_feed_with_a_control_character_a_bare_ampersand_and_nbsp():
    payload = feed(b"<title>Puluhan Siswa\x00 Dirawat&nbsp;di Puskesmas</title>"
                   b"<description>Dinkes & BPOM memeriksa sampel &ndash; hasilnya menyusul.</description>"
                   b"<enclosure url=\"https://img.example/a.jpg?w=1&h=2\" type=\"image/jpeg\"/>")
    strict_error(payload)
    article, = parse_feed(payload, "contoh", "Kabar Contoh")
    assert article.title == "Puluhan Siswa Dirawat di Puskesmas"
    assert article.summary == "Dinkes & BPOM memeriksa sampel – hasilnya menyusul."
    assert article.image_url == "https://img.example/a.jpg?w=1&h=2"
    assert (article.url, article.publisher) == ("https://news.example/a", "Kabar Contoh")
    assert article.published == datetime(2026, 12, 9, 3, tzinfo=timezone.utc)


def test_wrong_encoding_declaration_does_not_lose_the_feed():
    # Tribun Jabar declares US-ASCII and sends UTF-8: the first non-ASCII character of any item broke the whole feed.
    payload = feed("<title>Siswa Dirawat</title><description><![CDATA[Terjadi Minggu dini hari. ]]> “Aman”</description>"
                   .encode("utf-8"), b'<?xml version="1.0" encoding="US-ASCII"?>\n')
    assert "invalid token" in strict_error(payload)
    article, = parse_feed(payload)
    assert article.summary == "Terjadi Minggu dini hari. “Aman”"
    # When the bytes are not UTF-8, the declaration is believed.
    latin = feed("<title>Café & Teh</title>".encode("latin-1"), b'<?xml version="1.0" encoding="ISO-8859-1"?>')
    assert parse_feed(latin)[0].title == "Café & Teh"
    # Bytes that fit no encoding are replaced, not fatal.
    assert parse_feed(feed(b"<title>Siswa\xff Dirawat & Guru</title>"))[0].title == "Siswa� Dirawat & Guru"
    # A byte order mark does not get in the way.
    assert parse_feed(b"\xef\xbb\xbf" + feed(b"<title>Siswa & Guru</title>"))[0].title == "Siswa & Guru"


def test_cdata_is_left_as_written():
    payload = feed(b"<title><![CDATA[Harga <b>naik</b> &amp; turun &nbsp;lagi]]> & stabil</title>")
    strict_error(payload)
    repaired = collector._repair_xml(payload)
    assert "<![CDATA[Harga <b>naik</b> &amp; turun &nbsp;lagi]]> &amp; stabil" in repaired
    # "&amp;" inside CDATA is text for the HTML clean-up; escaping it again would leave "&amp;" in the title.
    assert parse_feed(payload)[0].title == "Harga naik & turun lagi & stabil"
    several = feed(b"<title><![CDATA[A & B]]> & <![CDATA[C &amp; D]]> &amp; E</title>")
    assert "<![CDATA[A & B]]> &amp; <![CDATA[C &amp; D]]> &amp; E" in collector._repair_xml(several)
    assert parse_feed(several)[0].title == "A & B & C & D & E"


def test_repair_stays_fast_on_a_hostile_response():
    payload = b"<rss><channel>" + b"<![CDATA[&" * 190_000       # 1.9 MB of CDATA starts that never end
    started = time.perf_counter()
    with pytest.raises(ET.ParseError):
        parse_feed(payload)
    assert time.perf_counter() - started < 10


def test_valid_feeds_are_never_repaired(monkeypatch):
    def unexpected(payload):
        raise AssertionError("a feed that parses must not be repaired")
    monkeypatch.setattr(collector, "_repair_xml", unexpected)
    for name, count in (("synthetic_rss.xml", 2), ("synthetic_atom.xml", 1), ("bing_news.xml", 6), ("publisher_rss.xml", 3)):
        assert len(parse_feed((FIX / name).read_bytes())) == count
    # Valid XML keeps its references exactly as the parser reads them.
    valid = feed(b"<title>Siswa &amp; Guru &#8211; &lt;Dirawat&gt;</title>")
    assert parse_feed(valid)[0].title == "Siswa & Guru –"


def test_a_feed_that_cannot_be_repaired_reports_the_original_error():
    payload = b"<rss><channel><item><title>Siswa & Guru</title>"       # "&" is repairable, the missing end is not
    message = strict_error(payload)
    assert "invalid token" in message
    with pytest.raises(ET.ParseError) as caught:
        parse_feed(payload)
    assert str(caught.value) == message
    with pytest.raises(ET.ParseError):
        ET.fromstring(collector._repair_xml(payload))


@pytest.mark.parametrize("payload", [
    b"<!DOCTYPE html>\n<html lang=\"id\"><head><title>Just a moment...</title></head><body></body></html>",
    b"\xef\xbb\xbf \r\n\t<!doctype HTML PUBLIC \"-//W3C//DTD HTML 4.01//EN\"><html></html>",
    b"<html><body>Akses ditolak</body></html>",
    b"  <HTML xmlns=\"http://www.w3.org/1999/xhtml\"><body/></HTML>",     # well-formed, would otherwise parse as 0 items
    "﻿<!DOCTYPE html><html></html>",
])
def test_html_response_is_reported_as_html(payload):
    with pytest.raises(ValueError, match="^respons HTML, bukan RSS$"):
        parse_feed(payload)


def test_feeds_are_not_mistaken_for_html():
    assert parse_feed(b"<?xml version=\"1.0\"?>\n<rss><channel><title>html</title></channel></rss>") == []
    assert parse_feed(b"<feed xmlns=\"http://www.w3.org/2005/Atom\"><title>&lt;html&gt;</title></feed>") == []
    assert parse_feed(b"<htmlfeed><item><link>https://news.example/a</link></item></htmlfeed>")[0].url == "https://news.example/a"


class Response:
    def __init__(self, payload, headers=None):
        self.payload = payload
        if headers is not None:
            self.headers = headers
    def read(self, size=-1): return self.payload


def test_collect_reports_html_with_the_content_type():
    calls, naps = [], []
    def fetch(request, timeout=10):
        calls.append(request.full_url)
        return Response(b"<!DOCTYPE html><html><body>Blocked</body></html>", {"Content-Type": "text/html; charset=UTF-8"})
    articles, errors = collect("https://news.example/rss", fetch=fetch, retries=1, backoff=0, sleep=naps.append)
    assert articles == [] and len(calls) == 2
    assert errors == ["respons HTML, bukan RSS (content-type: text/html; charset=UTF-8)"] * 2
    # Without response headers the message simply has no content type.
    articles, errors = collect("https://news.example/rss", fetch=lambda request, timeout=10: Response(b"<html></html>"),
                               retries=0, backoff=0)
    assert (articles, errors) == ([], ["respons HTML, bukan RSS"])


def test_monitor_keeps_a_source_whose_feed_needs_repair(tmp_path):
    payload = feed("<title>Puluhan Siswa di Kota Cimahi Keracunan MBG</title><description>Korban dirawat. </description>"
                   .encode("utf-8"), b'<?xml version="1.0" encoding="US-ASCII"?>')
    strict_error(payload)
    source = SourceConfig("contoh-jabar", "Contoh Jabar", "https://news.example/rss", "rss", True)
    store = Store(str(tmp_path / "work.sqlite3"))
    stats = run(store, [source], fetch=lambda request, timeout=10: Response(payload, {"Content-Type": "text/xml;charset=UTF-8"}),
                sleep=lambda s: None, now=datetime(2026, 12, 10, tzinfo=timezone.utc))
    status, = stats["sources"]
    assert (status["ok"], status["items"], status["failed_requests"], status["errors"]) == (True, 1, 0, [])
    assert [(r["title"], r["review_status"]) for r in store.rows()] == [
        ("Puluhan Siswa di Kota Cimahi Keracunan MBG", "auto_approved")]
    store.close()


# The steps of the repair one at a time. parse_feed() alone cannot tell them apart: titles and summaries are unescaped
# once more by the HTML clean-up, which hides an "&" that was escaped where it should have been kept, and the reverse.
@pytest.mark.parametrize("broken,repaired", [
    ("<a>x\x08y\x00z\x0b</a>", "<a>xyz</a>"),                                   # dropped, not replaced by a space
    ("<a>x￾y￿</a>", "<a>xy</a>"),                                     # not only the control characters
    ("<a><![CDATA[x\x08y]]></a>", "<a><![CDATA[xy]]></a>"),                     # in CDATA too: as fatal there
    ("<a>\t\n\r ퟿�\U00010000</a>", None),                       # everything XML 1.0 allows stays
    ("<a>x&nbsp;y &copy; &eacute;</a>", "<a>x&#160;y &#169; &#233;</a>"),
    ("<a>&NotEqualTilde; &AMP;</a>", "<a>&#8770;&#824; &#38;</a>"),             # two code points; an HTML-only spelling
    ("<a>&amp; &lt; &gt; &quot; &apos;</a>", None),
    ("<a>&#65; &#x41; &#x10FFFF; &#9;</a>", None),
    ("<a>&#0; &#8; &#x1F; &#xD800; &#xFFFE; &#x110000; &#X41;</a>",
     "<a>&amp;#0; &amp;#8; &amp;#x1F; &amp;#xD800; &amp;#xFFFE; &amp;#x110000; &amp;#X41;</a>"),
    ("<a>A & B &foo; &nbsp R&D</a>", "<a>A &amp; B &amp;foo; &amp;nbsp R&amp;D</a>"),
    ("<a><![CDATA[A & B]]> & <![CDATA[C &nbsp; D]]> &nbsp;</a>", "<a><![CDATA[A & B]]> &amp; <![CDATA[C &nbsp; D]]> &#160;</a>"),
])
def test_each_repair_step(broken, repaired):
    result = collector._repair_xml(broken)
    assert result == (broken if repaired is None else repaired)
    ET.fromstring(result)       # and what comes out is well-formed


def test_text_comes_from_the_bytes_not_from_the_declaration():
    for declaration in (b'<?xml version="1.0" encoding="ISO-8859-1"?>', b"<?xml version='1.0' encoding='ISO-8859-1'?>"):
        # Bytes that are valid UTF-8 are UTF-8, whatever the declaration says; other bytes are read as declared.
        assert parse_feed(feed("<title>Café & Teh</title>".encode("utf-8"), declaration))[0].title == "Café & Teh"
        assert parse_feed(feed("<title>Café & Teh</title>".encode("latin-1"), declaration))[0].title == "Café & Teh"
    utf16 = ('<?xml version="1.0" encoding="UTF-16"?>' + feed("<title>Café & Teh</title>".encode()).decode()).encode("utf-16")
    assert parse_feed(utf16)[0].title == "Café & Teh"
    assert parse_feed(feed(b"<title>Cafe & Teh</title>").decode())[0].title == "Cafe & Teh"     # text is taken as it is
    # A declaration that names no codec, or one the bytes do not fit, is not fatal either.
    assert collector._decode(b'<?xml version="1.0" encoding="x-nope"?><a>Caf\xe9</a>').endswith("<a>Caf�</a>")
    assert collector._decode(b'<?xml version="1.0" encoding="US-ASCII"?><a>Caf\xe9</a>').endswith("<a>Caf�</a>")


def test_a_feed_that_parses_is_read_as_declared(monkeypatch):
    def refuse(payload):
        raise AssertionError("a feed that parses was decoded for repair")
    monkeypatch.setattr(collector, "_decode", refuse)
    declaration = b'<?xml version="1.0" encoding="ISO-8859-1"?>'
    assert parse_feed(feed("<title>Café</title>".encode("latin-1"), declaration))[0].title == "Café"
    # UTF-8 bytes under a Latin-1 declaration are a well-formed Latin-1 feed. What the parser makes of it is unchanged.
    assert parse_feed(feed("<title>Café</title>".encode("utf-8"), declaration))[0].title == "CafÃ©"


def test_only_a_page_that_starts_as_html_is_html():
    item = b"<item><title>Judul</title><link>https://news.example/a</link></item>"
    old_rss = (b'<?xml version="1.0"?>\n<!DOCTYPE rss PUBLIC "-//Netscape Communications//DTD RSS 0.91//EN" '
               b'"http://my.netscape.com/publish/formats/rss-0.91.dtd">\n<rss><channel>' + item + b"</channel></rss>")
    embedded = b"<rss><channel><description><![CDATA[<html><body>Kanal</body></html>]]></description>" + item + b"</channel></rss>"
    for payload in (old_rss, old_rss.split(b"\n", 1)[1], embedded):      # the second one starts with its DOCTYPE
        assert [a.title for a in parse_feed(payload)] == ["Judul"]
    for payload in (b"<!DOCTYPE  html><html></html>", b"<!doctype\nhtml>\n<html></html>", b"\r\n\t <html lang=\"id\"></html>"):
        with pytest.raises(ValueError, match="^respons HTML, bukan RSS$"):
            parse_feed(payload)


def test_content_type_is_cut_down_before_it_is_reported():
    def errors_for(headers):
        return collect("https://news.example/rss", fetch=lambda request, timeout=10: Response(b"<html></html>", headers),
                       retries=0, backoff=0)[1]
    hostile = "text/html\r\n::error::x\x1b[31m✓" + "A" * 200
    assert errors_for({"Content-Type": hostile}) == [
        "respons HTML, bukan RSS (content-type: " + ("text/html::error::x[31m" + "A" * 200)[:80] + ")"]
    for headers in ({}, {"Content-Type": None}, {"Content-Type": " \t "}):
        assert errors_for(headers) == ["respons HTML, bukan RSS"]
