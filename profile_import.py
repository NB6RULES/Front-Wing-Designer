"""
profile_import.py - read a 2-D outline (the chassis front profile for the nose cone) from DXF or SVG.

No CAD library needed. Supported:
  DXF (ASCII): LINE, ARC, CIRCLE, ELLIPSE, LWPOLYLINE (with bulges), POLYLINE/VERTEX, SPLINE
               (control points or fit points) and INSERT of blocks. Units from $INSUNITS.
  SVG:         path (M L H V C S Q T A Z, absolute + relative), polyline, polygon, line, rect (rounded),
               circle, ellipse, nested groups with transforms. Units from width/height + viewBox.

The drawing is read as a FRONT VIEW: horizontal = car Y (lateral), vertical = car Z (up).
All pieces are chained into loops; the biggest closed loop is the outline. A half profile (open chain
whose two ends sit on one vertical line, or a closed loop with one straight vertical side) is mirrored.
"""

from __future__ import annotations

import math
import os
import re

import numpy as np

UNIT_CHOICES = ["Auto", "mm", "cm", "m", "inch", "px (96 dpi)"]
HALF_CHOICES = ["Auto", "Mirror (file has half the profile)", "No (file has the full profile)"]
_UNIT_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inch": 25.4, "px (96 dpi)": 25.4 / 96.0}
_DXF_INSUNITS = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 8: 25.4e-6, 9: 0.0254, 10: 914.4,
                 14: 100.0, 15: 10000.0}
MAX_POINTS = 720


# ============================================================================ small geometry helpers
def _arc_pts(c, r, a0, a1, ccw=True):
    """Points on a circular arc (angles in radians), start and end included."""
    if ccw:
        while a1 <= a0:
            a1 += 2 * math.pi
    else:
        while a1 >= a0:
            a1 -= 2 * math.pi
    n = max(4, int(math.ceil(abs(a1 - a0) / math.radians(4.0))))
    t = np.linspace(a0, a1, n + 1)
    return np.column_stack([c[0] + r * np.cos(t), c[1] + r * np.sin(t)])


def _bulge_pts(p0, p1, b):
    """Arc from p0 to p1 with DXF bulge b (tan of a quarter of the included angle), p0 excluded."""
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    if abs(b) < 1e-9:
        return p1[None, :]
    th = 4.0 * math.atan(b)
    d = p1 - p0
    L = float(np.hypot(*d))
    if L < 1e-12:
        return p1[None, :]
    perp = np.array([-d[1], d[0]]) / L
    c = (p0 + p1) / 2 + perp * (L / 2) * ((1 - b * b) / (2 * b))
    r = float(np.hypot(*(p0 - c)))
    a0 = math.atan2(p0[1] - c[1], p0[0] - c[0])
    n = max(3, int(math.ceil(abs(th) / math.radians(4.0))))
    t = a0 + th * np.arange(1, n + 1) / n
    pts = np.column_stack([c[0] + r * np.cos(t), c[1] + r * np.sin(t)])
    pts[-1] = p1
    return pts


def _bspline_eval(ctrl, knots, deg, weights=None, n_out=200):
    """Sample a (rational) B-spline with de Boor."""
    P = np.asarray(ctrl, float)
    U = np.asarray(knots, float)
    W = np.ones(len(P)) if weights is None or len(weights) != len(P) else np.asarray(weights, float)
    Pw = np.column_stack([P * W[:, None], W])
    u0, u1 = U[deg], U[len(U) - deg - 1]
    out = []
    for u in np.linspace(u0, u1, n_out):
        k = int(np.searchsorted(U, u, side="right") - 1)
        k = min(max(k, deg), len(P) - 1)
        d = [Pw[j + k - deg].copy() for j in range(deg + 1)]
        for r in range(1, deg + 1):
            for j in range(deg, r - 1, -1):
                den = U[j + 1 + k - r] - U[j + k - deg]
                a = 0.0 if abs(den) < 1e-15 else (u - U[j + k - deg]) / den
                d[j] = (1 - a) * d[j - 1] + a * d[j]
        q = d[deg]
        out.append(q[:2] / q[2])
    return np.array(out)


