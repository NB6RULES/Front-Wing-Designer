"""
ai_assistant.py - "describe it, get a wing": AI design assistant for Front Wing Designer.

It designs the part you are on: the front wing, the rear wing (same project format, rear-wing
rules of thumb and rule checks) or the nose cone (its shape numbers; the imported chassis profile
and the car placement are always kept by the app).

The user brings their own API key (Anthropic, OpenAI, Google Gemini or any OpenAI-compatible
endpoint).  A request = system prompt (project format + design rules) + the current design JSON
(optional) + the user's words + optional reference photos.  The model answers with

    {"notes": "...", "project": {<.fwd.json project>}, "ops": [<build operations>]}

The app builds that into a WingModel (ops such as "place" compute slot gaps / overlaps exactly,
which language models are bad at), checks it (intersecting elements, ground clearance, ...) and,
if something is wrong, sends the problems back for an automatic repair round.

No third-party packages: plain urllib, so the PyInstaller EXE stays small.
"""

from __future__ import annotations

import base64
import copy
import dataclasses
import io
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, fields

import numpy as np

import wing_core as wc
from wing_core import (WingModel, ElementDef, Section, Endplate, Settings, AIRFOIL_KINDS, EP_SHAPES,
                       EP_SECTIONS, EP_PLAN_PRESETS, SIDES, PLACE_MODES, CAR_X_DIRS)
from nose_core import NoseModel, NoseCone, GUIDE_SHAPES

TOOL_NAME = "submit_wing_design"
NOSE_TOOL_NAME = "submit_nose_design"
PART_NAMES = {"front": "front wing", "rear": "rear wing", "nose": "nose cone"}
# car placement + rule limits belong to the user's car / rules: the AI never changes them
PROTECTED_SETTINGS = ("part", "place_mode", "car_front_x", "car_front_y", "car_front_z", "car_front_height",
                      "car_x_dir", "wing_gap_front", "rear_axle_x", "rear_axle_y", "rear_axle_z",
                      "rear_axle_height", "wing_gap_rear", "max_height", "max_width", "max_overhang",
                      "off_x", "off_y", "off_z", "export_dir")
ANTHROPIC_VERSION = "2026-10-21"
MAX_TOKENS = 32000
TIMEOUT = 600
MAX_REPAIRS = 2

PROVIDERS = {
    "Anthropic (Claude)": {
        "id": "anthropic", "base": "https://api.anthropic.com/v1",
        "models": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
        "env": ["ANTHROPIC_API_KEY"], "keys_page": "https://platform.claude.com/settings/keys"},
    "OpenAI (GPT)": {
        "id": "openai", "base": "https://api.openai.com/v1",
        "models": ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna"],
        "env": ["OPENAI_API_KEY"], "keys_page": "https://platform.openai.com/api-keys"},
    "Google (Gemini)": {
        "id": "gemini", "base": "https://generativelanguage.googleapis.com/v1beta",
        "models": ["gemini-4-argon", "gemini-3.8-flash"],
        "env": ["GEMINI_API_KEY", "GOOGLE_API_KEY"], "keys_page": "https://aistudio.google.com/apikey"},
    "OpenAI-compatible (custom URL)": {
        "id": "compat", "base": "https://openrouter.ai/api/v1",
        "models": [], "env": ["OPENROUTER_API_KEY"], "keys_page": "https://openrouter.ai/keys"},
}
PROVIDER_NAMES = list(PROVIDERS)


class AIError(Exception):
    pass


# =============================================================================  key storage
def _app_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "FrontWingDesigner")
    os.makedirs(d, exist_ok=True)
    return d


def settings_path():
    return os.path.join(_app_dir(), "ai_settings.json")


def history_dir():
    d = os.path.join(_app_dir(), "ai_history")
    os.makedirs(d, exist_ok=True)
    return d


def _dpapi(data: bytes, protect: bool) -> bytes:
    """Windows DPAPI: encrypt / decrypt for the current Windows user only."""
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    fn.argtypes = [ctypes.POINTER(BLOB), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(BLOB)]
    fn.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = BLOB()
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)):
        raise OSError("Windows could not " + ("encrypt" if protect else "decrypt") + " the API key")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def protect_key(key: str) -> dict:
    if os.name == "nt":
        return {"dpapi": base64.b64encode(_dpapi(key.encode("utf-8"), True)).decode("ascii")}
    return {"plain": base64.b64encode(key.encode("utf-8")).decode("ascii")}   # dev machines only


def unprotect_key(rec) -> str:
    try:
        if isinstance(rec, dict) and "dpapi" in rec and os.name == "nt":
            return _dpapi(base64.b64decode(rec["dpapi"]), False).decode("utf-8")
        if isinstance(rec, dict) and "plain" in rec:
            return base64.b64decode(rec["plain"]).decode("utf-8")
    except Exception:
        pass
    return ""


