"""
Make the pictures for docs/USER_GUIDE.md: real screenshots of the app with the controls each section talks
about outlined and numbered. Linux only (needs an X display), e.g.

    xvfb-run -a -s "-screen 0 1600x1000x24" python tools/make_guide_images.py

Writes docs/guide/*.png. Re-run it after changing the UI.
"""
from __future__ import annotations

import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", "/tmp/fwd_guide_appdata")

import numpy as np                                     # noqa: E402
from PIL import Image, ImageDraw, ImageFont, ImageGrab  # noqa: E402
from tkinter import messagebox                         # noqa: E402

import updater                                         # noqa: E402
updater.load_config = lambda: {"auto_check": False}
import wing_core as w                                  # noqa: E402
import wing_designer as wd                             # noqa: E402

messagebox.askyesno = lambda *a, **k: True
OUT = os.path.join(ROOT, "docs", "guide")
os.makedirs(OUT, exist_ok=True)
ORANGE = (232, 89, 12)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
MAXW = 980

app = wd.App()
app.geometry("1360x860+0+0")
made, failed = [], []


# ----------------------------------------------------------------------------- helpers
def pump(t=0.6):
    t0 = time.time()
    while time.time() - t0 < t:
        app.update()
        time.sleep(0.02)


def box(wdg, pad=2):
    app.update_idletasks()
    x = wdg.winfo_rootx() - app.winfo_rootx()
    y = wdg.winfo_rooty() - app.winfo_rooty()
    return (x - pad, y - pad, x + wdg.winfo_width() + pad, y + wdg.winfo_height() + pad)


def union(*bs):
    bs = [b for b in bs if b]
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def walk(root):
    for c in root.winfo_children():
        yield c
        yield from walk(c)


def find(root, text, cls=None, start=False):
    for c in walk(root):
        try:
            t = c.cget("text")
        except Exception:  # noqa
            continue
        if not isinstance(t, str):
            continue
        if (t.startswith(text) if start else t == text) and (cls is None or c.winfo_class() == cls):
            if c.winfo_ismapped():
                return c
    raise LookupError(f"widget '{text}' not found")


def find_cls(root, cls):
    for c in walk(root):
        if c.winfo_class() == cls and c.winfo_ismapped():
            return c
    raise LookupError(cls)


def row(wdg):
    """Union of the widgets on the same grid row of the same parent (label + entry + unit)."""
    try:
        r = int(wdg.grid_info()["row"])
    except Exception:  # noqa
        return box(wdg)
    sibs = [c for c in wdg.master.winfo_children() if c.winfo_manager() == "grid" and c.winfo_ismapped()
            and int(c.grid_info()["row"]) == r]
    return union(*[box(c) for c in sibs])


def rows(*labels, root=None, start=False):
    return union(*[row(find(root or app, t, start=start)) for t in labels])


def sec_open(title_start, root=None, open_=True):
    b = find(root or app, "▸  " + title_start, start=True) if open_ else None
    if b is not None:
        b.invoke()
        pump(0.2)


def strip_top(b, h=30):
    return (b[0], b[1], b[2], b[1] + h)


def grab():
    pump(0.4)
    x, y = app.winfo_rootx(), app.winfo_rooty()
    return ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height()),
                          xdisplay=os.environ.get("DISPLAY"))


def axes_px(ax, cv, x, z):
    """Data point of a matplotlib axes -> pixel in app-window coordinates."""
    X, Y = ax.transData.transform([[x, z]])[0]
    wdg = cv.get_tk_widget()
    bx = box(wdg, 0)
    return bx[0] + X, bx[1] + (wdg.winfo_height() - Y)


