import json

import pytest

from ai_news_sppg.sources import load_sources


SOURCE = {"id": "x", "publisher": "X", "url": "https://x.test"}


@pytest.mark.parametrize("config", [SOURCE, [SOURCE], {"sources": [SOURCE]}])
def test_load_sources_accepts_shapes(tmp_path, config):
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(config))
    assert load_sources(path)[0].id == "x"


@pytest.mark.parametrize("config", [["bad"], {"wrong": []}, 1, {"sources": "bad"}, []])
def test_load_sources_rejects_invalid_shapes(tmp_path, config):
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(config))
    with pytest.raises(ValueError, match="source config"):
        load_sources(path)
