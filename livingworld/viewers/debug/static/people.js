// People, houses, titles and chronicle pages, hash routing and entity links.
// Everything here reads the debug server's JSON; no engine logic. Vocabulary words come from the
// server's /api/info (S.vocab); this file never hard-codes setting words.
"use strict";

const KIND_LABEL = { character: "character", house: "house", title: "title", province: "province", realm: "realm" };
const SKILL_KEYS = ["voice", "steel", "ledger", "shadow", "lore"];

// ---- names and links --------------------------------------------------------------------------

// The api's display name ("Aldric Varreth") lives in the view's own names map; `name` is the given name.
function charName(c) {
  return (c.names && c.names["character:" + c.id]) || c.display_name || c.name;
}

// HouseView.name is the bare name ("Varreth"); the display name comes with the view's names map.
function houseName(h) {
  return (h.names && h.names["house:" + h.id]) || (S.vocab.house || "House") + " " + h.name;
}

function learnNames(map) {
  if (!map) return;
  for (const [k, v] of Object.entries(map)) if (v) S.names.set(k, v);
}

function nameOf(kind, id) {
  if (id === null || id === undefined) return "-";
  if (kind === "province") return provinceName(id);
  const known = S.names.get(kind + ":" + id);
  if (known) return known;
  if (kind === "title" && S.titleById.has(id)) return S.titleById.get(id).name;
  if (kind === "realm" && S.realms.has(id)) return S.realms.get(id).name;
  return kind + " #" + id;
}

function refHref(kind, id) { return "#/" + kind + "/" + id; }

// opts: {label, follow}. A link to any entity; unknown names are filled in by resolveNames().
function refLink(kind, id, opts) {
  const o = opts || {};
  if (id === null || id === undefined) return el("span", "-", "muted");
  const wrap = el("span", null, "ref");
  const a = el("a", o.label || nameOf(kind, id));
  a.href = refHref(kind, id);
  if (!o.label) { a.dataset.kind = kind; a.dataset.id = String(id); }
  wrap.append(a);
  if (kind === "character" && o.follow) wrap.append(followLink(id));
  return wrap;
}

function followLink(id) {
  const a = el("a", "follow", "follow");
  a.title = "Show only this character's events in the feed";
  a.addEventListener("click", (e) => { e.preventDefault(); startFollow("character", id); });
  return a;
}

function refList(kind, ids, opts) {
  const span = el("span");
  if (!ids || !ids.length) { span.textContent = "-"; return span; }
  ids.forEach((id, i) => { if (i) span.append(document.createTextNode(", ")); span.append(refLink(kind, id, opts)); });
  return span;
}

// Fill in names the page does not know yet: characters in one batch call, houses and titles from
// their lists. Safe to call after every render.
async function resolveNames(root) {
  const unknown = [...root.querySelectorAll("a[data-kind]")].filter((a) => !S.names.has(a.dataset.kind + ":" + a.dataset.id) && a.textContent.includes("#"));
  const chars = [...new Set(unknown.filter((a) => a.dataset.kind === "character").map((a) => Number(a.dataset.id)))];
  try {
    if (chars.length) {
      const d = await api("/api/characters?ids=" + chars.slice(0, 200).join(","));
      for (const c of d.characters || []) S.names.set("character:" + c.id, charName(c));
    }
    if (unknown.some((a) => a.dataset.kind === "house") && !S.houses) await loadHouses();
  } catch (_) { /* names are cosmetic */ }
  for (const a of unknown) {
    const n = S.names.get(a.dataset.kind + ":" + a.dataset.id) || (a.dataset.kind === "house" && S.houseById.has(Number(a.dataset.id)) ? houseName(S.houseById.get(Number(a.dataset.id))) : null);
    if (n) a.textContent = n;
  }
}