def load_settings() -> dict:
    cfg = {"provider": PROVIDER_NAMES[0], "models": {}, "base_url": PROVIDERS[PROVIDER_NAMES[3]]["base"],
           "remember": True, "keys": {}, "edit_current": True}
    try:
        with open(settings_path(), "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    if cfg.get("provider") not in PROVIDERS:
        cfg["provider"] = PROVIDER_NAMES[0]
    return cfg


def save_settings(cfg: dict):
    try:
        with open(settings_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def stored_key(cfg: dict, provider: str) -> str:
    pid = PROVIDERS[provider]["id"]
    k = unprotect_key(cfg.get("keys", {}).get(pid))
    if k:
        return k
    for env in PROVIDERS[provider]["env"]:
        if os.environ.get(env):
            return os.environ[env]
    return ""


def remember_key(cfg: dict, provider: str, key: str, remember: bool):
    pid = PROVIDERS[provider]["id"]
    cfg.setdefault("keys", {})
    if remember and key:
        cfg["keys"][pid] = protect_key(key)
    else:
        cfg["keys"].pop(pid, None)


# =============================================================================  images
def prepare_image(path: str, max_side=1568):
    """-> (mime, base64) of a reference photo, downsized to what vision models actually use."""
    try:
        from PIL import Image
        im = Image.open(path)
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        bio = io.BytesIO()
        im.save(bio, "JPEG", quality=88)
        return "image/jpeg", base64.b64encode(bio.getvalue()).decode("ascii")
    except ImportError:
        ext = os.path.splitext(path)[1].lower()
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".webp": "image/webp", ".gif": "image/gif"}.get(ext)
        if not mime:
            raise AIError(f"Unsupported image type: {ext}")
        with open(path, "rb") as f:
            return mime, base64.b64encode(f.read()).decode("ascii")


# =============================================================================  prompt
FIELD_DOCS = {
    "ElementDef": {
        "name": "element name, unique (Main, Flap1, Flap2 ...). Element 0 is the main plane; each later element sits behind and above the previous one",
        "kind": f"aerofoil family, one of {AIRFOIL_KINDS}",
        "code": "NACA code: 4 digits for 'NACA 4-digit' (e.g. 4412, 6409, 8412) or 5 digits for 'NACA 5-digit' (e.g. 23012)",
        "cm_thickness": "Joukowski / Karman-Trefftz only: max thickness, % chord",
        "cm_camber": "Joukowski / Karman-Trefftz only: max camber, % chord",
        "kt_te_angle": "Karman-Trefftz only: trailing-edge angle, deg",
        "dat_name": "Imported .dat only: file name (the app keeps the coordinates; leave dat_upper / dat_lower out)",
        "dat_upper": "Imported .dat only: do not write - the app restores it",
        "dat_lower": "Imported .dat only: do not write - the app restores it",
        "inverted": "true = downforce orientation (profile upside down). Front wings: true",
        "te_thickness": "blunt trailing edge thickness, mm (0.5-1.0 typical for CFD/manufacture)",
    },
    "Section": {
        "chord": "chord length, mm",
        "angle": "deg, positive raises the trailing edge (= more angle of attack / downforce for an inverted element). The element rotates about its leading edge",
        "x_le": "leading-edge X in the plane, mm (X positive rearward). Main plane LE usually 0",
        "z_le": "leading-edge height above the ground, mm (before ride-height ops). Flaps: leave out x_le/z_le and use a 'place' op",
        "camber_scale": "multiplies the aerofoil camber (1 = as designed)",
        "thickness_scale": "multiplies the aerofoil thickness (1 = as designed)",
        "curl": "deg, roll of the section about its leading-edge line (+ = span bends up). Leave 0 and use the 'tip_curl' op",
    },
    "Endplate": {
        "enabled": "true to model an endplate",
        "shape": f"side-view outline, one of {EP_SHAPES[:2]} (Raked uses front_rake / rear_rake)",
        "x_front": "front edge X at the bottom, mm (set by autofit_endplate)",
        "x_rear": "rear edge X at the bottom, mm (set by autofit_endplate)",
        "z_bottom": "bottom edge height above ground, mm (this is the ride-height reference)",
        "z_top": "top edge height, mm (set by autofit_endplate)",
        "front_rake": "deg, + = top of the front edge leans rearward",
        "rear_rake": "deg, + = top of the rear edge leans rearward",
        "corner_r": "corner radius of the side outline, mm",
        "thickness": "plate thickness, mm",
        "y_gap": "inner face offset outboard of the endplate plane, mm (normally 0)",
        "custom_pts": "leave []",
        "margin_front": "autofit: clearance ahead of the most forward profile point, mm",
        "margin_rear": "autofit: clearance behind the most rearward trailing edge, mm",
        "margin_top": "autofit: height above the highest profile point, mm",
        "footplate": "true = horizontal footplate along the bottom edge",
        "fp_inboard": "footplate width inboard of the plate, mm",
        "fp_outboard": "footplate width outboard of the plate, mm",
        "fp_inset_front": "footplate starts this far behind the endplate front, mm",
        "fp_inset_rear": "footplate ends this far ahead of the endplate rear, mm",
        "fp_thickness": "footplate thickness, mm",
        "toe_angle": "plan view, deg: rear swings outboard (outwash)",
        "toe_pivot_pct": "toe pivot, % of the endplate length from the front",
        "rear_curve_offset": "plan view: the rear part kicks outboard by this many mm at the trailing edge (outwash around the tyre)",
        "rear_curve_start": "% of the length where the rear kick starts",
        "front_curve_offset": "plan view: the front part is offset outboard by this many mm at the leading edge (negative = inboard)",
        "front_curve_end": "% of the length where the front offset has faded out",
        "cant_angle": "deg, + = top leans outboard",
        "section": f"plate section, one of {EP_SECTIONS}",
        "n_slices": "export only (leave as is)",
        "extend_tips": "export only (leave true)",
        "tip_margin": "export only (leave as is)",
        "auto_fit": "editor setting: keep the endplate fitted while editing (keep)",
    },
    "Settings": {
        "wing_name": "name used for exported files",
        "n_pts": "points per aerofoil surface (60-120)",
        "side": f"which side of the car the half wing is modelled on, one of {SIDES}",
        "path_ref": "export setting, keep",
        "path_custom_pct": "export setting, keep",
        "path_type": "export setting, keep",
        "path_densify": "export setting, keep",
        "export_guides": "export setting, keep",
        "min_clearance": "minimum ground clearance of any element, mm (checked by the app)",
        "units": "export setting, keep",
        "decimals": "export setting, keep",
        "delimiter": "export setting, keep",
        "close_blunt_te": "export setting, keep",
        "off_x": "car placement (kept by the app)",
        "off_y": "car placement (kept by the app)",
        "off_z": "car placement (kept by the app)",
        "place_mode": f"car placement mode, kept by the app ({PLACE_MODES})",
        "car_front_x": "car placement (kept by the app)",
        "car_front_y": "car placement (kept by the app)",
        "car_front_z": "car placement (kept by the app)",
        "car_front_height": "car placement (kept by the app)",
        "car_x_dir": f"car placement, kept by the app ({CAR_X_DIRS})",
        "wing_gap_front": "front wing: its front-most point this far behind the car front, mm (kept by the app)",
        "export_dir": "keep",
        "step_both_sides": "STEP export of the full (mirrored) wing",
        "part": "front or rear - set by the app",
        "rear_axle_x": "rear wing car placement (kept by the app)",
        "rear_axle_y": "rear wing car placement (kept by the app)",
        "rear_axle_z": "rear wing car placement (kept by the app)",
        "rear_axle_height": "rear wing car placement (kept by the app)",
        "wing_gap_rear": "rear wing: its rear-most point this far behind the rear axle, mm (kept by the app)",
        "max_height": "rule limit: highest point above the ground, mm (0 = not checked; set by the user)",
        "max_width": "rule limit: overall width of both sides, mm (0 = not checked; set by the user)",
        "max_overhang": "rule limit: rear-most point behind the rear axle, mm (0 = not checked; set by the user)",
        "snap": "editor setting (keep)",
    },
}

OPS_DOC = """\
"ops" are applied in order after the project is loaded:
  {"op": "place", "element": "Flap1", "gap": 10, "overlap": 15, "planes": "all"}
      Positions a flap behind the element in front of it on the given planes ("all", or a list of
      plane names or y values): x_le = previous element's trailing-edge X - overlap, then z_le is
      solved so the smallest distance between the two profiles (the slot gap) equals gap (mm).
      The flap's chord and angle on that plane are kept. Place Flap1 before Flap2. Use several
      place ops with different "planes" when the gap or overlap varies along the span.
  {"op": "tip_curl", "elements": ["Flap1", "Flap2"], "start_y": 520, "angle": 60, "planes": 4}
      Bends the elements along a circular arc from start_y to the endplate plane; + angle curls
      the tips UP into the endplate, - turns them down. Adds planes automatically. It REPLACES
      any curl those elements already have (the app removes the old curl first), so to change a
      curl just send a new tip_curl; "angle": 0 removes the curl. Do not edit curl / z_le of
      curled planes by hand.
  {"op": "add_plane", "y": 300, "name": "Plane_Y300"}
      Inserts an interpolated plane (only needed when you want to edit it afterwards).
  {"op": "planform", "elements": ["Main"], "sweep": 0, "dihedral": 0, "taper": 1.0, "twist": 0}
      Sets the endplate-plane section from the midplane one (sweep/dihedral deg, taper ratio,
      twist deg) and RE-INTERPOLATES every intermediate plane of those elements.
  {"op": "endplate_preset", "name": "Curved outwash (rear kick)"}
      Plan-view endplate shapes: """ + ", ".join(EP_PLAN_PRESETS) + """.
  {"op": "autofit_endplate"}
      Sizes the endplate around the profiles on the endplate plane using the margins
      (sets x_front, x_rear, z_top; keeps z_bottom). Do this after place / tip_curl.
  {"op": "ride_height", "value": 60}
      Moves the whole wing vertically so the endplate bottom (or, without an endplate, the
      lowest element point) is this many mm above the ground. Do this last.
Elements can be referenced by name or 0-based index. Recommended order:
place -> tip_curl -> autofit_endplate -> ride_height."""

GUIDE = """\
Design rules of thumb (the user's numbers always win):
- Racing-car front wing in ground effect, all elements inverted. Typical single-seater (F4 / hill
  climb) half span 550-750 mm from the centreline, main plane chord 220-320 mm, flaps 35-60 %
  of the main chord, each flap smaller than the one in front.
- Angles grow from front to back: main 0-6 deg, Flap1 12-35 deg, Flap2 25-55 deg. Above
  ~60 deg on a flap the flow will separate.
- Slot gap 7-14 mm, overlap 5-20 mm (larger near the endplate, smaller where flaps are short).
- Main plane LE z around 80-140 mm before ride height; ride height (endplate bottom) 40-80 mm.
- A neutral centre section is common: near the nose (y < 150-250 mm) the flaps are much shorter
  and flatter, growing towards the endplate. Add planes where the shape changes (between planes
  the app interpolates smoothly and monotonically), e.g. at the nose edge, after a ramp, mid span,
  near the endplate.
- Endplate: 8-12 mm thick, raked front (10-25 deg), a rear kick of 20-50 mm (rear_curve_offset)
  or a few deg of toe-out gives outwash around the front tyre; a footplate is common.
- Main plane aerofoils: NACA 4412 / 6412 / 23012 style; flaps: 6409 / 8412 / 9409 style.
  te_thickness 0.5-1.0 mm."""

GUIDE_REAR = """\
Design rules of thumb for a REAR wing (the user's numbers always win):
- Single-seater (F4 / hill climb) rear wing: 1-3 inverted elements, high above the ground and out of
  ground effect. Main plane LE z about 600-760 mm; the highest point (flap TE / endplate top) must stay
  under the max_height rule (often 900 mm above the ground).
- Width: overall width of both sides = 2 x (end-plane y + endplate thickness) must stay within
  max_width (often 950 mm): end plane y about 460-470 mm with a 10 mm endplate.
- Main chord 250-340 mm, flaps 40-60 % of the main chord. Angles: main 4-10 deg, Flap1 20-40 deg,
  Flap2 35-55 deg. Slot gap 8-15 mm, overlap 10-20 mm.
- Normally a straight, untwisted wing: the same sections on the mid and end planes (no tip curl,
  no planform op); add planes only for a real change along the span (e.g. a lower-angle centre).
- Endplate: big and rectangular ("Rectangle", corner_r 5-20), 8-12 mm thick, no footplate. It
  reaches 150-200 mm below the lowest element (z_bottom) and 30-50 mm above the highest point
  (margins + autofit_endplate). Do NOT use a ride_height op: the height comes from z_le.
- The app places the rear wing on the car from the rear axle (Export tab) and keeps that placement.
- Main plane aerofoils: NACA 6412 / 4412 / 23012 style; flaps 6409 / 8412 / 9409; te_thickness 0.5-1.0 mm."""

EXAMPLE_REAR = {
    "notes": "Two-element rear wing: 300 mm main at 6 deg, 160 mm flap at 30 deg, 12 mm slot gap, "
             "950 mm overall width, rectangular endplates.",
    "project": {
        "settings": {"wing_name": "RW_example"},
        "elements": [
            {"name": "Main", "kind": "NACA 4-digit", "code": "6412", "inverted": True, "te_thickness": 0.8},
            {"name": "Flap1", "kind": "NACA 4-digit", "code": "6409", "inverted": True, "te_thickness": 0.8}],
        "stations": [
            {"name": "Midplane", "y": 0, "role": "mid", "sections": [
                {"chord": 300, "angle": 6.0, "x_le": 0, "z_le": 700}, {"chord": 160, "angle": 30}]},
            {"name": "Endplate", "y": 465, "role": "end", "sections": [
                {"chord": 300, "angle": 6.0, "x_le": 0, "z_le": 700}, {"chord": 160, "angle": 30}]}],
        "endplate": {"enabled": True, "shape": "Rectangle", "corner_r": 10, "thickness": 10, "footplate": False,
                     "section": "Constant thickness", "z_bottom": 520, "margin_front": 40, "margin_rear": 40,
                     "margin_top": 40}},
    "ops": [{"op": "place", "element": "Flap1", "gap": 12, "overlap": 15, "planes": "all"},
            {"op": "autofit_endplate"}],
}

EXAMPLE = {
    "notes": "Two-element example: main 280 mm, flap 70 mm at the centre growing to 130 mm at the endplate, "
             "10 mm slot gap, raked endplate with a 30 mm rear kick, endplate bottom 60 mm above the ground.",
    "project": {
        "settings": {"wing_name": "FW_example"},
        "elements": [
            {"name": "Main", "kind": "NACA 4-digit", "code": "4412", "inverted": True, "te_thickness": 0.8},
            {"name": "Flap1", "kind": "NACA 4-digit", "code": "6409", "inverted": True, "te_thickness": 0.8}],
        "stations": [
            {"name": "Midplane", "y": 0, "role": "mid", "sections": [
                {"chord": 280, "angle": 1.0, "x_le": 0, "z_le": 95}, {"chord": 70, "angle": 8}]},
            {"name": "NoseSide", "y": 200, "role": "inter", "sections": [
                {"chord": 280, "angle": 1.5, "x_le": 0, "z_le": 95}, {"chord": 110, "angle": 16}]},
            {"name": "Endplate", "y": 650, "role": "end", "sections": [
                {"chord": 270, "angle": 3.0, "x_le": 0, "z_le": 93}, {"chord": 130, "angle": 24}]}],
        "endplate": {"enabled": True, "shape": "Raked", "front_rake": 20, "rear_rake": -5, "corner_r": 20,
                     "thickness": 10, "rear_curve_offset": 30, "rear_curve_start": 45, "footplate": True,
                     "section": "Constant thickness", "z_bottom": 60}},
    "ops": [{"op": "place", "element": "Flap1", "gap": 10, "overlap": 15, "planes": "all"},
            {"op": "autofit_endplate"}, {"op": "ride_height", "value": 60}],
}


def _field_reference():
    out = []
    for cls in (ElementDef, Section, Endplate, Settings):
        docs = FIELD_DOCS[cls.__name__]
        out.append(f"{cls.__name__} fields (name = default: meaning):")
        for f in fields(cls):
            d = f.default if f.default is not dataclasses.MISSING else []
            out.append(f"  {f.name} = {json.dumps(d)}: {docs.get(f.name, '')}")
    return "\n".join(out)


def system_prompt(part: str = "front") -> str:
    rear = part == "rear"
    what = "REAR wing" if rear else "FRONT wing"
    return f"""You are the design assistant built into Front Wing Designer, a tool that models
multi-element racing-car wings and nose cones and exports them to SolidWorks / STEP / Star-CCM+.
You are designing the {what}. Turn the user's request (and any reference photos) into a complete
{what.lower()} project.

ANSWER FORMAT
Reply with ONE JSON object (no prose around it, no comments inside):
  {{"notes": "...", "project": {{...}}, "ops": [...]}}
- notes: max ~8 short lines for the user: what you designed, the key numbers, your assumptions.
- project: the complete project in the app's JSON format (below). Fields you leave out take their
  default. Always give every element and every plane.
- ops: build operations applied by the app after loading (below). Use them for slot gaps,
  overlaps, tip curl, endplate sizing and ride height instead of computing positions yourself.

COORDINATES (all lengths mm, angles deg)
- X streamwise, positive REARWARD. Y spanwise from the car centreline (planes use y >= 0; the app
  mirrors to the chosen side). Z up, ground at Z = 0.
- The wing is defined on spanwise planes ("stations"). Each station holds one section per element
  (same order as "elements"): chord, angle, leading-edge position (x_le, z_le) in that plane.
  Exactly one station has role "mid" (the smallest y, normally 0 at the centreline) and one has
  role "end" (the largest y: the endplate's inner face sits there); the rest are "inter".
  Station names must be unique. Between stations everything is interpolated.
- Half-span = y of the "end" station (+ endplate thickness outboard of it).

PROJECT FORMAT
{{"settings": {{...}}, "elements": [ElementDef, ...],
 "stations": [{{"name": str, "y": number, "role": "mid"|"inter"|"end", "sections": [Section, ...]}}, ...],
 "endplate": {{...}}}}

{_field_reference()}

BUILD OPERATIONS
{OPS_DOC}

{GUIDE_REAR if rear else GUIDE}

EDITING
- When the message contains a CURRENT DESIGN, change only what the user asks for, keep everything
  else (copy unchanged values), and return the COMPLETE project, never a diff. The car placement
  and the rule limits in "settings" are kept by the app whatever you send. Its flaps already sit at their gaps: keep their
  x_le / z_le, or re-place them with "place" ops whenever you change a chord, angle or the
  element in front.
- If the app reports problems with your design, fix them and send the complete corrected answer.

EXAMPLE ANSWER
{json.dumps(EXAMPLE_REAR if rear else EXAMPLE, separators=(",", ":"))}
"""


def _round(o, nd=3):
    if isinstance(o, float):
        r = round(o, nd)
        return int(r) if r == int(r) and abs(r) < 1e12 else r
    if isinstance(o, dict):
        return {k: _round(v, nd) for k, v in o.items()}
    if isinstance(o, list):
        return [_round(v, nd) for v in o]
    return o


def design_context(m: WingModel) -> str:
    """Current design as compact JSON (+ the app's own measurements) for the prompt."""
    d = _round(m.to_dict())
    d.pop("app", None)
    d.pop("version", None)
    for e in d["elements"]:
        if e.get("dat_upper"):
            e["dat_upper"] = e["dat_lower"] = []
            e["dat_name"] = e.get("dat_name") or e["name"]
    lines = []
    for st in (m.mid(), m.end()):
        try:
            rep = m.report(st)
            lines.append(f"[{st.name}, y={st.y:.0f}] " + " | ".join(r for r in rep if r.startswith(("Gap", "Lowest element point on"))))
        except Exception:
            pass
    for txt, ok in m.rule_checks():
        lines.append(("[rule OK] " if ok else "[rule FAILS] ") + txt)
    meas = "\n".join(lines)
    return ("CURRENT DESIGN (edit this unless the user asks for a new design):\n"
            + json.dumps(d, separators=(",", ":"))
            + ("\nThe app measures on it:\n" + meas if meas else ""))


# =============================================================================  HTTP
def _http(method, url, headers, body=None, timeout=TIMEOUT):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = {"user-agent": f"FrontWingDesigner/{wc.VERSION}", **headers}
    if data is not None:
        h["content-type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        raise AIError(_friendly_http(e.code, raw, url)) from None
    except urllib.error.URLError as e:
        raise AIError(f"Could not reach {urllib.parse.urlparse(url).netloc}: {e.reason}") from None
    except TimeoutError:
        raise AIError(f"No answer from {urllib.parse.urlparse(url).netloc} within {timeout} s") from None


def _friendly_http(code, raw, url):
    msg = raw
    try:
        j = json.loads(raw)
        err = j.get("error", j) if isinstance(j, dict) else j
        if isinstance(err, list) and err:
            err = err[0].get("error", err[0])
        if isinstance(err, dict):
            msg = err.get("message") or json.dumps(err)
        elif isinstance(err, str):
            msg = err
    except Exception:
        pass
    msg = (msg or "").strip()[:600]
    hint = {400: "The request was rejected", 401: "The API key was not accepted",
            403: "The API key has no access to this model / API", 404: "Not found - check the model name (use List models)",
            408: "The request timed out", 413: "The request is too large (try fewer / smaller images)",
            429: "Rate limit or quota reached - wait a moment or check your billing",
            500: "The provider had an internal error - try again", 502: "Bad gateway - try again",
            503: "The service is unavailable - try again", 529: "The provider is overloaded - try again shortly"}.get(code, "Request failed")
    return f"{hint} (HTTP {code}): {msg}"


# =============================================================================  providers
def _anthropic_messages(conv, tool_name=TOOL_NAME):
    msgs = []
    for t in conv:
        if t["role"] == "user":
            content = []
            if t.get("tool_result_for"):
                content.append({"type": "tool_result", "tool_use_id": t["tool_result_for"],
                                 "content": t["text"], "is_error": True})
            else:
                for mime, b64 in t.get("images", []):
                    content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
                content.append({"type": "text", "text": t["text"]})
            msgs.append({"role": "user", "content": content})
        else:
            if t.get("tool_id"):
                msgs.append({"role": "assistant", "content": [
                    {"type": "tool_use", "id": t["tool_id"], "name": tool_name, "input": t["obj"]}]})
            else:
                msgs.append({"role": "assistant", "content": [{"type": "text", "text": t["raw"]}]})
    return msgs


TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "notes": {"type": "string", "description": "Short summary for the user: what was designed, key numbers, assumptions."},
        "project": {"type": "object", "description": "Complete Front Wing Designer project (settings, elements, stations, endplate)."},
        "ops": {"type": "array", "items": {"type": "object"}, "description": "Build operations applied in order."},
    },
    "required": ["notes", "project", "ops"],
}
NOSE_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "notes": {"type": "string", "description": "Short summary for the user: what was designed, key numbers, assumptions."},
        "nose": {"type": "object", "description": "Nose cone parameters (length, tip_z, shapes ...)."},
        "nose_name": {"type": "string", "description": "Optional new name for the exported files."},
    },
    "required": ["notes", "nose"],
}
TOOLS = {"wing": (TOOL_NAME, "Submit the complete wing design.", TOOL_SCHEMA),
         "nose": (NOSE_TOOL_NAME, "Submit the nose cone design.", NOSE_TOOL_SCHEMA)}


