"""
aero2d.py - 2-D aerofoil CFD for Front Wing Designer ("Aerofoil CFD" view).

Hess-Smith panel method (constant-strength source panels + one vortex strength per element, Kutta
condition at every trailing edge), ported from NB6RULES/airfoil-cfd-studio and extended to:
  - several elements at once (a whole multi-element plane: main + flaps with their real slots),
  - the moving ground, modelled exactly (for inviscid flow) by mirror images about Z = 0,
  - the designer's real geometry: X rearward, Z up from the ground, every length in mm.

On top of the inviscid solution it gives quick viscous estimates (turbulent skin friction, form factor,
lift-dependent profile drag and, for a single element, the studio's sigmoid stall model). It is a fast
comparison tool for aerofoil choices, angles and slots - not a replacement for RANS CFD.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from matplotlib.path import Path as MplPath

RHO = 1.225          # kg/m3, sea-level air
NU = 1.5e-5          # m2/s
TWO_PI = 2.0 * math.pi


# =============================================================================  geometry
def _signed_area(P):
    x, z = P[:, 0], P[:, 1]
    return 0.5 * float(np.dot(x, np.roll(z, -1)) - np.dot(z, np.roll(x, -1)))


def _resample(P, n):
    """Resample a TE -> LE -> TE loop to n panels, cosine-clustered at the LE and both TEs."""
    d = np.hypot(*np.diff(P, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(d)])
    te = 0.5 * (P[0] + P[-1])
    ile = int(np.argmax(np.hypot(P[:, 0] - te[0], P[:, 1] - te[1])))
    s_le = s[ile]
    half = max(4, n // 2)
    b = np.linspace(0.0, math.pi, half + 1)
    up = s_le * 0.5 * (1.0 - np.cos(b))
    lo = s_le + (s[-1] - s_le) * 0.5 * (1.0 - np.cos(b))
    sq = np.concatenate([up, lo[1:]])
    return np.column_stack([np.interp(sq, s, P[:, 0]), np.interp(sq, s, P[:, 1])])


def shape_stats(P):
    """(t/c, max camber/c, chord) of a TE -> LE -> TE loop in any orientation."""
    te = 0.5 * (P[0] + P[-1])
    ile = int(np.argmax(np.hypot(P[:, 0] - te[0], P[:, 1] - te[1])))
    le = P[ile]
    c = float(np.hypot(*(te - le)))
    if c < 1e-9:
        return 0.12, 0.0, 1.0
    ex = (te - le) / c
    ez = np.array([-ex[1], ex[0]])
    loc = np.column_stack([(P - le) @ ex, (P - le) @ ez]) / c
    a, b = loc[:ile + 1][::-1], loc[ile:]
    xs = np.linspace(0.0, 1.0, 101)

    def surf(L):
        o = np.argsort(L[:, 0])
        return np.interp(xs, L[o, 0], L[o, 1])
    za, zb = surf(a), surf(b)
    t = float(np.max(np.abs(za - zb)))
    cam = float(np.max(np.abs(0.5 * (za + zb))))
    return t, cam, c


@dataclass
class Element2D:
    name: str
    loop: np.ndarray            # (n+1, 2) in metres: TE -> LE -> TE, counter-clockwise
    chord: float                # m
    inverted: bool
    thickness: float            # t/c
    camber: float               # max camber / c
    angle: float = 0.0          # designer angle (deg, + = TE up)


def make_element(name, X_mm, Z_mm, inverted, angle=0.0, n_panels=120):
    P = np.column_stack([np.asarray(X_mm, float), np.asarray(Z_mm, float)]) / 1000.0
    t, cam, c = shape_stats(P)
    P = _resample(P, n_panels)
    if _signed_area(P) < 0:              # counter-clockwise (the outward normals below rely on it)
        P = P[::-1].copy()
    return Element2D(name, P, c, bool(inverted), t, cam, float(angle))


def rotate(elements, deg, pivot):
    """Copy of the elements pitched by deg (+ = trailing edges up, the designer's angle sign) about pivot (m)."""
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)
    out = []
    for e in elements:
        d = e.loop - pivot
        P = np.column_stack([pivot[0] + d[:, 0] * ca - d[:, 1] * sa, pivot[1] + d[:, 0] * sa + d[:, 1] * ca])
        out.append(Element2D(e.name, P, e.chord, e.inverted, e.thickness, e.camber, e.angle + deg))
    return out


