# AI-News-SPPG

Offline-first local SQLite news intake. Publish creates local static releases only; no deployment, workflow, or scheduler enabled.

## Install
Requires Python 3.12+, `uv`, no network. Run `uv sync --offline`, or `pip install -e . --no-index` in existing environment.

## Offline demo
```sh
uv run python -m ai_news_sppg run --offline-fixture tests/fixtures/synthetic_rss.xml --db demo.sqlite3 --output demo.json
uv run python -m ai_news_sppg stats --db demo.sqlite3
uv run python -m ai_news_sppg approve ID_FROM_STATS_OR_DB --db demo.sqlite3
uv run python -m ai_news_sppg export --db demo.sqlite3 --output demo.json
```

Commands: `run`, `export`, `publish`, `top5`, `stats`, `approve ID`, `reject ID`, `backfill`, and `discover`. `publish` accepts `--db`, `--output`, optional `--as-of`, `--days`, and `--dry-run`; it writes no external service. `--dry-run` writes nothing. Invalid arguments return nonzero.

## Local release
## GitHub Pages staging
Publish, then stage only public artifacts: `uv run python -m ai_news_sppg publish --db data/news.sqlite3 --output /tmp/release` and `uv run python -m ai_news_sppg stage --input /tmp/release --output /tmp/opencode/s07-pages`. Copy staging output manually through GitHub UI or file copy to separate Pages repository/branch. No push/deploy/scheduler. Manifest rollback keeps immutable releases.
```sh
uv run python -m ai_news_sppg publish --db demo.sqlite3 --output site
sha256sum site/releases/*/top5.json site/manifest.json
```
Layout: `site/manifest.json` points to immutable `site/releases/<id>/top5.json`. Frontend caches manifest briefly, then caches release by ID indefinitely. Rollback replaces manifest with prior known-good pointer; old releases remain available. GitHub Pages fits public static cards. Use private R2 or private repository for restricted distribution. No deploy, workflow, or scheduler is enabled.

## Rolling Top 5
`top5` exports five newest approved, relevant articles published within 365 days. Cutoff inclusive. Use `--days N`, `--as-of ISO-8601`, or `export --top5`. Ranking uses publication timestamp. Same non-null `incident_key` keeps newest only; null/different keys stay separate. No records deleted. Default output: `approved.json`.

Top5 JSON card contract: `url` and `source_url` are clickable external publisher destinations (`target="_blank"`, `rel="noopener"`); no internal TPBW page. `image_url: null` uses frontend fallback. Aggregator/citation metadata only; never re-use article body.

```sh
uv run python -m ai_news_sppg top5 --db demo.sqlite3 --output top5.json --as-of 2026-01-01T00:00:00+00:00
uv run python -m ai_news_sppg export --db demo.sqlite3 --top5 --output top5.json
```

Offline backfill replays only caller-supplied captured/permitted feed data. It cannot verify local-file provenance or discover a full historic archive. Live monitoring remains separate. No fabricated historic discovery:
```sh
uv run python -m ai_news_sppg backfill --db demo.sqlite3 --offline-fixture tests/fixtures/synthetic_rss.xml
```

## Config
CLI reads process environment, not `.env` files. `SPPG_DB` defaults `sppg.sqlite3`; `SPPG_OUTPUT` defaults `approved.json`; `LLM_PROVIDER` optional. Missing credentials, unavailable provider, invalid JSON deterministically fall back local. No credentials needed offline.

## Manual curation
`curate` validates official metadata only; it never approves or exports. Review explicitly, then export:
```sh
uv run python -m ai_news_sppg curate --file examples/cimahi_mbg_2026_curation.json --db curation.sqlite3
uv run python -m ai_news_sppg approve ARTICLE_ID --db curation.sqlite3
uv run python -m ai_news_sppg top5 --db curation.sqlite3 --output top5.json
```
Evidence records suspected MBG poisoning, not confirmed causation or liability. Metadata may be reused for review, not copied article body; human confirmation remains required.

## JSON contract
Output: `{"schema_version": "1.0", "generated_at": ISO-8601, "articles": [...]}`. Article fields: `id`, `title`, `url`, `source_url`, `evidence`, `incident_status`, `sppg_candidate`, `sppg_candidate_id`, `latitude`, `longitude`. Candidate ID and coordinates may be JSON `null`. Pending/rejected excluded; explicit approval included. Output writes atomically.

## Safety, limits, integration
Evidence and collection errors stay in SQLite; existing records survive failures. Human approval required. Fixtures synthetic only. Parser supports RSS/Atom; classifier heuristic, not fact verification. Map approved `sppg_candidate_id` to trusted TPBW static snapshot with version/provenance; validate IDs and coordinates; never infer identity from name alone.

## Source policy and live collection
ANTARA RSS intake stores metadata only: pubDate, title, link, publisher/source ID, and bounded HTML-stripped summary. No full article fetch. Relevance filters screen relevance only; human approval remains required. Tests never call live hosts; captured metadata fixtures only. Synthetic/test-only records and `.invalid` URLs never enter public export, even after approval.

Discovery is metadata-only and never auto-approves or exports records. Use an enabled temporary source JSON with `id: "antara-search"`, `access_type: "search"`, and `url`; pass it with `--sources`. Exact command:
```sh
uv run python -m ai_news_sppg discover --live --source antara-search --query 'keracunan MBG Cimahi' --pages 2 --days 365 --db discovery.sqlite3 --sources sources.json
```
Output reports found, stored, skipped dates, irrelevant, uncertain, and bounded fetch error counts. Provenance stores method, query, listing URL, and observation time. Relevant and uncertain rows remain pending until manual approval; export only includes explicitly approved rows. Publisher/search results may omit articles, dates, or stable URLs and do not establish truth.

Future GitHub Actions may test pinned fixtures and upload artifacts. No scheduled workflow, crawl, credentials, or push is enabled.
Public cards expose images only when publisher-provided RSS media has permitted `http(s)` provenance. Manually curated cards default to no image (`null`).
R2 manual fallback: build with `uv build --offline`, stage `site/`, upload `releases/<id>/top5.json` first, verify SHA-256, then upload `manifest.json` last with `no-cache, must-revalidate`; cache release IDs long-term. Keep prior manifest for rollback. On failure, restore prior manifest and retry; never delete releases or purge immutable release cache.
