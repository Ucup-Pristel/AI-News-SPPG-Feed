"""Validation and atomic publication of immutable public feed releases."""

import hashlib
import json
import os
import tempfile

from .collector import canonical_url
from .exporter import (
    CARD_KEYS, SCHEMA_VERSION, STATUSES, SUPPORT_KEYS, WIB,
    _day, _instant, _publisher, _rank, _text, render,
)


def _validate_source(source, publishers, links):
    fields = ("url", "source_url") if "source_url" in source else ("url",)
    if not all(_text(source[key]) for key in fields) or _publisher(source, publishers) != source["publisher"]:
        raise ValueError("unsafe URL or untrusted publisher")
    urls = {canonical_url(source[key]) for key in fields}
    if links & urls:
        raise ValueError("duplicate article")
    links.update(urls)


def validate(payload, publishers=None):
    """Validate the entire public contract, including secondary reports, before publication."""
    if (not isinstance(payload, dict) or set(payload) != {"schema_version", "generated_at", "articles"}
            or payload["schema_version"] != SCHEMA_VERSION):
        raise ValueError("invalid payload")
    generated = _instant(payload["generated_at"])
    articles = payload["articles"]
    if not isinstance(articles, list) or len(articles) > 5:
        raise ValueError("invalid articles")
    seen, links = set(), set()
    for card in articles:
        if not isinstance(card, dict) or set(card) != set(CARD_KEYS):
            raise ValueError("invalid card")
        if not all(_text(card[k]) for k in ("incident_id", "title", "publisher")) or card["status"] not in STATUSES:
            raise ValueError("invalid card types or status")
        if card["location"] is not None and not _text(card["location"]):
            raise ValueError("invalid location")
        if card["incident_id"] in seen:
            raise ValueError("duplicate incident")
        seen.add(card["incident_id"])
        _validate_source(card, publishers, links)
        previous = _instant(card["published"])
        if previous > generated:
            raise ValueError("future report")
        if not isinstance(card["supporting_sources"], list):
            raise ValueError("invalid supporting sources")
        for source in card["supporting_sources"]:
            if (not isinstance(source, dict) or set(source) != set(SUPPORT_KEYS)
                    or not all(_text(source[k]) for k in SUPPORT_KEYS)):
                raise ValueError("invalid supporting source")
            _validate_source(source, publishers, links)
            published = _instant(source["published"])
            if published > previous:
                raise ValueError("invalid supporting source order")
            previous = published
        if _instant(card["first_reported"]) != previous:
            raise ValueError("incorrect first report")
        if card["incident_date"] is not None and _day(card["incident_date"]) > previous.astimezone(WIB).date():
            raise ValueError("incident after first report")
    if articles != sorted(articles, key=_rank, reverse=True):
        raise ValueError("top5 ordering")


def _atomic(path, data):
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_release(output, publishers=None):
    """Read only content-addressed release paths and check both the bytes and their schema."""
    with open(os.path.join(output, "manifest.json"), encoding="utf-8") as handle:
        manifest = json.load(handle)
    if not isinstance(manifest, dict) or set(manifest) != {"release", "sha256"}:
        raise ValueError("invalid manifest")
    digest = manifest["sha256"]
    if (not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)
            or manifest["release"] != f"releases/{digest[:16]}/top5.json"):
        raise ValueError("invalid manifest")
    with open(os.path.join(output, manifest["release"]), "rb") as handle:
        data = handle.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("invalid release digest")
    payload = json.loads(data)
    validate(payload, publishers)
    return manifest, payload


def current_release(output, publishers=None):
    """Return (release_id, payload), or None if missing, obsolete or damaged."""
    try:
        manifest, payload = read_release(output, publishers)
        return manifest["sha256"][:16], payload
    except (OSError, ValueError, OverflowError):
        return None


def publish(store, output, as_of=None, days=None, dry_run=False, allowed=None, publishers=None):
    payload = render(store, as_of, days, allowed, publishers)
    validate(payload, publishers)
    root = os.path.abspath(output)
    current = current_release(root, publishers)
    # Avoid minting another release when only the generation time has changed.
    if current and current[1] != payload and current[1]["articles"] == payload["articles"]:
        return current[0]
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(data).hexdigest()
    rid = digest[:16]
    if dry_run:
        return rid
    manifest = {"release": f"releases/{rid}/top5.json", "sha256": digest}
    artifact = os.path.join(root, manifest["release"])
    os.makedirs(os.path.dirname(artifact), exist_ok=True)
    if not os.path.exists(artifact):
        _atomic(artifact, data)
    # Also check a newly written artifact before replacing the known-good manifest.
    with open(artifact, "rb") as handle:
        if handle.read() != data:
            raise ValueError(f"immutable release collision: {rid}")
    _atomic(os.path.join(root, "manifest.json"), json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode())
    return rid
