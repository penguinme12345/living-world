// Step 3a/3b views: realm economy, wars, armies on the map, map overlays, wars in the chronicle.
// Fetches and draws only: every number comes from the server (war score, income, overlays are
// computed in Python). Loaded after people.js (links, router) and before app.js.
"use strict";

const OVERLAY_MODES = new Set(["war", "treasury", "debt", "food", "devastation", "manpower", "species", "spirit", "wild"]);
const KEY_WAR_TYPES = ["war.declared", "war.ended", "siege.fell"];
const BATTLE_FLASH_TURNS = 3;

// ---- data -------------------------------------------------------------------------------------

async function loadPolitics() {
  try {
    const d = await api("/api/politics");
    S.pol = { wars: d.wars || [], armies: d.armies || [], uprisings: d.uprisings || [], unavailable: false };
    learnNames(d.names);
  } catch (_) {
    S.pol = { wars: [], armies: [], unavailable: true };
  }
}

async function loadOverlay() {
  if (!OVERLAY_MODES.has(S.mode)) { S.overlay = null; return; }
  const q = "/api/overlay?mode=" + S.mode + (S.mode === "war" && S.warFocus !== null ? "&war=" + S.warFocus : "");
  try {
    S.overlay = await api(q);
  } catch (err) {
    S.overlay = null;
    showError(err);
  }
}

function overlayRgb(pid) {
  const o = S.overlay;
  if (!o || o.mode !== S.mode) return UNOWNED;
  const v = o.values[String(pid)];
  if (v === undefined) return UNOWNED;
  if (o.kind === "category") {
    const hit = (o.legend || []).find((l) => l.value === v);
    return hit ? hit.rgb : UNOWNED;
  }
  const lo = ["devastation", "unrest", "spirit"].includes(o.mode) ? 0 : o.legend.min;
  const hi = o.legend.max;
  return heatRgb(hi > lo ? (v - lo) / (hi - lo) : 0);
}

function overlayText(pid) {
  const o = S.overlay;
  if (!o || o.mode !== S.mode) return "";
  const v = o.values[String(pid)];
  if (v === undefined) return "";
  if (o.kind === "category") {
    const hit = (o.legend || []).find((l) => l.value === v);
    return " - " + (hit ? hit.label : v);
  }
  return " - " + o.legend.label + " " + (Number.isInteger(v) ? v : v.toFixed(2)) + (o.estimated ? " (est.)" : "");
}

function renderOverlayLegend() {
  const box = $("overlay-legend");
  if (!box) return;
  box.replaceChildren();
  const o = S.overlay;
  if (!o || o.mode !== S.mode) { box.hidden = true; return; }
  box.hidden = false;
  if (o.kind === "category") {
    for (const l of o.legend) {
      if (o.mode === "war" && l.value >= 4 && S.warFocus === null) continue;
      const item = el("span", null, "realm");
      item.append(swatch(l.rgb), el("span", l.label));
      box.append(item);
    }
  } else {
    const lo = ["devastation", "unrest", "spirit"].includes(o.mode) ? 0 : o.legend.min;
    const g = el("span", null, "gradient");
    g.style.background = "linear-gradient(90deg," + css(heatRgb(0)) + "," + css(heatRgb(1)) + ")";
    const fmt = (n) => (Number.isInteger(n) ? String(n) : n.toFixed(2));
    box.append(el("span", o.legend.label + (o.estimated ? " (estimated from land and development)" : "") + ": " + fmt(lo) + " "), g, el("span", " " + fmt(o.legend.max)));
  }
}

// ---- map layer: armies, sieges, battles -------------------------------------------------------

