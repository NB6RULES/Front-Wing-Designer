"""
step_export.py - writes the front wing as real B-rep solids in a STEP (AP214) file.

No CAD kernel needed: every body is built from tensor-product B-spline surfaces that
interpolate the app's own sections, bounded by exact iso-curves of those surfaces,
closed with planar end caps and stitched into a closed shell:

  * each wing element  -> lofted aerofoil surface + flat trailing-edge face + 2 planar caps
  * endplate           -> inner / outer (straight or curved) faces + front / rear walls + caps
  * footplate          -> plan-outline wall surfaces + top / bottom caps

Everything is written in car coordinates (mm), so the file drops straight onto the car.
"""

from __future__ import annotations

import datetime
import math
import os

import numpy as np


# =====================================================================  B-splines
def _chord_params(P):
    d = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]
    return d / d[-1] if d[-1] > 0 else np.linspace(0, 1, len(P))


def _knots(params, p):
    n = len(params)
    U = np.zeros(n + p + 1)
    U[-(p + 1):] = 1.0
    for j in range(1, n - p):
        U[j + p] = params[j:j + p].mean()
    return U


def _span(n, p, u, U):
    if u >= U[n + 1]:
        return n
    lo, hi = p, n + 1
    mid = (lo + hi) // 2
    while u < U[mid] or u >= U[mid + 1]:
        if u < U[mid]:
            hi = mid
        else:
            lo = mid
        mid = (lo + hi) // 2
    return mid


def _basis(i, u, p, U):
    N = np.zeros(p + 1)
    left = np.zeros(p + 1)
    right = np.zeros(p + 1)
    N[0] = 1.0
    for j in range(1, p + 1):
        left[j] = u - U[i + 1 - j]
        right[j] = U[i + j] - u
        saved = 0.0
        for r in range(j):
            tmp = N[r] / (right[r + 1] + left[j - r])
            N[r] = saved + right[r + 1] * tmp
            saved = left[j - r] * tmp
        N[j] = saved
    return N


def _interp(Q, params, p, U):
    """Control points of the degree-p B-spline (knots U) through Q at params."""
    n = len(Q)
    A = np.zeros((n, n))
    for k, u in enumerate(params):
        i = _span(n - 1, p, u, U)
        A[k, i - p:i + 1] = _basis(i, u, p, U)
    return np.linalg.solve(A, Q)


class Surface:
    """Interpolating B-spline surface through grid D[k][i] (k = section / v, i = along section / u)."""

    def __init__(self, D):
        D = np.asarray(D, float)                     # K x M x 3
        K, M = D.shape[0], D.shape[1]
        self.pu = min(3, M - 1)
        self.pv = min(3, K - 1)
        up = np.mean([_chord_params(D[k]) for k in range(K)], axis=0)
        vp = np.mean([_chord_params(D[:, i]) for i in range(M)], axis=0)
        self.U = _knots(up, self.pu)
        self.V = _knots(vp, self.pv)
        R = np.array([_interp(D[k], up, self.pu, self.U) for k in range(K)])          # K x M
        self.P = np.array([_interp(R[:, i], vp, self.pv, self.V) for i in range(M)])  # M(u) x K(v)
        self.D = D


class BSurf:
    """Explicit B-spline surface: control net P[u][v], knots U, V, degrees pu, pv."""

    def __init__(self, P, U, V, pu, pv):
        self.P = np.asarray(P, float)
        self.U, self.V = np.asarray(U, float), np.asarray(V, float)
        self.pu, self.pv = pu, pv

    def mapped(self, f):
        """Same surface after an affine point map f (N x 3 -> N x 3), e.g. placement or mirroring."""
        nu, nv = self.P.shape[:2]
        return BSurf(f(self.P.reshape(-1, 3)).reshape(nu, nv, 3), self.U, self.V, self.pu, self.pv)

    def value(self, u, v):
        nu, nv = self.P.shape[:2]
        i = _span(nu - 1, self.pu, u, self.U)
        j = _span(nv - 1, self.pv, v, self.V)
        Nu, Nv = _basis(i, u, self.pu, self.U), _basis(j, v, self.pv, self.V)
        return np.einsum("a,b,abk->k", Nu, Nv, self.P[i - self.pu:i + 1, j - self.pv:j + 1])


