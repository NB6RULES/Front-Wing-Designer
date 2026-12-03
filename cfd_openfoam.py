"""
cfd_openfoam.py - quick OpenFOAM CFD of the aero package from inside the app
=============================================================================

What it does
  1. Turns the parts you tick (front wing, rear wing, nose cone) into watertight STL surfaces - one
     file per element / endplate so forces come out per element - plus an optional car body
     (STL / OBJ / PLY read here, STEP / IGES converted inside WSL with gmsh).
  2. Writes a complete steady RANS case for ESI OpenFOAM (openfoam.com, v1912 ... v25xx):
     blockMesh box with a MOVING GROUND, snappyHexMesh around the parts, k-omega SST, simpleFoam,
     force function objects per part / element and for the whole package.
  3. Runs it inside WSL Ubuntu (the case is copied into the Linux home - much faster than /mnt/c)
     and streams the log back: live residuals, live forces, then a results table with downforce,
     drag, SCz / SCx (m2), L/D and the aero balance (front axle share).

CFD frame (what the case uses): x = flow direction (rearward), y = lateral (car centreline y = 0),
z = up (ground z = 0), metres. The half-car option meshes y >= 0 with a symmetry plane and doubles
the forces.
"""

from __future__ import annotations

import json
import math
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, asdict, fields

import numpy as np

from nose_core import ear_clip

CFD_MESH_LEVELS = ["Coarse", "Medium", "Fine"]
CAR_UNITS = ["mm", "m", "inch"]
CAR_EXTS_DIRECT = (".stl", ".obj", ".ply")
CAR_EXTS_GMSH = (".step", ".stp", ".iges", ".igs", ".brep")
CAR_EXTS = CAR_EXTS_DIRECT + CAR_EXTS_GMSH
COPY_BACK = ["Forces + logs only", "Full results (for ParaView)"]
PART_KEYS = {"front": "frontWing", "rear": "rearWing", "nose": "nose", "car": "car"}


@dataclass
class CfdSettings:
    speed: float = 50.0                 # m/s
    rho: float = 1.205                  # kg/m3
    nu: float = 1.5e-5                  # m2/s
    use_front: bool = True
    use_rear: bool = False
    use_nose: bool = False
    car_file: str = ""                  # optional car body (STL / OBJ / PLY / STEP / IGES)
    car_units: str = "mm"
    half_model: bool = True             # symmetry plane at the car centreline
    mesh: str = "Coarse"
    layers: bool = True
    iterations: int = 600
    n_procs: int = 0                    # 0 = all cores in WSL
    wsl_distro: str = ""                # "" = default distro
    base_dir: str = ""                  # where cases are written on Windows
    case_name: str = "run01"
    wheelbase: float = 2680.0           # mm (F4: 2670 - 2683)
    copy_back: str = "Forces + logs only"


def cfd_from_dict(d):
    names = {f.name for f in fields(CfdSettings)}
    s = CfdSettings(**{k: v for k, v in (d or {}).items() if k in names})
    if s.mesh not in CFD_MESH_LEVELS:
        s.mesh = "Coarse"
    if s.car_units not in CAR_UNITS:
        s.car_units = "mm"
    if s.copy_back not in COPY_BACK:
        s.copy_back = COPY_BACK[0]
    return s


# =============================================================================== triangle helpers
def _plane_axes(P):
    """Two in-plane unit axes of a (nearly) planar loop."""
    P = np.asarray(P, float)
    Q = np.roll(P, -1, axis=0)
    n = np.array([np.sum((P[:, 1] - Q[:, 1]) * (P[:, 2] + Q[:, 2])),
                  np.sum((P[:, 2] - Q[:, 2]) * (P[:, 0] + Q[:, 0])),
                  np.sum((P[:, 0] - Q[:, 0]) * (P[:, 1] + Q[:, 1]))])
    n /= max(np.linalg.norm(n), 1e-30)
    a = np.array([1.0, 0, 0]) if abs(n[0]) < 0.9 else np.array([0, 1.0, 0])
    a = a - n * np.dot(a, n)
    a /= np.linalg.norm(a)
    return a, np.cross(n, a)


def cap_tris(loop3, offset):
    """Triangles closing a planar loop (indices offset into the vertex list)."""
    a, b = _plane_axes(loop3)
    P2 = np.column_stack([loop3 @ a, loop3 @ b])
    return [(offset + i, offset + j, offset + k) for i, j, k in ear_clip(P2)]


def tube_tris(n_rings, m, offset=0):
    """Quads (as triangles) between consecutive closed rings of m points each."""
    F = []
    for r in range(n_rings - 1):
        a, b = offset + r * m, offset + (r + 1) * m
        for i in range(m):
            j = (i + 1) % m
            F.append((a + i, b + i, b + j))
            F.append((a + i, b + j, a + j))
    return F


def _ccw(P, a, b, c):
    return (P[b][0] - P[a][0]) * (P[c][1] - P[a][1]) - (P[b][1] - P[a][1]) * (P[c][0] - P[a][0])


def _incircle(P, a, b, c, d):
    """> 0 when d lies inside the circumcircle of the counter-clockwise triangle (a, b, c)."""
    ax, ay = P[a][0] - P[d][0], P[a][1] - P[d][1]
    bx, by = P[b][0] - P[d][0], P[b][1] - P[d][1]
    cx, cy = P[c][0] - P[d][0], P[c][1] - P[d][1]
    return ((ax * ax + ay * ay) * (bx * cy - cx * by) - (bx * bx + by * by) * (ax * cy - cx * ay)
            + (cx * cx + cy * cy) * (ax * by - bx * ay))


def refine_interior(P2, F, hmax):
    """Constrained-Delaunay refinement of a 2-D triangulation: Lawson edge flips + midpoint splits of
    interior edges longer than hmax. Boundary edges are never touched, so the result still matches
    the walls around it. -> (P2, F) with counter-clockwise triangles."""
    P = [tuple(p) for p in np.asarray(P2, float)]
    T = []
    for f in F:
        a, b, c = f
        T.append([a, b, c] if _ccw(P, a, b, c) > 0 else [a, c, b])

    def edge_map():
        em = {}
        for ti, (a, b, c) in enumerate(T):
            for u, v in ((a, b), (b, c), (c, a)):
                em.setdefault((min(u, v), max(u, v)), []).append(ti)
        return em

    def flip_all():
        for _ in range(60):
            em = edge_map()
            flipped = 0
            busy = set()
            for (u, v), ts in em.items():
                if len(ts) != 2 or busy.intersection(ts):
                    continue
                t1, t2 = ts
                c = next(x for x in T[t1] if x not in (u, v))
                d = next(x for x in T[t2] if x not in (u, v))
                # orient so that (u, v, c) is CCW
                if _ccw(P, u, v, c) < 0:
                    u, v = v, u
                if _incircle(P, u, v, c, d) > 1e-12:
                    if _ccw(P, u, d, c) > 1e-14 and _ccw(P, d, v, c) > 1e-14:   # convex quad -> flip
                        T[t1] = [u, d, c]
                        T[t2] = [d, v, c]
                        busy.update(ts)
                        flipped += 1
            if not flipped:
                return

    flip_all()
    for _ in range(60):
        em = edge_map()
        long_e = []
        for e, ts in em.items():
            if len(ts) == 2:
                L = math.hypot(P[e[1]][0] - P[e[0]][0], P[e[1]][1] - P[e[0]][1])
                if L > hmax:
                    long_e.append((L, e))
        if not long_e:
            break
        long_e.sort(reverse=True)
        touched = set()
        for L, e in long_e:
            ts = em[e]
            if touched.intersection(ts):
                continue
            touched.update(ts)
            mid = len(P)
            P.append(((P[e[0]][0] + P[e[1]][0]) / 2, (P[e[0]][1] + P[e[1]][1]) / 2))
            for ti in ts:
                f = T[ti]
                k = next(k for k in range(3) if {f[k], f[(k + 1) % 3]} == set(e))
                a, b, c = f[k], f[(k + 1) % 3], f[(k + 2) % 3]
                T[ti] = [a, mid, c]
                T.append([mid, b, c])
        flip_all()
    return np.array(P, float), [tuple(f) for f in T]


def orient_consistent(F):
    """Make neighbouring triangles agree on orientation (each shared edge runs opposite ways)."""
    F = np.array(F, int).reshape(-1, 3)
    edge_t = {}
    for ti, (a, b, c) in enumerate(F):
        for u, v in ((a, b), (b, c), (c, a)):
            edge_t.setdefault((min(u, v), max(u, v)), []).append(ti)
    done = np.zeros(len(F), bool)
    for seed in range(len(F)):
        if done[seed]:
            continue
        done[seed] = True
        stack = [seed]
        while stack:
            ti = stack.pop()
            a, b, c = F[ti]
            for u, v in ((a, b), (b, c), (c, a)):
                ts = edge_t[(min(u, v), max(u, v))]
                if len(ts) != 2:
                    continue
                tj = ts[0] if ts[1] == ti else ts[1]
                if done[tj]:
                    continue
                fa, fb, fc = F[tj]
                same = (fa, fb) == (u, v) or (fb, fc) == (u, v) or (fc, fa) == (u, v)
                if same:                       # neighbour runs the shared edge the same way -> flip it
                    F[tj] = F[tj][::-1]
                done[tj] = True
                stack.append(tj)
    return F


