"""Step 3a (economy) and 3b (war): scenario tests built through emitted events, replay and save
round trips, reducer rejects, invariants and the pure minds."""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

import pytest

from livingworld.api import LiveSession, WorldReader
from livingworld.contracts import EntityRef
from livingworld.engine import Simulation, persist, rebuild_from_log
from livingworld.engine.events import EventSink, TurnContext
from livingworld.engine.knowledge import Belief, Fact, Knowledge
from livingworld.engine.reducers import ReducerError
from livingworld.metrics.political import political_stats
from livingworld.metrics.stories import detect_beats
from livingworld.minds import war as war_mind
from tests.worlds import small_config

SEED = 3
YEARS = 60


@cache
def _run(seed: int = SEED, years: int = YEARS):
    sim = Simulation.create(small_config(seed), commit_every=12)
    sim.step(12 * years)
    sim.flush()
    return sim, list(sim.store.iter_all())


def _types(events) -> set[str]:
    return {e.type for e in events}


def test_a_small_world_has_wars_battles_and_money() -> None:
    seen: set[str] = set()
    for seed in (3, 5, 7, 9):
        _, ev = _run(seed, 100)
        seen |= _types(ev)
    for t in ("war.declared", "war.ended", "army.raised", "battle.fought", "siege.fell",
              "building.completed", "treasury.settled", "realm.year_tallied",
              "treasury.inherited", "title.passed"):  # fmt: skip
        assert t in seen, t


def test_replay_of_the_log_reproduces_state_with_wars() -> None:
    sim, ev = _run()
    assert any(e.type == "war.declared" for e in ev)
    rebuilt = rebuild_from_log(sim.world.config, sim.store, sim.turn)
    assert rebuilt.state_hash() == sim.state_hash()


def test_save_and_continue_equals_a_straight_run(tmp_path: Path) -> None:
    cfg = small_config(SEED)
    turns = 12 * 40
    with Simulation.create(cfg, tmp_path / "a", commit_every=12) as sim:
        sim.step(turns)
        sim.save()
        want, digest = sim.state_hash(), sim.store.digest()
    with Simulation.create(cfg, tmp_path / "b", commit_every=12) as sim:
        sim.step(12 * 17 + 5)  # mid-war saves are the interesting case
        sim.save()
    with Simulation.open(tmp_path / "b") as sim:
        sim.step(turns - (12 * 17 + 5))
        sim.save()
        assert sim.state_hash() == want and sim.store.digest() == digest
    assert persist.load_world(tmp_path / "b").state_hash() == want


def test_v1_saves_still_load(tmp_path: Path) -> None:
    cfg = small_config(SEED)
    with Simulation.create(cfg, tmp_path / "w", commit_every=12) as sim:
        sim.step(24)
        sim.save()
    path = tmp_path / "w" / persist.WORLD_JSON
    data = json.loads(path.read_text(encoding="utf-8"))
    data["schema_version"] = 1
    data["state"].pop("politics", None)
    path.write_text(json.dumps(data), encoding="utf-8")
    world = persist.load_world(tmp_path / "w")  # no state-hash check for v1
    assert world.politics.wars == []


def test_invariants_hold_through_conquest() -> None:
    sim, ev = _run(5, 150)
    ps = sim.world.people
    for t in ps.titles:
        if t.tier == 2:
            assert t.holder is not None, f"landless crown {t.id}"
    for p in sim.world.provinces:
        top = ps.titles[p.id]
        for _ in range(8):
            if top.liege is None:
                break
            top = ps.titles[top.liege]
        assert p.owner == top.realm, f"owner mismatch in {p.id}"
    for t in ps.titles:
        if t.holder is not None:
            assert ps.characters[t.holder].living
    assert any(e.details.get("reason") == "conquest" for e in ev if e.type == "title.passed")


def test_battle_deaths_precede_succession() -> None:
    _, ev = _run(5, 150)
    died = {e.details["character"]: e.id for e in ev if e.type == "character.died"}
    for e in ev:
        if e.type == "title.passed" and e.details.get("reason") in ("inheritance", "partition"):
            prev = e.details.get("from")
            if prev in died:
                assert died[prev] < e.id


def test_every_war_event_names_its_war() -> None:
    _, ev = _run()
    for e in ev:
        if e.type.startswith(("war.", "army.", "battle.", "siege.")):
            assert any(a.kind == "war" for a in e.actors), e.type


def test_gold_is_conserved_by_transfers() -> None:
    _sim, ev = _run()
    for e in ev:
        if e.type == "treasury.transferred":
            assert e.details["from"] != e.details["to"] and e.details["amount"] >= 0


# ---- reducer rejects ---------------------------------------------------------------------------


def _bad(sim: Simulation, system: str, etype: str, details: dict, **kw) -> None:
    before = (sim.state_hash(), sim.world.next_event_id)
    ctx = TurnContext(sim.world, sim.turn, system, EventSink())
    with pytest.raises(ReducerError):
        ctx.emit(etype, details=details, **kw)
    assert (sim.state_hash(), sim.world.next_event_id) == before


