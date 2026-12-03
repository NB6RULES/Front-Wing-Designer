"""
project.py - the aero package: front wing + rear wing + nose cone (+ CFD settings) in ONE project file.

File format (.fwd.json): the front wing is written at the top level exactly like the old single-wing
files, so older versions of the app still open the front wing; the other parts ride along:
    { ...front wing (settings / elements / stations / endplate)...,
      "project_format": 2, "active_part": "front",
      "rear_wing": {...}, "nose_cone": {...}, "cfd": {...} }
Old single-wing files open as the front wing, with a default rear wing and nose cone.
"""

from __future__ import annotations

import json
from dataclasses import asdict

import numpy as np

from wing_core import WingModel, VERSION, PARTS
from nose_core import NoseModel
from cfd_openfoam import CfdSettings, cfd_from_dict

SHARED_CAR = ("car_front_x", "car_front_y", "car_front_z", "car_front_height", "car_x_dir")
SHARED_AXLE = ("rear_axle_x", "rear_axle_y", "rear_axle_z", "rear_axle_height")
NOSE_TO_REAR_AXLE = 3600.0      # default nose tip -> rear axle distance (mm): ~920 overhang + 2680 F4 wheelbase


def init_rear_axle(rear_settings, car, nose_to_axle=NOSE_TO_REAR_AXLE):
    """Put the rear axle where a car of this size would have it: on the car centreline, at its height above
    the car's ground, nose_to_axle behind the car front point. Used for new projects and old single-wing files,
    so the rear wing never starts on top of the front wing."""
    r = rear_settings
    d = 1.0 if str(car.car_x_dir).startswith("+X points rear") else -1.0
    for k in SHARED_CAR:
        setattr(r, k, getattr(car, k))
    r.rear_axle_y = float(car.car_front_y)
    r.rear_axle_z = float(car.car_front_z) - float(car.car_front_height) + float(r.rear_axle_height)
    r.rear_axle_x = float(car.car_front_x) + d * float(nose_to_axle)


def axle_behind_front(settings):
    """Distance (mm) of the rear axle behind the car front point, along the car's rearward direction."""
    d = 1.0 if str(settings.car_x_dir).startswith("+X points rear") else -1.0
    return d * (float(settings.rear_axle_x) - float(settings.car_front_x))


class AeroProject:
    def __init__(self):
        self.front = WingModel()
        self.rear = WingModel.new_rear()
        self.nose = NoseModel()
        self.cfd = CfdSettings()
        self.active = "front"
        init_rear_axle(self.rear.settings, self.front.settings)
        self.sync_car_reference(self.rear)

    def part(self, key=None):
        key = key or self.active
        return {"front": self.front, "rear": self.rear, "nose": self.nose}[key]

    def parts(self):
        return [("front", self.front), ("rear", self.rear), ("nose", self.nose)]

    # ---------------- shared car reference ----------------
    def sync_car_reference(self, src=None):
        """Copy the car front point / axis direction (and the rear axle) from src to the other parts."""
        src = src or self.part()
        for _, m in self.parts():
            if m is src:
                continue
            for k in SHARED_CAR:
                if hasattr(src.settings, k) and hasattr(m.settings, k):
                    setattr(m.settings, k, getattr(src.settings, k))
            for k in SHARED_AXLE:
                if hasattr(src.settings, k) and hasattr(m.settings, k):
                    setattr(m.settings, k, getattr(src.settings, k))

    # ---------------- serialisation ----------------
    def to_dict(self):
        d = self.front.to_dict()
        d["project_format"] = 2
        d["active_part"] = self.active
        d["rear_wing"] = self.rear.to_dict()
        d["nose_cone"] = self.nose.to_dict()
        d["cfd"] = asdict(self.cfd)
        return d

    def from_dict(self, d):
        if not isinstance(d, dict):
            raise ValueError("Not a Front Wing Designer project file")
        front = WingModel()
        rear = WingModel.new_rear()
        nose = NoseModel()
        if d.get("part") == "nose" and "nose" in d:          # a nose-only file
            nose.from_dict(d)
            front_given = False
        else:
            front.from_dict(d)
            front_given = True
        front.settings.part = "front"
        if isinstance(d.get("rear_wing"), dict):
            rear.from_dict(d["rear_wing"])
        else:                                                 # old file: rear wing shares the car reference
            init_rear_axle(rear.settings, front.settings)
            for k in SHARED_AXLE:
                setattr(front.settings, k, getattr(rear.settings, k))
        rear.settings.part = "rear"
        if isinstance(d.get("nose_cone"), dict):
            nose.from_dict(d["nose_cone"])
        elif front_given:
            for k in SHARED_CAR:
                setattr(nose.settings, k, getattr(front.settings, k))
            if front.settings.car_front_height > 0:
                nose.nose.tip_z = float(front.settings.car_front_height)
        self.front, self.rear, self.nose = front, rear, nose
        self.cfd = cfd_from_dict(d.get("cfd"))
        act = d.get("active_part", "front")
        self.active = act if act in PARTS else ("nose" if not front_given else "front")

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)

    def load(self, path):
        with open(path, "r", encoding="utf-8") as f:
            self.from_dict(json.load(f))

    # ---------------- package checks ----------------
    def package_notes(self):
        """Cross-part check: how close the nose cone comes to the front wing (both in car coordinates)."""
        fw, nm = self.front, self.nose
        if not (fw.relative_to_front() and nm.relative_to_front()) or nm.validity():
            return []
        try:
            Pn = nm.to_car(nm.grid(n_x=40).reshape(-1, 3))
            Pw = np.vstack([fw.to_car(fw.section_points3d(ei, st.sections[ei], st.y))
                            for st in fw.stations for ei in range(fw.n_elem())])
            yc = fw.settings.car_front_y
            Pw2 = Pw.copy()
            Pw2[:, 1] = 2 * yc - Pw2[:, 1]                     # the wing's other side
            Pw = np.vstack([Pw, Pw2])
            lo, hi = Pn.min(0) - 60.0, Pn.max(0) + 60.0
            near = Pw[np.all((Pw >= lo) & (Pw <= hi), axis=1)]
            if not len(near):
                return ["Nose cone and front wing are well apart (> 60 mm)"]
            d = _min_dist(Pn, near)
            return [f"Closest nose cone <-> front wing gap: about {d:.0f} mm"
                    + ("   ** they touch / overlap **" if d < 2.0 else "")]
        except Exception:  # noqa
            return []


def _min_dist(A, B, chunk=2000):
    best = np.inf
    for i in range(0, len(A), chunk):
        a = A[i:i + chunk]
        d2 = ((a[:, None, :] - B[None, :, :]) ** 2).sum(-1)
        best = min(best, float(np.sqrt(d2.min())))
    return best


__all__ = ["AeroProject", "SHARED_CAR", "SHARED_AXLE", "VERSION"]
