"""AI assistant tests: prompt/field drift, build + check pipeline, every provider client against a
local fake server (incl. the automatic repair round), key encryption, image preparation."""
import copy
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["APPDATA"] = tempfile.mkdtemp()          # history + settings go to a temp folder

import ai_assistant as ai                              # noqa: E402
import wing_core as w                                  # noqa: E402
from dataclasses import fields                         # noqa: E402

# ---------------------------------------------------------------- 1. every field is documented
for cls in (w.ElementDef, w.Section, w.Endplate, w.Settings):
    missing = [f.name for f in fields(cls) if f.name not in ai.FIELD_DOCS[cls.__name__]]
    assert not missing, f"{cls.__name__} fields missing from ai_assistant.FIELD_DOCS: {missing}"
sp = ai.system_prompt()
assert len(sp) < 20000, len(sp)
print(f"system prompt OK ({len(sp)} chars)")

# ---------------------------------------------------------------- 2. build + check
cur = w.WingModel(); cur.load_preset(w.PRESETS[2])
cur.settings.place_mode = w.PLACE_MODES[1]; cur.settings.car_front_x = 3601.46
m, log = ai.build_model(ai.EXAMPLE, cur, edit_current=False)
errs, warns, summ = ai.check_design(m)
assert not errs, errs
assert m.settings.car_front_x == 3601.46 and m.settings.wing_name == "FW_example"
assert abs(float(m.endplate_vertices()[:, 1].min()) - 60.0) < 1e-6
print("example design:", summ[0])

HC = {   # what a model might answer for "3-element hill-climb wing, flaps curl up into the endplate"
    "notes": "3-element wing, neutral centre, flaps curl up 60 deg from y=520.",
    "project": {
        "settings": {"wing_name": "HC_AI"},
        "elements": [{"name": "Main", "code": "4412", "te_thickness": 0.8},
                     {"name": "Flap1", "code": "6409", "te_thickness": 0.8},
                     {"name": "Flap2", "code": "6409", "te_thickness": 0.8}],
        "stations": [
            {"name": "Mid", "y": 0, "sections": [{"chord": 300, "angle": 0, "x_le": 0, "z_le": 95},
                                                 {"chord": 40, "angle": 6}, {"chord": 32, "angle": 10}]},
            {"name": "Nose", "y": 165, "sections": [{"chord": 296, "angle": 0.6, "x_le": 0, "z_le": 95},
                                                    {"chord": 84, "angle": 12}, {"chord": 60, "angle": 20}]},
            {"name": "Outer", "y": 540, "sections": [{"chord": 265, "angle": 3, "x_le": 0, "z_le": 92},
                                                     {"chord": 160, "angle": 29}, {"chord": 120, "angle": 48}]},
            {"name": "End", "y": 640, "sections": [{"chord": 260, "angle": 3.5, "x_le": 0, "z_le": 92},
                                                   {"chord": 165, "angle": 33}, {"chord": 125, "angle": 56}]}],
        "endplate": {"shape": "Raked", "front_rake": 22, "rear_rake": -8, "corner_r": 25, "toe_angle": 2,
                     "rear_curve_offset": 30, "rear_curve_start": 45, "footplate": True, "z_bottom": 60}},
    "ops": [{"op": "place", "element": "Flap1", "gap": 11, "overlap": 20},
            {"op": "place", "element": "Flap1", "gap": 8, "overlap": 10, "planes": ["Mid"]},
            {"op": "place", "element": 2, "gap": 10, "overlap": 16},
            {"op": "tip_curl", "elements": ["Flap1", "Flap2"], "start_y": 520, "angle": 60, "planes": 4},
            {"op": "autofit_endplate"}, {"op": "ride_height", "value": 60}],
}
m, log = ai.build_model(HC, cur, edit_current=False)
errs, warns, summ = ai.check_design(m)
assert not errs, errs
assert [s.role for s in m.stations_sorted()][0] == "mid" and m.end().name == "End"
assert any(abs(s.sections[1].curl) > 50 for s in m.stations), "tip curl not applied"
print("hill-climb design:", summ[1], "| warnings:", warns)

# re-curling an already curled design replaces the curl instead of stacking it
re = copy.deepcopy(HC)
re["ops"] = [o for o in re["ops"] if o["op"] != "tip_curl"]
ref, _ = ai.build_model(re, cur, False)                        # same wing, never curled
ref.apply_tip_curl([1, 2], 500, 45, 3)
curled, _ = ai.build_model(HC, cur, False)                     # curled 60 deg from 520
edit = {"notes": "", "project": curled.to_dict(),
        "ops": [{"op": "tip_curl", "elements": ["Flap1", "Flap2"], "start_y": 500, "angle": 45, "planes": 3}]}
