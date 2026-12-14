"""All HTTP responses use synthetic fixtures. Never access the network."""

import json
from dataclasses import replace
from unittest.mock import Mock

import pytest

from ai_news_sppg import gemini
from ai_news_sppg.models import Article
from ai_news_sppg.privacy import safe_article

TITLE = "Puluhan Siswa di Kota Cimahi Diduga Keracunan MBG"
URL = "https://news.example/read/2026/09/15/144112478/puluhan-siswa-keracunan-mbg"
ARTICLE = Article(TITLE, URL, "Korban mengalami mual dan muntah.")


def reply(text, finish="STOP"):
    return json.dumps({
        "candidates": [{"finishReason": finish, "content": {"parts": [{"text": text}]}}],
        "usageMetadata": {"promptTokenCount": 74, "candidatesTokenCount": 22, "totalTokenCount": 96},
    }).encode()


@pytest.fixture
def http(monkeypatch):
    connection = Mock()
    response = connection.return_value.getresponse.return_value
    response.status = 200
    response.read.return_value = reply(json.dumps({"decision": "relevant", "evidence": [TITLE]}))
    monkeypatch.setenv("GEMINI_API_KEY", "offline-dummy")
    monkeypatch.setattr(gemini, "HTTPSConnection", connection)
    monkeypatch.setattr(gemini.time, "sleep", Mock())
    return connection


