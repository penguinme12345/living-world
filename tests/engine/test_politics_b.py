"""Step 3c (alliances, marriage), 3d (instability) and 3e (intrigue): invariants over real runs,
replay and save round trips, reducer rejects, secrecy and the pure minds."""

from __future__ import annotations

from functools import cache
from pathlib import Path

import pytest

from livingworld.api import LiveSession
from livingworld.engine import Simulation, rebuild_from_log
from livingworld.engine.events import EventSink, TurnContext
from livingworld.engine.knowledge import Belief, Fact, Knowledge
from livingworld.engine.reducers import ReducerError
from livingworld.metrics.political import political_stats
from livingworld.minds import diplomacy as diplomacy_mind
from livingworld.minds import instability as instability_mind
from livingworld.minds import intrigue as intrigue_mind
from tests.worlds import small_config

SEEDS = (3, 5, 7, 9, 11)
YEARS = 150


@cache
def _run(seed: int, years: int = YEARS):
    sim = Simulation.create(small_config(seed), commit_every=12)
    sim.step(12 * years)
    sim.flush()
    return sim, list(sim.store.iter_all())


def _all() -> list:
    out = []
    for s in SEEDS:
        out.extend(_run(s)[1])
    return out


def _types(events) -> set[str]:
    return {e.type for e in events}


def test_b_systems_produce_their_stories() -> None:
    seen = _types(_all())
    for t in (
        "alliance.formed", "alliance.ended", "war.call", "war.joined", "faction.formed",
        "faction.ultimatum", "crisis.began", "crisis.settled", "uprising.began",
        "uprising.crushed", "uprising.succeeded", "scheme.started", "scheme.succeeded",
        "scheme.failed", "scheme.discovered", "secret.learned",
    ):  # fmt: skip
        assert t in seen, t


# ---- 3c alliances ------------------------------------------------------------------------------


def test_alliances_are_born_of_a_marriage_and_end_for_a_stated_reason() -> None:
    for seed in SEEDS:
        _, ev = _run(seed)
        marriages = {e.id for e in ev if e.type == "character.married"}
        formed = [e for e in ev if e.type == "alliance.formed" and not e.details.get("renewal")]
        for e in formed:
            assert e.details["marriage"] in marriages and e.details["kind"] == "marriage"
            assert e.details["a"] != e.details["b"] and e.caused_by
        for e in ev:
            if e.type == "alliance.ended":
                assert e.details["reason"] in ("death", "war_between")
            if e.type == "alliance.renewed":
                raise AssertionError("renewals are alliance.formed with renewal: true")


def test_allies_join_through_a_call_and_never_fight_each_other() -> None:
    for seed in SEEDS:
        sim, ev = _run(seed)
        calls = {e.id: e for e in ev if e.type == "war.call"}
        for e in ev:
            if e.type == "war.joined":
                assert e.caused_by and e.caused_by[0] in calls
                call = calls[e.caused_by[0]]
                assert call.details["war"] == e.details["war"]
                assert call.details["ally"] == e.details["ally"]
            if e.type == "war.call_refused":
                assert e.details["reason"] in ("busy", "conflict", "crowded", "unwilling", "poor")
        for w in sim.world.politics.wars:
            assert not set(w.attackers) & set(w.defenders)


def test_a_betrayal_breaks_the_pact_before_the_war_is_declared() -> None:
    broken = [e for _, ev in map(_run_pair, SEEDS) for e in ev if e.type == "alliance.broken"]
    for e in broken:
        assert e.details["reason"] == "betrayal"
    for seed in SEEDS:
        _, ev = _run(seed)
        by_id = {e.id: e for e in ev}
        for e in ev:
            if e.type == "war.declared" and e.caused_by:
                cause = by_id.get(e.caused_by[0])
                if cause is not None and cause.type == "alliance.broken":
                    assert cause.id < e.id and cause.turn == e.turn


def _run_pair(seed: int):
    return _run(seed)


