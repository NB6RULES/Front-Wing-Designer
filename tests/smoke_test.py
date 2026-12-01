"""Headless smoke test run by CI before building the EXE."""
import os
import sys
import tempfile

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
