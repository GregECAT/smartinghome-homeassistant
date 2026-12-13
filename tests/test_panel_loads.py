"""The panel shows and sets the loads the user has chosen — nobody else's.

Up to v1.121.0 the cards read three switches of the author's house: every other installation
saw "brak encji" under a foreign entity name and had no field to choose its own boiler.

Runs the real panel.js in node (skipped when node is not installed).
"""
import itertools
import re

import pytest
from ha_stub_import import load
from test_panel_no_battery import SOURCE, _node

(ml,) = load("ml_panel_ut", "managed_loads")

ROLES = ("boiler", "ac", "socket2")
OWN = """{boiler_surplus: {enabled: true, entity: 'input_boolean.grzalka'},
          managed_loads: {ac: 'switch.klima_salon', socket2: 'switch.warsztat'}}"""

_PAGE = """
      const els = {};
      const page = (settings, states = {}) => {
        const p = make(settings);
        p.shadowRoot = { getElementById: id => (els[id] = els[id] || { style: {}, value: '', checked: true }) };
        p._hass = { states };
        p._s = e => (states[e] ? states[e].state : null);
        p._fcStatus = {};
        p.saved = [];
        p._savePanelSettings = async u => { p.saved.push(u); Object.assign(p._settings, u); };
        p._loadForecastStatus = () => {};
        return p;
      };
      const states = {
        'input_boolean.grzalka': { state: 'on', attributes: { friendly_name: 'Grzałka' } },
        'switch.klima_salon': { state: 'off', attributes: { friendly_name: 'Klima salon' } },
        'switch.warsztat': { state: 'off', attributes: { friendly_name: 'Warsztat' } },
        'light.lampa': { state: 'off', attributes: {} }, 'sensor.temperatura': { state: '21', attributes: {} },
      };
"""


def _tag(element_id: str) -> str:
    tags = [t for t in re.findall(r"<[a-z][^<>]*>", SOURCE) if f'id="{element_id}"' in t]
    assert len(tags) == 1, f"{element_id}: {len(tags)} elements"
    return tags[0]


@pytest.mark.parametrize("settings", ["{}", "{boiler_surplus: {enabled: true}, managed_loads: {}}"])
def test_without_chosen_loads_the_load_cards_are_hidden(settings):
    out = _node(f"const p = make({settings}); p._applyLoadsView(); return p.attrs;")
    assert out == {"no-boiler": True, "no-ac": True, "no-socket2": True, "no-loads": True}


def test_with_chosen_loads_the_cards_are_shown():
    assert _node(f"const p = make({OWN}); p._applyLoadsView(); return p.attrs;") == {
        "no-boiler": False, "no-ac": False, "no-socket2": False, "no-loads": False}
    assert _node("const p = make({managed_loads: {ac: 'switch.x'}}); p._applyLoadsView(); return p.attrs;") == {
        "no-boiler": True, "no-ac": False, "no-socket2": True, "no-loads": False}


def test_load_cards_are_marked():
    for element, css in (("hac-volt-blr", "needs-boiler"), ("hac-sur-blr", "needs-boiler"),
                         ("hac-sur-ac", "needs-ac"), ("hac-sur-sock", "needs-socket2"),
                         ("hac-emergency", "needs-loads"), ("hac-rn-blr", "needs-boiler")):
        assert re.search(rf'class="[^"]*\b{css}\b', _tag(element)), element
    for role in (*ROLES, "loads"):
        assert f":host([no-{role}]) .needs-{role}" in SOURCE


def test_cards_about_the_authors_own_automations_are_gone():
    """A cellar pump and an hourly boiler schedule: neither exists in the integration."""
    assert "Pompa piwnica" not in SOURCE
    assert "Harmonogram boilera" not in SOURCE


def test_boiler_card_asks_for_a_boiler():
    out = _node(_PAGE + """
      page({}, states)._renderBoilerSurplus();
      return [els['hems-w4b-content'].innerHTML, els['hems-w4b-sum'].textContent];""")
    html, summary = out
    assert summary == "nie wybrano bojlera"
    select = re.search(r'<select id="w4b-entity".*?</select>', html, re.S).group(0)
    assert re.findall(r'<option value="([^"]*)"', select) == [
        "", "input_boolean.grzalka", "switch.klima_salon", "switch.warsztat"]
    assert "brak encji" not in html


def test_boiler_card_shows_the_chosen_boiler():
    out = _node(_PAGE + f"""
      page({OWN}, states)._renderBoilerSurplus();
      return [els['hems-w4b-content'].innerHTML, els['hems-w4b-sum'].textContent];""")
    assert '<option value="input_boolean.grzalka" selected>Grzałka' in out[0]
    assert out[1].endswith("bojler włączony")


def test_a_boiler_that_is_gone_stays_selected():
    """Saving the card must not swap an unavailable plug for nothing."""
    html = _node(_PAGE + """
      page({boiler_surplus: {entity: 'switch.usuniety'}}, states)._renderBoilerSurplus();
      return els['hems-w4b-content'].innerHTML;""")
    assert '<option value="switch.usuniety" selected>' in html
    assert "brak encji" in html


