/* Earth Analyzer front-end */
"use strict";

// ================================================================== helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const h = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") e.className = v;
    else if (k === "html") e.innerHTML = v;
    else if (k === "style" && typeof v === "object") Object.assign(e.style, v);
    else if (k.startsWith("on") && typeof v === "function") e.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) e.append(kid.nodeType ? kid : document.createTextNode(kid));
  return e;
};
const icon = (name, cls) => h("i", { "data-lucide": name, class: cls || null });
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmtNum = (x, nd = 2) => (x === null || x === undefined || Number.isNaN(x)) ? "n/a" : (typeof x === "number" ? (Math.abs(x) >= 1000 ? x.toLocaleString(undefined, { maximumFractionDigits: 0 }) : +x.toFixed(nd)) : x);
const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
const fmtTickNum = (v) => (Math.abs(v) >= 10000 ? compact.format(v) : Math.abs(v) >= 100 ? Math.round(v).toLocaleString() : +(+v).toFixed(Math.abs(v) < 1 ? 2 : 1));
const isoDay = (d) => d.toISOString().slice(0, 10);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// Lucide replaces <i data-lucide> with SVG; watch the DOM so every render gets icons.
let iconQueued = false;
const paintIcons = () => {
  if (iconQueued || !window.lucide) return;
  iconQueued = true;
  requestAnimationFrame(() => { iconQueued = false; try { lucide.createIcons(); } catch { /* ignore */ } });
};
new MutationObserver((muts) => { for (const m of muts) for (const n of m.addedNodes) if (n.nodeType === 1 && (n.matches("[data-lucide]") || n.querySelector("[data-lucide]"))) return paintIcons(); })
  .observe(document.documentElement, { childList: true, subtree: true });
paintIcons();

// ================================================================== state
const S = {
  bbox: null, rect: null, mask: null, start: null, end: null, ready: false, place: null,
  layers: new Map(), catalog: [], results: {}, charts: [], mode: "normal",
  labels: [], classes: [
    { name: "Forest", color: "#0aac23" }, { name: "Water", color: "#338ced" }, { name: "Urban / built", color: "#eb6263" },
    { name: "Cropland", color: "#d28e05" }, { name: "Bare soil", color: "#a6a59e" }],
  activeClass: 0, labelLayer: null, simPoints: [], simLayer: null, embYears: null,
  tab: "overview", aiResults: {}, status: null,
};

const MODULES = [
  ["overview", "Overview", "earth"], ["vegetation", "Vegetation", "leaf"], ["carbon", "Carbon", "trees"],
  ["forest", "Forest & fire", "axe"], ["water", "Water", "droplets"], ["atmosphere", "Air", "wind"],
  ["climate", "Climate", "thermometer"], ["terrain", "Terrain", "mountain"], ["people", "People", "users"],
  ["bands", "Bands", "rainbow"], ["ai", "AI Lab", "sparkles"],
];
const modName = (id) => (MODULES.find((m) => m[0] === id) || [id, id])[1];

// Chart palette (dataviz reference, dark steps). Colour is reserved for data.
const PAL = { blue: "#338ced", orange: "#e76624", aqua: "#00a888", yellow: "#d28e05", magenta: "#e24d8b", green: "#0aac23", violet: "#9887ef", red: "#eb6263" };
const PAL_HUES = Object.values(PAL).map((c) => [c, hexHue(c)]);
const INK = "#f2f0ea", INK2 = "#a6a59e", INK3 = "#6e6d68", SURFACE = "#0b0d0b", GRID = "rgba(242,240,234,0.06)";
function hexToRgb(hex) { const n = parseInt(String(hex).replace("#", "").padEnd(6, "0").slice(0, 6), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
function hexHue(hex) {
  const [r, g, b] = hexToRgb(hex).map((x) => x / 255);
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
  if (!d) return { h: 0, s: 0 };
  let hh = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  hh = (hh * 60 + 360) % 360;
  const l = (mx + mn) / 2;
  return { h: hh, s: d / (1 - Math.abs(2 * l - 1) || 1) };
}
/** Snap a server-supplied series colour to the nearest palette hue (keeps meaning, unifies look). */
function snapColor(hex) {
  if (!hex || !/^#?[0-9a-f]{3,6}$/i.test(hex)) return PAL.blue;
  if (/^#?f{3,6}$/i.test(hex)) return INK;
  const { h: hh, s } = hexHue(hex);
  if (s < 0.18) return INK3;
  let best = PAL.blue, bd = 999;
  for (const [c, { h: ph }] of PAL_HUES) { const d = Math.min(Math.abs(hh - ph), 360 - Math.abs(hh - ph)); if (d < bd) { bd = d; best = c; } }
  return best;
}
const rgba = (hex, a) => { const [r, g, b] = hexToRgb(hex); return `rgba(${r},${g},${b},${a})`; };

// ================================================================== api
async function readJson(r) {
  try { return await r.json(); } catch { throw new Error("Server error (" + r.status + ")"); }
}
async function api(path, payload, method = "POST") {
  const opt = method === "GET" ? {} : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload || {}) };
  let r = await fetch(path, opt), j = await readJson(r);
  // Long Earth Engine work continues on the server as a job; check back until it is done.
  for (let tries = 0; r.status === 202 && j && j.job;) {
    try { const r2 = await fetch("/api/job/" + j.job), j2 = await readJson(r2); r = r2; j = j2; tries = 0; }
    catch (e) { if (++tries > 5) throw e; await new Promise((res) => setTimeout(res, 1500 * tries)); }
  }
  if (r.status === 429) limitNotice(j);
  if (!r.ok || (j && j.error)) throw new Error((j && j.error) || ("Request failed " + r.status));
  return j;
}
function limitNotice(j) {
  if (Date.now() - (limitNotice.t || 0) < 60000) return;
  limitNotice.t = Date.now();
  toast((j && j.error) || "Limit reached. Please try again later.", true);
  pollStatus();
}
const maxArea = () => (S.status && S.status.limits && S.status.limits.maxAreaKm2) || 600000;
const req = (extra = {}) => ({ bbox: S.bbox, start: S.start, end: S.end, ...extra });
const queue = []; let running = 0; const MAXC = 3;
function limited(fn) { return new Promise((res, rej) => { queue.push({ fn, res, rej }); pump(); }); }
function pump() {
  while (running < MAXC && queue.length) {
    const { fn, res, rej } = queue.shift(); running++;
    fn().then(res, rej).finally(() => { running--; pump(); });
  }
}

// ================================================================== landing
function enterApp() {
  document.body.classList.remove("on-landing");
  // Take the landing out of layout once it has faded, which also pauses the WebGL globe.
  clearTimeout(enterApp.t); enterApp.t = setTimeout(() => { if (!document.body.classList.contains("on-landing")) $("#landing").style.display = "none"; }, 750);
  history.replaceState(null, "", "#map");
  setTimeout(() => map.invalidateSize(), 60);
  if (!S.ready && S.status && S.status.status !== "starting") setTimeout(() => showStatusModal(S.status), 500);
}
function showLanding() {
  clearTimeout(enterApp.t);
  $("#landing").style.display = "";
  void $("#landing").offsetWidth;
  document.body.classList.add("on-landing");
  history.replaceState(null, "", location.pathname);
  $("#landing").scrollTop = 0;
}
$$("[data-enter]").forEach((b) => b.addEventListener("click", enterApp));
$("#homeBtn").onclick = showLanding;
if (location.hash === "#map") { document.body.classList.remove("on-landing"); $("#landing").style.display = "none"; }

// Specimens on the landing page are real results from this app (cached runs).
const SPEC = {
  ndvi: [0.346, 0.377, 0.347, 0.247, 0.22, 0.117, 0.202, 0.236, 0.264, 0.274, 0.271, 0.362, 0.437, 0.474, 0.421, 0.387, 0.43, 0.594, 0.527, 0.709, 0.734, 0.597, 0.478, 0.412, 0.333, 0.1, 0.301, 0.157, 0.074, 0.018, 0.049, 0.077, 0.282, 0.306, 0.301, 0.314, 0.469, 0.315, 0.4, 0.427, 0.515, 0.566, 0.733, 0.787, 0.726, 0.471, 0.398, 0.345, 0.218, 0.113, 0.184, 0.126, 0.004, -0.007, 0.21, 0.225, 0.312, 0.364, 0.416, 0.47, 0.496, 0.482, 0.529, 0.516, 0.582, 0.565, 0.562, 0.707, 0.458, 0.459, 0.405, 0.374],
  forestCum: [3.17, 5.74, 6.85, 9.98, 12.62, 13.75, 14.68, 15.35, 15.86, 16.44, 16.79, 18.36, 19.35, 20.74, 22.73, 24.21, 25.99, 27.54, 28.66, 29.97, 31.63, 32.53, 33.14, 33.86],
  temps: [9.59, 9.65, 10.5, 9.75, 9.99, 10.29, 10.78, 10.25, 9.35, 11.11, 11.56, 9.7, 9.78, 10.03, 9.97, 9.29, 9.71, 12.32, 11.04, 10.01, 10.92, 11.0, 9.41, 10.09, 10.44, 11.3, 10.86, 10.16, 9.88, 10.91, 10.66, 12.37, 10.14, 8.73, 10.09, 11.53, 11.21, 10.45, 10.54, 11.36, 11.71, 10.81, 11.52, 12.33, 10.89],
};
function svgEl(tag, attrs) { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; }
/** Area + line path for a series, scaled into a viewBox. Nulls are skipped. */
function sparkPaths(vals, W, H, pad = 4, lo, hi) {
  const pts = vals.map((v, i) => [i, v]).filter((p) => p[1] !== null && p[1] !== undefined && !Number.isNaN(p[1]));
  if (pts.length < 2) return null;
  const mn = lo ?? Math.min(...pts.map((p) => p[1])), mx = hi ?? Math.max(...pts.map((p) => p[1]));
  const x = (i) => pad + (i / (vals.length - 1)) * (W - 2 * pad);
  const y = (v) => H - pad - ((v - mn) / ((mx - mn) || 1)) * (H - 2 * pad);
  let line = "";
  pts.forEach(([i, v], k) => {
    if (k === 0) { line += `M${x(i).toFixed(1)} ${y(v).toFixed(1)}`; return; }
    const [pi, pv] = pts[k - 1];
    const cx = (x(pi) + x(i)) / 2;
    line += ` C${cx.toFixed(1)} ${y(pv).toFixed(1)} ${cx.toFixed(1)} ${y(v).toFixed(1)} ${x(i).toFixed(1)} ${y(v).toFixed(1)}`;
  });
  const area = `${line} L${x(pts[pts.length - 1][0]).toFixed(1)} ${H} L${x(pts[0][0]).toFixed(1)} ${H} Z`;
  const last = pts[pts.length - 1];
  return { line, area, end: [x(last[0]), y(last[1])] };
}
function drawSpark(svg, vals, color, { lo, hi, id, endDot = true, W, H } = {}) {
  const vb = svg.viewBox.baseVal; W = W || vb.width || 360; H = H || vb.height || 120;
  const p = sparkPaths(vals, W, H, 3, lo, hi); if (!p) return;
  const gid = "g" + (id || Math.random().toString(36).slice(2));
  const defs = svgEl("defs", {});
  const lg = svgEl("linearGradient", { id: gid, x1: 0, y1: 0, x2: 0, y2: 1 });
  lg.append(svgEl("stop", { offset: "0", "stop-color": color, "stop-opacity": "0.32" }), svgEl("stop", { offset: "1", "stop-color": color, "stop-opacity": "0" }));
  defs.append(lg); svg.append(defs);
  svg.append(svgEl("path", { d: p.area, fill: `url(#${gid})` }));
  svg.append(svgEl("path", { d: p.line, fill: "none", stroke: color, "stroke-width": "1.6", "vector-effect": "non-scaling-stroke", "stroke-linejoin": "round" }));
  if (endDot) {
    svg.append(svgEl("circle", { cx: p.end[0], cy: p.end[1], r: 3.2, fill: color, stroke: SURFACE, "stroke-width": 2, "vector-effect": "non-scaling-stroke" }));
  }
}
const STRIPE_PAL = ["#08306b", "#08519c", "#2171b5", "#4292c6", "#6baed6", "#9ecae1", "#c6dbef", "#fee0d2", "#fcbba1", "#fc9272", "#fb6a4a", "#ef3b2c", "#cb181d", "#99000d"];
function stripeColor(v, mn, mx) { return STRIPE_PAL[Math.min(STRIPE_PAL.length - 1, Math.max(0, Math.floor(((v - mn) / ((mx - mn) || 1)) * STRIPE_PAL.length)))]; }
function buildLanding() {
  drawSpark($("#specNdvi"), SPEC.ndvi, PAL.green, { id: "ndvi" });
  drawSpark($("#specForest"), SPEC.forestCum, PAL.red, { id: "forest", lo: 0 });
  const band = $("#specStripes"), mn = Math.min(...SPEC.temps), mx = Math.max(...SPEC.temps);
  SPEC.temps.forEach((t, i) => band.append(h("i", { style: { background: stripeColor(t, mn, mx) }, title: `${1981 + i}: ${t.toFixed(1)} \u00b0C` })));
  const track = $(".marquee-track");
  [...track.children].forEach((s) => { const c = s.cloneNode(true); c.setAttribute("aria-hidden", "true"); track.append(c); });
  const nav = $(".l-nav"), land = $("#landing");
  land.addEventListener("scroll", () => nav.classList.toggle("scrolled", land.scrollTop > window.innerHeight * 0.6), { passive: true });
  // count the layer total up once it scrolls into view
  const num = $(".swoosh-num");
  new IntersectionObserver((ents, obs) => {
    if (!ents[0].isIntersecting) return; obs.disconnect();
    const target = +num.dataset.count, t0 = performance.now();
    const tick = (t) => { const u = Math.min(1, (t - t0) / 1200); num.textContent = Math.round(target * (1 - Math.pow(1 - u, 3))); if (u < 1) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
  }, { threshold: 0.6 }).observe(num);
}

// ================================================================== map
const map = L.map("map", { zoomControl: false, worldCopyJump: true, preferCanvas: true, attributionControl: true }).setView([22, 8], 3);
L.control.zoom({ position: "topright" }).addTo(map);
// Keep Leaflet in step with its container while drawers slide.
new ResizeObserver(() => map.invalidateSize({ pan: false, debounceMoveend: true })).observe($("#map"));
L.control.scale({ imperial: false, position: "bottomleft" }).addTo(map);
map.createPane("ee"); map.getPane("ee").style.zIndex = 350;
map.createPane("mask"); map.getPane("mask").style.zIndex = 380; map.getPane("mask").style.pointerEvents = "none";
map.createPane("labels"); map.getPane("labels").style.zIndex = 450; map.getPane("labels").style.pointerEvents = "none";
const BASEMAPS = {
  Satellite: L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", { maxZoom: 19, attribution: "Esri, Maxar, Earthstar" }),
  Dark: L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_nolabels/{z}/{x}/{y}{r}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap &copy; CARTO" }),
  Streets: L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap" }),
  Terrain: L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}", { maxZoom: 19, attribution: "Esri" }),
};
const LABELS = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}", { pane: "labels", maxZoom: 19 });
let currentBase = "Satellite";
BASEMAPS.Satellite.addTo(map); LABELS.addTo(map);
function buildBasemaps() {
  const box = $("#basemaps");
  for (const name of Object.keys(BASEMAPS)) {
    box.append(h("button", { class: name === currentBase ? "sel" : "", "data-base": name, onclick: (e) => {
      map.removeLayer(BASEMAPS[currentBase]); currentBase = name; BASEMAPS[name].addTo(map);
      $$("#basemaps [data-base]").forEach((b) => b.classList.toggle("sel", b.dataset.base === name));
    } }, name));
  }
  box.append(h("span", { class: "seg-sep" }));
  box.append(h("button", { class: "sel", title: "Place names", onclick: (e) => {
    const on = map.hasLayer(LABELS); on ? map.removeLayer(LABELS) : LABELS.addTo(map); e.currentTarget.classList.toggle("sel", !on);
  } }, "Labels"));
}
map.on("mousemove", (e) => {
  const { lat, lng } = e.latlng;
  $("#coords").textContent = `${Math.abs(lat).toFixed(4)}\u00b0${lat >= 0 ? "N" : "S"}  ${Math.abs(lng).toFixed(4)}\u00b0${lng >= 0 ? "E" : "W"}`;
});
map.on("mouseout", () => { $("#coords").textContent = ""; });

function hint(text) {
  const el = $("#mapHint");
  if (!text) { el.hidden = true; return; }
  el.innerHTML = ""; el.append(h("i", { class: "dot" }), h("span", {}, text), h("kbd", {}, "Esc")); el.hidden = false;
}

// ---------------- drawing a box
let drawStart = null, drawRect = null;
const SIGNAL = "#c6f36d";
function setMode(m) {
  S.mode = m;
  map.getContainer().style.cursor = (m === "draw" || m === "label" || m === "similar") ? "crosshair" : "";
  if (m === "draw") { map.dragging.disable(); hint("Click and drag to draw your box"); } else map.dragging.enable();
  if (m === "label") hint(`Click to add \u201c${S.classes[S.activeClass].name}\u201d examples`);
  if (m === "similar") hint("Click example spots to search for");
  if (m === "normal") hint(null);
  $("#drawBtn").classList.toggle("active", m === "draw");
  $$("[data-mode-btn]").forEach((b) => b.classList.toggle("active", b.dataset.modeBtn === m));
}
map.on("mousedown", (e) => {
  if (S.mode !== "draw") return;
  drawStart = e.latlng;
  if (drawRect) map.removeLayer(drawRect);
  drawRect = L.rectangle([drawStart, drawStart], { color: SIGNAL, weight: 1.5, dashArray: "5 5", fillColor: SIGNAL, fillOpacity: 0.06 }).addTo(map);
});
map.on("mousemove", (e) => { if (S.mode === "draw" && drawStart && drawRect) drawRect.setBounds([drawStart, e.latlng]); });
map.on("mouseup", (e) => {
  if (S.mode !== "draw" || !drawStart) return;
  const b = L.latLngBounds(drawStart, e.latlng); drawStart = null;
  if (drawRect) { map.removeLayer(drawRect); drawRect = null; }
  setMode("normal");
  if (Math.abs(b.getEast() - b.getWest()) < 1e-5) return;
  setBBox([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], true, null);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (!$("#overlay").hidden && S.ready) return closeModal();
    setMode("normal"); drawStart = null; if (drawRect) { map.removeLayer(drawRect); drawRect = null; }
  }
  if (e.key === "/" && !document.body.classList.contains("on-landing") && !/input|textarea|select/i.test(document.activeElement.tagName)) { e.preventDefault(); $("#search").focus(); }
});

