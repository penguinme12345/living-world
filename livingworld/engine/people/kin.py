"""Kinship and heir search. Pure reads over :class:`PeopleState` (mechanics, not decisions).

Heir order (D-24): the eldest living child, with lines represented (a dead child's eldest
descendant stands in); then siblings' lines; then the nearest house kin; then the nearest blood
kin. Spouses never inherit. Only living characters in court are eligible.
"""

from __future__ import annotations

from collections import deque

from livingworld.engine.people.state import Character, PeopleState

MAX_LINE_DEPTH = 6
BLOOD_DEPTH = 6
MAX_CANDIDATES = 12


def _sort_key(pref: str | None):  # type: ignore[no-untyped-def]
    def key(c: Character) -> tuple[int, int, int]:
        off = 0 if pref is None or c.sex == pref else 1
        return (off, c.birth_turn, c.id)

    return key


def line_heir(ps: PeopleState, cid: int, pref: str | None, depth: int = 0) -> int | None:
    """``cid`` if living in court, else the eldest living descendant of their line."""
    c = ps.characters[cid]
    if c.living:
        return cid
    if depth >= MAX_LINE_DEPTH:
        return None
    kids = sorted((ps.characters[k] for k in c.children), key=_sort_key(pref))
    for kid in kids:
        found = line_heir(ps, kid.id, pref, depth + 1)
        if found is not None:
            return found
    return None


def parents(ps: PeopleState, c: Character) -> list[int]:
    return [p for p in (c.father, c.mother) if p is not None]


def siblings(ps: PeopleState, c: Character) -> list[int]:
    seen: set[int] = set()
    for p in parents(ps, c):
        for k in ps.characters[p].children:
            if k != c.id:
                seen.add(k)
    return sorted(seen)


def ancestors(ps: PeopleState, cid: int, depth: int) -> set[int]:
    out: set[int] = set()
    frontier = [cid]
    for _ in range(depth):
        nxt = []
        for x in frontier:
            for p in parents(ps, ps.characters[x]):
                if p not in out:
                    out.add(p)
                    nxt.append(p)
        frontier = nxt
    return out


def close_kin(ps: PeopleState, a: int, b: int) -> bool:
    """True when one is the other's ancestor up to two generations, or they share a parent or
    grandparent (siblings and first cousins are barred from marrying)."""
    if a == b:
        return True
    aa, ab = ancestors(ps, a, 2), ancestors(ps, b, 2)
    return bool(aa & ab) or a in ab or b in aa


def blood_candidates(ps: PeopleState, start: int, exclude: set[int]) -> list[int]:
    """Living in-court blood kin by (distance, birth, id), through parent and child links."""
    dist = {start: 0}
    queue = deque([start])
    found: list[tuple[int, int, int]] = []
    while queue:
        x = queue.popleft()
        d = dist[x]
        if d >= BLOOD_DEPTH:
            continue
        c = ps.characters[x]
        for y in [*parents(ps, c), *c.children]:
            if y not in dist:
                dist[y] = d + 1
                queue.append(y)
                yc = ps.characters[y]
                if yc.living and y not in exclude:
                    found.append((d + 1, yc.birth_turn, y))
    found.sort()
    return [y for _, _, y in found]


def heir_candidates(ps: PeopleState, dead_id: int, pref: str | None) -> tuple[list[int], list[int]]:
    """``(child_lines, others)``: the living heirs of each child line in birth order, then the
    remaining candidates (sibling lines, house kin, blood kin) in order of preference."""
    dead = ps.characters[dead_id]
    key = _sort_key(pref)
    seen: set[int] = {dead_id}
    child_lines: list[int] = []
    for kid in sorted((ps.characters[k] for k in dead.children), key=key):
        h = line_heir(ps, kid.id, pref)
        if h is not None and h not in seen:
            seen.add(h)
            child_lines.append(h)
    others: list[int] = []

    def add(cid: int) -> None:
        if cid not in seen and ps.characters[cid].living:
            seen.add(cid)
            others.append(cid)

    for sib in sorted((ps.characters[s] for s in siblings(ps, dead)), key=key):
        h = line_heir(ps, sib.id, pref)
        if h is not None:
            add(h)
    if dead.house is not None:
        for m in sorted((ps.characters[m] for m in ps.houses[dead.house].members), key=key):
            add(m.id)
    if not child_lines and not others:
        for y in blood_candidates(ps, dead_id, seen):
            add(y)
    return child_lines, others[:MAX_CANDIDATES]