def save(name, items, crop=None, scale=None):
    """items: (number, box) or (number, box, side). side: 'l', 'r', 't', 'b' = numbered badge in a margin
    on that side with a thin line to the box (default 'l'); 'in' = badge on the box's top-left corner."""
    img = grab().convert("RGB")
    if crop is None:
        crop = (0, 0, img.width, img.height)
    crop = tuple(int(v) for v in crop)
    img = img.crop(crop)
    items = [(it[0], it[1], it[2] if len(it) > 2 else "l") for it in items]
    used = {side for _, _, side in items}
    M = 46
    ml, mr, mt, mb = (M if "l" in used else 0), (M if "r" in used else 0), (M if "t" in used else 0), \
        (M if "b" in used else 0)
    canvas = Image.new("RGB", (img.width + ml + mr, img.height + mt + mb), "white")
    canvas.paste(img, (ml, mt))
    dr = ImageDraw.Draw(canvas)
    fnt = ImageFont.truetype(FONT, 17)
    loc = []
    for n, b, side in items:
        b = (b[0] - crop[0] + ml - 2, b[1] - crop[1] + mt - 2, b[2] - crop[0] + ml + 2, b[3] - crop[1] + mt + 2)
        b = (max(b[0], ml + 1), max(b[1], mt + 1), min(b[2], ml + img.width - 2), min(b[3], mt + img.height - 2))
        if b[2] <= b[0] or b[3] <= b[1]:
            print(f"  {name}: callout {n} is outside the picture - skipped")
            continue
        loc.append((n, b, side))
        dr.rounded_rectangle(b, radius=6, outline=ORANGE, width=3)
    R = 13
    for side in ("l", "r", "t", "b"):
        group = [it for it in loc if it[2] == side]
        if side in "lr":
            group.sort(key=lambda it: 0.5 * (it[1][1] + it[1][3]))
            last = -1e9
            for n, b, _ in group:
                cy = max(0.5 * (b[1] + b[3]), last + 2 * R + 4, R + 2)
                last = cy
                cx = ml / 2 if side == "l" else canvas.width - mr / 2
                ex = b[0] if side == "l" else b[2]
                dr.line([(cx + (R if side == "l" else -R), cy), (ex, 0.5 * (b[1] + b[3]))], fill=ORANGE, width=2)
                dr.ellipse((cx - R, cy - R, cx + R, cy + R), fill=ORANGE, outline="white", width=2)
                dr.text((cx, cy), str(n), font=fnt, fill="white", anchor="mm")
        else:
            group.sort(key=lambda it: 0.5 * (it[1][0] + it[1][2]))
            last = -1e9
            for n, b, _ in group:
                cx = max(0.5 * (b[0] + b[2]), last + 2 * R + 4, R + 2)
                last = cx
                cy = mt / 2 if side == "t" else canvas.height - mb / 2
                ey = b[1] if side == "t" else b[3]
                dr.line([(cx, cy + (R if side == "t" else -R)), (0.5 * (b[0] + b[2]), ey)], fill=ORANGE, width=2)
                dr.ellipse((cx - R, cy - R, cx + R, cy + R), fill=ORANGE, outline="white", width=2)
                dr.text((cx, cy), str(n), font=fnt, fill="white", anchor="mm")
    for n, b, side in loc:
        if side == "in":
            cx, cy = b[0] + 2, b[1] + 2
            cx, cy = max(cx, R + 1), max(cy, R + 1)
            dr.ellipse((cx - R, cy - R, cx + R, cy + R), fill=ORANGE, outline="white", width=2)
            dr.text((cx, cy), str(n), font=fnt, fill="white", anchor="mm")
    img = canvas
    if scale is None and img.width > MAXW:
        scale = MAXW / img.width
    if scale and abs(scale - 1) > 1e-3:
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    img.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(
        os.path.join(OUT, name), optimize=True)
    made.append(name)


def text_box(ax, cv, startswith, near=None):
    """Pixel box (app-window coordinates) of a text drawn in a matplotlib axes, e.g. a 'gap 12.0' label."""
    cv.draw()
    ren = cv.get_renderer()
    wdg = cv.get_tk_widget()
    bx = box(wdg, 0)
    best = None
    for t in ax.texts:
        if t.get_text().startswith(startswith):
            e = t.get_window_extent(renderer=ren)
            b = (bx[0] + e.x0, bx[1] + wdg.winfo_height() - e.y1, bx[0] + e.x1, bx[1] + wdg.winfo_height() - e.y0)
            if near is None:
                return b
            d = (0.5 * (b[0] + b[2]) - near[0]) ** 2 + (0.5 * (b[1] + b[3]) - near[1]) ** 2
            if best is None or d < best[0]:
                best = (d, b)
    if best is None:
        raise LookupError(startswith)
    return best[1]