function areaKm2(b) {
  const R = 6371.0088, rad = Math.PI / 180;
  return Math.abs(R * R * (b[2] - b[0]) * rad * (Math.sin(b[3] * rad) - Math.sin(b[1] * rad)));
}
function boxDims(b) {
  const rad = Math.PI / 180, R = 6371.0088, mid = (b[1] + b[3]) / 2;
  return [R * (b[2] - b[0]) * rad * Math.cos(mid * rad), R * (b[3] - b[1]) * rad];
}
const fmtArea = (a) => (a >= 100 ? Math.round(a).toLocaleString() : a >= 1 ? a.toFixed(1) : a.toFixed(2));
const fmtLat = (v) => `${Math.abs(v).toFixed(3)}\u00b0${v >= 0 ? "N" : "S"}`;
const fmtLon = (v) => `${Math.abs(v).toFixed(3)}\u00b0${v >= 0 ? "E" : "W"}`;

function setBBox(b, fit = true, place) {
  b = [Math.max(-180, b[0]), Math.max(-85, b[1]), Math.min(180, b[2]), Math.min(85, b[3])].map((x) => +x.toFixed(5));
  S.bbox = b;
  S.place = place || null;
  for (const k of ["rect", "mask"]) if (S[k]) map.removeLayer(S[k]);
  const ring = [[b[1], b[0]], [b[3], b[0]], [b[3], b[2]], [b[1], b[2]]];
  S.mask = L.polygon([[[-89, -360], [89, -360], [89, 360], [-89, 360]], ring], { pane: "mask", stroke: false, fillColor: "#050605", fillOpacity: 0.58, interactive: false }).addTo(map);
  S.rect = L.rectangle([[b[1], b[0]], [b[3], b[2]]], { color: SIGNAL, weight: 1.5, fill: false, interactive: false }).addTo(map);
  if (fit) map.fitBounds(S.rect.getBounds(), { padding: [60, 60] });
  renderAreaCard();
  $("#analyzeBtn").disabled = areaKm2(b) > maxArea();
  $$(".ex").forEach((x) => x.classList.toggle("sel", !!place && x.dataset.name === place.name));
  S.results = {}; S.aiResults = {}; S.embYears = null;
  refreshLayers();
  if (!place) reverseName(b);
  updateReportHead();
}
function renderAreaCard() {
  const b = S.bbox, card = $("#areaCard");
  if (!b) return;
  const a = areaKm2(b), [w, hgt] = boxDims(b);
  card.classList.remove("empty"); card.innerHTML = "";
  const g = svgEl("svg", { class: "area-glyph", viewBox: "0 0 46 46" });
  const k = 36 / Math.max(w, hgt), rw = Math.max(4, w * k), rh = Math.max(4, hgt * k);
  g.append(svgEl("rect", { x: 23 - rw / 2, y: 23 - rh / 2, width: rw, height: rh, rx: 2, fill: "rgba(198,243,109,0.08)", stroke: SIGNAL, "stroke-width": 1.2 }));
  g.append(svgEl("line", { x1: 0, y1: 23, x2: 46, y2: 23, stroke: "rgba(242,240,234,0.12)", "stroke-dasharray": "2 3" }), svgEl("line", { x1: 23, y1: 0, x2: 23, y2: 46, stroke: "rgba(242,240,234,0.12)", "stroke-dasharray": "2 3" }));
  card.append(g);
  card.append(h("div", { class: "area-name" }, S.place ? S.place.name : "Custom area"));
  card.append(h("div", { class: "area-sub", id: "areaSub" }, S.place && S.place.sub ? S.place.sub : "Drawn box"));
  card.append(h("div", { class: "area-stats" },
    h("div", {}, h("b", { html: `${fmtArea(a)}<small>km\u00b2</small>` }), h("span", {}, "Area")),
    h("div", {}, h("b", { html: `${w < 10 ? w.toFixed(1) : Math.round(w)}\u00d7${hgt < 10 ? hgt.toFixed(1) : Math.round(hgt)}<small>km</small>` }), h("span", {}, "Extent")),
    h("div", {}, h("b", { html: `${a * 100 >= 1e5 ? compact.format(a * 100) : (a * 100).toLocaleString(undefined, { maximumFractionDigits: 0 })}<small>ha</small>` }), h("span", {}, "Hectares"))));
  card.append(h("div", { class: "area-coords" }, h("span", {}, "SW"), h("b", {}, `${fmtLat(b[1])}  ${fmtLon(b[0])}`), h("span", {}, "NE"), h("b", {}, `${fmtLat(b[3])}  ${fmtLon(b[2])}`)));
  if (a > maxArea()) card.append(h("div", { class: "area-warn bad" }, icon("octagon-alert"), `Too large. Draw a box under ${maxArea().toLocaleString()} km\u00b2.`));
  else if (a > Math.min(50000, maxArea() / 2)) card.append(h("div", { class: "area-warn warn" }, icon("triangle-alert"), "Large area: analyses use coarser pixels and take longer."));
}
async function reverseName(b) {
  const lat = (b[1] + b[3]) / 2, lon = (b[0] + b[2]) / 2, key = b.join();
  try {
    const zoom = areaKm2(b) > 20000 ? 5 : areaKm2(b) > 500 ? 8 : 10;
    const r = await fetch(`https://nominatim.openstreetmap.org/reverse?format=json&zoom=${zoom}&lat=${lat}&lon=${lon}`, { headers: { "Accept-Language": "en" } });
    const j = await r.json();
    if (S.bbox.join() !== key || S.place) return;
    const a = j.address || {};
    const main = a.county || a.state_district || a.state || a.region || a.country || (j.display_name || "").split(",")[0];
    const sub = [a.state && a.state !== main ? a.state : null, a.country !== main ? a.country : null].filter(Boolean).join(", ");
    if (!main) return;
    S.place = { name: "Near " + main, sub: sub || "Drawn box", auto: true };
    renderAreaCard(); updateReportHead();
  } catch { /* offline: keep "Custom area" */ }
}

// ---------------- search
let searchTimer = null, searchHits = [], searchIdx = -1;
$("#search").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  const q = e.target.value.trim();
  if (q.length < 3) { $("#searchResults").style.display = "none"; return; }
  searchTimer = setTimeout(() => doSearch(q), 380);
});
$("#search").addEventListener("keydown", (e) => {
  const box = $("#searchResults"), rows = $$(".sr", box);
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault(); if (!rows.length) return;
    searchIdx = (searchIdx + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length;
    rows.forEach((r, i) => r.classList.toggle("hl", i === searchIdx));
  } else if (e.key === "Enter") {
    clearTimeout(searchTimer);
    if (searchIdx >= 0 && searchHits[searchIdx]) pickPlace(searchHits[searchIdx]); else doSearch(e.target.value.trim(), true);
  } else if (e.key === "Escape") { box.style.display = "none"; e.target.blur(); }
});
async function doSearch(q, pickFirst) {
  const box = $("#searchResults");
  const m = q.match(/^\s*(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)\s*$/);
  if (m) {
    const lat = +m[1], lon = +m[2], d = 0.05;
    setBBox([lon - d, lat - d, lon + d, lat + d], true, null); box.style.display = "none"; return;
  }
  try {
    const r = await fetch("https://nominatim.openstreetmap.org/search?format=json&limit=6&q=" + encodeURIComponent(q), { headers: { "Accept-Language": "en" } });
    const res = await r.json();
    box.innerHTML = ""; searchHits = res; searchIdx = -1;
    if (!res.length) { box.append(h("div", { class: "sr-empty" }, "No places found")); box.style.display = "block"; return; }
    for (const p of res) {
      const parts = p.display_name.split(",");
      box.append(h("div", { class: "sr", onclick: () => pickPlace(p) }, icon("map-pin"), h("b", {}, parts[0]), h("span", {}, parts.slice(1, 4).join(",").trim())));
    }
    box.style.display = "block";
    if (pickFirst) pickPlace(res[0]);
  } catch { box.innerHTML = '<div class="sr-empty">Search is unavailable (offline?)</div>'; box.style.display = "block"; }
}
function pickPlace(p) {
  $("#searchResults").style.display = "none";
  const [s, n, w, e] = p.boundingbox.map(Number);
  let b = [w, s, e, n];
  const a = areaKm2(b);
  if (a < 4) { const cx = (w + e) / 2, cy = (s + n) / 2, d = 0.03; b = [cx - d, cy - d, cx + d, cy + d]; }
  const parts = p.display_name.split(",");
  if (a > maxArea()) { map.fitBounds([[s, w], [n, e]]); toast("That place is very large. Zoom in and draw a box over the part you care about."); return; }
  $("#search").value = parts[0];
  setBBox(b, true, { name: parts[0], sub: parts.slice(1, 3).join(",").trim() });
}
document.addEventListener("click", (e) => { if (!e.target.closest(".search")) $("#searchResults").style.display = "none"; });