def polygon_area(P):
    P = np.asarray(P, float)
    x, y = P[:, 0], P[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


# ============================================================================ DXF
def _dxf_pairs(text):
    lines = text.splitlines()
    pairs = []
    i = 0
    while i + 1 < len(lines):
        c = lines[i].strip()
        try:
            code = int(c)
        except ValueError:
            i += 1
            continue
        pairs.append((code, lines[i + 1].strip()))
        i += 2
    return pairs


def _split_entities(pairs, i, stop):
    """Entities from pairs[i] until a (0, stop) marker. Returns (entities, next index)."""
    ents = []
    cur = None
    while i < len(pairs):
        c, v = pairs[i]
        if c == 0:
            if v in stop:
                if cur:
                    ents.append(cur)
                return ents, i
            if cur:
                ents.append(cur)
            cur = [v, []]
        elif cur is not None:
            cur[1].append((c, v))
        i += 1
    if cur:
        ents.append(cur)
    return ents, i


def _f(data, code, default=0.0):
    for c, v in data:
        if c == code:
            try:
                return float(v)
            except ValueError:
                return default
    return default


def _all(data, code):
    out = []
    for c, v in data:
        if c == code:
            try:
                out.append(float(v))
            except ValueError:
                pass
    return out


def _ocs_flip(data):
    return _f(data, 230, 1.0) < 0


def _entity_polys(etype, data, blocks, depth=0):
    """One DXF entity -> list of (N x 2 points, closed flag)."""
    et = etype.upper()
    if et == "POLYLINE_MERGED":
        verts, closed, flip = data
        if len(verts) < 2:
            return []
        P = _poly_with_bulges(verts, closed)
        if flip:
            P[:, 0] = -P[:, 0]
        return [(P, closed)]
    flip = _ocs_flip(data)

    def fx(P):
        P = np.asarray(P, float)
        if flip:
            P = P.copy()
            P[:, 0] = -P[:, 0]
        return P

    if et == "LINE":
        return [(np.array([[_f(data, 10), _f(data, 20)], [_f(data, 11), _f(data, 21)]]), False)]
    if et == "ARC":
        c = (_f(data, 10), _f(data, 20))
        P = _arc_pts(c, _f(data, 40), math.radians(_f(data, 50)), math.radians(_f(data, 51)))
        return [(fx(P), False)]
    if et == "CIRCLE":
        c = (_f(data, 10), _f(data, 20))
        P = _arc_pts(c, _f(data, 40), 0.0, 2 * math.pi)[:-1]
        return [(fx(P), True)]
    if et == "ELLIPSE":
        c = np.array([_f(data, 10), _f(data, 20)])
        a = np.array([_f(data, 11), _f(data, 21)])
        nz = _f(data, 230, 1.0)
        b = _f(data, 40, 1.0) * (np.array([-a[1], a[0]]) if nz >= 0 else np.array([a[1], -a[0]]))
        t0, t1 = _f(data, 41, 0.0), _f(data, 42, 2 * math.pi)
        while t1 <= t0:
            t1 += 2 * math.pi
        full = abs(t1 - t0 - 2 * math.pi) < 1e-6
        n = max(8, int(math.ceil((t1 - t0) / math.radians(3.0))))
        t = np.linspace(t0, t1, n + 1)
        P = c + np.outer(np.cos(t), a) + np.outer(np.sin(t), b)
        return [(P[:-1] if full else P, full)]
    if et == "LWPOLYLINE":
        verts = []
        for c, v in data:
            try:
                fv = float(v)
            except ValueError:
                continue
            if c == 10:
                verts.append([fv, 0.0, 0.0])
            elif c == 20 and verts:
                verts[-1][1] = fv
            elif c == 42 and verts:
                verts[-1][2] = fv
        closed = int(_f(data, 70, 0)) & 1 == 1
        return [(fx(_poly_with_bulges(verts, closed)), closed)] if len(verts) >= 2 else []
    if et == "SPLINE":
        deg = int(_f(data, 71, 3))
        knots = _all(data, 40)
        weights = _all(data, 41)
        cx, cy = _all(data, 10), _all(data, 20)
        fxs, fys = _all(data, 11), _all(data, 21)
        closed = int(_f(data, 70, 0)) & 1 == 1
        ctrl = np.column_stack([cx, cy]) if cx and len(cx) == len(cy) else None
        if ctrl is not None and len(ctrl) > deg and len(knots) == len(ctrl) + deg + 1:
            P = _bspline_eval(ctrl, knots, deg, weights, n_out=max(60, 12 * len(ctrl)))
        elif fxs and len(fxs) == len(fys) and len(fxs) >= 2:
            P = _smooth_through(np.column_stack([fxs, fys]), closed)
        elif ctrl is not None and len(ctrl) >= 2:
            P = ctrl
        else:
            return []
        if closed and np.linalg.norm(P[0] - P[-1]) < 1e-9:
            P = P[:-1]
        return [(P, closed)]
    if et == "INSERT" and depth < 4:
        name = next((v for c, v in data if c == 2), "")
        if name not in blocks:
            return []
        base, ents = blocks[name]
        ins = np.array([_f(data, 10), _f(data, 20)])
        sx, sy = _f(data, 41, 1.0), _f(data, 42, 1.0)
        rot = math.radians(_f(data, 50, 0.0))
        R = np.array([[math.cos(rot), -math.sin(rot)], [math.sin(rot), math.cos(rot)]])
        out = []
        for etp, edata in ents:
            for P, cl in _entity_polys(etp, edata, blocks, depth + 1):
                Q = ((np.asarray(P) - base) * [sx, sy]) @ R.T + ins
                out.append((fx(Q), cl))
        return out
    return []


def _smooth_through(F, closed=False, per=16):
    """Smooth curve through fit points (chord-length cubic spline, natural ends)."""
    F = np.asarray(F, float)
    if len(F) < 3:
        return F
    if closed:
        F = np.vstack([F, F[:1]])
    t = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(F, axis=0), axis=1))]
    if t[-1] <= 0:
        return F
    n = len(F)
    h = np.diff(t)
    A = np.zeros((n, n))
    A[0, 0] = A[-1, -1] = 1.0
    for i in range(1, n - 1):
        A[i, i - 1], A[i, i], A[i, i + 1] = h[i - 1], 2 * (h[i - 1] + h[i]), h[i]
    out = []
    tq = np.linspace(0, t[-1], per * (n - 1) + 1)
    for k in range(2):
        y = F[:, k]
        rhs = np.zeros(n)
        rhs[1:-1] = 6 * ((y[2:] - y[1:-1]) / h[1:] - (y[1:-1] - y[:-2]) / h[:-1])
        M = np.linalg.solve(A, rhs)
        i = np.clip(np.searchsorted(t, tq, side="right") - 1, 0, n - 2)
        a, b = t[i + 1] - tq, tq - t[i]
        out.append((M[i] * a ** 3 + M[i + 1] * b ** 3) / (6 * h[i]) + (y[i] / h[i] - M[i] * h[i] / 6) * a
                   + (y[i + 1] / h[i] - M[i + 1] * h[i] / 6) * b)
    P = np.column_stack(out)
    return P[:-1] if closed else P