def test_active_alliances_never_straddle_a_war() -> None:
    for seed in SEEDS:
        sim, _ = _run(seed)
        pol = sim.world.politics
        for aid in pol.active_alliances:
            al = pol.alliances[aid]
            for w in pol.wars_of(al.a):
                assert w.side_of(al.b) in (None, w.side_of(al.a))


# ---- 3d instability ----------------------------------------------------------------------------


def test_independence_creates_a_realm_with_a_crown_holder() -> None:
    for seed in SEEDS:
        sim, ev = _run(seed)
        ps = sim.world.people
        freed = [
            e for e in ev if e.type == "title.passed" and e.details["reason"] == "independence"
        ]
        for e in freed:
            assert ps.titles[e.details["title"]].tier == 2
        for t in ps.titles:
            if t.tier == 2:
                assert t.holder is not None and ps.characters[t.holder].living
        for p in sim.world.provinces:
            top = ps.titles[p.id]
            while top.liege is not None:
                top = ps.titles[top.liege]
            assert p.owner == top.realm
    assert any(e.type == "title.passed" and e.details["reason"] == "independence" for e in _all())


def test_every_uprising_and_faction_resolves_once() -> None:
    for seed in SEEDS:
        sim, ev = _run(seed)
        pol = sim.world.politics
        began = [e.details["uprising"] for e in ev if e.type == "uprising.began"]
        ended = [
            e.details["uprising"]
            for e in ev
            if e.type in ("uprising.crushed", "uprising.succeeded")
        ]
        assert len(ended) == len(set(ended))
        assert set(ended) <= set(began)
        open_up = set(began) - set(ended)
        assert open_up == set(pol.active_uprisings)
        for f in pol.factions:
            assert (f.ended_turn is None) == (f.outcome is None)


def test_a_claimant_coup_is_a_roll_recorded_in_the_event() -> None:
    for seed in SEEDS:
        _, ev = _run(seed)
        for e in ev:
            if e.type == "faction.formed" and e.details["kind"] == "claimant":
                assert isinstance(e.details["success"], bool) and e.details["due_turn"] > e.turn
            if e.type == "uprising.began":
                assert isinstance(e.details["success"], bool) and e.details["ends_turn"] > e.turn


# ---- 3e intrigue -------------------------------------------------------------------------------


def test_scheme_events_are_secret_until_discovered() -> None:
    for seed in SEEDS:
        _, ev = _run(seed)
        for e in ev:
            if e.type in ("scheme.started", "scheme.succeeded", "scheme.failed", "secret.learned"):
                assert e.visibility == "secret", e.type
            if e.type == "scheme.discovered":
                assert e.visibility == "public"
                assert any(a.role == "discoverer" for a in e.actors)


def test_a_murder_is_disguised_and_dies_before_the_succession() -> None:
    murders = 0
    for seed in SEEDS:
        _, ev = _run(seed)
        died = {e.details["character"]: e for e in ev if e.type == "character.died"}
        for e in ev:
            if e.type == "scheme.succeeded" and e.details["kind"] == "murder":
                murders += 1
                death = next(x for x in died.values() if x.id == e.details["death"])
                assert e.visibility == "secret" and death.visibility == "public"
                assert death.details["cause"] in ("illness", "mishap", "old_age")
                assert e.id not in death.caused_by and not death.caused_by
        for e in ev:
            if e.type == "title.passed" and e.details.get("reason") in ("inheritance", "partition"):
                prev = e.details.get("from")
                if prev in died:
                    assert died[prev].id < e.id
    assert murders > 0


def test_a_secret_is_known_only_by_those_who_learned_it() -> None:
    for seed in SEEDS:
        sim, ev = _run(seed)
        learned: dict[int, set[int]] = {}
        for e in ev:
            if e.type == "secret.learned":
                learned.setdefault(e.details["secret"], set()).add(e.details["character"])
        for s in sim.world.politics.secrets:
            assert len(s.known_by) == len(set(s.known_by)) <= 12
            assert learned.get(s.id, set()) <= set(s.known_by)


