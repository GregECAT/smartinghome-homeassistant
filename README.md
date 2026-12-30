<p align="center">
  <img src="https://smartinghome.pl/wp-content/uploads/2026/03/smartinghome_banner_1774113402088.jpg" alt="Smarting HOME — Autonomous Energy Management" width="480" style="max-width:480px;border-radius:12px;"/>
</p>

<h1 align="center">Smarting HOME — Autonomous Energy Management</h1>

<p align="center">
  <strong>Professional AI-powered Home Energy Management System for Home Assistant</strong>
</p>

<p align="center">
  <a href="https://hacs.xyz"><img src="https://img.shields.io/badge/HACS-Custom-41BDF5?style=for-the-badge&logo=homeassistantcommunitystore&logoColor=white" alt="HACS" /></a>
  <a href="https://www.home-assistant.io"><img src="https://img.shields.io/badge/Home%20Assistant-2025.1+-18BCF2?style=for-the-badge&logo=homeassistant&logoColor=white" alt="Home Assistant" /></a>
  <a href="https://smartinghome.pl"><img src="https://img.shields.io/badge/License-Commercial-E74C3C?style=for-the-badge&logo=keycdn&logoColor=white" alt="License" /></a>
  <img src="https://img.shields.io/badge/Version-1.127.2-2ECC71?style=for-the-badge" alt="Version" />
  <img src="https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
</p>

<p align="center">
  <a href="https://smartinghome.pl">🌐 Website</a> •
  <a href="https://github.com/GregECAT/smartinghome-homeassistant/blob/main/docs/Instrukcja.md">📖 Documentation</a> • <a href="https://smartinghome.pl/hems/">🌐 Website</a> •
  <a href="https://github.com/GregECAT/smartinghome-homeassistant/issues">🐛 Issues</a> •
  <a href="https://smartinghome.pl/buy">🛒 Buy License</a>
</p>

<p align="center">
  <sub>Created by <a href="https://github.com/GregECAT"><strong>GregECAT</strong></a> • <a href="https://smartinghome.pl"><strong>Smarting HOME</strong></a> 🇵🇱</sub>
</p>

---

## 🎯 What is Smarting HOME?

**Smarting HOME** is a commercial-grade HACS integration that transforms your Home Assistant into an **intelligent energy command center**. It autonomously manages solar production, battery storage, grid trading, and home loads — maximizing savings on the Polish energy market.

> 💡 **Built for real-world Polish prosumers** — optimized for G13 tariff, RCE dynamic pricing, net-billing, GoodWe inverters, and Lynx batteries.

---

## ✨ Key Features

<table>
  <tr>
    <td width="50%">
      <h3>🧠 3-Layer HEMS Engine</h3>
      <p>Autonomous decision making with three strategy layers:</p>
      <ul>
        <li><strong>W1 — G13 Schedule</strong>: Time-based tariff optimization</li>
        <li><strong>W2 — RCE Dynamic</strong>: Real-time market price reactions</li>
        <li><strong>W3 — SOC Safety</strong>: Battery and grid protection</li>
      </ul>
    </td>
    <td width="50%">
      <h3>🤖 AI Energy Advisor</h3>
      <p>Integrated AI for intelligent recommendations:</p>
      <ul>
        <li><strong>Google Gemini 2.5 Pro</strong> — Energy optimization advice</li>
        <li><strong>Anthropic Claude Sonnet</strong> — Natural language reports</li>
        <li>Anomaly detection & forecast-aware decisions</li>
      </ul>
    </td>
  </tr>
  <tr>
    <td>
      <h3>💰 Financial Optimization</h3>
      <ul>
        <li>G13 tariff zones: off-peak <code>0.63</code>, morning <code>0.91</code>, afternoon <code>1.50</code> PLN/kWh</li>
        <li>RCE PSE dynamic sell prices with trend analysis</li>
        <li>Battery arbitrage planner (<strong>💰 Max Zysk</strong>, FREE): charges when energy is cheap, covers the house / sells when it is expensive</li>
        <li>G13 vs RCE spread calculation & sell evaluation</li>
      </ul>
    </td>
    <td>
      <h3>🛡️ Safety Cascades</h3>
      <ul>
        <li><strong>Voltage protection</strong>: 252V → 253V → 254V tiered response</li>
        <li><strong>PV surplus</strong>: 2kW → 3kW → 4kW progressive load activation</li>
        <li><strong>SOC emergency</strong>: Force charge at &lt; 20%</li>
        <li><strong>SOC checkpoints</strong>: 11:00 (50%) and 12:00 (70%)</li>
      </ul>
    </td>
  </tr>
  <tr>
    <td>
      <h3>📊 100+ Sensors & Entities</h3>
      <ul>
        <li>33 computed sensors (grid, tariff, RCE, forecasts, economics)</li>
        <li>3 binary sensors (peak detection, license status)</li>
        <li>5 control switches (auto mode, arbitrage, cascade)</li>
        <li>2 selects (EMS mode, strategy) + 3 number controls</li>
      </ul>
    </td>
    <td>
      <h3>🎨 Ready-to-Use Dashboards</h3>
      <ul>
        <li><strong>⚡ Power Flow</strong> — Animated Sunsynk card (3-phase, 2 MPPT)</li>
        <li><strong>🤖 HEMS Control</strong> — Full control panel with quick actions</li>
        <li><strong>💲 Economics</strong> — Financial analytics & arbitrage calculator</li>
      </ul>
    </td>
  </tr>
