"""Aerofoil CFD (panel method) against theory + the slot snapping solver."""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np            # noqa: E402
import aero2d as a2           # noqa: E402
import wing_core as w         # noqa: E402


def el(code, angle, inverted, z=0.0, n=140):
    m = w.WingModel()
    e = m.elements[0]
    e.kind, e.code, e.inverted, e.te_thickness = "NACA 4-digit", code, inverted, 0.0
    X, Z = m.section_loop(0, w.Section(chord=1000.0, angle=angle, x_le=0.0, z_le=z))
    return a2.make_element(code, X, Z, inverted, angle, n)


# cylinder: exact surface speed 2U|sin|
th = np.linspace(0, 2 * math.pi, 121)
s = a2.solve([a2.Element2D("c", np.column_stack([np.cos(th), np.sin(th)]), 2.0, False, 1.0, 0.0)], 1.0, False)
assert np.abs(np.abs(s.Vt) - 2 * np.abs(np.sin(np.arctan2(s.zc, s.xc)))).max() < 1e-9
# NACA 0012 at 5 deg: inviscid Cl 0.607 (XFOIL), no pressure drag, Cm(c/4) ~ 0
s = a2.solve([el("0012", -5.0, False)], 50.0, False)
assert abs(s.Cz - 0.607) < 0.01 and abs(s.Cx) < 2e-3 and abs(s.Cm) < 0.015, (s.Cz, s.Cx, s.Cm)
# pressure lift = Kutta-Joukowski lift
assert abs(s.Cz - 2 * s.gam[0] * s.L.sum() / 50.0) < 0.01
# NACA 4412 at 0 deg: Cl ~0.51, Cm ~ -0.10
s = a2.solve([el("4412", 0.0, False)], 50.0, False)
assert 0.48 < s.Cz < 0.54 and -0.12 < s.Cm < -0.09, (s.Cz, s.Cm)
# ground effect: symmetric section sucked down, inverted section gains downforce as it gets lower
prev = 0.0
for h in (1.0, 0.5, 0.3, 0.2):
    d = a2.solve([el("4412", 3.0, True, z=h * 1000 + 60)], 50.0, True).downforce_coeff
    assert d > prev, (h, d)
    prev = d
assert a2.solve([el("0012", 0.0, False, z=300.0)], 50.0, True).Cz < -0.01
# multi-element plane converges with the panel count
m = w.WingModel()
m.load_preset(w.PRESETS[2])
st = m.mid()
tot = []
for n in (80, 160):
    els = [a2.make_element(e.name, *m.section_loop(i, st.sections[i]), e.inverted, st.sections[i].angle, n)
           for i, e in enumerate(m.elements)]
    tot.append(-a2.solve(els, 50.0, False).Cz)
assert abs(tot[0] - tot[1]) < 0.02 * tot[1], tot
r = a2.analyse(els[:1], 50.0, True)
assert r.single and r.Cd > 0 and r.stall_margin > 0
ff = a2.flow_field(r.sol, 40, 30)
assert np.isfinite(ff[4]).all()
assert "POLYLINE" in a2.dxf_r12([e.loop * 1000 for e in els])
print(f"panel method OK (NACA0012 Cl {a2.solve([el('0012', -5.0, False)], 50.0, False).Cz:.4f}, 3-element {tot[1]:.3f})")

# ---- slot snapping: exact gaps, every flap, impossible overlaps handled
for preset in (w.PRESETS[1], w.PRESETS[2], w.REAR_PRESETS[2]):
    m = w.WingModel.new_rear() if preset in w.REAR_PRESETS else w.WingModel()
    m.load_preset(preset)
    worst = m.set_all_slots(gap=9.0, overlap=14.0)
    assert worst < 1e-3
    for s_ in m.stations:
        for ei in range(1, m.n_elem()):
            g, o = m.measure_slot(s_, ei)
            assert abs(g - 9.0) < 1e-3 and abs(o - 14.0) < 1e-9, (preset, g, o)
    assert m.uniform_slot() == (9.0, 14.0)
    m.set_all_slots(gap=6.0, elements=[1])
    assert m.uniform_slot()[0] is None or m.n_elem() == 2
m = w.WingModel()
m.load_preset(w.PRESETS[1])
got = m._place_after(1, m.mid(), 5.0, -30.0)          # LE 30 mm behind the TE: a 5 mm gap is impossible
assert got > 5.0 and abs(m.measure_slot(m.mid(), 1)[0] - got) < 1e-3
print("slot snapping OK")
print("aero2d tests OK")
