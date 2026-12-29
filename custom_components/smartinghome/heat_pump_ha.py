# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""Heat pump: the Home Assistant side (logic in heat_pump.py, finding the pump in heat_pump_detect.py).

- one manager per Home Assistant, started from __init__.py; settings key "heat_pump" (changes apply live),
- the pump is found by itself among the entities of any integration (TECH eModul, Panasonic, Daikin…);
  the owner can point at other entities in the settings — only the differences are saved,
- its own loop (every 30 s): readings → state, COP, the daily book (kWh, zł, starts), alarms,
- control is off until the administrator allows it. The panel's buttons then change the pump's own
  settings; the automatic work (PRO) moves only two set-points, hot water and heating water, and puts
  the household's values back when it is switched off. It never stops the compressor,
- a set-point changed by somebody at the pump is taken as the household's new wish and left alone for a while,
- the "Pompa ciepła" sidebar panel (frontend/heat_pump.js), only where there is a pump;
  WebSocket smartinghome/heat_pump/status, …/save, …/command.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.util import dt as dt_util

from . import breakers
from . import heat_pump as hp
from . import heat_pump_detect as hd
from .const import DOMAIN, FEATURE_ADVANCED_ALERTS, FEATURE_HEAT_PUMP_AUTO, MANUFACTURER, SENSOR_PV_POWER, VERSION
from .meter_house import site_defaults
from .meter_ws import meter_settings

_LOGGER = logging.getLogger(__name__)

SETTINGS_KEY = "heat_pump"
_KEY = "_heat_pump"
_PLATFORMS_KEY = "_heat_pump_platforms"
_VIA_DEVICE_ID = "via_device_id" in getattr(DeviceInfo, "__optional_keys__", frozenset())   # see heating_ha.py
SIGNAL_UPDATE = f"{DOMAIN}_heat_pump_update"
TICK = timedelta(seconds=30)
SETTINGS_TTL_S = 60
DETECT_EVERY_S = 600
SAVE_EVERY_S = 600
LOG_LEN = 80
SOURCE = "Pompa ciepła"
DHW_NOW_MAX = timedelta(hours=3)

PANEL_URL = f"{DOMAIN}-pompa-ciepla"
PANEL_TITLE = "Pompa ciepła"
PANEL_ICON = "mdi:heat-pump"
PANEL_FILENAME = "heat_pump.js"
PANEL_ELEMENT = "smartinghome-heat-pump-panel"

# channel of the automatic work → what the log calls it
_CHANNELS = {"dhw": "ciepła woda", "heat": "ogrzewanie"}
_TEMPERATURES = ("set_dhw_temp", "set_heating_temp", "set_heating_shift")


def _fits(role: str) -> dict[str, Any]:
    """Which entities the settings offer for a role."""
    if role == "meter_energy":
        return {"domains": ["sensor"], "units": list(hd.ENERGY)}
    if role == "meter_power":
        return {"domains": ["sensor"], "units": list(hd.POWER)}
    rule = hd.RULES[role]
    return {"domains": list(rule.domains), "units": list(rule.units) if rule.units is not None else None}


