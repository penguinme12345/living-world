// Family tree layout and SVG drawing. Pure functions over a FamilyTree document
// ({members: [CharacterBrief]}); the engine never computes x/y, so layout stays a viewer concern.
"use strict";

const TREE = { w: 104, h: 38, gapX: 14, gapY: 64, pad: 12 };

// Generation of every member: parents' max + 1; a person without parents in the set takes the
// generation of a spouse who has them (married-in), else 0.
function treeGenerations(members) {
  const byId = new Map(members.map((m) => [m.id, m]));
  const parentsOf = (m) => [m.father, m.mother].filter((p) => p !== null && p !== undefined && byId.has(p));
  const gen = new Map();
  for (const m of members) gen.set(m.id, 0);
  for (let pass = 0; pass < members.length + 2; pass++) {
    let changed = false;
    for (const m of members) {
      const ps = parentsOf(m);
      let g = gen.get(m.id);
      if (ps.length) {
        g = Math.max(...ps.map((p) => gen.get(p))) + 1;
      } else if (m.spouse !== null && m.spouse !== undefined && byId.has(m.spouse)) {
        const sp = byId.get(m.spouse);
        if (parentsOf(sp).length) g = gen.get(sp.id);
      }
      if (g !== gen.get(m.id)) { gen.set(m.id, g); changed = true; }
    }
    if (!changed) break;
  }
  return gen;
}

// Returns {nodes: [{m, x, y, gen}], links: [{x1,y1,x2,y2,kind}], width, height, generations}.
function layoutTree(members) {
  const byId = new Map(members.map((m) => [m.id, m]));
  const gen = treeGenerations(members);
  const inSet = (id) => id !== null && id !== undefined && byId.has(id);
  const hasParents = (m) => inSet(m.father) || inSet(m.mother);
  const kids = new Map(members.map((m) => [m.id, []]));
  for (const m of members) {
    const owner = inSet(m.father) ? m.father : inSet(m.mother) ? m.mother : null;
    if (owner !== null) kids.get(owner).push(m);
  }
  for (const list of kids.values()) list.sort((a, b) => a.birth_turn - b.birth_turn || a.id - b.id);

  const placed = new Set();
  // A unit is a person plus a current spouse who is not a bloodline member themselves.
  function unit(p) {
    const sp = inSet(p.spouse) ? byId.get(p.spouse) : null;
    const spouse = sp && !placed.has(sp.id) && !hasParents(sp) ? sp : null;
    return spouse ? [p, spouse] : [p];
  }
  function build(p) {
    const members_ = unit(p);
    for (const m of members_) placed.add(m.id);
    const children = [];
    for (const m of members_) for (const c of kids.get(m.id)) if (!placed.has(c.id)) children.push(c);
    const subs = [];
    for (const c of children) { if (!placed.has(c.id)) subs.push(build(c)); }
    const own = members_.length * TREE.w + (members_.length - 1) * 6;
    const kidsW = subs.reduce((s, x) => s + x.width, 0) + Math.max(0, subs.length - 1) * TREE.gapX;
    return { members: members_, subs, width: Math.max(own, kidsW), own, gen: gen.get(p.id) };
  }
  const roots = members.filter((m) => !hasParents(m)).sort((a, b) => a.birth_turn - b.birth_turn || a.id - b.id);
  const trees = [];
  for (const r of roots) if (!placed.has(r.id)) trees.push(build(r));
  for (const m of members) if (!placed.has(m.id)) trees.push(build(m)); // safety: cycles / strays

  const nodes = [];
  const links = [];
  let maxGen = 0;
  function place(t, left) {
    const cx = left + t.width / 2;
    const y = TREE.pad + t.gen * (TREE.h + TREE.gapY);
    maxGen = Math.max(maxGen, t.gen);
    let x = cx - t.own / 2;
    const centres = [];
    for (const m of t.members) {
      nodes.push({ m, x, y, gen: t.gen });
      centres.push(x + TREE.w / 2);
      x += TREE.w + 6;
    }
    if (t.members.length === 2) links.push({ x1: centres[0] + TREE.w / 2, y1: y + TREE.h / 2, x2: centres[1] - TREE.w / 2, y2: y + TREE.h / 2, kind: "marriage" });
    const midX = t.members.length === 2 ? (centres[0] + centres[1]) / 2 : centres[0];
    let cl = cx - t.subs.reduce((s, x2) => s + x2.width, 0) / 2 - Math.max(0, t.subs.length - 1) * TREE.gapX / 2;
    for (const s of t.subs) {
      const sub = place(s, cl);
      const barY = y + TREE.h + TREE.gapY / 2;
      links.push({ x1: midX, y1: y + TREE.h, x2: midX, y2: barY, kind: "child" });
      links.push({ x1: midX, y1: barY, x2: sub.x, y2: barY, kind: "child" });
      links.push({ x1: sub.x, y1: barY, x2: sub.x, y2: sub.top, kind: "child" });
      cl += s.width + TREE.gapX;
    }
    return { x: members_center(t, left), top: y };
  }
  function members_center(t, left) {
    // x where the parent connector should land: the centre of the first member of the unit
    return left + t.width / 2 - t.own / 2 + TREE.w / 2;
  }
  let cursor = TREE.pad;
  for (const t of trees) { place(t, cursor); cursor += t.width + TREE.gapX * 2; }
  return {
    nodes, links, generations: maxGen + 1,
    width: Math.max(cursor - TREE.gapX * 2 + TREE.pad, 2 * TREE.pad + TREE.w),
    height: TREE.pad * 2 + (maxGen + 1) * TREE.h + maxGen * TREE.gapY,
  };
}