async function loadHouses() {
  const d = await api("/api/houses");
  S.houses = d.houses;
  S.houseById = new Map(d.houses.map((h) => [h.id, h]));
  for (const h of d.houses) S.names.set("house:" + h.id, houseName(h));
  return d.houses;
}

// ---- small widgets ----------------------------------------------------------------------------

function swatch(rgb) {
  const sw = el("span", null, "swatch");
  sw.style.background = css(rgb);
  return sw;
}

function bar(value, max, text, cls) {
  const wrap = el("span", null, "bar " + (cls || ""));
  const fill = el("span", null, "fill");
  fill.style.width = Math.max(0, Math.min(100, (100 * value) / max)) + "%";
  wrap.append(fill, el("span", text === undefined ? String(value) : text, "bartext"));
  return wrap;
}

function chips(list, emptyText) {
  const span = el("span");
  if (!list || !list.length) { span.append(el("span", emptyText || "none", "muted")); return span; }
  for (const t of list) span.append(el("span", typeof t === "string" ? t : (t.name || t.id), "chip"));
  return span;
}

function yearOfTurn(turn) { return S.firstYear + Math.floor(turn / 12); }

function section(title, content) {
  const box = el("div", null, "sub");
  box.append(el("div", title, "subhead"), content);
  return box;
}

function setPanel(title, nodes) {
  $("panel-title").textContent = title;
  const box = $("panel");
  box.className = "";
  box.replaceChildren(...nodes);
  resolveNames(box);
}

// ---- follow (D-27): one character's own event feed ----------------------------------------------

function startFollow(kind, id) {
  S.follow = { kind, id };
  S.followEvents = [];
  refreshFollow().catch(showError);
}

function stopFollow() {
  S.follow = null;
  S.followEvents = [];
  renderFeed();
}

async function refreshFollow() {
  if (!S.follow) return;
  const f = S.follow;
  const d = await api("/api/events?actor=" + f.kind + ":" + f.id + "&latest=200");
  if (!S.follow || S.follow.id !== f.id) return;
  S.followEvents = d.events;
  renderFeed();
}

// ---- event lists ----------------------------------------------------------------------------------

async function recentActorEvents(kind, id, count) {
  const d = await api("/api/events?actor=" + kind + ":" + id + "&latest=" + count);
  const ul = el("ul", null, "recent");
  for (const e of [...d.events].reverse()) {
    const li = el("li");
    li.append(el("span", shortDate(e.date), "when"), eventLink(e.id, e.text || e.type));
    ul.append(li);
  }
  if (!d.events.length) ul.append(el("li", "no events yet", "muted"));
  return ul;
}

// ---- province panel (extends Step 1) ------------------------------------------------------------

function titleChain(titleId) {
  const span = el("span");
  const seen = new Set();
  let t = S.titleById.get(titleId);
  let first = true;
  while (t && !seen.has(t.id)) {
    seen.add(t.id);
    if (!first) span.append(document.createTextNode(" → "));
    span.append(refLink("title", t.id, { label: t.name }));
    first = false;
    t = t.liege === null || t.liege === undefined ? null : S.titleById.get(t.liege);
  }
  if (first) span.textContent = "-";
  return span;
}

function holdOf(provinceId) {
  for (const t of S.titleById.values()) if (t.province === provinceId && t.tier === "hold") return t;
  return null;
}

async function provinceExtras(id) {
  const rows = [];
  const hold = holdOf(id);
  const ps = S.provState.get(id);
  if (hold) {
    rows.push([S.vocab.hold || "hold", refLink("title", hold.id, { label: hold.name })]);
    rows.push(["holder", hold.holder === null ? el("span", "vacant", "flag") : refLink("character", hold.holder, { follow: true })]);
    rows.push(["liege chain", titleChain(hold.id)]);
  }
  if (ps) {
    rows.push(["population", bar(ps.population, S.maxPop || 1, String(ps.population))]);
    rows.push(["unrest", bar(ps.unrest, 1, ps.unrest.toFixed(2), "unrest")]);
  }
  return rows;
}

