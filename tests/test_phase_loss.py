"""Three phases on the tile "Jakość sieci" and the alarm when one of them is gone (2026-12-30).

The tile showed one number, the highest of the three voltages, and left out every phase below 100 V:
with a blown fuse on L2 it still said "W normie" about the two that were left. Nothing raised an alarm.

Runs the real panel.js in node (those tests are skipped when node is not installed).
"""
import re
import time

import pytest
from ha_stub_import import load
from test_panel_no_grid_meter import _page

const, ae = load("smartinghome_phase", "const", "alert_engine")

KEYS = (const.SENSOR_GRID_VOLTAGE_L1, const.SENSOR_GRID_VOLTAGE_L2, const.SENSOR_GRID_VOLTAGE_L3)


def _engine():
    engine = ae.AlertEngine.__new__(ae.AlertEngine)
    engine._phases_seen = set()
    return engine


def _check(engine, *volts):
    return engine._check_phase_loss(dict(zip(KEYS, volts)), {}, time.monotonic())


# ── the alarm ──


@pytest.mark.parametrize("volts, phase", [((0, 233, 237), "L1"), ((233, 0, 237), "L2"), ((233, 234, 0), "L3")])
def test_one_dead_phase_is_an_alarm_also_right_after_a_restart(volts, phase):
    alert = _check(_engine(), *volts)
    assert (alert.id, alert.level, alert.source, alert.title) == ("PHASE_LOSS", "critical", "Sieć", f"Zanik fazy {phase}")
    assert f"{phase}: 0 V" in alert.message and alert.hold_s >= 60  # one wrong reading is not an outage


def test_a_dead_phase_fed_back_by_a_running_motor_is_still_dead():
    assert _check(_engine(), 233, 118, 237).title == "Zanik fazy L2"


@pytest.mark.parametrize("volts", [
    (233, 234, 237), (209, 234, 254),  # out of the norm is another alarm
    (233, None, 237), ("unavailable", 234, 237), (None, None, None),  # no reading says nothing
    (0, 0, 0)])  # the whole house is off (or an inverter asleep)
def test_no_alarm(volts):
    assert _check(_engine(), *volts) is None


def test_a_house_on_one_phase_never_gets_the_alarm():
    engine = _engine()
    assert [_check(engine, *v) for v in ((234, 0, 0), (0, 0, 0), (231, 0, 0), (229, None, None))] == [None] * 4


def test_two_phases_lost_in_a_three_phase_house():
    engine = _engine()
    assert _check(engine, 233, 234, 237) is None
    alert = _check(engine, 233, 0, 4)
    assert alert.title == "Zanik faz L2 i L3" and "L2: 0 V" in alert.message and "L3: 4 V" in alert.message


@pytest.mark.parametrize("grid_only", [True, False])
def test_every_kind_of_site_is_checked(grid_only):
    """Marek's house has an inverter, the company only a meter."""
    import asyncio
    import collections
    import types

    engine = _engine()
    engine.__dict__.update(_tracks={}, _history=collections.deque(), _volt={}, _settings={}, _loaded=True,
                           _settings_ts=time.monotonic(), _started=time.monotonic(), _dirty=False,
                           _last_save=time.monotonic(), active=[], hass=types.SimpleNamespace())

    async def nothing(*_a, **_k):
        return None

    engine._maybe_daily_report = engine._async_save = nothing
    data = dict(zip(KEYS, (233, 0, 237)))
    asyncio.run(engine.async_evaluate(data, {"grid_only": grid_only}))
    assert "PHASE_LOSS" in engine._tracks and not engine.active  # waits hold_s
    engine._tracks["PHASE_LOSS"].first_seen -= 120
    active = asyncio.run(engine.async_evaluate(data, {"grid_only": grid_only}))
    assert [a.id for a in active if a.source == "Sieć"] == ["PHASE_LOSS"]


# ── the tile ──

