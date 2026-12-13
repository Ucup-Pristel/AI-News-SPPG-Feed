#!/usr/bin/env bash
# Keep monitor state in its own branch, checked out as a git worktree.
#   scripts/state-branch.sh checkout DIR   check out the state branch into DIR (orphan branch on first run)
#   scripts/state-branch.sh commit DIR     commit DIR and push it to the state branch, if anything changed
set -euo pipefail
action="${1:?checkout|commit}"
dir="${2:?directory}"
branch="${STATE_BRANCH:-data}"
remote="${STATE_REMOTE:-origin}"

case "$action" in
  checkout)
    if git ls-remote --exit-code --heads "$remote" "$branch" >/dev/null 2>&1; then
      git fetch --quiet --no-tags --depth=1 "$remote" "+refs/heads/$branch:refs/remotes/$remote/$branch"
      git worktree add --quiet --detach "$dir" "$remote/$branch"
    else
      echo "Branch $branch belum ada; membuat branch state baru."
      git worktree add --quiet --detach "$dir"
      git -C "$dir" checkout --quiet --orphan "$branch"
      git -C "$dir" rm -rf --quiet --ignore-unmatch .
      git -C "$dir" clean -fdxq
    fi
    if [ ! -f "$dir/README.md" ]; then
      cat > "$dir/README.md" <<'MD'
# State monitor AI-News SPPG

Branch ini ditulis otomatis oleh workflow `Monitor berita MBG Bandung Raya`. Jangan diedit manual.

- `articles.jsonl`: satu artikel per baris (metadata, ringkasan pendek, hasil klasifikasi, status review).
- `site/`: rilis feed immutable (`releases/<id>/top5.json`) dan `manifest.json` yang dilayani GitHub Pages.

Untuk menyembunyikan artikel dari feed publik, tambahkan URL atau id-nya ke `config/blocklist.json` di branch `main`.
MD
    fi
    ;;
  commit)
    git -C "$dir" add -A
    if git -C "$dir" diff --cached --quiet; then
      echo "State tidak berubah; tidak ada commit."
      exit 0
    fi
    git -C "$dir" -c user.name="github-actions[bot]" \
      -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
      commit --quiet -m "data: perbarui state monitor ($(date -u +%Y-%m-%dT%H:%MZ))"
    git -C "$dir" push --quiet "$remote" "HEAD:refs/heads/$branch"
    echo "State disimpan ke branch $branch."
    ;;
  *)
    echo "usage: $0 checkout|commit DIR" >&2
    exit 2
    ;;
esac
