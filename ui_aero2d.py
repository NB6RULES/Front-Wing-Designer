"""
ui_aero2d.py - the "Aerofoil CFD (2D)" view: live 2-D panel-method CFD of the aerofoils you pick.
The airfoil-cfd-studio section, in this app's own look. Mixed into the App class.
"""
from __future__ import annotations

import csv
import traceback

import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from matplotlib.figure import Figure
from matplotlib.colors import TwoSlopeNorm
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

import aero2d as a2
from ui_widgets import tip

EL_COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#8c564b", "#e377c2"]
QUALITY = {"Fast": (120, 90, 60, 0.9), "High detail": (180, 180, 120, 1.4)}   # panels, grid nx, nz, streamlines

THEORY = """WHAT THIS VIEW DOES
It runs a 2-D panel-method CFD on the aerofoils of the plane you are looking at in the Side view, exactly as
they are drawn there: their aerofoil, chord, angle, height above the ground and slot gaps. It updates by
itself whenever you change the design or pick another element or plane.

  Selected element      the element you clicked, on its own (the others are left out).
  Whole plane           every element of this plane together, so the slots and the flaps' effect on the
                        main plane are included (a multi-element section).
  Ground effect         a moving road at Z = 0 (the ground line in the Side view).
  Angle change          tilts what is analysed (+ = trailing edge up) without changing your design.

HOW IT WORKS (Hess-Smith panel method)
Each aerofoil outline is split into flat panels. Every panel carries a source; every element carries one
vortex strength. They are chosen so that
  - no air flows through any panel (flow tangency at each panel's mid-point), and
  - the air leaves every trailing edge smoothly (Kutta condition, one per element).
Then the surface speed gives the pressure:  Cp = 1 - (V / U)^2.
Forces come from adding up the pressure on every panel. Downforce coefficient = -Cl.

GROUND EFFECT
The road is modelled with mirror images: a copy of every element, upside down below the road, cancels the
flow through the road exactly (for this kind of flow). Close to the road the air under the wing speeds up
and the suction - and the downforce - grows.

VISCOUS ESTIMATES (Selected element)
The panel method itself has no friction and no stall. On top of it, as in airfoil-cfd-studio:
  skin friction        Cf = 0.455 / (log10 Re)^2.58            (turbulent flat plate)
  form factor          k = 1 + 2 t/c + 60 (t/c)^4,   Cd0 = 2 Cf k
  profile drag         Cd = Cd0 + kp (Cl - Cl_ideal)^2
  stall                a smooth (sigmoid) blend into separated flow past
                       alpha_stall = 12.5 + 25 t/c + 10 camber/c  (deg)
Whole plane: the lift is the attached-flow (inviscid) result and the drag is skin friction only.

READ THE NUMBERS LIKE THIS
  - Use them to COMPARE choices (aerofoil, angle, gap, height): which one gives more downforce, where the
    suction peaks are.
  - Real wings separate. Very low pressure peaks (Cp below about -6 on a flap, a big jump from the peak back
    to the trailing edge) mean the real flow would probably separate there, and real downforce is lower.
  - Very close to the road (h/c below about 0.1) real wings lose downforce; this model does not show that.
  - For the final numbers use the 3-D CFD tab (OpenFOAM) or the wind tunnel.

Panel method ported from airfoil-cfd-studio (github.com/NB6RULES/airfoil-cfd-studio), extended to several
elements and to the moving ground."""


def _num(var, what):
    try:
        return float(str(var.get()).strip())
    except ValueError:
        raise ValueError(f"'{what}' must be a number (got '{var.get()}')")


