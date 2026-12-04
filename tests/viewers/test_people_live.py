"""The people pages over a small real world: contracts validate, names resolve, chronicles read."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import pytest

from livingworld.api import LiveSession
from livingworld.contracts import (
    CharacterView,
    ChroniclePage,
    FamilyTree,
    HouseView,
    StateSnapshot,
    TitleView,
)
from tests.viewers.test_live_world import Client, start

pytestmark = pytest.mark.skipif(
    not hasattr(LiveSession, "chronicle"), reason="api has no people reads yet"
)

FALLBACK_NAME = re.compile(r"\b(character|house|title|realm|species) #\d+")


@pytest.fixture(scope="module")
def world() -> Iterator[Client]:
    gen = start()
    client = next(gen)
    client.post("/api/run/step", {"turns": 600})  # 50 years
    yield client
    next(gen, None)


def houses(world: Client) -> list[HouseView]:
    return [HouseView.from_dict(h) for h in world.get("/api/houses")["houses"]]


def test_houses_and_heads(world: Client) -> None:
    hs = houses(world)
    assert hs, "genesis creates houses"
    for h in hs:
        assert f"character:{h.founder}" in h.names
        assert h.living_members <= h.total_members
        if h.extinct_turn is None:
            assert h.head is not None and f"character:{h.head}" in h.names


def test_character_views_validate_and_names_cover_every_id(world: Client) -> None:
    checked = 0
    for h in houses(world)[:6]:
        members = world.get(f"/api/houses/{h.id}/members?living=0")["members"]
        for m in members[:4]:
            c = CharacterView.from_dict(world.get(f"/api/characters/{m['id']}"))
            for key in ("father", "mother", "spouse", "liege", "regent"):
                ref = getattr(c, key)
                assert ref is None or f"character:{ref}" in c.names, key
            for ref in [*c.children, *c.former_spouses, *c.wards]:
                assert f"character:{ref}" in c.names
            for ref in [*c.titles, *c.claims]:
                assert f"title:{ref}" in c.names
            assert f"species:{c.species}" in c.names
            assert c.skills == [] and set(c.aptitudes) == {
                "voice",
                "steel",
                "ledger",
                "shadow",
                "lore",
            }
            checked += 1
    assert checked >= 6


def test_family_tree_invariants(world: Client) -> None:
    h = max(houses(world), key=lambda x: x.total_members)
    tree = FamilyTree.from_dict(world.get(f"/api/characters/{h.founder}/family?up=0&down=12"))
    by_id = {m.id: m for m in tree.members}
    assert h.founder in by_id
    for m in tree.members:
        for parent in (m.father, m.mother):
            if parent is not None and parent in by_id:
                assert by_id[parent].birth_turn < m.birth_turn, "parents precede children"
        if m.spouse is not None and m.spouse in by_id:
            other = by_id[m.spouse]  # a widow's link is cleared; the dead keep theirs
            assert other.spouse == m.id or other.death_turn is not None or m.death_turn is not None
        assert f"character:{m.id}" in tree.names
    # no cycles: following parents always terminates
    for m in tree.members:
        seen, cur = set(), m
        while cur.father in by_id or cur.mother in by_id:
            assert cur.id not in seen
            seen.add(cur.id)
            cur = by_id[cur.father if cur.father in by_id else cur.mother]


def test_titles_form_a_hierarchy(world: Client) -> None:
    titles = [TitleView.from_dict(t) for t in world.get("/api/titles")["titles"]]
    by_id = {t.id: t for t in titles}
    assert {t.tier for t in titles} == {"hold", "march", "crown"}
    for t in titles:
        assert t.holder is not None, "no vacant titles"
        if t.liege is not None:
            assert t.liege in by_id
        else:
            assert t.tier == "crown" or t.realm is not None
    state = StateSnapshot.from_dict(world.get("/api/state"))
    assert len(state.titles) == len(titles)
    held = [p for p in state.provinces if p.owner is not None]
    assert held and all(p.holder is not None for p in held)
    assert any(p.population > 0 for p in state.provinces)


def test_chronicle_lines_render_and_exist(world: Client) -> None:
    for h in houses(world)[:5]:
        page = ChroniclePage.from_dict(world.get(f"/api/houses/{h.id}/chronicle?limit=200"))
        assert page.house == h.id
        turns = [ln.turn for ln in page.lines]
        assert turns == sorted(turns)
        for line in page.lines:
            assert not FALLBACK_NAME.search(line.text), line.text
            assert "{" not in line.text and "?" not in line.text, line.text
            ev = world.get(f"/api/events/{line.event_id}")
            assert ev["id"] == line.event_id


def test_house_feed_and_follow_feed(world: Client) -> None:
    h = houses(world)[0]
    feed = world.get(f"/api/events?actor=house:{h.id}&latest=30")["events"]
    assert feed and all(
        any(a["kind"] == "house" and a["id"] == h.id for a in e["actors"]) for e in feed
    )
    follow = world.get(f"/api/events?actor=character:{h.founder}&latest=30")["events"]
    assert follow
    for e in feed + follow:
        assert not FALLBACK_NAME.search(e["text"]), e["text"]


def test_every_event_text_resolves_names(world: Client) -> None:
    events: list[dict[str, Any]] = world.all_events()
    types = {e["type"] for e in events}
    assert {"character.born", "character.died", "title.passed"} <= types
    bad = [e["text"] for e in events if FALLBACK_NAME.search(e["text"])]
    assert not bad[:3], bad[:3]
