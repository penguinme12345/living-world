// Living World debug viewer v0. Fetches and draws; all logic that matters lives in Python.
// Data: /api/status (polled), /api/map (once), /api/state, /api/events, /api/provinces/<id>.
"use strict";

const NO_PROVINCE = 65535;
const FEED_KEEP = 3000;
const FEED_SHOW = 400;
const GOLDEN = 0.6180339887498949;

const TERRAIN_RGB = {
  sea: [43, 74, 107], lake: [72, 112, 152], plains: [168, 186, 112], forest: [72, 118, 72],
  hills: [158, 146, 102], mountains: [128, 120, 116], marsh: [96, 128, 110],
  saltflat: [218, 212, 188], steppe: [192, 182, 124],
};
const UNKNOWN_TERRAIN = [150, 150, 150];
const UNOWNED = [154, 154, 154];

const S = {
  map: null, ids: null, terrain: null, water: null, rivers: null, provinces: new Map(),
  owner: null, dev: null, realms: new Map(), stateTurn: -1, lastStateFetch: 0,
  status: null, lastEventId: 0, feed: [], mode: "owner", selected: null, scale: 4,
};

const $ = (id) => document.getElementById(id);

// ---- helpers ---------------------------------------------------------------------------------

async function api(path, options) {
  const res = await fetch(path, options);
  let body = null;
  try { body = await res.json(); } catch (_) { body = null; }
  if (!res.ok) {
    const msg = body && body.error ? body.error.message : res.status + " " + res.statusText;
    throw new Error(msg);
  }
  return body;
}

function post(action, body) {
  return api("/api/run/" + action, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
}

function showError(err) {
  const box = $("error");
  if (!err) { box.hidden = true; return; }
  box.textContent = String(err.message || err);
  box.hidden = false;
}

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}

function decodeRaster(r) {
  const bin = atob(r.data);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  if (r.dtype === "u16") {
    const out = new Uint16Array(r.width * r.height);
    for (let i = 0; i < out.length; i++) out[i] = bytes[2 * i] | (bytes[2 * i + 1] << 8);
    return out;
  }
  return bytes;
}

function hslToRgb(h, s, l) {
  const k = (n) => (n + h * 12) % 12;
  const a = s * Math.min(l, 1 - l);
  const f = (n) => l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)));
  return [Math.round(f(0) * 255), Math.round(f(8) * 255), Math.round(f(4) * 255)];
}

// Same rule for every viewer: colour comes from the realm id, never from the contract.
function realmRgb(id) {
  const h = (((id * GOLDEN) % 1) + 1) % 1;
  return hslToRgb(h, 0.55, 0.55);
}

function devRgb(d) {
  const t = Math.max(0, Math.min(1, (d - 1) / 9));
  return [Math.round(40 + 200 * t), Math.round(50 + 150 * t), Math.round(90 - 40 * t)];
}

const css = (rgb) => "rgb(" + rgb.join(",") + ")";
const shade = (rgb, f) => rgb.map((c) => Math.max(0, Math.min(255, Math.round(c * f))));

function dateText(d) { return d ? "Year " + d.year + ", month " + d.month : "-"; }
function shortDate(d) { return d ? "Y" + d.year + " M" + String(d.month).padStart(2, "0") : ""; }

function provinceName(id) {
  const p = S.provinces.get(id);
  return p ? p.name : "province #" + id;
}

function refText(ref) {
  if (!ref) return "-";
  if (ref.kind === "province") return provinceName(ref.id);
  if (ref.kind === "realm" && S.realms.has(ref.id)) return S.realms.get(ref.id).name;
  return ref.kind + " #" + ref.id;
}

// ---- map -------------------------------------------------------------------------------------

function baseColor(i) {
  const m = S.map;
  const water = S.water[i];
  const legend = m.terrain_legend[S.terrain[i]];
  if (water === 1) return TERRAIN_RGB.sea;
  if (water === 2) return TERRAIN_RGB.lake;
  const pid = S.ids[i];
  if (S.mode === "terrain" || pid === NO_PROVINCE) {
    let rgb = TERRAIN_RGB[legend] || UNKNOWN_TERRAIN;
    if (S.mode === "terrain" && S.rivers[i]) rgb = [80, 130, 190];
    return pid === NO_PROVINCE ? shade(rgb, 0.7) : rgb;
  }
  if (S.mode === "development") return S.dev && S.dev[pid] > 0 ? devRgb(S.dev[pid]) : UNOWNED;
  const owner = S.owner ? S.owner[pid] : -1;
  return owner >= 0 ? realmRgb(owner) : UNOWNED;
}

