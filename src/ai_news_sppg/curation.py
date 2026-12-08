"""No-fetch manual metadata curation."""

import json
from datetime import datetime
from urllib.parse import urlparse

REQUIRED = ("title", "source_url", "publisher", "publication_timestamp",
            "discovery_provenance", "evidence_references")
BAD = (".invalid", "synthetic", "test")

def _safe_image(value):
    if value is None:
        return None
    parsed = urlparse(str(value))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or any(x in str(value).lower() for x in BAD):
        raise ValueError("unsafe image URL")
    return str(value)


def load(path):
    with open(path, encoding="utf-8") as handle:
        rows = json.load(handle)
    if not isinstance(rows, list):
        raise ValueError("curation file must contain JSON list")
    out = []
    for row in rows:
        if not isinstance(row, dict) or any(not row.get(key) for key in REQUIRED):
            raise ValueError("missing curation field")
        url = row["source_url"]
        if urlparse(url).scheme != "https" or any(value in url.lower() for value in BAD):
            raise ValueError("unsafe source URL")
        try:
            dt = datetime.fromisoformat(row["publication_timestamp"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("invalid publication timestamp") from exc
        if dt.tzinfo is None:
            raise ValueError("publication timestamp must be timezone-aware")
        evidence = row["evidence_references"]
        if not isinstance(evidence, list) or not any(
            "mbg" in str(item).lower() and ("suspect" in str(item).lower() or "poison" in str(item).lower())
            for item in evidence
        ):
            raise ValueError("curation evidence must explicitly indicate suspected MBG poisoning")
        out.append({"title": row["title"], "url": url, "source_url": url,
                    "publisher": row["publisher"], "image_url": _safe_image(row.get("image_url")) if row.get("image_provenance") == "rss_media" else None,
                    "image_provenance": row.get("image_provenance"),
                    "source_id": row.get("source_id", row["publisher"]),
                    "published": dt.isoformat(), "incident_key": row.get("incident_key"),
                    "incident_status": row.get("incident_status", "under_investigation"),
                    "discovery_method": "manual_curation",
                    "discovery_query": row["discovery_provenance"],
                    "evidence_references": evidence})
    return out
