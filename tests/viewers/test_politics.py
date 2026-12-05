"""Step 3a/3b viewer endpoints (politics, war, economy, overlay) against a fake political world.

The fake builds real contract types (``contracts/politics.py``, the Step 3 fields of the state
snapshot) so a contract change breaks here first. Also: every war/economy event type renders to
clean text (no ``?``, no ``kind #id``) and the chronicle tags war lines.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

import pytest

from livingworld.contracts import ActorRef, EntityRef, EventRecord, GameDate, Summary
from livingworld.contracts.politics import (
    ArmyView,
    EconomyPoint,
    EconomyView,
    LoanView,
    PoliticsSnapshot,
    WarView,
)
from livingworld.contracts.summaries import render_summary
from tests.viewers.conftest import FakeSession, start_viewer

BAD_TEXT = re.compile(r"\?|\w+ #\d+|\{|\}")


class PoliticalSession(FakeSession):
    """FakeSession plus Step 3: Crown of Vell (realm 0) attacks Crown of Tasse (realm 1)."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        t = 24
        self.war_events: list[int] = []
        war = ActorRef(kind="war", id=0, role="war")
        parties = [ActorRef(kind="realm", id=0, role="attacker"),
                   ActorRef(kind="realm", id=1, role="defender")]  # fmt: skip
        houses = [ActorRef(kind="house", id=0, role="house")]
        self.war_events.append(self._emit(
            t, "war.declared", "war", actors=[war, *parties, *houses],
            place=EntityRef(kind="province", id=2),
            details={"war": 0, "kind": "claim", "pretext": "claim"},
        ))  # fmt: skip
        self._retext("war.declared", {"kind": "claim", "pretext": "claim"})
        for typ, extra in (
            ("army.raised", {"strength": 400}),
            ("army.marched", {"purpose": "attack"}),
            ("battle.fought", {"winner": {"kind": "army", "id": 1}}),
            ("siege.began", {}),
            ("siege.fell", {}),
            ("war.ended", {"war": 0, "outcome": "attacker_victory", "years": 0}),
        ):
            actors = [war, ActorRef(kind="army", id=0, role="army"),
                      ActorRef(kind="army", id=0, role="attacker_army"),
                      ActorRef(kind="army", id=1, role="defender_army"),
                      ActorRef(kind="character", id=2, role="commander"),
                      ActorRef(kind="character", id=2, role="owner"),
                      *parties, *houses]  # fmt: skip
            t += 2
            self._emit(t, typ, "military", actors=actors, place=EntityRef(kind="province", id=2),
                       details=dict(extra))  # fmt: skip
            self._retext(typ, dict(extra))

    def _retext(self, typ: str, params: dict[str, Any]) -> None:
        e = self.events_log[-1]
        self.events_log[-1] = replace(e, summary=Summary(key=typ, params=params))

    def _display(self, kind: str, id_: int) -> str | None:
        if kind == "realm":
            return {0: "Crown of Vell", 1: "Crown of Tasse"}.get(id_)
        return super()._display(kind, id_)

    def state(self):  # type: ignore[no-untyped-def]
        base = super().state()
        provinces = [
            replace(p, devastation=0.4 if p.id == 2 else 0.0, manpower=100 * (p.id + 1),
                    occupier=0 if p.id == 2 else None, buildings=["granary"] if p.id == 0 else [])
            for p in base.provinces
        ]  # fmt: skip
        realms = [
            replace(base.realms[0], title=100, ruler=2, house=0, treasury=500, income=120, debt=0,
                    manpower=300, army_strength=400, at_war=[0], war_weariness=0.2),
            replace(base.realms[1], title=101, ruler=None, treasury=-80, income=30, debt=80,
                    manpower=100, army_strength=0, at_war=[0], war_weariness=0.7),
        ]  # fmt: skip
        return replace(base, provinces=provinces, realms=realms)

    def _war(self) -> WarView:
        return WarView(
            id=0, name="War of the Tasse Claim", kind="claim", pretext="claim",
            attackers=[100], defenders=[101], attacker_realms=[0], defender_realms=[1],
            attacker_leader=2, defender_leader=None, goal=[2], started_turn=24, ended_turn=None,
            outcome=None, score=35, weariness=[0.2, 0.7], occupied=[2], battles=1, armies=[0],
            names={},
        )  # fmt: skip

    def politics(self, *, truth: bool = False) -> PoliticsSnapshot:
        self._touch()
        army = ArmyView(
            id=0, war=0, party=100, realm=0, owner=2, commander=2, strength=400,
            initial_strength=500, morale=0.8, province=2, dest=None, path=[], progress=0.0,
            state="besieging", siege_province=2, names={},
        )  # fmt: skip
        moving = replace(army, id=1, state="marching", province=0, dest=1, path=[1],
                         progress=0.5, siege_province=None)  # fmt: skip
        names = {"war:0": "War of the Tasse Claim"}
        return PoliticsSnapshot(world_id="fake-world", turn=self.turn, wars=[self._war()],
                                armies=[army, moving], names=names)  # fmt: skip

    def economy(self, realm: int) -> EconomyView | None:
        self._touch()
        if realm not in (0, 1):
            return None
        loan = LoanView(id=0, lender=3, borrower=2, principal=200, rate_bp=800, made_turn=30,
                        closed_turn=None, outcome=None)  # fmt: skip
        return EconomyView(
            world_id="fake-world", realm=realm, ruler=2, treasury=500, income=120,
            army_upkeep=60, debt=0, interest=16,
            history=[EconomyPoint(year=i, treasury=100 * i, income=100, debt=0, provinces=2,
                                  manpower=300) for i in range(1, 6)],
            creditors=[loan], names={},
        )  # fmt: skip