function ownerAt(pid) {
  return pid === NO_PROVINCE || !S.owner ? -2 : S.owner[pid];
}

function renderMap() {
  if (!S.map) return;
  const { width: w, height: h } = S.map;
  const sc = S.scale;
  const canvas = $("map");
  canvas.width = w * sc;
  canvas.height = h * sc;
  const ctx = canvas.getContext("2d");
  const img = ctx.createImageData(w * sc, h * sc);
  const px = img.data;
  const cellRgb = new Array(w * h);
  for (let i = 0; i < w * h; i++) {
    let rgb = baseColor(i);
    if (S.selected !== null && S.ids[i] === S.selected) rgb = shade(rgb, 1.3);
    cellRgb[i] = rgb;
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x;
      const pid = S.ids[i];
      const rgb = cellRgb[i];
      const leftDiff = x > 0 && S.ids[i - 1] !== pid;
      const upDiff = y > 0 && S.ids[i - w] !== pid;
      const leftRealm = leftDiff && ownerAt(S.ids[i - 1]) !== ownerAt(pid);
      const upRealm = upDiff && ownerAt(S.ids[i - w]) !== ownerAt(pid);
      for (let dy = 0; dy < sc; dy++) {
        for (let dx = 0; dx < sc; dx++) {
          let c = rgb;
          if ((dx === 0 && leftRealm) || (dy === 0 && upRealm)) c = [24, 24, 28];
          else if ((dx === 0 && leftDiff) || (dy === 0 && upDiff)) c = shade(rgb, 0.72);
          const o = ((y * sc + dy) * w * sc + (x * sc + dx)) * 4;
          px[o] = c[0]; px[o + 1] = c[1]; px[o + 2] = c[2]; px[o + 3] = 255;
        }
      }
    }
  }
  ctx.putImageData(img, 0, 0);
}

function cellAt(evt) {
  const canvas = $("map");
  const rect = canvas.getBoundingClientRect();
  const x = Math.floor(((evt.clientX - rect.left) / rect.width) * S.map.width);
  const y = Math.floor(((evt.clientY - rect.top) / rect.height) * S.map.height);
  if (x < 0 || y < 0 || x >= S.map.width || y >= S.map.height) return null;
  const pid = S.ids[y * S.map.width + x];
  return pid === NO_PROVINCE ? null : pid;
}

function renderRealms() {
  const box = $("realms");
  box.replaceChildren();
  const realms = [...S.realms.values()].sort((a, b) => b.province_count - a.province_count);
  for (const r of realms) {
    const item = el("span", null, "realm");
    const sw = el("span", null, "swatch");
    sw.style.background = css(realmRgb(r.id));
    item.append(sw, el("span", r.name + " (" + r.province_count + ")"));
    box.append(item);
  }
}

// ---- data loading ----------------------------------------------------------------------------

async function loadMap() {
  const m = await api("/api/map");
  S.map = m;
  S.ids = decodeRaster(m.province_ids);
  S.terrain = decodeRaster(m.terrain);
  S.water = decodeRaster(m.water);
  S.rivers = decodeRaster(m.rivers);
  S.provinces = new Map(m.provinces.map((p) => [p.id, p]));
  fitScale();
}

function fitScale() {
  if (!S.map) return;
  const avail = Math.max(200, $("map-pane").clientWidth - 20);
  S.scale = Math.max(1, Math.min(6, Math.floor(avail / S.map.width)));
}

async function loadState() {
  const st = await api("/api/state");
  const maxId = Math.max(-1, ...st.provinces.map((p) => p.id));
  const owner = new Int32Array(maxId + 1).fill(-1);
  const dev = new Int32Array(maxId + 1);
  for (const p of st.provinces) {
    owner[p.id] = p.owner === null || p.owner === undefined ? -1 : p.owner;
    dev[p.id] = p.development;
  }
  S.owner = owner;
  S.dev = dev;
  S.realms = new Map(st.realms.map((r) => [r.id, r]));
  S.stateTurn = st.turn;
  S.lastStateFetch = Date.now();
  renderMap();
  renderRealms();
  if (S.selected !== null) loadProvince(S.selected).catch(showError);
}

async function pullEvents() {
  for (let pages = 0; pages < 10; pages++) {
    const page = await api("/api/events?after_id=" + S.lastEventId + "&limit=500");
    if (!page.events.length) break;
    for (const e of page.events) S.feed.push(e);
    S.lastEventId = page.events[page.events.length - 1].id;
    if (page.events.length < 500) break;
  }
  if (S.feed.length > FEED_KEEP) S.feed.splice(0, S.feed.length - FEED_KEEP);
  renderFeed();
}