class HeatPumpManager:
    def __init__(self, hass: HomeAssistant) -> None:
        from homeassistant.helpers.storage import Store

        self._init(hass)
        self._store = Store(hass, 1, f"{DOMAIN}.heat_pump")

    def _init(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Any = None
        self.cfg: dict[str, Any] = hp.settings(None)
        self.raw: dict[str, Any] = {}                    # settings as saved
        self.meter: dict[str, Any] = {}
        self.ncfg: dict[str, Any] = {}
        self.detected: dict[str, Any] | None = None
        self.names: dict[str, str] = {}
        self.book = hp.DayLog()
        self.compressor = hp.CompressorCheck()
        self.valve = hp.ValveCheck()
        self.writer = hp.Writer()
        self.pv_boost = hp.PvBoost(2500, 15)
        self.snapshot: dict[str, Any] = {}
        self.log: deque[dict[str, Any]] = deque(maxlen=LOG_LEN)
        self.base: dict[str, float | None] = {"dhw": None, "heat": None}   # what the household has set
        self.base_role: str = ""                          # which entity the heating base belongs to
        self.hold: dict[str, datetime] = {}               # a change by hand: leave the channel alone until
        self.dhw_now: datetime | None = None              # "heat the water now" lasts at most until
        self.boosted: float | None = None                 # its high temperature, which may still be in the pump
        self._seen: datetime | None = None                # the last moment with readings
        self._dhw_cold: datetime | None = None
        self._notified: dict[str, Any] = {}
        self._settings_ts = self._detect_ts = 0.0
        self._last_save = time.monotonic()
        self._panel = False
        self._added: set[tuple[str, str]] = set()
        self._unsubs: list[Any] = []
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return self.cfg["enabled"] and (self.detected is not None or bool(self.raw.get("show"))
                                        or any(self.cfg["entities"].values()))

    # ── the parts of Home Assistant ──────────────────────────────────────────
    def _now(self) -> datetime:
        return dt_util.now().replace(tzinfo=None)

    def _rows(self) -> list[dict[str, Any]]:
        devices = dr.async_get(self.hass).devices
        rows = []
        for e in er.async_get(self.hass).entities.values():
            device = devices.get(e.device_id) if e.device_id else None
            rows.append({
                "entity_id": e.entity_id, "name": e.name or e.original_name or "", "platform": e.platform,
                "unique_id": e.unique_id, "translation_key": e.translation_key or "",
                "unit": e.unit_of_measurement or "", "device_class": e.device_class or e.original_device_class or "",
                "device_id": e.device_id, "config_entry_id": e.config_entry_id, "disabled": bool(e.disabled_by),
                "device_text": " ".join(str(x) for x in (device.name_by_user, device.name, device.manufacturer, device.model)
                                        if x) if device else "",
            })
        return rows

    async def _read_settings(self) -> dict[str, Any]:
        from .settings_io import read_async

        return await read_async(self.hass)

    async def _write_settings(self, stored: dict[str, Any]) -> None:
        from .settings_io import write_async

        await write_async(self.hass, {SETTINGS_KEY: stored})

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        if data.get("entity_id"):
            breakers.allowed(self.hass, data["entity_id"])  # ValueError for the main breaker of the house
        await self.hass.services.async_call(domain, service, data, blocking=True)

    def _solar(self) -> tuple[float | None, float | None]:
        """(PV power, PV going to the grid); None — there is no inverter / nothing measures the grid."""
        for data in self.hass.data.get(DOMAIN, {}).values():
            coord = data.get("coordinator") if isinstance(data, dict) else None
            values = getattr(coord, "data", None)
            if not isinstance(values, dict):
                continue
            pv = hp._num(values.get(SENSOR_PV_POWER))
            if pv is None:
                return None, None
            export = hp._num(values.get("grid_export_power")) if values.get("grid_metered") else None
            return pv, None if export is None else min(export, pv)     # a battery sold to the grid is not sun
        return None, None

    def has(self, feature: str) -> bool:
        for data in self.hass.data.get(DOMAIN, {}).values():
            lic = data.get("license_manager") if isinstance(data, dict) else None
            if lic is not None:
                return bool(lic.has_feature(feature))
        return False

    # ── lifecycle ────────────────────────────────────────────────────────────
    async def async_start(self) -> None:
        from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
        from homeassistant.helpers.event import async_track_time_interval

        self._restore(await self._store.async_load())
        await self.async_reload_settings(force=True)
        self._unsubs.append(async_track_time_interval(self.hass, self._timer, TICK))

        async def _final(_event: Any) -> None:
            self._unsubs.remove(final)
            await self._save()

        final = self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_FINAL_WRITE, _final)
        self._unsubs.append(final)

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._save()

    def _restore(self, raw: Any) -> None:
        if not isinstance(raw, dict):
            return
        self.book = hp.DayLog(raw.get("book"))
        self.compressor = hp.CompressorCheck(raw.get("compressor"))
        self.writer = hp.Writer(raw.get("writer"))
        base = raw.get("base") if isinstance(raw.get("base"), dict) else {}
        self.base = {k: hp._num(base.get(k)) for k in _CHANNELS}
        self.base_role = str(raw.get("base_role") or "")
        self.hold = {k: t for k, v in (raw.get("hold") or {}).items() if k in _CHANNELS and (t := hp._parse(v))}
        self.dhw_now = hp._parse(raw.get("dhw_now"))
        self.boosted = hp._num(raw.get("boosted"))
        self.log.extend(e for e in raw.get("log") or [] if isinstance(e, dict))

    def _data(self) -> dict[str, Any]:
        return {"book": self.book.dump(), "compressor": self.compressor.dump(), "writer": self.writer.dump(),
                "base": self.base, "base_role": self.base_role,
                "hold": {k: t.isoformat() for k, t in self.hold.items()},
                "dhw_now": self.dhw_now.isoformat() if self.dhw_now else None, "boosted": self.boosted,
                "log": list(self.log)}

    async def _save(self) -> None:
        try:
            await self._store.async_save(self._data())
            self._last_save = time.monotonic()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Heat pump: saving state failed: %s", err)

    # ── settings ─────────────────────────────────────────────────────────────
    def _detect(self) -> None:
        self._detect_ts = time.monotonic()
        try:
            rows = self._rows()
            self.detected = hd.detect(rows)
            self.names = {r["entity_id"]: r["name"] for r in rows if r["name"]}
        except Exception as err:  # noqa: BLE001 — another integration's odd entity must not stop the module
            _LOGGER.warning("Heat pump: looking for a pump failed: %s", err)

    def _entry_data(self) -> dict[str, Any]:
        entries = self.hass.config_entries.async_entries(DOMAIN)
        return dict(entries[0].data) if entries else {}

    async def async_reload_settings(self, force: bool = False) -> None:
        if not force and time.monotonic() - self._settings_ts < SETTINGS_TTL_S:
            return
        try:
            settings = await self._read_settings()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Heat pump: settings read failed: %s", err)
            return
        self._settings_ts = time.monotonic()
        self.meter = meter_settings(settings, site_defaults(self._entry_data()))
        self.ncfg = settings.get("notification_config") or {}
        if force or time.monotonic() - self._detect_ts > DETECT_EVERY_S:
            self._detect()
        await self._apply(settings.get(SETTINGS_KEY))

    async def _apply(self, raw: dict[str, Any] | None) -> None:
        self.raw = raw if isinstance(raw, dict) else {}
        cfg = hp.settings(self.raw)
        found = (self.detected or {}).get("entities") or {}
        cfg["entities"] = {role: cfg["entities"].get(role, found.get(role, "")) for role in hp.ROLES}
        if not isinstance(self.raw.get("faults"), list):
            cfg["faults"] = list((self.detected or {}).get("faults") or [])
        self.cfg = cfg
        self.book.factor = cfg["energy_factor"]
        ctl = cfg["control"]
        self.pv_boost.hold = timedelta(minutes=ctl["pv_hold"])
        if self.enabled:
            await self._show_panel()
            self.ensure_entities()
        else:
            self._hide_panel()
            self.snapshot = {}

    async def async_save(self, updates: dict[str, Any]) -> None:
        """Partial update of settings "heat_pump"; entities equal to the detected ones are not stored."""
        merged = {**self.raw, **updates}
        if isinstance(updates.get("control"), dict):
            merged["control"] = {**(self.raw.get("control") or {}), **updates["control"]}
        found = (self.detected or {}).get("entities") or {}
        if isinstance(merged.get("entities"), dict):
            merged["entities"] = {r: str(e or "") for r, e in merged["entities"].items()
                                  if r in hp.ROLES and str(e or "") != found.get(r, "")}
        await self._write_settings(merged)
        self._settings_ts = time.monotonic()
        await self._apply(merged)

    # ── loop ─────────────────────────────────────────────────────────────────
    async def _timer(self, _now: Any = None) -> None:
        try:
            await self.async_tick()
        except Exception:  # noqa: BLE001 — one bad reading must not stop the loop
            _LOGGER.exception("Heat pump: tick failed")

    async def async_tick(self) -> None:
        if self._lock.locked():
            return
        async with self._lock:
            await self.async_reload_settings()
            if not self.enabled:
                return
            await self._run()
            if time.monotonic() - self._last_save > SAVE_EVERY_S:
                await self._save()

    def _read(self) -> tuple[dict[str, Any], dict[str, dict[str, Any]], list[str]]:
        """(readings, controls, active faults) from the states of Home Assistant."""
        r: dict[str, Any] = {}
        controls: dict[str, dict[str, Any]] = {}
        for role, entity_id in self.cfg["entities"].items():
            st = self.hass.states.get(entity_id) if entity_id else None
            if st is None:
                continue
            if role in hd.CONTROLS:
                ctl = hp.control_of(entity_id, st.state, st.attributes)
                if ctl:
                    controls[role] = ctl
                    r[role] = ctl["value"]
            else:
                r[role] = hp.reading(role, st.state, st.attributes.get("unit_of_measurement") or "")
        faults = []
        for entity_id in self.cfg["faults"]:
            st = self.hass.states.get(entity_id)
            if st is not None and st.state == "on":
                faults.append(self.names.get(entity_id) or st.attributes.get("friendly_name") or entity_id)
        return r, controls, faults

    async def _run(self) -> None:
        now = self._now()
        r, controls, faults = self._read()
        r = self.compressor.read(r)
        if "valve" in r:
            r["valve"] = self.valve.read(now, r)
        state = hp.state_of(r, faults)
        if state["key"] != "nodata":
            self._seen = now
        price = hp.tariff_now(self.meter, now)
        pv_w, export_w = self._solar()
        self.book.tick(now, r, price=price["price"], pv_w=pv_w)
        boosting = self.pv_boost.on
        # without a grid meter nobody knows what the house uses: the sun counts only when it gives more than it could
        ctl, metered = self.cfg["control"], export_w is not None
        self.pv_boost.start_w = ctl["pv_w"] if metered else ctl["pv_alone"]
        surplus = export_w + ((r.get("power_el") or 0.0) if boosting else 0.0) if metered else pv_w
        boost = self.pv_boost.update(now, surplus)

        auto = self.cfg["control"]["mode"] == "auto" and self.cfg["control"]["allow"]
        locked = auto and not self.has(FEATURE_HEAT_PUMP_AUTO)
        auto = auto and not locked
        role, note = hp.heat_channel(controls)
        channels = {"dhw": "set_dhw_temp" if "set_dhw_temp" in controls else None, "heat": role}
        if self.base_role and role and role != self.base_role:
            self.base["heat"] = None                      # the pump was switched to another way of heating
            self.writer.forget("heat")
        plan = None
        if state["key"] not in ("nodata", "off", "blocked", "fault"):
            plan = await self._control(now, r, controls, channels, price["zone"], boost, auto)
        elif state["key"] == "off" and (self.dhw_now or self.boosted is not None):
            await self._withdraw(now, controls, channels)
        elif state["key"] == "off" and auto:
            for ch in _CHANNELS:                          # nothing is sent, but the last choice must be known later
                self._follow(now, ch, controls, channels, auto)

        day = self.book.day(now.date())
        alarms = self._alarms(now, r, faults, state, day)
        self.snapshot = {
            "state": state, "r": r, "controls": controls, "faults": faults, "cop": hp.cop_now(r),
            "price": price, "solar": {"pv_w": pv_w, "export_w": export_w},
            "mode": "auto" if auto else "off", "locked": locked, "plan": plan, "heat_note": note,
            "base": dict(self.base), "hold": {k: t.isoformat() for k, t in self.hold.items()},
            "dhw_now": self.dhw_now.isoformat() if self.dhw_now else None,
            "today": {k: v for k, v in day.items() if k != "h"}, "source": self.book.source,
            "total_el": round(self.book.total_el, 3), "total_heat": round(self.book.total_heat, 3),
            "alarms": [{"id": a.id, "level": a.level, "title": a.title, "message": a.message, "action": a.action}
                       for a in alarms],
            "updated": now.isoformat(timespec="seconds"),
        }
        self._publish()
        await self._notify(alarms, state["key"] == "nodata")

    def _publish(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    # ── automatic work ───────────────────────────────────────────────────────
    async def _control(self, now: datetime, r: dict[str, Any], controls: dict[str, Any], channels: dict[str, str | None],
                       zone: str, boost: bool, auto: bool) -> dict[str, Any] | None:
        boost_c = self.cfg["control"]["dhw_boost"]
        if self.dhw_now and r.get("set_dhw_on") is False:
            self._end_boost("Grzanie wody jest wyłączone — koniec podgrzewania na żądanie")
        elif self.dhw_now and now >= self.dhw_now:
            self._end_boost("Koniec podgrzewania wody na żądanie (minął czas)")
        elif self.dhw_now and r.get("dhw") is not None and r["dhw"] >= boost_c - 1:
            self._end_boost("Woda podgrzana")
        if not auto and not self.dhw_now:
            await self._give_back(now, controls, channels)
            return None
        active = [c for c in _CHANNELS if auto or c == "dhw"]
        for ch in active:
            self._follow(now, ch, controls, channels, auto)
        if not auto and not self.dhw_now:
            await self._give_back(now, controls, channels)
            return None
        self.hold = {k: t for k, t in self.hold.items() if t > now}
        plan = hp.plan(now, self.cfg, self.base, r, zone=zone if auto else "normal", pv_boost=boost and auto,
                       dhw_now=self.dhw_now is not None)
        for ch in active:
            role = channels[ch]
            if not role:
                continue
            target, why = plan[ch], plan["reason"]
            if role == "set_heating_shift" and self.base["heat"] is not None:
                target = min(max(self.base["heat"] + plan["d_heat"], -hp.MAX_SHIFT), hp.MAX_SHIFT)
            if ch in self.hold and not (ch == "dhw" and self.dhw_now):
                target, why = self.base[ch], "Temperatura ustawiona ręcznie"    # only after heating on demand
            elif ch == "dhw" and r.get("set_dhw_on") is False:
                if self.boosted is None:
                    continue
                target, why = self.base[ch], "Temperatury ustawione przez domowników"
            await self._move(now, ch, controls[role], self.writer.step(now, ch, target, controls[role]), why)
        if not auto:
            await self._give_back(now, controls, {**channels, "dhw": None})
        return plan

    def _end_boost(self, text: str) -> None:
        self.dhw_now = None
        self.writer.hurry("dhw")
        self._say(text)

    def _follow(self, now: datetime, ch: str, controls: dict[str, Any], channels: dict[str, str | None], auto: bool) -> None:
        """What the household wants: the set-point found at the pump, and every change made there later."""
        role = channels[ch]
        value = controls[role]["value"] if role else None
        if value is None:
            return
        if self.base[ch] is None or self.writer.value(ch) is None:
            if self.base[ch] is None:
                self.base[ch] = value
                if ch == "heat":
                    self.base_role = role or ""
            self.writer.stands(now, ch, value)
        elif self.writer.by_hand(now, ch, value):
            self.base[ch] = value
            self.writer.stands(now, ch, value)
            text = f"Ktoś zmienił nastawę ({_CHANNELS[ch]}) na {value:g} °C"
            if ch == "dhw":
                self.boosted = None
                if self.dhw_now:
                    self.dhw_now = None
                    text += " — koniec podgrzewania na żądanie"
            if auto:
                self.hold[ch] = now + timedelta(hours=self.cfg["control"]["hold_h"])
                text += f" — automat zostawia ją do {self.hold[ch]:%H:%M}"
            self._say(text)
        elif ch == "dhw" and not self.dhw_now and self.writer.settled(ch) and self.writer.value(ch) != self.boosted:
            self.boosted = None

    async def _withdraw(self, now: datetime, controls: dict[str, Any], channels: dict[str, str | None]) -> None:
        """The pump was switched off during the heating on demand: its high temperature must not wait there."""
        if self.dhw_now:
            self._end_boost("Pompa jest wyłączona — koniec podgrzewania wody na żądanie")
        self._follow(now, "dhw", controls, channels, False)
        role = channels["dhw"]
        if self.boosted is not None and role:
            await self._move(now, "dhw", controls[role], self.writer.step(now, "dhw", self.base["dhw"], controls[role]),
                             "Temperatury ustawione przez domowników")

    async def _move(self, now: datetime, ch: str, ctl: dict[str, Any], value: float | None, why: str) -> None:
        if value is None:
            return
        before = ctl["value"]
        # counted as sent also when it fails: the next try comes after the usual pause, not every 30 s
        self.writer.sent(now, ch, value, before)
        if ch == "dhw" and self.dhw_now:
            self.boosted = value
        try:
            await self._call(*hp.call_for(ctl, value))
        except Exception as err:  # noqa: BLE001
            self._say(f"Nie udało się zmienić nastawy ({_CHANNELS[ch]}) na {value:g} °C: {err}")
            return
        ctl["value"] = value
        self._say(f"{_CHANNELS[ch].capitalize()}: {before:g} → {value:g} °C. {why}")

    async def _give_back(self, now: datetime, controls: dict[str, Any], channels: dict[str, str | None]) -> None:
        """The automatic work is over: the pump gets back what the household had set. Repeated until it is there."""
        for ch, role in channels.items():
            base = self.base[ch]
            if base is None or not role or (ch == "heat" and role != self.base_role):
                continue
            self.hold.pop(ch, None)
            ctl = controls[role]
            value, last, half = ctl["value"], self.writer.value(ch), (ctl.get("step") or 1.0) / 2
            if value is None:
                continue                                  # no connection now — try again in the next round
            if not self.writer.by_hand(now, ch, value):
                ours, there = last is not None and abs(last - base) < half, abs(value - base) < half
                if ours and not self.writer.settled(ch) and (there or self.writer.paused(now, ch)):
                    continue                              # on its way
                if ours and not there and self.writer.tries(ch) >= hp.WRITE_TRIES:
                    self._say(f"Pompa nie przyjęła nastawy {base:g} °C ({_CHANNELS[ch]}) — ustaw ją na sterowniku")
                elif not there or not (ours or last is None):
                    self.writer.sent(now, ch, base, value)
                    try:
                        await self._call(*hp.call_for(ctl, base))
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.warning("Heat pump: giving the set-point back failed: %s", err)
                        continue
                    self._say(f"{_CHANNELS[ch].capitalize()}: z powrotem {base:g} °C")
                    ctl["value"] = base
                    continue
            self.base[ch] = None
            self.writer.forget(ch)
            if ch == "dhw":
                self.boosted = None

    def _say(self, text: str) -> None:
        self.log.append({"t": self._now().isoformat(timespec="seconds"), "text": text})
        _LOGGER.info("Heat pump: %s", text)

    # ── alarms ───────────────────────────────────────────────────────────────
    def _alarms(self, now: datetime, r: dict[str, Any], faults: list[str], state: dict[str, str], day: dict[str, Any]) -> list[Any]:
        cold = r.get("dhw") is not None and r["dhw"] < self.cfg["control"]["dhw_min"] and not (
            hp.running(r) and r.get("valve") == "dhw")
        self._dhw_cold = (self._dhw_cold or now) if cold else None
        self._seen = self._seen or now
        return hp.alarms(r=r, faults=faults, day=day, cfg=self.cfg, starts_3h=self.book.starts_3h(now),
                         dhw_cold_min=(now - self._dhw_cold).total_seconds() / 60 if self._dhw_cold else 0,
                         nodata_min=(now - self._seen).total_seconds() / 60)

    async def _notify(self, alarms: list[Any], nodata: bool) -> None:
        active = {a.id: a for a in alarms}
        push = bool(self.ncfg.get("enabled")) and self.cfg["notify"]
        levels = self.ncfg.get("levels") or ["critical", "warning"]
        for key, alarm in active.items():
            if key in self._notified:
                continue
            self._notified[key] = alarm
            self._say(f"{alarm.title}. {alarm.message}")
            sent: list[str] = []
            if push and alarm.level in levels:
                sent = await self._deliver(self.ncfg, key=key, level=alarm.level, title=alarm.title,
                                           message=alarm.message + (f"\n→ {alarm.action}" if alarm.action else ""),
                                           email=alarm.level == "critical")
            if alarm.level == "critical" and "persistent" not in sent:
                await self._persistent(key, f"🔴 {alarm.title}", alarm.message)
        if nodata:
            return                                        # no readings: nobody knows whether the others are over
        for key in [k for k in self._notified if k not in active]:
            alarm = self._notified.pop(key)
            if push and alarm.level in levels:
                await self._deliver(self.ncfg, key=key, level="resolved",
                                    title=f"{alarm.title} — wróciło do normy", message="Problem ustąpił.")
            await self._persistent(key, None, None)

    async def _deliver(self, ncfg: dict[str, Any], **kw: Any) -> list[str]:
        from .notifier import async_deliver

        return await async_deliver(self.hass, ncfg, source=SOURCE, url=f"/{PANEL_URL}",
                                   advanced=self.has(FEATURE_ADVANCED_ALERTS), **kw)

    async def _persistent(self, key: str, title: str | None, message: str | None) -> None:
        data = {"notification_id": f"smartinghome_{key}"}
        try:
            if title is None:
                await self.hass.services.async_call("persistent_notification", "dismiss", data)
            else:
                await self.hass.services.async_call("persistent_notification", "create",
                                                    {**data, "title": title, "message": message})
        except Exception as err:  # noqa: BLE001
            _LOGGER.error("Heat pump: persistent notification failed: %s", err)

    # ── commands of the panel ────────────────────────────────────────────────
    async def async_command(self, action: str, msg: dict[str, Any], admin: bool) -> None:
        """ValueError — the command makes no sense now; PermissionError — only for the administrator."""
        async with self._lock:
            await self._command(action, msg, admin)
        await self.async_tick()
        await self._save()

    async def _command(self, action: str, msg: dict[str, Any], admin: bool) -> None:
        role = str(msg.get("role") or "")
        if not admin and not (action in ("dhw_now", "reading") or (action == "set" and role in _TEMPERATURES)):
            raise PermissionError("Bez uprawnień administratora zmienisz tylko temperatury i podgrzejesz wodę")
        if action in ("set", "dhw_now") and not self.cfg["control"]["allow"]:
            raise ValueError("Sterowanie pompą jest wyłączone. Włącza je administrator w ustawieniach panelu")
        now = self._now()
        if action == "set":
            await self._set(now, role, msg.get("value"))
        elif action == "dhw_now":
            if msg.get("on"):
                if "set_dhw_temp" not in self.snapshot.get("controls", {}):
                    raise ValueError("Pompa nie udostępnia nastawy ciepłej wody")
                if self.snapshot["r"].get("set_dhw_on") is False or self.snapshot["r"].get("set_power") is False:
                    raise ValueError("Najpierw włącz pompę i grzanie wody")
                self.dhw_now = now + DHW_NOW_MAX
                self.writer.hurry("dhw")
                self._say(f"Podgrzewanie wody do {self.cfg['control']['dhw_boost']:g} °C na żądanie")
            elif self.dhw_now:
                self._end_boost("Podgrzewanie wody na żądanie przerwane")
        elif action == "mode":
            mode = msg.get("mode")
            if mode not in ("off", "auto"):
                raise ValueError("nieznany tryb")
            if mode == "auto" and not self.cfg["control"]["allow"]:
                raise ValueError("Najpierw włącz sterowanie pompą w ustawieniach")
            if mode == "auto" and not self.has(FEATURE_HEAT_PUMP_AUTO):
                raise ValueError("Tryb automatyczny jest w licencji PRO")
            await self.async_save({"control": {"mode": mode}})
            self._say("Tryb automatyczny włączony" if mode == "auto" else "Tryb automatyczny wyłączony")
        elif action == "reading":
            kwh = hp._num(msg.get("kwh"))
            if kwh is None or kwh < 0:
                raise ValueError("Wpisz stan licznika w kWh")
            self.book.add_reading(now, kwh)
            self._say(f"Odczyt podlicznika: {kwh:.2f} kWh".replace(".", ","))
        elif action == "reading_undo":
            self.book.drop_reading()
        elif action == "factor":
            factor = hp._num(msg.get("value"))
            if factor is None or not 0.5 <= factor <= 2:
                raise ValueError("Współczynnik musi być między 0,5 a 2")
            await self.async_save({"energy_factor": round(factor, 3)})
            self._say(f"Zużycie pompy liczone ze współczynnikiem {factor:.2f}".replace(".", ","))
        elif action == "detect":
            self._detect()
            await self._apply(self.raw)
        else:
            raise ValueError("nieznane polecenie")

    async def _set(self, now: datetime, role: str, value: Any) -> None:
        _r, controls, _f = self._read()
        ctl = controls.get(role)
        if not role.startswith("set_") or ctl is None:
            raise ValueError("Pompa nie udostępnia tej nastawy")
        service = hp.call_for(ctl, value)                 # checks the value
        heat_role, _note = hp.heat_channel(controls)
        ch = "dhw" if role == "set_dhw_temp" else "heat" if role == heat_role else None
        if ch and self.snapshot.get("mode") == "auto":
            # in automatic work this is the household's temperature; the plan adds to it or takes away
            self.base[ch] = float(value)
            if ch == "heat":
                self.base_role = role
            self.hold.pop(ch, None)
            self.writer.hurry(ch)
            self._say(f"Nowa temperatura domowników ({_CHANNELS[ch]}): {float(value):g} °C")
            if ch == "dhw" and self.dhw_now:
                self._end_boost("Koniec podgrzewania wody na żądanie")
            return
        if ch == "dhw" and self.dhw_now:
            self.dhw_now = None
        try:
            await self._call(*service)
        except Exception as err:  # noqa: BLE001
            raise ValueError(f"Pompa nie przyjęła zmiany: {err}") from err
        if ch:
            # kept until the pump shows it: the cloud loses a command now and then
            self.base[ch] = float(value)
            if ch == "heat":
                self.base_role = role
            self.writer.sent(now, ch, float(value), ctl["value"])
        shown = {True: "włączone", False: "wyłączone"}.get(value, value) if isinstance(value, bool) else value
        self._say(f"{hp.ROLES[role][0]}: {shown}")

    # ── sidebar panel ────────────────────────────────────────────────────────
    async def _show_panel(self) -> None:
        if self._panel:
            return
        from . import PANEL_WWW_DIR, _async_publish_js, _register_sidebar_panel

        www_dir = Path(self.hass.config.path("www")) / PANEL_WWW_DIR
        await self.hass.async_add_executor_job(lambda: www_dir.mkdir(parents=True, exist_ok=True))
        module_url = await _async_publish_js(self.hass, Path(__file__).parent / "frontend" / PANEL_FILENAME, www_dir)
        if module_url is None:
            return
        _register_sidebar_panel(self.hass, PANEL_URL, self.cfg["name"] or PANEL_TITLE, PANEL_ICON, PANEL_ELEMENT, module_url)
        self._panel = True

    def _hide_panel(self) -> None:
        if not self._panel:
            return
        self._panel = False
        try:
            from homeassistant.components.frontend import async_remove_panel

            async_remove_panel(self.hass, PANEL_URL)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Heat pump panel not registered")
        try:
            from homeassistant.components.lovelace.const import LOVELACE_DATA

            lovelace = self.hass.data.get(LOVELACE_DATA)
            if lovelace and PANEL_URL in lovelace.dashboards:
                del lovelace.dashboards[PANEL_URL]
        except Exception:  # noqa: BLE001
            pass

    # ── entities ─────────────────────────────────────────────────────────────
    def ensure_entities(self) -> None:
        platforms = self.hass.data.get(DOMAIN, {}).get(_PLATFORMS_KEY, {})
        for (entry_id, domain), (entry, add_entities) in list(platforms.items()):
            if (entry_id, domain) in self._added or any(e != entry_id for e, _ in self._added):
                continue   # one set of entities, on the first entry
            self._added.add((entry_id, domain))
            if domain == "sensor":
                add_entities([HeatPumpSensor(self, entry, d) for d in SENSORS])
            elif domain == "binary_sensor":
                add_entities([HeatPumpRunning(self, entry)])
            elif domain == "select":
                add_entities([HeatPumpMode(self, entry)])

    def forget_entry(self, entry_id: str) -> None:
        self._added = {k for k in self._added if k[0] != entry_id}

    def parent_link(self, entry: Any) -> dict[str, Any]:
        if not _VIA_DEVICE_ID:
            return {"via_device": (DOMAIN, entry.entry_id)}
        parent = dr.async_get(self.hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, entry.entry_id)})
        return {"via_device_id": parent.id}

    def brief(self) -> dict[str, Any] | None:
        """The pump in a few numbers, for the other panels and for the AI advisor; None without a pump."""
        s = self.snapshot
        if not self.enabled or not s:
            return None
        r, today = s["r"], s["today"]
        return {
            "name": self.cfg["name"] or PANEL_TITLE, "url": f"/{PANEL_URL}", "state": s["state"], "mode": s["mode"],
            "power_w": next((r[k] for k in ("meter_power", "power_el") if r.get(k) is not None), None),
            "heat_w": r.get("power_heat"), "cop": s["cop"], "dhw_c": r.get("dhw"), "buffer_c": r.get("buffer_top"),
            "outdoor_c": r.get("outdoor"), "el_today": round(today["el"], 2), "heat_today": round(today["heat"], 2),
            "cost_today": round(today["cost"], 2), "cop_today": today["cop"], "starts_today": int(today["starts"]),
            "alarms": s["alarms"], "periods": self.book.periods(self._now()),
        }

    def ws_payload(self, admin: bool) -> dict[str, Any]:
        now = self._now()
        return {
            "enabled": self.enabled, "admin": admin, "config": self.cfg, "status": self.snapshot,
            "detected": self.detected, "summary": self.book.summary(now),
            "calibration": self.book.calibration(), "readings": self.book.readings[-12:],
            "log": list(self.log)[-40:],
            "features": {"auto": self.has(FEATURE_HEAT_PUMP_AUTO)},
            "roles": {role: {"label": label, "group": group, **_fits(role)} for role, (label, group) in hp.ROLES.items()},
            "ranges": {key: list(limits) for key, limits in hp.CONTROL_RANGES.items()},
            "names": {e: self.names.get(e, "") for e in [*self.cfg["entities"].values(), *self.cfg["faults"]] if e},
            "version": VERSION,
        }