m2, log2 = ai.build_model(edit, curled, True)
assert any("removed the previous curl" in l for l in log2), log2
for st in [s for s in ref.stations_sorted() if s.y >= 500]:       # compare on the curl planes
    a_ = next(x for x in m2.stations if abs(x.y - st.y) < 1e-6).sections[1]
    b_ = st.sections[1]
    y = st.y
    assert abs(a_.curl - b_.curl) < 1e-6 and abs(a_.z_le - b_.z_le) < 1e-6, (y, a_.curl, b_.curl, a_.z_le, b_.z_le)
flat, _ = ai.build_model({"notes": "", "project": curled.to_dict(),
                          "ops": [{"op": "tip_curl", "elements": "all", "angle": 0}]}, curled, True)
assert all(abs(s.curl) < 1e-9 for st in flat.stations for s in st.sections)
print("re-curl replaces the old curl OK")

bad = copy.deepcopy(HC)
bad["ops"] = [{"op": "ride_height", "value": 60}]
for st in bad["project"]["stations"]:
    for sec in st["sections"][1:]:
        sec.update(x_le=0, z_le=95)          # flaps on top of the main plane
m, _ = ai.build_model(bad, cur, edit_current=False)
errs, _, _ = ai.check_design(m)
assert any("intersects" in e for e in errs), errs
for broken, what in [({"notes": "x"}, "project"), ({"project": {"elements": [], "stations": []}}, "elements"),
                     ({"project": {"elements": [{"name": "A", "code": "44"}], "stations": [
                         {"y": 0, "sections": [{}]}, {"y": 600, "sections": [{}]}]}}, "NACA")]:
    try:
        ai.build_model(broken, cur, False)
        raise AssertionError("should have failed: " + what)
    except ValueError as ex:
        assert what.lower() in str(ex).lower(), (what, ex)
assert ai.parse_json_text('Here:\n```json\n{"a": 1}\n```') == {"a": 1}
print("build / check / parse OK")

# ---------------------------------------------------------------- 3. providers vs a fake server
GOOD = json.dumps(HC)
BAD = json.dumps(bad)
seen = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        seen.append(("GET", self.path, dict(self.headers)))
        if self.path.startswith("/gem/models"):
            return self._send(200, {"models": [{"name": "models/gemini-x", "supportedGenerationMethods": ["generateContent"]},
                                               {"name": "models/embed", "supportedGenerationMethods": ["embedContent"]}]})
        return self._send(200, {"data": [{"id": "model-a"}, {"id": "gpt-x"}, {"id": "gpt-x-tts"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        seen.append(("POST", self.path, dict(self.headers), body))
        p = self.path
        if p == "/ant/messages":
            assert self.headers["anthropic-version"] == ai.ANTHROPIC_VERSION
            assert body["tool_choice"] == {"type": "tool", "name": ai.TOOL_NAME}
            last = body["messages"][-1]["content"][0]
            first = last.get("type") != "tool_result"
            if first:
                assert body["messages"][0]["content"][0]["type"] == "image"
            obj = json.loads(BAD if first else GOOD)
            return self._send(200, {"content": [{"type": "tool_use", "id": "tu_1", "name": ai.TOOL_NAME, "input": obj}],
                                    "stop_reason": "tool_use", "usage": {"input_tokens": 100, "output_tokens": 50}})
        if p == "/oai/responses":
            assert body["text"]["format"]["type"] == "json_object" and "instructions" in body
            return self._send(200, {"status": "completed", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": GOOD}]}], "usage": {"input_tokens": 1, "output_tokens": 2}})
        if p.startswith("/gem/models/") and p.endswith(":generateContent"):
            assert self.headers["x-goog-api-key"] == "k-gem"
            assert body["generationConfig"]["responseMimeType"] == "application/json"
            return self._send(200, {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True},
                                                                          {"text": GOOD}]}, "finishReason": "STOP"}]})
        if p == "/compat/chat/completions":
            if "response_format" in body:
                return self._send(400, {"error": {"message": "response_format not supported"}})
            return self._send(200, {"choices": [{"message": {"content": "```json\n" + GOOD + "\n```"},
                                                 "finish_reason": "stop"}]})
        if p == "/err/messages":
            return self._send(401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}})
        self._send(404, {"error": {"message": "no route " + p}})


srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
U = f"http://127.0.0.1:{srv.server_address[1]}"

import base64, io                                       # noqa: E402
try:
    from PIL import Image
    img_path = os.path.join(tempfile.mkdtemp(), "ref.png")
    Image.new("RGB", (3000, 1500), (200, 30, 30)).save(img_path)
    mime, b64 = ai.prepare_image(img_path)
    im = Image.open(io.BytesIO(base64.b64decode(b64)))
    assert mime == "image/jpeg" and max(im.size) == 1568, im.size
    images = [(mime, b64)]
    print("image prepare OK", im.size)
except ImportError:
    images = [("image/png", base64.b64encode(b"x").decode())]

cases = [("Anthropic (Claude)", U + "/ant", "k-ant", images, 2),
         ("OpenAI (GPT)", U + "/oai", "k-oai", images, 1),
         ("Google (Gemini)", U + "/gem", "k-gem", images, 1),
         ("OpenAI-compatible (custom URL)", U + "/compat", "", [], 1)]
for prov, base, key, imgs, attempts in cases:
    s = ai.Session()
    msgs = []
    res = s.generate(prov, "model-a", key, base, "3 element hill climb wing, flaps curl up", imgs,
                     cur, edit_current=True, progress=msgs.append)
    assert res["model"] is not None and not res["errors"], (prov, res["problem"], res["errors"])
    assert res["attempts"] == attempts, (prov, res["attempts"])
    assert os.path.exists(res["saved"]), res["saved"]
    print(f"{prov}: OK in {res['attempts']} call(s), tokens {res['tokens']}, saved {os.path.basename(res['saved'])}")
# the repair round sent the problems back as a tool_result
ant = [x for x in seen if x[0] == "POST" and x[1] == "/ant/messages"]
tr = ant[1][3]["messages"][-1]["content"][0]
assert tr["type"] == "tool_result" and tr["tool_use_id"] == "tu_1" and "intersects" in tr["content"], tr
# current design went into the prompt (edit mode), with the app's measurements
first_text = ant[0][3]["messages"][0]["content"][-1]["text"]
assert "CURRENT DESIGN" in first_text and "Gap Main->Flap1" in first_text
# list models + errors
assert ai.list_models("Google (Gemini)", "k-gem", U + "/gem") == ["gemini-x"]
assert ai.list_models("OpenAI (GPT)", "k", U + "/oai") == ["gpt-x"]
assert ai.list_models("OpenAI-compatible (custom URL)", "", U + "/compat") == ["model-a", "gpt-x", "gpt-x-tts"]
try:
    ai.Session().generate("Anthropic (Claude)", "m", "bad", U + "/err", "x", [], None, False)
    raise AssertionError("401 not raised")
except ai.AIError as ex:
    assert "not accepted" in str(ex) and "invalid x-api-key" in str(ex), ex
srv.shutdown()
print("providers + repair round OK")

# ---------------------------------------------------------------- 4. key storage
cfg = ai.load_settings()
ai.remember_key(cfg, "OpenAI (GPT)", "sk-test-123", True)
ai.save_settings(cfg)
raw = open(ai.settings_path(), encoding="utf-8").read()
assert "sk-test-123" not in raw
assert ai.stored_key(ai.load_settings(), "OpenAI (GPT)") == "sk-test-123"
if os.name == "nt":
    assert "dpapi" in raw, "key should be DPAPI-encrypted on Windows"
ai.remember_key(cfg, "OpenAI (GPT)", "", False)
assert "openai" not in cfg["keys"]
print("key storage OK", "(DPAPI)" if os.name == "nt" else "(non-Windows fallback)")
# ---------------------------------------------------------------- 5. update channel
import updater                                          # noqa: E402
assert updater.CHANNEL == "ai" and updater.ASSET_NAME == "FrontWingDesigner-AI.exe"
rels = [{"tag_name": "v1.40"}, {"tag_name": "ai-v1.19"}, {"tag_name": "ai-v1.21"}, {"tag_name": "ai-v1.50", "draft": True}]
assert updater.pick_channel_release(rels)["tag_name"] == "ai-v1.21"
assert updater.is_newer("1.21", "1.19-ai") and not updater.is_newer("1.21", "1.21-ai")
print("update channel OK")
print("AI tests OK")