// ---------------- examples & dates
const EXAMPLES = [
  ["Amazon deforestation", "Rond\u00f4nia, Brazil", [-63.2, -10.2, -62.6, -9.7], "axe"],
  ["Lake Erie algae", "Ohio / Ontario", [-83.55, 41.4, -82.65, 41.95], "droplets"],
  ["Lake Taihu", "Jiangsu, China", [119.85, 30.92, 120.6, 31.55], "waves"],
  ["Dubai growth", "United Arab Emirates", [55.05, 24.95, 55.45, 25.3], "building-2"],
  ["Paradise wildfire", "California, USA", [-121.75, 39.66, -121.48, 39.85], "flame"],
  ["Iowa farmland", "Iowa, USA", [-93.8, 41.9, -93.45, 42.15], "wheat"],
  ["Borneo palm oil", "Central Kalimantan", [113.5, -2.6, 114.1, -2.05], "tree-palm"],
  ["Aral Sea", "Kazakhstan / Uzbekistan", [58.0, 44.0, 61.5, 46.8], "sun"],
];
function buildExamples() {
  for (const [name, sub, b, ic] of EXAMPLES) {
    $("#examples").append(h("button", { class: "ex", "data-name": name, title: sub, onclick: () => setBBox(b, true, { name, sub }) }, icon(ic), h("span", {}, name)));
  }
}
function buildDates() {
  const t = new Date(); const y = t.getFullYear();
  const P = [
    ["12 months", isoDay(new Date(t - 365 * 864e5)), isoDay(t)],
    ["3 months", isoDay(new Date(t - 92 * 864e5)), isoDay(t)],
    [String(y - 1), `${y - 1}-01-01`, `${y - 1}-12-31`],
    [String(y - 2), `${y - 2}-01-01`, `${y - 2}-12-31`],
    [`Summer ${y - 1}`, `${y - 1}-06-01`, `${y - 1}-08-31`],
    ["2019", "2019-01-01", "2019-12-31"],
  ];
  for (const [name, s, e] of P) {
    $("#datePresets").append(h("button", { class: "chip", onclick: (ev) => { setDates(s, e); $$("#datePresets .chip").forEach((b) => b.classList.remove("sel")); ev.currentTarget.classList.add("sel"); } }, name));
  }
  setDates(P[0][1], P[0][2]); $("#datePresets .chip").classList.add("sel");
  $("#start").max = isoDay(t); $("#end").max = isoDay(t); $("#start").min = "2017-03-28";
  $("#start").addEventListener("change", (e) => { S.start = e.target.value; $$("#datePresets .chip").forEach((b) => b.classList.remove("sel")); onDatesChanged(); });
  $("#end").addEventListener("change", (e) => { S.end = e.target.value; $$("#datePresets .chip").forEach((b) => b.classList.remove("sel")); onDatesChanged(); });
}
function setDates(s, e) {
  const today = isoDay(new Date());
  if (e > today) e = today;
  S.start = s; S.end = e; $("#start").value = s; $("#end").value = e; onDatesChanged();
}
function onDatesChanged() {
  const d = Math.round((new Date(S.end) - new Date(S.start)) / 864e5) + 1;
  $("#periodMeta").textContent = d > 0 ? `${d} days` : "check dates";
  S.results = {}; S.aiResults = {};
  if (S.bbox) refreshLayers();
  updateReportHead();
}

// ================================================================== layers
const GROUP_ICONS = { "Satellite views": "satellite", Vegetation: "leaf", "Carbon & forest": "trees", "Water quality": "droplets", "Land, soil & cities": "building-2", "Air & atmosphere": "wind", "Individual bands": "rainbow" };
function legendSwatch(lg) {
  if (!lg) return "";
  if (lg.type === "gradient") return `linear-gradient(90deg,${lg.palette.map((c) => "#" + String(c).replace("#", "")).join(",")})`;
  if (lg.type === "classes") return `linear-gradient(90deg,${lg.items.slice(0, 8).map((i) => "#" + String(i.color).replace("#", "")).join(",")})`;
  return "linear-gradient(90deg,#b44a3a,#3f9a52,#3d6fb5)";
}
async function loadCatalog() {
  S.catalog = await api("/api/catalog", null, "GET");
  const groups = {};
  for (const l of S.catalog) (groups[l.group] = groups[l.group] || []).push(l);
  const root = $("#layerGroups"); root.innerHTML = "";
  let first = true;
  for (const [g, items] of Object.entries(groups)) {
    const grp = h("div", { class: "lgroup" + (first ? " open" : "") }); first = false;
    grp.append(h("header", { onclick: () => grp.classList.toggle("open") }, icon(GROUP_ICONS[g] || "layers"), h("span", {}, g), h("span", { class: "cnt" }, items.length), icon("chevron-right", "chev")));
    const box = h("div", { class: "items" });
    for (const l of items) {
      const cb = h("input", { type: "checkbox", id: "cb_" + l.id, "aria-label": l.name, onchange: (e) => e.target.checked ? addLayer(l.id) : removeLayer(l.id) });
      const desc = h("div", { class: "ldesc" }, l.desc);
      const row = h("div", { class: "litem", id: "li_" + l.id, "data-name": (l.name + " " + l.desc + " " + g).toLowerCase() },
        cb, h("span", { class: "nm", title: "Show description", onclick: () => desc.classList.toggle("show") }, l.name),
        h("span", { class: "sw", style: { background: legendSwatch(l.legend) } }),
        h("button", { class: "btn ghost icon dl", title: "Download as GeoTIFF", onclick: () => downloadLayer(l.id) }, icon("download")));
      box.append(row, desc);
    }
    grp.append(box); root.append(grp);
  }
  $("#layerFilter").placeholder = `Filter ${S.catalog.length} layers`;
  $("#layerFilter").addEventListener("input", (e) => {
    const q = e.target.value.toLowerCase();
    $$(".litem").forEach((r) => { r.style.display = !q || r.dataset.name.includes(q) ? "" : "none"; r.nextSibling.classList.remove("show"); });
    $$(".lgroup").forEach((g) => { const any = $$(".litem", g).some((r) => r.style.display !== "none"); g.style.display = any ? "" : "none"; if (q) g.classList.add("open"); });
  });
  updateLayerCount();
}
function updateLayerCount() { const n = [...S.layers.keys()].length; $("#layerCount").textContent = n ? `${n} on` : `${S.catalog.length || ""}`; }
async function addLayer(id, params = {}) {
  if (!S.bbox) { toast("Choose an area first: search, draw a box or pick an example."); const cb = $("#cb_" + id); if (cb) cb.checked = false; return; }
  const cb = $("#cb_" + id); if (cb) cb.checked = true;
  const li = $("#li_" + id); if (li) li.classList.add("on");
  const meta = S.catalog.find((l) => l.id === id) || {};
  const entry = S.layers.get(id) || { opacity: 0.85, name: meta.name };
  S.layers.set(id, entry); updateLayerCount();
  renderLegend(id, { ...entry, loading: true, name: entry.name || meta.name, legend: entry.legend || meta.legend, window: null });
  try {
    const out = await api("/api/layer", req({ layer: id, params }));
    if (!S.layers.has(id)) return;
    if (entry.tile) map.removeLayer(entry.tile);
    entry.tile = L.tileLayer(out.url, { pane: "ee", opacity: entry.opacity, maxZoom: 20 }).addTo(map);
    Object.assign(entry, { legend: out.legend, name: out.name, window: out.window, scenes: out.scenes, params });
    renderLegend(id, entry);
  } catch (err) { renderLegend(id, { error: err.message, name: meta.name }); }
}
function addCustomLayer(spec) {
  const old = S.layers.get(spec.id); if (old && old.tile) map.removeLayer(old.tile);
  const entry = { opacity: 0.85, name: spec.name, legend: spec.legend, custom: true };
  entry.tile = L.tileLayer(spec.url, { pane: "ee", opacity: entry.opacity, maxZoom: 20 }).addTo(map);
  S.layers.set(spec.id, entry); renderLegend(spec.id, entry); updateLayerCount();
}
function removeLayer(id) {
  const e = S.layers.get(id); if (!e) return;
  if (e.tile) map.removeLayer(e.tile);
  S.layers.delete(id); const cb = $("#cb_" + id); if (cb) cb.checked = false;
  const li = $("#li_" + id); if (li) li.classList.remove("on");
  const el = $("#lg_" + id); if (el) el.remove();
  updateLayerCount();
}
function refreshLayers() { for (const [id, e] of [...S.layers]) { if (e.custom) removeLayer(id); else addLayer(id, e.params || {}); } }
function renderLegend(id, e) {
  let el = $("#lg_" + id);
  if (!el) { el = h("div", { class: "legend glass", id: "lg_" + id }); $("#legendStack").append(el); }
  const lg = e.legend || {};
  const placeholder = e.loading && !lg.type;
  el.className = "legend glass" + (placeholder ? " is-loading" : "");
  el.innerHTML = "";
  const head = h("div", { class: "lh" }, e.loading ? h("div", { class: "spinner sm" }) : null, h("span", { class: "nm" }, e.name || id),
    h("button", { class: "btn ghost icon", title: "Remove layer", onclick: () => removeLayer(id) }, icon("x")));
  el.append(head);
  if (e.error) { el.append(h("div", { class: "err" }, e.error)); return; }
  if (placeholder) { el.append(h("div", { class: "bar" }), h("div", { class: "meta" }, "Rendering in Earth Engine\u2026")); return; }
  if (lg.type === "gradient") {
    el.append(h("div", { class: "bar", style: { background: legendSwatch(lg) } }));
    el.append(h("div", { class: "lbl" }, h("span", {}, fmtNum(lg.min) + ""), h("span", {}, lg.labels && lg.labels.length ? lg.labels.join(" \u00b7 ") : ""), h("span", {}, `${fmtNum(lg.max)} ${lg.unit || ""}`.trim())));
  } else if (lg.type === "classes") {
    const c = h("div", { class: "cls" });
    for (const it of lg.items) c.append(h("div", {}, h("i", { style: { background: "#" + String(it.color).replace("#", "") } }), h("span", { title: it.label }, it.label)));
    el.append(c);
  } else if (lg.type === "rgb") el.append(h("div", { class: "meta" }, lg.text));
  if (e.loading) return;
  if (e.window) el.append(h("div", { class: "meta" }, `${e.scenes} scenes \u00b7 ${e.window[0]} \u2192 ${e.window[1]}`));
  el.append(h("div", { class: "op" }, h("span", {}, "Opacity"), h("input", { type: "range", min: 0, max: 1, step: 0.05, value: e.opacity, "aria-label": "Layer opacity", oninput: (ev) => { e.opacity = +ev.target.value; e.tile && e.tile.setOpacity(e.opacity); } })));
}
async function downloadLayer(id) {
  if (!S.bbox) return toast("Choose an area first.");
  toast("Preparing the GeoTIFF\u2026");
  try { const out = await api("/api/download", req({ layer: id })); window.open(out.url, "_blank"); }
  catch (e) { toast("Download failed: " + e.message, true); }
}