@pytest.fixture
def pviewer():  # type: ignore[no-untyped-def]
    yield from start_viewer(PoliticalSession())


def test_politics_lists_wars_and_armies(pviewer: Any) -> None:
    status, d = pviewer.get("/api/politics")
    assert status == 200
    assert d["wars"][0]["name"] == "War of the Tasse Claim" and d["wars"][0]["score"] == 35
    assert [a["id"] for a in d["armies"]] == [0, 1]
    assert d["names"]["army:0"] == "Army of Corin Vell"
    assert d["names"]["realm:1"] == "Crown of Tasse" and d["names"]["character:2"] == "Corin Vell"
    assert pviewer.get("/api/politics?active=1")[1]["wars"][0]["id"] == 0


def test_politics_is_501_without_the_api(viewer: Any) -> None:
    assert viewer.get("/api/politics")[0] == 501
    assert viewer.get("/api/wars/0")[0] == 501


def test_war_detail(pviewer: Any) -> None:
    status, d = pviewer.get("/api/wars/0")
    assert status == 200 and d["war"]["name"] == "War of the Tasse Claim"
    types = [e["type"] for e in d["events"]]
    assert types[0] == "war.declared" and "battle.fought" in types and "war.ended" in types
    assert [a["id"] for a in d["armies"]] == [0, 1]
    assert pviewer.get("/api/wars/9")[0] == 404
    assert pviewer.get("/api/wars/x")[0] in (400, 404)


def test_war_events_render_clean(pviewer: Any) -> None:
    for e in pviewer.get("/api/wars/0")[1]["events"]:
        assert e["text"] and not BAD_TEXT.search(e["text"]), (e["type"], e["text"])
    texts = {e["type"]: e["text"] for e in pviewer.get("/api/wars/0")[1]["events"]}
    assert texts["war.declared"] == "Crown of Vell declared war on Crown of Tasse to press a claim."
    assert texts["battle.fought"].endswith("; Army of Corin Vell carried the field.")
    assert texts["war.ended"] == (
        "War of the Tasse Claim ended in victory for the attackers within the year."
    )