def get_manager(hass: HomeAssistant) -> HeatPumpManager | None:
    return hass.data.get(DOMAIN, {}).get(_KEY)


async def async_start(hass: HomeAssistant) -> None:
    async_register_ws(hass)
    if get_manager(hass) is not None:
        return
    manager = HeatPumpManager(hass)
    hass.data.setdefault(DOMAIN, {})[_KEY] = manager
    await manager.async_start()


async def async_stop(hass: HomeAssistant) -> None:
    manager = hass.data.get(DOMAIN, {}).pop(_KEY, None)
    if manager is not None:
        manager._hide_panel()
        await manager.async_stop()


@callback
def register_platform(hass: HomeAssistant, entry: Any, domain: str, add_entities: Any) -> None:
    """Called by the entity platforms: the pump's entities are added once a pump is found."""
    platforms = hass.data.setdefault(DOMAIN, {}).setdefault(_PLATFORMS_KEY, {})
    platforms[(entry.entry_id, domain)] = (entry, add_entities)
    manager = get_manager(hass)
    if manager is not None:
        manager._added.discard((entry.entry_id, domain))
        if manager.enabled:
            manager.ensure_entities()


@callback
def unregister_entry(hass: HomeAssistant, entry_id: str) -> None:
    platforms = hass.data.get(DOMAIN, {}).get(_PLATFORMS_KEY, {})
    for key in [k for k in platforms if k[0] == entry_id]:
        platforms.pop(key, None)
    manager = get_manager(hass)
    if manager is not None:
        manager.forget_entry(entry_id)


