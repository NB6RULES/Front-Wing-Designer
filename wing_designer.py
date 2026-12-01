"""
Front Wing Designer
===================
Multi-element front wing point-cloud generator for SolidWorks
(Insert > Curve > Curve Through XYZ Points).

Run:   python wing_designer.py
Build: see build_exe.bat  (PyInstaller -> FrontWingDesigner.exe)
"""

from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
import traceback
import webbrowser

import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.path import Path as MplPath
from mpl_toolkits.mplot3d.art3d import Poly3DCollection  # noqa: F401 (registers 3d)
from mpl_toolkits.mplot3d import proj3d

for _k in list(matplotlib.rcParams.keys()):
    if _k.startswith("keymap."):
        matplotlib.rcParams[_k] = []

from wing_core import (WingModel, ElementDef, Section, Station, PRESETS, COMMON_NACA, COMMON_NACA5,
                       AIRFOIL_KINDS, airfoil_label, PATH_REFS,
                       PATH_TYPES, SIDES, PLACE_MODES, CAR_X_DIRS, EP_SHAPES, EP_SECTIONS, EP_PLAN_PRESETS, PIVOTS, PIVOT_FRAC, VERSION, parse_dat,
                       min_dist, loops_intersect, solidworks_guide, natural_cubic)
import updater
from ai_panel import AIPanel, IMAGE_EXT
import ai_assistant

try:  # native drag & drop (tkdnd); the app still works without it
    from tkinterdnd2 import TkinterDnD, DND_FILES
    HAS_DND = True
except Exception:  # noqa
    HAS_DND = False

APP = "Front Wing Designer"
COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#8c564b", "#e377c2"]


def color(i):
    return COLORS[i % len(COLORS)]


# --------------------------------------------------------------------------
# Small widgets
# --------------------------------------------------------------------------
class ScrollFrame(ttk.Frame):
    """Vertically scrollable frame (mouse wheel works while hovering)."""

    def __init__(self, parent, **kw):
        super().__init__(parent, **kw)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y")
        self.bind("<Enter>", self._bind_wheel)
        self.bind("<Leave>", self._unbind_wheel)

    def _bind_wheel(self, _):
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)
        self.canvas.bind_all("<Button-4>", lambda e: self.canvas.yview_scroll(-2, "units"))
        self.canvas.bind_all("<Button-5>", lambda e: self.canvas.yview_scroll(2, "units"))

    def _unbind_wheel(self, _):
        self.canvas.unbind_all("<MouseWheel>")
        self.canvas.unbind_all("<Button-4>")
        self.canvas.unbind_all("<Button-5>")

    def _on_wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120) * 2, "units")


def fnum(var, what):
    try:
        return float(str(var.get()).strip())
    except ValueError:
        raise ValueError(f"'{what}' must be a number (got '{var.get()}')")


def fmt(v, d=2):
    return f"{v:.{d}f}"