# =============================================================================  panel influence
def _panel_vel(px, pz, x0, z0, L, cp, sp, self_mask=None):
    """Velocity induced at points (px, pz) [M] by unit-strength source and vortex panels [N] -> four (M, N)
    arrays: source u, source w, vortex u, vortex w (global frame). Formulas as in airfoil-cfd-studio."""
    dx = px[:, None] - x0[None, :]
    dz = pz[:, None] - z0[None, :]
    xi = dx * cp + dz * sp
    eta = -dx * sp + dz * cp
    r1 = np.maximum(xi * xi + eta * eta, 1e-14)
    r2 = np.maximum((xi - L) ** 2 + eta * eta, 1e-14)
    dth = np.arctan2(eta, xi - L) - np.arctan2(eta, xi)
    dth = (dth + math.pi) % TWO_PI - math.pi
    lg = 0.25 * np.log(r1 / r2) / math.pi            # 0.5 ln(r1/r2) / 2pi
    th = dth / TWO_PI
    us, ws = lg * cp - th * sp, lg * sp + th * cp      # source: local (lg, th)
    uv, wv = th * cp + lg * sp, th * sp - lg * cp      # vortex: local (th, -lg)
    if self_mask is not None:
        for a in (us, ws, uv, wv):
            a[self_mask] = 0.0
    return us, ws, uv, wv


@dataclass
class Solution:
    elements: list
    U: float
    ground: bool
    x0: np.ndarray = field(repr=False, default=None)
    z0: np.ndarray = field(repr=False, default=None)
    L: np.ndarray = field(repr=False, default=None)
    cp_: np.ndarray = field(repr=False, default=None)
    sp_: np.ndarray = field(repr=False, default=None)
    xc: np.ndarray = field(repr=False, default=None)
    zc: np.ndarray = field(repr=False, default=None)
    body: np.ndarray = field(repr=False, default=None)
    q: np.ndarray = field(repr=False, default=None)
    gam: np.ndarray = field(repr=False, default=None)
    Vt: np.ndarray = field(repr=False, default=None)
    Cp: np.ndarray = field(repr=False, default=None)
    c_ref: float = 1.0
    Cx: float = 0.0
    Cz: float = 0.0
    Cm: float = 0.0
    Cz_el: list = field(default_factory=list)
    x_ref: float = 0.0
    z_ref: float = 0.0

    @property
    def downforce_coeff(self):
        return -self.Cz


def solve(elements, U=50.0, ground=True):
    """Solve the panel method for these elements (metres) at speed U (m/s) flowing in +X.
    ground=True puts a moving ground at Z = 0 (mirror images)."""
    if not elements:
        raise ValueError("Nothing to analyse")
    if ground and min(float(e.loop[:, 1].min()) for e in elements) <= 1e-4:
        raise ValueError("Part of the section touches or goes below the ground (Z <= 0) - raise it or switch "
                         "the ground off")
    x0 = np.concatenate([e.loop[:-1, 0] for e in elements])
    z0 = np.concatenate([e.loop[:-1, 1] for e in elements])
    x1 = np.concatenate([e.loop[1:, 0] for e in elements])
    z1 = np.concatenate([e.loop[1:, 1] for e in elements])
    body = np.concatenate([np.full(len(e.loop) - 1, k) for k, e in enumerate(elements)])
    N, K = len(x0), len(elements)
    L = np.hypot(x1 - x0, z1 - z0)
    phi = np.arctan2(z1 - z0, x1 - x0)
    cp, sp = np.cos(phi), np.sin(phi)
    nx, nz = sp, -cp                      # outward normal of a counter-clockwise loop
    tx, tz = cp, sp
    xc, zc = 0.5 * (x0 + x1), 0.5 * (z0 + z1)

    eye = np.eye(N, dtype=bool)
    us, ws, uv, wv = _panel_vel(xc, zc, x0, z0, L, cp, sp, self_mask=eye)
    if ground:                            # image system = mirror of the real one: V(x, z) += R V(x, -z)
        us2, ws2, uv2, wv2 = _panel_vel(xc, -zc, x0, z0, L, cp, sp)
        us, ws, uv, wv = us + us2, ws - ws2, uv + uv2, wv - wv2
    A = us * nx[:, None] + ws * nz[:, None]
    Ct = us * tx[:, None] + ws * tz[:, None]
    Bn = uv * nx[:, None] + wv * nz[:, None]
    Dt = uv * tx[:, None] + wv * tz[:, None]
    # a panel's own singularities, seen from OUTSIDE (the right-hand side of a counter-clockwise loop):
    # its source gives +1/2 along the normal, its vortex sheet -1/2 along the panel. (airfoil-cfd-studio
    # used +1/2 here, i.e. the inside value: its Cp did not integrate to its lift.)
    A[eye] += 0.5
    Dt[eye] -= 0.5
    onehot = (body[None, :] == np.arange(K)[:, None]).astype(float)   # (K, N)
    Bk = Bn @ onehot.T                    # (N, K) normal velocity per unit vortex strength of each element
    Dk = Dt @ onehot.T

    M = np.zeros((N + K, N + K))
    rhs = np.zeros(N + K)
    M[:N, :N] = A
    M[:N, N:] = Bk
    rhs[:N] = -U * nx
    first = np.array([np.flatnonzero(body == k)[0] for k in range(K)])
    last = np.array([np.flatnonzero(body == k)[-1] for k in range(K)])
    M[N:, :N] = Ct[first] + Ct[last]
    M[N:, N:] = Dk[first] + Dk[last]
    rhs[N:] = -U * (tx[first] + tx[last])
    sol = np.linalg.solve(M, rhs)
    q, gam = sol[:N], sol[N:]
    Vt = U * tx + Ct @ q + Dk @ gam
    Cpv = 1.0 - (Vt / U) ** 2

    xs = np.concatenate([e.loop[:, 0] for e in elements])
    c_ref = float(xs.max() - xs.min())
    fx, fz = -Cpv * nx * L, -Cpv * nz * L
    Cx, Cz = float(fx.sum() / c_ref), float(fz.sum() / c_ref)
    x_ref = float(xs.min() + 0.25 * c_ref)
    z_ref = float(np.mean(np.concatenate([e.loop[:, 1] for e in elements])))
    # pitching moment about the quarter chord, + = nose up (leading edge up)
    Cm = float(np.sum((zc - z_ref) * fx - (xc - x_ref) * fz) / c_ref ** 2)
    Cz_el = [float(fz[body == k].sum() / c_ref) for k in range(K)]
    return Solution(elements, float(U), bool(ground), x0, z0, L, cp, sp, xc, zc, body, q, gam, Vt, Cpv,
                    c_ref, Cx, Cz, Cm, Cz_el, x_ref, z_ref)