// ================================================================== inspector
map.on("click", async (e) => {
  if (S.mode === "label") return addLabel(e.latlng);
  if (S.mode === "similar") return addSimPoint(e.latlng);
  if (S.mode !== "normal" || !S.bbox || !S.ready) return;
  const b = S.bbox, { lat, lng } = e.latlng;
  if (lng < b[0] || lng > b[2] || lat < b[1] || lat > b[3]) return;
  const pop = L.popup({ maxWidth: 340, minWidth: 270 }).setLatLng(e.latlng).setContent('<div class="loading"><div class="spinner sm"></div>Reading every dataset at this spot\u2026</div>').openOn(map);
  try {
    const r = await api("/api/inspect", req({ lon: lng, lat }));
    const v = r.values;
    const f = (x, n = 3) => (x === null || x === undefined) ? null : (+x).toFixed(n);
    const kv = (k, val, u = "") => `<div class="kv"><span>${k}</span><b>${val === null || val === undefined ? "n/a" : esc(val)}${u && val !== null && val !== undefined ? `<small>${u}</small>` : ""}</b></div>`;
    let html = `<div class="insp"><div class="insp-head"><span>${fmtLat(lat)} ${fmtLon(lng)}</span><span>${v.elevation !== undefined ? f(v.elevation, 0) + " m" : ""}</span></div>`;
    html += `<div class="lc">${esc(v.landcover_name || "Unknown cover")}</div>`;
    html += `<h5>Spectral indices</h5>` + kv("NDVI greenness", f(v.NDVI)) + kv("EVI", f(v.EVI)) + kv("NDMI moisture", f(v.NDMI)) + kv("MNDWI water", f(v.MNDWI)) + kv("NDBI built-up", f(v.NDBI)) + kv("NBR burn", f(v.NBR));
    if (v.MNDWI > 0) html += kv("Chlorophyll-a", f(v.CHLA, 1), "mg/m\u00b3");
    html += `<h5>Carbon & forest</h5>` + kv("Biomass (GEDI)", f(v.biomass, 0), "t/ha") + kv("Soil carbon 0\u201330 cm", f(v.soil_carbon, 0), "t C/ha") + kv("Tree cover 2000", f(v.treecover2000, 0), "%") + kv("Forest lost in", v.lossyear || "not lost") + kv("Water history", f(v.water_occurrence, 0), "% of time") + kv("Slope", f(v.slope, 1), "\u00b0");
    html += `<h5>Sentinel-2 reflectance</h5>`;
    for (const k of ["B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8", "B8A", "B9", "B11", "B12"]) html += kv(k, f(v[k], 4));
    pop.setContent(html + "</div>");
  } catch (err) { pop.setContent('<div class="err">' + esc(err.message) + "</div>"); }
});

// ================================================================== report
function updateReportHead() {
  $("#rPlace").textContent = S.place ? S.place.name : (S.bbox ? "Custom area" : "Your area");
  const bits = [];
  if (S.bbox) bits.push(`${fmtArea(areaKm2(S.bbox))} km\u00b2`);
  if (S.start && S.end) bits.push(`${S.start} \u2192 ${S.end}`);
  $("#rMeta").textContent = bits.length ? bits.join("  \u00b7  ") : "Report";
}
function buildTabs() {
  const t = $("#tabs"); t.innerHTML = "";
  for (const [id, name, ic] of MODULES) {
    t.append(h("button", { class: "tab" + (id === S.tab ? " sel" : ""), id: "tab_" + id, onclick: () => showTab(id) }, icon(ic), name, h("span", { class: "st", id: "st_" + id })));
  }
}
function setTabState(id, st) { const el = $("#st_" + id); if (el) el.className = "st is-" + st; updateProgress(); }
function updateProgress() {
  const mods = MODULES.filter((m) => m[0] !== "ai").map((m) => S.results[m[0]]).filter(Boolean);
  const done = mods.filter((r) => !r.loading).length;
  $("#reportProgress").textContent = mods.length ? `${done}/${mods.length}` : "";
}
function showTab(id) {
  S.tab = id;
  $$("#tabs .tab").forEach((b) => b.classList.toggle("sel", b.id === "tab_" + id));
  const tabEl = $("#tab_" + id); if (tabEl) tabEl.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "smooth" });
  destroyCharts();
  const rep = $("#report"); rep.innerHTML = ""; rep.scrollTop = 0;
  if (id === "ai") return renderAI(rep);
  const r = S.results[id];
  if (!S.bbox) { rep.append(emptyState("Choose an area first", "Search for a place, draw a box on the map, or pick an example on the left.")); return; }
  if (!r) { rep.append(emptyState("Not analysed yet", "Press Analyze to run all ten reports for this area.", h("button", { class: "btn", onclick: () => $("#analyzeBtn").click() }, icon("sparkles"), "Analyze"))); return; }
  if (r.loading) { rep.append(skeleton(id)); return; }
  if (r.error) { rep.append(h("div", { class: "notice" }, icon("triangle-alert"), h("div", {}, r.error)), h("button", { class: "btn", onclick: () => runModule(id, true) }, icon("rotate-ccw"), "Try again")); return; }
  renderResult(rep, r, id);
}
function emptyState(title, text, action) { return h("div", { class: "empty-state" }, h("span", { class: "ring" }, icon("scan")), h("h3", {}, title), h("p", {}, text), action || null); }
function skeleton(id) {
  return h("div", { class: "pending" },
    h("div", { class: "loading" }, h("div", { class: "spinner" }), `Computing ${modName(id).toLowerCase()} from satellite data\u2026 usually 10\u201360 s`),
    h("div", { class: "skeleton" }, h("div", { class: "sk" }), h("div", { class: "sk w60" }), h("div", { class: "sk h" }), h("div", { class: "sk h" })));
}
function openRight() {
  const wasOpen = !$("#right").classList.contains("collapsed");
  $("#right").classList.remove("collapsed"); $("#openReport").hidden = true;
  if (!wasOpen) afterDrawer(() => {
    if (S.rect && !map.getBounds().contains(S.rect.getBounds())) map.flyToBounds(S.rect.getBounds(), { padding: [40, 40], duration: 0.6 });
  });
}
/** Run fn once the report drawer has finished sliding in (its margin reaches 0), with Leaflet resynced. */
function afterDrawer(fn) {
  const t0 = performance.now(), right = $("#right");
  const check = () => {
    const done = Math.abs(parseFloat(getComputedStyle(right).marginRight) || 0) < 0.5;
    if (!done && performance.now() - t0 < 2500) return setTimeout(check, 60);
    requestAnimationFrame(() => { map.invalidateSize({ pan: false }); fn(); });
  };
  setTimeout(check, 60);
}
function closeRight() { $("#right").classList.add("collapsed"); $("#openReport").hidden = !Object.keys(S.results).length; }
$("#toggleRight").onclick = closeRight;
$("#openReport").onclick = openRight;

async function runModule(id, refresh = false) {
  S.results[id] = { loading: true }; setTabState(id, "loading");
  if (S.tab === id) showTab(id);
  const key = JSON.stringify([S.bbox, S.start, S.end]);
  try {
    const out = await limited(() => api("/api/analyze/" + id, req({ refresh })));
    if (key !== JSON.stringify([S.bbox, S.start, S.end])) return;
    S.results[id] = out; setTabState(id, "done");
  } catch (e) {
    if (key !== JSON.stringify([S.bbox, S.start, S.end])) return;
    S.results[id] = { error: e.message }; setTabState(id, "err");
  }
  if (S.tab === id) showTab(id);
}
$("#analyzeBtn").onclick = () => {
  if (!S.bbox) return toast("Choose an area first.");
  if (!S.ready) return showStatusModal();
  openRight(); buildTabs(); S.tab = "overview";
  for (const [id] of MODULES) if (id !== "ai") runModule(id);
  setTabState("ai", "done");
  showTab("overview");
  if (!S.layers.has("true_color")) addLayer("true_color");
};

const HERO_PICK = { forest: /^Forest lost/i, atmosphere: /^NO/i, bands: null };
const STATUS_WORD = { good: ["Good", "circle-check"], warn: ["Watch", "triangle-alert"], bad: ["Alert", "octagon-alert"] };
function heroSeries(r) {
  const cands = [];
  for (const c of r.charts || []) {
    if (c.horizontal || !(c.kind === "line" || c.kind === "bar") || !c.labels || c.labels.length < 6) continue;
    const y0 = parseInt(String(c.labels[0]).slice(0, 4), 10);
    if (!(y0 > 1950 && y0 < 2100)) continue;
    const s = c.series[0]; if (!s || !s.data) continue;
    const data = s.data.filter((v) => v !== null && v !== undefined);
    if (data.length < 6) continue;
    const yearly = /^\d{4}$/.test(String(c.labels[0]));
    cands.push({ rank: (yearly ? 0 : 1e4) + data.length, data, color: snapColor(s.color), label: `${c.labels[0]}`.slice(0, 4) + "\u2013" + `${c.labels[c.labels.length - 1]}`.slice(0, 4) });
  }
  cands.sort((a, b) => a.rank - b.rank);
  const best = cands[0];
  if (best && best.data.length > 80) best.data = best.data.filter((_, i) => i % Math.ceil(best.data.length / 80) === 0);
  return best || null;
}
function metricTile(m, hero, spark) {
  const st = STATUS_WORD[m.status];
  const el = h("div", { class: "metric" + (hero ? " kpi" : "") },
    h("div", { class: "mh" }, h("div", { class: "l" }, m.label), st ? h("span", { class: "badge-st " + m.status }, icon(st[1]), st[0]) : null),
    h("div", { class: "v", html: esc(m.value ?? "n/a") + (m.unit ? "<small>" + esc(m.unit) + "</small>" : "") }),
    m.hint ? h("div", { class: "h" }, m.hint) : null);
  if (hero && spark) {
    const svg = svgEl("svg", { class: "spark", viewBox: "0 0 180 64", preserveAspectRatio: "none", role: "img", "aria-label": "Trend " + spark.label });
    el.append(svg); requestAnimationFrame(() => drawSpark(svg, spark.data, spark.color, { W: 180, H: 64 }));
  }
  return el;
}
function renderResult(root, r, id) {
  if (r.summary) root.append(h("p", { class: "lead" }, r.summary));
  if (id === "forest" && r.timeline) {
    root.append(h("div", { class: "lead-row" }, h("button", { class: "btn signal", onclick: () => startTimeline(r.timeline) }, icon("play"), `Play deforestation on the map, 2001\u2013${r.timeline.to}`)));
  }
  if (r.metrics && r.metrics.length) {
    const pick = id in HERO_PICK ? HERO_PICK[id] : null;
    let hi = pick ? r.metrics.findIndex((m) => pick.test(m.label)) : r.metrics.findIndex((m) => m.big);
    if (hi < 0 && !(id in HERO_PICK)) hi = 0;
    const g = h("div", { class: "metrics" });
    const order = hi >= 0 ? [r.metrics[hi], ...r.metrics.filter((_, i) => i !== hi)] : r.metrics;
    order.forEach((m, i) => g.append(metricTile(m, hi >= 0 && i === 0, hi >= 0 && i === 0 ? heroSeries(r) : null)));
    if ((order.length - (hi >= 0 ? 1 : 0)) % 2 === 1) g.append(h("div", { class: "metric" }));
    root.append(g);
  }
  if (r.insights && r.insights.length) {
    root.append(h("div", { class: "block-title" }, h("span", { class: "eyebrow" }, "Findings")));
    root.append(h("ul", { class: "insights" }, r.insights.map((t) => h("li", {}, t))));
  }
  for (const c of r.charts || []) root.append(chartCard(c));
  for (const t of r.tables || []) root.append(tableCard(t));
  const quick = QUICK_LAYERS[id];
  if (quick) {
    const row = h("div", { class: "quick" });
    for (const lid of quick) { const m = S.catalog.find((l) => l.id === lid); if (m) row.append(h("button", { class: "chip" + (S.layers.has(lid) ? " sel" : ""), onclick: (e) => { if (S.layers.has(lid)) { removeLayer(lid); e.currentTarget.classList.remove("sel"); } else { addLayer(lid); e.currentTarget.classList.add("sel"); } } }, m.name)); }
    root.append(h("div", { class: "card" }, h("div", { class: "card-head" }, h("div", { class: "ct" }, h("h4", {}, "Show on the map"), h("div", { class: "cs" }, "Toggle related layers"))), row));
  }
  if (r.sources) root.append(h("div", { class: "sources", html: `<b>DATA</b>${esc(r.sources.filter(Boolean).join("  \u00b7  "))}${r.seconds ? `  \u00b7  computed in ${r.seconds}s` : ""}` }));
}
const QUICK_LAYERS = {
  overview: ["true_color", "worldcover", "ndvi", "false_color"],
  vegetation: ["ndvi", "evi", "ndre", "ndmi", "dw_landcover", "npp"],
  carbon: ["carbon_density", "biomass", "soil_carbon", "canopy_height", "npp"],
  forest: ["forest_loss", "tree_cover", "forest_gain", "burned", "nbr", "fires"],
  water: ["chla", "tsi", "turbidity", "fai", "water_occurrence", "water_change", "ndwi"],
  atmosphere: ["no2", "ch4", "co", "so2", "aerosol"],
  climate: ["temperature", "rainfall", "lst"],
  terrain: ["elevation", "slope", "hillshade", "flood_prone"],
  people: ["population", "night_lights", "ndbi", "lst"],
  bands: ["band_B2", "band_B3", "band_B4", "band_B8", "band_B11", "band_B12", "band_thermal"],
};

