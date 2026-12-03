"""
ui_cfd.py - the CFD (OpenFOAM in WSL) workspace of the app. Mixed into the App class.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback

import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

import cfd_openfoam as cf
from ui_widgets import Collapsible, tip

RES_COLORS = {"Ux": "#1f77b4", "Uy": "#2ca02c", "Uz": "#17becf", "p": "#d62728", "k": "#9467bd", "omega": "#ff7f0e"}


def _f(var, what):
    try:
        return float(str(var.get()).strip())
    except ValueError:
        raise ValueError(f"'{what}' must be a number (got '{var.get()}')")


class CfdUI:
    # =================================================================== left panel
    def _build_cfd_panel(self, parent, ScrollFrame):
        sf = ScrollFrame(parent)
        self.cfd_panel = sf
        p = sf.inner
        p.columnconfigure(0, weight=1)
        self.cfd_runner = None
        self.cfd_parser = None
        self.cfd_spec = None
        self.cfd_case = None
        self._cfd_t0 = 0.0
        r = 0

        def sec(title, open_=True):
            nonlocal r
            c = Collapsible(p, title, open=open_)
            c.grid(row=r, column=0, sticky="we", padx=4, pady=2)
            r += 1
            return c.body

        b = sec("What to simulate")
        self.v_cfd_front = tk.BooleanVar()
        self.v_cfd_rear = tk.BooleanVar()
        self.v_cfd_nose = tk.BooleanVar()
        for i, (txt, var) in enumerate((("Front wing", self.v_cfd_front), ("Rear wing", self.v_cfd_rear),
                                        ("Nose cone", self.v_cfd_nose))):
            ttk.Checkbutton(b, text=txt, variable=var, command=self.cfd_preview).grid(row=0, column=i, sticky="w", padx=6)
        self.v_cfd_car = tk.StringVar()
        ttk.Label(b, text="Car body (optional)").grid(row=1, column=0, sticky="w", padx=6, pady=(6, 0))
        e = ttk.Entry(b, textvariable=self.v_cfd_car)
        e.grid(row=2, column=0, columnspan=2, sticky="we", padx=(6, 2))
        bf = ttk.Frame(b)
        bf.grid(row=2, column=2, sticky="e", padx=(0, 6))
        ttk.Button(bf, text="...", width=3, command=self.cfd_pick_car).pack(side="left")
        ttk.Button(bf, text="x", width=2, command=lambda: (self.v_cfd_car.set(""), self.cfd_preview())).pack(side="left")
        self.v_cfd_car_units = tk.StringVar()
        self._row(b, 3, "Car file units", self.v_cfd_car_units, 8, "combo", cf.CAR_UNITS,
                  tip="STEP/IGES: read in mm")
        ttk.Label(b, text="STL, OBJ, PLY are read here; STEP / IGES are meshed with gmsh inside WSL.\n"
                          "Export the car in the same coordinates as your CAD, without the parts above.",
                  style="Hint.TLabel", wraplength=360, justify="left").grid(row=4, column=0, columnspan=3,
                                                                           sticky="w", padx=6)

        b = sec("Flow")
        self.v_cfd_speed = tk.StringVar()
        self.v_cfd_rho = tk.StringVar()
        self.v_cfd_nu = tk.StringVar()
        w = self._row(b, 0, "Speed", self.v_cfd_speed, 9, cmd=self._cfd_speed_info, tip="m/s")
        self.v_cfd_speed_info = tk.StringVar()
        ttk.Label(b, textvariable=self.v_cfd_speed_info, style="Hint.TLabel").grid(row=1, column=0, columnspan=3,
                                                                                    sticky="w", padx=18)
        self._row(b, 2, "Air density", self.v_cfd_rho, 9, tip="kg/m3")
        self._row(b, 3, "Kinematic viscosity", self.v_cfd_nu, 9, tip="m2/s")
        ttk.Label(b, text="Moving ground at the flow speed, k-omega SST, steady (simpleFoam).",
                  style="Hint.TLabel").grid(row=4, column=0, columnspan=3, sticky="w", padx=6)

        b = sec("Mesh and solver")
        self.v_cfd_mesh = tk.StringVar()
        self.v_cfd_half = tk.BooleanVar()
        self.v_cfd_layers = tk.BooleanVar()
        self.v_cfd_iters = tk.StringVar()
        self.v_cfd_np = tk.StringVar()
        cb = self._row(b, 0, "Mesh", self.v_cfd_mesh, 10, "combo", cf.CFD_MESH_LEVELS, cmd=self.cfd_preview)
        tip(cb, "Coarse: quick look (a few minutes). Medium: comparisons between designs. Fine: a workstation job.")
        self._row(b, 1, "Half car (symmetry plane)", self.v_cfd_half, kind="check", cmd=self.cfd_preview)
        self._row(b, 2, "Boundary layers", self.v_cfd_layers, kind="check")
        self._row(b, 3, "Iterations", self.v_cfd_iters, 8, "spin", (50, 5000, 50))
        self._row(b, 4, "CPU cores", self.v_cfd_np, 8, "spin", (0, 128, 1), tip="0 = all")

        b = sec("Aero balance")
        self.v_cfd_wb = tk.StringVar()
        self._row(b, 0, "Wheelbase", self.v_cfd_wb, 9, tip="mm (F4: 2670-2683)")
        self.v_cfd_axle_info = tk.StringVar()
        ttk.Label(b, textvariable=self.v_cfd_axle_info, style="Hint.TLabel", wraplength=360, justify="left").grid(
            row=1, column=0, columnspan=3, sticky="w", padx=6)

        b = sec("Run")
        self.v_cfd_name = tk.StringVar()
        self.v_cfd_dir = tk.StringVar()
        self.v_cfd_distro = tk.StringVar()
        self.v_cfd_copy = tk.StringVar()
        self._row(b, 0, "Case name", self.v_cfd_name, 16)
        ttk.Label(b, text="Cases folder").grid(row=1, column=0, sticky="w", padx=6)
        ttk.Entry(b, textvariable=self.v_cfd_dir).grid(row=2, column=0, columnspan=2, sticky="we", padx=(6, 2))
        ttk.Button(b, text="...", width=3, command=lambda: self._browse_into(self.v_cfd_dir)).grid(row=2, column=2,
                                                                                                    sticky="w")
        self.cb_distro = self._row(b, 3, "WSL distro", self.v_cfd_distro, 18, "ecombo", [""])
        self._row(b, 4, "Copy back", self.v_cfd_copy, 22, "combo", cf.COPY_BACK)
        bf = ttk.Frame(b)
        bf.grid(row=5, column=0, columnspan=3, sticky="we", padx=4, pady=(6, 2))
        for i in range(2):
            bf.columnconfigure(i, weight=1)
        ttk.Button(bf, text="Check WSL / OpenFOAM", command=self.cfd_check).grid(row=0, column=0, sticky="we", padx=2)
        ttk.Button(bf, text="Install OpenFOAM in WSL...", command=self.cfd_install).grid(row=0, column=1, sticky="we",
                                                                                         padx=2)
        self.v_cfd_env = tk.StringVar(value="Press 'Check WSL / OpenFOAM' once.")
        ttk.Label(b, textvariable=self.v_cfd_env, style="Hint.TLabel", wraplength=360, justify="left").grid(
            row=6, column=0, columnspan=3, sticky="w", padx=6)

        bar = ttk.Frame(p)
        bar.grid(row=r, column=0, sticky="we", padx=6, pady=8)
        r += 1
        for i in range(3):
            bar.columnconfigure(i, weight=1)
        self.bt_cfd_run = ttk.Button(bar, text="▶  RUN CFD", style="Big.TButton", command=self.cfd_run)
        self.bt_cfd_run.grid(row=0, column=0, columnspan=2, sticky="we", padx=2)
        self.bt_cfd_stop = ttk.Button(bar, text="■  Stop", command=self.cfd_stop, state="disabled")
        self.bt_cfd_stop.grid(row=0, column=2, sticky="we", padx=2)
        ttk.Button(bar, text="Write case only", command=self.cfd_write_only).grid(row=1, column=0, sticky="we", padx=2,
                                                                                   pady=3)
        ttk.Button(bar, text="Open case folder", command=self.cfd_open_folder).grid(row=1, column=1, sticky="we", padx=2)
        ttk.Button(bar, text="Load results...", command=self.cfd_load_results).grid(row=1, column=2, sticky="we", padx=2)
        self.v_cfd_status = tk.StringVar(value="")
        ttk.Label(p, textvariable=self.v_cfd_status, font=("Segoe UI", 9, "bold"), wraplength=400,
                  justify="left").grid(row=r, column=0, sticky="w", padx=8, pady=2)
        return sf

    # =================================================================== right views
    def _build_cfd_views(self, parent):
        nb = ttk.Notebook(parent)
        self.nb_cfd = nb
        fr = ttk.Frame(nb)
        nb.add(fr, text="Setup")
        self.fig_cfd_setup = Figure(figsize=(8, 6), dpi=100)
        self.ax_cfd_side = self.fig_cfd_setup.add_subplot(211)
        self.ax_cfd_plan = self.fig_cfd_setup.add_subplot(212)
        self.fig_cfd_setup.subplots_adjust(left=0.08, right=0.98, top=0.94, bottom=0.07, hspace=0.3)
        self.cv_cfd_setup = FigureCanvasTkAgg(self.fig_cfd_setup, master=fr)
        self.cv_cfd_setup.get_tk_widget().pack(fill="both", expand=True)
        fr = ttk.Frame(nb)
        nb.add(fr, text="Residuals")
        self.fig_cfd_res = Figure(figsize=(8, 6), dpi=100)
        self.ax_cfd_res = self.fig_cfd_res.add_subplot(111)
        self.fig_cfd_res.subplots_adjust(left=0.09, right=0.98, top=0.94, bottom=0.09)
        self.cv_cfd_res = FigureCanvasTkAgg(self.fig_cfd_res, master=fr)
        self.cv_cfd_res.get_tk_widget().pack(fill="both", expand=True)
        fr = ttk.Frame(nb)
        nb.add(fr, text="Forces")
        self.fig_cfd_f = Figure(figsize=(8, 6), dpi=100)
        self.ax_cfd_down = self.fig_cfd_f.add_subplot(211)
        self.ax_cfd_drag = self.fig_cfd_f.add_subplot(212)
        self.fig_cfd_f.subplots_adjust(left=0.09, right=0.98, top=0.94, bottom=0.08, hspace=0.32)
        self.cv_cfd_f = FigureCanvasTkAgg(self.fig_cfd_f, master=fr)
        self.cv_cfd_f.get_tk_widget().pack(fill="both", expand=True)
        fr = ttk.Frame(nb)
        nb.add(fr, text="Results")
        cols = ("group", "down", "drag", "scz", "scx", "ld", "front")
        heads = ("Group", "Downforce [N]", "Drag [N]", "SCz [m2]", "SCx [m2]", "L/D", "Front axle %")
        ttk.Label(fr, text="This run (averaged over the last 15% of iterations, full car)", style="Head.TLabel").pack(
            anchor="w", padx=6, pady=(6, 2))
        self.tv_cfd = ttk.Treeview(fr, columns=cols, show="headings", height=9)
        for c, h in zip(cols, heads):
            self.tv_cfd.heading(c, text=h)
            self.tv_cfd.column(c, width=150 if c == "group" else 95, anchor="w" if c == "group" else "e")
        self.tv_cfd.pack(fill="x", padx=6)
        self.v_cfd_res_note = tk.StringVar()
        ttk.Label(fr, textvariable=self.v_cfd_res_note, style="Hint.TLabel", wraplength=900, justify="left").pack(
            anchor="w", padx=6, pady=2)
        ttk.Label(fr, text="All runs in the cases folder (cfd_history.csv) - compare your designs",
                  style="Head.TLabel").pack(anchor="w", padx=6, pady=(10, 2))
        hcols = ("time", "case", "parts", "mesh", "speed", "down", "drag", "scz", "scx", "ld", "front")
        hheads = ("Time", "Case", "Parts", "Mesh", "m/s", "Down [N]", "Drag [N]", "SCz", "SCx", "L/D", "Front %")
        self.tv_cfd_hist = ttk.Treeview(fr, columns=hcols, show="headings", height=10)
        for c, h in zip(hcols, hheads):
            self.tv_cfd_hist.heading(c, text=h)
            self.tv_cfd_hist.column(c, width=130 if c in ("time", "case", "parts") else 70,
                                    anchor="w" if c in ("time", "case", "parts", "mesh") else "e")
        self.tv_cfd_hist.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        fr = ttk.Frame(nb)
        nb.add(fr, text="Log")
        self.txt_cfd_log = tk.Text(fr, font=("Consolas", 8), wrap="none")
        sb = ttk.Scrollbar(fr, orient="vertical", command=self.txt_cfd_log.yview)
        self.txt_cfd_log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt_cfd_log.pack(fill="both", expand=True)
        return nb

    # =================================================================== settings <-> UI
    def cfd_refresh_fields(self):
        c = self.project.cfd
        self.v_cfd_front.set(c.use_front)
        self.v_cfd_rear.set(c.use_rear)
        self.v_cfd_nose.set(c.use_nose)
        self.v_cfd_car.set(c.car_file)
        self.v_cfd_car_units.set(c.car_units)
        self.v_cfd_speed.set(f"{c.speed:g}")
        self.v_cfd_rho.set(f"{c.rho:g}")
        self.v_cfd_nu.set(f"{c.nu:g}")
        self.v_cfd_mesh.set(c.mesh)
        self.v_cfd_half.set(c.half_model)
        self.v_cfd_layers.set(c.layers)
        self.v_cfd_iters.set(str(c.iterations))
        self.v_cfd_np.set(str(c.n_procs))
        self.v_cfd_wb.set(f"{c.wheelbase:g}")
        self.v_cfd_name.set(c.case_name)
        self.v_cfd_dir.set(c.base_dir or cf.default_base_dir())
        self.v_cfd_distro.set(c.wsl_distro)
        self.v_cfd_copy.set(c.copy_back)
        self._cfd_speed_info()
        self._cfd_axle_text()
        self.cfd_load_history()

    def cfd_read_ui(self):
        c = self.project.cfd
        c.use_front, c.use_rear, c.use_nose = (bool(self.v_cfd_front.get()), bool(self.v_cfd_rear.get()),
                                               bool(self.v_cfd_nose.get()))
        c.car_file = self.v_cfd_car.get().strip()
        c.car_units = self.v_cfd_car_units.get() or "mm"
        c.speed = _f(self.v_cfd_speed, "speed")
        if not 1.0 <= c.speed <= 150.0:
            raise ValueError("Speed must be between 1 and 150 m/s")
        c.rho = _f(self.v_cfd_rho, "density")
        c.nu = _f(self.v_cfd_nu, "viscosity")
        c.mesh = self.v_cfd_mesh.get() or "Coarse"
        c.half_model = bool(self.v_cfd_half.get())
        c.layers = bool(self.v_cfd_layers.get())
        c.iterations = max(10, int(_f(self.v_cfd_iters, "iterations")))
        c.n_procs = max(0, int(_f(self.v_cfd_np, "cores")))
        c.wheelbase = _f(self.v_cfd_wb, "wheelbase")
        name = self.v_cfd_name.get().strip() or "run01"
        c.case_name = cf._safe(name)
        c.base_dir = self.v_cfd_dir.get().strip()
        c.wsl_distro = self.v_cfd_distro.get().strip()
        c.copy_back = self.v_cfd_copy.get() or cf.COPY_BACK[0]

    def _cfd_speed_info(self):
        try:
            v = float(self.v_cfd_speed.get())
            q = 0.5 * float(self.v_cfd_rho.get() or 1.205) * v * v
            self.v_cfd_speed_info.set(f"= {v * 3.6:.0f} km/h = {v * 2.23694:.0f} mph   (dynamic pressure q = {q:.0f} Pa)")
        except ValueError:
            self.v_cfd_speed_info.set("")

    def _cfd_axle_text(self):
        P = self.project
        if P.rear.relative_to_rear():
            s = P.rear.settings
            self.v_cfd_axle_info.set(f"Rear axle from the rear wing placement: X = {s.rear_axle_x:.1f} mm (car CAD); "
                                     f"front axle = rear axle - wheelbase. Balance = front axle share of the downforce.")
        else:
            self.v_cfd_axle_info.set("Balance needs the rear axle: Rear wing > Export > Placement 'Relative to rear "
                                     "axle'. Without it the balance column stays empty.")

    def cfd_load_history(self):
        tv = self.tv_cfd_hist
        tv.delete(*tv.get_children())
        base = self.v_cfd_dir.get().strip() or cf.default_base_dir()
        for row in reversed(cf.read_history(base)[-200:]):
            tv.insert("", "end", values=(row.get("time", ""), row.get("case", ""), row.get("parts", ""),
                                         row.get("mesh", ""), row.get("speed_ms", ""), row.get("downforce_N", ""),
                                         row.get("drag_N", ""), row.get("SCz_m2", ""), row.get("SCx_m2", ""),
                                         row.get("L_over_D", ""), row.get("front_pct", "")))

    # =================================================================== preview
    def cfd_preview(self):
        """Side and plan view of what will be meshed (the parts in the CFD frame, metres)."""
        try:
            self.cfd_read_ui()
        except Exception:  # noqa
            pass
        P = self.project
        c = P.cfd
        fr = cf.cfd_frame(P)
        axs, axp = self.ax_cfd_side, self.ax_cfd_plan
        axs.clear()
        axp.clear()
        pts = []
        colors = {"front": "#1f77b4", "rear": "#d62728", "nose": "#5b6abf"}
        try:
            for key, use in (("front", c.use_front), ("rear", c.use_rear), ("nose", c.use_nose)):
                if not use:
                    continue
                mdl = P.part(key)
                if key == "nose":
                    if mdl.validity():
                        continue
                    G = mdl.to_car(mdl.grid(n_x=24).reshape(-1, 3))
                    Q = cf.to_cfd(G, fr)
                    axs.plot(Q[:, 0], Q[:, 2], ".", ms=1, color=colors[key])
                    axp.plot(Q[:, 0], Q[:, 1], ".", ms=1, color=colors[key])
                    pts.append(Q)
                else:
                    yc = mdl.to_car(np.array([[0.0, 0.0, 0.0]]))[0][1]
                    sts = mdl.stations_sorted()
                    for st in sts:
                        for ei in range(mdl.n_elem()):
                            Q = cf.to_cfd(mdl.to_car(mdl.section_points3d(ei, st.sections[ei], st.y)), fr)
                            axs.plot(Q[:, 0], Q[:, 2], lw=0.7, color=colors[key])
                            pts.append(Q)
                    for ei in range(mdl.n_elem()):       # planform outline, both sides
                        le = np.array([mdl.chord_point3d(st.sections[ei], 0.0, st.y) for st in sts])
                        te = np.array([mdl.chord_point3d(st.sections[ei], 1.0, st.y) for st in sts])
                        Q = cf.to_cfd(mdl.to_car(np.vstack([le, te[::-1], le[:1]])), fr)
                        for sg in (1, -1):
                            axp.plot(Q[:, 0], sg * Q[:, 1], lw=1.0, color=colors[key])
                        pts.append(Q * [1, -1, 1])
                    if mdl.endplate.enabled:
                        ol = mdl.endplate_outline(spacing=8)
                        yi, yo = mdl.endplate_faces_at(ol[:, 0], ol[:, 1])
                        Q = cf.to_cfd(mdl.to_car(np.column_stack([ol[:, 0], yo, ol[:, 1]])), fr)
                        axs.plot(Q[:, 0], Q[:, 2], lw=0.6, ls="--", color=colors[key])
                        for sg in (1, -1):
                            axp.plot(Q[:, 0], sg * Q[:, 1], ".", ms=1, color=colors[key])
                        pts.append(Q)
        except Exception as ex:  # noqa
            axs.text(0.5, 0.5, f"Preview error: {ex}", transform=axs.transAxes, ha="center", color="#c00")
        if c.car_file:
            ext = os.path.splitext(c.car_file)[1].lower()
            if ext in cf.CAR_EXTS_DIRECT and os.path.isfile(c.car_file):
                try:
                    if getattr(self, "_cfd_car_cache", (None,))[0] != (c.car_file, c.car_units, os.path.getmtime(c.car_file)):
                        V, F = cf.read_mesh_file(c.car_file)
                        k = {"mm": 1.0, "m": 1000.0, "inch": 25.4}[c.car_units]
                        V = V * k
                        sel = V[np.random.default_rng(1).choice(len(V), size=min(len(V), 20000), replace=False)]
                        self._cfd_car_cache = ((c.car_file, c.car_units, os.path.getmtime(c.car_file)), sel)
                    Q = cf.to_cfd(self._cfd_car_cache[1], fr)
                    axs.plot(Q[:, 0], Q[:, 2], ".", ms=0.6, color="0.45")
                    axp.plot(Q[:, 0], Q[:, 1], ".", ms=0.6, color="0.45")
                    pts.append(Q)
                except Exception as ex:  # noqa
                    axs.text(0.02, 0.9, f"car file: {ex}", transform=axs.transAxes, color="#c00", fontsize=8)
            else:
                axs.text(0.02, 0.92, "car body: meshed in WSL (gmsh) - not shown here", transform=axs.transAxes,
                         fontsize=8, color="0.4")
        axs.axhline(0, color="k", lw=1.2)
        axp.axhline(0, color="k", lw=0.8, ls="-.")
        if c.half_model:
            axp.axhspan(-10, 0, color="0.85", alpha=0.6, lw=0)
            axp.text(0.01, 0.03, "half car: only y > 0 is meshed (symmetry plane)", transform=axp.transAxes,
                     fontsize=7, color="0.35")
        ax = cf.axles_cfd(P, c)
        if ax:
            for x, lab in ((ax["front_x"], "front axle"), (ax["rear_x"], "rear axle")):
                axs.axvline(x, color="#2a9d8f", lw=0.8, ls="--")
                axs.text(x, 0.02, " " + lab, color="#2a9d8f", fontsize=7, rotation=90, va="bottom")
        if pts:
            A = np.vstack(pts)
            lo, hi = A.min(0), A.max(0)
            pad = 0.15 * max(hi[0] - lo[0], 0.3)
            axs.set_xlim(lo[0] - pad, hi[0] + pad)
            axs.set_ylim(-0.05, hi[2] + pad)
            axp.set_xlim(lo[0] - pad, hi[0] + pad)
            axp.set_ylim(-max(abs(lo[1]), abs(hi[1])) - pad, max(abs(lo[1]), abs(hi[1])) + pad)
        for a, t, yl in ((axs, "Side (CFD frame: x = flow, z = up, ground at 0)", "z [m]"),
                         (axp, "Plan", "y [m]")):
            a.set_aspect("equal", adjustable="datalim")
            a.grid(True, alpha=0.3)
            a.set_title(t, fontsize=9)
            a.set_ylabel(yl)
        axp.set_xlabel("x [m]")
        self.cv_cfd_setup.draw_idle()
        self._cfd_axle_text()

    # =================================================================== actions
    def cfd_pick_car(self):
        p = filedialog.askopenfilename(title="Car body",
                                       filetypes=[("CAD / mesh", "*.stl *.obj *.ply *.step *.stp *.iges *.igs"),
                                                  ("All", "*.*")])
        if p:
            self.v_cfd_car.set(p)
            self.cfd_preview()

    def cfd_check(self):
        self.v_cfd_env.set("Checking WSL ...")
        distro = self.v_cfd_distro.get().strip()

        def work():
            return cf.list_distros(), cf.probe(distro)

        def done(res, err):
            if err:
                self.v_cfd_env.set(f"Check failed: {err}")
                return
            distros, info = res
            if distros:
                self.cb_distro["values"] = [""] + distros
            if "error" in info:
                msg = info["error"]
                if "not installed" in msg:
                    msg += " - press 'Install OpenFOAM in WSL' (it offers to install WSL first)."
                self.v_cfd_env.set("WSL: " + msg)
                return
            of = info.get("openfoam", "none")
            parts = [f"WSL {info.get('distro', '?')}", f"OpenFOAM {of}",
                     f"gmsh {'yes' if info.get('gmsh', 'none') != 'none' else 'no'}",
                     f"{info.get('cores', '?')} cores", f"{info.get('mem_gb', '?')} GB"]
            txt = " | ".join(parts)
            if of == "none":
                txt += "\nOpenFOAM is missing - press 'Install OpenFOAM in WSL'."
            elif info.get("ubuntu_build") == "yes":
                txt += ("\nThis is Ubuntu's own OpenFOAM build: it meshes and solves but cannot compute forces. "
                        "Install the openfoam.com build (button above).")
            self.v_cfd_env.set(txt)
        self._run_bg(work, done, poll_ms=200)

    def cfd_install(self):
        if cf.is_windows() and not cf.wsl_exe():
            if messagebox.askyesno(self.APP, "WSL is not installed on this PC.\n\nInstall WSL with Ubuntu now? Windows "
                                             "asks for administrator permission, and you usually need to restart "
                                             "and finish the Ubuntu setup (user name + password) afterwards."):
                cf.install_wsl_elevated()
            return
        if messagebox.askyesno(self.APP, "Open a WSL window that installs OpenFOAM (openfoam.com build) and gmsh?\n\n"
                                         "It asks for your Linux password and downloads about 400 MB."):
            try:
                cf.open_install_console(self.v_cfd_distro.get().strip())
            except Exception as ex:  # noqa
                messagebox.showerror(self.APP, f"Could not start WSL:\n{ex}")

    def _cfd_write(self, log):
        self.cfd_read_ui()
        case, spec, notes = cf.write_case(self.project, self.project.cfd, log=log)
        return case, spec, notes

    def cfd_write_only(self):
        self._cfd_log_clear()
        try:
            case, spec, notes = self._cfd_write(self._cfd_log)
        except Exception as ex:  # noqa
            messagebox.showerror(self.APP, f"Could not write the case:\n{ex}")
            traceback.print_exc()
            return
        self.cfd_case, self.cfd_spec = case, spec
        for n in notes:
            self._cfd_log("NOTE: " + n)
        mi = spec.get("mesh_info")
        if mi:
            self._cfd_log(f"Domain {mi['cells']} base cells of {mi['h0'] * 1000:.0f} mm, surface levels {mi['levels']}")
        self.v_cfd_status.set(f"Case written: {case}")
        self.set_status(f"CFD case written to {case}")

    def cfd_run(self):
        if self.cfd_runner and self.cfd_runner.running():
            return
        if cf.is_windows() and not cf.wsl_exe():
            messagebox.showerror(self.APP, "WSL is not installed. Press 'Install OpenFOAM in WSL' first.")
            return
        self._cfd_log_clear()
        try:
            case, spec, notes = self._cfd_write(self._cfd_log)
        except Exception as ex:  # noqa
            messagebox.showerror(self.APP, f"Could not write the case:\n{ex}")
            traceback.print_exc()
            return
        if notes and not messagebox.askokcancel(self.APP, "Before running, note:\n\n- " + "\n- ".join(notes) +
                                                "\n\nRun anyway?"):
            return
        self.cfd_case, self.cfd_spec = case, spec
        c = self.project.cfd
        self.cfd_parser = cf.LogParser()
        self.cfd_runner = cf.Runner(case, c.wsl_distro, c.n_procs, c.copy_back == cf.COPY_BACK[1])
        try:
            self.cfd_runner.start()
        except Exception as ex:  # noqa
            messagebox.showerror(self.APP, f"Could not start WSL:\n{ex}")
            return
        self._cfd_t0 = time.time()
        self._cfd_last_plot = 0.0
        self.bt_cfd_run.configure(state="disabled")
        self.bt_cfd_stop.configure(state="normal")
        self.v_cfd_status.set("Starting ...")
        self.nb_cfd.select(1)
        self.after(300, self._cfd_poll)

    def _cfd_poll(self):
        r, prs = self.cfd_runner, self.cfd_parser
        if r is None:
            return
        finished = False
        n = 0
        while n < 4000:
            try:
                ln = r.q.get_nowait()
            except Exception:  # noqa
                break
            if ln is None:
                finished = True
                break
            prs.feed(ln)
            n += 1
            if not ln.startswith(("smoothSolver", "GAMG", "DILUPBiCG", "DICPCG", "time step", "ExecutionTime",
                                  "    ", "        ")) or ln.startswith("FWD"):
                self._cfd_log(ln)
        el = time.time() - self._cfd_t0
        it = f"  iteration {prs.iter}" if prs.iter else ""
        self.v_cfd_status.set(f"{prs.step or 'working'}{it}   ({el / 60:.1f} min)")
        if time.time() - self._cfd_last_plot > 2.0 or finished:
            self._cfd_last_plot = time.time()
            self.cfd_plot_live()
        if finished:
            self._cfd_finished()
        else:
            self.after(400, self._cfd_poll)

    def _cfd_finished(self):
        prs = self.cfd_parser
        prs._flush_fo()
        self.bt_cfd_run.configure(state="normal")
        self.bt_cfd_stop.configure(state="disabled")
        el = (time.time() - self._cfd_t0) / 60
        if prs.errors:
            self.v_cfd_status.set("Stopped with an error: " + prs.errors[-1])
            messagebox.showerror(self.APP, "The CFD run stopped:\n\n" + "\n".join(prs.errors[-4:]) +
                                 "\n\nSee the Log tab (the full logs are in the case folder).")
            return
        if not prs.done:
            self.v_cfd_status.set(f"Stopped after {el:.1f} min (iteration {prs.iter})")
        self.cfd_show_results()
        if prs.done:
            self.v_cfd_status.set(f"Done in {el:.1f} min - {prs.iter} iterations")
            self.nb_cfd.select(3)

    def cfd_show_results(self):
        prs, spec = self.cfd_parser, self.cfd_spec
        tv = self.tv_cfd
        tv.delete(*tv.get_children())
        if not prs or not spec:
            return
        rows = cf.summarize(prs, spec)
        if rows:
            cf.write_results(self.cfd_case, spec, rows, prs)
        for rw in rows:
            fp = "" if rw["front_pct"] is None else f"{rw['front_pct']:.1f}"
            tv.insert("", "end", values=(rw["name"], f"{rw['downforce_N']:.1f}", f"{rw['drag_N']:.1f}",
                                         f"{rw['SCz_m2']:.4f}", f"{rw['SCx_m2']:.4f}", f"{rw['LD']:.2f}", fp))
        notes = []
        if not rows:
            notes.append("No forces in this run." + (" " + " ".join(prs.warnings) if prs.warnings else ""))
        else:
            tot = next((r_ for r_ in rows if r_["name"] == "total"), None)
            if tot and tot["unsteady_pct"] > 3:
                notes.append(f"The downforce still moves by about {tot['unsteady_pct']:.0f}% over the last iterations - "
                             f"run more iterations (or a finer mesh) before trusting small differences.")
            notes.append(f"Speed {spec['speed']:g} m/s, q = {spec['q']:.0f} Pa. "
                         + ("Half car: forces doubled. " if spec.get("half") else "")
                         + "SCz = downforce / q, SCx = drag / q. Front axle % = share of the downforce on the "
                           "front axle (from the pitch moment about the rear axle).")
        self.v_cfd_res_note.set("\n".join(notes))
        self.cfd_load_history()

    def cfd_plot_live(self):
        prs = self.cfd_parser
        if not prs:
            return
        ax = self.ax_cfd_res
        ax.clear()
        for f, h in sorted(prs.res.items()):
            if not h:
                continue
            a = np.array(h)
            ax.semilogy(a[:, 0], a[:, 1], lw=1.0, label=f, color=RES_COLORS.get(f))
        ax.grid(True, which="both", alpha=0.3)
        ax.set_xlabel("iteration")
        ax.set_title("Initial residuals", fontsize=10)
        if prs.res:
            ax.legend(fontsize=8, loc="upper right")
        self.cv_cfd_res.draw_idle()
        f = 2.0 if (self.cfd_spec or {}).get("half", True) else 1.0
        for axx, comp, sign, title in ((self.ax_cfd_down, 2, -1.0, "Downforce [N] (full car)"),
                                       (self.ax_cfd_drag, 0, 1.0, "Drag [N] (full car)")):
            axx.clear()
            for name, hist in sorted(prs.forces.items()):
                if not hist or (name != "total" and name not in ("frontWing", "rearWing", "nose", "car")):
                    continue
                its = sorted(hist)
                vals = [sign * hist[i][0][comp] * f for i in its]
                axx.plot(its, vals, lw=1.6 if name == "total" else 1.0, label=name)
            axx.grid(True, alpha=0.3)
            axx.set_title(title, fontsize=9)
            if prs.forces:
                axx.legend(fontsize=7, loc="best")
        self.ax_cfd_drag.set_xlabel("iteration")
        self.cv_cfd_f.draw_idle()

    def cfd_stop(self):
        r = self.cfd_runner
        if not r or not r.running():
            return
        if prs := self.cfd_parser:
            solving = prs.step.startswith("simpleFoam")
        else:
            solving = False
        if solving:
            ans = messagebox.askyesnocancel(self.APP, "Stop the run?\n\nYes = finish this iteration, write the results "
                                                      "and compute the forces.\nNo = kill it at once.")
            if ans is None:
                return
            if ans:
                self.v_cfd_status.set("Stopping after this iteration ...")
                self._run_bg(r.stop_gracefully, lambda res, err: None)
                return
        elif not messagebox.askyesno(self.APP, "Kill the run now?"):
            return
        self._run_bg(r.kill, lambda res, err: None)

    def cfd_open_folder(self):
        d = self.cfd_case or os.path.join(self.v_cfd_dir.get().strip() or cf.default_base_dir(),
                                          cf._safe(self.v_cfd_name.get() or "run01"))
        if not os.path.isdir(d):
            d = self.v_cfd_dir.get().strip() or cf.default_base_dir()
        os.makedirs(d, exist_ok=True)
        self._open_path(d)

    def cfd_load_results(self):
        d = filedialog.askdirectory(title="Open a CFD case folder",
                                    initialdir=self.v_cfd_dir.get().strip() or cf.default_base_dir())
        if not d:
            return
        try:
            spec = json.load(open(os.path.join(d, "fwd_case.json"), encoding="utf-8"))
            logp = None
            for nm in ("log.run", "log.simpleFoam"):
                if os.path.isfile(os.path.join(d, nm)):
                    logp = os.path.join(d, nm)
                    break
            if not logp:
                raise ValueError("No log.run / log.simpleFoam in that folder - the case has not been run yet")
            self.cfd_parser = cf.parse_log_file(logp)
            self.cfd_spec, self.cfd_case = spec, d
        except Exception as ex:  # noqa
            messagebox.showerror(self.APP, f"Could not load the results:\n{ex}")
            return
        self.cfd_plot_live()
        self.cfd_show_results()
        self.nb_cfd.select(3)
        self.v_cfd_status.set(f"Loaded {os.path.basename(d)} ({self.cfd_parser.iter} iterations)")

    def _cfd_log_clear(self):
        self.txt_cfd_log.delete("1.0", "end")

    def _cfd_log(self, ln):
        t = self.txt_cfd_log
        t.insert("end", ln + "\n")
        if int(t.index("end-1c").split(".")[0]) > 6000:
            t.delete("1.0", "1000.0")
        t.see("end")