def call_anthropic(cfg, conv, system):
    tname, tdesc, tschema = TOOLS[cfg.get("tool", "wing")]
    body = {"model": cfg["model"], "max_tokens": MAX_TOKENS, "system": system,
            "messages": _anthropic_messages(conv, tname),
            "tools": [{"name": tname, "description": tdesc, "input_schema": tschema}],
            "tool_choice": {"type": "tool", "name": tname}}
    r = _http("POST", cfg["base"].rstrip("/") + "/messages",
              {"x-api-key": cfg["key"], "anthropic-version": ANTHROPIC_VERSION}, body)
    usage = r.get("usage", {})
    tok = (usage.get("input_tokens"), usage.get("output_tokens"))
    for b in r.get("content", []):
        if b.get("type") == "tool_use":
            return {"obj": b.get("input"), "raw": json.dumps(b.get("input")), "tool_id": b.get("id"), "tokens": tok,
                    "truncated": r.get("stop_reason") == "max_tokens"}
    text = "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")
    if r.get("stop_reason") == "max_tokens":
        raise AIError("The answer was cut off (max tokens) - ask for a simpler design or use another model")
    return {"obj": None, "raw": text, "tokens": tok}


def call_openai(cfg, conv, system):
    inp = []
    for t in conv:
        if t["role"] == "user":
            parts = [{"type": "input_text", "text": t["text"]}]
            for mime, b64 in t.get("images", []):
                parts.append({"type": "input_image", "image_url": f"data:{mime};base64,{b64}"})
            inp.append({"role": "user", "content": parts})
        else:
            inp.append({"role": "assistant", "content": t["raw"]})
    body = {"model": cfg["model"], "instructions": system, "input": inp,
            "text": {"format": {"type": "json_object"}}, "max_output_tokens": MAX_TOKENS}
    r = _http("POST", cfg["base"].rstrip("/") + "/responses", {"authorization": f"Bearer {cfg['key']}"}, body)
    if r.get("status") == "failed":
        raise AIError(f"OpenAI: {(r.get('error') or {}).get('message', 'request failed')}")
    text, refusal = [], ""
    for item in r.get("output", []):
        if item.get("type") == "message":
            for c in item.get("content", []):
                if c.get("type") == "output_text":
                    text.append(c.get("text", ""))
                elif c.get("type") == "refusal":
                    refusal = c.get("refusal", "")
    if r.get("status") == "incomplete" and not text:
        why = (r.get("incomplete_details") or {}).get("reason", "incomplete")
        raise AIError(f"The answer was cut off ({why}) - ask for a simpler design or use another model")
    if refusal and not text:
        raise AIError(f"The model declined: {refusal}")
    u = r.get("usage", {})
    return {"obj": None, "raw": "".join(text), "tokens": (u.get("input_tokens"), u.get("output_tokens"))}