def strip_surface(rows, t0, t1, breaks=(), kinks=(), fine=(), h=5.0, p=3, V=(0.0, 0.0, 1.0, 1.0)):
    """B-spline surface through 2 rows of points rows[j](t) -> N x 3, t in [t0, t1], linear across.
    Each row is collocated in a cubic spline space with knots every <= h, double knots at C1 breaks,
    triple knots at C0 kinks and graded extra knots next to the points in `fine` (a square-root nose),
    so piecewise-quadratic rows (the endplate faces) are reproduced exactly and lines stay lines."""
    special = [(b, 2) for b in breaks] + [(k, p) for k in kinks]
    special = [(b, m) for b, m in special if t0 + 1e-3 < b < t1 - 1e-3]
    n_int = max(1, int(math.ceil((t1 - t0) / h)))
    reg = [t for t in np.linspace(t0, t1, n_int + 1)[1:-1]
           if all(abs(t - b) > 0.3 * h for b, _ in special)]
    for c in fine:
        for d in (0.05, 0.15, 0.35, 0.7, 1.4, 2.8):
            for t in (c - d, c + d):
                if t0 + 1e-3 < t < t1 - 1e-3 and all(abs(t - b) > 0.02 for b, _ in special):
                    reg.append(t)
    knots = sorted(reg + [b for b, m in special for _ in range(m)])
    U = np.r_[[t0] * (p + 1), knots, [t1] * (p + 1)]
    n = len(U) - p - 1
    g = np.array([U[i + 1:i + p + 1].mean() for i in range(n)])          # Greville abscissae
    g[0], g[-1] = t0, t1
    A = np.zeros((n, n))
    for k, u in enumerate(g):
        i = _span(n - 1, p, u, U)
        A[k, i - p:i + 1] = _basis(i, u, p, U)
    P = np.stack([np.linalg.solve(A, np.asarray(row(g), float)) for row in rows], axis=1)   # n x 2 x 3
    for j, row in enumerate(rows):                                      # pin the corners exactly
        P[0, j], P[-1, j] = np.asarray(row(np.array([t0, t1])), float)
    return BSurf(P, U, V, p, 1)


def graph_cap(fy, x0, x1, z0, z1, breaks=(), kinks=(), fine=(), h=5.0):
    """Surface y = fy(x, z) over [x0, x1] x [z0, z1] (fy linear in z), parametrised by u = x, v = z."""
    rows = [lambda t, z=z: np.column_stack([t, fy(t, np.full_like(t, z)), np.full_like(t, z)]) for z in (z0, z1)]
    return strip_surface(rows, x0, x1, breaks, kinks, fine, h, V=(z0, z0, z1, z1))


