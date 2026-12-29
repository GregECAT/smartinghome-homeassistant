// Smarting HOME — autonomous energy management for Home Assistant
// Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
// SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
// Commercial software, not open source: copying, porting, rewriting (also with AI
// tools), redistributing or removing this notice / the license check requires the
// Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
// SH-ID: 8b1aab899d5a
// Smarting HOME — "Pompa ciepła" panel: readings, control, energy and cost of a heat pump of any brand.
// Data: smartinghome/heat_pump/status, …/save, …/command (heat_pump_ha.py) and the HA history of the mapped sensors.

const ELEMENT = "smartinghome-heat-pump-panel";
const REFRESH_MS = 10 * 1000;
const CHART_REFRESH_MS = 5 * 60 * 1000;
const CHART_HOURS = 24;
const EDIT_HOLD_MS = 60 * 1000;          // a field left focused holds the redraw back this long at most
const RELOAD_KEY = "shh-heatpump-reloaded";
const CSSFS_KEY = "shh-heatpump-cssfs";

// line colours checked for colour-blind readers on this background (every pair)
const TEMPS = [["dhw", "Ciepła woda", "#3987e5"], ["buffer_top", "Bufor", "#d28e05"], ["supply", "Zasilanie", "#e24d8b"]];
const POWER_COLOR = "#d28e05";
const BAR_COLOR = "#3987e5";
const STATE_COLOR = {
  nodata: "#64748b", off: "#64748b", idle: "#94a3b8", fault: "#e74c3c", blocked: "#f7b731", defrost: "#7dd3fc",
  disinfection: "#f7b731", dhw: "#2ecc71", heating: "#2ecc71", running: "#2ecc71", heater: "#f7b731",
};
const LEVEL_CLASS = { critical: "err", warning: "warn", info: "" };
const LEVEL_ICON = { critical: "🔴", warning: "🟠", info: "🔵" };
const ZONE_TEXT = { cheap: "Tania strefa", normal: "Zwykła strefa", dear: "Droga strefa", flat: "Jedna cena całą dobę" };
const SOURCE_TEXT = {
  meter: "z podlicznika przed pompą", meter_power: "z mocy podlicznika przed pompą",
  counter: "z licznika, który podaje pompa", power: "z mocy, którą podaje pompa",
};
const WEEK = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"];
const SWITCHES = ["set_power", "set_dhw_on", "set_heating_on", "set_dhw_priority"];
const ROLE_HINTS = {
  meter_energy: "licznik kWh założony przed pompą (np. Shelly Pro 3EM, licznik z RS-485); gdy jest, z niego liczymy prąd i koszt",
  meter_power: "moc z tego samego licznika",
  set_heating_shift: "korekta krzywej grzewczej; jeśli jest, automat używa jej zamiast nastawy ogrzewania",
  set_heating_temp: "działa tylko wtedy, gdy pompa pracuje ze stałą temperaturą, a nie z krzywą grzewczą",
};
const CONTROL_FIELDS = [
  ["Ciepła woda", [
    ["dhw_comfort", "Podniesienie w dobrej porze", "°C", "tania strefa albo ciepła część dnia"],
    ["dhw_eco", "Obniżka w drogiej porze", "°C", "liczba ujemna"],
    ["dhw_boost", "Podgrzewanie na żądanie", "°C", "do tej temperatury"],
    ["dhw_pv", "Podgrzewanie z nadwyżki słońca", "°C", "do tej temperatury"],
    ["dhw_min", "Bez obniżki poniżej", "°C", "chłodniejsza woda grzeje się zawsze"],
  ]],
  ["Ogrzewanie", [
    ["heat_cheap", "Podniesienie w taniej strefie", "°C", ""],
    ["heat_dear", "Obniżka w drogiej strefie", "°C", "liczba ujemna"],
    ["heat_pv", "Podniesienie przy słońcu", "°C", ""],
    ["frost", "Bez obniżek od mrozu", "°C", "na zewnątrz"],
  ]],
  ["Słońce i godziny", [
    ["pv_w", "Nadwyżka, od której grzejemy", "W", "moc oddawana do sieci, gdy jest licznik sieci"],
    ["pv_alone", "Moc z dachu, od której grzejemy", "W", "gdy nie ma licznika sieci; więcej, niż dom może zużyć"],
    ["pv_hold", "Nadwyżka musi trwać", "min", ""],
    ["day_from", "Ciepła część dnia od", "godz.", "przy jednej cenie prądu"],
    ["day_to", "Ciepła część dnia do", "godz.", ""],
    ["hold_h", "Przerwa po ręcznej zmianie", "h", "tyle automat nie rusza nastawy zmienionej przez domownika"],
  ]],
];

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 1) => (v == null || v === "" || !Number.isFinite(Number(v)) ? "—" : Number(v).toLocaleString("pl-PL", { minimumFractionDigits: d, maximumFractionDigits: d }));
const kw = (w) => (w == null ? "—" : `${num(w / 1000, 1)} kW`);
const deg = (v, d = 1) => (v == null ? "—" : `${num(v, d)} °C`);
const signed = (v) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${num(Math.abs(v), Number.isInteger(Number(v)) ? 0 : 1)}`;
const hm = (min) => { const m = Math.round(Number(min) || 0); return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min`; };
const clock = (iso) => (iso ? String(iso).slice(11, 16) : "—");
const dayMonth = (iso) => (iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}` : "—");
const stamp = (iso) => `${dayMonth(iso)}, ${clock(iso)}`;
const plural = (n, one, few, many) => (n === 1 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? few : many);

function tempColor(t) {
  if (t == null) return "#334155";
  const x = Math.min(Math.max((t - 15) / 50, 0), 1);
  const stops = [[0, [0, 120, 220]], [0.45, [38, 150, 130]], [0.7, [214, 150, 30]], [1, [214, 76, 50]]];
  for (let i = 1; i < stops.length; i++) {
    if (x <= stops[i][0]) {
      const [x0, c0] = stops[i - 1], [x1, c1] = stops[i];
      const f = (x - x0) / (x1 - x0);
      return `rgb(${c0.map((v, k) => Math.round(v + (c1[k] - v) * f)).join(",")})`;
    }
  }
  return "rgb(214,76,50)";
}

// an open app keeps the code it loaded; a new file is served under another ?v=<hash> (see heating.js)
let LOADED_URL = null;
function servedUrl(hass) {
  for (const p of Object.values((hass && hass.panels) || {})) {
    const c = p && p.config && p.config._panel_custom;
    if (c && c.name === ELEMENT) return c.module_url || c.js_url || "";
  }
  return "";
}
function store(key, value) {
  try {
    if (value === undefined) return sessionStorage.getItem(key);
    if (value === null) sessionStorage.removeItem(key); else sessionStorage.setItem(key, value);
  } catch (e) { /* private mode / blocked storage */ }
  return null;
}

// Breakers of the distribution board (breakers.py): the main one is never offered, the others say what they are
const breakersOf = (states) => {
  const id = Object.keys(states || {}).find((x) => x.startsWith("sensor.") && x.endsWith("_sensor_map"));
  const { main = [], other = [] } = (id && states[id].attributes.breakers) || {};
  return { main, note: (e) => (main.includes(e) ? " — wyłącznik główny domu, nie wybieraj" : other.includes(e) ? " — wyłącznik w rozdzielnicy" : "") };
};

class SmartingHomeHeatPumpPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._data = null;
    this._error = "";
    this._view = "overview";
    this._want = {};            // role → value chosen with − / +, not sent yet
    this._chart = null;
    this._chartTs = 0;
    this._msg = null;
    this._busy = false;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (hass && hass.panels !== this._panelsRef) { this._panelsRef = hass.panels; this._checkVersion(); }
    if (first) { this._renderShell(); this._load(); }
  }

  set narrow(v) {
    this._narrow = v;
    const b = this.shadowRoot.querySelector(".menu-btn");
    if (b) b.classList.toggle("show", !!v);
  }

  connectedCallback() {
    this._timer = setInterval(() => { if (!document.hidden) this._load(); }, REFRESH_MS);
    this._onFs = () => this._fsChanged();
    this._onResize = () => { const n = this._small(); if (n !== this._wasSmall) { this._wasSmall = n; this._renderBody(); } };
    this._onVis = () => { if (!document.hidden) { this._load(); if (this._isFs()) this._wake(true); } };
    document.addEventListener("fullscreenchange", this._onFs);
    document.addEventListener("webkitfullscreenchange", this._onFs);
    document.addEventListener("visibilitychange", this._onVis);
    window.addEventListener("resize", this._onResize);
    if (store(CSSFS_KEY)) { store(CSSFS_KEY, null); this._setCssFs(true); }
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    document.removeEventListener("fullscreenchange", this._onFs);
    document.removeEventListener("webkitfullscreenchange", this._onFs);
    document.removeEventListener("visibilitychange", this._onVis);
    window.removeEventListener("resize", this._onResize);
    if (this._cssFs) this._setCssFs(false);
    this._wake(false);
  }

  _small() {
    const w = (this.getBoundingClientRect && this.getBoundingClientRect().width) || window.innerWidth;
    return w < 760;
  }

  // ── a newer panel on the server ──────────────────────────────────────────
  _checkVersion() {
    const url = servedUrl(this._hass);
    if (!url) return;
    if (LOADED_URL === null) { LOADED_URL = url; return; }
    if (url === LOADED_URL || this._stale) return;
    this._stale = true;
    if (this._view !== "settings" && store(RELOAD_KEY) !== url) {
      store(RELOAD_KEY, url);
      if (this._cssFs) store(CSSFS_KEY, "1");
      setTimeout(() => { if (this.isConnected) location.reload(); }, 1500);
    }
    const el = this.shadowRoot.getElementById("upd");
    if (el) el.hidden = false;
  }

  // ── full screen (wall tablet): the panel alone, the screen kept awake ────
  _isFs() {
    if (this._cssFs) return true;
    const root = this.getRootNode && this.getRootNode();
    const own = root && (root.fullscreenElement || root.webkitFullscreenElement);
    return own === this || !!(document.fullscreenElement || document.webkitFullscreenElement);
  }

  _toggleFullscreen() {
    const native = document.fullscreenElement || document.webkitFullscreenElement;
    if (this._cssFs || native) {
      if (this._cssFs) this._setCssFs(false);
      const exit = native && (document.exitFullscreen || document.webkitExitFullscreen);
      if (exit) { const p = exit.call(document); if (p && p.catch) p.catch(() => {}); }
      return;
    }
    const req = this.requestFullscreen || this.webkitRequestFullscreen;
    if (!req) { this._setCssFs(true); return; }      // the HA app on iPhone / iPad has no Fullscreen API
    try {
      const p = req.call(this, { navigationUI: "hide" });
      if (p && p.catch) p.catch(() => this._setCssFs(true));
      setTimeout(() => { if (!this._isFs()) this._setCssFs(true); }, 1000);
    } catch (e) {
      this._setCssFs(true);
    }
  }

  _setCssFs(on) {
    this._cssFs = !!on;
    this.toggleAttribute("data-fs", this._cssFs);
    if (this._cssFs && !this._onKey) {
      this._onKey = (e) => { if (e.key === "Escape") this._setCssFs(false); };
      document.addEventListener("keydown", this._onKey);
    } else if (!this._cssFs && this._onKey) {
      document.removeEventListener("keydown", this._onKey);
      this._onKey = null;
    }
    this._fsChanged();
  }

  _fsChanged() {
    const on = this._isFs();
    const b = this.shadowRoot.getElementById("fs");
    if (b) { b.textContent = on ? "✕" : "⛶"; b.title = on ? "Zamknij pełny ekran" : "Pełny ekran"; }
    this._wake(on);
  }

  async _wake(on) {
    try {
      if (on && "wakeLock" in navigator) {
        if (!this._lock || this._lock.released) this._lock = await navigator.wakeLock.request("screen");
      } else if (this._lock) {
        await this._lock.release();
        this._lock = null;
      }
    } catch (e) {
      this._lock = null;
    }
  }

  // ── data ─────────────────────────────────────────────────────────────────
  async _load() {
    if (!this._hass || this._busy) return;
    try {
      this._data = await this._hass.callWS({ type: "smartinghome/heat_pump/status" });
      this._error = "";
    } catch (e) {
      this._error = (e && (e.message || e.code)) || String(e);
    }
    if (this._view === "overview" && Date.now() - this._chartTs > CHART_REFRESH_MS) this._loadChart();
    this._refresh();
  }

  _refresh() {
    if (this._view === "settings" && this._drawn === "settings") return;     // a form: never redrawn under the fingers
    if (this._editing()) return;
    this._renderBody();
  }

  _editing() {
    const f = this.shadowRoot.activeElement;
    if (!f || !(f.tagName === "SELECT" || (f.tagName === "INPUT" && f.type !== "checkbox"))) return false;
    return Date.now() - (this._touched || 0) < EDIT_HOLD_MS;
  }

  async _send(msg, done) {
    if (this._busy) return false;
    this._busy = true;
    let ok = false;
    try {
      this._data = await this._hass.callWS(msg);
      this._say(done || "Zapisano", false);
      ok = true;
    } catch (e) {
      this._say((e && (e.message || e.code)) || String(e), true);
    }
    this._busy = false;
    return ok;
  }

  _say(text, bad) {
    this._msg = { text, bad };
    clearTimeout(this._msgTimer);
    this._msgTimer = setTimeout(() => { this._msg = null; this._showMsg(); }, bad ? 12000 : 4000);
    this._showMsg();
  }

  _showMsg() {
    const el = this.shadowRoot.getElementById("toast");
    if (!el) return;
    el.hidden = !this._msg;
    el.className = `toast ${this._msg && this._msg.bad ? "bad" : ""}`;
    el.textContent = this._msg ? this._msg.text : "";
  }

  async _loadChart() {
    const ents = (this._data && this._data.config && this._data.config.entities) || {};
    const power = ents.meter_power || ents.power_el;
    const ids = [...TEMPS.map(([role]) => ents[role]), ents.outdoor, power].filter(Boolean);
    this._chartTs = Date.now();
    if (!ids.length) { this._chart = null; return; }
    const end = Date.now(), start = end - CHART_HOURS * 3600 * 1000;
    try {
      const res = await this._hass.callWS({
        type: "history/history_during_period", start_time: new Date(start).toISOString(), end_time: new Date(end).toISOString(),
        entity_ids: [...new Set(ids)], minimal_response: true, no_attributes: true, significant_changes_only: false,
      });
      this._chart = { start: start / 1000, end: end / 1000, res };
    } catch (e) {
      this._chart = { error: (e && e.message) || String(e) };
    }
    if (this._view === "overview") this._refresh();
  }

  // ── frame ────────────────────────────────────────────────────────────────
  _renderShell() {
    this.shadowRoot.innerHTML = `
      <style>
        :host { display:block; height:100%; color-scheme:dark; }
        * { box-sizing:border-box; margin:0; padding:0; }
        .wrap { min-height:100vh; background:linear-gradient(135deg,#0a1628 0%,#111d35 50%,#0d1f3c 100%);
          color:#e0e6ed; font-family:'Inter','Segoe UI',system-ui,sans-serif; }
        .header { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap;
          padding:10px 20px; background:rgba(255,255,255,0.03); border-bottom:1px solid rgba(255,255,255,0.06);
          position:sticky; top:0; z-index:10; backdrop-filter:blur(8px); }
        .hl { display:flex; align-items:center; gap:10px; min-width:0; }
        .menu-btn { display:none; background:none; border:none; color:#a0aec0; font-size:20px; cursor:pointer; padding:4px 6px; border-radius:6px; }
        .menu-btn.show { display:block; }
        h1 { font-size:17px; font-weight:700; color:#e0f2fe; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
        .sub { font-size:11px; color:#8899aa; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
        .hr { display:flex; align-items:center; gap:6px; flex-wrap:wrap; }
        .seg { display:inline-flex; flex-wrap:wrap; background:rgba(0,0,0,0.25); border-radius:8px; padding:2px; }
        .seg button { border:none; background:transparent; color:#8899aa; font:inherit; font-size:12px; padding:6px 11px; border-radius:6px; cursor:pointer; }
        .seg button.on { background:rgba(0,212,255,0.14); color:#7ddcff; font-weight:600; }
        .btn { background:rgba(255,255,255,0.05); border:1px solid rgba(255,255,255,0.1); color:#cbd5e1; font:inherit; font-size:12px;
          padding:6px 11px; border-radius:8px; cursor:pointer; }
        .btn:hover { background:rgba(0,212,255,0.12); color:#7ddcff; }
        .btn.primary { background:linear-gradient(135deg,#00b4dc,#0078c8); color:#fff; font-weight:700; border:none; }
        .btn.danger { background:rgba(231,76,60,0.16); border-color:rgba(231,76,60,0.55); color:#fecaca; }
        .btn:disabled, .seg button:disabled { opacity:.45; cursor:not-allowed; }
        button:focus-visible, input:focus-visible, select:focus-visible, summary:focus-visible, rect:focus-visible { outline:2px solid #7ddcff; outline-offset:2px; }
        .content { padding:16px 20px 40px; max-width:1400px; margin:0 auto; }
        .card { background:rgba(20,30,48,0.45); border:1px solid rgba(255,255,255,0.07); border-radius:14px; padding:16px; min-width:0; }
        .card h3 { font-size:14px; font-weight:600; color:#cbd5e1; margin-bottom:12px; display:flex; justify-content:space-between;
          align-items:baseline; gap:4px 8px; flex-wrap:wrap; }
        .card h3 small { font-weight:400; color:#8899aa; font-size:11px; }
        .card h4 { font-size:12px; font-weight:600; color:#a0aec0; margin:14px 0 8px; }
        .grid { display:grid; gap:14px; margin-top:14px; }
        .kpis { grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); }
        .cols { grid-template-columns:repeat(auto-fit,minmax(min(100%,430px),1fr)); }
        .kpi .lbl { font-size:12px; color:#8899aa; }
        .kpi .val { font-size:28px; font-weight:700; margin:4px 0 2px; }
        .kpi .val small { font-size:14px; font-weight:500; color:#8899aa; margin-left:4px; }
        .kpi .note { font-size:12px; color:#8899aa; line-height:1.45; }
        .chips { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-bottom:10px; }
        .chip { display:inline-flex; align-items:center; gap:7px; padding:6px 12px; border-radius:999px; font-size:13px; color:#cbd5e1;
          background:rgba(20,30,48,0.6); border:1px solid rgba(255,255,255,0.08); }
        .chip b { color:#fff; font-weight:600; }
        .chip.ghost { background:transparent; border-color:transparent; color:#64748b; margin-left:auto; font-size:12px; }
        .chip.good { border-color:rgba(46,204,113,0.45); } .chip.warn { border-color:rgba(247,183,49,0.5); }
        .led { width:9px; height:9px; border-radius:50%; display:inline-block; flex:none; }
        .alarm { border-radius:10px; padding:9px 12px; font-size:13px; line-height:1.45; margin-bottom:8px;
          background:rgba(0,212,255,0.07); border:1px solid rgba(0,212,255,0.25); }
        .alarm.warn { background:rgba(247,183,49,0.08); border-color:rgba(247,183,49,0.4); }
        .alarm.err { background:rgba(231,76,60,0.14); border-color:rgba(231,76,60,0.55); }
        .alarm b { color:#fff; } .alarm .act { color:#a0aec0; }
        .banner { border-radius:12px; padding:12px 14px; font-size:13px; line-height:1.55; background:rgba(0,212,255,0.07); border:1px solid rgba(0,212,255,0.25); }
        .banner.warn { background:rgba(247,183,49,0.08); border-color:rgba(247,183,49,0.35); }
        .banner.err { background:rgba(231,76,60,0.1); border-color:rgba(231,76,60,0.45); }
        .banner b { color:#fff; } .banner .btn { margin-top:10px; }
        .scene { padding:8px; } .scene svg { width:100%; height:auto; display:block; max-height:62vh; }
        svg text { fill:#94a3b8; font-size:12px; font-family:inherit; }
        svg .t1 { fill:#f1f5f9; font-size:26px; font-weight:700; } svg .t2 { fill:#e0e6ed; font-size:16px; font-weight:600; }
        svg .t3 { fill:#a0aec0; font-size:13px; } svg .tc { fill:#f1f5f9; font-size:44px; font-weight:800; }
        svg.sm .t1 { font-size:33px; } svg.sm .t2 { font-size:22px; } svg.sm .t3 { font-size:19px; } svg.sm .tc { font-size:60px; }
        svg .in { paint-order:stroke; stroke:#0a1628; stroke-width:4px; stroke-linejoin:round; }
        .pc { fill:none; stroke:#0a1322; stroke-width:13; stroke-linecap:round; stroke-linejoin:round; }
        .pp { fill:none; stroke-width:7; stroke-linecap:round; stroke-linejoin:round; }
        .pf { fill:none; stroke:rgba(255,255,255,0.85); stroke-width:2.5; stroke-linecap:round; stroke-dasharray:3 15; animation:flow 1s linear infinite; }
        .spin { transform-box:fill-box; transform-origin:center; animation:spin 1.4s linear infinite; }
        @keyframes flow { to { stroke-dashoffset:-18; } }
        @keyframes spin { to { transform:rotate(360deg); } }
        .row { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:8px 12px; align-items:center; padding:10px 0; border-bottom:1px solid rgba(255,255,255,0.05); }
        .row:last-child { border-bottom:none; }
        .row .nm { font-size:14px; color:#e0e6ed; } .row .nm span { display:block; font-size:12px; color:#8899aa; line-height:1.45; margin-top:2px; }
        .row .full { grid-column:1/-1; }
        .stp { display:inline-flex; align-items:center; gap:6px; }
        .stp button.pm { width:40px; height:40px; border-radius:10px; font-size:20px; padding:0; }
        .stp b { min-width:76px; text-align:center; font-size:20px; } .stp b small { font-size:12px; color:#8899aa; font-weight:500; }
        .stp.want b { color:#7ddcff; }
        .sw { position:relative; width:52px; height:30px; border-radius:15px; border:none; background:#334155; cursor:pointer; flex:none; }
        .sw::after { content:""; position:absolute; top:3px; left:3px; width:24px; height:24px; border-radius:50%; background:#e2e8f0; transition:left .15s; }
        .sw.on { background:#0c9f62; } .sw.on::after { left:25px; } .sw:disabled { opacity:.45; cursor:not-allowed; }
        .hint { font-size:12px; color:#8899aa; line-height:1.55; margin-top:8px; } .hint b { color:#e0e6ed; }
        ul.plain { list-style:none; font-size:13px; line-height:1.5; color:#cbd5e1; } ul.plain li { padding:3px 0; } ul.plain b { color:#fff; }
        .scroll { overflow-x:auto; }
        table { width:100%; border-collapse:collapse; font-size:13px; font-variant-numeric:tabular-nums; }
        th { text-align:right; color:#8899aa; font-weight:500; padding:7px 8px; border-bottom:1px solid rgba(255,255,255,0.08); white-space:nowrap; }
        td { text-align:right; padding:7px 8px; border-bottom:1px solid rgba(255,255,255,0.04); white-space:nowrap; }
        th:first-child, td:first-child { text-align:left; color:#cbd5e1; }
        .chart { position:relative; } .chart svg { width:100%; height:auto; display:block; }
        .chart .ttl { font-size:12px; color:#a0aec0; margin:10px 0 2px; }
        .legend { display:flex; gap:6px 14px; flex-wrap:wrap; font-size:12px; color:#a0aec0; margin-top:6px; }
        .legend i { display:inline-block; width:14px; height:3px; border-radius:2px; margin-right:6px; vertical-align:3px; }
        .bar { transition:opacity .1s; } .hit:hover + .bar, .hit:focus + .bar { opacity:.75; }
        .tip { position:absolute; pointer-events:none; z-index:5; background:#0b1526; border:1px solid rgba(255,255,255,0.18); border-radius:8px;
          padding:7px 10px; font-size:12px; line-height:1.5; color:#a0aec0; white-space:nowrap; box-shadow:0 8px 24px rgba(0,0,0,.45); }
        .tip b { color:#fff; font-size:13px; } .tip i { display:inline-block; width:12px; height:3px; border-radius:2px; margin-right:6px; vertical-align:3px; }
        .logl { font-size:13px; line-height:1.5; max-height:280px; overflow:auto; } .logl div { padding:4px 0; border-bottom:1px solid rgba(255,255,255,0.04); }
        .logl span { color:#8899aa; margin-right:8px; font-variant-numeric:tabular-nums; }
        details { margin-top:10px; } details summary { cursor:pointer; color:#a0aec0; font-size:13px; }
        .inline { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-top:10px; } .inline input { width:150px; }
        input, select { padding:9px 10px; background:rgba(255,255,255,0.05); border:1px solid rgba(255,255,255,0.14); border-radius:8px; color:#fff; font:inherit; font-size:14px; width:100%; }
        input[type=checkbox] { width:18px; height:18px; flex:none; accent-color:#00b4dc; } select option { background:#1e293b; }
        .grid2 { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr)); gap:12px; }
        label.f { display:flex; flex-direction:column; gap:5px; font-size:13px; color:#cbd5e1; } label.f .h { font-size:12px; color:#8899aa; line-height:1.4; }
        label.chk { display:flex; gap:10px; align-items:flex-start; font-size:14px; line-height:1.45; cursor:pointer; padding:6px 0; }
        label.chk .h { display:block; font-size:12px; color:#8899aa; }
        .actions { position:sticky; bottom:0; display:flex; gap:8px; justify-content:flex-end; align-items:center; padding:12px 0; margin-top:8px;
          background:linear-gradient(transparent, #0e1a30 35%); } .actions .btn { padding:10px 18px; font-size:14px; }
        .toast { position:fixed; left:50%; bottom:24px; transform:translateX(-50%); z-index:100002; max-width:min(92vw,560px); padding:11px 16px; border-radius:10px;
          font-size:14px; background:#0f5132; color:#eafff3; box-shadow:0 10px 30px rgba(0,0,0,.5); } .toast.bad { background:#7f1d1d; color:#ffe4e4; } .toast[hidden] { display:none; }
        .upd { display:flex; align-items:center; justify-content:center; gap:10px; padding:8px 16px; font-size:13px; color:#fde68a;
          background:rgba(247,183,49,0.12); border-bottom:1px solid rgba(247,183,49,0.25); } .upd[hidden] { display:none; }
        .modal-bg { position:fixed; inset:0; z-index:100001; background:rgba(5,10,20,0.74); display:flex; align-items:center; justify-content:center; padding:16px; }
        .modal { width:min(500px,100%); max-height:calc(100% - 32px); overflow:auto; background:#111d35; border:1px solid rgba(255,255,255,0.14); border-radius:16px; padding:20px; }
        .modal h4 { margin:0 0 12px; font-size:19px; color:#fff; } .modal p { margin:0 0 10px; font-size:14px; line-height:1.55; color:#cbd5e1; } .modal p b { color:#fff; }
        .modal .mbtns { display:flex; gap:10px; justify-content:flex-end; flex-wrap:wrap; margin-top:6px; } .modal .mbtns .btn { padding:10px 16px; font-size:14px; }
        .muted { color:#8899aa; } .foot { font-size:12px; color:#64748b; margin-top:18px; line-height:1.6; }
        :host(:fullscreen) { overflow-y:auto; background:#0a1628; }
        :host([data-fs]) { position:fixed; inset:0; z-index:99999; height:auto; overflow-y:auto; -webkit-overflow-scrolling:touch; background:#0a1628;
          padding:env(safe-area-inset-top,0px) env(safe-area-inset-right,0px) env(safe-area-inset-bottom,0px) env(safe-area-inset-left,0px); }
        :host([data-fs]) .menu-btn { display:none !important; }
        @media (prefers-reduced-motion: reduce) { .pf, .spin { animation:none; } .sw::after { transition:none; } }
        @media (max-width:760px) { .header { padding:8px 12px; } .content { padding:12px 12px 32px; } .kpi .val { font-size:24px; }
          .kpis { grid-template-columns:repeat(2,minmax(0,1fr)); } .kpi { padding:12px; } .chip.ghost { margin-left:0; } .scene svg { max-height:none; } }
      </style>
      <div class="wrap">
        <div class="header">
          <div class="hl"><button class="menu-btn" title="Menu" aria-label="Menu">☰</button>
            <div style="min-width:0"><h1 id="title">Pompa ciepła</h1><div class="sub" id="sub">Smarting HOME</div></div></div>
          <div class="hr">
            <div class="seg" id="views"><button data-view="overview" class="on">Przegląd</button><button data-view="energy">Energia i koszt</button><button data-view="settings">Ustawienia</button></div>
            <button class="btn" id="refresh" title="Odśwież" aria-label="Odśwież">⟳</button>
            <button class="btn" id="fs" title="Pełny ekran" aria-label="Pełny ekran">⛶</button>
          </div>
        </div>
        <div class="upd" id="upd" hidden>Jest nowsza wersja panelu. <button class="btn" id="updbtn">Odśwież</button></div>
        <div class="content" id="body"><div class="banner">Wczytywanie…</div></div>
        <div class="toast" id="toast" role="status" hidden></div>
      </div>`;
    const root = this.shadowRoot;
    root.querySelector(".menu-btn").addEventListener("click", () =>
      this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true })));
    root.querySelector(".menu-btn").classList.toggle("show", !!this._narrow);
    root.querySelectorAll("#views button").forEach((b) => b.addEventListener("click", () => this._open(b.dataset.view)));
    root.querySelector("#refresh").addEventListener("click", () => { this._chartTs = 0; this._load(); });
    root.querySelector("#fs").addEventListener("click", () => this._toggleFullscreen());
    root.querySelector("#updbtn").addEventListener("click", () => { if (this._cssFs) store(CSSFS_KEY, "1"); location.reload(); });
    const body = root.getElementById("body");
    body.addEventListener("click", (e) => {
      const b = e.target.closest("[data-act]");
      if (b && !b.disabled) this._onAction(b.dataset.act, b.dataset);
    });
    body.addEventListener("submit", (e) => e.preventDefault());
    for (const ev of ["input", "focusin"]) body.addEventListener(ev, () => { this._touched = Date.now(); });
    body.addEventListener("pointermove", (e) => this._hover(e));
    body.addEventListener("pointerleave", () => this._tip(null), true);
    body.addEventListener("focusin", (e) => { if (e.target.dataset && e.target.dataset.tip) this._tipFor(e.target); });
    if (this._cssFs) this._fsChanged();
  }

  _open(view) {
    this._view = view;
    this._drawn = null;
    this.shadowRoot.querySelectorAll("#views button").forEach((x) => x.classList.toggle("on", x.dataset.view === view));
    if (view === "overview") this._chartTs = 0;
    this._renderBody();
    this._load();
  }

  _renderBody() {
    const body = this.shadowRoot.getElementById("body");
    if (!body) return;
    const title = this.shadowRoot.getElementById("title");
    if (title && this._data) title.textContent = this._name();
    const sub = this.shadowRoot.getElementById("sub");
    if (sub && this._data) sub.textContent = `${((this._data.status || {}).r || {}).model ? `${this._data.status.r.model} · ` : ""}Smarting HOME`;
    const html = this._viewHtml();
    if (html === this._html && this._drawn === this._view) return;
    const opened = [...body.querySelectorAll("details[id]")].filter((d) => d.open).map((d) => d.id);
    body.innerHTML = html;
    opened.forEach((id) => { const d = body.querySelector(`#${id}`); if (d) d.open = true; });
    this._html = html;
    this._drawn = this._view;
  }

  _name() { return (this._data && this._data.config && this._data.config.name) || "Pompa ciepła"; }

  _viewHtml() {
    const d = this._data;
    if (!d) return `<div class="banner ${this._error ? "err" : ""}">${this._error ? `Brak połączenia z modułem: ${esc(this._error)}` : "Wczytywanie…"}</div>`;
    const lost = this._error ? `<div class="alarm warn">Nie udało się odświeżyć danych: ${esc(this._error)}</div>` : "";
    if (this._view === "settings") return lost + this._settingsHtml(d);
    if (!d.status || !d.status.state) {
      return `${lost}<div class="banner"><b>${d.detected ? "Pierwszy odczyt za chwilę" : "Nie znaleziono pompy ciepła"}</b><br>${d.detected ? "Panel zbiera dane z pompy." :
        "W Home Assistant nie ma integracji, w której moduł rozpoznaje pompę ciepła. Jeśli pompa jest podłączona, wskaż jej encje w ustawieniach tego panelu."}</div>`;
    }
    return lost + (this._view === "energy" ? this._energyHtml(d) : this._overviewHtml(d));
  }

  // ── overview ─────────────────────────────────────────────────────────────
  _overviewHtml(d) {
    const s = d.status;
    const alarms = (s.alarms || []).map((a) => `<div class="alarm ${LEVEL_CLASS[a.level] || ""}">${LEVEL_ICON[a.level] || "🔵"} <b>${esc(a.title)}.</b> ${esc(a.message)}
      ${a.action ? `<span class="act">${esc(a.action)}</span>` : ""}</div>`).join("");
    return `${alarms}${this._chipsHtml(d)}<div class="card scene">${this._sceneSvg(s)}</div>${this._kpisHtml(d)}
      <div class="grid cols"><div class="card">${this._controlHtml(d)}</div><div class="card">${this._autoHtml(d)}</div></div>
      <div class="grid"><div class="card"><h3>Ostatnia doba <small>historia z Home Assistant</small></h3>${this._chartsHtml()}</div></div>
      <div class="grid"><div class="card"><h3>Dziennik</h3>${this._logHtml(d)}</div></div>`;
  }

  _chipsHtml(d) {
    const s = d.status, st = s.state, p = s.price || {}, sun = s.solar || {};
    const chips = [`<span class="chip"><i class="led" style="background:${STATE_COLOR[st.key] || "#94a3b8"}"></i><b>${esc(st.label)}</b>${st.detail && !["dhw", "heating", "idle"].includes(st.key) ? ` ${esc(st.detail)}` : ""}</span>`];
    if (p.price) chips.push(`<span class="chip ${p.zone === "cheap" ? "good" : p.zone === "dear" ? "warn" : ""}">${ZONE_TEXT[p.zone] || ""} <b>${num(p.price, 2)} zł/kWh</b></span>`);
    if (sun.pv_w != null) chips.push(`<span class="chip">Słońce <b>${kw(sun.pv_w)}</b>${sun.export_w != null ? ` do sieci ${kw(sun.export_w)}` : ""}</span>`);
    if (s.dhw_now) chips.push(`<span class="chip good">Podgrzewanie wody <b>do ${num(d.config.control.dhw_boost, 0)} °C</b></span>`);
    chips.push(`<span class="chip ghost">odczyt ${clock(s.updated)}</span>`);
    return `<div class="chips">${chips.join("")}</div>`;
  }

  _has(role) {
    const d = this._data;
    return !!((d.config.entities || {})[role]) && ((d.status || {}).r || {})[role] !== undefined;
  }

  _sceneSvg(s) {
    const r = s.r || {}, key = s.state.key, small = this._small();
    const on = ["dhw", "heating", "running", "disinfection"].includes(key), frost = key === "defrost";
    const toDhw = on && (r.valve === "dhw" || key === "dhw" || key === "disinfection");
    const toHeat = on && !toDhw;
    const tank = this._has("dhw"), buffer = this._has("buffer_top"), loop = r.circ_pump === true || toHeat;
    const W = small ? 600 : 1200, H = small ? 580 : 400;
    const warm = r.supply != null ? tempColor(r.supply) : on ? tempColor(45) : "#475569";
    const cool = r.return != null ? tempColor(r.return) : on ? tempColor(34) : "#334155";
    const pipe = (path, color, flow) => `<path class="pc" d="${path}"/><path class="pp" d="${path}" stroke="${color}"/>${flow ? `<path class="pf" d="${path}"/>` : ""}`;
    const t = (x, y, cls, text, anchor = "start") => `<text x="${x}" y="${y}" class="${cls}" text-anchor="${anchor}">${text}</text>`;

    const unit = (x, y) => {
      const blades = [0, 120, 240].map((a) => `<path d="M0 0 C 14 -16 18 -40 4 -54 C -14 -52 -20 -24 0 0" transform="rotate(${a})" fill="#8fa3bf"/>`).join("");
      return `<g transform="translate(${x} ${y})" data-part="unit">
        <rect width="240" height="180" rx="14" fill="#1b2a45" stroke="${on ? "#2ecc71" : frost ? "#7dd3fc" : "#3b4d6b"}" stroke-width="2.5"/>
        <circle cx="88" cy="90" r="68" fill="#101c31" stroke="#3b4d6b" stroke-width="2"/>
        <g transform="translate(88 90)"><g class="${on || r.fan > 0 ? "spin" : ""}"><circle r="58" fill="transparent"/>${blades}</g><circle r="9" fill="#cbd5e1"/></g>
        ${[26, 44].map((q) => `<circle cx="88" cy="90" r="${q}" fill="none" stroke="#3b4d6b" stroke-width="1.2"/>`).join("")}
        ${[40, 62, 84, 106, 128].map((q) => `<line x1="176" x2="222" y1="${q}" y2="${q}" stroke="#3b4d6b" stroke-width="4" stroke-linecap="round"/>`).join("")}
        <circle cx="199" cy="154" r="6" fill="${STATE_COLOR[key] || "#94a3b8"}"/>${frost ? t(88, 100, "t1 in", "❄", "middle") : ""}</g>`;
    };
    const cyl = (x, y, w, h, part, top, bottom, title, big, sub, active) => `<g data-part="${part}">
      <linearGradient id="g-${part}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${tempColor(top)}"/><stop offset="1" stop-color="${tempColor(bottom == null ? top : bottom)}"/></linearGradient>
      <rect x="${x}" y="${y}" width="${w}" height="${h}" rx="26" fill="url(#g-${part})" fill-opacity=".62" stroke="${active ? "#2ecc71" : "#4b5f80"}" stroke-width="2.5"/>
      ${t(x + w / 2, y + 28, "t3 in", title, "middle")}${t(x + w / 2, y + h / 2 + 12, "t1 in", big, "middle")}${sub ? t(x + w / 2, y + h - 18, "t3 in", sub, "middle") : ""}</g>`;
    const house = (x, y, w, h) => `<g data-part="house"><path d="M${x} ${y + h * 0.42} L${x + w / 2} ${y} L${x + w} ${y + h * 0.42} V${y + h} H${x} Z" fill="#17243c" stroke="${toHeat ? "#2ecc71" : "#4b5f80"}" stroke-width="2.5" stroke-linejoin="round"/>
      ${t(x + w / 2, y + h * 0.52, "t3", "Dom", "middle")}${r.room != null ? t(x + w / 2, y + h * 0.7, "t1", deg(r.room), "middle") : ""}
      ${[0, 1, 2, 3, 4].map((i) => `<rect x="${x + w / 2 - 44 + i * 18}" y="${y + h * 0.78}" width="13" height="${h * 0.15}" rx="4" fill="${loop ? warm : "#334155"}"/>`).join("")}</g>`;

    const dhwText = s.controls && s.controls.set_dhw_temp && s.controls.set_dhw_temp.value != null ? s.controls.set_dhw_temp.value : r.dhw_target;
    const dhwSub = dhwText != null ? `zadana ${num(dhwText, 0)} °C` : "";
    const heatSub = r.buffer_bottom != null ? `dół ${deg(r.buffer_bottom)}` : r.heating_target != null ? `zadana ${num(r.heating_target, 0)} °C` : "";
    const cop = s.cop != null ? num(s.cop, 1) : "—";
    const power = r.meter_power != null ? r.meter_power : r.power_el;
    let out = `<svg class="${small ? "sm" : ""}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Schemat pompy ciepła: ${esc(s.state.label)}">`;
    if (small) {
      out += pipe(toHeat && buffer ? "M130 232 V300 H310" : "M130 232 V300", warm, on);
      if (tank) out += pipe("M130 300 H110 V372", toDhw ? warm : "#334155", toDhw);
      if (buffer) out += pipe(toHeat ? "M310 300 V372" : "M130 300 H310 V372", toHeat ? warm : "#334155", toHeat) + pipe("M385 450 H450", loop ? warm : "#334155", loop);
      else out += pipe("M130 300 H510 V372", toHeat ? warm : "#334155", toHeat);
      out += unit(20, 56) + t(20, 38, "t2", `Na zewnątrz ${deg(r.outdoor)}`);
      out += t(300, 38, "t3", "COP teraz") + t(300, 96, "tc", cop) + t(300, 136, "t2", `Pobór ${kw(power)}`) + t(300, 166, "t2", `Ciepło ${kw(r.power_heat)}`)
        + (r.supply != null ? t(300, 200, "t3", `zasilanie ${deg(r.supply)}`) : "") + (r.return != null ? t(300, 226, "t3", `powrót ${deg(r.return)}`) : "");
      if (tank) out += cyl(35, 372, 150, 190, "dhw", r.dhw, null, "Ciepła woda", deg(r.dhw), dhwSub, toDhw);
      if (buffer) out += cyl(235, 372, 150, 190, "buffer", r.buffer_top, r.buffer_bottom, "Bufor", deg(r.buffer_top), heatSub, toHeat);
      out += house(435, 372, 150, 190);
    } else {
      out += pipe("M270 250 H470 V352 H600", cool, toHeat);
      if (tank) out += pipe("M600 148 H470 V250", toDhw ? cool : "#26364f", toDhw);
      out += pipe("M270 176 H530", warm, on);
      if (tank) out += pipe("M530 176 V62 H600", toDhw ? warm : "#334155", toDhw);
      out += pipe(buffer ? "M530 176 V262 H600" : "M530 176 V262 H900", toHeat ? warm : "#334155", toHeat);
      if (buffer) out += pipe("M750 262 H900", loop ? warm : "#334155", loop) + pipe("M900 352 H750", loop ? cool : "#26364f", loop);
      else out += pipe("M900 352 H600", toHeat ? cool : "#26364f", toHeat);
      out += `<circle cx="530" cy="176" r="13" fill="#101c31" stroke="${on ? "#2ecc71" : "#64748b"}" stroke-width="2.5"/><path d="M${toDhw ? "524 180 L530 168 L536 180" : "524 172 L530 184 L536 172"} Z" fill="${on ? "#2ecc71" : "#64748b"}"/>`;
      out += unit(30, 120) + t(30, 92, "t2", `Na zewnątrz ${deg(r.outdoor)}`)
        + t(30, 332, "t2", `Pobór prądu ${kw(power)}`) + t(30, 358, "t2", `Oddaje ciepła ${kw(r.power_heat)}`);
      out += t(300, 62, "t3", "COP teraz") + t(300, 106, "tc", cop);
      if (r.supply != null) out += t(290, 160, "t3", `zasilanie ${deg(r.supply)}`);
      if (r.return != null) out += t(290, 278, "t3", `powrót ${deg(r.return)}`);
      if (r.flow != null) out += t(290, 220, "t3", `przepływ ${num(r.flow / 60, 1)} l/min`);
      if (tank) out += cyl(600, 24, 150, 158, "dhw", r.dhw, null, "Ciepła woda", deg(r.dhw), dhwSub, toDhw);
      if (buffer) out += cyl(600, 222, 150, 164, "buffer", r.buffer_top, r.buffer_bottom, "Bufor", deg(r.buffer_top), heatSub, toHeat);
      out += house(900, 120, 250, 262);
    }
    return `${out}</svg>`;
  }

  _kpisHtml(d) {
    const sum = d.summary || {}, t = sum.today || {}, y = sum.yesterday || {}, m30 = sum.last30 || {}, mon = sum.month || {}, f = sum.month_forecast;
    const kpi = (lbl, val, unit, note) => `<div class="card kpi"><div class="lbl">${lbl}</div><div class="val">${val}<small>${unit}</small></div><div class="note">${note}</div></div>`;
    const cops = [y.cop != null ? `wczoraj ${num(y.cop, 1)}` : "", m30.cop != null ? `30 dni ${num(m30.cop, 1)}` : ""].filter(Boolean).join(" · ");
    const starts = Math.round(t.starts || 0), defrosts = Math.round(t.defrosts || 0);
    return `<div class="grid kpis">
      ${kpi("COP dzisiaj", num(t.cop, 1), "", cops || "ile ciepła z 1 kWh prądu")}
      ${kpi("Prąd dzisiaj", num(t.el, 1), "kWh", `${num(t.cost, 2)} zł${t.pv ? ` · ze słońca ${num(t.pv, 1)} kWh` : ""}`)}
      ${kpi("Ciepło dzisiaj", num(t.heat, 1), "kWh", `woda ${hm(t.dhw_min)} · dom ${hm(t.heat_min)}`)}
      ${kpi("Praca sprężarki", hm(t.run_min), "", `${starts} ${plural(starts, "włączenie", "włączenia", "włączeń")}${defrosts ? ` · ${defrosts}× odszranianie` : ""}`)}
      ${kpi("Ten miesiąc", num(mon.cost, 0), "zł", `${num(mon.el, 0)} kWh${f ? ` · cały miesiąc ok. ${num(f.cost, 0)} zł` : ""}`)}</div>`;
  }

  // ── control ──────────────────────────────────────────────────────────────
  _stepped(ctl, from, dir) {
    const step = Number(ctl.step) || 1;
    let v = Math.round((Number(from) + dir * step) / step) * step;
    if (ctl.min != null) v = Math.max(v, ctl.min);
    if (ctl.max != null) v = Math.min(v, ctl.max);
    return Number(v.toFixed(2));
  }

  _shown(role) {               // in automatic work the household's temperature, otherwise what the pump has
    const s = this._data.status, ctl = s.controls[role];
    const ch = role === "set_dhw_temp" ? "dhw" : role === "set_heating_temp" || role === "set_heating_shift" ? "heat" : null;
    return ch && s.mode === "auto" && s.base && s.base[ch] != null ? s.base[ch] : ctl.value;
  }

  _stepperHtml(role) {
    const ctl = this._data.status.controls[role], now = this._shown(role);
    const want = this._want[role], v = want != null ? want : now;
    const off = v == null || this._busy ? "disabled" : "", changed = want != null && want !== now;
    return `<span class="stp ${changed ? "want" : ""}"><button class="btn pm" data-act="step" data-role="${role}" data-dir="-1" aria-label="Mniej" ${off}>−</button>
      <b>${v == null ? "—" : num(v, Number.isInteger(Number(v)) ? 0 : 1)} <small>°C</small></b>
      <button class="btn pm" data-act="step" data-role="${role}" data-dir="1" aria-label="Więcej" ${off}>+</button>
      ${changed ? `<button class="btn primary" data-act="apply" data-role="${role}">Ustaw</button>` : ""}</span>`;
  }

  _controlHtml(d) {
    const s = d.status, c = s.controls || {}, r = s.r || {}, allow = d.config.control.allow, admin = d.admin;
    const head = `<h3>Sterowanie</h3>`;
    if (!Object.keys(c).length) return `${head}<div class="banner">Ta pompa nie udostępnia w Home Assistant żadnych nastaw — panel pokazuje odczyty.</div>`;
    if (!allow) {
      return `${head}<div class="banner"><b>Panel tylko pokazuje odczyty.</b> Niczego nie zmieni w pompie, dopóki administrator na to nie pozwoli.
        ${admin ? `<br><button class="btn primary" data-act="allow">Włącz sterowanie</button>` : ""}</div>`;
    }
    const rows = [];
    if (c.set_dhw_temp) {
      const boost = num(d.config.control.dhw_boost, 0), auto = s.mode === "auto" || s.dhw_now;
      rows.push(`<div class="row"><div class="nm">Ciepła woda<span>teraz ${deg(r.dhw)}${auto && c.set_dhw_temp.value != null ? ` · w pompie ustawione ${num(c.set_dhw_temp.value, 0)} °C` : ""}</span></div>${this._stepperHtml("set_dhw_temp")}
        <div class="full">${s.dhw_now ? `<button class="btn" data-act="dhwnow" data-on="0">Przerwij podgrzewanie</button>`
          : `<button class="btn" data-act="dhwnow" data-on="1" ${r.set_dhw_on === false || r.set_power === false ? "disabled" : ""}>Podgrzej wodę teraz do ${boost} °C</button>`}</div></div>`);
    }
    const heat = s.heat_note ? null : c.set_heating_shift ? "set_heating_shift" : c.set_heating_temp ? "set_heating_temp" : null;
    if (heat) {
      rows.push(`<div class="row"><div class="nm">${heat === "set_heating_shift" ? "Przesunięcie krzywej grzewczej" : "Ogrzewanie"}<span>${r.buffer_top != null ? `bufor teraz ${deg(r.buffer_top)}` : r.supply != null ? `zasilanie teraz ${deg(r.supply)}` : "temperatura wody grzewczej"}</span></div>${this._stepperHtml(heat)}</div>`);
    } else if (c.set_heating_temp) {
      rows.push(`<div class="row"><div class="nm">Ogrzewanie<span>${esc(s.heat_note)}.</span></div></div>`);
    }
    if (admin && c.set_heating_mode && c.set_heating_mode.options.length) {
      const m = c.set_heating_mode;
      rows.push(`<div class="row"><div class="nm">Temperatura ogrzewania według<span>zmienia sposób pracy pompy</span></div><div class="seg">${m.options.map((o) =>
        `<button data-act="select" data-role="set_heating_mode" data-value="${esc(o)}" class="${o === m.value ? "on" : ""}">${esc(o)}</button>`).join("")}</div></div>`);
    }
    if (admin) {
      for (const role of SWITCHES) {
        if (!c[role]) continue;
        const v = c[role].value;
        rows.push(`<div class="row"><div class="nm">${esc(d.roles[role].label)}<span>${v == null ? "brak odczytu" : v ? "włączone" : "wyłączone"}</span></div>
          <button class="sw ${v ? "on" : ""}" role="switch" aria-checked="${!!v}" aria-label="${esc(d.roles[role].label)}" data-act="switch" data-role="${role}" ${v == null ? "disabled" : ""}></button></div>`);
      }
      const more = ["set_dhw_hyst", "set_heating_off_above"].filter((role) => c[role]);
      if (more.length) {
        rows.push(`<details id="more"><summary>Więcej nastaw pompy</summary>${more.map((role) =>
          `<div class="row"><div class="nm">${esc(d.roles[role].label)}</div>${this._stepperHtml(role)}</div>`).join("")}</details>`);
      }
    }
    return head + rows.join("");
  }

  _autoHtml(d) {
    const s = d.status, c = d.config.control, p = s.price || {}, admin = d.admin, auto = c.mode === "auto";
    const sun = (s.solar || {}).pv_w != null, heat = !s.heat_note, w = signed;
    let html = `<h3>Tryb automatyczny ${d.features.auto ? "" : "<small>licencja PRO</small>"}</h3>`;
    if (admin) {
      html += `<div class="seg">${[["off", "Wyłączony"], ["auto", "Włączony"]].map(([k, label]) =>
        `<button data-act="mode" data-mode="${k}" class="${c.mode === k ? "on" : ""}" ${k === "auto" && (!c.allow || !d.features.auto) ? "disabled" : ""}>${label}</button>`).join("")}</div>`;
      if (!c.allow) html += `<div class="hint">Najpierw włącz sterowanie pompą.</div>`;
    }
    if (s.locked || (!d.features.auto && auto)) html += `<div class="banner warn" style="margin-top:10px">Tryb automatyczny działa w licencji PRO. Pompa pracuje teraz według własnych ustawień.</div>`;
    if (s.mode === "auto") {
      const plan = s.plan;
      html += `<div class="banner" style="margin-top:10px">${plan ? `<b>Teraz:</b> ${esc(plan.reason)}.${plan.dhw != null ? ` Woda ${num(plan.dhw, 0)} °C.` : ""}${heat && plan.heat != null ? ` Ogrzewanie ${num(plan.heat, 0)} °C.` : ""}`
        : "Pompa jest wyłączona albo nie podaje danych — automat czeka."}</div>`;
      for (const [ch, t] of Object.entries(s.hold || {})) {
        html += `<div class="hint">Ktoś zmienił ręcznie nastawę (${ch === "dhw" ? "ciepła woda" : "ogrzewanie"}). Automat zostawia ją do <b>${clock(t)}</b>.</div>`;
      }
    }
    const li = [];
    if ((p.zone === "flat" || !p.zone) && !c.dhw_comfort && !c.dhw_eco) li.push("<li><b>Przez całą dobę</b> woda ma temperaturę ustawioną przez domowników</li>");
    else if (p.zone === "flat" || !p.zone) li.push(`<li><b>${num(c.day_from, 0)}:00–${num(c.day_to, 0)}:00</b> woda ${w(c.dhw_comfort)} °C, bo przy cieplejszym powietrzu pompa zużywa mniej prądu; w pozostałych godzinach ${w(c.dhw_eco)} °C</li>`);
    else li.push(`<li><b>Tania strefa:</b> woda ${w(c.dhw_comfort)} °C${heat ? `, ogrzewanie ${w(c.heat_cheap)} °C` : ""}</li>`,
      `<li><b>Droga strefa:</b> woda ${w(c.dhw_eco)} °C${heat ? `, ogrzewanie ${w(c.heat_dear)} °C` : ""}</li>`);
    const metered = (s.solar || {}).export_w != null;
    if (sun) li.push(`<li><b>${metered ? "Nadwyżka ze słońca" : "Dużo słońca"}</b> (od ${kw(metered ? c.pv_w : c.pv_alone)} ${metered ? "oddawanych do sieci" : "z dachu, bo bez licznika sieci nie widać nadwyżki"}): woda do ${num(c.dhw_pv, 0)} °C${heat ? `, ogrzewanie ${w(c.heat_pv)} °C` : ""}</li>`);
    if (c.legionella) li.push(`<li><b>Dezynfekcja:</b> ${WEEK[c.legionella_day]}, godz. ${num(c.legionella_hour, 0)}, woda ${num(c.legionella_temp, 0)} °C</li>`);
    html += `<h4>Co robi</h4><ul class="plain">${li.join("")}</ul>
      <div class="hint">Zmiany liczą się od temperatur ustawionych przez domowników. Automat nie zatrzymuje sprężarki, a po wyłączeniu oddaje pompie jej wcześniejsze nastawy.${s.heat_note && s.controls && s.controls.set_heating_temp ? " Ogrzewania teraz nie rusza, bo pompa liczy je z krzywej grzewczej." : ""}</div>`;
    return html;
  }

  _logHtml(d) {
    const log = [...(d.log || [])].reverse();
    if (!log.length) return `<div class="muted" style="font-size:13px">Jeszcze nic się nie wydarzyło. Tu pojawią się zmiany nastaw, alarmy i odczyty licznika.</div>`;
    return `<div class="logl">${log.map((e) => `<div><span>${stamp(e.t)}</span>${esc(e.text)}</div>`).join("")}</div>`;
  }

  // ── charts ───────────────────────────────────────────────────────────────
  _series(entity, scale = 1) {
    const c = this._chart, rows = entity && c && c.res ? c.res[entity] : null;
    const pts = [];
    for (const row of rows || []) {
      const v = parseFloat(row.s ?? row.state), ts = row.lu ?? row.lc;
      if (Number.isFinite(v) && ts != null) pts.push([Math.max(ts, c.start), v * scale]);
    }
    if (pts.length) pts.push([c.end, pts[pts.length - 1][1]]);
    return pts;
  }

  _chartsHtml() {
    const c = this._chart;
    if (!c) return `<div class="muted" style="font-size:13px">Wykres pojawi się, gdy Home Assistant zbierze historię.</div>`;
    if (c.error) return `<div class="muted" style="font-size:13px">Historia niedostępna: ${esc(c.error)}</div>`;
    const ents = this._data.config.entities || {}, powerId = ents.meter_power || ents.power_el;
    const unit = powerId && this._hass.states[powerId] ? this._hass.states[powerId].attributes.unit_of_measurement : "W";
    const charts = [
      { title: "Temperatury", unit: "°C", series: TEMPS.map(([role, name, color]) => ({ name, color, pts: this._series(ents[role]) })) },
      { title: "Pobór prądu", unit: "kW", zero: true, area: true, series: [{ name: "Pobór prądu", color: POWER_COLOR, pts: this._series(powerId, unit === "kW" ? 1 : 0.001) }] },
      { title: "Na zewnątrz", unit: "°C", series: [{ name: "Na zewnątrz", color: "#8fa3bf", pts: this._series(ents.outdoor) }] },
    ].map((x) => ({ ...x, series: x.series.filter((s) => s.pts.length) })).filter((x) => x.series.length);
    this._plots = charts;
    if (!charts.length) return `<div class="muted" style="font-size:13px">Brak danych w historii.</div>`;
    return `<div class="chart" data-chart="day">${charts.map((x, i) => this._lineSvg(x, i === 0 ? 220 : 110)).join("")}</div>`;
  }

  _lineSvg(chart, height) {
    const c = this._chart, W = this._small() ? 600 : 1200, H = height, L = 40, R = 58, T = 10, B = 22;
    const all = chart.series.flatMap((s) => s.pts.map((p) => p[1]));
    let lo = chart.zero ? 0 : Math.min(...all), hi = Math.max(...all);
    const span = Math.max(hi - lo, chart.zero ? 0.5 : 4), step = [0.5, 1, 2, 5, 10, 20, 50].find((q) => span / q <= (H > 150 ? 5 : 3)) || 100;
    lo = Math.floor(lo / step) * step; hi = Math.max(Math.ceil(hi / step) * step, lo + step);
    const x = (ts) => L + (ts - c.start) / (c.end - c.start) * (W - L - R), y = (v) => T + (hi - v) / (hi - lo) * (H - T - B);
    chart.x0 = L / W; chart.x1 = (W - R) / W;
    let svg = `<div class="ttl">${chart.title}, ${chart.unit}</div><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${chart.title} z ostatniej doby">`;
    for (let g = lo; g <= hi + 1e-6; g += step) {
      svg += `<line x1="${L}" x2="${W - R}" y1="${y(g).toFixed(1)}" y2="${y(g).toFixed(1)}" stroke="rgba(255,255,255,0.07)"/><text x="${L - 7}" y="${(y(g) + 4).toFixed(1)}" text-anchor="end">${num(g, step < 1 ? 1 : 0)}</text>`;
    }
    for (let h = 0; h <= CHART_HOURS; h += this._small() ? 6 : 3) {
      const ts = c.start + h * 3600;
      svg += `<text x="${x(ts).toFixed(1)}" y="${H - 5}" text-anchor="${h === 0 ? "start" : h === CHART_HOURS ? "end" : "middle"}">${new Date(ts * 1000).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" })}</text>`;
    }
    const ends = [];
    for (const s of chart.series) {
      let path = "";
      s.pts.forEach(([ts, v], k) => { path += k ? ` H${x(ts).toFixed(1)} V${y(v).toFixed(1)}` : `M${x(ts).toFixed(1)} ${y(v).toFixed(1)}`; });
      if (chart.area) svg += `<path d="${path} V${y(lo).toFixed(1)} H${x(s.pts[0][0]).toFixed(1)} Z" fill="${s.color}" fill-opacity=".12"/>`;
      const [ts, v] = s.pts[s.pts.length - 1];
      svg += `<path d="${path}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${x(ts).toFixed(1)}" cy="${y(v).toFixed(1)}" r="4" fill="${s.color}" stroke="#131f36" stroke-width="2"/>`;
      if (!ends.some((e) => Math.abs(e - y(v)) < 13)) {        // labels that would collide: the legend and the tooltip have them
        ends.push(y(v));
        svg += `<text x="${(x(ts) + 9).toFixed(1)}" y="${(y(v) + 4).toFixed(1)}" style="fill:#e0e6ed;font-weight:600">${num(v)}</text>`;
      }
    }
    svg += `<line class="cross" y1="${T}" y2="${H - B}" stroke="rgba(255,255,255,0.45)" visibility="hidden"/></svg>`;
    return svg + (chart.series.length > 1 ? `<div class="legend">${chart.series.map((s) => `<span><i style="background:${s.color}"></i>${s.name}</span>`).join("")}</div>` : "");
  }

  _hover(e) {
    const bar = e.target.closest && e.target.closest("[data-tip]");
    if (bar) { this._tipFor(bar, e); return; }
    const box = e.target.closest && e.target.closest('[data-chart="day"]');
    if (!box || !this._plots || !this._chart) { this._tip(null); return; }
    const svgs = [...box.querySelectorAll("svg")], first = svgs[0].getBoundingClientRect(), p0 = this._plots[0];
    const f = ((e.clientX - first.left) / first.width - p0.x0) / (p0.x1 - p0.x0);
    if (f < 0 || f > 1) { this._tip(null); return; }
    const ts = this._chart.start + f * (this._chart.end - this._chart.start), rows = [];
    svgs.forEach((svg, i) => {
      const line = svg.querySelector(".cross"), px = (p0.x0 + f * (p0.x1 - p0.x0)) * svg.viewBox.baseVal.width;
      if (line) { line.setAttribute("x1", px); line.setAttribute("x2", px); line.setAttribute("visibility", "visible"); }
      const plot = this._plots[i];
      for (const s of (plot ? plot.series : [])) {
        let v = null;
        for (const [t, val] of s.pts) { if (t > ts) break; v = val; }
        if (v != null) rows.push([s.color, `${num(v, plot.unit === "kW" ? 2 : 1)} ${plot.unit}`, s.name]);
      }
    });
    this._tip(box, e, new Date(ts * 1000).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" }), rows);
  }

  _tipFor(el, e) {
    const [head, ...rest] = el.dataset.tip.split("|");
    const r = el.getBoundingClientRect();
    this._tip(el.closest(".chart"), e || { clientX: r.left + r.width / 2, clientY: r.top + 20 }, head, rest.map((x) => { const [v, n] = x.split("~"); return [null, v, n]; }));
  }

  _tip(box, e, head, rows) {
    const root = this.shadowRoot;
    const old = root.querySelector(".tip");
    if (!box) {
      if (old) old.remove();
      root.querySelectorAll(".cross").forEach((l) => l.setAttribute("visibility", "hidden"));
      return;
    }
    const tip = old && old.parentNode === box ? old : document.createElement("div");
    if (old && old !== tip) old.remove();
    tip.className = "tip";
    tip.textContent = head;
    for (const [color, value, name] of rows) {
      const line = document.createElement("div");
      if (color) { const i = document.createElement("i"); i.style.background = color; line.appendChild(i); }
      const b = document.createElement("b");
      b.textContent = value;
      line.append(b, ` ${name || ""}`);
      tip.appendChild(line);
    }
    if (!tip.parentNode) box.appendChild(tip);
    const b = box.getBoundingClientRect(), x = e.clientX - b.left;
    tip.style.top = `${Math.max(e.clientY - b.top - 20, 0)}px`;
    tip.style.left = x + tip.offsetWidth + 24 > b.width ? `${Math.max(x - tip.offsetWidth - 14, 0)}px` : `${x + 14}px`;
  }

  // ── energy and cost ──────────────────────────────────────────────────────
  _energyHtml(d) {
    const sum = d.summary, src = SOURCE_TEXT[d.status.source], sun = (d.status.solar || {}).pv_w != null;
    const row = (name, p) => `<tr><td>${name}</td><td>${num(p.el)}</td><td>${num(p.cost, 2)}</td><td>${num(p.heat)}</td><td>${num(p.cop, 2)}</td><td>${sun || p.pv ? num(p.pv) : "—"}</td><td>${hm(p.run_min)}</td><td>${Math.round(p.starts || 0)}</td></tr>`;
    const f = sum.month_forecast;
    return `<div class="card"><h3>Zużycie i koszt <small>${src ? `liczone ${src}` : "czekamy na pierwsze dane"}${d.config.energy_factor !== 1 ? ` × ${num(d.config.energy_factor, 2)}` : ""}</small></h3>
      <div class="scroll"><table><tr><th>Okres</th><th>Prąd, kWh</th><th>Koszt, zł</th><th>Ciepło, kWh</th><th>COP</th><th>Ze słońca, kWh</th><th>Praca</th><th>Włączenia</th></tr>
      ${row("Dzisiaj", sum.today)}${row("Wczoraj", sum.yesterday)}${row("Ostatnie 7 dni", sum.last7)}${row("Ostatnie 30 dni", sum.last30)}${row("Ten miesiąc", sum.month)}${row("Poprzedni miesiąc", sum.prev_month)}${row("Ostatnie 12 miesięcy", sum.year)}</table></div>
      <div class="hint">${f ? `Cały ten miesiąc wyjdzie około <b>${num(f.cost, 0)} zł</b> (${num(f.el, 0)} kWh), jeśli pogoda się nie zmieni. ` : ""}Koszt liczymy z ceny taryfy ${esc((d.status.price || {}).tariff || "")} razem z opłatami za kWh, bez opłat stałych.
        ${sun ? "Prąd ze słońca jest w koszcie policzony po tej samej cenie. " : ""}Dane zbieramy od dnia, w którym pompa pojawiła się w Smarting HOME.</div></div>
      <div class="grid"><div class="card">${this._daysHtml(sum.days || [])}</div></div>
      <div class="grid cols"><div class="card">${this._subMeterHtml(d)}</div><div class="card">${this._weatherHtml(sum)}</div></div>`;
  }

  _daysHtml(days) {
    const head = `<h3>Prąd dzień po dniu, kWh <small>ostatnie 30 dni</small></h3>`;
    if (!days.length) return `${head}<div class="muted" style="font-size:13px">Pierwszy słupek pojawi się po pierwszym dniu pracy.</div>`;
    const W = this._small() ? 600 : 1200, H = 200, L = 40, R = 10, T = 16, B = 24, n = Math.max(days.length, 10);
    const max = Math.max(...days.map((x) => x.el), 1), step = [1, 2, 5, 10, 20, 50].find((q) => max / q <= 4) || 100, hi = Math.ceil(max / step) * step;
    const y = (v) => T + (hi - v) / hi * (H - T - B), slot = (W - L - R) / n, bw = Math.min(24, slot - 2), every = Math.ceil(n / (this._small() ? 6 : 12));
    let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Zużycie prądu przez pompę dzień po dniu">`;
    for (let g = 0; g <= hi; g += step) svg += `<line x1="${L}" x2="${W - R}" y1="${y(g)}" y2="${y(g)}" stroke="rgba(255,255,255,0.07)"/><text x="${L - 7}" y="${y(g) + 4}" text-anchor="end">${num(g, 0)}</text>`;
    days.forEach((x, i) => {
      const x0 = L + slot * i + (slot - bw) / 2, h = Math.max(H - B - y(x.el), 0), rr = Math.min(4, h);
      const tip = [dayMonth(x.date), `${num(x.el)} kWh~prąd`, `${num(x.cost, 2)} zł~koszt`, `${num(x.heat)} kWh~ciepło`, x.cop != null ? `${num(x.cop, 2)}~COP` : "", x.out_avg != null ? `${num(x.out_avg)} °C~na zewnątrz` : ""].filter(Boolean).join("|");
      svg += `<rect class="hit" x="${(L + slot * i).toFixed(1)}" y="${T}" width="${slot.toFixed(1)}" height="${H - T - B}" fill="transparent" tabindex="0" aria-label="${dayMonth(x.date)}: ${num(x.el)} kWh" data-tip="${esc(tip)}"/>`;
      svg += `<path class="bar" pointer-events="none" d="M${x0.toFixed(1)} ${H - B} v${-(h - rr).toFixed(1)} q0 ${-rr} ${rr} ${-rr} h${(bw - 2 * rr).toFixed(1)} q${rr} 0 ${rr} ${rr} v${(h - rr).toFixed(1)} Z" fill="${BAR_COLOR}"/>`;
      if (i % every === 0) svg += `<text x="${(x0 + bw / 2).toFixed(1)}" y="${H - 7}" text-anchor="middle">${dayMonth(x.date)}</text>`;
    });
    const rows = [...days].reverse().map((x) => `<tr><td>${dayMonth(x.date)}</td><td>${num(x.el)}</td><td>${num(x.cost, 2)}</td><td>${num(x.heat)}</td><td>${num(x.cop, 2)}</td><td>${num(x.out_avg)}</td><td>${hm(x.run_min)}</td><td>${Math.round(x.starts)}</td><td>${hm(x.heater_min)}</td></tr>`).join("");
    return `${head}<div class="chart">${svg}</svg></div><details id="days"><summary>Tabela dzień po dniu</summary><div class="scroll"><table><tr><th>Dzień</th><th>Prąd, kWh</th><th>Koszt, zł</th><th>Ciepło, kWh</th><th>COP</th><th>Na zewnątrz, °C</th><th>Praca</th><th>Włączenia</th><th>Grzałka</th></tr>${rows}</table></div></details>`;
  }

  _weatherHtml(sum) {
    const a = sum.last7 || {}, b = sum.last30 || {}, per = (p) => (p.per_hdd != null ? `${num(p.per_hdd, 2)} kWh` : "—");
    return `<h3>Zużycie w stosunku do mrozu</h3>
      <div class="row"><div class="nm">Ostatnie 7 dni<span>średnio ${deg(a.out_avg)} na zewnątrz</span></div><b>${per(a)}</b></div>
      <div class="row"><div class="nm">Ostatnie 30 dni<span>średnio ${deg(b.out_avg)} na zewnątrz</span></div><b>${per(b)}</b></div>
      <div class="hint">Ile prądu pompa zużywa na każdy stopień poniżej 18 °C przez dobę. Ta liczba nie zależy od pogody, więc pokazuje, czy zmiana nastaw naprawdę coś dała: mniej znaczy lepiej.</div>`;
  }

  _subMeterHtml(d) {
    const ents = d.config.entities || {}, list = d.readings || [], cal = d.calibration, f = d.config.energy_factor;
    const head = `<h3>Podlicznik przed pompą</h3>`;
    if (ents.meter_energy || ents.meter_power) {
      return `${head}<div class="banner">Prąd pompy liczymy z podlicznika podłączonego do Home Assistant: <b>${esc((d.names || {})[ents.meter_energy || ents.meter_power] || ents.meter_energy || ents.meter_power)}</b>.</div>`;
    }
    let html = `${head}<div class="hint" style="margin-top:0">Masz licznik energii przed pompą, którego nie ma w Home Assistant? Wpisuj co jakiś czas jego stan. Z dwóch odczytów zobaczysz pełne zużycie pompy i sprawdzisz, czy ona sama liczy dobrze.</div>
      <form class="inline" id="rform"><input id="kwh" inputmode="decimal" placeholder="np. 12345,60" aria-label="Stan podlicznika w kWh"><span class="muted">kWh</span>
        <button class="btn primary" type="button" data-act="reading">Zapisz odczyt</button>
        ${list.length ? `<button class="btn" type="button" data-act="unread">Usuń ostatni</button>` : ""}</form>`;
    if (cal) {
      html += `<h4>Od pierwszego odczytu (${num(cal.days, 0)} dni)</h4><ul class="plain"><li>Podlicznik: <b>${num(cal.meter)} kWh</b>${cal.per_day != null ? `, średnio ${num(cal.per_day)} kWh na dobę` : ""}</li><li>Pompa naliczyła sama: <b>${num(cal.own)} kWh</b></li></ul>`;
      if (cal.factor != null && Math.abs(cal.factor - f) >= 0.02) {
        html += `<div class="banner" style="margin-top:8px">Podlicznik pokazuje ${num(Math.abs(cal.factor - 1) * 100, 0)}% ${cal.factor > 1 ? "więcej" : "mniej"} niż pompa. Możemy od teraz liczyć zużycie według podlicznika.
          ${d.admin ? `<br><button class="btn primary" data-act="factor" data-value="${cal.factor}">Licz według podlicznika</button>` : ""}</div>`;
      } else if (cal.factor == null) html += `<div class="hint">Do porównania potrzeba co najmniej 10 kWh zużycia między odczytami.</div>`;
    }
    if (list.length) html += `<div class="scroll" style="margin-top:8px"><table><tr><th>Odczyt</th><th>Stan, kWh</th><th>Od poprzedniego, kWh</th></tr>${[...list].reverse().map((x, i, a) =>
      `<tr><td>${stamp(x.t)}</td><td>${num(x.kwh, 2)}</td><td>${a[i + 1] ? num(x.kwh - a[i + 1].kwh, 2) : "—"}</td></tr>`).join("")}</table></div>`;
    return html;
  }

  // ── settings ─────────────────────────────────────────────────────────────
  _options(role, value) {
    const spec = this._data.roles[role] || {}, units = spec.units;
    const breakers = breakersOf(this._hass.states);
    const list = Object.entries(this._hass.states || {}).filter(([id, st]) => {
      if (id !== value && breakers.main.includes(id)) return false;
      if (!(spec.domains || []).includes(id.split(".")[0]) || id.startsWith("sensor.smartinghome_")) return false;
      return !units || units.includes(String((st.attributes || {}).unit_of_measurement || "").toLowerCase());
    }).map(([id, st]) => [id, ((st.attributes || {}).friendly_name || id) + breakers.note(id)]).sort((a, b) => a[1].localeCompare(b[1], "pl"));
    if (value && !list.some(([id]) => id === value)) list.unshift([value, (this._data.names || {})[value] || value]);
    return list;
  }

  _settingsHtml(d) {
    const c = d.config, ctl = c.control, admin = d.admin, dis = admin ? "" : "disabled", det = d.detected;
    const chk = (name, value, label, hint) => `<label class="chk"><input type="checkbox" name="${name}" ${value ? "checked" : ""} ${dis}><span>${label}${hint ? `<span class="h">${hint}</span>` : ""}</span></label>`;
    const field = ([key, label, unit, hint]) => {
      const [, lo, hi] = (d.ranges || {})[key] || [0, -99, 99999];
      return `<label class="f">${label}, ${unit}<input type="number" name="c_${key}" value="${ctl[key]}" min="${lo}" max="${hi}" step="any" ${dis}><span class="h">${hint ? `${hint}; ` : ""}od ${num(lo, 0)} do ${num(hi, 0)}</span></label>`;
    };
    const groups = {};
    for (const [role, spec] of Object.entries(d.roles || {})) (groups[spec.group] = groups[spec.group] || []).push([role, spec]);
    const ents = Object.entries(groups).map(([group, roles]) => `<h4>${esc(group)}</h4><div class="grid2">${roles.map(([role, spec]) => {
      const value = (c.entities || {})[role] || "", found = ((det || {}).entities || {})[role];
      return `<label class="f">${esc(spec.label)}<select name="e_${role}" ${dis}><option value="">— brak —</option>${this._options(role, value).map(([id, name]) =>
        `<option value="${esc(id)}" ${id === value ? "selected" : ""}>${esc(name)} · ${esc(id)}</option>`).join("")}</select>
        ${ROLE_HINTS[role] ? `<span class="h">${ROLE_HINTS[role]}</span>` : ""}${value && found === value ? `<span class="h">rozpoznane automatycznie</span>` : ""}</label>`;
    }).join("")}</div>`).join("");
    const filled = Object.values(c.entities || {}).filter(Boolean).length;
    return `<form id="form">
      <div class="card"><h3>Pompa</h3><div class="banner">${det ? `Rozpoznana automatycznie (integracja <b>${esc(det.platform)}</b>): ${Object.values(det.entities || {}).filter(Boolean).length} odczytów i nastaw, ${(c.faults || []).length} sygnałów usterek.`
        : "Nie rozpoznaliśmy pompy wśród integracji Home Assistant. Wskaż jej encje poniżej."}${admin ? `<br><button class="btn" type="button" data-act="detect">Szukaj ponownie</button>` : ""}</div>
        <div class="grid2" style="margin-top:12px"><label class="f">Nazwa w panelu<input name="name" maxlength="60" value="${esc(c.name)}" placeholder="Pompa ciepła" ${dis}></label>
          <label class="f">Współczynnik zużycia<input type="number" name="energy_factor" min="0.5" max="2" step="any" value="${c.energy_factor}" ${dis}><span class="h">1 = tyle, ile podaje pompa; poprawkę wyliczy podlicznik</span></label></div>
        ${chk("enabled", c.enabled, "Pokazuj pompę ciepła w Smarting HOME", "po wyłączeniu panel znika z menu; włączysz go znowu w ustawieniach Smarting HOME")}
        ${chk("notify", c.notify, "Powiadomienia o usterkach", "usterka, blokada, długa praca grzałki, częste włączanie, chłodna woda, brak danych")}</div>
      <div class="grid"><div class="card"><h3>Sterowanie</h3>
        ${chk("c_allow", ctl.allow, "Pozwól zmieniać nastawy pompy z tego panelu", "domownicy zmienią temperatury i podgrzeją wodę, administrator także resztę")}
        ${chk("c_legionella", ctl.legionella, "Cotygodniowa dezynfekcja wody w trybie automatycznym", "włącz tylko wtedy, gdy pompa nie robi tego sama")}
        <div class="grid2" style="margin-top:8px"><label class="f">Dzień dezynfekcji<select name="c_legionella_day" ${dis}>${WEEK.map((w, i) => `<option value="${i}" ${Number(ctl.legionella_day) === i ? "selected" : ""}>${w}</option>`).join("")}</select></label>
          ${field(["legionella_hour", "Początek dezynfekcji", "godz.", ""])}${field(["legionella_temp", "Temperatura dezynfekcji", "°C", ""])}</div></div></div>
      <div class="grid"><div class="card"><h3>Tryb automatyczny <small>licencja PRO</small></h3>
        ${CONTROL_FIELDS.map(([title, fields]) => `<h4>${title}</h4><div class="grid2">${fields.map(field).join("")}</div>`).join("")}</div></div>
      <div class="grid"><div class="card"><h3>Encje pompy <small>przypisane: ${filled}</small></h3><details id="ents" ${det ? "" : "open"}><summary>Pokaż i zmień przypisanie</summary>${ents}</details></div></div>
      </form>${admin ? `<div class="actions"><button class="btn" data-act="cancel">Cofnij zmiany</button><button class="btn primary" id="save" data-act="save">Zapisz</button></div>`
        : `<div class="hint">Ustawienia zmienia administrator.</div>`}
      <div class="foot">Sprawdzone na pompie Kołton ze sterownikiem TECH (eModul). Pompy innych marek rozpoznajemy po nazwach encji — sprawdź przypisanie, zanim włączysz sterowanie.</div>`;
  }

  _form() {
    const f = this.shadowRoot.getElementById("form"), d = this._data;
    const val = (n) => (f.elements[n] ? f.elements[n].value : ""), chk = (n) => !!(f.elements[n] && f.elements[n].checked);
    const number = (n) => { const x = parseFloat(String(val(n)).replace(",", ".")); return Number.isFinite(x) ? x : undefined; };
    const control = { allow: chk("c_allow"), legionella: chk("c_legionella") };
    for (const key of Object.keys(d.ranges || {})) { const v = number(`c_${key}`); if (v !== undefined) control[key] = v; }
    const entities = {};
    for (const role of Object.keys(d.roles || {})) entities[role] = val(`e_${role}`);
    return { name: val("name").trim(), enabled: chk("enabled"), notify: chk("notify"), energy_factor: number("energy_factor") || 1, control, entities };
  }

  // ── actions ──────────────────────────────────────────────────────────────
  async _onAction(act, ds) {
    const cmd = (extra, done) => this._send({ type: "smartinghome/heat_pump/command", ...extra }, done);
    const role = ds.role, label = role && this._data.roles[role] ? this._data.roles[role].label : "";
    if (act === "step") {
      const ctl = this._data.status.controls[role], now = this._shown(role);
      this._want[role] = this._stepped(ctl, this._want[role] != null ? this._want[role] : now, Number(ds.dir));
      if (this._want[role] === now) delete this._want[role];
    } else if (act === "apply") {
      const value = this._want[role];
      if (value != null && await cmd({ action: "set", role, value }, `${label}: ${num(value, 0)} °C`)) delete this._want[role];
    } else if (act === "switch") {
      const on = !this._data.status.controls[role].value;
      if (role === "set_power" && !on && !await this._modal("Wyłączyć pompę ciepła?", "<p>Pompa przestanie grzać dom i wodę, dopóki ktoś jej znowu nie włączy. <b>Przy mrozie instalacja może zamarznąć.</b></p>", "Wyłącz pompę", true)) return;
      if (role === "set_heating_on" && !on && !await this._modal("Wyłączyć ogrzewanie domu?", "<p>Pompa będzie grzała tylko wodę. Dom zacznie stygnąć.</p>", "Wyłącz ogrzewanie", true)) return;
      await cmd({ action: "set", role, value: on }, `${label}: ${on ? "włączone" : "wyłączone"}`);
    } else if (act === "select") {
      if (ds.value === this._data.status.controls[role].value) return;
      if (!await this._modal("Zmienić sposób pracy ogrzewania?", `<p>Pompa będzie ustalać temperaturę ogrzewania według: <b>${esc(ds.value)}</b>. Temperatura w domu może się zmienić dopiero po kilku godzinach.</p>`, "Zmień", false)) return;
      await cmd({ action: "set", role, value: ds.value }, `${label}: ${ds.value}`);
    } else if (act === "dhwnow") {
      await cmd({ action: "dhw_now", on: ds.on === "1" }, ds.on === "1" ? "Pompa podgrzeje wodę" : "Podgrzewanie przerwane");
    } else if (act === "mode") {
      await cmd({ action: "mode", mode: ds.mode }, ds.mode === "auto" ? "Tryb automatyczny włączony" : "Tryb automatyczny wyłączony");
    } else if (act === "allow") {
      if (!await this._modal("Włączyć sterowanie pompą?", "<p>Z tego panelu będzie można zmieniać nastawy pompy: domownicy ustawią temperatury i podgrzeją wodę, administrator także włączy i wyłączy pompę.</p><p>Samo włączenie niczego w pompie nie zmienia. Tryb automatyczny włącza się osobno.</p>", "Włącz sterowanie", false)) return;
      await this._send({ type: "smartinghome/heat_pump/save", config: { control: { allow: true } } }, "Sterowanie włączone");
    } else if (act === "reading") {
      const el = this.shadowRoot.getElementById("kwh"), kwh = parseFloat(String(el.value).replace(/\s/g, "").replace(",", "."));
      if (!Number.isFinite(kwh)) { this._say("Wpisz stan licznika w kWh, np. 12345,60", true); return; }
      el.blur();
      if (!await cmd({ action: "reading", kwh }, "Odczyt zapisany")) return;
    } else if (act === "unread") {
      if (!await this._modal("Usunąć ostatni odczyt?", "<p>Usuniemy tylko ostatni wpisany stan podlicznika.</p>", "Usuń", true)) return;
      await cmd({ action: "reading_undo" }, "Odczyt usunięty");
    } else if (act === "factor") {
      await cmd({ action: "factor", value: Number(ds.value) }, "Zużycie liczymy według podlicznika");
    } else if (act === "detect") {
      await cmd({ action: "detect" }, "Sprawdzone");
      this._drawn = null;
    } else if (act === "cancel") {
      this._drawn = null;
      this._html = null;
    } else if (act === "save") {
      const config = this._form();
      if (!config.enabled && !await this._modal("Ukryć pompę ciepła?", "<p>Panel zniknie z menu, a Smarting HOME przestanie zbierać dane o zużyciu i wysyłać alarmy. Pompa będzie działać jak dotąd.</p>", "Ukryj", true)) return;
      if (!await this._send({ type: "smartinghome/heat_pump/save", config }, "Ustawienia zapisane")) return;
      this._drawn = null;
    }
    this._renderBody();
  }

  _modal(title, body, yes, danger) {
    return new Promise((resolve) => {
      const bg = document.createElement("div");
      bg.className = "modal-bg";
      bg.innerHTML = `<div class="modal" role="dialog" aria-modal="true" aria-labelledby="mtitle"><h4 id="mtitle">${title}</h4>${body}
        <div class="mbtns"><button class="btn" id="mno">Anuluj</button><button class="btn ${danger ? "danger" : "primary"}" id="myes">${yes}</button></div></div>`;
      const close = (v) => { document.removeEventListener("keydown", onKey, true); bg.remove(); resolve(v); };
      const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(false); } };
      document.addEventListener("keydown", onKey, true);
      bg.addEventListener("click", (e) => { if (e.target === bg) close(false); });
      bg.querySelector("#mno").addEventListener("click", () => close(false));
      bg.querySelector("#myes").addEventListener("click", () => close(true));
      this.shadowRoot.appendChild(bg);
      bg.querySelector(danger ? "#mno" : "#myes").focus();
    });
  }
}

if (!customElements.get(ELEMENT)) {
  customElements.define(ELEMENT, SmartingHomeHeatPumpPanel);
}
