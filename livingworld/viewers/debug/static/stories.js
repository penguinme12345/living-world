// The Stories front page: running story arcs, a featured notable, the chronicle as chapters and a
// prose feed. Numbers stay behind "Details". Fetch and draw only; the sentences come from the server.
"use strict";

const FEED_TYPES = ["war.declared", "war.ended", "siege.fell", "title.passed", "house.extinct", "realm.founded",
  "alliance.formed", "alliance.broken", "faction.formed", "crisis.began", "uprising.began", "uprising.succeeded",
  "scheme.discovered", "treasury.bankrupted", "province.liberated"];

function setView(view) {
  S.view = view;
  document.body.classList.toggle("view-stories", view === "stories");
  for (const a of document.querySelectorAll("#views a")) a.classList.toggle("on", a.dataset.view === view);
  if (view === "map") { fitScale(); renderMap(); }  // measured now that the pane is visible
}

// A name only when we really know it: the front page never shows "kind #id".
function knownName(kind, id) {
  const n = S.names.get(kind + ":" + id);
  if (n) return n;
  if (kind === "realm" && S.realms.has(id)) return S.realms.get(id).name;
  if (kind === "title" && S.titleById.has(id)) return S.titleById.get(id).name;
  if (kind === "province" && S.provinces.has(id)) return S.provinces.get(id).name;
  return null;
}

function subjectChips(subjects, max) {
  const span = el("span", null, "subjects");
  for (const x of (subjects || []).slice(0, max || 12)) {
    if (!x || x.id === undefined) continue;
    const name = knownName(x.kind || "character", x.id);
    if (!name) continue;
    const a = el("a", name, "chip");
    a.href = refHref(x.kind || "character", x.id);
    span.append(a);
  }
  return span;
}

function proseDate(d) {
  if (!d) return "";
  const seasons = ["", "winter", "winter", "spring", "spring", "spring", "summer", "summer", "summer", "autumn", "autumn", "autumn", "winter"];
  return "Year " + d.year + (d.month ? ", " + seasons[d.month] : "");
}

function turnDate(turn) {
  return proseDate({ year: yearOfTurn(turn), month: (turn % 12) + 1 });
}

function paper(tag, cls, text) { return el(tag, text, cls); }

// ---- sections -------------------------------------------------------------------------------------

const ARC_KINDS = { feud: "A feud", revolt: "A revolt", betrayal: "A betrayal", rise: "A rise", fall: "A fall",
  succession: "A succession", unlikely_heir: "An unlikely heir", war: "A war" };

function arcKicker(arc) {
  const kind = ARC_KINDS[arc.kind] || "A story";
  return kind + (String(arc.status || "running") === "running" ? ", unfolding" : ", ended");
}

// The summary often opens by repeating the title; the card already shows the title.
function arcSummary(arc) {
  const t = arc.title || "";
  const sum = arc.summary || "";
  return t && sum.startsWith(t + ": ") ? sum.slice(t.length + 2) : sum;
}

function arcCard(arc, lead) {
  const card = paper("article", "arc" + (lead ? " lead" : ""));
  card.append(paper("div", "kicker " + String(arc.status || "running"), arcKicker(arc)));
  const h = paper("h3");
  const link = el("a", arc.title || "An untitled story");
  link.href = "#/arc/" + arc.id;
  h.append(link);
  card.append(h, paper("p", "summary", arcSummary(arc)));
  const subj = subjectChips(arc.subjects || arc.people, 6);
  if (subj.children.length) card.append(subj);
  const last = arc.last ? "latest news " + proseDate(arc.last).toLowerCase() : "";
  if (arc.beats && arc.beats.length) card.append(paper("div", "meta", arc.beats.length + (arc.beats.length === 1 ? " event" : " events") + (last ? ", " + last : "") + " - read the story"));
  return card;
}

function turningPoints(beats) {
  const box = paper("section", "arcs fallback");
  box.append(paper("h2", null, "Recent turning points"));
  const list = paper("ol", "plain");
  for (const b of beats) {
    const li = el("li");
    li.append(paper("span", "when", proseDate(b.date)), document.createTextNode(" " + b.text + " "), subjectChips(b.subjects));
    list.append(li);
  }
  box.append(list);
  return box;
}