def wall_on_caps(ci, co, a, b):
    """Ruled side face along the straight side-view edge a -> b (x, z) whose two long edges are exactly
    the traces of the cap surfaces ci / co (graph_cap surfaces, u = x, v = z, linear in z).
    Along the edge the cap is (cubic spline in x) x (linear in z) = a degree-4 spline with the cap's
    x-knots one multiplicity higher, so collocating in that space reproduces it exactly and the
    side face meets both caps without any gap or overlap."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    L = float(np.linalg.norm(b - a))
    dx = b[0] - a[0]
    ts, p = [], 3
    if abs(dx) > 1e-9:
        p = ci.pu + 1
        kx, mx = _mults(ci.U[ci.pu + 1:-(ci.pu + 1)])
        for x, mult in zip(kx, mx):
            t = (x - a[0]) / dx * L
            if 1e-6 < t < L - 1e-6:
                ts += [t] * min(p, mult + 1)
    U = np.r_[[0.0] * (p + 1), sorted(ts), [L] * (p + 1)]
    n = len(U) - p - 1
    g = np.array([U[i + 1:i + p + 1].mean() for i in range(n)])
    g[0], g[-1] = 0.0, L
    A = np.zeros((n, n))
    for k, u in enumerate(g):
        i = _span(n - 1, p, u, U)
        A[k, i - p:i + 1] = _basis(i, u, p, U)
    q = a + np.outer(g / L, b - a)
    P = np.zeros((n, 2, 3))
    for j, cap in enumerate((ci, co)):
        pts = np.array([cap.value(x, z) for x, z in q])
        P[:, j] = np.linalg.solve(A, pts)
        P[0, j], P[-1, j] = pts[0], pts[-1]
    return BSurf(P, U, (0.0, 0.0, 1.0, 1.0), p, 1)


def _mults(U):
    uniq, mult = [], []
    for u in U:
        if uniq and abs(u - uniq[-1]) < 1e-12:
            mult[-1] += 1
        else:
            uniq.append(float(u))
            mult.append(1)
    return uniq, mult


# =====================================================================  STEP writer
def _r(v):
    s = f"{float(v):.12G}"
    if "E" in s:
        m, e = s.split("E")
        if "." not in m:
            m += "."
        return f"{m}E{e}"
    return s if "." in s else s + "."


class StepWriter:
    def __init__(self):
        self.lines = []
        self.n = 0

    def add(self, txt):
        self.n += 1
        self.lines.append(f"#{self.n}={txt};")
        return self.n

    def pt(self, p):
        return self.add(f"CARTESIAN_POINT('',({_r(p[0])},{_r(p[1])},{_r(p[2])}))")

    def dir(self, d):
        d = np.asarray(d, float)
        d = d / np.linalg.norm(d)
        return self.add(f"DIRECTION('',({_r(d[0])},{_r(d[1])},{_r(d[2])}))")

    def bcurve(self, ctrl, p, U):
        ids = ",".join(f"#{self.pt(c)}" for c in ctrl)
        k, m = _mults(U)
        return self.add(f"B_SPLINE_CURVE_WITH_KNOTS('',{p},({ids}),.UNSPECIFIED.,.F.,.F.,"
                        f"({','.join(map(str, m))}),({','.join(_r(x) for x in k)}),.UNSPECIFIED.)")

    def bsurface(self, S):
        rows = []
        for i in range(S.P.shape[0]):
            rows.append("(" + ",".join(f"#{self.pt(c)}" for c in S.P[i]) + ")")
        ku, mu = _mults(S.U)
        kv, mv = _mults(S.V)
        return self.add(f"B_SPLINE_SURFACE_WITH_KNOTS('',{S.pu},{S.pv},({','.join(rows)}),.UNSPECIFIED.,"
                        f".F.,.F.,.F.,({','.join(map(str, mu))}),({','.join(map(str, mv))}),"
                        f"({','.join(_r(x) for x in ku)}),({','.join(_r(x) for x in kv)}),.UNSPECIFIED.)")

    def plane(self, origin, normal):
        normal = np.asarray(normal, float)
        normal /= np.linalg.norm(normal)
        ref = np.array([1.0, 0, 0]) if abs(normal[0]) < 0.9 else np.array([0, 1.0, 0])
        ref = ref - normal * np.dot(ref, normal)
        ax = self.add(f"AXIS2_PLACEMENT_3D('',#{self.pt(origin)},#{self.dir(normal)},#{self.dir(ref)})")
        return self.add(f"PLANE('',#{ax})")


# =====================================================================  bodies
def _newell(P):
    P = np.asarray(P, float)
    Q = np.roll(P, -1, axis=0)
    return np.array([np.sum((P[:, 1] - Q[:, 1]) * (P[:, 2] + Q[:, 2])),
                     np.sum((P[:, 2] - Q[:, 2]) * (P[:, 0] + Q[:, 0])),
                     np.sum((P[:, 0] - Q[:, 0]) * (P[:, 1] + Q[:, 1]))])


def _signed_volume(sections, nseg):
    """Volume of the data tessellation with side faces in natural (u, v) orientation,
    cap 0 traversed backwards and cap K forwards (the orientation used when not flipped)."""
    vol = 0.0
    K = len(sections)
    for s in range(nseg):
        for k in range(K - 1):
            A, B = sections[k][s], sections[k + 1][s]
            for i in range(len(A) - 1):
                a, b, c, d = A[i], A[i + 1], B[i + 1], B[i]
                vol += np.dot(a, np.cross(b, c)) + np.dot(a, np.cross(c, d))
    for k, sign in ((0, -1), (K - 1, 1)):
        loop = np.vstack([seg[:-1] for seg in sections[k]])
        if sign < 0:
            loop = loop[::-1]
        c0 = loop.mean(axis=0)
        for i in range(len(loop)):
            vol += np.dot(c0, np.cross(loop[i], loop[(i + 1) % len(loop)]))
    return vol / 6.0


def build_body(w: StepWriter, name, sections, cap_grids=None):
    """sections: K sections, each a list of S segments (arrays m_s x 3, all sections alike);
    segment s ends where s+1 starts, the last ends where the first starts. Returns the brep id.
    cap_grids: optional {0: grid, K-1: grid} (nu x nv x 3) -> that cap is a B-spline surface
    through the grid instead of a plane (the section's edges must lie on it)."""
    K, S = len(sections), len(sections[0])
    flip = _signed_volume(sections, S) < 0
    sides = (cap_grids or {}).get("sides", {})                 # exact side faces {segment: BSurf}
    surfs = [sides[s] if s in sides else Surface([sections[k][s] for k in range(K)]) for s in range(S)]
    # vertices at both caps, at the start of every segment
    V = {}
    for kk in (0, K - 1):
        for s in range(S):
            V[(kk, s)] = w.add(f"VERTEX_POINT('',#{w.pt(sections[kk][s][0])})")
    # edges
    bedge = {}
    for kk, vi in ((0, 0), (K - 1, -1)):
        for s in range(S):
            sf = surfs[s]
            c = w.bcurve(sf.P[:, vi], sf.pu, sf.U)
            bedge[(kk, s)] = w.add(f"EDGE_CURVE('',#{V[(kk, s)]},#{V[(kk, (s + 1) % S)]},#{c},.T.)")
    sedge = {}
    for s in range(S):
        sf = surfs[s]
        c = w.bcurve(sf.P[0, :], sf.pv, sf.V)
        sedge[s] = w.add(f"EDGE_CURVE('',#{V[(0, s)]},#{V[(K - 1, s)]},#{c},.T.)")

    def oe(e, fwd):
        return w.add(f"ORIENTED_EDGE('',*,*,#{e},{'.T.' if fwd else '.F.'})")

    def face(loop, surf, same):
        lp = w.add(f"EDGE_LOOP('',({','.join('#' + str(oe(e, f)) for e, f in loop)}))")
        b = w.add(f"FACE_OUTER_BOUND('',#{lp},.T.)")
        return w.add(f"ADVANCED_FACE('',(#{b}),#{surf},{'.T.' if same else '.F.'})")

    faces = []
    for s in range(S):
        loop = [(bedge[(0, s)], True), (sedge[(s + 1) % S], True), (bedge[(K - 1, s)], False), (sedge[s], False)]
        if flip:
            loop = [(e, not f) for e, f in reversed(loop)]
        faces.append(face(loop, w.bsurface(surfs[s]), not flip))
    for kk, fwd in ((0, False), (K - 1, True)):
        fwd = fwd != flip
        order = list(range(S)) if fwd else list(reversed(range(S)))
        loop = [(bedge[(kk, s)], fwd) for s in order]
        pts = np.vstack([sections[kk][s][:-1] for s in range(S)])
        if not fwd:
            pts = pts[::-1]
        normal = _newell(pts)
        if cap_grids and kk in cap_grids and isinstance(cap_grids[kk], BSurf):
            cs = cap_grids[kk]
            a0 = cs.P.shape[0] // 2
            nat = np.cross(cs.P[a0 + 1, 0] - cs.P[a0 - 1, 0], cs.P[a0, -1] - cs.P[a0, 0])  # ~ Su x Sv
            faces.append(face(loop, w.bsurface(cs), bool(np.dot(nat, normal) > 0)))
        elif cap_grids and kk in cap_grids:
            G = np.asarray(cap_grids[kk], float)
            cs = Surface(G)
            i, j = G.shape[0] // 2, G.shape[1] // 2
            nat = np.cross(G[i, j + 1] - G[i, j - 1], G[i + 1, j] - G[i - 1, j])   # ~ Su x Sv
            faces.append(face(loop, w.bsurface(cs), bool(np.dot(nat, normal) > 0)))
        else:
            faces.append(face(loop, w.plane(pts.mean(axis=0), normal), True))
    shell = w.add(f"CLOSED_SHELL('',({','.join('#' + str(f) for f in faces)}))")
    return w.add(f"MANIFOLD_SOLID_BREP('{name}',#{shell})")


# =====================================================================  wing -> sections
def _split_at_corners(loop, angle_deg=25.0):
    """Split a closed polyline at sharp corners (or at min/max x) into open segments."""
    n = len(loop)
    idx = []
    for i in range(n):
        a, b, c = loop[i - 1], loop[i], loop[(i + 1) % n]
        v1, v2 = b - a, c - b
        l1, l2 = np.linalg.norm(v1), np.linalg.norm(v2)
        if l1 > 1e-9 and l2 > 1e-9:
            ang = math.degrees(math.acos(np.clip(np.dot(v1, v2) / (l1 * l2), -1, 1)))
            if ang > angle_deg:
                idx.append(i)
    if len(idx) < 2:
        idx = sorted({int(np.argmin(loop[:, 0])), int(np.argmax(loop[:, 0]))})
    segs = []
    for j, i0 in enumerate(idx):
        i1 = idx[(j + 1) % len(idx)]
        if i1 > i0:
            seg = loop[i0:i1 + 1]
        else:
            seg = np.vstack([loop[i0:], loop[:i1 + 1]])
        segs.append(seg)
    return segs, idx


def _outline_pieces(verts, r, n_arc=11):
    """Rounded polygon split into its real pieces: straight edges and corner arcs (2-D)."""
    V = np.asarray(verts, float)
    N = len(V)
    corners = []                                  # per vertex: (tangent-in, arc points, tangent-out)
    for i in range(N):
        p0, p1, p2 = V[i - 1], V[i], V[(i + 1) % N]
        v1, v2 = p0 - p1, p2 - p1
        l1, l2 = np.linalg.norm(v1), np.linalg.norm(v2)
        u1, u2 = v1 / l1, v2 / l2
        ang = math.acos(float(np.clip(np.dot(u1, u2), -1, 1)))
        if r <= 0 or ang < 1e-3 or abs(ang - math.pi) < 1e-3:
            corners.append((p1, None, p1))
            continue
        d = min(r / math.tan(ang / 2), 0.45 * l1, 0.45 * l2)
        rr = d * math.tan(ang / 2)
        t1, t2 = p1 + u1 * d, p1 + u2 * d
        bis = (u1 + u2) / np.linalg.norm(u1 + u2)
        cen = p1 + bis * (rr / math.sin(ang / 2))
        a1 = math.atan2(t1[1] - cen[1], t1[0] - cen[0])
        a2 = math.atan2(t2[1] - cen[1], t2[0] - cen[0])
        da = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi
        arc = np.array([cen + rr * np.array([math.cos(a1 + da * k / (n_arc - 1)),
                                               math.sin(a1 + da * k / (n_arc - 1))]) for k in range(n_arc)])
        corners.append((t1, arc, t2))
    pieces = []
    for i in range(N):
        _, arc, t_out = corners[i]
        if arc is not None:
            pieces.append(("arc", arc))
        t_in_next = corners[(i + 1) % N][0]
        if np.linalg.norm(t_in_next - t_out) > 1e-6:
            pieces.append(("line", np.array([t_out, t_in_next])))
    return pieces


def _resample(seg, m):
    t = _chord_params(seg)
    tq = np.linspace(0, 1, m)
    return np.column_stack([np.interp(tq, t, seg[:, k]) for k in range(seg.shape[1])])


SPAN_STEP = 20.0     # mm between generated sections along the span


def _refine_loop(P, k):
    """Insert k-1 points between neighbours of an open aerofoil polyline with a chord-length cubic
    spline (planar input stays planar)."""
    P = np.asarray(P, float)
    t = _chord_params(P)
    tq = np.concatenate([np.linspace(t[i], t[i + 1], k, endpoint=False) for i in range(len(P) - 1)] + [[1.0]])
    import wing_core
    return np.column_stack([wing_core.natural_cubic(t, P[:, j], tq) for j in range(3)])


def wing_bodies(model, both_sides=False, min_te=0.1):
    """Return [(name, sections)] in car coordinates (mm)."""
    import copy
    m = model
    sign = m.side_sign()
    yc = m.to_car(np.array([[0.0, 0.0, 0.0]]))[0][1]          # car centreline Y
    notes = []

    def car(P):           # internal (x, y_unsigned, z) -> car
        return m.to_car(P)

    def mirror(P):
        Q = P.copy()
        Q[:, 1] = 2 * yc - Q[:, 1]
        return Q

    bodies = []
    sts = m.stations_sorted()
    breaks_ep = m.endplate_face_breaks()[0] if m.endplate.enabled else []
    for ei, e in enumerate(m.elements):
        e2 = copy.deepcopy(e)
        if e2.te_thickness < min_te:
            e2.te_thickness = min_te
            notes.append(f"{e.name}: sharp trailing edge given {min_te} mm thickness for the solid")
        saved = m.elements[ei]
        m.elements[ei] = e2
        try:
            def sec_of(P3):
                P = car(P3)
                return [P, np.vstack([P[-1], P[0]])]                 # aerofoil curve + TE line
            # true aerofoil sections every <= SPAN_STEP mm: section PARAMETERS are interpolated
            # (monotone, no overshoot) instead of point positions, so thin trailing edges and
            # curled tips can never fold through themselves
            trim = m.tip_trim(ei)
            y_end = trim[0] if trim is not None else sts[-1].y
            ys = []
            for a_, b_ in zip(sts, sts[1:]):
                if a_.y >= y_end - 1e-6:
                    break
                bb = min(b_.y, y_end)
                k = max(1, int(math.ceil((bb - a_.y) / SPAN_STEP)))
                ys.extend(np.linspace(a_.y, bb, k, endpoint=False))
            ys.append(y_end)
            secs = [sec_of(m.section_points3d(ei, m.section_at(ei, y, smooth=True), y)) for y in ys]
            # tip piece = its own straight (ruled) body from the last profile to the endplate mid-surface:
            # a curled tip turns sharply into it, which a smooth spanwise loft cannot follow without folding
            ext, ext_cap = None, None
            if trim is not None:
                yc_, P0, P1, planar = trim
                if planar:                              # flat end face inside the plate (exact)
                    ext = [secs[-1], sec_of(P1)]
                else:                                   # end on the curved mid-surface: B-spline end cap,
                    P0d = _refine_loop(P0, 4)           # dense loop so its edge hugs the cap surface
                    P1d = P0d.copy()
                    P1d[:, 1] = m.endplate_mid_y(P0d[:, 0], P0d[:, 2])
                    ext = [sec_of(P0d), sec_of(P1d)]
                    x0, x1 = float(P1[:, 0].min()) - 8.0, float(P1[:, 0].max()) + 8.0
                    z0, z1 = float(P1[:, 2].min()) - 8.0, float(P1[:, 2].max()) + 8.0
                    ext_cap = graph_cap(lambda x, z: m.endplate_mid_y(x, z), x0, x1, z0, z1,
                                        breaks=[b for b in breaks_ep if x0 < b < x1]).mapped(car)
        finally:
            m.elements[ei] = saved
        if both_sides:
            mir = [[mirror(seg) for seg in sec] for sec in secs]
            if sts[0].y < 0.5:      # one body straight across the centreline
                full = list(reversed(mir[1:])) + secs
                bodies.append((e.name, full))
            else:
                bodies.append((e.name + "_R" if sign > 0 else e.name + "_L", secs))
                bodies.append((e.name + "_L" if sign > 0 else e.name + "_R", list(reversed(mir))))
            if ext:
                bodies.append((e.name + "_tip", ext, {1: ext_cap} if ext_cap is not None else None))
                bodies.append((e.name + "_tip_2", [[mirror(seg) for seg in sec] for sec in ext],
                               {1: ext_cap.mapped(mirror)} if ext_cap is not None else None))
        else:
            bodies.append((e.name, secs))
            if ext:
                bodies.append((e.name + "_tip", ext, {1: ext_cap} if ext_cap is not None else None))

    ep = m.endplate
    if ep.enabled:
        v = m.endplate_vertices()
        zb = float(v[:, 1].min())
        ol = m.endplate_outline(spacing=3.0)                      # rounded outline in (x, z)
        flat = m.endplate_is_flat()
        breaks, kinks, fine = m.endplate_face_breaks()
        caps, ci, co = None, None, None
        if not flat:                                              # curved faces: B-spline caps
            bx = (ol[:, 0].min() - 6, ol[:, 0].max() + 6, ol[:, 1].min() - 6, ol[:, 1].max() + 6)
            ci = graph_cap(lambda x, z: m.endplate_faces_at(x, z)[0], *bx, breaks, kinks, fine)
            co = graph_cap(lambda x, z: m.endplate_faces_at(x, z)[1], *bx, breaks, kinks, fine)
        segs2d, walls = [], {}
        for kind, pts in _outline_pieces(v, ep.corner_r):
            if kind == "line" and not flat:                       # straight in side view, curved in 3-D
                walls[len(segs2d)] = wall_on_caps(ci, co, pts[0], pts[-1]).mapped(car)
                L = float(np.linalg.norm(pts[1] - pts[0]))
                n = max(4, min(150, int(L / 4.0) + 2))
                pts = pts[0] + np.outer(np.linspace(0.0, 1.0, n), pts[1] - pts[0])
            segs2d.append(pts)
        inner_secs, outer_secs = [], []
        for sg in segs2d:
            if flat:
                yi, yo = m.endplate_faces_at(sg[:, 0], sg[:, 1])
            else:                                                 # points on the caps themselves
                yi = np.array([ci.value(x, z)[1] for x, z in sg])
                yo = np.array([co.value(x, z)[1] for x, z in sg])
            inner_secs.append(car(np.column_stack([sg[:, 0], yi, sg[:, 1]])))
            outer_secs.append(car(np.column_stack([sg[:, 0], yo, sg[:, 1]])))
        secs = [inner_secs, outer_secs]                           # ruled wall through the thickness
        if not flat:
            caps = {0: ci.mapped(car), 1: co.mapped(car), "sides": walls}
        bodies.append(("Endplate", secs, caps))
        if both_sides:
            mc = {0: caps[0].mapped(mirror), 1: caps[1].mapped(mirror),
                  "sides": {k: c.mapped(mirror) for k, c in walls.items()}} if caps else None
            bodies.append(("Endplate_2", [[mirror(sg) for sg in sec] for sec in secs], mc))
        if ep.footplate:
            vv = m.endplate_vertices()
            x0 = vv[:, 0].min() + ep.fp_inset_front
            x1 = vv[:, 0].max() - ep.fp_inset_rear
            if m.endplate_is_flat():                    # rectangle: straight edges + exact corner arcs
                y_in, y_out = m.endplate_faces_y()
                y0, y1 = max(0.0, y_in - ep.fp_inboard), y_out + ep.fp_outboard
                rect = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], float)
                r = min(ep.corner_r, 0.45 * (y1 - y0), 0.45 * (x1 - x0))
                segs = [pts for _, pts in _outline_pieces(rect, r)]
            else:                                       # follows the curved plate: 2 curved sides, 2 lines
                xs = np.linspace(x0, x1, 24)
                yi, yo = m.endplate_faces_at(xs, np.full_like(xs, zb))
                inner = np.column_stack([xs, np.maximum(0.0, yi - ep.fp_inboard)])
                outer = np.column_stack([xs, yo + ep.fp_outboard])
                segs = [inner, np.array([inner[-1], outer[-1]]), outer[::-1], np.array([outer[0], inner[0]])]
            if _newell(np.column_stack([np.vstack([sg[:-1] for sg in segs]),
                                        np.zeros(sum(len(sg) - 1 for sg in segs))]))[2] < 0:
                segs = [sg[::-1] for sg in reversed(segs)]
            fsecs = []
            for z in (zb, zb + ep.fp_thickness):
                fsecs.append([car(np.column_stack([sg[:, 0], sg[:, 1], np.full(len(sg), z)])) for sg in segs])
            bodies.append(("Footplate", fsecs))
            if both_sides:
                bodies.append(("Footplate_2", [[mirror(sg) for sg in sec] for sec in fsecs]))
    bodies = [b if len(b) == 3 else (b[0], b[1], None) for b in bodies]
    return bodies, notes