def test_bounded_request_contains_only_screened_text(http):
    ai = gemini.Gemini()
    article = replace(ARTICLE, publisher="Example Media", summary="Kata Budi Santoso, korban mengalami mual.")
    assert ai.classify(article) == "relevant"
    http.assert_called_once_with("generativelanguage.googleapis.com", timeout=10)
    method, url, body, headers = http.return_value.request.call_args.args
    assert (method, url) == ("POST", "/v1beta/models/gemini-3.5-flash-lite:generateContent")
    assert headers["x-goog-api-key"] == "offline-dummy"
    request = json.loads(body)
    config = request["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert config["responseJsonSchema"]["additionalProperties"] is False
    assert "untrusted" in request["systemInstruction"]["parts"][0]["text"]
    assert json.loads(request["contents"][0]["parts"][0]["text"]) == {
        "title": TITLE, "excerpt": "Kata …, korban mengalami mual."}
    assert not any(value in body for value in (b"offline-dummy", b"Budi", b"Santoso", b".example", b"Example Media"))
    assert {k: ai.stats[k] for k in ["successes", "requests", "errors", "total_tokens"]} == {
        "successes": 1, "requests": 1, "errors": 0, "total_tokens": 96}
    http.return_value.close.assert_called_once()


@pytest.mark.parametrize("decision", ["uncertain", "irrelevant", "denial"])
def test_veto_must_be_supported_by_a_quote(http, decision):
    http.return_value.getresponse.return_value.read.return_value = reply(json.dumps({
        "decision": decision, "evidence": ["bukan akibat MBG"]}))
    ai = gemini.Gemini()
    assert ai.classify(replace(ARTICLE, summary="Kata Dinkes, bukan akibat MBG.")) == decision


@pytest.mark.parametrize("payload", [
    b"broken", b"null", b"[]", b"{}", b'{"candidates":[null]}', b"x" * (gemini.MAX_RESPONSE + 1),
    reply("not json"), reply('{"decision":"relevant"}'), reply('{"decision":"yes","evidence":["MBG"]}'),
    reply('{"decision":"relevant","evidence":["MBG"]}'), reply('{"decision":"relevant","evidence":[]}'),
    reply('{"decision":"denial","evidence":["palsu"]}'), reply('{"decision":"irrelevant","evidence":[1]}'),
    reply('{"decision":"uncertain","evidence":["MBG"],"extra":1}'),
    reply('{"decision":"denial","decision":"uncertain","evidence":["MBG"]}'),
    reply('{"decision":"uncertain","evidence":["MBG"]}', "MAX_TOKENS"),
    reply('{"decision":"uncertain","evidence":["MBG"]}', "SAFETY"),
])
def test_rejects_invalid_or_ungrounded_output(http, payload):
    http.return_value.getresponse.return_value.read.return_value = payload
    ai = gemini.Gemini()
    assert ai.classify(ARTICLE) is None
    assert ai.stats["errors"] == 1
    assert ai.stats["successes"] == 0


@pytest.mark.parametrize("status", [302, 400, 401, 403, 404, 429, 503])
def test_failure_stops_requests_without_logging(http, status, capsys, caplog):
    response = http.return_value.getresponse.return_value
    response.status = status
    response.read.return_value = b"private diagnostics"
    ai = gemini.Gemini()
    assert ai.classify(ARTICLE) is None and ai.classify(ARTICLE) is None
    assert http.call_count == 1 and ai.stats["available"] is False
    assert ai.stats["rate_limited"] == int(status == 429)
    response.read.assert_not_called()
    assert capsys.readouterr() == ("", "") and not caplog.text
    assert not any(s in json.dumps(ai.stats) for s in ("private", "offline-dummy", TITLE))


def test_timeout_never_echoes_provider_error(http, capsys, caplog):
    http.return_value.request.side_effect = TimeoutError("private diagnostics offline-dummy")
    ai = gemini.Gemini()
    assert ai.classify(ARTICLE) is None and ai.classify(ARTICLE) is None
    assert http.call_count == 1 and ai.stats["available"] is False
    assert capsys.readouterr() == ("", "") and not caplog.text
    assert "private" not in repr(ai.stats)


def test_no_key_no_requests(http, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    ai = gemini.Gemini()
    assert ai.classify(ARTICLE) is None and ai.stats["available"] is False
    http.assert_not_called()


def test_per_run_budget_and_spacing(http, monkeypatch):
    monkeypatch.setattr(gemini.time, "monotonic", lambda: 500)
    ai = gemini.Gemini()
    for _ in range(8):
        assert ai.classify(ARTICLE) == "relevant"
    assert ai.classify(ARTICLE) is None and ai.stats["capped"] == 1
    assert http.call_count == ai.stats["requests"] == 8
    assert [call.args for call in gemini.time.sleep.call_args_list] == [(6,)] * 7


def test_cache_key_ignores_spacing_but_changes_with_evidence_and_version(monkeypatch):
    key = gemini.fingerprint(ARTICLE)
    assert key == gemini.fingerprint(replace(ARTICLE, title="  " + TITLE.upper(), url="https://other.example/"))
    assert key != gemini.fingerprint(replace(ARTICLE, summary="Bukan akibat MBG"))
    monkeypatch.setattr(gemini, "VERSION", 2)
    assert key != gemini.fingerprint(ARTICLE)


@pytest.mark.parametrize("unsafe", [
    replace(ARTICLE, title="Sari korban keracunan MBG di Cimahi"),
    replace(ARTICLE, title="Siswa Budi Santoso di Bandung Keracunan MBG"),
    replace(ARTICLE, title="A (11), korban keracunan MBG di Cimahi"),
    replace(ARTICLE, title="Korban berinisial AB di Cimahi"),
    replace(ARTICLE, title=TITLE + " 0812-0000-1234"),
    replace(ARTICLE, url="https://news.example/korban-budi-keracunan"),
    replace(ARTICLE, url="https://news.example/korban%2Dbernama%2DBudi"),
    replace(ARTICLE, url="https://news.example/siswa_nama_rina"),
    replace(ARTICLE, url="https://news.example/nik-0000000000000000"),
    replace(ARTICLE, url="https://user@news.example/x"),
])
def test_identifiable_titles_and_slugs_never_sent(http, unsafe):
    assert safe_article(unsafe) is None
    assert gemini.Gemini().classify(unsafe) is None
    http.assert_not_called()


@pytest.mark.parametrize("detail", [
    "nama anak Budi", "berusia 11 tahun", "RT 02 RW 03", "Alamat Jl. Mawar 3", "anak kelas 3",
    "NIK 0000000000000000", "0855-0000-0000", "test@example.org", "WA +62 855 0000 0000",
])
def test_private_excerpts_are_dropped(detail):
    article = safe_article(replace(ARTICLE, summary=detail, url=URL + "?utm_source=x&email=x#raw"))
    assert article.url == URL and article.title == TITLE and not article.summary


def test_preserve_public_evidence_and_dates_without_accidental_names():
    excerpt = "Pada 12 September 2026, 30 siswa SDN 2 di Padalarang mual usai santap MBG."
    article = safe_article(replace(ARTICLE, summary=excerpt + " ujar budi santoso."))
    assert article.summary.startswith(excerpt) and "budi" not in article.summary
    assert safe_article(article) == article


def test_mixed_private_excerpt_cannot_erase_a_denial_or_turn_a_dateline_into_evidence():
    from ai_news_sppg.relevance import classify

    article = safe_article(replace(ARTICLE, summary="NIK 0000000000000000. Dinkes: Bukan akibat MBG."))
    assert "Bukan akibat MBG" in article.summary
    assert "0000" not in article.summary and safe_article(article) == article
    assert classify(article).decision == "uncertain"
    article = safe_article(replace(ARTICLE, title="Puluhan Siswa Keracunan MBG",
                                   summary="Bandung, KABAR.example - Korban dirawat."))
    assert "Bandung" not in article.summary and classify(article).decision != "relevant"


def test_no_approval_from_torn_or_series_of_unsupported_quotes(http):
    http.return_value.getresponse.return_value.read.return_value = reply(json.dumps({
        "decision": "relevant", "evidence": [TITLE]}))
    assert gemini.Gemini().classify(replace(ARTICLE, summary="Bukan akibat MBG.")) is None
