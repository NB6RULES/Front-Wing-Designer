"""
nose_core.py - parametric nose cone for the aero package (Front Wing Designer)
============================================================================

Coordinates (same convention as the wings):
    X  = streamwise, positive rearward.  X = 0 is the chassis front face (where the nose cone
         meets the chassis); the nose tip is at X = -length.
    Y  = lateral, car centreline at Y = 0 (signed - the nose is one symmetric body).
    Z  = up, ground at Z = 0.  All lengths in mm.

How the shape is built:
  * the chassis front profile (imported from DXF / SVG, or a default) is the rear section;
  * three guide lines run from the tip point to that profile - the TOP line and BOTTOM line
    (side view) and the HALF-WIDTH line (plan view).  Each has a shape family (smooth / elliptical /
    Von Karman / power series / straight) and 0-2 shape parameters;
  * every cross-section is the chassis profile morphed towards a rounded tip section
    (superellipse) and scaled into the box given by the three guide lines;
  * sections are split into four quarters at the top, right side, bottom and left side key
    points, so every section has the same structure (good lofts, exact guide curves).
"""

from __future__ import annotations

import copy
import json
import math
import os
from dataclasses import dataclass, field, asdict, fields

import numpy as np

from wing_core import (VERSION, CAR_X_DIRS, safe_name, short_curve_name, ALL_CURVES_DIR, _dc_from_dict)

GUIDE_SHAPES = ["Smooth", "Elliptical", "Von Karman (Haack)", "Power series", "Straight (conical)"]
GUIDE_PARAMS = {   # shape -> (label a, label b)  (None = parameter not used)
    "Smooth": ("Tip roundness (0-1)", "Fullness (0-1)"),
    "Elliptical": (None, None),
    "Von Karman (Haack)": (None, None),
    "Power series": ("Exponent n (0.1-1.5)", None),
    "Straight (conical)": (None, None),
}
NOSE_PLACE_MODES = ["Offsets (nose coordinates + offset)", "Relative to car front"]
NOSE_EXPORT_OPTS = ["profiles", "guides", "json", "csv", "readme", "all_curves", "macro", "step"]


@dataclass
class NoseCone:
    length: float = 700.0               # tip -> chassis front face
    straight_len: float = 0.0           # parallel run just ahead of the chassis front face
    bulk_bottom_z: float = 100.0        # lowest point of the chassis front profile above the ground
    tip_z: float = 170.0                # nose tip height above the ground
    top_shape: str = "Smooth"           # side view, top line
    top_a: float = 0.3
    top_b: float = 0.45
    bot_shape: str = "Smooth"           # side view, bottom line
    bot_a: float = 0.15
    bot_b: float = 0.1
    plan_shape: str = "Smooth"          # plan view, half-width
    plan_a: float = 0.6
    plan_b: float = 0.55
    tip_squareness: float = 2.2         # tip cross-section: 2 = ellipse, higher = squarer
    section_morph: float = 1.5          # > 1 keeps the chassis section shape further forward
    profile: list = field(default_factory=list)   # [[y, z], ...] chassis front outline (mm), as imported
    profile_name: str = ""
    profile_rotate: float = 0.0         # deg, anticlockwise (front view) - turns a sideways / upside-down drawing


@dataclass
class NoseSettings:
    nose_name: str = "NoseCone_v1"
    n_sections: int = 10                # loft sections exported (plus the chassis profile)
    n_quarter: int = 24                 # points per quarter of every section
    min_clearance: float = 40.0
    units: str = "mm"
    decimals: int = 4
    delimiter: str = "Tab"
    export_dir: str = ""
    place_mode: str = "Relative to car front"
    car_front_x: float = 0.0            # car front reference point (same as the front wing's)
    car_front_y: float = 0.0
    car_front_z: float = 0.0
    car_front_height: float = 0.0
    car_x_dir: str = "+X points rearward"
    bulk_behind_front: float = 700.0    # chassis front face this far behind the car front point
    off_x: float = 0.0
    off_y: float = 0.0
    off_z: float = 0.0
    import_units: str = "Auto"
    import_half: str = "Auto"


# ============================================================================ shape helpers
def rotate_outline(P, deg):
    """Turn an outline anticlockwise (front view: Y right, Z up) about the centre of its bounding box."""
    P = np.asarray(P, float)
    if not deg or abs(deg % 360.0) < 1e-12:
        return P
    a = np.radians(deg)
    c = 0.5 * (P.min(axis=0) + P.max(axis=0))
    ca, sa = np.cos(a), np.sin(a)
    if abs(deg % 90.0) < 1e-9:                  # keep right-angle turns exact
        ca, sa = round(ca), round(sa)
    R = np.array([[ca, -sa], [sa, ca]])
    return (P - c) @ R.T + c


