// Step 3c-3e views: alliances (list and web), factions, crises, uprisings, intrigue (debug truth),
// story beats, and the marriage-politics lines on character pages. Fetch and draw only.
// Loaded after politics.js (uses its helpers) and before app.js.
"use strict";

// ---- alliances ---------------------------------------------------------------------------------

// A realm link from a view field: `realm_a`-style ids first, else the `<key>_realm` the server adds
// for Crown title ids, else the title itself.
function realmLinkOf(item, key) {
  const rid = item["realm_" + key] !== undefined ? item["realm_" + key] : item[key + "_realm"];
  if (rid !== undefined && rid !== null) return refLink("realm", rid, { label: S.realms.has(rid) ? S.realms.get(rid).name : undefined });
  return refLink("title", item[key]);
}

// links are [[spouse, spouse], ...]
function marriageLinks(links) {
  const span = el("span");
  (links || []).forEach((pair, i) => {
    if (i) span.append(document.createTextNode("; "));
    span.append(refLink("character", pair[0], { follow: false }), document.createTextNode(" & "), refLink("character", pair[1], { follow: false }));
  });
  return span;
}

function allianceWeb(alliances, wars) {
  const ns = "http://www.w3.org/2000/svg";
  const live = alliances.filter((a) => a.ended_turn === null || a.ended_turn === undefined);
  const pairs = new Map();
  const addPair = (x, y) => { if (x !== null && x !== undefined && y !== null && y !== undefined) pairs.set(Math.min(x, y) + ":" + Math.max(x, y), [x, y]); };
  for (const a of live) addPair(a.realm_a, a.realm_b);
  for (const r of S.realms.values()) for (const x of r.allies || []) addPair(r.id, x);
  const ids = new Set();
  for (const [x, y] of pairs.values()) { ids.add(x); ids.add(y); }
  const joined = new Set();
  for (const w of wars) {
    for (const r of [...(w.attacker_realms || []), ...(w.defender_realms || []), ...(w.joined_realms || [])]) ids.add(r);
    for (const r of w.joined_realms || []) joined.add(r);
  }
  const nodes = [...ids].sort((x, y) => x - y);
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 340 260");
  svg.setAttribute("class", "web");
  if (!nodes.length) return svg;
  const pos = new Map(nodes.map((id, i) => [id, [170 + 105 * Math.cos((2 * Math.PI * i) / nodes.length - Math.PI / 2), 130 + 100 * Math.sin((2 * Math.PI * i) / nodes.length - Math.PI / 2)]]));
  const line = (a, b, cls) => {
    const l = document.createElementNS(ns, "line");
    const [x1, y1] = pos.get(a), [x2, y2] = pos.get(b);
    for (const [k, v] of Object.entries({ x1, y1, x2, y2, class: cls })) l.setAttribute(k, v);
    svg.append(l);
  };
  for (const w of wars) for (const x of w.attacker_realms || []) for (const y of w.defender_realms || []) if (pos.has(x) && pos.has(y)) line(x, y, "weff war");
  for (const [x, y] of pairs.values()) line(x, y, "weff ally");
  for (const id of nodes) {
    const [x, y] = pos.get(id);
    const c = document.createElementNS(ns, "circle");
    for (const [k, v] of Object.entries({ cx: x, cy: y, r: joined.has(id) ? 9 : 7, fill: css(realmRgb(id)), stroke: joined.has(id) ? "#e06c6c" : "#111", "stroke-width": joined.has(id) ? 3 : 1 })) c.setAttribute(k, v);
    const t = document.createElementNS(ns, "text");
    for (const [k, v] of Object.entries({ x: x + 11, y: y + 4 })) t.setAttribute(k, v);
    t.textContent = S.realms.has(id) ? S.realms.get(id).name : "realm " + id;
    svg.append(c, t);
  }
  return svg;
}

async function pageAlliances() {
  const d = await api("/api/alliances");
  learnNames(d.names);
  const live = d.alliances.filter((a) => a.ended_turn === null || a.ended_turn === undefined);
  const done = d.alliances.filter((a) => a.ended_turn !== null && a.ended_turn !== undefined).slice(-25);
  const row = (a) => {
    const tr = el("tr");
    const who = el("td");
    who.append(realmLinkOf(a, "a"), document.createTextNode(" + "), realmLinkOf(a, "b"));
    const how = el("td");
    how.append(el("span", (a.kind || "pact") + " ", "muted"), marriageLinks(a.links));
    const when = el("td", a.ended_turn === null || a.ended_turn === undefined ? "since " + dateOfTurn(a.formed_turn) : dateOfTurn(a.formed_turn) + " - " + dateOfTurn(a.ended_turn) + " (" + String(a.end_reason || "").replace(/_/g, " ") + ")", "muted");
    tr.append(who, how, when);
    return tr;
  };
  const table = (list) => {
    const t = el("table", null, "wartable");
    t.append(Object.assign(el("tr"), { innerHTML: "<th>Realms</th><th>Tie</th><th>When</th>" }));
    for (const a of list) t.append(row(a));
    return t;
  };
  const web = el("div");
  web.append(allianceWeb(d.alliances, d.wars), el("div", "green: alliance, red dashed: war, red ring: joined a war by call", "muted"));
  setPanel("Alliances", [
    section("Web", web),
    section("Active (" + live.length + ")", live.length ? table(live) : el("span", "none", "muted")),
    section("Ended", done.length ? table(done) : el("span", "none", "muted")),
  ]);
}