def field_velocity(sol: Solution, X, Z, chunk=60):
    """Velocity (u, w) at points X, Z (m) for a solved case, with the ground images; NaN inside bodies / ground."""
    px, pz = np.ravel(X).astype(float), np.ravel(Z).astype(float)
    u = np.full(px.shape, sol.U)
    w = np.zeros(px.shape)
    g = sol.gam[sol.body]
    for a in range(0, len(sol.x0), chunk):
        sl = slice(a, a + chunk)
        args = (sol.x0[sl], sol.z0[sl], sol.L[sl], sol.cp_[sl], sol.sp_[sl])
        us, ws, uv, wv = _panel_vel(px, pz, *args)
        u += us @ sol.q[sl] + uv @ g[sl]
        w += ws @ sol.q[sl] + wv @ g[sl]
        if sol.ground:
            us, ws, uv, wv = _panel_vel(px, -pz, *args)
            u += us @ sol.q[sl] + uv @ g[sl]
            w -= ws @ sol.q[sl] + wv @ g[sl]
    inside = np.zeros(px.shape, bool)
    pts = np.column_stack([px, pz])
    for e in sol.elements:
        inside |= MplPath(e.loop).contains_points(pts)
    if sol.ground:
        inside |= pz <= 0.0
    u[inside] = np.nan
    w[inside] = np.nan
    return u.reshape(np.shape(X)), w.reshape(np.shape(X))


def flow_field(sol: Solution, nx=90, nz=60, margin=(0.45, 0.75, 0.6)):
    """Flow on a regular grid around the section: X, Z (m), u, w (m/s), speed ratio V/U, Cp.
    Inside the elements (and below the road) u, w are NaN; the speed ratio and Cp there are carried over from
    the nearest surface panel, so colour plots run cleanly up to the outlines."""
    xs = np.concatenate([e.loop[:, 0] for e in sol.elements])
    zs = np.concatenate([e.loop[:, 1] for e in sol.elements])
    c = sol.c_ref
    xa, xb = xs.min() - margin[0] * c, xs.max() + margin[1] * c
    zm = 0.5 * (zs.min() + zs.max())
    half = max(margin[2] * c, 0.5 * (zs.max() - zs.min()) + 0.25 * c)
    za, zb = zm - half, zm + half
    if sol.ground:
        za = max(za, -0.03 * c)
    X, Z = np.meshgrid(np.linspace(xa, xb, nx), np.linspace(za, zb, nz))
    u, w = field_velocity(sol, X, Z)
    spd = np.hypot(u, w) / sol.U
    bad = ~np.isfinite(spd)
    if bad.any():                           # carry the nearest surface speed inside the bodies / below the road
        px, pz = X[bad], Z[bad]
        d2 = (px[:, None] - sol.xc[None, :]) ** 2 + (pz[:, None] - sol.zc[None, :]) ** 2
        spd[bad] = np.abs(sol.Vt[np.argmin(d2, axis=1)]) / sol.U
    return X, Z, u, w, spd, 1.0 - spd ** 2


