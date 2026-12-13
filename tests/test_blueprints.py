# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Blueprints work for any installation: the user picks their own inverter and
switches, every template can be rendered, and the blueprint does what it says.

Until v1.121.0 six blueprints pre-filled the device ID of the author's GoodWe
inverter (the docs repeated it, with the serial number of the USB adapter), two
pre-filled the author's switches, and three had `{{ !input … }}` in a template, so
Home Assistant refused the automation. The Python code: test_config_wizard.py.

The descriptions also promised things the files did not do: loads were never
switched off, only the first step of each cascade had a trigger, and "charge from
the grid" only raised the charging current.

Run: python3 -m pytest tests/  (Python ≥ 3.11, no Home Assistant needed)
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_BLUEPRINTS = sorted((_ROOT / "custom_components" / "smartinghome" / "blueprints").glob("*.yaml"))
_TEXT = {".py", ".js", ".json", ".yaml", ".yml", ".md", ".html", ".txt"}
# Home Assistant device / entity registry IDs are 32 lowercase hex characters.
_REGISTRY_ID = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{32}(?![0-9A-Za-z])")
_USB_SERIAL = re.compile(r"usb-FTDI_\w+?_UART_[0-9A-Z]+-if\d\d")


def _product_files() -> list[Path]:
    files = [p for d in ("custom_components", "docs") for p in (_ROOT / d).rglob("*")]
    return sorted(p for p in [*files, *_ROOT.glob("*.md")] if p.is_file() and p.suffix in _TEXT)


def _inverter_input(path: Path) -> str:
    """The text of the `goodwe_device_id` input, up to the next input or section."""
    match = re.search(r"^    goodwe_device_id:\n((?:      .*\n)+)", path.read_text(encoding="utf-8"), re.M)
    return match.group(1) if match else ""


_WITH_INVERTER = [p for p in _BLUEPRINTS if _inverter_input(p)]
# Inputs of v1.121.0: automations made from the blueprints hold values under these names.
_OLD_INPUTS = {
    "hems_midday_charge_mode": {"goodwe_device_id"},
    "hems_morning_sell_mode": {"goodwe_device_id", "export_limit"},
    "hems_night_arbitrage": {"goodwe_device_id", "forecast_sensor", "soc_sensor", "min_forecast_threshold",
                             "soc_start_threshold", "soc_stop_threshold"},
    "hems_pv_surplus": {"surplus_sensor", "soc_sensor", "boiler_switch", "ac_switch", "socket2_switch"},
    "hems_rce_cheapest_window": {"goodwe_device_id", "cheapest_window_sensor"},
    "hems_rce_expensive_window": {"expensive_window_sensor"},
    "hems_soc_emergency": {"goodwe_device_id", "soc_sensor", "emergency_threshold"},
    "hems_voltage_protection": {"voltage_sensor", "boiler_switch", "ac_switch", "goodwe_device_id"},
}
# Words of Home Assistant and Jinja in the templates; anything else has to be a variable.
_TEMPLATE_WORDS = {
    "and", "count", "device_entities", "else", "endif", "eq", "expand", "float", "hour", "if", "in", "index", "is_state",
    "int", "list", "map", "match", "not", "now", "or", "rejectattr", "repeat", "select", "selectattr", "states",
}


def _load(path: Path) -> tuple[dict, set[str]]:
    """The blueprint with `!input x` read as "x", and the inputs it uses."""
    yaml = pytest.importorskip("yaml")

    class Loader(yaml.SafeLoader):
        pass

    used: set[str] = set()

    def _input(loader, node):
        used.add(loader.construct_scalar(node))
        return loader.construct_scalar(node)

    Loader.add_constructor("!input", _input)
    return yaml.load(path.read_text(encoding="utf-8"), Loader), used


def _blueprint(name: str) -> dict:
    return _load(next(p for p in _BLUEPRINTS if p.stem == name))[0]


def _calls(node) -> list[dict]:
    """Every service call in the actions, at any depth."""
    if isinstance(node, list):
        return [c for item in node for c in _calls(item)]
    if not isinstance(node, dict):
        return []
    return ([node] if "service" in node else []) + [c for value in node.values() for c in _calls(value)]


def _switched(data: dict, service: str) -> set[str]:
    return {c["target"]["entity_id"] for c in _calls(data["action"]) if c["service"] == service}


def _thresholds(data: dict, sensor: str, side: str) -> set[float]:
    return {t[side] for t in data["trigger"] if t.get("entity_id") == sensor and side in t}


def test_product_files_hold_no_concrete_hardware():
    files = _product_files()
    assert len(files) > 40 and set(_BLUEPRINTS) <= set(files)  # the scan really covers the product
    found = {
        (str(p.relative_to(_ROOT)), i)
        for p in files
        for pattern in (_REGISTRY_ID, _USB_SERIAL)
        for i in pattern.findall(p.read_text(encoding="utf-8", errors="ignore"))
    }
    assert found == set()


