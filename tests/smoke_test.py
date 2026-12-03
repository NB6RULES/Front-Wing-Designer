"""Headless smoke test run by CI before building the EXE."""
import os
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import wing_core as w  # noqa: E402

m = w.WingModel()
for p in w.PRESETS:
    m.load_preset(p)
    assert len(m.report(m.mid())) > 0

params = {"NACA 4-digit": {"code": "6412"}, "NACA 5-digit": {"code": "23012"},
          "Joukowski": {"cm_thickness": 12, "cm_camber": 4},
          "Karman-Trefftz": {"cm_thickness": 11, "cm_camber": 5, "kt_te_angle": 12}}
for kind, kw in params.items():
    e = m.elements[0]
    e.kind = kind
    for k, v in kw.items():
        setattr(e, k, v)
    m._cache.clear()
    X, Z = m.section_loop(0, m.mid().sections[0])
    assert len(X) > 50, kind
    print(f"{kind:16s} -> {w.airfoil_label(e)}  ({len(X)} pts)")

m.add_station(300.0)
m.apply_planform(range(m.n_elem()), sweep=5, dihedral=-2, taper=0.9, twist=-2)
m.endplate.footplate = True
with tempfile.TemporaryDirectory() as d:
    root, files = m.export(d)
    print(len(files), "files exported OK (flat endplate)")
    assert any("Path_E1" in f for f in files)
    allc = [n for n in os.listdir(os.path.join(root, w.ALL_CURVES_DIR)) if n.endswith(".txt")]
    curves = [f for f in files if f.endswith(".txt") and "README" not in f and w.ALL_CURVES_DIR not in f]
    assert len(allc) == len(curves) and all(n.endswith(".txt") for n in allc), (len(allc), len(curves))
    print(len(allc), "curves in all_curves/")
    assert os.path.isfile(os.path.join(root, "Import_to_SolidWorks.swb"))
    mac = open(os.path.join(root, "Import_to_SolidWorks.bas"), encoding="utf-8").read()
    assert mac.startswith("Attribute VB_Name") and "InsertRefPlane(4, 0, 4, 0, 4, 0)" in mac
    lines = [ln.strip() for ln in mac.splitlines()]
    opens_s = sum(ln.startswith("Sub ") for ln in lines)
    opens_f = sum(ln.startswith("Function ") for ln in lines)
    assert opens_s == sum(ln == "End Sub" for ln in lines) and opens_s >= 3
    assert opens_f == sum(ln == "End Function" for ln in lines) and opens_f >= 8
    ifs = sum(ln.startswith("If ") and ln.endswith(" Then") for ln in lines)
    assert ifs == sum(ln == "End If" for ln in lines), "unbalanced If blocks"
    assert sum(ln.startswith("For ") for ln in lines) == sum(ln.startswith("Next") for ln in lines)
    assert sum(ln.startswith("Do ") for ln in lines) == sum(ln == "Loop" for ln in lines)
    print("SolidWorks macro written")

# curved / toed / canted endplate with aerofoil plan section
ep = m.endplate
ep.toe_angle, ep.rear_curve_offset, ep.rear_curve_start, ep.cant_angle = 3.0, 40.0, 40.0, 4.0
ep.section = "Aerofoil (rounded LE)"
assert m.tip_extension_y() is not None
with tempfile.TemporaryDirectory() as d:
    root, files = m.export(d)
    assert any("TipExtension" in f for f in files)
    assert any("EP_midsurface" in f for f in files) and any("EP_section" in f for f in files)
    print(len(files), "files exported OK (curved endplate)")

# ------------------------------------------------------------------ rear wing
r = w.WingModel.new_rear()
assert r.is_rear() and r.relative_to_rear() and r.presets() == w.REAR_PRESETS
for pname in w.REAR_PRESETS:
    r.load_preset(pname)
    rep = r.report(r.mid())
    assert any("Highest point" in ln for ln in rep) and any("Rear overhang" in ln for ln in rep), rep
r.settings.rear_axle_x, r.settings.wing_gap_rear = 1000.0, 600.0
pl = r.placement_summary()
assert abs(pl["rear_x"] - 1600.0) < 1e-6, pl["rear_x"]          # rear-most point 600 behind the axle
C = r.to_car([[10.0, 100.0, 700.0]])
assert np.allclose(r.from_car(C), [[10.0, r.side_sign() * 100.0, 700.0]])
with tempfile.TemporaryDirectory() as d:
    root, files = r.export(d)
    assert any(f.endswith(".step") for f in files)
    print(len(files), "files exported OK (rear wing)")

# ------------------------------------------------------------------ slot snapping
m = w.WingModel()
m.load_preset(w.PRESETS[2])
st = m.mid()
slots = m.measure_slots(st)
m.set_chord_angle(st.sections[0], st.sections[0].chord, st.sections[0].angle + 4.0, 0.0)
m.resnap(st, slots)
for ei, (g, o) in m.measure_slots(st).items():
    assert abs(g - slots[ei][0]) < 0.05 and abs(o - slots[ei][1]) < 0.05, (ei, g, o, slots[ei])
print("slot snapping OK")

# ------------------------------------------------------------------ wing tips trimmed into the endplate
m = w.WingModel()
m.load_preset(w.PRESETS[1])
m.endplate.rear_curve_offset, m.endplate.rear_curve_start = 35.0, 40.0
for ei in range(m.n_elem()):
    yc, P0, P1, planar = m.tip_trim(ei)
    yi, yo = m.endplate_faces_at(P1[:, 0], P1[:, 2])
    assert np.all(P1[:, 1] >= yi - 1e-6) and np.all(P1[:, 1] <= yo + 1e-6), "tip end must stay inside the endplate"