// ---- panels ----------------------------------------------------------------------------------

function kvTable(rows) {
  const table = el("table", null, "kv");
  for (const [k, v] of rows) {
    const tr = el("tr");
    const val = el("td");
    if (v instanceof Node) val.append(v); else val.textContent = v === null || v === undefined ? "-" : String(v);
    tr.append(el("td", k), val);
    table.append(tr);
  }
  return table;
}

function eventLink(id, label) {
  const a = el("a", label || "#" + id);
  a.addEventListener("click", () => showEvent(id).catch(showError));
  return a;
}

function eventLine(e) {
  const li = el("li");
  li.append(el("span", shortDate(e.date), "when"), el("span", e.text || e.type));
  li.append(el("span", e.type, "etype"));
  if (e.visibility && e.visibility !== "public") li.append(el("span", e.visibility, "secret"));
  li.addEventListener("click", () => showEvent(e.id).catch(showError));
  return li;
}

function renderFeed() {
  const prefix = $("filter").value.trim();
  const onlySel = $("only-selected").checked;
  const hideCal = $("hide-calendar").checked;
  const out = document.createDocumentFragment();
  let shown = 0;
  for (let i = S.feed.length - 1; i >= 0 && shown < FEED_SHOW; i--) {
    const e = S.feed[i];
    if (prefix && !e.type.startsWith(prefix)) continue;
    if (hideCal && e.type.startsWith("calendar.")) continue;
    if (onlySel && !(e.place && e.place.kind === "province" && e.place.id === S.selected)) continue;
    out.append(eventLine(e));
    shown++;
  }
  $("feed").replaceChildren(out);
  $("feed-count").textContent = "(" + S.lastEventId + " total, showing " + shown + ")";
}

async function loadProvince(id) {
  const d = await api("/api/provinces/" + id);
  const box = $("province");
  box.className = "";
  const info = d.info;
  const owner = d.owner;
  let ownerNode = "unowned";
  if (owner) {
    ownerNode = el("span");
    const sw = el("span", null, "swatch");
    sw.style.background = css(realmRgb(owner.id));
    ownerNode.append(sw, document.createTextNode(" " + owner.name + " (" + owner.tier + ")"));
  }
  const neighbours = el("span");
  info.neighbours.forEach((n, i) => {
    const a = el("a", provinceName(n));
    a.addEventListener("click", () => selectProvince(n));
    if (i) neighbours.append(document.createTextNode(", "));
    neighbours.append(a);
  });
  const flags = [info.coastal && "coastal", info.river && "river", info.lake && "lake"].filter(Boolean);
  const recent = el("ul", null, "recent");
  for (const e of d.recent_events) {
    const li = el("li");
    li.append(el("span", shortDate(e.date), "when"), eventLink(e.id, e.text || e.type));
    recent.append(li);
  }
  if (!d.recent_events.length) recent.append(el("li", "no events yet", "muted"));
  box.replaceChildren(
    el("div", info.name + "  (#" + info.id + ")", "date"),
    kvTable([
      ["owner", ownerNode],
      ["development", d.state ? d.state.development : null],
      ["terrain", info.terrain],
      ["culture", info.culture],
      ["fertility", info.fertility.toFixed(3)],
      ["elevation", info.elevation.toFixed(3)],
      ["features", flags.join(", ") || "-"],
      ["area", info.area_cells + " cells"],
      ["neighbours", neighbours],
    ]),
    el("div", "Recent events", "muted"),
    recent,
  );
}

async function showEvent(id) {
  const e = await api("/api/events/" + id);
  const links = (ids) => {
    const span = el("span");
    if (!ids || !ids.length) { span.textContent = "-"; return span; }
    ids.forEach((x, i) => { if (i) span.append(document.createTextNode(", ")); span.append(eventLink(x)); });
    return span;
  };
  const actors = (e.actors || []).map((a) => a.role + ": " + refText(a)).join("; ");
  $("event").replaceChildren(
    el("div", e.text || e.type, "date"),
    kvTable([
      ["id", e.id],
      ["date", dateText(e.date) + " (turn " + e.turn + ")"],
      ["type", e.type],
      ["system", e.system],
      ["place", refText(e.place)],
      ["actors", actors || "-"],
      ["visibility", e.visibility],
      ["caused by", links(e.caused_by)],
      ["led to", links(e.effects)],
    ]),
    el("pre", JSON.stringify(e.details, null, 2)),
  );
  $("event-detail").hidden = false;
}