// "Holds A, Holds B, Holds C" reads as "Holds A, B and C"; long lists end "and 3 more".
function titleLine(titles) {
  const holds = titles.every((t) => t.startsWith("Holds "));
  const bare = holds ? titles.map((t) => t.slice(6)) : titles;
  const shown = bare.slice(0, 3);
  const rest = bare.length - shown.length;
  const list = shown.length > 1 && rest === 0 ? shown.slice(0, -1).join(", ") + " and " + shown[shown.length - 1] : shown.join(", ") + (rest ? " and " + rest + " more" : "");
  return (holds ? "Holds " : "") + list;
}

// Several claims against one holder become one want: "Wants to win A and B from X."
function mergeGoals(goals) {
  const out = [];
  const byHolder = new Map();
  for (const g of goals) {
    const m = /^Wants to win (.+) from (.+?)\.?$/.exec(g);
    if (!m) { out.push(g); continue; }
    if (!byHolder.has(m[2])) { byHolder.set(m[2], []); out.push({ holder: m[2] }); }
    byHolder.get(m[2]).push(m[1]);
  }
  return out.map((x) => {
    if (typeof x === "string") return x;
    const what = byHolder.get(x.holder);
    const joined = what.length > 1 ? what.slice(0, -1).join(", ") + " and " + what[what.length - 1] : what[0];
    return "Wants to win " + joined + " from " + x.holder + ".";
  });
}

function notableCard(n) {
  const card = paper("aside", "notable");
  if (!n) { card.append(paper("p", "muted", "No one stands out yet.")); return card; }
  card.append(paper("div", "kicker", "Featured"));
  const head = paper("div", "ncard");
  const portrait = paper("div", "portrait", String(n.name || "?").split(/\s+/).map((w) => w[0]).slice(0, 2).join(""));
  portrait.style.background = css(n.house_id === null || n.house_id === undefined ? [90, 90, 90] : houseRgb(n.house_id));
  const who = el("div");
  who.append(paper("h3", null, n.name || "Unnamed"));
  const bits = [];
  if (n.epithet) bits.push(n.epithet);
  if (n.species_name) bits.push(n.species_name);
  if (n.house_name || n.house) bits.push(n.house_name || n.house);
  const dead = n.living === false || n.alive === false;
  if (n.age !== undefined && n.age !== null) bits.push((dead ? "died aged " : "aged ") + n.age);
  who.append(paper("div", "meta", bits.join(" - ")));
  head.append(portrait, who);
  card.append(head);
  if (n.who) card.append(paper("p", "whoami", n.who));
  const titles = (n.titles || []).map((t) => (typeof t === "string" ? t : t.name)).filter(Boolean);
  if (titles.length) card.append(paper("p", "titles", titleLine(titles)));
  let wants = n.wants || n.desire || n.ambition || [];
  if (!Array.isArray(wants)) wants = [wants];
  // Hidden plans never reach the front page (the server drops them too).
  const goals = mergeGoals(wants.filter((g) => !(g && g.secret)).map((g) => (typeof g === "string" ? g : g.text)).filter(Boolean));
  if (goals.length) {
    const w = paper("div", "wants");
    w.append(paper("strong", null, dead ? "Wanted: " : "Wants now: "));
    const list = paper("ul", "plain goals");
    for (const g of goals.slice(0, 3)) list.append(paper("li", null, g));
    w.append(list);
    card.append(w);
  }
  const history = n.history || n.life || [];
  if (history.length) {
    const list = paper("ul", "plain history");
    for (const h of history) {
      const li = el("li");
      const text = typeof h === "string" ? h : h.text;
      li.append(paper("span", "when", typeof h === "string" ? "" : proseDate(h.date)), document.createTextNode(" " + text));
      list.append(li);
    }
    card.append(list);
  }
  if (n.id !== undefined && n.id !== null) {
    const follow = el("button", "Follow " + String(n.name || "").split(" ")[0]);
    follow.addEventListener("click", () => { startFollow("character", n.id); location.hash = "#/character/" + n.id; });
    card.append(follow);
  }
  return card;
}