def _poly_with_bulges(verts, closed):
    pts = [np.array(verts[0][:2], float)]
    n = len(verts)
    segs = n if closed else n - 1
    for i in range(segs):
        a, b = verts[i], verts[(i + 1) % n]
        pts.extend(_bulge_pts(a[:2], b[:2], a[2]))
    P = np.array(pts)
    if closed and len(P) > 2 and np.linalg.norm(P[0] - P[-1]) < 1e-9:
        P = P[:-1]
    return P


def read_dxf(path):
    """-> (list of (points, closed), mm per drawing unit or None)"""
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"AutoCAD Binary DXF"):
        raise ValueError("This is a binary DXF - save it as an ASCII DXF (R12 / 2000 / 2004...) and try again")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    pairs = _dxf_pairs(text)
    insunits = None
    blocks = {}
    entities = []
    i = 0
    while i < len(pairs):
        c, v = pairs[i]
        if c == 0 and v == "SECTION" and i + 1 < len(pairs):
            name = pairs[i + 1][1].upper()
            i += 2
            if name == "HEADER":
                while i < len(pairs) and pairs[i] != (0, "ENDSEC"):
                    if pairs[i] == (9, "$INSUNITS") and i + 1 < len(pairs):
                        try:
                            insunits = int(float(pairs[i + 1][1]))
                        except ValueError:
                            pass
                    i += 1
            elif name == "BLOCKS":
                while i < len(pairs) and pairs[i] != (0, "ENDSEC"):
                    if pairs[i] == (0, "BLOCK"):
                        j = i + 1
                        hdr = []
                        while j < len(pairs) and pairs[j][0] != 0:
                            hdr.append(pairs[j])
                            j += 1
                        bname = next((v for c, v in hdr if c == 2), "")
                        base = np.array([_f(hdr, 10), _f(hdr, 20)])
                        ents, j = _split_entities(pairs, j, ("ENDBLK",))
                        blocks[bname] = (base, _merge_polylines(ents))
                        i = j
                    i += 1
            elif name == "ENTITIES":
                ents, i = _split_entities(pairs, i, ("ENDSEC",))
                entities = _merge_polylines(ents)
            continue
        i += 1
    polys = []
    for et, data in entities:
        if et == "POLYLINE_MERGED":
            verts, closed, flip = data
            if len(verts) >= 2:
                P = _poly_with_bulges(verts, closed)
                if flip:
                    P[:, 0] = -P[:, 0]
                polys.append((P, closed))
            continue
        polys.extend(_entity_polys(et, data, blocks))
    scale = _DXF_INSUNITS.get(insunits) if insunits else None
    return polys, scale