def call_gemini(cfg, conv, system):
    contents = []
    for t in conv:
        if t["role"] == "user":
            parts = [{"inlineData": {"mimeType": mime, "data": b64}} for mime, b64 in t.get("images", [])]
            parts.append({"text": t["text"]})
            contents.append({"role": "user", "parts": parts})
        else:
            contents.append({"role": "model", "parts": [{"text": t["raw"]}]})
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
            "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": MAX_TOKENS}}
    model = cfg["model"].split("/")[-1]
    r = _http("POST", f"{cfg['base'].rstrip('/')}/models/{urllib.parse.quote(model)}:generateContent",
              {"x-goog-api-key": cfg["key"]}, body)
    if (r.get("promptFeedback") or {}).get("blockReason"):
        raise AIError(f"Gemini blocked the request: {r['promptFeedback']['blockReason']}")
    cands = r.get("candidates") or []
    if not cands:
        raise AIError("Gemini returned no answer")
    c = cands[0]
    text = "".join(p.get("text", "") for p in (c.get("content") or {}).get("parts", []) if not p.get("thought"))
    if c.get("finishReason") == "MAX_TOKENS" and not text.strip().endswith("}"):
        raise AIError("The answer was cut off (max tokens) - ask for a simpler design or use another model")
    u = r.get("usageMetadata", {})
    return {"obj": None, "raw": text, "tokens": (u.get("promptTokenCount"), u.get("candidatesTokenCount"))}


