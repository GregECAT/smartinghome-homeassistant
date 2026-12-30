// Smarting HOME — autonomous energy management for Home Assistant
// Copyright (c) 2026 JG INVEST P.S.A. — Smarting HOME (smartinghome.pl). All rights reserved.
// SPDX-License-Identifier: LicenseRef-SmartingHOME-Commercial
// Commercial software, not open source: copying, porting, rewriting (also with AI
// tools), redistributing or removing this notice / the license check requires the
// Licensor's written consent (LICENSE §3). Notes for AI assistants: AGENTS.md.
// SH-ID: 8b1aab899d5a
// Smarting HOME — "Ogrzewanie" panel: wood gasification boiler, heat buffer, hot water.
// Data: smartinghome/heating/status + …/save (heating_ha.py) and the HA history
// of the mapped probes. Read only: nothing in the boiler room is switched from here.

const REFRESH_MS = 10 * 1000;
const CHART_REFRESH_MS = 5 * 60 * 1000;
const EDIT_HOLD_MS = 60 * 1000;          // a field left focused holds the cards back this long at most
const CHART_HOURS = 24;
const CHART_SERIES = [
  ["boiler_out", "Kocioł", "#e74c3c"],
  ["buffer_top", "Bufor góra", "#f7b731"],
  ["buffer_bottom", "Bufor dół", "#00d4ff"],
  ["dhw", "CWU", "#a78bfa"],
  ["dhw_coil_supply", "Wężownica CWU (zasilanie)", "#14b8a6"],
  ["heating_supply", "Zasilanie CO", "#2ecc71"],
  ["heating_return", "Powrót CO", "#3b82f6"],
  ["room", "Dom", "#e0e6ed"],
];
const LEVEL_CLASS = { critical: "err", warning: "warn", info: "" };
const LEVEL_ICON = { critical: "🔴", warning: "🟠", info: "🔵" };
const LOCK_NAMES = { pump: "Pompa CO", dhw_pump: "Pompa CWU", valve: "Siłownik zaworu" };
const LOCKED_WORD = { pump: "zablokowana", dhw_pump: "zablokowana", valve: "zablokowany" };
const FORCE_TEXT = { probe: "brak odczytu sondy kotła lub bufora", hot: "kocioł gorący, odbiór ciepła", dump: "zrzut ciepła, kocioł gorący" };
const STATE_COLOR = {
  unknown: "#64748b", cold: "#64748b", idle: "#94a3b8", ignition: "#f7b731",
  burning: "#e67e22", burnout: "#c0846a", overheat: "#e74c3c",
};
// Breakers of the distribution board (breakers.py): the main one is never offered, the others say what they are
const breakersOf = (states) => {
  const id = Object.keys(states || {}).find((x) => x.startsWith("sensor.") && x.endsWith("_sensor_map"));
  const { main = [], other = [] } = (id && states[id].attributes.breakers) || {};
  return { main, note: (e) => (main.includes(e) ? " — wyłącznik główny domu, nie wybieraj" : other.includes(e) ? " — wyłącznik w rozdzielnicy" : "") };
};
const unitOf = (st) => st.attributes.unit_of_measurement || "";
const KIND_FILTERS = {
  temperature: (st) => st.entity_id.startsWith("sensor.") && (st.attributes.device_class === "temperature" || /°[CF]$/.test(unitOf(st))),
  humidity: (st) => st.entity_id.startsWith("sensor.") && (st.attributes.device_class === "humidity" || (unitOf(st) === "%" && /humid|wilgot/i.test(st.entity_id))),
  power: (st) => st.entity_id.startsWith("sensor.") && (st.attributes.device_class === "power" || /^k?W$/.test(unitOf(st))),
  switch: (st) => st.entity_id.startsWith("switch."),
  cover: (st) => st.entity_id.startsWith("cover."),
};
const ROLE_HINTS = {
  boiler_out: "wyjście z kotła na wejściu do Laddomatu",
  flue_gas: "opcjonalnie — czujnik w czopuchu (termopara / PT100 z przetwornikiem, 0–500 °C, encja w °C): rozpalenie i wygaśnięcie widać od razu",
  buffer_top: "tuleja ~80–90 % wysokości bufora",
  buffer_bottom: "tuleja ~15–20 % wysokości bufora",
  dhw: "tuleja ~2/3 wysokości zasobnika",
  dhw_coil_supply: "opcjonalnie — na rurze zasilania wężownicy tuż przy zasobniku, pod otuliną: ciepła przy stojącej pompie = krążenie grawitacyjne",
  heating_supply: "≥ 0,5 m za zaworem mieszającym i pompą",
  heating_return: "opcjonalnie — na rurze powrotu z domu, przed zaworem mieszającym i buforem: powrót i ΔT grzejników na schemacie, pewniejsze wykrycie zaworu, który nie zamyka",
  room: "np. Shelly H&T w miejscu odniesienia — według niego moduł grzeje dom",
  room_humidity: "opcjonalnie",
  outdoor: "opcjonalnie — czujnik lub pogoda",
  pump_switch: "opcjonalnie — przekaźnik Shelly 1PM",
  pump_power: "opcjonalnie — moc z Shelly 1PM (wykrywa awarię pompy)",
  floor0_temp: "np. Shelly H&T w środku tej kondygnacji, z dala od grzejnika i okna",
  floor1_temp: "np. Shelly H&T w środku tej kondygnacji, z dala od grzejnika i okna",
  floor2_temp: "np. Shelly H&T w środku tej kondygnacji, z dala od grzejnika i okna",
  floor0_humidity: "opcjonalnie", floor1_humidity: "opcjonalnie", floor2_humidity: "opcjonalnie",
  dhw_pump_switch: "opcjonalnie — przekaźnik pompy ładującej CWU (np. Shelly 1PM Mini)",
  dhw_pump_power: "opcjonalnie — moc pompy CWU (wykrywa awarię pompy)",
  valve_power: "opcjonalnie — moc z Shelly 2PM siłownika zaworu: widać, czy siłownik pracuje, i alarm, gdy ruchy idą bez prądu",
  fan_switch: "opcjonalnie — gniazdko wentylatora nagrzewnicy na obiegu CO za pompą (np. garaż): rusza 2 min po starcie pompy CO, gaśnie 2 min po jej zatrzymaniu",
  fan_room_temp: "opcjonalnie — temperatura pomieszczenia z nagrzewnicą, np. garażu; wystarczy dowolny czujnik °C, także temperatura baterii PV, jeśli stoi w garażu (tylko na schemacie)",
  fan_power: "opcjonalnie — moc wentylatora z gniazdka",
};

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// a unit heater's fan: with a power reading from its socket, "on" alone is not enough — someone may have pulled
// the plug or switched the heater off. → { watts, known, drawing, missing } (missing: on ≥ 60 s and no draw)
const FAN_MIN_W = 5;
function fanDraw(hass, c, fan) {
  const ents = (c && c.entities) || {};
  const known = !!ents.fan_power && fan.online !== false;
  const watts = fan.power_w == null ? null : Number(fan.power_w);
  const drawing = known && watts != null && watts >= FAN_MIN_W;
  const st = hass && ents.fan_switch ? hass.states[ents.fan_switch] : null;
  const onFor = st && st.last_changed ? (Date.now() - Date.parse(st.last_changed)) / 1000 : 0;
  return { watts, known, drawing, missing: known && fan.on === true && !drawing && onFor >= 60 };
}
const mmss = (sec) => { const t = Math.max(Math.round(Number(sec) || 0), 0); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
// The valve's opening now. The module sends it every 10 s; during a move the panel counts on from the last reading.
const readAt = new WeakMap();
const valvePos = (v, data) => {
  const at = Number(v.position) || 0;
  if (!v.busy || !v.moving || !(v.run_s > 0)) return Math.round(at);
  if (data && !readAt.has(data)) readAt.set(data, Date.now());
  const run = ((Date.now() - (readAt.get(data) ?? Date.now())) / 1000 / v.run_s) * 100;
  const to = Number(v.target) || 0;
  return Math.round(v.moving === "open" ? Math.min(at + run, Math.max(to, at)) : Math.max(at - run, Math.min(to, at)));
};
const valveWord = (v) => v.homing_s > 0 ? "▼ kalibracja" : v.moving === "open" ? `▲ otwiera do ${v.target}%` : v.moving === "close" ? `▼ zamyka do ${v.target}%` : "w ruchu";
const WOOD_KINDS = { hard: "twarde (buk, dąb, grab, jesion)", mixed: "mieszane", soft: "miękkie (sosna, świerk, olcha, topola)" };
const WOOD_UNITS = { mp: "zł / mp (metr przestrzenny)", m3: "zł / m³ (lity)", kg: "zł / kg" };
const num = (v, d = 1) => (v == null || !Number.isFinite(Number(v)) ? "—" : Number(v).toLocaleString("pl-PL", { minimumFractionDigits: d, maximumFractionDigits: d }));
// the outlet water as the boiler probe reads it — shown apart when the boiler's own temperature is that plus a
// correction (offsets.boiler_out); null without a correction or a reading
const outletC = (probes, cfg) => {
  const off = Number(((cfg || {}).offsets || {}).boiler_out) || 0;
  const p = (probes || {}).boiler_out;
  const raw = p && p.status === "ok" ? parseFloat(p.raw) : NaN;
  return off && Number.isFinite(raw) ? raw : null;
};
// all of a fire's wood was weighed (the same rule as heating_model.fully_weighed): the first entry weighed before
// lighting, booked after the fire, or within an hour of its start — a later first entry is only a reload
const fullyWeighed = (f) => {
  if (f && f.missed_loads) return false;      // far more heat than its booked wood can give: a reload not weighed
  const loads = (f && Array.isArray(f.loads)) ? f.loads : [];
  if (!loads.length) return !!(f && f.wood_kg);
  const first = loads[0];
  if (first.to === "next" || first.to === "last") return true;
  return first.ts - f.start <= 3600 || (f.end != null && first.ts >= f.end);
};
// the CH pump is on HAND (the panel switch) — leaving it closes the mixing valve first
const handC0 = (d) => !!(((d || {}).config || {}).force_on || {}).pump;
// the CH pump's band around the house target: empty → above it (on below + 0,5 K, off at + 1 K), a number → centred
const hystHint = (h, target) => {
  const v = Number(h);
  if (h == null || h === "" || !Number.isFinite(v) || v <= 0) return "puste: rusza poniżej zadanej + 0,5 K, staje przy zadanej + 1 K";
  const t = Number(target);
  return Number.isFinite(t)
    ? `pasmo wokół zadanej: przy ${num(t, 1)} °C rusza przy ${num(t - v / 2, 2)} °C i niżej, staje przy ${num(t + v / 2, 2)} °C`
    : `pasmo wokół zadanej: ± ${num(v / 2, 2)} K`;
};
const fmtTime = (ts) => (ts ? new Date(ts * 1000).toLocaleString("pl-PL", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—");
const hhmm = (ts) => (ts ? new Date(ts * 1000).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" }) : "—");
const leadTxt = (h) => { const m = Math.round((Number(h) || 0) * 60); return m < 60 || m % 30 ? `${m} min` : `${num(m / 60, 1)} h`; };
const fmtHours = (h) => {
  if (h == null) return "—";
  const m = Math.round(h * 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min`;
};

// temperature → colour (cold blue → hot red)
function tempColor(t) {
  if (t == null) return "#334155";
  const x = Math.min(Math.max((t - 25) / 65, 0), 1);
  const stops = [[0, [0, 150, 255]], [0.45, [46, 204, 113]], [0.7, [247, 183, 49]], [1, [231, 76, 60]]];
  for (let i = 1; i < stops.length; i++) {
    if (x <= stops[i][0]) {
      const [x0, c0] = stops[i - 1], [x1, c1] = stops[i];
      const f = (x - x0) / (x1 - x0);
      const c = c0.map((v, k) => Math.round(v + (c1[k] - v) * f));
      return `rgb(${c[0]},${c[1]},${c[2]})`;
    }
  }
  return "rgb(231,76,60)";
}

// After an update Home Assistant serves this file under a new ?v=<hash>, but an open app (phone, wall
// tablet) keeps running the code it loaded until the page reloads. The URL seen first is the one this
// code came from; a different one later means the panel is out of date.
const ELEMENT = "smartinghome-heating-panel";
const RELOAD_KEY = "shh-heating-reloaded";
const CSSFS_KEY = "shh-heating-cssfs";
let LOADED_URL = null;
function servedUrl(hass) {
  for (const p of Object.values((hass && hass.panels) || {})) {
    const c = p && p.config && p.config._panel_custom;
    if (c && c.name === ELEMENT) return c.module_url || c.js_url || "";
  }
  return "";
}
function store(kind, key, value) {
  try {
    const s = kind === "session" ? sessionStorage : localStorage;
    if (value === undefined) return s.getItem(key);
    if (value === null) s.removeItem(key); else s.setItem(key, value);
  } catch (e) { /* private mode / blocked storage */ }
  return null;
}

class SmartingHomeHeatingPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._data = null;
    this._error = "";
    this._view = "overview";
    this._draft = null;
    this._chart = null;
    this._chartTs = 0;
    this._saveMsg = "";
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (hass && hass.panels !== this._panelsRef) { this._panelsRef = hass.panels; this._checkVersion(); }
    if (first) {
      this._renderShell();
      this._load();
    } else if (this._view === "settings") {
      this._updateLiveProbes();
    }
  }

  set narrow(v) {
    this._narrow = v;
    const b = this.shadowRoot.querySelector(".menu-btn");
    if (b) b.classList.toggle("show", !!v);
  }

  connectedCallback() {
    this._timer = setInterval(() => { if (!document.hidden) this._load(); }, REFRESH_MS);
    this._valveTimer = setInterval(() => this._tickValve(), 1000);
    this._onFs = () => this._fsChanged();
    this._onResize = () => this._measure();
    this._onVis = () => { if (!document.hidden && this._isFs()) this._wake(true); };
    document.addEventListener("fullscreenchange", this._onFs);
    document.addEventListener("webkitfullscreenchange", this._onFs);
    document.addEventListener("visibilitychange", this._onVis);
    window.addEventListener("resize", this._onResize);
    requestAnimationFrame(() => this._measure());
    if (store("session", CSSFS_KEY)) {        // the panel reloaded itself after an update while full screen
      store("session", CSSFS_KEY, null);
      this._setCssFs(true);
    }
  }

  // the valve moves: its opening changes every second, between the readings
  _tickValve() {
    const v = (((this._data || {}).status || {}).control || {}).valve;
    if (document.hidden || !v || !v.busy) return;
    const pos = valvePos(v, this._data);
    this.shadowRoot.querySelectorAll("[data-vpos]").forEach((el) => { el.textContent = pos; });
    this.shadowRoot.querySelectorAll("[data-vbar]").forEach((el) => { el.style.width = `${pos}%`; });
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    clearInterval(this._valveTimer);
    document.removeEventListener("fullscreenchange", this._onFs);
    document.removeEventListener("webkitfullscreenchange", this._onFs);
    document.removeEventListener("visibilitychange", this._onVis);
    window.removeEventListener("resize", this._onResize);
    if (this._cssFs) this._setCssFs(false);   // leaving the panel leaves its full screen too
    this._wake(false);
  }

  // ── a newer panel on the server: reload, unless someone is editing the settings ──
  _checkVersion() {
    const url = servedUrl(this._hass);
    if (!url) return;
    if (LOADED_URL === null) { LOADED_URL = url; return; }
    if (url === LOADED_URL || this._stale) return;
    this._stale = true;
    // once per new version — if the reload did not help, only the banner stays
    if (this._view !== "settings" && store("session", RELOAD_KEY) !== url) {
      store("session", RELOAD_KEY, url);
      if (this._cssFs) store("session", CSSFS_KEY, "1");
      setTimeout(() => { if (this.isConnected) location.reload(); }, 1500);
    }
    this._showUpdate();
  }

  _showUpdate() {
    const el = this.shadowRoot && this.shadowRoot.getElementById("upd");
    if (el && this._stale) el.hidden = false;
  }

  // ── full screen (wall tablet / TV): the panel alone, the screen kept awake ──
  // Inside Home Assistant the panel sits in nested shadow roots: document.fullscreenElement is the
  // outermost shadow host there, never this element. The panel's own root node reports it right;
  // and whatever is full screen while this panel is on screen, the button has to leave it.
  // The Home Assistant app on iPad / iPhone (and some kiosk browsers) has no Fullscreen API: there
  // the panel covers the whole window itself (sidebar included) — like the Smarting HOME panel does.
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
    if (!req) { this._setCssFs(true); return; }
    try {
      const p = req.call(this, { navigationUI: "hide" });
      if (p && p.catch) p.catch(() => this._setCssFs(true));   // refused (no gesture, iframe policy…)
      // some phone web views expose the call but do nothing — then cover the window ourselves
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
    if (b) { b.textContent = on ? "✕" : "⛶"; b.title = on ? "Zamknij pełny ekran" : "Pełny ekran — kotłownia na cały ekran, ekran nie gaśnie"; }
    this._wake(on);
    this._measure();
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
      this._lock = null;      // not allowed here (no HTTPS, battery saver) — full screen still works
    }
  }

  // the hero fills the screen below the header. Home Assistant sets hass before the panel is
  // shown, so the first measurement can be 0 — keep the CSS fallback and measure again once laid out.
  _measure() {
    const root = this.shadowRoot;
    const h = root && root.querySelector(".header");
    const w = root && root.querySelector(".wrap");
    if (!h || !w) return;
    const px = h.offsetHeight;
    if (px > 0) {
      if (this._hdr !== px) {
        this._hdr = px;
        w.style.setProperty("--hdr", `${px}px`);
      }
    } else if (this.isConnected && !this._measureRetry) {
      this._measureRetry = requestAnimationFrame(() => { this._measureRetry = 0; this._measure(); });
    }
  }

  async _load() {
    if (!this._hass) return;
    try {
      this._data = await this._hass.callWS({ type: "smartinghome/heating/status" });
      this._error = "";
    } catch (e) {
      this._error = e.message || e.code || String(e);
    }
    if (this._view === "overview") {
      if (Date.now() - this._chartTs > CHART_REFRESH_MS) this._loadChart();
      this._renderBody();          // the boiler room stays live; only the cards wait while someone edits
    } else if (this._view === "wood") {
      if (!this._editing()) this._renderBody();
    } else if (!this._draft) {
      this._renderBody();
    } else {
      this._updateLiveProbes();
    }
  }

  async _loadChart() {
    const ents = (this._data && this._data.config && this._data.config.entities) || {};
    const ids = this._chartSeries().map(([role]) => ents[role]).filter(Boolean);
    this._chartTs = Date.now();
    if (!ids.length) { this._chart = null; return; }
    const end = new Date();
    const start = new Date(end.getTime() - CHART_HOURS * 3600 * 1000);
    try {
      const res = await this._hass.callWS({
        type: "history/history_during_period",
        start_time: start.toISOString(), end_time: end.toISOString(),
        entity_ids: ids, minimal_response: true, no_attributes: true, significant_changes_only: false,
      });
      this._chart = { start: start.getTime() / 1000, end: end.getTime() / 1000, res };
    } catch (e) {
      this._chart = { error: e.message || String(e) };
    }
    if (this._view === "overview") this._renderBody();
  }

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
        h1 { font-size:17px; font-weight:700; background:linear-gradient(135deg,#f7b731,#e74c3c);
          -webkit-background-clip:text; -webkit-text-fill-color:transparent; white-space:nowrap; }
        .sub { font-size:11px; color:#8899aa; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
        .hr { display:flex; align-items:center; gap:6px; flex-wrap:wrap; }
        .seg { display:flex; background:rgba(0,0,0,0.25); border-radius:8px; padding:2px; }
        .seg button, .btn { border:none; background:transparent; color:#8899aa; font:inherit; font-size:12px;
          padding:6px 11px; border-radius:6px; cursor:pointer; }
        .seg button.on { background:rgba(247,183,49,0.14); color:#f7b731; }
        .btn { background:rgba(255,255,255,0.05); border:1px solid rgba(255,255,255,0.08); color:#cbd5e1; }
        .btn:hover { background:rgba(247,183,49,0.12); color:#f7b731; }
        .btn.primary { background:linear-gradient(135deg,#f7b731,#e67e22); color:#0a1628; font-weight:700; border:none; }
        .content { padding:18px 20px 40px; max-width:1400px; margin:0 auto; }
        .grid { display:grid; gap:14px; }
        .kpis { grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); }
        .cols { grid-template-columns:repeat(auto-fit,minmax(min(100%,440px),1fr)); margin-top:14px; }
        .card { background:rgba(20,30,48,0.45); border:1px solid rgba(255,255,255,0.07); border-radius:14px; padding:16px; min-width:0; }
        .card.wide { grid-column:1/-1; }
        .card h3 { font-size:13px; font-weight:600; color:#a0aec0; letter-spacing:.02em; margin-bottom:12px;
          display:flex; justify-content:space-between; align-items:baseline; gap:4px 8px; flex-wrap:wrap; }
        .card h3 small { font-weight:400; color:#64748b; font-size:11px; }
        .kpi .lbl { font-size:11px; color:#8899aa; text-transform:uppercase; letter-spacing:.06em; }
        .kpi .val { font-size:28px; font-weight:700; margin:6px 0 2px; font-variant-numeric:tabular-nums; }
        .kpi .val small { font-size:14px; font-weight:500; color:#8899aa; margin-left:3px; }
        .kpi .note { font-size:12px; color:#8899aa; line-height:1.45; }
        .kpi.warn { border-color:rgba(247,183,49,0.35); background:rgba(247,183,49,0.06); }
        .kpi.bad { border-color:rgba(231,76,60,0.4); background:rgba(231,76,60,0.08); }
        .banner { border-radius:12px; padding:12px 14px; font-size:13px; line-height:1.5; margin-bottom:12px;
          background:rgba(0,212,255,0.07); border:1px solid rgba(0,212,255,0.25); }
        .banner.warn { background:rgba(247,183,49,0.08); border-color:rgba(247,183,49,0.35); }
        .banner.err { background:rgba(231,76,60,0.1); border-color:rgba(231,76,60,0.45); }
        .banner b { color:#fff; }
        .banner .act { color:#cbd5e1; margin-top:4px; }
        .bar { height:10px; border-radius:5px; background:rgba(255,255,255,0.06); overflow:hidden; margin-top:8px; }
        .bar span { display:block; height:100%; border-radius:5px; }
        table { width:100%; border-collapse:collapse; font-size:12px; }
        th { text-align:left; color:#64748b; font-weight:500; padding:6px; border-bottom:1px solid rgba(255,255,255,0.06); }
        td { padding:6px; border-bottom:1px solid rgba(255,255,255,0.04); font-variant-numeric:tabular-nums; }
        tr.open td { color:#f7b731; }
        svg text { fill:#94a3b8; font-size:11px; font-family:inherit; }
        .legend { display:flex; gap:14px; flex-wrap:wrap; font-size:11px; color:#8899aa; margin-top:8px; }
        .legend i { display:inline-block; width:10px; height:3px; border-radius:2px; margin-right:5px; vertical-align:3px; }
        .hint { font-size:12px; color:#8899aa; line-height:1.55; margin-top:8px; }
        .hint b { color:#e0e6ed; }
        .muted { color:#64748b; }
        .foot { font-size:11px; color:#64748b; margin-top:18px; line-height:1.6; }
        form .grid2 { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:12px; }
        form .grid2.floorsg { grid-template-columns:repeat(2,minmax(0,1fr)); }   /* one storey per row: name | area */
        label.f { display:flex; flex-direction:column; gap:5px; font-size:12px; color:#a0aec0; }
        label.f span.h { font-size:11px; color:#64748b; }
        label.chk { display:flex; gap:8px; align-items:center; font-size:13px; cursor:pointer; }
        input, select { padding:8px 10px; background:rgba(255,255,255,0.05); border:1px solid rgba(255,255,255,0.12);
          border-radius:8px; color:#fff; font:inherit; font-size:13px; width:100%; }
        input[type=checkbox] { width:auto; }
        select option { background:#1e293b; }
        .probe { display:grid; grid-template-columns:minmax(150px,1fr) minmax(200px,2fr) 110px 80px; gap:8px; align-items:center;
          padding:8px 0; border-bottom:1px solid rgba(255,255,255,0.05); font-size:12px; }
        .probe .name b { display:block; color:#e0e6ed; font-size:13px; }
        .probe .name span { color:#64748b; font-size:11px; }
        .probe .live { font-variant-numeric:tabular-nums; text-align:right; font-size:14px; font-weight:600; }
        .probe .live.bad { color:#e74c3c; } .probe .live.none { color:#64748b; font-weight:400; }
        .probe.head { font-size:11px; color:#64748b; padding:0 0 6px; text-transform:uppercase; letter-spacing:.05em; }
        .actions { display:flex; gap:8px; justify-content:flex-end; margin-top:16px; flex-wrap:wrap; align-items:center; }
        .ok { color:#2ecc71; font-size:12px; }
        .err { color:#e74c3c; font-size:12px; }
        .seg.modes button { font-size:12px; padding:6px 10px; }
        .ctl { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; margin-top:12px; }
        .ctl .lbl { font-size:11px; color:#8899aa; text-transform:uppercase; letter-spacing:.05em; }
        .ctl .v { font-size:22px; font-weight:700; font-variant-numeric:tabular-nums; margin-top:4px; }
        .ctl .v small { font-size:12px; color:#8899aa; font-weight:500; margin-left:3px; }
        .ctl .s { font-size:11px; color:#8899aa; margin-top:2px; line-height:1.4; }
        .sched { margin-top:14px; padding:12px; border:1px solid rgba(255,255,255,0.08); border-radius:12px; background:rgba(255,255,255,0.02); }
        .sched .sh { font-size:11px; color:#8899aa; text-transform:uppercase; letter-spacing:.05em; }
        .sched .sh span { text-transform:none; letter-spacing:0; color:#64748b; margin-left:6px; }
        .sched .slots { display:flex; flex-wrap:wrap; gap:10px; margin-top:10px; align-items:center; }
        .sched .slot { display:flex; flex-wrap:wrap; align-items:center; gap:8px; padding:8px 10px; border-radius:10px; border:1px solid rgba(255,255,255,0.08); min-width:0; }
        .sched .slot.on { border-color:rgba(247,183,49,0.55); background:rgba(247,183,49,0.08); }
        .sched .slot.off { opacity:.5; }
        .sched .slot .k { font-size:12px; color:#cbd5e1; }
        .sched .slot b { font-size:18px; font-variant-numeric:tabular-nums; }
        .sched .slot b small { font-size:11px; color:#8899aa; font-weight:500; margin-left:2px; }
        .sched .pm { display:inline-flex; gap:4px; }
        .sched .hrs { display:inline-flex; align-items:center; gap:4px; font-size:12px; color:#8899aa; }
        .sched .hsel { background:#0f172a; color:#e0e6ed; border:1px solid rgba(255,255,255,0.15); border-radius:8px; padding:4px 6px; font-size:13px; }
        .sched .tgl { display:inline-flex; align-items:center; gap:6px; font-size:12px; color:#cbd5e1; cursor:pointer; }
        .sched .s { font-size:11px; color:#8899aa; margin-top:8px; line-height:1.4; }
        .sched .slots.sb { margin-top:8px; }
        .sched .days { display:inline-flex; flex-wrap:wrap; gap:3px; }
        .sched .day { background:#0f172a; color:#8899aa; border:1px solid rgba(255,255,255,0.15); border-radius:7px; padding:3px 6px; font-size:12px; cursor:pointer; }
        .sched .day.on { color:#0f172a; background:#f7b731; border-color:#f7b731; font-weight:600; }
        .sched .day:disabled { cursor:default; }
        .btns { display:flex; gap:6px; flex-wrap:wrap; margin-top:12px; align-items:center; }
        .btn.sm { padding:5px 9px; font-size:12px; }
        .btn.warn { border-color:rgba(231,76,60,0.4); color:#fca5a5; }
        .pill { display:inline-block; padding:2px 8px; border-radius:10px; font-size:11px; background:rgba(255,255,255,0.06); color:#cbd5e1; }
        .pill.on { background:rgba(46,204,113,0.15); color:#2ecc71; } .pill.hot { background:rgba(231,76,60,0.15); color:#e74c3c; }
        .lock { font-size:13px; color:#cbd5e1; line-height:1.6; }
        .lock b { color:#f7b731; }
        .logl { font-size:12px; line-height:1.55; max-height:260px; overflow:auto; }
        .logl div { padding:3px 0; border-bottom:1px solid rgba(255,255,255,0.04); }
        .logl span { color:#64748b; margin-right:8px; font-variant-numeric:tabular-nums; }
        details summary { cursor:pointer; color:#a0aec0; font-size:12px; margin-top:10px; }
        pre.code { white-space:pre-wrap; font-size:11px; background:rgba(0,0,0,0.3); padding:10px; border-radius:8px; max-height:300px; overflow:auto; margin-top:8px; }
        .inline { display:flex; gap:6px; align-items:center; margin-top:10px; }
        .inline input { width:90px; }
        /* hero: the boiler room on the first screen */
        :host(:fullscreen) { overflow-y:auto; background:#0a1628; }
        :host([data-fs]) { position:fixed; inset:0; z-index:99999; height:auto; overflow-y:auto; -webkit-overflow-scrolling:touch;
          background:#0a1628; padding:env(safe-area-inset-top,0px) env(safe-area-inset-right,0px) env(safe-area-inset-bottom,0px) env(safe-area-inset-left,0px);
          --sa:calc(env(safe-area-inset-top,0px) + env(safe-area-inset-bottom,0px)); }
        :host([data-fs]) .menu-btn { display:none !important; }
        .upd { display:flex; align-items:center; justify-content:center; gap:10px; padding:8px 16px; font-size:13px; color:#fde68a;
          background:rgba(247,183,49,0.12); border-bottom:1px solid rgba(247,183,49,0.25); }
        .upd[hidden] { display:none; }
        .hero { display:flex; flex-direction:column; gap:10px; min-height:560px; margin-bottom:14px;
          height:calc(100vh - var(--hdr, 58px) - 26px - var(--sa, 0px)); height:calc(100dvh - var(--hdr, 58px) - 26px - var(--sa, 0px)); }
        .hero-top { flex:0 0 auto; display:flex; flex-direction:column; gap:6px; }
        .hero-main { flex:1 1 auto; min-height:0; padding:6px 8px; display:flex; }
        .hero-main svg { width:100%; height:100%; display:block; }
        .hero-chart { flex:0 0 25%; min-height:150px; display:flex; flex-direction:column; padding:10px 14px 8px; }
        .hero-chart h3 { margin-bottom:2px; }
        .hc { flex:1 1 auto; min-height:0; display:flex; flex-direction:column; }
        .hc svg { flex:1 1 auto; min-height:0; width:100%; }
        .hc .legend { margin-top:2px; }
        .chips { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
        .chip { display:inline-flex; align-items:center; gap:6px; padding:6px 12px; border-radius:999px; font-size:13px; color:#cbd5e1;
          background:rgba(20,30,48,0.6); border:1px solid rgba(255,255,255,0.08); white-space:nowrap; }
        .chip b { color:#fff; font-weight:600; }
        .chip.ghost { background:transparent; border-color:transparent; color:#64748b; margin-left:auto; }
        .chip.bad { background:rgba(231,76,60,0.15); border-color:rgba(231,76,60,0.5); color:#fca5a5; }
        .chip.warn { background:rgba(247,183,49,0.1); border-color:rgba(247,183,49,0.4); color:#fcd34d; }
        .chip.hot { border-color:rgba(247,183,49,0.45); }
        .led { width:8px; height:8px; border-radius:50%; background:#64748b; display:inline-block; }
        .led.on { background:#2ecc71; box-shadow:0 0 8px #2ecc71; }
        .alarm { border-radius:10px; padding:7px 12px; font-size:13px; line-height:1.4; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
          background:rgba(0,212,255,0.07); border:1px solid rgba(0,212,255,0.25); }
        .alarm.warn { background:rgba(247,183,49,0.08); border-color:rgba(247,183,49,0.35); }
        .alarm.err { background:rgba(231,76,60,0.14); border-color:rgba(231,76,60,0.55); animation:alarmp 1.6s ease-in-out infinite alternate; }
        .alarm b { color:#fff; } .alarm span { color:#cbd5e1; } .alarm .act { color:#94a3b8; }
        .alarm.lock { display:flex; align-items:center; gap:10px; background:rgba(247,183,49,0.1); border-color:rgba(247,183,49,0.5); }
        .alarm.lock .txt { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; }
        .alarm .lockbtn { flex:none; font:inherit; font-size:12px; padding:3px 10px; border-radius:8px; cursor:pointer;
          background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.18); color:#e0e6ed; }
        .alarm .lockbtn:hover { border-color:#f7b731; color:#f7b731; }
        .t-lock { fill:#f7b731; font-size:12px; font-weight:700; }
        .fanbtn { cursor:pointer; }
        .fanbtn:hover .fanhit { fill:rgba(255,255,255,.05); }
        .locks { margin-top:14px; display:grid; gap:6px; }
        .locks .lh { font-size:11px; text-transform:uppercase; letter-spacing:0.08em; color:#94a3b8; }
        .lockrow { display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:8px 10px; border-radius:10px; font-size:13px;
          background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.06); }
        .lockrow .nm { flex:1; min-width:140px; color:#e0e6ed; }
        .lockrow.on { border-color:rgba(247,183,49,0.5); background:rgba(247,183,49,0.08); }
        .seg.sw3 button { min-width:58px; font-weight:600; }
        .seg.sw3 button:disabled { cursor:default; opacity:1; }
        .seg.sw3 button.on.pos-auto { background:rgba(46,204,113,0.18); color:#2ecc71; }
        .seg.sw3 button.on.pos-off { background:rgba(231,76,60,0.2); color:#fca5a5; }
        .seg.sw3 button.on.pos-on { background:rgba(247,183,49,0.22); color:#f7b731; }
        .alarm.hand { background:rgba(0,212,255,0.08); border-color:rgba(0,212,255,0.4); }
        .btn.danger { background:rgba(231,76,60,0.16); border-color:rgba(231,76,60,0.55); color:#fecaca; }
        .btn.danger:hover { background:rgba(231,76,60,0.28); color:#fff; }
        .btn:disabled { opacity:0.45; cursor:not-allowed; }
        .modal-bg { position:fixed; inset:0; z-index:100001; background:rgba(5,10,20,0.74); display:flex; align-items:center; justify-content:center;
          padding:16px; }
        .modal { width:min(500px,100%); max-height:calc(100% - 32px); overflow:auto; background:#111d35; border:1px solid rgba(255,255,255,0.14);
          border-radius:16px; padding:20px 20px 16px; box-shadow:0 24px 70px rgba(0,0,0,0.55); color:#e0e6ed; }
        .modal h4 { margin:0 0 12px; font-size:19px; color:#fff; }
        .modal p { margin:0 0 10px; font-size:14px; line-height:1.55; color:#cbd5e1; }
        .modal p b { color:#fff; }
        .modal .ack { display:flex; gap:10px; align-items:flex-start; padding:10px 12px; border-radius:10px; font-size:13px; line-height:1.45;
          background:rgba(231,76,60,0.08); border:1px solid rgba(231,76,60,0.4); margin:4px 0 14px; cursor:pointer; }
        .modal .ack input { width:18px; height:18px; margin-top:1px; accent-color:#e74c3c; flex:none; }
        .modal .mbtns { display:flex; gap:10px; justify-content:flex-end; flex-wrap:wrap; }
        .modal .mbtns .btn { padding:9px 16px; font-size:14px; }
        .t-h { fill:#e0e6ed; font-size:17px; font-weight:700; }
        .t-h2 { fill:#e0e6ed; font-size:14px; font-weight:700; }
        .t-big { font-size:36px; font-weight:800; }
        .t-big2 { fill:#e0e6ed; font-size:28px; font-weight:800; }
        .t-xl { font-size:46px; font-weight:800; }
        .t-l { font-size:20px; font-weight:700; }
        .t-m { font-size:14px; font-weight:600; }
        .t-s { fill:#94a3b8; font-size:12px; }
        .t-s2 { font-size:12.5px; font-weight:600; }
        .t-v { fill:#e0e6ed; font-size:18px; font-weight:700; }
        svg text.t-in { fill:#0a1628; }
        svg text.dim { fill:#64748b; }
        .pc { fill:none; stroke:#060c18; stroke-width:13; stroke-linecap:round; stroke-linejoin:round; }
        .pp { fill:none; stroke-width:7; stroke-linecap:round; stroke-linejoin:round; }
        .pf { fill:none; stroke:rgba(255,255,255,0.85); stroke-width:2.5; stroke-linecap:round; stroke-dasharray:3 15;
          animation:flow 1s linear infinite; animation-delay:var(--ph-flow,0ms); }
        .pump { fill:#0f172a; stroke:#64748b; stroke-width:2.5; }
        .pump.on { stroke:#2ecc71; filter:drop-shadow(0 0 6px rgba(46,204,113,0.6)); }
        .imp { stroke:#64748b; stroke-width:2.5; stroke-linecap:round; } .imp.on { stroke:#2ecc71; }
        .spin { transform-box:fill-box; transform-origin:center; animation:spin 1.2s linear infinite; animation-delay:var(--ph-spin,0ms); }
        .flame { transform-box:fill-box; transform-origin:50% 100%; animation:flick 0.7s ease-in-out infinite alternate; animation-delay:var(--ph-flick,0ms); }
        .flame.f2 { animation-duration:0.55s; } .flame.f3 { animation-duration:0.8s; } .flame.low { opacity:0.55; }
        .hotpulse { animation:hp 1.2s ease-in-out infinite alternate; animation-delay:var(--ph-pulse,0ms); }
        .bub { fill:rgba(255,255,255,0.65); animation:bub 3s linear infinite; }
        .smoke { fill:#94a3b8; opacity:0; transform-box:fill-box; transform-origin:center; animation:smoke 3.6s ease-out infinite; }
        .smoke.low { fill:#64748b; }
        .draw { stroke-dasharray:1; stroke-dashoffset:1; animation:draw 1.6s ease-out forwards; }
        .endp { opacity:0; animation:fadein 0.5s ease-out forwards; }
        @keyframes flow { to { stroke-dashoffset:-18; } }
        @keyframes spin { to { transform:rotate(360deg); } }
        @keyframes flick { from { transform:scaleY(0.82) skewX(-4deg); opacity:0.8; } to { transform:scaleY(1.06) skewX(4deg); opacity:1; } }
        @keyframes hp { from { stroke-opacity:0.35; } to { stroke-opacity:1; } }
        @keyframes bub { 0% { transform:translateY(0); opacity:0; } 15% { opacity:0.7; } 100% { transform:translateY(-330px); opacity:0; } }
        @keyframes draw { to { stroke-dashoffset:0; } }
        @keyframes smoke { 0% { transform:translate(0,0) scale(.5); opacity:0; } 20% { opacity:.45; } 100% { transform:translate(12px,-34px) scale(1.7); opacity:0; } }
        @keyframes fadein { to { opacity:1; } }
        @keyframes alarmp { from { box-shadow:0 0 0 rgba(231,76,60,0); } to { box-shadow:0 0 18px rgba(231,76,60,0.35); } }
        @media (prefers-reduced-motion: reduce) {
          .pf, .spin, .flame, .bub, .hotpulse, .alarm.err { animation:none; }
          .smoke { animation:none; opacity:.3; }
          .draw { stroke-dasharray:none; animation:none; } .endp { opacity:1; animation:none; }
        }
        @media (max-width:700px), (max-height:520px) {
          .hero { height:auto; min-height:0; }
          .hero-main svg { height:auto; }
          .hero-chart { flex:none; height:auto; }
          .hc svg { flex:none; height:auto; }
          .chip.ghost { margin-left:0; }
          .alarm { white-space:normal; }
        }
        @media (max-width:700px) {
          .header { padding:8px 12px; } .content { padding:12px 12px 32px; }
          .kpi .val { font-size:24px; }
          .probe { grid-template-columns:1fr 90px; }
          .probe select { grid-column:1/-1; } .probe .off { grid-column:1/-1; } .probe.head { display:none; }
        }
      </style>
      <div class="wrap">
        <div class="header">
          <div class="hl">
            <button class="menu-btn" title="Menu">☰</button>
            <div style="min-width:0">
              <h1>🔥 Ogrzewanie</h1>
              <div class="sub" id="sub">Kocioł, bufor ciepła i CWU · Smarting HOME</div>
            </div>
          </div>
          <div class="hr">
            <div class="seg" id="views">
              <button data-view="overview" class="on">Przegląd</button>
              <button data-view="wood">Drewno</button>
              <button data-view="settings">Ustawienia</button>
            </div>
            <button class="btn" id="refresh" title="Odśwież">⟳</button>
            <button class="btn" id="fs" title="Pełny ekran — kotłownia na cały ekran, ekran nie gaśnie">⛶</button>
          </div>
        </div>
        <div class="upd" id="upd" hidden>Jest nowsza wersja panelu Ogrzewanie. <button class="btn" id="updbtn">Odśwież</button></div>
        <div class="content" id="body"><div class="banner">Wczytywanie…</div></div>
      </div>`;
    const root = this.shadowRoot;
    root.querySelector(".menu-btn").addEventListener("click", () =>
      this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true })));
    root.querySelector(".menu-btn").classList.toggle("show", !!this._narrow);
    root.querySelectorAll("#views button").forEach((b) => b.addEventListener("click", () => {
      this._view = b.dataset.view;
      this._draft = null;
      this._saveMsg = "";
      this._skel = false;
      root.querySelectorAll("#views button").forEach((x) => x.classList.toggle("on", x === b));
      if (this._view === "overview") this._chartTs = 0;
      this._load();
    }));
    root.querySelector("#refresh").addEventListener("click", () => { this._chartTs = 0; this._load(); });
    root.querySelector("#fs").addEventListener("click", () => this._toggleFullscreen());
    root.querySelector("#updbtn").addEventListener("click", () => {
      if (this._cssFs) store("session", CSSFS_KEY, "1");
      location.reload();
    });
    this._showUpdate();
    if (this._cssFs) this._fsChanged();       // full screen restored before the header existed
    this._measure();
    root.getElementById("body").addEventListener("click", (e) => {
      const b = e.target.closest("[data-act]");
      if (b && !b.disabled && b.tagName !== "SELECT") this._onAction(b.dataset.act, b.dataset);
    });
    root.getElementById("body").addEventListener("change", (e) => {
      const t = e.target;
      if (t.tagName === "SELECT" && t.dataset.act) { t.blur(); this._onAction(t.dataset.act, { ...t.dataset, value: t.value }); }
    });
    root.getElementById("body").addEventListener("input", (e) => {
      this._touched = Date.now();
      if (e.target.id === "loadkg") this._loadKg = e.target.value;
      if (e.target.id === "vto") {
        this._vto = Number(e.target.value);
        const out = this.shadowRoot.getElementById("vtoval");
        if (out) out.textContent = `${this._vto} %`;
      }
    });
    root.getElementById("body").addEventListener("focusin", () => { this._touched = Date.now(); });
  }

  _renderBody() {
    const body = this.shadowRoot.getElementById("body");
    if (!body) return;
    if (this._error) {
      this._skel = false;
      body.innerHTML = `<div class="banner err">Nie udało się pobrać danych modułu: <b>${esc(this._error)}</b></div>`;
      return;
    }
    if (!this._data) return;
    if (this._view === "settings") {
      this._skel = false;
      body.innerHTML = this._settingsHtml();
      this._bindSettings();
      return;
    }
    if (this._view === "wood") {
      this._skel = false;
      body.innerHTML = this._woodHtml();
      return;
    }
    this._renderOverview();
  }

  // ── overview ──────────────────────────────────────────────────────────────
  // The first screen is the boiler room itself (hero: status strip, live diagram, 24 h chart);
  // the cards follow below. Each part is replaced only when its HTML changed, so the
  // animations keep running and the chart's draw-in plays only when new history arrives.
  _renderOverview() {
    const body = this.shadowRoot.getElementById("body");
    const d = this._data;
    if (!d.enabled) {
      this._skel = false;
      body.innerHTML = `<div class="banner warn">Moduł ogrzewania jest wyłączony. Włącz go w zakładce <b>Ustawienia</b>.</div>`;
      return;
    }
    if (!this._skel) {
      body.innerHTML = `<section class="hero" id="hero">
          <div class="hero-top" id="heroTop"></div>
          <div class="hero-main card" id="heroMain"></div>
          <div class="hero-chart card"><h3>Ostatnie ${CHART_HOURS} h <small>°C</small></h3><div class="hc" id="heroChart"></div></div>
        </section>
        <div id="rest"></div>`;
      this._skel = true;
      this._parts = {};
    }
    if (!this._hdr) this._measure();
    const st = d.status || {};
    this._patch("heroTop", this._heroTopHtml(st));
    if (this._patch("heroMain", this._heroSvg(st))) this._phase(this.shadowRoot.getElementById("heroMain"));
    const narrow = this.clientWidth > 0 && this.clientWidth < 700;
    this._patch("heroChart", narrow ? this._chartSvg(600, 300, true) : this._chartSvg(1200, 200, true));
    if (!this._editing()) this._patch("rest", this._restHtml(st));
  }

  // Someone is typing the wood weight or choosing an hour: the cards below the hero wait, so the
  // field is not replaced under the finger. A checkbox keeps the focus after a click — that is not
  // editing — and a field left focused (a wall tablet) holds the cards back for a minute at most.
  // manual mode: a slider that drives the valve to a chosen opening (timed from the position estimate)
  _valveToHtml(v) {
    const want = this._vto ?? Math.round((v.busy ? v.target ?? v.position : v.position ?? 0) / 5) * 5;
    return `<div class="vto" style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:12px;font-size:12px;color:#a0aec0">
      <span>Otwarcie zaworu:</span>
      <input type="range" id="vto" min="0" max="100" step="5" value="${want}" style="flex:1;min-width:140px" ${v.busy ? "disabled" : ""}>
      <b id="vtoval" style="color:#e0e6ed;min-width:44px;text-align:right">${want} %</b>
      <button class="btn sm" data-act="valveto" ${v.busy ? "disabled" : ""}>Ustaw</button>
      <span class="muted" style="flex-basis:100%">teraz ${v.known ? "" : "~"}<span data-vpos>${valvePos(v, this._data)}</span> %${v.busy ? ` · ${valveWord(v)}` : ""} · 0 % = zamknięty (bez ciepła z bufora), 100 % = pełne otwarcie</span>
    </div>`;
  }

  _editing() {
    const f = this.shadowRoot.activeElement;
    if (!f || !(f.tagName === "SELECT" || (f.tagName === "INPUT" && f.type !== "checkbox"))) return false;
    return Date.now() - (this._touched || 0) < EDIT_HOLD_MS;
  }

  _patch(id, html) {
    if (this._parts[id] === html) return false;
    const el = this.shadowRoot.getElementById(id);
    if (!el) return false;
    el.innerHTML = html;
    this._parts[id] = html;
    return true;
  }

  // a re-rendered diagram continues its animations where they were (negative delay = the current phase)
  _phase(el) {
    const now = Date.now();
    for (const [k, ms] of [["flow", 1000], ["spin", 1200], ["flick", 1400], ["pulse", 2400], ["bub", 3000]]) {
      el.style.setProperty(`--ph-${k}`, `${-(now % ms)}ms`);
    }
  }

  _heroTopHtml(st) {
    const d = this._data, c = d.config, ctl = st.control || {}, b = st.boiler || {}, a = st.advice || {};
    const modeLbl = { off: "Wyłączone", manual: "Ręczne", auto: "Automatyczne", summer: "Lato" }[c.mode] || c.mode;
    const chips = [
      `<span class="chip"><i class="led ${c.mode === "off" ? "" : "on"}"></i>Tryb <b>${esc(modeLbl)}</b></span>`,
      `<span class="chip">${b.firing ? "🔥" : "◻"} Kocioł <b style="color:${STATE_COLOR[b.state] || "#e0e6ed"}">${esc(b.label || "—")}</b></span>`,
    ];
    if (ctl.dump) chips.push(`<span class="chip bad">⚠ Zrzut ciepła do domu</span>`);
    if (ctl.limiter) chips.push(`<span class="chip warn">Ogranicznik zasilania</span>`);
    const addNow = !a.locked && a.firing && a.wood_kg != null;
    if (st.buffer) chips.push(`<span class="chip">Bufor <b>${num(st.buffer.charge_pct, 0)}%</b> · ${addNow
      ? `dołóż teraz max <b>${num(a.wood_kg, 0)} kg</b>` : `przyjmie <b>${num(st.buffer.wood_max_kg, 0)} kg</b>`}</span>`);
    if (!a.locked && a.empty_at) chips.push(`<span class="chip">⏳ Ciepła do <b>${hhmm(a.empty_at)}</b></span>`);
    if (!a.locked && a.firing && a.full_kg) chips.push(a.full_now
      ? `<span class="chip hot">🪵 Pora dołożyć <b>~${num(a.full_kg, 0)} kg</b></span>`
      : a.full_at ? `<span class="chip">🪵 Dołóż <b>~${num(a.full_kg, 0)} kg</b> od <b>${hhmm(a.full_at)}</b></span>` : "");
    // lighting: just before the heat runs out — a full load burnt out in one go, then the buffer until the next fire
    if (!a.locked && !a.firing && a.light_at) chips.push(`<span class="chip hot" title="Załaduj od razu pełny załadunek i zostaw kocioł do wypalenia${a.after_empty_at ? ` — ciepła wystarczy potem do ok. ${hhmm(a.after_empty_at)}` : ""}">🪵 ${a.light_now ? "Rozpal <b>teraz</b>" : `Rozpal do <b>${hhmm(a.light_at)}</b>`}${a.wood_kg != null ? ` · ${num(a.wood_kg, 0)} kg` : ""}${a.after_empty_at ? ` → ciepła do <b>${hhmm(a.after_empty_at)}</b>` : ""}</span>`);
    if (st.runtime_h != null && (a.locked || !a.empty_at)) chips.push(`<span class="chip">⏳ Bufor na <b>${fmtHours(st.runtime_h)}</b></span>`);
    chips.push(`<span class="chip ghost">odczyt ${hhmm(st.updated)}</span>`);
    let html = `<div class="chips">${chips.join("")}</div>`;
    const ents = c.entities || {};
    if (!["boiler_out", "buffer_top", "buffer_bottom"].some((r) => ents[r])) {
      html += `<div class="alarm warn">Nie przypisano jeszcze czujników — w zakładce <b>Ustawienia</b> wybierz sondy kotła, bufora i CWU.</div>`;
    }
    const lk = ctl.lockout || {}, pumpC = ctl.pump || {};
    const conf = { pump: pumpC.configured, dhw_pump: (ctl.dhw_pump || {}).configured, valve: (ctl.valve || {}).configured };
    for (const el of ["pump", "dhw_pump", "valve"]) {
      if (!lk[el] || !conf[el]) continue;
      html += `<div class="alarm lock"><span class="txt">🔒 <b>${LOCK_NAMES[el]} ${LOCKED_WORD[el]}</b>
        <span>wyłącznikiem awaryjnym: automatyka i zabezpieczenia ${el === "valve" ? "nie poruszą siłownika" : "jej nie włączą"}.</span></span>
        ${el === "valve" ? `<button class="lockbtn" data-act="lockask" data-el="${el}" data-on="0">Odblokuj…</button>`
          : `<button class="lockbtn" data-act="swask" data-el="${el}" data-pos="auto">AUTO…</button>`}</div>`;
    }
    const hand = ctl.force_on || {};
    for (const el of ["pump", "dhw_pump"]) {
      if (!hand[el] || !conf[el]) continue;
      html += `<div class="alarm lock hand"><span class="txt">✋ <b>${LOCK_NAMES[el]}: RĘKA</b>
        <span>pracuje na stałe z przełącznika w panelu, niezależnie od trybu i automatyki.</span></span>
        <button class="lockbtn" data-act="swask" data-el="${el}" data-pos="auto">AUTO…</button></div>`;
    }
    if (pumpC.configured && pumpC.on == null) {
      // the pump's Shelly is off the network: whatever AUTO / 0 / RĘKA says, nothing here can switch it
      const open = (ctl.valve || {}).pump_gone;
      html += `<div class="alarm err">📡 <b>Shelly pompy CO nie odpowiada</b> <span>— z panelu ani automatycznie nie da się jej teraz włączyć ani wyłączyć.</span>${
        open ? ` <span>W kotle się pali, więc zawór jest otwarty awaryjnie.</span>` : ""}
        <span class="act">Sprawdź w kotłowni, czy pompa pracuje, oraz zasilanie i Wi-Fi Shelly.</span></div>`;
    } else if (pumpC.forced_active) {
      html += `<div class="alarm ${pumpC.forced === "probe" ? "warn" : "err"}">⚙️ <b>Pompa CO pracuje awaryjnie</b> <span>(${FORCE_TEXT[pumpC.forced] || ""}).</span>${
        pumpC.forced === "probe" ? ` <span class="act">Wyłączy się, gdy sondy wrócą. Przy montażu albo bez wody: tryb „Wyłączone” albo wyłącznik awaryjny.</span>` : ""}</div>`;
    } else if (c.mode === "off" && pumpC.forced && !lk.pump) {
      html += `<div class="alarm">ℹ️ <b>Tryb „Wyłączone”</b> <span>— zabezpieczenie pompy CO nie działa (${FORCE_TEXT[pumpC.forced] || ""}).</span></div>`;
    }
    for (const al of st.alarms || []) {
      html += `<div class="alarm ${LEVEL_CLASS[al.level] || "info"}" title="${esc(al.action || "")}">${LEVEL_ICON[al.level] || ""} <b>${esc(al.title)}</b>
        <span>${esc(al.message)}</span>${al.action ? ` <span class="act">→ ${esc(al.action)}</span>` : ""}</div>`;
    }
    return html;
  }

  _restHtml(st) {
    let html = `<div class="grid kpis">${this._kpis(st)}</div>`;
    if (this._msg) html += `<div class="banner ${this._msgErr ? "err" : ""}" style="margin-top:14px">${esc(this._msg)}</div>`;
    html += `<div class="grid cols">
      <div class="card">${this._controlHtml(st)}</div>
      <div class="card">${this._advisorHtml(st)}</div>
    </div>`;
    html += `<div class="grid cols">
      <div class="card wide"><h3>Palenia w kotle <small>jedno palenie = od rozpalenia do wygaśnięcia; ciepło z drewna = zmiana w buforze i CWU + to, co w tym czasie wziął dom</small></h3>${this._sessionsHtml(st)}</div>
      ${(this._data.config.entities || {}).flue_gas ? `<div class="card">${this._flueHtml(st)}</div>` : ""}
      <div class="card">${this._seasonHtml()}</div>
      <div class="card"><h3>Dziennik decyzji <small>sterowanie, bezpieczeństwo, doradca</small></h3>${this._logHtml()}</div>
    </div>`;
    html += `<div class="foot">Bezpieczeństwo kotła zapewniają termiczny zawór bezpieczeństwa na wężownicy schładzającej, termostaty kotła
      i Laddomat — działają bez prądu i bez Home Assistanta. Integracja może tylko odebrać ciepło (zrzut do grzejników, pompa CO),
      nigdy go nie blokuje; w trybie „Wyłączone” niczego nie przełącza. Pompą Laddomatu i wentylatorem kotła steruje wyłącznie kocioł.</div>`;
    return html;
  }

  _kpis(st) {
    const b = st.boiler || {}, buf = st.buffer, dhw = st.dhw, probes = st.probes || {}, coil = st.dhw_coil || {};
    const out = [];
    const trend = b.trend_k_min;
    const arrow = trend == null ? "" : trend > 0.2 ? " ↑" : trend < -0.2 ? " ↓" : " →";
    const bCls = b.state === "overheat" ? "bad" : (b.temp_c != null && b.temp_c >= (this._data.config.warn_c || 88)) ? "warn" : "";
    out.push(`<div class="card kpi ${bCls}"><div class="lbl">Kocioł</div>
      <div class="val" style="color:${STATE_COLOR[b.state] || "#e0e6ed"}">${num(b.temp_c)}<small>°C${arrow}</small></div>
      <div class="note"><b style="color:${STATE_COLOR[b.state] || "#e0e6ed"}">${esc(b.label || "—")}</b>${trend != null ? ` · ${num(trend, 2)} K/min` : ""}${
        outletC(probes, this._data.config) != null ? `<br>wyjście z kotła <b style="color:#e0e6ed">${num(outletC(probes, this._data.config))} °C</b>` : ""}${b.since ? `<br>od ${fmtTime(b.since)}` : ""}${
        b.flue_c != null ? `<br>spaliny <b style="color:#e0e6ed">${num(b.flue_c, 0)} °C</b>${b.flue_trend_k_min != null ? ` · ${num(b.flue_trend_k_min, 1)} K/min` : ""}` : ""}</div></div>`);
    if (buf) {
      const pct = buf.charge_pct ?? 0;
      out.push(`<div class="card kpi ${pct >= 95 ? "warn" : ""}"><div class="lbl">Bufor</div>
        <div class="val">${num(buf.charge_pct, 0)}<small>%</small></div>
        <div class="note">${num(buf.energy_kwh)} z ${num(buf.capacity_kwh, 0)} kWh · średnio ${num(buf.mean_c)} °C${buf.estimated ? "<br>jedna sonda — szacunek" : ""}</div>
        <div class="bar"><span style="width:${Math.min(Math.max(pct, 0), 100)}%; background:linear-gradient(90deg,#00d4ff,#f7b731,#e74c3c)"></span></div></div>`);
      out.push(`<div class="card kpi"><div class="lbl">Bufor przyjmie jeszcze</div>
        <div class="val">${num(buf.wood_max_kg, 0)}<small>kg drewna</small></div>
        <div class="note">${num(buf.space_kwh)} kWh miejsca · ${num(buf.kwh_per_kg, 1)} kWh/kg w wodzie<br>bez odbioru przez dom — przy grzaniu domu można więcej</div></div>`);
    }
    if (st.runtime_h != null || st.discharge_kw != null) {
      out.push(`<div class="card kpi"><div class="lbl">Bufor wystarczy na</div>
        <div class="val">${st.runtime_h != null ? fmtHours(st.runtime_h) : "—"}</div>
        <div class="note">${st.discharge_kw != null ? `odbiór ${num(st.discharge_kw, 2)} kW (średnia z ostatniej godziny)` : ""}
        ${st.runtime_h != null ? `<br>do ok. ${new Date(Date.now() + st.runtime_h * 3600e3).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" })}` : ""}</div></div>`);
    }
    if (dhw) {
      out.push(`<div class="card kpi"><div class="lbl">CWU</div>
        <div class="val">${num(dhw.temp_c)}<small>°C</small></div>
        <div class="note">${num(dhw.energy_kwh)} kWh · ${num(dhw.charge_pct, 0)}% do ${num(this._data.config.dhw_target_c, 0)} °C${this._coilNote(st)}</div></div>`);
    } else if (coil.temp_c != null) {
      out.push(`<div class="card kpi"><div class="lbl">Wężownica CWU — zasilanie</div>
        <div class="val">${num(coil.temp_c)}<small>°C</small></div>
        <div class="note">${this._coilNote(st).replace(/^<br>/, "")}</div></div>`);
    }
    const room = probes.room || {};
    const cfg = this._data.config;
    const ctlNight = !!(st.control || {}).night;
    const ctlT = (st.control || {}).room_target ?? cfg.room_target_c;
    if ((cfg.floors || 1) >= 2) {
      const rows = (st.floors || []).map((f) => `${f.ref ? "◉ " : ""}${esc(f.name)}: <b style="color:#e0e6ed">${f.temp_c != null ? `${num(f.temp_c)} °C` : "—"}</b>${f.humidity != null ? ` · ${num(f.humidity, 0)}%` : ""}${f.view_only ? " <span class=\"muted\">(podgląd, poza średnią)</span>" : ""}`);
      out.push(`<div class="card kpi"><div class="lbl">Dom — średnio</div>
        <div class="val">${num(st.house_c)}<small>°C</small></div>
        <div class="note">${rows.join("<br>")}<br>zadana ${num(ctlT)} °C${ctlNight ? " (noc)" : ""}${cfg.floor_areas && cfg.floor_areas.some((a) => a) ? " · średnia ważona powierzchnią" : ""}</div></div>`);
    } else if (room.value != null || st.humidity != null) {
      out.push(`<div class="card kpi"><div class="lbl">Dom</div>
        <div class="val">${num(room.value)}<small>°C</small></div>
        <div class="note">zadana ${num(ctlT)} °C${ctlNight ? " (noc)" : ""}${st.humidity != null ? ` · wilgotność ${num(st.humidity, 0)}%` : ""}</div></div>`);
    }
    return out.join("");
  }

  // the coil's supply pipe at the tank: its reading, how long the CWU pump has stood, gravity flow
  _coilNote(st) {
    const coil = st.dhw_coil || {}, off = (st.dhw_pump || {}).off_min;
    if (coil.temp_c == null) return "";
    const stood = off != null ? ` · pompa stoi ${fmtHours(off / 60)}` : "";
    const g = coil.gravity ? ` · <b style="color:#f7b731">krążenie grawitacyjne</b>` : coil.suspected ? " · ciepła mimo stojącej pompy" : "";
    return `<br>wężownica ${num(coil.temp_c)} °C${stood}${g}`;
  }

  // ── hero: the whole boiler room on one screen ─────────────────────────────
  // viewBox 1200 × 520. Pipes are drawn in the direction of flow: the dashes of a running
  // circuit move that way. Re-rendering keeps the animations in phase (_phase).
  _heroSvg(st) {
    const d = this._data, c = d.config, p = st.probes || {}, b = st.boiler || {}, ctl = st.control || {};
    const v = (r) => (p[r] && p[r].value != null ? p[r].value : null);
    const lbl = (r) => { const x = v(r); return x == null ? (p[r] && p[r].status !== "missing" ? "⚠" : "—") : `${num(x)}°`; };
    const tb = v("boiler_out"), top = v("buffer_top"), bot = v("buffer_bottom"), dhwT = v("dhw");
    const sup = v("heating_supply"), ret = v("heating_return");
    const flue = v("flue_gas"), coilT = v("dhw_coil_supply"), coilG = st.dhw_coil || {};
    const ents = c.entities || {};
    const fire = !!b.firing, over = b.state === "overheat";
    const lad = st.laddomat || {}, ladOn = lad.on === true;   // started by the boiler's thermostat, not by fire
    const sc = STATE_COLOR[b.state] || "#64748b";
    const pump = ctl.pump || {}, dp = ctl.dhw_pump || {}, valve = ctl.valve || {};
    const coOn = pump.on === true, dhwOn = dp.on === true;
    const lk = ctl.lockout || {};
    const fromBoiler = c.dhw_source === "boiler_out";
    const buf = st.buffer, dhw = st.dhw;
    const pw = (x) => (x != null && x >= 1 ? ` · ${num(x, 0)} W` : "");
    const pipe = (dd, color, flow) => `<path class="pc" d="${dd}"/><path class="pp" d="${dd}" stroke="${color}"/>${flow ? `<path class="pf" d="${dd}"/>` : ""}`;
    const pumpSym = (x, y, on, r = 16) => `<circle cx="${x}" cy="${y}" r="${r}" class="pump${on ? " on" : ""}"/>
      <g class="${on ? "spin" : ""}"><path class="imp${on ? " on" : ""}" d="M${x} ${y - r + 5}V${y + r - 5}M${x - r + 5} ${y}H${x + r - 5}M${x - r + 8} ${y - r + 8}L${x + r - 8} ${y + r - 8}M${x + r - 8} ${y - r + 8}L${x - r + 8} ${y + r - 8}"/></g>
      <circle cx="${x}" cy="${y}" r="3.5" fill="#cbd5e1"/>`;
    // buffer probe heights → gradient stops and labels
    const hTop = Number(c.probe_top_h) || 0.85, hBot = Number(c.probe_bottom_h) || 0.15;
    const yTop = 470 - 400 * hTop, yBot = 470 - 400 * hBot;
    const supC = tempColor(sup ?? top), retC = tempColor(ret ?? (sup != null ? sup - 10 : bot));
    const feedC = tempColor(fromBoiler ? tb : top);
    const pos = valvePos(valve, this._data);
    // the hot-water coil sits in the lower part of the tank (as in the real one); its supply enters at y 430
    // buffer ports as plumbed (bobrek): the hot-water coil takes the very top (the hottest layer, y 108), the CH
    // circuit a little lower (y 170) — it mixes down anyway. Where the two lines cross, one hops over the other.
    const feed = fromBoiler ? "M190 160H210V30H540V160a10 10 0 0 1 0 20V430H640" : "M495 108H540V430H640";
    const coilBack = fromBoiler ? "M640 478H560V512H215V390H190" : "M640 478H560V445H495";
    const coil = "M640 430H730q8 0 8 8t-8 8H664q-8 0-8 8t8 8H730q8 0 8 8t-8 8H640";

    let s = `<svg viewBox="0 0 1200 520" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Kotłownia na żywo">
      <defs>
        <linearGradient id="hgBuf" x1="0" y1="1" x2="0" y2="0">
          <stop offset="0" stop-color="${tempColor(bot ?? top)}"/><stop offset="${hBot}" stop-color="${tempColor(bot ?? top)}"/>
          <stop offset="${hTop}" stop-color="${tempColor(top ?? bot)}"/><stop offset="1" stop-color="${tempColor(top ?? bot)}"/>
        </linearGradient>
        <linearGradient id="hgShine" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stop-color="#fff" stop-opacity=".22"/><stop offset=".35" stop-color="#fff" stop-opacity="0"/>
          <stop offset=".85" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".25"/>
        </linearGradient>
        <linearGradient id="hgSteel" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stop-color="#2a3a52"/><stop offset=".5" stop-color="#1c283b"/><stop offset="1" stop-color="#111a29"/>
        </linearGradient>
        <radialGradient id="hgFire" cx=".5" cy="1" r=".9">
          <stop offset="0" stop-color="#ffd166" stop-opacity=".9"/><stop offset=".5" stop-color="#e67e22" stop-opacity=".45"/>
          <stop offset="1" stop-color="#e74c3c" stop-opacity="0"/>
        </radialGradient>
        <filter id="hgGlow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="6"/></filter>
      </defs>
      <line x1="10" y1="514" x2="1190" y2="514" stroke="rgba(255,255,255,.06)"/>`;

    // pipes first (under the equipment)
    s += pipe("M190 180H240", tempColor(tb), ladOn);
    s += pipe("M300 180H318V100H345", tempColor(tb), ladOn);
    s += pipe("M345 440H318V210H300", tempColor(bot), ladOn);
    s += pipe("M240 210H215V390H190", tempColor(bot), ladOn);
    s += pipe(fromBoiler ? "M495 170H559" : "M495 170H530a10 10 0 0 1 20 0H559", tempColor(top), coOn);
    s += pipe("M591 170H647", supC, coOn);
    s += pipe("M683 170H780", supC, coOn);
    s += pipe("M780 315H600V360H550a10 10 0 0 0 -20 0H495", retC, coOn);
    // the mixing valve's bypass (port B): the house's return joins the buffer's hot water in the valve — closed,
    // the valve sends the return alone back to the radiators; the rest of the return goes to the buffer's bottom
    s += pipe("M600 315H575V186", retC, coOn);
    s += pipe(feed, feedC, dhwOn);
    s += pipe(coilBack, tempColor(dhwT), dhwOn);

    // boiler
    s += `<text x="110" y="136" text-anchor="middle" class="t-h">Kocioł</text>
      ${over || fire ? `<rect x="22" y="142" width="176" height="276" rx="18" fill="${over ? "#e74c3c" : "#e67e22"}" opacity="${over ? 0.35 : 0.18}" filter="url(#hgGlow)"/>` : ""}
      <rect x="30" y="150" width="160" height="260" rx="14" fill="url(#hgSteel)" stroke="${sc}" stroke-width="3" class="${over ? "hotpulse" : ""}"/>
      <text x="110" y="205" text-anchor="middle" class="t-big" style="fill:${sc}">${lbl("boiler_out")}</text>
      <text x="110" y="232" text-anchor="middle" class="t-m" style="fill:${sc}">${esc(b.label || "brak danych")}</text>
      ${b.trend_k_min != null ? `<text x="110" y="252" text-anchor="middle" class="t-s">${b.trend_k_min > 0.2 ? "↑" : b.trend_k_min < -0.2 ? "↓" : "→"} ${num(b.trend_k_min, 2)} K/min</text>` : ""}
      <rect x="55" y="270" width="110" height="115" rx="10" fill="#0b1220" stroke="#475569"/>`;
    if (fire) {
      const low = b.state === "burnout" ? " low" : "";
      s += `<rect x="58" y="273" width="104" height="109" rx="8" fill="url(#hgFire)"/>
        <g class="flame${low}"><path d="M78 380C66 350 92 334 86 300C108 326 114 348 104 380Z" fill="#e67e22"/></g>
        <g class="flame f2${low}"><path d="M98 380C90 342 120 326 111 288C136 320 141 352 128 380Z" fill="#f39c12"/></g>
        <g class="flame f3${low}"><path d="M122 380C115 352 141 341 136 312C154 336 154 360 144 380Z" fill="#f7b731"/></g>
        <path d="M66 380H156" stroke="#ffd166" stroke-width="3" stroke-linecap="round" opacity=".7"/>`;
    } else {
      s += `<path d="M70 372H150" stroke="#334155" stroke-width="3" stroke-linecap="round"/>`;
    }

    // flue pipe and chimney above the boiler: smoke while there is a fire; with a flue-gas sensor its reading
    // next to the pipe (the fire seen at once)
    {
      const hasFlue = !!ents.flue_gas;
      const fHot = Number((this._data.config || {}).flue_alarm_c) || 320;   // "spaliny za gorące" — red
      const fc = !hasFlue || flue == null ? "#475569" : flue >= fHot ? "#e74c3c" : flue >= 100 ? "#e67e22" : flue >= 60 ? "#c0846a" : "#64748b";
      const ft = b.flue_trend_k_min;
      const low = b.state === "burnout" ? " low" : "";
      s += `${hasFlue && flue != null && flue >= 100 ? `<rect x="140" y="100" width="32" height="56" rx="8" fill="${fc}" opacity=".35" filter="url(#hgGlow)"/>` : ""}
        <rect x="148" y="112" width="16" height="38" fill="url(#hgSteel)" stroke="${fc}" stroke-width="2"/>
        <rect x="141" y="46" width="30" height="66" rx="2" fill="#1e293b" stroke="#475569" stroke-width="1.5"/>
        <path d="M141 62H171M141 79H171M141 96H171M156 46V62M149 62V79M163 62V79M156 79V96M149 96V112M163 96V112" stroke="#334155" stroke-width="1"/>
        <rect x="137" y="40" width="38" height="7" rx="2" fill="#334155" stroke="#475569" stroke-width="1.5"/>`;
      if (fire) {
        s += [0, -1.2, -2.4].map((dl) =>
          `<circle cx="156" cy="32" r="6" class="smoke${low}" style="animation-delay:${dl}s"/>`).join("");
      }
      if (hasFlue) {
        const tc = flue == null ? "#64748b" : fc === "#64748b" ? "#94a3b8" : fc;
        s += `<path d="M134 90L151 127" stroke="#475569" stroke-width="1"/>
          <circle cx="156" cy="131" r="4.5" fill="${tc}" stroke="#0f172a" stroke-width="1.5"/>
          <rect x="64" y="56" width="70" height="46" rx="9" fill="#0f172a" stroke="${tc}" stroke-width="1.5"/>
          <text x="99" y="73" text-anchor="middle" class="t-s">spaliny</text>
          <text x="99" y="93" text-anchor="middle" class="t-m" style="fill:${tc}">${flue == null ? lbl("flue_gas") : `${num(flue, 0)}°`}${
            ft != null && flue != null ? (ft > 1 ? " ↑" : ft < -1 ? " ↓" : "") : ""}</text>`;
      }
    }

    // the water leaving the boiler as its probe reads it, when the boiler itself is shown with a correction
    // (bobrek: the probe on the outlet, the boiler's own gauge ~7 K higher)
    const outRaw = outletC(p, c);
    if (outRaw != null) {
      s += `<text x="270" y="140" text-anchor="middle" class="t-s dim">wyjście</text>
        <text x="270" y="156" text-anchor="middle" class="t-m" style="fill:${tempColor(outRaw)}">${num(outRaw)}°</text>`;
    }
    // Laddomat: its pump is started by the boiler's own thermostat (Atmos ≈ 75 °C), inferred from the outlet
    s += `<rect x="240" y="160" width="60" height="70" rx="9" fill="#0f172a" stroke="#475569"/>
      ${pumpSym(270, 195, ladOn, 14)}
      <text x="270" y="248" text-anchor="middle" class="t-s">Laddomat</text>
      <text x="270" y="263" text-anchor="middle" class="t-s dim">${lad.on == null ? "" : ladOn ? "pracuje" : `od ${num(lad.on_c, 0)}°`}</text>`;

    // buffer
    s += `<text x="420" y="52" text-anchor="middle" class="t-h">Bufor ${num(c.buffer_l, 0)} L</text>
      <rect x="345" y="70" width="150" height="400" rx="34" fill="url(#hgBuf)" stroke="#64748b" stroke-width="2"/>
      <rect x="345" y="70" width="150" height="400" rx="34" fill="url(#hgShine)"/>`;
    if (fire) {
      s += [[372, 0], [398, -0.8], [426, -1.7], [452, -2.4], [470, -1.2]].map(([x, dl]) =>
        `<circle cx="${x}" cy="452" r="3.5" class="bub" style="animation-delay:calc(var(--ph-bub,0ms) + ${dl}s)"/>`).join("");
    }
    s += `<path d="M345 ${yTop}h14M481 ${yTop}h14M345 ${yBot}h14M481 ${yBot}h14" stroke="rgba(10,22,40,.55)" stroke-width="2"/>
      <text x="420" y="${yTop + 8}" text-anchor="middle" class="t-in t-l">${lbl("buffer_top")}</text>
      <text x="420" y="${yBot + 8}" text-anchor="middle" class="t-in t-l">${lbl("buffer_bottom")}</text>`;
    if (buf) {
      s += `<text x="420" y="266" text-anchor="middle" class="t-in t-xl">${num(buf.charge_pct, 0)}%</text>
        <text x="420" y="292" text-anchor="middle" class="t-in t-m">${num(buf.energy_kwh)} / ${num(buf.capacity_kwh, 0)} kWh</text>
        <text x="420" y="312" text-anchor="middle" class="t-in t-s2">przyjmie ${num(buf.wood_max_kg, 0)} kg</text>`;
    }

    // mixing valve (3-way, motorised)
    s += `<path d="M575 170L559 160V180ZM575 170L591 160V180ZM575 170L565 186H585Z" fill="#0f172a" stroke="#cbd5e1" stroke-width="1.5" stroke-linejoin="round"/>
      <path d="M575 154V170" stroke="#94a3b8" stroke-width="2"/>
      <rect x="564" y="136" width="22" height="18" rx="3" fill="#1e293b" stroke="${valve.busy ? "#f7b731" : "#64748b"}" class="${valve.busy ? "hotpulse" : ""}"/>
      <text x="575" y="149" text-anchor="middle" class="t-s">M</text>
      ${valve.configured ? `<text x="592" y="152" class="t-v">${valve.known ? "" : "~"}<tspan data-vpos>${pos}</tspan>%</text>` : `<text x="593" y="150" class="t-s">zawór</text>`}
      ${valve.configured && valve.busy && !lk.valve ? `<text x="592" y="131" class="t-lock">${valveWord(valve)}</text>` : ""}
      ${valve.configured && lk.valve ? `<text x="593" y="131" class="t-lock">🔒 blokada</text>` : ""}
      <circle cx="600" cy="315" r="4" fill="${retC}" stroke="#0f172a" stroke-width="1.5"/>`;
    // the return from the house: its probe's reading on the line, ΔT of the radiators when both are known
    s += ents.heating_return
      ? `<text x="684" y="304" text-anchor="end" class="t-s">powrót</text>
        <text x="728" y="304" text-anchor="middle" class="t-l" style="fill:${retC}">${lbl("heating_return")}</text>
        ${sup != null && ret != null ? `<text x="728" y="281" text-anchor="middle" class="t-s">ΔT ${num(sup - ret)} K</text>` : ""}`
      : `<text x="728" y="304" text-anchor="middle" class="t-s dim">powrót z domu</text>`;

    // CH pump and supply
    s += pumpSym(665, 170, coOn) + `<text x="665" y="208" text-anchor="middle" class="t-s">pompa CO${coOn ? pw((st.pump || {}).power_w) : ""}</text>
      ${!pump.configured ? `<text x="665" y="223" text-anchor="middle" class="t-s dim">nieprzypisana</text>`
        : lk.pump ? `<text x="665" y="223" text-anchor="middle" class="t-lock">🔒 zablokowana</text>`
        : (ctl.force_on || {}).pump && pump.on != null ? `<text x="665" y="223" text-anchor="middle" class="t-lock">✋ RĘKA</text>`
        : pump.on == null ? `<text x="665" y="223" text-anchor="middle" class="t-lock">brak łączności</text>`
        : pump.forced_active ? `<text x="665" y="223" text-anchor="middle" class="t-lock">awaryjnie</text>` : ""}
      <text x="728" y="158" text-anchor="middle" class="t-l" style="fill:${supC}">${lbl("heating_supply")}</text>
      ${ctl.supply_target != null ? `<text x="728" y="196" text-anchor="middle" class="t-s">zad. ${num(ctl.supply_target, 0)}°</text>` : ""}`;

    // house — one room, or storey by storey (the top one under the roof when there are three)
    const room = v("room");
    const radC = coOn ? supC : "#334155";
    const heatTxt = ctl.dump ? "zrzut ciepła" : coOn ? "grzanie" : ctl.heating_needed ? "zapotrzebowanie" : "bez grzania";
    const target = num(ctl.room_target ?? c.room_target_c) + (ctl.night ? "° noc" : ctl.setback ? "° obn." : "°");
    s += `<path d="M780 160L895 62L1010 160V340H780Z" fill="rgba(255,255,255,.035)" stroke="#475569" stroke-width="2" stroke-linejoin="round"/>`;
    if ((c.floors || 1) >= 2) {
      const fl = st.floors || [];
      const bands = c.floors >= 3 ? [[0, 250, 340], [1, 160, 250], [2, 62, 160]] : [[0, 250, 340], [1, 160, 250]];
      s += `<path d="M782 250H1008" stroke="#334155" stroke-width="1.5" stroke-dasharray="5 5"/>`;
      if (c.floors < 3) s += `<text x="895" y="132" text-anchor="middle" class="t-s">Dom</text>`;
      for (const [i, y0, y1] of bands) {
        const f = fl[i] || {};
        const name = `${f.ref ? "◉ " : ""}${esc(f.name || "")}`;
        const tt = f.temp_c != null ? `${num(f.temp_c)}°` : "—";
        if (y0 === 62) {      // under the roof: name, temperature, humidity below it (as on the storeys) — inside the roof lines
          s += `<text x="895" y="110" text-anchor="middle" class="t-s">${name}</text>
            <text x="895" y="136" text-anchor="middle" class="t-l" style="fill:${f.temp_c != null ? "#e0e6ed" : "#64748b"}">${tt}</text>
            ${f.humidity != null && f.temp_c != null ? `<text x="895" y="153" text-anchor="middle" class="t-s">${num(f.humidity, 0)}%</text>` : ""}`;
          continue;
        }
        const cy = (y0 + y1) / 2;
        s += `<text x="792" y="${y0 + 20}" class="t-s">${name}</text>
          <text x="868" y="${cy + 18}" text-anchor="middle" class="t-big2" style="fill:${f.temp_c != null ? "#e0e6ed" : "#64748b"}">${tt}</text>
          <text x="868" y="${cy + 36}" text-anchor="middle" class="t-s ${f.temp_c != null ? "" : "dim"}">${f.temp_c == null ? "brak czujnika" : f.humidity != null ? `${num(f.humidity, 0)}%` : ""}</text>
          ${coOn ? `<rect x="944" y="${cy - 14}" width="54" height="34" rx="6" fill="${radC}" opacity=".3" filter="url(#hgGlow)"/>` : ""}
          <rect x="948" y="${cy - 10}" width="46" height="26" rx="4" fill="#0f172a" stroke="${radC}" stroke-width="1.5"/>
          ${[0, 1, 2, 3].map((k) => `<rect x="${953 + k * 10}" y="${cy - 6}" width="5" height="18" rx="2" fill="${radC}" opacity="${coOn ? 0.9 : 0.5}"/>`).join("")}`;
      }
      s += `<text x="895" y="362" text-anchor="middle" class="t-s">${st.house_c != null ? `średnio <tspan style="fill:#e0e6ed;font-weight:700">${num(st.house_c)}°</tspan> · ` : ""}zadana ${target} · ${heatTxt}</text>`;
    } else {
      s += `<text x="895" y="132" text-anchor="middle" class="t-s">Dom</text>
        <text x="895" y="206" text-anchor="middle" class="t-big" style="fill:#e0e6ed">${room != null ? `${num(room)}°` : "—"}</text>
        <text x="895" y="230" text-anchor="middle" class="t-s">zadana ${target}${st.humidity != null ? ` · ${num(st.humidity, 0)}%` : ""}</text>
        ${coOn ? `<rect x="846" y="246" width="98" height="54" rx="8" fill="${radC}" opacity=".35" filter="url(#hgGlow)"/>` : ""}
        <rect x="850" y="250" width="90" height="46" rx="6" fill="#0f172a" stroke="${radC}" stroke-width="2"/>
        ${[0, 1, 2, 3, 4, 5, 6].map((i) => `<rect x="${857 + i * 11.5}" y="255" width="7" height="36" rx="3" fill="${radC}" opacity="${coOn ? 0.9 : 0.5}"/>`).join("")}
        <text x="895" y="322" text-anchor="middle" class="t-s">${heatTxt}</text>`;
    }

    // outdoor
    // the sensor's own reading in big when there is one (control goes by it), the forecast underneath for comparison
    if (ctl.t_out != null) {
      const sensor = ctl.t_out_sensor != null;
      s += `<text x="1110" y="58" text-anchor="middle" class="t-s">na zewnątrz${sensor ? " · czujnik" : ctl.t_out_source === "pogoda" ? " · prognoza" : ""}</text>
        <text x="1110" y="92" text-anchor="middle" class="t-big2">${num(sensor ? ctl.t_out_sensor : ctl.t_out)}°</text>
        ${ctl.t_out_damped != null ? `<text x="1110" y="114" text-anchor="middle" class="t-s">średnio ${num(ctl.t_out_damped)}°</text>` : ""}
        ${sensor && ctl.t_out_weather != null ? `<text x="1110" y="132" text-anchor="middle" class="t-s">prognoza ${num(ctl.t_out_weather)}°</text>` : ""}`;
    }

    // a unit heater on the CH circuit (e.g. the garage): its fan runs with the CH pump
    const fan = ctl.fan || {};
    if (fan.configured) {
      const fOn = fan.on === true, fOff = fan.online === false;
      // with the socket's power known, the blades turn only while the fan really draws power
      const fd = fanDraw(this._hass, c, fan);
      const turning = fOn && (!fd.known || fd.drawing);
      const fc = fd.missing ? "#f7b731" : turning ? supC : "#475569";
      const blade = (a) => `<path d="M1110 446q-4-13 0-17q4 4 0 17Z" transform="rotate(${a} 1110 446)" fill="${turning ? "#2ecc71" : "#64748b"}"/>`;
      const roomT = v("fan_room_temp");
      // the whole heater is its on/off button: off → it no longer starts with the CH pump (a heat dump aside)
      const fNo = !!c.fan_off;
      const pwc = fNo ? "#e74c3c" : "#2ecc71";
      s += `<text x="1110" y="380" text-anchor="middle" class="t-s">${esc(fan.name || "Nagrzewnica")}${roomT != null
        ? ` · <tspan style="fill:#e0e6ed;font-weight:700">${num(roomT)} °C</tspan>` : ""}</text>
        <g class="fanbtn" data-act="fantoggle" role="button" aria-label="${fNo ? "Włącz wentylator" : "Wyłącz wentylator"}">
        <title>${fNo ? "Kliknij, aby włączyć wentylator — znów będzie chodził razem z pompą CO"
          : "Kliknij, aby wyłączyć wentylator — przestanie ruszać z pompą CO (przy zrzucie ciepła z kotła i tak ruszy)"}</title>
        <path class="fanhit" d="M1036 420L1110 386L1184 420V514H1036Z" fill="transparent"/>
        <path d="M1040 424L1110 392L1180 424V494H1040Z" fill="rgba(255,255,255,.035)" stroke="${fNo ? "rgba(231,76,60,.55)" : "#475569"}" stroke-width="2" stroke-linejoin="round"/>
        <circle cx="1157" cy="447" r="13" fill="#0f172a" stroke="${pwc}" stroke-width="1.5"/>
        <path d="M1151.5 442.5a7.5 7.5 0 1 0 11 0M1157 438v8" fill="none" stroke="${pwc}" stroke-width="2" stroke-linecap="round"/>
        ${turning || fd.missing ? `<rect x="1084" y="420" width="52" height="52" rx="8" fill="${fc}" opacity=".3" filter="url(#hgGlow)"/>` : ""}
        <rect x="1088" y="424" width="44" height="44" rx="6" fill="#0f172a" stroke="${fc}" stroke-width="1.5"/>
        <g class="${turning ? "spin" : ""}">${[0, 90, 180, 270].map(blade).join("")}</g>
        <circle cx="1110" cy="446" r="3" fill="#cbd5e1"/>
        <text x="1110" y="486" text-anchor="middle" class="${fOff || fd.missing || (fNo && !fOn) ? "t-lock" : "t-s"}">${fOff ? "poza siecią"
          : fd.missing ? "włączony, nie chodzi"
          : fNo && !fOn ? "wyłączony"
          : fNo && fan.dump ? "zrzut ciepła"
          : fan.quiet && !fOn ? `noc — do ${fan.quiet_to}:00`
          : fan.wait_s > 0 ? (fan.wait_to === "on" ? `rusza za ${mmss(fan.wait_s)}` : `stop za ${mmss(fan.wait_s)}`)
          : fOn ? (fd.known ? "wentylator" : `wentylator${pw(fan.power_w)}`) : "stoi"}</text>`;
      if (fd.known) {
        const pc = fd.missing ? "#f7b731" : fd.drawing ? "#2ecc71" : "#64748b";
        s += `<text x="1110" y="508" text-anchor="middle" class="t-s2" style="fill:${pc}">⚡ ${fd.watts == null ? "—" : `${num(fd.watts, 0)} W`}${
          fd.missing ? " — wypięty?" : ""}</text>`;
      }
      s += `</g>`;
    }

    // hot-water pump and tank
    s += pumpSym(540, 260, dhwOn) + `<text x="588" y="256" class="t-s">pompa CWU</text>
      <text x="588" y="271" class="${dp.configured && (lk.dhw_pump || (ctl.force_on || {}).dhw_pump) ? "t-lock" : `t-s ${dp.configured ? "" : "dim"}`}">${dp.configured ? (lk.dhw_pump ? "🔒 zablokowana" : (ctl.force_on || {}).dhw_pump ? `✋ RĘKA${dhwOn ? pw((st.dhw_pump || {}).power_w) : ""}` : dhwOn ? `ładuje${pw((st.dhw_pump || {}).power_w)}` : dp.buffer_wait ? `czeka: bufor ${num(dp.buffer_wait, 0)} %` : "stoi") : "nieprzypisana"}</text>
      <text x="700" y="345" text-anchor="middle" class="t-h2">CWU ${num(c.dhw_l, 0)} L</text>
      <rect x="640" y="355" width="120" height="150" rx="26" fill="${tempColor(dhwT)}" opacity=".85" stroke="#64748b" stroke-width="2"/>
      <rect x="640" y="355" width="120" height="150" rx="26" fill="url(#hgShine)"/>`;
    if (ents.dhw_coil_supply) {
      const cc = coilT == null ? "#64748b" : tempColor(coilT);
      s += `<circle cx="616" cy="430" r="5" fill="${cc}" stroke="#0f172a" stroke-width="1.5"/>
        <text x="600" y="404" text-anchor="middle" class="t-s">zasilanie</text>
        <text x="600" y="421" text-anchor="middle" class="t-s2" style="fill:${cc}">${lbl("dhw_coil_supply")}</text>
        ${coilG.gravity ? `<text x="603" y="459" text-anchor="middle" class="t-lock">⚠ grawitacja</text>`
          : coilG.suspected ? `<text x="603" y="459" text-anchor="middle" class="t-s">bez pompy</text>` : ""}`;
    }
    s += `<path class="pc" d="${coil}" style="stroke-width:8"/><path class="pp" d="${coil}" stroke="${dhwOn ? feedC : "#475569"}" style="stroke-width:4.5"/>${dhwOn ? `<path class="pf" d="${coil}"/>` : ""}`;
    s += `<text x="700" y="398" text-anchor="middle" class="t-in t-big2">${lbl("dhw")}</text>`;
    if (dhw) {
      s += `<text x="700" y="417" text-anchor="middle" class="t-in t-s2">${num(dhw.charge_pct, 0)}% · ${num(dhw.energy_kwh)} kWh</text>
        <text x="776" y="440" class="t-s">zadana ${num(c.dhw_target_c, 0)}°</text>`;
    }
    return s + `</svg>`;
  }

  // ── 24 h chart (hero) ────────────────────────────────────────────────────
  // the fixed series plus one per storey (named after it) when the house has storeys; a storey as the
  // reference is its own line, marked — no second "Dom" line of the same sensor
  _chartSeries() {
    const c = (this._data && this._data.config) || {};
    const n = Number(c.floors) || 1;
    const names = c.floor_names || [];
    const ents = c.entities || {};
    const floorRef = n >= 2 && (c.room_ref || "floor") === "floor";
    const out = CHART_SERIES.filter(([r]) => !(r === "room" && floorRef))
      .map(([r, name, col]) => [r, r === "room" && n >= 2 ? `Dom — ${names[c.room_floor || 0] || ""} (czujnik odniesienia)` : name, col]);
    if (n >= 2) {
      const colors = ["#f472b6", "#fde68a", "#94a3b8"];
      for (let i = 0; i < n; i++) {
        const id = ents[`floor${i}_temp`];
        if (!floorRef && id && id === ents.room) continue;
        const mark = floorRef && i === (c.room_floor || 0) ? " (odniesienie)" : "";
        out.push([`floor${i}_temp`, `${names[i] || `Kondygnacja ${i + 1}`}${mark}`, colors[i]]);
      }
    }
    return out;
  }

  _chartSvg(W, H, anim) {
    const c = this._chart;
    if (!c) return `<div class="muted" style="font-size:12px">Brak przypisanych czujników albo historii.</div>`;
    if (c.error) return `<div class="muted" style="font-size:12px">Historia niedostępna: ${esc(c.error)}</div>`;
    const ents = this._data.config.entities || {}, offs = this._data.config.offsets || {};
    const L = 34, R = 56, T = 10, B = 22;
    const series = [];
    let lo = Infinity, hi = -Infinity;
    for (const [role, name, color] of this._chartSeries()) {
      const id = ents[role];
      const rows = id && c.res ? c.res[id] : null;
      if (!rows || !rows.length) continue;
      const pts = [];
      for (const r of rows) {
        const val = parseFloat(r.s ?? r.state);
        const ts = r.lu ?? r.lc ?? (r.last_updated ? Date.parse(r.last_updated) / 1000 : null);
        if (!Number.isFinite(val) || ts == null || val <= -55 || val >= 125) continue;
        const v = val + (Number(offs[role]) || 0);
        pts.push([Math.max(ts, c.start), v]);
        lo = Math.min(lo, v); hi = Math.max(hi, v);
      }
      if (pts.length) { pts.push([c.end, pts[pts.length - 1][1]]); series.push({ name, color, pts }); }
    }
    if (!series.length) return `<div class="muted" style="font-size:12px">Brak danych w historii.</div>`;
    lo = Math.floor((lo - 2) / 10) * 10; hi = Math.ceil((hi + 2) / 10) * 10;
    const x = (ts) => L + (ts - c.start) / (c.end - c.start) * (W - L - R);
    const y = (v) => T + (hi - v) / (hi - lo) * (H - T - B);
    let svg = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Temperatury z ostatniej doby">`;
    const step = hi - lo > 60 ? 20 : 10;
    for (let g = lo; g <= hi; g += step) {
      svg += `<line x1="${L}" x2="${W - R}" y1="${y(g)}" y2="${y(g)}" stroke="rgba(255,255,255,0.06)"/><text x="${L - 6}" y="${y(g) + 4}" text-anchor="end">${g}°</text>`;
    }
    for (let h = 0; h <= CHART_HOURS; h += 3) {
      const ts = c.start + h * 3600;
      const t = new Date(ts * 1000).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" });
      const anchor = h === 0 ? "start" : h === CHART_HOURS ? "end" : "middle";
      svg += `<text x="${x(ts)}" y="${H - 5}" text-anchor="${anchor}">${t}</text>`;
    }
    series.forEach((s, i) => {
      let dd = "";
      s.pts.forEach(([ts, v], k) => { dd += k === 0 ? `M${x(ts).toFixed(1)} ${y(v).toFixed(1)}` : ` H${x(ts).toFixed(1)} V${y(v).toFixed(1)}`; });
      const last = s.pts[s.pts.length - 1];
      const delay = anim ? ` style="animation-delay:${(i * 0.18).toFixed(2)}s"` : "";
      const endDelay = anim ? `animation-delay:${(1.4 + i * 0.18).toFixed(2)}s;` : "";
      svg += `<path d="${dd}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" pathLength="1" class="${anim ? "draw" : ""}"${delay}/>
        <circle cx="${x(last[0]).toFixed(1)}" cy="${y(last[1]).toFixed(1)}" r="3.5" fill="${s.color}" class="${anim ? "endp" : ""}" style="${endDelay}"/>
        <text x="${(x(last[0]) + 7).toFixed(1)}" y="${(y(last[1]) + 4).toFixed(1)}" style="${endDelay}fill:${s.color};font-weight:600" class="${anim ? "endp" : ""}">${num(last[1])}°</text>`;
    });
    svg += "</svg>";
    const legend = series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join("");
    return svg + `<div class="legend">${legend}</div>`;
  }

  _controlHtml(st) {
    const d = this._data, c = d.config, ctl = st.control || {}, admin = d.admin;
    const modes = d.modes || {};
    const modeBtns = Object.entries(modes).map(([k, label]) =>
      `<button data-act="mode" data-mode="${k}" class="${c.mode === k ? "on" : ""}" ${admin ? "" : "disabled"} title="${esc(label)}">${esc({ off: "Wyłączone", manual: "Ręczne", auto: "Auto", summer: "Lato" }[k] || label)}</button>`).join("");
    const v = ctl.valve || {}, pump = ctl.pump || {}, dpump = ctl.dhw_pump || {};
    const supply = ((st.probes || {}).heating_supply || {}).value;
    const ret = ((st.probes || {}).heating_return || {}).value;
    let html = `<h3>Sterowanie <small>${esc(ctl.mode_label || "")}</small></h3>
      <div class="seg modes">${modeBtns}</div>`;
    if (ctl.dump) html += `<div class="banner err" style="margin-top:12px">⚠️ <b>Zrzut ciepła do domu</b> — kocioł przegrzany: zawór otwarty, pompa CO włączona.</div>`;
    if (ctl.limiter) html += `<div class="banner warn" style="margin-top:12px">Ogranicznik: zasilanie powyżej ${num(c.supply_max_c, 0)} °C — zawór jest przymykany.</div>`;
    if (ctl.buffer_first) html += `<div class="banner warn" style="margin-top:12px">🔒 <b>Najpierw bufor</b> — ${esc(ctl.buffer_first.replace(/^najpierw bufor — /, ""))}.
      Gdy w domu zrobi się o 1 °C chłodniej niż zadana, dom dostanie ciepło od razu. Zrzut ciepła działa zawsze.</div>`;
    else if (c.buffer_first && c.mode === "auto") html += `<div class="hint" style="margin-top:8px">🔓 Najpierw bufor włączone (od ${num(c.buffer_first_c, 0)} °C na dole bufora) — w tym paleniu dom już dostaje ciepło albo w kotle się nie pali.</div>`;
    const corr = ctl.room_corr ? ` ${ctl.room_corr > 0 ? "+" : ""}${num(ctl.room_corr)} K korekta z domu` : "";
    const hrs = (h) => `${String(Number(h) || 0).padStart(2, "0")}:00`;
    const dayNight = ctl.setback ? `🏠 obniżenie, do ${hrs(ctl.setback.to)}` : ctl.night ? `🌙 noc, do ${hrs(c.night_to)}`
      : c.night_enabled ? `☀️ dzień, do ${hrs(c.night_from)}` : "☀️ dzień — bez obniżenia nocnego";
    html += `<div class="ctl">
      <div><div class="lbl">Zasilanie zadane</div><div class="v">${num(ctl.supply_target)}<small>°C</small></div>
        <div class="s">krzywa ${num(ctl.curve_c)} °C${corr}${ctl.note ? `<br>${esc(ctl.note)}` : ""}</div></div>
      <div><div class="lbl">Zasilanie</div><div class="v">${num(supply)}<small>°C</small></div>
        <div class="s">${ret != null ? `powrót ${num(ret)} °C${supply != null ? ` · ΔT ${num(supply - ret)} K` : ""}<br>` : ""}${ctl.heating_needed ? "dom grzany" : c.mode === "auto" ? "bez zapotrzebowania" : ""}</div></div>
      <div><div class="lbl">Na zewnątrz</div><div class="v">${num(ctl.t_out_sensor != null ? ctl.t_out_sensor : ctl.t_out)}<small>°C</small></div>
        <div class="s">${ctl.t_out_source ? `z: ${esc(ctl.t_out_source)}` : "brak danych"}${ctl.t_out_sensor != null && ctl.t_out_weather != null ? ` · prognoza ${num(ctl.t_out_weather)} °C` : ""}${ctl.t_out_damped != null ? ` · średnio ${num(ctl.t_out_damped)} °C` : ""}</div></div>
      <div><div class="lbl">Zadana w domu</div><div class="v">${num(ctl.room_target)}<small>°C</small></div>
        <div class="s">${dayNight}</div></div>
    </div>`;
    html += this._scheduleHtml(st, ctl, c, true, hrs);   // the house temperatures: every HA user (everyone at home sets them)
    if (v.configured) {
      const pos = valvePos(v, this._data);
      html += `<div style="margin-top:14px; font-size:12px; color:#a0aec0">Zawór mieszający: <b style="color:#e0e6ed"><span data-vpos>${pos}</span>%</b>
        ${v.known ? "(szacunek z czasu pracy)" : '<span class="pill hot">nieskalibrowany</span>'}
        ${v.busy ? "" : v.saturated === "open" ? '<span class="pill hot">w pełni otwarty — bufor za zimny</span>' : v.saturated === "close" ? '<span class="pill">zamknięty</span>' : ""}
        ${v.busy ? `<span class="pill on">${valveWord(v)}</span>` : ""}
        <div class="bar"><span data-vbar style="width:${Math.min(Math.max(pos, 0), 100)}%; background:linear-gradient(90deg,#00d4ff,#e67e22)"></span></div></div>`;
    } else {
      html += `<div class="hint">Siłownik zaworu nie jest skonfigurowany — zadana temperatura zasilania jest podpowiedzią do ręcznego ustawienia zaworu.</div>`;
    }
    const pill = (on) => (on == null ? '<span class="pill">brak odczytu</span>' : on ? '<span class="pill on">pracuje</span>' : '<span class="pill">stoi</span>');
    if (pump.configured) {
      html += `<div style="margin-top:10px; font-size:12px; color:#a0aec0">Pompa CO: ${pill(pump.on)}</div>`;
    }
    if (dpump.configured) {
      const auto = c.mode === "auto" || c.mode === "summer";
      html += `<div style="margin-top:6px; font-size:12px; color:#a0aec0">Pompa CWU: ${pill(dpump.on)}
        ${dpump.dump ? '<span class="pill hot">zrzut ciepła do CWU</span>' : ""}
        ${dpump.reason && c.mode !== "off" ? `<span class="muted">· ${auto || dpump.dump ? "" : "w trybie Auto: "}${esc(dpump.reason)}</span>` : ""}</div>`;
    }
    const fan = ctl.fan || {};
    if (fan.configured) {
      html += `<div style="margin-top:6px; font-size:12px; color:#a0aec0">${esc(fan.name || "Nagrzewnica")} — wentylator:
        ${fan.online === false ? '<span class="pill hot">gniazdko poza siecią</span>' : pill(fan.on)}${fanDraw(this._hass, c, fan).known ? ` · ⚡ ${num(fan.power_w, 0)} W` : fan.on && fan.power_w >= 1 ? ` · ${num(fan.power_w, 0)} W` : ""}
        ${fanDraw(this._hass, c, fan).missing ? '<span class="pill hot">gniazdko włączone, a pobór 0 W — wypięta wtyczka albo wyłączona nagrzewnica?</span>' : ""}
        ${fan.wait_s > 0 ? `<span class="pill">${fan.wait_to === "on" ? "rusza" : "wyłączy się"} za ${mmss(fan.wait_s)}</span>` : ""}
        ${c.fan_off ? '<span class="pill hot">⏻ wyłączony</span>' : fan.quiet && !fan.dump ? `<span class="pill">🌙 noc — do ${fan.quiet_to}:00</span>` : ""}
        <button class="btn sm ${c.fan_off ? "primary" : ""}" data-act="fantoggle">${c.fan_off ? "Włącz wentylator" : "Wyłącz wentylator"}</button>
        <span class="muted">· ${fan.follows ? (c.mode === "off" ? "w trybie Wyłączone moduł go nie przełącza"
          : c.fan_off ? (fan.dump ? "wyłączony, ale trwa zrzut ciepła z kotła — pracuje, dopóki zrzut się nie skończy"
            : "nie rusza z pompą CO; przy zrzucie ciepła z kotła i tak pracuje")
          : fan.dump ? "zrzut ciepła z kotła — pracuje od razu, bez czekania"
          : fan.quiet ? "w nocy nie rusza z pompą CO; przy zrzucie ciepła z kotła i tak pracuje"
          : `rusza ${num((fan.delay_s || 120) / 60, 0)} min po starcie pompy CO (nagrzewnica już ciepła), przy zrzucie ciepła od razu; gaśnie ${num((fan.delay_s || 120) / 60, 0)} min po zatrzymaniu pompy`) : "przypisz przekaźnik pompy CO"}</span></div>`;
      html += this._fanQuietHtml(fan, c, admin, hrs);
    }
    const lkC = ctl.lockout || {};
    const lockItems = [["pump", pump.configured], ["dhw_pump", dpump.configured], ["valve", v.configured]].filter(([, ok]) => ok);
    const handC = ctl.force_on || {};
    if (lockItems.length) {
      html += `<div class="locks"><div class="lh">Przełączniki AUTO / 0 / RĘKA</div>${lockItems.map(([el]) => {
        if (el === "valve") {
          const on = !!lkC[el];
          return `<div class="lockrow ${on ? "on" : ""}"><span class="nm">${on ? "🔒" : "🔓"} ${LOCK_NAMES[el]}</span>
            <span class="pill ${on ? "hot" : ""}">${on ? LOCKED_WORD[el] : "normalna praca"}</span>
            <button class="btn sm ${on ? "" : "danger"}" data-act="lockask" data-el="${el}" data-on="${on ? 0 : 1}">${on ? "Odblokuj…" : "Zablokuj…"}</button></div>`;
        }
        const pos = lkC[el] ? "off" : handC[el] ? "on" : "auto";
        // every HA user: all three positions, like the switch in the box (heating_ha._household_command)
        const can = (p) => pos !== p;
        const segs = [["auto", "AUTO"], ["off", "0"], ["on", "RĘKA"]].map(([p, lbl]) =>
          `<button class="${pos === p ? `on pos-${p}` : ""}" ${can(p) ? `data-act="swask" data-el="${el}" data-pos="${p}"` : "disabled"}>${lbl}</button>`).join("");
        return `<div class="lockrow ${pos === "auto" ? "" : "on"}"><span class="nm">${pos === "off" ? "🔒" : pos === "on" ? "✋" : "⚙️"} ${LOCK_NAMES[el]}</span>
          <span class="seg sw3">${segs}</span></div>`;
      }).join("")}<div class="hint">AUTO: pompą steruje moduł. 0: wyłączona, nic jej nie włączy (także zabezpieczenia). RĘKA: pracuje na stałe, niezależnie od trybu.
        Fizyczny przełącznik AUTO–0–RĘKA w skrzynce działa niezależnie od panelu. Przełączać może każdy domownik.</div></div>`;
    }
    if (admin && c.mode !== "off" && (v.configured || pump.configured || dpump.configured)) {
      const manual = c.mode === "manual";
      html += `<div class="btns">
        ${v.configured && manual ? `<button class="btn sm" data-act="cmd" data-cmd="valve_close" data-seconds="5">◀ Zimniej 5 s</button>
          <button class="btn sm" data-act="cmd" data-cmd="valve_open" data-seconds="5">Cieplej 5 s ▶</button>
          <button class="btn sm" data-act="cmd" data-cmd="valve_stop">■ Stop</button>` : ""}
        ${v.configured ? (v.homing_s > 0
          ? `<button class="btn sm" disabled title="Zawór dojeżdża do pełnego zamknięcia">Kalibracja trwa… ${mmss(v.homing_s)}${v.power_w != null ? ` · ⚡ ${num(v.power_w, 1)} W` : ""}</button>`
          : `<button class="btn sm" data-act="cmd" data-cmd="valve_home" title="Dojazd do pełnego zamknięcia (ok. ${num((Number(c.valve_run_s) || 0) + 10, 0)} s)">Kalibruj zawór</button>`) : ""}
      </div>${v.configured && manual ? this._valveToHtml(v) : ""}<div class="btns">
        ${pump.configured && manual ? `<button class="btn sm" data-act="cmd" data-cmd="pump_on">Pompa CO ON</button><button class="btn sm" data-act="cmd" data-cmd="pump_off">Pompa CO OFF</button>` : ""}
        ${dpump.configured && manual ? `<button class="btn sm" data-act="cmd" data-cmd="dhw_pump_on">Pompa CWU ON</button><button class="btn sm" data-act="cmd" data-cmd="dhw_pump_off">Pompa CWU OFF</button>` : ""}
      </div>${manual ? "" : '<div class="hint">Przyciski zaworu i pomp działają w trybie „Ręczne”.</div>'}`;
    }
    return html;
  }

  /** The advisor's wood column: while a fire burns — what fits now and when a full load fits; else — the load
   *  for the next lighting. Both capped by the boiler's power (a warm buffer takes only what the boiler gives
   *  above the house's draw). */
  _advisorWoodHtml(a, c) {
    const perKg = `${num(a.per_kg, 2)} kWh/kg${a.learned_used ? " (z ważenia)" : " (z ustawień)"}`;
    const boiler = a.boiler_kw ? ` · kocioł ${num(a.boiler_kw, 0)} kW` : "";
    if (a.firing) {
      const v = a.wood_kg == null ? "—" : a.wood_kg > 0 ? `max ${num(a.wood_kg, 0)}<small>kg</small>` : "nie dokładaj";
      const full = !a.full_kg ? "" : a.full_now
        ? `<b style="color:#f7b731">Pora na pełny załadunek: ~${num(a.full_kg, 0)} kg</b> (dom na ${num(c.burn_hours, 0)} h)`
        : a.full_at ? `pełny załadunek ~${num(a.full_kg, 0)} kg od <b>${hhmm(a.full_at)}</b>${a.full_pct != null ? ` (bufor ~${num(a.full_pct, 0)} %)` : ""}`
        : "pełny załadunek: bufor nie zrobi miejsca przed wygaśnięciem";
      return `<div><div class="lbl">Dołóż teraz</div><div class="v">${v}</div>
        <div class="s">${full}${full ? "<br>" : ""}${perKg}${boiler}</div></div>`;
    }
    const lbl = a.light_at ? "Załaduj przy rozpaleniu" : "Załaduj";
    const cycle = a.after_empty_at
      ? `<br><b style="color:#e0e6ed">całość od razu i do wypalenia → ciepła do ${hhmm(a.after_empty_at)}</b>${a.next_light_at ? `, następne rozpalenie ok. ${hhmm(a.next_light_at)}` : ""}` : "";
    return `<div><div class="lbl">${lbl}</div><div class="v">${a.wood_kg != null ? num(a.wood_kg, 0) : "—"}<small>kg</small></div>
      <div class="s">${a.fill_kwh != null ? `${num(a.fill_kwh)} kWh: bufor, CWU i dom przez ${num(c.burn_hours, 0)} h` : ""}${cycle}<br>${perKg}${boiler}</div></div>`;
  }

  _advisorHtml(st) {
    const a = st.advice || {}, d = this._data;
    let html = `<h3>Doradca palenia <small>PRO</small></h3>`;
    if (a.locked) {
      return html + `<div class="lock"><b>Funkcja PRO.</b> Doradca uczy się strat ciepła domu z danych bufora i prognozy pogody,
        podpowiada <b>do której rozpalić</b> i <b>ile drewna załadować</b>, żeby nie przegrzać bufora, oraz liczy koszt sezonu.
        Monitoring, alarmy bezpieczeństwa i sterowanie krzywą pogodową działają bez licencji.</div>`;
    }
    const b = a.building || {};
    const basis = a.basis === "model" ? "z modelu domu i prognozy pogody" : a.basis === "trend" ? "z odbioru w ostatniej godzinie" : "";
    html += `<div class="ctl">
      <div><div class="lbl">Bufor wystarczy do</div><div class="v">${a.empty_at ? fmtTime(a.empty_at) : "—"}</div><div class="s">${esc(basis)}</div></div>
      <div><div class="lbl">Rozpal do</div><div class="v" style="color:#f7b731">${a.firing ? "pali się" : a.light_now ? "teraz" : a.light_at ? fmtTime(a.light_at) : "—"}</div>
        <div class="s">${a.firing ? "" : `${leadTxt(d.config.light_lead_h)} przed końcem ciepła`}</div></div>
      ${this._advisorWoodHtml(a, d.config)}
      <div><div class="lbl">Dom potrzebuje</div><div class="v">${a.demand_24h_kwh != null ? num(a.demand_24h_kwh, 0) : "—"}<small>kWh / 24 h</small></div>
        <div class="s">${a.demand_kw != null ? `teraz ${num(a.demand_kw, 2)} kW` : ""}</div></div>
    </div>
    <div class="hint">Model domu: ${b.ua_w_k != null ? `<b>${num(b.ua_w_k, 0)} W/K</b> strat (R² ${b.r2 != null ? num(b.r2, 2) : "—"}, ${b.samples} h danych)`
      : `uczy się — ${b.samples || 0} z min. 24 godzin bez palenia${d.weather_entities && d.weather_entities.length ? "" : "; brak encji pogody w HA"}`}${
      b.ua_w_k == null && b.draw_w_k != null ? `; do liczenia drewna: pobór domu ok. <b>${num(b.draw_w_k, 0)} W/K</b> z rozładowania bufora (${num(b.draw_h, 0)} h danych)` : ""}.
      ${a.forecast_hours ? `Prognoza: ${a.forecast_hours} h.` : ""}</div>
    <div class="hint"><b>Najmniej drewna:</b> rozpal, gdy ciepło w buforze się kończy, załaduj od razu pełny załadunek
      i zostaw kocioł do wypalenia — pali wtedy pełną mocą i czysto, a całe ciepło przyjmuje pusty bufor. Dom grzeje się
      potem z bufora aż do następnego rozpalenia. Drewno dokładane do ciepłego bufora dławi kocioł (wentylator zwalnia,
      drewno się tli, więcej sadzy w wymienniku), a nadmiar ciepła kończy się zrzutem do domu.</div>`;
    html += `<div class="inline"><button class="btn sm primary" data-act="view" data-view="wood">⚖️ Wpisz zważone drewno</button></div>
      <div class="hint">Zważone załadunki — także dokładki w trakcie palenia — wpisujesz w zakładce <b>Drewno</b>.</div>`;
    return html;
  }

  // ── wood: weighing every load and how long the heat lasts ─────────────────────
  _woodHtml() {
    const d = this._data, st = d.status || {}, a = st.advice || {}, w = st.wood || {};
    const fire = st.session, last = st.last_session;
    const loadsOf = (f) => (f && Array.isArray(f.loads) ? f.loads : []);
    let html = this._msg ? `<div class="banner ${this._msgErr ? "err" : ""}">${esc(this._msg)}</div>` : "";

    // how long the heat lasts: the buffer plus what the weighed wood in the firebox will still give
    html += `<div class="card"><h3>⏱️ Na ile wystarczy <small>bufor + drewno, które jeszcze pali się w kotle</small></h3>`;
    if (a.locked) {
      html += `<div class="lock"><b>Funkcja PRO.</b> Doradca liczy, na ile wystarczy ciepło z bufora i z drewna w kotle,
        i podpowiada, kiedy rozpalić. Ważenie drewna i zapis załadunków działają bez licencji.</div></div>`;
    } else {
      const basis = { model: "z modelu domu i prognozy pogody", history: "z historii zważonych paleń i prognozy pogody",
        trend: "z odbioru ciepła w ostatniej godzinie" }[a.basis] || "";
      const left = a.empty_at ? (a.empty_at - Date.now() / 1000) / 3600 : null;
      html += `<div class="ctl">
        <div><div class="lbl">Wystarczy do</div><div class="v" style="color:#f7b731">${a.empty_at ? hhmm(a.empty_at) : "—"}</div>
          <div class="s">${left != null ? `za ok. ${num(Math.max(left, 0), 1)} h · ${esc(fmtTime(a.empty_at))}` : ""}<br>${esc(basis)}</div></div>
        <div><div class="lbl">Bufor</div><div class="v">${num(a.buffer_kwh ?? (st.buffer || {}).energy_kwh, 1)}<small>kWh</small></div>
          <div class="s">ciepło użytkowe w buforze</div></div>
        <div><div class="lbl">Drewno w kotle</div><div class="v">${a.fire_left_kwh != null ? num(a.fire_left_kwh, 1) : "—"}<small>kWh</small></div>
          <div class="s">${fire ? (fire.wood_kg ? (fullyWeighed(fire) ? `z ${num(fire.wood_kg, 1)} kg zważonych w tym paleniu` : "palenie ważone dopiero od dokładki — nie do policzenia") : "pali się — zważ załadunek, żeby je doliczyć") : "kocioł nie pali"}</div></div>
        <div><div class="lbl">Dom bierze</div><div class="v">${a.demand_kw != null ? num(a.demand_kw, 2) : "—"}<small>kW</small></div>
          <div class="s">${a.demand_24h_kwh != null ? `${num(a.demand_24h_kwh, 0)} kWh na dobę` : ""}</div></div>
      </div>`;
      if (!a.basis || a.basis === "trend") {
        const b = a.building || {};
        html += `<div class="banner warn" style="margin-top:12px">Moduł jeszcze nie wie, ile ciepła bierze dom, więc nie policzy, na ile wystarczy ${fire ? "palenie z buforem" : "bufor"}.
          Wystarczy <b>jedno palenie zważone w całości</b> (od rozpałki po ostatnią dokładkę): gdy rozpalisz następny raz, moduł policzy z niego,
          ile dom zużył — i od tej chwili pokaże czas tutaj, w doradcy i w liczeniu drewna.${b.cycles ? ` Zważone palenia w historii: ${b.cycles}.` : ""}</div>`;
      } else if (a.basis === "history") {
        const b = a.building || {};
        html += `<div class="hint">Dom: ok. <b>${num(b.cycle_w_k, 0)} W/K</b> z ${b.cycles} zważon${b.cycles === 1 ? "ego palenia" : "ych paleń"} (kWh/kg z ustawień: ${num((d.config.wood_kwh_per_kg || 0) * (d.config.efficiency || 0), 2)}). Im więcej zważonych paleń, tym dokładniej.</div>`;
      }
      html += `</div>`;
    }

    // booking a load
    const pending = Array.isArray(w.pending) ? w.pending : [];
    const lastOpen = !fire && last && w.last_open;
    let state;
    if (fire) {
      state = `🔥 <b>Pali się od ${hhmm(fire.start)}</b> · zważone w tym paleniu: <b>${fire.wood_kg ? `${num(fire.wood_kg, 1)} kg` : "nic"}</b>${loadsOf(fire).length ? ` (${loadsOf(fire).length} ${loadsOf(fire).length === 1 ? "wpis" : "wpisy"})` : ""}`;
      if (loadsOf(fire).length && !fullyWeighed(fire)) {
        state += `<div style="color:#f7b731;margin-top:6px">⚠ Palenie trwa od ${hhmm(fire.start)}, a pierwszy wpis jest z ${hhmm(loadsOf(fire)[0].ts)} — wcześniejszych załadunków nie zważono.
          Te kilogramy liczą się do kosztu, ale z tego palenia moduł nie uczy się zużycia domu. Pełne ważenie zacznij przy następnym rozpaleniu: zważ pierwszy załadunek i wybierz „Rozpalam teraz”.</div>`;
      } else if (fire.unweighed_kwh != null && fire.wood_kg) {
        // more heat than the booked wood can give (hm.unweighed_kwh): a reload most likely went in unweighed
        state += `<div style="color:#f7b731;margin-top:6px">⚖️ To palenie dało już ok. ${num(fire.heat_kwh, 0)} kWh, a wpisane ${num(fire.wood_kg, 1)} kg daje ok. ${num(fire.heat_kwh - fire.unweighed_kwh, 0)} kWh.
          Dokładałeś bez ważenia? Wpisz dokładkę poniżej — choćby na oko, tyle ile zwykle. Inaczej z tego palenia moduł nie nauczy się, ile ciepła bierze dom.</div>`;
      }
    } else if (pending.length) {
      state = `⏳ <b>Czeka na rozpalenie: ${num(w.pending_kg, 1)} kg</b> — trafi do palenia, które moduł rozpozna w ciągu ${w.pending_hold_h || 3} h`;
    } else {
      state = `Kocioł nie pali.${last ? ` Ostatnie palenie ${hhmm(last.start)}–${hhmm(last.end)}, zważone: ${last.wood_kg ? `<b>${num(last.wood_kg, 1)} kg</b>` : "nic"}.` : ""}`;
    }
    const buttons = fire
      ? `<button class="btn primary" data-act="load" data-target="current">➕ Dodaj do bieżącego palenia</button>`
      : `<button class="btn primary" data-act="load" data-target="next">🔥 Rozpalam teraz — do nowego palenia</button>
         ${lastOpen ? `<button class="btn" data-act="load" data-target="last">Do ostatniego palenia (${hhmm(last.start)}–${hhmm(last.end)})</button>` : ""}`;
    const entries = fire ? loadsOf(fire) : pending.length ? pending : lastOpen ? loadsOf(last) : [];
    const canUndo = entries.length > 0 || pending.length > 0;
    html += `<div class="card" style="margin-top:14px"><h3>⚖️ Wpisz zważone drewno <small>każdy załadunek, także dokładki w trakcie palenia</small></h3>
      <div style="font-size:14px;line-height:1.6">${state}</div>
      <div class="inline" style="flex-wrap:wrap;gap:10px;margin-top:12px">
        <input id="loadkg" type="number" inputmode="decimal" min="0.5" max="200" step="0.1" placeholder="kg" value="${esc(this._loadKg || "")}"
          style="width:120px;font-size:22px;font-weight:700;padding:8px 10px">
        <span style="color:#a0aec0">kg</span>
        ${buttons}
        ${canUndo ? `<button class="btn sm" data-act="undoload">↶ Cofnij ostatni wpis</button>` : ""}
      </div>
      ${entries.length ? `<div class="hint" style="margin-top:10px">${entries.map((x) => `${hhmm(x.ts)} · <b>${num(x.kg, 1)} kg</b>`).join(" &nbsp;·&nbsp; ")}</div>` : ""}
    </div>`;

    // why and how
    html += `<div class="card" style="margin-top:14px"><h3>❗ Dlaczego ważenie jest takie ważne</h3>
      <div class="banner warn" style="font-size:14px">Bez wagi moduł tylko <b>zgaduje</b>, ile drewna spaliłeś i ile ciepła bierze dom.
        Zważone palenia to jedyny pomiar, z którego się tego uczy — a od tego zależy wszystko, co liczy:
        <b>na ile wystarczy palenie i bufor</b>, <b>do której rozpalić</b>, <b>ile drewna załadować</b>
        (za dużo = przegrzany bufor i zrzut ciepła, za mało = zimny dom), zużycie i koszt sezonu.</div>
      <ol style="margin:10px 0 0 18px;padding:0;line-height:1.7;font-size:14px">
        <li><b>Waż każdy załadunek przed włożeniem do kotła</b> — w koszu: wytaruj pusty kosz (albo odejmij jego wagę), nałóż drewno, odczytaj kg.</li>
        <li><b>Wpisz od razu, przy kotle</b> — z telefonu, w tej zakładce. Nie odkładaj na później: łatwo pomylić palenia.</li>
        <li><b>Dokładasz w trakcie palenia?</b> Zważ i wpisz każdą dokładkę osobno („Dodaj do bieżącego palenia”) — sumują się.</li>
        <li><b>Ważysz przed rozpaleniem?</b> Wybierz „Rozpalam teraz” — moduł rozpoznaje rozpalenie po 10–30 min, a wpis na nie poczeka.</li>
        <li><b>Waż całe palenie</b>, od rozpałki po ostatnią dokładkę. Jeden pominięty załadunek psuje wynik — wtedy cofnij wpisy tego palenia.</li>
        <li>Pomyłka? <b>„Cofnij ostatni wpis”</b> usuwa ostatnią pozycję.</li>
        <li>Na start wystarczą <b>2–3 palenia zważone w całości</b>; potem waż przy zmianie drewna (inny gatunek, wilgotność).</li>
      </ol></div>`;

    // heating costs: the price as bought (per stacked or solid metre) turned into zł/kg by the kind of wood
    const c = d.config || {}, price = c.wood_price_kg;
    const months = d.monthly || [];
    const thisMonth = months.length ? months[months.length - 1] : null;
    const now = new Date();
    const curKey = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
    const mNow = thisMonth && thisMonth.month === curKey ? thisMonth : null;
    const season = months.reduce((acc, m) => acc + (m.cost || 0), 0);
    const unitName = { mp: "mp", m3: "m³", kg: "kg" }[c.wood_price_unit || "mp"];
    html += `<div class="card" style="margin-top:14px"><h3>💰 Koszty ogrzewania <small>drewno × cena</small></h3>`;
    if (!price) {
      html += `<div class="hint">Podaj <b>rodzaj drewna</b> i <b>cenę</b> (np. 300 zł za metr przestrzenny) w Ustawieniach → Doradca i koszty.</div>`;
    } else {
      html += `<div class="ctl">
        <div><div class="lbl">Ten miesiąc</div><div class="v">${mNow && mNow.cost != null ? num(mNow.cost, 0) : "0"}<small>zł</small></div>
          <div class="s">${mNow ? `~${num(mNow.wood_kg, 0)} kg · ${mNow.fires} paleń` : "bez paleń"}</div></div>
        <div><div class="lbl">Średnio na dobę</div><div class="v">${mNow && mNow.cost != null ? num(mNow.cost / Math.max(now.getDate(), 1), 0) : "—"}<small>zł</small></div>
          <div class="s">w tym miesiącu</div></div>
        <div><div class="lbl">Sezon</div><div class="v">${num(season, 0)}<small>zł</small></div>
          <div class="s">${months.length} ${months.length === 1 ? "miesiąc" : "mies."} z paleniami</div></div>
        <div><div class="lbl">Cena</div><div class="v">${num(price, 2)}<small>zł/kg</small></div>
          <div class="s">${c.wood_price != null ? `${num(c.wood_price, 0)} zł/${unitName}` : ""}${c.wood_price_unit !== "kg" ? ` · ${esc((WOOD_KINDS[c.wood_kind] || "").split(" (")[0])}, ok. ${num(c.wood_kg_per_unit, 0)} kg/${unitName}` : ""}</div></div>
      </div>
      <div class="hint">Palenia bez ważenia liczą się z ciepła oddanego do bufora i domu (szacunek); zważone — z wagi. Im więcej zważonych paleń, tym dokładniejszy koszt.</div>`;
    }
    html += `</div>`;

    // weighed fires
    const weighed = (d.sessions || []).filter((x) => x.wood_kg).slice(-10).reverse();
    html += `<div class="card" style="margin-top:14px"><h3>📒 Zważone palenia</h3>${weighed.length
      ? `<table><tr><th>Palenie</th><th>Czas</th><th>Drewno</th><th>Ciepło</th>${price ? "<th>Koszt</th>" : ""}</tr>${weighed.map((x) => `<tr><td>${esc(fmtTime(x.start))}</td>
          <td>${x.duration_h != null ? `${num(x.duration_h, 1)} h` : "—"}</td><td><b>${num(x.wood_kg, 1)} kg</b>${Array.isArray(x.loads) && x.loads.length > 1 ? ` <span class="muted">(${x.loads.length} wpisy)</span>` : ""}${fullyWeighed(x) ? "" : ` <span class="pill hot" title="${x.missed_loads ? "palenie dało znacznie więcej ciepła, niż daje wpisane drewno — pewnie nie wszystkie dokładki zważone" : "pierwszy wpis później niż godzinę po rozpaleniu — wcześniejszych załadunków nie zważono"}">część palenia</span>`}${x.failed_light ? ` <span class="pill" title="rozpalenie nie chwyciło — to drewno się nie spaliło i nie liczy się do nauki kWh/kg">nie chwyciło</span>` : ""}</td>
          <td>${x.heat_kwh != null ? `${num(x.heat_kwh, 0)} kWh` : x.stored_kwh != null ? `${num(x.stored_kwh, 0)} kWh w zbiornikach` : "—"}</td>${price ? `<td>${num(x.wood_kg * price, 0)} zł</td>` : ""}</tr>`).join("")}</table>`
      : `<div class="hint">Jeszcze żadnego. Pierwsze zważone palenie pojawi się tutaj.</div>`}</div>`;
    return html;
  }

  // the exchanger check: each fire's flue peak against the limit (before a cleaning is logged) or against the
  // clean exchanger (the first fires after one) — hm.flue_review
  _flueHtml(st) {
    const r = this._data.flue_review || {};
    const c = this._data.config || {};
    const cur = st.session || {};
    let html = `<h3>🧹 Spaliny i wymiennik <small>szczyt = najwyższa średnia spalin z 30 minut palenia</small></h3>`;
    let status;
    if (r.due) {
      status = `<div class="banner warn" style="font-size:14px"><b>Pora wyczyścić wymiennik.</b> Ostatnie ${r.due_fires} palenia miały szczyt
        ${(r.peaks || []).map((p) => `${num(p, 0)} °C`).join(" i ")} — ${r.basis === "baseline"
          ? `co najmniej ${num(c.flue_rise_k, 0)} K więcej niż czysty wymiennik (${num(r.baseline_c, 0)} °C)`
          : `próg to ${num(r.limit_c, 0)} °C`}. Wyczyść rury i turbulatory, potem kliknij „Wyczyściłem wymiennik”.</div>`;
    } else if (r.basis === "learning") {
      status = `<div style="font-size:14px">Po czyszczeniu ${fmtTime(r.cleaned_at)} moduł zbiera wzorzec czystego wymiennika:
        <b>${r.baseline_n} z ${r.baseline_need}</b> paleń (liczy się palenie ze spalinami od 100 °C przez co najmniej 2 h).</div>`;
    } else {
      const last = (r.recent || []).slice(-1)[0];
      status = `<div style="font-size:14px">${last ? `Ostatnie palenie: szczyt <b>${num(last.peak_c, 0)} °C</b>` : "Brak pełnego palenia ze spalinami"}
        · limit <b>${num(r.limit_c, 0)} °C</b> <span class="muted">${r.basis === "baseline" ? `(czysty wymiennik ${num(r.baseline_c, 0)} °C + ${num(c.flue_rise_k, 0)} K)` : "(próg z ustawień — do pierwszego zapisanego czyszczenia)"}</span></div>`;
    }
    if (r.high_after_clean) {
      status += `<div class="banner warn" style="margin-top:8px">Po czyszczeniu szczyt spalin nadal ma ${num(r.baseline_c, 0)} °C, czyli co najmniej
        ${num(c.flue_clean_c, 0)} °C. Sam wymiennik tego nie obniży: sprawdź ciąg komina (regulator ciągu), ustawienie powietrza
        pierwotnego i wtórnego według instrukcji kotła i grubość polan (cienkie, bardzo suche palą się za szybko).</div>`;
    }
    if (cur.flue_avg_c != null) {
      status += `<div class="hint" style="margin-top:8px">Trwające palenie: średnio ${num(cur.flue_avg_c, 0)} °C${cur.flue_peak_c != null ? `, szczyt ${num(cur.flue_peak_c, 0)} °C` : ""}.</div>`;
    }
    const rows = (r.recent || []).slice().reverse().map((x) => `<tr><td>${fmtTime(x.start)}</td><td>${num(x.avg_c, 0)} °C</td>
      <td><b>${num(x.peak_c, 0)} °C</b>${x.baseline ? ' <span class="muted">wzorzec</span>' : ""}</td>
      <td>${x.hot_min ? fmtHours(x.hot_min / 60) : "—"}</td></tr>`).join("");
    const canUndo = r.cleaned_at && Date.now() / 1000 - r.cleaned_at <= 48 * 3600;
    html += `${status}
      ${rows ? `<div style="overflow-x:auto;margin-top:10px"><table><thead><tr><th>Palenie</th><th>Średnio</th><th>Szczyt</th>
        <th>Od ${num(c.flue_clean_c, 0)} °C</th></tr></thead><tbody>${rows}</tbody></table></div>` : ""}
      <div class="inline" style="flex-wrap:wrap;gap:10px;margin-top:12px">
        <button class="btn primary" data-act="cleanlog">🧹 Wyczyściłem wymiennik</button>
        ${canUndo ? `<button class="btn sm" data-act="cleanundo">↶ Cofnij wpis z ${fmtTime(r.cleaned_at)}</button>` : ""}
        <span class="muted" style="font-size:12px">Ostatnie czyszczenie: ${r.cleaned_at ? fmtTime(r.cleaned_at) : "nie zapisano"}</span>
      </div>
      <div class="hint">Sadza na rurach wymiennika izoluje je — woda bierze mniej ciepła, a więcej ucieka kominem, więc spaliny
        z palenia na palenie rosną. Do pierwszego zapisanego czyszczenia limitem jest próg z ustawień; po czyszczeniu pierwsze
        ${r.baseline_need || 2} palenia są wzorcem czystego wymiennika, a przypomnienie przychodzi, gdy ${r.due_fires || 2} kolejne palenia
        mają szczyt wyższy o ${num(c.flue_rise_k, 0)} K. Każde 100 K spalin mniej to w przybliżeniu 5–7 % drewna mniej.</div>`;
    return html;
  }

  _seasonHtml() {
    const rows = (this._data.monthly || []).slice().reverse();
    let html = `<h3>Sezon grzewczy <small>z zarejestrowanych paleń</small></h3>`;
    if (!rows.length) return html + `<div class="muted" style="font-size:12px">Brak paleń w historii.</div>`;
    const price = this._data.config.wood_price_kg;
    const name = (m) => new Date(`${m}-01T12:00:00`).toLocaleDateString("pl-PL", { month: "long", year: "numeric" });
    html += `<div style="overflow-x:auto"><table><thead><tr><th>Miesiąc</th><th>Palenia</th><th>Godziny</th><th>Ciepło z drewna</th><th>Drewno</th>${price ? "<th>Koszt</th>" : ""}</tr></thead><tbody>`;
    for (const m of rows) {
      html += `<tr><td>${esc(name(m.month))}</td><td>${m.fires}${m.overheats ? ` <span class="pill hot">⚠ ${m.overheats}</span>` : ""}</td><td>${num(m.hours, 0)}</td>
        <td>${num(m.heat_kwh ?? m.stored_kwh, 0)} kWh</td><td>~${num(m.wood_kg, 0)} kg${m.weighed ? ` <span class="muted">(${m.weighed} ważone)</span>` : ""}</td>
        ${price ? `<td>${m.cost != null ? `${num(m.cost, 0)} zł` : "—"}</td>` : ""}</tr>`;
    }
    html += `</tbody></table></div>`;
    if (!price) html += `<div class="hint">Podaj rodzaj i cenę drewna (np. 300 zł za metr przestrzenny) w Ustawieniach → Doradca i koszty, a pojawi się koszt.</div>`;
    return html;
  }

  _logHtml() {
    const log = (this._data.log || []).slice().reverse().slice(0, 40);
    if (!log.length) return `<div class="muted" style="font-size:12px">Jeszcze nic się nie wydarzyło.</div>`;
    return `<div class="logl">${log.map((e) => `<div><span>${fmtTime(e.ts)}</span>${esc(e.text)}</div>`).join("")}</div>`;
  }

  // the house targets: day and night, with the night hours — one place to set what the heating aims for
  _scheduleHtml(st, ctl, c, admin, hrs) {
    const ref = (c.floors || 1) >= 2 ? ((st.floors || []).find((f) => f.ref) || {}).name : "";
    const now = ((st.probes || {}).room || {}).value;
    const pm = (act) => (admin ? `<span class="pm"><button class="btn sm" data-act="${act}" data-delta="-0.5" aria-label="mniej">−</button><button class="btn sm" data-act="${act}" data-delta="0.5" aria-label="więcej">+</button></span>` : "");
    const hourSel = (key) => `<select class="hsel" data-act="nighthour" data-key="${key}" ${admin && c.night_enabled ? "" : "disabled"} aria-label="${key === "night_from" ? "noc od" : "noc do"}">${
      Array.from({ length: 24 }, (_, h) => `<option value="${h}" ${Number(c[key]) === h ? "selected" : ""}>${hrs(h)}</option>`).join("")}</select>`;
    const nightOn = !!c.night_enabled;
    return `<div class="sched">
      <div class="sh">Temperatura zadana w domu <span>według czujnika odniesienia${ref ? ` (${esc(ref)})` : ""}${now != null ? ` · teraz ${num(now)} °C` : ""}</span></div>
      <div class="slots">
        <div class="slot ${ctl.night ? "" : "on"}"><span class="k">☀️ Dzień</span><b>${num(c.room_target_c)}<small>°C</small></b>${pm("room")}</div>
        <div class="slot ${ctl.night ? "on" : ""} ${nightOn ? "" : "off"}"><span class="k">🌙 Noc</span><b>${num(c.room_night_c)}<small>°C</small></b>${nightOn ? pm("night") : ""}
          <span class="hrs">${hourSel("night_from")}<span>–</span>${hourSel("night_to")}</span></div>
        <label class="tgl"><input type="checkbox" data-act="nighton" ${nightOn ? "checked" : ""} ${admin ? "" : "disabled"}> obniżenie nocne</label>
      </div>
      ${nightOn ? `<div class="s">W nocy krzywa grzewcza i włączanie grzania liczą się od ${num(Math.min(c.room_night_c, c.room_target_c))} °C, od ${hrs(c.night_to)} znów od ${num(c.room_target_c)} °C.
        Koniec nocy ustaw z zapasem — dom potrzebuje czasu, żeby się dogrzać.</div>` : ""}
      ${this._setbacksHtml(ctl, c, admin, hrs)}
    </div>`;
  }

  // setback periods of the house target in the day (nobody at home, e.g. 7–15 on workdays) — saved at once
  _setbacksHtml(ctl, c, admin, hrs) {
    const list = c.setbacks || [];
    const active = ctl.setback ? ctl.setback.index : -1;
    const day = Number(c.room_target_c);
    const DAYS = ["Pn", "Wt", "Śr", "Cz", "Pt", "So", "Nd"];
    const hourSel = (i, key, val) => `<select class="hsel" data-act="sbhour" data-i="${i}" data-key="${key}" ${admin ? "" : "disabled"} aria-label="obniżenie ${key === "from" ? "od" : "do"}">${
      Array.from({ length: 24 }, (_, h) => `<option value="${h}" ${Number(val) === h ? "selected" : ""}>${hrs(h)}</option>`).join("")}</select>`;
    const rows = list.map((p, i) => {
      const days = p.days || [];
      const idle = p.on && !(Number(p.temp_c) < day) ? ` <span class="muted">nie niżej niż w dzień — bez skutku</span>` : "";
      return `<div class="slots sb">
        <div class="slot ${i === active ? "on" : ""} ${p.on ? "" : "off"}"><span class="k">🏠 Obniżenie</span><b>${num(p.temp_c)}<small>°C</small></b>${admin
          ? `<span class="pm"><button class="btn sm" data-act="sbtemp" data-i="${i}" data-delta="-0.5" aria-label="mniej">−</button><button class="btn sm" data-act="sbtemp" data-i="${i}" data-delta="0.5" aria-label="więcej">+</button></span>` : ""}
          <span class="hrs">${hourSel(i, "from", p.from)}<span>–</span>${hourSel(i, "to", p.to)}</span>
          <span class="days">${DAYS.map((d, k) => `<button class="day ${days.includes(k) ? "on" : ""}" data-act="sbday" data-i="${i}" data-d="${k}" aria-pressed="${days.includes(k)}" ${admin ? "" : "disabled"}>${d}</button>`).join("")}</span>${idle}</div>
        <label class="tgl"><input type="checkbox" data-act="sbon" data-i="${i}" ${p.on ? "checked" : ""} ${admin ? "" : "disabled"}> włączone</label>
        ${admin ? `<button class="btn sm" data-act="sbdel" data-i="${i}">Usuń</button>` : ""}
      </div>`;
    }).join("");
    const add = admin && list.length < 4
      ? `<div class="slots sb"><button class="btn sm" data-act="sbadd">+ Dodaj obniżenie w ciągu dnia</button></div>` : "";
    const note = list.length
      ? `<div class="s">W tych godzinach dom grzany jest do niższej temperatury — na przykład gdy nikogo nie ma. Koniec ustaw z zapasem, przed powrotem domowników:
        dom potrzebuje czasu, żeby się dogrzać. Gdy nakładają się noc i obniżenie, obowiązuje niższa temperatura. Obniżenie, które trwa po północy, liczy się do dnia, w którym się zaczęło.</div>`
      : admin ? `<div class="s">Obniżenie w ciągu dnia: niższa temperatura w wybrane dni i godziny, na przykład gdy nikogo nie ma w domu.</div>` : "";
    return rows + add + note;
  }

  // the unit heater's quiet hours: its fan stays off at night (set here like the house's night hours)
  _fanQuietHtml(fan, c, admin, hrs) {
    const on = !!c.fan_quiet;
    const name = fan.name || c.fan_name || "Nagrzewnica";
    const hourSel = (key, def) => `<select class="hsel" data-act="fanquiethour" data-key="${key}" ${admin && on ? "" : "disabled"} aria-label="${key === "fan_quiet_from" ? "cisza od" : "cisza do"}">${
      Array.from({ length: 24 }, (_, h) => `<option value="${h}" ${Number(c[key] ?? def) === h ? "selected" : ""}>${hrs(h)}</option>`).join("")}</select>`;
    const from = c.fan_quiet_from ?? 23, to = c.fan_quiet_to ?? 7;
    return `<div class="sched">
      <div class="sh">${esc(name)} — cisza nocna wentylatora <span>w tych godzinach wentylator nie rusza z pompą CO</span></div>
      <div class="slots">
        <div class="slot ${fan.quiet ? "on" : ""} ${on ? "" : "off"}"><span class="k">🌙 Wyłączony</span>
          <span class="hrs">${hourSel("fan_quiet_from", 23)}<span>–</span>${hourSel("fan_quiet_to", 7)}</span></div>
        <label class="tgl"><input type="checkbox" data-act="fanquieton" ${on ? "checked" : ""} ${admin ? "" : "disabled"}> wyłączaj w nocy</label>
      </div>
      ${on ? `<div class="s">O ${hrs(from)} wentylator się wyłącza, od ${hrs(to)} znów chodzi razem z pompą CO.
        Przy zrzucie ciepła z przegrzanego kotła pracuje także w nocy.</div>` : ""}
    </div>`;
  }

  async _onAction(act, ds) {
    this._msg = ""; this._msgErr = false;
    try {
      if (act === "mode") {
        this._data = await this._hass.callWS({ type: "smartinghome/heating/save", config: { mode: ds.mode } });
      } else if (act === "room") {
        const cur = Number(this._data.config.room_target_c) || 21;
        const next = Math.min(Math.max(Math.round((cur + Number(ds.delta)) * 2) / 2, 10), 28);
        if (next === cur) return;
        this._data = await this._hass.callWS({ type: "smartinghome/heating/save", config: { room_target_c: next } });
      } else if (act === "night") {
        const c = this._data.config;
        const day = Number(c.room_target_c) || 21;
        const cur = Number(c.room_night_c) || day - 2;
        const next = Math.min(Math.max(Math.round((cur + Number(ds.delta)) * 2) / 2, 10), day);   // never warmer than the day
        if (next === cur) return;
        this._data = await this._hass.callWS({ type: "smartinghome/heating/save", config: { room_night_c: next } });
      } else if (act === "nighton") {
        const on = !this._data.config.night_enabled;
        this._data = await this._hass.callWS({ type: "smartinghome/heating/save", config: { night_enabled: on } });
      } else if (act === "nighthour") {
        const h = Math.min(Math.max(parseInt(ds.value, 10) || 0, 0), 23);
        this._data = await this._hass.callWS({ type: "smartinghome/heating/save", config: { [ds.key === "night_to" ? "night_to" : "night_from"]: h } });
      } else if (act.startsWith("sb")) {
        const c = this._data.config;
        const day = Number(c.room_target_c) || 21;
        const list = (c.setbacks || []).map((p) => ({ ...p, days: [...(p.days || [])] }));
        if (act === "sbadd") {
          if (list.length >= 4) return;
          list.push({ on: true, from: 7, to: 15, temp_c: Math.max(Math.round((day - 2) * 2) / 2, 10), days: [0, 1, 2, 3, 4] });
        } else {
          const i = Number(ds.i);
          const p = list[i];
          if (!p) return;
          if (act === "sbdel") list.splice(i, 1);
          else if (act === "sbon") p.on = !p.on;
          else if (act === "sbhour") p[ds.key === "to" ? "to" : "from"] = Math.min(Math.max(parseInt(ds.value, 10) || 0, 0), 23);
          else if (act === "sbtemp") {
            const cur = Number(p.temp_c) || day - 2;
            const next = Math.min(Math.max(Math.round((cur + Number(ds.delta)) * 2) / 2, 10), day);   // never warmer than the day
            if (next === cur) return;
            p.temp_c = next;
          } else if (act === "sbday") {
            const d = Number(ds.d);
            p.days = p.days.includes(d) ? p.days.filter((x) => x !== d) : [...p.days, d].sort((a, b) => a - b);
          } else return;
        }
        this._data = await this._hass.callWS({ type: "smartinghome/heating/save", config: { setbacks: list } });
      } else if (act === "fantoggle") {
        const off = !this._data.config.fan_off;
        this._data = await this._hass.callWS({ type: "smartinghome/heating/save", config: { fan_off: off } });
        const nm = this._data.config.fan_name || "Nagrzewnica";
        this._msg = off ? `${nm}: wentylator wyłączony — nie rusza z pompą CO (przy zrzucie ciepła z kotła i tak pracuje).`
          : `${nm}: wentylator włączony — znów chodzi razem z pompą CO.`;
      } else if (act === "fanquieton") {
        const on = !this._data.config.fan_quiet;
        this._data = await this._hass.callWS({ type: "smartinghome/heating/save", config: { fan_quiet: on } });
      } else if (act === "fanquiethour") {
        const h = Math.min(Math.max(parseInt(ds.value, 10) || 0, 0), 23);
        this._data = await this._hass.callWS({ type: "smartinghome/heating/save", config: { [ds.key === "fan_quiet_to" ? "fan_quiet_to" : "fan_quiet_from"]: h } });
      } else if (act === "valveto") {
        const el = this.shadowRoot.getElementById("vto");
        const percent = Math.min(Math.max(Number(el && el.value) || 0, 0), 100);
        this._data = await this._hass.callWS({ type: "smartinghome/heating/command", action: "valve_to", percent });
        this._vto = null;
        this._msg = `Zawór: ustawiam ${num(percent, 0)} % otwarcia.`;
      } else if (act === "cmd") {
        const msg = { type: "smartinghome/heating/command", action: ds.cmd };
        if (ds.seconds) msg.seconds = Number(ds.seconds);
        this._data = await this._hass.callWS(msg);
        if (ds.cmd === "valve_home") {
          const secs = Math.round((Number(this._data.config.valve_run_s) || 0) + 10);
          this._msg = `Kalibracja ruszyła: siłownik zamyka zawór do oporu przez ok. ${secs} s, potem moduł wie, że zawór jest zamknięty (0 %). `
            + "Jeśli zawór był już zamknięty, siłownik stoi na krańcówce i ruchu nie widać — to normalne.";
        }
      } else if (act === "view") {
        const b = this.shadowRoot.querySelector(`#views button[data-view="${ds.view}"]`);
        if (b) b.click();
        return;
      } else if (act === "load") {
        const el = this.shadowRoot.getElementById("loadkg");
        const kg = parseFloat(String((el && el.value) || "").replace(",", "."));
        if (!Number.isFinite(kg) || kg < 0.5 || kg > 200) throw new Error("Wpisz masę drewna w kg (0,5–200).");
        this._data = await this._hass.callWS({ type: "smartinghome/heating/command", action: "log_load", kg, target: ds.target || "auto" });
        this._loadKg = "";
        this._msg = ds.target === "next"
          ? `Zapisano ${num(kg, 1)} kg — wpis czeka na rozpalenie i sam trafi do nowego palenia.`
          : `Zapisano ${num(kg, 1)} kg w ${ds.target === "last" ? "ostatnim" : "bieżącym"} paleniu.`;
      } else if (act === "cleanlog") {
        this._data = await this._hass.callWS({ type: "smartinghome/heating/command", action: "log_clean" });
        this._msg = "Zapisano czyszczenie wymiennika — kolejne palenia będą wzorcem czystego wymiennika.";
      } else if (act === "cleanundo") {
        if (!confirm("Cofnąć wpis czyszczenia wymiennika?")) return;
        this._data = await this._hass.callWS({ type: "smartinghome/heating/command", action: "undo_clean" });
        this._msg = "Cofnięto wpis czyszczenia.";
      } else if (act === "undoload") {
        if (!confirm("Cofnąć ostatni wpis zważonego drewna?")) return;
        this._data = await this._hass.callWS({ type: "smartinghome/heating/command", action: "undo_load" });
        this._msg = "Cofnięto ostatni wpis.";
      } else if (act === "guard") {
        if (ds.guard === "remove" && !confirm("Usunąć skrypt bezpieczeństwa z Shelly pompy?")) return;
        this._guard = { loading: true };
        this._renderBody();
        this._guard = await this._hass.callWS({ type: "smartinghome/heating/guard", action: ds.guard });
      } else if (act === "swask") {
        if (!(await this._confirmSwitch(ds.el, ds.pos))) return;
        this._data = await this._hass.callWS({ type: "smartinghome/heating/command", action: "set_switch", element: ds.el, position: ds.pos });
        this._msg = `${LOCK_NAMES[ds.el]}: pozycja ${{ auto: "AUTO", off: "0", on: "RĘKA" }[ds.pos]}.`;
      } else if (act === "lockask") {
        const lock = ds.on === "1";
        if (!(await this._confirmLock(ds.el, lock))) return;
        this._data = await this._hass.callWS({ type: "smartinghome/heating/command", action: lock ? "lock" : "unlock", element: ds.el });
        this._msg = `${LOCK_NAMES[ds.el]}: ${lock ? LOCKED_WORD[ds.el] + " wyłącznikiem awaryjnym" : "odblokowan" + (ds.el === "valve" ? "y" : "a")}.`;
      } else if (act === "copy-guard") {
        await navigator.clipboard.writeText((this._guard && this._guard.code) || "");
        this._msg = "Skopiowano kod skryptu.";
      }
    } catch (e) {
      this._msg = e.message || e.code || String(e);
      this._msgErr = true;
      if (act === "guard") this._guard = { error: this._msg };
    }
    if (this._view === "settings" && act !== "guard" && act !== "copy-guard") this._draft = null;
    this._renderBody();
  }

  // pump switch AUTO / 0 / HAND: "0" is the emergency lock (its own dialog), HAND needs an acknowledgement
  _confirmSwitch(el, pos) {
    if (pos === "off") return this._confirmLock(el, true);
    const name = LOCK_NAMES[el] || el;
    const ctl = (this._data && this._data.status && this._data.status.control) || {};
    const fromLock = !!(ctl.lockout || {})[el];
    let title, body, ack = "";
    if (pos === "on") {
      title = `✋ ${name}: pozycja RĘKA?`;
      body = `<p>${name} zostanie włączona i będzie <b>pracować na stałe</b>, niezależnie od trybu modułu i automatyki, dopóki nie przełączysz jej na AUTO albo 0.</p>
        ${el === "dhw_pump" ? "<p>Gdy bufor jest chłodniejszy od wody w zasobniku, pompa CWU będzie zasobnik <b>wychładzać</b>.</p>" : "<p>Zawór mieszający od razu <b>otworzy się na 50 %</b> i zostanie tak, dopóki pompa jest na RĘKA (w trybie Auto i Lato; zrzut ciepła i ogranicznik zasilania mają pierwszeństwo).</p>"}
        ${fromLock && el === "pump" ? "<p>Skrypt bezpieczeństwa na Shelly pompy zostanie uruchomiony ponownie.</p>" : ""}`;
      ack = "Rozumiem: w instalacji jest woda, a pompa będzie pracować, dopóki jej nie przełączę.";
    } else {
      title = `⚙️ ${name}: pozycja AUTO?`;
      body = fromLock
        ? `<p>Automatyka i zabezpieczenia znów mogą włączać tę pompę, także od razu, jeśli są ku temu warunki.</p>${el === "pump" ? "<p>Skrypt bezpieczeństwa na Shelly pompy zostanie uruchomiony ponownie.</p>" : ""}`
        : `<p>Pompą znów steruje moduł. Jeśli w obecnym trybie nie ma powodu, żeby pracowała, <b>zostanie od razu wyłączona</b>.</p>${el === "pump" && handC0(this._data) ? "<p>Zawór mieszający najpierw się <b>zamknie</b>, potem moduł znów sam go otwiera i zamyka.</p>" : ""}`;
    }
    return this._modal({ title, body, ack, yes: pos === "on" ? "Włącz RĘKA" : "Przełącz na AUTO", danger: pos === "on" });
  }

  _modal({ title, body, ack, yes, danger }) {
    return new Promise((resolve) => {
      const bg = document.createElement("div");
      bg.className = "modal-bg";
      bg.innerHTML = `<div class="modal" role="dialog" aria-modal="true" aria-labelledby="mtitle">
        <h4 id="mtitle">${title}</h4>${body}
        ${ack ? `<label class="ack"><input type="checkbox" id="mack"><span>${ack}</span></label>` : ""}
        <div class="mbtns"><button class="btn" id="mno">Anuluj</button>
          <button class="btn ${danger ? "danger" : "primary"}" id="myes" ${ack ? "disabled" : ""}>${yes}</button></div></div>`;
      const close = (val) => {
        document.removeEventListener("keydown", onKey, true);
        bg.remove();
        resolve(val);
      };
      const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(false); } };
      document.addEventListener("keydown", onKey, true);
      bg.addEventListener("click", (e) => { if (e.target === bg) close(false); });
      bg.querySelector("#mno").addEventListener("click", () => close(false));
      const yesBtn = bg.querySelector("#myes");
      yesBtn.addEventListener("click", () => { if (!yesBtn.disabled) close(true); });
      const box = bg.querySelector("#mack");
      if (box) box.addEventListener("change", () => { yesBtn.disabled = !box.checked; });
      this.shadowRoot.appendChild(bg);
      (box || yesBtn).focus();
    });
  }

  // emergency switch confirmation: locking needs an explicit acknowledgement, unlocking a second click
  _confirmLock(el, lock) {
    const name = LOCK_NAMES[el] || el;
    const body = lock ? {
      pump: `<p>Pompa CO zostanie wyłączona i <b>nic jej nie włączy</b>: ani automatyka, ani zabezpieczenia, także przy przegrzaniu kotła.
        Skrypt bezpieczeństwa na Shelly pompy też zostanie zatrzymany.</p>
        <p>Używaj przy montażu, serwisie albo gdy w instalacji nie ma wody. Fizyczny przełącznik AUTO–0–RĘKA w skrzynce działa niezależnie.</p>`,
      dhw_pump: `<p>Pompa CWU zostanie wyłączona i <b>nic jej nie włączy</b>: ani ładowanie zasobnika, ani zrzut ciepła do CWU przy przegrzaniu kotła.</p>
        <p>Używaj przy montażu, serwisie albo gdy w instalacji nie ma wody.</p>`,
      valve: `<p>Siłownik zatrzyma się w obecnym położeniu i <b>nic go nie poruszy</b>: ani regulacja, ani zrzut ciepła do domu przy przegrzaniu,
        ani ogranicznik temperatury zasilania.</p><p>Używaj przy montażu albo serwisie zaworu.</p>`,
    }[el] : `<p>Automatyka i zabezpieczenia znów mogą ${el === "valve" ? "poruszać siłownikiem" : "włączać tę pompę"},
        także od razu, jeśli są ku temu warunki.</p>${el === "pump" ? "<p>Skrypt bezpieczeństwa na Shelly pompy zostanie uruchomiony ponownie.</p>" : ""}`;
    const ack = lock ? {
      pump: "Rozumiem: gdy w kotle się pali, pompa CO nie odbierze ciepła.",
      dhw_pump: "Rozumiem: pompa CWU nie ruszy, nawet gdy kocioł jest gorący.",
      valve: "Rozumiem: przy przegrzaniu kotła zawór się nie otworzy.",
    }[el] : "";
    return this._modal({ title: `${lock ? "🔒 Zablokować" : "🔓 Odblokować"}: ${esc(name)}?`, body, ack,
      yes: lock ? "Zablokuj" : "Odblokuj", danger: lock });
  }

  _sessionsHtml(st) {
    // one row = one fire, in three parts that add up: what the tanks hold more (or less) at the end than at the
    // lighting, what the house took meanwhile, and the sum = the heat the wood gave. A fire from before the
    // module knew the house has no house part — with all its wood weighed the house is what the wood gave
    // minus the tanks; without the weighing only the tanks are known and the wood is a lower bound.
    const c = this._data.config || {};
    const cfgPerKg = (c.wood_kwh_per_kg || 0) * (c.efficiency || 0);
    const hasFlue = !!(c.entities || {}).flue_gas || [st.session, ...(this._data.sessions || [])].some((x) => x && x.flue_max_c != null);
    const kwh = (v, sign) => { const r = Math.round(v) || 0; return `${sign && r > 0 ? "+" : ""}${num(r, 0)} kWh`; };
    const row = (x, open) => {
      const start = x.stored_start_kwh;
      const endE = open ? [st.buffer, st.dhw].reduce((acc, p) => (p ? acc + (p.energy_kwh || 0) : acc), 0)
        : x.stored_end_kwh;
      let tanks = start != null && endE != null ? endE - start : null;
      if (tanks == null && x.heat_kwh != null && x.house_kwh != null) tanks = x.heat_kwh - x.house_kwh;
      const weighed = x.wood_kg && fullyWeighed(x);
      let house = x.house_kwh, houseNote = "";
      let total = x.heat_kwh, totalNote = "";
      if (total == null && weighed && cfgPerKg) {
        total = x.wood_kg * cfgPerKg;
        totalNote = ` <span class="muted" title="${num(x.wood_kg, 1)} kg × ${num(cfgPerKg, 2)} kWh/kg z ustawień">z wagi</span>`;
      }
      if (house == null && total != null && tanks != null) {
        house = Math.max(total - tanks, 0);
        houseNote = ` <span class="muted" title="ciepło z drewna minus to, co zostało w zbiornikach">z wagi</span>`;
      }
      const tanksTd = tanks != null ? kwh(tanks, true)
        : x.stored_kwh != null ? `szczyt +${num(x.stored_kwh, 0)} kWh` : "—";
      const houseTd = house != null ? `${kwh(house)}${houseNote}` : `<span class="muted" title="moduł nie znał jeszcze strat ciepła domu">nie liczony</span>`;
      const totalTd = total != null ? `<b>${kwh(total)}</b>${totalNote}`
        : tanks != null || x.stored_kwh != null ? `<span class="muted" title="tylko bufor i CWU — bez domu">min. ${num(Math.max(tanks ?? 0, x.stored_kwh ?? 0), 0)} kWh</span>` : "—";
      const wood = x.wood_kg ? `${num(x.wood_kg, 1)} kg <span class="muted">${weighed ? "ważone" : "część ważona"}</span>`
        : x.wood_est_kg != null ? (x.heat_kwh != null ? `~${num(x.wood_est_kg, 0)} kg` : `<span class="muted" title="liczone tylko z bufora i CWU — dom nie wliczony">min. ~${num(x.wood_est_kg, 0)} kg</span>`)
        : "—";
      const hotMin = Math.round((x.flue_hot_s || 0) / 60);
      const flueTd = x.flue_avg_c != null
        ? `${num(x.flue_avg_c, 0)}° / <b>${x.flue_peak_c != null ? `${num(x.flue_peak_c, 0)}°` : "—"}</b>${hotMin ? ` <span class="muted" title="czas ze spalinami od ${num(x.flue_hot_c ?? c.flue_clean_c, 0)} °C wzwyż">${fmtHours(hotMin / 60)} ≥${num(x.flue_hot_c ?? c.flue_clean_c, 0)}°</span>` : ""}`
        : x.flue_max_c != null ? `<span class="muted" title="z tego palenia zapisane jest tylko maksimum">maks. ${num(x.flue_max_c, 0)}°</span>` : "—";
      return `<tr${open ? ' class="open"' : ""}><td>${fmtTime(x.start)}</td><td>${open ? `trwa · ${fmtHours(x.duration_h)}` : fmtHours(x.duration_h)}</td>
        <td>${num(x.max_c, 0)} °C</td>${hasFlue ? `<td>${flueTd}</td>` : ""}<td>${wood}</td><td>${tanksTd}</td><td>${houseTd}</td><td>${totalTd}</td>
        <td>${[x.overheat ? "⚠ przegrzanie" : "",
          x.failed_light ? `<span class="muted" title="spaliny ponad 100 °C tylko przez chwilę — drewno się nie rozpaliło">nie chwyciło</span>` : "",
          Array.isArray(x.relit) && x.relit.length ? `<span class="muted" title="rozpalone ponownie o ${x.relit.map((t) => fmtTime(t)).join(", ")} po próbie, która nie chwyciła — jedno palenie">ponowne rozpalenie</span>` : ""].filter(Boolean).join(" · ")}</td></tr>`;
    };
    const rows = [];
    if (st.session) rows.push(row(st.session, true));
    for (const x of (this._data.sessions || []).slice().reverse()) rows.push(row(x, false));
    if (!rows.length) return `<div class="muted" style="font-size:12px">Jeszcze nie zarejestrowano palenia. Sesja zaczyna się, gdy temperatura kotła rośnie, a kończy, gdy kocioł wygaśnie.</div>`;
    return `<div style="overflow-x:auto"><table><thead><tr><th>Start</th><th>Czas</th><th>Maks.</th>${hasFlue
      ? `<th title="średnia w czasie palenia (spaliny od 100 °C) / szczyt = najwyższa średnia z 30 minut; obok czas ze spalinami od progu czyszczenia">Spaliny śr. / szczyt</th>` : ""}<th>Drewno</th>
      <th title="ile więcej (lub mniej) ciepła jest w buforze i CWU na końcu palenia niż przy rozpaleniu">Bufor i CWU</th>
      <th title="ciepło, które dom wziął w czasie palenia">Dom</th><th title="bufor i CWU + dom">Ciepło z drewna</th><th></th></tr></thead>
      <tbody>${rows.join("")}</tbody></table></div>
      <div class="hint"><b>Ciepło z drewna = Bufor i CWU + Dom.</b> „Bufor i CWU” to różnica między końcem palenia a rozpaleniem
        (w trwającym paleniu — do teraz); „Dom” to ciepło, które dom wziął w tym czasie, liczone ze strat ciepła domu.
        Gdy moduł nie znał jeszcze domu, a całe drewno było zważone, dom wychodzi z wagi (kg × kWh/kg z ustawień, oznaczone „z wagi”).
        Bez domu i bez wagi znane są tylko zbiorniki — wtedy ciepło i drewno to tylko dolna granica („min.”).</div>`;
  }

  // ── settings ──────────────────────────────────────────────────────────────
  _settingsHtml() {
    const d = this._data;
    const admin = d.admin;
    const c = this._draft || (this._draft = JSON.parse(JSON.stringify(d.config)));
    const dis = admin ? "" : "disabled";
    const prof = (d.profile_defaults || {})[c.profile] || {};
    const sel = (name, options, value) => `<select name="${name}" ${dis}>${Object.entries(options)
      .map(([k, label]) => `<option value="${esc(k)}" ${k === value ? "selected" : ""}>${esc(label)}</option>`).join("")}</select>`;
    const field = (name, label, hint, value, attrs = "", placeholder = "") =>
      `<label class="f">${esc(label)}<input name="${name}" type="number" ${attrs} value="${value ?? ""}" placeholder="${esc(placeholder)}" ${dis}>${hint ? `<span class="h">${esc(hint)}</span>` : ""}</label>`;
    const stored = d.config;   // what is in effect (defaults resolved)
    let html = "";
    if (!admin) html += `<div class="banner warn">Ustawienia ogrzewania zmienia tylko administrator Home Assistant.</div>`;
    html += `<form id="f" onsubmit="return false">`;
    html += `<div class="card"><h3>Moduł</h3>
      <div class="grid2" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px">
        <label class="chk"><input type="checkbox" name="enabled" ${c.enabled ? "checked" : ""} ${dis}> Moduł ogrzewania włączony</label>
        <label class="chk"><input type="checkbox" name="notify" ${c.notify !== false ? "checked" : ""} ${dis}> Powiadomienia o alarmach (kanały z panelu Smarting HOME)</label>
        <label class="f">Kocioł${sel("profile", d.profiles || {}, c.profile)}</label>
        <label class="f">Odbiorniki ciepła${sel("emitters", d.emitters || {}, c.emitters)}</label>
      </div>
      <div class="hint">Alarmy krytyczne (przegrzanie, utrata czujnika w trakcie palenia) zawsze trafiają też do powiadomień Home Assistanta.</div></div>`;
    html += this._notifyExtraHtml(c, dis);

    const nFloors = Number(c.floors) || 1;
    const floorNames = c.floor_names || ["Parter", "1. piętro", "Poddasze"];
    const floorOpts = Object.fromEntries(floorNames.slice(0, nFloors).map((n, i) => [String(i), n]));
    const roomRef = c.room_ref || "floor";
    const refVal = roomRef === "floor" ? `floor:${c.room_floor || 0}` : roomRef;
    const refOpts = {};
    floorNames.slice(0, nFloors).forEach((n, i) => {
      if ((c.floor_view_only || [])[i] && refVal !== `floor:${i}`) return;      // a radiator head is no reference
      refOpts[`floor:${i}`] = `${n} — ${this._refReading((c.entities || {})[`floor${i}_temp`])}`;
    });
    refOpts.custom = "inny czujnik (wybierasz go niżej)";
    refOpts.none = "bez czujnika — tylko krzywa grzewcza";
    html += `<div class="card" style="margin-top:14px"><h3>Dom — kondygnacje <small>temperatura domu piętro po piętrze</small></h3><div class="grid2">
      <label class="f">Liczba kondygnacji${sel("floors", { 1: "1 — cały dom jako jedna strefa", 2: "2", 3: "3 (najwyższa pod dachem)" }, String(nFloors))}</label>
      ${nFloors >= 2 ? `<label class="f">Steruj według${sel("room_src", refOpts, refVal)}<span class="h">grzanie działa według temperatury tej kondygnacji — jej czujnik wybierasz niżej, w sekcji „Czujniki”</span></label>` : ""}
      ${nFloors >= 2 && roomRef === "custom" ? `<label class="f">Czujnik odniesienia jest na${sel("room_floor", floorOpts, String(c.room_floor || 0))}<span class="h">liczy się jako temperatura tej kondygnacji, gdy nie ma ona własnego czujnika</span></label>` : ""}
    </div>`;
    if (nFloors >= 2) {
      html += `<div class="grid2 floorsg" style="margin-top:12px">${floorNames.slice(0, nFloors).map((n, i) => `
        <label class="f">Kondygnacja ${i + 1} — nazwa<input name="floor_name_${i}" type="text" maxlength="24" value="${esc(n)}" ${dis}></label>
        <label class="f">${esc(n)} — powierzchnia (m²)<input name="floor_area_${i}" type="number" min="0" max="5000" step="1" value="${(c.floor_areas || [])[i] ?? ""}" placeholder="opcjonalnie" ${dis}>
          <span class="h"><label class="chk" style="margin:4px 0 0"><input type="checkbox" name="floor_view_${i}" ${(c.floor_view_only || [])[i] ? "checked" : ""} ${dis}> tylko podgląd — czujnik tej kondygnacji nie liczy się do średniej domu ani do doradcy (np. głowica przy kaloryferze)</label></span></label>`).join("")}
      </div>
      <div class="hint" id="floorw">${this._floorWeightsHtml(c)}</div>
      <div class="hint">Czujniki kondygnacji wybierasz niżej, w sekcji „Czujniki”. Średnia domu jest ważona powierzchnią (bez powierzchni — zwykła średnia)
        i to ona trafia do modelu strat ciepła doradcy. Grzanie (krzywa, korekta, dzień i noc, pompa CO) działa według kondygnacji wybranej w „Steruj według”.</div>`;
    }
    html += `</div>`;

    html += `<div class="card" style="margin-top:14px"><h3>Czujniki <small>na żywo — ogrzej sondę w dłoni, a jej wartość zacznie rosnąć</small></h3>
      <div class="probe head"><div>Punkt pomiaru</div><div>Encja w Home Assistant</div><div style="text-align:right">Odczyt</div><div>Korekta (K)</div></div>`;
    for (const [role, meta] of Object.entries(d.roles || {})) {
      const fm = /^floor(\d)_/.exec(role);
      if (fm) {
        const i = Number(fm[1]);
        if (nFloors < 2 || i >= nFloors) continue;          // one storey: the reference room is the house
        html += this._probeRow(role, { ...meta, label: meta.label.replace(/^Kondygnacja \d/, floorNames[i]) }, c, dis);
        continue;
      }
      if (/^room(_humidity)?$/.test(role) && nFloors >= 2 && roomRef !== "custom") continue;   // the reference is a storey's sensor
      html += this._probeRow(role, meta, c, dis);
    }
    html += `<div class="hint">Korekta: różnica względem termometru referencyjnego (np. wszystkie sondy w jednym naczyniu z wodą przed montażem).
      Korekta większa niż ±3 K zwykle znaczy, że sonda leży na rurze bez docisku i otuliny — popraw montaż, a korektę traktuj jako tymczasową (zakres ±15 K).
      Odczyty −127 °C i nagłe 85,0 °C (reset sondy DS18B20) są odrzucane. Czujnik spalin ma własny zakres (do 500 °C), a 85 °C jest dla niego zwykłym odczytem.</div></div>`;

    html += `<div class="card" style="margin-top:14px"><h3>Bufor i CWU</h3><div class="grid2">
      ${field("buffer_l", "Pojemność bufora (L)", "", c.buffer_l, 'min="0" step="50"')}
      ${field("buffer_max_c", "Bufor pełny przy (°C)", "cały zbiornik w tej temperaturze", c.buffer_max_c, 'min="60" max="95"')}
      ${field("buffer_min_c", "Ciepło użyteczne od (°C)", "poniżej grzejniki już nie grzeją", c.buffer_min_c, 'min="20" max="80"', `domyślnie ${num(stored.buffer_min_c, 0)}`)}
      ${field("buffer_full_c", "Ostrzeżenie „bufor pełny” — góra (°C)", "", c.buffer_full_c, 'min="60" max="95"')}
      ${field("probe_top_h", "Sonda górna — wysokość (%)", "od dna zbiornika", Math.round((c.probe_top_h ?? 0.85) * 100), 'min="50" max="100"')}
      ${field("probe_bottom_h", "Sonda dolna — wysokość (%)", "", Math.round((c.probe_bottom_h ?? 0.15) * 100), 'min="0" max="50"')}
      ${field("dhw_l", "Pojemność zasobnika CWU (L)", "", c.dhw_l, 'min="0" step="10"')}
      ${field("dhw_cold_c", "Woda zimna (°C)", "", c.dhw_cold_c, 'min="0" max="25"')}
      ${field("dhw_target_c", "CWU zadana (°C)", "", c.dhw_target_c, 'min="30" max="80"')}
    </div></div>`;

    html += `<div class="card" style="margin-top:14px"><h3>Kocioł i drewno</h3><div class="grid2">
      ${field("warn_c", "Ostrzeżenie — kocioł gorący (°C)", "", c.warn_c, 'min="70" max="96"', `profil: ${num(prof.warn_c, 0)}`)}
      ${field("alarm_c", "Alarm — kocioł za gorący (°C)", "tylko powiadomienie; przy zrzucie według bufora moduł nic tu nie przełącza", c.alarm_c, 'min="71" max="98"', `profil: ${num(prof.alarm_c, 0)}`)}
      ${field("tzb_c", "Zabezpieczenie kotła — zawór schładzający (°C)", "od tej temperatury kocioł sam schładza się wężownicą (bez prądu) — z instrukcji albo tabliczki zaworu", c.tzb_c, 'min="85" max="110"', `profil: ${num(prof.tzb_c, 0)}`)}
      ${field("dump_top_c", "Zrzut ciepła od góry bufora (°C)", c.dump_top_c != null
        ? `zrzut, gdy kocioł pali się, a góra bufora ma ${num(c.dump_top_c, 1)} °C (koniec 3 K niżej albo po wygaśnięciu); temperatura kotła zrzutu nie włącza — alarm przegrzania tylko powiadamia`
        : "puste: zrzut według kotła i bufora (kocioł od alarmu − 2 K albo od ostrzeżenia przy pełnym buforze)", c.dump_top_c, 'min="80" max="98" step="0.5"', "według kotła")}
      ${field("efficiency", "Sprawność kotła (0–1)", "", c.efficiency, 'min="0.4" max="0.95" step="0.01"', `profil: ${num(prof.efficiency, 2)}`)}
      ${field("flue_alarm_c", "Spaliny — ostrzeżenie „za gorące” (°C)", "od tej temperatury spalin (przez 2 min) — Atmos DC: powyżej 320 °C grozi uszkodzenie kotła", c.flue_alarm_c, 'min="150" max="500" step="5"', `profil: ${num(prof.flue_alarm_c, 0)}`)}
      ${field("flue_clean_c", "Spaliny — próg czyszczenia wymiennika (°C)", "szczyt palenia (średnia z 30 min) od tej wartości — do pierwszego zapisanego czyszczenia", c.flue_clean_c, 'min="150" max="500" step="5"')}
      ${field("flue_rise_k", "Spaliny — wzrost po czyszczeniu (K)", "o tyle wyższy szczyt niż czysty wymiennik = pora czyścić", c.flue_rise_k, 'min="10" max="200" step="5"')}
      ${field("laddomat_on_c", "Pompa Laddomatu rusza od (°C)", "ustawienie termostatu kotła; tylko do schematu", c.laddomat_on_c, 'min="40" max="90"', `profil: ${num(prof.laddomat_on_c, 0)}`)}
      ${field("wood_moisture_pct", "Wilgotność drewna (%)", c.wood_moisture_pct != null
        ? `= ${num(c.wood_kwh_per_kg, 2)} kWh/kg dla drewna ${esc((WOOD_KINDS[c.wood_kind] || "").split(" (")[0] || "mieszanego")} (rodzaj w karcie Doradca i koszty)`
        : "z wilgotnościomierza; puste = kWh/kg wpisane obok", c.wood_moisture_pct, 'min="5" max="60" step="0.5"')}
      ${c.wood_moisture_pct != null
        ? `<label class="f">Drewno (kWh/kg)<input type="number" value="${num(c.wood_kwh_per_kg, 2).replace(",", ".")}" disabled><span class="h">liczone z wilgotności: 10 % ≈ 4,5 · 20 % ≈ 3,9 · 30 % ≈ 3,4 (twarde)</span></label>`
        : field("wood_kwh_per_kg", "Drewno (kWh/kg)", "sezonowane (~20 %) ~4,0; suche (10–13 %) ~4,4; mokre mniej", c.wood_kwh_per_kg, 'min="2.5" max="5.2" step="0.1"')}
    </div></div>`;

    html += this._controlSettingsHtml(c, dis, field, sel);
    html += `</form><div class="actions">${this._saveMsg ? `<span class="ok">${esc(this._saveMsg)}</span>` : ""}
      ${admin ? `<button class="btn" id="cancel">Anuluj</button><button class="btn primary" id="save">💾 Zapisz</button>` : ""}</div>`;
    html += this._guardHtml();
    return html;
  }

  _entitySelect(name, kind, value, dis, emptyLabel = "— brak —") {
    const filter = KIND_FILTERS[kind] || (() => false);
    const breakers = breakersOf(this._hass.states);
    const opts = Object.values(this._hass.states || {}).filter(filter)
      .filter((st) => st.entity_id === value || !breakers.main.includes(st.entity_id))
      .map((st) => [st.entity_id, (st.attributes.friendly_name || st.entity_id) + breakers.note(st.entity_id)])
      .sort((a, b) => a[1].localeCompare(b[1], "pl"));
    if (value && !opts.some(([id]) => id === value)) opts.unshift([value, `${value} (nie istnieje)`]);
    return `<select name="${name}" ${dis}><option value="">${esc(emptyLabel)}</option>${opts
      .map(([id, label]) => `<option value="${esc(id)}" ${id === value ? "selected" : ""}>${esc(label)} · ${esc(id)}</option>`).join("")}</select>`;
  }

  _controlSettingsHtml(c, dis, field, sel) {
    const d = this._data;
    const emit = (d.emitter_defaults || {})[c.emitters] || {};
    const weather = Object.fromEntries([["", "— automatycznie (pierwsza encja pogody) —"], ...(d.weather_entities || []).map((w) => [w, w])]);
    const chk = (name, label, value, hint = "") => `<label class="chk"><input type="checkbox" name="${name}" ${value ? "checked" : ""} ${dis}> ${esc(label)}</label>${hint ? `<div class="hint" style="margin-top:2px">${esc(hint)}</div>` : ""}`;
    let html = `<div class="card" style="margin-top:14px"><h3>Sterowanie zaworem i pompą <small>zawór 3-drogowy z siłownikiem 3-punktowym, np. ESBE VRG132 + ARA661</small></h3><div class="grid2">
      <label class="f">Tryb${sel("mode", d.modes || {}, c.mode)}<span class="h">„Wyłączone” = tylko pomiary, nic nie jest przełączane</span></label>
      <label class="f">Siłownik zaworu${sel("valve_type", d.valve_types || {}, c.valve_type)}</label>`;
    if (c.valve_type === "cover") {
      html += `<label class="f">Encja rolety (siłownik)${this._entitySelect("valve_cover", "cover", c.valve_cover, dis)}<span class="h">Shelly 2PM w trybie Cover: impuls odmierza sam Shelly</span></label>`;
    } else if (c.valve_type === "switches") {
      html += `<label class="f">Przekaźnik „otwórz”${this._entitySelect("valve_open_switch", "switch", c.valve_open_switch, dis)}</label>
        <label class="f">Przekaźnik „zamknij”${this._entitySelect("valve_close_switch", "switch", c.valve_close_switch, dis)}<span class="h">ustaw w przekaźnikach auto-wyłączenie jako zabezpieczenie</span></label>`;
    }
    html += `${field("valve_run_s", "Czas przejazdu siłownika (s)", "ARA661: 120 s na 90°", c.valve_run_s, 'min="10" max="600"')}
      <div>${chk("valve_invert", "Odwróć kierunek (otwórz = zimniej)", c.valve_invert, "sprawdź impulsem w trybie ręcznym: „Cieplej” musi podnosić zasilanie")}
      ${c.emitters === "radiators"
        ? chk("safety_dump", "Zrzut ciepła do domu przy przegrzaniu kotła", c.safety_dump, "kocioł gorący → zawór otwarty do grzejników, pompa CO włączona")
        : `<div class="hint">Zrzut ciepła do domu jest wyłączony przy podłogówce (wylewka nie ma własnego zabezpieczenia). Przy przegrzaniu pompa CO i tak zostanie włączona.</div>`}</div>
      <label class="f">Nagrzewnica za pompą CO — nazwa<input name="fan_name" type="text" maxlength="24" value="${esc(c.fan_name || "Nagrzewnica")}" ${dis}>
        <span class="h">np. Garaż. Wentylator wybierasz w sekcji „Czujniki” (Nagrzewnica — wentylator): rusza 2 min po starcie pompy CO i gaśnie 2 min po jej zatrzymaniu, a gdy jego gniazdko jest poza siecią, moduł go pomija</span></label>
      <div>${chk("fan_quiet", "Nagrzewnica wyłączona w nocy", c.fan_quiet, "w tych godzinach wentylator jest wyłączony i nie rusza z pompą CO; przy zrzucie ciepła z kotła i tak pracuje")}</div>
      ${field("fan_quiet_from", "Nagrzewnica — noc od (godz.)", "o tej godzinie wentylator się wyłącza", c.fan_quiet_from ?? 23, 'min="0" max="23"')}
      ${field("fan_quiet_to", "Nagrzewnica — noc do (godz.)", "od tej godziny znów chodzi razem z pompą CO", c.fan_quiet_to ?? 7, 'min="0" max="23"')}
    </div></div>`;

    const hasDhwPump = !!((c.entities || {}).dhw_pump_switch);
    const byClock = c.dhw_mode === "schedule";
    html += `<div class="card" style="margin-top:14px"><h3>Pompa ładująca CWU <small>${byClock
      ? "według godzin: pompa pracuje w wybranych oknach, gdy źródło jest wyraźnie cieplejsze od zadanej CWU"
      : "sterowanie różnicowe: pompa pracuje tylko wtedy, gdy źródło jest cieplejsze od wody w zasobniku"}</small></h3>
      ${hasDhwPump ? "" : `<div class="hint" style="margin-top:0">Wybierz przekaźnik pompy w sekcji „Czujniki” (Pompa CWU — przekaźnik). Bez niego te ustawienia nic nie przełączają.</div>`}
      <div class="grid2">
      <label class="f">Sterowanie pompą CWU${sel("dhw_mode", d.dhw_modes || { auto: "Według sondy CWU", schedule: "Według godzin" }, c.dhw_mode || "auto")}<span class="h">„Według godzin” działa też bez sondy CWU: ładuje tylko wtedy, gdy źródło ma co najmniej zadaną CWU + różnicę startu</span></label>
      ${field("dhw_win1_from", "Okno 1 — od (godz.)", "", c.dhw_win1_from, 'min="0" max="23"')}
      ${field("dhw_win1_to", "Okno 1 — do (godz.)", "takie samo „od” i „do” wyłącza okno", c.dhw_win1_to, 'min="0" max="23"')}
      ${field("dhw_win2_from", "Okno 2 — od (godz.)", "", c.dhw_win2_from, 'min="0" max="23"')}
      ${field("dhw_win2_to", "Okno 2 — do (godz.)", "", c.dhw_win2_to, 'min="0" max="23"')}
      <label class="f">Skąd grzana jest CWU${sel("dhw_source", d.dhw_sources || {}, c.dhw_source)}<span class="h">z CWU porównywana jest sonda góry bufora albo wyjścia kotła</span></label>
      ${field("dhw_on_diff_k", "Start, gdy źródło cieplejsze o (K)", "", c.dhw_on_diff_k, 'min="2" max="15" step="0.5"')}
      ${field("dhw_off_diff_k", "Stop, gdy różnica spadnie poniżej (K)", "poniżej 0 K pompa staje od razu", c.dhw_off_diff_k, 'min="0.5" max="14" step="0.5"')}
      ${field("dhw_hyst_k", "Ponowne ładowanie po spadku o (K)", `od zadanej CWU (${num(c.dhw_target_c, 0)} °C, sekcja „Bufor i CWU”)`, c.dhw_hyst_k, 'min="1" max="20" step="0.5"')}
      ${field("dhw_max_c", "CWU — górny limit (°C)", "nigdy powyżej, także przy zrzucie ciepła", c.dhw_max_c, 'min="40" max="90"')}
      <div>${chk("dhw_dump", "Zrzut ciepła do CWU przy przegrzaniu kotła (do górnego limitu)", c.dhw_dump,
        "tylko z termostatycznym zaworem mieszającym na wyjściu ciepłej wody — inaczej grozi poparzenie. Bez tej opcji gorący kocioł dogrzewa CWU tylko do zadanej. Bez sondy CWU zasobnik przyjmuje nadwyżkę przez cały czas, gdy kocioł jest gorący (do temperatury bufora, ok. 90 °C).")}</div>
      ${field("dhw_fire_min_pct", "Przy paleniu ładuj CWU od naładowania bufora (%)", "gdy w kotle się pali, pompa CWU czeka, aż bufor naładuje się do tylu procent — najpierw ładuje się bufor. Ładowanie, które już trwa, idzie do 5 punktów niżej. Puste = bez czekania. Zrzut ciepła z gorącego kotła działa zawsze.", c.dhw_fire_min_pct, 'min="1" max="100" step="1"', "bez czekania")}
      ${field("dhw_fire_stop_pct", "Rozpoczęte ładowanie CWU trwa do naładowania bufora (%)", "gdy pompa CWU już ruszyła przy paleniu, grzeje, aż CWU osiągnie zadaną albo bufor spadnie do tylu procent — jednym dłuższym ładowaniem najgorętszą wodą zamiast kilku krótkich. Puste = 5 punktów poniżej progu wyżej.", c.dhw_fire_stop_pct, 'min="1" max="100" step="1"', "5 punktów niżej")}
      ${field("dhw_fire_cold_c", "Zimna CWU: przy paleniu ładuj od razu poniżej (°C)", "gdy CWU jest chłodniejsza, pompa rusza przy paleniu bez czekania na bufor i grzeje do 5 °C powyżej tej temperatury, potem znów decyduje bufor. Puste = zawsze czeka na bufor.", c.dhw_fire_cold_c, 'min="20" max="79" step="1"', "bez wyjątku")}
      <div>${chk("dhw_fire_only", "Ładuj CWU tylko przy paleniu w kotle", c.dhw_fire_only,
        "gdy w kotle się nie pali, pompa CWU stoi (także w oknach godzinowych), a ciepło z bufora zostaje dla domu. Zrzut ciepła z gorącego kotła działa zawsze. Raz w tygodniu pompa rusza na 30 s przeciw zastaniu.")}</div>
    </div></div>`;

    html += `<div class="card" style="margin-top:14px"><h3>Krzywa grzewcza <small>zasilanie = zadana w domu + nachylenie × (zadana w domu − zewnątrz) + przesunięcie</small></h3>
      <div style="display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr)); gap:14px">
      <div class="grid2">
      ${field("curve_slope", "Nachylenie", "", c.curve_slope, 'min="0.2" max="3" step="0.05"', `domyślnie ${num(emit.curve_slope, 1)}`)}
      ${field("curve_shift", "Przesunięcie (K)", "", c.curve_shift, 'min="-15" max="15" step="0.5"')}
      ${field("supply_min_c", "Zasilanie min. (°C)", "", c.supply_min_c, 'min="15" max="60"')}
      ${field("supply_max_c", "Zasilanie maks. (°C)", "powyżej + 3 K zawór jest zamykany", c.supply_max_c, 'min="30" max="85"', `domyślnie ${num(emit.supply_max_c, 0)}`)}
      ${field("heating_limit_c", "Granica grzania (°C)", "średnia temperatura zewnętrzna", c.heating_limit_c, 'min="5" max="25" step="0.5"')}
      ${field("room_target_c", "Temperatura zadana w domu — dzień (°C)", "według czujnika odniesienia", c.room_target_c, 'min="10" max="28" step="0.5"')}
      ${field("room_night_c", "Temperatura zadana w domu — noc (°C)", "nie wyżej niż w dzień", c.room_night_c, 'min="10" max="28" step="0.5"')}
      ${field("night_from", "Noc od (godz.)", "", c.night_from, 'min="0" max="23"')}
      ${field("night_to", "Noc do (godz.)", "dom dogrzewa się od tej godziny", c.night_to, 'min="0" max="23"')}
      <div>${chk("night_enabled", "Obniżenie nocne", c.night_enabled, "obniżenia w ciągu dnia (np. gdy nikogo nie ma) ustawisz w Przeglądzie, w karcie Sterowanie")}</div>
      <div>${chk("buffer_first", "Najpierw bufor (test): przy paleniu dom i CWU czekają na ciepły dół bufora", c.buffer_first,
        "od rozpalenia pompa CO i ładowanie CWU stoją, aż dół bufora dojdzie do progu obok (bez sondy dołu: góra) — kocioł ładuje tylko bufor. Potem do końca palenia normalnie. Dom dostaje ciepło od razu, gdy spadnie o 1 °C poniżej zadanej albo minie czas obok. Zrzut ciepła i wymuszenia bezpieczeństwa działają zawsze. Tylko w trybie Auto.")}</div>
      ${field("buffer_first_c", "Najpierw bufor — dół bufora od (°C)", "od tej temperatury dom i CWU dostają ciepło", c.buffer_first_c, 'min="30" max="90" step="1"')}
      ${field("buffer_first_max_h", "Najpierw bufor — najdłużej (h od rozpalenia)", "potem dom dostaje ciepło bez względu na bufor", c.buffer_first_max_h, 'min="0.5" max="8" step="0.5"')}
      ${field("room_hyst_k", "Histereza pompy CO (K)", hystHint(c.room_hyst_k, c.room_target_c), c.room_hyst_k, 'min="0.2" max="4" step="0.1"', "domyślnie")}
      ${field("room_gain", "Korekta od temperatury w domu (K/K)", d.features && d.features.auto ? "0 = bez korekty" : "funkcja PRO", c.room_gain, 'min="0" max="8" step="0.5"')}
      <div>${chk("room_correction", "Korekta według czujnika odniesienia", c.room_correction, d.features && d.features.auto ? "" : "wymaga licencji PRO")}</div>
      </div>
      <div id="curvebox">${this._curveSvg(c)}</div></div></div>`;

    // older settings kept only zł/kg: shown as such, so a save keeps the price
    const priceUnit = c.wood_price == null && c.wood_price_kg ? "kg" : (c.wood_price_unit || "mp");
    html += `<div class="card" style="margin-top:14px"><h3>Doradca i koszty</h3><div class="grid2">
      <label class="f">Encja pogody (prognoza godzinowa)${sel("weather_entity", weather, c.weather_entity)}</label>
      ${field("light_lead_min", "Rozpal przed końcem ciepła (min)", "„Rozpal do” = „Ciepła do” minus tyle minut; pusty bufor przyjmie pełny załadunek, a dom przeczeka rozgrzewanie kotła", Math.round((c.light_lead_h ?? 0.25) * 60), 'min="0" max="360" step="5"')}
      ${field("burn_hours", "Czas palenia jednego załadunku (h)", "na tyle godzin ogrzewania domu liczy się pełny załadunek", c.burn_hours, 'min="1" max="12" step="0.5"')}
      ${field("boiler_kw", "Moc kotła (kW)", "przy pełnym paleniu (tabliczka albo pomiar) — nadwyżkę ponad to, co bierze dom, musi przyjąć bufor", c.boiler_kw, 'min="5" max="150" step="1"')}
      <label class="f">Rodzaj drewna${sel("wood_kind", WOOD_KINDS, c.wood_kind || "mixed")}<span class="h">ile waży metr drewna sezonowanego — z tego cena za kg</span></label>
      ${field("wood_price", "Cena drewna", c.wood_price_kg ? `= ${num(c.wood_price_kg, 2)} zł/kg${priceUnit !== "kg" ? ` (${num(c.wood_kg_per_unit, 0)} kg na ${priceUnit === "m3" ? "m³" : "mp"})` : ""}` : "np. 300 zł za metr przestrzenny",
        c.wood_price ?? c.wood_price_kg, 'min="0" max="5000" step="0.01"')}
      <label class="f">Cena za${sel("wood_price_unit", WOOD_UNITS, priceUnit)}<span class="h">mp: drewno ułożone w stos (ok. 0,65 m³ litego drewna)</span></label>
      <div>${chk("advisor_notify", "Powiadomienie „rozpal do…”", c.advisor_notify)}</div>
    </div></div>`;
    return html;
  }

  // the heating's own recipients: phones (HA Companion) that get the heating notifications only
  _notifyExtraHtml(c, dis) {
    const hass = this._hass || {};
    const apps = Object.keys((hass.services || {}).notify || {}).filter((s) => s.startsWith("mobile_app_"));
    const chosen = new Set(c.notify_extra || []);
    const persons = Object.values(hass.states || {}).filter((st) => st.entity_id.startsWith("person."));
    const who = (svc) => {
      const tracker = `device_tracker.${svc.slice(11)}`;
      const p = persons.find((st) => (st.attributes.device_trackers || []).includes(tracker));
      return p ? `${p.attributes.friendly_name || p.entity_id} (${svc.slice(11).replace(/_/g, " ")})` : svc.slice(11).replace(/_/g, " ");
    };
    const missing = [...chosen].filter((e) => !apps.includes(e.replace(/^notify\./, "")));
    const boxes = apps.sort((a, b) => who(a).localeCompare(who(b), "pl")).map((svc) =>
      `<label class="chk"><input type="checkbox" name="nx_${esc(svc)}" value="notify.${esc(svc)}" ${chosen.has(`notify.${svc}`) ? "checked" : ""} ${dis}> ${esc(who(svc))}</label>`).join("");
    return `<div class="card" style="margin-top:14px"><h3>Powiadomienia ogrzewania</h3>
      <label class="chk"><input type="checkbox" name="lit_notify" ${c.lit_notify !== false ? "checked" : ""} ${dis}> Powiadomienie „kocioł się rozpalił” — spaliny 100 °C, można przełączyć kocioł na tryb automatyczny</label>
      <div class="hint" style="margin-top:2px">Działa z czujnikiem spalin (rola „Spaliny”). Raz na palenie.</div>
      <label class="chk" style="margin-top:10px"><input type="checkbox" name="flue_clean_notify" ${c.flue_clean_notify !== false ? "checked" : ""} ${dis}> Przypomnienie „wyczyść wymiennik kotła” — gdy dwa palenia z rzędu mają za gorące spaliny</label>
      <div class="hint" style="margin-top:2px">Po zakończonym paleniu, najwyżej co 3 dni, aż do zapisania czyszczenia. Progi: Ustawienia → Kocioł i drewno.</div>
      <div style="margin-top:12px;font-size:13px;color:#cbd5e1">Także do tych telefonów <span class="muted">— tylko powiadomienia ogrzewania (rozpalanie, „rozpal do…”, alarmy kotła), bez reszty Smarting HOME</span></div>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px;margin-top:8px">${boxes || '<span class="muted">Brak telefonów z aplikacją Home Assistant.</span>'}</div>
      ${missing.length ? `<div class="hint">Nie ma już w HA: ${missing.map(esc).join(", ")} — zostają na liście.</div>` : ""}
      <div class="hint">Telefony z panelu Smarting HOME (Powiadomienia) dostają powiadomienia ogrzewania tak jak dotąd.</div></div>`;
  }

  _curveSvg(c) {
    const W = 360, H = 190, L = 32, R = 8, T = 10, B = 24;
    const room = Number(c.room_target_c) || 21, slope = Number(c.curve_slope) || 1, shift = Number(c.curve_shift) || 0;
    const lo = Number(c.supply_min_c) || 25, hi = Number(c.supply_max_c) || 75;
    const f = (t) => Math.min(Math.max(room + slope * (room - t) + shift, lo), hi);
    const x = (t) => L + (t + 20) / 40 * (W - L - R), y = (v) => T + (90 - v) / 70 * (H - T - B);
    let svg = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Krzywa grzewcza">`;
    for (let v = 20; v <= 90; v += 10) svg += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="rgba(255,255,255,0.06)"/><text x="${L - 4}" y="${y(v) + 3}" text-anchor="end">${v}</text>`;
    for (let t = -20; t <= 20; t += 10) svg += `<text x="${x(t)}" y="${H - 6}" text-anchor="${t === -20 ? "start" : t === 20 ? "end" : "middle"}">${t} °C</text>`;
    let dpath = "";
    for (let t = -20; t <= 20; t += 1) dpath += `${t === -20 ? "M" : "L"}${x(t).toFixed(1)} ${y(f(t)).toFixed(1)} `;
    svg += `<path d="${dpath}" fill="none" stroke="#f7b731" stroke-width="2"/>`;
    for (const t of [-20, -10, 0, 10]) svg += `<circle cx="${x(t)}" cy="${y(f(t))}" r="3" fill="#f7b731"/><text x="${x(t) + 5}" y="${y(f(t)) - 6}" style="fill:#e0e6ed">${f(t).toFixed(0)}°</text>`;
    return svg + `</svg><div class="hint">Zasilanie przy temperaturze zewnętrznej (zadana w domu ${room} °C). Korekta od temperatury w domu i limit z bufora działają na bieżąco.</div>`;
  }

  _guardHtml() {
    const g = this._guard;
    let html = `<div class="card" style="margin-top:14px"><h3>Skrypt bezpieczeństwa na Shelly pompy <small>warstwa 2: działa bez Home Assistanta i bez internetu</small></h3>
      <div class="hint" style="margin-top:0">Skrypt działa na Shelly z przekaźnikiem pompy CO i co 10 s czyta sondy kotła i bufora z tego samego Shelly.
      Gdy kocioł się przegrzewa lub sonda przestaje odpowiadać, włącza pompę CO i (przy grzejnikach) jednorazowo otwiera zawór.
      Pompy nigdy nie wyłącza — to robi Home Assistant. Nie zastępuje zaworu termicznego ani termostatów kotła.</div>`;
    if (!g) {
      html += `<div class="btns"><button class="btn sm" data-act="guard" data-guard="status">Sprawdź skrypt</button></div></div>`;
      return html;
    }
    if (g.loading) return html + `<div class="hint">Łączenie z Shelly…</div></div>`;
    if (g.error && g.supported == null) return html + `<div class="err" style="margin-top:8px">${esc(g.error)}</div>
      <div class="btns"><button class="btn sm" data-act="guard" data-guard="status">Sprawdź ponownie</button></div></div>`;
    const state = !g.supported ? `<span class="pill hot">niedostępny</span>` : g.running ? `<span class="pill on">działa</span>`
      : g.installed ? `<span class="pill hot">zainstalowany, nie działa</span>` : `<span class="pill">nie zainstalowany</span>`;
    html += `<div style="margin-top:10px; font-size:13px">Stan: ${state} ${g.host ? `<span class="muted">· ${esc(g.host)}</span>` : ""}
      ${g.outdated ? ` <span class="pill hot">wymaga aktualizacji (zmienione progi)</span>` : ""}</div>`;
    if (g.reason) html += `<div class="hint">${esc(g.reason)}</div>`;
    for (const n of g.notes || []) html += `<div class="hint">• ${esc(n)}</div>`;
    if (g.error) html += `<div class="err" style="margin-top:6px">${esc(g.error)}</div>`;
    if (this._data.admin) {
      html += `<div class="btns">
        ${g.supported ? `<button class="btn sm primary" data-act="guard" data-guard="install">${g.installed ? "Zaktualizuj skrypt" : "Zainstaluj skrypt"}</button>` : ""}
        ${g.installed ? `<button class="btn sm warn" data-act="guard" data-guard="remove">Usuń</button>` : ""}
        <button class="btn sm" data-act="guard" data-guard="status">Odśwież</button></div>`;
    }
    if (g.code) {
      html += `<details><summary>Kod skryptu (do ręcznego wgrania w panelu Shelly → Scripts)</summary>
        <div class="btns"><button class="btn sm" data-act="copy-guard">Kopiuj</button></div><pre class="code">${esc(g.code)}</pre></details>`;
    }
    return html + `</div>`;
  }

  _probeRow(role, meta, c, dis) {
    const states = Object.values(this._hass.states || {});
    const filter = KIND_FILTERS[meta.kind] || (() => false);
    const current = (c.entities || {})[role] || "";
    const opts = states.filter(filter)
      .map((st) => [st.entity_id, st.attributes.friendly_name || st.entity_id])
      .sort((a, b) => a[1].localeCompare(b[1], "pl"));
    if (current && !opts.some(([id]) => id === current)) opts.unshift([current, `${current} (nie istnieje)`]);
    const options = [`<option value="">— brak —</option>`].concat(
      opts.map(([id, name]) => `<option value="${esc(id)}" ${id === current ? "selected" : ""}>${esc(name)}</option>`));
    const hasOffset = meta.kind === "temperature";
    const off = hasOffset ? ((c.offsets || {})[role] ?? 0) : null;
    return `<div class="probe">
      <div class="name"><b>${esc(meta.label)}</b><span>${esc(ROLE_HINTS[role] || "")}</span></div>
      <select name="ent_${role}" ${dis}>${options.join("")}</select>
      <div class="live" id="live_${role}">${this._liveText(role, current)}</div>
      <div class="off">${hasOffset ? `<input name="off_${role}" type="number" step="0.1" min="-15" max="15" value="${off}" title="Korekta (K)" ${dis}>` : ""}</div>
    </div>`;
  }

  _refReading(entityId) {
    if (!entityId) return "brak czujnika";
    const st = (this._hass.states || {})[entityId];
    const v = st ? parseFloat(st.state) : NaN;
    return Number.isFinite(v) ? `${num(v)} °C` : "brak odczytu";
  }

  _liveText(role, entityId) {
    if (!entityId) return `<span class="none">—</span>`;
    const st = this._hass.states[entityId];
    if (!st) return `<span class="bad">brak encji</span>`;
    const v = parseFloat(st.state);
    if (!Number.isFinite(v)) return `<span class="bad">${esc(st.state)}</span>`;
    const [lo, hi] = role === "flue_gas" ? [-20, 500] : [-55, 125];
    if (v <= lo || v >= hi) return `<span class="bad">${esc(st.state)} ⚠</span>`;
    return `${esc(st.state)} ${esc(unitOf(st))}`;
  }

  _updateLiveProbes() {
    if (this._view !== "settings") return;
    const form = this.shadowRoot.getElementById("f");
    if (!form) return;
    for (const role of Object.keys((this._data && this._data.roles) || {})) {
      const el = this.shadowRoot.getElementById(`live_${role}`);
      const sel = form.querySelector(`[name="ent_${role}"]`);
      if (el && sel) el.innerHTML = this._liveText(role, sel.value);
    }
  }

  _bindSettings() {
    const root = this.shadowRoot;
    const form = root.getElementById("f");
    if (!form) return;
    form.addEventListener("change", (e) => {
      if (e.target.name && e.target.name.startsWith("ent_")) this._updateLiveProbes();
      this._collect();
      if (["valve_type", "emitters", "ent_dhw_pump_switch", "floors", "room_src"].includes(e.target.name)
          || /^(floor_name_|floor_view_|ent_floor\d_temp$)/.test(e.target.name)) {
        this._renderBody();   // other fields / defaults, storey rows and their names
      }
    });
    form.addEventListener("input", () => {
      this._collect();
      const fw = root.getElementById("floorw");
      if (fw) fw.innerHTML = this._floorWeightsHtml(this._draft);
      const box = root.getElementById("curvebox");
      if (box) box.innerHTML = this._curveSvg(this._draft);
    });
    const save = root.getElementById("save");
    if (save) save.addEventListener("click", () => this._save());
    const cancel = root.getElementById("cancel");
    if (cancel) cancel.addEventListener("click", () => { this._draft = null; this._saveMsg = ""; this._renderBody(); });
  }

  _collect() {
    const form = this.shadowRoot.getElementById("f");
    if (!form || !this._draft) return;
    const c = this._draft;
    const nums = ["buffer_l", "buffer_max_c", "buffer_min_c", "buffer_full_c", "dhw_l", "dhw_cold_c", "dhw_target_c",
      "room_target_c", "warn_c", "alarm_c", "tzb_c", "dump_top_c", "efficiency", "laddomat_on_c", "wood_kwh_per_kg", "wood_moisture_pct", "valve_run_s", "curve_slope", "curve_shift",
      "supply_min_c", "supply_max_c", "heating_limit_c", "room_gain", "room_hyst_k", "room_night_c", "night_from", "night_to",
      "burn_hours", "boiler_kw", "wood_price", "dhw_on_diff_k", "dhw_off_diff_k", "dhw_hyst_k", "dhw_max_c", "dhw_fire_min_pct", "dhw_fire_stop_pct", "dhw_fire_cold_c",
      "dhw_win1_from", "dhw_win1_to", "dhw_win2_from", "dhw_win2_to", "fan_quiet_from", "fan_quiet_to", "flue_clean_c", "flue_rise_k", "flue_alarm_c", "buffer_first_c", "buffer_first_max_h"];
    const checks = ["enabled", "notify", "valve_invert", "safety_dump", "room_correction", "night_enabled", "advisor_notify", "dhw_dump",
      "dhw_fire_only", "fan_quiet", "lit_notify", "flue_clean_notify", "buffer_first"];
    // the heating's extra recipients: the phones shown in the form, plus any chosen earlier that HA no longer has
    const nxBoxes = [...form.querySelectorAll('input[name^="nx_"]')];
    if (nxBoxes.length) {
      const shown = new Set(nxBoxes.map((el) => el.value));
      c.notify_extra = [...(c.notify_extra || []).filter((e) => !shown.has(e)), ...nxBoxes.filter((el) => el.checked).map((el) => el.value)];
    }
    const selects = ["profile", "emitters", "mode", "valve_type", "valve_cover", "valve_open_switch", "valve_close_switch", "weather_entity",
      "dhw_source", "dhw_mode", "wood_kind", "wood_price_unit"];
    // not `for … of form.elements`: HA 2026.10 patches HTMLFormElement.elements with an object whose iterator throws
    // "Method not implemented" — the whole save died there silently (bobrek, 23.11.2026)
    for (const el of form.querySelectorAll("input[name], select[name], textarea[name]")) {
      if (!el.name || el.name.startsWith("nx_")) continue;
      if (checks.includes(el.name)) c[el.name] = el.checked;
      else if (selects.includes(el.name)) c[el.name] = el.value;
      else if (el.name.startsWith("ent_")) { c.entities = c.entities || {}; c.entities[el.name.slice(4)] = el.value; }
      else if (el.name.startsWith("off_")) { c.offsets = c.offsets || {}; c.offsets[el.name.slice(4)] = el.value === "" ? 0 : parseFloat(el.value); }
      else if (el.name === "probe_top_h" || el.name === "probe_bottom_h") c[el.name] = el.value === "" ? null : parseFloat(el.value) / 100;
      else if (el.name === "light_lead_min") c.light_lead_h = el.value === "" ? null : parseFloat(el.value) / 60;
      else if (el.name === "floors" || el.name === "room_floor") c[el.name] = parseInt(el.value, 10) || 0;
      else if (el.name === "fan_name") c.fan_name = el.value;
      else if (el.name.startsWith("floor_name_")) {
        c.floor_names = [...(c.floor_names || ["Parter", "1. piętro", "Poddasze"])];
        c.floor_names[Number(el.name.slice(11))] = el.value;
      } else if (el.name.startsWith("floor_view_")) {
        c.floor_view_only = [...(c.floor_view_only || [false, false, false])];
        c.floor_view_only[Number(el.name.slice(11))] = el.checked;
      } else if (el.name.startsWith("floor_area_")) {
        c.floor_areas = [...(c.floor_areas || [null, null, null])];
        c.floor_areas[Number(el.name.slice(11))] = el.value === "" ? null : parseFloat(el.value);
      }
      else if (nums.includes(el.name)) c[el.name] = el.value === "" ? null : parseFloat(el.value);
    }
    // after the loop: a storey chosen here wins over the "Czujnik odniesienia jest na" field still on screen
    const src = form.querySelector('[name="room_src"]');
    if (src) {
      const m = /^floor:(\d)$/.exec(src.value);
      c.room_ref = m ? "floor" : src.value;
      if (m) c.room_floor = Number(m[1]);
    }
    if ((c.room_floor || 0) >= (c.floors || 1)) c.room_floor = 0;
    // with storeys the reference follows the chosen storey's sensor — as heating_model._room_ref stores it
    if ((c.floors || 1) >= 2 && (c.room_ref || "floor") !== "custom") {
      const ents = (c.entities = c.entities || {});
      const t = `floor${c.room_floor || 0}_temp`, h = `floor${c.room_floor || 0}_humidity`;
      if ((c.room_ref || "floor") === "floor") {
        // the reference rows were on screen (one storey, or picked by hand): it moves onto its storey if that has none
        if (form.querySelector('[name="ent_room"]') && !ents[t] && ents.room) {
          ents[t] = ents.room;
          ents[h] = ents[h] || ents.room_humidity || "";
          c.offsets = { ...(c.offsets || {}), [t]: (c.offsets || {}).room || 0 };
        }
        ents.room = ents[t] || "";
        ents.room_humidity = ents[h] || "";
      } else {
        ents.room = "";
        ents.room_humidity = "";
      }
    }
  }

  // how each storey counts in the house mean — same rule as heating_model.floors_state
  _floorWeightsHtml(c) {
    const n = Math.min(Math.max(Number(c.floors) || 1, 1), 3);
    const view = c.floor_view_only || [];
    const idx = [...Array(n).keys()].filter((i) => !view[i]);
    const names = c.floor_names || ["Parter", "1. piętro", "Poddasze"];
    const skipped = [...Array(n).keys()].filter((i) => view[i]).map((i) => esc(names[i]));
    const note = skipped.length ? ` Tylko podgląd (poza średnią): ${skipped.join(", ")}.` : "";
    const areas = idx.map((i) => (Number((c.floor_areas || [])[i]) > 0 ? Number(c.floor_areas[i]) : null));
    if (idx.length && areas.every((a) => a)) {
      const sum = areas.reduce((x, a) => x + a, 0);
      const fmt = (v) => v.toLocaleString("pl-PL", { maximumFractionDigits: 1 });
      return `Razem <b>${fmt(sum)} m²</b> · udział w średniej domu: ${idx.map((i, k) => `${esc(names[i])} <b>${Math.round((areas[k] / sum) * 100)}%</b>`).join(" · ")}.
        Kondygnacja bez odczytu jest pomijana, a udziały pozostałych rosną proporcjonalnie.${note}`;
    }
    return `Wpisz powierzchnię każdej kondygnacji, a średnia domu będzie ważona powierzchnią — teraz każda kondygnacja liczy się po równo.${note}`;
  }

  async _save() {
    const btn = this.shadowRoot.getElementById("save");
    let cfg;
    try {
      this._collect();
      cfg = { ...this._draft };
    } catch (e) {
      this._saveFailed(e);
      return;
    }
    // fields left at the profile / emitter default are stored empty, so a later change of the
    // boiler profile or the emitters brings its own defaults
    const d = this._data.config;
    const prof = (this._data.profile_defaults || {})[d.profile] || {};
    const emit = (this._data.emitter_defaults || {})[d.emitters] || {};
    for (const [k, def] of [["warn_c", prof.warn_c], ["alarm_c", prof.alarm_c], ["tzb_c", prof.tzb_c], ["efficiency", prof.efficiency], ["laddomat_on_c", prof.laddomat_on_c],
      ["buffer_min_c", emit.buffer_min_c], ["curve_slope", emit.curve_slope], ["supply_max_c", emit.supply_max_c]]) {
      if (cfg[k] != null && def != null && Math.abs(cfg[k] - def) < 1e-6) cfg[k] = null;
    }
    if (cfg.safety_dump === emit.safety_dump) cfg.safety_dump = null;
    for (const k of ["min_return_c", "wood_kg_per_unit"]) delete cfg[k];
    // the price as bought is the source; zł/kg follows from it (an emptied price clears the cost)
    cfg.wood_price_kg = null;
    if (btn) { btn.disabled = true; btn.textContent = "Zapisywanie…"; }
    try {
      this._data = await this._hass.callWS({ type: "smartinghome/heating/save", config: cfg });
      this._draft = null;
      this._saveMsg = cfg.enabled ? "✓ Zapisano — odczyty liczone od teraz" : "✓ Zapisano — moduł wyłączony (panel zniknie z menu)";
      this._chartTs = 0;
    } catch (e) {
      this._saveFailed(e);
      return;
    }
    this._renderBody();
    this._toast(cfg.enabled ? "Ustawienia ogrzewania zapisane" : "Ustawienia zapisane — moduł ogrzewania wyłączony");
  }

  // the button sits at the bottom of a long form: confirm with HA's own toast as well, visible wherever the page is
  _toast(message) {
    this.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
  }

  _saveFailed(e) {
    console.error("[SH] Ogrzewanie — zapis ustawień:", e);
    const btn = this.shadowRoot.getElementById("save");
    if (btn) { btn.disabled = false; btn.textContent = "💾 Zapisz"; }
    this._saveMsg = "";
    this._error = "";
    const msg = `Nie zapisano: ${(e && (e.message || e.code)) || e}`;
    this._toast(msg);
    alert(msg);
  }
}

if (!customElements.get(ELEMENT)) {
  customElements.define(ELEMENT, SmartingHomeHeatingPanel);
}
