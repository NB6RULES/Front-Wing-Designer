"""
wing_core.py - geometry engine for Front Wing Designer
=====================================================

Coordinate system (matches the F4 CAD / Star-CCM+ convention):
    X  = streamwise, positive rearward
    Y  = spanwise / lateral (car centreline at Y = 0)
    Z  = vertical, positive up, ground at Z = 0
All internal lengths are millimetres.  Internally every station stores an
UNSIGNED distance from the car centreline; the chosen side (-Y or +Y) is
applied when drawing / exporting.

Angle convention: positive element angle raises the trailing edge
(i.e. more downforce for an inverted / downforce-producing profile).
Elements rotate about their leading edge unless a different pivot is used.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
from dataclasses import dataclass, field, asdict, fields

import numpy as np
from matplotlib.path import Path as MplPath

VERSION = "1.0"

PRESETS = [
    "Single element",
    "Two element (main + flap)",
    "Three element (main + 2 flaps)",
    "Four element (main + 3 flaps)",
]
REAR_PRESETS = [
    "Rear: single element",
    "Rear: two element (main + flap)",
    "Rear: three element (main + 2 flaps)",
]
PARTS = {"front": "Front wing", "rear": "Rear wing", "nose": "Nose cone"}

COMMON_NACA = ["0012", "2412", "4412", "4415", "6409", "6412", "6415", "8412", "9409"]
COMMON_NACA5 = ["23012", "23015", "24012", "25012", "33012", "43012", "23112", "24112", "44112"]
AIRFOIL_KINDS = ["NACA 4-digit", "NACA 5-digit", "Joukowski", "Karman-Trefftz", "Imported .dat"]

PATH_REFS = ["Leading edge (0%)", "Quarter chord (25%)", "Mid chord (50%)",
             "Trailing edge (100%)", "Custom %"]
PATH_TYPES = ["Spline through all stations", "Straight (midplane -> endplate)"]
SIDES = ["-Y side", "+Y side"]
ALL_CURVES_DIR = "all_curves"
PLACE_MODES = ["Offsets (wing coordinates + offset)", "Relative to car front", "Relative to rear axle"]
CAR_X_DIRS = ["+X points rearward", "+X points forward"]
EP_SHAPES = ["Rectangle", "Raked", "Custom"]
EP_SECTIONS = ["Constant thickness", "Aerofoil (rounded LE)"]
EP_PLAN_PRESETS = {   # toe, pivot%, rear offset, rear start%, front offset, front end%, cant
    "Flat": (0.0, 0.0, 0.0, 50.0, 0.0, 25.0, 0.0),
    "Toe-out 5 deg": (5.0, 0.0, 0.0, 50.0, 0.0, 25.0, 0.0),
    "Curved outwash (rear kick)": (0.0, 0.0, 40.0, 40.0, 0.0, 25.0, 0.0),
    "S-curve (in at LE, out at TE)": (0.0, 0.0, 35.0, 45.0, -10.0, 30.0, 0.0),
    "Toe-out + outboard cant": (3.0, 0.0, 20.0, 50.0, 0.0, 25.0, 5.0),
}
PIVOTS = ["Leading edge", "Quarter chord", "Trailing edge"]
MIN_TIP_PIECE = 1.0      # mm: shortest tip piece between the last profile and the endplate mid-surface
PIVOT_FRAC = {"Leading edge": 0.0, "Quarter chord": 0.25, "Trailing edge": 1.0}


# --------------------------------------------------------------------------
# Data classes
# --------------------------------------------------------------------------
@dataclass
class ElementDef:
    name: str = "Main"
    kind: str = "NACA 4-digit"          # one of AIRFOIL_KINDS
    code: str = "4412"                  # NACA 4- or 5-digit code
    cm_thickness: float = 12.0          # Joukowski / Karman-Trefftz: max thickness, % chord
    cm_camber: float = 4.0              # Joukowski / Karman-Trefftz: max camber, % chord
    kt_te_angle: float = 10.0           # Karman-Trefftz trailing-edge angle, deg
    dat_name: str = ""
    dat_upper: list = field(default_factory=list)   # [[x, z], ...] LE -> TE
    dat_lower: list = field(default_factory=list)
    inverted: bool = True               # True = downforce orientation
    te_thickness: float = 0.6           # mm (0 = sharp, closed TE)


@dataclass
class Section:
    chord: float = 250.0
    angle: float = 0.0                  # deg, + = trailing edge up
    x_le: float = 0.0
    z_le: float = 130.0
    camber_scale: float = 1.0
    thickness_scale: float = 1.0
    curl: float = 0.0                   # deg: section rolled about its LE line (parallel to X);
                                        # + = span bends UP (winglet / flap curl), - = bends DOWN


@dataclass
class Station:
    name: str = "Plane"
    y: float = 0.0                      # unsigned distance from centreline
    role: str = "inter"                 # "mid" | "end" | "inter"
    sections: list = field(default_factory=list)   # list[Section], one per element


@dataclass
class Endplate:
    enabled: bool = True
    shape: str = "Raked"
    x_front: float = -40.0
    x_rear: float = 480.0
    z_bottom: float = 100.0
    z_top: float = 330.0
    front_rake: float = 15.0            # deg, + = top leans rearward
    rear_rake: float = 0.0              # deg, + = top leans rearward
    corner_r: float = 15.0
    thickness: float = 10.0
    y_gap: float = 0.0                  # inner face offset outboard of the endplate station
    custom_pts: list = field(default_factory=list)  # [[x, z], ...] for "Custom"
    margin_front: float = 30.0
    margin_rear: float = 30.0
    margin_top: float = 40.0
    footplate: bool = False
    fp_inboard: float = 40.0
    fp_outboard: float = 30.0
    fp_inset_front: float = 20.0
    fp_inset_rear: float = 20.0
    fp_thickness: float = 6.0
    # plan-view shape (outwash) - all offsets + = outboard (away from car centreline)
    toe_angle: float = 0.0              # deg, rear swings outboard
    toe_pivot_pct: float = 0.0          # % of endplate length from the front
    rear_curve_offset: float = 0.0      # mm at the trailing edge, smooth (quadratic) curve
    rear_curve_start: float = 50.0      # % of length where the rear curve starts
    front_curve_offset: float = 0.0     # mm at the leading edge
    front_curve_end: float = 25.0       # % of length where the front curve ends
    cant_angle: float = 0.0             # deg, + = top leans outboard
    section: str = "Constant thickness"
    n_slices: int = 7                   # horizontal section curves exported for lofting
    extend_tips: bool = True            # run the wing tips into the endplate (solids stop on its mid-surface)
    tip_margin: float = 3.0             # curves export: tip-extension profile this far past the face
    auto_fit: bool = False              # re-fit the endplate around the profiles after every edit


@dataclass
class Settings:
    wing_name: str = "FrontWing_v1"
    n_pts: int = 80                     # points per surface (upper/lower)
    side: str = "-Y side"
    path_ref: str = "Quarter chord (25%)"
    path_custom_pct: float = 25.0
    path_type: str = "Spline through all stations"
    path_densify: int = 0               # 0 = one point per station
    export_guides: bool = True
    min_clearance: float = 40.0
    units: str = "mm"
    decimals: int = 4
    delimiter: str = "Tab"
    close_blunt_te: bool = False
    off_x: float = 0.0
    off_y: float = 0.0
    off_z: float = 0.0
    # placement relative to the car front (car CAD origin can be anywhere, e.g. at the rear)
    place_mode: str = "Offsets (wing coordinates + offset)"
    car_front_x: float = 0.0            # car CAD coordinates of the front reference point (nose tip,
    car_front_y: float = 0.0            # on the centreline)
    car_front_z: float = 0.0
    car_front_height: float = 0.0       # height of that point above the ground (to find ground Z)
    car_x_dir: str = "+X points rearward"
    wing_gap_front: float = 0.0         # wing front-most point this far behind the car front (mm)
    export_dir: str = ""
    step_both_sides: bool = False       # STEP: mirror to the full (two-sided) wing
    # which wing of the car this is: "front" or "rear"
    part: str = "front"
    # placement relative to the rear axle (rear wing): rear wheel axis on the car centreline, in car CAD coords
    rear_axle_x: float = 0.0
    rear_axle_y: float = 0.0
    rear_axle_z: float = 285.0
    rear_axle_height: float = 285.0     # axle centre height above the ground (~ rear tyre radius)
    wing_gap_rear: float = 0.0          # rear-most point of the wing this far BEHIND the rear axle (mm)
    # rule checks (0 = not checked)
    max_height: float = 0.0             # highest point above the ground (NCR: 900)
    max_width: float = 0.0              # overall width, both sides (NCR rear aerofoil: 950)
    max_overhang: float = 0.0           # rear-most point behind the rear axle (rear wing)
    snap: bool = True                   # editing: flaps keep their slot gap / overlap, clean steps


def _dc_from_dict(cls, d):
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in (d or {}).items() if k in names})


# --------------------------------------------------------------------------
# Airfoil maths
# --------------------------------------------------------------------------
def cosine_x(n: int) -> np.ndarray:
    b = np.linspace(0.0, np.pi, int(n))
    return 0.5 * (1.0 - np.cos(b))


def naca4_base(code: str, n: int):
    """Return (x, yc, yt, dyc/dx) for a NACA 4-digit section (closed TE)."""
    code = str(code).strip()
    if len(code) != 4 or not code.isdigit():
        raise ValueError(f"NACA 4-digit code must be 4 digits (e.g. 4412), got '{code}'")
    m = int(code[0]) / 100.0
    p = int(code[1]) / 10.0
    t = int(code[2:]) / 100.0
    if t <= 0:
        raise ValueError("NACA thickness (last two digits) must be > 0")
    if m > 0 and p <= 0:
        raise ValueError("Cambered NACA section needs a max-camber position digit > 0")
    x = cosine_x(n)
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x ** 2
                  + 0.2843 * x ** 3 - 0.1036 * x ** 4)
    yt[-1] = 0.0
    yc = np.zeros_like(x)
    dyc = np.zeros_like(x)
    if m > 0:
        a = x < p
        b = ~a
        yc[a] = m / p ** 2 * (2 * p * x[a] - x[a] ** 2)
        dyc[a] = 2 * m / p ** 2 * (p - x[a])
        yc[b] = m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * x[b] - x[b] ** 2)
        dyc[b] = 2 * m / (1 - p) ** 2 * (p - x[b])
    return x, yc, yt, dyc


def naca5_base(code: str, n: int):
    """NACA 5-digit LPQXX (standard Q=0 and reflex Q=1 camber lines, closed TE)."""
    code = str(code).strip()
    if len(code) != 5 or not code.isdigit():
        raise ValueError(f"NACA 5-digit code must be 5 digits (e.g. 23012), got '{code}'")
    L, P, Q, t = int(code[0]), int(code[1]), int(code[2]), int(code[3:]) / 100.0
    if t <= 0:
        raise ValueError("NACA thickness (last two digits) must be > 0")
    cl_scale = (0.15 * L) / 0.3
    x = cosine_x(n)
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x ** 2
                  + 0.2843 * x ** 3 - 0.1036 * x ** 4)
    yt[-1] = 0.0
    yc = np.zeros_like(x)
    dyc = np.zeros_like(x)
    if Q == 0:
        tab = {1: (0.0580, 361.400), 2: (0.1260, 51.640), 3: (0.2025, 15.957),
               4: (0.2900, 6.643), 5: (0.3910, 3.230)}
        if P not in tab:
            raise ValueError("NACA 5-digit: 2nd digit (camber position) must be 1-5 for standard sections")
        r, k1 = tab[P]
        k1 *= cl_scale
        a = x < r
        b = ~a
        yc[a] = k1 / 6 * (x[a] ** 3 - 3 * r * x[a] ** 2 + r ** 2 * (3 - r) * x[a])
        dyc[a] = k1 / 6 * (3 * x[a] ** 2 - 6 * r * x[a] + r ** 2 * (3 - r))
        yc[b] = k1 * r ** 3 / 6 * (1 - x[b])
        dyc[b] = -k1 * r ** 3 / 6
    elif Q == 1:
        tab = {2: (0.1300, 51.990, 0.000764), 3: (0.2170, 15.793, 0.00677),
               4: (0.3180, 6.520, 0.0303), 5: (0.4410, 3.191, 0.1355)}
        if P not in tab:
            raise ValueError("NACA 5-digit reflex: 2nd digit must be 2-5")
        r, k1, k21 = tab[P]
        k1 *= cl_scale
        a = x < r
        b = ~a
        yc[a] = k1 / 6 * ((x[a] - r) ** 3 - k21 * (1 - r) ** 3 * x[a] - r ** 3 * x[a] + r ** 3)
        dyc[a] = k1 / 6 * (3 * (x[a] - r) ** 2 - k21 * (1 - r) ** 3 - r ** 3)
        yc[b] = k1 / 6 * (k21 * (x[b] - r) ** 3 - k21 * (1 - r) ** 3 * x[b] - r ** 3 * x[b] + r ** 3)
        dyc[b] = k1 / 6 * (3 * k21 * (x[b] - r) ** 2 - k21 * (1 - r) ** 3 - r ** 3)
    else:
        raise ValueError("NACA 5-digit: 3rd digit must be 0 (standard) or 1 (reflex)")
    return x, yc, yt, dyc


def _conformal_loop(mu_x, mu_y, te_angle_deg, m=1500):
    """Joukowski (te_angle = 0) or Karman-Trefftz loop. Circle through z = 1, centre (-mu_x, mu_y)."""
    R = math.hypot(1 + mu_x, mu_y)
    beta = math.atan2(-mu_y, 1 + mu_x)
    th = beta + np.linspace(0, 2 * np.pi, m, endpoint=False)
    z = complex(-mu_x, mu_y) + R * np.exp(1j * th)
    if te_angle_deg <= 1e-6:
        zeta = z + 1.0 / z
    else:
        nn = 2.0 - math.radians(te_angle_deg) / math.pi
        zp, zm = (z + 1) ** nn, (z - 1) ** nn
        zeta = nn * (zp + zm) / (zp - zm)
    return np.column_stack([zeta.real, zeta.imag])


def conformal_base(thickness_pct, camber_pct, te_angle_deg, n):
    """Joukowski / Karman-Trefftz section matched to the requested thickness and camber (% chord)."""
    t_t, f_t = float(thickness_pct) / 100.0, float(camber_pct) / 100.0
    if not 0.01 <= t_t <= 0.40:
        raise ValueError("Thickness must be between 1 and 40 % chord")
    if not -0.15 <= f_t <= 0.15:
        raise ValueError("Camber must be between -15 and 15 % chord")
    if not 0.0 <= te_angle_deg <= 40.0:
        raise ValueError("Karman-Trefftz trailing-edge angle must be between 0 and 40 deg")
    mu_x, mu_y = t_t / 1.299, 2.0 * f_t
    base = None
    for _ in range(12):
        pts = _conformal_loop(mu_x, mu_y, te_angle_deg)
        i = int(np.argmin(pts[:, 0]))
        upper, lower = pts[: i + 1][::-1], np.vstack([pts[i:], pts[:1]])
        base = dat_base(upper, lower, n)
        t_m = float(2 * base[2].max())
        f_m = float(base[1][np.argmax(np.abs(base[1]))]) if f_t != 0 else 0.0
        ok_t = abs(t_m - t_t) < 2e-4
        ok_f = abs(f_m - f_t) < 2e-4
        if ok_t and ok_f:
            break
        mu_x *= t_t / max(t_m, 1e-6)
        if f_t != 0 and abs(f_m) > 1e-9:
            mu_y *= f_t / f_m
    return base


def parse_dat(text: str):
    """Parse Selig or Lednicer airfoil .dat text -> (upper, lower) arrays LE->TE."""
    pts = []
    for line in text.splitlines():
        parts = line.replace(",", " ").split()
        if len(parts) < 2:
            continue
        try:
            a, b = float(parts[0]), float(parts[1])
        except ValueError:
            continue
        pts.append((a, b))
    if len(pts) < 6:
        raise ValueError("Could not find enough coordinate pairs in the .dat file")
    pts = np.array(pts, float)
    if pts[0, 0] > 1.5 and pts[0, 1] > 1.5:          # Lednicer: counts on first line
        nu, nl = int(round(pts[0, 0])), int(round(pts[0, 1]))
        body = pts[1:]
        upper, lower = body[:nu], body[nu:nu + nl]
    else:                                            # Selig: TE -> upper -> LE -> lower -> TE
        i = int(np.argmin(pts[:, 0]))
        upper, lower = pts[: i + 1][::-1], pts[i:]
    if len(upper) < 3 or len(lower) < 3:
        raise ValueError("Airfoil surfaces have too few points")
    return upper, lower


def dat_base(upper, lower, n: int):
    """Normalise imported coordinates and resample to cosine spacing."""
    up = np.asarray(upper, float)
    lo = np.asarray(lower, float)
    allp = np.vstack([up, lo])
    le = allp[np.argmin(allp[:, 0])]
    te = 0.5 * (up[-1] + lo[-1])
    vec = te - le
    chord = float(np.hypot(*vec))
    if chord <= 0:
        raise ValueError("Degenerate airfoil chord")
    ang = math.atan2(vec[1], vec[0])
    c, s = math.cos(-ang), math.sin(-ang)

    def norm(p):
        q = p - le
        return np.column_stack([(q[:, 0] * c - q[:, 1] * s) / chord,
                                (q[:, 0] * s + q[:, 1] * c) / chord])

    up, lo = norm(up), norm(lo)
    if up[:, 1].mean() < lo[:, 1].mean():
        up, lo = lo, up
    x = cosine_x(n)

    def resample(p):
        p = p[np.argsort(p[:, 0], kind="stable")]
        xs, idx = np.unique(p[:, 0], return_index=True)
        return np.interp(x, xs, p[idx, 1])

    zu, zl = resample(up), resample(lo)
    yc = 0.5 * (zu + zl)
    yt = np.maximum(0.5 * (zu - zl), 0.0)
    return x, yc, yt, np.zeros_like(x)


def unit_loop(base, camber_scale=1.0, thickness_scale=1.0, te_tc=0.0):
    """Closed-ish loop in chord units, order: upper TE -> LE -> lower TE (Selig)."""
    x, yc, yt, dyc = base
    yc2 = yc * camber_scale
    th = np.arctan(dyc * camber_scale)
    yt2 = yt * thickness_scale + 0.5 * te_tc * x
    xu = x - yt2 * np.sin(th)
    zu = yc2 + yt2 * np.cos(th)
    xl = x + yt2 * np.sin(th)
    zl = yc2 - yt2 * np.cos(th)
    X = np.concatenate([xu[::-1], xl[1:]])
    Z = np.concatenate([zu[::-1], zl[1:]])
    return X, Z


# --------------------------------------------------------------------------
# Small numeric helpers
# --------------------------------------------------------------------------
def natural_cubic(xk, yk, xq):
    xk = np.asarray(xk, float)
    yk = np.asarray(yk, float)
    xq = np.asarray(xq, float)
    n = len(xk)
    if n < 3:
        return np.interp(xq, xk, yk)
    h = np.diff(xk)
    A = np.zeros((n, n))
    r = np.zeros(n)
    A[0, 0] = A[-1, -1] = 1.0
    for i in range(1, n - 1):
        A[i, i - 1] = h[i - 1]
        A[i, i] = 2 * (h[i - 1] + h[i])
        A[i, i + 1] = h[i]
        r[i] = 3 * ((yk[i + 1] - yk[i]) / h[i] - (yk[i] - yk[i - 1]) / h[i - 1])
    c = np.linalg.solve(A, r)
    b = np.diff(yk) / h - h * (2 * c[:-1] + c[1:]) / 3
    d = np.diff(c) / (3 * h)
    idx = np.clip(np.searchsorted(xk, xq) - 1, 0, n - 2)
    dx = xq - xk[idx]
    return yk[idx] + b[idx] * dx + c[idx] * dx ** 2 + d[idx] * dx ** 3


def pchip(xk, yk, xq):
    """Monotone piecewise-cubic Hermite interpolation (Fritsch-Carlson): smooth, never overshoots."""
    xk = np.asarray(xk, float)
    yk = np.asarray(yk, float)
    xq = np.asarray(xq, float)
    n = len(xk)
    if n < 3:
        return np.interp(xq, xk, yk)
    h = np.diff(xk)
    d = np.diff(yk) / h
    m = np.zeros(n)
    for k in range(1, n - 1):
        if d[k - 1] * d[k] > 0:
            w1, w2 = 2 * h[k] + h[k - 1], h[k] + 2 * h[k - 1]
            m[k] = (w1 + w2) / (w1 / d[k - 1] + w2 / d[k])

    def end(h0, h1, d0, d1):
        e = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
        if np.sign(e) != np.sign(d0):
            return 0.0
        if np.sign(d0) != np.sign(d1) and abs(e) > abs(3 * d0):
            return 3 * d0
        return e
    m[0] = end(h[0], h[1], d[0], d[1])
    m[-1] = end(h[-1], h[-2], d[-1], d[-2])
    i = np.clip(np.searchsorted(xk, xq) - 1, 0, n - 2)
    t = (np.clip(xq, xk[0], xk[-1]) - xk[i]) / h[i]
    h00, h10 = 2 * t ** 3 - 3 * t ** 2 + 1, t ** 3 - 2 * t ** 2 + t
    h01, h11 = -2 * t ** 3 + 3 * t ** 2, t ** 3 - t ** 2
    return h00 * yk[i] + h10 * h[i] * m[i] + h01 * yk[i + 1] + h11 * h[i] * m[i + 1]


def min_dist(A, B):
    """Minimum distance between two 2-D point sets -> (d, pointA, pointB)."""
    A = np.asarray(A)
    B = np.asarray(B)
    d2 = ((A[:, None, :] - B[None, :, :]) ** 2).sum(-1)
    i, j = np.unravel_index(int(np.argmin(d2)), d2.shape)
    return float(math.sqrt(d2[i, j])), A[i], B[j]


def loops_intersect(A, B) -> bool:
    pa, pb = MplPath(A), MplPath(B)
    return bool(pa.contains_points(B).any() or pb.contains_points(A).any())


def fillet_polygon(pts, r, n_arc=10):
    pts = np.asarray(pts, float)
    N = len(pts)
    if r <= 0 or N < 3:
        return pts.copy()
    out = []
    for i in range(N):
        p0, p1, p2 = pts[i - 1], pts[i], pts[(i + 1) % N]
        v1, v2 = p0 - p1, p2 - p1
        l1, l2 = np.linalg.norm(v1), np.linalg.norm(v2)
        if l1 < 1e-9 or l2 < 1e-9:
            out.append(p1)
            continue
        u1, u2 = v1 / l1, v2 / l2
        ang = math.acos(float(np.clip(np.dot(u1, u2), -1.0, 1.0)))
        if ang < 1e-3 or abs(ang - math.pi) < 1e-3:
            out.append(p1)
            continue
        d = min(r / math.tan(ang / 2), 0.45 * l1, 0.45 * l2)
        rr = d * math.tan(ang / 2)
        t1, t2 = p1 + u1 * d, p1 + u2 * d
        bis = (u1 + u2) / np.linalg.norm(u1 + u2)
        cen = p1 + bis * (rr / math.sin(ang / 2))
        a1 = math.atan2(t1[1] - cen[1], t1[0] - cen[0])
        a2 = math.atan2(t2[1] - cen[1], t2[0] - cen[0])
        da = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi
        for k in range(n_arc + 1):
            a = a1 + da * k / n_arc
            out.append(cen + rr * np.array([math.cos(a), math.sin(a)]))
    return np.array(out)


def densify_closed(pts, spacing=4.0):
    pts = np.asarray(pts, float)
    out = []
    N = len(pts)
    for i in range(N):
        a, b = pts[i], pts[(i + 1) % N]
        L = float(np.linalg.norm(b - a))
        k = max(1, int(math.ceil(L / spacing)))
        for j in range(k):
            out.append(a + (b - a) * j / k)
    return np.array(out)


def short_curve_name(fname: str) -> str:
    """Short, macro-friendly names for the all_curves copies (they become SolidWorks feature names).
    P03_Plane_Y300_E2_Flap1.txt -> Flap1_P3.txt, Guide_E1_Main_LE.txt -> Main_LE.txt, ..."""
    stem = fname[:-4] if fname.lower().endswith(".txt") else fname
    rules = [
        (r"^P(\d+)_.*_E\d+_(.+)$", lambda m: f"{m.group(2)}_P{int(m.group(1))}"),
        (r"^Path_E\d+_(.+)_\d+pc$", lambda m: f"{m.group(1)}_path"),
        (r"^Guide_E\d+_(.+)_(LE|TE)$", lambda m: f"{m.group(1)}_{m.group(2)}"),
        (r"^EP_midsurface_(\d+)_Z.*$", lambda m: f"EP_mid{int(m.group(1))}"),
        (r"^EP_section_(\d+)_Z.*$", lambda m: f"EP_sec{int(m.group(1))}"),
    ]
    fixed = {"Endplate_inner_face": "EP_inner", "Endplate_outer_face": "EP_outer",
             "Endplate_corner_vertices_inner": "EP_corners", "Endplate_side_outline_for_trim": "EP_trim",
             "Footplate_bottom": "FP_bottom", "Footplate_top": "FP_top"}
    if stem in fixed:
        return fixed[stem] + ".txt"
    for pat, fn in rules:
        m = re.match(pat, stem)
        if m:
            return fn(m) + ".txt"
    return fname


def safe_name(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_\-]+", "_", str(s).strip())
    return s.strip("_") or "item"


def airfoil_label(e: "ElementDef") -> str:
    if e.kind.startswith("NACA"):
        return f"NACA {e.code}"
    if e.kind == "Joukowski":
        return f"Joukowski t{e.cm_thickness:g}% f{e.cm_camber:g}%"
    if e.kind == "Karman-Trefftz":
        return f"K-T t{e.cm_thickness:g}% f{e.cm_camber:g}% TE{e.kt_te_angle:g}deg"
    return e.dat_name or "imported .dat"


def lerp_section(a: Section, b: Section, t: float) -> Section:
    return Section(**{f.name: getattr(a, f.name) + (getattr(b, f.name) - getattr(a, f.name)) * t
                      for f in fields(Section)})


# --------------------------------------------------------------------------
# Wing model
# --------------------------------------------------------------------------
class WingModel:
    def __init__(self):
        self.settings = Settings()
        self.elements: list[ElementDef] = []
        self.stations: list[Station] = []
        self.endplate = Endplate()
        self._cache = {}
        self.load_preset(PRESETS[1])

    # ---------------- basics ----------------
    def side_sign(self) -> float:
        return -1.0 if str(self.settings.side).startswith("-") else 1.0

    def stations_sorted(self):
        return sorted(self.stations, key=lambda s: s.y)

    def mid(self) -> Station:
        return next(s for s in self.stations if s.role == "mid")

    def end(self) -> Station:
        return next(s for s in self.stations if s.role == "end")

    def n_elem(self) -> int:
        return len(self.elements)

    # ---------------- airfoils ----------------
    def base(self, e: ElementDef):
        n = max(20, int(self.settings.n_pts))
        k = e.kind
        if k in ("NACA 4-digit", "NACA 5-digit"):
            key = (k, e.code, n)
        elif k in ("Joukowski", "Karman-Trefftz"):
            key = (k, round(e.cm_thickness, 4), round(e.cm_camber, 4),
                   round(e.kt_te_angle, 4) if k == "Karman-Trefftz" else 0.0, n)
        else:
            key = ("dat", e.dat_name, json.dumps(e.dat_upper)[:2000], json.dumps(e.dat_lower)[:2000],
                   len(e.dat_upper), len(e.dat_lower), n)
        if key not in self._cache:
            if k == "NACA 4-digit":
                self._cache[key] = naca4_base(e.code, n)
            elif k == "NACA 5-digit":
                self._cache[key] = naca5_base(e.code, n)
            elif k == "Joukowski":
                self._cache[key] = conformal_base(e.cm_thickness, e.cm_camber, 0.0, n)
            elif k == "Karman-Trefftz":
                self._cache[key] = conformal_base(e.cm_thickness, e.cm_camber, e.kt_te_angle, n)
            else:
                if not e.dat_upper:
                    raise ValueError(f"Element '{e.name}' is set to Imported .dat but no file was loaded")
                self._cache[key] = dat_base(e.dat_upper, e.dat_lower, n)
        return self._cache[key]

    def validate_element(self, e: ElementDef):
        self.base(e)

    def section_loop(self, ei: int, sec: Section):
        """2-D loop (X, Z) in mm for element ei with section parameters sec."""
        e = self.elements[ei]
        c = max(float(sec.chord), 1e-3)
        te_tc = max(float(e.te_thickness), 0.0) / c
        X, Z = unit_loop(self.base(e), sec.camber_scale, sec.thickness_scale, te_tc)
        if e.inverted:
            Z = -Z
        a = math.radians(sec.angle)
        ca, sa = math.cos(a), math.sin(a)
        Xw = sec.x_le + c * (X * ca - Z * sa)
        Zw = sec.z_le + c * (X * sa + Z * ca)
        return Xw, Zw

    @staticmethod
    def chord_point(sec: Section, frac: float):
        a = math.radians(sec.angle)
        return (sec.x_le + frac * sec.chord * math.cos(a),
                sec.z_le + frac * sec.chord * math.sin(a))

    @staticmethod
    def curl_xyz(sec: Section, y: float, X, Z):
        """Section-plane points (X, Z) at plane y -> 3-D (x, y_unsigned, z) with the section's curl.
        The section rolls about the line through its leading edge parallel to X; + curl turns the
        local span direction from outboard (+Y) towards up (+Z)."""
        X = np.asarray(X, float)
        Z = np.asarray(Z, float)
        phi = math.radians(getattr(sec, "curl", 0.0))
        zl = Z - sec.z_le
        Y = y - zl * math.sin(phi)
        Zc = sec.z_le + zl * math.cos(phi)
        return np.column_stack([X, np.broadcast_to(Y, X.shape), Zc])

    def section_points3d(self, ei: int, sec: Section, y: float):
        """Element ei's profile at plane y as 3-D points (x, y_unsigned, z), curl applied."""
        X, Z = self.section_loop(ei, sec)
        return self.curl_xyz(sec, y, X, Z)

    def chord_point3d(self, sec: Section, frac: float, y: float):
        x, z = self.chord_point(sec, frac)
        return self.curl_xyz(sec, y, np.array([x]), np.array([z]))[0]

    @staticmethod
    def set_chord_angle(sec: Section, chord: float, angle: float, pivot_frac: float):
        px, pz = WingModel.chord_point(sec, pivot_frac)
        sec.chord = max(1.0, float(chord))
        sec.angle = float(angle)
        a = math.radians(sec.angle)
        sec.x_le = px - pivot_frac * sec.chord * math.cos(a)
        sec.z_le = pz - pivot_frac * sec.chord * math.sin(a)

    # ---------------- interpolation ----------------
    def section_at(self, ei: int, y: float, smooth: bool = False) -> Section:
        st = self.stations_sorted()
        ys = np.array([s.y for s in st])
        if smooth and len(st) >= 3:          # monotone - smooth without overshoot between planes
            vals = {}
            for f in fields(Section):
                vk = [getattr(s.sections[ei], f.name) for s in st]
                vals[f.name] = float(pchip(ys, vk, np.array([np.clip(y, ys[0], ys[-1])]))[0])
            return Section(**vals)
        if y <= ys[0]:
            return copy.deepcopy(st[0].sections[ei])
        if y >= ys[-1]:
            return copy.deepcopy(st[-1].sections[ei])
        for a, b in zip(st, st[1:]):
            if a.y <= y <= b.y:
                t = (y - a.y) / (b.y - a.y) if b.y > a.y else 0.0
                return lerp_section(a.sections[ei], b.sections[ei], t)
        return copy.deepcopy(st[-1].sections[ei])

    # ---------------- presets ----------------
    def is_rear(self) -> bool:
        return getattr(self.settings, "part", "front") == "rear"

    @classmethod
    def new_rear(cls):
        """A rear wing: two-element preset, placed from the rear axle, with the NCR rule checks on."""
        m = cls()
        s = m.settings
        s.part = "rear"
        s.wing_name = "RearWing_v1"
        s.place_mode = PLACE_MODES[2]
        s.max_height, s.max_width, s.max_overhang = 900.0, 950.0, 1000.0
        s.wing_gap_rear = 600.0     # rear-most point 600 mm behind the axle (NCR limit is 1000 mm)
        m.load_preset(REAR_PRESETS[1])
        return m

    def presets(self):
        return REAR_PRESETS if self.is_rear() else PRESETS

    def _load_rear_preset(self, name: str):
        n = {REAR_PRESETS[0]: 1, REAR_PRESETS[1]: 2, REAR_PRESETS[2]: 3}.get(name, 2)
        specs = {
            1: [("Main", "6412", 340, 8.0)],
            2: [("Main", "6412", 300, 6.0), ("Flap1", "6409", 160, 30.0)],
            3: [("Main", "6412", 270, 5.0), ("Flap1", "6409", 140, 24.0), ("Flap2", "6409", 100, 42.0)],
        }[n]
        self.elements = [ElementDef(name=nm, code=code) for nm, code, _, _ in specs]
        self._cache.clear()
        mid = Station(name="Midplane", y=0.0, role="mid", sections=[])
        for ch, ang in ((c, a) for _, _, c, a in specs):
            mid.sections.append(Section(chord=ch, angle=ang, x_le=0.0, z_le=700.0))
        self.stations = [mid]
        for i in range(1, n):
            self._place_after(i, mid, gap=12.0, overlap=15.0)
        end = Station(name="Endplate", y=465.0, role="end", sections=copy.deepcopy(mid.sections))
        self.stations.append(end)
        ep = Endplate(shape="Rectangle", corner_r=10.0, thickness=10.0, margin_front=40.0, margin_rear=40.0,
                      margin_top=40.0)
        ep.z_bottom = round(self.lowest_element_z() - 180.0)
        self.endplate = ep
        self.autofit_endplate()

    def load_preset(self, name: str):
        if name in REAR_PRESETS:
            return self._load_rear_preset(name)
        n = {PRESETS[0]: 1, PRESETS[1]: 2, PRESETS[2]: 3, PRESETS[3]: 4}.get(name, 2)
        specs = {
            1: [("Main", "4412", 300, 3.0)],
            2: [("Main", "4412", 260, 2.0), ("Flap1", "6409", 140, 18.0)],
            3: [("Main", "4412", 240, 1.0), ("Flap1", "6409", 130, 14.0), ("Flap2", "6409", 100, 28.0)],
            4: [("Main", "4412", 230, 1.0), ("Flap1", "6409", 120, 12.0),
                ("Flap2", "6409", 95, 24.0), ("Flap3", "6409", 75, 36.0)],
        }[n]
        self.elements = [ElementDef(name=nm, code=code) for nm, code, _, _ in specs]
        self._cache.clear()
        mid = Station(name="Midplane", y=0.0, role="mid", sections=[])
        for i, (_, _, ch, ang) in enumerate(specs):
            mid.sections.append(Section(chord=ch, angle=ang, x_le=0.0, z_le=135.0))
        self.stations = [mid]
        for i in range(1, n):
            self._place_after(i, mid, gap=12.0, overlap=15.0)
        end = Station(name="Endplate", y=650.0, role="end", sections=copy.deepcopy(mid.sections))
        self.stations.append(end)
        self.endplate = Endplate()
        self.autofit_endplate()

    # ---------------- element placement ----------------
    def _place_after(self, ei: int, st: Station, gap=12.0, overlap=15.0, tol=1e-4):
        """Put element ei in its slot behind element ei-1 on plane st: its LE `overlap` mm ahead of the
        TE in front (overlap = that TE's X - this LE's X) and its closest distance to that element = gap.
        Only the height changes, so this is a 1-D root search on a rigidly moved loop. Returns the gap
        actually reached: larger than asked only when the overlap makes the gap impossible (e.g. a flap far
        behind the TE), and the flap is then put at its closest possible position."""
        prev, cur = st.sections[ei - 1], st.sections[ei]
        tx, tz = self.chord_point(prev, 1.0)
        up = 1.0 if self.elements[ei - 1].inverted else -1.0     # slot side: above an inverted element
        gap = float(gap)
        cur.x_le = tx - float(overlap)
        cur.z_le = tz
        A = np.column_stack(self.section_loop(ei - 1, prev))
        B0 = np.column_stack(self.section_loop(ei, cur))
        pa = MplPath(A)

        reach = max(3.0 * gap, 40.0)    # distances beyond this only need to be "big"

        def f(u):                       # signed closest distance - gap; |f'| <= 1 where the loops are apart
            B = B0 + (0.0, up * u)
            lo_b, hi_b = B.min(axis=0) - reach, B.max(axis=0) + reach
            near = A[(A[:, 0] >= lo_b[0]) & (A[:, 0] <= hi_b[0]) & (A[:, 1] >= lo_b[1]) & (A[:, 1] <= hi_b[1])]
            d = min_dist(near, B)[0] if len(near) else reach
            if pa.contains_points(B).any() or MplPath(B).contains_points(A).any():
                d = -d
            return min(d, reach) - gap

        def done(u, fu):
            cur.z_le = tz + up * u
            return gap + fu

        u, fu = gap, f(gap)
        lo = hi = None                  # (u, f) with f < 0 / f >= 0
        if fu < 0:                      # too close / inside: climb out
            lo = (u, fu)
            for _ in range(60):
                u += max(1.0, -1.5 * fu, 0.25 * gap)
                fu = f(u)
                if fu >= 0:
                    break
                lo = (u, fu)
            hi = (u, fu)
        else:                           # clear: come down (sphere steps, sped up by secant steps)
            hi = (u, fu)
            last = None
            for _ in range(60):
                if hi[1] < tol:
                    return done(*hi)
                step = hi[1]
                if last is not None and hi[0] != last[0]:
                    slope = (last[1] - hi[1]) / (last[0] - hi[0])
                    if slope > 0.02:
                        step = hi[1] / min(slope, 1.0) * 1.1       # aim a little past the root -> bracket
                un = hi[0] - step
                fn = f(un)
                if fn < 0:
                    lo = (un, fn)
                    break
                if fn >= hi[1] - 1e-9:  # no longer getting closer: the gap can't be reached here
                    a, b = un, hi[0]    # closest position lies between -> golden-section minimum
                    g = 0.5 * (math.sqrt(5.0) - 1.0)
                    c, d = b - g * (b - a), a + g * (b - a)
                    fc, fd = f(c), f(d)
                    for _ in range(30):
                        if fc < fd:
                            b, d, fd = d, c, fc
                            c = b - g * (b - a)
                            fc = f(c)
                        else:
                            a, c, fc = c, d, fd
                            d = a + g * (b - a)
                            fd = f(d)
                    um = 0.5 * (a + b)
                    fm = f(um)
                    if fm < 0:          # the minimum dips inside after all -> bracket and solve
                        lo = (um, fm)
                        break
                    return done(um, fm)
                last, hi = hi, (un, fn)
            if lo is None:
                return done(*hi)
        # bracketed: Illinois regula falsi
        (u0, f0), (u1, f1) = lo, hi
        side = 0
        for _ in range(80):
            un = u1 - f1 * (u1 - u0) / (f1 - f0) if f1 != f0 else 0.5 * (u0 + u1)
            if not (min(u0, u1) < un < max(u0, u1)):
                un = 0.5 * (u0 + u1)
            fn = f(un)
            if fn >= 0:
                u1, f1 = un, fn
                if side == 1:
                    f0 *= 0.5
                side = 1
            else:
                u0, f0 = un, fn
                if side == -1:
                    f1 *= 0.5
                side = -1
            if (fn >= 0 and fn < tol) or abs(u1 - u0) < 1e-7:
                break
        return done(u1, f(u1))

    # ---------------- slot snapping ----------------
    def measure_slot(self, st: Station, ei: int):
        """(gap, overlap) of element ei behind element ei-1 on plane st (gap < 0 = intersecting)."""
        prev, cur = st.sections[ei - 1], st.sections[ei]
        A = np.column_stack(self.section_loop(ei - 1, prev))
        B = np.column_stack(self.section_loop(ei, cur))
        d, _, _ = min_dist(A, B)
        if loops_intersect(A, B):
            d = -d
        tx, _ = self.chord_point(prev, 1.0)
        return float(d), float(tx - cur.x_le)

    def measure_slots(self, st: Station):
        return {ei: self.measure_slot(st, ei) for ei in range(1, self.n_elem())}

    def uniform_slot(self, tol=0.01):
        """(gap, overlap) shared by every flap on every plane; either is None where they differ."""
        if self.n_elem() < 2:
            return None, None
        vals = [self.measure_slot(st, ei) for st in self.stations for ei in range(1, self.n_elem())]
        g = np.array([v[0] for v in vals])
        o = np.array([v[1] for v in vals])
        gu = round(float(g.mean()), 3) if np.ptp(g) <= tol else None
        ou = round(float(o.mean()), 3) if np.ptp(o) <= tol else None
        return gu, ou

    def set_all_slots(self, gap=None, overlap=None, stations=None, elements=None):
        """Put every flap (or `elements`) on every plane (or `stations`) at this gap and/or overlap; a value
        left as None keeps each flap's own. Flaps behind follow. Returns the largest gap shortfall (mm) where
        an overlap made the gap impossible (0 = all exact)."""
        worst = 0.0
        eis = list(range(1, self.n_elem())) if elements is None else [e for e in elements if e >= 1]
        for st in (self.stations if stations is None else stations):
            slots = self.measure_slots(st)
            for ei in eis:
                g, o = slots[ei]
                slots[ei] = (g if gap is None else float(gap), o if overlap is None else float(overlap))
            for ei in range(1, self.n_elem()):
                g, o = slots[ei]
                got = self._place_after(ei, st, g, o)
                worst = max(worst, got - g)
        return worst

    def resnap(self, st: Station, slots: dict, from_ei: int = 1):
        """Put elements from_ei, from_ei+1 ... back at their slot (gap, overlap) behind the element in
        front of them - flaps follow when the element ahead moves, turns or changes chord."""
        for ei in range(max(1, from_ei), self.n_elem()):
            if ei in slots:
                g, o = slots[ei]
                self._place_after(ei, st, float(g), float(o))

    def lowest_z_on(self, st: Station, ei: int):
        return float(self.section_points3d(ei, st.sections[ei], st.y)[:, 2].min())

    def place_element(self, ei: int, st: Station, gap: float, overlap: float):
        if ei <= 0:
            raise ValueError("The first element has nothing in front of it to be placed behind")
        self._place_after(ei, st, gap, overlap)

    def add_element(self, name=None, gap=12.0, overlap=15.0):
        last = self.n_elem() - 1
        e = ElementDef(name=name or f"Flap{self.n_elem()}", code="6409")
        self.elements.append(e)
        for st in self.stations:
            p = st.sections[last]
            st.sections.append(Section(chord=max(40.0, p.chord * 0.7), angle=p.angle + 12.0,
                                       x_le=p.x_le, z_le=p.z_le))
            self._place_after(last + 1, st, float(gap), float(overlap))

    def remove_element(self, ei: int):
        if self.n_elem() <= 1:
            raise ValueError("The wing needs at least one element")
        del self.elements[ei]
        for st in self.stations:
            del st.sections[ei]

    # ---------------- stations ----------------
    def _check_y(self, y, ignore=None, role="inter"):
        mid, end = self.mid(), self.end()
        for s in self.stations:
            if s is not ignore and abs(s.y - y) < 0.5:
                raise ValueError(f"A plane already exists at Y = {s.y:.1f} mm")
        if role == "inter" and not (mid.y < y < end.y):
            raise ValueError(f"Intermediate planes must lie between the midplane ({mid.y:.1f}) "
                             f"and the endplate plane ({end.y:.1f})")
        if role == "mid" and any(s.y <= y for s in self.stations if s is not ignore):
            raise ValueError("The midplane must stay inboard of every other plane")
        if role == "end" and any(s.y >= y for s in self.stations if s is not ignore):
            raise ValueError("The endplate plane must stay outboard of every other plane")
        if y < 0:
            raise ValueError("Y is measured from the car centreline and must be >= 0")

    def add_station(self, y: float, name: str | None = None, copy_from: Station | None = None):
        self._check_y(y)
        if copy_from is not None:
            secs = copy.deepcopy(copy_from.sections)
        else:
            secs = [self.section_at(ei, y) for ei in range(self.n_elem())]
        st = Station(name=name or f"Plane_Y{int(round(y))}", y=float(y), role="inter", sections=secs)
        self.stations.append(st)
        return st

    def set_station_y(self, st: Station, y: float):
        self._check_y(y, ignore=st, role=st.role)
        st.y = float(y)

    def delete_station(self, st: Station):
        if st.role != "inter":
            raise ValueError("The midplane and endplate planes cannot be deleted")
        self.stations.remove(st)

    def reinterpolate_intermediates(self):
        mid, end = self.mid(), self.end()
        span = end.y - mid.y
        for st in self.stations:
            if st.role == "inter":
                t = (st.y - mid.y) / span if span > 0 else 0
                st.sections = [lerp_section(mid.sections[i], end.sections[i], t) for i in range(self.n_elem())]

    def offset_midplane(self, dx=0.0, dz=0.0, dangle=0.0, dy=0.0, pivot_frac=0.0):
        mid = self.mid()
        if dy:
            self.set_station_y(mid, mid.y + dy)
        for sec in mid.sections:
            sec.x_le += dx
            sec.z_le += dz
            if dangle:
                self.set_chord_angle(sec, sec.chord, sec.angle + dangle, pivot_frac)

    def apply_planform(self, eis, sweep=0.0, dihedral=0.0, taper=1.0, twist=0.0):
        mid, end = self.mid(), self.end()
        span = end.y - mid.y
        for ei in eis:
            m = mid.sections[ei]
            e = end.sections[ei]
            e.x_le = m.x_le + span * math.tan(math.radians(sweep))
            e.z_le = m.z_le + span * math.tan(math.radians(dihedral))
            e.chord = m.chord * taper
            e.angle = m.angle + twist
            e.camber_scale, e.thickness_scale = m.camber_scale, m.thickness_scale
        self.reinterpolate_intermediates()

    # ---------------- tip curl ----------------
    def apply_tip_curl(self, eis, y_start: float, angle: float, n_planes: int = 4):
        """Curl elements eis along a circular arc from y_start to the endplate plane.
        angle (deg): + bends the span up (flap tips into the endplate), - bends it down (tip lip).
        Planes are added at equal angle steps; the leading edge follows the arc
        (y = y_start + R sin(theta), z rises by R (1 - cos(theta))) and every section is rolled
        by theta about its leading edge."""
        end = self.end()
        y_end = end.y
        if not (self.mid().y <= y_start < y_end - 1.0):
            raise ValueError(f"Curl start must lie between the midplane ({self.mid().y:.0f}) and "
                             f"the endplate plane ({y_end:.0f})")
        a = abs(float(angle))
        if a < 0.5 or a > 90.0:
            raise ValueError("Curl angle must be between 0.5 and 90 degrees (+ up, - down)")
        n = max(1, int(n_planes))
        R = (y_end - y_start) / math.sin(math.radians(a))
        sgn = 1.0 if angle > 0 else -1.0
        targets = [y_start] + [y_start + R * math.sin(math.radians(a * k / n)) for k in range(1, n)]
        for yt in targets:
            if all(abs(st.y - yt) > 0.5 for st in self.stations) and y_start - 1e-9 <= yt < y_end:
                if yt > self.mid().y:
                    self.add_station(round(yt, 3), name=f"Curl_Y{int(round(yt))}")
        for st in self.stations:
            if st.y < y_start - 1e-9:
                continue
            th = math.asin(min(1.0, max(0.0, (st.y - y_start) / R)))
            for ei in eis:
                sec = st.sections[ei]
                sec.z_le += sgn * R * (1.0 - math.cos(th))
                sec.curl = sgn * math.degrees(th)
        return R

    # ---------------- ride height ----------------
    def lowest_element_z(self, st: Station | None = None):
        sts = [st] if st else self.stations
        return min(float(self.section_points3d(ei, s.sections[ei], s.y)[:, 2].min())
                   for s in sts for ei in range(self.n_elem()))

    def set_ride_height(self, rh: float):
        ref = self.endplate.z_bottom if self.endplate.enabled else self.lowest_element_z()
        dz = rh - ref
        for st in self.stations:
            for sec in st.sections:
                sec.z_le += dz
        ep = self.endplate
        ep.z_bottom += dz
        ep.z_top += dz
        ep.custom_pts = [[p[0], p[1] + dz] for p in ep.custom_pts]
        return dz

    # ---------------- endplate ----------------
    def autofit_endplate(self):
        ep = self.endplate
        end = self.end()
        xs, zs = [], []
        for ei in range(self.n_elem()):
            P = self.section_points3d(ei, end.sections[ei], end.y)
            xs.append(P[:, 0])
            zs.append(P[:, 2])
        xs = np.concatenate(xs)
        zs = np.concatenate(zs)
        h = max(zs.max() + ep.margin_top - ep.z_bottom, 20.0)
        raked = ep.shape in ("Raked", "Custom")
        tf = math.tan(math.radians(ep.front_rake)) if raked else 0.0
        tr = math.tan(math.radians(ep.rear_rake)) if raked else 0.0
        # raked edges: the edge sits at x_front + (z - z_bottom) * tan(rake), keep every profile point clear
        ep.x_front = float((xs - (zs - ep.z_bottom) * tf).min() - ep.margin_front)
        ep.x_rear = float((xs - (zs - ep.z_bottom) * tr).max() + ep.margin_rear)
        ep.z_top = float(ep.z_bottom + h)
        if ep.shape == "Custom":
            ep.shape = "Raked"
            ep.custom_pts = []

    def endplate_vertices(self):
        ep = self.endplate
        if ep.shape == "Custom" and len(ep.custom_pts) >= 3:
            return np.array(ep.custom_pts, float)
        h = ep.z_top - ep.z_bottom
        fr = math.radians(ep.front_rake) if ep.shape == "Raked" else 0.0
        rr = math.radians(ep.rear_rake) if ep.shape == "Raked" else 0.0
        return np.array([[ep.x_front, ep.z_bottom],
                         [ep.x_rear, ep.z_bottom],
                         [ep.x_rear + h * math.tan(rr), ep.z_top],
                         [ep.x_front + h * math.tan(fr), ep.z_top]], float)

    def to_custom_endplate(self):
        self.endplate.custom_pts = self.endplate_vertices().tolist()
        self.endplate.shape = "Custom"

    def endplate_outline(self, spacing=4.0):
        v = self.endplate_vertices()
        f = fillet_polygon(v, self.endplate.corner_r)
        return densify_closed(f, spacing)

    def endplate_faces_y(self):
        """Base (flat-plate) inner / outer face Y, before any toe / curve / cant."""
        ep = self.endplate
        y_in = self.end().y + ep.y_gap
        return y_in, y_in + ep.thickness

    def endplate_is_flat(self):
        ep = self.endplate
        return (abs(ep.toe_angle) < 1e-9 and abs(ep.rear_curve_offset) < 1e-9 and
                abs(ep.front_curve_offset) < 1e-9 and abs(ep.cant_angle) < 1e-9 and
                ep.section == "Constant thickness")

    def endplate_xrange(self):
        v = self.endplate_vertices()
        return float(v[:, 0].min()), float(v[:, 0].max())

    def endplate_dy(self, x, z):
        """Outboard offset of the endplate mid-surface from the flat plate at (x, z)."""
        ep = self.endplate
        x = np.asarray(x, float)
        z = np.asarray(z, float)
        x0, x1 = self.endplate_xrange()
        L = max(x1 - x0, 1e-6)
        s = (x - x0) / L
        dy = (s - ep.toe_pivot_pct / 100.0) * L * math.tan(math.radians(ep.toe_angle))
        if ep.rear_curve_offset:
            sa = np.clip(ep.rear_curve_start / 100.0, 0.0, 0.99)
            u = np.clip((s - sa) / (1.0 - sa), 0.0, None)
            dy = dy + ep.rear_curve_offset * u ** 2
        if ep.front_curve_offset:
            sf = np.clip(ep.front_curve_end / 100.0, 0.01, 1.0)
            u = np.clip((sf - s) / sf, 0.0, None)
            dy = dy + ep.front_curve_offset * u ** 2
        zb = float(self.endplate_vertices()[:, 1].min())
        dy = dy + (z - zb) * math.tan(math.radians(ep.cant_angle))
        return dy

    def endplate_face_breaks(self):
        """x positions where the endplate faces are not smooth: (C1 breaks, C0 kinks, sqrt-like points)."""
        ep = self.endplate
        x0, x1 = self.endplate_xrange()
        L = max(x1 - x0, 1e-6)
        breaks, kinks, fine = [], [], []
        if ep.rear_curve_offset:
            breaks.append(x0 + float(np.clip(ep.rear_curve_start / 100.0, 0.0, 0.99)) * L)
        if ep.front_curve_offset:
            breaks.append(x0 + float(np.clip(ep.front_curve_end / 100.0, 0.01, 1.0)) * L)
        if ep.section != "Constant thickness":
            xs = np.linspace(x0, x1, 4001)
            f = (0.2969 * np.sqrt((xs - x0) / L) - 0.1260 * (xs - x0) / L - 0.3516 * ((xs - x0) / L) ** 2
                 + 0.2843 * ((xs - x0) / L) ** 3 - 0.1036 * ((xs - x0) / L) ** 4) / 0.10015 * ep.thickness / 2.0
            clamp = f < 0.4
            for i in range(1, len(xs)):
                if clamp[i] != clamp[i - 1]:
                    kinks.append(float(0.5 * (xs[i] + xs[i - 1])))
            kinks += [x0, x1]
            fine += [k for k in kinks]
        return breaks, kinks, fine

    def endplate_half_thickness(self, x):
        ep = self.endplate
        x = np.asarray(x, float)
        if ep.section == "Constant thickness":
            return np.full_like(x, ep.thickness / 2.0)
        x0, x1 = self.endplate_xrange()
        s = np.clip((x - x0) / max(x1 - x0, 1e-6), 0.0, 1.0)
        f = (0.2969 * np.sqrt(s) - 0.1260 * s - 0.3516 * s ** 2 + 0.2843 * s ** 3 - 0.1036 * s ** 4) / 0.10015
        return np.maximum(ep.thickness / 2.0 * f, 0.4)

    def endplate_faces_at(self, x, z):
        """Inner / outer face Y (unsigned) of the shaped endplate at points (x, z)."""
        y_in, _ = self.endplate_faces_y()
        mid = y_in + self.endplate.thickness / 2.0 + self.endplate_dy(x, z)
        h = self.endplate_half_thickness(x)
        return mid - h, mid + h

    def endplate_x_span(self, z):
        """x-extent of the (filleted) side outline at height z, or None."""
        ol = fillet_polygon(self.endplate_vertices(), self.endplate.corner_r)
        xs = []
        n = len(ol)
        for i in range(n):
            (xa, za), (xb, zb) = ol[i], ol[(i + 1) % n]
            if (za - z) * (zb - z) <= 0 and abs(zb - za) > 1e-12:
                xs.append(xa + (z - za) * (xb - xa) / (zb - za))
        if len(xs) < 2:
            return None
        return min(xs), max(xs)

    def endplate_slice_levels(self, n=None, pad=5.0):
        v = self.endplate_vertices()
        n = int(n or self.endplate.n_slices)
        return np.linspace(v[:, 1].min() - pad, v[:, 1].max() + pad, max(2, n))

    def endplate_mid_curve(self, z, pad=10.0, npts=60):
        """Mid-surface curve at height z, over the full endplate length (+pad) -> N x 3 (x, y, z)."""
        x0, x1 = self.endplate_xrange()
        xs = np.linspace(x0 - pad, x1 + pad, npts)
        y_in, _ = self.endplate_faces_y()
        ys = y_in + self.endplate.thickness / 2.0 + self.endplate_dy(xs, np.full_like(xs, z))
        return np.column_stack([xs, ys, np.full_like(xs, z)])

    def endplate_section_loop(self, z, pad=10.0, npts=60):
        """Closed horizontal section (inner face forward, outer face back) at height z."""
        x0, x1 = self.endplate_xrange()
        xs = x0 - pad + (x1 - x0 + 2 * pad) * cosine_x(npts)
        zz = np.full_like(xs, z)
        yi, yo = self.endplate_faces_at(xs, zz)
        return np.vstack([np.column_stack([xs, yi, zz]), np.column_stack([xs[::-1][1:-1], yo[::-1][1:-1], zz[1:-1]])])

    def endplate_tip_gaps(self):
        """Gap between the endplate inner face and each element's tip profile (LE, TE)."""
        end = self.end()
        out = []
        for ei, e in enumerate(self.elements):
            sec = end.sections[ei]
            g = []
            for fr in (0.0, 1.0):
                x, yy, z = self.chord_point3d(sec, fr, end.y)
                yi, _ = self.endplate_faces_at(np.array([x]), np.array([z]))
                g.append(float(yi[0] - yy))
            out.append((e.name, g[0], g[1]))
        return out

    def tip_extension_y(self):
        """Y for the tip-extension profile (past the endplate inner face everywhere), or None."""
        ep = self.endplate
        if not ep.enabled or not ep.extend_tips or self.endplate_is_flat():
            return None
        end = self.end()
        far = end.y
        shift = 0.0
        for ei in range(self.n_elem()):
            P = self.section_points3d(ei, end.sections[ei], end.y)
            yi, _ = self.endplate_faces_at(P[:, 0], P[:, 2])
            shift = max(shift, float((yi - P[:, 1]).max()))
        return end.y + max(shift, 0.0) + ep.tip_margin

    def endplate_mid_y(self, x, z):
        """Unsigned Y of the endplate's mid-surface at (x, z)."""
        y_in, _ = self.endplate_faces_y()
        return y_in + self.endplate.thickness / 2.0 + self.endplate_dy(x, z)

    def tips_into_endplate(self) -> bool:
        ep = self.endplate
        return bool(ep.enabled and ep.extend_tips)

    def tip_end_y(self, P):
        """Where the tip piece of profile P (N x 3) ends: on a PLANE through the endplate's mid-surface
        over the tip footprint when that plane stays well inside the plate (an exact, flat end face),
        otherwise on the curved mid-surface itself. -> (end Y per point, planar flag)."""
        ym = self.endplate_mid_y(P[:, 0], P[:, 2])
        if self.endplate_is_flat():
            return ym, True
        A = np.column_stack([np.ones(len(P)), P[:, 0], P[:, 2]])
        xs = np.linspace(P[:, 0].min(), P[:, 0].max(), 60)
        zs = np.linspace(P[:, 2].min(), P[:, 2].max(), 9)
        GX, GZ = np.meshgrid(xs, zs)
        gx, gz = GX.ravel(), GZ.ravel()
        gm = self.endplate_mid_y(gx, gz)
        G = np.column_stack([np.ones(len(gx)), gx, gz])
        c, *_ = np.linalg.lstsq(G, gm, rcond=None)
        dev = float(np.abs(G @ c - gm).max())
        if dev <= 0.6 * float(self.endplate_half_thickness(gx).min()):
            return A @ c, True
        return ym, False

    def tip_trim(self, ei: int):
        """Element ei's tip piece: the profile at y_c carried straight outboard until it reaches the
        middle of the endplate (so nothing pokes out of the endplate, a Combine gives one part and CFD
        meshers see one closed shape) -> (y_c, start N x 3, end N x 3, planar end) in internal coords,
        or None. y_c is the endplate plane, or a little further inboard where the endplate curves
        inboard of the tip profile (the main loft then stops there)."""
        if not self.tips_into_endplate():
            return None
        end = self.end()
        yc = end.y
        P = ye = None
        planar = True
        for _ in range(5):
            P = self.section_points3d(ei, self.section_at(ei, yc, smooth=True), yc)
            ye, planar = self.tip_end_y(P)
            short = float((ye - P[:, 1]).min())
            if short >= MIN_TIP_PIECE - 1e-6:
                break
            yc -= (MIN_TIP_PIECE - short) + 0.5
        if yc <= self.mid().y + 1.0 or float((ye - P[:, 1]).min()) < 0.5 * MIN_TIP_PIECE:
            return None
        Q = P.copy()
        Q[:, 1] = ye
        return yc, P, Q, planar

    def tip_extension_points(self, ei: int):
        """Element ei's tip-extension profile: the (curled) endplate-plane profile moved outboard."""
        ye = self.tip_extension_y()
        if ye is None:
            return None
        end = self.end()
        P = self.section_points3d(ei, end.sections[ei], end.y)
        P[:, 1] += ye - end.y
        return P

    def footplate_outline(self, spacing=4.0):
        """Footplate outline in (x, y_unsigned) coordinates - follows the endplate's plan shape."""
        ep = self.endplate
        v = self.endplate_vertices()
        zb = float(v[:, 1].min())
        x0 = v[:, 0].min() + ep.fp_inset_front
        x1 = v[:, 0].max() - ep.fp_inset_rear
        if self.endplate_is_flat():
            y_in, y_out = self.endplate_faces_y()
            y0 = max(0.0, y_in - ep.fp_inboard)
            y1 = y_out + ep.fp_outboard
            rect = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], float)
            r = min(ep.corner_r, 0.45 * (y1 - y0), 0.45 * (x1 - x0))
            return densify_closed(fillet_polygon(rect, r), spacing)
        xs = np.linspace(x0, x1, 16)
        yi, yo = self.endplate_faces_at(xs, np.full_like(xs, zb))
        inner = np.column_stack([xs, np.maximum(0.0, yi - ep.fp_inboard)])
        outer = np.column_stack([xs, yo + ep.fp_outboard])
        poly = np.vstack([inner, outer[::-1]])
        r = min(ep.corner_r, 0.45 * float((outer[:, 1] - inner[:, 1]).min()), 0.45 * (x1 - x0))
        return densify_closed(fillet_polygon(poly, r, n_arc=6), spacing)

    # ---------------- paths ----------------
    def path_fraction(self) -> float:
        s = self.settings
        m = {"Leading edge (0%)": 0.0, "Quarter chord (25%)": 0.25,
             "Mid chord (50%)": 0.5, "Trailing edge (100%)": 1.0}
        if s.path_ref in m:
            return m[s.path_ref]
        return float(s.path_custom_pct) / 100.0

    def curve_points(self, ei: int, frac: float, straight=None, densify=None, with_ext=False):
        """Spanwise curve through the chord point 'frac' of element ei -> N x 3 (x, y_unsigned, z)."""
        s = self.settings
        if straight is None:
            straight = s.path_type.startswith("Straight")
        if densify is None:
            densify = int(s.path_densify)
        sts = [self.mid(), self.end()] if straight else self.stations_sorted()
        pts = np.array([self.chord_point3d(st.sections[ei], frac, st.y) for st in sts])
        if with_ext:
            ye = self.tip_extension_y()
            if ye is not None:
                last = pts[-1].copy()
                last[1] += ye - self.end().y
                pts = np.vstack([pts, last])
        if densify and densify > len(pts):
            t = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
            tq = np.linspace(0.0, t[-1], densify)
            if len(pts) >= 3:
                pts = np.column_stack([natural_cubic(t, pts[:, k], tq) for k in range(3)])
            else:
                pts = np.column_stack([np.interp(tq, t, pts[:, k]) for k in range(3)])
        return pts

    # ---------------- checks ----------------
    def report(self, st: Station):
        lines = []
        loops = [np.column_stack(self.section_loop(ei, st.sections[ei])) for ei in range(self.n_elem())]
        for ei in range(self.n_elem()):
            sec = st.sections[ei]
            tx, tz = self.chord_point(sec, 1.0)
            lines.append(f"{self.elements[ei].name}: c={sec.chord:.1f}  a={sec.angle:.2f} deg  "
                         f"LE=({sec.x_le:.1f}, {sec.z_le:.1f})  TE=({tx:.1f}, {tz:.1f})"
                         + (f"  curl={sec.curl:+.1f} deg" if abs(getattr(sec, "curl", 0.0)) > 1e-6 else ""))
        for ei in range(1, self.n_elem()):
            d, _, _ = min_dist(loops[ei - 1], loops[ei])
            inter = loops_intersect(loops[ei - 1], loops[ei])
            tx, _ = self.chord_point(st.sections[ei - 1], 1.0)
            ov = tx - st.sections[ei].x_le
            msg = f"Gap {self.elements[ei-1].name}->{self.elements[ei].name}: "
            msg += "INTERSECTING!" if inter else f"{d:.2f} mm"
            msg += f"   overlap {ov:.1f} mm"
            lines.append(msg)
        lo = min(float(self.section_points3d(ei, st.sections[ei], st.y)[:, 2].min()) for ei in range(self.n_elem()))
        lines.append(f"Lowest element point on this plane: Z = {lo:.1f} mm")
        if any(abs(getattr(sc, "curl", 0.0)) > 1e-6 for sc in st.sections):
            lines.append("(curled sections: gaps above are measured in each section's own plane)")
        lo_all = self.lowest_element_z()
        mc = self.settings.min_clearance
        lines.append(f"Lowest element point (all planes): Z = {lo_all:.1f} mm"
                     + ("" if lo_all >= mc else f"   ** BELOW {mc:.0f} mm MIN CLEARANCE **"))
        if self.endplate.enabled:
            zb = float(self.endplate_vertices()[:, 1].min())
            lines.append(f"Endplate bottom (ride height ref): Z = {zb:.1f} mm"
                         + ("" if zb >= mc else f"   ** BELOW {mc:.0f} mm **"))
            into = self.tips_into_endplate()
            for ei, (nm, gle, gte) in enumerate(self.endplate_tip_gaps()):
                flag = ""
                if max(abs(gle), abs(gte)) > 2.0:
                    flag = "   (tip runs into the endplate)" if into else "   ** tip not on endplate face **"
                lines.append(f"Tip gap {nm} -> endplate face: LE {gle:+.1f}  TE {gte:+.1f} mm{flag}")
                if into:
                    tr = self.tip_trim(ei)
                    if tr is None:
                        lines.append(f"   ** {nm}: tip cannot reach the endplate mid-surface **")
                    elif tr[0] < self.end().y - 1e-6:
                        lines.append(f"   {nm}: endplate curves inboard - wing stops at |Y| = {tr[0]:.1f} mm, "
                                     f"tip piece runs on into the endplate")
            if into:
                lines.append("Solids: wing tips run into the endplate and stop on its mid-surface (no trimming needed)")
        for txt, ok in self.rule_checks():
            lines.append(txt + ("" if ok else "   ** OVER THE LIMIT **"))
        return lines

    # ---------------- placement in car coordinates ----------------
    def wing_front_x(self):
        """Front-most X (internal coords) of the whole wing assembly."""
        xs = [float(self.section_loop(ei, st.sections[ei])[0].min())
              for st in self.stations for ei in range(self.n_elem())]
        if self.endplate.enabled:      # the real (rounded) outline, not the sharp corner points
            xs.append(float(self.endplate_outline()[:, 0].min()))
        return min(xs)

    def wing_rear_x(self):
        """Rear-most X (internal coords) of the whole wing assembly."""
        xs = [float(self.section_loop(ei, st.sections[ei])[0].max())
              for st in self.stations for ei in range(self.n_elem())]
        if self.endplate.enabled:
            xs.append(float(self.endplate_outline()[:, 0].max()))
        return max(xs)

    def relative_to_front(self) -> bool:
        return str(self.settings.place_mode).startswith("Relative to car front")

    def relative_to_rear(self) -> bool:
        return str(self.settings.place_mode).startswith("Relative to rear")

    def car_dir(self) -> float:
        return 1.0 if str(self.settings.car_x_dir).startswith("+X points rear") else -1.0

    def to_car(self, P):
        """Internal (x, y_unsigned, z) -> car CAD (X, Y, Z) in mm."""
        P = np.atleast_2d(np.asarray(P, float))
        s = self.settings
        sign = self.side_sign()
        if self.relative_to_front():
            d = self.car_dir()
            X = s.car_front_x + d * (P[:, 0] - self.wing_front_x() + s.wing_gap_front)
            Y = s.car_front_y + sign * P[:, 1]
            Z = (s.car_front_z - s.car_front_height) + P[:, 2]
        elif self.relative_to_rear():
            d = self.car_dir()
            X = s.rear_axle_x + d * (P[:, 0] - self.wing_rear_x() + s.wing_gap_rear)
            Y = s.rear_axle_y + sign * P[:, 1]
            Z = (s.rear_axle_z - s.rear_axle_height) + P[:, 2]
        else:
            X = P[:, 0] + s.off_x
            Y = sign * P[:, 1] + s.off_y
            Z = P[:, 2] + s.off_z
        return np.column_stack([X, Y, Z])

    def placement_summary(self):
        """Bounding box of the wing in car CAD coordinates (mm)."""
        pts = []
        for st in self.stations:
            for ei in range(self.n_elem()):
                pts.append(self.section_points3d(ei, st.sections[ei], st.y))
        if self.endplate.enabled:
            ol = self.endplate_outline()
            yi, yo = self.endplate_faces_at(ol[:, 0], ol[:, 1])
            pts.append(np.column_stack([ol[:, 0], yo, ol[:, 1]]))
        C = self.to_car(np.vstack(pts))
        lo, hi = C.min(0), C.max(0)
        sw = self.to_car([[self.wing_front_x(), 0.0, 0.0]])[0]
        sr = self.to_car([[self.wing_rear_x(), 0.0, 0.0]])[0]
        return {"lo": lo, "hi": hi, "front_x": sw[0], "rear_x": sr[0], "ground_z": sw[2], "centre_y": sw[1]}

    def from_car(self, C):
        """Car CAD (X, Y, Z) -> internal (x, y_signed, z), i.e. the coordinates the views draw in."""
        C = np.atleast_2d(np.asarray(C, float))
        s = self.settings
        if self.relative_to_front():
            d = self.car_dir()
            x = (C[:, 0] - s.car_front_x) / d + self.wing_front_x() - s.wing_gap_front
            y = C[:, 1] - s.car_front_y
            z = C[:, 2] - (s.car_front_z - s.car_front_height)
        elif self.relative_to_rear():
            d = self.car_dir()
            x = (C[:, 0] - s.rear_axle_x) / d + self.wing_rear_x() - s.wing_gap_rear
            y = C[:, 1] - s.rear_axle_y
            z = C[:, 2] - (s.rear_axle_z - s.rear_axle_height)
        else:
            x, y, z = C[:, 0] - s.off_x, C[:, 1] - s.off_y, C[:, 2] - s.off_z
        return np.column_stack([x, y, z])

    def highest_z(self):
        z = [float(self.section_points3d(ei, st.sections[ei], st.y)[:, 2].max())
             for st in self.stations for ei in range(self.n_elem())]
        if self.endplate.enabled:
            z.append(float(self.endplate_outline()[:, 1].max()))
        return max(z)

    def half_width(self):
        """Largest distance from the car centreline (endplate outer face included)."""
        y = [float(np.abs(self.section_points3d(ei, st.sections[ei], st.y)[:, 1]).max())
             for st in self.stations for ei in range(self.n_elem())]
        if self.endplate.enabled:
            ol = self.endplate_outline()
            _, yo = self.endplate_faces_at(ol[:, 0], ol[:, 1])
            y.append(float(np.max(np.abs(yo))))
        return max(y)

    def rule_checks(self):
        """[(text, ok)] for the rule limits that are switched on (non-zero)."""
        s = self.settings
        out = []
        if s.max_height > 0:
            h = self.highest_z()
            out.append((f"Highest point {h:.1f} mm above ground (max {s.max_height:.0f})", h <= s.max_height))
        if s.max_width > 0:
            w = 2.0 * self.half_width()
            out.append((f"Overall width {w:.1f} mm, both sides (max {s.max_width:.0f})", w <= s.max_width))
        if s.max_overhang > 0:
            if self.relative_to_rear():
                o = s.wing_gap_rear
                out.append((f"Rear overhang {o:.1f} mm behind the rear axle (max {s.max_overhang:.0f})",
                            o <= s.max_overhang))
            else:
                out.append(("Rear overhang: set Placement to 'Relative to rear axle' to check it", True))
        return out

    # ---------------- serialisation ----------------
    def to_dict(self):
        return {
            "app": "FrontWingDesigner", "version": VERSION,
            "settings": asdict(self.settings),
            "elements": [asdict(e) for e in self.elements],
            "stations": [{"name": s.name, "y": s.y, "role": s.role,
                          "sections": [asdict(x) for x in s.sections]} for s in self.stations],
            "endplate": asdict(self.endplate),
        }

    def from_dict(self, d):
        settings = _dc_from_dict(Settings, d.get("settings"))
        elements = [_dc_from_dict(ElementDef, e) for e in d.get("elements", [])]
        stations = []
        for s in d.get("stations", []):
            stations.append(Station(name=s.get("name", "Plane"), y=float(s.get("y", 0)),
                                    role=s.get("role", "inter"),
                                    sections=[_dc_from_dict(Section, x) for x in s.get("sections", [])]))
        if not elements or not stations:
            raise ValueError("Project file has no elements or planes")
        if sum(s.role == "mid" for s in stations) != 1 or sum(s.role == "end" for s in stations) != 1:
            raise ValueError("Project file must contain exactly one midplane and one endplate plane")
        if any(len(s.sections) != len(elements) for s in stations):
            raise ValueError("Every plane must have one section per element")
        settings.side = SIDES[0] if str(settings.side).startswith("-") else SIDES[1]
        if settings.part not in ("front", "rear"):
            settings.part = "front"
        if settings.place_mode not in PLACE_MODES:
            settings.place_mode = PLACE_MODES[1] if str(settings.place_mode).startswith("Relative") else PLACE_MODES[0]
        self.settings, self.elements, self.stations = settings, elements, stations
        self.endplate = _dc_from_dict(Endplate, d.get("endplate"))
        self._cache.clear()

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)

    def load(self, path):
        with open(path, "r", encoding="utf-8") as f:
            self.from_dict(json.load(f))

    # ---------------- export ----------------
    def export(self, folder: str, opts: dict | None = None, project=None):
        """Write every curve / solid of this wing into folder/<wing name>/.
        project: the AeroProject this wing belongs to - its .fwd.json then holds all parts."""
        o = {"profiles": True, "endplate": True, "footplate": True, "paths": True,
             "guides": self.settings.export_guides, "json": True, "csv": True, "readme": True,
             "all_curves": True, "macro": True, "step": True}
        o.update(opts or {})
        s = self.settings
        sign = self.side_sign()
        scale = 0.001 if s.units == "m" else 1.0
        dec = int(s.decimals)
        delim = {"Tab": "\t", "Space": " ", "Comma": ","}.get(s.delimiter, "\t")
        root = os.path.join(folder, safe_name(s.wing_name))
        written = []
        all_dir = os.path.join(root, ALL_CURVES_DIR)
        all_names = set()
        if o["all_curves"] and os.path.isdir(all_dir):
            for fn in os.listdir(all_dir):          # clear stale curves from a previous export
                if fn.lower().endswith(".txt"):
                    try:
                        os.remove(os.path.join(all_dir, fn))
                    except OSError:
                        pass

        def write(rel, pts3, close=False):
            pts3 = np.asarray(pts3, float)
            if close and len(pts3) and np.linalg.norm(pts3[0] - pts3[-1]) > 1e-9:
                pts3 = np.vstack([pts3, pts3[:1]])
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            C = self.to_car(pts3) * scale + 0.0          # + 0.0 avoids "-0.0000"
            text = "".join(f"{X:.{dec}f}{delim}{Y:.{dec}f}{delim}{Z:.{dec}f}\n" for X, Y, Z in C)
            with open(path, "w", encoding="utf-8", newline="\r\n") as f:
                f.write(text)
            written.append(path)
            if o["all_curves"]:                     # flat copy for a SolidWorks batch-import macro
                name = short_curve_name(os.path.basename(rel))
                if name in all_names:
                    name = safe_name(os.path.dirname(rel)) + "__" + name
                all_names.add(name)
                os.makedirs(all_dir, exist_ok=True)
                cp = os.path.join(all_dir, name)
                with open(cp, "w", encoding="utf-8", newline="\r\n") as f:
                    f.write(text)
                written.append(cp)

        sts = self.stations_sorted()
        if o["profiles"]:
            for si, st in enumerate(sts):
                for ei, e in enumerate(self.elements):
                    pts = self.section_points3d(ei, st.sections[ei], st.y)
                    sharp = np.linalg.norm(pts[0] - pts[-1]) < 1e-6
                    if sharp:
                        pts = pts[:-1]
                    write(os.path.join("profiles", f"P{si:02d}_{safe_name(st.name)}_E{ei+1}_{safe_name(e.name)}.txt"),
                          pts, close=sharp or s.close_blunt_te)
            ye = self.tip_extension_y()
            if ye is not None:
                end = self.end()
                for ei, e in enumerate(self.elements):
                    pts = self.tip_extension_points(ei)
                    sharp = np.linalg.norm(pts[0] - pts[-1]) < 1e-6
                    if sharp:
                        pts = pts[:-1]
                    write(os.path.join("profiles", f"P{len(sts):02d}_TipExtension_E{ei+1}_{safe_name(e.name)}.txt"),
                          pts, close=sharp or s.close_blunt_te)
            if self.tips_into_endplate() and not self.endplate_is_flat():
                for ei, e in enumerate(self.elements):    # the tip already cut on the endplate mid-surface
                    tr = self.tip_trim(ei)
                    if tr is not None:
                        pts = tr[2]
                        sharp = np.linalg.norm(pts[0] - pts[-1]) < 1e-6
                        write(os.path.join("profiles", f"TipTrim_E{ei+1}_{safe_name(e.name)}.txt"),
                              pts[:-1] if sharp else pts, close=True)
        if self.endplate.enabled:
            if o["endplate"]:
                ol = self.endplate_outline()
                yi, yo = self.endplate_faces_at(ol[:, 0], ol[:, 1])
                for tag, yy in (("inner_face", yi), ("outer_face", yo)):
                    write(os.path.join("endplate", f"Endplate_{tag}.txt"),
                          np.column_stack([ol[:, 0], yy, ol[:, 1]]), close=True)
                y_in, _ = self.endplate_faces_y()
                v = self.endplate_vertices()
                write(os.path.join("endplate", "Endplate_corner_vertices_inner.txt"),
                      np.column_stack([v[:, 0], np.full(len(v), y_in), v[:, 1]]), close=True)
                if not self.endplate_is_flat():
                    write(os.path.join("endplate", "Endplate_side_outline_for_trim.txt"),
                          np.column_stack([ol[:, 0], np.full(len(ol), y_in), ol[:, 1]]), close=True)
                    for k, zz in enumerate(self.endplate_slice_levels()):
                        write(os.path.join("endplate", "surface", f"EP_midsurface_{k:02d}_Z{zz:.0f}.txt"),
                              self.endplate_mid_curve(zz))
                        if self.endplate.section != "Constant thickness":
                            write(os.path.join("endplate", "sections", f"EP_section_{k:02d}_Z{zz:.0f}.txt"),
                                  self.endplate_section_loop(zz), close=True)
            if o["footplate"] and self.endplate.footplate:
                fo = self.footplate_outline()
                zb = float(self.endplate_vertices()[:, 1].min())
                write(os.path.join("endplate", "Footplate_bottom.txt"),
                      np.column_stack([fo[:, 0], fo[:, 1], np.full(len(fo), zb)]), close=True)
                write(os.path.join("endplate", "Footplate_top.txt"),
                      np.column_stack([fo[:, 0], fo[:, 1], np.full(len(fo), zb + self.endplate.fp_thickness)]),
                      close=True)
        if o["paths"]:
            frac = self.path_fraction()
            for ei, e in enumerate(self.elements):
                write(os.path.join("paths", f"Path_E{ei+1}_{safe_name(e.name)}_{int(round(frac*100))}pc.txt"),
                      self.curve_points(ei, frac, with_ext=True))
                if o["guides"]:
                    write(os.path.join("paths", f"Guide_E{ei+1}_{safe_name(e.name)}_LE.txt"),
                          self.curve_points(ei, 0.0, with_ext=True))
                    write(os.path.join("paths", f"Guide_E{ei+1}_{safe_name(e.name)}_TE.txt"),
                          self.curve_points(ei, 1.0, with_ext=True))
        if o["json"]:
            p = os.path.join(root, f"{safe_name(s.wing_name)}.fwd.json")
            os.makedirs(root, exist_ok=True)
            if project is not None:
                project.save(p)
            else:
                self.save(p)
            written.append(p)
        if o["csv"]:
            p = os.path.join(root, "section_table.csv")
            os.makedirs(root, exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write("plane,Y_mm,element,airfoil,inverted,chord_mm,angle_deg,x_LE_mm,z_LE_mm,"
                        "x_TE_mm,z_TE_mm,camber_scale,thickness_scale\n")
                for st in sts:
                    for ei, e in enumerate(self.elements):
                        c = st.sections[ei]
                        tx, tz = self.chord_point(c, 1.0)
                        foil = airfoil_label(e)
                        f.write(f"{st.name},{sign*st.y:.2f},{e.name},{foil},{e.inverted},{c.chord:.2f},"
                                f"{c.angle:.3f},{c.x_le:.2f},{c.z_le:.2f},{tx:.2f},{tz:.2f},"
                                f"{c.camber_scale:.3f},{c.thickness_scale:.3f}\n")
            written.append(p)
        if o["all_curves"] and o.get("macro", True):
            import sw_macro
            os.makedirs(all_dir, exist_ok=True)
            with open(os.path.join(all_dir, sw_macro.ALL_CURVES_INFO), "w", encoding="utf-8") as f:
                f.write(f"units={s.units}\nwing={s.wing_name}\n")
            abs_all = os.path.abspath(all_dir)
            for ext, bas in ((".swb", False), (".bas", True)):
                p = os.path.join(root, "Import_to_SolidWorks" + ext)
                with open(p, "w", encoding="utf-8", newline="") as f:
                    f.write(sw_macro.macro_text(abs_all, for_bas=bas))
                written.append(p)
            try:  # pointer used by the macro to find the latest export
                base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
                d = os.path.join(base, "FrontWingDesigner")
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "last_export.txt"), "w", encoding="utf-8") as f:
                    f.write(abs_all + "\n")
            except OSError:
                pass
        self.last_notes = []
        if o.get("step"):
            import step_export
            p = os.path.join(root, f"{safe_name(s.wing_name)}.step")
            os.makedirs(root, exist_ok=True)
            try:
                names, notes = step_export.export_step(self, p, both_sides=s.step_both_sides)
                written.append(p)
                self.last_notes = [f"STEP: {len(names)} solid bodies ({', '.join(names)})"] + notes
            except Exception as ex:  # noqa - never lose the curve export because of the solid
                self.last_notes = [f"STEP export failed: {ex}"]
        if o["readme"]:
            p = os.path.join(root, "README_SolidWorks_import.txt")
            os.makedirs(root, exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(solidworks_guide(self))
            written.append(p)
        return root, written


def solidworks_guide(model: WingModel | None = None) -> str:
    units = model.settings.units if model else "mm"
    side = model.settings.side if model else "-Y side"
    placement = ""
    if model is not None and model.relative_to_front():
        s = model.settings
        placement = (f"Placed relative to the car front: front point ({s.car_front_x:g}, {s.car_front_y:g}, "
                     f"{s.car_front_z:g}) mm, {s.car_x_dir}, wing front {s.wing_gap_front:g} mm behind it,\n"
                     f"ground at Z = {s.car_front_z - s.car_front_height:g} mm. The curves import straight onto "
                     f"the car - no moving needed.\n")
    elif model is not None and model.relative_to_rear():
        s = model.settings
        placement = (f"Placed relative to the rear axle: axle point ({s.rear_axle_x:g}, {s.rear_axle_y:g}, "
                     f"{s.rear_axle_z:g}) mm, {s.car_x_dir}, wing rear {s.wing_gap_rear:g} mm behind it,\n"
                     f"ground at Z = {s.rear_axle_z - s.rear_axle_height:g} mm. The curves import straight onto "
                     f"the car - no moving needed.\n")
    title = "REAR WING" if (model is not None and model.is_rear()) else "FRONT WING"
    return f"""FRONT WING DESIGNER - {title} - SOLIDWORKS IMPORT GUIDE
=============================================

Coordinates: X rearward, Y lateral (car centreline Y = 0), Z up (ground Z = 0).
Exported units: {units}.  Side exported: {side}.
{placement}
Every .txt file holds one curve: X Y Z per line, ready for
Insert > Curve > Curve Through XYZ Points.

FOLDERS
  profiles/  one closed (or blunt-TE open) aerofoil loop per element per plane
             P00_... is the midplane, the highest number is the profile next to the endplate
  paths/     Path_E#   = sweep path through the chosen chord point (e.g. 25%)
             Guide_E#_LE / _TE = leading / trailing edge guide curves
  endplate/  Endplate inner/outer face outlines, corner vertices, footplate outlines
  all_curves/ a flat copy of EVERY curve above (only curve .txt files) with SHORT names
             (Main_P0 = Main element on plane 0 = midplane, Main_path, Main_LE, EP_inner,
             EP_mid3, FP_bottom ...) - point a SolidWorks batch-import macro at this folder
  Import_to_SolidWorks.swb / .bas   ready-made import macro (see 0 below)
  <name>.step  the finished wing as SOLID bodies (every element, endplate, footplate) in car
               coordinates - File > Open in SolidWorks / import into Star-CCM+, no rebuilding

0) QUICKEST: RUN THE MACRO
   Open a new Part (MMGS), Tools > Macro > Run, set file type to *.swb, pick
   Import_to_SolidWorks.swb. It inserts every curve and, for every aerofoil profile,
   makes a plane through it, a sketch with the curve converted into it, and a line
   closing the blunt trailing edge - ready for Loft / Sweep. (If your SolidWorks
   refuses .swb: Tools > Macro > New, save a .swp, then in the VBA editor
   File > Import File > Import_to_SolidWorks.bas, and run it.)
   The macro finds the curves itself: all_curves next to the macro, otherwise the
   last export from Front Wing Designer, otherwise it asks for the folder.
  section_table.csv   every plane / element parameter
  *.fwd.json          the project - reopen it in Front Wing Designer to keep editing

1) SET UP THE PART
   New Part, then Tools > Options > Document Properties > Units = MMGS
   (must match the exported units or the wing comes in 1000x off).

2) IMPORT CURVES
   Insert > Curve > Curve Through XYZ Points > Browse.
   Change the file-type filter to *.txt, pick a file, click OK.
   Repeat for every profile, path and guide you want.
   The curves arrive already positioned in 3-D at the right Y.

3) TURN A PROFILE CURVE INTO A SKETCH
   Profile planes are normal to Y, so they are parallel to the XZ plane
   (SolidWorks' Top Plane when the car is modelled Z-up).
   Reference Geometry > Plane, parallel to Top Plane, through a point of the curve
   (or offset by the plane's Y).  Sketch on it > Convert Entities > pick the curve.
   Blunt trailing edge (default): the loop is open at the TE - draw one short Line
   between the two TE end points to close it.

4a) SWEEP (one element at a time)
   Profile = the midplane sketch of that element
   Path    = Path_E#_..pc curve
   Guide curves = Guide_E#_LE and Guide_E#_TE  (lets chord, twist, sweep and
   dihedral change along the span exactly as designed).
   Options: Profile orientation "Follow path", Profile twist "Follow path and
   1st guide curve" (or "Minimum twist").  Untick "Merge result" for multibody.

4b) LOFT (often cleaner when you have several intermediate planes)
   Insert > Boss/Base > Loft, profiles = sketches of P00 ... Pnn in order,
   Guide curves = Guide_E#_LE and Guide_E#_TE.  Untick Merge result.

5) ENDPLATE / FOOTPLATE
   CURVED / TOED / CANTED ENDPLATE (outwash) - exported when the plan shape is not flat:
     a) Import every endplate/surface/EP_midsurface_*.txt (horizontal mid-surface curves).
        Insert > Surface > Loft through them (bottom to top)  -> curved sheet.
     b) Insert > Boss/Base > Thicken, thickness = endplate thickness, "both sides".
     c) Sketch Endplate_side_outline_for_trim.txt on a plane parallel to Top Plane
        (Convert Entities), Extruded Cut > Through All - Both, tick "Flip side to cut"
        so only the endplate outline is kept.
     Aerofoil section: instead of a+b, Loft a SOLID through endplate/sections/EP_section_*.txt.
     d) WING TIPS: a curved endplate is not parallel to the flat tip profile, so the export adds a
        Pnn_TipExtension_E# profile just past the endplate (paths/guides run to it too).
        Sweep/loft each element out to that extension, then trim the overhang:
        Insert > Cut > With Surface, pick the endplate's INNER face, keep the inboard side
        (or Combine > Subtract the endplate body from the wing bodies).
     Endplate_inner_face / _outer_face.txt are the trimmed outline drawn ON the curved faces
     (handy as a check or as loft guide curves).
   FLAT ENDPLATE:
   Import Endplate_inner_face.txt, sketch on a plane through it (parallel to Top
   Plane), Convert Entities, Extruded Boss outboard by the endplate thickness.
   Endplate_corner_vertices_inner.txt gives the exact corner points if you prefer
   to sketch the outline with lines + sketch fillets.
   Footplate: sketch Footplate_bottom.txt on a plane parallel to the XY plane at
   the ride height, extrude up by the footplate thickness.

6) OTHER SIDE
   Mirror the bodies about the car centre plane (Y = 0, the XZ plane).

7) EXPORT TO STAR-CCM+
   Keep elements as separate bodies if you want separate force reports per
   element; save as Parasolid (.x_t) or STEP.
"""
