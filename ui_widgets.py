"""
ui_widgets.py - small Tk helpers for a tidy UI: collapsible sections, tooltips, check-menus.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class Collapsible(ttk.Frame):
    """A section with a clickable header that folds its body away.
    Put widgets in .body (a grid with column 1 stretching)."""

    def __init__(self, parent, title, open=True, on_toggle=None, **kw):
        super().__init__(parent, **kw)
        self._open = tk.BooleanVar(value=open)
        self._title = title
        self._on_toggle = on_toggle
        self.columnconfigure(0, weight=1)
        self.head = ttk.Button(self, style="Section.TButton", command=self.toggle)
        self.head.grid(row=0, column=0, sticky="we")
        self.body = ttk.Frame(self, padding=(4, 2, 4, 4))
        self.body.columnconfigure(1, weight=1)
        self._sync()

    def _sync(self):
        self.head.configure(text=("▾  " if self._open.get() else "▸  ") + self._title)
        if self._open.get():
            self.body.grid(row=1, column=0, sticky="we")
        else:
            self.body.grid_remove()

    def toggle(self):
        self._open.set(not self._open.get())
        self._sync()
        if self._on_toggle:
            self._on_toggle(self)

    def open(self, state=True):
        if bool(self._open.get()) != bool(state):
            self.toggle()

    def is_open(self):
        return bool(self._open.get())


class ToolTip:
    """Hover help for a widget."""

    def __init__(self, widget, text, delay=600):
        self.w = widget
        self.text = text
        self.delay = delay
        self._after = None
        self._tip = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _=None):
        self._cancel()
        self._after = self.w.after(self.delay, self._show)

    def _cancel(self):
        if self._after:
            try:
                self.w.after_cancel(self._after)
            except Exception:  # noqa
                pass
            self._after = None

    def _show(self):
        if self._tip or not self.text:
            return
        x = self.w.winfo_rootx() + 12
        y = self.w.winfo_rooty() + self.w.winfo_height() + 4
        self._tip = tw = tk.Toplevel(self.w)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tk.Label(tw, text=self.text, justify="left", background="#ffffe8", relief="solid", borderwidth=1,
                 font=("Segoe UI", 8), wraplength=360, padx=6, pady=3).pack()

    def _hide(self, _=None):
        self._cancel()
        if self._tip:
            self._tip.destroy()
            self._tip = None


def tip(widget, text):
    ToolTip(widget, text)
    return widget


def check_menu(parent, text, items, command=None):
    """A 'Show v' drop-down with check items: items = [(label, BooleanVar), ...]."""
    mb = ttk.Menubutton(parent, text=text)
    menu = tk.Menu(mb, tearoff=0)
    for label, var in items:
        if label is None:
            menu.add_separator()
        else:
            menu.add_checkbutton(label=label, variable=var, command=command)
    mb["menu"] = menu
    return mb


def setup_styles(root):
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:  # noqa
        pass
    base = "#f3f4f6"
    style.configure("Head.TLabel", font=("Segoe UI", 10, "bold"))
    style.configure("Small.TLabel", font=("Segoe UI", 8))
    style.configure("Hint.TLabel", font=("Segoe UI", 8), foreground="#5a6270")
    style.configure("Accent.TButton", font=("Segoe UI", 9, "bold"))
    style.configure("Big.TButton", font=("Segoe UI", 10, "bold"), padding=(10, 6))
    style.configure("Section.TButton", anchor="w", font=("Segoe UI", 9, "bold"), padding=(6, 3),
                    background="#e4e8ee", relief="flat")
    style.map("Section.TButton", background=[("active", "#d5dbe4")])
    style.configure("Part.Toolbutton", font=("Segoe UI", 10, "bold"), padding=(14, 5))
    style.map("Part.Toolbutton", background=[("selected", "#2f6fdb"), ("active", "#dfe7f5")],
              foreground=[("selected", "white")])
    style.configure("Bar.TFrame", background=base)
    style.configure("Warn.TLabel", foreground="#b00020", font=("Segoe UI", 8, "bold"))
    snap_bg = "#fff4d6"                                   # the snap / gap bar stands out a little
    style.configure("Snap.TFrame", background=snap_bg)
    style.configure("Snap.TLabel", background=snap_bg, font=("Segoe UI", 9))
    style.configure("SnapHead.TLabel", background=snap_bg, font=("Segoe UI", 9, "bold"))
    style.configure("SnapHint.TLabel", background=snap_bg, foreground="#8a5a00", font=("Segoe UI", 8))
    style.configure("Snap.TCheckbutton", background=snap_bg, font=("Segoe UI", 9, "bold"))
    style.map("Snap.TCheckbutton", background=[("active", snap_bg)])
    style.configure("Snap.TRadiobutton", background=snap_bg, font=("Segoe UI", 9))
    style.map("Snap.TRadiobutton", background=[("active", snap_bg)])
    style.configure("Card.TFrame", background="#ffffff", relief="solid", borderwidth=1)
    style.configure("CardTitle.TLabel", background="#ffffff", foreground="#5a6270", font=("Segoe UI", 8))
    style.configure("CardValue.TLabel", background="#ffffff", foreground="#1b2430", font=("Segoe UI", 13, "bold"))
    style.configure("CardSub.TLabel", background="#ffffff", foreground="#5a6270", font=("Segoe UI", 8))
    style.configure("Good.TLabel", foreground="#11734b", font=("Segoe UI", 8, "bold"))
    return style