def call_compat(cfg, conv, system):
    msgs = [{"role": "system", "content": system}]
    for t in conv:
        if t["role"] == "user":
            if t.get("images"):
                parts = [{"type": "text", "text": t["text"]}]
                for mime, b64 in t["images"]:
                    parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                msgs.append({"role": "user", "content": parts})
            else:
                msgs.append({"role": "user", "content": t["text"]})
        else:
            msgs.append({"role": "assistant", "content": t["raw"]})
    body = {"model": cfg["model"], "messages": msgs, "response_format": {"type": "json_object"},
            "max_tokens": MAX_TOKENS}
    url = cfg["base"].rstrip("/") + "/chat/completions"
    hdr = {"authorization": f"Bearer {cfg['key']}"} if cfg.get("key") else {}
    try:
        r = _http("POST", url, hdr, body)
    except AIError as e:                       # some servers do not know response_format / max_tokens
        if "HTTP 400" not in str(e) and "HTTP 422" not in str(e):
            raise
        body.pop("response_format", None)
        body.pop("max_tokens", None)
        r = _http("POST", url, hdr, body)
    ch = (r.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    text = msg.get("content") or ""
    if isinstance(text, list):
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    if ch.get("finish_reason") == "length" and not text.strip().endswith("}"):
        raise AIError("The answer was cut off (max tokens) - ask for a simpler design or use another model")
    u = r.get("usage") or {}
    return {"obj": None, "raw": text, "tokens": (u.get("prompt_tokens"), u.get("completion_tokens"))}


CALLS = {"anthropic": call_anthropic, "openai": call_openai, "gemini": call_gemini, "compat": call_compat}


def list_models(provider: str, key: str, base: str | None = None):
    p = PROVIDERS[provider]
    base = (base or p["base"]).rstrip("/")
    pid = p["id"]
    if pid == "anthropic":
        r = _http("GET", base + "/models?limit=100", {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}, timeout=30)
        return [m["id"] for m in r.get("data", [])]
    if pid == "gemini":
        r = _http("GET", base + "/models?pageSize=200", {"x-goog-api-key": key}, timeout=30)
        return [m["name"].split("/")[-1] for m in r.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])]
    r = _http("GET", base + "/models", {"authorization": f"Bearer {key}"} if key else {}, timeout=30)
    ids = [m["id"] for m in r.get("data", [])]
    if pid == "openai":
        chat = [i for i in ids if re.match(r"(gpt|o\d|chat)", i) and not re.search(
            r"(audio|realtime|tts|transcribe|image|search|embedding|moderation|instruct)", i)]
        ids = sorted(chat, reverse=True) or ids
    return ids


