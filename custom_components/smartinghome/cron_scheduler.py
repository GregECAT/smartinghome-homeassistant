# Smarting HOME — autonomous energy management for Home Assistant
# Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
# SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
# Commercial software, not open source: copying, porting, rewriting (also with AI
# tools), redistributing or removing this notice / the license check requires the
# Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
# SH-ID: 8b1aab899d5a
"""AI Cron Scheduler for Smarting HOME.

Periodically runs AI Advisor functions (HEMS optimization, daily report,
anomaly detection) at user-configurable intervals. Results are stored in
settings.json and fired as HA bus events for live panel updates.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant

from .ai_advisor import AIAdvisor, is_ai_error
from .battery_capacity import capacity_in
from .const import DOMAIN
from .weather_sources import accuweather_sensors, forecast_entity, outdoor_temp


_LOGGER = logging.getLogger(__name__)

# Default intervals in minutes
DEFAULT_HEMS_INTERVAL = 30
DEFAULT_REPORT_INTERVAL = 360  # 6 hours
DEFAULT_ANOMALY_INTERVAL = 60
DEFAULT_AUTOPILOT_INTERVAL = 10  # 10 minutes

# Settings keys
CRON_HEMS_INTERVAL = "cron_hems_interval"
CRON_REPORT_INTERVAL = "cron_report_interval"
CRON_ANOMALY_INTERVAL = "cron_anomaly_interval"
CRON_AUTOPILOT_INTERVAL = "cron_autopilot_interval"
CRON_HEMS_ENABLED = "cron_hems_enabled"
CRON_REPORT_ENABLED = "cron_report_enabled"
CRON_ANOMALY_ENABLED = "cron_anomaly_enabled"
CRON_AUTOPILOT_ENABLED = "cron_autopilot_enabled"

# Result keys in settings.json
AI_HEMS_ADVICE = "ai_hems_advice"
AI_DAILY_REPORT = "ai_daily_report"
AI_ANOMALY_REPORT = "ai_anomaly_report"
AI_AUTOPILOT_LOG = "ai_autopilot_log"


class AICronScheduler:
    """Cron-style scheduler for AI Advisor functions."""

    def __init__(
        self,
        hass: HomeAssistant,
        ai_advisor: AIAdvisor,
        get_coordinator_data: Any,
        strategy_controller: Any = None,
        ai_allowed: Any = None,
    ) -> None:
        """Initialize the scheduler.

        ai_allowed — callable, True when the license includes AI (PRO); the AI jobs
        (HEMS advice, daily AI report, anomaly detection) are skipped otherwise.
        The autopilot log job needs no AI and always runs.
        """
        self.hass = hass
        self._ai = ai_advisor
        self._get_data = get_coordinator_data
        self._strategy_controller = strategy_controller
        self._ai_allowed = ai_allowed
        self._tasks: list[asyncio.Task] = []
        self._running = False

    def _map_data(self, raw: dict) -> dict:
        """Map coordinator data keys to AI-expected simple keys."""
        # Try to get weather data from HA states
        weather_data = {}
        try:
            weather_entity = self.hass.states.get(forecast_entity(self.hass) or "")
            if weather_entity:
                weather_data["weather_temp"] = weather_entity.attributes.get("temperature")
                weather_data["weather_clouds"] = weather_entity.attributes.get("cloud_coverage")
                weather_data["weather_condition"] = weather_entity.state
            if (own_temp := outdoor_temp(raw)) is not None:
                weather_data["weather_temp"] = own_temp
            accuweather = accuweather_sensors(self.hass)
            today = (accuweather.get("days") or [{}])[0]
            for key, entity_id in (
                ("weather_realfeel", accuweather.get("realfeel")),
                ("sun_hours_today", today.get("sun")),
                ("uv_index", today.get("uv")),
            ):
                state = self.hass.states.get(entity_id) if entity_id else None
                if state:
                    weather_data[key] = state.state
        except Exception:
            pass

        # ── Finance from the energy ledger (meter kWh × price at that moment) ──
        finance_data = {
            "import_cost": raw.get("energy_import_cost_today"),
            "export_revenue": raw.get("energy_export_revenue_today"),
            "savings": raw.get("energy_savings_today") or 0,
        }

        # GoodWe: positive = EXPORT, negative = IMPORT (raw sensor convention)
        # AI expects: positive = import, negative = export
        # → invert sign (× -1) to match AI convention
        grid_raw = raw.get("sensor.meter_active_power_total")
        grid_for_ai = None
        if grid_raw is not None:
            try:
                grid_for_ai = -1 * float(grid_raw)  # Invert: GoodWe +export → AI +import
            except (ValueError, TypeError):
                grid_for_ai = None

        return {
            "pv_power": raw.get("sensor.pv_power"),
            "grid_power": grid_for_ai,
            "has_battery": raw.get("has_battery", True),
            "heat_pump": raw.get("heat_pump"),
            "battery_soc": raw.get("sensor.battery_state_of_charge"),
            "battery_power": raw.get("sensor.battery_power"),
            "load": raw.get("sensor.load"),
            "pv_surplus": raw.get("hems_pv_surplus_power"),
            "g13_zone": raw.get("g13_current_zone"),
            "g13_price": raw.get("g13_buy_price"),
            "rce_price": raw.get("sensor.rce_pse_cena"),
            "rce_sell": raw.get("rce_sell_price"),
            "rce_trend": raw.get("rce_price_trend"),
            "rce_level": raw.get("rce_good_sell"),
            "battery_capacity_kwh": capacity_in(raw),
            "battery_available": raw.get("goodwe_battery_energy_available"),
            "battery_runtime": raw.get("goodwe_battery_runtime"),
            "forecast_today": raw.get("pv_forecast_today_total"),
            "forecast_remaining": raw.get("pv_forecast_remaining_today_total"),
            "forecast_tomorrow": raw.get("pv_forecast_tomorrow_total"),
            "autarky": raw.get("goodwe_autarky_today"),
            # Phase 1: Battery health & diagnostics
            "battery_soh": raw.get("battery_soh"),
            "battery_health": raw.get("battery_health_score"),
            "battery_charge_limit_a": raw.get("battery_charge_limit_a"),
            "battery_discharge_limit_a": raw.get("battery_discharge_limit_a"),
            # Phase 1: Inverter thermal
            "inverter_thermal": raw.get("inverter_thermal_status"),
            "inverter_temp_radiator": raw.get("inverter_temp_radiator"),
            # Phase 1: Grid quality
            "grid_power_factor": raw.get("grid_power_factor"),
            "grid_quality": raw.get("grid_quality"),
            # Phase 1: Backup / UPS
            "backup_load_w": raw.get("backup_load_w"),
            "ups_load_pct": raw.get("ups_load_pct"),
            # Phase 1: Diagnostics
            "has_errors": raw.get("has_active_errors"),
            "diag_status_code": raw.get("diag_status_code"),
            "ems_mode": raw.get("ems_mode"),
            **finance_data,
            **weather_data,
            "hems_score": raw.get("hems_score"),
            "self_consumption": raw.get("goodwe_self_consumption_today"),
        }

    def _get_settings_path(self) -> Path:
        """Return path to settings.json."""
        from .settings_io import get_path
        return get_path(self.hass)

    def _read_settings(self) -> dict:
        """Read settings from JSON (sync — ONLY for executor/thread contexts)."""
        from .settings_io import read_sync
        return read_sync(self.hass)

    async def _read_settings_async(self) -> dict:
        """Read settings from JSON (async-safe — for event loop contexts)."""
        from .settings_io import read_async
        return await read_async(self.hass)

    def _write_settings_sync(self, updates: dict) -> None:
        """Merge updates into settings.json (sync — thread-safe via settings_io)."""
        from .settings_io import write_sync
        write_sync(self.hass, updates)

    async def _update_settings(self, updates: dict) -> None:
        """Merge updates into settings.json (async-safe)."""
        from .settings_io import write_async
        await write_async(self.hass, updates)

    async def async_start(self) -> None:
        """Start all enabled cron jobs."""
        self._running = True
        settings = await self._read_settings_async()

        # HEMS Optimization
        if settings.get(CRON_HEMS_ENABLED, True):
            interval = int(settings.get(CRON_HEMS_INTERVAL, DEFAULT_HEMS_INTERVAL))
            self._tasks.append(
                asyncio.create_task(self._run_loop("hems", interval))
            )

        # Daily Report
        if settings.get(CRON_REPORT_ENABLED, True):
            interval = int(settings.get(CRON_REPORT_INTERVAL, DEFAULT_REPORT_INTERVAL))
            self._tasks.append(
                asyncio.create_task(self._run_loop("report", interval))
            )

        # Anomaly Detection
        if settings.get(CRON_ANOMALY_ENABLED, True):
            interval = int(settings.get(CRON_ANOMALY_INTERVAL, DEFAULT_ANOMALY_INTERVAL))
            self._tasks.append(
                asyncio.create_task(self._run_loop("anomaly", interval))
            )

        # Autopilot Controller Log
        if settings.get(CRON_AUTOPILOT_ENABLED, True):
            interval = int(settings.get(CRON_AUTOPILOT_INTERVAL, DEFAULT_AUTOPILOT_INTERVAL))
            self._tasks.append(
                asyncio.create_task(self._run_loop("autopilot", interval))
            )

        _LOGGER.info(
            "AI Cron started: %d jobs active", len(self._tasks)
        )

    async def async_stop(self) -> None:
        """Stop all cron jobs."""
        self._running = False
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        _LOGGER.info("AI Cron stopped")

    async def async_restart(self) -> None:
        """Restart all cron jobs (after settings change)."""
        await self.async_stop()
        await self.async_start()

    # ── AI Controller Integration ──────────────────────────────
    def _get_controller_summary(self) -> str:
        """Build summary of recent AI controller actions for HEMS advisory."""
        ctrl = self._strategy_controller
        if not ctrl or not hasattr(ctrl, '_ai_cached_commands'):
            return ""
        cached = ctrl._ai_cached_commands
        if not cached:
            return ""

        lines = ["\n\n---\n\n## 🧠 Wykonane akcje AI Controller\n"]

        reasoning = cached.get("reasoning", "")
        if reasoning:
            lines.append(f"**Rozumowanie:** {reasoning}\n")

        commands = cached.get("commands", [])
        if commands:
            lines.append("**Komendy:**")
            for cmd in commands:
                tool = cmd.get("tool", "?")
                params = cmd.get("params", {})
                if tool == "no_action":
                    lines.append(f"- ✅ `no_action` — {params.get('reason', 'brak potrzeby')}")
                elif tool == "force_charge":
                    lines.append("- 🔋 `force_charge` — ładowanie baterii z sieci")
                elif tool == "force_discharge":
                    lines.append("- ⚡ `force_discharge` — rozładowanie baterii")
                elif tool == "set_dod":
                    lines.append(f"- 🔧 `set_dod` → {params.get('dod', '?')}%")
                elif tool == "set_export_limit":
                    lines.append(f"- 📤 `set_export_limit` → {params.get('limit', '?')}W")
                elif tool in ("switch_on", "switch_off"):
                    entity = params.get('entity', '?')
                    icon = "🟢" if tool == "switch_on" else "🔴"
                    lines.append(f"- {icon} `{tool}` → {entity}")
                else:
                    lines.append(f"- 🔹 `{tool}` → {params}")
            lines.append("")

        next_min = cached.get("next_check_minutes", 5)
        lines.append(f"*Następna analiza za: {next_min} min*")

        # Decision log (last 5)
        if ctrl and hasattr(ctrl, 'decision_log') and ctrl.decision_log:
            recent = ctrl.decision_log[-5:]
            lines.append("\n**Ostatnie decyzje:**")
            for entry in recent:
                t = entry.get("time", "?")
                msg = entry.get("message", entry.get("action", "?"))
                lines.append(f"- `{t}` — {msg}")

        return "\n".join(lines)

    def _generate_autopilot_log(self) -> str:
        """Generate a status log for the Autopilot cron entry."""
        ctrl = self._strategy_controller
        if not ctrl:
            return "Autopilot: brak strategy_controller"

        strategy = getattr(ctrl, 'active_strategy', None)
        enabled = getattr(ctrl, 'enabled', False)
        cached = getattr(ctrl, '_ai_cached_commands', None)
        dry_run = getattr(ctrl, '_ai_dry_run', False)

        lines = []
        lines.append(f"**Strategia:** {strategy.value if strategy else '—'}")
        lines.append(f"**Aktywny:** {'✅ Tak' if enabled else '❌ Nie'}")
        lines.append(f"**Dry-run:** {'⚠️ Tak (symulacja)' if dry_run else '🟢 Nie (wykonywanie)'}")

        if cached:
            reasoning = cached.get("reasoning", "—")
            lines.append(f"\n**Rozumowanie AI:** {reasoning}")

            commands = cached.get("commands", [])
            if commands:
                cmd_names = [c.get("tool", "?") for c in commands]
                lines.append(f"**Ostatnie komendy:** {', '.join(cmd_names)}")

            next_min = cached.get("next_check_minutes", 5)
            lines.append(f"**Następna analiza:** za {next_min} min")
        else:
            lines.append("\n*Brak zapisanych komend AI (oczekiwanie na pierwszy tick)*")

        # Last 5 decisions
        log = getattr(ctrl, 'decision_log', [])
        if log:
            lines.append("\n**Historia (ostatnie 5):**")
            for entry in log[-5:]:
                t = entry.get("time", "?")
                msg = entry.get("message", entry.get("action", "?"))
                lines.append(f"- `{t}` {msg}")

        return "\n".join(lines)

    async def _run_loop(self, job_type: str, interval_min: int) -> None:
        """Run a cron job loop with the given interval."""
        # Wait initial delay (2 min for first run, give HA time to stabilize)
        await asyncio.sleep(120)

        while self._running:
            try:
                if job_type != "autopilot" and self._ai_allowed is not None and not self._ai_allowed():
                    _LOGGER.debug("AI Cron '%s' skipped — AI needs a PRO license", job_type)
                    await asyncio.sleep(interval_min * 60)
                    continue

                # Refresh AI model/task settings (keys live in private storage)
                settings = await self._read_settings_async()
                self._ai.apply_settings(settings)

                if not self._ai.any_available:
                    _LOGGER.debug(
                        "AI Cron '%s' skipped — no AI provider configured", job_type
                    )
                    await asyncio.sleep(interval_min * 60)
                    continue

                raw_data = self._get_data()
                if not raw_data:
                    _LOGGER.debug("AI Cron '%s' skipped — no data", job_type)
                    await asyncio.sleep(interval_min * 60)
                    continue

                data = self._map_data(raw_data)

                _LOGGER.info("AI Cron running: %s", job_type)

                if job_type == "hems":
                    result = await self._ai.get_optimization_advice(data)
                    # Append controller actions summary
                    ctrl_summary = self._get_controller_summary()
                    if ctrl_summary:
                        result += ctrl_summary
                    result_key = AI_HEMS_ADVICE
                elif job_type == "report":
                    result = await self._ai.generate_daily_report(data)
                    result_key = AI_DAILY_REPORT
                elif job_type == "anomaly":
                    result = await self._ai.detect_anomalies(data)
                    result_key = AI_ANOMALY_REPORT
                elif job_type == "autopilot":
                    result = self._generate_autopilot_log()
                    result_key = AI_AUTOPILOT_LOG
                else:
                    result = ""
                    result_key = ""

                if result and result_key:
                    now_str = datetime.now().strftime("%H:%M")
                    now_date = datetime.now().strftime("%Y-%m-%d")
                    settings = await self._read_settings_async()
                    last = self._ai.last_completion
                    provider = (
                        f"{last.provider}/{last.model}" if last and last.provider else "unknown"
                    )

                    # Determine status
                    is_error = is_ai_error(result) and "Rate limit reached" not in result
                    is_rate_limited = "Rate limit reached" in result
                    is_truncated = len(result) > 100 and not result.rstrip().endswith((".", "!", "?", ")", "]", "```"))
                    status = "rate_limited" if is_rate_limited else "error" if is_error else "truncated" if is_truncated else "ok"

                    entry = {
                        "text": result,
                        "timestamp": now_str,
                        "provider": provider,
                        "date": now_date,
                    }
                    # Keep the last good result on failure (e.g. HTTP 429) — the panel
                    # would otherwise show "Gemini error (HTTP 429)" instead of advice.
                    if status not in ("error", "rate_limited"):
                        await self._update_settings({result_key: entry})

                    # --- AI Logs ---
                    log_entry = {
                        "date": now_date,
                        "time": now_str,
                        "job": job_type,
                        "provider": provider,
                        "chars": len(result),
                        "status": status,
                    }
                    logs = settings.get("ai_logs", [])
                    logs.append(log_entry)
                    # Auto-trim to last 50 entries
                    max_logs = int(settings.get("ai_logs_max", 50))
                    if len(logs) > max_logs:
                        logs = logs[-max_logs:]
                    await self._update_settings({"ai_logs": logs})

                    # Fire HA bus event for live frontend update
                    if status not in ("error", "rate_limited"):
                        self.hass.bus.async_fire(
                            f"{DOMAIN}_ai_cron_update",
                            {"job": job_type, "result_key": result_key, **entry},
                        )
                    _LOGGER.info(
                        "AI Cron '%s' complete (%s, %d chars, status=%s)",
                        job_type, provider, len(result), status,
                    )

            except asyncio.CancelledError:
                return
            except Exception as err:
                _LOGGER.error("AI Cron '%s' error: %s", job_type, err)
                # Log errors too
                try:
                    settings = await self._read_settings_async()
                    logs = settings.get("ai_logs", [])
                    logs.append({
                        "date": datetime.now().strftime("%Y-%m-%d"),
                        "time": datetime.now().strftime("%H:%M"),
                        "job": job_type,
                        "provider": "—",
                        "chars": 0,
                        "status": "error",
                        "error": str(err)[:200],
                    })
                    max_logs = int(settings.get("ai_logs_max", 50))
                    if len(logs) > max_logs:
                        logs = logs[-max_logs:]
                    await self._update_settings({"ai_logs": logs})
                except Exception:
                    pass

            await asyncio.sleep(interval_min * 60)