// ---- factions, crises, uprisings ----------------------------------------------------------------

function outcomeText(x) { return String(x || "").replace(/_/g, " "); }

async function pageFactions() {
  const d = await api("/api/factions");
  learnNames(d.names);
  const open = (x) => x.ended_turn === null || x.ended_turn === undefined;
  const ftable = el("table", null, "wartable");
  ftable.append(Object.assign(el("tr"), { innerHTML: "<th>Faction</th><th>Against</th><th>Leader</th><th>Strength</th>" }));
  for (const f of d.factions) {
    const tr = el("tr");
    const kind = el("td");
    kind.append(el("span", outcomeText(f.kind) + (open(f) ? "" : " (" + outcomeText(f.outcome) + ")")));
    if (f.war !== null && f.war !== undefined) kind.append(document.createTextNode(" "), refLink("war", f.war));
    const target = el("td");
    target.append(realmLinkOf(f, "target"));
    const leader = el("td");
    leader.append(refLink("character", f.leader, { follow: true }));
    if (f.claimant !== null && f.claimant !== undefined) leader.append(el("span", " claimant ", "muted"), refLink("character", f.claimant));
    const str = el("td");
    str.append(bar(Number(f.strength) || 0, 2, (Number(f.strength) || 0).toFixed(2) + " vs liege 1.0", "unrest"));
    tr.append(kind, target, leader, str);
    ftable.append(tr);
  }
  const nodes = [section("Factions (" + d.factions.filter(open).length + " active)", d.factions.length ? ftable : el("span", "none", "muted"))];
  const cl = el("ul", null, "recent");
  for (const c of d.crises) {
    const li = el("li");
    li.append(refLink("title", c.title), document.createTextNode(": "), refLink("character", c.claimant), el("span", " against ", "muted"), refLink("character", c.incumbent), el("span", " (" + outcomeText(c.reason) + ", " + (open(c) ? "open since " + dateOfTurn(c.began_turn) : outcomeText(c.outcome) + " " + dateOfTurn(c.ended_turn)) + ")", "muted"));
    cl.append(li);
  }
  nodes.push(section("Succession crises", d.crises.length ? cl : el("span", "none", "muted")));
  const ul = el("ul", null, "recent");
  for (const u of d.uprisings) {
    const li = el("li");
    li.append(refLink("province", u.province), el("span", " strength " + u.strength + ", began " + dateOfTurn(u.began_turn) + " - " + (u.outcome ? outcomeText(u.outcome) : "ongoing until " + dateOfTurn(u.ends_turn)), "muted"));
    ul.append(li);
  }
  nodes.push(section("Peasant uprisings", d.uprisings.length ? ul : el("span", "none", "muted")));
  setPanel("Factions and revolts", nodes);
}

// ---- intrigue: the truth, marked as such --------------------------------------------------------

function truthBanner() {
  return el("div", "DEBUG TRUTH: this shows what really happened and who really knows it. Nobody in the world sees it.", "truthbanner");
}

function knowers(ids) {
  const span = el("span", null, "knowers");
  if (!ids || !ids.length) { span.append(el("span", "nobody", "muted")); return span; }
  for (const id of ids) { const chip = refLink("character", id, { follow: false }); chip.classList.add("chip"); span.append(chip); }
  return span;
}

// Secret events of one scheme, loaded on demand (the public feeds never carry them).
async function showSchemeEvents(id, cell) {
  const d = await api("/api/events?actor=scheme:" + id + "&latest=50&truth=1");
  cell.replaceChildren(eventList(d.events, "no events"));
  resolveNames(cell);
}

function schemeRow(sc) {
  const tr = el("tr");
  const who = el("td");
  who.append(refLink("character", sc.schemer, { follow: true }), document.createTextNode(" -> "), refLink("character", sc.target));
  const state = el("td", outcomeText(sc.kind) + " (" + (sc.outcome ? outcomeText(sc.outcome) : "ongoing") + ") " + dateOfTurn(sc.started_turn) + (sc.discovered_turn !== null && sc.discovered_turn !== undefined ? ", found out " + dateOfTurn(sc.discovered_turn) : ""));
  const know = el("td");
  know.append(knowers(sc.known_by), document.createTextNode(" "));
  const more = el("a", "events");
  const box = el("div");
  more.addEventListener("click", () => showSchemeEvents(sc.id, box).catch(showError));
  know.append(more, box);
  tr.append(who, state, know);
  return tr;
}