// Where an army is now: on its province, or part-way along the current hop (`progress`).
function armyPoint(a) {
  const loc = S.provinces.get(a.province);
  if (!loc) return null;
  const from = loc.seat;
  const next = a.state === "marching" && a.path && a.path.length ? S.provinces.get(a.path[0]) : null;
  if (!next) return { x: from.x, y: from.y, to: null };
  const f = Math.max(0, Math.min(1, Number(a.progress) || 0));
  return { x: from.x + (next.seat.x - from.x) * f, y: from.y + (next.seat.y - from.y) * f, to: S.provinces.get(a.dest === null || a.dest === undefined ? a.path[a.path.length - 1] : a.dest) };
}

function drawArmyLayer(ctx) {
  if (!S.showArmies || !S.map) return;
  const sc = S.scale;
  const flash = new Set();
  for (const e of S.feed) {
    if (e.type === "battle.fought" && e.place && e.turn >= S.stateTurn - BATTLE_FLASH_TURNS) flash.add(e.place.id);
  }
  for (const pid of flash) {
    const p = S.provinces.get(pid);
    if (!p) continue;
    ctx.strokeStyle = "#ffd24a";
    ctx.lineWidth = 2;
    const x = p.seat.x * sc, y = p.seat.y * sc, r = 4 + sc;
    ctx.beginPath();
    ctx.moveTo(x - r, y - r); ctx.lineTo(x + r, y + r);
    ctx.moveTo(x + r, y - r); ctx.lineTo(x - r, y + r);
    ctx.stroke();
  }
  const seat = (r) => { const p = S.provinces.get(r.capital); return p ? [p.seat.x * sc, p.seat.y * sc] : null; };
  ctx.lineWidth = 1.5;
  ctx.strokeStyle = "rgba(110,200,120,.9)";
  for (const r of S.realms.values()) {
    for (const aid of r.allies || []) {
      const o = S.realms.get(aid);
      if (!o || o.id < r.id) continue;
      const p1 = seat(r), p2 = seat(o);
      if (!p1 || !p2) continue;
      ctx.beginPath(); ctx.moveTo(p1[0], p1[1]); ctx.lineTo(p2[0], p2[1]); ctx.stroke();
    }
  }
  ctx.strokeStyle = "#e06c6c";
  ctx.lineWidth = 2;
  for (const w of S.pol.wars) {
    if (w.ended_turn !== null && w.ended_turn !== undefined) continue;
    for (const rid of w.joined_realms || []) {
      const r = S.realms.get(rid);
      const pt = r ? seat(r) : null;
      if (pt) { ctx.beginPath(); ctx.arc(pt[0], pt[1], 8, 0, 6.2832); ctx.stroke(); }
    }
  }
  for (const u of S.pol.uprisings || []) {
    if (u.outcome) continue;
    const p = S.provinces.get(u.province);
    if (!p) continue;
    ctx.strokeStyle = "#ff9a3c";
    ctx.lineWidth = 2;
    ctx.setLineDash([2, 2]);
    ctx.beginPath(); ctx.arc(p.seat.x * sc, p.seat.y * sc, 6 + sc, 0, 6.2832); ctx.stroke();
    ctx.setLineDash([]);
  }
  for (const a of S.pol.armies) {
    const pt = armyPoint(a);
    if (!pt) continue;
    const size = 3 + Math.min(6, Math.floor(Math.log2(Math.max(1, a.strength) / 50)));
    const x = pt.x * sc, y = pt.y * sc;
    if (pt.to) {
      ctx.strokeStyle = "rgba(0,0,0,.65)";
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(pt.to.seat.x * sc, pt.to.seat.y * sc); ctx.stroke();
      ctx.setLineDash([]);
    }
    ctx.fillStyle = a.realm === null || a.realm === undefined ? "#ddd" : css(realmRgb(a.realm));
    ctx.strokeStyle = "#111";
    ctx.lineWidth = 1.5;
    ctx.fillRect(x - size / 2, y - size / 2, size, size);
    ctx.strokeRect(x - size / 2, y - size / 2, size, size);
    if (a.state === "besieging") {
      ctx.strokeStyle = "#ff5a4a";
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(x, y, size + 3, 0, 6.2832); ctx.stroke();
    }
  }
}

