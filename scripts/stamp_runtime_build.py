"""Re-stamp the HTML5 runtime build after changing first-party modules or CSS.

Usage (from the repository root):
    python -I scripts/stamp_runtime_build.py LABEL [--add MODULE.js ...]

Recomputes every file hash in www/html5/m813_runtime_manifest.json (adding
any --add modules), derives bundleSha256 exactly as the existing build did
(sha256 of the compact, key-sorted "files" object), names the build
"LABEL-<first 20 hex>", and rewrites the cache-busting ?v= value in
index.html. New .js modules are also added to index.html's import map.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re

H5 = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'www', 'html5')
MANIFEST = 'm813_runtime_manifest.json'
IMPORT_ENTRY = re.compile(r'^([ \t]*)"\./([^"]+\.js)": "[^"]*"(,?)\r?$', re.M)


def sha256_file(path: str) -> str:
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def add_import(html: str, name: str, build: str) -> str:
    """Insert a versioned import-map entry, keeping the entries sorted."""
    if f'"./{name}":' in html:
        return html
    entries = list(IMPORT_ENTRY.finditer(html))
    if not entries:
        raise SystemExit('import map entries not found in index.html')
    eol = '\r\n' if '\r\n' in html else '\n'
    indent = entries[0].group(1)
    line = f'{indent}"./{name}": "./{name}?v={build}",'
    before = [m for m in entries if m.group(2) < name]
    if not before:
        pos = entries[0].start()
        return html[:pos] + line + eol + html[pos:]
    after = before[-1]
    end = after.end(3)
    if not after.group(3):  # appending after what was the last entry
        html = html[:end] + ',' + html[end:]
        end += 1
        line = line[:-1]
    return html[:end] + eol + line + html[end:]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('label', help='build label, e.g. m90-canvas-artwork')
    ap.add_argument('--add', nargs='*', default=[], help='new first-party files to include')
    args = ap.parse_args()
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', args.label):
        raise SystemExit('label must be lowercase letters, digits and dashes')
    h5 = os.path.abspath(H5)
    with open(os.path.join(h5, MANIFEST), 'rb') as f:
        raw = f.read()
    newline = '\r\n' if b'\r\n' in raw else '\n'
    manifest = json.loads(raw)
    old_build = manifest['build']
    names = sorted(set(manifest['files']) | set(args.add))
    missing = [n for n in names if not os.path.isfile(os.path.join(h5, n))]
    if missing:
        raise SystemExit(f'missing files: {missing}')
    manifest['files'] = {n: sha256_file(os.path.join(h5, n)) for n in names}
    manifest['catalogs'] = {n: sha256_file(os.path.join(h5, n)) for n in sorted(manifest['catalogs'])}
    bundle = hashlib.sha256(json.dumps(manifest['files'], sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    manifest['bundleSha256'] = bundle
    manifest['build'] = f'{args.label}-{bundle[:20]}'

    index_path = os.path.join(h5, 'index.html')
    with open(index_path, 'rb') as f:
        html = f.read().decode('utf-8')
    if old_build not in html:
        raise SystemExit(f'index.html does not reference build {old_build}')
    html = html.replace(old_build, manifest['build'])
    for name in args.add:
        if name.endswith('.js'):
            html = add_import(html, name, manifest['build'])
    with open(index_path, 'wb') as f:
        f.write(html.encode('utf-8'))
    text = json.dumps(manifest, indent=2, ensure_ascii=False).replace('\n', newline) + newline
    with open(os.path.join(h5, MANIFEST), 'wb') as f:
        f.write(text.encode('utf-8'))
    print(f'{old_build} -> {manifest["build"]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
