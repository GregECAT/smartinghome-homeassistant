"""Heat pumps as Home Assistant shows them: registry rows and states (no real serial numbers)."""
from __future__ import annotations


def row(entity_id, name, platform, unit="", device_class="", device="pump", unique="", key="", disabled=False,
        options=(), device_text="", entry="e1"):
    return {
        "entity_id": entity_id, "name": name, "platform": platform, "unique_id": unique, "translation_key": key,
        "unit": unit, "device_class": device_class, "device_id": device, "config_entry_id": entry,
        "device_text": device_text, "disabled": disabled, "options": list(options),
    }


def tech_tile(tile, name, entity, kind="widget_temperature_widget2", unit="°C", device_class="temperature", domain="sensor"):
    """TECH eModul (ST-53xx controllers: Kołton and other Polish pumps)."""
    return row(f"{domain}.tech_{entity}", name, "tech", unit, device_class, unique=f"udid_{tile}_tile_{kind}",
               device_text="TechControllers Kołton: ST-5305")


def _temp(tile, name, entity):
    # every temperature tile comes twice: the reading and a "running" flag of the tile
    return [tech_tile(tile, f"{name} Current Temperature", f"{entity}_current_temperature"),
            tech_tile(tile, name, entity, "status", "", "running", "binary_sensor")]


def _flag(tile, name, entity, kind="binary_sensor"):
    return tech_tile(tile, name, entity, kind, "", "", "binary_sensor")


def _menu(menu, name, entity, domain, options=(), disabled=False):
    return row(f"{domain}.tech_{entity}", name, "tech", unique=f"udid_menu_MU_{menu}", options=options,
               disabled=disabled, device_text="TechControllers Kołton: ST-5305")


