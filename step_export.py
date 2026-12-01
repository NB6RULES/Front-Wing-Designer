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


def build_body(w: StepWriter, name, sections):
    """sections: K sections, each a list of S segments (arrays m_s x 3, all sections alike);
    segment s ends where s+1 starts, the last ends where the first starts. Returns the brep id."""
    K, S = len(sections), len(sections[0])
    flip = _signed_volume(sections, S) < 0
    surfs = [Surface([sections[k][s] for k in range(K)]) for s in range(S)]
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


def _resample(seg, m):
    t = _chord_params(seg)
    tq = np.linspace(0, 1, m)
    return np.column_stack([np.interp(tq, t, seg[:, k]) for k in range(seg.shape[1])])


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
    ye = m.tip_extension_y()
    for ei, e in enumerate(m.elements):
        e2 = copy.deepcopy(e)
        if e2.te_thickness < min_te:
            e2.te_thickness = min_te
            notes.append(f"{e.name}: sharp trailing edge given {min_te} mm thickness for the solid")
        saved = m.elements[ei]
        m.elements[ei] = e2
        try:
            raw = [(st.y, st.sections[ei]) for st in sts]
            if ye is not None:
                raw.append((ye, m.end().sections[ei]))
            secs = []
            for y, sec in raw:
                X, Z = m.section_loop(ei, sec)
                P = car(np.column_stack([X, np.full_like(X, y), Z]))
                secs.append([P, np.vstack([P[-1], P[0]])])          # aerofoil curve + TE line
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
        else:
            bodies.append((e.name, secs))

    ep = m.endplate
    if ep.enabled:
        v = m.endplate_vertices()
        zb, zt = float(v[:, 1].min()), float(v[:, 1].max())
        nz, nx = 26, 40
        zs = zb + (zt - zb) * 0.5 * (1 - np.cos(np.linspace(0, np.pi, nz)))
        secs = []
        for z in zs:
            span = m.endplate_x_span(min(max(z, zb + 1e-6), zt - 1e-6))
            if span is None:
                continue
            xs = span[0] + (span[1] - span[0]) * 0.5 * (1 - np.cos(np.linspace(0, np.pi, nx)))
            zz = np.full_like(xs, z)
            yi, yo = m.endplate_faces_at(xs, zz)
            inner = car(np.column_stack([xs, yi, zz]))[::-1]         # rear -> front
            outer = car(np.column_stack([xs, yo, zz]))               # front -> rear
            secs.append([inner, np.vstack([inner[-1], outer[0]]), outer, np.vstack([outer[-1], inner[0]])])
        if len(secs) >= 2:
            bodies.append(("Endplate", secs))
            if both_sides:
                bodies.append(("Endplate_2", [[mirror(sg) for sg in sec] for sec in secs]))
        if ep.footplate:
            fo = m.footplate_outline(spacing=3.0)
            loop2 = fo
            if _newell(np.column_stack([loop2, np.zeros(len(loop2))]))[2] < 0:
                loop2 = loop2[::-1]
            segs, _ = _split_at_corners(loop2)
            segs = [_resample(sg, max(2, min(60, len(sg)))) if len(sg) > 2 else sg for sg in segs]
            fsecs = []
            for z in (zb, zb + ep.fp_thickness):
                fsecs.append([car(np.column_stack([sg[:, 0], sg[:, 1], np.full(len(sg), z)])) for sg in segs])
            bodies.append(("Footplate", fsecs))
            if both_sides:
                bodies.append(("Footplate_2", [[mirror(sg) for sg in sec] for sec in fsecs]))
    return bodies, notes


def export_step(model, path, both_sides=False):
    bodies, notes = wing_bodies(model, both_sides)
    w = StepWriter()
    breps = [build_body(w, name, secs) for name, secs in bodies]
    ctx_len = w.add("( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) )")
    ctx_ang = w.add("( NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.) )")
    ctx_sol = w.add("( NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT() )")
    unc = w.add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-05),#{ctx_len},'distance_accuracy_value','')")
    ctx = w.add(f"( GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{unc})) "
                f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{ctx_len},#{ctx_ang},#{ctx_sol})) REPRESENTATION_CONTEXT('','') )")
    origin = w.add(f"AXIS2_PLACEMENT_3D('',#{w.pt((0, 0, 0))},#{w.dir((0, 0, 1))},#{w.dir((1, 0, 0))})")
    name = model.settings.wing_name.replace("'", "")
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
    head = ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('Front Wing Designer solid model'),'2;1');\n"
            f"FILE_NAME('{os.path.basename(path)}','{stamp}',(''),(''),'Front Wing Designer','Front Wing Designer','');\n"
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n")
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write(head + "\n".join(w.lines) + "\nENDSEC;\nEND-ISO-10303-21;\n")
    return [b[0] for b in bodies], notes