// ---- small widgets ----------------------------------------------------------------------------

function money(n) {
  if (n === null || n === undefined) return "-";
  const span = el("span", String(Math.round(n)), Number(n) < 0 ? "neg" : "");
  return span;
}

// A -100..100 score as a bar from the middle: attackers push it right, defenders left.
function scoreBar(score) {
  const wrap = el("span", null, "scorebar");
  const s = Math.max(-100, Math.min(100, Number(score) || 0));
  const fill = el("span", null, "fill " + (s >= 0 ? "att" : "def"));
  fill.style.width = Math.abs(s) / 2 + "%";
  fill.style[s >= 0 ? "left" : "right"] = "50%";
  wrap.append(fill, el("span", null, "mid"), el("span", (s > 0 ? "+" : "") + Math.round(s), "bartext"));
  wrap.title = "War score from the attackers' side, -100 to 100 (engine's figure)";
  return wrap;
}

function sparkline(points, color) {
  const w = 300, h = 54;
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 " + w + " " + h);
  svg.setAttribute("class", "spark");
  if (points.length < 2) return svg;
  const lo = Math.min(0, ...points), hi = Math.max(1, ...points);
  const xy = (v, i) => (i / (points.length - 1)) * (w - 4) + 2 + "," + (h - 3 - ((v - lo) / (hi - lo)) * (h - 6));
  if (lo < 0) {
    const zero = document.createElementNS(ns, "line");
    const zy = h - 3 - ((0 - lo) / (hi - lo)) * (h - 6);
    for (const [k, v] of Object.entries({ x1: 0, x2: w, y1: zy, y2: zy, stroke: "#666", "stroke-dasharray": "2 3" })) zero.setAttribute(k, v);
    svg.append(zero);
  }
  const line = document.createElementNS(ns, "polyline");
  line.setAttribute("points", points.map(xy).join(" "));
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", color);
  line.setAttribute("stroke-width", "1.5");
  svg.append(line);
  return svg;
}

function realmList(ids) {
  return refList("realm", ids);
}

function provinceList(ids) {
  return refList("province", ids);
}

function warLabel(w) { return w.name || nameOf("war", w.id); }

function dateOfTurn(turn) {
  return "Y" + yearOfTurn(turn) + " M" + String((turn % 12) + 1).padStart(2, "0");
}

function eventList(events, empty) {
  const ul = el("ul", null, "recent");
  for (const e of events) {
    const li = el("li");
    li.append(el("span", shortDate(e.date), "when"), eventLink(e.id, e.text || e.type));
    ul.append(li);
  }
  if (!events.length) ul.append(el("li", empty || "no events yet", "muted"));
  return ul;
}

// ---- wars -------------------------------------------------------------------------------------

function warRow(w) {
  const tr = el("tr");
  const name = el("td");
  name.append(refLink("war", w.id, { label: warLabel(w) }));
  const sides = el("td");
  sides.append(realmList(w.attacker_realms), document.createTextNode(" vs "), realmList(w.defender_realms));
  const score = el("td");
  score.append(w.ended_turn === null || w.ended_turn === undefined ? scoreBar(w.score) : el("span", (w.outcome || "ended").replace(/_/g, " "), "muted"));
  const age = el("td", w.ended_turn === null || w.ended_turn === undefined ? Math.max(0, Math.floor((S.stateTurn - w.started_turn) / 12)) + "y" : dateOfTurn(w.started_turn) + " - " + dateOfTurn(w.ended_turn), "muted");
  tr.append(name, sides, score, age);
  return tr;
}

function warTable(list) {
  const table = el("table", null, "wartable");
  table.append(Object.assign(el("tr"), { innerHTML: "<th>War</th><th>Sides</th><th>Score</th><th>Age</th>" }));
  for (const w of list) table.append(warRow(w));
  return table;
}