// ---- character page --------------------------------------------------------------------------------

function aptitudesOf(c) {
  if (c.aptitudes && !Array.isArray(c.aptitudes)) return c.aptitudes;
  if (c.skills && !Array.isArray(c.skills)) return c.skills; // pre-species documents
  return {};
}

function supernaturalSkills(c) { return Array.isArray(c.skills) ? c.skills : []; }

function opinionList(ops, empty) {
  const ul = el("ul", null, "recent");
  for (const o of ops) {
    const li = el("li");
    li.append(el("span", (o.value > 0 ? "+" : "") + o.value, "when " + (o.value < 0 ? "neg" : "pos")), refLink("character", o.toward), document.createTextNode(": " + (o.reason_text || o.reason || "")));
    if (o.event_id) { li.append(document.createTextNode(" ")); li.append(eventLink(o.event_id, "(#" + o.event_id + ")")); }
    ul.append(li);
  }
  if (!ops.length) ul.append(el("li", empty, "muted"));
  return ul;
}

function vassalsOf(c) {
  const mine = new Set(c.titles || []);
  const out = new Set();
  for (const t of S.titleById.values()) {
    if (t.liege !== null && mine.has(t.liege) && t.holder !== null && t.holder !== c.id) out.add(t.holder);
  }
  return [...out].sort((a, b) => a - b);
}

async function pageCharacter(id) {
  const c = await api("/api/characters/" + id);
  learnNames(c.names);
  S.names.set("character:" + c.id, charName(c));
  const head = el("div", null, "pagehead");
  head.append(el("span", charName(c), "date"));
  if (c.epithet) head.append(el("span", " " + c.epithet, "muted"));
  head.append(document.createTextNode(" "), followLink(c.id));
  const status = c.alive
    ? "alive, age " + c.age
    : "died " + (c.death_date ? "year " + c.death_date.year : "turn " + c.death_turn) + (c.death_cause ? " (" + c.death_cause + ")" : "") + ", aged " + c.age;
  const houseNode = c.house === null || c.house === undefined ? el("span", "lowborn", "muted") : refLink("house", c.house);
  const rows = [
    ["house", houseNode],
    ["sex / culture", c.sex + " / " + (c.culture || "-")],
    ["people", (c.names && c.names["species:" + c.species]) || c.species || "-"],
    ["born", (c.birth_date ? "year " + c.birth_date.year : "turn " + c.birth_turn) + " (" + (c.origin || "-") + ")"],
    ["status", status + (c.alive && c.in_court === false ? ", left court" : "")],
    ["health", c.illness ? c.health + "/100, " + c.illness : bar(c.health, 100, String(c.health), "health")],
    ["fertility", Number(c.fertility).toFixed(2)],
  ];
  const aptitudes = el("div", null, "aptitudes");
  const apt = aptitudesOf(c);
  const keys = [...new Set([...SKILL_KEYS, ...Object.keys(apt)])].filter((k) => k in apt);
  for (const k of keys) {
    const row = el("div", null, "aprow");
    row.append(el("span", k, "aplabel"), bar(apt[k], 20, String(apt[k])));
    aptitudes.append(row);
  }
  if (!keys.length) aptitudes.append(el("span", "none", "muted"));

  // Fantasy-layer slots (D-29). Empty today; rendered so the layout does not change later.
  const fantasy = kvTable([
    ["species", (c.names && c.names["species:" + c.species]) || c.species || "-"],
    ["evolution stage", c.evolution_stage === undefined || c.evolution_stage === null ? "-" : c.evolution_stage],
    ["supernatural traits", chips(c.supernatural_traits, "none")],
    ["skills", chips(supernaturalSkills(c).map((s) => ({ name: (s.name || s.id) + (s.tier ? " (T" + s.tier + ")" : "") })), "none")],
    ["essence", c.essence === undefined || c.essence === null ? "-" : (c.essence_now === undefined ? "" : Number(c.essence_now).toFixed(1) + " of ") + Number(c.essence).toFixed(1)],
  ]);

  const family = kvTable([
    ["father", refLink("character", c.father)],
    ["mother", refLink("character", c.mother)],
    ["spouse", refLink("character", c.spouse)],
    ["former spouses", refList("character", c.former_spouses)],
    ["children", refList("character", c.children)],
  ]);
  const vassals = vassalsOf(c);
  const feudal = kvTable([
    ["titles", refList("title", c.titles)],
    ["liege", refLink("character", c.liege, { follow: true })],
    ["vassals", refList("character", vassals)],
    ["regent", refLink("character", c.regent)],
    ["regent for", refList("character", c.wards || c.regent_for)],
    ["claims", refList("title", c.claims)],
  ]);
  const ops = (c.opinions || []).slice();
  const good = ops.filter((o) => o.value > 0).sort((a, b) => b.value - a.value).slice(0, 5);
  const bad = ops.filter((o) => o.value < 0).sort((a, b) => a.value - b.value).slice(0, 5);
  const events = await recentActorEvents("character", c.id, 20);
  setPanel("Character", [
    head,
    kvTable(rows),
    section("Aptitudes", aptitudes),
    section("Traits", chips(c.traits)),
    section("Species and fantasy slots", fantasy),
    section("Family", family),
    section("Titles, liege, vassals", feudal),
    section("Likes", opinionList(good, "no warm opinions")),
    section("Resents", opinionList(bad, "no grudges")),
    section("Events", events),
  ]);
}