TECH = [
    _flag(1007, "Sprężarka", "sprezarka"),
    _flag(1008, "Zawór EVI", "zawor_evi"),
    _flag(1009, "Zawór odwracający", "zawor_odwracajacy"),
    _flag(1011, "Grzałka CWU", "grzalka_cwu"),
    _flag(1016, "Grzałka karteru", "grzalka_karteru"),
    tech_tile(1014, "Pompa górnego źródła", "pompa_gornego_zrodla", "status", "", "running", "binary_sensor"),
    tech_tile(1014, "Pompa górnego źródła", "pompa_gornego_zrodla", "widget_pump_widget2", "%", ""),
    tech_tile(1006, "Wentylator", "wentylator", "widget_pump_widget2", "%", ""),
    tech_tile(1013, "Zawór bufor - CWU", "zawor_bufor_cwu", "text", "", ""),
    *_temp(2225, "Średnia temp. zewn.", "srednia_temp_zewn"),
    *_temp(1022, "Temperatura gazu sprężonego", "temperatura_gazu_sprezonego"),
    *_temp(1026, "Temperatura dodatkowa", "temperatura_dodatkowa"),
    *_temp(1020, "Temperatura C.W.U.", "temperatura_c_w_u"),
    *_temp(1021, "Temperatura zewnętrzna", "temperatura_zewnetrzna"),
    *_temp(1023, "Temperatura bufora górna", "temperatura_bufora_gorna"),
    *_temp(1024, "Temperatura bufora dolna", "temperatura_bufora_dolna"),
    *_temp(1027, "Temperatura powrotu górnego źródła", "temperatura_powrotu_gornego_zrodla"),
    *_temp(1028, "Temperatura zasilania górnego źródła", "temperatura_zasilania_gornego_zrodla"),
    tech_tile(1096, "Przepływ", "przeplyw", unit="L/h", device_class="volume_flow_rate"),
    tech_tile(1521, "Zadana aktualna bufora Temperatura", "zadana_aktualna_bufora_temperatura", "temperature"),
    tech_tile(1562, "Moc elektryczna", "moc_elektryczna", unit="kW", device_class="power"),
    tech_tile(1575, "Moc grzewcza", "moc_grzewcza", unit="kW", device_class="power"),
    tech_tile(1590, "COP", "cop", unit="", device_class=""),
    tech_tile(1666, "Czas pracy sprężarki", "czas_pracy_sprezarki", unit="min", device_class="duration"),
    tech_tile(1668, "Czas postoju sprężarki", "czas_postoju_sprezarki", unit="min", device_class="duration"),
    tech_tile(2310, "Model pompy ciepła", "model_pompy_ciepla", "text", "", ""),
    tech_tile(2455, "Temperatura załączania ogrzewania CO Temperatura", "temperatura_zalaczania_ogrzewania_co_temperatura", "temperature"),
    tech_tile(12017, "Grzałka bufora", "grzalka_bufora", unit="", device_class=""),
    _flag(1075, "Dezynfekcja", "dezynfekcja", "widget_flag_widget1"),
    _flag(12020, "Blokada presostatu", "blokada_presostatu", "widget_flag_widget1"),
    _flag(12049, "Blokada pracy", "blokada_pracy", "widget_flag_widget1"),
    _flag(12053, "Brak przepływu", "brak_przeplywu", "widget_flag_widget1"),
    _flag(12054, "Styk SG", "styk_sg", "widget_flag_widget1"),
    _flag(12037, "Histereza bufora", "histereza_bufora", "widget_flag_widget1"),
    _menu(1052, "Ustawienia CWU - Temp. zadana CWU", "ustawienia_cwu_temp_zadana_cwu", "number"),
    _menu(1053, "Ustawienia CWU - Histereza CWU", "ustawienia_cwu_histereza_cwu", "number"),
    _menu(1599, "Ustawienia chłodzenia - Temperatura zadana - stała", "ustawienia_chlodzenia_temperatura_zadana_stala", "number"),
    _menu(1054, "Ustawienia ogrzewania - Temperatura zadana - stała", "ustawienia_ogrzewania_temperatura_zadana_stala", "number"),
    _menu(1646, "Ustawienia ogrzewania - Temp. zewnętrzna wyłączenia ogrzewania", "ustawienia_ogrzewania_temp_zewnetrzna_wylaczenia", "number"),
    _menu(2315, "Ustawienia chłodzenia - Tryb regulacji temperatury zadanej bufora", "ustawienia_chlodzenia_tryb_regulacji", "select", ("Stała", "Krzywa")),
    _menu(2312, "Ustawienia ogrzewania - Tryb regulacji temperatury zadanej bufora", "ustawienia_ogrzewania_tryb_regulacji", "select", ("Stała", "Krzywa")),
    _menu(2311, "Praca", "praca", "switch"),
    _menu("30106_option_128", "CWU", "cwu", "switch"),
    _menu("30106_option_3645", "Ogrzewanie", "ogrzewanie", "switch"),
    _menu(1049, "Ustawienia CWU - Priorytet CWU", "ustawienia_cwu_priorytet_cwu", "switch"),
    _menu(10000, "Ustawienia fabryczne", "ustawienia_fabryczne", "button", disabled=True),
    # look-alikes: names close to a role, another meaning
    _flag(1010, "Rozmrażanie tacy ociekowej", "rozmrazanie_tacy_ociekowej"),
    _flag(1015, "Zawór grzania", "zawor_grzania"),
    _flag(1681, "Blokada wentylatora", "blokada_wentylatora"),
    _flag(12019, "Minimalny czas postoju sprężarki", "minimalny_czas_postoju_sprezarki", "widget_flag_widget1"),
    _flag(12041, "Harmonogram CWU", "harmonogram_cwu", "widget_flag_widget1"),
    _flag(12043, "Temp. zewnętrzna wyłączenia ogrzewania", "temp_zewnetrzna_wylaczenia_ogrzewania", "widget_flag_widget1"),
    _flag(12046, "Wybieg pompy górnego źródła", "wybieg_pompy_gornego_zrodla", "widget_flag_widget1"),
    _flag(12048, "Wybieg wentylatora", "wybieg_wentylatora", "widget_flag_widget1"),
    *_temp(1025, "Temp. skraplacza", "temp_skraplacza"),
    *_temp(1538, "Delta górnego źródła", "delta_gornego_zrodla"),
    *_temp(1546, "Temperatura ssania", "temperatura_ssania"),
    tech_tile(2209, "Stopniominuty do załączenia grzałki CWU", "stopniominuty_do_zalaczenia_grzalki_cwu", unit="", device_class=""),
    tech_tile(2223, "Stopniominuty do załączenia grzałki bufora", "stopniominuty_do_zalaczenia_grzalki_bufora", unit="", device_class=""),
    tech_tile(2270, "Zadane otwarcie zaworu", "zadane_otwarcie_zaworu", "widget_pump_widget2", "%", ""),
    tech_tile(1552, "Otwarcie zaworu", "otwarcie_zaworu", "widget_pump_widget2", "%", ""),
    _menu(1601, "Ustawienia chłodzenia - Min. temp. zasilania", "ustawienia_chlodzenia_min_temp_zasilania", "number"),
    _menu(1076, "Harmonogram CWU - Aktywacja harmonogramu CWU", "harmonogram_cwu_aktywacja", "switch", disabled=True),
]