def _merge_polylines(ents):
    """Fold POLYLINE + VERTEX... + SEQEND into one ('POLYLINE_MERGED', (verts, closed, flip)) item."""
    out = []
    i = 0
    while i < len(ents):
        et, data = ents[i]
        if et.upper() == "POLYLINE":
            closed = int(_f(data, 70, 0)) & 1 == 1
            flip = _ocs_flip(data)
            verts = []
            i += 1
            while i < len(ents) and ents[i][0].upper() == "VERTEX":
                vd = ents[i][1]
                if not int(_f(vd, 70, 0)) & 16:          # skip spline frame control points
                    verts.append([_f(vd, 10), _f(vd, 20), _f(vd, 42)])
                i += 1
            if i < len(ents) and ents[i][0].upper() == "SEQEND":
                i += 1
            out.append(("POLYLINE_MERGED", (verts, closed, flip)))
            continue
        out.append((et, data))
        i += 1
    return out


# ============================================================================ SVG
_LEN_RE = re.compile(r"^\s*([-+]?(?:\d*\.\d+|\d+\.?\d*)(?:[eE][-+]?\d+)?)\s*([a-z%]*)\s*$", re.I)
_SVG_UNIT_MM = {"mm": 1.0, "cm": 10.0, "in": 25.4, "pt": 25.4 / 72, "pc": 25.4 / 6, "q": 0.25, "px": 25.4 / 96}


def _num_list(s):
    return [float(x) for x in re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", s or "")]


def _parse_transform(s):
    M = np.eye(3)
    if not s:
        return M
    for name, args in re.findall(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)", s):
        a = _num_list(args)
        T = np.eye(3)
        if name == "matrix" and len(a) >= 6:
            T = np.array([[a[0], a[2], a[4]], [a[1], a[3], a[5]], [0, 0, 1]])
        elif name == "translate" and a:
            T[0, 2] = a[0]
            T[1, 2] = a[1] if len(a) > 1 else 0.0
        elif name == "scale" and a:
            T[0, 0] = a[0]
            T[1, 1] = a[1] if len(a) > 1 else a[0]
        elif name == "rotate" and a:
            r = math.radians(a[0])
            R = np.array([[math.cos(r), -math.sin(r), 0], [math.sin(r), math.cos(r), 0], [0, 0, 1]])
            if len(a) >= 3:
                A = np.eye(3)
                A[:2, 2] = [a[1], a[2]]
                B = np.eye(3)
                B[:2, 2] = [-a[1], -a[2]]
                R = A @ R @ B
            T = R
        elif name == "skewX" and a:
            T[0, 1] = math.tan(math.radians(a[0]))
        elif name == "skewY" and a:
            T[1, 0] = math.tan(math.radians(a[0]))
        M = M @ T
    return M


class _PathScanner:
    def __init__(self, d):
        self.s = d or ""
        self.i = 0

    def _skip(self):
        while self.i < len(self.s) and self.s[self.i] in " \t\r\n,":
            self.i += 1

    def command(self):
        self._skip()
        if self.i < len(self.s) and self.s[self.i].isalpha():
            c = self.s[self.i]
            self.i += 1
            return c
        return None

    def has_number(self):
        self._skip()
        return self.i < len(self.s) and (self.s[self.i].isdigit() or self.s[self.i] in "+-.")

    def number(self):
        self._skip()
        m = re.match(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", self.s[self.i:])
        if not m:
            raise ValueError(f"bad number in SVG path near '{self.s[self.i:self.i + 12]}'")
        self.i += m.end()
        return float(m.group(0))

    def flag(self):
        self._skip()
        c = self.s[self.i]
        if c not in "01":
            raise ValueError("bad arc flag in SVG path")
        self.i += 1
        return c == "1"


def _cubic(p0, p1, p2, p3, n=16):
    t = np.linspace(0, 1, n + 1)[1:, None]
    return ((1 - t) ** 3) * p0 + 3 * ((1 - t) ** 2) * t * p1 + 3 * (1 - t) * t * t * p2 + t ** 3 * p3


def _quad(p0, p1, p2, n=12):
    t = np.linspace(0, 1, n + 1)[1:, None]
    return ((1 - t) ** 2) * p0 + 2 * (1 - t) * t * p1 + t * t * p2


def _svg_arc(p0, rx, ry, phi, large, sweep, p1):
    """SVG elliptical arc (endpoint form) -> points, p0 excluded (SVG spec F.6.5)."""
    if np.allclose(p0, p1):
        return np.empty((0, 2))
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-12 or ry < 1e-12:
        return p1[None, :]
    cp, sp = math.cos(math.radians(phi)), math.sin(math.radians(phi))
    dx, dy = (p0 - p1) / 2
    x1 = cp * dx + sp * dy
    y1 = -sp * dx + cp * dy
    lam = (x1 / rx) ** 2 + (y1 / ry) ** 2
    if lam > 1:
        rx *= math.sqrt(lam)
        ry *= math.sqrt(lam)
    num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    co = math.sqrt(max(0.0, num / den)) if den > 0 else 0.0
    if large == sweep:
        co = -co
    cx1, cy1 = co * rx * y1 / ry, -co * ry * x1 / rx
    cx = cp * cx1 - sp * cy1 + (p0[0] + p1[0]) / 2
    cy = sp * cx1 + cp * cy1 + (p0[1] + p1[1]) / 2

    def ang(u, v):
        a = math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])
        return a
    t1 = ang((1, 0), ((x1 - cx1) / rx, (y1 - cy1) / ry))
    dt = ang(((x1 - cx1) / rx, (y1 - cy1) / ry), ((-x1 - cx1) / rx, (-y1 - cy1) / ry))
    if not sweep and dt > 0:
        dt -= 2 * math.pi
    elif sweep and dt < 0:
        dt += 2 * math.pi
    n = max(4, int(math.ceil(abs(dt) / math.radians(4.0))))
    t = t1 + dt * np.arange(1, n + 1) / n
    X = rx * np.cos(t)
    Y = ry * np.sin(t)
    P = np.column_stack([cp * X - sp * Y + cx, sp * X + cp * Y + cy])
    P[-1] = p1
    return P


