import hashlib
import json
import os
import shutil
import tempfile

from .publish import validate

# Minimal human-readable view of the feed. Feed text comes from third-party publishers, so it is only ever
# inserted with textContent, and links are limited to http(s).
INDEX = '''<!doctype html>
<html lang="id"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI-News SPPG feed</title></head>
<body><main id="app"><p>Memuat feed...</p></main>
<script>
const app = document.querySelector('#app');
const manifestUrl = new URL('manifest.json', document.baseURI);
fetch(manifestUrl, { cache: 'no-cache' }).then(r => r.json()).then(async m => {
  const feed = await fetch(new URL(m.release, manifestUrl)).then(r => r.json());
  const list = document.createElement('ul');
  for (const a of feed.articles || []) {
    const href = String(a.source_url || a.url || '');
    if (!/^https?:\\/\\//i.test(href)) continue;
    const item = document.createElement('li');
    const link = document.createElement('a');
    link.href = href; link.target = '_blank'; link.rel = 'noopener noreferrer';
    link.textContent = String(a.title || '');
    item.append(link, document.createTextNode(' (' + String(a.publisher || '') + ')'));
    list.append(item);
  }
  const empty = document.createElement('p');
  empty.textContent = 'Belum ada berita yang memenuhi kriteria.';
  app.replaceChildren(list.childElementCount ? list : empty);
}).catch(() => { app.textContent = 'Feed gagal dimuat.'; });
</script></body></html>
'''.encode()


def _check(root):
    with open(os.path.join(root, "manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    release = manifest.get("release")
    if set(manifest) != {"release", "sha256"} or not isinstance(release, str) or not release.startswith("releases/"):
        raise ValueError("invalid manifest")
    path = os.path.join(root, release)
    with open(path, "rb") as f:
        data = f.read()
    if hashlib.sha256(data).hexdigest() != manifest["sha256"]:
        raise ValueError("invalid manifest")
    validate(json.loads(data))
    return manifest


def _releases(root):
    """Every intact older release. Clients may still hold a manifest that points to one of them."""
    base = os.path.join(root, "releases")
    for name in sorted(os.listdir(base)) if os.path.isdir(base) else ():
        path = os.path.join(base, name, "top5.json")
        if not os.path.isfile(path) or hashlib.sha256(open(path, "rb").read()).hexdigest()[:16] != name:
            continue
        try:
            validate(json.load(open(path, encoding="utf-8")))
        except (ValueError, KeyError, TypeError):
            continue
        yield f"releases/{name}/top5.json"


def _make_public(root):
    """Folders 0755 and files 0644, whatever the umask. GitHub Pages rejects an artifact that others cannot
    read (deployment_perms_error), and the staging folder from TemporaryDirectory starts as 0700."""
    os.chmod(root, 0o755)
    for directory, folders, files in os.walk(root):
        for name in folders:
            os.chmod(os.path.join(directory, name), 0o755)
        for name in files:
            os.chmod(os.path.join(directory, name), 0o644)


def stage(source, output):
    parent = os.path.dirname(os.path.abspath(output)) or "."
    os.makedirs(parent, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        manifest = _check(source)
        for release in sorted(set(_releases(source)) | {manifest["release"]}):
            os.makedirs(os.path.dirname(os.path.join(temp, release)), exist_ok=True)
            shutil.copyfile(os.path.join(source, release), os.path.join(temp, release))
        shutil.copyfile(os.path.join(source, "manifest.json"), os.path.join(temp, "manifest.json"))
        for name, data in (("index.html", INDEX), (".nojekyll", b"")):
            with open(os.path.join(temp, name), "wb") as f:
                f.write(data)
        _make_public(temp)
        _check(temp)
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