function svgEl(tag, attrs, text) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
  if (text !== undefined) n.textContent = text;
  return n;
}

// opts: {houseId, headId, houseNames, onlyRecent, namesOf(id), houseHue(id), yearOf(turn)}
function drawTree(doc, opts) {
  const members = doc.members || [];
  let shown = members;
  let note = "";
  if (opts.recent) {
    const gens = treeGenerations(members);
    const top = Math.max(0, ...gens.values());
    if (top + 1 > opts.recent) {
      const cut = top + 1 - opts.recent;
      shown = members.filter((m) => gens.get(m.id) >= cut);
      note = "showing the last " + opts.recent + " of " + (top + 1) + " generations";
    }
  }
  const lay = layoutTree(shown);
  const svg = svgEl("svg", { width: lay.width, height: lay.height, class: "tree", role: "img" });
  for (const l of lay.links) {
    svg.append(svgEl("line", { x1: l.x1, y1: l.y1, x2: l.x2, y2: l.y2, class: "tl " + l.kind }));
  }
  for (const n of lay.nodes) {
    const m = n.m;
    const married = m.house !== opts.houseId;
    const g = svgEl("g", { class: "tn" + (m.death_turn !== null && m.death_turn !== undefined ? " dead" : "") + (married ? " married-in" : ""), transform: "translate(" + n.x + "," + n.y + ")" });
    g.append(svgEl("title", {}, m.name + (opts.yearOf ? " (" + opts.yearOf(m.birth_turn) + (m.death_turn !== null && m.death_turn !== undefined ? " - " + opts.yearOf(m.death_turn) : "") + ")" : "")));
    const rect = svgEl("rect", { width: TREE.w, height: TREE.h, rx: 4, class: "tr " + (m.sex === "female" ? "f" : "m") });
    if (!married && opts.houseHue) rect.style.stroke = opts.houseHue(m.house);
    g.append(rect);
    g.append(svgEl("text", { x: 6, y: 15, class: "tname" }, clip(m.name, 15)));
    const years = opts.yearOf ? opts.yearOf(m.birth_turn) + (m.death_turn !== null && m.death_turn !== undefined ? "-" + opts.yearOf(m.death_turn) : "-") : "";
    g.append(svgEl("text", { x: 6, y: 30, class: "tyears" }, years));
    if (m.id === opts.headId) g.append(svgEl("text", { x: TREE.w - 14, y: 14, class: "tmark" }, "★"));
    if (opts.founderOf && opts.founderOf.has(m.id)) {
      const mark = svgEl("text", { x: TREE.w - 14, y: 30, class: "tmark branch" }, "⑂");
      mark.append(svgEl("title", {}, "Founder of " + (opts.namesOf ? opts.namesOf(opts.founderOf.get(m.id)) : "an offshoot")));
      mark.addEventListener("click", (e) => { e.stopPropagation(); location.hash = "#/house/" + opts.founderOf.get(m.id); });
      g.append(mark);
    }
    g.addEventListener("click", () => { location.hash = "#/character/" + m.id; });
    svg.append(g);
  }
  return { svg, note, generations: lay.generations, shownCount: lay.nodes.length };
}

function clip(s, n) { return s.length > n ? s.slice(0, n - 1) + "…" : s; }