def default_profile(width=320.0, height=280.0, n=160):
    """A generic single-seater chassis front: rounded top, flatter wider bottom."""
    t = np.linspace(0.0, 2 * np.pi, n, endpoint=False)
    s, c = np.sin(t), np.cos(t)
    up = c >= 0
    ex = np.where(up, 2.6, 4.0)               # top: rounded, bottom: squarer
    y = np.sign(s) * np.abs(s) ** (2.0 / ex) * width / 2
    z = np.sign(c) * np.abs(c) ** (2.0 / ex) * height / 2 + height / 2
    return np.column_stack([y, z])


def guide_value(shape, a, b, t):
    """Normalised guide g(t): g(0) = 0 at the tip, g(1) = 1 at the chassis."""
    t = np.clip(np.asarray(t, float), 0.0, 1.0)
    if shape.startswith("Straight"):
        return t.copy()
    if shape.startswith("Elliptical"):
        return np.sqrt(np.clip(1.0 - (1.0 - t) ** 2, 0.0, 1.0))
    if shape.startswith("Von"):
        th = np.arccos(np.clip(1.0 - 2.0 * t, -1.0, 1.0))
        return np.sqrt(np.clip((th - np.sin(2 * th) / 2) / np.pi, 0.0, 1.0))
    if shape.startswith("Power"):
        return t ** float(np.clip(a, 0.05, 2.0))
    # Smooth: g = (1 - (1 - t)^m)^(1/n) - n = 1 + a (tip roundness: 1 = pointed, 2 = round like an
    # ellipse), m = 1 + 2b (fullness: 1 = straight run-in, 3 = fills out quickly and meets the chassis
    # tangentially).  a = b = 0 is a cone, a = 1, b = 0.5 the ellipse.
    n = 1.0 + float(np.clip(a, 0.0, 1.0))
    m = 1.0 + 2.0 * float(np.clip(b, 0.0, 1.0))
    return np.clip(1.0 - (1.0 - t) ** m, 0.0, 1.0) ** (1.0 / n)


def _arclen(P, closed=True):
    Q = np.vstack([P, P[:1]]) if closed else P
    return np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(Q, axis=0), axis=1))]


def _interp_closed(P, s_all, s):
    """Points at arc-length positions s on the closed polyline P (s_all from _arclen)."""
    Q = np.vstack([P, P[:1]])
    L = s_all[-1]
    s = np.mod(s, L)
    return np.column_stack([np.interp(s, s_all, Q[:, 0]), np.interp(s, s_all, Q[:, 1])])


def quarter_loop(P, q):
    """Closed outline (y, z), centred laterally -> 4q points, clockwise (viewed with +y right, +z up),
    starting at the top key point; key points at 0 (top), q (right), 2q (bottom), 3q (left).
    Each quarter is sampled evenly by arc length; sharp corners are kept."""
    P = np.asarray(P, float)
    if len(P) > 1 and np.linalg.norm(P[0] - P[-1]) < 1e-9:
        P = P[:-1]
    area = 0.5 * float(np.dot(P[:, 0], np.roll(P[:, 1], -1)) - np.dot(P[:, 1], np.roll(P[:, 0], -1)))
    if area > 0:                               # make it clockwise
        P = P[::-1]
    n = len(P)
    s_all = _arclen(P)
    L = s_all[-1]
    # crossings of the centreline y = 0
    cross = []
    for i in range(n):
        a, b = P[i], P[(i + 1) % n]
        if a[0] == 0.0:
            cross.append((s_all[i], a[1]))
        elif a[0] * b[0] < 0:
            f = a[0] / (a[0] - b[0])
            cross.append((s_all[i] + f * (s_all[i + 1] - s_all[i]), a[1] + f * (b[1] - a[1])))
    if len(cross) < 2:
        raise ValueError("The chassis profile does not cross its own centreline - is it a closed outline?")
    s_top = max(cross, key=lambda c: c[1])[0]
    s_bot = min(cross, key=lambda c: c[1])[0]
    # walk clockwise from the top: the first half is the right (+y) side
    rel = lambda s: np.mod(s - s_top, L)      # noqa: E731
    sb = rel(s_bot)
    dense = np.linspace(0.0, L, max(800, 4 * n), endpoint=False)
    D = _interp_closed(P, s_all, s_top + dense)
    W = float(np.ptp(P[:, 0])) or 1.0

    def key(mask, sign):
        idx = np.where(mask)[0]
        if not len(idx):
            return None
        yy = sign * D[idx, 0]
        best = idx[yy >= yy.max() - 1e-3 * W]
        return 0.5 * (dense[best[0]] + dense[best[-1]])
    s_r = key(dense < sb, 1.0)
    s_l = key(dense > sb, -1.0)
    if s_r is None or s_l is None:
        raise ValueError("Could not find the sides of the chassis profile")
    keys = [0.0, s_r, sb, s_l, L]
    corners = []
    for i in range(n):                         # sharp corners (kept as sample points)
        a, b, c = P[i - 1], P[i], P[(i + 1) % n]
        v1, v2 = b - a, c - b
        l1, l2 = np.linalg.norm(v1), np.linalg.norm(v2)
        if l1 > 1e-9 and l2 > 1e-9 and np.dot(v1, v2) / (l1 * l2) < math.cos(math.radians(30)):
            corners.append(float(rel(s_all[i])))
    out = []
    for k in range(4):
        s0, s1 = keys[k], keys[k + 1]
        ss = np.linspace(s0, s1, q + 1)
        for cs in corners:
            if s0 + 1e-6 < cs < s1 - 1e-6:
                j = int(np.argmin(np.abs(ss - cs)))
                if 0 < j < q:
                    ss[j] = cs
        ss = np.maximum.accumulate(ss)
        out.append(_interp_closed(P, s_all, s_top + ss[:-1]))
    return np.vstack(out)


