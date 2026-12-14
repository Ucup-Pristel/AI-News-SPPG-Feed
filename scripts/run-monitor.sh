#!/usr/bin/env bash
# A single cycle is the Actions default. Pass --observe only for a local dry run.
set -euo pipefail
export PYTHONPATH="$(cd "$(dirname "$0")/../src" && pwd)"
exec "${PYTHON:-python3}" -m ai_news_sppg.cycle "$@"