def export_step(model, path, both_sides=False):
    bodies, notes = wing_bodies(model, both_sides)
    write_step(path, model.settings.wing_name, bodies)
    return [b[0] for b in bodies], notes


def write_step(path, product_name, bodies, description="Front Wing Designer solid model"):
    """Write closed bodies [(name, sections, caps or None)] (car coordinates, mm) to a STEP AP214 file."""
    w = StepWriter()
    breps = [build_body(w, name, secs, caps) for name, secs, caps in bodies]
    ctx_len = w.add("( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) )")
    ctx_ang = w.add("( NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.) )")
    ctx_sol = w.add("( NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT() )")
    unc = w.add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-05),#{ctx_len},'distance_accuracy_value','')")
    ctx = w.add(f"( GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{unc})) "
                f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{ctx_len},#{ctx_ang},#{ctx_sol})) REPRESENTATION_CONTEXT('','') )")
    origin = w.add(f"AXIS2_PLACEMENT_3D('',#{w.pt((0, 0, 0))},#{w.dir((0, 0, 1))},#{w.dir((1, 0, 0))})")
    name = str(product_name).replace("'", "")
    rep = w.add(f"ADVANCED_BREP_SHAPE_REPRESENTATION('{name}',(#{origin},"
                f"{','.join('#' + str(b) for b in breps)}),#{ctx})")
    app = w.add("APPLICATION_CONTEXT('core data for automotive mechanical design processes')")
    w.add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{app})")
    pctx = w.add(f"PRODUCT_CONTEXT('',#{app},'mechanical')")
    prod = w.add(f"PRODUCT('{name}','{name}','',(#{pctx}))")
    w.add(f"PRODUCT_RELATED_PRODUCT_CATEGORY('part',$,(#{prod}))")
    pdf = w.add(f"PRODUCT_DEFINITION_FORMATION('','',#{prod})")
    pdctx = w.add(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{app},'design')")
    pd = w.add(f"PRODUCT_DEFINITION('design','',#{pdf},#{pdctx})")
    pds = w.add(f"PRODUCT_DEFINITION_SHAPE('','',#{pd})")
    w.add(f"SHAPE_DEFINITION_REPRESENTATION(#{pds},#{rep})")
    stamp = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    head = (f"ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('{description}'),'2;1');\n"
            f"FILE_NAME('{os.path.basename(path)}','{stamp}',(''),(''),'Front Wing Designer','Front Wing Designer','');\n"
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n")
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write(head + "\n".join(w.lines) + "\nENDSEC;\nEND-ISO-10303-21;\n")
