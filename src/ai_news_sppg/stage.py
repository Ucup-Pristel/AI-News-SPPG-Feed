import hashlib
import json
import os
import shutil
import tempfile

from .publish import validate

INDEX = b'''<!doctype html><main id="app">Loading...</main><script>
const manifestUrl = new URL('manifest.json', document.baseURI);
fetch(manifestUrl).then(r => r.json()).then(async m => {
  const x = await fetch(new URL(m.release, manifestUrl)).then(r => r.json());
  document.querySelector('#app').innerHTML = (x.articles || []).map(a =>
    `<a href="${a.source_url || a.url || '#'}" target="_blank" rel="noopener noreferrer">${a.title || ''}</a>`
  ).join('');
});
</script>'''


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


def stage(source, output):
    parent = os.path.dirname(os.path.abspath(output)) or "."
    os.makedirs(parent, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        manifest = _check(source)
        release = manifest["release"]
        os.makedirs(os.path.dirname(os.path.join(temp, release)), exist_ok=True)
        shutil.copyfile(os.path.join(source, release), os.path.join(temp, release))
        shutil.copyfile(os.path.join(source, "manifest.json"), os.path.join(temp, "manifest.json"))
        for name, data in (("index.html", INDEX), (".nojekyll", b"")):
            path = os.path.join(temp, name)
            with open(path, "wb") as f:
                f.write(data)
            os.chmod(path, 0o644)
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