def test_economy_endpoint(pviewer: Any) -> None:
    status, d = pviewer.get("/api/realms/0/economy")
    assert status == 200
    assert d["realm"]["treasury"] == 500 and d["economy"]["army_upkeep"] == 60
    assert d["totals"]["provinces"] == 2 and d["totals"]["buildings"] == {"granary": 1}
    assert len(d["economy"]["history"]) == 5 and d["economy"]["creditors"][0]["principal"] == 200
    assert [w["id"] for w in d["wars"]] == [0]
    assert pviewer.get("/api/realms/9/economy")[0] == 404


def test_economy_works_without_an_economy_method(viewer: Any) -> None:
    status, d = viewer.get("/api/realms/0/economy")
    assert status == 200 and d["economy"] is None and d["wars"] == []


@pytest.mark.parametrize(
    "mode", ["war", "treasury", "debt", "food", "devastation", "unrest", "manpower"]
)
def test_overlay_modes(pviewer: Any, mode: str) -> None:
    status, d = pviewer.get(f"/api/overlay?mode={mode}")
    assert status == 200 and d["mode"] == mode and d["values"]
    assert d["kind"] in ("scalar", "category")


def test_overlay_values(pviewer: Any) -> None:
    war = pviewer.get("/api/overlay?mode=war")[1]["values"]
    assert war["2"] == 3  # besieged beats occupied beats at war
    assert pviewer.get("/api/overlay?mode=war&war=0")[1]["values"]["0"] == 4
    assert pviewer.get("/api/overlay?mode=debt")[1]["values"]["2"] == 80
    assert pviewer.get("/api/overlay?mode=treasury")[1]["values"]["0"] == 500
    assert pviewer.get("/api/overlay?mode=treasury")[1]["values"]["2"] == 0
    assert pviewer.get("/api/overlay?mode=devastation")[1]["values"]["2"] == pytest.approx(0.4)
    assert pviewer.get("/api/overlay?mode=food")[1]["estimated"] is True


def test_overlay_rejects_junk_and_works_without_politics(pviewer: Any, viewer: Any) -> None:
    assert pviewer.get("/api/overlay?mode=bogus")[0] == 400
    assert pviewer.get("/api/overlay")[0] == 400
    assert viewer.get("/api/overlay?mode=war")[0] == 200  # a world with no war machinery yet
    assert viewer.get("/api/overlay?mode=unrest")[0] == 200


def test_chronicle_tags_war_lines(pviewer: Any) -> None:
    status, d = pviewer.get("/api/houses/0/chronicle")
    assert status == 200
    tagged = [ln for ln in d["lines"] if "war" in ln]
    assert tagged and {ln["war"] for ln in tagged} == {0}
    assert d["wars"]["0"] == "War of the Tasse Claim"
    assert {"war.declared", "war.ended"} <= {ln["type"] for ln in tagged}


@pytest.mark.parametrize("typ,details,expect", [
    ("treasury.transferred", {"reason": "tribute", "amount": 50}, "50 gold in tribute"),
    ("treasury.bankrupted", {"debt": 300}, "went bankrupt, owing 300 gold"),
    ("loan.defaulted", {}, "defaulted on a loan"),
    ("building.completed", {"building": "granary"}, "finished a granary"),
    ("army.disbanded", {"reason": "unpaid"}, "melted away, unpaid"),
    ("character.died", {"cause": "battle", "age": 30}, "in battle"),
    ("province.famine", {"cause": "war"}, "in the wake of war"),
])  # fmt: skip
def test_economy_templates(typ: str, details: dict[str, Any], expect: str) -> None:
    roles = {"payer": "character", "payee": "character", "ruler": "character",
             "lender": "character", "borrower": "character", "holder": "character",
             "army": "army", "character": "character", "builder": "character"}  # fmt: skip
    actors = [ActorRef(kind=k, id=2, role=r) for r, k in roles.items()]
    record = EventRecord(
        id=1, turn=1, date=GameDate.from_turn(1, first_year=1), type=typ, system="x",
        actors=actors, place=EntityRef(kind="province", id=1),
        summary=Summary(key=typ, params=details), details=details,
    )  # fmt: skip
    text = render_summary(record, lambda k, i: f"N{k[0]}{i}")
    assert expect in text and not BAD_TEXT.search(text), text