# ── entities ─────────────────────────────────────────────────────────────────

_STATES = ("nodata", "fault", "blocked", "off", "defrost", "disinfection", "dhw", "heating", "running", "heater", "idle")

SENSORS: tuple[dict[str, Any], ...] = (
    {"key": "heat_pump_state", "device_class": SensorDeviceClass.ENUM, "options": list(_STATES),
     "fn": lambda s: s["state"]["key"], "icon": "mdi:heat-pump"},
    {"key": "heat_pump_cop", "state_class": SensorStateClass.MEASUREMENT, "fn": lambda s: s["cop"], "icon": "mdi:speedometer"},
    {"key": "heat_pump_cop_today", "fn": lambda s: s["today"]["cop"], "icon": "mdi:speedometer-medium"},
    # running totals: they can go straight to Home Assistant's Energy dashboard
    {"key": "heat_pump_energy", "unit": UnitOfEnergy.KILO_WATT_HOUR, "device_class": SensorDeviceClass.ENERGY,
     "state_class": SensorStateClass.TOTAL_INCREASING, "fn": lambda s: s["total_el"], "precision": 2},
    {"key": "heat_pump_heat", "unit": UnitOfEnergy.KILO_WATT_HOUR, "device_class": SensorDeviceClass.ENERGY,
     "state_class": SensorStateClass.TOTAL_INCREASING, "fn": lambda s: s["total_heat"], "precision": 2,
     "icon": "mdi:heat-wave"},
    {"key": "heat_pump_energy_today", "unit": UnitOfEnergy.KILO_WATT_HOUR, "fn": lambda s: round(s["today"]["el"], 2),
     "icon": "mdi:lightning-bolt"},
    {"key": "heat_pump_cost_today", "unit": "PLN", "fn": lambda s: round(s["today"]["cost"], 2), "icon": "mdi:cash"},
    {"key": "heat_pump_starts_today", "fn": lambda s: int(s["today"]["starts"]), "icon": "mdi:restart"},
    {"key": "heat_pump_run_today", "unit": UnitOfTime.MINUTES, "fn": lambda s: round(s["today"]["run_min"]),
     "icon": "mdi:timer-outline"},
)


