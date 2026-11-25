"""Convert the HTML5 client's menu SWFs into canvas movie data.

Usage (from the repository root):
    python -I scripts/swf_canvas/convert.py [--only SHA256 ...]

Reads every SWF the client used to play through Ruffle (catalog nativeMovie
entries and the two crystal reward movies) and writes:
    www/html5/assets_canvas/movies/<swf sha256>.json   timeline/shape data
    www/html5/assets_canvas/bitmaps/<sha256>.<jpg|webp> deduplicated bitmaps
    www/html5/assets_canvas/index.json                  swf sha256 -> movie file
The source SWFs are only read. Conversion stops on any unsupported feature.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swf  # noqa: E402
import targets  # noqa: E402

FORMAT = 'bb-canvas-movie/1'
OUT_REL = 'html5/assets_canvas'
PLAYER_MODULE = 'm90_canvas_movie.js'

# The only scripted movies. Each script body was disassembled and audited; the
# ABC hash pins that exact bytecode, and the descriptor reproduces its effect.
SCRIPTED = {
    # frame1: `this.B; mask = this.A;`  (root is masked by its child named A).
    # A is the cacheAsBitmap "经验值" text. In the Flash client this effect sat
    # on top of the same text in the room UI: its overlay fire and shine blend
    # against that text, clipped to it. The HTML5 still hides while the movie
    # plays, so the player redraws A as that backdrop and masks by its alpha.
    'a72c6f5f991ab8502810bee230c06e7cc5702cd8df4dd160e3fdbca4adecb2a6': dict(
        abc='4a7fc5b92e124340e5a921f41d03b3e3dd1e540c886ed5417e362c154d15457b',
        script=dict(rootMask=dict(name='A', alpha=True, backdrop=True))),
    # MainTimeline(): addFrameScript(109, 219: stop+complete); gotoAndPlay(label)
    # huohua_27 (symbol 95): frame 5 stop()
    '28c3c82b1fe05957256c54fcbff32501e3406c0637d31a4832dbd48e10d8deed': dict(
        abc='21e33357ac4cf3bcd851973b1a804cddb47b51de5bfcc6634ac3394d5cd74817',
        script=dict(start='label02', frames={'root': {'109': ['stop', 'complete'], '219': ['stop', 'complete']},
                                             '95': {'4': ['stop']}})),
    '3fcf6cf897b85cf0d3d23e762dc1c40c9a8091a5fdb9f9ec9db422cbede88cc0': dict(
        abc='10b9d73176b1475e3df533816767d949c59195b3eddfd2ce01a832e83fdbc489',
        script=dict(start='label01', frames={'root': {'109': ['stop', 'complete'], '219': ['stop', 'complete']},
                                             '95': {'4': ['stop']}})),
}
# m84_crystal_reward_data.js replaces the first root placement of the empty
# holder symbol 52 at these depths with an embedded crystal icon symbol.
CRYSTAL_HOLDER_DEPTHS = (79, 93, 107, 121, 135)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def rounded(o):
    if isinstance(o, float):
        r = round(o, 6)
        return int(r) if r == int(r) else r
    if isinstance(o, list):
        return [rounded(v) for v in o]
    if isinstance(o, tuple):
        return [rounded(v) for v in o]
    if isinstance(o, dict):
        return {k: rounded(v) for k, v in o.items()}
    return o


def store(data: bytes, ext: str, out_dir: str, written: dict) -> dict:
    digest = sha256(data)
    name = f'{digest}.{ext}'
    if name not in written:
        path = os.path.join(out_dir, 'bitmaps', name)
        if not os.path.exists(path):
            with open(path, 'wb') as f:
                f.write(data)
        written[name] = len(data)
    return dict(url=f'/{OUT_REL}/bitmaps/{name}', sha256=digest, bytes=len(data))


def lossless_webp(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, 'WEBP', lossless=True, quality=60, method=4, exact=True)
    return buf.getvalue()


def write_bitmap(bmp: dict, out_dir: str, written: dict) -> dict:
    """JPEG data is stored byte-for-byte; a JPEG3 alpha plane becomes a separate
    lossless mask (alpha channel only) that the player applies at load time."""
    from PIL import Image
    if bmp['kind'] in ('jpeg', 'jpeg+alpha'):
        img = Image.open(io.BytesIO(bmp['data']))
        img.load()
        entry = store(bmp['data'], 'jpg', out_dir, written)
        entry.update(w=img.size[0], h=img.size[1])
        if bmp['kind'] == 'jpeg+alpha':
            zero = Image.new('L', img.size, 0)
            mask = Image.merge('RGBA', (zero, zero, zero, bmp['alpha']))
            entry['alpha'] = store(lossless_webp(mask), 'webp', out_dir, written)
        return entry
    entry = store(lossless_webp(bmp['img']), 'webp', out_dir, written)
    entry.update(w=bmp['img'].size[0], h=bmp['img'].size[1])
    return entry


def root_blend(root: dict):
    """If every rendered root placement uses the same non-normal blend mode,
    return it. Such movies are effects drawn over other UI (for example the
    level flames over the level badge); in Flash they blend with that UI, so
    the player applies the mode to its canvas element instead of an empty
    canvas, and the placements themselves are drawn normally."""
    modes, state = set(), {}
    for frame in root['f']:
        for op in frame:
            if op['o'] == 'r':
                state.pop(op['d'], None)
                continue
            entry = dict(state.get(op['d'], {})) if not ('c' in op and not op.get('mv')) else {}
            entry.update(op)
            state[op['d']] = entry
            if not entry.get('k'):
                modes.add(entry.get('B', 'normal'))
    if len(modes) != 1 or 'normal' in modes or 'layer' in modes:
        return None
    mode = modes.pop()
    for frame in root['f']:
        for op in frame:
            op.pop('B', None)
    return mode


def convert(raw: bytes, swf_sha: str, out_dir: str, written: dict) -> dict:
    mv = swf.read(raw)
    script = None
    if mv.abc or mv.symbol_classes and any(k != 0 for k in mv.symbol_classes):
        pin = SCRIPTED.get(swf_sha)
        if not pin or [sha256(a) for a in mv.abc] != [pin['abc']]:
            raise swf.Unsupported('unaudited ActionScript')
        script = pin['script']
    labels = dict(mv.scene_labels)
    labels.update(mv.root.get('labels', {}))
    root = dict(n=mv.root['n'], f=mv.root['f'], labels=labels)
    if swf_sha in SCRIPTED and 'start' in SCRIPTED[swf_sha]['script']:
        seen = set()
        for frame in root['f']:
            for op in frame:
                d = op.get('d')
                if op['o'] == 'p' and 'c' in op and d in CRYSTAL_HOLDER_DEPTHS and op['c'] == 52 and d not in seen:
                    op['h'] = CRYSTAL_HOLDER_DEPTHS.index(d)
                    seen.add(d)
        if len(seen) != len(CRYSTAL_HOLDER_DEPTHS):
            raise swf.Unsupported('crystal holder contract changed')
    doc = dict(
        format=FORMAT,
        source=dict(sha256=swf_sha, bytes=len(raw)),
        stage=mv.stage, fps=mv.fps,
        bitmaps={str(k): write_bitmap(v, out_dir, written) for k, v in sorted(mv.bitmaps.items())},
        shapes={str(k): v for k, v in sorted(mv.shapes.items())},
        sprites={str(k): v for k, v in sorted(mv.sprites.items())},
        root=root,
    )
    if script:
        doc['script'] = script
    elif (blend := root_blend(root)):
        doc['rootBlend'] = blend
    return rounded(doc)


def pin_index(www: str, digest: str) -> None:
    """The player only trusts the index whose sha256 it carries."""
    import re
    path = os.path.join(www, 'html5', PLAYER_MODULE)
    with open(path, encoding='utf-8') as f:
        src = f.read()
    new, n = re.subn(r"const INDEX_SHA256='[^']*';", f"const INDEX_SHA256='{digest}';", src)
    if n != 1:
        raise SystemExit(f'{PLAYER_MODULE}: INDEX_SHA256 constant not found')
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(new)


def convert_one(job):
    www, out_dir, url = job
    swf_sha = os.path.basename(url)[:-4]
    with open(os.path.join(www, url.lstrip('/')), 'rb') as f:
        raw = f.read()
    if sha256(raw) != swf_sha:
        return 'content does not match its sha256 name'
    written = {}
    try:
        doc = convert(raw, swf_sha, out_dir, written)
    except swf.Unsupported as exc:
        return str(exc)
    data = json.dumps(doc, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    with open(os.path.join(out_dir, 'movies', swf_sha + '.json'), 'wb') as f:
        f.write(data)
    return swf_sha, dict(url=f'/{OUT_REL}/movies/{swf_sha}.json', sha256=sha256(data), bytes=len(data)), written


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--www', default=os.path.join(os.path.dirname(__file__), '..', '..', 'www'))
    ap.add_argument('--only', nargs='*', help='reconvert only these SWF sha256 values, keeping other index entries')
    args = ap.parse_args()
    www = os.path.abspath(args.www)
    out_dir = os.path.join(www, OUT_REL)
    os.makedirs(os.path.join(out_dir, 'movies'), exist_ok=True)
    os.makedirs(os.path.join(out_dir, 'bitmaps'), exist_ok=True)
    urls = sorted(set(targets.menu_movies(www)) | set(targets.crystal_movies(www)))
    if args.only:
        urls = [u for u in urls if os.path.basename(u)[:-4] in args.only]
    index, written, failed = {}, {}, []
    index_path = os.path.join(out_dir, 'index.json')
    if args.only:
        with open(index_path, encoding='utf-8') as f:
            previous = json.load(f)['movies']
    with concurrent.futures.ProcessPoolExecutor() as pool:
        for url, result in zip(urls, pool.map(convert_one, [(www, out_dir, u) for u in urls])):
            if isinstance(result, str):
                failed.append((url, result))
                continue
            swf_sha, entry, files = result
            index[swf_sha] = entry
            written.update(files)
    if failed:
        for url, why in failed:
            print('FAILED', url, why, file=sys.stderr)
        return 1
    merged = {**previous, **index} if args.only else index
    idx = json.dumps(dict(format='bb-canvas-index/1', movies=merged), separators=(',', ':'), sort_keys=True).encode()
    with open(index_path, 'wb') as f:
        f.write(idx)
    pin_index(www, sha256(idx))
    print('index sha256', sha256(idx))
    total = sum(v['bytes'] for v in index.values())
    print(f'movies {len(index)} ({total / 1e6:.1f} MB json), bitmaps {len(written)} ({sum(written.values()) / 1e6:.1f} MB)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