def parse_svg_path(d):
    """SVG path data -> list of (points, closed)."""
    sc = _PathScanner(d)
    out = []
    cur = np.zeros(2)
    start = np.zeros(2)
    pts = []
    last_ctrl = None
    last_cmd = ""
    cmd = None

    def flush(closed=False):
        nonlocal pts
        if len(pts) >= 2:
            P = np.array(pts)
            if closed and np.linalg.norm(P[0] - P[-1]) < 1e-9:
                P = P[:-1]
            out.append((P, closed))
        pts = []

    while True:
        c = sc.command()
        if c is None:
            if cmd is None or not sc.has_number():
                break
            c = cmd                     # implicit repeat of the previous command
            if c in "Mm":
                c = "L" if c == "M" else "l"
        rel = c.islower()
        C = c.upper()
        if C == "Z":
            if pts:
                cur = start.copy()
                flush(True)
            cmd = c
            last_cmd, last_ctrl = C, None
            continue
        if C == "M":
            flush()
            p = np.array([sc.number(), sc.number()])
            cur = cur + p if rel else p
            start = cur.copy()
            pts = [cur.copy()]
        elif C in "LHV":
            if C == "L":
                p = np.array([sc.number(), sc.number()])
                cur = cur + p if rel else p
            elif C == "H":
                x = sc.number()
                cur = np.array([cur[0] + x if rel else x, cur[1]])
            else:
                y = sc.number()
                cur = np.array([cur[0], cur[1] + y if rel else y])
            if not pts:
                pts = [start.copy()]
            pts.append(cur.copy())
        elif C in "CS":
            if C == "C":
                p1 = np.array([sc.number(), sc.number()])
                if rel:
                    p1 = p1 + cur
            else:
                p1 = 2 * cur - last_ctrl if last_cmd in "CS" and last_ctrl is not None else cur.copy()
            p2 = np.array([sc.number(), sc.number()])
            p3 = np.array([sc.number(), sc.number()])
            if rel:
                p2, p3 = p2 + cur, p3 + cur
            if not pts:
                pts = [cur.copy()]
            pts.extend(_cubic(cur, p1, p2, p3))
            last_ctrl = p2
            cur = p3
        elif C in "QT":
            if C == "Q":
                p1 = np.array([sc.number(), sc.number()])
                if rel:
                    p1 = p1 + cur
            else:
                p1 = 2 * cur - last_ctrl if last_cmd in "QT" and last_ctrl is not None else cur.copy()
            p2 = np.array([sc.number(), sc.number()])
            if rel:
                p2 = p2 + cur
            if not pts:
                pts = [cur.copy()]
            pts.extend(_quad(cur, p1, p2))
            last_ctrl = p1
            cur = p2
        elif C == "A":
            rx, ry, phi = sc.number(), sc.number(), sc.number()
            large, sweep = sc.flag(), sc.flag()
            p = np.array([sc.number(), sc.number()])
            p = p + cur if rel else p
            if not pts:
                pts = [cur.copy()]
            pts.extend(_svg_arc(cur, rx, ry, phi, large, sweep, p))
            cur = p
        else:
            raise ValueError(f"unsupported SVG path command '{c}'")
        if C not in "CSQT":
            last_ctrl = None
        last_cmd = C
        cmd = c
    flush()
    return out


