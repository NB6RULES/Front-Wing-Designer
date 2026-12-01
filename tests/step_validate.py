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


def check(path, expect, expected_vols=None):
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
with tempfile.TemporaryDirectory() as d:
    for i, (label, mod, both) in enumerate(cases):
        p = os.path.join(d, f"t{i}.step")
        names, notes = step_export.export_step(mod, p, both_sides=both)
        print(f"{label}: {names}  ({os.path.getsize(p)//1024} kB)")
        exp = None
        if i == 0:   # straight wing: volume = section area x span, endplate = outline area x thickness
            import numpy as np
            def area(X, Z): return 0.5 * abs(np.dot(X, np.roll(Z, -1)) - np.dot(Z, np.roll(X, -1)))
            exp = []
            for ei in range(mod.n_elem()):
                A = [area(*mod.section_loop(ei, st.sections[ei])) for st in mod.stations_sorted()]
                exp.append(np.trapezoid(A, [st.y for st in mod.stations_sorted()]))
            ol = mod.endplate_outline()
            exp.append(area(ol[:, 0], ol[:, 1]) * mod.endplate.thickness)
        check(p, len(names), exp)
print("STEP validation OK")