def superellipse_loop(nexp, q):
    """Unit superellipse |y|^n + |z|^n = 1 in the quarter structure of quarter_loop."""
    th = np.linspace(0.0, 2 * np.pi, 4000, endpoint=False)
    s, c = np.sin(th), np.cos(th)
    e = 2.0 / max(float(nexp), 1.05)
    P = np.column_stack([np.sign(s) * np.abs(s) ** e, np.sign(c) * np.abs(c) ** e])
    s_all = _arclen(P)
    idx = [0, 1000, 2000, 3000, 4000]
    out = []
    for k in range(4):
        ss = np.linspace(s_all[idx[k]], s_all[idx[k + 1]], q + 1)[:-1]
        out.append(_interp_closed(P, s_all, ss))
    return np.vstack(out)


def _normalise(S):
    S = np.asarray(S, float)
    hw = max(float(np.abs(S[:, 0]).max()), 1e-12)
    z0, z1 = float(S[:, 1].min()), float(S[:, 1].max())
    return np.column_stack([S[:, 0] / hw, 2.0 * (S[:, 1] - z0) / max(z1 - z0, 1e-12) - 1.0])


def ear_clip(P2):
    """Triangulate a simple polygon (N x 2). Returns a list of index triples (counter-clockwise)."""
    P = np.asarray(P2, float)
    n = len(P)
    idx = list(range(n))
    area = 0.5 * float(np.dot(P[:, 0], np.roll(P[:, 1], -1)) - np.dot(P[:, 1], np.roll(P[:, 0], -1)))
    if area < 0:
        idx.reverse()
    tris = []

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    guard = 0
    while len(idx) > 3 and guard < 20 * n * n:
        guard += 1
        m = len(idx)
        cut = False
        for k in range(m):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % m]
            a, b, c = P[i0], P[i1], P[i2]
            cr = cross(a, b, c)
            if cr <= 1e-14 * max(1.0, abs(area)):
                continue
            ok = True
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                p = P[j]
                if cross(a, b, p) >= -1e-12 and cross(b, c, p) >= -1e-12 and cross(c, a, p) >= -1e-12:
                    if not (np.allclose(p, a) or np.allclose(p, b) or np.allclose(p, c)):
                        ok = False
                        break
            if ok:
                tris.append((i0, i1, i2))
                idx.pop(k)
                cut = True
                break
        if not cut:                            # degenerate leftovers: drop a (near) collinear vertex
            k = min(range(m), key=lambda k: abs(cross(P[idx[k - 1]], P[idx[k]], P[idx[(k + 1) % m]])))
            if abs(cross(P[idx[k - 1]], P[idx[k]], P[idx[(k + 1) % m]])) > 1e-9 * max(1.0, abs(area)):
                tris.append((idx[k - 1], idx[k], idx[(k + 1) % m]))
            idx.pop(k)
    if len(idx) == 3:
        tris.append(tuple(idx))
    return tris