async function pageWars() {
  const d = await api("/api/politics");
  learnNames(d.names);
  S.pol = { wars: d.wars || [], armies: d.armies || [], unavailable: false };
  const live = S.pol.wars.filter((w) => w.ended_turn === null || w.ended_turn === undefined);
  const done = S.pol.wars.filter((w) => w.ended_turn !== null && w.ended_turn !== undefined).slice(0, 25);
  const nodes = [];
  const map = el("button", "show wars on map");
  map.addEventListener("click", () => setMode("war", null));
  nodes.push(el("div", null, "pagelinks"));
  nodes[0].append(map, document.createTextNode(" "), el("span", S.pol.armies.length + " armies in the field", "muted"));
  nodes.push(section("Active wars (" + live.length + ")", live.length ? warTable(live) : el("span", "none", "muted")));
  nodes.push(section("Recently ended", done.length ? warTable(done) : el("span", "none", "muted")));
  setPanel("Wars", nodes);
}

function setMode(mode, warId) {
  S.mode = mode;
  S.warFocus = warId;
  const radio = document.querySelector("input[name=mode][value=" + mode + "]");
  if (radio) radio.checked = true;
  loadOverlay().then(() => { renderOverlayLegend(); renderMap(); }).catch(showError);
}

function weariness(w) {
  const arr = Array.isArray(w.weariness) ? w.weariness : [];
  const row = el("span");
  row.append(el("span", "attackers "), bar(Number(arr[0]) || 0, 1, (Number(arr[0]) || 0).toFixed(2), "unrest"), el("span", " defenders "), bar(Number(arr[1]) || 0, 1, (Number(arr[1]) || 0).toFixed(2), "unrest"));
  return row;
}

async function pageWar(id) {
  const d = await api("/api/wars/" + id);
  learnNames(d.names);
  const w = d.war;
  const live = w.ended_turn === null || w.ended_turn === undefined;
  const rows = [
    ["kind", (w.kind || "-") + (w.pretext && w.pretext !== "none" ? " (pretext: " + String(w.pretext).replace(/_/g, " ") + ")" : "")],
    ["attackers", realmList(w.attacker_realms)],
    ["  led by", w.attacker_leader === null || w.attacker_leader === undefined ? "-" : refLink("character", w.attacker_leader, { follow: true })],
    ["defenders", realmList(w.defender_realms)],
    ["  led by", w.defender_leader === null || w.defender_leader === undefined ? "-" : refLink("character", w.defender_leader, { follow: true })],
    ["war goal (provinces)", provinceList(w.goal)],
    ["began", dateOfTurn(w.started_turn)],
    [live ? "running" : "ended", live ? Math.floor((S.stateTurn - w.started_turn) / 12) + " years so far" : dateOfTurn(w.ended_turn) + " - " + String(w.outcome || "").replace(/_/g, " ")],
    ["score", live ? scoreBar(w.score) : (w.score === undefined ? "-" : (w.score > 0 ? "+" : "") + Math.round(w.score))],
    ["war weariness", weariness(w)],
    ["battles fought", w.battles],
    ["occupied", provinceList(w.occupied)],
  ];
  if (!live) {
    rows.push(["ceded at peace", provinceList(w.ceded)]);
    rows.push(["tribute", w.tribute ? (w.tribute > 0 ? w.tribute + " gold to the attackers" : -w.tribute + " gold to the defenders") : "none"]);
    rows.push(["prisoners", w.prisoners && w.prisoners.length ? refList("character", w.prisoners) : "none"]);
  }
  const nodes = [];
  const links = el("div", null, "pagelinks");
  const map = el("button", "show on map");
  map.addEventListener("click", () => setMode("war", id));
  links.append(map);
  nodes.push(links, kvTable(rows));
  const battles = d.events.filter((e) => e.type === "battle.fought");
  nodes.push(section("Battles (" + battles.length + ")", battleTable(battles)));
  nodes.push(section("Armies in this war", armyList(d.armies)));
  const sieges = d.events.filter((e) => e.type.startsWith("siege."));
  nodes.push(section("Sieges", eventList(sieges, "none")));
  nodes.push(section("War history", eventList(d.events.filter((e) => e.type !== "army.marched"), "no events")));
  setPanel(d.war.name || nameOf("war", id), nodes);
}