print("tip trim OK")

# ------------------------------------------------------------------ nose cone + chassis profile import
import nose_core as nc
import profile_import as pi
nm = nc.NoseModel()
assert not nm.validity(), nm.validity()
assert len(nm.report()) > 5
with tempfile.TemporaryDirectory() as d:
    dxf = os.path.join(d, "chassis.dxf")
    W2, H2, R2 = 160.0, 280.0, 40.0                                 # half profile + centreline, LINE/ARC
    ents = [("LINE", (0, 0, W2 - R2, 0)), ("ARC", (W2 - R2, R2, R2, 270, 360)), ("LINE", (W2, R2, W2, H2 - R2)),
            ("ARC", (W2 - R2, H2 - R2, R2, 0, 90)), ("LINE", (W2 - R2, H2, 0, H2))]
    txt = "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n"
    for kind, v in ents:
        if kind == "LINE":
            txt += f"0\nLINE\n8\n0\n10\n{v[0]}\n20\n{v[1]}\n30\n0\n11\n{v[2]}\n21\n{v[3]}\n31\n0\n"
        else:
            txt += f"0\nARC\n8\n0\n10\n{v[0]}\n20\n{v[1]}\n30\n0\n40\n{v[2]}\n50\n{v[3]}\n51\n{v[4]}\n"
    txt += "0\nENDSEC\n0\nEOF\n"
    open(dxf, "w").write(txt)
    P, info = pi.import_profile(dxf)
    assert abs(np.ptp(P[:, 0]) - 320) < 0.5 and abs(np.ptp(P[:, 1]) - 280) < 0.5, info
    svg = os.path.join(d, "chassis.svg")
    open(svg, "w").write('<svg xmlns="http://www.w3.org/2000/svg" width="300mm" height="300mm" viewBox="0 0 300 300">'
                         '<path d="M 10 290 L 310 290 L 310 120 C 310 40 250 10 160 10 C 70 10 10 40 10 120 Z"/></svg>')
    P2, info2 = pi.import_profile(svg)
    assert abs(np.ptp(P2[:, 0]) - 300) < 0.5, info2
    # a drawing made sideways (320 wide x 280 tall chassis drawn as 280 x 320): turn it upright
    side = os.path.join(d, "sideways.dxf")
    open(side, "w").write(txt.replace("chassis", "sideways"))
    Ps, _ = pi.import_profile(side)
    Pt = np.column_stack([-Ps[:, 1], Ps[:, 0]])          # simulate a file drawn turned 90 deg
    sv = os.path.join(d, "turned.svg")
    open(sv, "w").write('<svg xmlns="http://www.w3.org/2000/svg" width="400mm" height="400mm" viewBox="-200 -200 400 400">'
                        '<path d="M ' + " L ".join(f"{x:.3f} {-y:.3f}" for x, y in Pt) + ' Z"/></svg>')
    Pr, infor = pi.import_profile(sv, "mm", "No (file has the full profile)", rotate=-90)
    import nose_core as nc
    U = nc.rotate_outline(Pr, -90)
    assert abs(np.ptp(U[:, 0]) - 320) < 1 and abs(np.ptp(U[:, 1]) - 280) < 1, (np.ptp(U, axis=0), infor)
    nm.set_profile(Pr, "turned.svg", rotate=-90)
    W, H = nm.bulk_dims()
    assert abs(W - 320) < 1 and abs(H - 280) < 1, (W, H)
    nm.rotate_profile(add=90)
    W, H = nm.bulk_dims()
    assert abs(W - 280) < 1 and abs(H - 320) < 1 and nm.nose.profile_rotate == 0, (W, H)
    nm.rotate_profile(deg=-90)
    v1 = nm.volume()
    nm.rotate_profile(add=360)
    assert nm.nose.profile_rotate == -90 and abs(nm.volume() - v1) < 1e-6
    nm.rotate_profile(deg=30)                               # any angle works
    nm.rotate_profile(deg=0)
    print("profile rotation OK")

    nm.set_profile(P, "chassis.dxf", rotate=0)
    nm.nose.length, nm.nose.straight_len = 650.0, 40.0
    root, files = nm.export(d)
    assert any(f.endswith(".step") for f in files) and any("Nose_P0" in f for f in files), files
    print(len(files), "files exported OK (nose cone)", nm.last_notes)

# ------------------------------------------------------------------ one project file for all parts
import project as pj
proj = pj.AeroProject()
proj.nose.set_profile(P, "chassis.dxf", rotate=180)
proj.rear.settings.wing_gap_rear = 555.0
with tempfile.TemporaryDirectory() as d:
    p = os.path.join(d, "pkg.fwd.json")
    proj.save(p)
    q = pj.AeroProject()
    q.load(p)
    assert q.rear.settings.wing_gap_rear == 555.0 and q.nose.nose.profile_name == "chassis.dxf"
    assert q.nose.nose.profile_rotate == 180
    legacy = w.WingModel().to_dict()                                 # an old single-wing project file
    q2 = pj.AeroProject()
    q2.from_dict(legacy)
    assert q2.rear.is_rear() and q2.front.settings.part == "front"
print("project file OK")