function chapterList(title, chapters, empty) {
  const box = paper("section", "chapters");
  box.append(paper("h2", null, title));
  if (!chapters.length) { box.append(paper("p", "muted", empty)); return box; }
  for (const c of chapters) {
    const item = paper("div", "chapter");
    const range = c.end_turn === null || c.end_turn === undefined ? "since Year " + yearOfTurn(c.start_turn) : "Year " + yearOfTurn(c.start_turn) + " to " + yearOfTurn(c.end_turn);
    item.append(paper("div", "meta", range));
    const line = paper("div", "headline");
    line.append(eventLink(c.event_id, c.headline));
    item.append(line);
    box.append(item);
  }
  return box;
}

async function loadFeed(list) {
  const d = await api("/api/events?latest=40&types=" + FEED_TYPES.join(","));
  list.replaceChildren();
  for (const e of [...d.events].reverse()) {
    const li = el("li");
    li.append(paper("span", "when", proseDate(e.date)), document.createTextNode(" "), eventLink(e.id, e.text || e.type));
    list.append(li);
  }
  if (!d.events.length) list.append(paper("li", "muted", "Nothing has happened yet. Press Play."));
}

function detailsBox() {
  const box = el("details", null, "detailsbox");
  box.append(paper("summary", null, "Details: numbers and debug pages"));
  const t = el("table", null, "wartable");
  t.append(Object.assign(el("tr"), { innerHTML: "<th>Realm</th><th>Provinces</th><th>Treasury</th><th>Army</th><th>At war</th>" }));
  for (const r of [...S.realms.values()].sort((a, b) => b.province_count - a.province_count)) {
    const tr = el("tr");
    const name = el("td");
    name.append(refLink("realm", r.id, { label: r.name }));
    tr.append(name, el("td", r.province_count), el("td", r.treasury === undefined ? "-" : r.treasury), el("td", r.army_strength === undefined ? "-" : r.army_strength), el("td", r.at_war && r.at_war.length ? "yes" : "no"));
    t.append(tr);
  }
  box.append(t);
  const links = paper("p", "pagelinks");
  for (const [label, hash] of [["Wars", "#/wars"], ["Alliances", "#/alliances"], ["Factions", "#/factions"], ["Intrigue (debug truth)", "#/intrigue"], ["All story beats", "#/beats"], ["Peoples", "#/species"], ["Dynasties", "#/houses"], ["Titles", "#/titles"]]) {
    const a = el("a", label);
    a.href = hash;
    links.append(a, document.createTextNode("  "));
  }
  box.append(links);
  return box;
}

// ---- pages ----------------------------------------------------------------------------------------

async function pageStories() {
  setView("stories");
  const pane = $("stories-pane");
  const [d, ch] = await Promise.all([api("/api/stories"), api("/api/chapters").catch(() => ({ chapters: [], names: {} }))]);
  learnNames(d.names);
  learnNames(ch.names);
  S.stories = d;
  const page = paper("div", "page");
  const head = paper("header", "masthead");
  head.append(paper("h1", null, "The Chronicle"), paper("div", "dateline", proseDate(d.date) + " - what the world is talking about"));
  page.append(head);
  const grid = paper("div", "grid");
  const main = paper("div", "maincol");
  if (d.arcs.length) {
    const arcs = paper("section", "arcs");
    arcs.append(paper("h2", null, "Running stories"));
    d.arcs.slice(0, 7).forEach((a, i) => arcs.append(arcCard(a, i === 0)));
    main.append(arcs);
    if ((d.ended_arcs || []).length) {
      const ended = paper("section", "arcs ended");
      ended.append(paper("h2", null, "Recently concluded"));
      d.ended_arcs.slice(0, 4).forEach((a) => ended.append(arcCard(a, false)));
      main.append(ended);
    }
  } else if (d.beats.length) {
    main.append(turningPoints(d.beats));
  } else {
    main.append(paper("section", "arcs"), paper("p", "muted quiet", "The world is young and quiet. Press Play and the first stories will gather here."));
  }
  const reigns = ch.chapters.filter((c) => c.kind === "reign").slice(0, 8);
  const wars = ch.chapters.filter((c) => c.kind === "war").slice(0, 8);
  const cols = paper("div", "chapcols");
  cols.append(chapterList("Reigns", reigns, "No reigns recorded yet."), chapterList("Wars", wars, "No wars yet."));
  main.append(paper("h2", "sect", "The chronicle, in chapters"), cols);
  const rail = paper("div", "rail");
  rail.append(notableCard(d.notable));
  const feedBox = paper("section", "feedbox");
  feedBox.append(paper("h2", null, "Latest"));
  const list = paper("ul", "plain feedlist");
  feedBox.append(list);
  rail.append(feedBox);
  grid.append(main, rail);
  page.append(grid, detailsBox());
  pane.replaceChildren(page);
  await loadFeed(list).catch(showError);
}