class TriMesh:
    def __init__(self):
        self.V = []
        self.F = []
        self.n = 0

    def add(self, V, F):
        """Add one closed body: consistent orientation, outward normals (positive signed volume)."""
        V = np.asarray(V, float)
        F = orient_consistent(F)
        A, B, C = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
        if np.einsum("ij,ij->i", A, np.cross(B, C)).sum() < 0:
            F = F[:, ::-1]
        self.V.append(V)
        self.F.append(F + self.n)
        self.n += len(V)

    def arrays(self):
        if not self.V:
            return np.zeros((0, 3)), np.zeros((0, 3), int)
        return np.vstack(self.V), np.vstack(self.F)


def _closed_tube(rings):
    """rings: list of m x 3 closed loops (same m) -> watertight (V, F) with planar end caps."""
    m = len(rings[0])
    V = np.vstack(rings)
    F = tube_tris(len(rings), m)
    F += [f[::-1] for f in cap_tris(rings[0], 0)]
    F += cap_tris(rings[-1], (len(rings) - 1) * m)
    return V, F


# =============================================================================== parts -> surfaces
def wing_regions(model, min_te=0.1):
    """{region: (V, F)} for a wing (both sides, car coordinates, mm). Regions: one per element (its tip
    piece included) and 'Endplate' (with the footplate)."""
    import copy
    from step_export import SPAN_STEP
    m = model
    sts = m.stations_sorted()
    yc = m.to_car(np.array([[0.0, 0.0, 0.0]]))[0][1]

    def mirror(P):
        Q = np.array(P, float)
        Q[:, 1] = 2 * yc - Q[:, 1]
        return Q
    regions = {}
    for ei, e in enumerate(m.elements):
        e2 = copy.deepcopy(e)
        e2.te_thickness = max(e2.te_thickness, min_te)
        saved = m.elements[ei]
        m.elements[ei] = e2
        try:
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
            rings = [m.to_car(m.section_points3d(ei, m.section_at(ei, y, smooth=True), y)) for y in ys]
            cap_end = None
            if trim is not None:
                _, P0, P1, planar = trim
                rings.append(m.to_car(P1))
                if not planar:
                    cap_end = P1
        finally:
            m.elements[ei] = saved
        mesh = TriMesh()
        mrings = [mirror(r) for r in rings]
        if sts[0].y < 0.5:                                  # one body across the centreline
            full = list(reversed(mrings[1:])) + rings
            bodies = [(full, cap_end, True)]
        else:
            bodies = [(rings, cap_end, False), (mrings, cap_end, "mirror")]
        for rr, cend, kind in bodies:
            if cend is None:
                V, F = _closed_tube(rr)
                if kind is True:                            # both ends are mirrored tip caps
                    pass
                mesh.add(V, F)
            else:                                           # curved end cap on the endplate mid-surface
                mesh.add(*_tube_curved_end(m, rr, cend, mirrored=(kind == "mirror"), both=(kind is True),
                                           mirror_fn=mirror))
        regions[e.name] = mesh.arrays()
    ep = m.endplate
    if ep.enabled:
        mesh = TriMesh()
        V, F = _endplate_body(m)
        mesh.add(V, F)
        mesh.add(mirror(V), F)
        if ep.footplate:
            V, F = _footplate_body(m)
            mesh.add(V, F)
            mesh.add(mirror(V), F)
        regions["Endplate"] = mesh.arrays()
    return regions


def _curved_cap(m, end_int, offset, hmax=12.0):
    """Cap on the endplate mid-surface bounded by the internal-coord loop end_int (N x 3)."""
    P2 = end_int[:, [0, 2]]
    F = [(offset + i, offset + j, offset + k) for i, j, k in ear_clip(P2)]
    loc = [(a - offset, b - offset, c - offset) for a, b, c in F]
    Q2, loc = refine_interior(P2, loc, hmax)
    Vn = np.column_stack([Q2[:, 0], m.endplate_mid_y(Q2[:, 0], Q2[:, 1]), Q2[:, 1]])
    Vn[:len(end_int), 1] = end_int[:, 1]
    return Vn, loc


def _tube_curved_end(m, rings, end_int, mirrored, both, mirror_fn):
    """Tube whose last ring lies on the curved endplate mid-surface (and first ring too when the
    element runs across the centreline)."""
    mpts = len(rings[0])
    V = np.vstack(rings)
    F = tube_tris(len(rings), mpts)
    Vc, Fc = _curved_cap(m, end_int, 0)
    Vc = m.to_car(Vc)
    if mirrored:
        Vc = mirror_fn(Vc)
    # the cap's first mpts vertices ARE the last ring - reuse them
    last0 = (len(rings) - 1) * mpts
    extra = Vc[mpts:]
    base = len(V)

    def remap(i):
        return last0 + i if i < mpts else base + i - mpts
    F += [tuple(remap(i) for i in f) for f in Fc]
    V = np.vstack([V, extra])
    if both:                                                # first ring = mirrored tip on the other side
        Vm = mirror_fn(Vc)
        base2 = len(V)

        def remap2(i):
            return i if i < mpts else base2 + i - mpts
        F += [tuple(remap2(i) for i in f)[::-1] for f in Fc]
        V = np.vstack([V, Vm[mpts:]])
    else:
        F += [f[::-1] for f in cap_tris(rings[0], 0)]
    return V, F


def _endplate_body(m, hmax=15.0):
    """Endplate (car coords, one side): walls around the outline + inner / outer faces."""
    ol = m.endplate_outline(spacing=3.0)
    n = len(ol)
    yi, yo = m.endplate_faces_at(ol[:, 0], ol[:, 1])
    inner = np.column_stack([ol[:, 0], yi, ol[:, 1]])
    outer = np.column_stack([ol[:, 0], yo, ol[:, 1]])
    F = tube_tris(2, n)
    tris = ear_clip(ol)
    flat = m.endplate_is_flat()
    if flat:
        V = np.vstack([inner, outer])
        F += [f[::-1] for f in tris]
        F += [tuple(n + i for i in f) for f in tris]
        return m.to_car(V), F
    Q2, tf = refine_interior(ol, tris, hmax)
    qi, qo = m.endplate_faces_at(Q2[:, 0], Q2[:, 1])
    Vi = np.column_stack([Q2[:, 0], qi, Q2[:, 1]])
    Vo = np.column_stack([Q2[:, 0], qo, Q2[:, 1]])
    k = len(Q2)
    V = np.vstack([inner, outer, Vi[n:], Vo[n:]])

    def ii(i):
        return i if i < n else 2 * n + (i - n)

    def oo(i):
        return n + i if i < n else 2 * n + (k - n) + (i - n)
    F += [tuple(ii(i) for i in f)[::-1] for f in tf]
    F += [tuple(oo(i) for i in f) for f in tf]
    return m.to_car(V), F


def _footplate_body(m):
    ep = m.endplate
    fo = m.footplate_outline(spacing=4.0)
    zb = float(m.endplate_vertices()[:, 1].min())
    lo = np.column_stack([fo[:, 0], fo[:, 1], np.full(len(fo), zb)])
    hi = np.column_stack([fo[:, 0], fo[:, 1], np.full(len(fo), zb + ep.fp_thickness)])
    return _closed_tube([m.to_car(lo), m.to_car(hi)])


def nose_regions(nm):
    V, F = nm.triangles()
    mesh = TriMesh()
    mesh.add(nm.to_car(V), F)            # orientation is fixed in car coordinates (the car axes can mirror)
    return {"Nose": mesh.arrays()}