function secretRow(sec) {
  const tr = el("tr");
  const what = el("td");
  what.append(el("span", outcomeText(sec.kind) + " about "), refLink("character", sec.subject), el("span", sec.exposed_turn !== undefined && sec.exposed_turn !== null ? " (exposed " + dateOfTurn(sec.exposed_turn) + ")" : " (hidden)", "muted"));
  const src = el("td");
  src.append(sec.event_id ? eventLink(sec.event_id, "#" + sec.event_id) : "-");
  const know = el("td");
  know.append(knowers(sec.known_by));
  tr.append(what, src, know);
  return tr;
}

function intrigueTables(schemes, secrets) {
  const nodes = [];
  const st = el("table", null, "wartable truth");
  st.append(Object.assign(el("tr"), { innerHTML: "<th>Schemer -> target</th><th>Scheme</th><th>Who knows</th>" }));
  for (const sc of schemes) st.append(schemeRow(sc));
  nodes.push(section("Schemes (" + schemes.length + ")", schemes.length ? st : el("span", "none", "muted")));
  const se = el("table", null, "wartable truth");
  se.append(Object.assign(el("tr"), { innerHTML: "<th>Secret</th><th>Event</th><th>Who knows</th>" }));
  for (const sec of secrets) se.append(secretRow(sec));
  nodes.push(section("Secrets (" + secrets.length + ")", secrets.length ? se : el("span", "none", "muted")));
  return nodes;
}

async function pageIntrigue() {
  const d = await api("/api/intrigue");
  learnNames(d.names);
  const schemes = d.schemes.slice(-60).reverse();
  const secrets = d.secrets.slice(-60).reverse();
  setPanel("Intrigue (debug)", [truthBanner(), ...intrigueTables(schemes, secrets)]);
}

// ---- story beats --------------------------------------------------------------------------------

const BEAT_LABEL = {
  betrayal: "Betrayal", usurpation: "Usurpation", assassination: "Assassination", conquest: "Conquest",
  dynasty_extinction: "Dynasty ends", comeback: "Comeback", great_realm_fall: "A great realm falls",
  decisive_battle: "Decisive battle", fortress_fell: "Fortress falls", slain_in_battle: "Slain in battle",
  bankruptcy: "Bankruptcy", long_war: "Long war",
};

async function pageBeats() {
  const d = await api("/api/beats?limit=200");
  learnNames(d.names);
  const list = el("ol", null, "beats");
  for (const b of [...d.beats].reverse()) {
    const li = el("li");
    li.append(el("span", shortDate(b.date), "when"), el("span", BEAT_LABEL[b.beat] || String(b.beat).replace(/_/g, " "), "beatkind"), document.createTextNode(" " + b.text + " "));
    for (const id of b.cause_events || []) li.append(eventLink(id, "[#" + id + "]"));
    list.append(li);
  }
  setPanel("Story beats (" + d.beats.length + ")", [d.beats.length ? list : el("span", "nothing remarkable yet", "muted")]);
}

// ---- marriage politics and secrets on character pages --------------------------------------------

async function characterPolitics(id) {
  const box = el("div");
  let a;
  try { a = await api("/api/alliances"); } catch (_) { return; }
  learnNames(a.names);
  const ties = a.alliances.filter((x) => (x.links || []).some((pair) => pair.includes(id)));
  if (ties.length) {
    const ul = el("ul", null, "recent");
    for (const t of ties) {
      const li = el("li");
      li.append(realmLinkOf(t, "a"), document.createTextNode(" and "), realmLinkOf(t, "b"), el("span", " " + (t.ended_turn === null || t.ended_turn === undefined ? "allied since " + dateOfTurn(t.formed_turn) : "alliance ended " + dateOfTurn(t.ended_turn) + " (" + String(t.end_reason || "").replace(/_/g, " ") + ")"), "muted"));
      ul.append(li);
    }
    box.append(section("Marriage politics", ul));
  }
  let it = null;
  try { it = await api("/api/intrigue"); } catch (_) { /* older world */ }
  if (it) {
    learnNames(it.names);
    const schemes = it.schemes.filter((x) => x.schemer === id || x.target === id || (x.known_by || []).includes(id));
    const secrets = it.secrets.filter((x) => x.subject === id || (x.known_by || []).includes(id));
    if (schemes.length || secrets.length) {
      const wrap = el("div");
      wrap.append(truthBanner(), ...intrigueTables(schemes, secrets));
      box.append(section("Intrigue (debug truth)", wrap));
    }
  }
  if (box.children.length) { $("panel").append(box); resolveNames($("panel")); }
}

for (const kind of ["character"]) {
  const base = ROUTES[kind];
  ROUTES[kind] = async (id) => { await base(id); await characterPolitics(id); };
}

Object.assign(ROUTES, {
  alliances: () => pageAlliances(),
  factions: () => pageFactions(),
  intrigue: () => pageIntrigue(),
  beats: () => pageBeats(),
});
