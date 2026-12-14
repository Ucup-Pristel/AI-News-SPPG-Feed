import json
from datetime import datetime, timezone

from ai_news_sppg.collector import parse_feed
from ai_news_sppg.exporter import export
from ai_news_sppg.storage import Store
from ai_news_sppg.publish import render, validate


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
    _row(store, 'incident old', 'https://news.example/old', '2026-03-08T00:00:00+00:00', incident_key='i', decision='relevant')
    _row(store, 'incident new', 'https://news.example/new', '2026-03-09T00:00:00+00:00', incident_key='i', decision='relevant', evidence=['report'], publisher='News', source_url='https://source.example/new', image_url='https://img.example/a.jpg', image_provenance='rss_media', incident_status='confirmed')
    pending = _row(store, 'pending', 'https://news.example/pending', '2026-03-09T00:00:00+00:00', incident_key='i', decision='pending')
    irrelevant = _row(store, 'irrelevant', 'https://news.example/irrelevant', '2026-03-09T00:00:00+00:00', incident_key='i', decision='irrelevant')
    _row(store, 'invalid', 'https://bad.invalid/x', '2026-03-09T00:00:00+00:00', incident_key='i', decision='relevant')
    for row in store.rows():
        store.approve(row['id'])
    store.reject(pending)
    store.reject(irrelevant)
    out = tmp_path / 'top5.json'
    export(store, str(out), top5=True, now=NOW)
    payload = json.loads(out.read_text())
    assert payload == render(store, NOW)
    validate(payload)
    assert payload['schema_version'] == '1.2'
    assert payload['articles'] == [{
        'incident_id': 'i', 'title': 'incident new',
        'url': 'https://news.example/new', 'source_url': 'https://source.example/new',
        'publisher': 'News', 'published': '2026-03-09T00:00:00+00:00',
        'incident_date': None, 'first_reported': '2026-03-08T00:00:00+00:00',
        'location': None, 'status': 'reported',
        'supporting_sources': [{'url': 'https://news.example/old', 'publisher': 'news.example',
                                'published': '2026-03-08T00:00:00+00:00'}],
    }]
    store.close()


def test_unrelated_reports_keep_their_ids_and_have_no_shared_sources(tmp_path):
    store = Store(str(tmp_path / 'news.sqlite3'))
    for title in ['first', 'second']:
        aid = _row(store, title, 'https://news.example/' + title, '2026-03-09T00:00:00+00:00')
        store.approve(aid)
    cards = render(store, NOW)['articles']
    assert {card['incident_id'] for card in cards} == {r['id'] for r in store.rows()}
    assert all(not card['supporting_sources'] for card in cards)
    store.close()


def test_storage_preserves_image_until_export(tmp_path):
    store = Store(str(tmp_path / 'news.sqlite3'))
    aid = store.ingest({'title': 'raw', 'url': 'https://news.example/raw', 'image_url': 'https://img.example/raw.jpg', 'image_provenance': 'manual'}, 'publisher')
    row = next(row for row in store.rows() if row['id'] == aid)
    assert row['image_url'] == 'https://img.example/raw.jpg'
    assert row['image_provenance'] == 'manual'
    store.close()


def test_rss_image_preference_and_safety():
    xml = b'''<rss><channel><item><title>x</title><link>https://news.example/x</link><pubDate>Mon, 09 Mar 2026 00:00:00 GMT</pubDate><media:thumbnail xmlns:media="urn" url="https://img.example/thumb.jpg"/><media:content xmlns:media="urn" url="https://img.example/content.jpg" type="image/jpeg"/><enclosure url="https://img.example/enc.jpg" type="image/jpeg"/></item><item><title>y</title><link>https://news.example/y</link><media:content xmlns:media="urn" url="javascript:bad" type="image/jpeg"/><enclosure url="https://img.example/nope" type="text/html"/></item></channel></rss>'''
    rows = parse_feed(xml, 'publisher')
    assert rows[0].image_url == 'https://img.example/thumb.jpg'
    assert rows[1].image_url is None


def test_supporting_sources_reject_fixture_source_destinations(tmp_path):
    store = Store(str(tmp_path / 'news.sqlite3'))
    for title, url, source in [
        ('Real incident', 'https://news.example/real', 'https://news.example/real'),
        ('Independent report', 'https://news.example/support', 'https://news.example/support'),
        ('Fixture test report', 'https://news.example/support-2', 'https://news.example/support-2'),
        ('Other report', 'https://news.example/support-3', 'https://bad.invalid/report'),
    ]:
        published = '2026-01-02T00:00:00Z' if url.endswith('/real') else '2026-01-01T00:00:00Z'
        aid = _row(store, title, url, published, incident_key='incident', source_url=source)
        store.approve(aid)
    path = tmp_path / "preview.json"
    export(store, path, top5=True, now=NOW)
    preview = json.loads(path.read_text())
    assert [source["url"] for source in preview["articles"][0]["supporting_sources"]] == ["https://news.example/support"]
    store.close()
