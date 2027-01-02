"""The panel when the house sells more than the inverter said it makes (2027-01-02, 10:11).

A cloud inverter is read every 10 minutes, the grid meter all the time. The sun came out: the last
reading of the roof was 1980 W, the meter showed 2324 W going out, and production − export = −344 W
was shown as a house that uses "0 W". Nine minutes later, with a new reading, it was 611 W again.

Runs the real panel.js in node (skipped when node is not installed).
"""
import pytest
from test_panel_no_grid_meter import _page
from test_panel_silent_inverter import _HOUSE

_SUN_CAME_OUT = "{pv: 1979.5, nm: {load_power: null, grid_power: 2324, pv_today: 1.4}}"
_NOTE = "Czekam na nowy odczyt falownika — do sieci idzie więcej, niż podał ostatnio."


def _show(house, *ids):
    return _page(_HOUSE + f"return show(house({house}), {', '.join(repr(i) for i in ids)});")


def test_a_house_that_sells_is_never_shown_as_using_nothing():
    assert _show(_SUN_CAME_OUT, "v-load", "v-en-load-power", "v-load-today") == ["nieznane", "nieznane", _NOTE]


def test_the_roof_gives_at_least_what_is_sold():
    assert _show(_SUN_CAME_OUT, "v-pv", "v-en-pv-power", "v-en-pv-total", "v-inv-p") == ["≥ 2.3 kW"] * 4
    assert _show(_SUN_CAME_OUT, "v-pv-today")[0].endswith("kWh · ostatni odczyt falownika: 2.0 kW")


def test_the_surplus_is_what_the_meter_shows():
    assert _show(_SUN_CAME_OUT, "v-surplus", "v-en-surplus", "v-grid", "v-grid-dir") == [
        "+2324 W", "+2324 W", "2.3 kW", "ODDAWANIE DO SIECI"]


def test_the_line_to_the_house_is_alive():
    out = _page(_HOUSE + f"""
      const p = house({_SUN_CAME_OUT}); const on = {{}};
      p._flow = (id, active) => {{ on[id] = active; }};
      show(p, 'v-pv');
      return [on['fl-inv-load'], on['fl-inv-grid'], on['fl-grid-inv']];""")
    assert out == [True, True, False]


def test_the_next_reading_brings_the_use_back():
    out = _page(_HOUSE + f"""
      const p = house({_SUN_CAME_OUT}); show(p, 'v-load');
      p._nm = k => ({{pv_power: 1236.9, load_power: 611, grid_power: 626}})[k] ?? null;
      return show(p, 'v-load', 'v-load-today', 'v-pv', 'v-inv-p', 'v-surplus');""")
    assert out == ["611 W", "", "1.2 kW", "2.0 kW", "+626 W"]  # v-inv-p: the stub keeps its own reading


def test_a_new_reading_counts_before_the_use_is_worked_out_again():
    """The production changes at once, the use computed by the coordinator up to 30 s later."""
    assert _show("{pv: 3000, nm: {load_power: null, grid_power: 2324}}", "v-pv", "v-load", "v-load-today") == [
        "3.0 kW", "676 W", ""]


@pytest.mark.parametrize("house, load, pv", [
    ("{pv: 1980, load: 0, nm: {load_power: 0, grid_power: 2324}}", "0 W", "2.0 kW"),  # the inverter measures the use itself
    ("{pv: 1980, battery: true, nm: {load_power: null, grid_power: 2324}}", "0 W", "2.0 kW"),  # the rest may come from it
    ("{pv: 0, sun: NIGHT, nm: {load_power: null, grid_power: 300}}", "0 W", "0 W"),  # no sun: not an old reading
    ("{pv: 1980, nm: {load_power: null, grid_power: 0}}", "0 W", "2.0 kW"),  # nothing is sold
    ("{pv: 3000, nm: {load_power: 676, grid_power: 2324}}", "676 W", "3.0 kW"),
])
def test_otherwise_nothing_changes(house, load, pv):
    assert _show(house, "v-load", "v-pv", "v-load-today") == [load, pv, ""]
