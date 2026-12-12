#!/usr/bin/env bash
# One monitor cycle: load state, fetch and screen news, publish a release if the cards changed,
# save state, and build the GitHub Pages directory.
#   scripts/run-monitor.sh STATE_DIR SITE_OUT
set -euo pipefail
state="$(cd "${1:?state dir}" && pwd)"
mkdir -p "${2:?site output}"
site_out="$(cd "$2" && pwd)"
cd "$(dirname "$0")/.."
export PYTHONPATH="${PYTHONPATH:-src}"
py="${PYTHON:-python3}"
sources="${SOURCES:-config/sources.json}"
blocklist="${BLOCKLIST:-config/blocklist.json}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
db="$work/work.sqlite3"

"$py" -m ai_news_sppg doctor --sources "$sources" --blocklist "$blocklist" --db "$db"
if [ -s "$state/articles.jsonl" ]; then
  "$py" -m ai_news_sppg state-import --db "$db" --input "$state/articles.jsonl"
fi
"$py" -m ai_news_sppg monitor --live --sources "$sources" --blocklist "$blocklist" --db "$db" \
  --status-output "$work/status.json" --audit-output "$work/audit.json" > "$work/monitor.log"
"$py" - "$work/status.json" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
c = s["counts"]
print(f"Ditemukan {c['found']} item; relevan {c['relevant']}, ragu {c['uncertain']}, tidak relevan {c['irrelevant']}; baru {c['new']}.")
for src in s["sources"]:
    print(f"  {src['id']}: {'ok' if src['ok'] else 'GAGAL'}, {src['items']} item, {src['failed_requests']}/{src['requests']} request gagal")
PY
mkdir -p "$state/site"
"$py" -m ai_news_sppg publish --db "$db" --output "$state/site" --blocklist "$blocklist"
"$py" -m ai_news_sppg state-export --db "$db" --output "$state/articles.jsonl"
"$py" -m ai_news_sppg stage --input "$state/site" --output "$site_out"
cp "$work/status.json" "$site_out/status.json"
cp "$work/audit.json" "$site_out/audit.json"