</table>

---

## 🔧 Supported Hardware

- **Inverter**: GoodWe BT series (3-phase hybrid) — *UDP / Modbus RS485*
- **Battery**: Lynx Home U 10.2 kWh (LiFePO4) — *Via inverter*
- **Grid**: Polish market (Tauron, Enea, PGE, Energa) — *G13 / G11 / C-tariff*
- **Market Data**: RCE PSE dynamic pricing — *REST API*
- **Forecast**: Solcast / Forecast.Solar — *HA integration*

---

## 📦 Installation

### Home Assistant 2026.11+ — Marketplace

Home Assistant 2026.11 replaced HACS with the built-in **Marketplace** (Settings → Marketplace).
It takes over existing HACS installs: Smarting HOME stays installed and keeps its update entity.

1. Open **Settings → Marketplace** once and **accept its warning**. Until someone has accepted it,
   the Marketplace refuses every install and update — also Smarting HOME's nightly automatic update,
   which holds the update and says so in the panel and in a notification
   (*„Otwórz Marketplace w HA i zaakceptuj ostrzeżenie”*).
2. New install: add `https://github.com/GregECAT/smartinghome-homeassistant` as a custom repository
   (type **Integration**), install **Smarting HOME** and **restart Home Assistant**.
3. Without a connected GitHub account the Marketplace does not look for new releases of custom
   repositories. With automatic updates on, Smarting HOME refreshes its own repository (every 6 h,
   hourly inside the update window); otherwise connect a GitHub account in the Marketplace or refresh
   the repository there.

### Via HACS (Home Assistant before 2026.11)

1. Open **HACS** in your Home Assistant instance
2. Click the **⋮** menu → **Custom repositories**
3. Add URL: `https://github.com/GregECAT/smartinghome-homeassistant`
4. Select category: **Integration**
5. Search for "**Smarting HOME**" and click **Download**
6. **Restart Home Assistant**

### Manual Installation

```bash
# Clone the repository
git clone https://github.com/GregECAT/smartinghome-homeassistant.git

# Copy to your HA config directory
cp -r smartinghome-homeassistant/custom_components/smartinghome /config/custom_components/

# Restart Home Assistant
```

---

## ⚙️ Setup Wizard

After installation, add the integration via **Settings → Devices & Services → Add Integration → Smarting HOME**.

The setup wizard guides you through:

### Step 1 — Choose License Mode 🔑

Choose between **FREE** (no license needed) or **PRO** (license key required).
**FREE earns money; PRO earns more, watches over the system and saves you time.**