class Aero2DUI:
    # =================================================================== build
    def _view_aero2d(self):
        fr = ttk.Frame(self.nb_view)
        self.fr_aero = fr
        self.nb_view.add(fr, text="Aerofoil CFD (2D)")
        self._a2_res = None
        self._a2_field = None
        self._a2_polar = None
        self._a2_job = None
        self._a2_dirty = True

        top = ttk.Frame(fr, style="Snap.TFrame", padding=(4, 3))
        top.pack(fill="x", padx=0, pady=(0, 2))
        bar = ttk.Frame(top, style="Snap.TFrame")
        bar.pack(fill="x")
        bar2 = ttk.Frame(top, style="Snap.TFrame")
        bar2.pack(fill="x", pady=(3, 0))
        ttk.Label(bar, text="Analyse", style="SnapHead.TLabel").pack(side="left", padx=(2, 4))
        self.v_a2_what = tk.StringVar(value="sel")
        for txt, val in (("Selected element", "sel"), ("Whole plane", "plane")):
            rb = ttk.Radiobutton(bar, text=txt, value=val, variable=self.v_a2_what, command=lambda: self.aero_request(0),
                                 style="Snap.TRadiobutton")
            rb.pack(side="left", padx=2)
            tip(rb, "Selected element: the element you clicked, on its own.\nWhole plane: all elements of this "
                    "plane together (slots included).")
        ttk.Label(bar, text="Speed", style="SnapHead.TLabel").pack(side="left", padx=(12, 2))
        spd = getattr(getattr(self, "project", None), "cfd", None)
        self.v_a2_speed = tk.StringVar(value=f"{getattr(spd, 'speed', 50.0):g}")
        e = ttk.Entry(bar, textvariable=self.v_a2_speed, width=5, justify="right")
        e.pack(side="left")
        e.bind("<Return>", lambda ev: self.aero_request(0))
        e.bind("<FocusOut>", lambda ev: self.aero_request())
        ttk.Label(bar, text="m/s", style="Snap.TLabel").pack(side="left", padx=(1, 0))
        self.v_a2_ground = tk.BooleanVar(value=True)
        cb = ttk.Checkbutton(bar, text="Ground effect", variable=self.v_a2_ground, command=lambda: self.aero_request(0),
                             style="Snap.TCheckbutton")
        cb.pack(side="left", padx=(12, 2))
        tip(cb, "A moving road at Z = 0 (the ground line in the Side view). Untick for free air.")
        ttk.Label(bar2, text="Angle change", style="SnapHead.TLabel").pack(side="left", padx=(2, 2))
        self.v_a2_dang = tk.StringVar(value="0")
        e = ttk.Entry(bar2, textvariable=self.v_a2_dang, width=5, justify="right")
        e.pack(side="left")
        e.bind("<Return>", lambda ev: self.aero_request(0))
        e.bind("<FocusOut>", lambda ev: self.aero_request())
        tip(e, "Tilt what is analysed by this many degrees (+ = trailing edge up) - a 'what if' that does NOT "
               "change your design.")
        ttk.Label(bar2, text="deg", style="Snap.TLabel").pack(side="left", padx=(1, 0))
        ttk.Label(bar2, text="Detail", style="SnapHead.TLabel").pack(side="left", padx=(14, 2))
        self.v_a2_quality = tk.StringVar(value="Fast")
        cbq = ttk.Combobox(bar2, textvariable=self.v_a2_quality, values=list(QUALITY), width=10, state="readonly")
        cbq.pack(side="left", padx=(0, 2))
        cbq.bind("<<ComboboxSelected>>", lambda ev: self.aero_request(0))
        tip(cbq, "Fast = quick to redraw while you design. High detail = finer panels, grid and streamlines.")
        ttk.Label(bar2, text="Colour by", style="SnapHead.TLabel").pack(side="left", padx=(14, 2))
        self.v_a2_colour = tk.StringVar(value="Speed")
        cbc = ttk.Combobox(bar2, textvariable=self.v_a2_colour, values=["Speed", "Pressure (Cp)"], width=12,
                           state="readonly")
        cbc.pack(side="left", padx=(0, 2))
        cbc.bind("<<ComboboxSelected>>", lambda ev: self._a2_draw_flow())
        tip(cbc, "Colour the flow by speed (red = faster than the car's speed) or by pressure (blue = suction).")
        b = ttk.Button(bar2, text="Recalculate", command=lambda: self.aero_request(0))
        b.pack(side="left", padx=(14, 2))
        tip(b, "It recalculates by itself when the design changes; this forces it.")

        self.v_a2_head = tk.StringVar(value="")
        ttk.Label(fr, textvariable=self.v_a2_head, style="Head.TLabel", wraplength=1000, justify="left").pack(
            anchor="w", padx=8, pady=(4, 0))
        self.v_a2_cond = tk.StringVar(value="")
        ttk.Label(fr, textvariable=self.v_a2_cond).pack(anchor="w", padx=8)
        self.v_a2_note = tk.StringVar(value="")
        ttk.Label(fr, textvariable=self.v_a2_note, style="SnapHint.TLabel", wraplength=1000, justify="left").pack(
            anchor="w", padx=8)

        cards = ttk.Frame(fr)
        cards.pack(fill="x", padx=6, pady=4)
        self.a2_cards = []
        for i in range(5):
            c = ttk.Frame(cards, style="Card.TFrame", padding=(8, 4))
            c.grid(row=0, column=i, sticky="nsew", padx=3)
            cards.columnconfigure(i, weight=1)
            vt, vv, vs = tk.StringVar(), tk.StringVar(), tk.StringVar()
            ttk.Label(c, textvariable=vt, style="CardTitle.TLabel").pack(anchor="w")
            ttk.Label(c, textvariable=vv, style="CardValue.TLabel").pack(anchor="w")
            ttk.Label(c, textvariable=vs, style="CardSub.TLabel").pack(anchor="w")
            self.a2_cards.append((vt, vv, vs))

        nb = ttk.Notebook(fr)
        nb.pack(fill="both", expand=True, padx=2, pady=(2, 0))
        self.nb_a2 = nb
        figs = {}
        for name, title in (("flow", "Flow field"), ("cp", "Pressure (Cp)"), ("polar", "Polars")):
            f = ttk.Frame(nb)
            nb.add(f, text=title)
            fig = Figure(figsize=(8, 5), dpi=100)
            cv = FigureCanvasTkAgg(fig, master=f)
            tb = self._toolbar(cv, f)
            tb.pack(side="bottom", fill="x")
            cv.get_tk_widget().pack(fill="both", expand=True)
            figs[name] = (fig, cv)
        self.a2_figs = figs
        # export
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Export")
        ttk.Label(f, text="Save what this view shows", style="Head.TLabel").grid(row=0, column=0, columnspan=2,
                                                                                 sticky="w", pady=(0, 6))
        rows = (("Surface pressure (Cp) table - CSV", self.a2_save_cp,
                 "Every panel: element, X, Z, x/c, Cp and local speed. Opens in Excel."),
                ("Polars - CSV", self.a2_save_polar,
                 "Force coefficient and drag against angle (the Polars tab)."),
                ("Section outline - DXF (R12)", self.a2_save_dxf,
                 "The analysed outline(s) in mm, one layer per element - for AutoCAD, SolidWorks sketches, laser "
                 "cutters."),
                ("Section outline - XYZ curve CSV", self.a2_save_xyz,
                 "Points for SolidWorks Insert > Curve > Curve Through XYZ Points (Y = this plane)."),
                ("Flow-field picture - PNG", self.a2_save_png, "The Flow field plot as an image for reports."))
        for i, (txt, fn, hint) in enumerate(rows, start=1):
            ttk.Button(f, text=txt, command=fn, width=34).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Label(f, text=hint, style="Hint.TLabel", wraplength=560, justify="left").grid(row=i, column=1,
                                                                                            sticky="w", padx=10)
        # theory
        f = ttk.Frame(nb)
        nb.add(f, text="How it works")
        t = tk.Text(f, wrap="word", font=("Consolas", 9), relief="flat", padx=10, pady=8)
        sb = ttk.Scrollbar(f, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(fill="both", expand=True)
        t.insert("1.0", THEORY)
        t.configure(state="disabled")
        nb.bind("<<NotebookTabChanged>>", lambda ev: self._a2_draw_current())

    # =================================================================== update
    def _a2_visible(self):
        try:
            return self.part in ("front", "rear") and self.nb_view.select() == str(self.fr_aero)
        except Exception:  # noqa
            return False

    def aero_request(self, delay=350):
        """Ask for a recalculation (debounced). Only runs while the view is on screen."""
        self._a2_dirty = True
        if not self._a2_visible():
            return
        if self._a2_job is not None:
            try:
                self.after_cancel(self._a2_job)
            except Exception:  # noqa
                pass
        self._a2_job = self.after(max(1, int(delay)), self.aero_update)

    def _a2_elements(self):
        m, st = self.model, self.cur_station
        n = QUALITY.get(self.v_a2_quality.get(), QUALITY["Fast"])[0]
        idx = [self.sel_elem] if self.v_a2_what.get() == "sel" else list(range(m.n_elem()))
        els = []
        for i in idx:
            sec = st.sections[i]
            X, Z = m.section_loop(i, sec)
            els.append(a2.make_element(m.elements[i].name, X, Z, m.elements[i].inverted, sec.angle, n))
        d = _num(self.v_a2_dang, "Angle change")
        pivot = self._a2_pivot(els)
        if abs(d) > 1e-9:
            els = a2.rotate(els, d, pivot)
        return els, d, pivot

    @staticmethod
    def _a2_pivot(els):
        e0 = els[0]
        te = 0.5 * (e0.loop[0] + e0.loop[-1])
        ile = int(np.argmax(np.hypot(*(e0.loop - te).T)))
        return e0.loop[ile] + 0.25 * (te - e0.loop[ile])

    def aero_update(self):
        self._a2_job = None
        if not self._a2_visible():
            return
        try:
            U = _num(self.v_a2_speed, "Speed")
            if U <= 0:
                raise ValueError("The speed must be more than 0 m/s")
            els, d, pivot = self._a2_elements()
            ground = bool(self.v_a2_ground.get())
            self.v_a2_head.set("Calculating ...")
            self.update_idletasks()
            res = a2.analyse(els, U, ground)
            q = QUALITY.get(self.v_a2_quality.get(), QUALITY["Fast"])
            self._a2_field = a2.flow_field(res.sol, q[1], q[2])
        except Exception as ex:  # noqa
            self._a2_res = None
            self._a2_field = None
            self.v_a2_head.set("Can't analyse this: " + str(ex))
            self.v_a2_cond.set("")
            self.v_a2_note.set("")
            for vt, vv, vs in self.a2_cards:
                vv.set("-")
                vs.set("")
            for fig, cv in self.a2_figs.values():
                fig.clf()
                cv.draw_idle()
            if not isinstance(ex, ValueError):
                traceback.print_exc()
            return
        self._a2_res = res
        self._a2_els = els
        self._a2_pivot_pt = pivot
        self._a2_dang = d
        self._a2_polar = None
        self._a2_dirty = False
        self._a2_fill_text(res, els, d, U, ground)
        self._a2_draw_current()

    def _a2_fill_text(self, res, els, d, U, ground):
        m, st = self.model, self.cur_station  # noqa: F841
        sol = res.sol
        single = res.single
        inv = sum(e.inverted for e in els) >= 0.5 * len(els)
        if single:
            e = els[0]
            mdl = m.elements[self.sel_elem]
            name = f"{mdl.name}: {mdl.kind} {mdl.code if 'NACA' in mdl.kind else ''}".strip()
            what = f"{name}{' (inverted)' if e.inverted else ''}, chord {e.chord * 1000:.0f} mm, angle {e.angle:+.1f} deg"
        else:
            what = f"Whole plane - {len(els)} elements, overall chord {sol.c_ref * 1000:.0f} mm"
        zmin = min(float(e.loop[:, 1].min()) for e in els)
        gtxt = (f"ground effect: lowest point {zmin * 1000:.0f} mm above the road (h/c {zmin / sol.c_ref:.2f})"
                if ground else "free air (no ground)")
        self.v_a2_head.set(f"{what}   -   plane {st.name}")
        self.v_a2_cond.set(f"{U:g} m/s ({U * 3.6:.0f} km/h)   |   {gtxt}"
                           + (f"   |   tilted {d:+g} deg (what-if)" if abs(d) > 1e-9 else ""))
        notes = list(res.notes)
        if single and m.n_elem() > 1:
            notes.insert(0, "This element on its own - pick 'Whole plane' to include the other elements and the slots.")
        if not single:
            notes.insert(0, "Attached-flow (inviscid) result - real downforce is lower. Compare designs with it.")
        self.v_a2_note.set("   ".join(notes))
        lift_n, drag_n = res.per_metre()
        cards = []
        if inv:
            cards.append(("Downforce coefficient", f"{res.downforce_coeff:.3f}",
                          f"{-lift_n:,.0f} N per metre of span"))
        else:
            cards.append(("Lift coefficient", f"{res.Cl:.3f}", f"{lift_n:,.0f} N per metre of span"))
        if single:
            cards.append(("Drag coefficient (estimate)", f"{res.Cd:.4f}", f"{drag_n:,.1f} N per metre of span"))
            ld = abs(res.Cl) / res.Cd if res.Cd > 0 else 0.0
            if res.stall_margin <= 0:
                state = "STALLED"
            elif res.stall_margin < 3:
                state = "close to stall"
            else:
                state = "attached flow"
            cards.append(("Downforce / drag" if inv else "Lift / drag", f"{ld:.1f}", state))
            cards.append(("Stall margin", f"{res.stall_margin:+.1f} deg",
                          f"stall at about {res.alpha_stall:.1f} deg (now {res.alpha:+.1f})"))
        else:
            cards.append(("Drag coefficient (friction only)", f"{res.Cd:.4f}", f"{drag_n:,.1f} N per metre of span"))
            tot = sum(sol.Cz_el) or 1.0
            share = "  ".join(f"{e.name} {100 * c / tot:.0f}%" for e, c in zip(els, sol.Cz_el))
            cards.append(("Share of the force", share, "which element does the work"))
            worst = min(res.peak, key=lambda p: p[1])
            cards.append(("Lowest pressure (peak)", f"Cp {worst[1]:.2f}", f"on {worst[0]} at {100 * worst[2]:.0f}% chord"))
        cards.append(("Reynolds number", f"{res.Re / 1e6:.2f} million",
                      "air speed x chord / viscosity"))
        for (vt, vv, vs), (t, v, s) in zip(self.a2_cards, cards):
            vt.set(t)
            vv.set(v)
            vs.set(s)

    # =================================================================== drawing
    def _a2_draw_current(self):
        if self._a2_res is None:
            return
        try:
            idx = self.nb_a2.index("current")
        except Exception:  # noqa
            return
        if idx == 0:
            self._a2_draw_flow()
        elif idx == 1:
            self._a2_draw_cp()
        elif idx == 2:
            self._a2_draw_polar()

    def _a2_draw_flow(self):
        fig, cv = self.a2_figs["flow"]
        fig.clf()
        if self._a2_res is None or self._a2_field is None:
            cv.draw_idle()
            return
        res = self._a2_res
        sol = res.sol
        X, Z, u, w, spd, cp = self._a2_field
        ax = fig.add_subplot(111)
        fig.subplots_adjust(left=0.07, right=0.98, top=0.95, bottom=0.17)
        Xm, Zm = X * 1000.0, Z * 1000.0
        if self.v_a2_colour.get().startswith("Pressure"):
            vmin = float(np.nanmin(cp)) if np.isfinite(np.nanmin(cp)) else -3.0
            vmin = min(-0.5, max(vmin, -8.0))
            lev = np.linspace(vmin, 1.0, 41)
            cf = ax.contourf(Xm, Zm, np.clip(cp, vmin, 1.0), levels=lev, cmap="coolwarm",
                             norm=TwoSlopeNorm(vmin=vmin, vcenter=0.0, vmax=1.0), extend="both")
            lab = "Pressure coefficient Cp   (blue = suction, red = pressure)"
        else:
            vmax = float(np.nanmax(spd)) if np.isfinite(np.nanmax(spd)) else 2.0
            vmax = min(max(1.3, vmax), 3.5)
            lev = np.linspace(0.0, vmax, 41)
            cf = ax.contourf(Xm, Zm, np.clip(spd, 0.0, vmax), levels=lev, cmap="coolwarm",
                             norm=TwoSlopeNorm(vmin=0.0, vcenter=1.0, vmax=vmax), extend="both")
            lab = "Local speed / car speed   (red = faster, blue = slower)"
        dens = QUALITY.get(self.v_a2_quality.get(), QUALITY["Fast"])[3]
        try:
            ax.streamplot(Xm[0], Zm[:, 0], np.nan_to_num(u), np.nan_to_num(w), color=(0.1, 0.1, 0.1, 0.35),
                          density=dens, linewidth=0.6, arrowsize=0.6)
        except Exception:  # noqa
            pass
        for k, e in enumerate(self._a2_els):
            P = e.loop * 1000.0
            ax.fill(P[:, 0], P[:, 1], color="#dfe6ef", zorder=10)
            ax.plot(P[:, 0], P[:, 1], color=EL_COLORS[k % len(EL_COLORS)], lw=1.4, zorder=11)
            sel = sol.body == k
            i = int(np.argmax(sol.Cp[sel]))
            ax.plot(sol.xc[sel][i] * 1000, sol.zc[sel][i] * 1000, "o", color="#ff7f0e", ms=5, mec="white",
                    mew=1.0, zorder=12)
        x0, x1 = float(Xm.min()), float(Xm.max())
        z0, z1 = float(Zm.min()), float(Zm.max())
        if sol.ground and z0 <= 0.5:
            ax.fill_between([x0, x1], [z0 - 50, z0 - 50], [0, 0], color="0.85", hatch="///", edgecolor="0.6",
                            lw=0, zorder=13)
            ax.plot([x0, x1], [0, 0], color="0.25", lw=2.0, zorder=14)
            ax.text(x1, 0, "  road (moving)", va="bottom", ha="right", fontsize=8, color="0.25", zorder=15)
        ax.set_xlim(x0, x1)
        ax.set_ylim(min(z0, -0.02 * (x1 - x0)) if sol.ground and z0 <= 0.5 else z0, z1)
        ax.set_aspect("equal")
        ax.set_xlabel("X [mm]  (rearward +)")
        ax.set_ylabel("Z [mm]  (ground = 0)")
        ax.set_title("Flow around the section  (orange dot = stagnation point, where the air splits)", fontsize=10)
        cax = ax.inset_axes([0.0, -0.17, 1.0, 0.03])
        cb = fig.colorbar(cf, cax=cax, orientation="horizontal")
        from matplotlib.ticker import MaxNLocator
        cb.locator = MaxNLocator(9)
        cb.update_ticks()
        cb.set_label(lab, fontsize=9)
        cb.ax.tick_params(labelsize=8)
        cv.draw_idle()

    def _a2_surfaces(self, k):
        """(x/c, Cp) of the two surfaces of element k, each sorted from LE to TE: (s1, s2) = TE->LE half, LE->TE half."""
        sol = self._a2_res.sol
        e = self._a2_els[k]
        sel = np.flatnonzero(sol.body == k)
        te = 0.5 * (e.loop[0] + e.loop[-1])
        ile = int(np.argmax(np.hypot(*(e.loop - te).T)))
        le = e.loop[ile]
        ex = (te - le) / max(np.hypot(*(te - le)), 1e-12)
        xc = ((np.column_stack([sol.xc[sel], sol.zc[sel]]) - le) @ ex) / e.chord
        cp = sol.Cp[sel]
        a, b = slice(0, ile), slice(ile, len(sel))
        return (xc[a][::-1], cp[a][::-1]), (xc[b], cp[b])

    def _a2_draw_cp(self):
        fig, cv = self.a2_figs["cp"]
        fig.clf()
        if self._a2_res is None:
            cv.draw_idle()
            return
        res = self._a2_res
        ax = fig.add_subplot(111)
        fig.subplots_adjust(left=0.08, right=0.98, top=0.92, bottom=0.12)
        single = res.single
        for k, e in enumerate(self._a2_els):
            col = EL_COLORS[k % len(EL_COLORS)]
            (x1, c1), (x2, c2) = self._a2_surfaces(k)
            suction_first = np.mean(c1) < np.mean(c2)
            if single:
                xa, xb = x1, x2
            else:                                        # whole plane: along X in mm
                x_le = float(e.loop[:, 0].min()) * 1000
                xa, xb = x_le + x1 * e.chord * 1000, x_le + x2 * e.chord * 1000
            ls1, ls2 = ("-", "--") if suction_first else ("--", "-")
            ax.plot(xa, c1, ls1, color=col, lw=1.8,
                    label=f"{e.name} - {'suction' if suction_first else 'pressure'} side")
            ax.plot(xb, c2, ls2, color=col, lw=1.8,
                    label=f"{e.name} - {'pressure' if suction_first else 'suction'} side")
            name, cpmin, xmin, _ = res.peak[k]
            xp = xmin if single else float(e.loop[:, 0].min()) * 1000 + xmin * e.chord * 1000
            ax.plot([xp], [cpmin], "o", color="#ff7f0e", mec="white", zorder=5)
            ax.annotate(f"{cpmin:.2f}", (xp, cpmin), textcoords="offset points", xytext=(6, -2), fontsize=8,
                        color="#b35900")
        ax.axhline(0, color="0.6", lw=0.8)
        ax.axhline(1, color="0.6", lw=0.8, ls=":")
        ax.invert_yaxis()
        ax.set_xlabel("x / c  (leading edge 0, trailing edge 1)" if single else "X [mm]  (rearward +)")
        ax.set_ylabel("Pressure coefficient Cp  (suction up)")
        ax.set_title("Surface pressure - the gap between the two lines of an element is what makes its force",
                     fontsize=10)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=8, ncol=2 if len(self._a2_els) > 1 else 1, loc="upper right", framealpha=0.85)
        cv.draw_idle()

    def _a2_compute_polar(self):
        if self._a2_polar is not None or self._a2_res is None:
            return self._a2_polar
        els0, _, pivot = self._a2_elements_base()
        U = self._a2_res.U
        ground = self._a2_res.sol.ground
        if len(els0) == 1:
            a0 = els0[0].angle
            deltas = np.linspace(-10.0 - a0, 20.0 - a0, 21)
        else:
            deltas = np.linspace(-8.0, 12.0, 17)
        self.v_a2_note.set("Calculating the polars ...")
        self.update_idletasks()
        self._a2_polar = a2.polar(els0, U, ground, deltas, pivot)
        self._a2_polar["base_angle"] = els0[0].angle
        self.v_a2_note.set("   ".join(self._a2_res.notes))
        return self._a2_polar

    def _a2_elements_base(self):
        """The analysed elements WITHOUT the 'Angle change' (the polars sweep the angle themselves)."""
        keep = self.v_a2_dang.get()
        self.v_a2_dang.set("0")
        try:
            return self._a2_elements()
        finally:
            self.v_a2_dang.set(keep)

    def _a2_draw_polar(self):
        fig, cv = self.a2_figs["polar"]
        fig.clf()
        if self._a2_res is None:
            cv.draw_idle()
            return
        try:
            pol = self._a2_compute_polar()
        except Exception as ex:  # noqa
            fig.text(0.5, 0.5, f"Polars not available: {ex}", ha="center")
            cv.draw_idle()
            return
        res = self._a2_res
        single = res.single
        inv = sum(e.inverted for e in self._a2_els) >= 0.5 * len(self._a2_els)
        sgn = -1.0 if inv else 1.0
        ok = pol["ok"]
        if single:
            x = pol["delta"] + pol["base_angle"]
            xcur = self._a2_els[0].angle
            xl = "Element angle [deg]  (+ = trailing edge up)"
        else:
            x = pol["delta"]
            xcur = self._a2_dang
            xl = "Tilt of the whole plane [deg]  (+ = trailing edges up)"
        ylab = "Downforce coefficient" if inv else "Lift coefficient"
        ax1 = fig.add_subplot(121)
        ax2 = fig.add_subplot(122)
        fig.subplots_adjust(left=0.08, right=0.98, top=0.9, bottom=0.13, wspace=0.28)
        ax1.plot(x[ok], sgn * pol["Cl"][ok], "-", color="#1f77b4", lw=2.0,
                 label="with stall model" if single else "attached flow (inviscid)")
        ax1.plot([xcur], [sgn * res.Cl], "o", color="#ff7f0e", mec="white", ms=9, zorder=5, label="now")
        if single:
            ax1.axvline(res.alpha_stall if self._a2_els[0].inverted else -res.alpha_stall, color="#b35900", ls=":",
                        lw=1.2)
            ax1.text(res.alpha_stall if self._a2_els[0].inverted else -res.alpha_stall, ax1.get_ylim()[1],
                     " stall", va="top", fontsize=8, color="#b35900")
        ax1.set_xlabel(xl)
        ax1.set_ylabel(ylab)
        ax1.grid(alpha=0.3)
        ax1.legend(fontsize=8)
        ax1.set_title(f"{ylab} against angle", fontsize=10)
        if single:
            cd = pol["Cd"][ok]
            cz = sgn * pol["Cl"][ok]
            ax2.plot(cd, cz, "-", color="#1f77b4", lw=2.0)
            if len(cd):
                j = int(np.nanargmax(np.abs(cz) / np.maximum(cd, 1e-9)))
                ax2.plot([cd[j]], [cz[j]], "D", color="#2ca02c", label=f"best ratio {abs(cz[j]) / cd[j]:.1f}")
            ax2.plot([res.Cd], [sgn * res.Cl], "o", color="#ff7f0e", mec="white", ms=9, zorder=5, label="now")
            ax2.set_xlabel("Drag coefficient (estimate)")
            ax2.set_ylabel(ylab)
            ax2.set_title("Drag polar", fontsize=10)
            ax2.legend(fontsize=8)
        else:
            ax2.bar(range(len(self._a2_els)), [sgn * c for c in res.sol.Cz_el],
                    color=[EL_COLORS[k % len(EL_COLORS)] for k in range(len(self._a2_els))])
            ax2.set_xticks(range(len(self._a2_els)), [e.name for e in self._a2_els])
            ax2.set_ylabel(f"{ylab} (share, on the overall chord)")
            ax2.set_title("What each element adds (now)", fontsize=10)
        ax2.grid(alpha=0.3)
        cv.draw_idle()

    # =================================================================== exports
    def _a2_need(self):
        if self._a2_res is None:
            messagebox.showinfo("Aerofoil CFD", "Nothing analysed yet - open the 'Aerofoil CFD (2D)' view first.")
            return False
        return True

    def _a2_name(self):
        m = self.model
        what = m.elements[self.sel_elem].name if self._a2_res.single else "plane"
        return f"{m.settings.wing_name}_{self.cur_station.name}_{what}".replace(" ", "_")

    def a2_save_cp(self):
        if not self._a2_need():
            return
        p = filedialog.asksaveasfilename(defaultextension=".csv", initialfile=self._a2_name() + "_Cp.csv",
                                         filetypes=[("CSV", "*.csv")])
        if not p:
            return
        sol = self._a2_res.sol
        with open(p, "w", newline="", encoding="utf-8") as f:
            wr = csv.writer(f)
            wr.writerow(["element", "X_mm", "Z_mm", "x_over_c", "Cp", "V_over_U"])
            for k, e in enumerate(self._a2_els):
                sel = np.flatnonzero(sol.body == k)
                x_le = float(e.loop[:, 0].min())
                for i in sel:
                    wr.writerow([e.name, f"{sol.xc[i] * 1000:.4f}", f"{sol.zc[i] * 1000:.4f}",
                                 f"{(sol.xc[i] - x_le) / e.chord:.5f}", f"{sol.Cp[i]:.5f}", f"{sol.Vt[i] / sol.U:.5f}"])
        self.set_status(f"Saved {p}")

    def a2_save_polar(self):
        if not self._a2_need():
            return
        pol = self._a2_compute_polar()
        p = filedialog.asksaveasfilename(defaultextension=".csv", initialfile=self._a2_name() + "_polars.csv",
                                         filetypes=[("CSV", "*.csv")])
        if not p:
            return
        single = self._a2_res.single
        with open(p, "w", newline="", encoding="utf-8") as f:
            wr = csv.writer(f)
            wr.writerow(["element_angle_deg" if single else "plane_tilt_deg", "Cl_up", "downforce_coeff",
                         "Cd_estimate"])
            base = pol["base_angle"] if single else 0.0
            for d, cl, cd, ok in zip(pol["delta"], pol["Cl"], pol["Cd"], pol["ok"]):
                if ok:
                    wr.writerow([f"{d + base:.3f}", f"{cl:.5f}", f"{-cl:.5f}", f"{cd:.5f}"])
        self.set_status(f"Saved {p}")

    def _a2_loops_mm(self):
        return [e.loop * 1000.0 for e in self._a2_els], [e.name for e in self._a2_els]

    def a2_save_dxf(self):
        if not self._a2_need():
            return
        p = filedialog.asksaveasfilename(defaultextension=".dxf", initialfile=self._a2_name() + ".dxf",
                                         filetypes=[("DXF", "*.dxf")])
        if p:
            loops, names = self._a2_loops_mm()
            with open(p, "w", encoding="ascii", newline="\n") as f:
                f.write(a2.dxf_r12(loops, names))
            self.set_status(f"Saved {p}")

    def a2_save_xyz(self):
        if not self._a2_need():
            return
        p = filedialog.asksaveasfilename(defaultextension=".csv", initialfile=self._a2_name() + "_XYZ.csv",
                                         filetypes=[("CSV", "*.csv"), ("Text", "*.txt")])
        if p:
            loops, _ = self._a2_loops_mm()
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write(a2.xyz_csv(loops, self.cur_station.y))
            self.set_status(f"Saved {p}")

    def a2_save_png(self):
        if not self._a2_need():
            return
        p = filedialog.asksaveasfilename(defaultextension=".png", initialfile=self._a2_name() + "_flow.png",
                                         filetypes=[("PNG image", "*.png")])
        if p:
            self._a2_draw_flow()
            self.a2_figs["flow"][0].savefig(p, dpi=160)
            self.set_status(f"Saved {p}")