def left_crop():
    b = box(app.left, 0)
    return (0, b[1] - 4, min(b[2] + 6, app.winfo_width()), b[3])


def right_crop(top_extra=0):
    b = box(app.right, 0)
    return (b[0] - 4, b[1] - 4 - top_extra, b[2], b[3])


def job(fn):
    try:
        fn()
    except Exception:  # noqa
        failed.append(fn.__name__)
        traceback.print_exc()


# ----------------------------------------------------------------------------- pictures
def main_window():
    app.set_part("front")
    app.v_preset.set(w.PRESETS[2])
    app.apply_preset()
    app.nb_view.select(0)
    app.nb_left.select(0)
    app.sel_elem = 1
    app.refresh_all(fit=True)
    pump(0.8)
    items = [(1, union(box(find(app, "Front wing")), box(find(app, "CFD"))), "t"),
             (2, strip_top(box(app.nb_left), 26), "l"),
             (3, (box(app.nb_left)[0], box(app.nb_left)[1] + 28, box(app.nb_left)[2], box(app.nb_left)[3]), "l"),
             (4, strip_top(box(app.nb_view), 26), "t"),
             (5, box(app.cb_side_st.master), "r"),
             (6, box(app.fr_snapbar), "r"),
             (7, box(app.cv_side.get_tk_widget(), -4), "r"),
             (8, box(find(app, "?  User guide")), "t"),
             (9, find_status(), "b")]
    save("main_window.png", items)


def find_status():
    for c in app.winfo_children():
        if c.winfo_class() == "TFrame" and str(c.cget("relief")) == "sunken":
            return box(c)
    raise LookupError("status bar")


def wing_tab():
    app.nb_left.select(0)
    pump(0.3)
    tab = app.nb_left.nametowidget(app.nb_left.tabs()[0])
    items = [(1, rows("Preset", root=tab)),
             (2, box(find(tab, "Load preset (replaces this wing)"))),
             (3, box(find_cls(tab, "Treeview"))),
             (4, union(box(find(tab, "Add element")), box(find(tab, "Remove selected")))),
             (5, rows("Aerofoil type", "NACA code", root=tab)),
             (6, box(find(tab, "Import .dat..."))),
             (7, rows("Inverted (downforce)", root=tab)),
             (8, rows("Trailing edge thickness", root=tab)),
             (9, box(find(tab, "Apply to element"))),
             (10, box(find(tab, "▸  General", start=True)))]
    save("wing_tab.png", items, crop=left_crop())


def planes_tab():
    app.nb_left.select(1)
    pump(0.3)
    tab = app.nb_left.nametowidget(app.nb_left.tabs()[1])
    b_btns = union(*[box(find(tab, t)) for t in ("Add midway", "Add at Y...", "Delete plane", "Re-interpolate planes")])
    items = [(1, box(find_cls(tab, "Treeview"))),
             (2, rows("Name", "Distance from centreline", root=tab)),
             (3, b_btns),
             (4, box(find(tab, "▸  Planform", start=True))),
             (5, box(find(tab, "▸  Tip curl", start=True))),
             (6, box(find(tab, "▸  Offset / copy", start=True)))]
    save("planes_tab.png", items, crop=left_crop())


def section_tab():
    app.nb_left.select(2)
    app.sel_elem = 1
    app.refresh_fields()
    pump(0.4)
    tab = app.nb_left.nametowidget(app.nb_left.tabs()[2])
    items = [(1, rows("Plane", "Element", root=tab)),
             (2, rows("Chord", "Angle (TE up = +)", "Leading edge X", "Leading edge Z", root=tab)),
             (3, rows("Apply to ALL planes", root=tab)),
             (4, box(find(tab, "Apply section"))),
             (5, box(app.fr_slots)),
             (6, box(find(tab, "Snap all planes to these gaps"))),
             (7, box(find(tab, "▸  More section options", start=True))),
             (8, box(app.txt_report))]
    save("section_tab.png", items, crop=left_crop())


