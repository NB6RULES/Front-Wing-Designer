"""
ai_panel.py - the AI designer: describe the part you are on (front wing, rear wing or nose cone) in
words (and photos) and get it built. Shown in place of the part's controls (AI designer button).
All network work runs in a worker thread; the Tk side only polls.
"""

from __future__ import annotations

import copy
import os
import subprocess
import sys
import time
import tkinter as tk
import webbrowser
from tkinter import ttk, filedialog, messagebox

import ai_assistant as ai
from ui_widgets import Collapsible

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")

EXAMPLES = {
    "front": [
        "3-element F4 front wing for hill climb: half span 640 mm, main plane chord 280 mm, neutral centre "
        "section near the nose, raked endplate with a 30 mm rear kick for outwash and a footplate, ride height 60 mm.",
        "Make Flap1 and Flap2 curl up 60 deg into the endplate starting at y = 520 mm.",
        "Open the slot gaps to 12 mm everywhere and take 5 deg off Flap2 at the endplate.",
        "Copy the wing in the attached photo: count the elements, match their relative chords, angles, curl and "
        "endplate shape. Main plane chord 280 mm.",
        "Add a neutral centre section: flaps 40 mm chord at the centreline, full size from y = 230 mm outwards.",
        "Turn this into a 2-element wing with a 300 mm main plane and a 140 mm flap, endplate 10 mm thick.",
    ],
    "rear": [
        "High-downforce 3-element rear wing for hill climb, 950 mm wide, main plane 270 mm chord, "
        "rectangular endplates, highest point under 900 mm.",
        "Low-drag 2-element rear wing: 300 mm main at 4 deg, 130 mm flap at 22 deg, 12 mm slot gap.",
        "Add 5 deg to the flap and open its slot gap to 14 mm.",
        "Copy the rear wing in the attached photo: number of elements, relative chords, angles and endplate "
        "shape. Main plane chord 300 mm.",
        "Make the endplates 40 mm taller and 12 mm thick.",
    ],
    "nose": [
        "Long slender F4 nose, 820 mm, tip 200 mm above the ground, elliptical plan view.",
        "Short, full nose: 600 mm long, bulbous top line, tip 220 mm high so more air reaches the front wing.",
        "Raise the tip by 30 mm and make the tip section squarer.",
        "Copy the nose in the attached photo: length to height ratio, how pointed the tip is, top / bottom "
        "line shape and plan shape.",
        "Make the nose a Von Karman (Haack) shape in the side view, keep the plan view.",
    ],
}
PART_TITLES = {"front": "Front wing", "rear": "Rear wing", "nose": "Nose cone"}