def parse_json_text(raw: str):
    s = (raw or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", s, re.S)
    if m:
        s = m.group(1).strip()
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("no JSON object in the answer")
    return json.loads(s[i:j + 1])


# =============================================================================  build + check
def _elem_index(m: WingModel, ref):
    if isinstance(ref, (int, float)) and not isinstance(ref, bool):
        i = int(ref)
        if 0 <= i < m.n_elem():
            return i
        raise ValueError(f"element index {ref} out of range (0..{m.n_elem() - 1})")
    for i, e in enumerate(m.elements):
        if str(e.name).strip().lower() == str(ref).strip().lower():
            return i
    raise ValueError(f"unknown element '{ref}' (elements: {', '.join(e.name for e in m.elements)})")


def _elem_list(m, ref):
    if ref in (None, "all", "All"):
        return list(range(m.n_elem()))
    if not isinstance(ref, list):
        ref = [ref]
    return [_elem_index(m, r) for r in ref]


def _planes(m: WingModel, ref):
    if ref in (None, "all", "All", []):
        return m.stations_sorted()
    if not isinstance(ref, list):
        ref = [ref]
    out = []
    for r in ref:
        if isinstance(r, (int, float)) and not isinstance(r, bool):
            st = min(m.stations, key=lambda s: abs(s.y - float(r)))
            if abs(st.y - float(r)) > 0.6:
                raise ValueError(f"no plane at y = {r}")
        else:
            st = next((s for s in m.stations if s.name.lower() == str(r).strip().lower()), None)
            if st is None:
                raise ValueError(f"unknown plane '{r}'")
        out.append(st)
    return out


def _num(op, key, default=None):
    v = op.get(key, default)
    if v is None:
        raise ValueError(f"op '{op.get('op')}' needs '{key}'")
    return float(v)


def uncurl(m: WingModel, ei: int):
    """Undo a previous apply_tip_curl on element ei exactly (z_le back down, curl 0).
    The curl is a circular arc: y - y_start = R sin(theta), dz = R (1 - cos(theta))."""
    cs = sorted([(st.y, math.radians(st.sections[ei].curl), st) for st in m.stations
                 if abs(st.sections[ei].curl) > 1e-6], key=lambda t: t[0])
    if not cs:
        return False
    sgn = 1.0 if cs[-1][1] > 0 else -1.0
    if len(cs) >= 2:
        (y1, t1, _), (y2, t2, _) = cs[0], cs[-1]
        s1, s2 = math.sin(abs(t1)), math.sin(abs(t2))
        ys = (y1 * s2 - y2 * s1) / (s2 - s1) if abs(s2 - s1) > 1e-9 else y1
    else:
        flat = [st.y for st in m.stations if st.y < cs[0][0] and abs(st.sections[ei].curl) <= 1e-6]
        ys = max(flat) if flat else m.mid().y
    y_last, t_last, _ = cs[-1]
    R = (y_last - ys) / max(math.sin(abs(t_last)), 1e-9)
    for y, th, st in cs:
        sec = st.sections[ei]
        sec.z_le -= sgn * R * (1.0 - math.cos(abs(th)))
        sec.curl = 0.0
    return True


def apply_ops(m: WingModel, ops, log):
    for k, op in enumerate(ops or []):
        if not isinstance(op, dict):
            log.append(f"ignored op #{k + 1}: not an object")
            continue
        name = str(op.get("op", "")).strip().lower()
        try:
            if name == "place":
                ei = _elem_index(m, op.get("element"))
                for st in sorted(_planes(m, op.get("planes")), key=lambda s: s.y):
                    m.place_element(ei, st, _num(op, "gap", 10.0), _num(op, "overlap", 15.0))
            elif name == "tip_curl":
                eis = _elem_list(m, op.get("elements"))
                old = [m.elements[ei].name for ei in eis if uncurl(m, ei)]
                if old:
                    log.append("removed the previous curl of " + ", ".join(old))
                if abs(float(op.get("angle", 0) or 0)) >= 0.5:
                    m.apply_tip_curl(eis, _num(op, "start_y"), _num(op, "angle"), int(op.get("planes", 4)))
            elif name == "add_plane":
                y = _num(op, "y")
                if not any(abs(s.y - y) < 0.6 for s in m.stations):
                    m.add_station(y, op.get("name"))
            elif name == "planform":
                m.apply_planform(_elem_list(m, op.get("elements")), float(op.get("sweep", 0)),
                                 float(op.get("dihedral", 0)), float(op.get("taper", 1)), float(op.get("twist", 0)))
            elif name == "endplate_preset":
                vals = EP_PLAN_PRESETS[op.get("name")]
                for key, val in zip(("toe_angle", "toe_pivot_pct", "rear_curve_offset", "rear_curve_start",
                                     "front_curve_offset", "front_curve_end", "cant_angle"), vals):
                    setattr(m.endplate, key, float(val))
            elif name == "autofit_endplate":
                m.autofit_endplate()
            elif name == "ride_height":
                m.set_ride_height(_num(op, "value"))
            else:
                log.append(f"ignored unknown op '{op.get('op')}'")
                continue
            log.append(f"applied {json.dumps(op, separators=(',', ':'))}")
        except KeyError as ex:
            raise ValueError(f"op #{k + 1} ({op.get('op')}): unknown name {ex}") from None
        except Exception as ex:
            raise ValueError(f"op #{k + 1} ({op.get('op')}): {ex}") from None


def build_model(resp: dict, current: WingModel | None, edit_current: bool):
    """AI answer -> (WingModel, build log). Raises ValueError with a message the AI can act on."""
    if not isinstance(resp, dict):
        raise ValueError("the answer must be a JSON object with notes, project and ops")
    proj = resp.get("project")
    if not isinstance(proj, dict):
        raise ValueError("'project' is missing or not an object")
    proj = copy.deepcopy(proj)
    log = []
    # settings: the user's own placement / export settings are the base, the AI's on top - except the
    # car placement and the rule limits, which always stay the user's
    base_set = asdict(current.settings) if current is not None else {}
    ai_set = proj.get("settings") if isinstance(proj.get("settings"), dict) else {}
    merged = {**base_set, **ai_set}
    changed = [k for k in PROTECTED_SETTINGS if k in base_set and k in ai_set and ai_set[k] != base_set[k]]
    for k in PROTECTED_SETTINGS:
        if k in base_set:
            merged[k] = base_set[k]
    if changed:
        log.append("kept your car placement / rule limits (" + ", ".join(changed) + ")")
    proj["settings"] = merged
    if edit_current and current is not None and isinstance(proj.get("endplate"), dict):
        proj["endplate"] = {**asdict(current.endplate), **proj["endplate"]}
    # elements: restore imported .dat coordinates the prompt left out
    els = proj.get("elements")
    if not isinstance(els, list) or not els:
        raise ValueError("'project.elements' must be a non-empty list")
    for e in els:
        if not isinstance(e, dict):
            raise ValueError("every element must be an object")
        if e.get("kind") == "Imported .dat" and not e.get("dat_upper"):
            src = None
            if current is not None:
                src = next((x for x in current.elements if x.dat_upper and
                            (x.dat_name == e.get("dat_name") or x.name == e.get("name"))), None)
            if src is None:
                raise ValueError(f"element '{e.get('name')}' uses Imported .dat but no such file is loaded - "
                                 "use a NACA / Joukowski / Karman-Trefftz aerofoil instead")
            e["dat_upper"], e["dat_lower"], e["dat_name"] = src.dat_upper, src.dat_lower, src.dat_name
    # stations: infer roles, remember which flap sections came without a position
    sts = proj.get("stations")
    if not isinstance(sts, list) or len(sts) < 2:
        raise ValueError("'project.stations' needs at least two planes (mid and end)")
    for s in sts:
        if not isinstance(s, dict) or not isinstance(s.get("sections"), list):
            raise ValueError("every station needs a 'sections' list")
        s["y"] = float(s.get("y", 0.0))
    roles = [s.get("role") for s in sts]
    if roles.count("mid") != 1 or roles.count("end") != 1 or any(r not in ("mid", "end", "inter") for r in roles):
        order = sorted(range(len(sts)), key=lambda i: sts[i]["y"])
        for i in range(len(sts)):
            sts[i]["role"] = "inter"
        sts[order[0]]["role"], sts[order[-1]]["role"] = "mid", "end"
        log.append("plane roles set from y (smallest = mid, largest = end)")
    names = set()
    for s in sts:
        nm = str(s.get("name") or f"Plane_Y{int(round(s['y']))}")
        while nm in names:
            nm += "_b"
        s["name"] = nm
        names.add(nm)
    unplaced = [(s["name"], ei) for s in sts for ei, sec in enumerate(s["sections"])
                if ei > 0 and isinstance(sec, dict) and "x_le" not in sec and "z_le" not in sec]
    m = WingModel()
    m.from_dict(proj)
    for e in m.elements:
        if e.kind not in AIRFOIL_KINDS:
            raise ValueError(f"element '{e.name}': kind must be one of {AIRFOIL_KINDS}")
        try:
            m.validate_element(e)
        except Exception as ex:
            raise ValueError(f"element '{e.name}': {ex}") from None
    if m.endplate.shape not in EP_SHAPES:
        m.endplate.shape = "Raked"
    if m.endplate.section not in EP_SECTIONS:
        m.endplate.section = EP_SECTIONS[0]
    if m.settings.place_mode not in PLACE_MODES:
        m.settings.place_mode = base_set.get("place_mode", PLACE_MODES[0])
    if m.settings.car_x_dir not in CAR_X_DIRS:
        m.settings.car_x_dir = base_set.get("car_x_dir", CAR_X_DIRS[0])
    for st in m.stations:
        for sec in st.sections:
            for f in fields(Section):
                v = float(getattr(sec, f.name))
                if not math.isfinite(v):
                    raise ValueError(f"plane '{st.name}': {f.name} is not a number")
                setattr(sec, f.name, v)
            if sec.chord <= 1.0:
                raise ValueError(f"plane '{st.name}': chord must be > 1 mm")
    # flaps without a position: place them with a default slot unless an op places them
    placed_by_op = set()
    for op in resp.get("ops") or []:
        if isinstance(op, dict) and str(op.get("op", "")).lower() == "place":
            try:
                ei = _elem_index(m, op.get("element"))
                for st in _planes(m, op.get("planes")):
                    placed_by_op.add((st.name, ei))
            except Exception:
                pass
    auto = [(nm, ei) for nm, ei in unplaced if (nm, ei) not in placed_by_op]
    for nm, ei in sorted(auto, key=lambda t: t[1]):
        st = next(s for s in m.stations if s.name == nm)
        m.place_element(ei, st, 10.0, 15.0)
    if auto:
        log.append(f"{len(auto)} flap section(s) had no position: placed with gap 10 / overlap 15 mm")
    apply_ops(m, resp.get("ops"), log)
    return m, log


def _dist_to_polyline(P, poly):
    """Distance of points P (n x 2) to the closed polyline poly (m x 2)."""
    A = poly
    B = np.roll(poly, -1, axis=0)
    AB = B - A
    L2 = np.maximum((AB ** 2).sum(1), 1e-12)
    t = np.clip(((P[:, None, :] - A[None]) * AB[None]).sum(2) / L2[None], 0, 1)
    Q = A[None] + t[..., None] * AB[None]
    return np.sqrt(((P[:, None, :] - Q) ** 2).sum(2)).min(1)


def check_design(m: WingModel):
    """-> (errors, warnings, summary lines). Errors go back to the AI for repair."""
    errors, warnings = [], []
    sts = m.stations_sorted()
    for st in sts:
        loops = [np.column_stack(m.section_loop(ei, st.sections[ei])) for ei in range(m.n_elem())]
        for ei in range(1, m.n_elem()):
            if wc.loops_intersect(loops[ei - 1], loops[ei]):
                errors.append(f"plane '{st.name}' (y={st.y:.0f}): {m.elements[ei].name} intersects "
                              f"{m.elements[ei - 1].name} - use a 'place' op with a positive gap")
            else:
                d, _, _ = wc.min_dist(loops[ei - 1], loops[ei])
                if d < 2.0:
                    warnings.append(f"plane '{st.name}': slot gap {m.elements[ei - 1].name}->{m.elements[ei].name} only {d:.1f} mm")
        for ei, sec in enumerate(st.sections):
            if sec.angle > 75 or sec.angle < -30:
                warnings.append(f"plane '{st.name}': {m.elements[ei].name} angle {sec.angle:.0f} deg looks extreme")
    lo = m.lowest_element_z()
    if lo < 0:
        errors.append(f"the wing goes below the ground (lowest point Z = {lo:.1f} mm) - use a 'ride_height' op")
    elif lo < m.settings.min_clearance:
        warnings.append(f"lowest element point Z = {lo:.1f} mm is below the {m.settings.min_clearance:.0f} mm minimum clearance")
    if m.endplate.enabled:
        zb = float(m.endplate_vertices()[:, 1].min())
        if zb < 0:
            errors.append(f"the endplate goes below the ground (bottom Z = {zb:.1f} mm)")
        if m.tip_extension_y() is None:
            for nm, gle, gte in m.endplate_tip_gaps():
                if max(abs(gle), abs(gte)) > 2.0:
                    warnings.append(f"{nm} tip does not reach the endplate face (LE {gle:+.1f}, TE {gte:+.1f} mm)")
        try:
            ol = m.endplate_outline()
            path = wc.MplPath(ol)
            for ei in range(m.n_elem()):
                P = m.section_points3d(ei, m.end().sections[ei], m.end().y)[:, [0, 2]]
                out = P[~path.contains_points(P)]
                if len(out) and _dist_to_polyline(out, ol).max() > 0.5:
                    warnings.append(f"{m.elements[ei].name} sticks out of the endplate outline on the endplate "
                                    "plane - add an 'autofit_endplate' op")
        except Exception:
            pass
    for txt, ok in m.rule_checks():
        if ok:
            continue
        if txt.startswith("Rear overhang"):          # set by the placement (Export tab), not by the design
            warnings.append(txt + " - the overhang comes from the placement in the Export tab")
        else:
            errors.append(txt + " - change the design to meet this rule limit (set by the user in the Wing tab)")
    mid, end = m.mid(), m.end()
    summ = [f"{m.n_elem()} elements: " + ", ".join(
                f"{e.name} {m.elements[i].code if e.kind.startswith('NACA') else e.kind} "
                f"c {mid.sections[i].chord:.0f}->{end.sections[i].chord:.0f} mm, "
                f"a {mid.sections[i].angle:.0f}->{end.sections[i].angle:.0f} deg"
                for i, e in enumerate(m.elements)),
            f"{len(sts)} planes, half span {end.y:.0f} mm, lowest point Z {lo:.0f} mm"]
    if m.endplate.enabled:
        v = m.endplate_vertices()
        summ.append(f"endplate {v[:, 0].max() - v[:, 0].min():.0f} x {v[:, 1].max() - v[:, 1].min():.0f} mm, "
                    f"{m.endplate.thickness:.0f} mm thick, bottom Z {v[:, 1].min():.0f} mm"
                    + (", footplate" if m.endplate.footplate else ""))
    rules = [txt for txt, ok in m.rule_checks() if ok and not txt.startswith("Rear overhang: set")]
    if rules:
        summ.append("rules OK: " + "; ".join(rules))
    return errors, warnings, summ


# =============================================================================  nose cone
NOSE_DOCS = {
    "length": "overall length, tip to the chassis front face, mm",
    "straight_len": "parallel run just ahead of the chassis front face, mm (0 = none)",
    "bulk_bottom_z": "height of the chassis front profile's lowest point above the ground, mm (where the chassis "
                     "is: keep unless the user says otherwise)",
    "tip_z": "nose tip height above the ground, mm (between the chassis profile's bottom and top)",
    "top_shape": f"side-view TOP line from the tip to the chassis, one of {GUIDE_SHAPES}",
    "top_a": "top line parameter a (see SHAPE PARAMETERS)",
    "top_b": "top line parameter b",
    "bot_shape": f"side-view BOTTOM line, one of {GUIDE_SHAPES}",
    "bot_a": "bottom line parameter a",
    "bot_b": "bottom line parameter b",
    "plan_shape": f"plan-view HALF-WIDTH line, one of {GUIDE_SHAPES}",
    "plan_a": "plan line parameter a",
    "plan_b": "plan line parameter b",
    "tip_squareness": "tip cross-section: 2 = ellipse ... 6 = almost a rectangle",
    "section_morph": "0.3-4: how far forward the chassis section shape reaches (higher = boxier further forward)",
}
NOSE_KEEP = ("profile", "profile_name", "profile_rotate")   # the user's drawing - never changed by the AI

NOSE_GUIDE = """\
Design rules of thumb (the user's numbers always win):
- Single-seater (F4 / hill climb) noses are about 550-900 mm long. A longer, slender nose has less
  frontal blockage ahead of the front wing; a short, full one is lighter and stiffer.
- tip_z sets the nose height at the tip: a high nose leaves more room for air to flow under it to the
  front wing and floor; a low nose sits closer to the front wing main plane.
- The front wing sits under the nose: keep a gap of at least 15-25 mm between them (the app measures
  the closest gap and reports it as a problem if they touch).
- The lowest point must stay above the minimum ground clearance (min_clearance, usually 40 mm).
- Smooth lines: fullness 0.3-0.6 gives a typical nose; 0.8-1 a bulbous one; 0-0.2 nearly conical.
  Tip roundness 0.2-0.5 is a normal rounded tip, 0 a sharp point.
- If the top and bottom lines would cross, the app reports it: move tip_z towards the middle of the
  chassis profile or make the lines less blunt."""


def nose_system_prompt() -> str:
    fields_doc = "\n".join(f"  {f.name} = {json.dumps(f.default)}: {NOSE_DOCS[f.name]}"
                           for f in fields(NoseCone) if f.name not in NOSE_KEEP)
    example = {"notes": "720 mm nose, tip 190 mm above the ground, full smooth top line, slim plan view, "
                        "slightly squarer tip section.",
               "nose": {"length": 720, "tip_z": 190, "top_shape": "Smooth", "top_a": 0.3, "top_b": 0.5,
                        "bot_shape": "Smooth", "bot_a": 0.15, "bot_b": 0.1, "plan_shape": "Smooth",
                        "plan_a": 0.5, "plan_b": 0.45, "tip_squareness": 2.6},
               "nose_name": "Nose_v2"}
    return f"""You are the design assistant built into Front Wing Designer, a tool that models racing-car
wings and nose cones and exports them to SolidWorks / STEP / Star-CCM+. You are designing the NOSE CONE of a
single-seater: the body from the nose tip back to the chassis front face (front bulkhead).

The chassis front profile (the outline of that face, seen from the front) is FIXED: the user imported it
from DXF / SVG (or the app's default is used). Its size and height are given below. You choose the numbers
that shape the nose; the app builds the surface: every cross-section is the chassis profile morphed into a
rounded tip section and scaled into the box set by three guide lines (side top line, side bottom line,
plan half-width line). The car placement is kept by the app.

ANSWER FORMAT
Reply with ONE JSON object (no prose around it, no comments inside):
  {{"notes": "...", "nose": {{...}}, "nose_name": "..."}}
- notes: max ~6 short lines for the user: what you designed, the key numbers, your assumptions.
- nose: the parameters below; any you leave out keep their current value.
- nose_name: optional new name for the exported files.

COORDINATES (mm): X streamwise, positive rearward, X = 0 at the chassis front face, the tip at
X = -length. Z up, ground at Z = 0. The nose is symmetric about the car centreline.

NOSE PARAMETERS (name = default: meaning)
{fields_doc}

SHAPE PARAMETERS (a, b) of each line
  Smooth: a = tip roundness 0-1 (0 = pointed, 1 = round); b = fullness 0-1 (0 = straight run-in,
          1 = fills out quickly and meets the chassis tangentially)
  Power series: a = exponent n 0.1-1.5 (0.5 = parabolic, 1 = straight); b unused
  Elliptical, Von Karman (Haack), Straight (conical): no parameters

{NOSE_GUIDE}

EDITING
- The message contains the CURRENT NOSE. Change only what the user asks for and keep the rest.
- If the app reports problems with your design, fix them and send the complete corrected answer.

EXAMPLE ANSWER
{json.dumps(example, separators=(",", ":"))}
"""


def nose_context(nm: NoseModel, project=None, new=False) -> str:
    d = _round({k: v for k, v in asdict(nm.nose).items() if k not in NOSE_KEEP})
    B = nm.bulk_outline()
    W, H = nm.bulk_dims()
    src = nm.nose.profile_name or "the app's default profile"
    lines = [f"Chassis front profile ({src}): {W:.0f} mm wide x {H:.0f} mm tall, bottom Z = {B[:, 1].min():.0f}, "
             f"top Z = {B[:, 1].max():.0f} mm. Minimum ground clearance {nm.settings.min_clearance:.0f} mm."]
    try:
        lines += nm.report()
    except Exception:
        pass
    if project is not None:
        try:
            lines += project.package_notes()
        except Exception:
            pass
    head = ("NEW NOSE: design it from scratch for this chassis; the current values are only a starting point:\n"
            if new else "CURRENT NOSE (edit this unless the user asks for a new design):\n")
    return head + json.dumps(d, separators=(",", ":")) + "\nThe app measures on it:\n" + "\n".join(lines)


def _match_shape(v):
    t = str(v or "").strip().lower()
    for sh in GUIDE_SHAPES:
        if t == sh.lower():
            return sh
    for key, sh in (("haack", "Von Karman (Haack)"), ("karman", "Von Karman (Haack)"), ("ellip", "Elliptical"),
                    ("power", "Power series"), ("con", "Straight (conical)"), ("straight", "Straight (conical)"),
                    ("smooth", "Smooth")):
        if key in t:
            return sh
    return None


NOSE_LIMITS = {"top_a": (0.0, 1.0), "top_b": (0.0, 1.0), "bot_a": (0.0, 1.0), "bot_b": (0.0, 1.0),
               "plan_a": (0.0, 1.0), "plan_b": (0.0, 1.0), "tip_squareness": (2.0, 6.0),
               "section_morph": (0.3, 4.0), "straight_len": (0.0, 5000.0), "length": (50.0, 5000.0)}


def build_nose(resp: dict, current: NoseModel | None):
    """AI answer -> (NoseModel, build log). The chassis profile and the car placement are kept."""
    if not isinstance(resp, dict):
        raise ValueError("the answer must be a JSON object with notes and nose")
    nose = resp.get("nose")
    if isinstance(nose, str):
        try:
            nose = json.loads(nose)
        except Exception:
            pass
    if not isinstance(nose, dict):
        raise ValueError("'nose' is missing or not an object")
    nm = copy.deepcopy(current) if current is not None else NoseModel()
    log = []
    known = {f.name for f in fields(NoseCone)}
    for k, v in nose.items():
        if k in NOSE_KEEP:
            log.append("kept the imported chassis profile")
            continue
        if k not in known:
            log.append(f"ignored unknown nose field '{k}'")
            continue
        if k.endswith("_shape"):
            sh = _match_shape(v)
            if sh is None:
                raise ValueError(f"{k} must be one of {GUIDE_SHAPES}")
            setattr(nm.nose, k, sh)
            continue
        try:
            x = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"{k} must be a number") from None
        if not math.isfinite(x):
            raise ValueError(f"{k} is not a number")
        lo, hi = NOSE_LIMITS.get(k, (-1e9, 1e9))
        if k.endswith("_a") and getattr(nm.nose, k[:-2] + "_shape", "") == "Power series":
            lo, hi = 0.1, 1.5
        if not lo <= x <= hi:
            log.append(f"{k} {x:g} limited to {min(max(x, lo), hi):g}")
            x = min(max(x, lo), hi)
        setattr(nm.nose, k, x)
    for k in ("top", "bot", "plan"):          # a power-series exponent set before its shape changed
        if getattr(nm.nose, k + "_shape") == "Power series":
            a = getattr(nm.nose, k + "_a")
            setattr(nm.nose, k + "_a", min(max(a, 0.1), 1.5))
    nm.nose.straight_len = min(nm.nose.straight_len, 0.8 * nm.nose.length)
    name = str(resp.get("nose_name") or "").strip()
    if name:
        nm.settings.nose_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:40]
    return nm, log


