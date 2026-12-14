"""Offline, binary regression check for relevance.classify. No collection or publication.

Run from the repository root with PYTHONPATH=src python scripts/benchmark.py.
Only 'relevant' counts as a predicted incident. A withheld item ('uncertain'
or 'irrelevant') is a false negative if the reference label is 'incident'.
"""

import json
from pathlib import Path

from ai_news_sppg.models import Article
from ai_news_sppg.privacy import safe_article
from ai_news_sppg.relevance import classify, strict_fallback

FIXTURE = Path(__file__).resolve().parents[1] / "tests/fixtures/relevance_cases.json"
CRITICAL = {"ambiguous", "outside", "tag", "denial"}
LABELS = CRITICAL | {"incident", "prevention", "other"}
MIN_PRECISION = 0.95
MIN_RECALL = 0.85


def predict(case, *, fallback=False):
    if case["label"] not in LABELS:
        raise ValueError(f"Unknown label in {case['id']}")
    # No real article URL, publisher, historical decisions or search queries.
    # Only listing tests vary the path, which the index-page guard needs.
    url = "https://fixture.invalid" + case.get("path", "/berita/10001")
    article = Article(case["title"], url, case.get("snippet", ""))
    if fallback:
        screened = safe_article(article)
        decision = "relevant" if screened and strict_fallback(screened) else "uncertain"
        return case["id"], case["label"], decision
    return case["id"], case["label"], classify(article).decision


def score(predictions):
    tp = fp = tn = fn = 0
    for _, label, decision in predictions:
        if decision == "relevant":
            if label == "incident":
                tp += 1
            else:
                fp += 1
        elif label == "incident":
            fn += 1
        else:
            tn += 1
    return {
        "n": tp + fp + tn + fn,
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / (tp + fn) if tp + fn else 0.0,
    }


def evaluate(cases, *, fallback=False):
    feed = [predict(case, fallback=fallback) for case in cases["feed"]]
    synthetic = [predict(case, fallback=fallback) for case in cases["synthetic"]]
    predictions = feed + synthetic
    overall = score(predictions)
    leaks = [key for key, label, decision in predictions if label in CRITICAL and decision == "relevant"]
    errors = [
        {"id": key, "label": label, "decision": decision}
        for key, label, decision in predictions if (label == "incident") != (decision == "relevant")
    ]
    passed = (
        overall["n"] >= 100 and overall["precision"] >= MIN_PRECISION
        and overall["recall"] >= MIN_RECALL and not leaks
    )
    return {
        "feed": score(feed), "synthetic": score(synthetic), "overall": overall,
        "critical_leaks": leaks, "errors": errors, "passed": passed,
    }


def main():
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    baseline = evaluate(cases)
    fallback = evaluate(cases, fallback=True)
    passed = baseline["passed"] and fallback["passed"]
    print(json.dumps({
        "scope": "Offline metadata only. Excludes discovery, publisher routes and Gemini. No live accuracy estimate.",
        **baseline, "fallback": fallback, "passed": passed,
    }, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