def snap_bar():
    app.nb_left.select(0)
    app.nb_view.select(0)
    app.sel_elem = 1
    app.v_show_gap.set(True)
    app.v_tb_gap.set("12")
    app.set_all_slots_tb()
    app.refresh_all(fit=True)
    pump(0.6)
    m, st = app.model, app.cur_station
    A = np.column_stack(m.section_loop(0, st.sections[0]))
    B = np.column_stack(m.section_loop(1, st.sections[1]))
    d, pa, pb = w.min_dist(A, B)
    (x1, y1), (x2, y2) = (axes_px(app.ax_side, app.cv_side, *pa), axes_px(app.ax_side, app.cv_side, *pb))
    gapbox = (min(x1, x2) - 22, min(y1, y2) - 22, max(x1, x2) + 22, max(y1, y2) + 22)
    X, Z = m.section_loop(1, st.sections[1])
    P = np.array([axes_px(app.ax_side, app.cv_side, x, z) for x, z in zip(X, Z)])
    flap = (P[:, 0].min() - 4, P[:, 1].min() - 4, P[:, 0].max() + 4, P[:, 1].max() + 4)
    gl = text_box(app.ax_side, app.cv_side, "gap", near=(0.5 * (x1 + x2), 0.5 * (y1 + y2)))
    items = [(1, box(find(app.fr_snapbar, "Snap to fit")), "t"),
             (2, union(box(find(app.fr_snapbar, "Gap between elements")), box(app.e_tb_gap)), "t"),
             (3, union(box(find(app.fr_snapbar, "Overlap")), box(app.e_tb_ovl)), "t"),
             (4, box(app.b_tb_set), "t"),
             (5, flap, "r"),
             (6, (gl[0] - 3, gl[1] - 3, gl[2] + 3, gl[3] + 3), "r")]
    rc = right_crop()
    crop = (rc[0], rc[1], rc[2], min(rc[3], int(max(flap[3], gapbox[3], gl[3]) + 90)))
    save("snap_bar.png", items, crop=crop)


