"""Setup wizard: nothing of the author's own installation is pre-filled, the question
about the battery, and one entry per inverter also without a device ID.

Until v1.120.3 every customer got the GoodWe device ID and the USB serial port of the
author's house as defaults (seen 2026-12-13 while installing at a neighbour's).

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest
from ha_stub_import import load

cf, const = load("smartinghome_wizard", "config_flow", "const")
_CODE = Path(__file__).resolve().parents[1] / "custom_components" / "smartinghome"


class _Entry:
    def __init__(self, data):
        self.data = data


def _flow(brand=const.INVERTER_BRAND_GOODWE, entries=()):
    flow = cf.SmartingHomeConfigFlow()
    flow._data[const.CONF_INVERTER_BRAND] = brand
    flow._license_mode = const.LICENSE_MODE_FREE
    flow.unique_ids = []

    async def _unique_id(value):
        flow.unique_ids.append(value)

    flow.async_set_unique_id = _unique_id
    flow._abort_if_unique_id_configured = lambda: None
    flow._async_current_entries = lambda: list(entries)
    flow.async_show_form = lambda **kw: {"type": "form", **kw}
    flow.async_create_entry = lambda **kw: {"type": "create_entry", **kw}
    flow.async_abort = lambda **kw: {"type": "abort", **kw}
    return flow


def _fields(form):
    return {marker.key: marker for marker in form["data_schema"].schema}


def _finish(flow, **inverter):
    asyncio.run(flow.async_step_inverter(inverter))
    return asyncio.run(flow.async_step_tariff({const.CONF_TARIFF: "g11"}))


def test_inverter_step_prefills_no_device_of_another_house():
    fields = _fields(asyncio.run(_flow().async_step_inverter()))
    assert fields[const.CONF_DEVICE_ID].default == ""
    assert not fields[const.CONF_DEVICE_ID].required
    assert fields[const.CONF_MODBUS_PORT].default == ""


@pytest.mark.parametrize("pattern", [r'"[0-9a-f]{32}"', r"/dev/serial/by-id/usb-\w+"])
def test_python_code_holds_no_concrete_device(pattern):
    """A Home Assistant device ID or a USB adapter's serial number belongs to one house."""
    assert [f.name for f in _CODE.glob("*.py") if re.search(pattern, f.read_text(encoding="utf-8"))] == []


def test_skipped_device_id_is_stored_empty():
    result = _finish(_flow())
    assert result["type"] == "create_entry"
    assert result["data"][const.CONF_DEVICE_ID] == ""


def test_typed_device_id_keeps_the_unique_id_of_existing_installs():
    flow = _flow()
    _finish(flow, **{const.CONF_DEVICE_ID: "abcdef0123456789"})
    assert flow.unique_ids == ["smartinghome_abcdef01"]


def test_meter_only_install_keeps_its_unique_id():
    flow = _flow(brand=const.INVERTER_BRAND_NONE)
    flow._data[const.CONF_DEVICE_ID] = ""
    asyncio.run(flow.async_step_tariff({const.CONF_TARIFF: "g11"}))
    assert flow.unique_ids == ["smartinghome_meter"]


def test_second_entry_for_the_same_brand_without_device_id_is_refused():
    """An older entry holds a device ID, so its unique ID differs from the new one's."""
    old = _Entry({const.CONF_INVERTER_BRAND: "goodwe", const.CONF_DEVICE_ID: "abcdef0123456789"})
    result = _finish(_flow(entries=[old]))
    assert (result["type"], result["reason"]) == ("abort", "already_configured")


def test_another_brand_next_to_an_existing_entry_is_allowed():
    old = _Entry({const.CONF_INVERTER_BRAND: "goodwe", const.CONF_DEVICE_ID: "abcdef0123456789"})
    result = _finish(_flow(brand=const.INVERTER_BRAND_GROWATT, entries=[old]))
    assert result["type"] == "create_entry"