// ================================================================== charts
Chart.defaults.color = INK3;
Chart.defaults.font.family = "'Geist Mono', ui-monospace, Consolas, monospace";
Chart.defaults.font.size = 10;
Chart.defaults.borderColor = GRID;
Chart.defaults.animation.duration = 700;
Chart.defaults.animation.easing = "easeOutQuart";
Chart.defaults.plugins.legend.display = false;
Object.assign(Chart.defaults.plugins.tooltip, {
  backgroundColor: "rgba(14,16,14,0.96)", borderColor: "rgba(242,240,234,0.14)", borderWidth: 1,
  padding: { x: 12, y: 10 }, cornerRadius: 10, caretSize: 0, caretPadding: 10,
  titleColor: INK2, titleFont: { family: "'Geist Mono', monospace", size: 10, weight: "500" }, titleMarginBottom: 8,
  bodyColor: INK, bodyFont: { family: "'Geist', system-ui, sans-serif", size: 12 }, bodySpacing: 6,
  usePointStyle: true, boxWidth: 7, boxHeight: 7, boxPadding: 6,
});
Chart.defaults.elements.line.borderWidth = 2;
Chart.defaults.elements.line.tension = 0.3;
Chart.defaults.elements.line.cubicInterpolationMode = "monotone";
Chart.defaults.elements.point.radius = 0;
Chart.defaults.elements.point.hoverRadius = 4.5;
Chart.defaults.elements.point.hoverBorderWidth = 2;
Chart.defaults.elements.point.hoverBorderColor = SURFACE;
Chart.defaults.elements.bar.borderRadius = 4;
Chart.defaults.elements.bar.borderSkipped = "start";