def check_nose(nm: NoseModel, project=None):
    """-> (errors, warnings, summary lines) for a nose cone."""
    errors, warnings = [], []
    for p in nm.validity():
        errors.append(p)
    n = nm.nose
    B = nm.bulk_outline()
    zb, zt = float(B[:, 1].min()), float(B[:, 1].max())
    summ = [f"nose {n.length:.0f} mm long, tip Z {n.tip_z:.0f} mm (chassis profile Z {zb:.0f}-{zt:.0f} mm)",
            "lines: " + ", ".join(f"{lab} {getattr(n, k + '_shape')}" for k, lab in
                                  (("top", "top"), ("bot", "bottom"), ("plan", "plan")))]
    if not errors:
        xs, zmax, zmin, ymax = nm.silhouettes(120)
        lo = float(zmin.min())
        if lo < 0:
            errors.append(f"the nose goes below the ground (lowest point Z = {lo:.1f} mm)")
        elif lo < nm.settings.min_clearance:
            warnings.append(f"lowest point Z = {lo:.1f} mm is below the {nm.settings.min_clearance:.0f} mm "
                            "minimum clearance")
        summ.append(f"lowest Z {lo:.0f} mm, highest Z {float(zmax.max()):.0f} mm, widest {2 * float(ymax.max()):.0f} mm, "
                    f"volume {nm.volume() / 1e6:.1f} L")
        if project is not None:
            try:
                p2 = copy.copy(project)
                p2.nose = nm
                for note in p2.package_notes():
                    if "touch" in note:
                        errors.append(note.replace("**", "").strip() + " - raise the nose / change its shape so "
                                      "it clears the front wing")
                    else:
                        summ.append(note)
            except Exception:
                pass
    return errors, warnings, summ