def gap_diagram():
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    m = w.WingModel()
    m.load_preset(w.PRESETS[1])
    st = m.mid()
    m.set_all_slots(gap=12.0, overlap=15.0, stations=[st])
    A = np.column_stack(m.section_loop(0, st.sections[0]))
    B = np.column_stack(m.section_loop(1, st.sections[1]))
    d, pa, pb = w.min_dist(A, B)
    tx, tz = m.chord_point(st.sections[0], 1.0)
    le = st.sections[1]
    fig = Figure(figsize=(9.2, 5.0), dpi=100)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    fig.subplots_adjust(left=0.02, right=0.98, top=0.9, bottom=0.04)
    ax.fill(A[:, 0], A[:, 1], color="#cfe0f3", zorder=1)
    ax.plot(A[:, 0], A[:, 1], color="#1f77b4", lw=2, zorder=2)
    ax.fill(B[:, 0], B[:, 1], color="#f6d3d3", zorder=1)
    ax.plot(B[:, 0], B[:, 1], color="#d62728", lw=2, zorder=2)
    ax.annotate("", xy=pb, xytext=pa, arrowprops=dict(arrowstyle="<->", color="#e8590c", lw=2.5), zorder=5)
    mid = 0.5 * (np.array(pa) + np.array(pb))
    ax.text(mid[0] + 6, mid[1] - 2, "GAP\n= the closest distance\n   between the two elements", color="#e8590c",
            fontsize=13, fontweight="bold", va="top", zorder=6)
    ytop = max(tz, le.z_le) + 22
    ax.plot([le.x_le, le.x_le], [le.z_le, ytop], ":", color="0.3")
    ax.plot([tx, tx], [tz, ytop], ":", color="0.3")
    ax.annotate("", xy=(tx, ytop), xytext=(le.x_le, ytop),
                arrowprops=dict(arrowstyle="<->", color="#2b8a3e", lw=2.5))
    ax.text(0.5 * (tx + le.x_le), ytop + 2, "OVERLAP", color="#2b8a3e", fontsize=13, fontweight="bold",
            ha="center", va="bottom")
    ax.text(tx - 75, tz - 24, "Main (the element in front)", color="#1f77b4", fontsize=12, fontweight="bold")
    ax.text(le.x_le + 45, le.z_le + 30, "Flap1", color="#d62728", fontsize=12, fontweight="bold")
    ax.plot([le.x_le], [le.z_le], "o", color="#d62728")
    ax.text(le.x_le - 3, le.z_le + 3, "flap's\nleading edge", fontsize=9, ha="right", color="0.25")
    ax.plot([tx], [tz], "o", color="#1f77b4")
    ax.text(tx + 3, tz - 10, "main's\ntrailing edge", fontsize=9, color="0.25", va="top")
    ax.set_xlim(tx - 150, tx + 95)
    ax.set_ylim(tz - 45, ytop + 20)
    ax.set_aspect("equal")
    ax.axis("off")
    ax.set_title("Gap and overlap of a flap (Side view, zoomed in on the slot)", fontsize=13)
    p = os.path.join(OUT, "gap_overlap.png")
    fig.savefig(p, dpi=100)
    Image.open(p).convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT,
                                          dither=Image.Dither.NONE).save(p, optimize=True)
    made.append("gap_overlap.png")


def endplate_tab():
    app.nb_left.select(3)
    pump(0.3)
    tab = app.nb_left.nametowidget(app.nb_left.tabs()[3])
    items = [(1, rows("Enabled", "Shape", root=tab)),
             (2, rows("Front X (bottom)", "Rear X (bottom)", "Bottom Z (= ride height)", "Top Z", root=tab)),
             (3, box(find(tab, "Apply endplate"))),
             (4, union(rows("Keep fitted while editing", root=tab), box(find(tab, "Auto-fit endplate now")))),
             (5, box(find(tab, "▸  Plan shape", start=True))),
             (6, box(find(tab, "▸  Freeform outline", start=True))),
             (7, box(find(tab, "▸  Footplate", start=True))),
             (8, box(find(tab, "▸  Ride height", start=True)))]
    save("endplate_tab.png", items, crop=left_crop())


def export_tab():
    app.nb_left.select(4)
    app.v_place.set(w.PLACE_MODES[1])
    app.update_placement()
    pump(0.4)
    tab = app.nb_left.nametowidget(app.nb_left.tabs()[4])
    items = [(1, rows("Export folder", root=tab)),
             (2, box(app.bt_export)),
             (3, rows("Placement", root=tab)),
             (4, box(app.fr_car)),
             (5, box(find(tab, "Exported wing in car coordinates", start=True))),
             (6, box(find(tab, "▸  Include", start=True)))]
    save("export_tab.png", items, crop=left_crop())
    app.v_place.set(w.PLACE_MODES[0])
    app.update_placement()


def view_3d():
    app.nb_left.select(0)
    app.nb_view.select(1)
    pump(1.5)
    fr = app.nametowidget(app.nb_view.tabs()[1])
    items = [(1, strip_top(box(app.nb_view), 26), "t"),
             (2, box(app.cv_3d.get_tk_widget(), -6), "l")]
    try:
        items.append((3, box(find(fr, "Show ▾", start=True)), "t"))
    except LookupError:
        pass
    save("view_3d.png", items, crop=right_crop())


