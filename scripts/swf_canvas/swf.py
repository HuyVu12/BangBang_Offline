"""Minimal, strict SWF reader for the menu artwork movies.

Only the display features those movies use are decoded: shapes (DefineShape1-4),
bitmaps, sprites, PlaceObject2/3 (matrix, colour transform, clip depth, name,
filters, blend mode), RemoveObject2, frame labels. Anything else raises
Unsupported so a movie is never converted with silently missing content.
"""
from __future__ import annotations

import io
import math
import struct
import zlib
from dataclasses import dataclass, field

import numpy as np
from PIL import Image


class Unsupported(Exception):
    pass


class Bits:
    def __init__(self, data: bytes, pos: int = 0):
        self.d, self.p, self.bit = data, pos, 0

    def ub(self, n: int) -> int:
        v = 0
        for _ in range(n):
            v = (v << 1) | ((self.d[self.p] >> (7 - self.bit)) & 1)
            self.bit += 1
            if self.bit == 8:
                self.bit = 0
                self.p += 1
        return v

    def sb(self, n: int) -> int:
        v = self.ub(n)
        return v - (1 << n) if n and v & (1 << (n - 1)) else v

    def fb(self, n: int) -> float:
        return self.sb(n) / 65536.0

    def align(self) -> None:
        if self.bit:
            self.bit = 0
            self.p += 1

    def u8(self) -> int:
        self.align()
        v = self.d[self.p]
        self.p += 1
        return v

    def u16(self) -> int:
        self.align()
        v = struct.unpack_from('<H', self.d, self.p)[0]
        self.p += 2
        return v

    def s16(self) -> int:
        self.align()
        v = struct.unpack_from('<h', self.d, self.p)[0]
        self.p += 2
        return v

    def u32(self) -> int:
        self.align()
        v = struct.unpack_from('<I', self.d, self.p)[0]
        self.p += 4
        return v

    def fixed(self) -> float:
        return struct.unpack_from('<i', self.d, self._adv(4))[0] / 65536.0

    def fixed8(self) -> float:
        return struct.unpack_from('<h', self.d, self._adv(2))[0] / 256.0

    def f32(self) -> float:
        return struct.unpack_from('<f', self.d, self._adv(4))[0]

    def _adv(self, n: int) -> int:
        self.align()
        p = self.p
        self.p += n
        return p

    def string(self) -> str:
        self.align()
        end = self.d.index(0, self.p)
        s = self.d[self.p:end].decode('utf-8')
        self.p = end + 1
        return s

    def rect(self):
        n = self.ub(5)
        r = [self.sb(n) for _ in range(4)]  # xmin, xmax, ymin, ymax
        self.align()
        return [r[0], r[2], r[1], r[3]]

    def matrix(self):
        a = d = 1.0
        b = c = 0.0
        if self.ub(1):
            n = self.ub(5)
            a, d = self.fb(n), self.fb(n)
        if self.ub(1):
            n = self.ub(5)
            b, c = self.fb(n), self.fb(n)
        n = self.ub(5)
        tx, ty = self.sb(n), self.sb(n)
        self.align()
        # canvas order: x' = a*x + c*y + tx ; y' = b*x + d*y + ty
        return [a, b, c, d, tx, ty]

    def cxform(self, alpha: bool):
        has_add, has_mult = self.ub(1), self.ub(1)
        n = self.ub(4)
        count = 4 if alpha else 3
        mult = [self.sb(n) for _ in range(count)] if has_mult else [256] * count
        add = [self.sb(n) for _ in range(count)] if has_add else [0] * count
        self.align()
        if not alpha:
            mult.append(256)
            add.append(0)
        return [m / 256.0 for m in mult] + add

    def rgb(self):
        return [self.u8(), self.u8(), self.u8(), 255]

    def rgba(self):
        return [self.u8(), self.u8(), self.u8(), self.u8()]


@dataclass
class Movie:
    version: int
    stage: list
    fps: float
    frame_count: int
    shapes: dict = field(default_factory=dict)
    bitmaps: dict = field(default_factory=dict)  # id -> dict(kind, data/img)
    sprites: dict = field(default_factory=dict)
    root: dict = field(default_factory=dict)
    symbol_classes: dict = field(default_factory=dict)
    abc: list = field(default_factory=list)
    scene_labels: dict = field(default_factory=dict)