function selectProvince(id) {
  S.selected = id;
  renderMap();
  renderFeed();
  if (id !== null) loadProvince(id).catch(showError);
}

// ---- status and controls ---------------------------------------------------------------------

function renderStatus() {
  const st = S.status;
  if (!st) return;
  $("world").textContent = st.world_id + " (seed " + st.seed + ")";
  $("date").textContent = dateText(st.date);
  const pill = $("run-state");
  pill.textContent = st.state + (st.ff_remaining ? " (" + st.ff_remaining + " left)" : "");
  pill.className = "pill " + st.state;
  const tps = st.actual_tps === null ? "" : st.actual_tps.toFixed(1) + " turns/s";
  $("tps").textContent = st.error ? st.error : tps;
  const moving = st.state === "running" || st.state === "fast_forward";
  $("btn-play").textContent = moving ? "Pause" : "Play";
  for (const b of ["btn-step", "btn-step12", "btn-ff10", "btn-ff50"]) $(b).disabled = moving || st.state === "error";
  const sel = $("speed");
  const want = st.target_tps === null ? "max" : String(st.target_tps);
  if (document.activeElement !== sel && [...sel.options].some((o) => o.value === want)) sel.value = want;
}

async function command(action, body) {
  try {
    S.status = await post(action, body);
    renderStatus();
    showError(null);
    await refresh(true);
  } catch (err) {
    showError(err);
  }
}

async function refresh(force) {
  const st = S.status;
  if (!st) return;
  const newest = st.last_event_id || 0;
  // At high speed, skip what the feed would drop anyway instead of downloading it.
  if (newest - S.lastEventId > FEED_KEEP) S.lastEventId = newest - FEED_KEEP;
  if (newest > S.lastEventId) await pullEvents();
  const due = force || Date.now() - S.lastStateFetch > 800;
  if (st.turn !== S.stateTurn && due) await loadState();
}

async function poll() {
  try {
    S.status = await api("/api/status");
    renderStatus();
    await refresh(false);
    showError(null);
  } catch (err) {
    showError(err);
  } finally {
    setTimeout(poll, 500);
  }
}

function wire() {
  $("btn-play").addEventListener("click", () => {
    const moving = S.status && (S.status.state === "running" || S.status.state === "fast_forward");
    command(moving ? "pause" : "play");
  });
  $("btn-step").addEventListener("click", () => command("step", { turns: 1 }));
  $("btn-step12").addEventListener("click", () => command("step", { turns: 12 }));
  $("btn-ff10").addEventListener("click", () => command("fast_forward", { years: 10 }));
  $("btn-ff50").addEventListener("click", () => command("fast_forward", { years: 50 }));
  $("btn-save").addEventListener("click", async () => {
    try {
      const info = await post("save");
      showError(null);
      $("tps").textContent = "saved at turn " + info.turn;
    } catch (err) {
      showError(err);
    }
  });
  $("speed").addEventListener("change", (e) => {
    const v = e.target.value;
    command("speed", { turns_per_second: v === "max" ? null : Number(v) });
  });
  for (const r of document.querySelectorAll("input[name=mode]")) {
    r.addEventListener("change", (e) => { S.mode = e.target.value; renderMap(); });
  }
  $("filter").addEventListener("input", renderFeed);
  $("only-selected").addEventListener("change", renderFeed);
  $("hide-calendar").addEventListener("change", renderFeed);
  $("close-event").addEventListener("click", () => { $("event-detail").hidden = true; });
  const canvas = $("map");
  canvas.addEventListener("click", (e) => { if (S.map) selectProvince(cellAt(e)); });
  canvas.addEventListener("mousemove", (e) => {
    if (!S.map) return;
    const pid = cellAt(e);
    if (pid === null) { $("hover").textContent = ""; return; }
    const owner = S.owner && S.owner[pid] >= 0 ? S.realms.get(S.owner[pid]) : null;
    $("hover").textContent = provinceName(pid) + (owner ? " - " + owner.name : "");
  });
  window.addEventListener("resize", () => { const old = S.scale; fitScale(); if (S.scale !== old) renderMap(); });
  document.addEventListener("keydown", (e) => {
    if (e.code === "Space" && e.target === document.body) { e.preventDefault(); $("btn-play").click(); }
  });
}

async function main() {
  wire();
  try {
    await loadMap();
    S.status = await api("/api/status");
    renderStatus();
    await loadState();
    await pullEvents();
  } catch (err) {
    showError(err);
  }
  poll();
}

main();
