import json
from ai_news_sppg.exporter import export
from ai_news_sppg.storage import Store

def test_database_idempotency_approval_and_contract(tmp_path):
    store = Store(tmp_path / 'state.sqlite3')
    source = store.source('synthetic', 'offline://synthetic')
    article = {'title': 'Synthetic', 'url': 'https://example.test/a', 'evidence': ['fixture']}
    article_id = store.ingest(article, source)
    assert store.ingest(article, source) == article_id
    assert len(store.rows()) == 1
    store.classify(article_id, 'uncertain', error='provider unavailable')
    store.collection_error('offline://broken', 'timeout')
    assert store.rows()[0]['error'] == 'provider unavailable'
    assert export(store, tmp_path / 'approved.json') is None
    payload = json.loads((tmp_path / 'approved.json').read_text())
    assert payload['schema_version'] == '1.0'
    assert payload['articles'] == []
    store.approve(article_id)
    export(store, tmp_path / 'approved.json')
    item = json.loads((tmp_path / 'approved.json').read_text())['articles'][0]
    assert item['id'] == article_id
    assert not {'sppg_candidate_id', 'latitude', 'longitude', 'image_url'} & item.keys()
    store.close()