def _tags(data: bytes, pos: int, end: int):
    while pos < end:
        v = struct.unpack_from('<H', data, pos)[0]
        pos += 2
        code, ln = v >> 6, v & 0x3F
        if ln == 0x3F:
            ln = struct.unpack_from('<I', data, pos)[0]
            pos += 4
        if pos + ln > end:
            raise Unsupported('truncated tag %d' % code)
        yield code, pos, ln
        pos += ln
        if code == 0:
            return


IGNORED = {9, 69, 77, 41, 24, 65, 0}  # bg colour, FileAttributes, Metadata, ProductInfo, Protect, ScriptLimits
BLEND = {0: 'normal', 1: 'normal', 2: 'layer', 3: 'multiply', 4: 'screen', 5: 'lighten', 6: 'darken',
         7: 'difference', 8: 'add', 9: 'subtract', 10: 'invert', 11: 'alpha', 12: 'erase', 13: 'overlay', 14: 'hardlight'}
SUPPORTED_BLEND = {'normal', 'layer', 'multiply', 'screen', 'lighten', 'darken', 'difference', 'add', 'overlay', 'hardlight'}


def read(raw: bytes) -> Movie:
    sig = raw[:3]
    if sig == b'CWS':
        data = zlib.decompress(raw[8:])
    elif sig == b'FWS':
        data = raw[8:]
    else:
        raise Unsupported('signature %r' % sig)
    r = Bits(data)
    stage = r.rect()
    fps = data[r.p + 1] + data[r.p] / 256.0  # FIXED8, little endian
    r.p += 2
    frames = r.u16()
    mv = Movie(raw[3], stage, fps, frames)
    root_frames, root_labels = _timeline(mv, data, r.p, len(data), top=True, state={'tables': None})
    mv.root = dict(n=frames, f=root_frames, labels=root_labels)
    if len(root_frames) < frames:
        mv.root['f'] += [[] for _ in range(frames - len(root_frames))]
    return mv


def _timeline(mv: Movie, data: bytes, pos: int, end: int, top: bool, state: dict):
    frames, cur, labels = [], [], {}
    for code, p, ln in _tags(data, pos, end):
        body = data[p:p + ln]
        if code == 1:
            frames.append(cur)
            cur = []
        elif code == 0:
            break
        elif code in (26, 70):
            cur.append(_place(body, code))
        elif code == 28:
            cur.append(dict(o='r', d=struct.unpack_from('<H', body, 0)[0]))
        elif code == 5:
            cur.append(dict(o='r', d=struct.unpack_from('<H', body, 2)[0]))
        elif code == 43:
            labels[body[:body.index(0)].decode('utf-8')] = len(frames)
        elif not top:
            if code in IGNORED:
                continue
            raise Unsupported('tag %d inside sprite' % code)
        elif code in (2, 22, 32, 83):
            sid = struct.unpack_from('<H', body, 0)[0]
            mv.shapes[sid] = _shape(body, {2: 1, 22: 2, 32: 3, 83: 4}[code])
        elif code == 39:
            sid, n = struct.unpack_from('<HH', body, 0)
            f, lab = _timeline(mv, body, 4, len(body), top=False, state=state)
            f += [[] for _ in range(n - len(f))]
            mv.sprites[sid] = dict(n=n, f=f[:max(n, 1)], labels=lab)
        elif code == 8:
            state['tables'] = body
        elif code in (6, 21, 35, 20, 36):
            bid = struct.unpack_from('<H', body, 0)[0]
            mv.bitmaps[bid] = _bitmap(code, body, state.get('tables'))
        elif code == 76:
            n = struct.unpack_from('<H', body, 0)[0]
            q = 2
            for _ in range(n):
                cid = struct.unpack_from('<H', body, q)[0]
                e = body.index(0, q + 2)
                mv.symbol_classes[cid] = body[q + 2:e].decode('utf-8')
                q = e + 1
        elif code == 82:
            mv.abc.append(bytes(body))
        elif code == 86:
            mv.scene_labels = _scene_labels(body)
        elif code in IGNORED:
            continue
        else:
            raise Unsupported('tag %d' % code)
    if cur:
        frames.append(cur)
    return frames, labels


def _u30(b: bytes, p: int):
    r = s = 0
    while True:
        x = b[p]
        p += 1
        r |= (x & 0x7F) << s
        s += 7
        if not x & 0x80:
            return r, p


def _scene_labels(body: bytes) -> dict:
    p = 0
    n, p = _u30(body, p)
    for _ in range(n):
        _, p = _u30(body, p)
        p = body.index(0, p) + 1
    n, p = _u30(body, p)
    labels = {}
    for _ in range(n):
        f, p = _u30(body, p)
        e = body.index(0, p)
        labels[body[p:e].decode('utf-8')] = f
        p = e + 1
    return labels


