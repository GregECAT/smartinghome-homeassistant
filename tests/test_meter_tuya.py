"""A Tuya breaker with a meter as the grid meter of the house (2026-12-29, a neighbour's distribution board).

"Wykryj licznik" did not look at Tuya at all, so the household wired it up with template helpers.

Run: python3 -m pytest tests/  (no Home Assistant needed)
"""
from __future__ import annotations

import pytest
import tuya_house as th
from ha_stub_import import load

md, mws = load("smartinghome_tuya", "meter_device", "meter_ws")


def _proposal(entries, **kw):
    proposals = md.propose_mapping(th.rows(entries, **kw))
    assert len(proposals) == 1
    return proposals[0]


# ── "Wykryj licznik" ──


def test_tuya_is_searched():
    assert "tuya" in mws.DETECT_PLATFORMS


def test_the_breaker_is_recognised_as_a_whole():
    p = _proposal(th.breaker())
    assert p["mapping"] == {
        "energy_stat": "sensor.licznik_total_energy", "export_stat": "sensor.licznik_total_production",
        "import_counter": "sensor.licznik_total_energy", "export_counter": "sensor.licznik_total_production",
        **{k: v for k, v in th.METER.items() if k.startswith(("power_l", "voltage_", "current_"))},
    }
    assert p["confidence"] == "exact" and p["device_name"] == "Licznik" and not p["ambiguous"]


def test_its_power_has_no_sign_and_the_user_is_told():
    p = _proposal(th.breaker())
    assert p["power_sign"] == "unsigned"
    assert any("bez znaku" in note for note in p["notes"])


def test_the_newer_frame_too_starts_as_unsigned():
    """v01 has no sign and v02 has one, and the registry does not tell them apart: a minus will."""
    p = _proposal(th.breaker(v2=True))
    assert p["power_sign"] == "unsigned" and p["mapping"]["pf_l1"] == "sensor.licznik_phase_a_pf"


def test_without_the_export_counter_the_direction_cannot_be_known():
    entries = [e for e in th.breaker() if "production" not in e.entity_id]
    p = _proposal(entries)
    assert p["power_sign"] == "import_positive"
    assert "import_counter" not in p["mapping"]
    assert any("nie da się ustalić" in note for note in p["notes"])


def test_a_single_phase_breaker():
    p = _proposal(th.breaker(phases="a"))
    assert p["mapping"]["power_l1"] == "sensor.licznik_phase_a_power" and "power_l2" not in p["mapping"]


def test_ordinary_plugs_are_not_meters():
    assert md.propose_mapping(th.rows(th.plug(), device_name="Gniazdko")) == []
    both = md.propose_mapping(th.rows([*th.breaker(), *th.plug()]))
    assert len(both) == 1 and both[0]["device_id"] == "dev-breaker"


def test_the_other_meters_are_proposed_as_before():
    from test_meter_device import _pro3em_rows

    p = md.propose_mapping(_pro3em_rows())[0]
    assert "power_sign" not in p and "import_counter" not in p["mapping"]


# ── what must not take the magnitude for a direction ──


def test_a_power_without_a_sign_is_not_a_grid_power():
    assert md.grid_power_canonical(1200, "unsigned") is None
    assert md.grid_power_canonical(1200, "import_positive") == -1200


def test_no_tan_phi_from_a_power_without_a_direction():
    from datetime import datetime

    hour = datetime(2026, 12, 29, 12)
    rows = [(hour, 1500.0)], [(hour, 300.0)]
    assert mws._reactive_hours({"power_sign": "unsigned"}, [], [], *rows) == ([], None)
    assert mws._reactive_hours({"power_sign": "import_positive"}, [], [], *rows)[1] == "power"


def test_the_alerts_get_no_invented_direction():
    keys = ("v1", "v2", "v3")
    read = {"sensor.v": (238.0, "V"), "sensor.p": (1.5, "kW")}.get
    cfg = {"voltage_l1": "sensor.v", "power_entity": "sensor.p", "power_sign": "unsigned"}
    out, src = md.alert_overlay({}, cfg, read, True, keys, "grid", "freq")
    assert src == "meter" and out["v1"] == 238.0 and out["grid"] is None


@pytest.mark.parametrize("role", ["import_counter", "export_counter"])
def test_the_counters_are_settings_of_the_meter(role):
    assert role in md.ROLES and mws.DEFAULT_METER_SETTINGS[role] == ""


def test_the_main_panel_shows_the_phases_of_a_meter_without_a_sign():
    """Their own readings have no sign and are not mapped: the phases come from what the coordinator worked out."""
    from test_panel_no_battery import _node as panel

    script = """
      const p = make({}); delete p._nm;
      p._discoverSensorMap = () => {}; p._sensorMapEntity = 'sensor.map'; p._m = k => ({ power_l3: 'sensor.own' })[k] || '';
      const details = %s;
      p._hass = { states: {
        'sensor.map': { attributes: { entity_ids: { synthetic_grid_power: 'sensor.g' } } },
        'sensor.g': { state: '-900', attributes: { details } }, 'sensor.own': { state: '7', attributes: {} } } };
      return [1, 2, 3].map(i => p._nm(`power_l${i}`));"""
    assert panel(script % '{ grid_w: -900, phases: { l1: 100, l2: -1000, l3: 5 } }') == [100, -1000, 7]
    assert panel(script % '{ grid_w: null, phases: { l1: null, l2: null, l3: null } }') == [None, None, 7]
    assert panel(script % 'undefined') == [None, None, 7]     # a meter that knows the direction