_TILE = """
const tile = (volts, {alerts = [], freq = null, mapped = [1, 2, 3]} = {}) => {
  const states = {}, nm = { grid_frequency: freq };
  volts.forEach((v, i) => {
    nm[`voltage_l${i + 1}`] = v;
    if (mapped.includes(i + 1)) states[`sensor.v${i + 1}`] = { state: v === null ? 'unavailable' : String(v), attributes: {} };
  });
  const p = page({grid_meter: true}, states, nm);
  p._m = k => (/^voltage_l/.test(k) ? `sensor.v${k.slice(-1)}` : '');
  p._n = () => null;
  p._s = () => '';
  p._runAnomalyEngine = () => alerts;
  p._updateSystemHealth();
  const el = p.els['sh-pf-val'];
  return [el.textContent === '—' ? '—' : el.innerHTML, p.els['sh-pf-label'].textContent];
};
"""


def _tile(args):
    html, label = _page(_TILE + f"return tile({args});")
    return " ".join(re.sub(r"<[^>]+>|&nbsp;", " ", html).split()), label, html


def test_the_tile_shows_every_phase():
    text, label, _ = _tile("[233.4, 233.4, 237.2]")
    assert text == "L1 233 L2 233 L3 237 V" and label == "✅ W normie"


@pytest.mark.parametrize("volts, label", [
    ("[233, 234, 249]", "⚠️ Blisko granicy: L3"),
    ("[211, 234, 249]", "⚠️ Blisko granicy: L1, L3"),
    ("[233, 254, 249]", "🔴 Poza normą: L2"),
    ("[206, 234, 237]", "🔴 Poza normą: L1"),
])
def test_the_worst_phase_decides_and_is_named(volts, label):
    assert _tile(volts)[1] == label


def test_only_the_bad_phase_is_red():
    html = _tile("[233, 0, 237]")[2]
    assert html.count("#e74c3c") == 1 and html.count("#2ecc71") == 2


def test_a_lost_phase_is_never_within_the_norm():
    assert _tile("[233, 0, 237]")[:2] == ("L1 233 L2 0 L3 237 V", "🔴 Zanik fazy L2")


def test_a_silent_phase_is_not_called_lost_nor_fine():
    assert _tile("[233, null, 237]")[:2] == ("L1 233 L2 — L3 237 V", "⚠️ Brak odczytu: L2")


def test_a_phase_nobody_measures_is_left_out():
    assert _tile("[233, null, 237], {mapped: [1, 3]}")[:2] == ("L1 233 L3 237 V", "✅ W normie")


@pytest.mark.parametrize("volts", ["[234, 0, 0]", "[234, null, null]"])
def test_a_house_on_one_phase(volts):
    assert _tile(volts)[:2] == ("234 V", "✅ W normie")


def test_two_lost_phases_are_known_from_the_alarm():
    assert _tile("[233, 0, 0], {alerts: [{id: 'PHASE_LOSS', source: 'Sieć', level: 'critical'}]}")[:2] == (
        "L1 233 L2 0 L3 0 V", "🔴 Zanik faz L2, L3")


def test_the_frequency_still_counts():
    assert _tile("[233, 234, 237], {freq: 50.01}")[1] == "✅ W normie · 50.01 Hz"
    assert _tile("[233, 234, 237], {freq: 49.5}")[1] == "🔴 Poza normą · 49.50 Hz"


@pytest.mark.parametrize("volts", ["[null, null, null]", "[0, 0, 0]"])
def test_without_a_voltage_the_tile_is_a_dash(volts):
    """It used to keep the last value for ever."""
    assert _tile(volts)[:2] == ("—", "—")


def test_the_grid_tile_of_the_alarm_tab_names_the_lost_phase():
    out = _page("""
      const p = page({grid_meter: true}, {}, {voltage_l1: 233, voltage_l2: 0, voltage_l3: 237});
      p._alertState = { alerts: [{ id: 'PHASE_LOSS', level: 'critical', source: 'Sieć', title: 'Zanik fazy L2' }] };
      p._setTileStatus = (id, level, el, text) => p._setText(el, `${level} ${text}`);
      p._renderAlertTiles();
      return p.els['at-grid-issue'].textContent;""")
    assert out == "critical 🔴 Zanik fazy L2"
