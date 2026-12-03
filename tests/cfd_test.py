"""CFD (OpenFOAM) case writer + log parser tests - no OpenFOAM needed (CI runs on Windows)."""
import os
import sys
import tempfile
from collections import Counter

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import project as pj                     # noqa: E402
import wing_core as w                    # noqa: E402
import cfd_openfoam as cf                # noqa: E402

# ------------------------------------------------------------------ log parser, both OpenFOAM formats
V1912 = """Time = 1

smoothSolver:  Solving for Ux, Initial residual = 0.5, Final residual = 0.01, No Iterations 3
GAMG:  Solving for p, Initial residual = 1, Final residual = 0.05, No Iterations 4
forces forces_total write:
    sum of forces:
        pressure : (100 0 -1000)
        viscous  : (10 0 -5)
        porous   : (0 0 0)
    sum of moments:
        pressure : (0 2000 0)
        viscous  : (0 50 0)
        porous   : (0 0 0)

ExecutionTime = 1 s  ClockTime = 1 s
"""
V2412 = """Time = 2

smoothSolver:  Solving for Ux, Initial residual = 0.4, Final residual = 0.01, No Iterations 3
forces forces_total write:
    Sum of forces
        Total    : (110 0 -1005)
        Pressure : (100 0 -1000)
        Viscous  : (10 0 -5)

    Sum of moments
        Total    : (0 2050 0)
        Pressure : (0 2000 0)
        Viscous  : (0 50 0)

forces forces_frontWing write:
    Sum of forces
        Total    : (55 0 -502.5)
        Pressure : (50 0 -500)
        Viscous  : (5 0 -2.5)

    Sum of moments
        Total    : (0 1025 0)
        Pressure : (0 1000 0)
        Viscous  : (0 25 0)

ExecutionTime = 2 s  ClockTime = 2 s
FWD_DONE
"""
p = cf.LogParser()
for ln in (V1912 + V2412).splitlines():
    p.feed(ln)
p._flush_fo()
assert p.done and p.iter == 2, (p.done, p.iter)
assert p.res["Ux"] == [(1, 0.5), (2, 0.4)] and p.res["p"] == [(1, 1.0)], p.res
F1, M1 = p.forces["total"][1]
F2, M2 = p.forces["total"][2]
assert np.allclose(F1, [110, 0, -1005]) and np.allclose(M1, [0, 2050, 0]), (F1, M1)
assert np.allclose(F2, [110, 0, -1005]) and np.allclose(M2, [0, 2050, 0]), (F2, M2)
assert np.allclose(p.forces["frontWing"][2][0], [55, 0, -502.5])
spec = {"half": True, "q": 0.5 * 1.205 * 50 ** 2, "axles": {"rear_x": 3.0, "front_x": 0.32, "wheelbase": 2.68}}
rows = {r["name"]: r for r in cf.summarize(p, spec)}
t = rows["total"]
assert abs(t["downforce_N"] - 2010) < 1e-9 and abs(t["drag_N"] - 220) < 1e-9, t
assert abs(t["SCz_m2"] - 2010 / spec["q"]) < 1e-12
# moment about the rear axle (ground) My = +4100 N m (full car) -> front axle load = -My / wheelbase
assert abs(t["front_pct"] - 100 * (-4100 / 2.68) / 2010) < 1e-9, t["front_pct"]
print("log parser + summary OK:", {k: round(v, 3) if isinstance(v, float) else v for k, v in t.items()})