def _svg_len(s):
    m = _LEN_RE.match(s or "")
    if not m:
        return None, None
    return float(m.group(1)), m.group(2).lower()


def read_svg(path):
    """-> (list of (points, closed) in user units, y up; mm per user unit or None)"""
    import xml.etree.ElementTree as ET
    root = ET.parse(path).getroot()

    def tag(e):
        return e.tag.split("}")[-1] if isinstance(e.tag, str) else ""

    scale = None
    vb = _num_list(root.get("viewBox"))
    wv, wu = _svg_len(root.get("width"))
    if wv is not None and wu in _SVG_UNIT_MM and wu != "px":
        scale = (wv * _SVG_UNIT_MM[wu]) / vb[2] if len(vb) == 4 and vb[2] > 0 else _SVG_UNIT_MM[wu]
    elif wv is not None and wu == "px":
        scale = (wv * _SVG_UNIT_MM["px"]) / vb[2] if len(vb) == 4 and vb[2] > 0 else _SVG_UNIT_MM["px"]
    polys = []
    skip = {"defs", "clipPath", "mask", "pattern", "marker", "title", "desc", "metadata", "style", "text",
            "symbol", "linearGradient", "radialGradient", "filter", "image"}

    def apply(M, P):
        P = np.asarray(P, float)
        Q = np.column_stack([P, np.ones(len(P))]) @ M.T
        return Q[:, :2]

    def g(e, k, d=0.0):
        v, _ = _svg_len(e.get(k))
        return d if v is None else v

    def walk(e, M):
        t = tag(e)
        if t in skip:
            return
        M = M @ _parse_transform(e.get("transform"))
        if t == "path":
            for P, cl in parse_svg_path(e.get("d")):
                polys.append((apply(M, P), cl))
        elif t in ("polyline", "polygon"):
            v = _num_list(e.get("points"))
            if len(v) >= 4:
                P = np.array(v[:len(v) // 2 * 2]).reshape(-1, 2)
                polys.append((apply(M, P), t == "polygon"))
        elif t == "line":
            polys.append((apply(M, [[g(e, "x1"), g(e, "y1")], [g(e, "x2"), g(e, "y2")]]), False))
        elif t == "rect":
            x, y, w, h = g(e, "x"), g(e, "y"), g(e, "width"), g(e, "height")
            rx, ry = g(e, "rx", -1), g(e, "ry", -1)
            if rx < 0 and ry < 0:
                rx = ry = 0.0
            rx = ry if rx < 0 else rx
            ry = rx if ry < 0 else ry
            rx, ry = min(rx, w / 2), min(ry, h / 2)
            if w > 0 and h > 0:
                if rx > 0 and ry > 0:
                    P = []
                    for cx, cy, a0 in ((x + w - rx, y + ry, -90), (x + w - rx, y + h - ry, 0),
                                       (x + rx, y + h - ry, 90), (x + rx, y + ry, 180)):
                        tt = np.radians(np.linspace(a0, a0 + 90, 10))
                        P.extend(np.column_stack([cx + rx * np.cos(tt), cy + ry * np.sin(tt)]))
                    P = np.array(P)
                else:
                    P = np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]])
                polys.append((apply(M, P), True))
        elif t in ("circle", "ellipse"):
            cx, cy = g(e, "cx"), g(e, "cy")
            rx = g(e, "r") if t == "circle" else g(e, "rx")
            ry = g(e, "r") if t == "circle" else g(e, "ry")
            if rx > 0 and ry > 0:
                tt = np.linspace(0, 2 * np.pi, 96, endpoint=False)
                polys.append((apply(M, np.column_stack([cx + rx * np.cos(tt), cy + ry * np.sin(tt)])), True))
        for ch in list(e):
            walk(ch, M)

    walk(root, np.eye(3))
    polys = [(np.column_stack([P[:, 0], -P[:, 1]]), cl) for P, cl in polys]     # SVG y points down
    return polys, scale