def test_reducers_reject_nonsense() -> None:
    with Simulation.create(small_config(8)) as sim:
        _bad(sim, "war", "treasury.transferred", {"from": 0, "to": 0, "amount": 5, "reason": "x"})
        _bad(sim, "war", "treasury.transferred", {"from": 0, "to": 1, "amount": -5, "reason": "x"})
        _bad(sim, "war", "war.declared",
             {"war": 0, "name": "x", "kind": "claim", "pretext": "none",
              "attackers": [], "defenders": [], "goal": [], "score": 0})  # fmt: skip
        _bad(sim, "war", "war.declared",
             {"war": 7, "name": "x", "kind": "claim", "pretext": "none",
              "attackers": [0], "defenders": [1], "goal": [], "score": 0})  # fmt: skip
        _bad(sim, "military", "prisoner.taken", {"prisoner": 0, "captor": 0, "war": 0})
        _bad(sim, "military", "army.raised",
             {"army": 0, "war": 9, "party": 0, "owner": 0, "commander": None,
              "strength": 10, "muster": 0, "sources": []})  # fmt: skip
        _bad(
            sim,
            "war",
            "province.liberated",
            {"province": 0, "war": 0},
            place=EntityRef(kind="province", id=0),
        )  # not occupied


# ---- minds are pure functions of what they believe --------------------------------------------


class _Liar(Knowledge):
    def __init__(self, table: dict) -> None:
        self.table = table

    def believes(self, fact: Fact) -> Belief | None:
        key = (fact.kind, fact.subject, fact.arg)
        return Belief(self.table[key], 0.5, "rumour") if key in self.table else None


def test_war_mind_follows_beliefs_not_truth() -> None:
    k = _Liar({
        ("traits", 1, None): ("bold",), ("aptitude", 1, "steel"): 8, ("gold", 1, None): 900,
        ("income", 1, None): 300, ("neighbour_titles", 10, None): (11,),
        ("holder", 11, None): 2, ("wars_of", 11, None): (), ("strength", 10, None): 2000,
        ("strength", 11, None): 900, ("pretexts", 1, 11): (("claim", (4,)),),
        ("opinion", 1, 2): 0, ("province_count", 11, None): 4, ("province_count", 10, None): 6,
    })  # fmt: skip
    intent = war_mind.choose_war(k, 1, 10, act_roll=0.0, opportunism_ok=False)
    assert intent is not None and intent.target == 11 and intent.pretext == "claim"
    k.table[("strength", 11, None)] = 5000  # told the neighbour is far stronger: stays home
    assert war_mind.choose_war(k, 1, 10, act_roll=0.0, opportunism_ok=False) is None
    assert war_mind.choose_war(k, 1, 10, act_roll=0.9, opportunism_ok=False) is None


# ---- api, story beats, metrics ----------------------------------------------------------------


def test_api_reads_politics_economy_and_beats(tmp_path: Path) -> None:
    with LiveSession.create(3, tmp_path / "w") as s:
        s.advance(12 * 70)
        s.save()
        snap = s.politics()
        assert snap.wars and len(snap.armies) <= 200
        pol = snap.to_dict()
        assert pol["names"]
        st = s.state()
        assert any(r.at_war or r.treasury for r in st.realms)
        assert any(p.buildings for p in st.provinces)
        eco = s.economy(0)
        assert eco is not None and eco.history and eco.treasury == st.realms[0].treasury
        beats = s.story_beats()
        assert beats.beats and all(b.cause_events for b in beats.beats)
        assert s.story_beats(after_turn=12 * 70).beats == []
        assert s.economy(10_000) is None and s.war(10_000) is None
        assert s.character(st.realms[0].ruler).gold == st.realms[0].treasury
        a = snap.armies[0] if snap.armies else None
        if a is not None:
            assert a.state in ("idle", "marching", "besieging")
    with WorldReader.open(tmp_path / "w") as r:
        assert r.politics().wars and r.economy(0) is not None


def test_story_beats_are_a_pure_function_of_the_log() -> None:
    _, ev = _run()
    names = lambda k, i: f"{k}{i}"  # noqa: E731
    assert detect_beats(ev, names) == detect_beats(list(ev), names)
    assert not any(e.type.startswith("story.") for e in ev)


def test_political_stats_read_the_log() -> None:
    _, ev = _run()
    st = political_stats(ev, YEARS)
    by_kind = st["wars_by_kind"]
    internal = sum(by_kind.get(k, 0) for k in ("revolt", "uprising", "independence"))
    assert st["wars"] == sum(1 for e in ev if e.type == "war.declared") - internal
    assert st["ratio_p95"] is None or st["ratio_p95"] >= st["ratio_p05"]