// ---- house pages ---------------------------------------------------------------------------------------

function houseRgb(id) {
  const h = ((((id * GOLDEN + 0.31) % 1) + 1) % 1);
  return hslToRgb(h, 0.5, 0.6);
}

async function pageHouse(id) {
  const h = await api("/api/houses/" + id);
  learnNames(h.names);
  S.names.set("house:" + h.id, houseName(h));
  const state = h.extinct_turn === null || h.extinct_turn === undefined ? "living" : "extinct, year " + yearOfTurn(h.extinct_turn);
  const head = el("div", null, "pagehead");
  head.append(swatch(houseRgb(h.id)), document.createTextNode(" "), el("span", houseName(h), "date"), el("span", "  " + state, "muted"));
  const rows = [
    [S.vocab.founder || "founder", refLink("character", h.founder, { follow: true })],
    ["parent house", refLink("house", h.parent_house)],
    ["offshoots", refList("house", h.offshoots)],
    ["head", refLink("character", h.head, { follow: true })],
    ["seat", h.seat === null || h.seat === undefined ? "-" : refLink("province", h.seat)],
    ["members", h.living_members + " living / " + h.total_members + " total"],
    ["titles held", refList("title", h.titles)],
    ["founded", "year " + yearOfTurn(h.founded_turn) + (h.origin ? " (" + h.origin + ")" : "")],
  ];
  const links = el("div", null, "pagelinks");
  const chron = el("a", "Chronicle");
  chron.href = "#/chronicle/" + h.id;
  links.append(chron);
  const treeBox = el("div", null, "treebox");
  const feedBox = el("div");
  setPanel("House", [head, kvTable(rows), links, section("Family tree", treeBox), section("House events", feedBox)]);
  try {
    feedBox.replaceChildren(await recentActorEvents("house", h.id, 30));
    await drawHouseTree(h, treeBox);
  } catch (err) {
    treeBox.replaceChildren(el("span", String(err.message || err), "muted"));
  }
}

