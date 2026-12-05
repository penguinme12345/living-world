"""Step 3c-3e viewer endpoints (alliances, factions, intrigue truth, story beats) on a fake world.

The Step 3b contract types are not final, so the fake returns plain objects with ``to_dict`` that
carry the draft lists (alliances, factions, crises, uprisings, schemes, secrets) next to the real
war and army types; the viewer must pass them through and name every id they mention.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

import pytest

from livingworld.contracts import ActorRef, EntityRef, GameDate
from livingworld.contracts.politics import (
    AllianceView,
    CrisisView,
    FactionView,
    PoliticsSnapshot,
    SchemeView,
    SecretView,
    StoryBeat,
    StoryBeatPage,
    SubjectRef,
    UprisingView,
)
from livingworld.contracts.summaries import render_summary
from tests.viewers.conftest import start_viewer
from tests.viewers.test_politics import PoliticalSession, pviewer  # noqa: F401

BAD_TEXT = re.compile(r"\?|\w+ #\d+|\{|\}")


class IntrigueSession(PoliticalSession):
    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        scheme = ActorRef(kind="scheme", id=0, role="scheme")
        house = ActorRef(kind="house", id=0, role="schemer_house")
        self.secret_event = self._emit(
            40,
            "scheme.started",
            "intrigue",
            actors=[scheme, ActorRef(kind="character", id=3, role="schemer"),
                    ActorRef(kind="character", id=2, role="target"), house,
                    ActorRef(kind="war", id=0, role="war")],
            place=EntityRef(kind="province", id=2),
            details={"scheme": 0, "known_by": [3, 5]},
            visibility="secret",
        )  # fmt: skip

    def _display(self, kind: str, id_: int) -> str | None:
        if kind == "scheme":
            return f"Scheme {id_}"
        return super()._display(kind, id_)

    def politics(self, *, truth: bool = False) -> PoliticsSnapshot:
        base = super().politics()
        war = replace(base.wars[0], joined=[101])
        return replace(
            base,
            wars=[war],
            alliances=[
                AllianceView(id=0, a=100, b=101, realm_a=0, realm_b=1, kind="marriage",
                             formed_turn=20, ended_turn=None, end_reason=None, links=[[2, 5]]),
                AllianceView(id=1, a=100, b=101, realm_a=0, realm_b=1, kind="marriage",
                             formed_turn=5, ended_turn=18, end_reason="death", links=[]),
            ],
            factions=[
                FactionView(id=0, kind="independence", target=100, leader=3, members=[3],
                            claimant=None, strength=0.4, formed_turn=22, ended_turn=None,
                            outcome=None, war=0),
            ],
            crises=[
                CrisisView(id=0, title=100, incumbent=2, claimant=3, reason="passed_over",
                           began_turn=22, ended_turn=None, outcome=None),
            ],
            uprisings=[
                UprisingView(id=0, province=2, strength=3, began_turn=30, ends_turn=40,
                             outcome=None),
            ],
            schemes=[] if not truth else [
                SchemeView(id=0, kind="murder", schemer=3, target=2, accomplices=[],
                           started_turn=40, ends_turn=50, outcome=None),
            ],
            secrets=[] if not truth else [
                SecretView(id=0, kind="scheme", event_id=self.secret_event, subject=3,
                           known_by=[3, 5], created_turn=40, exposed_turn=None),
            ],
        )  # fmt: skip

    def story_beats(
        self, after_turn: int = 0, limit: int = 200, *, truth: bool = False
    ) -> StoryBeatPage:
        self._touch()
        beat = StoryBeat(
            beat="usurpation", turn=30, date=GameDate.from_turn(30, first_year=1),
            subjects=[SubjectRef(kind="character", id=3), SubjectRef(kind="title", id=100)],
            cause_events=[5], text="Dara Orrin seized Crown of Vell.",
        )  # fmt: skip
        return StoryBeatPage(world_id="fake-world", beats=[beat][-limit:])


@pytest.fixture
def iviewer():  # type: ignore[no-untyped-def]
    yield from start_viewer(IntrigueSession())


def test_alliances(iviewer: Any) -> None:
    status, d = iviewer.get("/api/alliances")
    assert status == 200 and [a["id"] for a in d["alliances"]] == [0, 1]
    assert d["alliances"][0]["realm_a"] == 0 and d["alliances"][0]["links"] == [[2, 5]]
    assert d["names"]["realm:0"] == "Crown of Vell" and d["names"]["character:5"] == "Fenna Tasse"
    assert [w["id"] for w in d["wars"]] == [0] and "truth" not in d
    assert d["wars"][0]["joined_realms"] == [1]


def test_factions_crises_uprisings(iviewer: Any) -> None:
    status, d = iviewer.get("/api/factions")
    assert status == 200 and d["factions"][0]["kind"] == "independence"
    assert d["factions"][0]["target_realm"] == 0
    assert d["crises"][0]["claimant"] == 3 and d["uprisings"][0]["province"] == 2
    assert d["names"]["character:3"] == "Dara Orrin"


def test_intrigue_is_marked_truth_and_names_knowers(iviewer: Any) -> None:
    assert iviewer.get("/api/intrigue")[0] == 403  # the truth view is opt-in
    status, d = iviewer.get("/api/intrigue?truth=1")
    assert status == 200 and d["truth"] is True
    assert d["schemes"][0]["known_by"] == [3, 5] and d["secrets"][0]["known_by"] == [3, 5]
    assert d["secrets"][0]["scheme"] == 0
    assert d["names"]["character:3"] == "Dara Orrin"


def test_secret_events_stay_out_of_public_views(iviewer: Any) -> None:
    sid = iviewer.session.secret_event
    types = [e["type"] for e in iviewer.get("/api/events?limit=500")[1]["events"]]
    assert "scheme.started" not in types
    page = iviewer.get("/api/events?limit=500")[1]
    assert sid not in [e["id"] for e in page["events"]]  # the api never hands the viewer secrets
    assert "scheme.started" not in [
        e["type"] for e in iviewer.get("/api/events?latest=100")[1]["events"]
    ]
    assert "scheme.started" not in [
        e["type"] for e in iviewer.get("/api/events?actor=scheme:0&latest=50")[1]["events"]
    ]
    assert not iviewer.get("/api/events?actor=scheme:0&latest=50")[1]["events"]
    assert sid not in [e["id"] for e in iviewer.get("/api/wars/0")[1]["events"]]
    assert sid not in [ln["event_id"] for ln in iviewer.get("/api/houses/0/chronicle")[1]["lines"]]
    assert sid not in [e["id"] for e in iviewer.get("/api/provinces/2")[1]["recent_events"]]
    truth = iviewer.get("/api/events?actor=scheme:0&latest=50&truth=1")[1]["events"]
    assert [e["id"] for e in truth] == [sid] and truth[0]["text"].startswith("Dara Orrin")
    assert iviewer.get(f"/api/events/{sid}")[0] == 404  # secret records are not public
    assert iviewer.get(f"/api/events/{sid}?truth=1")[0] == 200  # the debug page links with the flag


def test_beats(iviewer: Any) -> None:
    status, d = iviewer.get("/api/beats?limit=5")
    assert status == 200 and d["beats"][0]["beat"] == "usurpation"
    assert d["names"]["title:100"] == "Crown of Vell"
    assert iviewer.get("/api/beats?limit=0")[0] == 400


def test_endpoints_without_step3b_lists_are_empty_not_errors(
    pviewer: Any,  # noqa: F811
    viewer: Any,
) -> None:
    for path in ("/api/alliances", "/api/factions", "/api/intrigue?truth=1"):
        status, d = pviewer.get(path)
        assert status == 200
        assert not any(d[k] for k in d if k in ("alliances", "factions", "schemes", "secrets"))
        assert viewer.get(path)[0] == 501  # a world with no politics() at all
    assert viewer.get("/api/beats")[0] == 501


@pytest.mark.parametrize("typ,roles,expect", [
    ("alliance.formed", ["a", "b"], "swore an alliance"),
    ("alliance.ended", ["a", "b"], "ended"),
    ("alliance.broken", ["breaker", "victim"], "broke faith"),
    ("war.call", ["caller", "ally"], "called"),
    ("war.joined", ["caller", "ally"], "joined the war"),
    ("war.call_refused", ["caller", "ally"], "refused"),
    ("faction.formed", ["leader", "target"], "formed a faction"),
    ("faction.ultimatum", ["leader", "liege"], "ultimatum"),
    ("faction.conceded", ["leader", "liege"], "conceded"),
    ("crisis.began", ["title"], "succession crisis"),
    ("uprising.began", ["holder"], "Peasants rose"),
    ("uprising.succeeded", ["holder"], "drove out"),
    ("scheme.started", ["schemer", "target"], "secret scheme"),
    ("scheme.discovered", ["discoverer", "schemer"], "uncovered"),
    ("secret.learned", ["learner"], "learned a secret"),
    ("blackmail.exacted", ["blackmailer", "victim"], "blackmailed"),
    ("marriage.arranged", ["groom", "bride"], "marriage was arranged"),
])  # fmt: skip
def test_new_templates_render_clean(typ: str, roles: list[str], expect: str) -> None:
    from livingworld.contracts import ActorRef, EntityRef, EventRecord, Summary

    actors = [ActorRef(kind="character", id=2, role=r) for r in roles]
    record = EventRecord(
        id=1, turn=1, date=GameDate.from_turn(1, first_year=1), type=typ, system="x",
        actors=actors, place=EntityRef(kind="province", id=1), summary=Summary(key=typ, params={}),
    )  # fmt: skip
    text = render_summary(record, lambda k, i: f"N{k[0]}{i}")
    assert expect in text and not BAD_TEXT.search(text), text


def _render(typ: str, roles: list[str], details: dict[str, Any], params: dict[str, Any]) -> str:
    from livingworld.contracts import EventRecord, Summary

    actors = [ActorRef(kind="character", id=2, role=r) for r in roles]
    record = EventRecord(
        id=1, turn=1, date=GameDate.from_turn(1, first_year=1), type=typ, system="x",
        actors=actors, place=EntityRef(kind="province", id=1),
        summary=Summary(key=typ, params=params), details=details,
    )  # fmt: skip
    return render_summary(record, lambda k, i: f"N{k[0]}{i}")


@pytest.mark.parametrize("cause,expect", [
    ("execution", "was executed, aged 24."),
    ("murder", "was murdered, aged 24."),
    ("battle", "fell in battle, aged 24."),
    ("illness", "died of illness, aged 24."),
    ("old_age", "died of old age, aged 24."),
])  # fmt: skip
def test_death_wording_for_every_cause(cause: str, expect: str) -> None:
    text = _render("character.died", ["character"], {"cause": cause, "age": 24},
                   {"cause": cause, "age": 24})  # fmt: skip
    assert text.endswith(expect) and "died execution" not in text and "?" not in text


def test_alliance_renewal_wording() -> None:
    fresh = _render("alliance.formed", ["a", "b"], {"links": [[1, 2]]}, {})
    renewed = _render("alliance.formed", ["a", "b"], {"renewal": True, "links": [[1, 2]]}, {})
    assert "swore an alliance" in fresh and renewed.endswith("renewed their alliance.")


def test_army_lines_do_not_need_a_commander() -> None:
    raised = _render("army.raised", ["owner", "army"], {}, {"strength": 100})
    marched = _render("army.marched", ["army"], {}, {"purpose": "attack"})
    assert "?" not in raised and "?" not in marched, (raised, marched)