# =============================================================================  viscous estimates
def skin_friction(U, chord):
    Re = max(U * chord / NU, 1e4)
    return Re, 0.455 / (math.log10(Re) ** 2.58)


def element_alpha(e: Element2D):
    """Angle of attack in the element's own lifting sense (deg): for an inverted (downforce) element the
    designer's + angle (TE up) adds load, for a normal element it removes it."""
    return e.angle if e.inverted else -e.angle


def studio_model(alpha, t, m, Cl_attached, U, chord):
    """airfoil-cfd-studio's viscous model on top of an attached-flow Cl (in the element's lifting sense):
    sigmoid stall blend + skin friction / form factor / lift-dependent drag. alpha in deg (array ok)."""
    alpha = np.asarray(alpha, float)
    Re, Cf = skin_friction(U, chord)
    kf = 1.0 + 2.0 * t + 60.0 * t ** 4
    Cd0 = 2.0 * Cf * kf
    a_stall = 12.5 + 25.0 * t + 10.0 * m
    a_stall_neg = -(12.5 + 25.0 * t - 10.0 * m)
    sig = np.maximum(1.0 / (1.0 + np.exp(-np.clip((alpha - a_stall) / 1.8, -25, 25))),
                     1.0 / (1.0 + np.exp(-np.clip(-(alpha - a_stall_neg) / 1.8, -25, 25))))
    ar = np.radians(alpha)
    Cl = (1.0 - sig) * Cl_attached + sig * 1.8 * np.sin(ar) * np.cos(ar)
    alpha0 = -1.15 * m * 180.0 / math.pi
    cla = 2.0 * math.pi * (1.0 + 0.77 * t) * 0.95 * math.pi / 180.0
    Cl_ideal = cla * (-alpha0)
    kp = 0.006 + 0.012 * t
    Cd = np.maximum(Cd0 + kp * (Cl - Cl_ideal) ** 2 + sig * (1.8 * np.sin(ar) ** 2 + 0.035), 0.0035)
    return {"Cl": Cl, "Cd": Cd, "sigma": sig, "alpha_stall": a_stall, "Cd0": Cd0, "Re": Re}


@dataclass
class Result:
    sol: Solution
    U: float
    single: bool
    Cl: float                    # + = up (lift), in c_ref
    Cd: float                    # estimate, in c_ref
    Re: float
    alpha: float | None = None   # single element: its angle of attack in its lifting sense
    alpha_stall: float | None = None
    stall_margin: float | None = None
    peak: list = field(default_factory=list)     # (element name, min Cp, x/c of it, TE Cp)
    notes: list = field(default_factory=list)

    @property
    def downforce_coeff(self):
        return -self.Cl

    def per_metre(self):
        qd = 0.5 * RHO * self.U ** 2
        return qd * self.sol.c_ref * self.Cl, qd * self.sol.c_ref * self.Cd   # N/m (lift +up), N/m drag