def aero_views():
    app.nb_view.select(app.fr_aero)
    app.sel_elem = 0
    app.v_a2_what.set("sel")
    app.v_a2_ground.set(True)
    app.aero_request(0)
    pump(2.0)
    items = [(1, union(box(find(app.fr_aero, "Analyse")), box(find(app.fr_aero, "Whole plane"))), "t"),
             (2, union(box(find(app.fr_aero, "Speed")), box(find(app.fr_aero, "m/s"))), "t"),
             (3, box(find(app.fr_aero, "Ground effect")), "t"),
             (4, union(box(find(app.fr_aero, "Angle change")), box(find(app.fr_aero, "deg"))), "l"),
             (5, union(box(find(app.fr_aero, "Detail")), box(find(app.fr_aero, "Colour by")),
                       box(find(app.fr_aero, "Recalculate"))), "r"),
             (6, union(*[box(c) for c in walk(app.fr_aero)
                         if c.winfo_class() == "TFrame" and str(c.cget("style")) == "Card.TFrame"]), "l"),
             (7, strip_top(box(app.nb_a2), 26), "l"),
             (8, box(app.a2_figs["flow"][1].get_tk_widget(), -6), "l")]
    save("aero_cfd.png", items, crop=right_crop())
    app.v_a2_what.set("plane")
    app.aero_request(0)
    pump(2.0)
    save("aero_plane.png", [], crop=right_crop())
    app.nb_a2.select(1)
    pump(1.0)
    save("aero_cp.png", [], crop=right_crop())
    app.v_a2_what.set("sel")
    app.aero_request(0)
    pump(1.5)
    app.nb_a2.select(2)
    pump(3.0)
    save("aero_polars.png", [], crop=right_crop())
    app.nb_a2.select(0)
    app.nb_view.select(0)


def rear_wing():
    app.set_part("rear")
    app.nb_view.select(0)
    app.nb_left.select(4)
    pump(0.6)
    tab = app.nb_left.nametowidget(app.nb_left.tabs()[4])
    items = [(1, rows("Placement", root=tab)),
             (2, rows("Rear axle X", "Rear axle Y", "Rear axle Z", root=tab)),
             (3, rows("Axle height above ground", root=tab)),
             (4, rows("Wing rear behind rear axle", root=tab)),
             (5, box(find(tab, "Take centreline + ground from the car front point"))),
             (6, box(find(tab, "Exported wing in car coordinates", start=True)))]
    save("rear_export.png", items, crop=left_crop())
    app.nb_left.select(0)
    pump(0.4)
    tab = app.nb_left.nametowidget(app.nb_left.tabs()[0])
    try:
        find(tab, "▸  General", start=True).invoke()
    except LookupError:
        pass                                            # already open
    pump(0.4)
    items = [(1, rows("Max height above ground", "Max overall width", "Max overhang behind rear axle", root=tab)),
             (2, rows("Min ground clearance", root=tab))]
    save("rear_rules.png", items, crop=left_crop())


def nose():
    app.set_part("nose")
    app.nb_view.select(0)
    pump(1.0)
    tab = app.nb_nose.nametowidget(app.nb_nose.tabs()[0])
    nm = app.project.nose
    tipx, tipy = axes_px(app.ax_side, app.cv_side, nm.x_tip(), nm.nose.tip_z)
    chx, chy = axes_px(app.ax_side, app.cv_side, 0.0, nm.nose.bulk_bottom_z)
    items = [(1, box(find(tab, "Import DXF / SVG..."))),
             (2, box(find(tab, "Default"))),
             (3, rows("File units", "Half profile", root=tab)),
             (4, union(rows("Rotate drawing", root=tab), box(find(tab, "\u21c5 Upside down")))),
             (5, rows("Overall length", root=tab)),
             (6, rows("Parallel run at the chassis", root=tab)),
             (7, rows("Chassis profile bottom", "Tip height", root=tab)),
             (8, union(box(find(tab, "Apply")), box(find(tab, "Tip onto the car front point")))),
             (9, box(find(tab, "▾  Shape", start=True))),
             (10, (tipx - 16, tipy - 16, tipx + 16, tipy + 16), "r"),
             (11, (chx - 16, chy - 16, chx + 16, chy + 16), "r")]
    save("nose.png", items)


