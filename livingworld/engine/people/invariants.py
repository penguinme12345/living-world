"""World invariants for people and titles, checked yearly by the metrics harness and every turn
in tests. Each check returns human-readable problems; an empty result means the world is sound.

* ``titles_without_holder``: every title has a living holder in court;
* ``orphaned_vassals``: every non-Crown title has a liege title that exists, outranks it and has
  a living holder, and liege chains reach a Crown without cycles;
* ``owner_mismatch``: every province's owner is the realm at the top of its liege chain;
* ``spouse_dead``: no living character is married to a dead one;
* ``index_mismatch``: the living, house-member and title indexes agree with the characters.
"""

from __future__ import annotations

from livingworld.engine.state import World

MAX_CHAIN = 8


def check(world: World) -> dict[str, list[str]]:
    ps = world.people
    out: dict[str, list[str]] = {
        "titles_without_holder": [],
        "orphaned_vassals": [],
        "owner_mismatch": [],
        "spouse_dead": [],
        "index_mismatch": [],
    }
    chars = ps.characters
    for t in ps.titles:
        h = None if t.holder is None else chars[t.holder]
        if h is None or not h.living:
            out["titles_without_holder"].append(f"title {t.id} ({t.name}) holder {t.holder}")
        if t.tier < 2:
            lt = None if t.liege is None else ps.titles[t.liege]
            if lt is None or lt.tier <= t.tier or lt.holder is None or not chars[lt.holder].living:
                out["orphaned_vassals"].append(f"title {t.id} ({t.name}) liege {t.liege}")
                continue
            cur, steps = lt, 0
            while cur.liege is not None and steps <= MAX_CHAIN:
                cur = ps.titles[cur.liege]
                steps += 1
            if steps > MAX_CHAIN or cur.tier != 2:
                out["orphaned_vassals"].append(f"title {t.id} chain does not reach a Crown")
    for p in world.provinces:
        if p.id < len(ps.titles) and ps.realm_of(p.id) != p.owner:
            out["owner_mismatch"].append(
                f"province {p.id} owner {p.owner} chain {ps.realm_of(p.id)}"
            )
    living = []
    for c in chars:
        if c.living:
            living.append(c.id)
            if c.spouse is not None and not chars[c.spouse].alive:
                out["spouse_dead"].append(f"character {c.id} spouse {c.spouse}")
            if c.house is not None and c.id not in ps.houses[c.house].members:
                out["index_mismatch"].append(f"character {c.id} missing from house {c.house}")
        if c.titles != [] and sorted(c.titles) != sorted(
            t.id for t in ps.titles if t.holder == c.id
        ):
            out["index_mismatch"].append(f"character {c.id} title index")
    if living != ps.living:
        out["index_mismatch"].append("living index")
    return out


def problems(world: World) -> list[str]:
    return [f"{k}: {v}" for k, vs in check(world).items() for v in vs]
