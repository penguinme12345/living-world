"""The Stories front page endpoints: arcs, featured notable (api or composed), chapters.

Written against a fake session; story_arcs() and notable() shapes follow the Step 3c contract
file and are read tolerantly, so a world without them still gets a front page."""

from __future__ import annotations

import re
from typing import Any

import pytest

from livingworld.contracts import (
    ActorRef,
    EntityRef,
    GameDate,
    Goal,
    NotableMoment,
    NotableView,
    StoryArc,
    StoryArcPage,
    StoryBeat,
    SubjectRef,
)
from tests.viewers.conftest import start_viewer
from tests.viewers.test_intrigue import IntrigueSession

BAD_TEXT = re.compile(r"\?|\w+ #\d+|\{|\}")


class StorySession(IntrigueSession):
    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self._emit(
            10, "title.passed", "succession",
            actors=[ActorRef(kind="title", id=100, role="title"),
                    ActorRef(kind="character", id=2, role="heir"),
                    ActorRef(kind="character", id=0, role="previous"),
                    ActorRef(kind="house", id=0, role="house")],
            place=EntityRef(kind="province", id=0),
            details={"title": 100, "from": 0, "to": 2, "reason": "inheritance"},
        )  # fmt: skip
        self.events_log[-1] = self.events_log[-1].with_text("Corin Vell inherited Crown of Vell.")

    def story_arcs(
        self,
        after_turn: int = 0,
        limit: int = 50,
        status: str | None = None,
        min_interest: int = 20,
        truth: bool = False,
    ) -> StoryArcPage:
        self._touch()
        when = GameDate.from_turn(30, first_year=0)
        beats = [
            StoryBeat(beat="betrayal", turn=t, date=GameDate.from_turn(t, first_year=0),
                      subjects=[SubjectRef(kind="character", id=2)], cause_events=[5],
                      text=text)
            for t, text in ((30, "Corin declared war."), (40, "Corin won a battle."),
                            (50, "Corin took Tasse."))
        ]  # fmt: skip

        def arc(id_: str, st: str, title: str, secret: bool = False) -> StoryArc:
            return StoryArc(
                id=id_, kind="feud", status=st, title=title,
                summary="Corin Vell marched on Tasse and has not yet taken it.",
                subjects=[SubjectRef(kind="character", id=2), SubjectRef(kind="realm", id=1)],
                beats=beats, turning_point=1, interest=70, started_turn=30, last_turn=50,
                ended_turn=None if st == "running" else 60, started=when, last=when,
                secret=secret,
            )  # fmt: skip

        arcs = [
            arc("feud-2", "running", "The Tasse Claim"),
            arc("revolt-9", "running", "The Hidden Plot", secret=True),
            arc("war-1", "ended", "The Old War"),
        ]
        arcs = [
            a for a in arcs if (status is None or a.status == status) and (truth or not a.secret)
        ]
        return StoryArcPage(world_id="w", turn=self.turn, arcs=arcs[:limit], names={})

    def notable(self, character: int, *, truth: bool = False) -> NotableView | None:
        self._touch()
        if character != 2:
            return None
        when = GameDate.from_turn(30, first_year=0)
        return NotableView(
            id=2, name="Corin Vell", house=0, house_name="House Vell", sex="male", age=31,
            living=True, traits=["proud"], titles=["Ruler of the Crown of Vell"],
            who="Corin is a proud ruler.",
            wants=[Goal(kind="crown", text="Wants to win Crown of Tasse.", strength=0.9),
                   *([Goal(kind="scheme", text="Plots against Dara.", strength=0.8, secret=True)]
                     if truth else [])],
            history=[NotableMoment(event_id=5, turn=30, date=when, text="Corin declared war.")],
            arcs=["feud-2"], names={"character:2": "Corin Vell"},
        )  # fmt: skip


@pytest.fixture
def sviewer():  # type: ignore[no-untyped-def]
    yield from start_viewer(StorySession())


def test_stories_with_arcs_and_the_real_notable(sviewer: Any) -> None:
    status, d = sviewer.get("/api/stories")
    assert status == 200 and d["arcs_available"] is True
    assert [a["id"] for a in d["arcs"]] == ["feud-2"]  # the secret arc is hidden
    assert [a["id"] for a in d["ended_arcs"]] == ["war-1"]
    assert d["names"]["character:2"] == "Corin Vell" and d["names"]["realm:1"] == "Crown of Tasse"
    n = d["notable"]  # the first person of the top story
    assert n["name"] == "Corin Vell" and n["house_name"] == "House Vell"
    assert [g["text"] for g in n["wants"]] == ["Wants to win Crown of Tasse."]
    assert d["beats"][0]["text"] == "Dara Orrin seized Crown of Vell."


def test_truth_view_keeps_secret_arcs_and_goals(sviewer: Any) -> None:
    _, d = sviewer.get("/api/stories?truth=1")
    assert {a["id"] for a in d["arcs"]} == {"feud-2", "revolt-9"} and d["truth"] is True
    assert len(d["notable"]["wants"]) == 2


def test_stories_without_the_new_api_still_work(viewer: Any) -> None:
    status, d = viewer.get("/api/stories")
    assert status == 200 and d["arcs"] == [] and d["arcs_available"] is False
    assert d["notable"] is None  # the plain fake has no ruler to feature


def test_notable_by_id_and_404(sviewer: Any) -> None:
    status, n = sviewer.get("/api/notable/2")
    assert status == 200 and n["name"] == "Corin Vell" and len(n["wants"]) == 1
    status, n = sviewer.get("/api/notable/3")  # no real card: composed from the character view
    assert status == 200 and n["name"] == "Dara Orrin" and n["composed"] is True
    assert sviewer.get("/api/notable/999")[0] == 404


def test_chapters_group_reigns_and_wars(sviewer: Any) -> None:
    status, d = sviewer.get("/api/chapters")
    assert status == 200
    kinds = {c["kind"] for c in d["chapters"]}
    assert kinds == {"war", "reign"}
    for c in d["chapters"]:
        assert c["headline"] and not BAD_TEXT.search(c["headline"]), c
    war = next(c for c in d["chapters"] if c["kind"] == "war")
    assert war["ended"] is True and "within the year" in war["headline"]
    reign = next(c for c in d["chapters"] if c["kind"] == "reign")
    assert reign["headline"] == "Corin Vell inherited Crown of Vell." and reign["end_turn"] is None


def test_front_page_is_served_and_default() -> None:
    from pathlib import Path

    from livingworld.viewers.debug import server as srv

    static = Path(srv.__file__).parent / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    assert 'id="stories-pane"' in html and 'class="view-stories"' in html
    assert "stories.js" in html and "stories.js" in srv.STATIC_FILES