# energy counters the owner made from the pump's power (Home Assistant helpers on the pump's device)
TECH_HELPERS = [
    row("sensor.pompa_energia_elektryczna", "Pompa ciepła energia elektryczna", "integration", "kWh", "energy", entry="h1"),
    row("sensor.pompa_cieplo_wytworzone", "Pompa ciepła ciepło wytworzone", "integration", "kWh", "energy", entry="h2"),
]


def english(platform="aquarea_like", device_text="Panasonic Aquarea heat pump"):
    """An air-to-water pump of another maker, as most English integrations name things."""
    def e(entity, name, unit="", device_class=""):
        return row(entity, name, platform, unit, device_class, device="a2w", device_text=device_text, entry="e2")
    return [
        e("sensor.hp_outdoor_temperature", "Outdoor temperature", "°C", "temperature"),
        e("sensor.hp_dhw_temperature", "DHW tank temperature", "°C", "temperature"),
        e("sensor.hp_dhw_target_temperature", "DHW target temperature", "°C", "temperature"),
        e("sensor.hp_water_outlet", "Main outlet temperature", "°C", "temperature"),
        e("sensor.hp_water_inlet", "Main inlet temperature", "°C", "temperature"),
        e("sensor.hp_compressor_frequency", "Compressor frequency", "Hz", "frequency"),
        e("sensor.hp_heat_power_consumption", "Power consumption", "W", "power"),
        e("sensor.hp_heat_power_production", "Heat power production", "W", "power"),
        e("binary_sensor.hp_defrost", "Defrosting state", "", ""),
        e("climate.hp_zone_1", "Zone 1", "", ""),
        e("water_heater.hp_tank", "Hot water tank", "", ""),
    ]


def air_conditioner():
    """A split unit also has a compressor and an outdoor temperature — it heats no water."""
    def e(entity, name, unit="", device_class=""):
        return row(entity, name, "daikin", unit, device_class, device="ac", device_text="Daikin split heat pump", entry="e3")
    return [
        e("sensor.ac_outside_temperature", "Outside temperature", "°C", "temperature"),
        e("sensor.ac_inside_temperature", "Inside temperature", "°C", "temperature"),
        e("sensor.ac_compressor_frequency", "Compressor frequency", "Hz", "frequency"),
        e("sensor.ac_energy_consumption", "Energy consumption", "kWh", "energy"),
        e("climate.ac", "Living room", "", ""),
    ]


def wood_boiler_room():
    """Probes of a boiler room without a heat pump."""
    def e(entity, name):
        return row(entity, name, "shelly", "°C", "temperature", device="box", device_text="Shelly", entry="e4")
    return [e("sensor.box_bufor_gora", "Bufor góra"), e("sensor.box_cwu", "CWU"), e("sensor.box_zasilanie", "Zasilanie CO")]
