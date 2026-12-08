import json
from datetime import datetime, timezone

from ai_news_sppg.collector import parse_feed
from ai_news_sppg.exporter import export
from ai_news_sppg.storage import Store


NOW = datetime(2026, 3, 10, tzinfo=timezone.utc)


def _row(store, title, url, published, **extra):
    decision = extra.pop('decision', 'relevant')
    evidence = extra.pop('evidence', [])
    data = {'title': title, 'url': url, 'published': published, **extra}
    aid = store.ingest(data, 'publisher')
    store.classify(aid, decision, evidence)
    return aid


def test_top5_json_card_and_support_policy(tmp_path):
    store = Store(str(tmp_path / 'news.sqlite3'))
    first = _row(store, 'incident old', 'https://news.example/old', '2026-03-08T00:00:00+00:00', incident_key='i', decision='relevant')
    newest = _row(store, 'incident new', 'https://news.example/new', '2026-03-09T00:00:00+00:00', incident_key='i', decision='relevant', evidence=['report'], publisher='News', source_url='https://source.example/new', image_url='https://img.example/a.jpg', image_provenance='rss_media', incident_status='confirmed')
    pending = _row(store, 'pending', 'https://news.example/pending', '2026-03-09T00:00:00+00:00', incident_key='i', decision='pending')
    irrelevant = _row(store, 'irrelevant', 'https://news.example/irrelevant', '2026-03-09T00:00:00+00:00', incident_key='i', decision='irrelevant')
    invalid = _row(store, 'invalid', 'https://bad.invalid/x', '2026-03-09T00:00:00+00:00', incident_key='i', decision='relevant')
    for row in store.rows(): store.approve(row['id'])
    store.reject(pending); store.reject(irrelevant)
    out = tmp_path / 'top5.json'
    export(store, str(out), top5=True, now=NOW)
    card = next(x for x in json.loads(out.read_text())['articles'] if x['id'] == newest)
    assert card['url'] == 'https://news.example/new'
    assert card['source_url'] == 'https://source.example/new'
    assert card['publisher'] == 'News'
    assert card['published'] == '2026-03-09T00:00:00+00:00'
    assert card['image_url'] == 'https://img.example/a.jpg'
    assert card['incident_status'] == 'confirmed'
    assert card['evidence'] == ['report']
    assert card['sppg_candidate'] is None
    assert [s['url'] for s in card['supporting_sources']] == ['https://news.example/old']
    assert all('pending' not in s['url'] and 'irrelevant' not in s['url'] and '.invalid' not in s['url'] for s in card['supporting_sources'])


def test_top5_no_image_is_null(tmp_path):
    store = Store(str(tmp_path / 'news.sqlite3'))
    row = _row(store, 'plain', 'https://news.example/plain', '2026-03-09T00:00:00+00:00', decision='relevant')
    store.approve(row)
    out = tmp_path / 'top5.json'; export(store, str(out), top5=True, now=NOW)
    assert json.loads(out.read_text())['articles'][0]['image_url'] is None

def test_unproven_or_unsafe_images_never_public(tmp_path):
    store = Store(str(tmp_path / 'news.sqlite3'))
    manual = _row(store, 'manual', 'https://news.example/manual', '2026-03-09T00:00:00+00:00', incident_key='m', decision='relevant', image_url='https://img.example/manual.jpg', image_provenance='manual')
    unsafe = _row(store, 'unsafe', 'https://news.example/unsafe', '2026-03-09T00:00:00+00:00', incident_key='u', decision='relevant', image_url='javascript:bad', image_provenance='rss_media')
    for row in store.rows(): store.approve(row['id'])
    out = tmp_path / 'top5.json'; export(store, str(out), top5=True, now=NOW)
    cards = {card['id']: card for card in json.loads(out.read_text())['articles']}
    assert cards[manual]['image_url'] is None
    assert cards[unsafe]['image_url'] is None

def test_storage_preserves_image_until_export(tmp_path):
    store = Store(str(tmp_path / 'news.sqlite3'))
    aid = store.ingest({'title': 'raw', 'url': 'https://news.example/raw', 'image_url': 'https://img.example/raw.jpg', 'image_provenance': 'manual'}, 'publisher')
    row = next(row for row in store.rows() if row['id'] == aid)
    assert row['image_url'] == 'https://img.example/raw.jpg'
    assert row['image_provenance'] == 'manual'


def test_rss_image_preference_and_safety():
    xml = b'''<rss><channel><item><title>x</title><link>https://news.example/x</link><pubDate>Mon, 09 Mar 2026 00:00:00 GMT</pubDate><media:thumbnail xmlns:media="urn" url="https://img.example/thumb.jpg"/><media:content xmlns:media="urn" url="https://img.example/content.jpg" type="image/jpeg"/><enclosure url="https://img.example/enc.jpg" type="image/jpeg"/></item><item><title>y</title><link>https://news.example/y</link><media:content xmlns:media="urn" url="javascript:bad" type="image/jpeg"/><enclosure url="https://img.example/nope" type="text/html"/></item></channel></rss>'''
    rows = parse_feed(xml, 'publisher')
    assert rows[0].image_url == 'https://img.example/thumb.jpg'
    assert rows[1].image_url is None

def test_supporting_sources_reject_fixture_source_destinations(tmp_path):
    records = [
        {"id": "main", "incident_key": "incident", "decision": "relevant", "approved": True, "published": "2026-01-01", "title": "Real incident", "url": "https://news.example/real", "source_url": "https://news.example/real"},
        {"id": "good-support", "incident_key": "incident", "decision": "relevant", "approved": True, "published": "2026-01-01", "title": "Independent report", "url": "https://news.example/support", "source_url": "https://news.example/support"},
        {"id": "fixture-support", "incident_key": "incident", "decision": "relevant", "approved": True, "published": "2026-01-01", "title": "Fixture test report", "url": "https://news.example/support-2", "source_url": "https://news.example/support-2"},
        {"id": "invalid-support", "incident_key": "incident", "decision": "relevant", "approved": True, "published": "2026-01-01", "title": "Other report", "url": "https://news.example/support-3", "source_url": "https://fixture.invalid/report"},
    ]
    class Rows:
        def rows(self, approved_only=True, **kwargs):
            return records

    path = tmp_path / "preview.json"
    export(Rows(), path, top5=True)
    preview = json.loads(path.read_text())
    assert [source["url"] for source in preview["articles"][0]["supporting_sources"]] == ["https://news.example/support"]
