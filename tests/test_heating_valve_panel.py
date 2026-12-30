"""The mixing valve on the boiler-room schematic (frontend/heating.js), drawn in node: its opening now, and the move.

bobrek 30.12.2026: the schematic showed a small grey "0%" — the destination — from the first second of a move.
Skipped when node is not installed.
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest

JS = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "smartinghome" / "frontend" / "heating.js"

_HARNESS = """
const vm = require('vm'), fs = require('fs');
let Panel, now = 1_000_000;
class Clock extends Date { static now() { return now; } }
const ctx = vm.createContext({
  HTMLElement: class { attachShadow() { return this.shadowRoot = { getElementById: () => null, querySelector: () => null, querySelectorAll: () => [] }; } },
  console, Date: Clock, setTimeout, clearTimeout, setInterval, clearInterval, requestAnimationFrame: () => 0, Event: class {}, CustomEvent: class {},
  customElements: { get: () => undefined, define: (_n, c) => { Panel = c; } },
  window: { innerWidth: 1280, addEventListener() {}, matchMedia: () => ({ matches: false }) }, document: { addEventListener() {} }, navigator: {},
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  location: {},
});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const p = new Panel();
p._data = JSON.parse(fs.readFileSync(0, 'utf8'));
const out = [];
for (const s of JSON.parse(process.argv[2])) { now = 1_000_000 + s * 1000; out.push(p._heroSvg(p._data.status)); }
console.log(JSON.stringify(out));
"""


def _draw(valve: dict, seconds=(0,), lock=False) -> list[str]:
    """The valve's texts on the schematic, `seconds` after the reading."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    valve = {"configured": True, "known": True, "saturated": "", "homing_s": 0, "run_s": 127, **valve}
    data = {"config": {"entities": {}, "valve_run_s": 127},
            "status": {"probes": {}, "boiler": {}, "control": {"valve": valve, "lockout": {"valve": lock}}}}
    run = subprocess.run([node, "-e", _HARNESS, str(JS), json.dumps(list(seconds))],
                         input=json.dumps(data), capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-1500:]
    return [" ".join(re.sub(r"<[^>]+>", "", t) for t in re.findall(r'<text x="592"[^>]*>.*?</text>', svg))
            for svg in json.loads(run.stdout)]


def test_the_opening_counts_on_during_a_move():
    move = {"position": 20, "target": 50, "moving": "open", "busy": True, "busy_s": 38}
    assert _draw(move, (0, 6.35, 12.7, 300)) == [f"{x}% ▲ otwiera do 50%" for x in (20, 25, 30, 50)]


def test_closing_and_calibration():
    move = {"position": 43, "target": 0, "moving": "close", "busy": True, "busy_s": 55}
    assert _draw(move, (0, 12.7, 90)) == [f"{x}% ▼ zamyka do 0%" for x in (43, 33, 0)]
    assert _draw({**move, "homing_s": 137}) == ["43% ▼ kalibracja"]


def test_standing_it_shows_only_the_opening():
    still = {"position": 43, "target": 43, "moving": "", "busy": False}
    assert _draw(still, (0, 60)) == ["43%", "43%"]
    assert _draw({**still, "known": False}) == ["~43%"]


def test_a_server_before_the_update_still_draws():
    assert _draw({"position": 0, "busy": True, "busy_s": 60}) == ["0% w ruchu"]
