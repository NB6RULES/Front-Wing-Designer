"""
ui_help.py - the built-in User guide window (Help > User guide, F1).

Shows docs/USER_GUIDE.md - the same file GitHub shows - with its pictures, a clickable table of contents
and a search box. Understands the Markdown the guide uses: headings, paragraphs, bullet and numbered
lists, **bold**, `code`, [links](url), pictures on their own line, > tip boxes, tables and --- lines.
"""
from __future__ import annotations

import os
import re
import sys
import webbrowser

import tkinter as tk
from tkinter import ttk

GUIDE_URL = "https://github.com/NB6RULES/Front-Wing-Designer/blob/main/docs/USER_GUIDE.md"


def resource_dir():
    """Folder holding docs/ - next to this file when run from source, inside the EXE when frozen."""
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def guide_path():
    return os.path.join(resource_dir(), "docs", "USER_GUIDE.md")


INLINE = re.compile(r"(\*\*(.+?)\*\*|`([^`]+)`|\[([^\]]+)\]\(([^)]+)\)|<kbd>(.+?)</kbd>|(★ ?NEW))")


class GuideWindow(tk.Toplevel):
    _instance = None

    @classmethod
    def show(cls, master, anchor=None):
        if cls._instance is not None and cls._instance.winfo_exists():
            w = cls._instance
            w.deiconify()
            w.lift()
            w.focus_force()
        else:
            w = cls(master)
            cls._instance = w
        if anchor:
            w.goto(anchor)
        return w

    def __init__(self, master):
        super().__init__(master)
        self.title("Front Wing Designer - User guide")
        self.geometry("1320x860")
        self.minsize(900, 500)
        self.images = []
        self.toc = {}                       # tree item -> text mark
        self.anchor_marks = {}              # slug -> mark
        self._link_n = 0

        top = ttk.Frame(self, padding=(6, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Find:").pack(side="left")
        self.v_find = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.v_find, width=30)
        e.pack(side="left", padx=4)
        e.bind("<Return>", lambda ev: self.find_next())
        ttk.Button(top, text="Find next", command=self.find_next).pack(side="left")
        self.v_found = tk.StringVar()
        ttk.Label(top, textvariable=self.v_found, style="Hint.TLabel").pack(side="left", padx=8)
        ttk.Button(top, text="Open the online version", command=lambda: webbrowser.open(GUIDE_URL)).pack(
            side="right")
        ttk.Button(top, text="Back to the top", command=lambda: self.text.see("1.0")).pack(side="right", padx=6)

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)
        lf = ttk.Frame(pw)
        pw.add(lf, weight=0)
        ttk.Label(lf, text="Contents", style="Head.TLabel").pack(anchor="w", padx=6, pady=(4, 2))
        self.tree = ttk.Treeview(lf, show="tree", selectmode="browse")
        self.tree.column("#0", width=290)
        self.tree.pack(fill="both", expand=True, padx=(4, 0), pady=(0, 4))
        self.tree.bind("<<TreeviewSelect>>", self._on_toc)
        rf = ttk.Frame(pw)
        pw.add(rf, weight=1)
        self.text = tk.Text(rf, wrap="word", font=("Segoe UI", 10), padx=18, pady=10, relief="flat",
                            cursor="arrow", spacing1=1, spacing3=3)
        sb = ttk.Scrollbar(rf, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(fill="both", expand=True)
        self._tags()
        self.bind("<Escape>", lambda ev: self.destroy())
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.tree.bind(seq, lambda ev: None)
        self.load()
        self.after(150, lambda: pw.sashpos(0, 300))

    # ------------------------------------------------------------------ styles
    def _tags(self):
        t = self.text
        t.tag_configure("h1", font=("Segoe UI", 20, "bold"), foreground="#163b6d", spacing1=10, spacing3=8)
        t.tag_configure("h2", font=("Segoe UI", 15, "bold"), foreground="#163b6d", spacing1=18, spacing3=6)
        t.tag_configure("h3", font=("Segoe UI", 12, "bold"), foreground="#1b2430", spacing1=12, spacing3=4)
        t.tag_configure("bold", font=("Segoe UI", 10, "bold"))
        t.tag_configure("code", font=("Consolas", 10), background="#eef1f5", foreground="#8a1f11")
        t.tag_configure("kbd", font=("Consolas", 9, "bold"), background="#e8ebf0", relief="raised", borderwidth=1)
        t.tag_configure("new", font=("Segoe UI", 9, "bold"), foreground="#ffffff", background="#e8590c")
        t.tag_configure("link", foreground="#1f5fbf", underline=True)
        t.tag_configure("caption", font=("Segoe UI", 9, "italic"), foreground="#5a6270", justify="center",
                        spacing3=12)
        t.tag_configure("img", justify="center", spacing1=6)
        t.tag_configure("tip", background="#fff4d6", lmargin1=18, lmargin2=18, rmargin=30, spacing1=4, spacing3=4)
        t.tag_configure("rule", foreground="#c3c9d2", justify="center")
        t.tag_configure("table", font=("Consolas", 9), lmargin1=12, lmargin2=12)
        t.tag_configure("thead", font=("Consolas", 9, "bold"), background="#eef1f5", lmargin1=12, lmargin2=12)
        t.tag_configure("found", background="#ffe066")
        for lev in range(4):
            ind = 18 + 22 * lev
            t.tag_configure(f"li{lev}", lmargin1=ind, lmargin2=ind + 16)

    # ------------------------------------------------------------------ rendering
    def load(self):
        t = self.text
        t.configure(state="normal")
        t.delete("1.0", "end")
        self.tree.delete(*self.tree.get_children())
        path = guide_path()
        if not os.path.isfile(path):
            t.insert("end", "The user guide file was not found next to the program.\n\n", "h3")
            t.insert("end", "Open the online version instead: ")
            self._link("end", GUIDE_URL, GUIDE_URL)
            t.configure(state="disabled")
            return
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        base = os.path.dirname(path)
        para = []
        table = []
        parents = {1: "", 2: "", 3: ""}

        def flush_para():
            if para:
                self._inline(" ".join(s.strip() for s in para), ())
                t.insert("end", "\n\n")
                para.clear()

        def flush_table():
            if not table:
                return
            rows = [[c.strip() for c in r.strip().strip("|").split("|")] for r in table
                    if not re.match(r"^\s*\|?\s*:?-{2,}", r)]
            table.clear()
            if not rows:
                return
            n = max(len(r) for r in rows)
            rows = [r + [""] * (n - len(r)) for r in rows]
            clean = [[re.sub(r"\*\*|`|<kbd>|</kbd>", "", c) for c in r] for r in rows]
            widths = [min(46, max(len(r[i]) for r in clean)) for i in range(n)]
            for k, r in enumerate(clean):
                cells = []
                for i, c in enumerate(r):
                    cells.append(c.ljust(widths[i]) if len(c) <= widths[i] else c)
                t.insert("end", "  " + "   ".join(cells).rstrip() + "\n", "thead" if k == 0 else "table")
            t.insert("end", "\n")

        in_comment = False
        for raw in lines:
            line = raw.rstrip()
            if line.strip().startswith("<!--"):
                in_comment = "-->" not in line
                continue
            if in_comment:
                in_comment = "-->" not in line
                continue
            if line.lstrip().startswith("|"):
                flush_para()
                table.append(line)
                continue
            flush_table()
            if not line.strip():
                flush_para()
                continue
            m = re.match(r"^(#{1,3})\s+(.*)$", line)
            if m:
                flush_para()
                lev = len(m.group(1))
                title = m.group(2).strip()
                mark = f"h_{len(self.toc)}"
                t.mark_set(mark, "end-1c")
                t.mark_gravity(mark, "left")
                self._inline(title, (f"h{lev}",))
                t.insert("end", "\n")
                if lev == 1 and not self.toc:
                    plain = re.sub(r"★ ?NEW", "", title).strip()
                    item = self.tree.insert("", "end", text=plain, open=True)
                else:
                    plain = re.sub(r"★ ?NEW", "  ★ NEW", title).strip()
                    parent = parents.get(lev - 1, "") if lev > 1 else ""
                    item = self.tree.insert(parent if lev == 3 else "", "end", text=plain, open=False)
                parents[lev] = item
                self.toc[item] = mark
                self.anchor_marks[self._slug(title)] = mark
                continue
            m = re.match(r"^\s*!\[([^\]]*)\]\(([^)]+)\)\s*$", line)
            if m:
                flush_para()
                self._image(os.path.join(base, m.group(2)), m.group(1))
                continue
            if line.strip() == "---":
                flush_para()
                t.insert("end", "─" * 60 + "\n\n", "rule")
                continue
            m = re.match(r"^>\s?(.*)$", line)
            if m:
                flush_para()
                self._inline(m.group(1) or " ", ("tip",))
                t.insert("end", "\n", "tip")
                continue
            m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", line)
            if m:
                flush_para()
                lev = min(3, len(m.group(1)) // 2)
                mark = "•" if m.group(2) in "-*" else m.group(2)
                t.insert("end", f"{mark}  ", (f"li{lev}",) + (("bold",) if mark != "•" else ()))
                self._inline(m.group(3), (f"li{lev}",))
                t.insert("end", "\n", (f"li{lev}",))
                continue
            if para and re.match(r"^\s{2,}\S", raw) and t.get("end-2c") != "\n":
                para.append(line)
                continue
            para.append(line)
        flush_para()
        flush_table()
        t.configure(state="disabled")

    @staticmethod
    def _slug(title):
        s = re.sub(r"★ ?NEW", "", title).strip().lower()
        s = re.sub(r"[^\w\- ]", "", s)
        return s.replace(" ", "-")

    def _inline(self, text, tags):
        t = self.text
        pos = 0
        for m in INLINE.finditer(text):
            if m.start() > pos:
                t.insert("end", text[pos:m.start()], tags)
            if m.group(2) is not None:
                t.insert("end", m.group(2), tags + ("bold",))
            elif m.group(3) is not None:
                t.insert("end", m.group(3), tags + ("code",))
            elif m.group(4) is not None:
                self._link("end", m.group(4), m.group(5), tags)
            elif m.group(6) is not None:
                t.insert("end", f" {m.group(6)} ", tags + ("kbd",))
            elif m.group(7) is not None:
                t.insert("end", " ★ NEW ", tags + ("new",))
            pos = m.end()
        if pos < len(text):
            t.insert("end", text[pos:], tags)

    def _link(self, index, label, url, tags=()):
        self._link_n += 1
        tag = f"link{self._link_n}"
        self.text.insert(index, label, tuple(tags) + ("link", tag))
        if url.startswith("#"):
            self.text.tag_bind(tag, "<Button-1>", lambda ev, a=url[1:]: self.goto(a))
        else:
            self.text.tag_bind(tag, "<Button-1>", lambda ev, u=url: webbrowser.open(u))
        self.text.tag_bind(tag, "<Enter>", lambda ev: self.text.configure(cursor="hand2"))
        self.text.tag_bind(tag, "<Leave>", lambda ev: self.text.configure(cursor="arrow"))

    def _image(self, path, caption):
        t = self.text
        try:
            img = tk.PhotoImage(file=path)
        except Exception:  # noqa
            t.insert("end", f"[picture missing: {os.path.basename(path)}]\n", "caption")
            return
        self.images.append(img)
        t.insert("end", "\n", "img")
        t.image_create("end", image=img, padx=4, pady=4)
        t.tag_add("img", "end-2c", "end-1c")
        t.insert("end", "\n", "img")
        if caption:
            t.insert("end", caption + "\n", "caption")
        else:
            t.insert("end", "\n")

    # ------------------------------------------------------------------ navigation
    def _on_toc(self, _ev=None):
        sel = self.tree.selection()
        if sel and sel[0] in self.toc:
            self.text.yview(self.toc[sel[0]])

    def goto(self, anchor):
        mark = self.anchor_marks.get(anchor)
        if mark is None:
            for k, v in self.anchor_marks.items():
                if k.startswith(anchor) or anchor in k:
                    mark = v
                    break
        if mark:
            self.text.yview(mark)

    def find_next(self):
        pat = self.v_find.get().strip()
        t = self.text
        t.tag_remove("found", "1.0", "end")
        if not pat:
            self.v_found.set("")
            return
        start = t.index("insert")
        idx = t.search(pat, f"{start}+1c", nocase=True, stopindex="end") or t.search(pat, "1.0", nocase=True,
                                                                                    stopindex="end")
        if not idx:
            self.v_found.set("not found")
            return
        end = f"{idx}+{len(pat)}c"
        t.tag_add("found", idx, end)
        t.mark_set("insert", idx)
        t.see(idx)
        self.v_found.set("")
