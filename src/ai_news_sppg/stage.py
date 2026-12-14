"""Stage the current validated feed and a text-only Indonesian reader for GitHub Pages."""

import os
import shutil
import tempfile

from .publish import read_release

# Insert third-party text through textContent only. A stale manifest must never resurrect a removed card.
INDEX = r'''<!doctype html>
<html lang="id"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Laporan MBG Bandung Raya</title>
<style>
body { max-width: 44rem; margin: auto; padding: 2rem 1rem; color: #183347; font: 1rem/1.55 system-ui, sans-serif }
h1 { line-height: 1.2 } ol { padding-left: 1.5rem } li { padding: 1rem 0; border-bottom: 1px solid #d8e0e5 }
a { color: #005b64; font-weight: 600 } p { margin: .35rem 0 }
</style></head>
<body><main><h1>Laporan MBG Bandung Raya</h1>
<p>Laporan media tentang dugaan keracunan terkait MBG. Laporan ini tidak memastikan penyebabnya.</p>
<div id="app" aria-live="polite">Memuat laporan…</div></main>
<script>
const app = document.querySelector('#app');
const date = new Intl.DateTimeFormat('id-ID', {dateStyle: 'long', timeZone: 'Asia/Jakarta'});
const statusLabel = {reported: 'Dilaporkan media', suspected: 'Dugaan', under_investigation: 'Dalam penyelidikan'};
function link(url, label) {
  const target = new URL(url);
  if (!['https:', 'http:'].includes(target.protocol)) throw new Error();
  const a = document.createElement('a');
  a.href = target.href; a.target = '_blank'; a.rel = 'noopener noreferrer';
  a.textContent = label;
  return a;
}
async function load() {
  const response = await fetch('manifest.json', {cache: 'no-store'});
  if (!response.ok) throw new Error();
  const {release, sha256} = await response.json();
  if (!/^[a-f0-9]{64}$/.test(sha256) || release !== 'releases/' + sha256.slice(0, 16) + '/top5.json') throw new Error();
  const result = await fetch(release, {cache: 'no-store'});
  if (!result.ok) throw new Error();
  const bytes = await result.arrayBuffer();
  const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  if (Array.from(hash, b => b.toString(16).padStart(2, '0')).join('') !== sha256) throw new Error();
  const feed = JSON.parse(new TextDecoder().decode(bytes));
  if (feed.schema_version !== '1.2') throw new Error();
  const list = document.createElement('ol');
  for (const card of feed.articles) {
    const item = document.createElement('li');
    const meta = document.createElement('p');
    const when = card.incident_date ? 'Kejadian ' + date.format(new Date(card.incident_date))
                                    : 'Laporan pertama ' + date.format(new Date(card.first_reported));
    meta.textContent = [when, card.location, statusLabel[card.status]].filter(Boolean).join(' · ');
    item.append(meta, link(card.source_url, card.title));
    const source = document.createElement('p');
    source.textContent = card.publisher + ' · ' + date.format(new Date(card.published));
    item.append(source);
    for (const other of card.supporting_sources) {
      const support = document.createElement('p');
      support.append('Laporan lain dari ', link(other.url, other.publisher), ' · ', date.format(new Date(other.published)));
      item.append(support);
    }
    list.append(item);
  }
  app.replaceChildren(list.childElementCount ? list : 'Belum ada laporan yang memenuhi kriteria.');
}
load().catch(() => { app.textContent = 'Laporan gagal dimuat. Silakan coba lagi.'; });
</script></body></html>
'''.encode()


def _make_public(root):
    """GitHub Pages needs world-readable artifacts even when staged with a restrictive umask."""
    os.chmod(root, 0o755)
    for directory, folders, files in os.walk(root):
        for name in folders:
            os.chmod(os.path.join(directory, name), 0o755)
        for name in files:
            os.chmod(os.path.join(directory, name), 0o644)


def stage(source, output, publishers=None):
    output = os.path.abspath(output)
    parent = os.path.dirname(output)
    os.makedirs(parent, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        # The working archive can include withdrawn articles. Never stage it wholesale.
        manifest, _ = read_release(source, publishers)
        release = manifest["release"]
        os.makedirs(os.path.dirname(os.path.join(temp, release)), exist_ok=True)
        for path in (release, "manifest.json"):
            shutil.copyfile(os.path.join(source, path), os.path.join(temp, path))
        for name, data in (("index.html", INDEX), (".nojekyll", b"")):
            with open(os.path.join(temp, name), "wb") as f:
                f.write(data)
        _make_public(temp)
        read_release(temp, publishers)
        backup = output + ".old"
        if os.path.exists(backup):
            shutil.rmtree(backup)
        if os.path.exists(output):
            os.replace(output, backup)
        try:
            os.replace(temp, output)
        except Exception:
            if os.path.exists(backup):
                os.replace(backup, output)
            raise
        if os.path.exists(backup):
            shutil.rmtree(backup)