# ============================================================================ model
class NoseModel:
    def __init__(self):
        self.nose = NoseCone()
        self.settings = NoseSettings()
        self._cache = {}
        self.last_notes = []

    # ---------------- chassis profile ----------------
    def raw_profile(self):
        P = np.asarray(self.nose.profile, float) if len(self.nose.profile) >= 3 else default_profile()
        return rotate_outline(P, self.nose.profile_rotate)

    def rotate_profile(self, deg=None, add=None):
        """Set (deg) or add to (add) the profile rotation; checks the turned outline is still usable."""
        old = self.nose.profile_rotate
        new = float(deg) if deg is not None else old + float(add or 0.0)
        new = (new + 180.0) % 360.0 - 180.0
        if abs(abs(new) - 180.0) < 1e-9:
            new = 180.0
        self.nose.profile_rotate = round(new, 4)
        self._cache.clear()
        try:
            quarter_loop(self.bulk_outline(), 8)
        except Exception:
            self.nose.profile_rotate = old
            self._cache.clear()
            raise
        return self.nose.profile_rotate

    def bulk_outline(self):
        """Chassis front outline in nose coordinates (y centred, z above ground)."""
        P = self.raw_profile()
        yc = 0.5 * (P[:, 0].min() + P[:, 0].max())
        return np.column_stack([P[:, 0] - yc, P[:, 1] - P[:, 1].min() + self.nose.bulk_bottom_z])

    def bulk_dims(self):
        B = self.bulk_outline()
        return float(np.ptp(B[:, 0])), float(np.ptp(B[:, 1]))

    def set_profile(self, P, name="", rotate=None):
        P = np.asarray(P, float)
        if rotate is not None:
            self.nose.profile_rotate = float(rotate)
        self.nose.profile = [[round(float(y), 4), round(float(z), 4)] for y, z in P]
        self.nose.profile_name = name
        self._cache.clear()
        quarter_loop(self.bulk_outline(), 8)            # raises if the outline is unusable

    def _shapes(self):
        n = self.nose
        q = max(6, int(self.settings.n_quarter))
        key = (json.dumps(n.profile)[:4000], len(n.profile), round(n.profile_rotate, 4), round(n.tip_squareness, 4), q)
        if key not in self._cache:
            P = self.raw_profile()
            yc = 0.5 * (P[:, 0].min() + P[:, 0].max())
            C = np.column_stack([P[:, 0] - yc, P[:, 1]])
            B = quarter_loop(C, q)
            self._cache.clear()
            self._cache[key] = (_normalise(B), superellipse_loop(n.tip_squareness, q), q)
        return self._cache[key]

    # ---------------- guides / sections ----------------
    def x_tip(self):
        return -float(self.nose.length)

    def x_blend_end(self):
        return -float(min(max(self.nose.straight_len, 0.0), 0.8 * self.nose.length))

    def t_of_x(self, x):
        x0, x1 = self.x_tip(), self.x_blend_end()
        return np.clip((np.asarray(x, float) - x0) / max(x1 - x0, 1e-9), 0.0, 1.0)

    def x_of_t(self, t):
        x0, x1 = self.x_tip(), self.x_blend_end()
        return x0 + (x1 - x0) * np.asarray(t, float)

    def guides(self, t):
        """-> (z_top, z_bottom, half_width) arrays at blend parameter t (0 = tip, 1 = chassis)."""
        n = self.nose
        B = self.bulk_outline()
        zt_b, zb_b = float(B[:, 1].max()), float(B[:, 1].min())
        hw_b = 0.5 * float(np.ptp(B[:, 0]))
        t = np.asarray(t, float)
        zt = n.tip_z + (zt_b - n.tip_z) * guide_value(n.top_shape, n.top_a, n.top_b, t)
        zb = n.tip_z + (zb_b - n.tip_z) * guide_value(n.bot_shape, n.bot_a, n.bot_b, t)
        hw = hw_b * guide_value(n.plan_shape, n.plan_a, n.plan_b, t)
        return zt, zb, hw

    def section_yz(self, x):
        """Cross-section at station x -> 4q x 2 (y, z) in the quarter structure."""
        Bn, Tn, q = self._shapes()
        n = self.nose
        if x >= self.x_blend_end() - 1e-9:
            B = self.bulk_outline()
            zb, H = float(B[:, 1].min()), float(np.ptp(B[:, 1]))
            hw = 0.5 * float(np.ptp(B[:, 0]))
            return np.column_stack([Bn[:, 0] * hw, zb + (Bn[:, 1] + 1.0) * 0.5 * H])
        t = float(self.t_of_x(x))
        w = (1.0 - t) ** max(float(n.section_morph), 0.05)
        S = _normalise((1.0 - w) * Bn + w * Tn)
        zt, zb, hw = (float(v) for v in self.guides(t))
        return np.column_stack([hw * S[:, 0], zb + (zt - zb) * (S[:, 1] + 1.0) * 0.5])

    def section3d(self, x):
        S = self.section_yz(x)
        return np.column_stack([np.full(len(S), float(x)), S[:, 0], S[:, 1]])

    def quarter_count(self):
        return self._shapes()[2]

    def station_xs(self, n_blend=40, power=2.0, t_min=0.0, n_straight=3):
        """Stations from the tip to the chassis face (clustered towards the tip)."""
        k = np.linspace(0.0, 1.0, max(2, n_blend))
        t = t_min + (1.0 - t_min) * k ** power
        xs = list(self.x_of_t(t))
        xb = self.x_blend_end()
        if xb < -1e-6:
            xs += list(np.linspace(xb, 0.0, max(2, n_straight))[1:])
        return np.array(xs)

    def t_min_for_size(self, size=0.4):
        """Smallest t at which the section is about `size` mm across (for closing solids)."""
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            zt, zb, hw = self.guides(mid)
            if max(float(hw), 0.5 * float(zt - zb)) > size:
                hi = mid
            else:
                lo = mid
        return hi

    def validity(self):
        """Problems with the shape (empty list = fine)."""
        probs = []
        t = np.linspace(1e-4, 1.0, 400)
        zt, zb, hw = self.guides(t)
        if np.any(zt - zb <= 0):
            bad = float(self.x_of_t(t[np.argmax(zt - zb <= 0)]))
            probs.append(f"top and bottom lines cross near X = {bad:.0f} mm - make the bottom line less blunt "
                         f"or move the tip height between the chassis top and bottom")
        if np.any(hw <= 0):
            probs.append("half-width is zero or negative along the nose")
        if self.nose.length < 50:
            probs.append("nose length must be at least 50 mm")
        return probs

    def silhouettes(self, n=90):
        """Side / plan silhouettes along the nose -> x, z_max, z_min, y_max."""
        xs = self.station_xs(n_blend=n, power=2.0, t_min=0.0)
        zmax, zmin, ymax = [], [], []
        for x in xs:
            S = self.section_yz(x)
            zmax.append(S[:, 1].max())
            zmin.append(S[:, 1].min())
            ymax.append(np.abs(S[:, 0]).max())
        return xs, np.array(zmax), np.array(zmin), np.array(ymax)

    def key_lines(self, n=90):
        """Top / right / bottom / left key point lines from the tip to the chassis -> dict name: N x 3."""
        q = self.quarter_count()
        xs = self.station_xs(n_blend=n, power=2.0, t_min=0.0)
        out = {k: [] for k in ("top", "right", "bottom", "left")}
        for x in xs:
            P = self.section3d(x)
            for k, i in zip(("top", "right", "bottom", "left"), (0, q, 2 * q, 3 * q)):
                out[k].append(P[i])
        return {k: np.array(v) for k, v in out.items()}

    def grid(self, n_x=40, t_min=0.0):
        """Surface grid (n_x rows from tip to chassis) x (4q + 1 points, closed) x 3."""
        rows = []
        for x in self.station_xs(n_blend=n_x, power=2.0, t_min=t_min):
            P = self.section3d(x)
            rows.append(np.vstack([P, P[:1]]))
        return np.array(rows)

    # ---------------- report ----------------
    @staticmethod
    def loop_area(S):
        return 0.5 * abs(float(np.dot(S[:, 0], np.roll(S[:, 1], -1)) - np.dot(S[:, 1], np.roll(S[:, 0], -1))))

    def volume(self):
        xs = self.station_xs(n_blend=80, power=2.0)
        A = [self.loop_area(self.section_yz(x)) for x in xs]
        return float(np.trapezoid(A, xs)) if hasattr(np, "trapezoid") else float(np.trapz(A, xs))

    def report(self):
        n, s = self.nose, self.settings
        lines = []
        W, H = self.bulk_dims()
        B = self.bulk_outline()
        lines.append(f"Nose length {n.length:.1f} mm (tip -> chassis front)"
                     + (f", parallel run {n.straight_len:.0f} mm" if n.straight_len > 0 else ""))
        lines.append(f"Chassis front profile {W:.1f} wide x {H:.1f} tall"
                     + (f"  ({n.profile_name})" if n.profile_name else "  (default profile)"))
        lines.append(f"Chassis profile bottom Z = {B[:, 1].min():.1f}, top Z = {B[:, 1].max():.1f} mm")
        zc = 0.5 * (B[:, 1].min() + B[:, 1].max())
        lines.append(f"Tip height Z = {n.tip_z:.1f} mm ({n.tip_z - zc:+.1f} vs chassis profile centre)")
        probs = self.validity()
        if probs:
            for p in probs:
                lines.append("** " + p + " **")
            return lines
        xs, zmax, zmin, ymax = self.silhouettes(120)
        lo = float(zmin.min())
        mc = s.min_clearance
        lines.append(f"Lowest point Z = {lo:.1f} mm" + ("" if lo >= mc else f"   ** BELOW {mc:.0f} mm MIN CLEARANCE **"))
        lines.append(f"Highest point Z = {float(zmax.max()):.1f} mm, widest {2 * float(ymax.max()):.1f} mm")
        lines.append(f"Chassis profile area {self.loop_area(B) / 1e6:.4f} m2, nose volume {self.volume() / 1e6:.2f} L")
        if self.relative_to_front():
            tipX = self.to_car([[self.x_tip(), 0.0, 0.0]])[0][0]
            bulkX = self.to_car([[0.0, 0.0, 0.0]])[0][0]
            ahead = n.length - s.bulk_behind_front
            lines.append(f"Tip at car X = {tipX:.1f} ({'%.1f mm ahead of' % ahead if ahead > 0 else '%.1f mm behind' % -ahead if ahead < 0 else 'exactly on'} the car front point)")
            lines.append(f"Chassis front face at car X = {bulkX:.1f}")
        return lines

    # ---------------- placement ----------------
    def relative_to_front(self):
        return str(self.settings.place_mode).startswith("Relative")

    def car_dir(self):
        return 1.0 if str(self.settings.car_x_dir).startswith("+X points rear") else -1.0

    def to_car(self, P):
        P = np.atleast_2d(np.asarray(P, float))
        s = self.settings
        if self.relative_to_front():
            d = self.car_dir()
            X = s.car_front_x + d * (P[:, 0] + s.bulk_behind_front)
            Y = s.car_front_y + P[:, 1]
            Z = (s.car_front_z - s.car_front_height) + P[:, 2]
        else:
            X, Y, Z = P[:, 0] + s.off_x, P[:, 1] + s.off_y, P[:, 2] + s.off_z
        return np.column_stack([X, Y, Z])

    def from_car(self, C):
        C = np.atleast_2d(np.asarray(C, float))
        s = self.settings
        if self.relative_to_front():
            d = self.car_dir()
            x = (C[:, 0] - s.car_front_x) / d - s.bulk_behind_front
            y = C[:, 1] - s.car_front_y
            z = C[:, 2] - (s.car_front_z - s.car_front_height)
        else:
            x, y, z = C[:, 0] - s.off_x, C[:, 1] - s.off_y, C[:, 2] - s.off_z
        return np.column_stack([x, y, z])

    def placement_summary(self):
        G = self.grid(n_x=30)
        C = self.to_car(G.reshape(-1, 3))
        tip = self.to_car([[self.x_tip(), 0.0, self.nose.tip_z]])[0]
        face = self.to_car([[0.0, 0.0, 0.0]])[0]
        return {"lo": C.min(0), "hi": C.max(0), "tip_x": tip[0], "face_x": face[0], "ground_z": face[2],
                "centre_y": face[1]}

    def tip_on_front_point(self):
        """Length / tip height so the tip lands on the car front point (chassis face stays put)."""
        s = self.settings
        self.nose.length = max(50.0, float(s.bulk_behind_front))
        if s.car_front_height > 0:
            self.nose.tip_z = float(s.car_front_height)

    # ---------------- serialisation ----------------
    def to_dict(self):
        return {"app": "FrontWingDesigner", "part": "nose", "version": VERSION,
                "settings": asdict(self.settings), "nose": asdict(self.nose)}

    def from_dict(self, d):
        settings = _dc_from_dict(NoseSettings, d.get("settings"))
        nose = _dc_from_dict(NoseCone, d.get("nose"))
        for k in ("top_shape", "bot_shape", "plan_shape"):
            if getattr(nose, k) not in GUIDE_SHAPES:
                setattr(nose, k, GUIDE_SHAPES[0])
        if settings.place_mode not in NOSE_PLACE_MODES:
            settings.place_mode = NOSE_PLACE_MODES[1] if str(settings.place_mode).startswith("Relative") \
                else NOSE_PLACE_MODES[0]
        if settings.car_x_dir not in CAR_X_DIRS:
            settings.car_x_dir = CAR_X_DIRS[0]
        old = (self.nose, self.settings)
        self.nose, self.settings = nose, settings
        self._cache.clear()
        try:
            self._shapes()
        except Exception:
            self.nose, self.settings = old
            self._cache.clear()
            raise

    # ---------------- solids / meshes ----------------
    def solid_sections(self, n_x=48):
        """Closed body for STEP: sections from the (tiny) tip to the chassis face, each split into the
        four quarters -> list of [4 x (q+1) x 3] in nose coordinates."""
        q = self.quarter_count()
        t0 = self.t_min_for_size(0.4)
        secs = []
        for x in self.station_xs(n_blend=n_x, power=2.2, t_min=t0, n_straight=4):
            P = self.section3d(x)
            P = np.vstack([P, P[:1]])
            secs.append([P[k * q:(k + 1) * q + 1] for k in range(4)])
        return secs

    def triangles(self, n_x=60):
        """Watertight triangle mesh of the nose (nose coordinates) -> (V, F)."""
        q = self.quarter_count()
        m = 4 * q
        t0 = self.t_min_for_size(0.4)
        xs = self.station_xs(n_blend=n_x, power=2.2, t_min=t0, n_straight=4)
        V = np.vstack([self.section3d(x) for x in xs])
        F = []
        for k in range(len(xs) - 1):
            a, b = k * m, (k + 1) * m
            for i in range(m):
                j = (i + 1) % m
                F.append((a + i, b + i, b + j))
                F.append((a + i, b + j, a + j))
        for k, flip in ((0, False), (len(xs) - 1, True)):
            loop = V[k * m:(k + 1) * m]
            for tr in ear_clip(loop[:, 1:]):
                tri = tuple(k * m + i for i in tr)
                F.append(tri[::-1] if flip else tri)
        from cfd_openfoam import orient_consistent
        F = orient_consistent(F)
        # outward orientation check (signed volume)
        A, B_, C = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
        if np.einsum("ij,ij->i", A, np.cross(B_, C)).sum() < 0:
            F = F[:, ::-1]
        return V, F

    # ---------------- export ----------------
    def export(self, folder: str, opts: dict | None = None, project=None):
        import sw_macro
        o = {k: True for k in NOSE_EXPORT_OPTS}
        o.update(opts or {})
        probs = self.validity()
        if probs:
            raise ValueError("Fix the nose shape first:\n" + "\n".join(probs))
        s = self.settings
        scale = 0.001 if s.units == "m" else 1.0
        dec = int(s.decimals)
        delim = {"Tab": "\t", "Space": " ", "Comma": ","}.get(s.delimiter, "\t")
        root = os.path.join(folder, safe_name(s.nose_name))
        written = []
        all_dir = os.path.join(root, ALL_CURVES_DIR)
        if o["all_curves"] and os.path.isdir(all_dir):
            for fn in os.listdir(all_dir):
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
            C = self.to_car(pts3) * scale + 0.0
            text = "".join(f"{X:.{dec}f}{delim}{Y:.{dec}f}{delim}{Z:.{dec}f}\n" for X, Y, Z in C)
            with open(path, "w", encoding="utf-8", newline="\r\n") as f:
                f.write(text)
            written.append(path)
            if o["all_curves"]:
                os.makedirs(all_dir, exist_ok=True)
                cp = os.path.join(all_dir, short_curve_name(os.path.basename(rel)))
                with open(cp, "w", encoding="utf-8", newline="\r\n") as f:
                    f.write(text)
                written.append(cp)

        xs = self.export_station_xs()
        if o["profiles"]:
            for i, x in enumerate(xs):
                nm = "Chassis" if i == 0 else f"X{int(round(-x))}"
                write(os.path.join("profiles", f"P{i:02d}_{nm}_E1_Nose.txt"), self.section3d(x), close=True)
        if o["guides"]:
            for k, P in self.key_lines(80).items():
                write(os.path.join("guides", f"Nose_guide_{k}.txt"), P)
        if o["json"]:
            p = os.path.join(root, f"{safe_name(s.nose_name)}.fwd.json")
            os.makedirs(root, exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(project.to_dict() if project is not None else self.to_dict(), f, indent=2)
            written.append(p)
        if o["csv"]:
            p = os.path.join(root, "section_table.csv")
            os.makedirs(root, exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write("station,X_nose_mm,X_car_mm,z_top_mm,z_bottom_mm,width_mm,area_mm2\n")
                for i, x in enumerate(xs):
                    S = self.section_yz(x)
                    Xc = self.to_car([[x, 0.0, 0.0]])[0][0]
                    f.write(f"P{i:02d},{x:.2f},{Xc:.2f},{S[:, 1].max():.2f},{S[:, 1].min():.2f},"
                            f"{np.ptp(S[:, 0]):.2f},{self.loop_area(S):.1f}\n")
            written.append(p)
        if o["all_curves"] and o["macro"]:
            os.makedirs(all_dir, exist_ok=True)
            with open(os.path.join(all_dir, sw_macro.ALL_CURVES_INFO), "w", encoding="utf-8") as f:
                f.write(f"units={s.units}\nwing={s.nose_name}\n")
            abs_all = os.path.abspath(all_dir)
            for ext, bas in ((".swb", False), (".bas", True)):
                p = os.path.join(root, "Import_to_SolidWorks" + ext)
                with open(p, "w", encoding="utf-8", newline="") as f:
                    f.write(sw_macro.macro_text(abs_all, for_bas=bas))
                written.append(p)
            try:
                base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
                d = os.path.join(base, "FrontWingDesigner")
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "last_export.txt"), "w", encoding="utf-8") as f:
                    f.write(abs_all + "\n")
            except OSError:
                pass
        self.last_notes = []
        if o["step"]:
            import step_export
            p = os.path.join(root, f"{safe_name(s.nose_name)}.step")
            os.makedirs(root, exist_ok=True)
            try:
                secs = [[self.to_car(seg) for seg in sec] for sec in self.solid_sections()]
                step_export.write_step(p, s.nose_name, [("NoseCone", secs, None)],
                                       "Front Wing Designer nose cone solid")
                written.append(p)
                self.last_notes = ["STEP: 1 solid body (NoseCone)"]
            except Exception as ex:  # noqa - never lose the curve export because of the solid
                self.last_notes = [f"STEP export failed: {ex}"]
        if o["readme"]:
            p = os.path.join(root, "README_SolidWorks_import.txt")
            os.makedirs(root, exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(nose_guide(self))
            written.append(p)
        return root, written

    def export_station_xs(self):
        """P00 = chassis face, then towards the tip (the tip itself is a point, see the guides)."""
        nsec = max(2, int(self.settings.n_sections))
        t = (1.0 - np.arange(1, nsec + 1) / (nsec + 1)) ** 1.6       # 1 > t > 0, clustered at the tip
        xs = [0.0]
        xb = self.x_blend_end()
        if xb < -1.0:
            xs.append(xb)
        xs += [float(x) for x in self.x_of_t(t)]
        return xs


def nose_guide(model: NoseModel) -> str:
    s = model.settings
    tip = model.to_car([[model.x_tip(), 0.0, model.nose.tip_z]])[0]
    k = 0.001 if s.units == "m" else 1.0
    placement = ""
    if model.relative_to_front():
        placement = (f"Placed relative to the car front point ({s.car_front_x:g}, {s.car_front_y:g}, {s.car_front_z:g}) mm, "
                     f"{s.car_x_dir};\nthe chassis front face is {s.bulk_behind_front:g} mm behind that point.\n")
    return f"""FRONT WING DESIGNER - NOSE CONE - SOLIDWORKS IMPORT GUIDE
=======================================================

Exported units: {s.units}.  Coordinates are the car's CAD coordinates.
{placement}
FILES
  <name>.step   the finished nose cone as ONE SOLID body - File > Open in SolidWorks, or import
                it straight into Star-CCM+. This is the quickest route.
  profiles/     closed cross-sections: P00 = the chassis front profile, then P01, P02 ... towards
                the tip (all_curves names: Nose_P0, Nose_P1 ...)
  guides/       Nose_guide_top / bottom / left / right: lines through the section key points,
                from the tip to the chassis profile (loft guide curves)
  all_curves/   flat copy of every curve, for the import macro
  Import_to_SolidWorks.swb / .bas   macro: inserts the curves and makes a plane + sketch for
                every section (Tools > Macro > Run, file type *.swb)
  section_table.csv   station, heights, width and area of every section

LOFT IT YOURSELF (if you want an editable feature instead of the STEP body)
  1) Run the macro in a new part (MMGS).
  2) Insert > Boss/Base > Loft.
     Profiles: Nose_P0 (chassis), Nose_P1 ... in order towards the tip.
     End at the tip POINT: add a 3D-sketch point at the tip
        X = {tip[0] * k:.4f}  Y = {tip[1] * k:.4f}  Z = {tip[2] * k:.4f}  ({s.units})
     and pick it as the last profile.
     Guide curves: Nose_guide_top, Nose_guide_bottom, Nose_guide_left, Nose_guide_right
     (they pass exactly through the quarter points of every section and meet at the tip).
  3) Start/End constraints: none (or 'Normal to profile' at the chassis for a smooth join).
"""
