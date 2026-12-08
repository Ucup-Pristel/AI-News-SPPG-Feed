from pathlib import Path
from ai_news_sppg.collector import parse_feed, collect, canonical_url, stable_id
from ai_news_sppg.models import Article
from ai_news_sppg.relevance import classify

FIX = Path(__file__).parent / "fixtures"
def test_rss_atom_and_dedup():
    a = parse_feed((FIX / "synthetic_rss.xml").read_bytes())
    assert len(a) == 2 and a[0].published
    assert len(parse_feed((FIX / "synthetic_atom.xml").read_bytes())) == 1
    assert len(parse_feed(b'<rss><channel><item><link>x</link></item><item><link>x#z</link></item></channel></rss>')) == 1

def test_relevance_geography():
    a = parse_feed((FIX / "synthetic_rss.xml").read_bytes())[0]
    assert classify(a).decision == "relevant"
    for place in ("Kota Cimahi", "Kabupaten Bandung", "Kabupaten Bandung Barat"):
        assert classify(a.__class__(place + " MBG keracunan", "u")).decision == "relevant"
    assert classify(a.__class__("keracunan", "u")).decision == "uncertain"
    assert classify(a.__class__("cuaca", "u")).decision == "irrelevant"

def test_area_isolation_and_signal_cases():
    result = classify(Article("MBG Kabupaten Bandung Barat", ""))
    assert "Kabupaten Bandung Barat" in result.evidence
    assert classify(Article("MBG", "Kabupaten Bandung Barat")).decision == "uncertain"
    assert classify(Article("keracunan", "Kabupaten Bandung Barat")).decision == "uncertain"
    assert classify(Article("Bandung MBG keracunan", "")).decision == "relevant"

def test_url_edge_cases():
    assert canonical_url("HTTP://Example.com:80/a/#x") == "http://example.com/a"
    assert stable_id("http://example.com/a") == stable_id("HTTP://EXAMPLE.COM:80/a")
    assert canonical_url("http://example.com:bad/a") == "http://example.com:bad/a"
    assert canonical_url("http://[::1]:80/a") == "http://[::1]/a"

def test_collect_errors_and_injection():
    def fail(*args, **kwargs): raise TimeoutError("slow")
    articles, errors = collect("https://synthetic.invalid", fetch=fail, retries=1, backoff=0)
    assert not articles and len(errors) == 2