class AIPanel(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.cfg = ai.load_settings()
        self.session = ai.Session()
        self.images = []                  # [(path, mime, b64)]
        self._job = 0                     # generation counter (cancel = ignore older jobs)
        self._busy = False
        self._progress = ""
        self._t0 = 0.0
        self._build()
        self._on_provider(init=True)
        self._log("Describe the part you want - the front wing, rear wing or nose cone you are on - or a change "
                  "to it, and press Generate.\n"
                  "Your prompt, any photos and the current design are sent to the AI provider you choose, "
                  "using your own API key.", "dim")

    # ------------------------------------------------------------------ layout
    def _build(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        hd = ttk.Frame(self)
        hd.grid(row=0, column=0, sticky="we", padx=6, pady=(6, 0))
        hd.columnconfigure(0, weight=1)
        self.v_target = tk.StringVar(value="")
        ttk.Label(hd, textvariable=self.v_target, style="Head.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(hd, text="Back to controls", command=lambda: self.app.toggle_ai(False)).grid(row=0, column=1,
                                                                                              sticky="e")
        self.sec_con = Collapsible(self, "AI connection (provider, model, API key)", open=True)
        self.sec_con.grid(row=1, column=0, sticky="we", padx=6, pady=(4, 3))
        con = self.sec_con.body
        con.columnconfigure(1, weight=1)
        self.v_prov = tk.StringVar(value=self.cfg["provider"])
        ttk.Label(con, text="Provider").grid(row=0, column=0, sticky="w", padx=(6, 4), pady=2)
        cb = ttk.Combobox(con, textvariable=self.v_prov, values=ai.PROVIDER_NAMES, state="readonly", width=26)
        cb.grid(row=0, column=1, columnspan=2, sticky="we", padx=(0, 6), pady=2)
        cb.bind("<<ComboboxSelected>>", lambda e: self._on_provider())

        self.v_model = tk.StringVar()
        ttk.Label(con, text="Model").grid(row=1, column=0, sticky="w", padx=(6, 4), pady=2)
        self.cb_model = ttk.Combobox(con, textvariable=self.v_model, width=22)
        self.cb_model.grid(row=1, column=1, sticky="we", pady=2)
        self.b_list = ttk.Button(con, text="List models", command=self.list_models)
        self.b_list.grid(row=1, column=2, sticky="we", padx=(4, 6), pady=2)

        self.v_key = tk.StringVar()
        ttk.Label(con, text="API key").grid(row=2, column=0, sticky="w", padx=(6, 4), pady=2)
        self.e_key = ttk.Entry(con, textvariable=self.v_key, show="•", width=22)
        self.e_key.grid(row=2, column=1, sticky="we", pady=2)
        self.b_show = ttk.Button(con, text="Show", width=6, command=self._toggle_show)
        self.b_show.grid(row=2, column=2, sticky="w", padx=(4, 6), pady=2)

        self.v_remember = tk.BooleanVar(value=bool(self.cfg.get("remember", True)))
        ttk.Checkbutton(con, text="Remember key on this PC (encrypted)",
                        variable=self.v_remember).grid(row=3, column=0, columnspan=3, sticky="w", padx=6)
        self.lbl_getkey = ttk.Label(con, text="Get an API key", foreground="#0a58ca", cursor="hand2")
        self.lbl_getkey.grid(row=4, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 3))
        self.lbl_getkey.bind("<Button-1>", lambda e: webbrowser.open(ai.PROVIDERS[self.v_prov.get()]["keys_page"]))

        self.f_base = ttk.Frame(con)
        self.f_base.columnconfigure(1, weight=1)
        self.v_base = tk.StringVar(value=self.cfg.get("base_url") or "")
        ttk.Label(self.f_base, text="Base URL").grid(row=0, column=0, sticky="w", padx=(6, 4))
        ttk.Entry(self.f_base, textvariable=self.v_base).grid(row=0, column=1, sticky="we", padx=(0, 6))
        ttk.Label(self.f_base, text="e.g. OpenRouter, LM Studio http://localhost:1234/v1, Ollama http://localhost:11434/v1",
                  style="Small.TLabel", foreground="#666", wraplength=380).grid(row=1, column=0, columnspan=2, sticky="w", padx=6)

        # conversation
        lf = ttk.LabelFrame(self, text="Conversation")
        lf.grid(row=2, column=0, sticky="nsew", padx=6, pady=3)
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(0, weight=1)
        self.log = tk.Text(lf, wrap="word", height=12, width=40, font=("Segoe UI", 9), relief="flat",
                           background="#fbfbfb", padx=6, pady=4, cursor="arrow")
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set, state="disabled")
        self.log.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        for tag, kw in {"you": dict(foreground="#0b3d91", font=("Segoe UI", 9, "bold")),
                        "ai": dict(foreground="#111"), "ok": dict(foreground="#1a7f37"),
                        "warn": dict(foreground="#b35900"), "err": dict(foreground="#c62828"),
                        "dim": dict(foreground="#777"), "head": dict(font=("Segoe UI", 9, "bold"))}.items():
            self.log.tag_configure(tag, **kw)

        # request
        rq = ttk.LabelFrame(self, text="Your request  (Ctrl+Enter to send)")
        rq.grid(row=3, column=0, sticky="we", padx=6, pady=3)
        rq.columnconfigure(0, weight=1)
        self.prompt = tk.Text(rq, height=5, width=40, wrap="word", font=("Segoe UI", 9), undo=True)
        self.prompt.grid(row=0, column=0, columnspan=3, sticky="we", padx=6, pady=(4, 2))
        self.prompt.bind("<Control-Return>", lambda e: (self.generate(), "break")[1])
        mb = ttk.Menubutton(rq, text="Examples")
        self.m_examples = tk.Menu(mb, tearoff=0)
        mb["menu"] = self.m_examples
        mb.grid(row=1, column=0, sticky="w", padx=6, pady=(0, 4))
        self.v_edit = tk.BooleanVar(value=bool(self.cfg.get("edit_current", True)))
        ttk.Checkbutton(rq, text="Edit current design (off = new)",
                        variable=self.v_edit).grid(row=1, column=1, columnspan=2, sticky="e", padx=6, pady=(0, 4))

        im = ttk.Frame(rq)
        im.grid(row=2, column=0, columnspan=3, sticky="we", padx=6, pady=(0, 4))
        im.columnconfigure(0, weight=1)
        self.v_imgs = tk.StringVar(value="No reference photos")
        ttk.Label(im, textvariable=self.v_imgs, style="Small.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(im, text="Attach photos...", command=self.pick_images).grid(row=0, column=1, padx=2)
        ttk.Button(im, text="Clear", width=6, command=self.clear_images).grid(row=0, column=2)

        bf = ttk.Frame(self)
        bf.grid(row=4, column=0, sticky="we", padx=6, pady=(3, 2))
        bf.columnconfigure(2, weight=1)
        self.b_gen = ttk.Button(bf, text="Generate", style="Accent.TButton", command=self.generate)
        self.b_gen.grid(row=0, column=0, sticky="w")
        self.b_cancel = ttk.Button(bf, text="Cancel", command=self.cancel, state="disabled")
        self.b_cancel.grid(row=0, column=1, sticky="w", padx=4)
        self.v_status = tk.StringVar(value="")
        ttk.Label(bf, textvariable=self.v_status, style="Small.TLabel", foreground="#555").grid(
            row=0, column=2, sticky="w", padx=6)

        af = ttk.Frame(self)
        af.grid(row=5, column=0, sticky="we", padx=6, pady=(0, 6))
        self.b_undo = ttk.Button(af, text="Undo AI change", command=self.undo, state="disabled")
        self.b_undo.pack(side="left")
        self.b_save = ttk.Button(af, text="Save JSON as...", command=self.save_json, state="disabled")
        self.b_save.pack(side="left", padx=4)
        ttk.Button(af, text="History folder", command=self.open_history).pack(side="left")
        ttk.Button(af, text="New chat", command=self.new_chat).pack(side="right")

    # ------------------------------------------------------------------ part
    def part(self):
        p = getattr(self.app, "part", "front")
        return p if p in PART_TITLES else "front"

    def on_part(self):
        """Called by the app whenever the panel is shown or the part changes."""
        p = self.part()
        self.v_target.set(f"AI designer - {PART_TITLES[p]}")
        self.m_examples.delete(0, "end")
        for ex in EXAMPLES[p]:
            self.m_examples.add_command(label=(ex[:70] + "...") if len(ex) > 70 else ex,
                                        command=lambda t=ex: self._set_prompt(t))
        if self.v_key.get().strip() and self.v_model.get().strip() and self.sec_con.is_open():
            self.sec_con.open(False)              # connection already set up: give the chat the room

    # ------------------------------------------------------------------ helpers
    def _log(self, text, tag="ai"):
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_prompt(self, t):
        self.prompt.delete("1.0", "end")
        self.prompt.insert("1.0", t)
        self.prompt.focus_set()

    def _toggle_show(self):
        hidden = self.e_key.cget("show") != ""
        self.e_key.configure(show="" if hidden else "•")
        self.b_show.configure(text="Hide" if hidden else "Show")

    def _provider(self):
        return self.v_prov.get()

    def _on_provider(self, init=False):
        prov = self._provider()
        p = ai.PROVIDERS[prov]
        models = list(dict.fromkeys(self.cfg.get("model_lists", {}).get(p["id"], []) or p["models"]))
        self.cb_model.configure(values=models)
        self.v_model.set(self.cfg.get("models", {}).get(p["id"]) or (models[0] if models else ""))
        self.v_key.set(ai.stored_key(self.cfg, prov))
        if p["id"] == "compat":
            self.f_base.grid(row=5, column=0, columnspan=3, sticky="we", pady=(0, 4))
            if not self.v_base.get():
                self.v_base.set(p["base"])
        else:
            self.f_base.grid_remove()
        if not init:
            self.cfg["provider"] = prov
            ai.save_settings(self.cfg)

    def _persist(self):
        prov = self._provider()
        pid = ai.PROVIDERS[prov]["id"]
        self.cfg["provider"] = prov
        self.cfg.setdefault("models", {})[pid] = self.v_model.get().strip()
        self.cfg["remember"] = bool(self.v_remember.get())
        self.cfg["edit_current"] = bool(self.v_edit.get())
        if pid == "compat":
            self.cfg["base_url"] = self.v_base.get().strip()
        try:
            ai.remember_key(self.cfg, prov, self.v_key.get().strip(), self.v_remember.get())
        except Exception as ex:  # noqa
            self._log(f"Could not store the key securely ({ex}) - it is used for this session only.", "warn")
        ai.save_settings(self.cfg)

    def _base(self):
        return self.v_base.get().strip() if ai.PROVIDERS[self._provider()]["id"] == "compat" else None

    # ------------------------------------------------------------------ images
    def pick_images(self):
        paths = filedialog.askopenfilenames(title="Reference photos", filetypes=[
            ("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"), ("All", "*.*")])
        if paths:
            self.attach(list(paths))

    def attach(self, paths):
        for p in paths:
            if len(self.images) >= 4:
                self._log("At most 4 photos per request.", "warn")
                break
            try:
                mime, b64 = ai.prepare_image(p)
                self.images.append((p, mime, b64))
            except Exception as ex:  # noqa
                self._log(f"Could not read {os.path.basename(p)}: {ex}", "err")
        self._update_images()

    def clear_images(self):
        self.images = []
        self._update_images()

    def _update_images(self):
        if not self.images:
            self.v_imgs.set("No reference photos")
        else:
            names = ", ".join(os.path.basename(p) for p, _, _ in self.images)
            self.v_imgs.set(f"{len(self.images)} photo(s): {names[:60]}{'...' if len(names) > 60 else ''}")

    # ------------------------------------------------------------------ actions
    def list_models(self):
        prov, key, base = self._provider(), self.v_key.get().strip(), self._base()
        if not key and ai.PROVIDERS[prov]["id"] != "compat":
            messagebox.showinfo("AI", "Enter your API key first.")
            return
        self.b_list.configure(state="disabled")
        self.v_status.set("Fetching the model list...")

        def done(models, err):
            self.b_list.configure(state="normal")
            if err is not None:
                self.v_status.set("")
                self._log(f"List models failed: {err}", "err")
                return
            self._persist()
            pid = ai.PROVIDERS[prov]["id"]
            self.cfg.setdefault("model_lists", {})[pid] = models
            ai.save_settings(self.cfg)
            if prov == self._provider():
                self.cb_model.configure(values=models)
                if models and self.v_model.get() not in models:
                    self.v_model.set(models[0])
            self.v_status.set(f"Connected - {len(models)} models")
            self._log(f"Connected - {len(models)} models available (pick one in the Model box).", "ok")
        self.app._run_bg(lambda: ai.list_models(prov, key, base), done)

    def generate(self):
        if self._busy:
            return
        prompt = self.prompt.get("1.0", "end").strip()
        if not prompt:
            messagebox.showinfo("AI", "Type what you want first (or pick one of the Examples).")
            return
        prov, model, key, base = self._provider(), self.v_model.get().strip(), self.v_key.get().strip(), self._base()
        if not model:
            messagebox.showinfo("AI", "Choose a model (List models shows what your key can use).")
            return
        if not key and ai.PROVIDERS[prov]["id"] != "compat":
            messagebox.showinfo("AI", "Paste your API key first.")
            return
        self._persist()
        edit = bool(self.v_edit.get())
        part = self.part()
        project = copy.deepcopy(self.app.project)
        current = project.part(part)
        images = [(m, b) for _, m, b in self.images]
        self._job += 1
        job = self._job
        self._busy = True
        self._progress = "Starting..."
        self._t0 = time.time()
        self.b_gen.configure(state="disabled")
        self.b_cancel.configure(state="normal")
        self._log("")
        self._log("You: " + prompt + (f"   [{len(images)} photo(s)]" if images else ""), "you")
        self._log(f"({PART_TITLES[part]}, {model}, {'changing the current design' if edit else 'new design'})",
                  "dim")
        self._tick(job)

        def progress(msg):
            self._progress = msg

        def work():
            return self.session.generate(prov, model, key, base, prompt, images, current, edit,
                                         progress=progress, cancelled=lambda: job != self._job,
                                         part=part, project=project)

        self.app._run_bg(work, lambda res, err: self._done(job, prompt, res, err), poll_ms=200)

    def _tick(self, job):
        if job != self._job or not self._busy:
            return
        self.v_status.set(f"{self._progress}  {time.time() - self._t0:.0f} s")
        self.after(500, lambda: self._tick(job))

    def cancel(self):
        if not self._busy:
            return
        self._job += 1
        self._busy = False
        self.b_gen.configure(state="normal")
        self.b_cancel.configure(state="disabled")
        self.v_status.set("Cancelled")
        self._log("Cancelled (the answer will be ignored).", "dim")

    def _done(self, job, prompt, res, err):
        if job != self._job:
            return
        self._busy = False
        self.b_gen.configure(state="normal")
        self.b_cancel.configure(state="disabled")
        dt = time.time() - self._t0
        if err is not None:
            self.v_status.set("Failed")
            self._log(f"Error: {err}", "err")
            return
        if res.get("notes"):
            self._log("AI: " + res["notes"], "ai")
        part = res.get("part", "front")
        if res["model"] is None:
            self.v_status.set("No usable design")
            self._log(f"The answer could not be turned into a {PART_TITLES[part].lower()}: "
                      + (res.get("problem") or "unknown problem"), "err")
            return
        app = self.app
        app.push_undo()
        if part == "nose":
            app.project.nose.from_dict(res["model"].to_dict())
            name = app.project.nose.settings.nose_name
        else:
            tgt = app.project.part(part)
            tgt.from_dict(res["model"].to_dict())
            tgt.settings.part = part
            name = tgt.settings.wing_name
        if app.part != part:
            app.set_part(part)                    # the user switched parts while the AI was working
        if part in ("front", "rear"):
            app.model = app.project.part(part)
            app.cur_station = app.model.mid()
            app.sel_elem = 0
        app._dirty3d = True
        app.refresh_all(fit=True)
        self.b_undo.configure(state="normal")
        self.b_save.configure(state="normal")
        for line in res["summary"]:
            self._log("  " + line, "ok")
        for wmsg in res["warnings"]:
            self._log("  ! " + wmsg, "warn")
        for e in res["errors"]:
            self._log("  x " + e + "  (still there after the repair rounds - fix it by hand or ask again)", "err")
        extra = f", {res['attempts'] - 1} repair round(s)" if res["attempts"] > 1 else ""
        tin, tout = res["tokens"]
        tok = f", {tin:,} in / {tout:,} out tokens" if (tin or tout) else ""
        self._log(f"Loaded in {dt:.0f} s{extra}{tok}. Saved: {res.get('saved', '')}", "dim")
        self.v_status.set("Design loaded - see the views")
        app.set_status(f"AI {PART_TITLES[part].lower()} loaded ({name}) - Ctrl+Z undoes it")
        self.prompt.delete("1.0", "end")

    def undo(self):
        self.app.undo()
        self._log("Undone - back to the design before the last AI change.", "dim")
        self.b_undo.configure(state="disabled")

    def save_json(self):
        last = self.session.last
        if not last or last.get("model") is None:
            return
        m = last["model"]
        part = last.get("part", "front")
        nm = m.settings.nose_name if part == "nose" else m.settings.wing_name
        path = filedialog.asksaveasfilename(
            title="Save AI design (whole project)", defaultextension=".fwd.json", initialfile=f"{nm}.fwd.json",
            filetypes=[("Front Wing Designer project", "*.fwd.json"), ("JSON", "*.json")])
        if path:
            ai.project_with(self.app.project, part, m).save(path)
            self._log(f"Saved {path} (the whole project, with this {PART_TITLES[part].lower()})", "ok")

    def open_history(self):
        d = ai.history_dir()
        try:
            if sys.platform.startswith("win"):
                os.startfile(d)  # noqa
            elif sys.platform == "darwin":
                subprocess.Popen(["open", d])
            else:
                subprocess.Popen(["xdg-open", d])
        except Exception:
            messagebox.showinfo("AI", d)

    def new_chat(self):
        self.cancel()
        self.session = ai.Session()
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self._log("New conversation - the AI no longer sees the earlier requests.", "dim")