# --------------------------------------------------------------------------
# Main application
# --------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP} v{VERSION}")
        self._set_app_icon()
        self.geometry("1500x900")
        self.minsize(1100, 700)

        self.model = WingModel()
        self.cur_station: Station = self.model.mid()
        self.sel_elem = 0
        self._drag = None
        self._undo: list[str] = []
        self._redo: list[str] = []
        self._last_undo_tag = None
        self._last_undo_time = 0.0
        self._fit_side = True
        self._dirty3d = True
        self._project_path = None

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Head.TLabel", font=("Segoe UI", 10, "bold"))
        style.configure("Small.TLabel", font=("Segoe UI", 8))
        style.configure("Accent.TButton", font=("Segoe UI", 9, "bold"))

        self._build_menu()
        self._build_layout()
        self.refresh_all(fit=True)
        self.bind_all("<Control-z>", lambda e: self.undo())
        self.bind_all("<Control-y>", lambda e: self.redo())
        self.bind_all("<Control-s>", lambda e: self.save_project())
        self.bind_all("<Control-o>", lambda e: self.open_project())
        self.bind_all("<Control-e>", lambda e: self.do_export())
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._setup_drag_drop()
        # ---- updates
        self._upd_busy = False
        updater.cleanup_old()
        if self._upd_cfg.get("auto_check", True):
            self.after(2500, lambda: self.check_updates(silent=True))

    def _set_app_icon(self):
        """Window / taskbar icon (embedded PNGs - also used by every dialog window)."""
        try:
            import icon_data
            self._icons = [tk.PhotoImage(data=icon_data.ICONS[s]) for s in sorted(icon_data.ICONS, reverse=True)]
            self.iconphoto(True, *self._icons)
        except Exception as ex:  # noqa
            print("icon not set:", ex)

    # ================================================================ menu
    def _build_menu(self):
        self._upd_cfg = updater.load_config()
        self.v_auto_upd = tk.BooleanVar(value=bool(self._upd_cfg.get("auto_check", True)))
        mb = tk.Menu(self)
        fm = tk.Menu(mb, tearoff=0)
        fm.add_command(label="New from preset...", command=self.new_from_preset)
        fm.add_command(label="Open project...  (Ctrl+O)", command=self.open_project)
        fm.add_command(label="Save project  (Ctrl+S)", command=self.save_project)
        fm.add_command(label="Save project as...", command=lambda: self.save_project(as_new=True))
        fm.add_separator()
        fm.add_command(label="Export point clouds  (Ctrl+E)", command=self.do_export)
        fm.add_separator()
        fm.add_command(label="Exit", command=self._on_close)
        mb.add_cascade(label="File", menu=fm)
        em = tk.Menu(mb, tearoff=0)
        em.add_command(label="Undo  (Ctrl+Z)", command=self.undo)
        em.add_command(label="Redo  (Ctrl+Y)", command=self.redo)
        mb.add_cascade(label="Edit", menu=em)
        am = tk.Menu(mb, tearoff=0)
        am.add_command(label="AI designer", command=lambda: self.nb_left.select(self.ai_panel))
        am.add_command(label="Open AI history folder", command=lambda: self.ai_panel.open_history())
        am.add_command(label="Forget saved API keys", command=self.forget_ai_keys)
        mb.add_cascade(label="AI", menu=am)
        hm = tk.Menu(mb, tearoff=0)
        hm.add_command(label="Mouse & keyboard controls", command=self.show_controls)
        hm.add_command(label="SolidWorks import steps", command=self.show_sw_help)
        hm.add_separator()
        hm.add_command(label="Check for updates...", command=lambda: self.check_updates(silent=False))
        hm.add_checkbutton(label="Check for updates at startup", variable=self.v_auto_upd,
                           command=self._toggle_auto_upd)
        hm.add_command(label="Open GitHub page", command=lambda: webbrowser.open(
            f"https://github.com/{updater.REPO}"))
        hm.add_separator()
        hm.add_command(label="About", command=lambda: messagebox.showinfo(
            APP, f"{APP} v{VERSION}\nMulti-element front wing point-cloud generator\n"
                 f"for SolidWorks Curve Through XYZ Points.\n\ngithub.com/{updater.REPO}"))
        mb.add_cascade(label="Help", menu=hm)
        self.config(menu=mb)

    # ================================================================ layout
    def _build_layout(self):
        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)
        left = ttk.Frame(pw, width=470)
        right = ttk.Frame(pw)
        pw.add(left, weight=0)
        pw.add(right, weight=1)

        self.nb_left = ttk.Notebook(left)
        self.nb_left.pack(fill="both", expand=True)
        self.ai_panel = AIPanel(self.nb_left, self)
        self.nb_left.add(self.ai_panel, text="AI")
        self._tab_wing()
        self._tab_planes()
        self._tab_section()
        self._tab_endplate()
        self._tab_path()
        self._tab_export()

        self.nb_view = ttk.Notebook(right)
        self.nb_view.pack(fill="both", expand=True)
        self._view_side()
        self._view_3d()
        self._view_plan()
        self.nb_view.bind("<<NotebookTabChanged>>", lambda e: self._on_view_tab())

        self.status = tk.StringVar(value="Ready")
        sb = ttk.Frame(self, relief="sunken")
        sb.pack(fill="x", side="bottom")
        ttk.Label(sb, textvariable=self.status, anchor="w").pack(side="left", fill="x", expand=True, padx=4)
        self.mouse_var = tk.StringVar(value="")
        ttk.Label(sb, textvariable=self.mouse_var, width=36, anchor="e").pack(side="right", padx=4)

    # --- helpers for forms
    def _row(self, parent, r, label, var, width=12, kind="entry", values=None, cmd=None, tip=None):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", padx=(6, 4), pady=2)
        if kind == "entry":
            w = ttk.Entry(parent, textvariable=var, width=width)
            if cmd:
                w.bind("<Return>", lambda e: cmd())
        elif kind == "combo":
            w = ttk.Combobox(parent, textvariable=var, values=values or [], width=width, state="readonly")
            if cmd:
                w.bind("<<ComboboxSelected>>", lambda e: cmd())
        elif kind == "ecombo":
            w = ttk.Combobox(parent, textvariable=var, values=values or [], width=width)
            if cmd:
                w.bind("<<ComboboxSelected>>", lambda e: cmd())
                w.bind("<Return>", lambda e: cmd())
        elif kind == "check":
            w = ttk.Checkbutton(parent, variable=var, command=cmd)
        elif kind == "spin":
            w = ttk.Spinbox(parent, textvariable=var, from_=values[0], to=values[1], width=width,
                            increment=values[2] if len(values) > 2 else 1)
            if cmd:
                w.bind("<Return>", lambda e: cmd())
        w.grid(row=r, column=1, columnspan=1 if tip else 2, sticky="we", padx=(0, 6), pady=2)
        if tip:
            ttk.Label(parent, text=tip, style="Small.TLabel", foreground="#666").grid(
                row=r, column=2, sticky="w", padx=(0, 4))
        return w

    def _lf(self, parent, text, r):
        f = ttk.LabelFrame(parent, text=text)
        f.grid(row=r, column=0, sticky="we", padx=6, pady=5)
        f.columnconfigure(1, weight=1)
        return f

    # ================================================================ tab: wing
    def _tab_wing(self):
        sf = ScrollFrame(self.nb_left)
        self.nb_left.add(sf, text="Wing")
        p = sf.inner
        p.columnconfigure(0, weight=1)

        f = self._lf(p, "Wing type", 0)
        self.v_preset = tk.StringVar(value=PRESETS[1])
        self._row(f, 0, "Preset", self.v_preset, 28, "combo", PRESETS)
        ttk.Button(f, text="Load preset (replaces current wing)", command=self.apply_preset).grid(
            row=1, column=0, columnspan=3, sticky="we", padx=6, pady=3)

        f = self._lf(p, "General", 1)
        self.v_wname = tk.StringVar()
        self.v_npts = tk.StringVar()
        self.v_side = tk.StringVar()
        self.v_minclr = tk.StringVar()
        self._row(f, 0, "Wing name", self.v_wname, 20, cmd=self.apply_general)
        self._row(f, 1, "Points per surface", self.v_npts, 8, "spin", (30, 400, 10), cmd=self.apply_general,
                  tip="x2 per profile")
        self._row(f, 2, "Side", self.v_side, 12, "combo", SIDES, cmd=self.apply_general)
        self._row(f, 3, "Min ground clearance", self.v_minclr, 8, cmd=self.apply_general, tip="mm (NCR: 40)")
        ttk.Button(f, text="Apply", command=self.apply_general).grid(row=4, column=0, columnspan=3,
                                                                    sticky="we", padx=6, pady=3)

        f = self._lf(p, "Elements (front to rear)", 2)
        self.tree_el = ttk.Treeview(f, columns=("name", "foil", "inv", "te"), show="headings", height=5)
        for c, t, w in (("name", "Name", 70), ("foil", "Aerofoil", 170), ("inv", "Inverted", 60),
                        ("te", "TE t [mm]", 60)):
            self.tree_el.heading(c, text=t)
            self.tree_el.column(c, width=w, anchor="w")
        self.tree_el.grid(row=0, column=0, columnspan=3, sticky="we", padx=6, pady=3)
        self.tree_el.bind("<<TreeviewSelect>>", self._on_tree_el)
        bf = ttk.Frame(f)
        bf.grid(row=1, column=0, columnspan=3, sticky="we", padx=6)
        ttk.Button(bf, text="Add element (behind last)", command=self.add_element).pack(side="left", fill="x",
                                                                                     expand=True)
        ttk.Button(bf, text="Remove selected", command=self.remove_element).pack(side="left", fill="x",
                                                                               expand=True)

        f = self._lf(p, "Selected element aerofoil", 3)
        self.v_el_name = tk.StringVar()
        self.v_el_kind = tk.StringVar()
        self.v_el_code = tk.StringVar()
        self.v_el_inv = tk.BooleanVar()
        self.v_el_te = tk.StringVar()
        self.v_el_dat = tk.StringVar(value="(none)")
        self.v_el_cmt = tk.StringVar()
        self.v_el_cmc = tk.StringVar()
        self.v_el_kte = tk.StringVar()
        self._row(f, 0, "Name", self.v_el_name, 16, cmd=self.apply_element)
        self._row(f, 1, "Aerofoil type", self.v_el_kind, 16, "combo", AIRFOIL_KINDS, cmd=self._on_kind)
        self.cb_el_code = self._row(f, 2, "NACA code", self.v_el_code, 16, "ecombo", COMMON_NACA,
                                    cmd=self.apply_element, tip="4 or 5 digits")
        self._row(f, 3, "Max thickness", self.v_el_cmt, 8, cmd=self.apply_element, tip="% chord (J / K-T)")
        self._row(f, 4, "Max camber", self.v_el_cmc, 8, cmd=self.apply_element, tip="% chord (J / K-T)")
        self._row(f, 5, "K-T trailing edge angle", self.v_el_kte, 8, cmd=self.apply_element, tip="deg (K-T only)")
        ttk.Button(f, text="Import .dat (airfoiltools / UIUC)...", command=self.import_dat).grid(
            row=6, column=0, columnspan=2, sticky="we", padx=6, pady=2)
        ttk.Label(f, textvariable=self.v_el_dat, style="Small.TLabel").grid(row=6, column=2, sticky="w")
        self._row(f, 7, "Inverted (downforce)", self.v_el_inv, kind="check")
        self._row(f, 8, "Trailing edge thickness", self.v_el_te, 8, cmd=self.apply_element, tip="mm, 0 = sharp")
        ttk.Button(f, text="Apply to element", style="Accent.TButton", command=self.apply_element).grid(
            row=9, column=0, columnspan=3, sticky="we", padx=6, pady=4)
        ttk.Label(f, text="NACA 4-digit: MPTT (e.g. 6412)   NACA 5-digit: LPQTT (e.g. 23012, Q=1 reflex)\n"
                          "Joukowski: cusped TE, set thickness + camber\n"
                          "Karman-Trefftz: Joukowski with a finite TE angle",
                  style="Small.TLabel", foreground="#555", wraplength=360).grid(row=10, column=0, columnspan=3,
                                                                                sticky="w", padx=6)
        ttk.Label(p, text="Tip: the chord, angle and position of each element are set per plane\n"
                          "in the 'Section' tab or by dragging in the Side profile view.",
                  style="Small.TLabel", foreground="#555").grid(row=4, column=0, sticky="w", padx=8, pady=6)

    # ================================================================ tab: planes
    def _tab_planes(self):
        sf = ScrollFrame(self.nb_left)
        self.nb_left.add(sf, text="Planes")
        p = sf.inner
        p.columnconfigure(0, weight=1)

        f = self._lf(p, "Profile planes (spanwise stations)", 0)
        self.tree_st = ttk.Treeview(f, columns=("name", "role", "y"), show="headings", height=7)
        for c, t, w in (("name", "Name", 130), ("role", "Role", 120), ("y", "Y [mm]", 70)):
            self.tree_st.heading(c, text=t)
            self.tree_st.column(c, width=w, anchor="w")
        self.tree_st.grid(row=0, column=0, columnspan=3, sticky="we", padx=6, pady=3)
        self.tree_st.bind("<<TreeviewSelect>>", self._on_tree_st)
        self.v_st_name = tk.StringVar()
        self.v_st_y = tk.StringVar()
        self._row(f, 1, "Name", self.v_st_name, 16, cmd=self.apply_station)
        self._row(f, 2, "Distance from centreline", self.v_st_y, 10, cmd=self.apply_station, tip="mm (unsigned)")
        ttk.Button(f, text="Apply name / Y", command=self.apply_station).grid(
            row=3, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        bf = ttk.Frame(f)
        bf.grid(row=4, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        ttk.Button(bf, text="Add plane midway after selected", command=self.add_station_mid).pack(
            side="left", fill="x", expand=True)
        ttk.Button(bf, text="Add plane at Y...", command=self.add_station_at).pack(side="left", fill="x",
                                                                                  expand=True)
        bf2 = ttk.Frame(f)
        bf2.grid(row=5, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        ttk.Button(bf2, text="Delete selected plane", command=self.delete_station).pack(side="left", fill="x",
                                                                                      expand=True)
        ttk.Button(bf2, text="Re-interpolate planes", command=self.reinterp).pack(
            side="left", fill="x", expand=True)
        ttk.Label(f, text="Midplane = profile at the inboard end (centreline by default).\n"
                          "Endplate plane = profile next to the endplate.\n"
                          "New planes copy the interpolated shape at their Y.",
                  style="Small.TLabel", foreground="#555").grid(row=6, column=0, columnspan=3, sticky="w",
                                                                padx=6, pady=3)

        f = self._lf(p, "Offset the midplane profile", 1)
        self.v_off_dx = tk.StringVar(value="0")
        self.v_off_dz = tk.StringVar(value="0")
        self.v_off_da = tk.StringVar(value="0")
        self.v_off_dy = tk.StringVar(value="0")
        self._row(f, 0, "dX (rearward)", self.v_off_dx, 8, tip="mm")
        self._row(f, 1, "dZ (up)", self.v_off_dz, 8, tip="mm")
        self._row(f, 2, "d angle (all elements)", self.v_off_da, 8, tip="deg, about LE")
        self._row(f, 3, "dY (move plane outboard)", self.v_off_dy, 8, tip="mm")
        ttk.Button(f, text="Apply offset to midplane", command=self.offset_mid).grid(
            row=4, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        self.v_copy_dy = tk.StringVar(value="100")
        self._row(f, 5, "Copy midplane outboard by", self.v_copy_dy, 8, tip="mm")
        ttk.Button(f, text="Create offset copy of midplane profile", command=self.copy_mid).grid(
            row=6, column=0, columnspan=3, sticky="we", padx=6, pady=2)

        f = self._lf(p, "Planform helper (midplane -> endplate)", 2)
        self.v_pf_el = tk.StringVar(value="All elements")
        self.v_pf_sweep = tk.StringVar(value="0")
        self.v_pf_dih = tk.StringVar(value="0")
        self.v_pf_taper = tk.StringVar(value="1.0")
        self.v_pf_twist = tk.StringVar(value="0")
        self.cb_pf_el = self._row(f, 0, "Apply to", self.v_pf_el, 16, "combo", ["All elements"])
        self._row(f, 1, "LE sweep", self.v_pf_sweep, 8, tip="deg, + = swept back")
        self._row(f, 2, "Dihedral", self.v_pf_dih, 8, tip="deg, - = droops to tip")
        self._row(f, 3, "Chord taper (tip/root)", self.v_pf_taper, 8)
        self._row(f, 4, "Twist (tip - root)", self.v_pf_twist, 8, tip="deg")
        ttk.Button(f, text="Apply planform (sets endplate plane, re-interpolates)",
                   command=self.apply_planform).grid(row=5, column=0, columnspan=3, sticky="we", padx=6, pady=3)

        f = self._lf(p, "Tip curl (span bends up / down into the endplate)", 3)
        self.v_tc_el = tk.StringVar(value="All elements")
        self.v_tc_start = tk.StringVar(value="520")
        self.v_tc_angle = tk.StringVar(value="60")
        self.v_tc_n = tk.StringVar(value="4")
        self.cb_tc_el = self._row(f, 0, "Element", self.v_tc_el, 16, "combo", ["All elements"])
        self._row(f, 1, "Curl starts at |Y|", self.v_tc_start, 8, tip="mm from centreline")
        self._row(f, 2, "Curl angle at the endplate", self.v_tc_angle, 8, tip="deg, + up / - down")
        self._row(f, 3, "Planes along the curl", self.v_tc_n, 8, "spin", (1, 12, 1))
        ttk.Button(f, text="Apply tip curl", style="Accent.TButton", command=self.apply_tip_curl).grid(
            row=4, column=0, columnspan=3, sticky="we", padx=6, pady=3)
        ttk.Label(f, text="The element's leading edge follows a circular arc from the start Y to the endplate "
                          "plane and every section rolls with it - e.g. flaps +60 deg curling up into the "
                          "endplate, main plane -25 deg rolling its tip down. Planes are added for you; run it "
                          "once per element (Ctrl+Z to undo).", style="Small.TLabel", foreground="#555",
                  wraplength=360).grid(row=5, column=0, columnspan=3, sticky="w", padx=6)

    # ================================================================ tab: section
    def _tab_section(self):
        sf = ScrollFrame(self.nb_left)
        self.nb_left.add(sf, text="Section")
        p = sf.inner
        p.columnconfigure(0, weight=1)

        f = self._lf(p, "Edit profile on plane", 0)
        self.v_sec_st = tk.StringVar()
        self.v_sec_el = tk.StringVar()
        self.cb_sec_st = self._row(f, 0, "Plane", self.v_sec_st, 22, "combo", [], cmd=self._on_sec_station)
        self.cb_sec_el = self._row(f, 1, "Element", self.v_sec_el, 22, "combo", [], cmd=self._on_sec_elem)

        f = self._lf(p, "Section parameters", 1)
        self.v_chord = tk.StringVar()
        self.v_angle = tk.StringVar()
        self.v_xle = tk.StringVar()
        self.v_zle = tk.StringVar()
        self.v_cam = tk.StringVar()
        self.v_thk = tk.StringVar()
        self.v_pivot = tk.StringVar(value=PIVOTS[0])
        self.v_allst = tk.BooleanVar(value=False)
        self._row(f, 0, "Chord", self.v_chord, 10, cmd=self.apply_section, tip="mm")
        self._row(f, 1, "Angle (TE up = +)", self.v_angle, 10, cmd=self.apply_section, tip="deg")
        self._row(f, 2, "Leading edge X", self.v_xle, 10, cmd=self.apply_section, tip="mm")
        self._row(f, 3, "Leading edge Z", self.v_zle, 10, cmd=self.apply_section, tip="mm above ground")
        self._row(f, 4, "Camber scale", self.v_cam, 10, cmd=self.apply_section, tip="1 = as aerofoil")
        self._row(f, 5, "Thickness scale", self.v_thk, 10, cmd=self.apply_section, tip="1 = as aerofoil")
        self.v_curl = tk.StringVar()
        self._row(f, 6, "Curl (roll about LE)", self.v_curl, 10, cmd=self.apply_section, tip="deg, + span up")
        self._row(f, 7, "Rotate / scale about", self.v_pivot, 14, "combo", PIVOTS)
        self._row(f, 8, "Apply changes to ALL planes", self.v_allst, kind="check", tip="(as deltas)")
        ttk.Button(f, text="Apply section", style="Accent.TButton", command=self.apply_section).grid(
            row=9, column=0, columnspan=3, sticky="we", padx=6, pady=4)
        ttk.Button(f, text="Copy this plane's profile to all planes", command=self.copy_section_all).grid(
            row=10, column=0, columnspan=3, sticky="we", padx=6, pady=2)

        f = self._lf(p, "Slot placement (behind previous element)", 2)
        self.v_gap = tk.StringVar(value="12")
        self.v_ovl = tk.StringVar(value="15")
        self._row(f, 0, "Slot gap", self.v_gap, 8, tip="mm (closest distance)")
        self._row(f, 1, "Overlap", self.v_ovl, 8, tip="mm (prev TE x - this LE x)")
        ttk.Button(f, text="Place selected element", command=self.place_elem).grid(
            row=2, column=0, columnspan=3, sticky="we", padx=6, pady=2)

        f = self._lf(p, "Checks on this plane", 3)
        self.txt_report = tk.Text(f, height=12, width=50, font=("Consolas", 8), wrap="none")
        self.txt_report.grid(row=0, column=0, columnspan=3, sticky="we", padx=4, pady=3)

    # ================================================================ tab: endplate
    def _tab_endplate(self):
        sf = ScrollFrame(self.nb_left)
        self.nb_left.add(sf, text="Endplate")
        p = sf.inner
        p.columnconfigure(0, weight=1)
        self.ep_vars = {}

        def ev(key, kind="s"):
            v = tk.BooleanVar() if kind == "b" else tk.StringVar()
            self.ep_vars[key] = v
            return v

        f = self._lf(p, "Endplate", 0)
        self._row(f, 0, "Enabled", ev("enabled", "b"), kind="check", cmd=self.apply_endplate)
        self._row(f, 1, "Shape", ev("shape"), 12, "combo", EP_SHAPES, cmd=self.apply_endplate)
        rows = [("x_front", "Front X (bottom)", "mm"), ("x_rear", "Rear X (bottom)", "mm"),
                ("z_bottom", "Bottom Z (= ride height)", "mm"), ("z_top", "Top Z", "mm"),
                ("front_rake", "Front edge rake", "deg, + leans back"),
                ("rear_rake", "Rear edge rake", "deg, + leans back"),
                ("corner_r", "Corner radius", "mm"), ("thickness", "Thickness", "mm (outboard)"),
                ("y_gap", "Gap outboard of last profile", "mm")]
        for i, (k, lab, tip) in enumerate(rows):
            self._row(f, 2 + i, lab, ev(k), 9, cmd=self.apply_endplate, tip=tip)
        ttk.Button(f, text="Apply endplate", style="Accent.TButton", command=self.apply_endplate).grid(
            row=12, column=0, columnspan=3, sticky="we", padx=6, pady=3)

        f = self._lf(p, "Auto-fit to the endplate-plane profiles", 1)
        for i, (k, lab) in enumerate([("margin_front", "Margin ahead of LE"), ("margin_rear", "Margin behind TE"),
                                      ("margin_top", "Margin above top")]):
            self._row(f, i, lab, ev(k), 9, tip="mm")
        ttk.Button(f, text="Auto-fit endplate", command=self.autofit_ep).grid(
            row=3, column=0, columnspan=3, sticky="we", padx=6, pady=3)

        f = self._lf(p, "Freeform outline", 2)
        ttk.Button(f, text="Convert to Custom (editable corner points)", command=self.ep_to_custom).grid(
            row=0, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        self.v_ep_edit = tk.BooleanVar(value=False)
        self._row(f, 1, "Drag corner points in Side view", self.v_ep_edit, kind="check",
                  cmd=lambda: self.redraw_side())
        ttk.Label(f, text="Custom mode: drag points; double-click an edge to add a point;\n"
                          "right-click a point to delete it.", style="Small.TLabel",
                  foreground="#555").grid(row=2, column=0, columnspan=3, sticky="w", padx=6)

        f = self._lf(p, "Plan shape - outwash around the front tyre", 3)
        self.v_ep_preset = tk.StringVar(value="Flat")
        self._row(f, 0, "Preset", self.v_ep_preset, 26, "combo", list(EP_PLAN_PRESETS), cmd=self.apply_ep_preset)
        prow = [("toe_angle", "Toe-out angle", "deg, + = rear outboard"),
                ("toe_pivot_pct", "Toe pivot", "% length from front"),
                ("rear_curve_offset", "Rear curve offset at TE", "mm, + = outboard"),
                ("rear_curve_start", "Rear curve starts at", "% length"),
                ("front_curve_offset", "Front curve offset at LE", "mm, + = outboard"),
                ("front_curve_end", "Front curve ends at", "% length"),
                ("cant_angle", "Cant (lean) angle", "deg, + = top outboard")]
        for i, (k, lab, tip) in enumerate(prow):
            self._row(f, 1 + i, lab, ev(k), 9, cmd=self.apply_endplate, tip=tip)
        self._row(f, 8, "Plan section", ev("section"), 22, "combo", EP_SECTIONS, cmd=self.apply_endplate)
        self._row(f, 9, "Loft sections exported", ev("n_slices"), 9, cmd=self.apply_endplate, tip="count")
        self._row(f, 10, "Tip extension for trimming", ev("extend_tips", "b"), kind="check", cmd=self.apply_endplate)
        self._row(f, 11, "Extension past face", ev("tip_margin"), 9, cmd=self.apply_endplate, tip="mm")
        ttk.Button(f, text="Apply plan shape", style="Accent.TButton", command=self.apply_endplate).grid(
            row=12, column=0, columnspan=3, sticky="we", padx=6, pady=3)
        ttk.Label(f, text="Toe-out and a rear 'kick' turn the flow outboard around the front tyre. "
                          "Curves are smooth (tangent to the flat front part). The Plan view shows the shape; "
                          "tip gaps to the curved face are listed in Section > Checks.",
                  style="Small.TLabel", foreground="#555", wraplength=360).grid(row=13, column=0, columnspan=3,
                                                                                sticky="w", padx=6)

        f = self._lf(p, "Footplate", 4)
        self._row(f, 0, "Add footplate", ev("footplate", "b"), kind="check", cmd=self.apply_endplate)
        for i, (k, lab) in enumerate([("fp_inboard", "Width inboard of endplate"),
                                      ("fp_outboard", "Width outboard of endplate"),
                                      ("fp_inset_front", "Inset from endplate front"),
                                      ("fp_inset_rear", "Inset from endplate rear"),
                                      ("fp_thickness", "Thickness")]):
            self._row(f, 1 + i, lab, ev(k), 9, cmd=self.apply_endplate, tip="mm")
        ttk.Button(f, text="Apply footplate", command=self.apply_endplate).grid(
            row=6, column=0, columnspan=3, sticky="we", padx=6, pady=3)

        f = self._lf(p, "Ride height", 5)
        self.v_rh = tk.StringVar(value="100")
        self._row(f, 0, "Set ride height to", self.v_rh, 9, tip="mm (endplate bottom)")
        ttk.Button(f, text="Move whole wing to this ride height", command=self.set_rh).grid(
            row=1, column=0, columnspan=3, sticky="we", padx=6, pady=3)
        ttk.Label(f, text="Seminar runs: 75 / 100 / 120 mm (endplate bottom to ground).",
                  style="Small.TLabel", foreground="#555").grid(row=2, column=0, columnspan=3, sticky="w", padx=6)

    # ================================================================ tab: path
    def _tab_path(self):
        sf = ScrollFrame(self.nb_left)
        self.nb_left.add(sf, text="Sweep path")
        p = sf.inner
        p.columnconfigure(0, weight=1)
        f = self._lf(p, "Sweep path / guide curves", 0)
        self.v_pref = tk.StringVar()
        self.v_pcust = tk.StringVar()
        self.v_ptype = tk.StringVar()
        self.v_pdens = tk.StringVar()
        self.v_pguides = tk.BooleanVar()
        self.v_pshow = tk.BooleanVar(value=True)
        self._row(f, 0, "Path through", self.v_pref, 20, "combo", PATH_REFS, cmd=self.apply_path)
        self._row(f, 1, "Custom chord %", self.v_pcust, 8, cmd=self.apply_path, tip="%")
        self._row(f, 2, "Path type", self.v_ptype, 26, "combo", PATH_TYPES, cmd=self.apply_path)
        self._row(f, 3, "Resample to N points", self.v_pdens, 8, "spin", (0, 500, 5), cmd=self.apply_path,
                  tip="0 = per plane")
        self._row(f, 4, "Export LE / TE guide curves", self.v_pguides, kind="check", cmd=self.apply_path)
        self._row(f, 5, "Show paths in views", self.v_pshow, kind="check", cmd=self.apply_path)
        ttk.Button(f, text="Apply", command=self.apply_path).grid(row=6, column=0, columnspan=3, sticky="we",
                                                                 padx=6, pady=3)
        ttk.Label(p, text=(
            "How the sweep is built in SolidWorks:\n"
            "  Profile  = midplane profile of an element (sketch)\n"
            "  Path     = Path_E#  (through the chosen chord point)\n"
            "  Guides   = Guide_E#_LE and Guide_E#_TE\n"
            "The guides make the swept profile follow the chord,\n"
            "twist, sweep and dihedral you set on every plane.\n\n"
            "Spline: SolidWorks fits a smooth curve through the\n"
            "planes. Straight: only midplane and endplate planes are\n"
            "used (in-between planes are ignored for the path)."),
            style="Small.TLabel", foreground="#444", justify="left").grid(row=1, column=0, sticky="w",
                                                                          padx=8, pady=6)

    # ================================================================ tab: export
    def _tab_export(self):
        sf = ScrollFrame(self.nb_left)
        self.nb_left.add(sf, text="Export")
        p = sf.inner
        p.columnconfigure(0, weight=1)
        f = self._lf(p, "Output", 0)
        self.v_dir = tk.StringVar()
        ttk.Label(f, text="Folder").grid(row=0, column=0, sticky="w", padx=6)
        ttk.Button(f, text="Browse...", command=self.browse_dir).grid(row=0, column=1, columnspan=2,
                                                                       sticky="e", padx=6)
        ttk.Entry(f, textvariable=self.v_dir).grid(row=1, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        self.v_units = tk.StringVar()
        self.v_dec = tk.StringVar()
        self.v_delim = tk.StringVar()
        self.v_closete = tk.BooleanVar()
        self._row(f, 2, "Units", self.v_units, 8, "combo", ["mm", "m"])
        self._row(f, 3, "Decimals", self.v_dec, 8, "spin", (1, 8, 1))
        self._row(f, 4, "Delimiter", self.v_delim, 8, "combo", ["Tab", "Space", "Comma"])
        self._row(f, 5, "Close blunt TE (repeat 1st point)", self.v_closete, kind="check",
                  )

        f = self._lf(p, "Place in car coordinates", 1)
        self.v_place = tk.StringVar()
        self._row(f, 0, "Placement", self.v_place, 30, "combo", PLACE_MODES, cmd=self._on_place_mode)
        self.fr_off = ttk.Frame(f)
        self.fr_off.grid(row=1, column=0, columnspan=3, sticky="we")
        self.fr_off.columnconfigure(1, weight=1)
        self.v_ox = tk.StringVar()
        self.v_oy = tk.StringVar()
        self.v_oz = tk.StringVar()
        self._row(self.fr_off, 0, "X offset", self.v_ox, 9, cmd=self.update_placement, tip="mm")
        self._row(self.fr_off, 1, "Y offset", self.v_oy, 9, cmd=self.update_placement, tip="mm")
        self._row(self.fr_off, 2, "Z offset", self.v_oz, 9, cmd=self.update_placement, tip="mm")
        self.fr_car = ttk.Frame(f)
        self.fr_car.grid(row=2, column=0, columnspan=3, sticky="we")
        self.fr_car.columnconfigure(1, weight=1)
        self.v_cfx = tk.StringVar()
        self.v_cfy = tk.StringVar()
        self.v_cfz = tk.StringVar()
        self.v_cfh = tk.StringVar()
        self.v_cxdir = tk.StringVar()
        self.v_wgap = tk.StringVar()
        ttk.Label(self.fr_car, text="Car front point = nose tip on the centreline, in the car CAD's\n"
                                    "coordinates (measured from the car's origin).",
                  style="Small.TLabel", foreground="#555").grid(row=0, column=0, columnspan=3, sticky="w", padx=6)
        self._row(self.fr_car, 1, "Car front point X", self.v_cfx, 10, cmd=self.update_placement, tip="mm")
        self._row(self.fr_car, 2, "Car front point Y", self.v_cfy, 10, cmd=self.update_placement,
                  tip="mm (centreline)")
        self._row(self.fr_car, 3, "Car front point Z", self.v_cfz, 10, cmd=self.update_placement, tip="mm")
        self._row(self.fr_car, 4, "That point's height above ground", self.v_cfh, 10, cmd=self.update_placement,
                  tip="mm")
        self._row(self.fr_car, 5, "Car axis direction", self.v_cxdir, 20, "combo", CAR_X_DIRS,
                  cmd=self.update_placement)
        self._row(self.fr_car, 6, "Wing front behind car front", self.v_wgap, 10, cmd=self.update_placement,
                  tip="mm (- = ahead)")
        ttk.Button(f, text="Update placement preview", command=self.update_placement).grid(
            row=3, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        self.v_place_info = tk.StringVar()
        ttk.Label(f, textvariable=self.v_place_info, font=("Consolas", 8), justify="left").grid(
            row=4, column=0, columnspan=3, sticky="w", padx=6, pady=3)

        f = self._lf(p, "Include", 2)
        self.ex_vars = {}
        for i, (k, lab) in enumerate([("profiles", "Profiles (every plane x element)"),
                                      ("endplate", "Endplate outlines"), ("footplate", "Footplate outlines"),
                                      ("paths", "Sweep paths (+ guides if enabled)"),
                                      ("json", "Project file (.fwd.json)"), ("csv", "Section table (.csv)"),
                                      ("readme", "SolidWorks import guide (.txt)"),
                                      ("all_curves", "all_curves folder (every curve, for macros)"),
                                      ("macro", "SolidWorks import macro (.swb + .bas)"),
                                      ("step", "STEP solid model (.step) - whole wing as solids")]):
            v = tk.BooleanVar(value=True)
            self.ex_vars[k] = v
            ttk.Checkbutton(f, text=lab, variable=v).grid(row=i, column=0, columnspan=3, sticky="w", padx=6)
        self.v_step_both = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="STEP: both sides (full wing, mirrored)", variable=self.v_step_both).grid(
            row=20, column=0, columnspan=3, sticky="w", padx=22)
        ttk.Button(p, text="EXPORT POINT CLOUDS", style="Accent.TButton", command=self.do_export).grid(
            row=3, column=0, sticky="we", padx=10, pady=8, ipady=6)
        self.txt_export = tk.Text(p, height=12, width=50, font=("Consolas", 8), wrap="none")
        self.txt_export.grid(row=4, column=0, sticky="we", padx=8, pady=4)

    # ================================================================ views
    def _toolbar(self, canvas, frame):
        tb = NavigationToolbar2Tk(canvas, frame, pack_toolbar=False)
        tb.update()
        return tb

    @staticmethod
    def _tb_active(tb):
        m = getattr(tb, "mode", "")
        name = getattr(m, "name", str(m))
        return name not in ("", "NONE")

    def _view_side(self):
        fr = ttk.Frame(self.nb_view)
        self.nb_view.add(fr, text="Side profile (X-Z)")
        top = ttk.Frame(fr)
        top.pack(fill="x")
        ttk.Label(top, text="Plane:", style="Head.TLabel").pack(side="left", padx=(6, 2))
        self.v_side_st = tk.StringVar()
        self.cb_side_st = ttk.Combobox(top, textvariable=self.v_side_st, width=28, state="readonly")
        self.cb_side_st.pack(side="left", padx=2)
        self.cb_side_st.bind("<<ComboboxSelected>>", lambda e: self._select_station_name(self.v_side_st.get()))
        ttk.Button(top, text="<", width=3, command=lambda: self._step_station(-1)).pack(side="left")
        ttk.Button(top, text=">", width=3, command=lambda: self._step_station(1)).pack(side="left")
        self.v_ghost = tk.BooleanVar(value=True)
        self.v_show_ep = tk.BooleanVar(value=True)
        self.v_show_gap = tk.BooleanVar(value=True)
        for txt, var in (("Ghost other planes", self.v_ghost), ("Endplate", self.v_show_ep),
                         ("Gap dims", self.v_show_gap)):
            ttk.Checkbutton(top, text=txt, variable=var, command=lambda: self.redraw_side()).pack(side="left",
                                                                                                padx=4)
        ttk.Button(top, text="Fit view", command=lambda: self.redraw_side(fit=True)).pack(side="right", padx=4)

        self.fig_side = Figure(figsize=(8, 6), dpi=100)
        self.ax_side = self.fig_side.add_subplot(111)
        self.fig_side.subplots_adjust(left=0.07, right=0.98, top=0.94, bottom=0.08)
        self.cv_side = FigureCanvasTkAgg(self.fig_side, master=fr)
        self.tb_side = self._toolbar(self.cv_side, fr)
        self.tb_side.pack(side="bottom", fill="x")
        ttk.Label(fr, text="Click = select element | drag = move (Shift = one axis) | wheel = angle (Shift fine) | "
                           "Ctrl+wheel = chord | arrows = nudge 1 mm (Shift 0.1) | Ctrl+Z undo",
                  style="Small.TLabel", foreground="#555").pack(side="bottom", fill="x", padx=6)
        self.cv_side.get_tk_widget().pack(fill="both", expand=True)
        self.cv_side.mpl_connect("button_press_event", self.on_side_press)
        self.cv_side.mpl_connect("motion_notify_event", self.on_side_motion)
        self.cv_side.mpl_connect("button_release_event", self.on_side_release)
        self.cv_side.mpl_connect("scroll_event", self.on_side_scroll)
        self.cv_side.mpl_connect("key_press_event", self.on_side_key)

    def _view_3d(self):
        fr = ttk.Frame(self.nb_view)
        self.nb_view.add(fr, text="3D view")
        top = ttk.Frame(fr)
        top.pack(fill="x")
        ttk.Button(top, text="Update 3D", command=lambda: self.redraw_3d(force=True)).pack(side="left", padx=4)
        self.v3_surf = tk.BooleanVar(value=True)
        self.v3_prof = tk.BooleanVar(value=True)
        self.v3_path = tk.BooleanVar(value=True)
        self.v3_ep = tk.BooleanVar(value=True)
        self.v3_mirror = tk.BooleanVar(value=False)
        self.v3_ground = tk.BooleanVar(value=True)
        for txt, var in (("Surfaces", self.v3_surf), ("Profiles", self.v3_prof), ("Paths", self.v3_path),
                         ("Endplate", self.v3_ep), ("Mirror other side", self.v3_mirror),
                         ("Ground", self.v3_ground)):
            ttk.Checkbutton(top, text=txt, variable=var, command=lambda: self.redraw_3d(force=True)).pack(
                side="left", padx=4)
        ttk.Label(top, text="Span res.").pack(side="left", padx=(10, 2))
        self.v3_res = tk.StringVar(value="8")
        sp = ttk.Spinbox(top, from_=2, to=40, width=4, textvariable=self.v3_res,
                         command=lambda: self.redraw_3d(force=True))
        sp.pack(side="left")
        self.v3_axes = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="Axes", variable=self.v3_axes, command=lambda: self.redraw_3d(force=True)).pack(
            side="left", padx=4)
        bar = ttk.Frame(fr)
        bar.pack(fill="x")
        ttk.Button(bar, text="Views (Space)", command=lambda: self.show_view_selector()).pack(side="left", padx=4)
        ttk.Button(bar, text="Zoom to fit (F)", command=self.v3_fit).pack(side="left")
        ttk.Button(bar, text="Zoom +", width=7, command=lambda: self.v3_zoom_by(1.25)).pack(side="left")
        ttk.Button(bar, text="Zoom -", width=7, command=lambda: self.v3_zoom_by(1 / 1.25)).pack(side="left")
        ttk.Button(bar, text="Tilt <", width=7, command=lambda: self.v3_roll_by(-15)).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Tilt >", width=7, command=lambda: self.v3_roll_by(15)).pack(side="left")
        for name in ("Isometric", "Top", "Right", "Front"):
            ttk.Button(bar, text=name, width=9, command=lambda n=name: self.v3_std_view(n)).pack(side="right")
        self.fig_3d = Figure(figsize=(8, 6), dpi=100)
        self.ax_3d = self.fig_3d.add_subplot(111, projection="3d")
        self.fig_3d.subplots_adjust(left=0, right=1, top=1, bottom=0)
        self.cv_3d = FigureCanvasTkAgg(self.fig_3d, master=fr)
        ttk.Label(fr, text="Middle/left drag = rotate | Ctrl+middle or right drag = pan | wheel = zoom | "
                           "Alt+drag = tilt | Space = views | F = fit | arrows = rotate",
                  style="Small.TLabel", foreground="#555").pack(side="bottom", fill="x", padx=6)
        self.cv_3d.get_tk_widget().pack(fill="both", expand=True)
        self._v3 = {"elev": 25.0, "azim": -125.0, "roll": 0.0, "pos": [0.0, 0.0, 1.0, 1.0]}
        self._v3_base = (np.zeros(3), np.ones(3))
        self._v3_drag = None
        self._saved_views = {}
        for ev, fn in (("button_press_event", self.on3_press), ("motion_notify_event", self.on3_motion),
                       ("button_release_event", self.on3_release), ("scroll_event", self.on3_scroll),
                       ("key_press_event", self.on3_key)):
            self.cv_3d.mpl_connect(ev, fn)

    def _view_plan(self):
        fr = ttk.Frame(self.nb_view)
        self.nb_view.add(fr, text="Plan view (X-Y)")
        self.fig_plan = Figure(figsize=(8, 6), dpi=100)
        self.ax_plan = self.fig_plan.add_subplot(111)
        self.fig_plan.subplots_adjust(left=0.08, right=0.98, top=0.94, bottom=0.08)
        self.cv_plan = FigureCanvasTkAgg(self.fig_plan, master=fr)
        tb = self._toolbar(self.cv_plan, fr)
        tb.pack(side="bottom", fill="x")
        ttk.Label(fr, text="Click near a plane line to make it the active plane.", style="Small.TLabel",
                  foreground="#555").pack(side="bottom", fill="x", padx=6)
        self.cv_plan.get_tk_widget().pack(fill="both", expand=True)
        self.cv_plan.mpl_connect("button_press_event", self.on_plan_press)

    def _on_view_tab(self):
        idx = self.nb_view.index("current")
        if idx == 1 and self._dirty3d:
            self.redraw_3d(force=True)
        elif idx == 2:
            self.redraw_plan()

    # ================================================================ undo
    def push_undo(self, tag=None):
        now = time.time()
        if tag is not None and tag == self._last_undo_tag and now - self._last_undo_time < 1.2:
            self._last_undo_time = now
            return
        self._last_undo_tag, self._last_undo_time = tag, now
        self._undo.append(json.dumps(self.model.to_dict()))
        if len(self._undo) > 150:
            self._undo.pop(0)
        self._redo.clear()

    def _restore(self, snap):
        name = self.cur_station.name
        self.model.from_dict(json.loads(snap))
        self.cur_station = next((s for s in self.model.stations if s.name == name), self.model.mid())
        self.sel_elem = min(self.sel_elem, self.model.n_elem() - 1)
        self.refresh_all()

    def undo(self):
        if not self._undo:
            self.set_status("Nothing to undo")
            return
        self._redo.append(json.dumps(self.model.to_dict()))
        self._restore(self._undo.pop())
        self._last_undo_tag = None
        self.set_status("Undo")

    def redo(self):
        if not self._redo:
            self.set_status("Nothing to redo")
            return
        self._undo.append(json.dumps(self.model.to_dict()))
        self._restore(self._redo.pop())
        self.set_status("Redo")

    # ================================================================ refresh
    def set_status(self, msg):
        self.status.set(msg)

    def guard(self, fn):
        """Run fn with undo + error reporting."""
        try:
            fn()
            return True
        except Exception as ex:  # noqa
            if self._undo:
                self.model.from_dict(json.loads(self._undo.pop()))
                if self.cur_station not in self.model.stations:
                    self.cur_station = self.model.mid()
            messagebox.showerror(APP, str(ex))
            traceback.print_exc()
            return False

    def station_label(self, st):
        return f"{st.name}  (Y={self.model.side_sign() * st.y + 0.0:+.1f})"

    def refresh_all(self, fit=False):
        if self.cur_station not in self.model.stations:
            self.cur_station = self.model.mid()
        self.sel_elem = max(0, min(self.sel_elem, self.model.n_elem() - 1))
        self.refresh_lists()
        self.refresh_fields()
        self.redraw_side(fit=fit)
        self._dirty3d = True
        idx = self.nb_view.index("current")
        if idx == 1:
            self.redraw_3d(force=True)
        elif idx == 2:
            self.redraw_plan()

    def refresh_lists(self):
        m = self.model
        self.tree_el.delete(*self.tree_el.get_children())
        for i, e in enumerate(m.elements):
            foil = airfoil_label(e)
            self.tree_el.insert("", "end", iid=str(i), values=(e.name, foil, "yes" if e.inverted else "no",
                                                                fmt(e.te_thickness, 2)))
        self.tree_el.selection_set(str(self.sel_elem))
        self.tree_st.delete(*self.tree_st.get_children())
        roles = {"mid": "Midplane", "end": "Next to endplate", "inter": "In-between"}
        sts = m.stations_sorted()
        for i, st in enumerate(sts):
            self.tree_st.insert("", "end", iid=str(i), values=(st.name, roles[st.role],
                                                                fmt(m.side_sign() * st.y + 0.0, 1)))
        ci = sts.index(self.cur_station)
        self.tree_st.selection_set(str(ci))
        labels = [self.station_label(s) for s in sts]
        for cb, var in ((self.cb_sec_st, self.v_sec_st), (self.cb_side_st, self.v_side_st)):
            cb["values"] = labels
            var.set(labels[ci])
        el_labels = [f"E{i+1}  {e.name}" for i, e in enumerate(m.elements)]
        self.cb_sec_el["values"] = el_labels
        self.v_sec_el.set(el_labels[self.sel_elem])
        self.cb_pf_el["values"] = ["All elements"] + el_labels
        if self.v_pf_el.get() not in self.cb_pf_el["values"]:
            self.v_pf_el.set("All elements")
        self.cb_tc_el["values"] = ["All elements"] + el_labels
        if self.v_tc_el.get() not in self.cb_tc_el["values"]:
            self.v_tc_el.set("All elements")

    def refresh_fields(self):
        m, s = self.model, self.model.settings
        self.v_wname.set(s.wing_name)
        self.v_npts.set(str(s.n_pts))
        self.v_side.set(s.side)
        self.v_minclr.set(fmt(s.min_clearance, 1))
        e = m.elements[self.sel_elem]
        self.v_el_name.set(e.name)
        self.v_el_kind.set(e.kind)
        self.v_el_code.set(e.code)
        self.v_el_cmt.set(fmt(e.cm_thickness, 2))
        self.v_el_cmc.set(fmt(e.cm_camber, 2))
        self.v_el_kte.set(fmt(e.kt_te_angle, 2))
        self.cb_el_code["values"] = COMMON_NACA5 if e.kind == "NACA 5-digit" else COMMON_NACA
        self.v_el_inv.set(e.inverted)
        self.v_el_te.set(fmt(e.te_thickness, 2))
        self.v_el_dat.set(e.dat_name or "(none)")
        st = self.cur_station
        self.v_st_name.set(st.name)
        self.v_st_y.set(fmt(st.y, 2))
        sec = st.sections[self.sel_elem]
        self.v_chord.set(fmt(sec.chord, 2))
        self.v_angle.set(fmt(sec.angle, 3))
        self.v_xle.set(fmt(sec.x_le, 2))
        self.v_zle.set(fmt(sec.z_le, 2))
        self.v_cam.set(fmt(sec.camber_scale, 3))
        self.v_thk.set(fmt(sec.thickness_scale, 3))
        self.v_curl.set(fmt(getattr(sec, "curl", 0.0), 2))
        ep = m.endplate
        for k, v in self.ep_vars.items():
            val = getattr(ep, k)
            v.set(val if isinstance(v, tk.BooleanVar) else (val if isinstance(val, str) else
                                                             (str(val) if isinstance(val, int) else fmt(val, 2))))
        self.v_pref.set(s.path_ref)
        self.v_pcust.set(fmt(s.path_custom_pct, 1))
        self.v_ptype.set(s.path_type)
        self.v_pdens.set(str(s.path_densify))
        self.v_pguides.set(s.export_guides)
        self.v_dir.set(s.export_dir)
        self.v_units.set(s.units)
        self.v_dec.set(str(s.decimals))
        self.v_delim.set(s.delimiter)
        self.v_closete.set(s.close_blunt_te)
        self.v_ox.set(fmt(s.off_x, 2))
        self.v_oy.set(fmt(s.off_y, 2))
        self.v_oz.set(fmt(s.off_z, 2))
        self.v_step_both.set(bool(s.step_both_sides))
        self.v_place.set(s.place_mode)
        self.v_cfx.set(fmt(s.car_front_x, 2))
        self.v_cfy.set(fmt(s.car_front_y, 2))
        self.v_cfz.set(fmt(s.car_front_z, 2))
        self.v_cfh.set(fmt(s.car_front_height, 2))
        self.v_cxdir.set(s.car_x_dir)
        self.v_wgap.set(fmt(s.wing_gap_front, 2))
        self._show_place_frames()
        self._place_text()
        self.update_report()

    def update_report(self):
        try:
            lines = self.model.report(self.cur_station)
        except Exception as ex:
            lines = [f"Error: {ex}"]
        self.txt_report.delete("1.0", "end")
        self.txt_report.insert("1.0", "\n".join(lines))
        for i, ln in enumerate(lines):
            if "**" in ln or "INTERSECT" in ln:
                self.txt_report.tag_add("warn", f"{i+1}.0", f"{i+1}.end")
        self.txt_report.tag_configure("warn", foreground="#c00000")

    # ================================================================ drawing: side
    def _loops(self, st):
        return [self.model.section_loop(ei, st.sections[ei]) for ei in range(self.model.n_elem())]

    def redraw_side(self, fit=False):
        ax = self.ax_side
        fit = fit or self._fit_side
        xl, yl = ax.get_xlim(), ax.get_ylim()
        ax.clear()
        m = self.model
        st = self.cur_station
        mc = m.settings.min_clearance
        try:
            loops = self._loops(st)
        except Exception as ex:
            ax.text(0.5, 0.5, f"Geometry error:\n{ex}", transform=ax.transAxes, ha="center", color="red")
            self.cv_side.draw_idle()
            return
        if self.v_ghost.get():
            for s in m.stations:
                if s is st:
                    continue
                for X, Z in self._loops(s):
                    ax.plot(np.append(X, X[0]), np.append(Z, Z[0]), color="0.72", lw=0.7, ls="--", zorder=1)
        allx = np.concatenate([l[0] for l in loops])
        ax.axhline(0, color="k", lw=1.5, zorder=2)
        ax.axhline(mc, color="#d00", lw=0.9, ls=":", zorder=2)
        ax.text(allx.min() - 40, mc + 2, f"{mc:.0f} mm min clearance", color="#d00", fontsize=7, va="bottom")
        ep = m.endplate
        if ep.enabled and self.v_show_ep.get():
            ol = m.endplate_outline()
            on_end = st.role == "end"
            ax.fill(ol[:, 0], ol[:, 1], color="0.6", alpha=0.12 if on_end else 0.05, zorder=1)
            ax.plot(np.append(ol[:, 0], ol[0, 0]), np.append(ol[:, 1], ol[0, 1]), color="0.4",
                    lw=1.0 if on_end else 0.7, ls="-" if on_end else (0, (6, 3)), zorder=2)
            if not on_end:
                ax.text(ol[:, 0].max(), ol[:, 1].max(), "endplate (projected) ", fontsize=7, color="0.4",
                        ha="right", va="bottom")
            if self.v_ep_edit.get():
                v = m.endplate_vertices()
                ax.plot(v[:, 0], v[:, 1], "s", color="#ff7f0e", ms=7, mec="k", zorder=6)
                for i, (x, z) in enumerate(v):
                    ax.annotate(str(i + 1), (x, z), xytext=(4, 4), textcoords="offset points", fontsize=7)
        for ei, (X, Z) in enumerate(loops):
            c = color(ei)
            sel = ei == self.sel_elem
            ax.fill(X, Z, color=c, alpha=0.38 if sel else 0.18, zorder=3)
            ax.plot(np.append(X, X[0]), np.append(Z, Z[0]), color=c, lw=2.0 if sel else 1.0, zorder=4)
            sec = st.sections[ei]
            ax.plot([sec.x_le], [sec.z_le], "o", color=c, ms=5 if sel else 3, mec="k", zorder=5)
            tx, tz = m.chord_point(sec, 1.0)
            ax.plot([sec.x_le, tx], [sec.z_le, tz], color=c, lw=0.6, ls="-.", alpha=0.7, zorder=4)
            curl_txt = f"  curl {sec.curl:+.0f}°" if abs(getattr(sec, "curl", 0.0)) > 0.05 else ""
            ax.annotate(f"{m.elements[ei].name}\n{sec.angle:.1f}°  c{sec.chord:.0f}{curl_txt}", (sec.x_le, sec.z_le),
                        xytext=(-8, -22 if ei == 0 else 10), textcoords="offset points", fontsize=7,
                        color=c, ha="right" if ei == 0 else "left", zorder=7)
            if self.v_pshow.get():
                px, pz = m.chord_point(sec, m.path_fraction())
                ax.plot([px], [pz], "x", color="k", ms=6, zorder=6)
        if self.v_show_gap.get():
            for ei in range(1, len(loops)):
                A = np.column_stack(loops[ei - 1])
                B = np.column_stack(loops[ei])
                d, pa, pb = min_dist(A, B)
                bad = loops_intersect(A, B)
                ax.plot([pa[0], pb[0]], [pa[1], pb[1]], color="#d00" if bad else "k", lw=1.0, zorder=6)
                ax.annotate("CLASH" if bad else f"gap {d:.1f}", ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2),
                            xytext=(6, -10), textcoords="offset points", fontsize=7,
                            color="#d00" if bad else "k", zorder=7)
        ax.set_aspect("equal", adjustable="box")
        ax.grid(True, alpha=0.3)
        ax.set_xlabel("X [mm]  (rearward +)")
        ax.set_ylabel("Z [mm]  (ground = 0)")
        ax.set_title(f"Side profile - {st.name}   (Y = {m.side_sign() * st.y + 0.0:+.1f} mm)", fontsize=10)
        if fit:
            pts = [np.column_stack(l) for l in loops]
            if ep.enabled:
                pts.append(m.endplate_vertices())
            P = np.vstack(pts)
            x0, x1 = P[:, 0].min(), P[:, 0].max()
            z1 = P[:, 1].max()
            pad = 0.08 * (x1 - x0)
            ax.set_xlim(x0 - pad, x1 + pad)
            ax.set_ylim(-15, z1 + pad)
            self._fit_side = False
        else:
            ax.set_xlim(xl)
            ax.set_ylim(yl)
        self.cv_side.draw_idle()

    # ================================================================ drawing: plan
    def redraw_plan(self):
        ax = self.ax_plan
        ax.clear()
        m = self.model
        sg = m.side_sign()
        sts = m.stations_sorted()
        for ei, e in enumerate(m.elements):
            le = np.array([m.chord_point3d(st.sections[ei], 0.0, st.y)[:2] for st in sts]) * [1, sg]
            te = np.array([m.chord_point3d(st.sections[ei], 1.0, st.y)[:2] for st in sts]) * [1, sg]
            poly = np.vstack([le, te[::-1]])
            ax.fill(poly[:, 0], poly[:, 1], color=color(ei), alpha=0.25)
            ax.plot(le[:, 0], le[:, 1], color=color(ei), lw=1.5, label=f"{e.name} LE/TE")
            ax.plot(te[:, 0], te[:, 1], color=color(ei), lw=1.0, ls="--")
            if self.v_pshow.get():
                cp = m.curve_points(ei, m.path_fraction(), densify=max(int(m.settings.path_densify), 40))
                ax.plot(cp[:, 0], sg * cp[:, 1], color="k", lw=0.8, ls=":")
        P = np.vstack([np.column_stack(self.model.section_loop(ei, st.sections[ei]))
                       for st in sts for ei in range(m.n_elem())])
        x0, x1 = P[:, 0].min() - 30, P[:, 0].max() + 30
        for st in sts:
            ax.plot([x0, x1], [sg * st.y] * 2, color="#ff7f0e" if st is self.cur_station else "0.6",
                    lw=2 if st is self.cur_station else 0.8)
            ax.text(x1, sg * st.y, " " + st.name, fontsize=7, va="center")
        if m.endplate.enabled:
            v = m.endplate_vertices()
            zb, zt = float(v[:, 1].min()), float(v[:, 1].max())
            for z, alpha, lab in ((zb, 0.65, "Endplate (bottom)"), (zt, 0.25, "Endplate (top)")):
                span = m.endplate_x_span(z + (0.5 if z == zb else -0.5))
                if span is None:
                    continue
                xs = np.linspace(span[0], span[1], 60)
                yi, yo = m.endplate_faces_at(xs, np.full_like(xs, z))
                ax.fill(np.concatenate([xs, xs[::-1]]), sg * np.concatenate([yi, yo[::-1]]), color="0.35",
                        alpha=alpha, label=lab, lw=0)
            ye = m.tip_extension_y()
            if ye is not None:
                ax.plot([x0, x1], [sg * ye] * 2, color="#9467bd", lw=0.8, ls=":")
                ax.text(x1, sg * ye, " tip extension", fontsize=7, va="center", color="#9467bd")
            if m.endplate.footplate:
                fo = m.footplate_outline()
                ax.plot(np.append(fo[:, 0], fo[0, 0]), sg * np.append(fo[:, 1], fo[0, 1]), color="0.3", lw=1)
        ax.axhline(0, color="k", lw=0.8, ls="-.")
        ax.text(x0, 0, "car centreline", fontsize=7, va="bottom")
        ax.set_aspect("equal", adjustable="datalim")
        ax.grid(True, alpha=0.3)
        ax.set_xlabel("X [mm]  (rearward +)")
        ax.set_ylabel("Y [mm]")
        ax.set_title("Plan view (orange = active plane)", fontsize=10)
        ax.legend(fontsize=7, loc="best")
        self.cv_plan.draw_idle()

    def on_plan_press(self, ev):
        if ev.inaxes is not self.ax_plan or ev.ydata is None or ev.button != 1:
            return
        m = self.model
        sg = m.side_sign()
        st = min(m.stations, key=lambda s: abs(sg * s.y - ev.ydata))
        self.cur_station = st
        self.refresh_lists()
        self.refresh_fields()
        self.redraw_side()
        self.redraw_plan()

    # ================================================================ drawing: 3d
    # ---------------- SolidWorks-style 3D navigation ----------------
    STD_VIEWS = {  # name: (elev, azim) - X rearward, Y lateral, Z up
        "Front": (0, 180), "Back": (0, 0), "Left": (0, -90), "Right": (0, 90),
        "Top": (90, -90), "Bottom": (-90, -90),
        "Isometric": (35.264, -135), "Trimetric": (25, -115), "Dimetric": (20.7, -150),
    }

    def _apply_v3(self, draw=True):
        """Zoom / pan by scaling and moving the whole 3D axes inside the figure.
        The data limits never shrink, so nothing gets clipped at the axes box -
        only the window edge limits what you see."""
        ax = self.ax_3d
        c0, rng = self._v3_base
        h = rng / 2.0
        ax.set_xlim(c0[0] - h[0], c0[0] + h[0])
        ax.set_ylim(c0[1] - h[1], c0[1] + h[1])
        ax.set_zlim(c0[2] - h[2], c0[2] + h[2])
        ax.set_position(list(self._v3["pos"]))
        v = self._v3
        try:
            ax.view_init(elev=v["elev"], azim=v["azim"], roll=v["roll"])
        except TypeError:
            ax.view_init(elev=v["elev"], azim=v["azim"])
        if draw:
            self.cv_3d.draw_idle()

    def _v3_fig_frac(self, px):
        """Canvas pixel (x, y) -> figure fraction."""
        bb = self.fig_3d.bbox            # same pixel units as mouse events
        return np.array([px[0] / max(bb.width, 1), px[1] / max(bb.height, 1)], float)

    def v3_fit(self):
        self._v3["pos"] = [0.0, 0.0, 1.0, 1.0]
        self._apply_v3()

    def v3_zoom_by(self, f, at_px=None):
        x0, y0, w, h = self._v3["pos"]
        nw = float(np.clip(w * f, 0.05, 200.0))
        f = nw / w
        p = np.array([0.5, 0.5]) if at_px is None else self._v3_fig_frac(at_px)
        # keep the figure point under the cursor fixed
        nx0 = p[0] - (p[0] - x0) * f
        ny0 = p[1] - (p[1] - y0) * f
        self._v3["pos"] = [nx0, ny0, w * f, h * f]
        self._apply_v3()

    def v3_roll_by(self, d):
        self._v3["roll"] = (self._v3["roll"] + d + 180) % 360 - 180
        self._apply_v3()

    def v3_std_view(self, name):
        el, az = self.STD_VIEWS[name]
        if self.model.side_sign() > 0 and name in ("Isometric", "Trimetric", "Dimetric"):
            az = -az                       # keep looking at the front-outboard corner of a +Y wing
        self._v3.update(elev=el, azim=az, roll=0.0)
        self._apply_v3()
        self.set_status(f"View: {name}")

    def v3_normal_to_plane(self):
        sg = self.model.side_sign()
        self._v3.update(elev=0.0, azim=-90.0 if sg < 0 else 90.0, roll=0.0)
        self._v3["pos"] = [0.0, 0.0, 1.0, 1.0]
        self._apply_v3()
        self.set_status("View: normal to the profile planes (looking inboard)")

    def show_view_selector(self, at=None):
        """SolidWorks-style View Orientation popup (Space bar)."""
        if getattr(self, "_vsel", None) is not None and self._vsel.winfo_exists():
            self._vsel.destroy()
        w = tk.Toplevel(self)
        self._vsel = w
        w.title("View orientation")
        w.transient(self)
        w.resizable(False, False)
        if at is None:
            at = (self.winfo_pointerx() - 150, self.winfo_pointery() - 120)
        w.geometry(f"+{max(0, int(at[0]))}+{max(0, int(at[1]))}")

        def go(fn):
            fn()
            w.destroy()
        cube = ttk.LabelFrame(w, text="Standard views")
        cube.pack(padx=8, pady=6)
        layout = {"Top": (0, 1), "Left": (1, 0), "Front": (1, 1), "Right": (1, 2), "Back": (1, 3),
                  "Bottom": (2, 1)}
        for name, (r, c) in layout.items():
            ttk.Button(cube, text=name, width=9, command=lambda n=name: go(lambda: self.v3_std_view(n))).grid(
                row=r, column=c, padx=2, pady=2)
        f2 = ttk.Frame(w)
        f2.pack(padx=8, pady=2, fill="x")
        for i, name in enumerate(("Isometric", "Trimetric", "Dimetric")):
            ttk.Button(f2, text=name, command=lambda n=name: go(lambda: self.v3_std_view(n))).grid(
                row=0, column=i, sticky="we", padx=2)
        ttk.Button(f2, text="Normal to profile planes", command=lambda: go(self.v3_normal_to_plane)).grid(
            row=1, column=0, columnspan=2, sticky="we", padx=2, pady=2)
        ttk.Button(f2, text="Zoom to fit", command=lambda: go(self.v3_fit)).grid(row=1, column=2, sticky="we",
                                                                                padx=2, pady=2)
        sv = ttk.LabelFrame(w, text="Saved views")
        sv.pack(padx=8, pady=6, fill="x")
        for i, (nm, state) in enumerate(self._saved_views.items()):
            ttk.Button(sv, text=nm, command=lambda st=state: go(lambda: self._restore_view(st))).grid(
                row=i // 3, column=i % 3, sticky="we", padx=2, pady=1)

        def save():
            nm = simpledialog.askstring(APP, "Name for this view:", parent=w)
            if nm:
                st = dict(self._v3)
                st["pos"] = list(st["pos"])
                self._saved_views[nm] = st
                self.set_status(f"Saved view '{nm}'")
            w.destroy()
        ttk.Button(sv, text="Save current view...", command=save).grid(row=99, column=0, columnspan=3,
                                                                       sticky="we", padx=2, pady=3)
        w.bind("<Escape>", lambda e: w.destroy())
        w.bind("<space>", lambda e: w.destroy())
        w.focus_set()

    def _restore_view(self, st):
        self._v3.update({k: (list(v) if isinstance(v, list) else v) for k, v in st.items()})
        self._apply_v3()

    def on3_press(self, ev):
        self.cv_3d.get_tk_widget().focus_set()
        if ev.inaxes is not self.ax_3d:
            return
        mods = self._mods(ev)
        if ev.button == 2 and ev.dblclick:
            self.v3_fit()
            return
        if ev.button == 3 or (ev.button == 2 and "ctrl" in mods) or (ev.button == 1 and "ctrl" in mods):
            mode = "pan"
        elif "shift" in mods:
            mode = "zoom"
        elif "alt" in mods:
            mode = "roll"
        else:
            mode = "rotate"
        self._v3_drag = {"mode": mode, "x": ev.x, "y": ev.y, "v": dict(self._v3),
                         "pos": list(self._v3["pos"])}

    def on3_motion(self, ev):
        d = self._v3_drag
        if not d or ev.x is None:
            return
        dx, dy = ev.x - d["x"], ev.y - d["y"]
        v, v0 = self._v3, d["v"]
        if d["mode"] == "rotate":
            v["azim"] = v0["azim"] - dx * 0.4
            v["elev"] = float(np.clip(v0["elev"] - dy * 0.4, -90, 90))
        elif d["mode"] == "roll":
            v["roll"] = v0["roll"] + dx * 0.4
        elif d["mode"] == "zoom":
            x0, y0, w, h = d["pos"]
            f = float(np.clip(1.01 ** dy, 0.05 / w, 200.0 / w))
            c = self._v3_fig_frac((d["x"], d["y"]))
            v["pos"] = [c[0] - (c[0] - x0) * f, c[1] - (c[1] - y0) * f, w * f, h * f]
        elif d["mode"] == "pan":
            fx, fy = self._v3_fig_frac((dx, dy))
            x0, y0, w, h = d["pos"]
            v["pos"] = [x0 + fx, y0 + fy, w, h]
        self._apply_v3()

    def on3_release(self, ev):
        self._v3_drag = None

    def on3_scroll(self, ev):
        if ev.inaxes is not self.ax_3d:
            return
        self.v3_zoom_by(1.15 if ev.button == "up" else 1 / 1.15, at_px=(ev.x, ev.y))

    def on3_key(self, ev):
        k = ev.key or ""
        base = k.split("+")[-1]
        big = "shift" in k
        v = self._v3
        if base == " " or base == "space":
            self.show_view_selector()
        elif base in ("f", "F"):
            self.v3_fit()
        elif base in ("left", "right"):
            v["azim"] += (90 if big else 15) * (1 if base == "left" else -1)
            self._apply_v3()
        elif base in ("up", "down"):
            v["elev"] = float(np.clip(v["elev"] + (90 if big else 15) * (1 if base == "up" else -1), -90, 90))
            self._apply_v3()
        elif base in ("+", "="):
            self.v3_zoom_by(1.25)
        elif base in ("-", "_"):
            self.v3_zoom_by(1 / 1.25)
        elif base in ("q", "Q"):
            self.v3_roll_by(-15)
        elif base in ("e", "E"):
            self.v3_roll_by(15)

    @staticmethod
    def _add_poly(ax, faces, **kw):
        col = Poly3DCollection(faces, **kw)
        try:
            ax.add_collection3d(col, autolim=False)
        except TypeError:
            ax.add_collection3d(col)

    def redraw_3d(self, force=False):
        if not force and self.nb_view.index("current") != 1:
            self._dirty3d = True
            return
        ax = self.ax_3d
        ax.clear()
        ax.computed_zorder = False
        try:  # our own SolidWorks-style mouse handling replaces matplotlib's
            ax.mouse_init(rotate_btn=[], pan_btn=[], zoom_btn=[])
        except Exception:
            ax.disable_mouse_rotation()
        m = self.model
        sg = m.side_sign()
        sides = [sg, -sg] if self.v3_mirror.get() else [sg]
        sts = m.stations_sorted()
        smooth = m.settings.path_type.startswith("Spline")
        try:
            res = max(2, int(float(self.v3_res.get())))
        except ValueError:
            res = 8
        allP = []
        for ei in range(m.n_elem()):
            c = color(ei)
            if self.v3_surf.get():
                ys = []
                for a, b in zip(sts, sts[1:]):
                    ys.extend(np.linspace(a.y, b.y, res, endpoint=False))
                ys.append(sts[-1].y)
                rows = []
                for y in ys:
                    P = m.section_points3d(ei, m.section_at(ei, y, smooth=smooth), y)
                    step = max(1, len(P) // 120)
                    idx = list(range(0, len(P), step))
                    if idx[-1] != len(P) - 1:
                        idx.append(len(P) - 1)
                    rows.append(P[idx])
                G = np.array(rows)
                GX, GY, GZ = G[:, :, 0], G[:, :, 1], G[:, :, 2]
                for sd in sides:
                    ax.plot_surface(GX, sd * GY, GZ, color=c, alpha=0.85, linewidth=0, antialiased=False,
                                    shade=True, zorder=1)
                allP.append(np.column_stack([GX.ravel(), GY.ravel(), GZ.ravel()]))
            if self.v3_prof.get():
                for st in sts:
                    P = m.section_points3d(ei, st.sections[ei], st.y)
                    for sd in sides:
                        ax.plot(P[:, 0], sd * P[:, 1], P[:, 2], color="k", lw=0.7, zorder=5)
                    allP.append(P)
            if self.v3_path.get() and self.v_pshow.get():
                cp = m.curve_points(ei, m.path_fraction(), densify=max(int(m.settings.path_densify), 40))
                for sd in sides:
                    ax.plot(cp[:, 0], sd * cp[:, 1], cp[:, 2], color="#ff7f0e", lw=1.8, zorder=6)
                    if m.settings.export_guides:
                        for fr in (0.0, 1.0):
                            g = m.curve_points(ei, fr, densify=40)
                            ax.plot(g[:, 0], sd * g[:, 1], g[:, 2], color="0.25", lw=0.8, ls="--", zorder=6)
        ep = m.endplate
        if ep.enabled and self.v3_ep.get():
            ol = m.endplate_outline(spacing=8.0)
            oyi, oyo = m.endplate_faces_at(ol[:, 0], ol[:, 1])
            vv = m.endplate_vertices()
            zs = np.linspace(vv[:, 1].min() + 0.3, vv[:, 1].max() - 0.3, 14)
            rows_x, rows_z = [], []
            for z in zs:
                span = m.endplate_x_span(z)
                if span is not None:
                    rows_x.append(np.linspace(span[0], span[1], 30))
                    rows_z.append(np.full(30, z))
            GX, GZ = np.array(rows_x), np.array(rows_z)
            GYi, GYo = m.endplate_faces_at(GX, GZ)
            for sd in sides:
                for GY in (GYi, GYo):
                    ax.plot_surface(GX, sd * GY, GZ, color="0.6", alpha=0.6, linewidth=0, antialiased=False,
                                    shade=True, zorder=2)
                n = len(ol)
                quads = [[(ol[i, 0], sd * oyi[i], ol[i, 1]), (ol[(i + 1) % n, 0], sd * oyi[(i + 1) % n], ol[(i + 1) % n, 1]),
                          (ol[(i + 1) % n, 0], sd * oyo[(i + 1) % n], ol[(i + 1) % n, 1]), (ol[i, 0], sd * oyo[i], ol[i, 1])]
                         for i in range(n)]
                self._add_poly(ax, quads, facecolor="0.45", edgecolor="none", alpha=0.7, zorder=2)
                ax.plot(ol[:, 0], sd * oyo, ol[:, 1], color="0.25", lw=0.6, zorder=5)
            allP.append(np.column_stack([ol[:, 0], oyo, ol[:, 1]]))
            if ep.footplate:
                fo = m.footplate_outline(spacing=8.0)
                zb = float(m.endplate_vertices()[:, 1].min())
                for sd in sides:
                    for zz in (zb, zb + ep.fp_thickness):
                        self._add_poly(ax, [[(x, sd * y, zz) for x, y in fo]], facecolor="0.4",
                                       edgecolor="0.2", alpha=0.5, zorder=2)
        P = np.vstack(allP) if allP else np.zeros((1, 3))
        x0, x1 = P[:, 0].min(), P[:, 0].max()
        ymax = P[:, 1].max()
        y0, y1 = (min(sides) * ymax, max(sides) * ymax) if len(sides) > 1 else sorted([0, sg * ymax])
        z1 = P[:, 2].max()
        if self.v3_ground.get():
            gx = [x0 - 50, x1 + 50, x1 + 50, x0 - 50]
            gy = [y0 - 20, y0 - 20, y1 + 20, y1 + 20]
            self._add_poly(ax, [list(zip(gx, gy, [0] * 4))], facecolor="#8fbc8f", edgecolor="none",
                           alpha=0.25, zorder=0)
        lo = np.array([x0 - 20, y0 - 20, 0.0])
        hi = np.array([x1 + 20, y1 + 20, z1 + 20])
        self._v3_base = ((lo + hi) / 2, hi - lo)
        try:
            ax.set_box_aspect(tuple(hi - lo), zoom=1.0)
        except TypeError:
            ax.set_box_aspect(tuple(hi - lo))
        ax.set_xlabel("X [mm]")
        ax.set_ylabel("Y [mm]")
        ax.set_zlabel("Z [mm]")
        if not self.v3_axes.get():
            ax.set_axis_off()
        self._apply_v3(draw=False)
        self.cv_3d.draw_idle()
        self._dirty3d = False

    # ================================================================ mouse: side view
    def _px(self, pts):
        return self.ax_side.transData.transform(np.asarray(pts, float))

    def on_side_press(self, ev):
        if ev.inaxes is not self.ax_side or self._tb_active(self.tb_side) or ev.xdata is None:
            return
        self.cv_side.get_tk_widget().focus_set()
        m = self.model
        ep = m.endplate
        if self.v_ep_edit.get() and ep.enabled and self.v_show_ep.get():
            if ep.shape != "Custom":
                self.push_undo()
                m.to_custom_endplate()
                self.refresh_fields()
            v = np.array(ep.custom_pts, float)
            dpx = np.hypot(*(self._px(v) - np.array([ev.x, ev.y])).T)
            i = int(np.argmin(dpx))
            if ev.button == 3 and dpx[i] < 10:
                if len(ep.custom_pts) <= 3:
                    self.set_status("Endplate needs at least 3 corner points")
                    return
                self.push_undo()
                del ep.custom_pts[i]
                self.refresh_after_edit()
                return
            if ev.button == 1 and ev.dblclick:
                # insert a point on the nearest edge
                best, bi = 1e18, 0
                p = np.array([ev.xdata, ev.ydata])
                for k in range(len(v)):
                    a, b = v[k], v[(k + 1) % len(v)]
                    t = np.clip(np.dot(p - a, b - a) / max(np.dot(b - a, b - a), 1e-9), 0, 1)
                    d = np.linalg.norm(a + t * (b - a) - p)
                    if d < best:
                        best, bi = d, k
                self.push_undo()
                ep.custom_pts.insert(bi + 1, [float(ev.xdata), float(ev.ydata)])
                self.refresh_after_edit()
                return
            if ev.button == 1 and dpx[i] < 10:
                self.push_undo()
                self._drag = {"type": "ep", "i": i}
                return
        if ev.button != 1:
            return
        st = self.cur_station
        loops = self._loops(st)
        hit = None
        for ei in reversed(range(len(loops))):
            if MplPath(np.column_stack(loops[ei])).contains_point((ev.xdata, ev.ydata)):
                hit = ei
                break
        if hit is None:
            best = 1e18
            for ei, (X, Z) in enumerate(loops):
                d = np.hypot(*(self._px(np.column_stack([X, Z])) - np.array([ev.x, ev.y])).T).min()
                if d < best:
                    best, hit = d, ei
            if best > 14:
                hit = None
        if hit is None:
            return
        self.sel_elem = hit
        self.push_undo()
        targets = m.stations if self.v_allst.get() else [st]
        self._drag = {"type": "el", "ei": hit, "x0": ev.xdata, "z0": ev.ydata,
                      "start": [(s, s.sections[hit].x_le, s.sections[hit].z_le) for s in targets]}
        self.refresh_lists()
        self.refresh_fields()
        self.redraw_side()

    def on_side_motion(self, ev):
        if ev.inaxes is self.ax_side and ev.xdata is not None:
            self.mouse_var.set(f"X = {ev.xdata:8.2f}   Z = {ev.ydata:8.2f} mm")
        d = self._drag
        if not d or ev.xdata is None or ev.inaxes is not self.ax_side:
            return
        if d["type"] == "el":
            dx, dz = ev.xdata - d["x0"], ev.ydata - d["z0"]
            mods = self._mods(ev)
            if "shift" in mods:  # constrain to dominant axis
                if abs(dx) > abs(dz):
                    dz = 0
                else:
                    dx = 0
            for s, x, z in d["start"]:
                s.sections[d["ei"]].x_le = round(x + dx, 3)
                s.sections[d["ei"]].z_le = round(z + dz, 3)
        elif d["type"] == "ep":
            self.model.endplate.custom_pts[d["i"]] = [round(float(ev.xdata), 3), round(float(ev.ydata), 3)]
        self.redraw_side()

    def on_side_release(self, ev):
        if self._drag:
            self._drag = None
            self.refresh_after_edit()

    @staticmethod
    def _mods(ev):
        mods = set()
        mm = getattr(ev, "modifiers", None)
        if mm:
            mods |= {str(x) for x in mm}
        k = ev.key or ""
        if "shift" in k:
            mods.add("shift")
        if "control" in k or "ctrl" in k:
            mods.add("ctrl")
        if "alt" in k:
            mods.add("alt")
        return mods

    def on_side_scroll(self, ev):
        if ev.inaxes is not self.ax_side:
            return
        m = self.model
        mods = self._mods(ev)
        sgn = 1 if ev.button == "up" else -1
        pf = PIVOT_FRAC[self.v_pivot.get()]
        targets = m.stations if self.v_allst.get() else [self.cur_station]
        if "ctrl" in mods:
            self.push_undo("chord")
            step = (1.0 if "shift" in mods else 5.0) * sgn
            for s in targets:
                sec = s.sections[self.sel_elem]
                m.set_chord_angle(sec, sec.chord + step, sec.angle, pf)
            self.set_status(f"Chord {'+' if sgn > 0 else '-'}{abs(step):g} mm")
        else:
            self.push_undo("angle")
            step = (0.1 if "shift" in mods else 0.5) * sgn
            for s in targets:
                sec = s.sections[self.sel_elem]
                m.set_chord_angle(sec, sec.chord, round(sec.angle + step, 4), pf)
            self.set_status(f"Angle {'+' if sgn > 0 else '-'}{abs(step):g} deg about {self.v_pivot.get()}")
        self.refresh_after_edit()

    def on_side_key(self, ev):
        k = ev.key or ""
        base = k.split("+")[-1]
        if base not in ("left", "right", "up", "down"):
            return
        step = 0.1 if "shift" in k else 1.0
        dx = {"left": -step, "right": step}.get(base, 0.0)
        dz = {"down": -step, "up": step}.get(base, 0.0)
        self.push_undo("nudge")
        targets = self.model.stations if self.v_allst.get() else [self.cur_station]
        for s in targets:
            s.sections[self.sel_elem].x_le += dx
            s.sections[self.sel_elem].z_le += dz
        self.refresh_after_edit()

    def refresh_after_edit(self):
        self.refresh_fields()
        self.redraw_side()
        self._dirty3d = True
        if self.nb_view.index("current") == 2:
            self.redraw_plan()

    # ================================================================ selection
    def _select_station_name(self, label):
        for st in self.model.stations_sorted():
            if self.station_label(st) == label:
                self.cur_station = st
        self.refresh_lists()
        self.refresh_fields()
        self.redraw_side()
        if self.nb_view.index("current") == 2:
            self.redraw_plan()

    def _step_station(self, d):
        sts = self.model.stations_sorted()
        i = (sts.index(self.cur_station) + d) % len(sts)
        self.cur_station = sts[i]
        self.refresh_lists()
        self.refresh_fields()
        self.redraw_side()

    def _on_tree_el(self, _):
        sel = self.tree_el.selection()
        if sel and int(sel[0]) != self.sel_elem:
            self.sel_elem = int(sel[0])
            self.refresh_lists()
            self.refresh_fields()
            self.redraw_side()

    def _on_tree_st(self, _):
        sel = self.tree_st.selection()
        if not sel:
            return
        st = self.model.stations_sorted()[int(sel[0])]
        if st is not self.cur_station:
            self.cur_station = st
            self.refresh_lists()
            self.refresh_fields()
            self.redraw_side()

    def _on_sec_station(self):
        self._select_station_name(self.v_sec_st.get())

    def _on_sec_elem(self):
        lab = self.v_sec_el.get()
        self.sel_elem = int(lab.split()[0][1:]) - 1
        self.refresh_lists()
        self.refresh_fields()
        self.redraw_side()

    # ================================================================ actions: wing
    def apply_preset(self):
        if not messagebox.askyesno(APP, f"Replace the current wing with the preset\n'{self.v_preset.get()}'?"):
            return
        self.push_undo()
        keep = self.model.settings
        self.model.load_preset(self.v_preset.get())
        self.model.settings = keep
        self.cur_station = self.model.mid()
        self.sel_elem = 0
        self.refresh_all(fit=True)
        self.set_status(f"Loaded preset: {self.v_preset.get()}")

    def new_from_preset(self):
        self.nb_left.select(0)
        self.apply_preset()

    def apply_general(self):
        def f():
            s = self.model.settings
            s.wing_name = self.v_wname.get().strip() or "FrontWing"
            n = int(fnum(self.v_npts, "Points per surface"))
            if not 20 <= n <= 1000:
                raise ValueError("Points per surface must be between 20 and 1000")
            s.n_pts = n
            s.side = self.v_side.get()
            s.min_clearance = fnum(self.v_minclr, "Min ground clearance")
            self.model._cache.clear()
        self.push_undo()
        if self.guard(f):
            self.refresh_all()
            self.set_status("General settings applied")

    def apply_element(self):
        def f():
            e = self.model.elements[self.sel_elem]
            e.name = self.v_el_name.get().strip() or e.name
            e.kind = self.v_el_kind.get()
            e.code = self.v_el_code.get().strip()
            e.cm_thickness = fnum(self.v_el_cmt, "Max thickness")
            e.cm_camber = fnum(self.v_el_cmc, "Max camber")
            e.kt_te_angle = fnum(self.v_el_kte, "K-T trailing edge angle")
            e.inverted = bool(self.v_el_inv.get())
            e.te_thickness = max(0.0, fnum(self.v_el_te, "TE thickness"))
            self.model.validate_element(e)
        self.push_undo()
        if self.guard(f):
            self.refresh_all()
            self.set_status("Element updated")

    def _on_kind(self):
        k = self.v_el_kind.get()
        code = self.v_el_code.get().strip()
        if k == "NACA 5-digit":
            self.cb_el_code["values"] = COMMON_NACA5
            if len(code) != 5:
                self.v_el_code.set("23012")
        elif k == "NACA 4-digit":
            self.cb_el_code["values"] = COMMON_NACA
            if len(code) != 4:
                self.v_el_code.set("4412")
        elif k == "Imported .dat" and not self.model.elements[self.sel_elem].dat_upper:
            self.import_dat()
            return
        self.apply_element()

    def import_dat(self, path=None):
        if not path:
            path = filedialog.askopenfilename(title="Import aerofoil .dat",
                                              filetypes=[("Aerofoil files", "*.dat *.txt *.csv"), ("All", "*.*")])
        if not path:
            return

        def f():
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                up, lo = parse_dat(fh.read())
            e = self.model.elements[self.sel_elem]
            e.kind = "Imported .dat"
            e.dat_name = os.path.splitext(os.path.basename(path))[0]
            e.dat_upper = up.tolist()
            e.dat_lower = lo.tolist()
            self.model.validate_element(e)
        self.push_undo()
        if self.guard(f):
            self.refresh_all()
            self.set_status(f"Imported {os.path.basename(path)}")

    def add_element(self):
        self.push_undo()
        if self.guard(lambda: self.model.add_element()):
            self.sel_elem = self.model.n_elem() - 1
            self.refresh_all(fit=True)

    def remove_element(self):
        if not messagebox.askyesno(APP, f"Remove element '{self.model.elements[self.sel_elem].name}'?"):
            return
        self.push_undo()
        if self.guard(lambda: self.model.remove_element(self.sel_elem)):
            self.sel_elem = max(0, self.sel_elem - 1)
            self.refresh_all()

    # ================================================================ actions: planes
    def apply_station(self):
        def f():
            st = self.cur_station
            st.name = self.v_st_name.get().strip() or st.name
            y = fnum(self.v_st_y, "Y")
            if abs(y - st.y) > 1e-9:
                self.model.set_station_y(st, y)
        self.push_undo()
        if self.guard(f):
            self.refresh_all()

    def add_station_mid(self):
        sts = self.model.stations_sorted()
        i = sts.index(self.cur_station)
        if i == len(sts) - 1:
            i -= 1
        y = 0.5 * (sts[i].y + sts[i + 1].y)
        self.push_undo()
        if self.guard(lambda: setattr(self, "cur_station", self.model.add_station(round(y, 2)))):
            self.refresh_all()
            self.set_status(f"Added plane at Y = {y:.1f} mm")

    def add_station_at(self):
        y = simpledialog.askfloat(APP, "Distance of the new plane from the car centreline [mm]:", parent=self)
        if y is None:
            return
        self.push_undo()
        if self.guard(lambda: setattr(self, "cur_station", self.model.add_station(y))):
            self.refresh_all()

    def delete_station(self):
        st = self.cur_station
        self.push_undo()
        if self.guard(lambda: self.model.delete_station(st)):
            self.cur_station = self.model.mid()
            self.refresh_all()

    def reinterp(self):
        if not messagebox.askyesno(APP, "Overwrite every in-between plane with a straight-line blend of "
                                        "the midplane and endplate profiles?"):
            return
        self.push_undo()
        if self.guard(self.model.reinterpolate_intermediates):
            self.refresh_all()

    def offset_mid(self):
        def f():
            self.model.offset_midplane(fnum(self.v_off_dx, "dX"), fnum(self.v_off_dz, "dZ"),
                                       fnum(self.v_off_da, "d angle"), fnum(self.v_off_dy, "dY"),
                                       PIVOT_FRAC[self.v_pivot.get()])
        self.push_undo()
        if self.guard(f):
            self.cur_station = self.model.mid()
            self.refresh_all()
            self.set_status("Midplane profile offset")

    def copy_mid(self):
        def f():
            mid = self.model.mid()
            st = self.model.add_station(mid.y + fnum(self.v_copy_dy, "offset"), name="Midplane_offset",
                                        copy_from=mid)
            self.cur_station = st
        self.push_undo()
        if self.guard(f):
            self.refresh_all()

    def apply_planform(self):
        def f():
            sel = self.v_pf_el.get()
            eis = range(self.model.n_elem()) if sel == "All elements" else [int(sel.split()[0][1:]) - 1]
            taper = fnum(self.v_pf_taper, "taper")
            if taper <= 0:
                raise ValueError("Taper must be > 0")
            self.model.apply_planform(list(eis), fnum(self.v_pf_sweep, "sweep"), fnum(self.v_pf_dih, "dihedral"),
                                      taper, fnum(self.v_pf_twist, "twist"))
        self.push_undo()
        if self.guard(f):
            self.refresh_all()
            self.set_status("Planform applied")

    def apply_tip_curl(self):
        def f():
            sel = self.v_tc_el.get()
            eis = list(range(self.model.n_elem())) if sel == "All elements" else [int(sel.split()[0][1:]) - 1]
            R = self.model.apply_tip_curl(eis, fnum(self.v_tc_start, "curl start"),
                                          fnum(self.v_tc_angle, "curl angle"), int(fnum(self.v_tc_n, "planes")))
            self.set_status(f"Tip curl applied (arc radius {R:.0f} mm) - see the 3D view")
        self.push_undo()
        if self.guard(f):
            self.refresh_all()
            self._dirty3d = True

    # ================================================================ actions: section
    def apply_section(self):
        def f():
            m = self.model
            ei = self.sel_elem
            sec = self.cur_station.sections[ei]
            new = dict(chord=fnum(self.v_chord, "Chord"), angle=fnum(self.v_angle, "Angle"),
                       x_le=fnum(self.v_xle, "LE X"), z_le=fnum(self.v_zle, "LE Z"),
                       camber_scale=fnum(self.v_cam, "Camber scale"),
                       thickness_scale=fnum(self.v_thk, "Thickness scale"),
                       curl=fnum(self.v_curl, "Curl"))
            if new["chord"] <= 0:
                raise ValueError("Chord must be > 0")
            pf = PIVOT_FRAC[self.v_pivot.get()]
            old = dict(chord=sec.chord, angle=sec.angle, x_le=sec.x_le, z_le=sec.z_le,
                       camber_scale=sec.camber_scale, thickness_scale=sec.thickness_scale, curl=sec.curl)
            delta = {k: new[k] - old[k] for k in new}
            targets = m.stations if self.v_allst.get() else [self.cur_station]
            for s in targets:
                t = s.sections[ei]
                t.x_le += delta["x_le"]
                t.z_le += delta["z_le"]
                t.camber_scale = max(0.0, t.camber_scale + delta["camber_scale"])
                t.thickness_scale = max(0.05, t.thickness_scale + delta["thickness_scale"])
                t.curl = float(np.clip(t.curl + delta["curl"], -90.0, 90.0))
                if abs(delta["chord"]) > 1e-9 or abs(delta["angle"]) > 1e-9:
                    m.set_chord_angle(t, t.chord + delta["chord"], t.angle + delta["angle"], pf)
        self.push_undo()
        if self.guard(f):
            self.refresh_all()
            self.set_status("Section applied")

    def copy_section_all(self):
        if not messagebox.askyesno(APP, f"Copy every element's profile on '{self.cur_station.name}' to ALL "
                                        f"other planes?"):
            return
        import copy as _c
        self.push_undo()
        for s in self.model.stations:
            if s is not self.cur_station:
                s.sections = _c.deepcopy(self.cur_station.sections)
        self.refresh_all()

    def place_elem(self):
        def f():
            targets = self.model.stations if self.v_allst.get() else [self.cur_station]
            for s in targets:
                self.model.place_element(self.sel_elem, s, fnum(self.v_gap, "gap"), fnum(self.v_ovl, "overlap"))
        self.push_undo()
        if self.guard(f):
            self.refresh_all()

    # ================================================================ actions: endplate
    def apply_endplate(self):
        def f():
            ep = self.model.endplate
            for k, v in self.ep_vars.items():
                if isinstance(v, tk.BooleanVar):
                    setattr(ep, k, bool(v.get()))
                elif k == "shape":
                    if v.get() == "Custom" and ep.shape != "Custom" and len(ep.custom_pts) < 3:
                        self.model.to_custom_endplate()
                    ep.shape = v.get()
                elif k == "section":
                    ep.section = v.get()
                elif k == "n_slices":
                    ep.n_slices = max(2, min(40, int(fnum(v, "loft sections"))))
                else:
                    setattr(ep, k, fnum(v, k))
            if not 0 <= ep.rear_curve_start < 100 or not 0 < ep.front_curve_end <= 100:
                raise ValueError("Curve start / end must be a % of the endplate length (0-100)")
            if ep.shape != "Custom" and ep.z_top <= ep.z_bottom:
                raise ValueError("Endplate top Z must be above bottom Z")
            if ep.shape != "Custom" and ep.x_rear <= ep.x_front:
                raise ValueError("Endplate rear X must be behind front X")
        self.push_undo()
        if self.guard(f):
            self.refresh_all()
            self.set_status("Endplate updated")

    def apply_ep_preset(self):
        vals = EP_PLAN_PRESETS[self.v_ep_preset.get()]
        keys = ("toe_angle", "toe_pivot_pct", "rear_curve_offset", "rear_curve_start",
                "front_curve_offset", "front_curve_end", "cant_angle")
        for k, val in zip(keys, vals):
            self.ep_vars[k].set(fmt(val, 2))
        self.apply_endplate()
        if self.nb_view.index("current") == 0:
            self.nb_view.select(2)

    def autofit_ep(self):
        def f():
            ep = self.model.endplate
            for k in ("margin_front", "margin_rear", "margin_top"):
                setattr(ep, k, fnum(self.ep_vars[k], k))
            self.model.autofit_endplate()
        self.push_undo()
        if self.guard(f):
            self.refresh_all(fit=True)

    def ep_to_custom(self):
        self.push_undo()
        self.model.to_custom_endplate()
        self.v_ep_edit.set(True)
        self.refresh_all()
        self.nb_view.select(0)
        self.set_status("Endplate is now Custom - drag the orange corner points in the Side view")

    def set_rh(self):
        def f():
            dz = self.model.set_ride_height(fnum(self.v_rh, "ride height"))
            self.set_status(f"Wing moved {dz:+.2f} mm in Z")
        self.push_undo()
        if self.guard(f):
            self.refresh_all(fit=True)

    # ================================================================ actions: path / export
    def apply_path(self):
        def f():
            s = self.model.settings
            s.path_ref = self.v_pref.get()
            s.path_custom_pct = fnum(self.v_pcust, "custom %")
            s.path_type = self.v_ptype.get()
            s.path_densify = max(0, int(fnum(self.v_pdens, "points")))
            s.export_guides = bool(self.v_pguides.get())
        self.push_undo()
        if self.guard(f):
            self.refresh_all()

    def browse_dir(self):
        d = filedialog.askdirectory(title="Export folder")
        if d:
            self.v_dir.set(d)

    def _read_export_settings(self):
        s = self.model.settings
        s.export_dir = self.v_dir.get().strip()
        s.units = self.v_units.get()
        s.decimals = int(fnum(self.v_dec, "decimals"))
        s.delimiter = self.v_delim.get()
        s.close_blunt_te = bool(self.v_closete.get())
        s.off_x = fnum(self.v_ox, "X offset")
        s.off_y = fnum(self.v_oy, "Y offset")
        s.off_z = fnum(self.v_oz, "Z offset")
        s.step_both_sides = bool(self.v_step_both.get())
        s.place_mode = self.v_place.get() or s.place_mode
        s.car_front_x = fnum(self.v_cfx, "Car front X")
        s.car_front_y = fnum(self.v_cfy, "Car front Y")
        s.car_front_z = fnum(self.v_cfz, "Car front Z")
        s.car_front_height = fnum(self.v_cfh, "Front point height above ground")
        s.car_x_dir = self.v_cxdir.get() or s.car_x_dir
        s.wing_gap_front = fnum(self.v_wgap, "Wing front behind car front")

    def _show_place_frames(self):
        rel = str(self.v_place.get()).startswith("Relative")
        if rel:
            self.fr_off.grid_remove()
            self.fr_car.grid()
        else:
            self.fr_car.grid_remove()
            self.fr_off.grid()

    def _on_place_mode(self):
        self._show_place_frames()
        self.update_placement()

    def _place_text(self):
        try:
            p = self.model.placement_summary()
            lo, hi = p["lo"], p["hi"]
            u = self.model.settings.units
            k = 0.001 if u == "m" else 1.0
            self.v_place_info.set(
                f"Exported wing in car coordinates [{u}]:\n"
                f"  X {lo[0]*k:10.4g} .. {hi[0]*k:10.4g}\n"
                f"  Y {lo[1]*k:10.4g} .. {hi[1]*k:10.4g}\n"
                f"  Z {lo[2]*k:10.4g} .. {hi[2]*k:10.4g}\n"
                f"  wing front at X = {p['front_x']*k:.4g}, ground Z = {p['ground_z']*k:.4g}, "
                f"centreline Y = {p['centre_y']*k:.4g}")
        except Exception as ex:  # noqa
            self.v_place_info.set(f"(placement error: {ex})")

    def update_placement(self):
        try:
            self._read_export_settings()
        except Exception as ex:  # noqa
            messagebox.showerror(APP, str(ex))
            return
        self._place_text()
        self.set_status("Placement updated")

    def do_export(self):
        try:
            self._read_export_settings()
            d = self.model.settings.export_dir
            if not d:
                d = filedialog.askdirectory(title="Choose export folder")
                if not d:
                    return
                self.model.settings.export_dir = d
                self.v_dir.set(d)
            root, files = self.model.export(d, {k: v.get() for k, v in self.ex_vars.items()})
        except Exception as ex:
            messagebox.showerror(APP, f"Export failed:\n{ex}")
            traceback.print_exc()
            return
        rel = [os.path.relpath(f, root) for f in files]
        self.txt_export.delete("1.0", "end")
        notes = getattr(self.model, "last_notes", [])
        self.txt_export.insert("1.0", f"{len(files)} files written to\n{root}\n\n" +
                               ("\n".join(notes) + "\n\n" if notes else "") + "\n".join(rel))
        if any("failed" in n for n in notes):
            messagebox.showwarning(APP, "\n".join(notes))
        self.set_status(f"Exported {len(files)} files to {root}")
        if messagebox.askyesno(APP, f"Exported {len(files)} files to:\n{root}\n\nOpen the folder?"):
            try:
                if sys.platform.startswith("win"):
                    os.startfile(root)  # noqa
                elif sys.platform == "darwin":
                    os.system(f'open "{root}"')
                else:
                    os.system(f'xdg-open "{root}" &')
            except Exception:
                pass

    # ================================================================ project files
    def save_project(self, as_new=False):
        try:
            self._read_export_settings()
        except Exception:
            pass
        path = self._project_path
        if as_new or not path:
            path = filedialog.asksaveasfilename(title="Save project", defaultextension=".fwd.json",
                                                initialfile=f"{self.model.settings.wing_name}.fwd.json",
                                                filetypes=[("Front wing project", "*.fwd.json *.json")])
            if not path:
                return
        try:
            self.model.save(path)
            self._project_path = path
            self.set_status(f"Saved {path}")
            self.title(f"{APP} v{VERSION} - {os.path.basename(path)}")
        except Exception as ex:
            messagebox.showerror(APP, f"Save failed:\n{ex}")

    def open_project(self, path=None):
        if not path:
            path = filedialog.askopenfilename(title="Open project",
                                              filetypes=[("Front wing project", "*.fwd.json *.json"), ("All", "*.*")])
        if not path:
            return
        self.push_undo()
        if self.guard(lambda: self.model.load(path)):
            self._project_path = path
            self.cur_station = self.model.mid()
            self.sel_elem = 0
            self.refresh_all(fit=True)
            self.title(f"{APP} v{VERSION} - {os.path.basename(path)}")
            self.set_status(f"Opened {path}")

    # ================================================================ drag & drop
    def _setup_drag_drop(self):
        self._dnd_ok = False
        if not HAS_DND:
            return
        try:
            TkinterDnD.require(self)
        except Exception as ex:  # noqa
            print("Drag & drop unavailable:", ex)
            return

        def register(w):
            try:
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>", self._on_drop)
                w.dnd_bind("<<DropEnter>>", self._on_drop_enter)
                w.dnd_bind("<<DropLeave>>", self._on_drop_leave)
            except Exception:
                pass
            for c in w.winfo_children():
                if not isinstance(c, (tk.Toplevel, tk.Menu)):
                    register(c)
        register(self)
        self._dnd_ok = True
        self.set_status("Ready - drag a project (.fwd.json) or aerofoil (.dat) onto the window to open it")

    def _on_drop_enter(self, event):
        self.set_status("Release to open: project (.json) or aerofoil (.dat / .txt)")
        return event.action

    def _on_drop_leave(self, event):
        self.set_status("Ready")
        return event.action

    def _on_drop(self, event):
        paths = list(self.tk.splitlist(event.data))
        self.after(20, lambda: self.open_dropped(paths))
        return event.action

    def open_dropped(self, paths):
        """Open files dropped on the window (or passed on the command line)."""
        files = [p for p in paths if os.path.isfile(p)]
        if not files:
            self.set_status("Nothing to open (drop files, not folders)")
            return
        images = [p for p in files if os.path.splitext(p)[1].lower() in IMAGE_EXT]
        if images:
            self.nb_left.select(self.ai_panel)
            self.ai_panel.attach(images)
            self.set_status(f"{len(images)} photo(s) attached to the AI request")
            files = [p for p in files if p not in images]
            if not files:
                return
        projects = [p for p in files if p.lower().endswith(".json")]
        foils = [p for p in files if os.path.splitext(p)[1].lower() in (".dat", ".txt", ".csv")]
        other = [p for p in files if p not in projects and p not in foils]
        if projects:
            self.open_project(projects[0])
            if len(projects) > 1:
                messagebox.showinfo(APP, f"Opened {os.path.basename(projects[0])}.\n"
                                         f"Only one project can be open at a time.")
        elif foils:
            name = self.model.elements[self.sel_elem].name
            if len(foils) > 1:
                messagebox.showinfo(APP, "Drop one aerofoil file at a time - it is applied to the selected "
                                         "element.")
                return
            if messagebox.askyesno(APP, f"Use aerofoil '{os.path.basename(foils[0])}' for element '{name}'?"):
                self.import_dat(foils[0])
        if other:
            messagebox.showwarning(APP, "Not opened (unsupported type):\n" +
                                   "\n".join(os.path.basename(p) for p in other) +
                                   "\n\nDrop a project (.fwd.json), an aerofoil (.dat / .txt) or reference photos for the AI.")

    def forget_ai_keys(self):
        cfg = ai_assistant.load_settings()
        cfg["keys"] = {}
        ai_assistant.save_settings(cfg)
        self.ai_panel.cfg = cfg
        self.ai_panel.v_key.set("")
        messagebox.showinfo(APP, "Saved API keys were removed from this PC.")

    # ================================================================ help
    def _text_window(self, title, text):
        w = tk.Toplevel(self)
        w.title(title)
        w.geometry("760x620")
        t = tk.Text(w, wrap="word", font=("Consolas", 9))
        t.pack(fill="both", expand=True)
        t.insert("1.0", text)
        t.configure(state="disabled")

    def show_sw_help(self):
        self._text_window("SolidWorks import steps", solidworks_guide(self.model))

    def show_controls(self):
        self._text_window("Controls", """SIDE PROFILE VIEW (X-Z)
  Plane drop-down / < > buttons ... choose which profile plane you are editing
  Left click on an element ......... select it
  Left drag ........................ move the element (Shift = lock to one axis)
  Mouse wheel ...................... change angle 0.5 deg (Shift: 0.1 deg)
  Ctrl + wheel ..................... change chord 5 mm (Ctrl+Shift: 1 mm)
  Arrow keys ....................... nudge 1 mm (Shift: 0.1 mm) - click the plot first
  Pivot for angle/chord ............ Section tab > 'Rotate / scale about'
  'Apply changes to ALL planes' .... drags, wheel and edits hit every plane at once
  Toolbar magnifier / pan .......... zoom & pan (switch them off again to edit)
  Fit view ......................... reset zoom

ENDPLATE (Endplate tab > tick 'Drag corner points in Side view')
  Drag orange squares .............. move corners
  Double click near an edge ........ add a corner point
  Right click a corner ............. delete it

PLAN VIEW
  Click near a plane line .......... make it the active plane

3D VIEW (SolidWorks style)
  Middle drag or left drag ......... rotate
  Ctrl+middle drag / right drag .... pan
  Shift+drag or mouse wheel ........ zoom (wheel zooms towards the cursor)
  Alt+drag, Q / E, Tilt buttons .... tilt (roll) the view
  Space ............................ view selector (standard views, saved views)
  F or double middle-click ......... zoom to fit
  Arrow keys ....................... rotate 15 deg (Shift: 90 deg)
  + / - ............................ zoom in / out

GENERAL
  Ctrl+Z / Ctrl+Y undo / redo, Ctrl+S save project, Ctrl+O open, Ctrl+E export
  Drag a project (.fwd.json) onto the window to open it, or an aerofoil (.dat) to
  use it on the selected element. Dragging a project onto the EXE icon works too.
""")

    # ================================================================ updates
    def _toggle_auto_upd(self):
        self._upd_cfg["auto_check"] = bool(self.v_auto_upd.get())
        updater.save_config(self._upd_cfg)

    def _run_bg(self, work, done, poll_ms=150):
        """Run work() in a thread; call done(result, error) back on the Tk thread."""
        box = {}

        def target():
            try:
                box["res"] = work()
            except Exception as ex:  # noqa
                box["err"] = ex
        th = threading.Thread(target=target, daemon=True)
        th.start()

        def poll():
            if th.is_alive():
                self.after(poll_ms, poll)
            else:
                done(box.get("res"), box.get("err"))
        self.after(poll_ms, poll)

    def check_updates(self, silent=False):
        if self._upd_busy:
            return
        self._upd_busy = True
        if not silent:
            self.set_status("Checking for updates...")

        def done(info, err):
            self._upd_busy = False
            if err is not None:
                if not silent:
                    messagebox.showwarning(APP, f"Could not check for updates:\n{err}")
                self.set_status("Update check failed" if not silent else "Ready")
                return
            if updater.is_newer(info["version"], VERSION):
                if silent and info["version"] == self._upd_cfg.get("skip_version"):
                    self.set_status(f"v{info['version']} is available (skipped) - Help > Check for updates")
                    return
                self.set_status(f"Update available: v{info['version']}")
                self.show_update_dialog(info)
            else:
                self.set_status(f"Up to date (v{VERSION})")
                if not silent:
                    messagebox.showinfo(APP, f"You have the latest version (v{VERSION}).")
        self._run_bg(updater.fetch_latest, done)

    def show_update_dialog(self, info):
        w = tk.Toplevel(self)
        w.title("Update available")
        w.transient(self)
        w.resizable(False, False)
        f = ttk.Frame(w, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=f"A new version of {APP} is available", style="Head.TLabel").pack(anchor="w")
        ttk.Label(f, text=f"Installed: v{VERSION}      Latest: v{info['version']}").pack(anchor="w", pady=(4, 6))
        notes = (info.get("notes") or "").strip()
        if notes:
            t = tk.Text(f, height=7, width=64, wrap="word", font=("Segoe UI", 9))
            t.insert("1.0", notes)
            t.configure(state="disabled")
            t.pack(fill="x", pady=4)
        auto = tk.BooleanVar(value=self.v_auto_upd.get())
        ttk.Checkbutton(f, text="Check for updates when the app starts", variable=auto).pack(anchor="w", pady=4)
        bf = ttk.Frame(f)
        bf.pack(fill="x", pady=(6, 0))

        def close(skip=False):
            self.v_auto_upd.set(auto.get())
            self._upd_cfg["auto_check"] = bool(auto.get())
            if skip:
                self._upd_cfg["skip_version"] = info["version"]
            updater.save_config(self._upd_cfg)
            w.destroy()

        if updater.is_frozen() and info.get("url"):
            ttk.Button(bf, text="Update now", style="Accent.TButton",
                       command=lambda: (close(), self.do_update(info))).pack(side="left")
        else:
            ttk.Button(bf, text="Open download page", style="Accent.TButton",
                       command=lambda: (close(), webbrowser.open(info["page"]))).pack(side="left")
        ttk.Button(bf, text="Skip this version", command=lambda: close(skip=True)).pack(side="left", padx=6)
        ttk.Button(bf, text="Later", command=close).pack(side="right")
        w.protocol("WM_DELETE_WINDOW", close)
        w.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - w.winfo_width()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - w.winfo_height()) // 3
        w.geometry(f"+{max(0, x)}+{max(0, y)}")
        w.grab_set()

    def do_update(self, info):
        ans = messagebox.askyesnocancel(APP, f"Update to v{info['version']}.\n\nThe app restarts when the update "
                                             f"is installed. Save your project first?")
        if ans is None:
            return
        if ans:
            self.save_project()
        exe, dest = updater.target_paths()
        state = {"done": 0, "total": info.get("size") or 0, "cancel": False}

        w = tk.Toplevel(self)
        w.title("Updating")
        w.transient(self)
        w.resizable(False, False)
        f = ttk.Frame(w, padding=14)
        f.pack(fill="both", expand=True)
        lab = tk.StringVar(value=f"Downloading v{info['version']}...")
        ttk.Label(f, textvariable=lab, width=52).pack(anchor="w")
        bar = ttk.Progressbar(f, length=380, mode="determinate", maximum=100)
        bar.pack(pady=8)
        ttk.Button(f, text="Cancel", command=lambda: state.update(cancel=True)).pack(anchor="e")
        w.protocol("WM_DELETE_WINDOW", lambda: state.update(cancel=True))
        w.grab_set()

        def work():
            target = dest
            try:
                with open(target + ".probe", "wb"):
                    pass
                os.remove(target + ".probe")
            except OSError:  # EXE folder not writable -> download to temp
                import tempfile
                target = os.path.join(tempfile.gettempdir(), "FrontWingDesigner_update.exe")
            return updater.download(info["url"], target, info.get("size") or 0,
                                    progress=lambda d, t: state.update(done=d, total=t),
                                    cancelled=lambda: state["cancel"])

        def tick():
            if not w.winfo_exists():
                return
            tot = state["total"] or 1
            bar["value"] = 100.0 * state["done"] / tot
            lab.set(f"Downloading v{info['version']}...  {state['done'] / 1048576:.1f} / {tot / 1048576:.1f} MB")
            self.after(120, tick)

        def done(path, err):
            if w.winfo_exists():
                w.grab_release()
                w.destroy()
            if err is not None:
                for p in (dest, dest + ".part"):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                if not state["cancel"]:
                    messagebox.showerror(APP, f"Update failed:\n{err}\n\nYou can download it manually from\n"
                                              f"{info['page']}")
                return
            try:
                mode = updater.install_and_restart(path)
            except Exception as ex:  # noqa
                messagebox.showerror(APP, f"Could not install the update:\n{ex}\n\nThe new EXE was saved to:\n{path}")
                return
            if mode == "scheduled":
                messagebox.showinfo(APP, "The update will be installed as soon as the app closes, "
                                         "then it will start again automatically.")
            self.destroy()

        tick()
        self._run_bg(work, done)

    def _on_close(self):
        if messagebox.askyesno(APP, "Exit Front Wing Designer?\n(Unsaved changes will be lost)"):
            self.destroy()


def main():
    if sys.platform.startswith("win"):
        try:  # crisp text on high-DPI Windows laptops
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        try:  # own taskbar identity -> our icon, not the Python one
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NB6RULES.FrontWingDesigner")
        except Exception:
            pass
    app = App()
    args = [a for a in sys.argv[1:] if os.path.isfile(a)]
    if args:  # "Open with" / file dragged onto the EXE icon
        app.after(300, lambda: app.open_dropped(args))
    app.mainloop()


if __name__ == "__main__":
    main()