async function pageArc(id) {
  setView("stories");
  if (!S.stories) { const d = await api("/api/stories"); learnNames(d.names); S.stories = d; }
  const arc = [...(S.stories.arcs || []), ...(S.stories.ended_arcs || [])].find((a) => String(a.id) === String(id));
  const pane = $("stories-pane");
  const page = paper("div", "page narrow");
  const back = el("a", "Back to the front page");
  back.href = "#/stories";
  page.append(back);
  if (!arc) { page.append(paper("p", "muted", "That story has faded from view.")); pane.replaceChildren(page); return; }
  page.append(paper("div", "kicker " + (arc.status || "running"), arcKicker(arc)));
  page.append(paper("h1", "arctitle", arc.title || "An untitled story"), paper("p", "summary lead", arcSummary(arc)));
  const subj = subjectChips(arc.subjects || arc.people);
  if (subj.children.length) page.append(subj);
  const story = paper("ol", "storybeats");
  (arc.beats || []).forEach((b, i) => {
    const li = el("li", null, i === arc.turning_point && (arc.beats || []).length > 2 ? "turning" : "");
    if (li.classList.contains("turning")) li.append(paper("div", "kicker", "The turning point"));
    li.append(paper("div", "when", proseDate(b.date)), paper("p", null, b.text), subjectChips(b.subjects));
    for (const eid of b.cause_events || []) li.append(eventLink(eid, "[source]"));
    story.append(li);
  });
  page.append(story);
  pane.replaceChildren(page);
}

// ---- the peoples: species at a glance, the land each holds and its tribes ---------------------

async function pageSpecies() {
  const [d, tribes] = await Promise.all([
    api("/api/species"),
    api("/api/events?types=tribe.settled,monster.promoted&latest=40"),
  ]);
  learnNames(d.names);
  const kinds = { civilised: "people", beast: "beast", monster: "monster" };
  const table = el("table", null, "wartable");
  table.append(Object.assign(el("tr"), { innerHTML: "<th>Species</th><th>Kind</th><th>Alive</th><th>Ever named</th><th>Share</th><th>Land held</th><th>Tribes</th><th>Wild</th>" }));
  for (const x of d.species) {
    const tr = el("tr");
    tr.append(el("td", d.names["species:" + x.species] || x.species), el("td", kinds[x.kind] || x.kind), el("td", x.alive), el("td", x.named_total), el("td", Math.round(x.share * 100) + "%"), el("td", x.holds_land), el("td", x.tribes), el("td", x.wild));
    table.append(tr);
  }
  const nodes = [section("Peoples, by living numbers", table)];
  const ul = el("ul", null, "events");
  for (const e of [...tribes.events].reverse()) {
    const li = el("li");
    li.append(el("span", shortDate(e.date), "when"), eventLink(e.id, e.text));
    ul.append(li);
  }
  nodes.push(section("Tribes and the chiefs who rose", tribes.events.length ? ul : el("span", "No tribe has risen yet.", "muted")));
  const map = el("a", "See the peoples on the map");
  map.href = "#/map/species";
  nodes.push(map);
  setPanel("Peoples", nodes);
}

Object.assign(ROUTES, {
  species: () => pageSpecies(),
  stories: () => pageStories(),
  arc: (id) => pageArc(id),
  // "#/map/species" opens the map already in that mode (a link a page or a person can share).
  map: (mode) => {
    setView("map");
    const radio = typeof mode === "string" ? document.querySelector('input[name="mode"][value="' + mode + '"]') : null;
    if (radio && !radio.checked) radio.click();
    return Promise.resolve();
  },
});

// Keep the front page fresh while the world runs, without losing the reader's place.
setInterval(() => {
  if (S.view !== "stories" || location.hash !== "#/stories" || document.hidden) return;
  const pane = $("stories-pane");
  const top = pane.scrollTop;
  pageStories().then(() => { pane.scrollTop = top; }).catch(() => {});
}, 12000);