# ------------------------------------------------------------------ case writing
P = pj.AeroProject()
s = P.front.settings
s.place_mode = w.PLACE_MODES[1]
s.car_front_x, s.car_front_y, s.car_front_z, s.car_front_height = 3601.46, 497.31, 321.04, 275.44
s.car_x_dir = w.CAR_X_DIRS[1]
P.sync_car_reference(P.front)
P.rear.settings.rear_axle_x = s.car_front_x - 3300
P.rear.settings.rear_axle_y = s.car_front_y
P.rear.settings.rear_axle_z = s.car_front_z - s.car_front_height + 285
P.rear.settings.wing_gap_rear = 600
P.front.endplate.rear_curve_offset = 30                       # curved endplate -> curved tip caps
P.nose.settings.bulk_behind_front = 700
with tempfile.TemporaryDirectory() as d:
    # a tiny car body STL (box) in car CAD mm
    box = cf.TriMesh()
    lo, hi = np.array([s.car_front_x - 3600, s.car_front_y - 300, 60.0]), np.array([s.car_front_x - 700, s.car_front_y + 300, 700.0])
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4),
             (1, 5, 7), (1, 7, 3)]
    box.add(corners, faces)
    V, F = box.arrays()
    car = os.path.join(d, "car.stl")
    cf.write_stl_binary(car, V, F)
    cfg = cf.CfdSettings(use_front=True, use_rear=True, use_nose=True, car_file=car, mesh="Coarse", iterations=50,
                         case_name="ci case")
    case, spec, notes = cf.write_case(P, cfg, base_dir=d, log=lambda *a: None)
    assert not notes, notes
    names = sorted(x["name"] for x in spec["surfaces"])
    assert names == ["car", "frontWing_Endplate", "frontWing_Flap1", "frontWing_Main", "nose_Nose",
                     "rearWing_Endplate", "rearWing_Flap1", "rearWing_Main"], names
    for f in ("Allrun.fwd", "fwd_prepare.py", "system/blockMeshDict", "system/snappyHexMeshDict",
              "system/controlDict", "system/controlDict.noFunctions", "system/fvSchemes", "system/fvSolution",
              "system/surfaceFeatureExtractDict", "system/decomposeParDict", "0.orig/U", "0.orig/p", "0.orig/k",
              "0.orig/omega", "0.orig/nut", "constant/transportProperties", "constant/turbulenceProperties"):
        assert os.path.isfile(os.path.join(case, f)), f
    with open(os.path.join(case, "Allrun.fwd"), "rb") as fh:
        assert b"\r\n" not in fh.read(), "Allrun.fwd must have LF line endings"
    cd = open(os.path.join(case, "system", "controlDict")).read()
    for g in ("forces_total", "forces_frontWing", "forces_rearWing", "forces_nose", "forces_car",
              "forces_frontWing_Main", "forces_rearWing_Flap1"):
        assert g in cd, g
    mi = spec["mesh_info"]
    assert mi["domain"][0][1] == 0.0, "half model starts at the symmetry plane"
    # every part STL closed and outward (positive volume)
    for srf in spec["surfaces"]:
        V, F = cf.read_stl(os.path.join(case, "constant", "triSurface", srf["file"]))
        key, inv = np.unique(np.round(V, 9), axis=0, return_inverse=True)
        F2 = inv.reshape(-1)[F]
        E = Counter()
        for a, b, c in F2:
            for e in ((a, b), (b, c), (c, a)):
                E[e] += 1
        bad = sum(1 for (a, b), k in E.items() if E.get((b, a), 0) != k)
        vol = np.einsum("ij,ij->i", key[F2[:, 0]], np.cross(key[F2[:, 1]], key[F2[:, 2]])).sum() / 6
        assert bad == 0, (srf["file"], bad)
        assert vol > 0, (srf["file"], vol)
    # the parts sit in the CFD frame: ground at z = 0, flow along +x
    lo_, hi_ = mi["bbox"]
    assert 0.0 < lo_[2] < 0.05 and -0.01 < lo_[0] < 0.01, (lo_, hi_)   # car box 14.4 mm up, nose tip at x = 0
    print(f"case OK: {len(spec['surfaces'])} surfaces, domain {mi['cells']} x {mi['h0']} m, levels {mi['levels']}")
    # OBJ / PLY readers
    objp = os.path.join(d, "t.obj")
    with open(objp, "w") as fh:
        fh.write("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n")
    Vo, Fo = cf.read_obj(objp)
    assert len(Fo) == 2
    plyp = os.path.join(d, "t.ply")
    with open(plyp, "w") as fh:
        fh.write("ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\n"
                 "element face 1\nproperty list uchar int vertex_indices\nend_header\n0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n")
    Vp, Fp = cf.read_ply(plyp)
    assert len(Fp) == 1 and len(Vp) == 3
print("CFD tests OK")