async function drawHouseTree(h, box) {
  const doc = await api("/api/characters/" + h.founder + "/family?up=0&down=20");
  learnNames(doc.names);
  const all = doc.members || [];
  const keep = new Set(all.filter((m) => m.house === h.id).map((m) => m.id));
  const founderOf = new Map(); // offshoot founder character id -> house id
  for (const oid of h.offshoots || []) {
    try {
      const oh = S.houseById && S.houseById.get(oid) ? S.houseById.get(oid) : await api("/api/houses/" + oid);
      founderOf.set(oh.founder, oid);
    } catch (_) { /* extinct or unknown: no branch marker */ }
  }
  for (const m of all) {
    if (keep.has(m.id) && m.spouse !== null && m.spouse !== undefined) keep.add(m.spouse);
    if (founderOf.has(m.id)) keep.add(m.id);
  }
  const members = all.filter((m) => keep.has(m.id));
  for (const m of members) if (!S.names.has("character:" + m.id)) S.names.set("character:" + m.id, m.name);
  const draw = () => {
    const recent = $("tree-all") && $("tree-all").checked ? 0 : 6;
    const r = drawTree({ members }, {
      houseId: h.id, headId: h.head, recent, yearOf: yearOfTurn, houseHue: (hid) => css(houseRgb(hid)),
      founderOf, namesOf: (hid) => nameOf("house", hid),
    });
    const wrap = el("div", null, "treewrap");
    wrap.append(r.svg);
    const bits = el("div", null, "muted");
    const lab = el("label");
    const cb = el("input");
    cb.type = "checkbox";
    cb.id = "tree-all";
    cb.checked = recent === 0;
    cb.addEventListener("change", draw);
    lab.append(cb, document.createTextNode(" show all generations"));
    bits.append(document.createTextNode(members.length + " people. " + (r.note ? r.note + ". " : "") + (doc.truncated ? "Tree was truncated by the server. " : "")), lab);
    box.replaceChildren(bits, wrap);
  };
  if (!members.length) { box.replaceChildren(el("span", "no family data", "muted")); return; }
  draw();
}

async function pageHouses() {
  const houses = await loadHouses();
  const ul = el("ul", null, "recent");
  for (const h of [...houses].sort((a, b) => (b.living_members - a.living_members) || a.id - b.id)) {
    const li = el("li");
    li.append(swatch(houseRgb(h.id)), document.createTextNode(" "), refLink("house", h.id, { label: houseName(h) }),
      el("span", "  " + h.living_members + "/" + h.total_members + (h.extinct_turn === null || h.extinct_turn === undefined ? "" : "  extinct"), "muted"));
    ul.append(li);
  }
  setPanel("Houses (" + houses.length + ")", [ul]);
}

// ---- titles --------------------------------------------------------------------------------------------

function titleRow(t, depthOpen) {
  const row = el("span", null, "titlerow");
  row.append(refLink("title", t.id, { label: t.name }), document.createTextNode(" "));
  if (t.holder === null || t.holder === undefined) row.append(el("span", "vacant", "flag"));
  else row.append(refLink("character", t.holder));
  if (t.claimants && t.claimants.length) row.append(el("span", " contested (" + t.claimants.length + ")", "flag"));
  return row;
}

function titleNode(t, kids, depth) {
  const children = kids.get(t.id) || [];
  if (!children.length) {
    const li = el("div", null, "tleaf");
    li.append(titleRow(t));
    return li;
  }
  const d = el("details");
  d.open = depth < 1;
  const s = el("summary");
  s.append(titleRow(t), el("span", " (" + children.length + ")", "muted"));
  d.append(s);
  for (const c of children) d.append(titleNode(c, kids, depth + 1));
  return d;
}

async function pageTitles() {
  await ensureTitles();
  const kids = new Map();
  const roots = [];
  for (const t of S.titleById.values()) {
    if (t.liege === null || t.liege === undefined || !S.titleById.has(t.liege)) roots.push(t);
    else { if (!kids.has(t.liege)) kids.set(t.liege, []); kids.get(t.liege).push(t); }
  }
  for (const list of [...kids.values(), roots]) list.sort((a, b) => a.id - b.id);
  const box = el("div", null, "titletree");
  for (const r of roots) box.append(titleNode(r, kids, 0));
  setPanel("Titles (" + S.titleById.size + ")", [box]);
}