def _place(body: bytes, code: int) -> dict:
    r = Bits(body)
    fl = r.u8()
    fl2 = r.u8() if code == 70 else 0
    op = dict(o='p', d=r.u16())
    if fl & 0x80:
        raise Unsupported('clip actions')
    if code == 70 and (fl2 & 0x08 or (fl2 & 0x10 and fl & 0x02)):
        r.string()  # class name: never instantiated here
        if fl2 & 0x08:
            raise Unsupported('PlaceObject3 class name')
    if fl & 0x01:
        op['mv'] = 1
    if fl & 0x02:
        op['c'] = r.u16()
    if fl & 0x04:
        op['m'] = r.matrix()
    if fl & 0x08:
        op['x'] = r.cxform(True)
    if fl & 0x10:
        op['ratio'] = r.u16()
    if fl & 0x20:
        op['n'] = r.string()
    if fl & 0x40:
        op['k'] = r.u16()
    if code == 70:
        if fl2 & 0x01:
            op['F'] = _filters(r)
        if fl2 & 0x02:
            mode = BLEND.get(r.u8(), 'unknown')
            if mode not in SUPPORTED_BLEND:
                raise Unsupported('blend ' + mode)
            op['B'] = mode
        if fl2 & 0x04:
            r.u8()  # cacheAsBitmap: rendering hint only
        if fl2 & 0x20:
            op['v'] = r.u8()
        if fl2 & 0x40:
            raise Unsupported('opaque background')
    return op


def _filters(r: Bits) -> list:
    out = []
    for _ in range(r.u8()):
        kind = r.u8()
        if kind == 1:  # blur
            bx, by = r.fixed(), r.fixed()
            passes = r.u8() >> 3
            out.append(dict(t='blur', bx=bx, by=by, q=passes))
        elif kind == 2:  # glow
            color = r.rgba()
            bx, by = r.fixed(), r.fixed()
            strength = r.fixed8()
            flags = r.u8()
            out.append(dict(t='glow', c=color, bx=bx, by=by, s=strength, inner=bool(flags & 0x80),
                            knock=bool(flags & 0x40), q=flags & 0x1F))
        elif kind == 6:  # colour matrix
            out.append(dict(t='cm', m=[r.f32() for _ in range(20)]))
        elif kind == 0:  # drop shadow
            color = r.rgba()
            bx, by = r.fixed(), r.fixed()
            angle, dist = r.fixed(), r.fixed()
            strength = r.fixed8()
            flags = r.u8()
            out.append(dict(t='shadow', c=color, bx=bx, by=by, a=angle, dist=dist, s=strength,
                            inner=bool(flags & 0x80), knock=bool(flags & 0x40), hide=not (flags & 0x20), q=flags & 0x1F))
        else:
            raise Unsupported('filter %d' % kind)
    return out


# ---------------------------------------------------------------- shapes

def _fill_styles(r: Bits, ver: int):
    n = r.u8()
    if n == 0xFF and ver >= 2:
        n = r.u16()
    return [_fill_style(r, ver) for _ in range(n)]


def _gradient(r: Bits, ver: int, focal: bool):
    r.align()
    spread, interp, n = r.ub(2), r.ub(2), r.ub(4)
    stops = []
    for _ in range(n):
        ratio = r.u8()
        stops.append([ratio] + (r.rgba() if ver >= 3 else r.rgb()))
    f = r.fixed8() if focal else 0.0
    return spread, interp, stops, f


def _fill_style(r: Bits, ver: int):
    t = r.u8()
    if t == 0x00:
        return ['s'] + (r.rgba() if ver >= 3 else r.rgb())
    if t in (0x10, 0x12, 0x13):
        m = r.matrix()
        spread, interp, stops, focal = _gradient(r, ver, t == 0x13)
        kind = {0x10: 'l', 0x12: 'r', 0x13: 'f'}[t]
        return [kind, m, spread, interp, stops, focal]
    if t in (0x40, 0x41, 0x42, 0x43):
        bid = r.u16()
        m = r.matrix()
        return ['b', bid, m, t in (0x40, 0x42), t in (0x40, 0x41)]
    raise Unsupported('fill style %#x' % t)


