"""
Front Wing Designer - aero package edition
==========================================
Front wing, rear wing and nose cone for the car, with point clouds + STEP solids for SolidWorks /
Star-CCM+ and a built-in OpenFOAM (WSL) CFD run.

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

from wing_core import (WingModel, ElementDef, Section, Station, PRESETS, REAR_PRESETS, PARTS, COMMON_NACA,
                       COMMON_NACA5, AIRFOIL_KINDS, airfoil_label, PATH_REFS,
                       PATH_TYPES, SIDES, PLACE_MODES, CAR_X_DIRS, EP_SHAPES, EP_SECTIONS, EP_PLAN_PRESETS, PIVOTS,
                       PIVOT_FRAC, VERSION, parse_dat, min_dist, loops_intersect, solidworks_guide, natural_cubic)
from project import AeroProject, axle_behind_front
from nose_core import nose_guide
from ui_widgets import Collapsible, tip, check_menu, setup_styles
from ui_nose import NoseUI
from ui_cfd import CfdUI
from ui_aero2d import Aero2DUI
from ui_help import GuideWindow
import cfd_openfoam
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
PART_MODES = [("front", "Front wing"), ("rear", "Rear wing"), ("nose", "Nose cone"), ("cfd", "CFD")]
MESH_EXTS = (".stl", ".obj", ".ply", ".step", ".stp", ".iges", ".igs")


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
        if self.inner.winfo_reqheight() > self.canvas.winfo_height():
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
class App(tk.Tk, NoseUI, CfdUI, Aero2DUI):
    APP = APP

    def __init__(self):
        super().__init__()
        self.title(f"{APP} v{VERSION}")
        self._set_app_icon()
        self.geometry("1500x920")
        self.minsize(1100, 700)

        self.project = AeroProject()
        self.model: WingModel = self.project.front
        self.part = "front"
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
        self._part_state = {}

        setup_styles(self)
        self._build_menu()
        self._build_layout()
        self.set_part("front", initial=True)
        self.bind_all("<Control-z>", lambda e: self.undo())
        self.bind_all("<Control-y>", lambda e: self.redo())
        self.bind_all("<Control-s>", lambda e: self.save_project())
        self.bind_all("<Control-o>", lambda e: self.open_project())
        self.bind_all("<Control-e>", lambda e: self.do_export())
        for i, (key, _) in enumerate(PART_MODES):
            self.bind_all(f"<Alt-Key-{i + 1}>", lambda e, k=key: self.set_part(k))
        self.bind_all("<Control-i>", lambda e: (self.v_ai.set(not self.v_ai.get()), self.toggle_ai(), "break")[2])
        self.bind_all("<F1>", lambda e: self.open_guide())
        self.bind_all("<KeyPress-m>", self._key_measure)
        self.bind_all("<Control-g>", lambda e: (self.focus_gap(), "break")[1])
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
        self.v_ai = getattr(self, "v_ai", None) or tk.BooleanVar(value=False)
        self._upd_cfg = updater.load_config()
        self.v_auto_upd = tk.BooleanVar(value=bool(self._upd_cfg.get("auto_check", True)))
        mb = tk.Menu(self)
        fm = tk.Menu(mb, tearoff=0)
        fm.add_command(label="New project", command=self.new_project)
        fm.add_command(label="Open project...  (Ctrl+O)", command=self.open_project)
        fm.add_command(label="Save project  (Ctrl+S)", command=self.save_project)
        fm.add_command(label="Save project as...", command=lambda: self.save_project(as_new=True))
        fm.add_separator()
        fm.add_command(label="Export this part  (Ctrl+E)", command=self.do_export)
        fm.add_command(label="Export all parts...", command=self.export_all)
        fm.add_separator()
        fm.add_command(label="Import chassis profile for the nose (DXF / SVG)...",
                       command=lambda: (self.set_part("nose"), self.nose_import()))
        fm.add_separator()
        fm.add_command(label="Exit", command=self._on_close)
        mb.add_cascade(label="File", menu=fm)
        em = tk.Menu(mb, tearoff=0)
        em.add_command(label="Undo  (Ctrl+Z)", command=self.undo)
        em.add_command(label="Redo  (Ctrl+Y)", command=self.redo)
        em.add_separator()
        em.add_command(label="Gap between elements...  (Ctrl+G)", command=self.focus_gap)
        em.add_command(label="Snap all flaps to their slot gaps (all planes)", command=self.snap_all_planes)
        mb.add_cascade(label="Edit", menu=em)
        vm = tk.Menu(mb, tearoff=0)
        for i, (key, lab) in enumerate(PART_MODES):
            vm.add_command(label=f"{lab}   (Alt+{i + 1})", command=lambda k=key: self.set_part(k))
        mb.add_cascade(label="Part", menu=vm)
        am = tk.Menu(mb, tearoff=0)
        am.add_checkbutton(label="AI designer  (Ctrl+I)", variable=self.v_ai, command=self.toggle_ai)
        am.add_command(label="Open AI history folder", command=lambda: self.ai_panel.open_history())
        am.add_command(label="Forget saved API keys", command=self.forget_ai_keys)
        mb.add_cascade(label="AI", menu=am)
        hm = tk.Menu(mb, tearoff=0)
        hm.add_command(label="User guide (step by step, with pictures)  (F1)", command=self.open_guide)
        hm.add_separator()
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
            APP, f"{APP} v{VERSION}\nFront wing, rear wing and nose cone design for SolidWorks / Star-CCM+\n"
                 f"(point clouds, STEP solids) with OpenFOAM CFD in WSL.\n"
                 f"AI edition: the AI designer builds parts from your words and photos.\n\ngithub.com/{updater.REPO}"))
        mb.add_cascade(label="Help", menu=hm)
        self.config(menu=mb)

    # ================================================================ layout
    def _build_layout(self):
        bar = ttk.Frame(self, style="Bar.TFrame", padding=(6, 4))
        bar.pack(fill="x", side="top")
        self.v_part = tk.StringVar(value="front")
        for key, lab in PART_MODES:
            if key == "cfd":
                ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=8)
            rb = ttk.Radiobutton(bar, text=lab, value=key, variable=self.v_part, style="Part.Toolbutton",
                                 command=lambda: self.set_part(self.v_part.get()))
            rb.pack(side="left", padx=2)
        bg = ttk.Button(bar, text="?  User guide", command=self.open_guide)
        bg.pack(side="right", padx=(4, 6))
        tip(bg, "Step-by-step guide with pictures: what every button does (F1)")
        self.v_proj_label = tk.StringVar(value="Untitled project")
        self.v_ai = getattr(self, "v_ai", None) or tk.BooleanVar(value=False)
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=8)
        cb_ai = ttk.Checkbutton(bar, text="AI designer", variable=self.v_ai, style="Part.Toolbutton",
                                command=self.toggle_ai)
        cb_ai.pack(side="left", padx=2)
        tip(cb_ai, "Describe the part you are on (front wing, rear wing or nose cone) in words or photos and the "
                   "AI builds it, using your own API key. Click again to go back to the normal controls. (Ctrl+I)")
        ttk.Label(bar, textvariable=self.v_proj_label, style="Hint.TLabel", background="#f3f4f6").pack(side="right",
                                                                                                    padx=6)

        self.pw = ttk.PanedWindow(self, orient="horizontal")
        self.pw.pack(fill="both", expand=True)
        self.left = ttk.Frame(self.pw, width=480)
        self.right = ttk.Frame(self.pw)
        self.pw.add(self.left, weight=0)
        self.pw.add(self.right, weight=1)
        self._sash_ok = False
        self.pw.bind("<Configure>", self._init_sash, add="+")

        self.nb_left = ttk.Notebook(self.left)
        self._tab_wing()
        self._tab_planes()
        self._tab_section()
        self._tab_endplate()
        self._tab_export()
        self._build_nose_panel(self.left, ScrollFrame)
        self._build_cfd_panel(self.left, ScrollFrame)
        self.ai_panel = AIPanel(self.left, self)

        self.nb_view = ttk.Notebook(self.right)
        self._view_side()
        self._view_3d()
        self._view_plan()
        self._view_front()
        self._view_aero2d()
        self.nb_view.bind("<<NotebookTabChanged>>", lambda e: self._on_view_tab())
        self._build_cfd_views(self.right)

        self.status = tk.StringVar(value="Ready")
        sb = ttk.Frame(self, relief="sunken")
        sb.pack(fill="x", side="bottom", before=self.pw)     # before the panes: never squeezed off-screen
        ttk.Label(sb, textvariable=self.status, anchor="w").pack(side="left", fill="x", expand=True, padx=4)
        self.mouse_var = tk.StringVar(value="")
        ttk.Label(sb, textvariable=self.mouse_var, width=36, anchor="e").pack(side="right", padx=4)

    # --- helpers for forms
    LEFT_W = 480

    def _init_sash(self, _e=None):
        """Give the controls panel its width once the window has its real size. Tk ignores sashpos
        while the paned window is still unmapped (that left the panel squeezed on start-up)."""
        if self._sash_ok:
            return
        w = self.pw.winfo_width()
        if w < 800:
            return
        want = min(self.LEFT_W, w - 420)
        self.pw.sashpos(0, want)
        self._sash_ok = abs(self.pw.sashpos(0) - want) <= 3
        if not self._sash_ok:
            self.after(60, self._init_sash)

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
            ttk.Label(parent, text=tip, style="Hint.TLabel").grid(row=r, column=2, sticky="w", padx=(0, 4))
        return w

    def _sec(self, parent, text, r, open_=True):
        c = Collapsible(parent, text, open=open_)
        c.grid(row=r, column=0, sticky="we", padx=4, pady=2)
        return c.body

    def _lf(self, parent, text, r):
        return self._sec(parent, text, r, True)

    def _browse_into(self, var):
        d = filedialog.askdirectory(title="Choose a folder", initialdir=var.get() or None)
        if d:
            var.set(d)

    @staticmethod
    def _open_path(path):
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)  # noqa
            elif sys.platform == "darwin":
                os.system(f'open "{path}"')
            else:
                os.system(f'xdg-open "{path}" &')
        except Exception:  # noqa
            pass

    # ================================================================ parts
    def set_part(self, key, initial=False):
        """Switch the workspace: Front wing / Rear wing / Nose cone / CFD."""
        if not initial and self._drag:
            return
        prev = getattr(self, "part", None)
        if prev in ("front", "rear") and not initial:
            self._part_state[prev] = (self.cur_station.name, self.sel_elem)
        self.part = key
        self.v_part.set(key)
        self.project.active = key if key in PARTS else self.project.active
        for w in (self.nb_left, self.nb_nose, self.cfd_panel, self.nb_view, self.nb_cfd, self.ai_panel):
            w.pack_forget()
        if key in ("front", "rear"):
            self.model = self.project.part(key)
            name, sel = self._part_state.get(key, (None, 0))
            self.cur_station = next((s for s in self.model.stations if s.name == name), self.model.mid())
            self.sel_elem = min(sel, self.model.n_elem() - 1)
            self.nb_left.pack(fill="both", expand=True)
            self.nb_view.pack(fill="both", expand=True)
            self.nb_view.hide(3)
            self.nb_view.add(self.fr_aero)                   # un-hide the aerofoil CFD view
            self.cb_preset["values"] = self.model.presets()
            if self.v_preset.get() not in self.model.presets():
                self.v_preset.set(self.model.presets()[1])
            self._side_bar_mode("wing")
        elif key == "nose":
            self.nb_nose.pack(fill="both", expand=True)
            self.nb_view.pack(fill="both", expand=True)
            self.nb_view.add(self.fr_front)                  # un-hide the front view
            self.nb_view.hide(self.fr_aero)
            self._side_bar_mode("nose")
        else:
            self.cfd_panel.pack(fill="both", expand=True)
            self.nb_cfd.pack(fill="both", expand=True)
            self.cfd_refresh_fields()
            self.cfd_preview()
        self._show_left_panel()
        self._fit_side = True
        if key != "cfd":
            self.refresh_all(fit=True)
        names = {"front": "Front wing", "rear": "Rear wing", "nose": "Nose cone", "cfd": "CFD (OpenFOAM in WSL)"}
        self.set_status(f"{names[key]} - " + {
            "front": "drag elements in the Side view; flaps keep their slot gap while Snap is on",
            "rear": "placed from the rear axle (Export tab); rule checks in the Wing tab",
            "nose": "import the chassis front profile (DXF / SVG), drag the tip in the Side view",
            "cfd": "tick the parts, then Run CFD (OpenFOAM in WSL Ubuntu)"}[key])

    def _side_bar_mode(self, mode):
        if mode == "wing":
            self.fr_side_nose.pack_forget()
            self.fr_side_wing.pack(side="left", fill="x", expand=True)
            self.lbl_side_hint.configure(text="Click = select | drag = move (Snap on: flaps keep their gap and "
                                              "slide along the slot; Ctrl+drag = free) | wheel = angle (Shift fine) | "
                                              "Ctrl+wheel = chord | arrows = nudge (on a flap: up/down = gap)")
        else:
            self.fr_side_wing.pack_forget()
            self.fr_side_nose.pack(side="left", fill="x", expand=True)
            self.lbl_side_hint.configure(text="Drag the orange circle (tip: length + height) or square (chassis "
                                              "profile height). Snap rounds to whole mm and catches the car front "
                                              "point; Ctrl = free")

    # ================================================================ tab: wing
    def _tab_wing(self):
        sf = ScrollFrame(self.nb_left)
        self.nb_left.add(sf, text="Wing")
        p = sf.inner
        p.columnconfigure(0, weight=1)

        f = self._sec(p, "Wing type", 0)
        self.v_preset = tk.StringVar(value=PRESETS[1])
        self.cb_preset = self._row(f, 0, "Preset", self.v_preset, 30, "combo", PRESETS)
        ttk.Button(f, text="Load preset (replaces this wing)", command=self.apply_preset).grid(
            row=1, column=0, columnspan=3, sticky="we", padx=6, pady=3)

        f = self._sec(p, "Elements (front to rear)", 1)
        self.tree_el = ttk.Treeview(f, columns=("name", "foil", "inv", "te"), show="headings", height=4)
        for c, t, w in (("name", "Name", 70), ("foil", "Aerofoil", 170), ("inv", "Inverted", 60),
                        ("te", "TE t [mm]", 60)):
            self.tree_el.heading(c, text=t)
            self.tree_el.column(c, width=w, anchor="w")
        self.tree_el.grid(row=0, column=0, columnspan=3, sticky="we", padx=6, pady=3)
        self.tree_el.bind("<<TreeviewSelect>>", self._on_tree_el)
        bf = ttk.Frame(f)
        bf.grid(row=1, column=0, columnspan=3, sticky="we", padx=6)
        ttk.Button(bf, text="Add element", command=self.add_element).pack(side="left", fill="x", expand=True)
        ttk.Button(bf, text="Remove selected", command=self.remove_element).pack(side="left", fill="x", expand=True)

        f = self._sec(p, "Selected element aerofoil", 2)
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
        self.fr_el_conf = ttk.Frame(f)
        self.fr_el_conf.grid(row=3, column=0, columnspan=3, sticky="we")
        self.fr_el_conf.columnconfigure(1, weight=1)
        self._row(self.fr_el_conf, 0, "Max thickness", self.v_el_cmt, 8, cmd=self.apply_element, tip="% chord")
        self._row(self.fr_el_conf, 1, "Max camber", self.v_el_cmc, 8, cmd=self.apply_element, tip="% chord")
        self._row(self.fr_el_conf, 2, "Trailing edge angle", self.v_el_kte, 8, cmd=self.apply_element,
                  tip="deg (K-T)")
        bt = ttk.Button(f, text="Import .dat...", command=self.import_dat)
        bt.grid(row=6, column=0, sticky="we", padx=6, pady=2)
        tip(bt, "Selig or Lednicer .dat, e.g. from airfoiltools.com or UIUC. You can also drop it on the window.")
        ttk.Label(f, textvariable=self.v_el_dat, style="Hint.TLabel").grid(row=6, column=1, columnspan=2, sticky="w")
        self._row(f, 7, "Inverted (downforce)", self.v_el_inv, kind="check", cmd=self.apply_element)
        self._row(f, 8, "Trailing edge thickness", self.v_el_te, 8, cmd=self.apply_element, tip="mm, 0 = sharp")
        ttk.Button(f, text="Apply to element", style="Accent.TButton", command=self.apply_element).grid(
            row=9, column=0, columnspan=3, sticky="we", padx=6, pady=4)

        f = self._sec(p, "General", 3, open_=False)
        self.v_wname = tk.StringVar()
        self.v_npts = tk.StringVar()
        self.v_side = tk.StringVar()
        self.v_minclr = tk.StringVar()
        self._row(f, 0, "Wing name", self.v_wname, 20, cmd=self.apply_general)
        self._row(f, 1, "Side", self.v_side, 12, "combo", SIDES, cmd=self.apply_general)
        self._row(f, 2, "Min ground clearance", self.v_minclr, 8, cmd=self.apply_general, tip="mm (NCR: 40)")
        self._row(f, 3, "Points per surface", self.v_npts, 8, "spin", (30, 400, 10), cmd=self.apply_general,
                  tip="x2 per profile")
        ttk.Label(f, text="Rule checks (0 = off)", style="Head.TLabel").grid(row=4, column=0, columnspan=3, sticky="w",
                                                                             padx=6, pady=(6, 0))
        self.v_maxh = tk.StringVar()
        self.v_maxw = tk.StringVar()
        self.v_maxo = tk.StringVar()
        self._row(f, 5, "Max height above ground", self.v_maxh, 8, cmd=self.apply_general, tip="mm (NCR: 900)")
        self._row(f, 6, "Max overall width", self.v_maxw, 8, cmd=self.apply_general, tip="mm (rear wing: 950)")
        self._row(f, 7, "Max overhang behind rear axle", self.v_maxo, 8, cmd=self.apply_general,
                  tip="mm (rear wing)")
        ttk.Button(f, text="Apply", command=self.apply_general).grid(row=8, column=0, columnspan=3,
                                                                    sticky="we", padx=6, pady=3)

    # ================================================================ tab: planes
    def _tab_planes(self):
        sf = ScrollFrame(self.nb_left)
        self.nb_left.add(sf, text="Planes")
        p = sf.inner
        p.columnconfigure(0, weight=1)

        f = self._sec(p, "Profile planes (spanwise stations)", 0)
        self.tree_st = ttk.Treeview(f, columns=("name", "role", "y"), show="headings", height=6)
        for c, t, w in (("name", "Name", 130), ("role", "Role", 120), ("y", "Y [mm]", 70)):
            self.tree_st.heading(c, text=t)
            self.tree_st.column(c, width=w, anchor="w")
        self.tree_st.grid(row=0, column=0, columnspan=3, sticky="we", padx=6, pady=3)
        self.tree_st.bind("<<TreeviewSelect>>", self._on_tree_st)
        self.v_st_name = tk.StringVar()
        self.v_st_y = tk.StringVar()
        self._row(f, 1, "Name", self.v_st_name, 16, cmd=self.apply_station)
        self._row(f, 2, "Distance from centreline", self.v_st_y, 10, cmd=self.apply_station, tip="mm")
        bf = ttk.Frame(f)
        bf.grid(row=3, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        ttk.Button(bf, text="Apply", command=self.apply_station).pack(side="left", fill="x", expand=True)
        ttk.Button(bf, text="Add midway", command=self.add_station_mid).pack(side="left", fill="x", expand=True)
        ttk.Button(bf, text="Add at Y...", command=self.add_station_at).pack(side="left", fill="x", expand=True)
        bf2 = ttk.Frame(f)
        bf2.grid(row=4, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        ttk.Button(bf2, text="Delete plane", command=self.delete_station).pack(side="left", fill="x", expand=True)
        ttk.Button(bf2, text="Re-interpolate planes", command=self.reinterp).pack(side="left", fill="x", expand=True)

        f = self._sec(p, "Planform (sweep, dihedral, taper, twist)", 1, open_=False)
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
        ttk.Button(f, text="Apply planform", command=self.apply_planform).grid(row=5, column=0, columnspan=3,
                                                                              sticky="we", padx=6, pady=3)

        f = self._sec(p, "Tip curl (span bends up / down into the endplate)", 2, open_=False)
        self.v_tc_el = tk.StringVar(value="All elements")
        self.v_tc_start = tk.StringVar(value="520")
        self.v_tc_angle = tk.StringVar(value="60")
        self.v_tc_n = tk.StringVar(value="4")
        self.cb_tc_el = self._row(f, 0, "Element", self.v_tc_el, 16, "combo", ["All elements"])
        self._row(f, 1, "Curl starts at |Y|", self.v_tc_start, 8, tip="mm")
        self._row(f, 2, "Curl angle at the endplate", self.v_tc_angle, 8, tip="deg, + up / - down")
        self._row(f, 3, "Planes along the curl", self.v_tc_n, 8, "spin", (1, 12, 1))
        bt = ttk.Button(f, text="Apply tip curl", command=self.apply_tip_curl)
        bt.grid(row=4, column=0, columnspan=3, sticky="we", padx=6, pady=3)
        tip(bt, "The element's leading edge follows a circular arc from the start Y to the endplate plane and "
                "every section rolls with it (e.g. flaps +60 deg into the endplate). Run once per element.")

        f = self._sec(p, "Offset / copy the midplane profile", 3, open_=False)
        self.v_off_dx = tk.StringVar(value="0")
        self.v_off_dz = tk.StringVar(value="0")
        self.v_off_da = tk.StringVar(value="0")
        self.v_off_dy = tk.StringVar(value="0")
        self._row(f, 0, "dX (rearward)", self.v_off_dx, 8, tip="mm")
        self._row(f, 1, "dZ (up)", self.v_off_dz, 8, tip="mm")
        self._row(f, 2, "d angle (all elements)", self.v_off_da, 8, tip="deg")
        self._row(f, 3, "dY (move plane outboard)", self.v_off_dy, 8, tip="mm")
        ttk.Button(f, text="Apply offset to midplane", command=self.offset_mid).grid(
            row=4, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        self.v_copy_dy = tk.StringVar(value="100")
        self._row(f, 5, "Copy midplane outboard by", self.v_copy_dy, 8, tip="mm")
        ttk.Button(f, text="Create offset copy", command=self.copy_mid).grid(
            row=6, column=0, columnspan=3, sticky="we", padx=6, pady=2)

    # ================================================================ tab: section
    def _tab_section(self):
        sf = ScrollFrame(self.nb_left)
        self.nb_left.add(sf, text="Section")
        p = sf.inner
        p.columnconfigure(0, weight=1)

        f = self._sec(p, "Profile on plane", 0)
        self.v_sec_st = tk.StringVar()
        self.v_sec_el = tk.StringVar()
        self.cb_sec_st = self._row(f, 0, "Plane", self.v_sec_st, 22, "combo", [], cmd=self._on_sec_station)
        self.cb_sec_el = self._row(f, 1, "Element", self.v_sec_el, 22, "combo", [], cmd=self._on_sec_elem)
        self.v_chord = tk.StringVar()
        self.v_angle = tk.StringVar()
        self.v_xle = tk.StringVar()
        self.v_zle = tk.StringVar()
        self.v_cam = tk.StringVar()
        self.v_thk = tk.StringVar()
        self.v_curl = tk.StringVar()
        self.v_pivot = tk.StringVar(value=PIVOTS[0])
        self.v_allst = tk.BooleanVar(value=False)
        self._row(f, 2, "Chord", self.v_chord, 10, cmd=self.apply_section, tip="mm")
        self._row(f, 3, "Angle (TE up = +)", self.v_angle, 10, cmd=self.apply_section, tip="deg")
        self._row(f, 4, "Leading edge X", self.v_xle, 10, cmd=self.apply_section, tip="mm")
        self._row(f, 5, "Leading edge Z", self.v_zle, 10, cmd=self.apply_section, tip="mm above ground")
        self._row(f, 6, "Apply to ALL planes", self.v_allst, kind="check", tip="(as deltas)")
        ttk.Button(f, text="Apply section", style="Accent.TButton", command=self.apply_section).grid(
            row=7, column=0, columnspan=3, sticky="we", padx=6, pady=4)

        f = self._sec(p, "Gap between elements (per flap)", 1)
        self.fr_slots = ttk.Frame(f)
        self.fr_slots.grid(row=0, column=0, columnspan=3, sticky="we")
        self.slot_vars = []
        bt = ttk.Button(f, text="Snap all planes to these gaps", command=self.snap_all_planes)
        bt.grid(row=1, column=0, columnspan=3, sticky="we", padx=6, pady=3)
        tip(bt, "Places every flap on EVERY plane at the gap / overlap shown above (this plane's values).")
        ttk.Label(f, text="Type a gap or overlap and press Enter: that flap snaps there (on every plane when "
                          "'Apply to ALL planes' is ticked). Gap = closest distance to the element in front; overlap "
                          "= how far this flap's leading edge sits in front of that element's trailing edge. Same "
                          "value for every flap: use the yellow bar above the Side view.",
                  style="Hint.TLabel", wraplength=390, justify="left").grid(row=2, column=0, columnspan=3, sticky="w",
                                                                           padx=6)

        f = self._sec(p, "More section options", 2, open_=False)
        self._row(f, 0, "Camber scale", self.v_cam, 10, cmd=self.apply_section, tip="1 = as aerofoil")
        self._row(f, 1, "Thickness scale", self.v_thk, 10, cmd=self.apply_section, tip="1 = as aerofoil")
        self._row(f, 2, "Curl (roll about LE)", self.v_curl, 10, cmd=self.apply_section, tip="deg, + span up")
        self._row(f, 3, "Rotate / scale about", self.v_pivot, 14, "combo", PIVOTS)
        ttk.Button(f, text="Apply", command=self.apply_section).grid(row=4, column=0, columnspan=3, sticky="we",
                                                                    padx=6, pady=2)
        ttk.Button(f, text="Copy this plane's profile to all planes", command=self.copy_section_all).grid(
            row=5, column=0, columnspan=3, sticky="we", padx=6, pady=2)

        f = self._sec(p, "Checks", 3)
        self.txt_report = tk.Text(f, height=13, width=52, font=("Consolas", 8), wrap="none")
        self.txt_report.grid(row=0, column=0, columnspan=3, sticky="we", padx=4, pady=3)

    def _build_slot_rows(self):
        for w in self.fr_slots.winfo_children():
            w.destroy()
        self.slot_vars = []
        m = self.model
        if m.n_elem() < 2:
            ttk.Label(self.fr_slots, text="(single element - no slots)", style="Hint.TLabel").grid(
                row=0, column=0, sticky="w", padx=6)
            return
        ttk.Label(self.fr_slots, text="Slot", style="Small.TLabel").grid(row=0, column=0, sticky="w", padx=6)
        ttk.Label(self.fr_slots, text="Gap [mm]", style="Small.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Label(self.fr_slots, text="Overlap [mm]", style="Small.TLabel").grid(row=0, column=2, sticky="w")
        for ei in range(1, m.n_elem()):
            vg, vo = tk.StringVar(), tk.StringVar()
            ttk.Label(self.fr_slots, text=f"{m.elements[ei - 1].name} -> {m.elements[ei].name}").grid(
                row=ei, column=0, sticky="w", padx=6, pady=1)
            eg = ttk.Entry(self.fr_slots, textvariable=vg, width=8)
            eg.grid(row=ei, column=1, sticky="w", padx=2)
            eo = ttk.Entry(self.fr_slots, textvariable=vo, width=8)
            eo.grid(row=ei, column=2, sticky="w", padx=2)
            for e in (eg, eo):
                e.bind("<Return>", lambda ev, k=ei: self.set_slot(k))
            self.slot_vars.append((ei, vg, vo))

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

        f = self._sec(p, "Endplate", 0)
        self._row(f, 0, "Enabled", ev("enabled", "b"), kind="check", cmd=self.apply_endplate)
        self._row(f, 1, "Shape", ev("shape"), 12, "combo", EP_SHAPES, cmd=self.apply_endplate)
        rows = [("x_front", "Front X (bottom)", "mm"), ("x_rear", "Rear X (bottom)", "mm"),
                ("z_bottom", "Bottom Z (= ride height)", "mm"), ("z_top", "Top Z", "mm"),
                ("front_rake", "Front edge rake", "deg, + leans back"),
                ("rear_rake", "Rear edge rake", "deg, + leans back"),
                ("corner_r", "Corner radius", "mm"), ("thickness", "Thickness", "mm (outboard)"),
                ("y_gap", "Gap outboard of last profile", "mm")]
        for i, (k, lab, unit) in enumerate(rows):
            self._row(f, 2 + i, lab, ev(k), 9, cmd=self.apply_endplate, tip=unit)
        ttk.Button(f, text="Apply endplate", style="Accent.TButton", command=self.apply_endplate).grid(
            row=12, column=0, columnspan=3, sticky="we", padx=6, pady=3)

        f = self._sec(p, "Fit around the profiles", 1)
        for i, (k, lab) in enumerate([("margin_front", "Margin ahead of LE"), ("margin_rear", "Margin behind TE"),
                                      ("margin_top", "Margin above top")]):
            self._row(f, i, lab, ev(k), 9, tip="mm")
        self._row(f, 3, "Keep fitted while editing", ev("auto_fit", "b"), kind="check", cmd=self.apply_endplate,
                  tip="(snap to fit)")
        ttk.Button(f, text="Auto-fit endplate now", command=self.autofit_ep).grid(
            row=4, column=0, columnspan=3, sticky="we", padx=6, pady=3)

        f = self._sec(p, "Plan shape - outwash around the front tyre", 2, open_=False)
        self.v_ep_preset = tk.StringVar(value="Flat")
        self._row(f, 0, "Preset", self.v_ep_preset, 26, "combo", list(EP_PLAN_PRESETS), cmd=self.apply_ep_preset)
        prow = [("toe_angle", "Toe-out angle", "deg, + = rear outboard"),
                ("toe_pivot_pct", "Toe pivot", "% length from front"),
                ("rear_curve_offset", "Rear curve offset at TE", "mm, + = outboard"),
                ("rear_curve_start", "Rear curve starts at", "% length"),
                ("front_curve_offset", "Front curve offset at LE", "mm, + = outboard"),
                ("front_curve_end", "Front curve ends at", "% length"),
                ("cant_angle", "Cant (lean) angle", "deg, + = top outboard")]
        for i, (k, lab, unit) in enumerate(prow):
            self._row(f, 1 + i, lab, ev(k), 9, cmd=self.apply_endplate, tip=unit)
        self._row(f, 8, "Plan section", ev("section"), 22, "combo", EP_SECTIONS, cmd=self.apply_endplate)
        self._row(f, 9, "Loft sections exported", ev("n_slices"), 9, cmd=self.apply_endplate, tip="count")
        self._row(f, 10, "Run wing tips into the endplate", ev("extend_tips", "b"), kind="check",
                  cmd=self.apply_endplate, tip="(trimmed, STEP)")
        self._row(f, 11, "Curves: tip extension past face", ev("tip_margin"), 9, cmd=self.apply_endplate, tip="mm")
        ttk.Button(f, text="Apply plan shape", style="Accent.TButton", command=self.apply_endplate).grid(
            row=12, column=0, columnspan=3, sticky="we", padx=6, pady=3)

        f = self._sec(p, "Freeform outline", 3, open_=False)
        ttk.Button(f, text="Convert to Custom (editable corner points)", command=self.ep_to_custom).grid(
            row=0, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        self.v_ep_edit = tk.BooleanVar(value=False)
        self._row(f, 1, "Drag corner points in Side view", self.v_ep_edit, kind="check",
                  cmd=lambda: self.redraw_side())
        ttk.Label(f, text="Drag points (Snap: 1 mm grid, lines up with the neighbours); double-click an edge to add "
                          "a point; right-click a point to delete it.", style="Hint.TLabel", wraplength=380).grid(
            row=2, column=0, columnspan=3, sticky="w", padx=6)

        f = self._sec(p, "Footplate", 4, open_=False)
        self._row(f, 0, "Add footplate", ev("footplate", "b"), kind="check", cmd=self.apply_endplate)
        for i, (k, lab) in enumerate([("fp_inboard", "Width inboard of endplate"),
                                      ("fp_outboard", "Width outboard of endplate"),
                                      ("fp_inset_front", "Inset from endplate front"),
                                      ("fp_inset_rear", "Inset from endplate rear"),
                                      ("fp_thickness", "Thickness")]):
            self._row(f, 1 + i, lab, ev(k), 9, cmd=self.apply_endplate, tip="mm")
        ttk.Button(f, text="Apply footplate", command=self.apply_endplate).grid(
            row=6, column=0, columnspan=3, sticky="we", padx=6, pady=3)

        f = self._sec(p, "Ride height", 5, open_=False)
        self.v_rh = tk.StringVar(value="100")
        self._row(f, 0, "Set endplate bottom to", self.v_rh, 9, tip="mm above ground")
        ttk.Button(f, text="Move the whole wing", command=self.set_rh).grid(
            row=1, column=0, columnspan=3, sticky="we", padx=6, pady=3)

    # ================================================================ tab: export (+ sweep path)
    def _tab_export(self):
        sf = ScrollFrame(self.nb_left)
        self.nb_left.add(sf, text="Export")
        p = sf.inner
        p.columnconfigure(0, weight=1)
        top = ttk.Frame(p)
        top.grid(row=0, column=0, sticky="we", padx=6, pady=(6, 2))
        top.columnconfigure(0, weight=1)
        self.v_dir = tk.StringVar()
        ttk.Label(top, text="Export folder").grid(row=0, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.v_dir).grid(row=1, column=0, sticky="we")
        ttk.Button(top, text="Browse...", command=self.browse_dir).grid(row=1, column=1, padx=(4, 0))
        self.bt_export = ttk.Button(p, text="EXPORT WING", style="Big.TButton", command=self.do_export)
        self.bt_export.grid(row=1, column=0, sticky="we", padx=8, pady=6)

        f = self._sec(p, "Place in car coordinates", 2)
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
        ttk.Label(self.fr_car, text="Car front point = nose tip on the centreline, in the car CAD's coordinates.",
                  style="Hint.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", padx=6)
        self._row(self.fr_car, 1, "Car front point X", self.v_cfx, 10, cmd=self.update_placement, tip="mm")
        self._row(self.fr_car, 2, "Car front point Y", self.v_cfy, 10, cmd=self.update_placement,
                  tip="mm (centreline)")
        self._row(self.fr_car, 3, "Car front point Z", self.v_cfz, 10, cmd=self.update_placement, tip="mm")
        self._row(self.fr_car, 4, "That point above the ground", self.v_cfh, 10, cmd=self.update_placement, tip="mm")
        self._row(self.fr_car, 5, "Car axis direction", self.v_cxdir, 20, "combo", CAR_X_DIRS,
                  cmd=self.update_placement)
        self._row(self.fr_car, 6, "Wing front behind car front", self.v_wgap, 10, cmd=self.update_placement,
                  tip="mm (- = ahead)")
        self.fr_axle = ttk.Frame(f)
        self.fr_axle.grid(row=3, column=0, columnspan=3, sticky="we")
        self.fr_axle.columnconfigure(1, weight=1)
        self.v_rax = tk.StringVar()
        self.v_ray = tk.StringVar()
        self.v_raz = tk.StringVar()
        self.v_rah = tk.StringVar()
        self.v_rgap = tk.StringVar()
        self.v_cxdir2 = tk.StringVar()
        ttk.Label(self.fr_axle, text="Rear axle point = rear wheel axis on the car centreline (car CAD coords).",
                  style="Hint.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", padx=6)
        self._row(self.fr_axle, 1, "Rear axle X", self.v_rax, 10, cmd=self.update_placement, tip="mm")
        self._row(self.fr_axle, 2, "Rear axle Y", self.v_ray, 10, cmd=self.update_placement, tip="mm (centreline)")
        self._row(self.fr_axle, 3, "Rear axle Z", self.v_raz, 10, cmd=self.update_placement, tip="mm")
        self._row(self.fr_axle, 4, "Axle height above ground", self.v_rah, 10, cmd=self.update_placement,
                  tip="mm (~ tyre radius)")
        self._row(self.fr_axle, 5, "Car axis direction", self.v_cxdir2, 20, "combo", CAR_X_DIRS,
                  cmd=self.update_placement)
        self._row(self.fr_axle, 6, "Wing rear behind rear axle", self.v_rgap, 10, cmd=self.update_placement,
                  tip="mm (overhang)")
        bt = ttk.Button(self.fr_axle, text="Take centreline + ground from the car front point",
                        command=self.axle_from_front)
        bt.grid(row=7, column=0, columnspan=3, sticky="we", padx=6, pady=2)
        self.v_place_info = tk.StringVar()
        ttk.Label(f, textvariable=self.v_place_info, font=("Consolas", 8), justify="left").grid(
            row=5, column=0, columnspan=3, sticky="w", padx=6, pady=3)

        f = self._sec(p, "SolidWorks sweep path and guide curves", 3, open_=False)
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
        ttk.Label(f, text="Sweep: profile = midplane sketch, path = Path_E#, guides = Guide_E#_LE / _TE.\n"
                          "Spline uses every plane; Straight only the midplane and endplate planes.",
                  style="Hint.TLabel", justify="left").grid(row=6, column=0, columnspan=3, sticky="w", padx=6)

        f = self._sec(p, "File format", 4, open_=False)
        self.v_units = tk.StringVar()
        self.v_dec = tk.StringVar()
        self.v_delim = tk.StringVar()
        self.v_closete = tk.BooleanVar()
        self._row(f, 0, "Units", self.v_units, 8, "combo", ["mm", "m"])
        self._row(f, 1, "Decimals", self.v_dec, 8, "spin", (1, 8, 1))
        self._row(f, 2, "Delimiter", self.v_delim, 8, "combo", ["Tab", "Space", "Comma"])
        self._row(f, 3, "Close blunt TE (repeat 1st point)", self.v_closete, kind="check")

        f = self._sec(p, "Include", 5, open_=False)
        self.ex_vars = {}
        for i, (k, lab) in enumerate([("profiles", "Profiles (every plane x element)"),
                                      ("endplate", "Endplate outlines"), ("footplate", "Footplate outlines"),
                                      ("paths", "Sweep paths (+ guides if enabled)"),
                                      ("json", "Project file (.fwd.json - all parts)"), ("csv", "Section table (.csv)"),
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
        self.txt_export = tk.Text(p, height=10, width=50, font=("Consolas", 8), wrap="none")
        self.txt_export.grid(row=6, column=0, sticky="we", padx=8, pady=4)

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
        self.nb_view.add(fr, text="Side view (X-Z)")
        top = ttk.Frame(fr)
        top.pack(fill="x")
        # ---- wing bar
        self.fr_side_wing = ttk.Frame(top)
        r1 = ttk.Frame(self.fr_side_wing)
        r1.pack(fill="x")
        ttk.Label(r1, text="Plane:", style="Head.TLabel").pack(side="left", padx=(6, 2))
        self.v_side_st = tk.StringVar()
        self.cb_side_st = ttk.Combobox(r1, textvariable=self.v_side_st, width=26, state="readonly")
        self.cb_side_st.pack(side="left", padx=2)
        self.cb_side_st.bind("<<ComboboxSelected>>", lambda e: self._select_station_name(self.v_side_st.get()))
        ttk.Button(r1, text="<", width=3, command=lambda: self._step_station(-1)).pack(side="left")
        ttk.Button(r1, text=">", width=3, command=lambda: self._step_station(1)).pack(side="left")
        self.v_ghost = tk.BooleanVar(value=True)
        self.v_show_ep = tk.BooleanVar(value=True)
        self.v_show_gap = tk.BooleanVar(value=True)
        check_menu(r1, "Show ▾", [("Other planes (ghost)", self.v_ghost), ("Endplate", self.v_show_ep),
                                  ("Gap dimensions", self.v_show_gap)],
                   command=lambda: self.redraw_side()).pack(side="left", padx=8)
        ttk.Button(r1, text="Fit view", command=lambda: self.redraw_side(fit=True)).pack(side="right", padx=4)
        self.v_measure = tk.BooleanVar(value=False)
        cbm = ttk.Checkbutton(r1, text="Measure", variable=self.v_measure, command=self._measure_toggle,
                              style="Toolbutton")
        cbm.pack(side="right", padx=4)
        tip(cbm, "Measure: shows the origin. Click a point -> its X / Y / Z distance from the origin (and in car "
                 "coordinates). Click a second point -> the distance between the two (also across planes). (M)")
        # ---- snap / gap bar (its own coloured row so it is easy to find)
        self.fr_snapbar = r2 = ttk.Frame(self.fr_side_wing, style="Snap.TFrame", padding=(4, 3))
        r2.pack(fill="x", pady=(3, 0))
        self.v_snap = tk.BooleanVar(value=True)
        cb = ttk.Checkbutton(r2, text="Snap to fit", variable=self.v_snap, command=self._on_snap_toggle,
                             style="Snap.TCheckbutton")
        cb.pack(side="left", padx=(2, 8))
        tip(cb, "Snap ON: every flap stays exactly at its gap from the element in front of it.\n"
                "- Drag a flap: it slides along its slot with the gap locked (left/right changes the overlap).\n"
                "- Move, turn or resize anything in front: the flaps behind follow.\n"
                "- Angles and chords move in clean steps; the main element catches the clearance line.\n"
                "Hold Ctrl while dragging to move freely.")
        ttk.Label(r2, text="Gap between elements", style="SnapHead.TLabel").pack(side="left")
        self.v_tb_gap = tk.StringVar()
        self.e_tb_gap = ttk.Entry(r2, textvariable=self.v_tb_gap, width=6, justify="right")
        self.e_tb_gap.pack(side="left", padx=(4, 1))
        ttk.Label(r2, text="mm", style="Snap.TLabel").pack(side="left")
        ttk.Label(r2, text="Overlap", style="SnapHead.TLabel").pack(side="left", padx=(12, 0))
        self.v_tb_ovl = tk.StringVar()
        self.e_tb_ovl = ttk.Entry(r2, textvariable=self.v_tb_ovl, width=6, justify="right")
        self.e_tb_ovl.pack(side="left", padx=(4, 1))
        ttk.Label(r2, text="mm", style="Snap.TLabel").pack(side="left")
        self.b_tb_set = ttk.Button(r2, text="Set for all flaps", command=self.set_all_slots_tb)
        self.b_tb_set.pack(side="left", padx=(10, 4))
        self.lbl_tb_mixed = ttk.Label(r2, text="", style="SnapHint.TLabel")
        self.lbl_tb_mixed.pack(side="left", padx=4)
        tip(self.e_tb_gap, "GAP = the closest distance between each flap and the element in front of it (mm).\n"
                           "Type a value and press Enter (or click 'Set for all flaps'): every flap on every plane "
                           "snaps to it.\nDifferent gaps per flap: Section tab > 'Gap between elements (per flap)'.")
        tip(self.e_tb_ovl, "OVERLAP = how far each flap's leading edge sits in front of the trailing edge of the "
                           "element ahead (mm). 0 = right above it, negative = behind it.\n"
                           "Leave it empty to keep each flap's own overlap.")
        tip(self.b_tb_set, "Put every flap on every plane at the gap / overlap typed here")
        for e in (self.e_tb_gap, self.e_tb_ovl):
            e.bind("<Return>", lambda ev: self.set_all_slots_tb())
            e.bind("<KP_Enter>", lambda ev: self.set_all_slots_tb())
        # ---- nose bar
        self.fr_side_nose = ttk.Frame(top)
        self.v_n_ghost = tk.BooleanVar(value=True)
        self.v_n_secs = tk.BooleanVar(value=True)
        self.v_n_guides = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.fr_side_nose, text="Snap", variable=self.v_snap).pack(side="left", padx=6)
        check_menu(self.fr_side_nose, "Show ▾", [("Front wing (grey)", self.v_n_ghost),
                                                     ("Loft sections", self.v_n_secs), ("Side key line", self.v_n_guides)],
                   command=lambda: self.nose_after_edit(light=True)).pack(side="left", padx=4)
        ttk.Button(self.fr_side_nose, text="Fit view", command=lambda: self.redraw_side(fit=True)).pack(
            side="right", padx=4)
        cbm = ttk.Checkbutton(self.fr_side_nose, text="Measure", variable=self.v_measure,
                              command=self._measure_toggle, style="Toolbutton")
        cbm.pack(side="right", padx=4)
        tip(cbm, "Measure: click points on the nose to see their distance from the origin and between them.")

        self.fig_side = Figure(figsize=(8, 6), dpi=100)
        self.ax_side = self.fig_side.add_subplot(111)
        self.fig_side.subplots_adjust(left=0.07, right=0.98, top=0.94, bottom=0.08)
        self.cv_side = FigureCanvasTkAgg(self.fig_side, master=fr)
        self.tb_side = self._toolbar(self.cv_side, fr)
        self.tb_side.pack(side="bottom", fill="x")
        self.lbl_side_hint = ttk.Label(fr, text="", style="Hint.TLabel")
        self.lbl_side_hint.pack(side="bottom", fill="x", padx=6)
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
        ttk.Button(top, text="Update", command=lambda: self.redraw_3d(force=True)).pack(side="left", padx=4)
        ttk.Button(top, text="Views (Space)", command=lambda: self.show_view_selector()).pack(side="left")
        ttk.Button(top, text="Fit (F)", command=self.v3_fit).pack(side="left", padx=2)
        self.v3_surf = tk.BooleanVar(value=True)
        self.v3_prof = tk.BooleanVar(value=True)
        self.v3_path = tk.BooleanVar(value=True)
        self.v3_ep = tk.BooleanVar(value=True)
        self.v3_mirror = tk.BooleanVar(value=False)
        self.v3_ground = tk.BooleanVar(value=True)
        self.v3_axes = tk.BooleanVar(value=True)
        self.v3_other = tk.BooleanVar(value=False)
        check_menu(top, "Show ▾", [("Surfaces", self.v3_surf), ("Profiles / sections", self.v3_prof),
                                       ("Paths / guides", self.v3_path), ("Endplate", self.v3_ep),
                                       ("Mirror other side (wings)", self.v3_mirror), (None, None),
                                       ("Other parts of the car (grey)", self.v3_other), (None, None),
                                       ("Ground", self.v3_ground), ("Axes", self.v3_axes)],
                   command=lambda: self.redraw_3d(force=True)).pack(side="left", padx=8)
        ttk.Label(top, text="Detail").pack(side="left", padx=(10, 2))
        self.v3_res = tk.StringVar(value="8")
        sp = ttk.Spinbox(top, from_=2, to=40, width=4, textvariable=self.v3_res,
                         command=lambda: self.redraw_3d(force=True))
        sp.pack(side="left")
        self.fig_3d = Figure(figsize=(8, 6), dpi=100)
        self.ax_3d = self.fig_3d.add_subplot(111, projection="3d")
        self.fig_3d.subplots_adjust(left=0, right=1, top=1, bottom=0)
        self.cv_3d = FigureCanvasTkAgg(self.fig_3d, master=fr)
        ttk.Label(fr, text="Drag = rotate | right drag = pan | wheel = zoom | Alt+drag or Q/E = tilt | "
                           "Space = views | F = fit | arrows = rotate", style="Hint.TLabel").pack(side="bottom",
                                                                                                fill="x", padx=6)
        self.cv_3d.get_tk_widget().pack(fill="both", expand=True)
        self._v3 = {"elev": 25.0, "azim": -125.0, "roll": 0.0, "pos": [0.0, 0.0, 1.0, 1.0]}
        self._v3_base = (np.zeros(3), np.ones(3))
        self._v3_drag = None
        self._saved_views = {}
        for ev, fn in (("button_press_event", self.on3_press), ("motion_notify_event", self.on3_motion),
                       ("button_release_event", self.on3_release), ("scroll_event", self.on3_scroll),
                       ("key_press_event", self.on3_key)):
            self.cv_3d.mpl_connect(ev, fn)

    def _v3_res_value(self):
        try:
            return max(2, int(float(self.v3_res.get())))
        except ValueError:
            return 8

    def _view_plan(self):
        fr = ttk.Frame(self.nb_view)
        self.nb_view.add(fr, text="Plan view (X-Y)")
        self.fig_plan = Figure(figsize=(8, 6), dpi=100)
        self.ax_plan = self.fig_plan.add_subplot(111)
        self.fig_plan.subplots_adjust(left=0.08, right=0.98, top=0.94, bottom=0.08)
        self.cv_plan = FigureCanvasTkAgg(self.fig_plan, master=fr)
        tb = self._toolbar(self.cv_plan, fr)
        tb.pack(side="bottom", fill="x")
        self.cv_plan.get_tk_widget().pack(fill="both", expand=True)
        self.cv_plan.mpl_connect("button_press_event", self.on_plan_press)

    def _view_front(self):
        fr = ttk.Frame(self.nb_view)
        self.fr_front = fr
        self.nb_view.add(fr, text="Front view (Y-Z)")
        self.fig_front = Figure(figsize=(8, 6), dpi=100)
        self.ax_front = self.fig_front.add_subplot(111)
        self.fig_front.subplots_adjust(left=0.08, right=0.98, top=0.94, bottom=0.08)
        self.cv_front = FigureCanvasTkAgg(self.fig_front, master=fr)
        tb = self._toolbar(self.cv_front, fr)
        tb.pack(side="bottom", fill="x")
        self.cv_front.get_tk_widget().pack(fill="both", expand=True)

    def _on_view_tab(self):
        idx = self.nb_view.index("current")
        if idx == 1 and self._dirty3d:
            self.redraw_3d(force=True)
        elif idx == 2:
            self.redraw_plan()
        elif idx == 3:
            self.redraw_front()
        elif idx == 4:
            self.aero_request(0)

    # ================================================================ undo (whole project)
    def _snapshot(self):
        return json.dumps({"project": self.project.to_dict(), "part": self.part})

    def push_undo(self, tag=None):
        now = time.time()
        if tag is not None and tag == self._last_undo_tag and now - self._last_undo_time < 1.2:
            self._last_undo_time = now
            return
        self._last_undo_tag, self._last_undo_time = tag, now
        self._undo.append(self._snapshot())
        if len(self._undo) > 150:
            self._undo.pop(0)
        self._redo.clear()

    def _restore(self, snap):
        d = json.loads(snap)
        name = self.cur_station.name
        self.project.from_dict(d["project"])
        part = d.get("part", self.part)
        if part in ("front", "rear"):
            self.model = self.project.part(part)
            self.cur_station = next((s for s in self.model.stations if s.name == name), self.model.mid())
            self.sel_elem = min(self.sel_elem, self.model.n_elem() - 1)
        else:
            self.model = self.project.part(self.part if self.part in ("front", "rear") else "front")
            self.cur_station = self.model.mid()
        if part != self.part:
            self.set_part(part)
        elif self.part == "cfd":
            self.cfd_refresh_fields()
        else:
            self.refresh_all()

    def undo(self):
        if not self._undo:
            self.set_status("Nothing to undo")
            return
        self._redo.append(self._snapshot())
        self._restore(self._undo.pop())
        self._last_undo_tag = None
        self.set_status("Undo")

    def redo(self):
        if not self._redo:
            self.set_status("Nothing to redo")
            return
        self._undo.append(self._snapshot())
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
                d = json.loads(self._undo.pop())
                self.project.from_dict(d["project"])
                if self.part in ("front", "rear"):
                    self.model = self.project.part(self.part)
                    if self.cur_station not in self.model.stations:
                        self.cur_station = next((s for s in self.model.stations if s.name == self.cur_station.name),
                                                self.model.mid())
            messagebox.showerror(APP, str(ex))
            traceback.print_exc()
            return False

    def station_label(self, st):
        return f"{st.name}  (Y={self.model.side_sign() * st.y + 0.0:+.1f})"


    def refresh_all(self, fit=False):
        if self.part == "cfd":
            return
        if self.part == "nose":
            self.nose_refresh_fields()
            self.redraw_side(fit=fit)
            self._dirty3d = True
            idx = self.nb_view.index("current")
            if idx == 1:
                self.redraw_3d(force=True)
            elif idx == 2:
                self.redraw_plan()
            elif idx == 3:
                self.redraw_front()
            return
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
        self.aero_request()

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
        rear = m.is_rear()
        self.bt_export.configure(text="EXPORT REAR WING" if rear else "EXPORT FRONT WING")
        self.v_wname.set(s.wing_name)
        self.v_npts.set(str(s.n_pts))
        self.v_side.set(s.side)
        self.v_minclr.set(fmt(s.min_clearance, 1))
        self.v_maxh.set(fmt(s.max_height, 0))
        self.v_maxw.set(fmt(s.max_width, 0))
        self.v_maxo.set(fmt(s.max_overhang, 0))
        self.v_snap.set(bool(s.snap))
        e = m.elements[self.sel_elem]
        self.v_el_name.set(e.name)
        self.v_el_kind.set(e.kind)
        self.v_el_code.set(e.code)
        self.v_el_cmt.set(fmt(e.cm_thickness, 2))
        self.v_el_cmc.set(fmt(e.cm_camber, 2))
        self.v_el_kte.set(fmt(e.kt_te_angle, 2))
        self.cb_el_code["values"] = COMMON_NACA5 if e.kind == "NACA 5-digit" else COMMON_NACA
        if e.kind in ("Joukowski", "Karman-Trefftz"):
            self.fr_el_conf.grid()
        else:
            self.fr_el_conf.grid_remove()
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
        if len(self.slot_vars) != max(0, m.n_elem() - 1) or getattr(self, "_slot_model", None) is not m or \
                any(lbl != (m.elements[ei - 1].name, m.elements[ei].name)
                    for (ei, _, _), lbl in zip(self.slot_vars, getattr(self, "_slot_labels", []))):
            self._build_slot_rows()
            self._slot_model = m
            self._slot_labels = [(m.elements[ei - 1].name, m.elements[ei].name) for ei in range(1, m.n_elem())]
        self._refresh_slot_values()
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
        self.v_cxdir2.set(s.car_x_dir)
        self.v_wgap.set(fmt(s.wing_gap_front, 2))
        self.v_rax.set(fmt(s.rear_axle_x, 2))
        self.v_ray.set(fmt(s.rear_axle_y, 2))
        self.v_raz.set(fmt(s.rear_axle_z, 2))
        self.v_rah.set(fmt(s.rear_axle_height, 2))
        self.v_rgap.set(fmt(s.wing_gap_rear, 2))
        self._show_place_frames()
        self._place_text()
        self.update_report()
        self.aero_request()

    def _refresh_slot_values(self):
        m, st = self.model, self.cur_station
        for ei, vg, vo in self.slot_vars:
            try:
                g, o = m.measure_slot(st, ei)
                vg.set(fmt(g, 2))
                vo.set(fmt(o, 2))
            except Exception:  # noqa
                pass
        self._refresh_snapbar()

    def _refresh_snapbar(self):
        """The yellow bar shows the gap / overlap shared by every flap (blank where the flaps differ)."""
        m = self.model
        if self.part not in ("front", "rear"):
            return
        if m.n_elem() < 2:
            self.v_tb_gap.set("")
            self.v_tb_ovl.set("")
            for w in (self.e_tb_gap, self.e_tb_ovl, self.b_tb_set):
                w.configure(state="disabled")
            self.lbl_tb_mixed.configure(text="one element only - add a flap in the Wing tab first")
            return
        for w in (self.e_tb_gap, self.e_tb_ovl, self.b_tb_set):
            w.configure(state="normal")
        g, o = m.uniform_slot()
        trim = lambda v: ("%.2f" % v).rstrip("0").rstrip(".")  # noqa: E731
        self.v_tb_gap.set("" if g is None else trim(g))
        self.v_tb_ovl.set("" if o is None else trim(o))
        diff = [n for n, v in (("gaps", g), ("overlaps", o)) if v is None]
        self.lbl_tb_mixed.configure(text=("flaps have different " + " and ".join(diff) +
                                          " - a value typed here sets them all") if diff else "")

    def update_report(self):
        try:
            lines = self.model.report(self.cur_station)
            if not self.model.is_rear():
                lines += self.project.package_notes()
        except Exception as ex:
            lines = [f"Error: {ex}"]
        self.txt_report.delete("1.0", "end")
        self.txt_report.insert("1.0", "\n".join(lines))
        for i, ln in enumerate(lines):
            if "**" in ln or "INTERSECT" in ln:
                self.txt_report.tag_add("warn", f"{i+1}.0", f"{i+1}.end")
        self.txt_report.tag_configure("warn", foreground="#c00000")

    # ================================================================ drawing dispatch
    def redraw_side(self, fit=False):
        if self.part == "nose":
            self._redraw_side_nose(fit)
        elif self.part in ("front", "rear"):
            self._redraw_side_wing(fit)
        self._draw_measure()

    # ================================================================ measure
    def _measure_toggle(self):
        self._meas = []
        if self.v_measure.get():
            self.nb_view.select(0)
            self.set_status("MEASURE: click a point (it snaps to the nearest outline point). 1st click = distance "
                            "from the origin, 2nd click = distance between the two points, 3rd click starts again. "
                            "Untick Measure (or press M) to go back to editing.")
        else:
            self.set_status("Measure off")
        self.redraw_side()

    def _measure_points(self):
        """Snap candidates: side-view (X, Z) points and their internal (x, y, z)."""
        if self.part == "nose":
            nm = self.project.nose
            xs, zmax, zmin, ymax = nm.silhouettes(120)
            P2 = np.vstack([np.column_stack([xs, zmax]), np.column_stack([xs, zmin])])
            return P2, np.column_stack([P2[:, 0], np.zeros(len(P2)), P2[:, 1]])
        m, st = self.model, self.cur_station
        P2, P3 = [], []
        for ei in range(m.n_elem()):
            X, Z = m.section_loop(ei, st.sections[ei])
            P2.append(np.column_stack([X, Z]))
            P3.append(np.column_stack([X, np.full(len(X), st.y), Z]))
        if m.endplate.enabled:
            try:
                ol = m.endplate_outline()
                P2.append(ol)
                P3.append(np.column_stack([ol[:, 0], np.full(len(ol), m.end().y), ol[:, 1]]))
            except Exception:  # noqa
                pass
        return np.vstack(P2), np.vstack(P3)

    def _measure_click(self, ev):
        P2, P3 = self._measure_points()
        px = self.ax_side.transData.transform(P2)
        d = np.hypot(px[:, 0] - ev.x, px[:, 1] - ev.y)
        i = int(np.argmin(d))
        if d[i] < 15:
            p = P3[i]
            snapped = True
        else:
            y = 0.0 if self.part == "nose" else self.cur_station.y
            p = np.array([ev.xdata, y, ev.ydata])
            snapped = False
        meas = getattr(self, "_meas", [])
        if len(meas) >= 2:
            meas = []
        meas.append((p, self.part, snapped))
        self._meas = meas
        self.set_status(self._measure_text().replace("\n", "   |   "))
        self.redraw_side()

    def _car(self, p, part):
        mdl = self.project.nose if part == "nose" else self.project.part(part)
        try:
            return mdl.to_car(np.array([p]))[0]
        except Exception:  # noqa
            return None

    def _measure_text(self):
        meas = getattr(self, "_meas", [])
        if not meas:
            return ""
        lines = []
        for k, (p, part, snapped) in enumerate(meas):
            c = self._car(p, part)
            lines.append(f"{'AB'[k]}: X {p[0]:.2f}   Y {p[1]:.2f}   Z {p[2]:.2f} mm from the origin"
                         + ("" if snapped else " (free click)"))
            if c is not None:
                lines.append(f"    car coordinates: X {c[0]:.2f}   Y {c[1]:.2f}   Z {c[2]:.2f} mm")
        if len(meas) == 2:
            a, b = meas[0][0], meas[1][0]
            dv = b - a
            lines.append(f"A -> B: dX {dv[0]:+.2f}   dY {dv[1]:+.2f}   dZ {dv[2]:+.2f}   distance "
                         f"{float(np.linalg.norm(dv)):.2f} mm")
        return "\n".join(lines)

    def _draw_measure(self):
        if not getattr(self, "v_measure", None) or not self.v_measure.get() or self.part == "cfd":
            return
        ax = self.ax_side
        ax.plot([0], [0], marker="+", ms=22, mew=2.2, color="#e8590c", zorder=30)
        ax.annotate("ORIGIN (0, 0)", (0, 0), textcoords="offset points", xytext=(8, -14), color="#e8590c",
                    fontsize=9, fontweight="bold", zorder=30)
        meas = [m for m in getattr(self, "_meas", []) if m[1] == self.part]
        for k, (p, part, snapped) in enumerate(meas):
            ax.plot([0, p[0], p[0]], [0, 0, p[2]], ":", color="#e8590c", lw=1.0, zorder=29)
            ax.plot([p[0]], [p[2]], "o", ms=8, mfc="#e8590c", mec="white", zorder=31)
            ax.annotate("AB"[k], (p[0], p[2]), textcoords="offset points", xytext=(7, 6), color="#e8590c",
                        fontsize=11, fontweight="bold", zorder=31)
        if len(meas) == 2:
            a, b = meas[0][0], meas[1][0]
            ax.plot([a[0], b[0]], [a[2], b[2]], "-", color="#e8590c", lw=2.0, zorder=30)
        txt = self._measure_text() or ("MEASURE: click a point on the drawing\n(snaps to the nearest outline point)")
        ax.text(0.01, 0.99, txt, transform=ax.transAxes, va="top", ha="left", fontsize=8.5, family="monospace",
                zorder=40, bbox=dict(boxstyle="round", fc="white", ec="#e8590c", alpha=0.95))
        self.cv_side.draw_idle()

    def redraw_plan(self):
        if self.part == "nose":
            self._redraw_plan_nose()
        elif self.part in ("front", "rear"):
            self._redraw_plan_wing()

    def redraw_front(self):
        if self.part == "nose":
            self._redraw_front_nose()

    def _loops(self, st):
        return [self.model.section_loop(ei, st.sections[ei]) for ei in range(self.model.n_elem())]

    def _redraw_side_wing(self, fit=False):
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
            z0, z1 = P[:, 1].min(), P[:, 1].max()
            pad = 0.08 * (x1 - x0)
            ax.set_xlim(x0 - pad, x1 + pad)
            ax.set_ylim((z0 - pad) if m.is_rear() else -15, z1 + pad)
            self._fit_side = False
        else:
            ax.set_xlim(xl)
            ax.set_ylim(yl)
        self.cv_side.draw_idle()

    def _redraw_plan_wing(self):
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
        if self.part not in ("front", "rear"):
            return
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


    def _other_parts_lines(self):
        """Wireframe lines of the OTHER parts of the car, in the active part's drawing coordinates."""
        P = self.project
        target = P.nose if self.part == "nose" else self.model
        lines = []
        for key, mdl in P.parts():
            if mdl is target:
                continue
            try:
                if key == "nose":
                    if mdl.validity():
                        continue
                    G = mdl.grid(n_x=16)
                    C = mdl.to_car(G.reshape(-1, 3)).reshape(G.shape)
                    for row in C:
                        lines.append(row)
                    for j in range(0, C.shape[1], max(1, C.shape[1] // 8)):
                        lines.append(C[:, j])
                else:
                    yc = mdl.to_car(np.array([[0.0, 0.0, 0.0]]))[0][1]
                    for st in mdl.stations:
                        for ei in range(mdl.n_elem()):
                            C = mdl.to_car(mdl.section_points3d(ei, st.sections[ei], st.y))
                            lines.append(C)
                            C2 = C.copy()
                            C2[:, 1] = 2 * yc - C2[:, 1]
                            lines.append(C2)
                    if mdl.endplate.enabled:
                        ol = mdl.endplate_outline(spacing=10)
                        yi, yo = mdl.endplate_faces_at(ol[:, 0], ol[:, 1])
                        C = mdl.to_car(np.column_stack([ol[:, 0], yo, ol[:, 1]]))
                        lines.append(C)
                        C2 = C.copy()
                        C2[:, 1] = 2 * yc - C2[:, 1]
                        lines.append(C2)
            except Exception:  # noqa
                continue
        return [target.from_car(C) for C in lines]

    def redraw_3d(self, force=False):
        if not force and self.nb_view.index("current") != 1:
            self._dirty3d = True
            return
        if self.part in ("front", "rear"):
            self._redraw_3d_wing(force=True)
            return
        if self.part != "nose":
            return
        ax = self.ax_3d
        ax.clear()
        ax.computed_zorder = False
        try:
            ax.mouse_init(rotate_btn=[], pan_btn=[], zoom_btn=[])
        except Exception:  # noqa
            ax.disable_mouse_rotation()
        allP = self._redraw_3d_nose(ax)
        if self.v3_other.get():
            for L in self._other_parts_lines():
                ax.plot(L[:, 0], L[:, 1], L[:, 2], color="0.55", lw=0.5, zorder=0)
                allP.append(L)
        P = np.vstack(allP)
        lo, hi = P.min(0), P.max(0)
        lo[2] = 0.0
        if self.v3_ground.get():
            gx = [lo[0] - 50, hi[0] + 50, hi[0] + 50, lo[0] - 50]
            gy = [lo[1] - 20, lo[1] - 20, hi[1] + 20, hi[1] + 20]
            self._add_poly(ax, [list(zip(gx, gy, [0] * 4))], facecolor="#8fbc8f", edgecolor="none", alpha=0.25,
                           zorder=0)
        lo, hi = lo - 20, hi + 20
        lo[2] = 0.0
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

    def _redraw_3d_wing(self, force=False):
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
        other = self._other_parts_lines() if self.v3_other.get() else []
        for L in other:
            ax.plot(L[:, 0], L[:, 1], L[:, 2], color="0.55", lw=0.5, zorder=0)
        P = np.vstack(allP) if allP else np.zeros((1, 3))
        x0, x1 = P[:, 0].min(), P[:, 0].max()
        ymax = P[:, 1].max()
        y0, y1 = (min(sides) * ymax, max(sides) * ymax) if len(sides) > 1 else sorted([0, sg * ymax])
        z1 = P[:, 2].max()
        if other:
            O = np.vstack(other)
            x0, x1 = min(x0, O[:, 0].min()), max(x1, O[:, 0].max())
            y0, y1 = min(y0, O[:, 1].min()), max(y1, O[:, 1].max())
            z1 = max(z1, O[:, 2].max())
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
        if self.v_measure.get():
            if ev.button == 1:
                self._measure_click(ev)
            return
        if self.part == "nose":
            self._nose_press(ev)
            return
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
                      "start": [(s, s.sections[hit].x_le, s.sections[hit].z_le) for s in targets],
                      "slots": {id(s): m.measure_slots(s) for s in targets}}
        self.refresh_lists()
        self.refresh_fields()
        self.redraw_side()

    def _snap_on(self, ev=None):
        return bool(self.v_snap.get()) and not (ev is not None and "ctrl" in self._mods(ev))

    def on_side_motion(self, ev):
        if ev.inaxes is self.ax_side and ev.xdata is not None:
            self.mouse_var.set(f"X = {ev.xdata:8.2f}   Z = {ev.ydata:8.2f} mm")
        d = self._drag
        if not d or ev.xdata is None or ev.inaxes is not self.ax_side:
            return
        if self.part == "nose":
            self._nose_motion(ev)
            return
        m = self.model
        if d["type"] == "el":
            dx, dz = ev.xdata - d["x0"], ev.ydata - d["z0"]
            mods = self._mods(ev)
            if "shift" in mods:  # constrain to dominant axis
                if abs(dx) > abs(dz):
                    dz = 0
                else:
                    dx = 0
            ei = d["ei"]
            snap = self._snap_on(ev)
            msg = ""
            for s, x, z in d["start"]:
                slots = dict(d["slots"][id(s)])
                if snap and ei >= 1:
                    # flap: the gap stays locked, dragging slides it along its slot (overlap, 0.5 mm steps)
                    g0, o0 = slots[ei]
                    prev_c = s.sections[ei - 1].chord
                    o = round((o0 - dx) * 2) / 2
                    o = float(np.clip(o, -0.8 * g0, 0.9 * prev_c))
                    slots[ei] = (g0, o)
                    m.resnap(s, slots, from_ei=ei)
                    if s is self.cur_station:
                        msg = (f"{m.elements[ei].name}: gap locked at {g0:.2f} mm, overlap {o:.1f} mm "
                               f"(change the gap in the yellow bar)")
                else:
                    nx, nz = x + dx, z + dz
                    if snap:
                        nx, nz = round(nx * 2) / 2, round(nz * 2) / 2
                    sec = s.sections[ei]
                    sec.x_le, sec.z_le = round(nx, 3), round(nz, 3)
                    if snap:
                        lo = m.lowest_z_on(s, ei)                 # catch the min-clearance line
                        mc = m.settings.min_clearance
                        if abs(lo - mc) < 2.0:
                            sec.z_le += mc - lo
                            if s is self.cur_station:
                                msg = f"{m.elements[ei].name} sits on the {mc:.0f} mm clearance line"
                    if self.v_snap.get():
                        # Snap on (Ctrl only frees the element in your hand): the flaps behind keep their gaps
                        m.resnap(s, slots, from_ei=ei + 1)
            if msg:
                self.set_status(msg + "   (Ctrl+drag = free move)")
        elif d["type"] == "ep":
            x, z = float(ev.xdata), float(ev.ydata)
            if self._snap_on(ev):
                x, z = round(x), round(z)
                pts = m.endplate.custom_pts
                i = d["i"]
                tol = abs(self._data_per_px()) * 6
                for j in ((i - 1) % len(pts), (i + 1) % len(pts)):
                    if abs(pts[j][0] - x) < tol:
                        x = pts[j][0]
                    if abs(pts[j][1] - z) < tol:
                        z = pts[j][1]
            m.endplate.custom_pts[d["i"]] = [round(x, 3), round(z, 3)]
        self._redraw_side_wing()

    def _data_per_px(self):
        a = self.ax_side.transData.inverted().transform([[0, 0], [1, 0]])
        return float(a[1][0] - a[0][0])

    def on_side_release(self, ev):
        if self._drag:
            self._drag = None
            if self.part == "nose":
                self.project.nose._cache.clear()
                self.nose_after_edit()
                return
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
        if self.part not in ("front", "rear") or ev.inaxes is not self.ax_side:
            return
        m = self.model
        mods = self._mods(ev)
        sgn = 1 if ev.button == "up" else -1
        pf = PIVOT_FRAC[self.v_pivot.get()]
        targets = m.stations if self.v_allst.get() else [self.cur_station]
        snap = bool(self.v_snap.get())
        ei = self.sel_elem
        slots = {id(s): m.measure_slots(s) for s in targets}
        if "ctrl" in mods:
            self.push_undo("chord")
            step = (1.0 if "shift" in mods else 5.0)
            for s in targets:
                sec = s.sections[ei]
                c = sec.chord + sgn * step
                if snap:
                    c = round(c / step) * step
                m.set_chord_angle(sec, max(step, c), sec.angle, pf)
            self.set_status(f"Chord {s.sections[ei].chord:.0f} mm")
        else:
            self.push_undo("angle")
            step = (0.1 if "shift" in mods else 0.5)
            for s in targets:
                sec = s.sections[ei]
                a = sec.angle + sgn * step
                if snap:
                    a = round(a / step) * step
                m.set_chord_angle(sec, sec.chord, round(a, 4), pf)
            self.set_status(f"Angle {self.cur_station.sections[ei].angle:.2f} deg about {self.v_pivot.get()}")
        if snap:
            for s in targets:
                m.resnap(s, slots[id(s)], from_ei=max(1, ei))
        self.refresh_after_edit()

    def on_side_key(self, ev):
        if self.part not in ("front", "rear"):
            return
        k = ev.key or ""
        base = k.split("+")[-1]
        if base not in ("left", "right", "up", "down"):
            return
        step = 0.1 if "shift" in k else 1.0
        dx = {"left": -step, "right": step}.get(base, 0.0)
        dz = {"down": -step, "up": step}.get(base, 0.0)
        self.push_undo("nudge")
        m = self.model
        ei = self.sel_elem
        targets = m.stations if self.v_allst.get() else [self.cur_station]
        for s in targets:
            slots = m.measure_slots(s)
            if self.v_snap.get() and ei >= 1:
                g, o = slots[ei]
                slots[ei] = (max(0.1, g + dz), o - dx)
                m.resnap(s, slots, from_ei=ei)
            else:
                s.sections[ei].x_le += dx
                s.sections[ei].z_le += dz
                if self.v_snap.get():
                    m.resnap(s, slots, from_ei=ei + 1)
        self.refresh_after_edit()

    def refresh_after_edit(self):
        m = self.model
        if self.part in ("front", "rear") and m.endplate.auto_fit and m.endplate.shape != "Custom":
            try:
                m.autofit_endplate()
            except Exception:  # noqa
                pass
        self.refresh_fields()
        self.redraw_side()
        self._dirty3d = True
        if self.nb_view.index("current") == 2:
            self.redraw_plan()
        self.aero_request()

    # ================================================================ snapping
    def _on_snap_toggle(self):
        self.model.settings.snap = bool(self.v_snap.get())
        self.set_status("Snap ON: flaps keep their gap to the element in front; dragging a flap slides it along "
                        "its slot" if self.v_snap.get() else "Snap OFF: everything moves freely")

    def focus_gap(self):
        """Edit > Gap between elements: jump to the yellow bar above the Side view."""
        if self.part not in ("front", "rear"):
            self.set_part(self.project.active if self.project.active in ("front", "rear") else "front")
        self.nb_view.select(0)
        self.update_idletasks()
        self.e_tb_gap.focus_set()
        self.e_tb_gap.select_range(0, "end")
        self.set_status("Type the gap between the elements (mm) and press Enter - every flap snaps to it")

    def _key_measure(self, ev):
        if isinstance(ev.widget, (tk.Entry, ttk.Entry, tk.Text, ttk.Combobox)) or self.part == "cfd":
            return
        self.v_measure.set(not self.v_measure.get())
        self._measure_toggle()

    def open_guide(self, anchor=None):
        GuideWindow.show(self, anchor)

    def set_all_slots_tb(self):
        """Yellow bar: put every flap on every plane at the typed gap and/or overlap."""
        m = self.model
        if self.part not in ("front", "rear"):
            return
        if m.n_elem() < 2:
            self.set_status("Only one element - there is no gap to set. Add a flap in the Wing tab first.")
            return
        gt, ot = self.v_tb_gap.get().strip(), self.v_tb_ovl.get().strip()
        try:
            g = float(gt) if gt else None
            o = float(ot) if ot else None
        except ValueError:
            messagebox.showerror(APP, "Type numbers in mm, e.g. 12 or 12.5")
            return
        if g is None and o is None:
            self.set_status("Type a gap (and/or an overlap) in the yellow bar, then press Enter")
            return
        if g is not None and g <= 0:
            messagebox.showerror(APP, "The gap must be more than 0 mm")
            return
        self.push_undo()
        short = [0.0]

        def f():
            short[0] = m.set_all_slots(gap=g, overlap=o)
        if self.guard(f):
            self.refresh_after_edit()
            what = " and ".join(t for t in ((f"gap {g:g} mm" if g is not None else ""),
                                            (f"overlap {o:g} mm" if o is not None else "")) if t)
            if short[0] > 0.01:
                self.set_status(f"Every flap set to {what} - but with that overlap some flaps can't get that close "
                                f"(up to {short[0]:.1f} mm more): increase the overlap")
            else:
                self.set_status(f"Every flap on every plane is now at {what}")

    def set_slot(self, ei, from_toolbar=False):
        """Type a gap / overlap: the flap snaps there (and everything behind it follows)."""
        if ei < 1:
            return
        m = self.model

        def f():
            if from_toolbar:
                g, o = fnum(self.v_tb_gap, "gap"), fnum(self.v_tb_ovl, "overlap")
            else:
                _, vg, vo = next(t for t in self.slot_vars if t[0] == ei)
                g, o = fnum(vg, "gap"), fnum(vo, "overlap")
            if g <= 0:
                raise ValueError("The gap must be > 0 mm")
            targets = m.stations if self.v_allst.get() else [self.cur_station]
            for s in targets:
                slots = m.measure_slots(s)
                slots[ei] = (g, o)
                m.resnap(s, slots, from_ei=ei)
            self.set_status(f"{m.elements[ei].name}: gap {g:g} mm, overlap {o:g} mm on "
                            + ("all planes" if self.v_allst.get() else f"plane {self.cur_station.name}"))
        self.push_undo()
        if self.guard(f):
            self.refresh_after_edit()

    def snap_all_planes(self):
        if self.part not in ("front", "rear") or self.model.n_elem() < 2:
            self.set_status("Nothing to snap (single element or not a wing)")
            return
        m = self.model
        ref = m.measure_slots(self.cur_station)
        if self.slot_vars:
            try:
                ref = {ei: (fnum(vg, "gap"), fnum(vo, "overlap")) for ei, vg, vo in self.slot_vars}
            except ValueError:
                pass
        self.push_undo()

        def f():
            for s in m.stations:
                m.resnap(s, ref, from_ei=1)
        if self.guard(f):
            self.refresh_after_edit()
            self.set_status("Every flap on every plane snapped to: " +
                            ", ".join(f"{m.elements[k].name} {g:g}/{o:g} mm" for k, (g, o) in ref.items()))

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
        name = self.v_preset.get()
        if not messagebox.askyesno(APP, f"Replace the current {'rear' if self.model.is_rear() else 'front'} wing "
                                        f"with the preset\n'{name}'?"):
            return
        self.push_undo()
        keep = self.model.settings
        self.model.load_preset(name)
        self.model.settings = keep
        self.cur_station = self.model.mid()
        self.sel_elem = 0
        self.refresh_all(fit=True)
        self.set_status(f"Loaded preset: {name}")

    def new_project(self):
        if not messagebox.askyesno(APP, "Start a new project (front wing, rear wing and nose cone back to the "
                                        "defaults)?\nUnsaved changes will be lost (Ctrl+Z undoes it)."):
            return
        self.push_undo()
        self.project = AeroProject()
        self._project_path = None
        self.v_proj_label.set("Untitled project")
        self.title(f"{APP} v{VERSION}")
        self._part_state = {}
        self.set_part("front")

    def apply_general(self):
        def f():
            s = self.model.settings
            s.wing_name = self.v_wname.get().strip() or ("RearWing" if self.model.is_rear() else "FrontWing")
            n = int(fnum(self.v_npts, "Points per surface"))
            if not 20 <= n <= 1000:
                raise ValueError("Points per surface must be between 20 and 1000")
            s.n_pts = n
            s.side = self.v_side.get()
            s.min_clearance = fnum(self.v_minclr, "Min ground clearance")
            s.max_height = max(0.0, fnum(self.v_maxh, "Max height"))
            s.max_width = max(0.0, fnum(self.v_maxw, "Max width"))
            s.max_overhang = max(0.0, fnum(self.v_maxo, "Max overhang"))
            self.model._cache.clear()
        self.push_undo()
        if self.guard(f):
            self.refresh_all()
            self.set_status("General settings applied")

    def apply_element(self):
        m = self.model
        keep = bool(self.v_snap.get()) and m.n_elem() > 1
        slots = {id(s): m.measure_slots(s) for s in m.stations} if keep else None

        def f():
            e = m.elements[self.sel_elem]
            e.name = self.v_el_name.get().strip() or e.name
            e.kind = self.v_el_kind.get()
            e.code = self.v_el_code.get().strip()
            e.cm_thickness = fnum(self.v_el_cmt, "Max thickness")
            e.cm_camber = fnum(self.v_el_cmc, "Max camber")
            e.kt_te_angle = fnum(self.v_el_kte, "K-T trailing edge angle")
            e.inverted = bool(self.v_el_inv.get())
            e.te_thickness = max(0.0, fnum(self.v_el_te, "TE thickness"))
            m.validate_element(e)
            if slots:                   # Snap: a new aerofoil (thicker, thinner ...) keeps every gap
                for s in m.stations:
                    m.resnap(s, slots[id(s)], from_ei=max(1, self.sel_elem))
        self.push_undo()
        if self.guard(f):
            self.refresh_all()
            self.set_status("Element updated" + (" - flaps kept their gaps (Snap)" if slots else ""))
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
        g, o = self.model.uniform_slot() if self.model.n_elem() > 1 else (None, None)
        g = 12.0 if g is None else g
        o = 15.0 if o is None else o
        self.push_undo()
        if self.guard(lambda: self.model.add_element(gap=g, overlap=o)):
            self.sel_elem = self.model.n_elem() - 1
            self.refresh_all(fit=True)
            self.set_status(f"Added {self.model.elements[-1].name} behind the last element: gap {g:g} mm, "
                            f"overlap {o:g} mm")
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
        m = self.model
        keep = bool(self.v_snap.get()) and m.n_elem() > 1
        slots = {id(s): m.measure_slots(s) for s in m.stations} if keep else None

        def f():
            sel = self.v_pf_el.get()
            eis = list(range(m.n_elem())) if sel == "All elements" else [int(sel.split()[0][1:]) - 1]
            taper = fnum(self.v_pf_taper, "taper")
            if taper <= 0:
                raise ValueError("Taper must be > 0")
            m.apply_planform(eis, fnum(self.v_pf_sweep, "sweep"), fnum(self.v_pf_dih, "dihedral"),
                             taper, fnum(self.v_pf_twist, "twist"))
            if slots:                   # Snap: the flaps behind keep their gaps (all elements: every flap)
                first = 1 if len(eis) > 1 else max(eis) + 1
                for s in m.stations:
                    m.resnap(s, slots[id(s)], from_ei=first)
        self.push_undo()
        if self.guard(f):
            self.refresh_all()
            self.set_status("Planform applied" + (" - flaps kept their gaps (Snap)" if slots else ""))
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
            moved = abs(delta["x_le"]) > 1e-9 or abs(delta["z_le"]) > 1e-9
            targets = m.stations if self.v_allst.get() else [self.cur_station]
            snap = bool(self.v_snap.get())
            for s in targets:
                slots = m.measure_slots(s)
                t = s.sections[ei]
                t.x_le += delta["x_le"]
                t.z_le += delta["z_le"]
                t.camber_scale = max(0.0, t.camber_scale + delta["camber_scale"])
                t.thickness_scale = max(0.05, t.thickness_scale + delta["thickness_scale"])
                t.curl = float(np.clip(t.curl + delta["curl"], -90.0, 90.0))
                if abs(delta["chord"]) > 1e-9 or abs(delta["angle"]) > 1e-9:
                    m.set_chord_angle(t, t.chord + delta["chord"], t.angle + delta["angle"], pf)
                if snap:
                    # typed positions are kept; a changed angle / chord keeps the flap in its slot,
                    # and everything behind follows
                    m.resnap(s, slots, from_ei=(ei + 1) if (moved or ei == 0) else ei)
        self.push_undo()
        if self.guard(f):
            self.refresh_after_edit()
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
        xdir = self.v_cxdir2.get() if self.model.relative_to_rear() else self.v_cxdir.get()
        s.car_x_dir = xdir or s.car_x_dir
        s.wing_gap_front = fnum(self.v_wgap, "Wing front behind car front")
        s.rear_axle_x = fnum(self.v_rax, "Rear axle X")
        s.rear_axle_y = fnum(self.v_ray, "Rear axle Y")
        s.rear_axle_z = fnum(self.v_raz, "Rear axle Z")
        s.rear_axle_height = fnum(self.v_rah, "Axle height above ground")
        s.wing_gap_rear = fnum(self.v_rgap, "Wing rear behind rear axle")
        self.project.sync_car_reference(self.model)

    def _show_place_frames(self):
        mode = str(self.v_place.get())
        self.fr_off.grid_remove()
        self.fr_car.grid_remove()
        self.fr_axle.grid_remove()
        if mode.startswith("Relative to car front"):
            self.fr_car.grid()
        elif mode.startswith("Relative to rear"):
            self.fr_axle.grid()
        else:
            self.fr_off.grid()

    def _on_place_mode(self):
        self._show_place_frames()
        self.update_placement()


    def axle_from_front(self):
        try:
            cy, cz, ch = fnum(self.v_cfy, "Car front Y"), fnum(self.v_cfz, "Car front Z"), fnum(self.v_cfh, "height")
            h = fnum(self.v_rah, "Axle height")
        except ValueError as ex:
            messagebox.showerror(APP, str(ex))
            return
        self.v_ray.set(fmt(cy, 2))
        self.v_raz.set(fmt(cz - ch + h, 2))
        self.update_placement()
        self.set_status("Rear axle Y / Z set from the car front point's centreline and ground")

    def _place_text(self):
        try:
            p = self.model.placement_summary()
            lo, hi = p["lo"], p["hi"]
            u = self.model.settings.units
            k = 0.001 if u == "m" else 1.0
            ref = (f"wing rear at X = {p['rear_x']*k:.4g}" if self.model.relative_to_rear()
                   else f"wing front at X = {p['front_x']*k:.4g}")
            extra = ""
            if self.model.relative_to_rear():
                dist = axle_behind_front(self.model.settings)
                extra = f"\n  rear axle {dist:.0f} mm behind the car front point"
                if dist < 1500:
                    extra += "  ** check Rear axle X **"
            self.v_place_info.set(
                f"Exported wing in car coordinates [{u}]:\n"
                f"  X {lo[0]*k:10.4g} .. {hi[0]*k:10.4g}\n"
                f"  Y {lo[1]*k:10.4g} .. {hi[1]*k:10.4g}\n"
                f"  Z {lo[2]*k:10.4g} .. {hi[2]*k:10.4g}\n"
                f"  {ref}, ground Z = {p['ground_z']*k:.4g}, centreline Y = {p['centre_y']*k:.4g}" + extra)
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


    def _export_part(self, key, folder, ask_open=True):
        """Export one part into folder -> (root, files, notes)."""
        mdl = self.project.part(key)
        if key == "nose":
            opts = {k: v.get() for k, v in self.n_ex_vars.items()}
        else:
            opts = {k: v.get() for k, v in self.ex_vars.items()}
        root, files = mdl.export(folder, opts, project=self.project)
        return root, files, getattr(mdl, "last_notes", [])

    def do_export(self):
        if self.part == "cfd":
            self.cfd_write_only()
            return
        try:
            if self.part == "nose":
                self.nose_read_placement()
                s = self.project.nose.settings
                var, txt = self.v_n_dir, self.txt_n_export
            else:
                self._read_export_settings()
                s = self.model.settings
                var, txt = self.v_dir, self.txt_export
            d = s.export_dir
            if not d:
                d = filedialog.askdirectory(title="Choose export folder")
                if not d:
                    return
                s.export_dir = d
                var.set(d)
            root, files, notes = self._export_part(self.part, d)
        except Exception as ex:
            messagebox.showerror(APP, f"Export failed:\n{ex}")
            traceback.print_exc()
            return
        rel = [os.path.relpath(f, root) for f in files]
        txt.delete("1.0", "end")
        txt.insert("1.0", f"{len(files)} files written to\n{root}\n\n" +
                   ("\n".join(notes) + "\n\n" if notes else "") + "\n".join(rel))
        if any("failed" in n for n in notes):
            messagebox.showwarning(APP, "\n".join(notes))
        self.set_status(f"Exported {len(files)} files to {root}")
        if messagebox.askyesno(APP, f"Exported {len(files)} files to:\n{root}\n\nOpen the folder?"):
            self._open_path(root)

    def export_all(self):
        try:
            if self.part in ("front", "rear"):
                self._read_export_settings()
            elif self.part == "nose":
                self.nose_read_placement()
        except Exception as ex:  # noqa
            messagebox.showerror(APP, str(ex))
            return
        d = filedialog.askdirectory(title="Export ALL parts into this folder",
                                    initialdir=self.project.front.settings.export_dir or None)
        if not d:
            return
        out, warn = [], []
        for key, lab in (("front", "Front wing"), ("rear", "Rear wing"), ("nose", "Nose cone")):
            try:
                root, files, notes = self._export_part(key, d)
                out.append(f"{lab}: {len(files)} files -> {os.path.basename(root)}")
                warn += [f"{lab}: {n}" for n in notes if "failed" in n]
            except Exception as ex:  # noqa
                warn.append(f"{lab}: {ex}")
        msg = "\n".join(out) + ("\n\nProblems:\n" + "\n".join(warn) if warn else "")
        self.set_status(f"Exported all parts to {d}")
        if messagebox.askyesno(APP, msg + f"\n\nOpen {d}?"):
            self._open_path(d)

    # ================================================================ project files
    def _set_title(self, path):
        self.title(f"{APP} v{VERSION} - {os.path.basename(path)}")
        self.v_proj_label.set(os.path.basename(path))

    def save_project(self, as_new=False):
        try:
            if self.part in ("front", "rear"):
                self._read_export_settings()
            elif self.part == "nose":
                self.nose_read_placement()
            elif self.part == "cfd":
                self.cfd_read_ui()
        except Exception:  # noqa
            pass
        path = self._project_path
        if as_new or not path:
            path = filedialog.asksaveasfilename(title="Save project", defaultextension=".fwd.json",
                                                initialfile=f"{self.project.front.settings.wing_name}.fwd.json",
                                                filetypes=[("Front Wing Designer project", "*.fwd.json *.json")])
            if not path:
                return
        try:
            self.project.save(path)
            self._project_path = path
            self.set_status(f"Saved {path} (front wing, rear wing, nose cone and CFD settings)")
            self._set_title(path)
        except Exception as ex:
            messagebox.showerror(APP, f"Save failed:\n{ex}")

    def open_project(self, path=None):
        if not path:
            path = filedialog.askopenfilename(title="Open project",
                                              filetypes=[("Front Wing Designer project", "*.fwd.json *.json"),
                                                         ("All", "*.*")])
        if not path:
            return
        self.push_undo()
        if self.guard(lambda: self.project.load(path)):
            self._project_path = path
            self._part_state = {}
            self.sel_elem = 0
            self.model = self.project.front
            self.cur_station = self.model.mid()
            self.set_part(self.project.active if self.project.active in PARTS else "front")
            self._set_title(path)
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
        ext = lambda p: os.path.splitext(p)[1].lower()  # noqa: E731
        images = [p for p in files if ext(p) in IMAGE_EXT]
        if images:
            self.toggle_ai(True)
            self.ai_panel.attach(images)
            self.set_status(f"{len(images)} photo(s) attached to the AI request")
            files = [p for p in files if p not in images]
            if not files:
                return
        projects = [p for p in files if p.lower().endswith(".json")]
        foils = [p for p in files if ext(p) in (".dat", ".txt", ".csv")]
        profiles = [p for p in files if ext(p) in (".dxf", ".svg")]
        meshes = [p for p in files if ext(p) in MESH_EXTS]
        other = [p for p in files if p not in projects + foils + profiles + meshes]
        if projects:
            self.open_project(projects[0])
            if len(projects) > 1:
                messagebox.showinfo(APP, f"Opened {os.path.basename(projects[0])}.\n"
                                         f"Only one project can be open at a time.")
        elif profiles:
            self.set_part("nose")
            self.nose_import(profiles[0])
        elif meshes:
            if messagebox.askyesno(APP, f"Use '{os.path.basename(meshes[0])}' as the car body for CFD?"):
                self.project.cfd.car_file = meshes[0]
                self.set_part("cfd")
        elif foils:
            if self.part not in ("front", "rear"):
                self.set_part("front")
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
                                   "\n\nDrop a project (.fwd.json), an aerofoil (.dat / .txt), a chassis profile "
                                   "(.dxf / .svg), a car body (.stl / .obj / .ply / .step / .iges) or reference "
                                   "photos for the AI designer.")

    # ================================================================ AI designer
    def toggle_ai(self, on=None):
        """Show the AI designer in place of the current part's controls (or go back to them)."""
        if on is not None:
            self.v_ai.set(bool(on))
        if self.v_ai.get() and self.part == "cfd":
            self.set_part(self.project.active if self.project.active in PARTS else "front")
            return
        self._show_left_panel()
        if self.v_ai.get():
            self.set_status("AI designer - it designs the part you are on: " +
                            {"front": "front wing", "rear": "rear wing", "nose": "nose cone"}.get(self.part, ""))

    def _show_left_panel(self):
        if self.part == "cfd":
            self.ai_panel.pack_forget()
            return
        normal = self.nb_left if self.part in ("front", "rear") else self.nb_nose
        if self.v_ai.get():
            normal.pack_forget()
            self.ai_panel.pack(fill="both", expand=True)
            self.ai_panel.on_part()
        else:
            self.ai_panel.pack_forget()
            normal.pack(fill="both", expand=True)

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
        if self.part == "nose":
            self._text_window("SolidWorks import steps - nose cone", nose_guide(self.project.nose))
        else:
            self._text_window("SolidWorks import steps", solidworks_guide(self.model))

    def show_controls(self):
        self._text_window("Controls", """PARTS
  Front wing / Rear wing / Nose cone / CFD buttons at the top (or Alt+1 ... Alt+4).
  One project file holds all of them (File > Save project).
  AI designer (Ctrl+I): describe the part you are on in words / photos and the AI builds it.

SIDE VIEW - WINGS (X-Z)
  Plane drop-down / < > ............ choose the profile plane you are editing
  Left click on an element ......... select it
  Left drag ........................ move it. With SNAP on, a flap keeps its gap and slides
                                     along its slot (left/right = overlap, 0.5 mm steps); every
                                     element behind it follows
  Ctrl + drag ...................... free move of the element you hold (flaps behind still follow)
  Yellow bar: Gap between elements . type a gap (and/or overlap) + Enter or 'Set for all flaps'
                                     -> every flap on every plane snaps to it  (Ctrl+G jumps there)
  Mouse wheel ...................... angle 0.5 deg (Shift: 0.1); flaps behind keep their slot
  Ctrl + wheel ..................... chord 5 mm (Ctrl+Shift: 1 mm)
  Arrow keys ....................... nudge 1 mm (Shift: 0.1 mm); with Snap a flap's arrows change
                                     its gap (up/down) and overlap (left/right)
  Main element + Snap .............. 0.5 mm grid, catches the minimum-clearance line
  Section tab > Gap between elements (per flap) .. a different gap / overlap for each flap
  'Apply to ALL planes' ............ drags, wheel and edits hit every plane at once

ENDPLATE (Endplate tab > Freeform > 'Drag corner points in Side view')
  Drag orange squares .............. move corners (Snap: 1 mm grid + lines up with neighbours)
  Double click near an edge ........ add a corner point
  Right click a corner ............. delete it
  Fit > 'Keep fitted while editing' re-fits the endplate after every change

NOSE CONE
  Side view: drag the orange circle (tip: length + height) or square (chassis profile height).
  Snap rounds to whole mm and catches the car front point.
  Drop a .dxf / .svg on the window to use it as the chassis front profile.

PLAN VIEW
  Click near a plane line .......... make it the active plane (wings)

AEROFOIL CFD (2D) VIEW (wings)
  Shows the 2-D CFD (panel method) of the element you selected - or the whole plane - as drawn:
  flow field, surface pressure, polars. It recalculates by itself after every change.
  Speed / Ground effect / Angle change (what-if tilt) / Detail / Colour by: in the yellow bar.

3D VIEW (SolidWorks style)
  Middle drag or left drag ......... rotate
  Ctrl+middle drag / right drag .... pan
  Shift+drag or mouse wheel ........ zoom (wheel zooms towards the cursor)
  Alt+drag, Q / E .................. tilt (roll) the view
  Space ............................ view selector (standard views, saved views)
  F or double middle-click ......... zoom to fit
  Arrow keys ....................... rotate 15 deg (Shift: 90 deg)
  Show > Other parts ............... the rest of the car in grey (same car coordinates)

CFD
  Tick the parts, (optionally) a car body file, then Run CFD. Needs WSL Ubuntu with
  OpenFOAM (the CFD tab installs it). Results: downforce, drag, SCz / SCx, L/D, balance.

GENERAL
  Ctrl+Z / Ctrl+Y undo / redo, Ctrl+S save project, Ctrl+O open, Ctrl+E export this part
  Drop a project (.fwd.json), an aerofoil (.dat), a chassis profile (.dxf / .svg) or a
  car body (.stl / .obj / .ply / .step / .iges) onto the window.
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
        if self.cfd_runner and self.cfd_runner.running():
            if not messagebox.askyesno(APP, "A CFD run is still going. Close anyway? (It keeps running in WSL "
                                            "until it finishes; use Stop first to end it.)"):
                return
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