def test_six_blueprints_control_the_inverter():
    assert len(_WITH_INVERTER) == 6


@pytest.mark.parametrize("path", _WITH_INVERTER, ids=lambda p: p.stem)
def test_user_picks_the_inverter(path):
    block = _inverter_input(path)
    assert "default:" not in block
    assert re.search(r"selector:\n +device:\n +filter:\n +- integration: goodwe\n", block)
    # every command goes to the picked inverter
    text = path.read_text(encoding="utf-8")
    device_lines = re.findall(r"^ +device_id: (.+)$", text, re.M)
    assert len(device_lines) == text.count("goodwe.set_parameter")
    assert set(device_lines) <= {"!input goodwe_device_id"}
    assert "goodwe_device_id" in _load(path)[1]


@pytest.mark.parametrize("path", _BLUEPRINTS, ids=lambda p: p.stem)
def test_no_switch_of_another_house_is_prefilled(path):
    assert re.findall(r"default: .*switch\..*", path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("path", _BLUEPRINTS, ids=lambda p: p.stem)
def test_templates_use_variables_not_input_tags(path):
    # `!input` is a YAML tag: inside a quoted template it stays text and Jinja rejects it.
    text = path.read_text(encoding="utf-8")
    templates = re.findall(r"\{[{%].*?[%}]\}", text, re.S)
    assert [t for t in templates if "!input" in t] == []
    variables = re.search(r"^variables:\n((?:  .+\n)+)", text, re.M)
    declared = set(re.findall(r"^  (\w+): !input \1$", variables.group(1), re.M)) if variables else set()
    words = {w for t in templates for w in re.findall(r"[A-Za-z_]\w*", re.sub(r"'[^']*'|\.\w+", "", t))}
    assert words - _TEMPLATE_WORDS == declared


@pytest.mark.parametrize("path", _BLUEPRINTS, ids=lambda p: p.stem)
def test_blueprint_is_valid_yaml_and_its_inputs_exist(path):
    data, used = _load(path)
    assert data["blueprint"]["domain"] == "automation"
    assert data["trigger"] and data["action"]
    assert used == set(data["blueprint"]["input"])


@pytest.mark.parametrize("path", _BLUEPRINTS, ids=lambda p: p.stem)
def test_existing_automations_keep_working(path):
    inputs = _load(path)[0]["blueprint"]["input"]
    assert _OLD_INPUTS[path.stem] <= set(inputs)
    assert [name for name in set(inputs) - _OLD_INPUTS[path.stem] if "default" not in inputs[name]] == []


@pytest.mark.parametrize("path", _BLUEPRINTS, ids=lambda p: p.stem)
def test_what_is_switched_on_is_also_switched_off(path):
    data = _load(path)[0]
    assert _switched(data, "switch.turn_on") == _switched(data, "switch.turn_off")
    services = [c["service"] for c in _calls(data["action"])]
    assert ("smartinghome.force_charge" in services) == ("smartinghome.stop_force_charge" in services)


def test_every_surplus_step_of_the_description_has_a_trigger():
    data = _blueprint("hems_pv_surplus")
    text = data["blueprint"]["description"]
    steps = re.findall(r"Surplus > (\d) kW \+ SOC > (\d+)%", text)
    assert len(steps) == 3
    assert _thresholds(data, "surplus_sensor", "above") == {int(kw) * 1000 for kw, _ in steps}
    assert _thresholds(data, "soc_sensor", "above") == {int(soc) for _, soc in steps}
    assert _thresholds(data, "surplus_sensor", "below") == {int(re.search(r"Surplus < (\d+) W", text).group(1))}
    assert _thresholds(data, "soc_sensor", "below") == {int(re.search(r"SOC < (\d+)%", text).group(1))}
    assert _switched(data, "switch.turn_off") == {"boiler_switch", "ac_switch", "socket2_switch"}


def test_every_voltage_step_of_the_description_has_a_trigger():
    data = _blueprint("hems_voltage_protection")
    text = data["blueprint"]["description"]
    delays = {"s": "seconds", "min": "minutes"}
    described = {(side, int(volts), delays[unit], int(wait))
                 for side, volts, wait, unit in re.findall(r"([<>]) (\d+)V \((\d+) (s|min)\)", text)}
    triggers = {(">" if "above" in t else "<", t.get("above", t.get("below")), *next(iter(t["for"].items())))
                for t in data["trigger"] if t["platform"] == "numeric_state"}
    assert len(described) == 4 and triggers == described


def test_only_the_night_arbitrage_buys_from_the_grid_by_default():
    buying = {p.stem for p in _BLUEPRINTS
              if "smartinghome.force_charge" in {c["service"] for c in _calls(_load(p)[0]["action"])}}
    assert buying == {"hems_night_arbitrage", "hems_rce_cheapest_window"}
    assert _blueprint("hems_rce_cheapest_window")["blueprint"]["input"]["charge_from_grid"]["default"] is False