function battleTable(battles) {
  if (!battles.length) return el("span", "no battles yet", "muted");
  const table = el("table", null, "wartable");
  table.append(Object.assign(el("tr"), { innerHTML: "<th>When</th><th>Where</th><th>Outcome</th><th>Losses</th>" }));
  for (const e of battles) {
    const tr = el("tr");
    const losses = e.details && Array.isArray(e.details.losses) ? e.details.losses.join(" / ") : "-";
    const where = el("td");
    where.append(e.place ? refLink("province", e.place.id) : "-");
    const what = el("td");
    what.append(eventLink(e.id, String(e.text || e.type).replace(/^.*?: /, "")));
    tr.append(el("td", shortDate(e.date), "when"), where, what, el("td", losses, "muted"));
    table.append(tr);
  }
  return table;
}

function armyList(armies) {
  if (!armies || !armies.length) return el("span", "none in the field", "muted");
  const ul = el("ul", null, "recent");
  for (const a of armies) {
    const li = el("li");
    li.append(refLink("army", a.id, { label: nameOf("army", a.id) }), el("span", " " + a.strength + " men, " + a.state + " at ", "muted"), refLink("province", a.province));
    ul.append(li);
  }
  return ul;
}

async function pageArmy(id) {
  const d = await api("/api/politics");
  learnNames(d.names);
  const a = (d.armies || []).find((x) => x.id === id);
  if (!a) { setPanel("Army", [el("span", "Army " + id + " is no longer in the field.", "muted")]); return; }
  const route = (a.path || []).map((pid) => nameOf("province", pid)).join(" -> ");
  setPanel(nameOf("army", id), [kvTable([
    ["commander", a.commander === null || a.commander === undefined ? "-" : refLink("character", a.commander, { follow: true })],
    ["ruler", a.owner === null || a.owner === undefined ? "-" : refLink("character", a.owner)],
    ["realm", a.realm === null || a.realm === undefined ? "-" : refLink("realm", a.realm)],
    ["strength", a.strength + " of " + a.initial_strength],
    ["morale", a.morale === undefined ? "-" : bar(Number(a.morale), 1, Number(a.morale).toFixed(2), "health")],
    ["state", a.state],
    ["at", refLink("province", a.province)],
    ["marching to", a.dest === null || a.dest === undefined ? "-" : refLink("province", a.dest)],
    ["route", route || "-"],
    ["besieging", a.siege_province === null || a.siege_province === undefined ? "-" : refLink("province", a.siege_province)],
    ["war", a.war === null || a.war === undefined ? "-" : refLink("war", a.war)],
  ])]);
}

// ---- realm economy ----------------------------------------------------------------------------