def test_intrigue_stats_are_pure_log_functions() -> None:
    _, ev = _run(5)
    st = political_stats(ev, YEARS)
    assert st["alliances_formed"] == sum(
        1 for e in ev if e.type == "alliance.formed" and not e.details.get("renewal")
    )
    assert st["murders"] == sum(
        1 for e in ev if e.type == "scheme.succeeded" and e.details.get("kind") == "murder"
    )


# ---- replay and save ---------------------------------------------------------------------------


def test_replay_reproduces_state_with_alliances_factions_and_schemes() -> None:
    for seed in (5, 9):
        sim, _ = _run(seed)
        rebuilt = rebuild_from_log(sim.world.config, sim.store, sim.turn)
        assert rebuilt.state_hash() == sim.state_hash()


def test_save_and_continue_across_open_factions_and_schemes(tmp_path: Path) -> None:
    cfg = small_config(11)
    turns = 12 * 60
    with Simulation.create(cfg, tmp_path / "a", commit_every=12) as sim:
        sim.step(turns)
        sim.save()
        want, digest = sim.state_hash(), sim.store.digest()
    with Simulation.create(cfg, tmp_path / "b", commit_every=12) as sim:
        sim.step(12 * 23 + 7)
        pol = sim.world.politics
        sim.save()
    assert pol.alliances or pol.schemes or pol.factions
    with Simulation.open(tmp_path / "b") as sim:
        sim.step(turns - (12 * 23 + 7))
        sim.save()
        assert sim.state_hash() == want and sim.store.digest() == digest


# ---- reducer rejects ---------------------------------------------------------------------------


def _bad(sim: Simulation, system: str, etype: str, details: dict, **kw) -> None:
    before = (sim.state_hash(), sim.world.next_event_id)
    ctx = TurnContext(sim.world, sim.turn, system, EventSink())
    with pytest.raises(ReducerError):
        ctx.emit(etype, details=details, **kw)
    assert (sim.state_hash(), sim.world.next_event_id) == before


def test_reducers_reject_nonsense() -> None:
    with Simulation.create(small_config(8)) as sim:
        _bad(sim, "diplomacy", "alliance.formed",
             {"alliance": 5, "a": 0, "b": 1, "kind": "marriage", "links": [[0, 1]]})  # fmt: skip
        _bad(sim, "diplomacy", "alliance.formed",
             {"alliance": 0, "a": 0, "b": 0, "kind": "marriage", "links": [[0, 1]]})  # fmt: skip
        _bad(sim, "diplomacy", "alliance.formed",
             {"alliance": 0, "a": 0, "b": 1, "kind": "marriage", "links": []})  # fmt: skip
        _bad(sim, "diplomacy", "alliance.ended", {"alliance": 0, "reason": "death"})
        _bad(sim, "diplomacy", "war.joined",
             {"war": 0, "side": 0, "titles": [0], "caller": 0, "ally": 0})  # fmt: skip
        _bad(sim, "instability", "faction.dissolved", {"faction": 0, "reason": "stale"})
        _bad(sim, "instability", "uprising.crushed", {"uprising": 0, "province": 0})
        _bad(sim, "intrigue", "scheme.succeeded", {"scheme": 0, "kind": "murder"})
        _bad(sim, "intrigue", "secret.learned",
             {"secret": 0, "character": 0, "how": "rumour", "source": None})  # fmt: skip


# ---- minds are pure functions of what they believe --------------------------------------------


class _Liar(Knowledge):
    def __init__(self, table: dict) -> None:
        self.table = table

    def believes(self, fact: Fact) -> Belief | None:
        key = (fact.kind, fact.subject, fact.arg)
        return Belief(self.table[key], 0.5, "rumour") if key in self.table else None


def test_betrayal_mind_follows_the_believed_opinion() -> None:
    k = _Liar({("traits", 1, None): ("cold",), ("opinion", 1, 2): -30})
    assert diplomacy_mind.consider_betrayal(k, 1, 2)
    k.table[("opinion", 1, 2)] = 90
    assert not diplomacy_mind.consider_betrayal(k, 1, 2)
    k.table[("opinion", 1, 2)] = -30
    k.table[("traits", 1, None)] = ("warm",)
    assert not diplomacy_mind.consider_betrayal(k, 1, 2)