| Feature | 🆓 FREE | ⭐ PRO | 🏢 ENTERPRISE |
|---------|---------|--------|---------------|
| **All sensors**, G13 / RCE prices, prosumer deposit, *Energia i koszty*, *Dom / Biuro* | ✅ | ✅ | ✅ |
| **Autopilot** — Max Autokonsumpcja, **💰 Max Zysk (arbitrage planner)**, Ochrona Baterii, Zero Export | ✅ | ✅ | ✅ |
| **Schedule manager**, manual force charge / discharge / STOP | ✅ | ✅ | ✅ |
| **Voltage guard (W4)** and basic voltage statistics | ✅ | ✅ | ✅ |
| **Alerts** — incident + „resolved” via HA notification and **one** HA Companion phone | ✅ | ✅ | ✅ |
| **AI** — advisor, daily AI report, ROI analysis, autopilot estimation, *AI Pełna Autonomia* strategy | ❌ | ✅ | ✅ |
| **🌧️ Weather-adaptive strategy** and PV forecast calibrated on your installation's history | ❌ | ✅ | ✅ |
| **Alerts PRO** — SMS / e-mail, several phones, daily report | ❌ | ✅ | ✅ |
| **Paperwork** — voltage report CSV + EN 50160 complaint text for the DSO, *Faktura vs Home Assistant* | ❌ | ✅ | ✅ |
| **Automatic updates** with a backup first | ❌ | ✅ | ✅ |
| **PV strings / wind turbines** | 4 / 1 | 10 / 20 | 10 / 20 |
| **Installations** | 1 | 1 | 5 |

> 🧡 **Installed before v1.71?** Your installation keeps — without a license — everything it already had for free:
> SMS / e-mail alerts and several phones, the daily report, the voltage report export, *Faktura vs Home Assistant*,
> automatic updates, the calibrated PV forecast and several wind turbines (config entry migration, `free_legacy`).
> AI and the weather-adaptive strategy were never part of FREE and stay PRO.

> 💡 **FREE mode works immediately** — no license server, no registration needed.

### Step 2 — Inverter Configuration ⚡

Enter your GoodWe device ID (found in GoodWe integration). Optionally enable Modbus RS485 for extended diagnostics.

> 🏢 **No PV?** Choose **„Brak falownika — tylko licznik”** as the inverter brand (homes and businesses with just a meter). The inverter step is skipped, nothing is ever controlled, and only the **Energia i koszty** panel is added. Existing installations can switch in **Configure → Inverter brand**.

### Step 3 — Tariff Selection 💶

Choose your electricity tariff:
- **G13** (recommended) — 3-zone time-of-use with winter/summer schedules
- **G11** — Single rate
- **C-tariff** — Commercial rates

Enable **RCE PSE** dynamic pricing for real-time market data.

### Pstryk (dynamic hourly prices) ⚡