# =============================================================================== car body files
def read_stl(path):
    with open(path, "rb") as f:
        data = f.read()
    if len(data) >= 84:
        n = struct.unpack("<I", data[80:84])[0]
        if 84 + 50 * n == len(data):
            arr = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]),
                                count=n, offset=84)
            V = arr["v"].reshape(-1, 3).astype(float)
            return V, np.arange(len(V)).reshape(-1, 3)
    txt = data.decode("utf-8", errors="replace")
    vals = re.findall(r"vertex\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)", txt)
    if not vals:
        raise ValueError("No triangles found in the STL file")
    V = np.array(vals, float)
    V = V[:len(V) // 3 * 3]
    return V, np.arange(len(V)).reshape(-1, 3)


def read_obj(path):
    V, F = [], []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for ln in f:
            if ln.startswith("v "):
                p = ln.split()
                V.append([float(p[1]), float(p[2]), float(p[3])])
            elif ln.startswith("f "):
                idx = []
                for tok in ln.split()[1:]:
                    i = int(tok.split("/")[0])
                    idx.append(i - 1 if i > 0 else len(V) + i)
                for k in range(1, len(idx) - 1):
                    F.append((idx[0], idx[k], idx[k + 1]))
    if not F:
        raise ValueError("No faces found in the OBJ file")
    return np.array(V, float), np.array(F, int)


def read_ply(path):
    with open(path, "rb") as f:
        data = f.read()
    end = data.find(b"end_header")
    if end < 0:
        raise ValueError("Not a PLY file")
    head = data[:end].decode("ascii", errors="replace").splitlines()
    body = data[data.index(b"\n", end) + 1:]
    fmt = next((ln.split()[1] for ln in head if ln.startswith("format")), "ascii")
    elems, cur = [], None
    for ln in head:
        p = ln.split()
        if not p:
            continue
        if p[0] == "element":
            cur = {"name": p[1], "n": int(p[2]), "props": []}
            elems.append(cur)
        elif p[0] == "property" and cur is not None:
            cur["props"].append(p[1:])
    tmap = {"char": "b", "int8": "b", "uchar": "B", "uint8": "B", "short": "h", "int16": "h", "ushort": "H",
            "uint16": "H", "int": "i", "int32": "i", "uint": "I", "uint32": "I", "float": "f", "float32": "f",
            "double": "d", "float64": "d"}
    V, F = [], []
    if fmt == "ascii":
        toks = body.decode("ascii", errors="replace").split()
        pos = 0
        for el in elems:
            for _ in range(el["n"]):
                vals = {}
                for pr in el["props"]:
                    if pr[0] == "list":
                        c = int(float(toks[pos]))
                        pos += 1
                        vals[pr[-1]] = [int(float(t)) for t in toks[pos:pos + c]]
                        pos += c
                    else:
                        vals[pr[-1]] = float(toks[pos])
                        pos += 1
                if el["name"] == "vertex":
                    V.append([vals["x"], vals["y"], vals["z"]])
                elif el["name"] == "face":
                    idx = vals.get("vertex_indices", vals.get("vertex_index", []))
                    for k in range(1, len(idx) - 1):
                        F.append((idx[0], idx[k], idx[k + 1]))
    else:
        end_c = "<" if "little" in fmt else ">"
        pos = 0
        for el in elems:
            simple = all(pr[0] != "list" for pr in el["props"])
            if simple:
                st = struct.Struct(end_c + "".join(tmap[pr[0]] for pr in el["props"]))
                names = [pr[-1] for pr in el["props"]]
                for _ in range(el["n"]):
                    vals = dict(zip(names, st.unpack_from(body, pos)))
                    pos += st.size
                    if el["name"] == "vertex":
                        V.append([vals["x"], vals["y"], vals["z"]])
            else:
                for _ in range(el["n"]):
                    vals = {}
                    for pr in el["props"]:
                        if pr[0] == "list":
                            cs = struct.Struct(end_c + tmap[pr[1]])
                            c = cs.unpack_from(body, pos)[0]
                            pos += cs.size
                            isz = struct.Struct(end_c + tmap[pr[2]] * c)
                            vals[pr[-1]] = list(isz.unpack_from(body, pos))
                            pos += isz.size
                        else:
                            ss = struct.Struct(end_c + tmap[pr[0]])
                            vals[pr[-1]] = ss.unpack_from(body, pos)[0]
                            pos += ss.size
                    if el["name"] == "face":
                        idx = vals.get("vertex_indices", vals.get("vertex_index", []))
                        for k in range(1, len(idx) - 1):
                            F.append((idx[0], idx[k], idx[k + 1]))
    if not F:
        raise ValueError("No faces found in the PLY file")
    return np.array(V, float), np.array(F, int)


def read_mesh_file(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".stl":
        return read_stl(path)
    if ext == ".obj":
        return read_obj(path)
    if ext == ".ply":
        return read_ply(path)
    raise ValueError(f"{ext} files are converted inside WSL (gmsh)")


def write_stl_binary(path, V, F, name="fwd"):
    V = np.asarray(V, np.float64)
    F = np.asarray(F, int)
    T = V[F]                                                    # n x 3 x 3
    N = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    L = np.linalg.norm(N, axis=1)
    N = N / np.where(L > 0, L, 1.0)[:, None]
    rec = np.zeros(len(F), dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rec["n"] = N
    rec["v"] = T
    with open(path, "wb") as f:
        f.write(name.encode("ascii", "replace")[:80].ljust(80, b" "))
        f.write(struct.pack("<I", len(F)))
        f.write(rec.tobytes())


# =============================================================================== frames
def cfd_frame(project):
    """Car CAD (mm) -> CFD frame (m): the front wing's car reference sets the axis direction, ground
    and centreline (every part is exported in the same car coordinates)."""
    fw = project.front
    s = fw.settings
    d = 1.0 if str(s.car_x_dir).startswith("+X points rear") else -1.0
    g = fw.to_car(np.array([[0.0, 0.0, 0.0]]))[0]               # ground Z, centreline Y
    x0 = s.car_front_x if fw.relative_to_front() else 0.0
    return {"d": d, "x0": float(x0), "y0": float(g[1]), "z0": float(g[2]), "scale": 0.001}


def to_cfd(P, fr):
    P = np.atleast_2d(np.asarray(P, float))
    d, k = fr["d"], fr["scale"]
    return np.column_stack([d * (P[:, 0] - fr["x0"]) * k, d * (P[:, 1] - fr["y0"]) * k, (P[:, 2] - fr["z0"]) * k])


def frame_notes(project, parts):
    """Warn when the parts disagree about where the ground / centreline is."""
    fr = cfd_frame(project)
    notes = []
    for key, mdl in parts:
        g = mdl.to_car(np.array([[0.0, 0.0, 0.0]]))[0]
        if abs(g[2] - fr["z0"]) > 1.0:
            notes.append(f"{key}: its ground is at car Z = {g[2]:.1f}, the front wing's at {fr['z0']:.1f} - "
                         f"check the placement (Export tab) of both parts")
        if abs(g[1] - fr["y0"]) > 1.0:
            notes.append(f"{key}: its centreline is at car Y = {g[1]:.1f}, the front wing's at {fr['y0']:.1f}")
        if key == "rear" and mdl.relative_to_rear():
            rs = mdl.settings
            d = 1.0 if str(rs.car_x_dir).startswith("+X points rear") else -1.0
            dist = d * (float(rs.rear_axle_x) - float(rs.car_front_x))
            if dist < 1500.0:
                notes.append(f"rear: the rear axle is only {dist:.0f} mm behind the car front point - set Rear axle X "
                             f"(Rear wing > Export), otherwise the rear wing sits over the front of the car")
    return notes


def axles_cfd(project, cfd):
    """Front / rear axle x in the CFD frame (m), from the rear wing's rear-axle point and the wheelbase."""
    rs = project.rear.settings
    if not project.rear.relative_to_rear():
        return None
    fr = cfd_frame(project)
    xr = float(to_cfd([[rs.rear_axle_x, fr["y0"], fr["z0"]]], fr)[0][0])
    wb = float(cfd.wheelbase) / 1000.0
    return {"rear_x": xr, "front_x": xr - wb, "wheelbase": wb}


# =============================================================================== case writing
def _hdr(cls, obj, loc=None):
    return ("FoamFile\n{\n    version     2.0;\n    format      ascii;\n"
            f"    class       {cls};\n" + (f'    location    "{loc}";\n' if loc else "") +
            f"    object      {obj};\n}}\n\n")


def _vec(v):
    return "(" + " ".join(f"{x:.9g}" for x in v) + ")"


def _safe(s):
    return re.sub(r"[^A-Za-z0-9_]+", "_", str(s)).strip("_") or "part"


def write_case(project, cfd: CfdSettings, base_dir=None, log=print):
    """Write a ready-to-run case. Returns (case_dir, spec, notes)."""
    base_dir = base_dir or cfd.base_dir or default_base_dir()
    case = os.path.join(base_dir, _safe(cfd.case_name))
    if os.path.isdir(case) and os.listdir(case):
        if not os.path.isfile(os.path.join(case, "fwd_case.json")):
            raise ValueError(f"The folder\n{case}\nalready exists and is not a Front Wing Designer case - "
                             f"pick another case name")
        shutil.rmtree(case)
    tri = os.path.join(case, "constant", "triSurface")
    os.makedirs(tri, exist_ok=True)
    os.makedirs(os.path.join(case, "system"), exist_ok=True)
    fr = cfd_frame(project)
    parts, notes, surfaces = [], [], []
    if cfd.use_front:
        parts.append(("front", project.front))
    if cfd.use_rear:
        parts.append(("rear", project.rear))
    if cfd.use_nose:
        parts.append(("nose", project.nose))
    if not parts and not cfd.car_file:
        raise ValueError("Tick at least one part (or pick a car body file)")
    notes += frame_notes(project, parts)
    for key, mdl in parts:
        pk = PART_KEYS[key]
        if key == "nose":
            probs = mdl.validity()
            if probs:
                raise ValueError("Nose cone: " + probs[0])
            regs = nose_regions(mdl)
        else:
            regs = wing_regions(mdl)
        for rname, (V, F) in regs.items():
            nm = f"{pk}_{_safe(rname)}"
            write_stl_binary(os.path.join(tri, nm + ".stl"), to_cfd(V, fr), F, nm)
            kind = "nose" if key == "nose" else ("endplate" if rname == "Endplate" else "wing")
            surfaces.append({"file": nm + ".stl", "name": nm, "part": pk, "kind": kind, "tris": int(len(F))})
            log(f"  {nm}: {len(F)} triangles")
    car = None
    if cfd.car_file:
        src = cfd.car_file
        if not os.path.isfile(src):
            raise ValueError(f"Car body file not found:\n{src}")
        ext = os.path.splitext(src)[1].lower()
        if ext not in CAR_EXTS:
            raise ValueError(f"Car body: use one of {', '.join(CAR_EXTS)}")
        unit = {"mm": 1.0, "m": 1000.0, "inch": 25.4}[cfd.car_units]
        if ext in CAR_EXTS_DIRECT:
            V, F = read_mesh_file(src)
            write_stl_binary(os.path.join(tri, "car.stl"), to_cfd(V * unit, fr), F, "car")
            surfaces.append({"file": "car.stl", "name": "car", "part": "car", "kind": "body", "tris": int(len(F))})
            log(f"  car: {len(F)} triangles from {os.path.basename(src)}")
        else:                                               # converted in WSL with gmsh (OCC reads mm)
            gdir = os.path.join(case, "geometry")
            os.makedirs(gdir, exist_ok=True)
            dst = os.path.join(gdir, "car_body" + ext)
            shutil.copyfile(src, dst)
            car = {"src": "geometry/car_body" + ext, "unit_mm": 1.0}
            surfaces.append({"file": "car.stl", "name": "car", "part": "car", "kind": "body", "tris": 0,
                             "from_gmsh": True})
            log(f"  car: {os.path.basename(src)} will be meshed with gmsh inside WSL")
    q = 0.5 * cfd.rho * cfd.speed ** 2
    axles = axles_cfd(project, cfd)
    if axles is None:
        notes.append("Aero balance needs the rear axle: set the rear wing's placement to 'Relative to rear axle' "
                     "(Rear wing > Export) - balance is left out until then")
    spec = {
        "app": "FrontWingDesigner", "name": _safe(cfd.case_name), "speed": float(cfd.speed), "rho": float(cfd.rho),
        "nu": float(cfd.nu), "q": q, "half": bool(cfd.half_model), "iterations": int(cfd.iterations),
        "mesh": cfd.mesh, "layers": bool(cfd.layers), "surfaces": surfaces, "car": car, "frame": fr,
        "axles": axles, "parts": sorted({s["part"] for s in surfaces}), "copy_back": cfd.copy_back,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(os.path.join(case, "fwd_case.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(spec, f, indent=2)
    _write_static(case, spec)
    with open(os.path.join(case, "fwd_prepare.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write(PREPARE_SCRIPT)
    with open(os.path.join(case, "Allrun.fwd"), "w", encoding="utf-8", newline="\n") as f:
        f.write(ALLRUN_SCRIPT)
    with open(os.path.join(case, "case.foam"), "w") as f:
        f.write("")
    if car is None:                                         # mesh dicts right away (preview, manual runs)
        ns = {"__name__": "fwd_prepare"}
        exec(PREPARE_SCRIPT, ns)
        info = ns["prepare"](case, convert=False)
        spec["mesh_info"] = info
    with open(os.path.join(case, "README_CFD.txt"), "w", encoding="utf-8") as f:
        f.write(CASE_README)
    return case, spec, notes


def _write_static(case, spec):
    U = spec["speed"]
    I, lt = 0.005, 0.1
    k = 1.5 * (U * I) ** 2
    om = math.sqrt(k) / (0.09 ** 0.25 * lt)
    walls = '"(frontWing|rearWing|nose|car).*"'
    side = "    centre\n    {\n        type            symmetryPlane;\n    }\n" if spec["half"] else ""
    files = {}
    files["0.orig/U"] = _hdr("volVectorField", "U") + f"""dimensions      [0 1 -1 0 0 0 0];
internalField   uniform ({U} 0 0);
boundaryField
{{
    inlet           {{ type fixedValue; value uniform ({U} 0 0); }}
    outlet          {{ type inletOutlet; inletValue uniform (0 0 0); value uniform ({U} 0 0); }}
    ground          {{ type fixedValue; value uniform ({U} 0 0); }}
    top             {{ type slip; }}
    side            {{ type slip; }}
{side}    {walls} {{ type noSlip; }}
}}
"""
    files["0.orig/p"] = _hdr("volScalarField", "p") + f"""dimensions      [0 2 -2 0 0 0 0];
internalField   uniform 0;
boundaryField
{{
    inlet           {{ type zeroGradient; }}
    outlet          {{ type fixedValue; value uniform 0; }}
    ground          {{ type zeroGradient; }}
    top             {{ type slip; }}
    side            {{ type slip; }}
{side}    {walls} {{ type zeroGradient; }}
}}
"""
    files["0.orig/k"] = _hdr("volScalarField", "k") + f"""dimensions      [0 2 -2 0 0 0 0];
internalField   uniform {k:.6g};
boundaryField
{{
    inlet           {{ type fixedValue; value uniform {k:.6g}; }}
    outlet          {{ type inletOutlet; inletValue uniform {k:.6g}; value uniform {k:.6g}; }}
    ground          {{ type kqRWallFunction; value uniform {k:.6g}; }}
    top             {{ type slip; }}
    side            {{ type slip; }}
{side}    {walls} {{ type kqRWallFunction; value uniform {k:.6g}; }}
}}
"""
    files["0.orig/omega"] = _hdr("volScalarField", "omega") + f"""dimensions      [0 0 -1 0 0 0 0];
internalField   uniform {om:.6g};
boundaryField
{{
    inlet           {{ type fixedValue; value uniform {om:.6g}; }}
    outlet          {{ type inletOutlet; inletValue uniform {om:.6g}; value uniform {om:.6g}; }}
    ground          {{ type omegaWallFunction; value uniform {om:.6g}; }}
    top             {{ type slip; }}
    side            {{ type slip; }}
{side}    {walls} {{ type omegaWallFunction; value uniform {om:.6g}; }}
}}
"""
    files["0.orig/nut"] = _hdr("volScalarField", "nut") + f"""dimensions      [0 2 -1 0 0 0 0];
internalField   uniform 0;
boundaryField
{{
    inlet           {{ type calculated; value uniform 0; }}
    outlet          {{ type calculated; value uniform 0; }}
    ground          {{ type nutkWallFunction; value uniform 0; }}
    top             {{ type calculated; value uniform 0; }}
    side            {{ type calculated; value uniform 0; }}
{side}    {walls} {{ type nutkWallFunction; value uniform 0; }}
}}
"""
    files["constant/transportProperties"] = _hdr("dictionary", "transportProperties", "constant") + \
        f"transportModel  Newtonian;\nnu              [0 2 -1 0 0 0 0] {spec['nu']:.6g};\n"
    files["constant/turbulenceProperties"] = _hdr("dictionary", "turbulenceProperties", "constant") + \
        "simulationType  RAS;\nRAS\n{\n    RASModel        kOmegaSST;\n    turbulence      on;\n    printCoeffs     on;\n}\n"
    files["system/fvSchemes"] = _hdr("dictionary", "fvSchemes", "system") + """ddtSchemes      { default steadyState; }
gradSchemes
{
    default         Gauss linear;
    grad(U)         cellLimited Gauss linear 1;
    grad(k)         cellLimited Gauss linear 1;
    grad(omega)     cellLimited Gauss linear 1;
}
divSchemes
{
    default         none;
    div(phi,U)      bounded Gauss linearUpwindV grad(U);
    div(phi,k)      bounded Gauss upwind;
    div(phi,omega)  bounded Gauss upwind;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear limited corrected 0.33; }
interpolationSchemes { default linear; }
snGradSchemes   { default limited corrected 0.33; }
wallDist        { method meshWave; }
"""
    files["system/fvSolution"] = _hdr("dictionary", "fvSolution", "system") + """solvers
{
    p
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-7;
        relTol          0.1;
    }
    Phi
    {
        $p;
    }
    "(U|k|omega)"
    {
        solver          smoothSolver;
        smoother        GaussSeidel;
        nSweeps         2;
        tolerance       1e-8;
        relTol          0.1;
    }
}
SIMPLE
{
    nNonOrthogonalCorrectors 0;
    consistent      yes;
    residualControl
    {
        p               1e-5;
        U               1e-6;
        "(k|omega)"     1e-6;
    }
}
potentialFlow
{
    nNonOrthogonalCorrectors 5;
}
relaxationFactors
{
    equations
    {
        U               0.9;
        ".*"            0.5;
    }
}
"""
    for rel, txt in files.items():
        p = os.path.join(case, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt)


def default_base_dir():
    home = os.path.expanduser("~")
    docs = os.path.join(home, "Documents")
    return os.path.join(docs if os.path.isdir(docs) else home, "FrontWingDesigner_CFD")


CASE_README = """FRONT WING DESIGNER - OPENFOAM CASE
==================================

Run from the app (CFD tab > RUN CFD), or by hand in WSL Ubuntu:
    bash Allrun.fwd "$(pwd)"            (from this folder, e.g. /mnt/c/Users/<you>/Documents/...)
The script copies the case to ~/FrontWingDesigner_CFD/<name> (fast Linux disk), meshes it, runs
simpleFoam and copies the forces and logs back here.

Needs ESI OpenFOAM (openfoam.com) in WSL:
    curl -s https://dl.openfoam.com/add-debian-repo.sh | sudo bash
    sudo apt-get install openfoam2606-default     (or the newest openfoamNNNN-default)
(or: sudo apt-get install openfoam   - Ubuntu's own build). gmsh is only needed for a STEP / IGES
car body:  sudo apt-get install gmsh

Frame: x = flow direction (rearward), y = lateral (centreline y = 0), z = up (ground z = 0), metres.
Patches: inlet, outlet, ground (moving at the flow speed), top / side (slip), centre (symmetry, half
car) and one wall patch per part element (frontWing_Main, rearWing_Flap1, nose_Nose, car ...).
Forces: postProcessing/forces_* (moments about the rear axle on the ground, if known).
Open case.foam in ParaView (set 'Copy back' to 'Full results (for ParaView)' in the CFD tab first).
Wheels are not rotating and the car body (if any) is a fixed wall: this is a quick comparison tool,
not a replacement for your Star-CCM+ runs.
"""


# =============================================================================== in-WSL scripts
PREPARE_SCRIPT = r'''#!/usr/bin/env python3
"""fwd_prepare.py - written by Front Wing Designer. Pure Python 3 (no numpy needed).
Converts / places the car body, sizes the domain and writes blockMeshDict, snappyHexMeshDict,
surfaceFeatureExtractDict, controlDict (with the force function objects) and decomposeParDict."""
import json, math, os, struct, subprocess, sys

MESH = {   # largest allowed cell sizes in mm: (surface, curvature/features) per kind, near box, wake box
    "Coarse": {"wing": (8, 4), "endplate": (12, 6), "nose": (16, 8), "body": (32, 16), "near": 64, "wake": 128},
    "Medium": {"wing": (4, 2), "endplate": (6, 3), "nose": (8, 4), "body": (16, 8), "near": 32, "wake": 64},
    "Fine": {"wing": (2, 1), "endplate": (3, 1.5), "nose": (4, 2), "body": (8, 4), "near": 16, "wake": 32},
}
REC = struct.Struct("<12fH")


def read_stl(path):
    with open(path, "rb") as f:
        data = f.read()
    tris = []
    if len(data) >= 84:
        n = struct.unpack("<I", data[80:84])[0]
        if 84 + 50 * n == len(data):
            for i in range(n):
                v = REC.unpack_from(data, 84 + 50 * i)
                tris.append((v[3:6], v[6:9], v[9:12]))
            return tris
    txt = data.decode("utf-8", "replace").split()
    pts = []
    for i, t in enumerate(txt):
        if t == "vertex":
            pts.append((float(txt[i + 1]), float(txt[i + 2]), float(txt[i + 3])))
    return [tuple(pts[k:k + 3]) for k in range(0, len(pts) - 2, 3)]


def write_stl(path, tris, name="car"):
    with open(path, "wb") as f:
        f.write(name.encode()[:80].ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        for a, b, c in tris:
            ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            L = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            f.write(REC.pack(nx / L, ny / L, nz / L, *a, *b, *c, 0))


def to_cfd(p, fr, unit):
    d, k = fr["d"], fr["scale"]
    x, y, z = p[0] * unit, p[1] * unit, p[2] * unit
    return (d * (x - fr["x0"]) * k, d * (y - fr["y0"]) * k, (z - fr["z0"]) * k)


def convert_car(case, spec):
    car = spec["car"]
    src = os.path.join(case, car["src"])
    raw = os.path.join(case, "geometry", "car_raw.stl")
    print("FWD_STEP: gmsh (car body STEP/IGES -> STL)", flush=True)
    cmd = ["gmsh", src, "-2", "-format", "stl", "-o", raw, "-clmax", "25", "-clmin", "1",
           "-setnumber", "Mesh.MeshSizeFromCurvature", "12", "-setnumber", "Mesh.Algorithm", "6"]
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    except FileNotFoundError:
        print("FWD_ERROR: gmsh is not installed in WSL - run: sudo apt-get install gmsh "
              "(or export the car as STL from your CAD)", flush=True)
        sys.exit(4)
    tail = "\n".join(r.stdout.splitlines()[-15:])
    print(tail, flush=True)
    if r.returncode != 0 or not os.path.isfile(raw):
        print("FWD_ERROR: gmsh could not mesh the car body (export it as STL from your CAD instead)", flush=True)
        sys.exit(4)
    tris = read_stl(raw)
    out = [tuple(to_cfd(p, spec["frame"], car.get("unit_mm", 1.0)) for p in t) for t in tris]
    write_stl(os.path.join(case, "constant", "triSurface", "car.stl"), out)
    print(f"car body: {len(out)} triangles", flush=True)


def bbox_of(paths):
    lo = [1e30] * 3
    hi = [-1e30] * 3
    for p in paths:
        for t in read_stl(p):
            for v in t:
                for k in range(3):
                    lo[k] = min(lo[k], v[k])
                    hi[k] = max(hi[k], v[k])
    return lo, hi


def level_for(h0, size_mm):
    return max(0, int(math.ceil(math.log2(h0 / (size_mm / 1000.0)) - 1e-9)))


def vec(v):
    return "(" + " ".join("%.9g" % x for x in v) + ")"


def header(cls, obj, loc):
    return ("FoamFile\n{\n    version     2.0;\n    format      ascii;\n    class       %s;\n"
            "    location    \"%s\";\n    object      %s;\n}\n\n" % (cls, loc, obj))


def prepare(case, convert=True):
    spec = json.load(open(os.path.join(case, "fwd_case.json")))
    if convert and spec.get("car"):
        convert_car(case, spec)
    tri = os.path.join(case, "constant", "triSurface")
    surfs = [s for s in spec["surfaces"] if os.path.isfile(os.path.join(tri, s["file"]))]
    if not surfs:
        raise SystemExit("FWD_ERROR: no geometry")
    lo, hi = bbox_of([os.path.join(tri, s["file"]) for s in surfs])
    L = max(hi[0] - lo[0], 0.5)
    H = max(hi[2], 0.2)
    h0 = 2.0 ** round(math.log2(L / 6.0))
    preset = MESH.get(spec.get("mesh"), MESH["Coarse"])
    half = spec.get("half", True)
    x0 = math.floor((lo[0] - 2.5 * L) / h0) * h0
    x1 = math.ceil((hi[0] + 6.0 * L) / h0) * h0
    ymax = max(abs(lo[1]), abs(hi[1]))
    y1 = math.ceil((ymax + 2.0 * L) / h0) * h0
    y0 = 0.0 if half else -y1
    z1 = math.ceil((H + 2.0 * L) / h0) * h0
    n = [int(round((x1 - x0) / h0)), int(round((y1 - y0) / h0)), int(round(z1 / h0))]
    near_lo = [lo[0] - 0.15 * L, 0.0 if half else -(ymax + 0.15 * L), 0.0]
    near_hi = [hi[0] + 0.6 * L, ymax + 0.15 * L, hi[2] + 0.15 * L]
    wake_lo = [lo[0] - 0.3 * L, 0.0 if half else -(ymax + 0.35 * L), 0.0]
    wake_hi = [hi[0] + 2.5 * L, ymax + 0.35 * L, hi[2] + 0.4 * L]
    loc = [x1 - 0.6123 * h0, y1 - 0.7123 * h0, z1 - 0.6417 * h0]
    sysd = os.path.join(case, "system")
    os.makedirs(sysd, exist_ok=True)
    # ---------------- blockMesh
    V = [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    side_faces = "(3 7 6 2)" if half else "(3 7 6 2) (1 5 4 0)"
    centre = "    centre\n    {\n        type symmetryPlane;\n        faces ((1 5 4 0));\n    }\n" if half else ""
    bm = header("dictionary", "blockMeshDict", "system") + "convertToMeters 1;\nvertices\n(\n%s);\n" % (
        "".join("    %s\n" % vec(v) for v in V))
    bm += "blocks\n(\n    hex (0 1 2 3 4 5 6 7) (%d %d %d) simpleGrading (1 1 1)\n);\n" % tuple(n)
    bm += ("edges ();\nboundary\n(\n"
           "    inlet\n    {\n        type patch;\n        faces ((0 4 7 3));\n    }\n"
           "    outlet\n    {\n        type patch;\n        faces ((1 2 6 5));\n    }\n"
           "    ground\n    {\n        type wall;\n        faces ((0 3 2 1));\n    }\n"
           "    top\n    {\n        type patch;\n        faces ((4 5 6 7));\n    }\n"
           "    side\n    {\n        type patch;\n        faces (%s);\n    }\n%s);\nmergePatchPairs ();\n") % (side_faces, centre)
    open(os.path.join(sysd, "blockMeshDict"), "w").write(bm)
    # ---------------- features
    fe = header("dictionary", "surfaceFeatureExtractDict", "system")
    for s in surfs:
        fe += ("%s\n{\n    extractionMethod    extractFromSurface;\n    extractFromSurfaceCoeffs\n    {\n"
               "        includedAngle   150;\n    }\n    subsetFeatures\n    {\n        nonManifoldEdges no;\n"
               "        openEdges       yes;\n    }\n    writeObj            no;\n}\n") % s["file"]
    open(os.path.join(sysd, "surfaceFeatureExtractDict"), "w").write(fe)
    # ---------------- snappyHexMesh
    geo, feats, refs, levels = "", "", "", {}
    for s in surfs:
        a, b = preset.get(s["kind"], preset["body"])
        lv = (level_for(h0, a), level_for(h0, b))
        levels[s["name"]] = lv
        base = os.path.splitext(s["file"])[0]
        geo += "    %s\n    {\n        type triSurfaceMesh;\n        name %s;\n    }\n" % (s["file"], s["name"])
        feats += "        { file \"%s.eMesh\"; level %d; }\n" % (base, lv[1])
        refs += ("        %s\n        {\n            level (%d %d);\n            patchInfo\n            {\n"
                 "                type wall;\n                inGroups (%s);\n            }\n        }\n") % (
                    s["name"], lv[0], lv[1], s["part"])
    ln, lw = level_for(h0, preset["near"]), level_for(h0, preset["wake"])
    geo += "    nearBox\n    {\n        type searchableBox;\n        min %s;\n        max %s;\n    }\n" % (vec(near_lo), vec(near_hi))
    geo += "    wakeBox\n    {\n        type searchableBox;\n        min %s;\n        max %s;\n    }\n" % (vec(wake_lo), vec(wake_hi))
    layers = "true" if spec.get("layers", True) else "false"
    sh = header("dictionary", "snappyHexMeshDict", "system")
    sh += "castellatedMesh true;\nsnap            true;\naddLayers       %s;\n" % layers
    sh += "geometry\n{\n%s}\n" % geo
    sh += ("castellatedMeshControls\n{\n    maxLocalCells 3000000;\n    maxGlobalCells 40000000;\n"
           "    minRefinementCells 10;\n    maxLoadUnbalance 0.10;\n    nCellsBetweenLevels 3;\n"
           "    features\n    (\n%s    );\n    refinementSurfaces\n    {\n%s    }\n    resolveFeatureAngle 30;\n"
           "    refinementRegions\n    {\n        wakeBox { mode inside; levels ((1E15 %d)); }\n"
           "        nearBox { mode inside; levels ((1E15 %d)); }\n    }\n    locationInMesh %s;\n"
           "    allowFreeStandingZoneFaces true;\n}\n") % (feats, refs, lw, ln, vec(loc))
    sh += ("snapControls\n{\n    nSmoothPatch 3;\n    tolerance 2.0;\n    nSolveIter 50;\n    nRelaxIter 5;\n"
           "    nFeatureSnapIter 10;\n    implicitFeatureSnap false;\n    explicitFeatureSnap true;\n"
           "    multiRegionFeatureSnap false;\n}\n")
    sh += ("addLayersControls\n{\n    relativeSizes true;\n    layers\n    {\n"
           "        \"(frontWing|rearWing|nose|car).*\" { nSurfaceLayers 3; }\n    }\n"
           "    expansionRatio 1.2;\n    finalLayerThickness 0.5;\n    minThickness 0.1;\n    nGrow 0;\n"
           "    featureAngle 60;\n    slipFeatureAngle 30;\n    nRelaxIter 3;\n    nSmoothSurfaceNormals 1;\n"
           "    nSmoothNormals 3;\n    nSmoothThickness 10;\n    maxFaceThicknessRatio 0.5;\n"
           "    maxThicknessToMedialRatio 0.3;\n    minMedialAxisAngle 90;\n    nBufferCellsNoExtrude 0;\n"
           "    nLayerIter 50;\n}\n")
    sh += ("meshQualityControls\n{\n    maxNonOrtho 65;\n    maxBoundarySkewness 20;\n    maxInternalSkewness 4;\n"
           "    maxConcave 80;\n    minVol 1e-13;\n    minTetQuality 1e-15;\n    minArea -1;\n    minTwist 0.02;\n"
           "    minDeterminant 0.001;\n    minFaceWeight 0.05;\n    minVolRatio 0.01;\n    minTriangleTwist -1;\n"
           "    nSmoothScale 4;\n    errorReduction 0.75;\n    relaxed\n    {\n        maxNonOrtho 75;\n    }\n}\n"
           "mergeTolerance 1e-6;\n")
    open(os.path.join(sysd, "snappyHexMeshDict"), "w").write(sh)
    # ---------------- controlDict with force function objects
    ax = spec.get("axles")
    cofr = (ax["rear_x"], 0.0, 0.0) if ax else (0.5 * (lo[0] + hi[0]), 0.0, 0.0)
    groups = [("total", '"(frontWing|rearWing|nose|car).*"')]
    for p in spec["parts"]:
        groups.append((p, '"%s_.*"' % p if p != "car" else "car"))
    for s in surfs:
        if s["part"] != "car" and s["name"] not in [g[0] for g in groups]:
            groups.append((s["name"], s["name"]))
    fo = ""
    for nm, pat in groups:
        fo += ("    forces_%s\n    {\n        type forces;\n        libs (\"libforces.so\");\n"
               "        writeControl timeStep;\n        writeInterval 1;\n        log true;\n"
               "        patches (%s);\n        rho rhoInf;\n        rhoInf %.6g;\n        CofR %s;\n    }\n") % (
                   nm, pat, spec["rho"], vec(cofr))
    it = int(spec.get("iterations", 600))
    cd = header("dictionary", "controlDict", "system")
    cd += ("application simpleFoam;\nstartFrom latestTime;\nstartTime 0;\nstopAt endTime;\nendTime %d;\n"
           "deltaT 1;\nwriteControl timeStep;\nwriteInterval %d;\npurgeWrite 0;\nwriteFormat binary;\n"
           "writePrecision 8;\nwriteCompression off;\ntimeFormat general;\ntimePrecision 6;\n"
           "runTimeModifiable true;\nfunctions\n{\n%s}\n") % (it, it, fo)
    open(os.path.join(sysd, "controlDict"), "w").write(cd)
    open(os.path.join(sysd, "controlDict.noFunctions"), "w").write(cd[:cd.index("functions")] + "functions\n{\n}\n")
    npr = int(spec.get("np_used", 1) or 1)
    dp = header("dictionary", "decomposeParDict", "system")
    dp += ("numberOfSubdomains %d;\nmethod scotch;\n"
           "hierarchicalCoeffs\n{\n    n (%d 1 1);\n    delta 0.001;\n    order xyz;\n}\n"
           "coeffs\n{\n    n (%d 1 1);\n}\n") % (max(1, npr), max(1, npr), max(1, npr))
    open(os.path.join(sysd, "decomposeParDict"), "w").write(dp)
    info = {"h0": h0, "domain": [[x0, y0, 0.0], [x1, y1, z1]], "cells": n, "bbox": [lo, hi],
            "near": [near_lo, near_hi], "wake": [wake_lo, wake_hi], "levels": levels, "near_level": ln,
            "wake_level": lw, "cofr": list(cofr), "location": loc}
    json.dump(info, open(os.path.join(case, "fwd_mesh_info.json"), "w"), indent=1)
    return info


if __name__ == "__main__":
    case = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    if len(sys.argv) > 2:
        spec = json.load(open(os.path.join(case, "fwd_case.json")))
        spec["np_used"] = int(sys.argv[2])
        json.dump(spec, open(os.path.join(case, "fwd_case.json"), "w"), indent=2)
    info = prepare(case, convert=True)
    print("domain cells %s, base cell %.4g m, levels %s" % (info["cells"], info["h0"], info["levels"]), flush=True)
'''

ALLRUN_SCRIPT = r'''#!/bin/bash
# Allrun.fwd - written by Front Wing Designer.  Usage:  bash Allrun.fwd <case folder> [cores] [full]
SRC="$1"
NP="${2:-0}"
COPYFULL="${3:-0}"
[ -z "$SRC" ] && SRC="$(pwd)"
NAME="$(basename "$SRC")"
WORK="$HOME/FrontWingDesigner_CFD/$NAME"
step() { echo "FWD_STEP: $*"; }
fail() { echo "FWD_ERROR: $*"; copy_back; exit 1; }
copy_back() {
    if [ "$WORK" != "$SRC" ] && [ -d "$WORK" ]; then
        cp -f "$WORK"/log.* "$SRC"/ 2>/dev/null
        rm -rf "$SRC/postProcessing"; cp -r "$WORK/postProcessing" "$SRC"/ 2>/dev/null
        cp -f "$WORK/fwd_mesh_info.json" "$SRC"/ 2>/dev/null
        if [ "$COPYFULL" = "1" ]; then
            step "copying the full results back for ParaView"
            for d in "$WORK"/constant "$WORK"/system "$WORK"/[0-9]*; do
                [ -d "$d" ] && rm -rf "$SRC/$(basename "$d")" && cp -r "$d" "$SRC"/
            done
        fi
    fi
}
# ---- find OpenFOAM (ESI / openfoam.com)
OFRC=""
for f in $(ls -d /usr/lib/openfoam/openfoam*/etc/bashrc 2>/dev/null | sort -V) \
         $(ls -d /opt/OpenFOAM-v*/etc/bashrc "$HOME"/OpenFOAM/OpenFOAM-v*/etc/bashrc 2>/dev/null | sort -V); do
    [ -f "$f" ] && OFRC="$f"                      # newest openfoam.com build wins
done
[ -z "$OFRC" ] && [ -f /usr/share/openfoam/etc/bashrc ] && OFRC=/usr/share/openfoam/etc/bashrc   # Ubuntu's own build
if [ -z "$OFRC" ]; then
    if ls -d /opt/openfoam[0-9]* >/dev/null 2>&1; then
        echo "FWD_ERROR: only the openfoam.org build (/opt/openfoamNN) was found. This app needs the ESI build"
        echo "FWD_ERROR: from openfoam.com: curl -s https://dl.openfoam.com/add-debian-repo.sh | sudo bash ;"
        echo "FWD_ERROR: sudo apt-get install openfoam2606-default"
    else
        echo "FWD_ERROR: OpenFOAM not found in this WSL distro - use 'Install OpenFOAM in WSL' in the CFD tab"
    fi
    exit 3
fi
set +u
source "$OFRC" > /dev/null 2>&1
command -v simpleFoam >/dev/null 2>&1 || { echo "FWD_ERROR: sourced $OFRC but simpleFoam is missing"; exit 3; }
echo "FWD_INFO: OpenFOAM $WM_PROJECT_VERSION ($OFRC)"
[ "$NP" -gt 0 ] 2>/dev/null || NP=$(nproc)
[ "$NP" -lt 1 ] && NP=1
echo "FWD_INFO: cores $NP"
# ---- work on the Linux disk
if [ "$SRC" != "$WORK" ]; then
    step "copying the case to $WORK"
    rm -rf "$WORK"; mkdir -p "$WORK"
    cp -r "$SRC"/. "$WORK"/ || fail "could not copy the case"
fi
cd "$WORK" || fail "no case folder"
rm -rf processor* postProcessing log.* [1-9]* 0 constant/polyMesh constant/extendedFeatureEdgeMesh
step "preparing geometry and mesh settings"
python3 fwd_prepare.py "$WORK" "$NP" 2>&1 | tee log.prepare
[ "${PIPESTATUS[0]}" -eq 0 ] || fail "geometry preparation failed (see log.prepare)"
run() {
    local app="$1"; shift
    step "$app"
    "$app" -case "$WORK" "$@" > "log.$app" 2>&1
    local rc=$?
    tail -n 40 "log.$app"
    return $rc
}
run blockMesh || fail "blockMesh failed"
run surfaceFeatureExtract || fail "surfaceFeatureExtract failed"
step "snappyHexMesh (this is the long part of the meshing)"
snappyHexMesh -case "$WORK" -overwrite 2>&1 | tee log.snappyHexMesh | grep -E --line-buffered "^(Surface refinement iteration|Feature refinement iteration|Shell refinement iteration|Snapping|Layer addition|Morphing|Finished meshing|Determining initial surface intersections|Checking final mesh|Mesh .* cells|Removing cells|Doing final balancing|Adding layers|Layer mesh)"
[ "${PIPESTATUS[0]}" -eq 0 ] || fail "snappyHexMesh failed (see log.snappyHexMesh)"
run checkMesh -latestTime
grep -E "^\s*cells:" log.checkMesh | head -1 | sed 's/^/FWD_INFO: mesh /'
cp -r 0.orig 0
solve() {
    if [ "$NP" -gt 1 ]; then
        step "simpleFoam on $NP cores"
        mpirun --oversubscribe -np "$NP" simpleFoam -case "$WORK" -parallel 2>&1 | tee log.simpleFoam
        rc=${PIPESTATUS[0]}
        if [ "$rc" -ne 0 ] && grep -q "oversubscribe" log.simpleFoam; then
            mpirun -np "$NP" simpleFoam -case "$WORK" -parallel 2>&1 | tee log.simpleFoam
            rc=${PIPESTATUS[0]}
        fi
    else
        step "simpleFoam"
        simpleFoam -case "$WORK" 2>&1 | tee log.simpleFoam
        rc=${PIPESTATUS[0]}
    fi
}
if [ "$NP" -gt 1 ]; then
    if ! run decomposePar -force; then        # e.g. Ubuntu's own OpenFOAM build has no scotch
        echo "FWD_INFO: scotch not available - using hierarchical decomposition"
        sed -i "s/^method .*/method hierarchical;/" system/decomposeParDict
        run decomposePar -force || fail "decomposePar failed"
    fi
fi
solve
if [ "$rc" -ne 0 ] && grep -q 'IOstream "sha1"' log.simpleFoam; then
    # Ubuntu's own OpenFOAM v1912 package cannot run function objects (forces) - solve without them
    echo "FWD_WARN: this OpenFOAM build cannot run function objects, so there are NO FORCES in this run."
    echo "FWD_WARN: install the openfoam.com build (CFD tab > Install OpenFOAM in WSL) to get forces."
    cp -f system/controlDict.noFunctions system/controlDict
    rm -rf processor*/[1-9]* [1-9]*
    solve
fi
[ "$rc" -eq 0 ] || fail "simpleFoam stopped with an error (see log.simpleFoam)"
if [ "$NP" -gt 1 ] && [ "$COPYFULL" = "1" ]; then
    run reconstructPar -latestTime
fi
copy_back
echo "FWD_DONE"
'''


# =============================================================================== WSL
def is_windows():
    return sys.platform.startswith("win")


def wsl_exe():
    p = shutil.which("wsl.exe") or shutil.which("wsl")
    if p:
        return p
    cand = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wsl.exe")
    return cand if os.path.isfile(cand) else None


def _no_window():
    return {"creationflags": 0x08000000} if is_windows() else {}


def _quiet():
    """For commands whose output is not needed. The windowed EXE has no console, so every handle is
    redirected explicitly (an inherited, invalid handle makes subprocess fail on Windows)."""
    return {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, **_no_window()}


def list_distros():
    exe = wsl_exe()
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "-l", "-q"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
                             stdin=subprocess.DEVNULL, **_no_window()).stdout
    except Exception:  # noqa
        return []
    txt = out.decode("utf-16le", errors="ignore") if out[:2] != b"" and b"\x00" in out[:4] else out.decode(errors="ignore")
    return [d.strip().strip("\x00") for d in txt.splitlines() if d.strip().strip("\x00")]


def to_wsl_path(win_path):
    p = os.path.abspath(win_path)
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", p)
    if m:
        return "/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/")
    return p.replace("\\", "/")


def wsl_cmd(distro, bash_cmd):
    exe = wsl_exe()
    if exe:
        return [exe] + (["-d", distro] if distro else []) + ["--", "bash", "-lc", bash_cmd]
    return ["bash", "-lc", bash_cmd]                     # Linux / macOS: run locally (testing)


PROBE_SCRIPT = r'''
echo "FWD_PROBE distro=${WSL_DISTRO_NAME:-linux}"
OFRC=""
for f in $(ls -d /usr/lib/openfoam/openfoam*/etc/bashrc 2>/dev/null | sort -V); do [ -f "$f" ] && OFRC="$f"; done
[ -z "$OFRC" ] && [ -f /usr/share/openfoam/etc/bashrc ] && OFRC=/usr/share/openfoam/etc/bashrc && echo "FWD_PROBE ubuntu_build=yes"
if [ -n "$OFRC" ]; then (set +u; source "$OFRC" >/dev/null 2>&1; echo "FWD_PROBE openfoam=$WM_PROJECT_VERSION"; command -v simpleFoam >/dev/null && echo "FWD_PROBE simpleFoam=ok"); else echo "FWD_PROBE openfoam=none"; fi
ls -d /opt/openfoam[0-9]* >/dev/null 2>&1 && echo "FWD_PROBE foundation=yes"
command -v gmsh >/dev/null && echo "FWD_PROBE gmsh=$(gmsh --version 2>&1 | head -1)" || echo "FWD_PROBE gmsh=none"
command -v python3 >/dev/null && echo "FWD_PROBE python3=ok" || echo "FWD_PROBE python3=none"
echo "FWD_PROBE cores=$(nproc)"
echo "FWD_PROBE mem_gb=$(awk '/MemTotal/ {printf "%.1f", $2/1048576}' /proc/meminfo)"
'''

INSTALL_SCRIPT = r'''
echo "=== Front Wing Designer: installing OpenFOAM (ESI, openfoam.com) and gmsh in WSL ==="
echo "You may be asked for your Linux (WSL) password."
sudo apt-get update && sudo apt-get install -y curl ca-certificates python3
curl -s https://dl.openfoam.com/add-debian-repo.sh | sudo bash
PKG=$(apt-cache search --names-only '^openfoam[0-9]+-default$' | awk '{print $1}' | sort -V | tail -1)
[ -z "$PKG" ] && PKG=openfoam
echo "Installing $PKG ..."
sudo apt-get install -y "$PKG" gmsh
echo
echo "=== Done. Close this window and press 'Check WSL / OpenFOAM' in the app. ==="
read -p "Press Enter to close" _
'''


def probe(distro=""):
    """-> dict with distro, openfoam version, gmsh, cores, mem (or {'error': ...})."""
    if is_windows() and not wsl_exe():
        return {"error": "WSL is not installed"}
    try:
        r = subprocess.run(wsl_cmd(distro, PROBE_SCRIPT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, timeout=90, **_no_window())
    except subprocess.TimeoutExpired:
        return {"error": "WSL did not answer (is the distro installed and set up?)"}
    except Exception as ex:  # noqa
        return {"error": str(ex)}
    out = r.stdout.decode("utf-8", errors="replace")
    info = {}
    for ln in out.splitlines():
        if ln.startswith("FWD_PROBE "):
            for kv in ln[10:].split(" ", 1)[:1]:
                k, _, v = ln[10:].partition("=")
                info[k.strip()] = v.strip()
    if not info:
        info["error"] = out.strip()[-400:] or "no answer from WSL"
    return info


def open_install_console(distro=""):
    """Open a console window running the OpenFOAM + gmsh install (asks for the sudo password)."""
    cmd = wsl_cmd(distro, INSTALL_SCRIPT)
    if is_windows():
        subprocess.Popen(cmd, creationflags=0x00000010)          # CREATE_NEW_CONSOLE
    else:
        subprocess.Popen(cmd)


def install_wsl_elevated():
    """Ask Windows (UAC) to install WSL with Ubuntu. A restart is usually needed afterwards."""
    subprocess.Popen(["powershell", "-NoProfile", "-Command",
                      "Start-Process wsl -ArgumentList '--install -d Ubuntu' -Verb RunAs"], **_quiet())


class Runner:
    """Runs Allrun.fwd in WSL and hands every output line to a queue (read it from the GUI thread)."""

    def __init__(self, case_dir, distro="", n_procs=0, full_copy=False):
        self.case_dir = case_dir
        self.distro = distro
        self.n_procs = n_procs
        self.full_copy = full_copy
        self.q = queue.Queue()
        self.proc = None
        self.thread = None
        self.returncode = None
        self.log_path = os.path.join(case_dir, "log.run")

    def start(self):
        wc = to_wsl_path(self.case_dir) if is_windows() else os.path.abspath(self.case_dir)
        cmd = wsl_cmd(self.distro, f'bash "{wc}/Allrun.fwd" "{wc}" {int(self.n_procs)} {1 if self.full_copy else 0}')
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     **_no_window())
        self.thread = threading.Thread(target=self._pump, daemon=True)
        self.thread.start()

    def _pump(self):
        with open(self.log_path, "w", encoding="utf-8", errors="replace") as lf:
            for raw in iter(self.proc.stdout.readline, b""):
                ln = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                lf.write(ln + "\n")
                self.q.put(ln)
        self.returncode = self.proc.wait()
        self.q.put(None)

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def stop_gracefully(self):
        """Tell simpleFoam to write and stop at the next iteration (controlDict is re-read)."""
        name = os.path.basename(os.path.normpath(self.case_dir))
        cmd = wsl_cmd(self.distro, f'sed -i "s/^stopAt .*/stopAt writeNow;/" "$HOME/FrontWingDesigner_CFD/{name}/system/controlDict" '
                                   f'2>/dev/null; for d in "$HOME/FrontWingDesigner_CFD/{name}"/processor*; do :; done')
        try:
            subprocess.run(cmd, timeout=30, **_quiet())
        except Exception:  # noqa
            pass

    def kill(self):
        name = os.path.basename(os.path.normpath(self.case_dir))
        cmd = wsl_cmd(self.distro, f'pkill -f "FrontWingDesigner_CFD/{name}" ; pkill -f "Allrun.fwd"')
        try:
            subprocess.run(cmd, timeout=30, **_quiet())
        except Exception:  # noqa
            pass
        try:
            self.proc.kill()
        except Exception:  # noqa
            pass


# =============================================================================== log parsing
_RES = re.compile(r"Solving for (\w+), Initial residual = ([-+0-9.eE]+)")
_TIME = re.compile(r"^Time = ([0-9.eE+-]+)\s*$")
_FHDR = re.compile(r"^\s*forces\s+(\S+)\s+(?:write|output):?")
_VEC = re.compile(r"\(\s*([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s*\)")


class LogParser:
    """Turns the streamed log into residual and force histories."""

    def __init__(self):
        self.iter = 0
        self.res = {}                  # field -> [(iter, value)]
        self.forces = {}               # fo name -> {iter: (F (3), M (3))}
        self.step = ""
        self.info = []
        self.errors = []
        self.warnings = []
        self.done = False
        self._fo = None
        self._sect = None
        self._acc = None
        self._seen = set()

    def feed(self, ln):
        if ln.startswith("FWD_STEP:"):
            self.step = ln[9:].strip()
            return
        if ln.startswith("FWD_INFO:"):
            self.info.append(ln[9:].strip())
            return
        if ln.startswith("FWD_ERROR:"):
            self.errors.append(ln[10:].strip())
            return
        if ln.startswith("FWD_WARN:"):
            self.warnings.append(ln[9:].strip())
            return
        if ln.strip() == "FWD_DONE":
            self.done = True
            return
        if self._fo is not None:                    # inside a 'forces <name> write:' block
            if ln.strip() == "":
                return
            if ln[:1] in (" ", "\t"):
                low = ln.strip().lower()
                if low.startswith("sum of forces"):
                    self._sect = "F"
                    return
                if low.startswith("sum of moments"):
                    self._sect = "M"
                    return
                mv = _VEC.search(ln)
                if mv and self._sect and ":" in ln:
                    key = low.split(":")[0].strip()
                    self._acc[self._sect][key] = np.array([float(mv.group(i)) for i in (1, 2, 3)])
                return
            self._flush_fo()                        # a line at column 0 ends the block
        m = _TIME.match(ln)
        if m:
            try:
                self.iter = int(float(m.group(1)))
            except ValueError:
                pass
            self._seen = set()
            return
        m = _RES.search(ln)
        if m:
            f = m.group(1)
            if f not in self._seen:                  # initial residual of the first solve per iteration
                self._seen.add(f)
                try:
                    self.res.setdefault(f, []).append((self.iter, float(m.group(2))))
                except ValueError:
                    pass
            return
        m = _FHDR.match(ln)
        if m:
            self._fo = m.group(1).replace("forces_", "", 1)
            self._sect = None
            self._acc = {"F": {}, "M": {}}

    def _flush_fo(self):
        if self._fo is None or self._acc is None:
            return

        def tot(d):
            if "total" in d:
                return d["total"]
            if not d:
                return None
            return sum(v for k, v in d.items() if k in ("pressure", "viscous", "porous"))
        F, M = tot(self._acc["F"]), tot(self._acc["M"])
        if F is not None:
            self.forces.setdefault(self._fo, {})[self.iter] = (F, M if M is not None else np.zeros(3))
        self._fo = None
        self._acc = None


def summarize(parser: LogParser, spec, window=0.15):
    """Average the last `window` share of iterations -> rows of results per force group."""
    f = 2.0 if spec.get("half", True) else 1.0
    q = float(spec["q"])
    ax = spec.get("axles")
    rows = []
    for name, hist in parser.forces.items():
        if not hist:
            continue
        its = sorted(hist)
        n0 = its[int((1.0 - window) * len(its))] if len(its) > 5 else its[0]
        sel = [hist[i] for i in its if i >= n0]
        F = np.mean([s[0] for s in sel], axis=0) * f
        M = np.mean([s[1] for s in sel], axis=0) * f
        Fz_series = np.array([s[0][2] for s in sel]) * f
        down = -float(F[2])
        drag = float(F[0])
        row = {"name": name, "downforce_N": down, "drag_N": drag, "SCz_m2": down / q, "SCx_m2": drag / q,
               "LD": down / drag if abs(drag) > 1e-9 else float("nan"), "front_pct": None,
               "unsteady_pct": float(np.std(Fz_series) / max(abs(np.mean(Fz_series)), 1e-9) * 100.0)}
        if ax and abs(down) > 1e-9:
            wb = float(ax["wheelbase"])
            r_front = -float(M[1]) / wb                       # aero load at the front axle (N)
            row["front_pct"] = 100.0 * r_front / down
        rows.append(row)
    order = {"total": 0, "frontWing": 1, "nose": 2, "rearWing": 3, "car": 4}
    rows.sort(key=lambda r: (order.get(r["name"], 10 + (0 if r["name"].startswith("frontWing") else
                                                          1 if r["name"].startswith("nose") else 2)), r["name"]))
    return rows


def write_results(case_dir, spec, rows, parser):
    res = {"case": spec.get("name"), "time": time.strftime("%Y-%m-%d %H:%M:%S"), "speed": spec["speed"],
           "parts": spec.get("parts"), "mesh": spec.get("mesh"), "iterations": parser.iter, "rows": rows,
           "info": parser.info}
    with open(os.path.join(case_dir, "fwd_results.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2, default=float)
    with open(os.path.join(case_dir, "results.csv"), "w", encoding="utf-8", newline="") as f:
        f.write("group,downforce_N,drag_N,SCz_m2,SCx_m2,L_over_D,front_axle_pct\n")
        for r in rows:
            fp = "" if r["front_pct"] is None else f"{r['front_pct']:.1f}"
            f.write(f"{r['name']},{r['downforce_N']:.2f},{r['drag_N']:.2f},{r['SCz_m2']:.4f},{r['SCx_m2']:.4f},"
                    f"{r['LD']:.3f},{fp}\n")
    hist = os.path.join(os.path.dirname(os.path.normpath(case_dir)), "cfd_history.csv")
    new = not os.path.isfile(hist)
    tot = next((r for r in rows if r["name"] == "total"), None)
    if tot:
        with open(hist, "a", encoding="utf-8", newline="") as f:
            if new:
                f.write("time,case,parts,mesh,speed_ms,iterations,downforce_N,drag_N,SCz_m2,SCx_m2,L_over_D,front_pct\n")
            fp = "" if tot["front_pct"] is None else f"{tot['front_pct']:.1f}"
            f.write(f"{res['time']},{res['case']},{'+'.join(res['parts'] or [])},{res['mesh']},{res['speed']},"
                    f"{parser.iter},{tot['downforce_N']:.2f},{tot['drag_N']:.2f},{tot['SCz_m2']:.4f},"
                    f"{tot['SCx_m2']:.4f},{tot['LD']:.3f},{fp}\n")
    return res


def read_history(base_dir):
    p = os.path.join(base_dir, "cfd_history.csv")
    if not os.path.isfile(p):
        return []
    with open(p, encoding="utf-8") as f:
        lines = [ln.rstrip("\n").split(",") for ln in f if ln.strip()]
    if len(lines) < 2:
        return []
    head = lines[0]
    return [dict(zip(head, ln)) for ln in lines[1:]]


def parse_log_file(path):
    p = LogParser()
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            p.feed(ln.rstrip("\n"))
    p._flush_fo()
    return p