def _line_styles(r: Bits, ver: int):
    n = r.u8()
    if n == 0xFF:
        n = r.u16()
    out = []
    for _ in range(n):
        width = r.u16()
        if ver < 4:
            color = r.rgba() if ver >= 3 else r.rgb()
            out.append(dict(w=width, fill=['s'] + color, cap0=0, cap1=0, join=0, miter=3.0, noh=0, nov=0))
            continue
        start_cap, join, has_fill = r.ub(2), r.ub(2), r.ub(1)
        noh, nov, _hint = r.ub(1), r.ub(1), r.ub(1)
        r.ub(5)
        _noclose, end_cap = r.ub(1), r.ub(2)
        r.align()
        miter = r.fixed8() if join == 2 else 3.0
        fill = _fill_style(r, ver) if has_fill else ['s'] + r.rgba()
        out.append(dict(w=width, fill=fill, cap0=start_cap, cap1=end_cap, join=join, miter=miter, noh=noh, nov=nov))
    return out


def _shape(body: bytes, ver: int) -> dict:
    r = Bits(body, 2)
    bounds = r.rect()
    if ver == 4:
        r.rect()
        flags = r.u8()
    fills, lines = _fill_styles(r, ver), _line_styles(r, ver)
    r.align()
    nfb, nlb = r.ub(4), r.ub(4)
    groups = []
    edges = []
    f0 = f1 = ln = 0
    x = y = 0

    def close_group():
        groups.append(_build_group(fills, lines, edges[:]))
        edges.clear()

    while True:
        if r.ub(1) == 0:
            flags = r.ub(5)
            if flags == 0:
                break
            new_styles, ls, fs1, fs0, move = (flags >> 4) & 1, (flags >> 3) & 1, (flags >> 2) & 1, (flags >> 1) & 1, flags & 1
            if move:
                n = r.ub(5)
                x, y = r.sb(n), r.sb(n)
            if fs0:
                f0 = r.ub(nfb)
            if fs1:
                f1 = r.ub(nfb)
            if ls:
                ln = r.ub(nlb)
            if new_styles:
                if ver < 2:
                    raise Unsupported('new styles in DefineShape1')
                close_group()
                fills, lines = _fill_styles(r, ver), _line_styles(r, ver)
                r.align()
                nfb, nlb = r.ub(4), r.ub(4)
                f0 = f1 = ln = 0  # styles reset with a new style table
        else:
            straight = r.ub(1)
            n = r.ub(4) + 2
            if straight:
                if r.ub(1):
                    dx, dy = r.sb(n), r.sb(n)
                elif r.ub(1):
                    dx, dy = 0, r.sb(n)
                else:
                    dx, dy = r.sb(n), 0
                nx, ny = x + dx, y + dy
                edges.append((f0, f1, ln, x, y, None, nx, ny))
            else:
                cx, cy = x + r.sb(n), y + r.sb(n)
                nx, ny = cx + r.sb(n), cy + r.sb(n)
                edges.append((f0, f1, ln, x, y, (cx, cy), nx, ny))
            x, y = nx, ny
    close_group()
    return dict(b=bounds, g=[g for g in groups if g['f'] or g['l']])


def _emit(path: list, seq: list) -> None:
    """seq: chained edges (x0,y0,ctrl,x1,y1); append M/L/Q commands."""
    px = py = None
    for (x0, y0, ctrl, x1, y1) in seq:
        if (x0, y0) != (px, py):
            path += [0, x0, y0]
        if ctrl is None:
            path += [1, x1, y1]
        else:
            path += [2, ctrl[0], ctrl[1], x1, y1]
        px, py = x1, y1


def _chain(edges: list) -> list:
    """Order fill edges into contours by endpoint matching (Flash edges are unordered per style)."""
    from collections import defaultdict
    starts = defaultdict(list)
    for i, e in enumerate(edges):
        starts[(e[0], e[1])].append(i)
    used = [False] * len(edges)
    out = []
    for i in range(len(edges)):
        if used[i]:
            continue
        j = i
        while j is not None:
            used[j] = True
            e = edges[j]
            out.append(e)
            nxt = None
            for k in starts[(e[3], e[4])]:
                if not used[k]:
                    nxt = k
                    break
            j = nxt
    return out


