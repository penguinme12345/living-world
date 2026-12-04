"""Step 2 edge cases on hand-made situations.

Each test builds a small world, stages one situation (new people through ``character.appeared``,
titles through ``title.passed``; family links, which have no event of their own, are set directly)
and then asserts exactly what the succession / court code does with it.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from livingworld.engine import Simulation
from livingworld.engine.events import TurnContext
from livingworld.engine.people import invariants, kin, ops
from livingworld.engine.people.species import get_species
from livingworld.engine.systems import court, health
from livingworld.engine.systems.succession import run as run_succession
from tests.worlds import small_config


class Stage:
    def __init__(self, seed: int = 3) -> None:
        self.sim = Simulation.create(small_config(seed), commit_every=1)
        self.world = self.sim.world
        self.ps = self.world.people
        self.sim._sink.start_turn()

    def ctx(self, system: str) -> TurnContext:
        return TurnContext(self.world, self.sim.turn, system, self.sim._sink)

    # ---- building ----
    def person(
        self, sex: str = "male", age: int = 30, house: int | None = None, *, culture: str = ""
    ) -> int:
        culture = culture or self.world.cultures[0]
        return ops.emit_appeared(
            self.ctx("court"), self.ctx("court").rng, sex=sex, species="human", culture=culture,
            house=house, origin="lowborn_spouse", age_years=age,
        )  # fmt: skip

    def child(
        self,
        parent: int,
        other: int | None = None,
        *,
        age: int = 20,
        sex: str = "male",
        house: int | str | None = "parent",
    ) -> int:
        p = self.ps.characters[parent]
        c = self.person(sex, age, p.house if house == "parent" else house)  # type: ignore[arg-type]
        ch = self.ps.characters[c]
        if p.sex == "male":
            ch.father, ch.mother = parent, other
        else:
            ch.mother, ch.father = parent, other
        for q in (parent, other):
            if q is not None:
                self.ps.characters[q].children.append(c)
        return c

    def mate(self, cid: int, age: int = 28, house: int | str | None = "parent") -> int:
        c = self.ps.characters[cid]
        w = self.person(
            "female" if c.sex == "male" else "male", age, c.house if house == "parent" else house
        )  # type: ignore[arg-type]
        self.marry(cid, w)
        return w

    def marry(self, a: int, b: int) -> None:
        ops.emit_married(self.ctx("court"), a, b)

    def give(self, title: int, to: int, reason: str = "grant") -> None:
        ops.emit_title_passed(self.ctx("court"), title, to, reason)

    def clear_kin(self, cid: int) -> None:
        c = self.ps.characters[cid]
        c.father = c.mother = None
        c.children = []
        c.former_spouses = []
        if c.spouse is not None:
            self.ps.characters[c.spouse].spouse = None
            c.spouse = None

    def titles(self, tier: int) -> list:
        return [t for t in self.ps.titles if t.tier == tier]

    def die(self, cid: int, cause: str = "old_age") -> int:
        ev = health.emit_death(self.ctx("health"), cid, cause)
        run_succession(self.ctx("succession"))
        return ev

    def events(self, etype: str) -> list:
        return [e for e in self.sim._sink.pending if e.type == etype]

    def close(self) -> None:
        self.sim.close()


@pytest.fixture
def stage() -> Iterator[Stage]:
    s = Stage()
    yield s
    s.close()


def _holder_not(stage: Stage, tier: int, *, avoid: set[int]) -> int:
    for t in stage.titles(tier):
        if t.holder is not None and t.holder not in avoid:
            return t.holder
    raise AssertionError("no such holder")


def test_heir_already_holds_a_higher_title(stage: Stage) -> None:
    ps = stage.ps
    crown = stage.titles(2)[0]
    king = crown.holder
    assert king is not None
    lord = _holder_not(stage, 0, avoid={king})
    hold = next(t for t in ps.titles if t.holder == lord and t.tier == 0)
    assert hold.id not in ps.characters[king].titles
    stage.clear_kin(lord)
    ps.characters[lord].children.append(king)
    ps.characters[king].father = lord
    stage.die(lord)
    passed = [e for e in stage.events("title.passed") if e.details["title"] == hold.id]
    assert [(e.details["to"], e.details["reason"]) for e in passed] == [(king, "inheritance")]
    assert set(ps.characters[king].titles) >= {crown.id, hold.id}
    assert ps.rank(ps.characters[king]) == 3
    assert invariants.problems(stage.world) == []


def test_crown_with_no_heir_goes_to_the_strongest_vassal(stage: Stage) -> None:
    ps = stage.ps
    crown = max(stage.titles(2), key=lambda t: len(t.holds))
    old = crown.holder
    assert old is not None
    lone = stage.person("male", 50, house=None)  # no parents, children, siblings or house
    stage.give(crown.id, lone)
    assert ps.characters[lone].titles == [crown.id]
    assert kin.heir_candidates(ps, lone, None) == ([], []), "the Crown really has no heir"
    vassals = {
        t.holder
        for t in ps.titles
        if t.tier < 2 and t.holder not in (None, lone) and ps.realm_of(t.id) == crown.realm
    }
    assert vassals
    stage.die(lone)
    passed = [e for e in stage.events("title.passed") if e.details["title"] == crown.id][-1]
    assert passed.details["reason"] == "vassal_elevated" and passed.details["from"] == lone
    assert passed.details["to"] in vassals
    assert ps.titles[crown.id].holder == passed.details["to"]
    assert invariants.problems(stage.world) == []


def test_no_heir_lord_escheats_to_the_liege(stage: Stage) -> None:
    ps = stage.ps
    hold = next(t for t in stage.titles(0) if t.liege is not None and ps.titles[t.liege].holder)
    liege_holder = ps.titles[hold.liege].holder
    lone = stage.person("male", 60, house=None)
    stage.give(hold.id, lone)
    assert kin.heir_candidates(ps, lone, None) == ([], [])
    stage.die(lone)
    passed = [e for e in stage.events("title.passed") if e.details["title"] == hold.id][-1]
    assert passed.details["reason"] == "escheat" and passed.details["to"] == liege_holder
    assert ps.titles[hold.id].holder == liege_holder
    assert not stage.events("house.raised")
    assert invariants.problems(stage.world) == []


def test_regency_ward_is_a_minor_with_an_adult_regent(stage: Stage) -> None:
    ps = stage.ps
    king = stage.titles(2)[0].holder
    lord = _holder_not(stage, 0, avoid={king})
    stage.clear_kin(lord)
    wife = stage.mate(lord, 28)
    kid = stage.child(lord, wife, age=6)
    assert ps.characters[kid].age(stage.sim.turn) == 6
    stage.die(lord)
    began = stage.events("regency.began")
    assert [e.details["ward"] for e in began] == [kid]
    ward = ps.characters[kid]
    assert ward.age(stage.sim.turn) < get_species(ward.species).maturity_age
    assert ward.titles and ward.regent == began[0].details["regent"]
    regent = ps.characters[ward.regent]
    assert regent.living and regent.age(stage.sim.turn) >= 16 and regent.id == wife
    assert began[0].summary.params["age"] == 6
    assert invariants.problems(stage.world) == []
    # the ward comes of age ten years on
    stage.sim.step(12 * 11)
    stage.sim.flush()
    ended = [e for e in stage.sim.store.iter_all() if e.type == "regency.ended"]
    assert any(e.details["ward"] == kid for e in ended)


def _partition_estate(stage: Stage) -> tuple[int, list[int], list]:
    ps = stage.ps
    king = stage.titles(2)[0].holder
    marches = [t for t in stage.titles(1) if t.holder not in (None, king)]
    lord = marches[0].holder
    assert lord is not None
    stage.clear_kin(lord)
    primary = marches[0]
    primary.law = "partition"
    # a second and a third March, so the sons each get one
    for t in marches[1:3]:
        t.law = "partition"
        stage.give(t.id, lord)
    wife = stage.mate(lord, 40)
    sons = [stage.child(lord, wife, age=a) for a in (26, 23, 20)]
    bride = stage.mate(sons[1], 21, house=None)
    kid = stage.child(sons[1], bride, age=1)
    assert kid
    held = sorted(ps.characters[lord].titles)
    assert len(held) >= 3
    return lord, sons, [ps.titles[t] for t in held]


def test_partition_splits_the_lands_among_the_sons(stage: Stage) -> None:
    ps = stage.ps
    lord, sons, held = _partition_estate(stage)
    primary = ps.primary_title(ps.characters[lord])
    assert primary is not None and primary.law == "partition"
    ev = stage.die(lord)
    passed = {
        e.details["title"]: (e.details["to"], e.details["reason"])
        for e in stage.events("title.passed")
        if e.details["from"] == lord
    }
    assert set(passed) == {t.id for t in held}
    reasons = [r for _, r in passed.values()]
    assert reasons.count("inheritance") >= 1 and reasons.count("partition") >= 1
    assert passed[primary.id] == (sons[0], "inheritance")
    assert {to for to, r in passed.values() if r == "partition"} <= set(sons[1:])
    # the second son has a wife and a child: his line founds an offshoot, caused by the death
    founded = [e for e in stage.events("house.founded") if e.details["origin"] == "offshoot"]
    assert founded and all(e.caused_by == [ev] for e in founded)
    line = founded[0].details["members"]
    assert sons[1] in line and len(line) >= 3  # he, his wife, his child
    assert invariants.problems(stage.world) == []


def test_eldest_law_keeps_the_lands_together(stage: Stage) -> None:
    ps = stage.ps
    lord, sons, held = _partition_estate(stage)
    for t in held:
        t.law = "eldest"
    stage.die(lord)
    passed = [e for e in stage.events("title.passed") if e.details["from"] == lord]
    assert {e.details["to"] for e in passed} == {sons[0]}
    assert {e.details["reason"] for e in passed} == {"inheritance"}
    assert not [e for e in stage.events("house.founded") if e.details["origin"] == "offshoot"]
    assert ps.characters[sons[0]].titles


def test_surplus_hold_is_granted_to_kin_without_founding_a_house(stage: Stage) -> None:
    ps = stage.ps
    king = stage.titles(2)[0].holder
    lord = _holder_not(stage, 1, avoid={king})
    lc = ps.characters[lord]
    stage.clear_kin(lord)
    for t in [t for t in stage.titles(0) if t.holder not in (None, king, lord)][:6]:
        stage.give(t.id, lord, "escheat")
    heir_son = stage.child(lord, None, age=30)
    cadet = stage.child(lord, None, age=24)
    assert ps.characters[cadet].house == lc.house
    houses_before = len(ps.houses)
    court.grants(stage.ctx("court"))
    granted = [e for e in stage.events("title.passed") if e.details["reason"] == "grant"]
    assert granted, "a lord above the demesne cap shed land"
    assert {e.details["to"] for e in granted} <= {heir_son, cadet}
    assert len(ps.houses) == houses_before, "holds granted to kin found no house"
    assert not stage.events("house.raised")
    assert all(ps.characters[e.details["to"]].house == lc.house for e in granted)
    g = granted[0]
    assert {a.role for a in g.actors} >= {"granter", "heir", "previous"}


def test_lord_without_kin_keeps_surplus_holds(stage: Stage) -> None:
    king = stage.titles(2)[0].holder
    lord = _holder_not(stage, 1, avoid={king})
    stage.clear_kin(lord)
    for t in [t for t in stage.titles(0) if t.holder not in (None, king, lord)][:6]:
        stage.give(t.id, lord, "escheat")
    # no children; remove siblings by clearing the parents (already done)
    before = len(stage.sim._sink.pending)
    court.grants(stage.ctx("court"))
    new = stage.sim._sink.pending[before:]
    assert not [e for e in new if e.type in ("title.passed", "house.raised")]


def test_last_member_extinction_follows_the_title_passing(stage: Stage) -> None:
    ps = stage.ps
    king = stage.titles(2)[0].holder
    lord = _holder_not(stage, 1, avoid={king})
    hid = ps.characters[lord].house
    assert hid is not None
    for m in list(ps.houses[hid].members):
        if m != lord:
            health.emit_death(stage.ctx("health"), m, "illness")
    stage.clear_kin(lord)
    ev = stage.die(lord)
    ids_passed = [e.id for e in stage.events("title.passed") if e.details["from"] == lord]
    extinct = [e for e in stage.events("house.extinct") if e.details["house"] == hid]
    assert ids_passed and len(extinct) == 1
    assert extinct[0].id > max(ids_passed), "the title passes on first, then the house ends"
    assert extinct[0].caused_by and ps.houses[hid].extinct_turn == stage.sim.turn
    assert ev < extinct[0].id and ps.houses[hid].members == []
    assert invariants.problems(stage.world) == []


def test_heiress_takes_her_children_into_her_house(stage: Stage) -> None:
    ps = stage.ps
    king = stage.titles(2)[0].holder
    lord = _holder_not(stage, 0, avoid={king})
    stage.clear_kin(lord)
    hid = ps.characters[lord].house
    assert hid is not None
    daughter = stage.child(lord, None, age=30, sex="female")
    other = next(h.id for h in ps.houses if h.id != hid and len(h.members) >= 2)
    husband = stage.mate(daughter, 33, house=other)
    kids = [stage.child(daughter, husband, age=a, sex="male", house=other) for a in (8, 5)]
    for k in kids:
        assert ps.characters[k].house == other
    stage.die(lord)
    moved = stage.events("house.line_moved")
    assert len(moved) == 1 and set(kids) <= set(moved[0].details["members"])
    assert all(ps.characters[k].house == hid for k in kids)
    assert ps.characters[daughter].titles and daughter in ps.houses[hid].members
    assert invariants.problems(stage.world) == []


def test_leaving_court_clears_the_marriage_and_spares_heads_and_parents(stage: Stage) -> None:
    ps = stage.ps
    hid = next(h.id for h in ps.houses if len(h.members) >= 3)
    for m in list(ps.houses[hid].members):  # strip it down to people with no land or claims
        c = ps.characters[m]
        c.claims = []
    movable = [m for m in ps.houses[hid].members if not ps.characters[m].titles]
    head = ps.houses[hid].head
    assert movable
    # an unlanded adult past the exit age, married to a houseless spouse and without kids
    person = stage.person("male", 40, hid)
    spouse = stage.mate(person, 38, house=None)
    assert ps.houses[hid].head != person
    ctx = stage.ctx("court")
    ps.characters[person].birth_turn = ctx.turn - 40 * 12  # birthday this month
    ps.characters[spouse].titles = []
    court.leave_court(ctx)
    left = {e.details["character"] for e in stage.events("character.left_court")}
    assert person in left
    assert ps.characters[person].spouse is None and ps.characters[spouse].spouse is None
    assert person in ps.characters[spouse].former_spouses
    assert head not in left, "the head of a house never leaves court"
    # a parent of a young child stays
    dad = stage.person("male", 41, hid)
    stage.child(dad, None, age=3, house=hid)
    ps.characters[dad].birth_turn = ctx.turn - 41 * 12
    court.leave_court(stage.ctx("court"))
    assert ps.characters[dad].in_court
    assert invariants.problems(stage.world) == []


def test_raised_house_granter_is_a_real_liege(stage: Stage) -> None:
    ps = stage.ps
    lone_holds = [t for t in stage.titles(0) if t.liege is not None]
    t = lone_holds[0]
    liege_holder = ps.titles[t.liege].holder
    ev = court.raise_to_title(stage.ctx("court"), t, granter=liege_holder, cause=None)
    raised = stage.events("house.raised")[0]
    assert raised.details["granter"] == liege_holder and ev > raised.id
    assert {a.role for a in raised.actors} >= {"granter", "granter_house", "founder"}


def _heiress_setup(stage: Stage, husband_title: bool, equal: bool):
    ps = stage.ps
    king = stage.titles(2)[0].holder
    lord = _holder_not(stage, 0, avoid={king})
    stage.clear_kin(lord)
    hid = ps.characters[lord].house
    assert hid is not None
    daughter = stage.child(lord, None, age=30, sex="female")
    other = next(h.id for h in ps.houses if h.id != hid and len(h.members) >= 2)
    husband = stage.mate(daughter, 33, house=other)
    if husband_title:
        # the husband holds a hold himself; the heiress will hold one too (tie), or he is higher
        tier = max(ps.titles[x].tier for x in ps.characters[lord].titles)
        tier = tier if equal else tier + 1
        t = next(t for t in stage.titles(tier) if t.holder not in (None, king, lord))
        stage.give(t.id, husband)
    kids = [stage.child(daughter, husband, age=a, sex="male", house=other) for a in (8, 5)]
    return lord, daughter, kids, hid, other


def test_heiress_children_stay_when_the_father_ties_or_outranks(stage: Stage) -> None:
    ps = stage.ps
    # tie: both hold a hold -> the father's house keeps the children
    lord, daughter, kids, _hid, other = _heiress_setup(stage, True, True)
    stage.die(lord)
    assert not stage.events("house.line_moved")
    assert all(ps.characters[k].house == other for k in kids)
    assert ps.characters[daughter].titles


def test_heiress_children_stay_when_the_father_is_higher(stage: Stage) -> None:
    ps = stage.ps
    lord, _daughter, kids, _hid, other = _heiress_setup(stage, True, False)
    stage.die(lord)
    assert not stage.events("house.line_moved")
    assert all(ps.characters[k].house == other for k in kids)


def test_house_emptied_by_a_line_move_ended_when_its_line_passed_on(stage: Stage) -> None:
    ps = stage.ps
    king = stage.titles(2)[0].holder
    lord = _holder_not(stage, 0, avoid={king})
    stage.clear_kin(lord)
    hid = ps.characters[lord].house
    daughter = stage.child(lord, None, age=30, sex="female")
    # a brand new house whose only members are the heiress's husband and children
    founder = stage.person("male", 40, house=hid)
    founded = ops.emit_house_founded(
        stage.ctx("court"), name="Testmark", founder=founder, parent_house=hid, seat=None,
        origin="offshoot", members=[founder],
    )  # fmt: skip
    new = len(ps.houses) - 1
    assert founded
    stage.marry(daughter, founder)
    kids = [stage.child(daughter, founder, age=a, sex="male", house=new) for a in (8, 5)]
    for m in list(ps.houses[new].members):
        if m not in (founder, *kids):
            health.emit_death(stage.ctx("health"), m, "illness")
    health.emit_death(stage.ctx("health"), founder, "illness")  # now only the children remain
    stage.die(lord)
    moved = stage.events("house.line_moved")
    assert len(moved) == 1 and set(kids) <= set(moved[0].details["members"])
    extinct = [e for e in stage.events("house.extinct") if e.details["house"] == new]
    assert len(extinct) == 1
    e = extinct[0]
    assert e.details["how"] == "line_moved" and e.details["into"] == hid
    assert e.summary.key == "house.extinct.line_moved"
    assert ("into_house", hid) in [(a.role, a.id) for a in e.actors]
    assert ps.characters[e.details["last_member"]].living, "the last member did not die"
    from livingworld.contracts.summaries import render_summary

    text = render_summary(e, lambda ref: f"{ref.kind} {ref.id}", {})
    assert "died" not in text and "death" not in text and "passed into" in text
