"""Plain-text state for the scheduled monitor.

GitHub Actions runners start empty, so the workflow keeps the article store in a git branch.
JSON Lines (one article per line, sorted by id) keeps those commits small and reviewable,
unlike a binary SQLite file. The SQLite database is rebuilt from this file at the start of a run.
"""

import json
import os
import tempfile
from datetime import date

from .storage import ARTICLE_COLUMNS

STATE_VERSION = 1
CLASS_COLUMNS = ("decision", "evidence", "error", "reasons", "created_at")
_JSON_TEXT = ("evidence_references", "supporting_sources", "evidence", "reasons")


def _decode(key, value):
    if key in _JSON_TEXT and isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _encode(key, value):
    return json.dumps(value) if key in _JSON_TEXT and isinstance(value, list) else value


def export_state(store, path):
    rows = store.db.execute(
        "SELECT a.*, c.decision AS c_decision, c.evidence AS c_evidence, c.error AS c_error, c.reasons AS c_reasons, "
        "c.created_at AS c_created_at FROM articles a LEFT JOIN classifications c ON c.article_id=a.id ORDER BY a.id"
    ).fetchall()
    lines = []
    for row in rows:
        keys = row.keys()
        article = {k: _decode(k, row[k]) for k in ARTICLE_COLUMNS if k in keys}
        classification = None
        if row["c_created_at"] is not None or row["c_decision"] is not None:
            classification = {k: _decode(k, row["c_" + k]) for k in CLASS_COLUMNS}
        lines.append(json.dumps({"v": STATE_VERSION, "article": article, "classification": classification},
                                ensure_ascii=False, sort_keys=True))
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("".join(line + "\n" for line in lines))
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
    return len(lines)


def import_state(store, path):
    count = 0
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                article = record["article"]
                if record.get("v") != STATE_VERSION or not isinstance(article, dict) or not article.get("id"):
                    raise ValueError("unsupported state record")
                # These columns were added to v1. An older snapshot omits them entirely.
                when = article.get("incident_date")
                if when is not None and (not isinstance(when, str) or date.fromisoformat(when).isoformat() != when):
                    raise ValueError("invalid incident_date")
                if article.get("withdrawn") not in (None, "1"):
                    raise ValueError("invalid withdrawn flag")
                for key in ("ai_fingerprint", "ai_verdict"):
                    if article.get(key) is not None and not isinstance(article[key], str):
                        raise ValueError(f"invalid {key}")
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError(f"{path}:{number}: {exc}") from exc
            cols = [k for k in ARTICLE_COLUMNS if k in article]
            store.db.execute(
                "INSERT OR REPLACE INTO articles (%s) VALUES (%s)" % (",".join(cols), ",".join("?" * len(cols))),
                tuple(_encode(k, article[k]) for k in cols))
            classification = record.get("classification")
            if isinstance(classification, dict):
                store.db.execute(
                    "INSERT OR REPLACE INTO classifications(article_id,decision,evidence,error,created_at,reasons) "
                    "VALUES(?,?,?,?,?,?)",
                    (article["id"], classification.get("decision"), _encode("evidence", classification.get("evidence")),
                     classification.get("error"), classification.get("created_at"),
                     _encode("reasons", classification.get("reasons"))))
            count += 1
    store.db.commit()
    return count