def _build_group(fills, lines, edges) -> dict:
    per_fill = {}
    per_line = {}
    for (f0, f1, ln, x0, y0, ctrl, x1, y1) in edges:
        if f1:
            per_fill.setdefault(f1, []).append((x0, y0, ctrl, x1, y1))
        if f0:
            per_fill.setdefault(f0, []).append((x1, y1, ctrl, x0, y0))
        if ln:
            per_line.setdefault(ln, []).append((x0, y0, ctrl, x1, y1))
    g = dict(f=[], l=[])
    for idx in sorted(per_fill):
        if idx > len(fills):
            raise Unsupported('fill index out of range')
        path = []
        _emit(path, _chain(per_fill[idx]))
        g['f'].append([fills[idx - 1], path])
    for idx in sorted(per_line):
        if idx > len(lines):
            raise Unsupported('line index out of range')
        path = []
        _emit(path, per_line[idx])
        g['l'].append([lines[idx - 1], path])
    return g


# ---------------------------------------------------------------- bitmaps

def _strip_jpeg(data: bytes) -> bytes:
    # SWF JPEG2/3 data may carry an erroneous FFD9FFD8 marker pair.
    if data[:4] == b'\xff\xd9\xff\xd8':
        data = data[4:]
    return data.replace(b'\xff\xd9\xff\xd8', b'')


def _bitmap(code: int, body: bytes, tables) -> dict:
    if code == 6:
        if tables is None:
            raise Unsupported('DefineBits without JPEGTables')
        t = _strip_jpeg(tables)
        d = _strip_jpeg(body[2:])
        if len(t) <= 4:  # empty JPEGTables: the DefineBits payload is a whole JPEG
            data = d
        else:
            data = (t[:-2] if t.endswith(b'\xff\xd9') else t) + (d[2:] if d.startswith(b'\xff\xd8') else d)
        return dict(kind='jpeg', data=data)
    if code == 21:
        data = body[2:]
        if data[:8] == b'\x89PNG\r\n\x1a\n' or data[:3] == b'GIF':
            return dict(kind='image', img=Image.open(io.BytesIO(data)).convert('RGBA'))
        return dict(kind='jpeg', data=_strip_jpeg(data))
    if code == 35:
        off = struct.unpack_from('<I', body, 2)[0]
        data = body[6:6 + off]
        if data[:8] == b'\x89PNG\r\n\x1a\n' or data[:3] == b'GIF':
            return dict(kind='image', img=Image.open(io.BytesIO(data)).convert('RGBA'))
        data = _strip_jpeg(data)
        img = Image.open(io.BytesIO(data)).convert('RGB')
        alpha_raw = body[6 + off:]
        if not alpha_raw:
            return dict(kind='jpeg', data=data)
        alpha = zlib.decompress(alpha_raw)
        if len(alpha) < img.width * img.height:
            raise Unsupported('short JPEG3 alpha')
        a = Image.frombytes('L', img.size, alpha[:img.width * img.height])
        if a.getextrema() == (255, 255):
            return dict(kind='jpeg', data=data)
        # Flash stores JPEG3 colour premultiplied by its alpha plane.
        rgba = Image.merge('RGBA', (*img.split(), a))
        return dict(kind='image', img=_unpremultiply(rgba))
    # lossless
    fmt, w, h = body[2], *struct.unpack_from('<HH', body, 3)
    alpha = code == 36
    if fmt == 3:
        ncolors = body[7] + 1
        raw = zlib.decompress(body[8:])
        csize = 4 if alpha else 3
        palette = raw[:ncolors * csize]
        stride = (w + 3) & ~3
        idx = np.frombuffer(raw, np.uint8, stride * h, ncolors * csize).reshape(h, stride)[:, :w]
        pal = np.zeros((256, 4), np.uint8)
        pal[:ncolors, :csize] = np.frombuffer(palette, np.uint8).reshape(ncolors, csize)
        if not alpha:
            pal[:ncolors, 3] = 255
        img = Image.fromarray(pal[idx], 'RGBA')
        return dict(kind='image', img=_unpremultiply(img) if alpha else img)
    if fmt == 5:
        raw = zlib.decompress(body[7:])
        argb = Image.frombytes('RGBA', (w, h), raw[:w * h * 4])
        a, rr, gg, bb = argb.split()
        img = Image.merge('RGBA', (rr, gg, bb, a if alpha else Image.new('L', (w, h), 255)))
        return dict(kind='image', img=_unpremultiply(img) if alpha else img)
    raise Unsupported('lossless format %d' % fmt)


def _unpremultiply(img: Image.Image) -> Image.Image:
    px = np.asarray(img, np.uint32).copy()
    a = px[..., 3:4]
    rgb = np.where(a > 0, np.minimum(255, (px[..., :3] * 255 + a // 2) // np.maximum(a, 1)), 0)
    px[..., :3] = rgb
    return Image.fromarray(px.astype(np.uint8), 'RGBA')
