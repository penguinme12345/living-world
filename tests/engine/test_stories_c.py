"""Step 3c: story beats, arcs and notables are pure functions of the log; goals are readable."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path

from livingworld.api import LiveSession
from livingworld.api.stories import arc_names
from livingworld.engine import Simulation
from livingworld.engine.knowledge import Belief, Fact, Knowledge
from livingworld.metrics.arcs import detect_arcs
from livingworld.metrics.stories import detect_beats
from livingworld.minds import notable as notable_mind
from tests.worlds import small_config

SEEDS = (3, 5, 7, 11)
YEARS = 150


@cache
def _run(seed: int):
    sim = Simulation.create(small_config(seed), commit_every=12)
    sim.step(12 * YEARS)
    sim.flush()
    return sim, list(sim.store.iter_all())


def _arcs(seed: int, events=None):
    sim, ev = _run(seed)
    return detect_arcs(ev if events is None else events, arc_names(sim.world), now_turn=sim.turn)


def test_arcs_have_the_promised_shape() -> None:
    kinds: set[str] = set()
    for seed in SEEDS:
        arcs = _arcs(seed)
        assert arcs
        ids = [a.id for a in arcs]
        assert len(ids) == len(set(ids))
        order = [(-a.interest, -a.last_turn, a.id) for a in arcs]
        assert order == sorted(order)
        for a in arcs:
            kinds.add(a.kind)
            assert a.id.startswith(a.kind + "-") and a.status in ("running", "ended")
            assert 0 <= a.interest <= 100 and a.beats and 0 <= a.turning_point < len(a.beats)
            assert a.started_turn <= a.last_turn and (a.status == "running") == (
                a.ended_turn is None
            )
            turns = [b.turn for b in a.beats]
            assert turns == sorted(turns)
            for text in (a.title, a.summary):
                assert text and "{" not in text and "?" not in text, text
                assert not re.search(r"None", text), text
            assert a.subjects
    assert {"feud", "revolt", "war"} <= kinds


def test_arcs_are_a_pure_function_and_ids_are_stable_as_the_log_grows() -> None:
    sim, ev = _run(5)
    full = _arcs(5)
    assert full == _arcs(5, list(ev))
    half = [e for e in ev if e.turn < sim.turn // 2]
    early = detect_arcs(half, arc_names(sim.world), now_turn=sim.turn // 2)
    assert {a.id for a in early} <= {a.id for a in full}
    for a in early:
        again = next(x for x in full if x.id == a.id)
        assert again.started_turn == a.started_turn and again.subjects[:1] == a.subjects[:1]


def test_a_discovered_plot_arc_names_both_sides_and_is_marked_secret() -> None:
    found = False
    for seed in SEEDS:
        for a in _arcs(seed):
            if a.kind == "feud" and any(b.beat == "plot_exposed" for b in a.beats):
                found = True
                assert a.secret  # it began with a hidden scheme
                assert sum(1 for s in a.subjects if s.kind == "character") >= 2
    assert found


def test_new_beats_cover_betrayal_plots_and_usurpation() -> None:
    seen: set[str] = set()
    for seed in SEEDS:
        sim, ev = _run(seed)
        seen |= {b.beat for b in detect_beats(ev, arc_names(sim.world))}
    assert {"plot_exposed", "independence"} <= seen


def test_api_reads_arcs_and_notables(tmp_path: Path) -> None:
    with LiveSession.create(5, tmp_path / "w") as s:
        s.advance(12 * 80)
        page = s.story_arcs(limit=10, min_interest=0)
        assert page.arcs and len(page.arcs) <= 10 and page.names
        assert s.story_arcs(status="running", min_interest=0).arcs == [
            a for a in s.story_arcs(limit=1000, min_interest=0).arcs if a.status == "running"
        ]
        assert page.to_dict()["arcs"]
        ruler = s.state().realms[0].ruler
        n = s.notable(ruler)
        assert n is not None and n.who and n.wants and len(n.wants) <= 4
        assert all(g.text.endswith(".") and 0 < g.strength <= 1 for g in n.wants)
        assert all(h.text and "{" not in h.text for h in n.history)
        assert s.notable(10**6) is None
        dead = next(c.id for c in s.characters(list(range(60))) if c.death_turn is not None)
        assert s.notable(dead).wants == []  # type: ignore[union-attr]


class _Table(Knowledge):
    def __init__(self, table: dict) -> None:
        self.table = table

    def believes(self, fact: Fact) -> Belief | None:
        key = (fact.kind, fact.subject, fact.arg)
        return Belief(self.table[key], 0.5, "rumour") if key in self.table else None


def test_notable_goals_follow_the_situation_and_are_deterministic() -> None:
    k = _Table({
        ("traits", 1, None): ("bold", "grasping"), ("age", 1, None): 30, ("alive", 1, None): True,
        ("children", 1, None): (), ("spouse", 1, None): 2, ("opinion", 1, 9): -80,
        ("gold", 1, None): 500, ("income", 1, None): 300, ("debt", 1, None): 0,
    })  # fmt: skip
    sit = notable_mind.Situation(
        name="Aro Vale", ruled=("Crown of Lian",), claims=(("Crown of Keth", "Mira Dun", 9),),
        plots=(("Mira Dun", "murder"),), rivals=(("Mira Dun", 9),),
    )  # fmt: skip
    goals = notable_mind.wants(k, 1, sit)
    assert goals == notable_mind.wants(k, 1, sit)
    kinds = [g.kind for g in goals]
    assert "claim" in kinds and "scheme" in kinds and len(goals) <= 4
    assert next(g for g in goals if g.kind == "scheme").secret
    assert [g.strength for g in goals] == sorted((g.strength for g in goals), reverse=True)
    calm = notable_mind.wants(_Table({("traits", 1, None): ("warm",)}), 1,
                              notable_mind.Situation(name="Aro Vale"))  # fmt: skip
    assert calm and all(g.text.endswith(".") for g in calm)


def test_wording_is_plain_and_goals_are_merged() -> None:
    from livingworld.minds.notable import _title_list

    assert _title_list(["Crown of Khost", "Crown of Kuvu", "Crown of Steher"]) == (
        "the crowns of Khost, Kuvu and Steher"
    )
    assert _title_list(["Crown of Khost"]) == "the Crown of Khost"
    for seed in SEEDS:
        live = LiveSession(_run(seed)[0])
        for a in _arcs(seed):
            for text in (a.title, a.summary, *(b.text for b in a.beats)):
                assert "(s)" not in text and "of March of" not in text.replace("the March", "")
                assert not re.search(r"\bmarch of March\b", text, flags=re.I), text
        for cid in range(0, len(live._sim.world.people.characters), 9):
            v = live.notable(cid)
            if v is None:
                continue
            assert not {"bold", "meek"} <= set(v.traits)
            texts = [g.text for g in v.wants]
            assert len(texts) == len(set(texts))
            assert not any(m.text for m in v.history if "troops" in m.text.lower())