class _HeatPumpEntity:
    _attr_has_entity_name = True
    _attr_should_poll = False

    def _setup(self, manager: HeatPumpManager, entry: Any, key: str) -> None:
        self._manager = manager
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_heat_pump")}, name="Pompa ciepła — Smarting HOME",
            manufacturer=MANUFACTURER, model="Pompa ciepła", sw_version=VERSION,
            configuration_url=f"homeassistant://{PANEL_URL}", **manager.parent_link(entry))

    @property
    def available(self) -> bool:
        return self._manager.enabled and bool(self._manager.snapshot)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_UPDATE, self.async_write_ha_state))


class HeatPumpSensor(_HeatPumpEntity, SensorEntity):
    def __init__(self, manager: HeatPumpManager, entry: Any, desc: dict[str, Any]) -> None:
        self._setup(manager, entry, desc["key"])
        self._fn = desc["fn"]
        self._attr_native_unit_of_measurement = desc.get("unit")
        self._attr_device_class = desc.get("device_class")
        self._attr_state_class = desc.get("state_class")
        self._attr_icon = desc.get("icon")
        self._attr_suggested_display_precision = desc.get("precision")
        if desc.get("options"):
            self._attr_options = desc["options"]

    @property
    def native_value(self) -> Any:
        snap = self._manager.snapshot
        return self._fn(snap) if snap else None