def cfd_panel():
    app.set_part("cfd")
    pump(1.0)
    p = app.cfd_panel
    items = [(1, union(box(find(p, "Front wing")), box(find(p, "Nose cone")))),
             (2, rows("Car body (optional)", root=p)),
             (3, rows("Speed", root=p)),
             (4, box(find(p, "▾  Mesh and solver", start=True))),
             (5, rows("Wheelbase", root=p)),
             (6, box(app.nb_cfd, -4), "r")]
    save("cfd.png", items)
    p.canvas.yview_moveto(1.0)
    pump(0.6)
    items = [(1, rows("Case name", "Cases folder", root=p)),
             (2, rows("WSL distro", root=p)),
             (3, union(box(find(p, "Check WSL / OpenFOAM")), box(find(p, "Install OpenFOAM in WSL...")))),
             (4, box(find(p, "▶  RUN CFD", start=True))),
             (5, box(find(p, "■  Stop", start=True)), "r"),
             (6, union(box(find(p, "Write case only")), box(find(p, "Open case folder")),
                       box(find(p, "Load results..."))), "r")]
    save("cfd_run.png", items, crop=left_crop())
    p.canvas.yview_moveto(0.0)


def measure():
    app.set_part("front")
    app.nb_view.select(0)
    app.v_preset.set(w.PRESETS[1])
    app.apply_preset()
    app.refresh_all(fit=True)
    pump(0.6)
    m, st = app.model, app.cur_station
    app.v_measure.set(True)
    app._measure_toggle()
    import types
    for x, z in (m.chord_point(st.sections[0], 1.0), (st.sections[1].x_le, st.sections[1].z_le)):
        X, Y = app.ax_side.transData.transform([[x, z]])[0]
        app._measure_click(types.SimpleNamespace(x=X, y=Y, xdata=x, ydata=z, button=1))
    pump(0.6)
    ox, oy = axes_px(app.ax_side, app.cv_side, 0.0, 0.0)
    ra, rb = axes_px(app.ax_side, app.cv_side, *m.chord_point(st.sections[0], 1.0)), \
        axes_px(app.ax_side, app.cv_side, st.sections[1].x_le, st.sections[1].z_le)
    cvb = box(app.cv_side.get_tk_widget(), 0)
    tb = text_box(app.ax_side, app.cv_side, "A:")
    items = [(1, box(find(app, "Measure")), "t"),
             (2, (ox - 18, oy - 18, ox + 18, oy + 18), "l"),
             (3, tb, "l"),
             (4, (min(ra[0], rb[0]) - 14, min(ra[1], rb[1]) - 14, max(ra[0], rb[0]) + 14, max(ra[1], rb[1]) + 14), "r")]
    save("measure.png", items, crop=right_crop())
    app.v_measure.set(False)
    app._measure_toggle()


def ai_designer():
    """AI edition only: the AI designer panel."""
    if not hasattr(app, "ai_panel"):
        return
    app.set_part("front")
    app.toggle_ai(True)
    pump(0.8)
    p = app.ai_panel
    items = [(1, box(find(app, "AI designer", cls="TCheckbutton")), "t"),
             (2, box(find(p, "Back to controls"))),
             (3, box(p.sec_con)),
             (4, box(find(p, "Examples", start=True))),
             (5, box(find(p, "Edit current design (off = new)")))]
    for txt in ("Generate", "Attach photos..."):
        try:
            items.append((len(items) + 1, box(find(p, txt, start=True))))
        except LookupError:
            pass
    save("ai_designer.png", items, crop=left_crop())
    app.toggle_ai(False)


def run():
    for fn in (main_window, wing_tab, planes_tab, section_tab, snap_bar, gap_diagram, endplate_tab, export_tab,
               view_3d, aero_views, measure, rear_wing, nose, cfd_panel, ai_designer):
        job(fn)
    app.after(100, app.destroy)


app.after(1200, run)
app.mainloop()
print("made:", ", ".join(made))
if failed:
    print("FAILED:", ", ".join(failed))
    sys.exit(1)
