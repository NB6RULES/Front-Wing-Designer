"""
ui_nose.py - the Nose cone workspace of the app (left panel, drawing in the shared views, mouse editing).
Mixed into the App class in wing_designer.py.
"""

from __future__ import annotations

import os
import traceback

import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from nose_core import GUIDE_SHAPES, GUIDE_PARAMS, NOSE_PLACE_MODES, NOSE_EXPORT_OPTS, nose_guide
from profile_import import UNIT_CHOICES, HALF_CHOICES, import_profile
from wing_core import CAR_X_DIRS
from ui_widgets import Collapsible, tip

NOSE_COLOR = "#5b6abf"


def _f(var, what):
    try:
        return float(str(var.get()).strip())
    except ValueError:
        raise ValueError(f"'{what}' must be a number (got '{var.get()}')")


class NoseUI:
    # =================================================================== panel
    def _build_nose_panel(self, parent, ScrollFrame):
        nb = ttk.Notebook(parent)
        self.nb_nose = nb
        self._nose_after = None
        self._nose_tab_main(nb, ScrollFrame)
        self._nose_tab_export(nb, ScrollFrame)
        return nb

    def _nose_tab_main(self, nb, ScrollFrame):
        sf = ScrollFrame(nb)
        nb.add(sf, text="Nose cone")
        p = sf.inner
        p.columnconfigure(0, weight=1)
        r = 0

        def sec(title, open_=True):
            nonlocal r
            c = Collapsible(p, title, open=open_)
            c.grid(row=r, column=0, sticky="we", padx=4, pady=2)
            r += 1
            return c.body

        b = sec("Chassis front profile (front view)")
        bt = ttk.Button(b, text="Import DXF / SVG...", style="Accent.TButton", command=self.nose_import)
        bt.grid(row=0, column=0, columnspan=2, sticky="we", padx=4, pady=3)
        tip(bt, "A FRONT view of the chassis where the nose cone fits: car Y across, Z up. Lines, arcs, "
                "splines and polylines are joined into one outline. A half profile is mirrored.")
        ttk.Button(b, text="Default", command=self.nose_default_profile).grid(row=0, column=2, sticky="we", padx=4)
        self.v_n_prof = tk.StringVar()
        ttk.Label(b, textvariable=self.v_n_prof, style="Hint.TLabel", wraplength=360, justify="left").grid(
            row=1, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 3))
        self.v_n_units = tk.StringVar(value="Auto")
        self.v_n_half = tk.StringVar(value="Auto")
        self._row(b, 2, "File units", self.v_n_units, 14, "combo", UNIT_CHOICES)
        self._row(b, 3, "Half profile", self.v_n_half, 30, "combo", HALF_CHOICES)
        self.v_n_rot = tk.StringVar(value="0")
        er = self._row(b, 4, "Rotate drawing", self.v_n_rot, 8, "ecombo", ["0", "90", "180", "-90"],
                       cmd=self.nose_rotate_apply, tip="deg (anticlockwise)")
        tip(er, "Turns the imported drawing in the front view, for files drawn sideways or upside down. "
                "Pick 0 / 90 / 180 / -90 or type any angle and press Enter. Kept with the project and "
                "used again when you re-import.")
        fr = ttk.Frame(b)
        fr.grid(row=5, column=0, columnspan=3, sticky="we", padx=4, pady=(0, 3))
        for i, (txt, d, t) in enumerate((("\u27f2 Turn 90\u00b0 left", 90, "Turn the profile 90 deg anticlockwise"),
                                         ("\u27f3 Turn 90\u00b0 right", -90, "Turn the profile 90 deg clockwise"),
                                         ("\u21c5 Upside down", 180, "Turn the profile 180 deg"))):
            w = ttk.Button(fr, text=txt, command=lambda d=d: self.nose_rotate_step(d))
            w.grid(row=0, column=i, sticky="we", padx=2)
            fr.columnconfigure(i, weight=1)
            tip(w, t)

        b = sec("Size and position")
        self.n_vars = {}

        def nv(key, label, unit, row, parent=b):
            v = tk.StringVar()
            self.n_vars[key] = v
            self._row(parent, row, label, v, 9, cmd=self.nose_apply, tip=unit)
            return v
        nv("length", "Overall length", "mm (tip -> chassis)", 0)
        nv("straight_len", "Parallel run at the chassis", "mm", 1)
        nv("bulk_bottom_z", "Chassis profile bottom", "mm above ground", 2)
        nv("tip_z", "Tip height", "mm above ground", 3)
        bf = ttk.Frame(b)
        bf.grid(row=4, column=0, columnspan=3, sticky="we", padx=4, pady=3)
        ttk.Button(bf, text="Apply", style="Accent.TButton", command=self.nose_apply).pack(side="left", fill="x", expand=True)
        bt = ttk.Button(bf, text="Tip onto the car front point", command=self.nose_tip_to_front)
        bt.pack(side="left", fill="x", expand=True, padx=(4, 0))
        tip(bt, "Sets the length (chassis face stays where it is) and the tip height so the tip lands on the "
                "car front point from the Export tab.")
        ttk.Label(b, text="Tip: drag the tip (circle) or the chassis bottom (square) in the Side view.",
                  style="Hint.TLabel").grid(row=5, column=0, columnspan=3, sticky="w", padx=6)

        b = sec("Shape - side and plan view")
        self.n_shape = {}
        row = 0
        for key, label in (("top", "Top line (side)"), ("bot", "Bottom line (side)"), ("plan", "Width (plan)")):
            vs = tk.StringVar()
            va = tk.DoubleVar()
            vb = tk.DoubleVar()
            ttk.Label(b, text=label, style="Head.TLabel").grid(row=row, column=0, sticky="w", padx=(6, 4), pady=(4, 0))
            cb = ttk.Combobox(b, textvariable=vs, values=GUIDE_SHAPES, width=20, state="readonly")
            cb.grid(row=row, column=1, columnspan=2, sticky="we", padx=(0, 6), pady=(4, 0))
            cb.bind("<<ComboboxSelected>>", lambda e, k=key: self._nose_shape_changed(k))
            la = ttk.Label(b, text="", style="Small.TLabel")
            la.grid(row=row + 1, column=0, sticky="w", padx=(18, 4))
            sa = ttk.Scale(b, from_=0.0, to=1.0, variable=va, command=lambda _v: self._nose_live())
            sa.grid(row=row + 1, column=1, sticky="we", padx=(0, 4))
            ta = ttk.Label(b, text="", width=5, style="Small.TLabel")
            ta.grid(row=row + 1, column=2, sticky="w")
            lb = ttk.Label(b, text="", style="Small.TLabel")
            lb.grid(row=row + 2, column=0, sticky="w", padx=(18, 4))
            sb = ttk.Scale(b, from_=0.0, to=1.0, variable=vb, command=lambda _v: self._nose_live())
            sb.grid(row=row + 2, column=1, sticky="we", padx=(0, 4))
            tb = ttk.Label(b, text="", width=5, style="Small.TLabel")
            tb.grid(row=row + 2, column=2, sticky="w")
            self.n_shape[key] = dict(shape=vs, a=va, b=vb, la=la, sa=sa, ta=ta, lb=lb, sb=sb, tb=tb)
            row += 3
        ttk.Label(b, text="Smooth: roundness 0 = pointed tip, 1 = round; fullness 0 = straight run-in, "
                          "1 = fills out quickly and meets the chassis tangentially.",
                  style="Hint.TLabel", wraplength=360).grid(row=row, column=0, columnspan=3, sticky="w", padx=6, pady=3)

        b = sec("Cross-section", open_=False)
        self.v_n_square = tk.DoubleVar()
        self.v_n_morph = tk.DoubleVar()
        for i, (lab, var, lo, hi, hint) in enumerate((
                ("Tip section squareness", self.v_n_square, 2.0, 6.0, "2 = ellipse, 6 = almost a rectangle"),
                ("Keep chassis shape", self.v_n_morph, 0.3, 4.0, "how far forward the chassis section shape reaches"))):
            ttk.Label(b, text=lab).grid(row=2 * i, column=0, sticky="w", padx=(6, 4))
            sc = ttk.Scale(b, from_=lo, to=hi, variable=var, command=lambda _v: self._nose_live())
            sc.grid(row=2 * i, column=1, sticky="we", padx=(0, 4))
            lv = ttk.Label(b, text="", width=5, style="Small.TLabel")
            lv.grid(row=2 * i, column=2, sticky="w")
            setattr(self, f"_n_sec_lbl{i}", lv)
            ttk.Label(b, text=hint, style="Hint.TLabel").grid(row=2 * i + 1, column=0, columnspan=3, sticky="w", padx=18)

        b = sec("Checks")
        self.txt_nose = tk.Text(b, height=11, width=52, font=("Consolas", 8), wrap="none")
        self.txt_nose.grid(row=0, column=0, columnspan=3, sticky="we", padx=4, pady=3)

    def _nose_tab_export(self, nb, ScrollFrame):
        sf = ScrollFrame(nb)
        nb.add(sf, text="Export")
        p = sf.inner
        p.columnconfigure(0, weight=1)
        top = ttk.Frame(p)
        top.grid(row=0, column=0, sticky="we", padx=6, pady=(6, 2))
        top.columnconfigure(0, weight=1)
        self.v_n_dir = tk.StringVar()
        ttk.Label(top, text="Export folder").grid(row=0, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.v_n_dir).grid(row=1, column=0, sticky="we")
        ttk.Button(top, text="Browse...", command=lambda: self._browse_into(self.v_n_dir)).grid(row=1, column=1, padx=(4, 0))
        ttk.Button(p, text="EXPORT NOSE CONE", style="Big.TButton", command=self.do_export).grid(
            row=1, column=0, sticky="we", padx=8, pady=6)

        c = Collapsible(p, "Place in car coordinates", open=True)
        c.grid(row=2, column=0, sticky="we", padx=4, pady=2)
        b = c.body
        self.v_n_place = tk.StringVar()
        self._row(b, 0, "Placement", self.v_n_place, 30, "combo", NOSE_PLACE_MODES, cmd=self._nose_place_mode)
        self.fr_n_car = ttk.Frame(b)
        self.fr_n_car.grid(row=1, column=0, columnspan=3, sticky="we")
        self.fr_n_car.columnconfigure(1, weight=1)
        self.n_pvars = {}
        rows = [("car_front_x", "Car front point X", "mm"), ("car_front_y", "Car front point Y", "mm (centreline)"),
                ("car_front_z", "Car front point Z", "mm"), ("car_front_height", "That point above the ground", "mm"),
                ("bulk_behind_front", "Chassis face behind the car front point", "mm")]
        for i, (k, lab, unit) in enumerate(rows):
            v = tk.StringVar()
            self.n_pvars[k] = v
            self._row(self.fr_n_car, i, lab, v, 10, cmd=self.nose_update_placement, tip=unit)
        self.v_n_xdir = tk.StringVar()
        self._row(self.fr_n_car, len(rows), "Car axis direction", self.v_n_xdir, 20, "combo", CAR_X_DIRS,
                  cmd=self.nose_update_placement)
        ttk.Label(self.fr_n_car, text="The car front point is shared with the wings (same car CAD).",
                  style="Hint.TLabel").grid(row=len(rows) + 1, column=0, columnspan=3, sticky="w", padx=6)
        self.fr_n_off = ttk.Frame(b)
        self.fr_n_off.grid(row=2, column=0, columnspan=3, sticky="we")
        self.fr_n_off.columnconfigure(1, weight=1)
        for i, k in enumerate(("off_x", "off_y", "off_z")):
            v = tk.StringVar()
            self.n_pvars[k] = v
            self._row(self.fr_n_off, i, f"{k[-1].upper()} offset", v, 10, cmd=self.nose_update_placement, tip="mm")
        self.v_n_place_info = tk.StringVar()
        ttk.Label(b, textvariable=self.v_n_place_info, font=("Consolas", 8), justify="left").grid(
            row=3, column=0, columnspan=3, sticky="w", padx=6, pady=3)

        c = Collapsible(p, "File format", open=False)
        c.grid(row=3, column=0, sticky="we", padx=4, pady=2)
        b = c.body
        self.v_n_name = tk.StringVar()
        self.v_n_units_out = tk.StringVar()
        self.v_n_dec = tk.StringVar()
        self.v_n_delim = tk.StringVar()
        self.v_n_nsec = tk.StringVar()
        self.v_n_q = tk.StringVar()
        self._row(b, 0, "Name", self.v_n_name, 18)
        self._row(b, 1, "Units", self.v_n_units_out, 8, "combo", ["mm", "m"])
        self._row(b, 2, "Decimals", self.v_n_dec, 8, "spin", (1, 8, 1))
        self._row(b, 3, "Delimiter", self.v_n_delim, 8, "combo", ["Tab", "Space", "Comma"])
        self._row(b, 4, "Loft sections", self.v_n_nsec, 8, "spin", (3, 40, 1), tip="+ chassis profile")
        self._row(b, 5, "Points per quarter", self.v_n_q, 8, "spin", (8, 80, 2), tip="x4 per section")

        c = Collapsible(p, "Include", open=False)
        c.grid(row=4, column=0, sticky="we", padx=4, pady=2)
        b = c.body
        self.n_ex_vars = {}
        labels = {"profiles": "Section curves (chassis profile + loft sections)", "guides": "Guide curves",
                  "json": "Project file (.fwd.json)", "csv": "Section table (.csv)",
                  "readme": "SolidWorks import guide (.txt)", "all_curves": "all_curves folder (for the macro)",
                  "macro": "SolidWorks import macro (.swb + .bas)", "step": "STEP solid model (.step)"}
        for i, k in enumerate(NOSE_EXPORT_OPTS):
            v = tk.BooleanVar(value=True)
            self.n_ex_vars[k] = v
            ttk.Checkbutton(b, text=labels[k], variable=v).grid(row=i, column=0, columnspan=3, sticky="w", padx=6)
        self.txt_n_export = tk.Text(p, height=10, width=50, font=("Consolas", 8), wrap="none")
        self.txt_n_export.grid(row=5, column=0, sticky="we", padx=8, pady=4)

    # =================================================================== model <-> UI
    def nose_refresh_fields(self):
        nm = self.project.nose
        n, s = nm.nose, nm.settings
        self._nose_loading = True
        try:
            for k, v in self.n_vars.items():
                v.set(f"{getattr(n, k):.1f}")
            for key in ("top", "bot", "plan"):
                w = self.n_shape[key]
                w["shape"].set(getattr(n, f"{key}_shape"))
                w["a"].set(float(getattr(n, f"{key}_a")))
                w["b"].set(float(getattr(n, f"{key}_b")))
                self._nose_param_widgets(key)
            self.v_n_square.set(float(n.tip_squareness))
            self.v_n_morph.set(float(n.section_morph))
            self._n_sec_lbl0.configure(text=f"{n.tip_squareness:.2f}")
            self._n_sec_lbl1.configure(text=f"{n.section_morph:.2f}")
            W, H = nm.bulk_dims()
            src = n.profile_name or "default generic chassis front"
            self.v_n_prof.set(f"{src}:  {W:.0f} wide x {H:.0f} tall")
            self.v_n_units.set(s.import_units)
            self.v_n_half.set(s.import_half)
            self.v_n_rot.set(f"{n.profile_rotate:g}")
            self.v_n_dir.set(s.export_dir)
            self.v_n_place.set(s.place_mode)
            for k, v in self.n_pvars.items():
                v.set(f"{getattr(s, k):.2f}")
            self.v_n_xdir.set(s.car_x_dir)
            self.v_n_name.set(s.nose_name)
            self.v_n_units_out.set(s.units)
            self.v_n_dec.set(str(s.decimals))
            self.v_n_delim.set(s.delimiter)
            self.v_n_nsec.set(str(s.n_sections))
            self.v_n_q.set(str(s.n_quarter))
            self._nose_place_frames()
            self._nose_place_text()
            self.nose_update_report()
        finally:
            self._nose_loading = False

    def _nose_param_widgets(self, key):
        w = self.n_shape[key]
        shape = w["shape"].get()
        la, lb = GUIDE_PARAMS.get(shape, (None, None))
        for lab, sc, txt, var, name in ((la, w["sa"], w["ta"], w["a"], "la"), (lb, w["sb"], w["tb"], w["b"], "lb")):
            if lab:
                w[name].configure(text=lab)
                if shape.startswith("Power"):
                    sc.configure(from_=0.1, to=1.5)
                else:
                    sc.configure(from_=0.0, to=1.0)
                txt.configure(text=f"{var.get():.2f}")
                for wd in (w[name], sc, txt):
                    wd.grid()
            else:
                for wd in (w[name], sc, txt):
                    wd.grid_remove()

    def nose_update_report(self):
        try:
            lines = self.project.nose.report() + self.project.package_notes()
        except Exception as ex:  # noqa
            lines = [f"Error: {ex}"]
        t = self.txt_nose
        t.delete("1.0", "end")
        t.insert("1.0", "\n".join(lines))
        for i, ln in enumerate(lines):
            if "**" in ln:
                t.tag_add("warn", f"{i + 1}.0", f"{i + 1}.end")
        t.tag_configure("warn", foreground="#c00000")

    def _nose_read_ui(self):
        nm = self.project.nose
        n = nm.nose
        for k, v in self.n_vars.items():
            setattr(n, k, _f(v, k))
        if n.length < 50:
            raise ValueError("The nose must be at least 50 mm long")
        if n.straight_len < 0 or n.straight_len > 0.8 * n.length:
            raise ValueError("The parallel run must be between 0 and 80% of the length")
        for key in ("top", "bot", "plan"):
            w = self.n_shape[key]
            setattr(n, f"{key}_shape", w["shape"].get())
            setattr(n, f"{key}_a", round(float(w["a"].get()), 3))
            setattr(n, f"{key}_b", round(float(w["b"].get()), 3))
        n.tip_squareness = round(float(self.v_n_square.get()), 3)
        n.section_morph = round(float(self.v_n_morph.get()), 3)
        nm._cache.clear()

    def nose_apply(self):
        self.push_undo("nose")
        if self.guard(self._nose_read_ui):
            self.nose_after_edit()

    def _nose_live(self):
        """Slider moved: update the labels at once, the geometry a moment later (keeps dragging smooth)."""
        if getattr(self, "_nose_loading", False):
            return
        for key in ("top", "bot", "plan"):
            w = self.n_shape[key]
            w["ta"].configure(text=f"{w['a'].get():.2f}")
            w["tb"].configure(text=f"{w['b'].get():.2f}")
        self._n_sec_lbl0.configure(text=f"{self.v_n_square.get():.2f}")
        self._n_sec_lbl1.configure(text=f"{self.v_n_morph.get():.2f}")
        if self._nose_after:
            self.after_cancel(self._nose_after)
        self._nose_after = self.after(90, self._nose_live_apply)

    def _nose_live_apply(self):
        self._nose_after = None
        self.push_undo("nose-shape")
        try:
            self._nose_read_ui()
        except Exception as ex:  # noqa
            self.set_status(str(ex))
            return
        self.nose_after_edit(light=True)

    def _nose_shape_changed(self, key):
        self._nose_param_widgets(key)
        w = self.n_shape[key]
        if w["shape"].get().startswith("Power") and not 0.1 <= w["a"].get() <= 1.5:
            w["a"].set(0.5)
        self.nose_apply()

    def nose_after_edit(self, light=False):
        if not light:
            self.nose_refresh_fields()
        else:
            self.nose_update_report()
        self.redraw_side()
        self._dirty3d = True
        idx = self.nb_view.index("current")
        if idx == 1:
            self.redraw_3d(force=True)
        elif idx == 2:
            self.redraw_plan()
        elif idx == 3:
            self.redraw_front()

    def nose_import(self, path=None):
        if not path:
            path = filedialog.askopenfilename(title="Chassis front profile (front view)",
                                              filetypes=[("DXF / SVG drawings", "*.dxf *.svg"), ("All", "*.*")])
        if not path:
            return
        nm = self.project.nose
        try:
            rot = self._nose_rot_value()
            P, info = import_profile(path, self.v_n_units.get(), self.v_n_half.get(), rot)
        except Exception as ex:  # noqa
            messagebox.showerror(self.APP, f"Could not read the profile:\n{ex}")
            traceback.print_exc()
            return
        self.push_undo()

        def f():
            nm.settings.import_units = self.v_n_units.get()
            nm.settings.import_half = self.v_n_half.get()
            nm.set_profile(P, os.path.basename(path), rotate=rot)
        if self.guard(f):
            self.nose_after_edit()
            self._fit_side = True
            self.redraw_side(fit=True)
            self.set_status("Chassis profile imported - " + info)

    def nose_default_profile(self):
        self.push_undo()
        nm = self.project.nose
        nm.nose.profile = []
        nm.nose.profile_name = ""
        nm.nose.profile_rotate = 0.0
        nm._cache.clear()
        self.nose_after_edit()

    def _nose_rot_value(self):
        try:
            return float(str(self.v_n_rot.get()).replace("\u00b0", "").strip() or 0)
        except ValueError:
            raise ValueError("Rotate drawing must be a number of degrees, e.g. 90")

    def _nose_rotate(self, deg=None, add=None):
        nm = self.project.nose
        self.push_undo()
        if self.guard(lambda: nm.rotate_profile(deg=deg, add=add)):
            self.nose_after_edit()
            self._fit_side = True
            self.redraw_side(fit=True)
            W, H = nm.bulk_dims()
            self.set_status(f"Chassis profile turned to {nm.nose.profile_rotate:g} deg - now {W:.0f} wide x {H:.0f} tall")
        else:
            self.v_n_rot.set(f"{self.project.nose.nose.profile_rotate:g}")

    def nose_rotate_apply(self):
        try:
            d = self._nose_rot_value()
        except ValueError as ex:
            messagebox.showerror(self.APP, str(ex))
            self.v_n_rot.set(f"{self.project.nose.nose.profile_rotate:g}")
            return
        self._nose_rotate(deg=d)

    def nose_rotate_step(self, d):
        self._nose_rotate(add=d)

    def nose_tip_to_front(self):
        self.push_undo()

        def f():
            self.nose_read_placement()
            self.project.nose.tip_on_front_point()
        if self.guard(f):
            self.nose_after_edit()
            self.redraw_side(fit=True)

    # ---------------- placement
    def _nose_place_frames(self):
        if str(self.v_n_place.get()).startswith("Relative"):
            self.fr_n_off.grid_remove()
            self.fr_n_car.grid()
        else:
            self.fr_n_car.grid_remove()
            self.fr_n_off.grid()

    def _nose_place_mode(self):
        self._nose_place_frames()
        self.nose_update_placement()

    def nose_read_placement(self):
        s = self.project.nose.settings
        s.place_mode = self.v_n_place.get() or s.place_mode
        for k, v in self.n_pvars.items():
            setattr(s, k, _f(v, k))
        s.car_x_dir = self.v_n_xdir.get() or s.car_x_dir
        s.export_dir = self.v_n_dir.get().strip()
        s.nose_name = self.v_n_name.get().strip() or "NoseCone"
        s.units = self.v_n_units_out.get() or "mm"
        s.decimals = int(_f(self.v_n_dec, "decimals"))
        s.delimiter = self.v_n_delim.get() or "Tab"
        s.n_sections = max(2, min(40, int(_f(self.v_n_nsec, "sections"))))
        q = max(8, min(80, int(_f(self.v_n_q, "points per quarter"))))
        if q != s.n_quarter:
            s.n_quarter = q
            self.project.nose._cache.clear()
        self.project.sync_car_reference(self.project.nose)

    def nose_update_placement(self):
        try:
            self.nose_read_placement()
        except Exception as ex:  # noqa
            messagebox.showerror(self.APP, str(ex))
            return
        self._nose_place_text()
        self.nose_update_report()
        self.redraw_side()
        self.set_status("Nose placement updated (car front point shared with the wings)")

    def _nose_place_text(self):
        try:
            p = self.project.nose.placement_summary()
            lo, hi = p["lo"], p["hi"]
            self.v_n_place_info.set(
                f"Nose cone in car coordinates [mm]:\n  X {lo[0]:10.1f} .. {hi[0]:10.1f}\n"
                f"  Y {lo[1]:10.1f} .. {hi[1]:10.1f}\n  Z {lo[2]:10.1f} .. {hi[2]:10.1f}\n"
                f"  tip at X = {p['tip_x']:.1f}, chassis face at X = {p['face_x']:.1f}")
        except Exception as ex:  # noqa
            self.v_n_place_info.set(f"(placement error: {ex})")

    # =================================================================== drawing
    def _front_wing_ghost(self):
        """Front wing midplane / endplate-plane profiles and endplate outline in NOSE coordinates."""
        fw, nm = self.project.front, self.project.nose
        if not (fw.relative_to_front() and nm.relative_to_front()):
            return None
        out = {"profiles": [], "ep": None, "plan": []}
        try:
            for st in (fw.mid(), fw.end()):
                for ei in range(fw.n_elem()):
                    P = nm.from_car(fw.to_car(fw.section_points3d(ei, st.sections[ei], st.y)))
                    out["profiles"].append(P)
            sts = fw.stations_sorted()
            for ei in range(fw.n_elem()):
                le = np.array([fw.chord_point3d(st.sections[ei], 0.0, st.y) for st in sts])
                te = np.array([fw.chord_point3d(st.sections[ei], 1.0, st.y) for st in sts])
                poly = nm.from_car(fw.to_car(np.vstack([le, te[::-1]])))
                out["plan"].append(poly)
            if fw.endplate.enabled:
                ol = fw.endplate_outline()
                yi, _ = fw.endplate_faces_at(ol[:, 0], ol[:, 1])
                out["ep"] = nm.from_car(fw.to_car(np.column_stack([ol[:, 0], yi, ol[:, 1]])))
        except Exception:  # noqa
            return None
        return out

    def _redraw_side_nose(self, fit=False):
        ax = self.ax_side
        fit = fit or self._fit_side
        xl, yl = ax.get_xlim(), ax.get_ylim()
        ax.clear()
        nm = self.project.nose
        n = nm.nose
        probs = nm.validity()
        mc = nm.settings.min_clearance
        ax.axhline(0, color="k", lw=1.5, zorder=2)
        ax.axhline(mc, color="#d00", lw=0.9, ls=":", zorder=2)
        if self.v_n_ghost.get():
            g = self._front_wing_ghost()
            if g:
                for P in g["profiles"]:
                    ax.fill(P[:, 0], P[:, 2], color="0.55", alpha=0.18, zorder=1, lw=0)
                    ax.plot(P[:, 0], P[:, 2], color="0.45", lw=0.6, zorder=1)
                if g["ep"] is not None:
                    ax.plot(g["ep"][:, 0], g["ep"][:, 2], color="0.5", lw=0.8, ls="--", zorder=1)
                ax.text(0.01, 0.99, "grey: front wing (same car coordinates)", transform=ax.transAxes,
                        fontsize=7, color="0.4", va="top")
        if probs:
            ax.text(0.5, 0.5, "\n".join(probs), transform=ax.transAxes, ha="center", va="center", color="#c00",
                    fontsize=9, wrap=True)
        else:
            xs, zmax, zmin, ymax = nm.silhouettes(140)
            ax.fill_between(xs, zmin, zmax, color=NOSE_COLOR, alpha=0.22, zorder=3, lw=0)
            ax.plot(xs, zmax, color=NOSE_COLOR, lw=2.0, zorder=4)
            ax.plot(xs, zmin, color=NOSE_COLOR, lw=2.0, zorder=4)
            if self.v_n_guides.get():
                kl = nm.key_lines(80)
                for k in ("right",):
                    ax.plot(kl[k][:, 0], kl[k][:, 2], color=NOSE_COLOR, lw=0.8, ls="--", zorder=4)
            if self.v_n_secs.get():
                for x in nm.export_station_xs():
                    S = nm.section_yz(x)
                    ax.plot([x, x], [S[:, 1].min(), S[:, 1].max()], color="0.55", lw=0.6, zorder=3)
            lo = float(zmin.min())
            if lo < mc:
                ax.text(xs[int(np.argmin(zmin))], lo, " below clearance!", color="#c00", fontsize=8, va="top")
        B = nm.bulk_outline()
        ax.plot([0, 0], [B[:, 1].min(), B[:, 1].max()], color="k", lw=2.5, zorder=5)
        ax.text(4, B[:, 1].max(), " chassis front", fontsize=7, va="bottom")
        ax.plot([nm.x_tip()], [n.tip_z], "o", ms=10, mfc="#ff7f0e", mec="k", zorder=7)
        ax.plot([0], [n.bulk_bottom_z], "s", ms=9, mfc="#ff7f0e", mec="k", zorder=7)
        ax.annotate(f"tip: L {n.length:.0f}, Z {n.tip_z:.0f}", (nm.x_tip(), n.tip_z), xytext=(8, -16),
                    textcoords="offset points", ha="left", fontsize=8, zorder=8)
        if nm.relative_to_front():
            xf = -nm.settings.bulk_behind_front
            ax.axvline(xf, color="#2a9d8f", lw=0.8, ls="-.", zorder=2)
            ax.text(xf, 2, " car front point", color="#2a9d8f", fontsize=7, rotation=90, va="bottom")
            if nm.settings.car_front_height > 0:
                ax.plot([xf], [nm.settings.car_front_height], "+", ms=12, mew=1.5, color="#2a9d8f", zorder=6)
        ax.set_aspect("equal", adjustable="box")
        ax.grid(True, alpha=0.3)
        ax.set_xlabel("X [mm]  (rearward +, chassis front = 0)")
        ax.set_ylabel("Z [mm]  (ground = 0)")
        ax.set_title("Nose cone - side view", fontsize=10)
        if fit:
            x0 = min(nm.x_tip(), -nm.settings.bulk_behind_front if nm.relative_to_front() else nm.x_tip())
            ztop = float(B[:, 1].max())
            pad = 0.08 * max(-x0, 100.0)
            ax.set_xlim(x0 - pad, pad * 2)
            ax.set_ylim(-15, ztop + pad)
            self._fit_side = False
        else:
            ax.set_xlim(xl)
            ax.set_ylim(yl)
        self.cv_side.draw_idle()

    def _redraw_plan_nose(self):
        ax = self.ax_plan
        ax.clear()
        nm = self.project.nose
        if nm.validity():
            ax.text(0.5, 0.5, "\n".join(nm.validity()), transform=ax.transAxes, ha="center", color="#c00")
            self.cv_plan.draw_idle()
            return
        g = self._front_wing_ghost() if self.v_n_ghost.get() else None
        if g:
            for P in g["plan"]:
                for sg in (1, -1):
                    ax.fill(P[:, 0], sg * P[:, 1], color="0.55", alpha=0.18, lw=0)
                    ax.plot(np.append(P[:, 0], P[0, 0]), sg * np.append(P[:, 1], P[0, 1]), color="0.45", lw=0.6)
        xs, zmax, zmin, ymax = nm.silhouettes(140)
        ax.fill_between(xs, -ymax, ymax, color=NOSE_COLOR, alpha=0.22, lw=0)
        ax.plot(xs, ymax, color=NOSE_COLOR, lw=2)
        ax.plot(xs, -ymax, color=NOSE_COLOR, lw=2)
        for x in nm.export_station_xs():
            S = nm.section_yz(x)
            ax.plot([x, x], [-np.abs(S[:, 0]).max(), np.abs(S[:, 0]).max()], color="0.55", lw=0.6)
        ax.axhline(0, color="k", lw=0.8, ls="-.")
        ax.set_aspect("equal", adjustable="datalim")
        ax.grid(True, alpha=0.3)
        ax.set_xlabel("X [mm]  (rearward +)")
        ax.set_ylabel("Y [mm]")
        ax.set_title("Nose cone - plan view" + ("  (grey: front wing)" if g else ""), fontsize=10)
        self.cv_plan.draw_idle()

    def _redraw_front_nose(self):
        ax = self.ax_front
        ax.clear()
        nm = self.project.nose
        mc = nm.settings.min_clearance
        ax.axhline(0, color="k", lw=1.5)
        ax.axhline(mc, color="#d00", lw=0.9, ls=":")
        B = nm.bulk_outline()
        ax.fill(B[:, 0], B[:, 1], color="0.85", zorder=1)
        ax.plot(np.append(B[:, 0], B[0, 0]), np.append(B[:, 1], B[0, 1]), color="k", lw=2, zorder=3,
                label="chassis front profile")
        if not nm.validity():
            xs = nm.export_station_xs()
            cmap = __import__("matplotlib").colormaps.get_cmap("viridis")
            for i, x in enumerate(xs[1:]):
                S = nm.section_yz(x)
                ax.plot(np.append(S[:, 0], S[0, 0]), np.append(S[:, 1], S[0, 1]), lw=1.0,
                        color=cmap(i / max(1, len(xs) - 2)), zorder=4)
            q = nm.quarter_count()
            S0 = nm.section_yz(0.0)
            ax.plot(S0[[0, q, 2 * q, 3 * q], 0], S0[[0, q, 2 * q, 3 * q], 1], "o", ms=4, color="#ff7f0e", zorder=5)
            ax.plot([0], [nm.nose.tip_z], "*", ms=12, color="#ff7f0e", mec="k", zorder=6, label="tip")
        ax.set_aspect("equal", adjustable="datalim")
        ax.grid(True, alpha=0.3)
        ax.legend(fontsize=7, loc="upper right")
        ax.set_xlabel("Y [mm]")
        ax.set_ylabel("Z [mm]")
        ax.set_title("Nose cone - front view (sections from the chassis to the tip; dots = key points)", fontsize=10)
        self.cv_front.draw_idle()

    def _redraw_3d_nose(self, ax):
        nm = self.project.nose
        allP = []
        if nm.validity():
            return [np.zeros((1, 3))]
        G = nm.grid(n_x=max(12, 3 * self._v3_res_value()))
        if self.v3_surf.get():
            ax.plot_surface(G[:, :, 0], G[:, :, 1], G[:, :, 2], color=NOSE_COLOR, alpha=0.85, linewidth=0,
                            antialiased=False, shade=True, zorder=1)
        if self.v3_prof.get():
            for x in nm.export_station_xs():
                P = nm.section3d(x)
                P = np.vstack([P, P[:1]])
                ax.plot(P[:, 0], P[:, 1], P[:, 2], color="k", lw=0.6, zorder=5)
        if self.v3_path.get():
            for k, P in nm.key_lines(60).items():
                ax.plot(P[:, 0], P[:, 1], P[:, 2], color="#ff7f0e", lw=1.0, zorder=6)
        allP.append(G.reshape(-1, 3))
        return allP

    # =================================================================== mouse (side view)
    def _nose_press(self, ev):
        nm = self.project.nose
        h = self._px([[nm.x_tip(), nm.nose.tip_z], [0.0, nm.nose.bulk_bottom_z]])
        d = np.hypot(*(h - np.array([ev.x, ev.y])).T)
        if ev.button != 1:
            return
        if d[0] < 14:
            self.push_undo()
            self._drag = {"type": "nose_tip"}
        elif d[1] < 14:
            self.push_undo()
            self._drag = {"type": "nose_bulk"}

    def _nose_motion(self, ev):
        d = self._drag
        nm = self.project.nose
        n, s = nm.nose, nm.settings
        snap = self.v_snap.get() and "ctrl" not in self._mods(ev)
        if d["type"] == "nose_tip":
            L = max(50.0, -float(ev.xdata))
            z = float(ev.ydata)
            if snap:
                L, z = round(L), round(z)
                if nm.relative_to_front():
                    if abs(L - s.bulk_behind_front) < 6:
                        L = s.bulk_behind_front
                    if s.car_front_height > 0 and abs(z - s.car_front_height) < 6:
                        z = s.car_front_height
            if n.straight_len > 0.8 * L:
                n.straight_len = round(0.8 * L)
            n.length, n.tip_z = L, z
            self.set_status(f"Nose length {L:.1f} mm, tip height {z:.1f} mm"
                            + ("  (snapped to the car front point)" if snap and nm.relative_to_front() and
                               (L == s.bulk_behind_front or z == s.car_front_height) else ""))
        elif d["type"] == "nose_bulk":
            z = float(ev.ydata)
            n.bulk_bottom_z = round(z) if snap else z
            self.set_status(f"Chassis profile bottom {n.bulk_bottom_z:.1f} mm above the ground")
        nm._cache.clear()
        self._redraw_side_nose()