def test_entity_names_are_escaped():
    html = _node(_PAGE + """
      const p = page({boiler_surplus: {entity: 'switch.x'}},
                     {'switch.x': {state: 'on', attributes: {friendly_name: '<img src=x onerror=1>'}}});
      p._renderBoilerSurplus(); p._renderLoads(); p._renderPeakGuard();
      return Object.values(els).map(e => e.innerHTML || '').join('');""")
    assert "<img" not in html


@pytest.mark.parametrize("entity", ["switch.warsztat", ""])
def test_saving_the_boiler_card_writes_the_entity(entity):
    out = _node(_PAGE + f"""
      const p = page({{boiler_surplus: {{entity: 'input_boolean.grzalka', extra: 1}}}}, states);
      Object.assign(els, {{ 'w4b-entity': {{ value: '{entity}' }}, 'w4b-start': {{ value: '10' }}, 'w4b-end': {{ value: '16' }},
        'w4b-soc': {{ value: '98' }}, 'w4b-exp': {{ value: '2000' }}, 'w4b-water': {{ value: '' }}, 'w4b-en': {{ checked: true }} }});
      p._saveBoilerSurplus();
      return [p.saved, p.attrs['no-boiler']];""")
    assert out[0] == [{"boiler_surplus": {"entity": entity, "extra": 1, "enabled": True, "window": [10, 16],
                                          "min_soc": 98, "min_export_w": 2000, "water_max_c": None}}]
    assert out[1] is None or out[1] == (entity == "")


def test_saving_the_other_loads():
    out = _node(_PAGE + """
      const p = page({}, states);
      p._renderLoads();
      const html = els['hems-loads-content'].innerHTML;
      els['loads-ac'] = { value: 'switch.klima_salon' }; els['loads-socket2'] = { value: '' };
      p._saveLoads();
      return [html, p.saved];""")
    assert 'id="loads-ac"' in out[0] and 'id="loads-socket2"' in out[0]
    assert out[1] == [{"managed_loads": {"ac": "switch.klima_salon"}}]


def test_guard_card_starts_empty():
    out = _node(_PAGE + """
      const p = page({}, states); p._renderPeakGuard();
      return [p._guardConfig(), els['hems-w5-content'].innerHTML];""")
    assert out[0] == {"enabled": True, "devices": []}
    assert "Brak odbiorników" in out[1]


_HEMS = """
      const card = (id, cls) => ({ id, classList: { contains: c => cls.split(' ').includes(c), toggle() {}, add() {}, remove() {} } });
"""


def test_hems_tab_reads_the_chosen_loads():
    out = _node(_PAGE + f"""
      const read = s => {{
        const seen = [];
        const p = page(s, states);
        p._activeTab = 'hems';
        p._s = e => {{ seen.push(e); return states[e] ? states[e].state : null; }};
        p._fm = p._shN = p._rceN = () => null; p._pw = v => `${{v}} W`;
        p._getTariffInfo = () => ({{ zoneName: 'x', price: 1 }});
        p._calcHEMSScore = () => {{}};
        const el = {{ style: {{}}, classList: {{ toggle() {{}}, add() {{}}, remove() {{}}, contains: () => false }},
                     closest: () => null, querySelectorAll: () => [] }};
        p.shadowRoot = {{ getElementById: () => el, querySelectorAll: () => [], querySelector: () => null }};
        p._updateHEMSArbitrage();
        return [seen.filter(e => /^(switch|input_boolean)\\./.test(e)), p.texts['hac-vb-blr']];
      }};
      return [read({OWN}), read({{}})];""")
    (seen, boiler), (seen_none, boiler_none) = out
    assert set(seen) == {"input_boolean.grzalka", "switch.klima_salon", "switch.warsztat"}
    assert boiler == "✅ ON"
    assert (seen_none, boiler_none) == ([], "OFF")


def test_hidden_cards_are_not_counted():
    out = _node("""
      const card = cls => ({ classList: { contains: c => cls.split(' ').includes(c) } });
      const p = make({managed_loads: {ac: 'switch.x'}});
      return ['hems-auto-card', 'hems-auto-card needs-boiler', 'hems-auto-card needs-ac',
              'hems-auto-card needs-battery needs-loads'].map(c => p._cardHidden(card(c)));""")
    assert out == [False, True, False, False]
    out = _node("""
      const card = cls => ({ classList: { contains: c => cls.split(' ').includes(c) } });
      const p = make({has_battery: false, managed_loads: {ac: 'switch.x'}});
      return p._cardHidden(card('hems-auto-card needs-battery needs-loads'));""")
    assert out is True


@pytest.mark.parametrize("chosen", [c for n in range(4) for c in itertools.combinations(ROLES, n)])
def test_the_autopilot_list_follows_the_backend(chosen):
    """The panel hides exactly the actions the backend refuses (managed_loads.action_available)."""
    boiler = "{entity: 'switch.b'}" if "boiler" in chosen else "{}"
    others = ", ".join(f"{r}: 'switch.{r}'" for r in chosen if r != "boiler")
    everything, shown = _node(f"""
      const p = make({{boiler_surplus: {boiler}, managed_loads: {{{others}}}}});
      return [p._allActionDefs().actions.map(a => a.id), p._getActionDefs().actions.map(a => a.id)];""")
    loads = dict.fromkeys(chosen, "switch.x")
    assert shown == [a for a in everything if ml.action_available(a, loads)]