Smarting HOME can use the hourly prices of [Pstryk](https://pstryk.pl) when you buy energy from Pstryk.

**Requirements**
- The HACS integration **Pstryk.pl** — [github.com/Bankilo/pstryk-home-assistant](https://github.com/Bankilo/pstryk-home-assistant) (add it as a custom repository in HACS, restart HA, add the integration).
- An API key from the Pstryk app (account settings) entered in that integration. Prices are those of the contract / meter the key belongs to.

**What Smarting HOME does with it**
- Settings → *Dostawca energii* → **Pstryk**: the Max Zysk planner prices every hour of purchase from the Pstryk buy price (before ENTSO-E) and values exports with the Pstryk prosumer price instead of RCE × 1.23. Hours not published yet are estimated from the same hour of the last known day; the plan note says „ceny Pstryk”.
- On the dynamic tariff of another seller Pstryk can be chosen explicitly as the price source (instead of ENTSO-E). **The Pstryk sensors alone never change planning or costs** — with another provider their prices are shown only as a comparison.
- „Energia i koszty” → Settings → *Cena energii* → **Pstryk (dynamiczna)**: the energy cost is computed hour by hour from the Pstryk buy price (Smarting HOME keeps an hourly price history for that); zones, fixed fees and — if the Pstryk price does not include it — variable distribution come from the selected OSD tariff (C11/C13/G11/G12/G12w/G13).
- The AI advisor gets today's / tomorrow's cheapest and most expensive Pstryk hours and averages instead of G13 zones.
- Settings → Tariff shows a diagnostic: integration found, hours of prices today / tomorrow.

**Limits**
- Hourly prices only (the integration reads resolution=hour); tomorrow's prices appear around 13:00.
- Prices are contract-specific. Pstryk does not document what the price contains; the observed level (1.07–2.29 zł/kWh gross on a business meter, Nov 2026) indicates an all-in price incl. distribution, so „Cena Pstryk zawiera dystrybucję” is on by default — switch it off if your OSD invoices distribution separately. Verify against your first Pstryk invoice.
- Read only: Smarting HOME never calls the Pstryk API itself and never changes your Pstryk account.

### Step 4 — AI Configuration 🤖 *(PRO only, optional)*

Provide your own API keys for AI energy advisory:
- **Google Gemini**: [Get key at ai.google.dev](https://ai.google.dev/)
- **Anthropic Claude**: [Get key at console.anthropic.com](https://console.anthropic.com/)

---

## 🔄 Upgrade FREE → PRO

Already installed as FREE? You can upgrade to PRO **without reinstalling**:

1. Go to **Settings → Devices & Services → Smarting HOME**
2. Click **Configure** (⚙️ gear icon)
3. Enter your PRO license key in the **🔑 License Key** field
4. Click **Submit** — license is validated automatically
5. **Restart Home Assistant** to activate all PRO features

> 💡 Buy PRO license at [smartinghome.pl/buy](https://smartinghome.pl/buy/)

After upgrade you'll unlock: Night Arbitrage, Voltage/PV Cascades, AI Advisor, Export Limit Control, all 7 Blueprints, 3 full Dashboards.

---

## 🖥️ Dashboards

### Automatic — Sidebar Panel

After setup, **Smarting HOME** panel appears automatically in the HA sidebar with 5 tabs:
- **📊 Przegląd** — Live PV/Grid/Battery/Load, SOC bar, daily stats
- **⚡ Energia** — 3-phase voltage, PV forecast, quick actions
- **💰 Taryfy & RCE** — G13 zones, RCE prices, trends
- **🔋 Bateria** — SOC, energy, runtime, arbitrage calculator
- **🤖 HEMS** — Mode control, AI advisor, reports

> Click **⊞ Pełny ekran** for fullscreen (kiosk) mode — perfect for wall-mounted tablets.

### Automatic — „Energia i koszty” panel (v1.63.0+)

A second sidebar panel for every installation — with or without PV. It reads hourly meter
statistics (e.g. **TAURON eLicznik** via the [Tauron AMIplus](https://github.com/PiotrMachowski/Home-Assistant-custom-components-Tauron-AMIplus) integration)
and shows:
- **Costs per tariff zone** — this month, forecast of the bill, previous month (C11, C13, G11, G12, G12w, G13; prices editable from your invoice, netto for businesses / brutto for homes)
- **Base load** — what runs 24/7 and what it costs per year
- **Daily consumption** and **average day profile** (working vs free days, Polish public holidays included)
- **Peak vs contracted power** — whether the contracted power (C tariffs) can be lowered
- **Live power and power factor (cos φ)** from a meter such as **Shelly Pro 3EM** — the early warning for capacitive reactive energy charges
- **Tuya meters and breakers with a meter** (v1.127.0+) — found automatically. Many of them report power without a sign, so the direction (import / export) comes from their two energy counters: choose **„bez znaku — kierunek z liczników energii”** in the meter settings. Right after a change of direction the reading may be off for up to a few minutes

> ⛔ **Main breaker.** A Tuya breaker on the grid connection is an ordinary switch in Home Assistant — switched off, it takes the whole house offline, with the router and Home Assistant itself. Smarting HOME never sends it a command, never offers it as a load, never shows it to the AI and gives it no tile. Any switch named „Wyłącznik główny” is treated the same way.

### Automatic — „Dom / Biuro” panel (v1.64.0+)

A third sidebar panel — a professional overview of the home or office, built automatically
from what Home Assistant already knows (no YAML, no card configuration):
- **Status bar** — people present, alarm, open doors/windows, sensor alarms, lights on, cameras online, motion now, power draw, updates, weak batteries
- **People** — presence from the mobile app / zones
- **Cameras** — live snapshots (one per device, e.g. UniFi Protect), REC and motion badges, offline cameras folded away; click for the live stream
- **Security** — alarm panels, locks, smoke/CO/water/problem sensors, open contacts, recent motion
- **Rooms** — devices grouped by HA areas (or by category when nothing is assigned), one-tap toggles, room temperature and humidity
- **Device health** — devices that went offline, weak batteries, pending updates
- **Weather** and shortcuts to the other Smarting HOME panels

The sidebar name is **Biuro** for businesses (Energia i koszty → Typ obiektu), **Dom** otherwise, or your own title. Cameras, rooms and sections can be hidden in the panel's Ustawienia.

### Optional — „Ogrzewanie” panel (v1.81.0+)

For homes with a **wood gasification boiler and a heat buffer** (e.g. Atmos DC…S + Laddomat), switched on in
Smarting HOME → ⚙️ Ustawienia → „Ogrzewanie”. Probes on a Shelly Plus Add-on (DS18B20), a 3-way mixing valve
with a 3-point actuator on a Shelly 2PM (Cover mode), the CH pump and the hot-water charging pump on Shelly relays:
- **Buffer and hot water** — energy, charge, and *how much wood the buffer can still take* without overheating
- **Boiler state and fires** — ignition / burning / burn-out, each fire as a session; 24 h chart; season report
- **Safety alarms** (never license-gated) — overheat, probe lost during a fire, grid outage during a fire, heat not reaching the buffer
- **Control** — weather curve, night setback, modes off / manual / auto / summer, heat dump to radiators on overheat, supply limiter; valve pulses timed on the Shelly itself
- **Hot-water charging pump** (v1.82.0+) — differential control from the buffer or the boiler, never lets the tank heat the buffer back, tops the tank up when the boiler runs hot
- **Local safety script** on the pump's Shelly — works without HA and without internet
- **Whole boiler room on one screen** (v1.83.0+) — animated live diagram and a 24 h chart above the fold, full-screen mode that keeps the screen awake (wall tablet, TV)
- **PRO** — room correction, building heat-loss model, *buffer lasts until*, *light the boiler by*, *load X kg of wood*

Home Assistant is never the boiler's safety layer — see the guide: [docs/ogrzewanie.md](docs/ogrzewanie.md).

Pick any of the panels as the default dashboard in your HA profile.

### Manual — YAML Dashboards

For additional dashboards, add to `configuration.yaml`:

```yaml
lovelace:
  dashboards:
    smartinghome-hems:
      mode: yaml
      title: "HEMS Control"
      icon: mdi:brain
      show_in_sidebar: true
      filename: custom_components/smartinghome/dashboards/hems_control.yaml
    smartinghome-power:
      mode: yaml
      title: "Power Flow"
      icon: mdi:solar-power-variant
      show_in_sidebar: true
      filename: custom_components/smartinghome/dashboards/power_flow.yaml
    smartinghome-economics:
      mode: yaml
      title: "Economics"
      icon: mdi:currency-usd
      show_in_sidebar: true
      filename: custom_components/smartinghome/dashboards/economics.yaml
```

Restart Home Assistant after adding.

---

## 📊 HEMS Strategy — Trójwarstwowy System

```
┌─────────────────────────────────────────────────────────────┐
│                    SMARTING HOME HEMS                         │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  ┌─── W3 — SAFETY ──────────────────────────────────────┐   │
│  │  SOC Emergency (<20%) │ Voltage Cascade │ SOC Checks  │   │
│  │  ↓ overrides W1+W2                                    │   │
│  └───────────────────────────────────────────────────────┘   │
│                                                              │
│  ┌─── W2 — RCE DYNAMIC ─────────────────────────────────┐   │
│  │  Real-time market prices │ Cheapest/Expensive windows │   │
│  │  ↓ adjusts W1 decisions                               │   │
│  └───────────────────────────────────────────────────────┘   │
│                                                              │
│  ┌─── W1 — G13 SCHEDULE ────────────────────────────────┐   │
│  │  07:00 Sell │ 13:00 Charge │ 16:00 Peak │ 21:00 Night │   │
│  │  Base layer — time-of-use optimization                │   │
│  └───────────────────────────────────────────────────────┘   │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

### W1 — G13 Schedule (Taryfa czasowa)

| Time (Winter) | Zone | Price | Action |
|--------------|------|-------|--------|
| `07:00–13:00` | ☀️ Morning peak | 0.91 PLN/kWh | Block charging, export PV to grid |
| `13:00–16:00` | 🔋 Off-peak | 0.63 PLN/kWh | Charge battery from PV |
| `16:00–21:00` | 💰 Afternoon peak | 1.50 PLN/kWh | Battery → Home, minimize import |
| `21:00–07:00` | 🌙 Off-peak | 0.63 PLN/kWh | Auto-consumption, night arbitrage |
| Weekends | 🌙 Off-peak | 0.63 PLN/kWh | All day off-peak |

> ℹ️ Summer schedule: Peak shifts to 19:00–22:00

### W2 — RCE Dynamic (Ceny dynamiczne)

| RCE Price | Level | Action |
|-----------|-------|--------|
| `< 0 PLN/MWh` | 💚 Negative | Charge + enable all loads (free energy!) |
| `< 150 PLN/MWh` | 🟢 Cheap | Prioritize grid charging |
| `150–300 PLN/MWh` | 🟡 Normal | Standard operation |
| `300–500 PLN/MWh` | 🟠 Expensive | Sell energy, minimize import |
| `> 500 PLN/MWh` | 🔴 Very expensive | Maximum export, disable loads |

### W3 — SOC Safety (Bezpieczeństwo)

| Condition | Trigger | Action |
|-----------|---------|--------|
| SOC < 20% | Immediate | ⚠️ Emergency charge |
| SOC < 50% at 11:00 | Checkpoint | Enable charging |
| SOC < 70% at 12:00 | Checkpoint | Enable charging |
| Voltage > 252V | Cascade T1 | Boiler ON |
| Voltage > 253V | Cascade T2 | Boiler + AC ON |
| Voltage > 254V | Cascade T3 | All loads + restore charging |
| Voltage < 248V (5 min) | Recovery | Cascade OFF |

---

## 🤖 AI Energy Advisor

The AI Advisor uses your live system data to provide context-aware energy management recommendations.

```yaml
# Ask AI for real-time optimization advice
service: smartinghome.ask_ai_advisor
data:
  question: "Should I export energy to the grid right now?"
  provider: auto  # auto | gemini | anthropic

# Generate a comprehensive daily report
service: smartinghome.generate_report
```

**Capabilities:**
- ⚡ Real-time charge/discharge optimization
- 📊 AI-generated daily energy reports
- 🔍 Anomaly detection in usage patterns
- 🌤️ Forecast-aware scheduling recommendations
- 💰 Arbitrage opportunity identification

> 🔐 **Requires PRO license** and your own AI API key (Google or Anthropic)

---

## 🔧 Services

- ⚙️ **`smartinghome.set_mode`**<br/>Zmień tryb HEMS: auto, sell, charge, peak_save, night_arbitrage, emergency, manual *(FREE)*
- 🔋 **`smartinghome.force_charge`**<br/>Force battery charging at max current (18.5A) *(FREE)*
- ⚡ **`smartinghome.force_discharge`**<br/>Force battery discharge (block charging) *(FREE)*
- 🔌 **`smartinghome.set_export_limit`**<br/>Set grid export power limit (0–16000W) *(FREE)*
- 🧠 **`smartinghome.set_autopilot_strategy`**<br/>Activate an autopilot strategy — `weather_adaptive` and `ai_full_autonomy` need PRO *(FREE / PRO)*
- 🤖 **`smartinghome.ask_ai_advisor`**<br/>Query AI energy advisor with a question *(PRO+)*
- 📊 **`smartinghome.generate_report`**<br/>Generate AI-powered daily energy report *(PRO+)*

---

## 📋 Automation Blueprints

7 ready-to-use automation blueprints included:

- ☀️ **Morning Sell Mode** `[Layer W1]`<br/>*Schedule: 07:00 weekdays* — Block charging, enable max export.
- 🔋 **Midday Charge Mode** `[Layer W1]`<br/>*Schedule: 13:00 weekdays* — Enable battery charging from PV.
- 🌙 **Night Arbitrage** `[Layer W1]`<br/>*Schedule: 23:00 daily* — Charge from the grid at off-peak prices when the forecast and SOC are low; stops at SOC 90% or 06:00.
- 💰 **RCE Cheapest Window** `[Layer W2]`<br/>*Schedule: Dynamic* — Unblock battery charging in the cheapest window; optionally also buy from the grid (dynamic tariffs).
- 🔥 **RCE Expensive Alert** `[Layer W2]`<br/>*Schedule: Dynamic* — Notification when the most expensive window starts.
- ☀️ **PV Surplus Cascade** `[Layer W3]`<br/>*Schedule: Dynamic* — Progressive load activation (2/3/4 kW); all loads off below 500 W or SOC 50%.
- ⚡ **Voltage Protection** `[Layer W3]`<br/>*Schedule: Dynamic* — Cascade protection (252/253/254V); loads off below 248V.
- ⚠️ **SOC Emergency** `[Layer W3]`<br/>*Schedule: Dynamic* — Unblock battery charging from PV when SOC < 20%.

All blueprints are located in `custom_components/smartinghome/blueprints/`.

---

## 🎨 Dashboards

Three pre-configured Lovelace dashboard configs:

| Dashboard | Description | Required HACS Cards |
|-----------|-------------|-------------------|
| ⚡ **Power Flow** | Animated 3-phase power flow with 2 MPPT | [sunsynk-power-flow-card](https://github.com/slipx06/sunsynk-power-flow-card) |
| 🤖 **HEMS Control** | Full system controls, G13/RCE status, AI buttons | None (core) |
| 💲 **Economics** | Financial analytics, autarky, arbitrage calculator | None (core) |

Dashboard YAML files: `custom_components/smartinghome/dashboards/`

---

## 🌍 Internationalization

| Language | Config Flow | Entities | Errors |
|----------|------------|----------|--------|
| 🇬🇧 English | ✅ | ✅ | ✅ |
| 🇵🇱 Polish | ✅ | ✅ | ✅ |

---

## 📁 Repository Structure

```
smartinghome-homeassistant/
├── .github/workflows/validate.yml       # CI/CD pipeline
├── assets/banner.png                    # Brand assets
├── hacs.json                            # HACS manifest
├── LICENSE                              # Commercial license
├── README.md                            # This file
├── info.md                              # HACS store page
└── custom_components/smartinghome/
    ├── __init__.py                      # Integration entry point
    ├── api.py                           # License API client
    ├── ai_advisor.py                    # Gemini + Claude advisor
    ├── binary_sensor.py                 # Binary sensor platform
    ├── config_flow.py                   # 4-step setup wizard
    ├── const.py                         # Constants & definitions
    ├── coordinator.py                   # Data coordinator (60+ sensors)
    ├── energy_manager.py                # 3-layer HEMS engine
    ├── license.py                       # License management
    ├── manifest.json                    # HA integration manifest
    ├── number.py                        # Number platform
    ├── select.py                        # Select platform
    ├── sensor.py                        # Sensor platform (33 sensors)
    ├── services.py                      # Service handlers
    ├── services.yaml                    # Service definitions
    ├── strings.json                     # Default strings
    ├── switch.py                        # Switch platform
    ├── translations/                    # i18n
    │   ├── en.json
    │   └── pl.json
    ├── blueprints/                      # Automation blueprints
    │   ├── hems_morning_sell_mode.yaml
    │   ├── hems_midday_charge_mode.yaml
    │   ├── hems_night_arbitrage.yaml
    │   ├── hems_soc_emergency.yaml
    │   ├── hems_voltage_protection.yaml
    │   ├── hems_rce_cheapest_window.yaml
    │   └── hems_pv_surplus.yaml
    └── dashboards/                      # Lovelace configs
        ├── power_flow.yaml
        ├── hems_control.yaml
        └── economics.yaml
```

---

## 📞 Support & Contact

| Channel | Link |
|---------|------|
| 🌐 Website | [smartinghome.pl](https://smartinghome.pl) |
| 🛒 Buy License | [smartinghome.pl/buy](https://smartinghome.pl/buy/) |
| 📖 Documentation | [docs/Instrukcja.md](docs/Instrukcja.md) · [smartinghome.pl/hems](https://smartinghome.pl/hems/) |
| 🐛 Bug Reports | [GitHub Issues](https://github.com/GregECAT/smartinghome-homeassistant/issues) |
| 📧 Email | [kontakt@smartinghome.pl](mailto:kontakt@smartinghome.pl) |
| 💬 Community | [Home Assistant Community](https://community.home-assistant.io/) |

---

## 👨‍💻 Author

<table>
  <tr>
    <td align="center">
      <a href="https://github.com/GregECAT">
        <img src="https://github.com/GregECAT.png" width="100px;" alt="GregECAT"/>
        <br />
        <sub><b>GregECAT</b></sub>
      </a>
      <br />
      <sub>Founder • Developer • Energy Enthusiast</sub>
      <br />
      <sub><a href="https://smartinghome.pl">Smarting HOME</a> 🇵🇱</sub>
    </td>
  </tr>
</table>

---

## 📄 License

This software is proprietary and protected under the **Smarting HOME Commercial License**.

FREE needs no license key. A valid license key is required for PRO and ENTERPRISE features; an expired or unverifiable PRO license falls back to DEMO, which has the FREE feature set.

See the full [LICENSE](./LICENSE) file for details.

---

<p align="center">
  <sub>
    <strong>© 2026 Smarting HOME</strong> — JG INVEST P.S.A.
    <br/>
    Built with ❤️ for the Polish energy market
    <br/><br/>
    <a href="https://smartinghome.pl">smartinghome.pl</a>
  </sub>
</p>
