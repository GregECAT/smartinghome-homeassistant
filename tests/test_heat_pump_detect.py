"""Finding a heat pump among Home Assistant's entities (heat_pump_detect.py)."""
from __future__ import annotations

import pytest
from ha_stub_import import load
from heat_pump_house import TECH, TECH_HELPERS, air_conditioner, english, row, wood_boiler_room

hd, = load("smartinghome_hp_detect", "heat_pump_detect")

KOLTON = {
    "outdoor": "sensor.tech_temperatura_zewnetrzna_current_temperature",
    "dhw": "sensor.tech_temperatura_c_w_u_current_temperature",
    "buffer_top": "sensor.tech_temperatura_bufora_gorna_current_temperature",
    "buffer_bottom": "sensor.tech_temperatura_bufora_dolna_current_temperature",
    "supply": "sensor.tech_temperatura_zasilania_gornego_zrodla_current_temperature",
    "return": "sensor.tech_temperatura_powrotu_gornego_zrodla_current_temperature",
    "flow": "sensor.tech_przeplyw",
    "power_el": "sensor.tech_moc_elektryczna",
    "power_heat": "sensor.tech_moc_grzewcza",
    "cop": "sensor.tech_cop",
    "compressor": "binary_sensor.tech_sprezarka",
    "defrost": "binary_sensor.tech_zawor_odwracajacy",
    "fan": "sensor.tech_wentylator",
    "circ_pump": "sensor.tech_pompa_gornego_zrodla",
    "valve": "sensor.tech_zawor_bufor_cwu",
    "heater_dhw": "binary_sensor.tech_grzalka_cwu",
    "heater_buffer": "sensor.tech_grzalka_bufora",
    "disinfection": "binary_sensor.tech_dezynfekcja",
    "blocked": "binary_sensor.tech_blokada_pracy",
    "sg_contact": "binary_sensor.tech_styk_sg",
    "heating_target": "sensor.tech_zadana_aktualna_bufora_temperatura",
    "model": "sensor.tech_model_pompy_ciepla",
    "set_power": "switch.tech_praca",
    "set_dhw_on": "switch.tech_cwu",
    "set_heating_on": "switch.tech_ogrzewanie",
    "set_dhw_priority": "switch.tech_ustawienia_cwu_priorytet_cwu",
    "set_dhw_temp": "number.tech_ustawienia_cwu_temp_zadana_cwu",
    "set_dhw_hyst": "number.tech_ustawienia_cwu_histereza_cwu",
    "set_heating_temp": "number.tech_ustawienia_ogrzewania_temperatura_zadana_stala",
    "set_heating_mode": "select.tech_ustawienia_ogrzewania_tryb_regulacji",
    "set_heating_off_above": "number.tech_ustawienia_ogrzewania_temp_zewnetrzna_wylaczenia",
}


def test_a_polish_controller_is_mapped_completely():
    found = hd.detect(TECH)
    assert found is not None
    assert {r: e for r, e in found["entities"].items() if e} == KOLTON
    assert found["faults"] == ["binary_sensor.tech_blokada_presostatu", "binary_sensor.tech_brak_przeplywu"]
    assert found["platform"] == "tech"


def test_the_order_of_the_registry_does_not_matter():
    assert hd.detect(list(reversed(TECH)))["entities"] == hd.detect(TECH)["entities"]


def test_a_pump_with_english_names():
    e = hd.detect(english())["entities"]
    assert e["outdoor"] == "sensor.hp_outdoor_temperature"
    assert e["dhw"] == "sensor.hp_dhw_temperature"
    assert e["supply"] == "sensor.hp_water_outlet" and e["return"] == "sensor.hp_water_inlet"
    assert e["compressor"] == "sensor.hp_compressor_frequency"
    assert e["power_el"] == "sensor.hp_heat_power_consumption"
    assert e["power_heat"] == "sensor.hp_heat_power_production"
    assert e["defrost"] == "binary_sensor.hp_defrost"
    assert e["set_heating_temp"] == "climate.hp_zone_1"
    assert e["set_dhw_temp"] == "water_heater.hp_tank"


@pytest.mark.parametrize("rows", [[], air_conditioner(), wood_boiler_room(), [*air_conditioner(), *wood_boiler_room()]])
def test_other_devices_are_not_a_heat_pump(rows):
    assert hd.detect(rows) is None


def test_the_pump_is_found_among_other_devices():
    found = hd.detect([*wood_boiler_room(), *air_conditioner(), *TECH])
    assert found["platform"] == "tech"
    assert all("tech_" in e for e in found["entities"].values() if e)


def test_our_own_sensors_and_disabled_ones_are_left_out():
    own = row("sensor.smarting_home_heat_pump_cop", "COP", "smartinghome", device="pump")
    rows = [{**r, "disabled": r["entity_id"] == "sensor.tech_cop" or r["disabled"]} for r in TECH]
    assert hd.detect([own, *rows])["entities"]["cop"] == ""


def test_an_external_sub_meter_is_offered_not_assumed():
    """A meter in front of the pump measures everything it takes, heaters included — the owner confirms it."""
    sub = [row("sensor.podlicznik_pompa_ciepla_energia", "Podlicznik pompa ciepła Energia", "shelly", "kWh", "energy",
               device="m1", entry="e9"),
           row("sensor.podlicznik_pompa_ciepla_moc", "Podlicznik pompa ciepła Moc", "shelly", "W", "power",
               device="m1", entry="e9")]
    found = hd.detect([*TECH, *sub])
    assert found["entities"]["meter_energy"] == ""
    assert found["candidates"]["meter_energy"] == ["sensor.podlicznik_pompa_ciepla_energia"]
    assert found["candidates"]["meter_power"] == ["sensor.podlicznik_pompa_ciepla_moc"]


def test_energy_helpers_on_the_pumps_device_belong_to_the_pump():
    e = hd.detect([*TECH, *TECH_HELPERS])["entities"]
    assert e["energy_el"] == "sensor.pompa_energia_elektryczna"
    assert e["energy_heat"] == "sensor.pompa_cieplo_wytworzone"


def test_a_factory_reset_is_never_offered():
    rows = [{**r, "disabled": False} for r in TECH]
    found = hd.detect(rows)
    assert not any(e.startswith("button.") for e in [*found["entities"].values(), *found["faults"]])