async function pageRealm(id) {
  const d = await api("/api/realms/" + id + "/economy");
  learnNames(d.names);
  const r = d.realm, t = d.totals, e = d.economy;
  const treasury = e ? e.treasury : r.treasury;
  const rows = [
    ["ruler", r.ruler === null || r.ruler === undefined ? "-" : refLink("character", r.ruler, { follow: true })],
    ["house", r.house === null || r.house === undefined ? "-" : refLink("house", r.house)],
    ["treasury (ruler's gold)", money(treasury)],
    ["income / year", money(e ? e.income : r.income)],
  ];
  if (e) rows.push(["army upkeep / year", money(-e.army_upkeep)], ["interest / year", money(-e.interest)]);
  rows.push(
    ["debt", money(e ? e.debt : r.debt)],
    ["provinces", t.provinces + (t.occupied ? " (" + t.occupied + " occupied)" : "")],
    ["population", t.population],
    ["manpower", t.manpower],
    ["army strength", r.army_strength],
    ["war weariness", bar(Number(r.war_weariness) || 0, 1, (Number(r.war_weariness) || 0).toFixed(2), "unrest")],
    ["devastation (avg)", bar(t.devastation_avg, 1, t.devastation_avg.toFixed(2), "unrest")],
    ["unrest (avg)", bar(t.unrest_avg, 1, t.unrest_avg.toFixed(2), "unrest")],
  );
  const nodes = [kvTable(rows)];
  const b = Object.entries(t.buildings || {});
  nodes.push(section("Buildings", chips(b.map(([k, n]) => k + " x" + n), "none")));
  const hist = e && e.history ? e.history : [];
  if (hist.length > 1) {
    const box = el("div");
    box.append(el("div", "treasury, last " + hist.length + " years", "muted"), sparkline(hist.map((h) => h.treasury), "#d9a441"));
    box.append(el("div", "income per year", "muted"), sparkline(hist.map((h) => h.income), "#7cc48a"));
    box.append(el("div", "debt", "muted"), sparkline(hist.map((h) => h.debt), "#e06c6c"));
    nodes.push(section("History", box));
  }
  const loans = e && e.creditors ? e.creditors : [];
  if (loans.length) {
    const ul = el("ul", null, "recent");
    for (const ln of loans) {
      const li = el("li");
      li.append(refLink("character", ln.lender), document.createTextNode(" lent " + ln.principal + " to "), refLink("character", ln.borrower), el("span", " at " + (ln.rate_bp / 100).toFixed(1) + "% since " + dateOfTurn(ln.made_turn), "muted"));
      ul.append(li);
    }
    nodes.push(section("Loans", ul));
  }
  const wars = d.wars || [];
  nodes.push(section("At war", wars.length ? warTable(wars) : el("span", "at peace", "muted")));
  setPanel(r.name, nodes);
}

// ---- chronicle: fold a war's lines into one entry ----------------------------------------------

// Appends chronicle lines to `list`. Lines of one war collapse into a single <details>; the
// declaration, the peace and fallen sieges stay visible as lines of their own.
function appendChronicleLines(list, lines, wars, state) {
  for (const line of lines) {
    const li = el("li");
    li.append(el("span", "Y" + line.date.year + " M" + String(line.date.month).padStart(2, "0"), "when"), document.createTextNode(line.text + " "), eventLink(line.event_id, "[#" + line.event_id + "]"));
    const warId = line.war;
    if (warId === undefined || warId === null) { list.append(li); continue; }
    if (KEY_WAR_TYPES.includes(line.type)) { li.classList.add("warkey"); list.append(li); }
    if (KEY_WAR_TYPES.includes(line.type)) {
      const g = state.get(warId);
      if (g) g.key++;
      continue;
    }
    let g = state.get(warId);
    if (!g) {
      const details = el("details", null, "wargroup");
      const summary = el("summary");
      details.append(summary, el("ol", null, "chronicle"));
      const holder = el("li");
      holder.append(details);
      list.append(holder);
      g = { details, summary, count: 0, key: 0, name: (wars && wars[String(warId)]) || nameOf("war", warId), first: line.date };
      state.set(warId, g);
    }
    g.count++;
    g.details.lastChild.append(li);
    g.summary.textContent = g.name + ": " + g.count + " more line" + (g.count === 1 ? "" : "s") + " (from Y" + g.first.year + ")";
  }
}

// ---- wiring -----------------------------------------------------------------------------------

Object.assign(ROUTES, {
  wars: () => pageWars(),
  war: (id) => pageWar(id),
  army: (id) => pageArmy(id),
  realm: (id) => pageRealm(id),
});
