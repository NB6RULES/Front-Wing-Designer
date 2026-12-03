"""Validate STEP output with OpenCascade (skipped if OCP is not installed)."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
try:
    from OCP.STEPControl import STEPControl_Reader
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopAbs import TopAbs_SOLID, TopAbs_FACE
    from OCP.GProp import GProp_GProps
    from OCP.BRepGProp import BRepGProp
    from OCP.TopoDS import TopoDS
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
except ImportError:
    print("OCP not installed - STEP validation skipped")
    sys.exit(0)
import wing_core as w
import step_export


def check(path, expect, expected_vols=None, names=None):
    """expected_vols: list (by solid order) or dict {body name: volume} (needs names)."""
    if isinstance(expected_vols, dict):
        expected_vols = [expected_vols.get(nm) for nm in names]
    r = STEPControl_Reader()
    assert r.ReadFile(path) == IFSelect_RetDone, "STEP read failed"
    r.TransferRoots()
    shape = r.OneShape()
    ex = TopExp_Explorer(shape, TopAbs_SOLID)
    n = 0
    while ex.More():
        sol = TopoDS.Solid(ex.Current()) if hasattr(TopoDS, "Solid") else TopoDS.Solid_s(ex.Current())
        ok = BRepCheck_Analyzer(sol).IsValid()
        g = GProp_GProps(); BRepGProp.VolumeProperties_s(sol, g, 1e-6)
        nf = 0; fe = TopExp_Explorer(sol, TopAbs_FACE)
        while fe.More(): nf += 1; fe.Next()
        clean = BRepAlgoAPI_Check(sol, True, True).IsValid()
        print(f"   solid {n}: valid={ok} self-intersection-free={clean} faces={nf} volume={g.Mass()/1000:.1f} cm3")
        assert ok, "invalid solid"
        assert clean, "solid folds through itself"
        assert g.Mass() > 0, "negative / zero volume (inside-out)"
        if expected_vols and n < len(expected_vols) and expected_vols[n]:
            err = abs(g.Mass() - expected_vols[n]) / expected_vols[n]
            print(f"      expected {expected_vols[n]/1000:.1f} cm3 -> error {100*err:.3f} %")
            assert err < 0.005, "volume does not match the designed sections"
        n += 1
        ex.Next()
    assert n == expect, (n, expect)


cases = []
m = w.WingModel(); m.load_preset(w.PRESETS[2]); m.add_station(300)
cases.append(("3-element, flat endplate", m, False))
m2 = w.WingModel(); m2.load_preset(w.PRESETS[1]); m2.add_station(250)
m2.apply_planform(range(2), sweep=6, dihedral=-2, taper=0.9, twist=-2)
ep = m2.endplate; ep.rear_curve_offset, ep.rear_curve_start, ep.toe_angle, ep.cant_angle = 35, 40, 2, 3
ep.section = "Aerofoil (rounded LE)"; ep.footplate = True
cases.append(("2-element, swept, curved endplate + footplate", m2, False))
m3 = w.WingModel(); m3.load_preset(w.PRESETS[2]); m3.endplate.footplate = True
m3.settings.place_mode = w.PLACE_MODES[1]; m3.settings.car_front_x = 3601.46; m3.settings.car_front_y = 497.31
m3.settings.car_x_dir = w.CAR_X_DIRS[1]
cases.append(("full wing both sides, car placement", m3, True))
m4 = w.WingModel(); m4.load_preset(w.PRESETS[2])       # hill-climb style: growing flaps + tip curl
for st in m4.stations:
    pass
m4.add_station(150); m4.add_station(400)
for st in m4.stations_sorted():
    f = st.y / m4.end().y
    st.sections[1].chord, st.sections[2].chord = 40 + 120 * f, 30 + 90 * f
    st.sections[1].angle, st.sections[2].angle = 6 + 26 * f, 10 + 45 * f
    m4.place_element(1, st, 11, 20); m4.place_element(2, st, 10, 16)
m4.apply_tip_curl([1, 2], 520, 60, 4); m4.apply_tip_curl([0], 590, -25, 3)
m4.endplate.rear_curve_offset = 30; m4.endplate.footplate = True; m4.autofit_endplate()
cases.append(("hill-climb: growing flaps, tip curl up/down, both sides", m4, True))
m5 = w.WingModel(); m5.load_preset(w.PRESETS[2]); m5.apply_tip_curl([1, 2], 520, 40, 3)
m5.endplate.thickness = 4.0; m5.endplate.rear_curve_offset = 70; m5.endplate.rear_curve_start = 30
m5.endplate.cant_angle = 4; m5.autofit_endplate()
cases.append(("thin curved endplate: tips end on its curved mid-surface", m5, True))
m6 = w.WingModel(); m6.load_preset(w.PRESETS[1])
(m6.endplate.toe_angle, m6.endplate.toe_pivot_pct, m6.endplate.rear_curve_offset, m6.endplate.rear_curve_start,
 m6.endplate.front_curve_offset, m6.endplate.front_curve_end, m6.endplate.cant_angle) = w.EP_PLAN_PRESETS["S-curve (in at LE, out at TE)"]
cases.append(("S-curve endplate (curves inboard of the tip)", m6, False))
m7 = w.WingModel.new_rear(); m7.endplate.toe_angle = 3.0; m7.settings.rear_axle_x = 1200.0
cases.append(("rear wing, toed endplates, both sides", m7, True))
with tempfile.TemporaryDirectory() as d:
    for i, (label, mod, both) in enumerate(cases):
        p = os.path.join(d, f"t{i}.step")
        names, notes = step_export.export_step(mod, p, both_sides=both)
        print(f"{label}: {names}  ({os.path.getsize(p)//1024} kB)")
        exp = None
        if i == 0:   # straight wing: volume = section area x span, endplate = outline area x thickness,
            import numpy as np   # tip piece = end profile area x (distance to the endplate mid-plane)
            def area(X, Z): return 0.5 * abs(np.dot(X, np.roll(Z, -1)) - np.dot(Z, np.roll(X, -1)))
            exp = {}
            for ei, e in enumerate(mod.elements):
                A = [area(*mod.section_loop(ei, st.sections[ei])) for st in mod.stations_sorted()]
                exp[e.name] = np.trapezoid(A, [st.y for st in mod.stations_sorted()])
                yc, P0, P1, planar = mod.tip_trim(ei)
                exp[e.name + "_tip"] = A[-1] * float(np.mean(P1[:, 1] - P0[:, 1]))
            ol = mod.endplate_outline()
            exp["Endplate"] = area(ol[:, 0], ol[:, 1]) * mod.endplate.thickness
        check(p, len(names), exp, names)
# endplate / footplate shapes: a fixed random sweep (sharp corners, aerofoil noses, kinks, toe, cant)
import random
rnd = random.Random(7)
fixed = [dict(shape="Raked", front_rake=22.0, rear_rake=-8.0, corner_r=25.0, thickness=10.0, toe_angle=2.0,
              cant_angle=0.0, rear_curve_offset=30.0, rear_curve_start=45.0, front_curve_offset=0.0,
              section="Constant thickness", footplate=True),
         dict(shape="Rectangle", corner_r=0.0, thickness=14.0, section="Aerofoil (rounded LE)", toe_angle=0.9,
              cant_angle=0.0, rear_curve_offset=0.0, front_curve_offset=0.0, footplate=True)]
with tempfile.TemporaryDirectory() as d:
    for i in range(10):
        mod = w.WingModel(); mod.load_preset(w.PRESETS[rnd.choice([1, 2])]); ep = mod.endplate
        ep.shape = rnd.choice(["Rectangle", "Raked"])
        ep.front_rake, ep.rear_rake = rnd.uniform(-10, 30), rnd.uniform(-15, 15)
        ep.corner_r = rnd.choice([0, 8, 25, 40]); ep.thickness = rnd.choice([4, 6, 10, 14])
        ep.rear_curve_offset = rnd.choice([0, 15, 30, 50]); ep.rear_curve_start = rnd.uniform(10, 80)
        ep.front_curve_offset = rnd.choice([0, 0, 10, 25]); ep.front_curve_end = rnd.uniform(10, 60)
        ep.toe_angle = rnd.uniform(-4, 4); ep.cant_angle = rnd.choice([0, 0, -5, 4])
        ep.section = rnd.choice(["Constant thickness", "Aerofoil (rounded LE)"])
        ep.footplate = rnd.random() < 0.6
        ep.fp_inboard, ep.fp_outboard = rnd.uniform(0, 50), rnd.uniform(0, 40)
        if i < len(fixed):                       # shapes that once failed
            for k, val in fixed[i].items():
                setattr(ep, k, val)
        mod.autofit_endplate()
        bodies, _ = step_export.wing_bodies(mod, False)
        keep = [b for b in bodies if b[0] in ("Endplate", "Footplate")]
        orig = step_export.wing_bodies
        step_export.wing_bodies = lambda model, both, _k=keep: (_k, [])
        p = os.path.join(d, f"ep{i}.step")
        step_export.export_step(mod, p, False)
        step_export.wing_bodies = orig
        print(f"endplate sweep {i}: {ep.shape}, {ep.section}, r={ep.corner_r}, t={ep.thickness}, "
              f"curves {ep.rear_curve_offset}/{ep.front_curve_offset}, footplate={ep.footplate}")
        check(p, len(keep))
# nose cones (one solid each): volume must match the designed sections
import nose_core as nc
noses = []
n1 = nc.NoseModel(); noses.append(("nose: default", n1))
n2 = nc.NoseModel(); n2.nose.straight_len = 60; n2.nose.top_shape = "Von Karman (Haack)"
n2.nose.plan_shape = "Elliptical"; n2.nose.bot_shape = "Straight (conical)"; noses.append(("nose: Haack/elliptic/straight + run", n2))
n3 = nc.NoseModel(); n3.nose.top_shape = n3.nose.plan_shape = "Power series"; n3.nose.top_a = 0.5; n3.nose.plan_a = 0.4
n3.nose.tip_squareness = 4.0; n3.settings.car_x_dir = w.CAR_X_DIRS[1]; noses.append(("nose: power series, +X forward", n3))
with tempfile.TemporaryDirectory() as d:
    for label, nm in noses:
        root, files = nm.export(d, {k: k == "step" for k in nc.NOSE_EXPORT_OPTS})
        p = [f for f in files if f.endswith(".step")][0]
        print(f"{label}: {nm.last_notes}")
        check(p, 1, [nm.volume()])
print("STEP validation OK")