class HeatPumpRunning(_HeatPumpEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_icon = "mdi:heat-pump"

    def __init__(self, manager: HeatPumpManager, entry: Any) -> None:
        self._setup(manager, entry, "heat_pump_running")

    @property
    def is_on(self) -> bool | None:
        snap = self._manager.snapshot
        return hp.running(snap["r"]) if snap else None


class HeatPumpMode(_HeatPumpEntity, SelectEntity):
    """Off = the pump works by its own settings; auto = Smarting HOME moves the set-points."""

    _attr_icon = "mdi:calendar-clock"
    _attr_options = ["off", "auto"]

    def __init__(self, manager: HeatPumpManager, entry: Any) -> None:
        self._setup(manager, entry, "heat_pump_mode")

    @property
    def current_option(self) -> str | None:
        return self._manager.snapshot.get("mode")

    async def async_select_option(self, option: str) -> None:
        from homeassistant.exceptions import HomeAssistantError

        try:
            await self._manager.async_command("mode", {"mode": option}, True)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err


# ── WebSocket API ────────────────────────────────────────────────────────────

_WS_REGISTERED = "_heat_pump_ws"


@callback
def async_register_ws(hass: HomeAssistant) -> None:
    if hass.data.setdefault(DOMAIN, {}).get(_WS_REGISTERED):
        return
    hass.data[DOMAIN][_WS_REGISTERED] = True
    for command in (ws_status, ws_brief, ws_save, ws_command):
        websocket_api.async_register_command(hass, command)


def _admin(connection: Any) -> bool:
    user = getattr(connection, "user", None)
    return bool(user and user.is_admin)


def _manager(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> HeatPumpManager | None:
    manager = get_manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_ready", "Moduł pompy ciepła nie jest uruchomiony")
    return manager


@websocket_api.websocket_command({vol.Required("type"): "smartinghome/heat_pump/status"})
@callback
def ws_status(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    manager = _manager(hass, connection, msg)
    if manager is not None:
        connection.send_result(msg["id"], manager.ws_payload(_admin(connection)))


@websocket_api.websocket_command({vol.Required("type"): "smartinghome/heat_pump/brief"})
@callback
def ws_brief(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """A few numbers for the tiles of the other panels; null without a pump."""
    manager = get_manager(hass)
    connection.send_result(msg["id"], manager.brief() if manager is not None else None)


@websocket_api.websocket_command({
    vol.Required("type"): "smartinghome/heat_pump/save",
    vol.Required("config"): dict,
})
@websocket_api.async_response
async def ws_save(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    if not _admin(connection):
        connection.send_error(msg["id"], "unauthorized", "Ustawienia pompy zmienia administrator")
        return
    manager = _manager(hass, connection, msg)
    if manager is None or breakers.reject(hass, connection, msg["id"], {SETTINGS_KEY: msg["config"]}):
        return
    await manager.async_save(msg["config"])
    await manager.async_tick()
    connection.send_result(msg["id"], manager.ws_payload(True))


@websocket_api.websocket_command({
    vol.Required("type"): "smartinghome/heat_pump/command",
    vol.Required("action"): vol.In(["set", "dhw_now", "mode", "reading", "reading_undo", "factor", "detect"]),
    vol.Optional("role"): str,
    vol.Optional("value"): vol.Any(bool, vol.Coerce(float), str),
    vol.Optional("on"): bool,
    vol.Optional("mode"): str,
    vol.Optional("kwh"): vol.Coerce(float),
})
@websocket_api.async_response
async def ws_command(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    manager = _manager(hass, connection, msg)
    if manager is None:
        return
    try:
        await manager.async_command(msg["action"], msg, _admin(connection))
    except PermissionError as err:
        connection.send_error(msg["id"], "unauthorized", str(err))
        return
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], manager.ws_payload(_admin(connection)))
