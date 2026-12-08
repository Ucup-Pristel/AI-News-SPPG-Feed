import json
from ai_news_sppg.exporter import export
from ai_news_sppg.storage import Store

def test_approved_synthetic_and_invalid_excluded(tmp_path):
    store = Store(str(tmp_path / 'x.sqlite3'))
    store.ingest({'title': 'legitimate report', 'url': 'https://news.example/a'}, 'antara-jabar')
    store.ingest({'title': 'fixture synthetic', 'url': 'https://news.example/b'}, 'antara-jabar')
    store.ingest({'title': 'legitimate', 'url': 'https://news.invalid/c'}, 'antara-jabar')
    for row in store.rows(): store.approve(row['id'])
    export(store, str(tmp_path / 'out.json'))
    assert [x['title'] for x in json.loads((tmp_path / 'out.json').read_text())['articles']] == ['legitimate report']