# ============================================================================ chaining + outline
def chain_polylines(polys, tol):
    """Join open pieces end to end. -> list of (points, closed)."""
    closed = []
    open_ = []
    for P, cl in polys:
        P = np.asarray(P, float)
        if len(P) < 2:
            continue
        if cl or (len(P) > 2 and np.linalg.norm(P[0] - P[-1]) <= tol):
            if np.linalg.norm(P[0] - P[-1]) <= tol:
                P = P[:-1]
            if len(P) >= 3:
                closed.append((P, True))
        else:
            open_.append(P)
    used = [False] * len(open_)
    chains = []
    for i in range(len(open_)):
        if used[i]:
            continue
        used[i] = True
        ch = [open_[i]]
        grown = True
        while grown:
            grown = False
            head, tail = ch[0][0], ch[-1][-1]
            for j in range(len(open_)):
                if used[j]:
                    continue
                Q = open_[j]
                if np.linalg.norm(Q[0] - tail) <= tol:
                    ch.append(Q[1:] if len(Q) > 1 else Q)
                elif np.linalg.norm(Q[-1] - tail) <= tol:
                    ch.append(Q[::-1][1:])
                elif np.linalg.norm(Q[-1] - head) <= tol:
                    ch.insert(0, Q[:-1])
                elif np.linalg.norm(Q[0] - head) <= tol:
                    ch.insert(0, Q[::-1][:-1])
                else:
                    continue
                used[j] = True
                grown = True
                break
        P = np.vstack([c for c in ch if len(c)])
        if len(P) > 2 and np.linalg.norm(P[0] - P[-1]) <= tol:
            chains.append((P[:-1], True))
        else:
            chains.append((P, False))
    return closed + chains


def _dedupe(P, tol):
    keep = [0]
    for i in range(1, len(P)):
        if np.linalg.norm(P[i] - P[keep[-1]]) > tol:
            keep.append(i)
    return P[keep]


def _mirror_half(P, axis_x, closed):
    """Half outline (both ends / one straight side on x = axis_x) -> full outline."""
    tol = 1e-6 * max(1.0, float(np.ptp(P[:, 1])))
    if closed:
        off = np.abs(P[:, 0] - axis_x) > max(tol, 1e-4 * np.ptp(P[:, 0]))
        n = len(P)
        if off.all() or not off.any():
            return P
        # rotate so the loop starts at the first off-axis point after an on-axis run
        k = next(i for i in range(n) if off[i] and not off[i - 1])
        Q = np.roll(P, -k, axis=0)
        offq = np.roll(off, -k)
        m = int(np.argmin(offq)) if not offq.all() else n     # first on-axis point after the run
        run = Q[:m]
        a, b = P[(k - 1) % n], Q[m % n]                         # the axis points either side of the run
        half = np.vstack([a, run, b])
    else:
        half = P
    half = half.copy()
    half[0, 0] = half[-1, 0] = axis_x
    mir = half[::-1].copy()
    mir[:, 0] = 2 * axis_x - mir[:, 0]
    return np.vstack([half, mir[1:-1]])


def _straight_side_span(P, x_ext, tol):
    on = np.abs(P[:, 0] - x_ext) <= tol
    if on.sum() < 2:
        return 0.0
    return float(np.ptp(P[on, 1]))


def pick_outline(polys, half="Auto"):
    """-> (closed outline N x 2, note text)"""
    allp = np.vstack([P for P, _ in polys if len(P)]) if polys else np.zeros((0, 2))
    if len(allp) < 3:
        raise ValueError("No usable lines, arcs or curves found in the file")
    size = float(np.hypot(*np.ptp(allp, axis=0))) or 1.0
    tol = 1e-3 * size
    chains = chain_polylines(polys, tol)
    notes = []
    closed = [(P, c) for P, c in chains if c and len(P) >= 3]
    if closed:
        P = max(closed, key=lambda pc: abs(polygon_area(pc[0])))[0]
        is_closed = True
        if len(chains) > 1:
            notes.append(f"{len(chains)} loops/pieces found - used the biggest closed loop")
    else:
        P = max(chains, key=lambda pc: float(np.hypot(*np.ptp(pc[0], axis=0))))[0]
        is_closed = False
    P = _dedupe(np.asarray(P, float), 1e-9 * size)
    W, H = float(np.ptp(P[:, 0])), float(np.ptp(P[:, 1]))
    mirror_axis = None
    if half.startswith("Mirror"):
        if not is_closed:
            mirror_axis = (P[0, 0] + P[-1, 0]) / 2
        else:   # the straight side at min or max x is the centreline - pick the longer one
            sl = _straight_side_span(P, P[:, 0].min(), 0.002 * W)
            sr = _straight_side_span(P, P[:, 0].max(), 0.002 * W)
            mirror_axis = P[:, 0].min() if sl >= sr else P[:, 0].max()
    elif half == "Auto":
        if not is_closed and abs(P[0, 0] - P[-1, 0]) <= 0.02 * max(W, 1e-9) and \
                abs(P[0, 1] - P[-1, 1]) > 0.3 * H:
            mirror_axis = (P[0, 0] + P[-1, 0]) / 2
        elif is_closed:   # one straight side over (nearly) the full height = a centreline closing line
            sl = _straight_side_span(P, P[:, 0].min(), 0.002 * W)
            sr = _straight_side_span(P, P[:, 0].max(), 0.002 * W)
            if sl >= 0.85 * H and sr <= 0.6 * H:
                mirror_axis = P[:, 0].min()
            elif sr >= 0.85 * H and sl <= 0.6 * H:
                mirror_axis = P[:, 0].max()
    if mirror_axis is not None:
        P = _mirror_half(P, mirror_axis, is_closed)
        notes.append("half profile mirrored about its centreline")
    elif not is_closed:
        gap = float(np.linalg.norm(P[0] - P[-1]))
        notes.append("outline was open - closed it with a straight line" + (f" ({gap:.3g} units)" if gap else ""))
    if abs(polygon_area(P)) < 1e-9 * size * size:
        raise ValueError("The outline has no area (is the drawing a front view with Y across and Z up?)")
    return P, "; ".join(notes)


