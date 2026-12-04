"""Mechanics shared by the economy, war and military systems and by the Knowledge truth source:
building table, province graph travel times, side lookups and strength estimates. No RNG, no
events; everything reads world state."""

from __future__ import annotations

import heapq
import json
from functools import lru_cache
from importlib import resources
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from livingworld.engine.politics.state import Army, War
    from livingworld.engine.state import World

MAX_BUILDINGS = 3


@lru_cache(maxsize=1)
def tuning() -> dict[str, Any]:
    text = resources.files("livingworld.engine.data").joinpath("politics.json").read_text("utf-8")
    return json.loads(text)


BUILDINGS: dict[str, dict[str, Any]] = tuning()["buildings"]


def side_of_army(war: War, army: Army) -> int:
    side = war.side_of(army.party)
    if side is None:
        raise ValueError(f"army {army.id} party {army.party} is not in war {war.id}")
    return side


def slots(p: Any) -> int:
    return min(MAX_BUILDINGS, 1 + p.development // 4)


def province_tax(p: Any) -> int:
    """Yearly tax of a province (0 while occupied)."""
    if p.occupier is not None:
        return 0
    t = tuning()["economy"]
    market = 1.0 + t["market_bonus"] * p.buildings.count("market")
    base = p.population / t["pop_per_gold"] * (t["tax_base"] + t["tax_per_dev"] * p.development)
    return int(base * market * (1.0 - p.devastation))


def realm_provinces(world: World, realm: int) -> list[int]:
    return [p.id for p in world.provinces if p.owner == realm]


def crowns_of(world: World, cid: int) -> list[int]:
    """Crown title ids held by character ``cid`` (his polity), ascending."""
    ps = world.people
    return sorted(t for t in ps.characters[cid].titles if ps.titles[t].tier == 2)


def crown_realm(world: World, title: int) -> int | None:
    return world.people.titles[title].realm


def title_of_province_owner(world: World, pid: int) -> int | None:
    owner = world.provinces[pid].owner
    return None if owner is None else world.realms[owner].title


def province_side(world: World, war: War, pid: int) -> int | None:
    t = title_of_province_owner(world, pid)
    return None if t is None else war.side_of(t)


def side_provinces(world: World, titles: list[int]) -> list[int]:
    realms = {world.people.titles[t].realm for t in titles}
    return [p.id for p in world.provinces if p.owner in realms]


def levy_capacity(world: World, titles: list[int]) -> int:
    return sum(world.provinces[p].manpower for p in side_provinces(world, titles))


def hop_time(world: World, dst: int) -> int:
    return 2 if world.provinces[dst].terrain in ("mountains", "marsh") else 1


def route(world: World, src: int, dst: int, start_turn: int) -> list[list[int]] | None:
    """Cheapest march over the province graph as ``[[province, arrive_turn], ...]`` (excluding
    ``src``), or None if unreachable. Ties break on province id, so it is deterministic."""
    if src == dst:
        return []
    best = {src: 0}
    prev: dict[int, int] = {}
    heap = [(0, src)]
    while heap:
        d, u = heapq.heappop(heap)
        if d > best.get(u, 1 << 30):
            continue
        if u == dst:
            break
        for v in world.provinces[u].neighbours:
            nd = d + hop_time(world, v)
            if nd < best.get(v, 1 << 30):
                best[v] = nd
                prev[v] = u
                heapq.heappush(heap, (nd, v))
    if dst not in best:
        return None
    path = [dst]
    while path[-1] != src:
        path.append(prev[path[-1]])
    path.reverse()
    out = []
    for pid in path[1:]:
        out.append([pid, start_turn + best[pid]])
    return out


def travel_time(world: World, src: int, dst: int) -> int | None:
    r = route(world, src, dst, 0)
    return None if r is None else (r[-1][1] if r else 0)


def fort_level(p: Any) -> int:
    return p.buildings.count("fort")


def annual_income(world: World, cid: int) -> int:
    return world.people.characters[cid].income
