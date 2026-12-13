# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Blueprints work for any installation: the user picks their own inverter and
switches, and every template can be rendered.

Until v1.121.0 six blueprints pre-filled the device ID of the author's GoodWe
inverter (the docs repeated it, with the serial number of the USB adapter), two
pre-filled the author's switches, and three had `{{ !input … }}` in a template, so
Home Assistant refused the automation. The Python code: test_config_wizard.py.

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


_WITH_INVERTER = [p for p in _BLUEPRINTS if "goodwe.set_parameter" in p.read_text(encoding="utf-8")]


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
    assert set(device_lines) == {"!input goodwe_device_id"}


@pytest.mark.parametrize("path", _BLUEPRINTS, ids=lambda p: p.stem)
def test_no_switch_of_another_house_is_prefilled(path):
    assert re.findall(r"default: .*switch\..*", path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("path", _BLUEPRINTS, ids=lambda p: p.stem)
def test_templates_use_variables_not_input_tags(path):
    # `!input` is a YAML tag: inside a quoted template it stays text and Jinja rejects it.
    text = path.read_text(encoding="utf-8")
    assert [t for t in re.findall(r"\{\{.*?\}\}", text) if "!input" in t] == []
    variables = re.search(r"^variables:\n((?:  .+\n)+)", text, re.M)
    declared = set(re.findall(r"^  (\w+): !input \1$", variables.group(1), re.M)) if variables else set()
    used = set(re.findall(r"\{\{ (?:states\()?(\w+)\b", text))
    assert used == declared


@pytest.mark.parametrize("path", _BLUEPRINTS, ids=lambda p: p.stem)
def test_blueprint_is_valid_yaml_and_its_inputs_exist(path):
    yaml = pytest.importorskip("yaml")

    class Loader(yaml.SafeLoader):
        pass

    used: set[str] = set()

    def _input(loader, node):
        name = loader.construct_scalar(node)
        used.add(name)
        return name

    Loader.add_constructor("!input", _input)
    data = yaml.load(path.read_text(encoding="utf-8"), Loader)
    assert data["blueprint"]["domain"] == "automation"
    assert data["trigger"] and data["action"]
    assert used <= set(data["blueprint"]["input"])