def limit_points(P, n=MAX_POINTS):
    """Thin a dense outline to <= n points by arc length, keeping sharp corners."""
    P = np.asarray(P, float)
    if len(P) <= n:
        return P
    Q = np.vstack([P, P[:1]])
    seg = np.linalg.norm(np.diff(Q, axis=0), axis=1)
    s = np.r_[0.0, np.cumsum(seg)]
    keep = set()
    for i in range(len(P)):
        a, b, c = P[i - 1], P[i], P[(i + 1) % len(P)]
        v1, v2 = b - a, c - b
        l1, l2 = np.linalg.norm(v1), np.linalg.norm(v2)
        if l1 > 0 and l2 > 0 and np.dot(v1, v2) / (l1 * l2) < math.cos(math.radians(25)):
            keep.add(i)
    targets = np.linspace(0, s[-1], n - len(keep), endpoint=False)
    idx = set(int(np.argmin(np.abs(s[:-1] - t))) for t in targets) | keep
    return P[sorted(idx)]


def _turn(P, deg):
    a = np.radians(deg)
    ca, sa = np.cos(a), np.sin(a)
    if abs(deg % 90.0) < 1e-9:
        ca, sa = round(ca), round(sa)
    return np.asarray(P, float) @ np.array([[ca, -sa], [sa, ca]]).T


def import_profile(path, units="Auto", half="Auto", rotate=0.0):
    """Read a DXF / SVG front view -> (closed outline in mm (N x 2: lateral, vertical), info text).

    rotate: deg anticlockwise the drawing must be turned to stand upright. Half-profile
    mirroring is done in the turned (upright) frame; the outline is returned UNTURNED so the
    nose cone can store the rotation as a separate, editable setting."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".dxf":
        polys, scale = read_dxf(path)
        kind = "DXF"
    elif ext == ".svg":
        polys, scale = read_svg(path)
        kind = "SVG"
    else:
        raise ValueError("Use a .dxf or .svg file (front view of the chassis front)")
    if not polys:
        raise ValueError(f"No lines, arcs or curves found in the {kind} file")
    unit_note = ""
    if units == "Auto":
        allp = np.vstack([P for P, _ in polys if len(P)])
        raw = float(max(np.ptp(allp[:, 0]), np.ptp(allp[:, 1])))

        def plausible(k):          # a chassis front is somewhere between 5 cm and 3 m across
            return 50.0 <= raw * k <= 3000.0
        if scale is not None and plausible(scale):
            unit_note = f"units from the file ({scale:g} mm per unit)"
        else:
            guess = next((k for k, nm in ((1.0, "mm"), (1000.0, "m"), (10.0, "cm"), (25.4, "inch"))
                          if plausible(k)), 1.0)
            unit_note = (f"file units looked wrong - assumed {dict(((1.0, 'mm'), (1000.0, 'm'), (10.0, 'cm'), (25.4, 'inch')))[guess]}"
                         if scale is not None else
                         f"no units in the file - assumed {dict(((1.0, 'mm'), (1000.0, 'm'), (10.0, 'cm'), (25.4, 'inch')))[guess]}")
            scale = guess
    else:
        scale = _UNIT_MM[units]
        unit_note = f"units: {units}"
    rotate = float(rotate or 0.0)
    if rotate % 360.0:
        polys = [(_turn(Q, rotate) if len(Q) else Q, c) for Q, c in polys]
    P, note = pick_outline(polys, half)
    P = limit_points(P * scale)
    if rotate % 360.0:
        P = _turn(P, -rotate)
        note = (note + "; " if note else "") + f"turned {rotate:g} deg"
    W, H = float(np.ptp(P[:, 0])), float(np.ptp(P[:, 1]))
    info = f"{os.path.basename(path)}: {W:.1f} x {H:.1f} mm ({unit_note}" + (f"; {note}" if note else "") + ")"
    return P, info