// Threshold lines (e.g. bloom risk, trophic classes): solid hairlines with quiet labels.
Chart.register({
  id: "refLines",
  afterDatasetsDraw(chart) {
    const lines = chart.options.plugins.refLines?.lines; if (!lines) return;
    const { ctx, chartArea, scales: { y } } = chart; if (!y) return;
    ctx.save();
    for (const l of lines) {
      const py = y.getPixelForValue(l.y); if (py < chartArea.top || py > chartArea.bottom) continue;
      ctx.strokeStyle = rgba(snapColor(l.color), 0.55); ctx.lineWidth = 1; ctx.setLineDash([]);
      ctx.beginPath(); ctx.moveTo(chartArea.left, py + 0.5); ctx.lineTo(chartArea.right, py + 0.5); ctx.stroke();
      ctx.fillStyle = INK3; ctx.font = "500 9.5px 'Geist Mono', monospace"; ctx.textAlign = "right";
      ctx.fillText(String(l.label || "").toUpperCase(), chartArea.right - 2, py - 4);
    }
    ctx.restore();
  },
});
// Crosshair: a vertical hairline at the hovered index.
Chart.register({
  id: "crosshair",
  afterDatasetsDraw(chart) {
    if (chart.config.type !== "line" && chart.config.type !== "bar") return;
    if (chart.options.indexAxis === "y") return;
    const act = chart.tooltip && chart.tooltip.getActiveElements && chart.tooltip.getActiveElements();
    if (!act || !act.length) return;
    const x = act[0].element.x, { top, bottom } = chart.chartArea, ctx = chart.ctx;
    ctx.save(); ctx.strokeStyle = "rgba(242,240,234,0.22)"; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(Math.round(x) + 0.5, top); ctx.lineTo(Math.round(x) + 0.5, bottom); ctx.stroke(); ctx.restore();
  },
});
// End label: the latest value of the main line, printed at its end.
Chart.register({
  id: "endLabel",
  afterDatasetsDraw(chart) {
    const o = chart.options.plugins.endLabel; if (!o || !o.on) return;
    const di = Math.max(0, o.index || 0);
    const meta = chart.getDatasetMeta(di); if (!meta || meta.hidden) return;
    const data = chart.data.datasets[di].data;
    let i = data.length - 1; while (i >= 0 && (data[i] === null || data[i] === undefined)) i--;
    if (i < 0 || !meta.data[i]) return;
    const { x, y } = meta.data[i], ctx = chart.ctx;
    ctx.save();
    ctx.fillStyle = chart.data.datasets[di].borderColor; ctx.strokeStyle = SURFACE; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(x, y, 3.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    ctx.fillStyle = INK; ctx.font = "500 10.5px 'Geist Mono', monospace"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(fmtTickNum(data[i]), x + 8, y);
    ctx.restore();
  },
});
function destroyCharts() { for (const c of S.charts) c.destroy(); S.charts = []; }

const isTimeLabels = (labels) => labels && labels.length > 1 && /^\d{4}(-\d{2})?(-\d{2})?$/.test(labels[0]) && +String(labels[0]).slice(0, 4) > 1950;
function tickLabel(l, n) {
  if (Array.isArray(l)) return l;
  const s = String(l);
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return n > 40 ? s.slice(0, 4) : `${MONTHS[+s.slice(5, 7) - 1]} ${s.slice(2, 4)}`;
  if (/^\d{4}-\d{2}$/.test(s)) return n > 30 ? s.slice(0, 4) : `${MONTHS[+s.slice(5, 7) - 1]} ${s.slice(2, 4)}`;
  if (s.includes("\n")) return s.split("\n");
  return s.length > 22 ? s.slice(0, 21) + "\u2026" : s;
}
function tooltipTitle(l) {
  const s = String(Array.isArray(l) ? l.join(" ") : l).replace("\n", " ");
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return new Date(s + "T00:00:00").toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  if (/^\d{4}-\d{2}$/.test(s)) return `${MONTHS[+s.slice(5, 7) - 1]} ${s.slice(0, 4)}`;
  return s;
}
/** Bars must start at zero; a series on a cropped axis is drawn as dots joined by a line instead. */
function seriesType(c, s) {
  const t = s.type || (c.kind === "bar" ? "bar" : "line");
  return t === "bar" && c.yMinAuto && !c.horizontal && !c.stacked ? "dots" : t;
}
/** The look of one series: palette-snapped hue, trends and context in ink. */
function seriesStyle(s, idx, nMain) {
  const name = String(s.name || "");
  if (s.dash || /trend|projection/i.test(name)) return { color: INK2, dash: true, role: "trend" };
  if (/average|baseline|normal|long-term/i.test(name) && nMain > 1) return { color: INK3, role: "context" };
  if (String(s.color || "").toLowerCase() === "#ffffff") return { color: INK, role: "main" };
  return { color: snapColor(s.color), role: "main" };
}
function areaGradient(color) {
  return (ctx) => {
    const { chart } = ctx; const a = chart.chartArea; if (!a) return rgba(color, 0.15);
    const g = chart.ctx.createLinearGradient(0, a.top, 0, a.bottom);
    g.addColorStop(0, rgba(color, 0.28)); g.addColorStop(1, rgba(color, 0)); return g;
  };
}
/** Chart.js configs for a server chart spec. Two y-scales become two stacked charts (no dual axes). */
function chartConfigs(c, print = false) {
  const kind = c.kind;
  const ink = print ? "#222" : INK, ink3 = print ? "#777" : INK3, grid = print ? "#e6e6e6" : GRID, surface = print ? "#fff" : SURFACE;
  const unit = c.y || "";
  const baseScales = (horizontal) => ({
    x: { grid: { display: !!horizontal, color: grid, drawTicks: false }, border: { display: !horizontal, color: print ? "#ccc" : "rgba(242,240,234,0.16)" }, ticks: { color: ink3, padding: 8, maxRotation: 0, autoSkip: true, maxTicksLimit: horizontal ? 6 : 8, callback: horizontal ? (v) => fmtTickNum(v) : function (v) { return tickLabel(this.getLabelForValue(v), (c.labels || []).length); } } },
    y: { grid: { display: !horizontal, color: grid, drawTicks: false }, border: { display: false }, ticks: { color: horizontal ? (print ? "#444" : INK2) : ink3, padding: 10, maxTicksLimit: 5, autoSkip: !horizontal, font: horizontal ? { family: "'Geist', system-ui, sans-serif", size: 11.5 } : undefined, callback: horizontal ? function (v) { return tickLabel(this.getLabelForValue(v), 0); } : (v) => fmtTickNum(v) } },
  });
  if (kind === "polarArea") {
    const s = c.series[0], col = snapColor((s.colors || [])[4] || s.color || "#d28e05");
    return [{ label: null, config: { type: "polarArea", data: { labels: c.labels, datasets: [{ data: s.data, backgroundColor: c.labels.map(() => rgba(col, 0.7)), hoverBackgroundColor: col, borderColor: surface, borderWidth: 2 }] },
      options: { maintainAspectRatio: false, plugins: { tooltip: { callbacks: { label: (ctx) => ` ${fmtNum(ctx.parsed.r)} ${s.name}` } } },
        scales: { r: { grid: { color: grid }, angleLines: { color: grid }, ticks: { display: false }, pointLabels: { display: true, color: ink3, font: { size: 10 } } } } } } }];
  }
  if (kind === "scatter") {
    const s = c.series[0], col = snapColor(s.color);
    const mx = Math.max(10, ...s.points.map((p) => Math.max(p.x, p.y)));
    const sc = baseScales(false);
    sc.x = { type: "linear", grid: { color: grid, drawTicks: false }, border: { display: false }, title: { display: true, text: c.x, color: ink3, font: { size: 10 } }, ticks: { color: ink3, padding: 8, maxTicksLimit: 6 } };
    sc.y.title = { display: true, text: c.y, color: ink3, font: { size: 10 } };
    return [{ label: null, config: { type: "scatter", data: { datasets: [
      { label: s.name, data: s.points, backgroundColor: rgba(col, 0.75), borderColor: surface, borderWidth: 1, pointRadius: 4, pointHoverRadius: 6 },
      { label: "1:1 line", type: "line", data: [{ x: 0, y: 0 }, { x: mx, y: mx }], borderColor: ink3, borderWidth: 1, borderDash: [4, 4], pointRadius: 0 }] },
      options: { maintainAspectRatio: false, scales: sc } } }];
  }
  const groups = [c.series.filter((s) => s.axis !== "y2"), c.series.filter((s) => s.axis === "y2")].filter((g) => g.length);
  const labels = (c.labels || []).map((l) => (typeof l === "string" && l.includes("\n") ? l.split("\n") : l));
  const nPts = labels.length;
  return groups.map((group, gi) => {
    const nMain = group.length;
    const datasets = group.map((s, i) => {
      const st = seriesStyle(s, i, nMain);
      const stype = seriesType(c, s), type = stype === "dots" ? "line" : stype;
      const ds = { label: s.name, data: s.data, type, borderColor: st.color, order: type === "line" ? 0 : 1, spanGaps: true };
      if (type === "bar") {
        Object.assign(ds, { backgroundColor: s.colors ? (c.horizontal ? s.colors : (print ? "#888" : INK2)) : st.color, borderWidth: 0, barPercentage: nPts > 30 ? 0.78 : 0.72, categoryPercentage: 0.92, hoverBackgroundColor: s.colors ? undefined : rgba(st.color, 0.8) });
        if (c.stacked) Object.assign(ds, { borderColor: surface, borderWidth: { top: 2 }, borderRadius: i === group.length - 1 ? 4 : 0, borderSkipped: "start" });
        if (c.horizontal && s.colors) ds.backgroundColor = s.colors;
      } else {
        const fill = st.role === "main" && (s.fill || (nMain === 1 && kind === "line"));
        Object.assign(ds, { borderWidth: s.thin ? 1.5 : 2, fill: fill ? "origin" : false, backgroundColor: fill ? areaGradient(st.color) : st.color, pointBackgroundColor: st.color, tension: nPts > 120 ? 0.15 : 0.3 });
        if (st.dash) Object.assign(ds, { borderDash: [5, 4], borderWidth: 1.5, pointHoverRadius: 0 });
        if (st.role === "context") ds.borderWidth = 1.5;
        if (stype === "dots") Object.assign(ds, { fill: false, backgroundColor: st.color, borderColor: rgba(st.color, 0.45), borderWidth: 1.5, tension: 0, cubicInterpolationMode: "default", pointRadius: 3.5, pointHoverRadius: 5.5, pointBorderColor: surface, pointBorderWidth: 1.5 });
      }
      ds._style = st;
      return ds;
    });
    const scales = baseScales(c.horizontal);
    scales.x.stacked = !!c.stacked; scales.y.stacked = !!c.stacked;
    scales.y.beginAtZero = !c.yMinAuto;
    if (c.horizontal) scales.x.beginAtZero = true;
    if (groups.length > 1) {
      // Small multiples share one time axis: same offset and the same y-gutter so plots line up.
      scales.x.offset = kind === "bar";
      scales.y.afterFit = (sc) => { sc.width = 48; };
    }
    const singleLine = kind === "line" && datasets.filter((d) => d._style.role === "main").length === 1 && !print;
    const titleUnit = gi === 1 ? (c.y2 || "") : unit;
    return {
      label: groups.length > 1 ? `${group.map((s) => s.name).join(", ")}` : null,
      config: {
        type: kind === "bar" ? "bar" : "line",
        data: { labels, datasets },
        options: {
          maintainAspectRatio: false, indexAxis: c.horizontal ? "y" : "x",
          interaction: { mode: c.horizontal ? "nearest" : "index", intersect: !!c.horizontal, axis: c.horizontal ? "y" : "x" },
          layout: { padding: { right: singleLine ? 34 : 4, top: 6 } },
          plugins: {
            refLines: { lines: c.refLines }, endLabel: { on: singleLine, index: datasets.findIndex((d) => d._style.role === "main") },
            tooltip: { callbacks: {
              title: (items) => (items.length ? tooltipTitle(items[0].label) : ""),
              label: (ctx) => ` ${ctx.dataset.label}  ${fmtNum(ctx.parsed[c.horizontal ? "x" : "y"], 3)}${titleUnit && !String(ctx.dataset.label).includes(titleUnit) ? " " + titleUnit : ""}`,
              labelColor: (ctx) => ({ borderColor: "transparent", backgroundColor: Array.isArray(ctx.dataset.backgroundColor) ? ctx.dataset.backgroundColor[ctx.dataIndex] : ctx.dataset.borderColor, borderRadius: 2 }),
            } },
          },
          scales,
        },
      },
    };
  });
}
function legendRow(c) {
  if (!c.series || c.series.length < 2 || c.kind === "doughnut" || c.kind === "polarArea") return null;
  const row = h("div", { class: "legend-row" });
  c.series.forEach((s, i) => {
    if (s.colors && !s.color) return;
    const st = seriesStyle(s, i, c.series.length);
    const type = seriesType(c, s) === "bar" ? "bar" : "line";
    row.append(h("span", {}, h("i", { class: st.dash ? "dash" : type === "line" ? "line" : "", style: st.dash ? { borderColor: st.color } : { background: st.color } }), s.name));
  });
  return row.children.length >= 2 ? row : null;
}
function chartSubtitle(c) {
  const bits = [];
  if (c.y) bits.push(c.y);
  if (isTimeLabels(c.labels)) bits.push(`${String(c.labels[0]).slice(0, 4)}\u2013${String(c.labels[c.labels.length - 1]).slice(0, 4)}`);
  else if (c.labels && c.kind !== "scatter") bits.push(`${c.labels.length} ${c.horizontal || c.kind === "doughnut" ? "classes" : "points"}`);
  return bits.join("  \u00b7  ");
}
function chartTable(c) {
  const tbl = h("table", { class: "data" });
  if (c.kind === "scatter") {
    const s = c.series[0];
    tbl.append(h("tr", {}, h("th", {}, c.x || "x"), h("th", {}, c.y || "y")));
    s.points.forEach((p) => tbl.append(h("tr", {}, h("td", {}, p.x), h("td", {}, p.y))));
  } else {
    tbl.append(h("tr", {}, h("th", {}, ""), c.series.map((s) => h("th", {}, s.name))));
    (c.labels || []).forEach((l, i) => tbl.append(h("tr", {}, h("td", {}, String(l).replace("\n", " ")), c.series.map((s) => h("td", {}, s.data && s.data[i] !== null && s.data[i] !== undefined ? fmtNum(s.data[i], 3) : "\u2013")))));
  }
  return h("div", { class: "tablewrap" }, tbl);
}
function chartCsv(c) {
  const rows = c.kind === "scatter" ? [[c.x || "x", c.y || "y"], ...c.series[0].points.map((p) => [p.x, p.y])]
    : [["label", ...c.series.map((s) => s.name)], ...(c.labels || []).map((l, i) => [String(l).replace("\n", " "), ...c.series.map((s) => (s.data ? s.data[i] ?? "" : ""))])];
  download((c.title || "chart").replace(/[^\w]+/g, "_").toLowerCase() + ".csv", rows.map((r) => r.map((x) => `"${String(x ?? "").replace(/"/g, "'")}"`).join(",")).join("\n"), "text/csv");
}
/** Part-to-whole as a segmented bar plus a ranked list (replaces doughnuts). */
function compositionView(c) {
  const s = c.series[0], total = s.data.reduce((a, b) => a + (+b || 0), 0) || 1;
  const items = c.labels.map((l, i) => ({ l, v: +s.data[i] || 0, col: (s.colors || [])[i] || PAL.blue })).filter((x) => x.v > 0).sort((a, b) => b.v - a.v);
  const bar = h("div", { class: "compbar" });
  items.forEach((it) => bar.append(h("i", { style: { flex: it.v + " 1 0", background: it.col }, title: `${it.l}: ${(100 * it.v / total).toFixed(1)}%` })));
  const list = h("div", { class: "complist" });
  items.forEach((it) => list.append(h("div", {}, h("i", { style: { background: it.col } }), h("span", { title: it.l }, it.l), h("b", {}, `${(100 * it.v / total).toFixed(1)}%`))));
  return h("div", {}, bar, list);
}
function chartCard(c) {
  const body = h("div", { class: "card-body" });
  let showingTable = false;
  const tools = h("div", { class: "card-tools" },
    h("button", { class: "btn ghost icon", title: "Show as table", onclick: (e) => { showingTable = !showingTable; e.currentTarget.innerHTML = ""; e.currentTarget.append(icon(showingTable ? "chart-line" : "table-2")); render(); } }, icon("table-2")),
    h("button", { class: "btn ghost icon", title: "Download data (CSV)", onclick: () => chartCsv(c) }, icon("download")));
  const card = h("div", { class: "card" },
    h("div", { class: "card-head" }, h("div", { class: "ct" }, h("h4", {}, c.title), h("div", { class: "cs" }, chartSubtitle(c))), tools),
    body);
  const render = () => {
    body.innerHTML = "";
    if (showingTable) { body.append(chartTable(c)); return; }
    if (c.kind === "doughnut") { body.append(compositionView(c)); return; }
    const cfgs = chartConfigs(c);
    const lg = cfgs.length === 1 ? legendRow(c) : null; if (lg) body.append(lg);
    const wrap = h("div", { class: cfgs.length > 1 ? "multiples" : "" });
    const many = c.labels && c.labels.length > 100;
    for (const { label, config } of cfgs) {
      const box = h("div", { class: "chartbox" + (cfgs.length > 1 ? " short" : many ? " tall" : "") + (c.horizontal && c.labels.length > 7 ? " tall" : "") });
      const cv = h("canvas", { role: "img", "aria-label": c.title });
      box.append(cv);
      wrap.append(cfgs.length > 1 ? h("div", { class: "mult" }, h("div", { class: "mult-l" }, label), box) : box);
      requestAnimationFrame(() => { try { S.charts.push(new Chart(cv, config)); } catch (e) { box.replaceWith(h("div", { class: "notice" }, icon("triangle-alert"), "Chart error: " + e.message)); } });
    }
    body.append(wrap);
    if (c.warmingStripes) {
      const vals = c.warmingStripes, mn = Math.min(...vals), mx = Math.max(...vals);
      const st = h("div", { class: "stripes", title: "Warming stripes: one stripe per year, blue = cooler, red = warmer" });
      vals.forEach((v, i) => st.append(h("i", { style: { background: stripeColor(v, mn, mx) }, title: `${c.labels[i]}: ${v} \u00b0C` })));
      body.append(st, h("div", { class: "stripes-cap" }, h("span", {}, c.labels[0]), h("span", {}, "Warming stripes"), h("span", {}, c.labels[c.labels.length - 1])));
    }
  };
  render();
  return card;
}
function tableCard(t) {
  const tbl = h("table", { class: "data" });
  tbl.append(h("tr", {}, t.columns.map((c) => h("th", {}, c))));
  for (const r of t.rows) tbl.append(h("tr", {}, r.map((v) => h("td", {}, v === null || v === undefined ? "\u2013" : String(v)))));
  return h("div", { class: "card" }, h("div", { class: "card-head" }, h("div", { class: "ct" }, h("h4", {}, t.title), h("div", { class: "cs" }, `${t.rows.length} rows`))), h("div", { class: "tablewrap" }, tbl));
}

// ================================================================== deforestation timeline
let tlTimer = null;
async function startTimeline(t) {
  $("#timeline").hidden = false;
  const sl = $("#tlSlider"); sl.min = t.from; sl.max = t.to; sl.value = t.from;
  if (!S.layers.has("tree_cover")) await addLayer("tree_cover");
  setTimelineYear(t.from);
  play();
}
async function setTimelineYear(y) { $("#tlYear").textContent = y; $("#tlSlider").value = y; await addLayer("forest_loss", { year: +y }); }
function setPlayIcon(name) { const b = $("#tlPlay"); b.innerHTML = ""; b.append(icon(name)); }
function play() {
  stopPlay(); setPlayIcon("pause");
  tlTimer = setInterval(async () => {
    const sl = $("#tlSlider"); const y = +sl.value + 1;
    if (y > +sl.max) { stopPlay(); return; }
    await setTimelineYear(y);
  }, 1300);
}
function stopPlay() { clearInterval(tlTimer); tlTimer = null; setPlayIcon("play"); }
$("#tlPlay").onclick = () => (tlTimer ? stopPlay() : play());
$("#tlSlider").oninput = (e) => { stopPlay(); setTimelineYear(e.target.value); };
$("#tlClose").onclick = () => { stopPlay(); $("#timeline").hidden = true; };

// ================================================================== AI lab
async function ensureYears() {
  if (S.embYears) return S.embYears;
  try { S.embYears = (await api("/api/ai/years", req())).years || []; } catch { S.embYears = []; }
  return S.embYears;
}
function yearSelect(years, def) {
  const s = h("select", {});
  for (const y of years) s.append(h("option", { value: y, selected: y === def ? "selected" : null }, y));
  return s;
}
function aiSection(key, num, ic, title, tag, desc, controls, onRun, runLabel = "Run") {
  const res = h("div", { class: "res", id: "res_" + key });
  const btn = h("button", { class: "btn on sm", onclick: async () => {
    if (!S.bbox) return toast("Choose an area first.");
    btn.disabled = true; res.innerHTML = ""; res.append(h("div", { class: "loading" }, h("div", { class: "spinner" }), "Training and mapping in Earth Engine\u2026 20\u201390 s"));
    try {
      const out = await onRun();
      S.aiResults[key] = out;
      if (out.layer) addCustomLayer(out.layer);
      if (out.layers) out.layers.slice().reverse().forEach(addCustomLayer);
      res.innerHTML = ""; renderAIResult(res, out);
    } catch (e) { res.innerHTML = ""; res.append(h("div", { class: "notice" }, icon("triangle-alert"), h("div", {}, e.message))); }
    btn.disabled = false;
  } }, icon("play"), runLabel);
  const sec = h("section", { class: "ai-sec" },
    h("header", {}, h("span", { class: "ring" }, icon(ic)), h("div", {}, h("h4", {}, title), h("span", { class: "tag" }, `${num} \u00b7 ${tag}`))),
    h("p", { class: "desc", html: desc }),
    h("div", { class: "ctrl" }, controls, h("span", { class: "grow" }), btn), res);
  if (S.aiResults[key]) renderAIResult(res, S.aiResults[key]);
  return sec;
}
function renderAIResult(res, out) {
  if (out.summary) res.append(h("p", { class: "lead" }, out.summary));
  if (out.zones) {
    const zl = h("div", { class: "zone-list" });
    for (const z of out.zones) zl.append(h("div", {}, h("i", { style: { background: "#" + String(z.color).replace("#", "") } }), h("div", {}, h("b", {}, `${z.id + 1}. ${z.name}`), h("span", { class: "zd" }, z.desc)), h("span", { class: "zp" }, `${z.pct}%`)));
    res.append(zl);
  }
  if (out.metrics) {
    const g = h("div", { class: "metrics" });
    out.metrics.forEach((m) => g.append(metricTile(m, false)));
    if (out.metrics.length % 2) g.append(h("div", { class: "metric" }));
    res.append(g);
  }
  for (const c of out.charts || []) res.append(chartCard(c));
  for (const t of out.tables || []) res.append(tableCard(t));
}
async function renderAI(root) {
  root.append(h("p", { class: "ai-intro", html: "Machine learning in Earth Engine: Google DeepMind\u2019s <b>AlphaEarth</b> embeddings (a 64-number AI fingerprint of every 10 m of land, per year), <b>random forests</b> trained on your labels or on NASA GEDI lidar, and Google\u2019s <b>Dynamic World</b> deep-learning land cover." }));
  if (!S.bbox) { root.append(emptyState("Choose an area first", "The AI tools work on the box you draw.")); return; }
  const wait = h("div", { class: "loading" }, h("div", { class: "spinner" }), "Checking which AI years are available\u2026");
  root.append(wait);
  const years = await ensureYears();
  wait.remove();
  if (S.tab !== "ai") return;
  const latest = years.length ? years[years.length - 1] : null;
  if (!years.length) root.append(h("div", { class: "notice info" }, icon("info"), h("div", {}, "AlphaEarth embeddings were not found for this area. The classifier and biomass tools still work.")));

  const k = h("input", { type: "range", min: 2, max: 12, value: 6, style: { width: "96px" }, "aria-label": "Number of zones" });
  const kl = h("span", { class: "val" }, "6"); k.oninput = () => (kl.textContent = k.value);
  const zy = yearSelect(years, latest);
  root.append(aiSection("zones", "01", "shapes", "AI land zones", "Unsupervised",
    "Groups every pixel by its satellite fingerprint into natural zones, with no training data, then describes each one.",
    [h("span", { class: "lbl" }, "Zones"), k, kl, h("span", { class: "lbl" }, "Year"), zy],
    () => api("/api/ai/zones", req({ k: +k.value, year: +zy.value }))));

  const thr = h("input", { type: "range", min: 0.7, max: 0.98, step: 0.01, value: 0.9, style: { width: "90px" }, "aria-label": "Strictness" });
  const tl = h("span", { class: "val" }, "0.90"); thr.oninput = () => (tl.textContent = (+thr.value).toFixed(2));
  const sy = yearSelect(years, latest);
  const pickBtn = h("button", { class: "btn sm", "data-mode-btn": "similar", onclick: () => setMode(S.mode === "similar" ? "normal" : "similar") }, icon("map-pin"), "Pick examples");
  const clr = h("button", { class: "btn ghost sm", onclick: clearSim }, "Clear");
  const cnt = h("span", { class: "val", id: "simCount" }, String(S.simPoints.length));
  root.append(aiSection("similar", "02", "scan-search", "Find places like this", "Similarity search",
    "Click example spots, such as a solar farm, an algae-covered bay or a palm plantation, and the AI highlights everything in your box that looks the same.",
    [pickBtn, clr, h("span", { class: "lbl" }, "Picked"), cnt, h("span", { class: "lbl" }, "Strictness"), thr, tl, sy],
    () => { setMode("normal"); return api("/api/ai/similar", req({ points: S.simPoints.map((p) => ({ lon: p.lng, lat: p.lat })), threshold: +thr.value, year: +sy.value })); }, "Find matches"));

  const ya = yearSelect(years, years[0]), yb = yearSelect(years, latest);
  root.append(aiSection("change", "03", "git-compare-arrows", "AI change detection", "What changed, and how",
    "Compares the AI fingerprints of two years to find <b>where</b> the land changed, then uses vegetation indices and Dynamic World to say <b>what kind</b> of change it was.",
    [h("span", { class: "lbl" }, "From"), ya, h("span", { class: "lbl" }, "to"), yb],
    () => api("/api/ai/change", req({ yearA: +ya.value, yearB: +yb.value }))));

  root.append(classifierSection());

  root.append(aiSection("biomass", "05", "trees", "AI carbon map", "Random-forest regression",
    "Trains a random forest on NASA GEDI space-lidar biomass using Sentinel-2, terrain and AI embeddings, then predicts a sharp <b>30 m biomass and carbon map</b> with accuracy statistics.",
    [], () => api("/api/ai/biomass", req()), "Build carbon map"));
}
function classifierSection() {
  const list = h("div", { class: "classes" });
  const drawList = () => {
    list.innerHTML = "";
    S.classes.forEach((c, i) => {
      const n = S.labels.filter((l) => l.cls === i).length;
      list.append(h("div", { class: "cl" + (i === S.activeClass ? " sel" : ""), onclick: (e) => { if (e.target.tagName === "INPUT") return; S.activeClass = i; drawList(); if (S.mode === "label") setMode("label"); } },
        h("input", { type: "color", value: c.color, "aria-label": "Class colour", oninput: (e) => { c.color = e.target.value; redrawLabels(); } }),
        h("input", { type: "text", value: c.name, "aria-label": "Class name", onchange: (e) => { c.name = e.target.value; } }),
        h("span", { class: "n" }, `${n} pts`),
        h("button", { class: "btn ghost icon sm", title: "Remove class", onclick: (e) => { e.stopPropagation(); S.labels = S.labels.filter((l) => l.cls !== i).map((l) => ({ ...l, cls: l.cls > i ? l.cls - 1 : l.cls })); S.classes.splice(i, 1); S.activeClass = 0; drawList(); redrawLabels(); } }, icon("x"))));
    });
  };
  S._drawClassList = drawList; drawList();
  const useEmb = h("input", { type: "checkbox", checked: true, id: "useEmb" });
  const fileIn = h("input", { type: "file", accept: ".csv", style: { display: "none" }, onchange: (e) => importCSV(e.target.files[0]) });
  const res = h("div", { class: "res", id: "res_classify" });
  const run = async (auto) => {
    if (!S.bbox) return toast("Choose an area first.");
    setMode("normal");
    res.innerHTML = ""; res.append(h("div", { class: "loading" }, h("div", { class: "spinner" }), "Training a random forest in Earth Engine\u2026"));
    try {
      const out = auto ? await api("/api/ai/autolandcover", req({ useEmbeddings: useEmb.checked }))
        : await api("/api/ai/classify", req({ points: S.labels.map((l) => ({ lon: l.lng, lat: l.lat, cls: l.cls })), classes: S.classes, useEmbeddings: useEmb.checked }));
      S.aiResults.classify = out; addCustomLayer(out.layer); res.innerHTML = ""; renderAIResult(res, out);
    } catch (e) { res.innerHTML = ""; res.append(h("div", { class: "notice" }, icon("triangle-alert"), h("div", {}, e.message))); }
  };
  if (S.aiResults.classify) renderAIResult(res, S.aiResults.classify);
  return h("section", { class: "ai-sec" },
    h("header", {}, h("span", { class: "ring" }, icon("brain")), h("div", {}, h("h4", {}, "Train your own classifier"), h("span", { class: "tag" }, "04 \u00b7 Collect Earth Online style"))),
    h("p", { class: "desc", html: "Label example points on the map, as in <b>Collect Earth Online</b>: pick a class, then click places that are that thing. A random forest learns from every band, index, terrain and AI embedding, maps the whole box and reports its accuracy. Points import and export as CEO-compatible CSV." }),
    list,
    h("div", { class: "ctrl" },
      h("button", { class: "btn sm", "data-mode-btn": "label", onclick: () => setMode(S.mode === "label" ? "normal" : "label") }, icon("pencil"), "Label on map"),
      h("button", { class: "btn ghost sm", onclick: () => { S.classes.push({ name: "New class", color: Object.values(PAL)[S.classes.length % 8] }); drawList(); } }, icon("plus"), "Class"),
      h("button", { class: "btn ghost sm", onclick: () => { S.labels = []; redrawLabels(); drawList(); } }, "Clear points")),
    h("div", { class: "ctrl" },
      h("button", { class: "btn ghost sm", onclick: () => fileIn.click() }, icon("upload"), "Import CSV"), fileIn,
      h("button", { class: "btn ghost sm", onclick: exportCSV }, icon("download"), "Export CSV"),
      h("label", { class: "check" }, useEmb, "Use AlphaEarth embeddings")),
    h("div", { class: "ctrl" },
      h("button", { class: "btn on sm", onclick: () => run(false) }, icon("play"), "Train on my labels"),
      h("button", { class: "btn sm", onclick: () => run(true) }, icon("zap"), "Auto-train, no labels")),
    res);
}
function addLabel(ll) {
  if (!S.classes.length) return;
  S.labels.push({ lat: ll.lat, lng: ll.lng, cls: S.activeClass });
  redrawLabels(); S._drawClassList && S._drawClassList();
}
function redrawLabels() {
  if (S.labelLayer) map.removeLayer(S.labelLayer);
  S.labelLayer = L.layerGroup(S.labels.map((l, i) => L.circleMarker([l.lat, l.lng], { radius: 5.5, color: SURFACE, weight: 2, fillColor: (S.classes[l.cls] || {}).color || INK, fillOpacity: 1 })
    .bindTooltip((S.classes[l.cls] || {}).name || "").on("contextmenu", () => { S.labels.splice(i, 1); redrawLabels(); S._drawClassList && S._drawClassList(); }))).addTo(map);
}
function addSimPoint(ll) {
  S.simPoints.push(ll);
  if (S.simLayer) map.removeLayer(S.simLayer);
  S.simLayer = L.layerGroup(S.simPoints.map((p) => L.circleMarker(p, { radius: 6, color: SURFACE, weight: 2, fillColor: SIGNAL, fillOpacity: 1 }))).addTo(map);
  const c = $("#simCount"); if (c) c.textContent = String(S.simPoints.length);
}
function clearSim() { S.simPoints = []; if (S.simLayer) map.removeLayer(S.simLayer); const c = $("#simCount"); if (c) c.textContent = "0"; }
function exportCSV() {
  if (!S.labels.length) return toast("No points to export yet.");
  const rows = ["LON,LAT,PLOTID,CLASS"].concat(S.labels.map((l, i) => `${l.lng.toFixed(6)},${l.lat.toFixed(6)},${i + 1},"${S.classes[l.cls].name.replace(/"/g, "'")}"`));
  download("earth_analyzer_labels.csv", rows.join("\n"), "text/csv");
}
function importCSV(file) {
  if (!file) return;
  const rd = new FileReader();
  rd.onload = () => {
    const lines = rd.result.split(/\r?\n/).filter((l) => l.trim());
    const split = (l) => l.match(/("([^"]*)"|[^,]*)(,|$)/g).map((x) => x.replace(/,$/, "").replace(/^"|"$/g, "").trim());
    const head = split(lines[0]).map((x) => x.toLowerCase());
    const find = (names) => head.findIndex((c) => names.some((n) => c === n || c.includes(n)));
    const lo = find(["lon", "longitude", "center_lon", "x"]), la = find(["lat", "latitude", "center_lat", "y"]);
    let lb = find(["class", "label", "landcover", "land cover", "category", "answer", "value"]);
    if (lo < 0 || la < 0) return toast("The CSV needs longitude and latitude columns.", true);
    if (lb < 0) lb = head.length - 1;
    let added = 0;
    for (const line of lines.slice(1)) {
      const c = split(line); const lon = +c[lo], lat = +c[la], name = c[lb];
      if (!isFinite(lon) || !isFinite(lat) || !name) continue;
      let idx = S.classes.findIndex((k) => k.name.toLowerCase() === name.toLowerCase());
      if (idx < 0) { S.classes.push({ name, color: Object.values(PAL)[S.classes.length % 8] }); idx = S.classes.length - 1; }
      S.labels.push({ lng: lon, lat, cls: idx }); added++;
    }
    redrawLabels(); S._drawClassList && S._drawClassList(); toast(`Imported ${added} labelled points.`);
  };
  rd.readAsText(file);
}

// ================================================================== export
function download(name, text, type) {
  const a = h("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name }); document.body.append(a); a.click(); a.remove();
}
$("#dataBtn").onclick = () => {
  if (!Object.keys(S.results).length) return toast("Run an analysis first.");
  download("earth_analyzer_results.json", JSON.stringify({ bbox: S.bbox, place: S.place, start: S.start, end: S.end, results: S.results, ai: S.aiResults }, null, 2), "application/json");
  const rows = [["module", "metric", "value", "unit", "note"]];
  for (const [mod, r] of Object.entries(S.results)) for (const m of (r.metrics || [])) rows.push([mod, m.label, m.value, m.unit, m.hint || ""]);
  download("earth_analyzer_metrics.csv", rows.map((r) => r.map((x) => `"${String(x ?? "").replace(/"/g, "'")}"`).join(",")).join("\n"), "text/csv");
};
$("#exportBtn").onclick = async () => {
  if (!Object.keys(S.results).length) return toast("Run an analysis first.");
  const w = window.open("", "_blank");
  const place = esc(S.place ? S.place.name : "Custom area");
  let html = `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${place} \u00b7 Earth Analyzer report</title>
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Geist:wght@300..600&family=Geist+Mono:wght@400..500&display=swap">
  <style>body{font:14px/1.55 Geist,system-ui,sans-serif;max-width:860px;margin:48px auto;color:#141414;padding:0 28px}
  .eb{font:500 10px/1 'Geist Mono',monospace;letter-spacing:.16em;text-transform:uppercase;color:#888}
  h1{font-weight:300;font-size:44px;letter-spacing:-.04em;margin:10px 0 6px}h2{font-weight:500;font-size:22px;letter-spacing:-.02em;margin:44px 0 10px;padding-top:18px;border-top:1px solid #e4e4e4}
  .meta{font:12px 'Geist Mono',monospace;color:#666}.lead{font-size:16px;color:#222}
  .m{display:grid;grid-template-columns:repeat(3,1fr);gap:1px;background:#e8e8e8;border:1px solid #e8e8e8;border-radius:12px;overflow:hidden;margin:14px 0}
  .m div{background:#fff;padding:12px 14px}.m small{display:block;font:500 9.5px 'Geist Mono',monospace;letter-spacing:.1em;text-transform:uppercase;color:#888}.m b{display:block;font-weight:400;font-size:20px;letter-spacing:-.02em;margin:6px 0 2px}.m i{font-style:normal;font-size:11.5px;color:#777}
  h4{font-weight:500;margin:22px 0 6px}img{max-width:100%;border:1px solid #eee;border-radius:8px}ol li{margin:5px 0;color:#333}.src{font:10.5px 'Geist Mono',monospace;color:#888}
  .cb{display:flex;height:12px;border-radius:4px;overflow:hidden;gap:2px;margin:8px 0}</style></head><body>`;
  html += `<div class="eb">Earth Analyzer report</div><h1>${place}</h1><div class="meta">${S.bbox.map((x) => x.toFixed(4)).join(", ")} (W, S, E, N) \u00b7 ${fmtArea(areaKm2(S.bbox))} km\u00b2 \u00b7 ${S.start} \u2192 ${S.end} \u00b7 generated ${new Date().toLocaleString()}</div>`;
  for (const [id, name] of MODULES) {
    const r = S.results[id]; if (!r || r.loading || r.error) continue;
    html += `<h2>${name}</h2>` + (r.summary ? `<p class="lead">${esc(r.summary)}</p>` : "");
    html += '<div class="m">' + (r.metrics || []).map((m) => `<div><small>${esc(m.label)}</small><b>${esc(m.value)} <small style="display:inline">${esc(m.unit || "")}</small></b><i>${esc(m.hint || "")}</i></div>`).join("") + "</div>";
    html += "<ol>" + (r.insights || []).map((t) => `<li>${esc(t)}</li>`).join("") + "</ol>";
    for (const c of r.charts || []) {
      if (c.kind === "doughnut") {
        const s = c.series[0], tot = s.data.reduce((a, b) => a + (+b || 0), 0) || 1;
        html += `<h4>${esc(c.title)}</h4><div class="cb">${c.labels.map((l, i) => `<span style="flex:${+s.data[i] || 0} 1 0;background:${(s.colors || [])[i]}"></span>`).join("")}</div><div class="meta">${c.labels.map((l, i) => `${esc(l)} ${(100 * (+s.data[i] || 0) / tot).toFixed(1)}%`).join(" \u00b7 ")}</div>`;
        continue;
      }
      const imgs = await chartImages(c);
      if (imgs.length) html += `<h4>${esc(c.title)}</h4>` + imgs.map((u) => `<img src="${u}">`).join("");
    }
    html += `<p class="src">Data: ${esc((r.sources || []).filter(Boolean).join(" \u00b7 "))}</p>`;
  }
  for (const [k, r] of Object.entries(S.aiResults)) { if (r && r.summary) html += `<h2>AI \u00b7 ${esc(k)}</h2><p class="lead">${esc(r.summary)}</p>`; }
  html += `<script>document.fonts.ready.then(()=>setTimeout(()=>print(),400))<\/script></body></html>`;
  w.document.write(html); w.document.close();
};
async function chartImages(c) {
  const out = [];
  for (const { config } of chartConfigs(c, true)) {
    const cv = h("canvas", { width: 1600, height: 560 }); cv.style.cssText = "position:fixed;left:-9999px;width:800px;height:280px"; document.body.append(cv);
    Object.assign(config.options, { animation: false, responsive: false, devicePixelRatio: 2 });
    config.options.plugins = { ...(config.options.plugins || {}), endLabel: { on: false } };
    if (config.data.datasets) for (const d of config.data.datasets) if (typeof d.backgroundColor === "function") d.backgroundColor = rgba(d.borderColor, 0.12);
    try { const ch = new Chart(cv, config); out.push(ch.toBase64Image("image/png", 1)); ch.destroy(); } catch { /* skip */ }
    cv.remove();
  }
  return out;
}

// ================================================================== status, modals, toasts
function toast(msg, bad) {
  const t = h("div", { class: "toast" + (bad ? " bad" : "") }, icon(bad ? "circle-alert" : "circle-check"), h("span", {}, msg));
  $("#toasts").append(t);
  setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 320); }, 4200);
}
function modal(content, actions = []) {
  const m = $("#modal"); m.innerHTML = "";
  if (typeof content === "string") m.innerHTML = content; else m.append(content);
  const act = h("div", { class: "act" });
  for (const [label, fn, cls] of actions) act.append(h("button", { class: cls === "primary" ? "btn-liquid" : "btn", onclick: fn }, label));
  m.append(act); $("#overlay").hidden = false;
}
const closeModal = () => { $("#overlay").hidden = true; };
let statusTimer = null, lastStatus = null;
function setStatusUI(s) {
  const pub = !!s.public, ok = s.status === "ready", wait = s.status === "starting" || s.status === "logging_in";
  const label = ok ? (pub ? "Live on Earth Engine" : "Earth Engine connected") : s.status === "logging_in" ? "Waiting for sign-in" : s.status === "starting" ? "Connecting" : s.status === "offline" ? (pub ? "Can\u2019t reach server" : "Server offline") : s.status === "unavailable" ? "Temporarily offline" : s.status === "needs_login" ? "Sign-in needed" : "Setup needed";
  $$("[data-status]").forEach((el) => {
    el.className = "status " + (ok ? "ok" : wait ? "wait" : "err");
    el.querySelector("span").textContent = label;
    el.title = (s.project ? "Google Cloud project: " + s.project + ". " : "") + (s.message || "");
    el.onclick = () => showStatusModal();
  });
  const note = $("#footNote");
  if (note && pub) note.textContent = "Free public version, running on Google Earth Engine. No account needed. Estimates are screening-grade; see the notes in each report.";
  const hc = $("#heroConnect");
  hc.innerHTML = "";
  if (ok) { hc.hidden = true; return; }
  hc.hidden = false;
  if (wait || pub) hc.append(h("span", { class: "status wait" }, h("i", { class: "dot" }), h("span", {}, label)));
  else if (s.status === "needs_login") hc.append(h("button", { class: "btn", onclick: googleSignIn }, icon("log-in"), "Connect Google Earth Engine"), h("span", {}, "One-time sign-in, saved on this computer."));
  else hc.append(h("button", { class: "btn", onclick: () => showStatusModal() }, icon("settings-2"), "Finish Earth Engine setup"), h("span", {}, s.status === "offline" ? "The local server isn\u2019t running." : "One step left on Google\u2019s side."));
}
async function pollStatus() {
  let s;
  try { s = await api("/api/status", null, "GET"); S.isPublic = !!s.public; }
  catch { s = S.isPublic ? { status: "offline", public: true, message: "Can\u2019t reach Earth Analyzer right now. Check your internet connection; this page keeps retrying." } : { status: "offline", message: "The Earth Analyzer server isn\u2019t running. Start it with \u201cStart Earth Analyzer\u201d." }; }
  S.status = s; S.ready = s.status === "ready";
  setStatusUI(s);
  if (s.status !== lastStatus) {
    const inApp = !document.body.classList.contains("on-landing");
    if (inApp && (s.status === "needs_login" || s.status === "project_error" || s.status === "offline" || s.status === "unavailable")) showStatusModal(s);
    if (s.status === "ready") {
      if (lastStatus && lastStatus !== "starting") { closeModal(); toast("Connected to Google Earth Engine"); }
      if (window.__hero && window.__hero.retryEarth) window.__hero.retryEarth();
    }
    lastStatus = s.status;
  }
  clearTimeout(statusTimer);
  if (s.status === "project_error") statusTimer = setTimeout(() => api("/api/retry").catch(() => {}).finally(pollStatus), 15000);
  else statusTimer = setTimeout(pollStatus, S.ready ? 30000 : s.public || S.isPublic ? 8000 : 2000);
  return s;
}
async function showStatusModal(s) {
  if (!s || !s.status) { try { s = await api("/api/status", null, "GET"); } catch { s = { status: "offline" }; } }
  const ring = (ic) => h("span", { class: "ring" }, icon(ic));
  if (s.public) {
    if (s.status === "ready") return showAbout(s);
    return modal(h("div", {}, ring(s.status === "starting" ? "satellite-dish" : "cloud-off"), h("h2", {}, s.status === "starting" ? "Connecting to Earth Engine" : "Temporarily offline"),
      h("p", {}, s.message || ""), h("div", { class: "loading" }, h("div", { class: "spinner sm" }), "Checking again automatically\u2026")), [["OK", closeModal, "primary"]]);
  }
  if (s.status === "ready") {
    return modal(h("div", {}, ring("satellite-dish"), h("h2", {}, "Connected"), h("p", { html: `Earth Analyzer is using Google Cloud project <b>${esc(s.project)}</b>.` }),
      h("label", { class: "field" }, "Project ID", h("input", { id: "projIn", value: s.project || "" }))),
      [["Use a different account", googleSignIn], ["Save project", saveProject], ["Done", closeModal, "primary"]]);
  }
  if (s.status === "needs_login" || s.status === "logging_in") {
    return modal(h("div", {}, ring("log-in"), h("h2", {}, "Connect Google Earth Engine"), h("p", {}, s.message || "Sign in once with the Google account you registered for Earth Engine."),
      h("ol", { class: "msteps", html: `<li><div>Press <b>Sign in with Google</b>. This page switches to Google\u2019s sign-in.</div></li><li><div>Choose your Earth Engine account. If Google shows a warning, click <b>Continue</b>, tick the boxes and <b>Allow</b>.</div></li><li><div>Google sends you straight back here and the app connects.</div></li>` }),
      h("p", { class: "dim", html: `Project <b>${esc(s.project)}</b>. Your sign-in is saved on this computer only.` })),
      [["Sign in with Google", googleSignIn, "primary"]]);
  }
  if (s.status === "project_error") {
    const acts = [];
    acts.push(["Sign in again", googleSignIn], ["Save & retry", saveProject], ["Retry now", () => api("/api/retry").then(() => { lastStatus = null; pollStatus(); })]);
    if (s.link) acts.push(["Open Google\u2019s setup page", () => window.open(s.link, "_blank"), "primary"]);
    return modal(h("div", {}, ring("settings-2"), h("h2", {}, "One more step on Google\u2019s side"),
      h("p", { html: esc(s.message).replace(/(https:\/\/\S+)/g, '<a href="$1" target="_blank">$1</a>') }),
      h("div", { class: "loading" }, h("div", { class: "spinner sm" }), "Checking again every 15 seconds\u2026"),
      h("label", { class: "field" }, "Google Cloud project ID", h("input", { id: "projIn", value: s.project || "" })),
      h("details", {}, h("summary", {}, "Technical details"), h("pre", {}, s.detail || ""))), acts);
  }
  modal(h("div", {}, ring("server-off"), h("h2", {}, "Server offline"), h("p", {}, s.message || "The app server isn\u2019t reachable.")), [["Retry", () => { closeModal(); pollStatus(); }, "primary"]]);
}
function showAbout(s) {
  const L = s.limits || {}, n = (x) => Number(x || 0).toLocaleString();
  modal(h("div", {}, h("span", { class: "ring" }, icon("globe")), h("h2", {}, "Free public version"),
    h("p", {}, "Every analysis runs on Google Earth Engine for you, so you don\u2019t need an account or any setup. A few fair-use limits keep it free for everyone:"),
    h("ul", { class: "about-list" },
      h("li", {}, icon("gauge"), h("span", { html: `About <b>${n(L.reportsPerHour)}</b> new full report${L.reportsPerHour === 1 ? "" : "s"} an hour per visitor. You have about <b>${n(L.reportsLeft)}</b> left this hour.` })),
      h("li", {}, icon("square-dashed"), h("span", { html: `Boxes up to <b>${n(L.maxAreaKm2)} km\u00b2</b> and periods up to <b>${n(L.maxPeriodYears)} years</b>.` })),
      h("li", {}, icon("zap"), h("span", {}, "Places someone already analyzed open instantly and don\u2019t count."))),
    h("p", { class: "dim" }, "Data from Copernicus Sentinel, NASA, USGS, ESA, Google and others, through Google Earth Engine. Estimates are screening-grade, not official measurements.")),
    [["Got it", closeModal, "primary"]]);
}
async function googleSignIn() {
  try { const { url } = await api("/api/login"); location.href = url; }
  catch (e) { toast("Could not start sign-in: " + e.message, true); }
}
async function saveProject() {
  const v = $("#projIn").value.trim(); if (!v) return;
  try { await api("/api/project", { project: v }); } catch (e) { toast(e.message, true); }
  closeModal(); lastStatus = null; pollStatus();
}
function showHelp() {
  modal(h("div", {}, h("span", { class: "ring" }, icon("compass")), h("h2", {}, "How it works"),
    h("ol", { class: "msteps", html:
      "<li><div><b>Find a place.</b> Search, type a coordinate, or pick an example such as <i>Lake Erie algae</i>.</div></li>" +
      "<li><div><b>Draw a box</b> around exactly the land you care about.</div></li>" +
      "<li><div><b>Pick dates, then Analyze.</b> Ten reports fill in on the right: vegetation, carbon and CO\u2082, deforestation, water quality, air, climate, terrain, people and every band.</div></li>" +
      "<li><div><b>Colour the map</b> with any of the 65 layers. Click inside your box to read every value at that spot.</div></li>" +
      "<li><div><b>AI Lab</b> builds land zones, look-alike searches, change maps, your own classifier and a 30 m carbon map.</div></li>" }),
    h("p", { class: "dim" }, "Keyboard: / to search, Esc to cancel drawing.")), [["Got it", closeModal, "primary"]]);
}
$("#helpBtn").onclick = showHelp;
$("#drawBtn").onclick = () => setMode(S.mode === "draw" ? "normal" : "draw");
$("#viewBtn").onclick = () => { const b = map.getBounds(); setBBox([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], false, null); };
$("#overlay").addEventListener("click", (e) => { if (e.target.id === "overlay" && S.ready) closeModal(); });

// ================================================================== init
buildLanding(); buildBasemaps(); buildExamples(); buildDates(); buildTabs();
pollStatus().then(() => loadCatalog().catch((e) => toast("Could not load the layer list: " + e.message, true)));