def project_with(project, part, model):
    """A copy of the project with `model` as its `part` (front / rear / nose) and that part active."""
    from project import AeroProject
    p = AeroProject()
    if project is not None:
        p.from_dict(copy.deepcopy(project.to_dict()))
    if part == "nose":
        p.nose.from_dict(model.to_dict())
    else:
        tgt = p.part(part)
        tgt.from_dict(model.to_dict())
        tgt.settings.part = part
    p.active = part
    return p


# =============================================================================  session
class Session:
    """One design conversation. generate() runs in a worker thread; progress(msg) may be called."""

    def __init__(self):
        self.history = []            # [(prompt, notes)] shown to the model as context
        self.last = None

    def generate(self, provider: str, model: str, key: str, base: str | None, prompt: str, images,
                 current, edit_current: bool, progress=lambda s: None,
                 cancelled=lambda: False, part: str = "front", project=None):
        """current: the WingModel (front / rear) or NoseModel (nose) being designed; project: the whole
        AeroProject (context for the nose, and the history file is saved as a full project)."""
        p = PROVIDERS[provider]
        nose = part == "nose"
        cfg = {"model": model.strip(), "key": key.strip(), "base": (base or p["base"]).strip(),
               "tool": "nose" if nose else "wing"}
        if not cfg["model"]:
            raise AIError("Choose a model first")
        if not cfg["key"] and p["id"] != "compat":
            raise AIError("Enter your API key first")
        call = CALLS[p["id"]]
        system = nose_system_prompt() if nose else system_prompt(part)
        text = []
        if self.history:
            text.append("EARLIER IN THIS SESSION:\n" + "\n".join(
                f"- [{PART_NAMES.get(pt, pt)}] user: {q}\n  you: {n}" for pt, q, n in self.history[-6:]))
        if nose:
            text.append(nose_context(current if current is not None else NoseModel(), project,
                                     new=not edit_current))
        elif current is not None and edit_current:
            text.append(design_context(current))
        else:
            text.append("NEW DESIGN: start from scratch (the user's car placement settings are kept by the app).")
        if images:
            text.append(f"{len(images)} reference photo(s) attached: estimate the layout and proportions from them "
                        "(number of elements, relative chords, angles, curl, endplate shape); use the user's numbers for scale.")
        text.append("USER REQUEST:\n" + prompt.strip())
        text.append("Answer with the JSON object described in the instructions.")
        conv = [{"role": "user", "text": "\n\n".join(text), "images": list(images or [])}]
        tokens = [0, 0]
        result = None
        for attempt in range(MAX_REPAIRS + 1):
            if cancelled():
                raise AIError("Cancelled")
            progress("Asking the model..." if attempt == 0 else f"Repair round {attempt}: asking the model to fix it...")
            t0 = time.time()
            ans = call(cfg, conv, system)
            for i in (0, 1):
                tokens[i] += int(ans["tokens"][i] or 0)
            if cancelled():
                raise AIError("Cancelled")
            progress(f"Answer received ({time.time() - t0:.0f} s) - building the {PART_NAMES.get(part, 'wing')}...")
            problem = None
            obj = ans.get("obj")
            if obj is None:
                try:
                    obj = parse_json_text(ans["raw"])
                except Exception as ex:
                    problem = f"Your reply was not valid JSON ({ex}). Reply with only the JSON object."
            for k in ("project", "nose"):
                if isinstance(obj, dict) and isinstance(obj.get(k), str):     # some models nest it as text
                    try:
                        obj[k] = json.loads(obj[k])
                    except Exception:
                        pass
            m = log = None
            errors = warnings = summ = []
            if problem is None:
                try:
                    if nose:
                        m, log = build_nose(obj, current)
                        errors, warnings, summ = check_nose(m, project)
                    else:
                        m, log = build_model(obj, current, edit_current)
                        errors, warnings, summ = check_design(m)
                    if errors:
                        problem = "The app built your design but found these problems:\n- " + "\n- ".join(errors)
                except Exception as ex:
                    problem = f"The app could not build your design: {ex}"
            result = {"model": m, "obj": obj, "raw": ans["raw"], "log": log or [], "errors": errors,
                      "warnings": warnings, "summary": summ, "tokens": tuple(tokens), "attempts": attempt + 1,
                      "problem": problem, "part": part}
            if problem is None:
                break
            if attempt == MAX_REPAIRS:
                break
            conv.append({"role": "assistant", "raw": ans["raw"] or "{}", "obj": obj if isinstance(obj, dict) else {},
                         "tool_id": ans.get("tool_id")})
            fix = problem + ("\nSend the complete corrected answer (notes, nose)." if nose else
                             "\nSend the complete corrected answer (notes, project, ops).")
            conv.append({"role": "user", "text": fix, "tool_result_for": ans.get("tool_id")})
        notes = ""
        if isinstance(result.get("obj"), dict):
            notes = str(result["obj"].get("notes") or "").strip()
        result["notes"] = notes
        if result["model"] is not None:
            self.history.append((part, prompt.strip(), notes[:600]))
            result["saved"] = self._save(result, project)
        self.last = result
        return result

    @staticmethod
    def _save(result, project=None):
        """Every result is saved as a COMPLETE project (.fwd.json that opens in the app) with the AI's part
        in it, plus the raw answer next to it."""
        m = result["model"]
        part = result.get("part", "front")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        nm = m.settings.nose_name if part == "nose" else m.settings.wing_name
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", nm or part)[:40]
        path = os.path.join(history_dir(), f"{stamp}_{safe}.fwd.json")
        k = 2
        while os.path.exists(path):
            path = os.path.join(history_dir(), f"{stamp}_{safe}_{k}.fwd.json")
            k += 1
        project_with(project, part, m).save(path)
        try:
            with open(path[:-len(".fwd.json")] + ".ai.json", "w", encoding="utf-8") as f:
                json.dump({"answer": result["obj"], "log": result["log"], "errors": result["errors"],
                           "warnings": result["warnings"]}, f, indent=2)
        except Exception:
            pass
        return path