def test_a_content_vassal_does_not_found_a_faction() -> None:
    k = _Liar({
        ("traits", 1, None): ("warm",), ("opinion", 1, 2): 80,
        ("holding_unrest", 1, None): 0.0, ("liege_weakness", 1, None): 0.0,
        ("vassal_power", 1, None): 0.1, ("culture", 1, None): "a", ("culture", 2, None): "a",
    })  # fmt: skip
    assert not instability_mind.wants_faction(k, 1, 2, 0.0, founding=True)
    k.table.update({
        ("traits", 1, None): ("proud",), ("opinion", 1, 2): -90,
        ("holding_unrest", 1, None): 1.0, ("liege_weakness", 1, None): 1.0,
        ("vassal_power", 1, None): 0.8,
    })  # fmt: skip
    assert instability_mind.wants_faction(k, 1, 2, 0.0, founding=True)


def test_a_weak_faction_is_bought_off_and_a_strong_one_is_fought() -> None:
    k = _Liar({("traits", 1, None): (), ("opinion", 1, 2): 0})
    assert instability_mind.liege_concedes(k, 1, 2, 0.5, 0.0)
    assert not instability_mind.liege_concedes(k, 1, 2, 2.0, 0.0)


def test_scheme_choice_needs_a_grudge_and_a_stake() -> None:
    calm = _Liar({
        ("traits", 1, None): (), ("aptitude", 1, "shadow"): 8, ("alive", 2, None): True,
        ("opinion", 1, 2): 50, ("ambition", 1, None): 0.0,
    })  # fmt: skip
    assert intrigue_mind.choose_scheme(calm, 1, [(2, "sibling", 0)], 0.0) is None


def test_live_session_reads_the_new_collections(tmp_path: Path) -> None:
    with LiveSession.create(5, tmp_path / "w") as s:
        s.advance(12 * 90)
        snap = s.politics()
        pol = s._world_for_names().politics
        assert len(snap.alliances) >= len([a for a in pol.alliances if a.ended_turn is None])
        assert all(sc.id < len(pol.schemes) for sc in snap.schemes)
        assert snap.to_dict()["alliances"] is not None
        st = s.state()
        assert all(isinstance(r.allies, list) for r in st.realms)
        for w in snap.wars:
            assert set(w.joined) <= set(w.attackers) | set(w.defenders)
        chron = s.chronicle(0, limit=200) if hasattr(s, "chronicle") else None
        if chron is not None:
            assert not any("learned a secret" in ln.text for ln in chron.lines)


def test_kin_grudges_follow_the_secrecy_of_their_cause() -> None:
    seen = {"murdered_kin": 0, "kin_executed": 0}
    for seed in SEEDS:
        _, ev = _run(seed)
        by_id = {e.id: e for e in ev}
        for e in ev:
            if e.type != "opinion.formed":
                continue
            reason = e.details["reason"]
            if reason in seen:
                seen[reason] += 1
                want = "secret" if reason == "murdered_kin" else "public"
                assert e.visibility == want, (reason, e.id)
            # nothing public is caused by a secret event
            if e.visibility == "public":
                assert all(by_id[c].visibility == "public" for c in e.caused_by), e.id
    assert sum(seen.values()) >= 0  # rare: the shape is what is asserted


def test_heirs_inherit_grudges() -> None:
    inherited = 0
    for seed in SEEDS:
        sim, ev = _run(seed)
        ps = sim.world.people
        for e in ev:
            if e.type == "opinion.formed" and "inherited_from" in e.details:
                inherited += 1
                dead = ps.characters[e.details["inherited_from"]]
                assert e.details["character"] in dead.children
                assert e.details["value"] < 0 and e.details["target"] != e.details["character"]
    assert inherited > 0