def analyse(elements, U=50.0, ground=True):
    """Solve + viscous estimates. One element: airfoil-cfd-studio's stall model on the panel-method lift.
    Several: inviscid lift per element plus per-element drag estimates (no stall model)."""
    sol = solve(elements, U, ground)
    notes = []
    peak = []
    for k, e in enumerate(elements):
        sel = sol.body == k
        cpk, xk = sol.Cp[sel], sol.xc[sel]
        i = int(np.argmin(cpk))
        x_le = float(e.loop[:, 0].min())
        peak.append((e.name, float(cpk[i]), (float(xk[i]) - x_le) / max(e.chord, 1e-9),
                     float(0.5 * (cpk[0] + cpk[-1]))))
    if len(elements) == 1:
        e = elements[0]
        sgn = 1.0 if not e.inverted else -1.0             # element's lifting sense -> up (+) / down (-)
        Cl_own = sgn * sol.Cz                              # attached lift in its own sense, c_ref = its chord
        a = element_alpha(e)
        mdl = studio_model(a, e.thickness, e.camber, Cl_own, U, e.chord)
        Cl = sgn * float(mdl["Cl"])
        Cd = float(mdl["Cd"])
        margin = float(mdl["alpha_stall"] - a)
        res = Result(sol, U, True, Cl, Cd, mdl["Re"], a, float(mdl["alpha_stall"]), margin, peak, notes)
    else:
        Cd = 0.0
        Re_main = None
        for k, e in enumerate(elements):
            Re, Cf = skin_friction(U, e.chord)
            Re_main = Re if Re_main is None else Re_main
            kf = 1.0 + 2.0 * e.thickness + 60.0 * e.thickness ** 4
            cl_k = sol.Cz_el[k] * sol.c_ref / e.chord * (1.0 if not e.inverted else -1.0)
            kp = 0.006 + 0.012 * e.thickness
            alpha0 = -1.15 * e.camber * 180.0 / math.pi
            cla = 2.0 * math.pi * (1.0 + 0.77 * e.thickness) * 0.95 * math.pi / 180.0
            Cd_k = 2.0 * Cf * kf + kp * (cl_k - cla * (-alpha0)) ** 2
            Cd += Cd_k * e.chord / sol.c_ref
        res = Result(sol, U, False, sol.Cz, Cd, Re_main, peak=peak, notes=notes)
        worst = min(peak, key=lambda p: p[1])
        if worst[3] - worst[1] > 10.0:
            notes.append(f"{worst[0]}: very strong pressure recovery (peak Cp {worst[1]:.1f}) - real flow is likely "
                         "to separate there")
        elif worst[3] - worst[1] > 7.0:
            notes.append(f"{worst[0]}: strong pressure recovery (peak Cp {worst[1]:.1f}) - watch for separation")
    if ground:
        zmin = min(float(e.loop[:, 1].min()) for e in elements)
        hc = zmin / sol.c_ref
        if hc < 0.12:
            notes.append(f"Very close to the ground (h/c = {hc:.2f}): real wings lose downforce here as the boundary "
                         "layers choke the gap - this inviscid model does not show that")
    return res


def polar(elements, U=50.0, ground=True, angles=None, pivot=None):
    """Sweep a pitch change (deg, + = trailing edges up) of the whole set about pivot.
    -> dict with 'delta', 'Cl' (+ up), 'Cd', 'ok' (False where it touched the ground)."""
    if angles is None:
        angles = np.linspace(-10.0, 20.0, 21) if len(elements) == 1 else np.linspace(-8.0, 12.0, 17)
    if pivot is None:
        e0 = elements[0]
        te = 0.5 * (e0.loop[0] + e0.loop[-1])
        ile = int(np.argmax(np.hypot(*(e0.loop - te).T)))
        pivot = e0.loop[ile] + 0.25 * (te - e0.loop[ile])
    Cl, Cd, ok = [], [], []
    for d in angles:
        try:
            r = analyse(rotate(elements, float(d), pivot), U, ground)
            Cl.append(r.Cl)
            Cd.append(r.Cd)
            ok.append(True)
        except (ValueError, np.linalg.LinAlgError):
            Cl.append(np.nan)
            Cd.append(np.nan)
            ok.append(False)
    return {"delta": np.asarray(angles, float), "Cl": np.asarray(Cl), "Cd": np.asarray(Cd), "ok": np.asarray(ok)}


# =============================================================================  exports
def dxf_r12(loops_mm, layers=None) -> str:
    """Closed 2-D polylines (mm) as an AutoCAD R12 ASCII DXF, one layer per loop (as in airfoil-cfd-studio)."""
    out = ["0", "SECTION", "2", "ENTITIES"]
    for k, P in enumerate(loops_mm):
        lay = (layers[k] if layers else f"AIRFOIL_{k + 1}").replace(" ", "_")
        out += ["0", "POLYLINE", "8", lay, "66", "1", "70", "1"]
        for x, y in P:
            out += ["0", "VERTEX", "8", lay, "10", f"{x:.6f}", "20", f"{y:.6f}", "30", "0.0"]
        out += ["0", "SEQEND", "8", lay]
    out += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(out) + "\n"


def xyz_csv(loops_mm, y_mm=0.0) -> str:
    """X, Y, Z curve points (mm) for SolidWorks 'Curve Through XYZ Points' - each loop closed, blank line between."""
    rows = []
    for P in loops_mm:
        Q = np.vstack([P, P[:1]])
        rows += [f"{x:.6f},{y_mm:.6f},{z:.6f}" for x, z in Q]
        rows.append("")
    return "\n".join(rows)