async function pageTitle(id) {
  const t = await api("/api/titles/" + id);
  learnNames(t.names);
  S.names.set("title:" + t.id, t.name);
  await ensureTitles();
  const vassals = [...S.titleById.values()].filter((x) => x.liege === t.id).map((x) => x.id);
  setPanel("Title", [
    el("div", t.name, "date"),
    kvTable([
      ["tier", t.tier],
      ["province", t.province === null || t.province === undefined ? "-" : refLink("province", t.province)],
      ["holder", t.holder === null || t.holder === undefined ? el("span", "vacant", "flag") : refLink("character", t.holder, { follow: true })],
      ["since", t.holder_since_turn === null || t.holder_since_turn === undefined ? "-" : "year " + yearOfTurn(t.holder_since_turn)],
      ["liege chain", titleChain(t.id)],
      ["law", t.law],
      ["regent", refLink("character", t.regent)],
      ["claimants", refList("character", t.claimants)],
      ["vassal titles", refList("title", vassals)],
    ]),
    section("Events", await recentActorEvents("title", t.id, 20)),
  ]);
}

async function ensureTitles() {
  if (S.titleById.size) return;
  const d = await api("/api/titles");
  S.titleById = new Map(d.titles.map((t) => [t.id, t]));
}

// ---- chronicle ---------------------------------------------------------------------------------------

async function pageChronicle(houseId) {
  let after = 0;
  const list = el("ol", null, "chronicle");
  const more = el("button", "Load more");
  const info = el("div", null, "muted");
  const warState = new Map();
  const load = async () => {
    const d = await api("/api/houses/" + houseId + "/chronicle?after_id=" + after + "&limit=200");
    appendChronicleLines(list, d.lines, d.wars, warState);
    after = d.next_after_id === null || d.next_after_id === undefined ? after : d.next_after_id;
    more.hidden = d.lines.length < 200 || d.next_after_id === null || d.next_after_id === undefined;
    info.textContent = list.children.length + " lines";
  };
  more.addEventListener("click", () => load().catch(showError));
  const name = nameOf("house", houseId);
  setPanel("Chronicle", [refLink("house", houseId, { label: name }), info, list, more]);
  await load();
}

// ---- router ---------------------------------------------------------------------------------------------------

const ROUTES = {
  character: (id) => pageCharacter(id),
  house: (id) => pageHouse(id),
  title: (id) => pageTitle(id),
  chronicle: (id) => pageChronicle(id),
  province: (id) => { selectProvince(id, true); return Promise.resolve(); },
  houses: () => pageHouses(),
  titles: () => pageTitles(),
};

function parseHash() {
  const m = /^#\/([a-z]+)(?:\/([\w-]+))?$/.exec(location.hash);
  if (!m) return null;
  const numeric = m[2] !== undefined && /^\d+$/.test(m[2]);
  return { kind: m[1], id: m[2] === undefined ? null : numeric ? Number(m[2]) : m[2] };
}

async function renderRoute() {
  const r = parseHash();
  if (!r) { location.hash = "#/stories"; return; }
  if (!ROUTES[r.kind]) return;
  S.truthPage = r.kind === "intrigue";
  if (!["stories", "arc"].includes(r.kind) && S.view !== "map") setView("map");
  if (r.kind !== "province" && S.selected !== null) { S.selected = null; renderMap(); }
  try {
    await ROUTES[r.kind](r.id);
    showError(null);
  } catch (err) {
    showError(err);
    $("panel-title").textContent = "Not found";
    $("panel").replaceChildren(el("span", String(err.message || err), "muted"));
  }
}

window.addEventListener("hashchange", () => { renderRoute(); });
