"""Step 4a viewer parts: species overview page, species and spirit map modes, species on cards."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from livingworld.contracts import EssenceCell, EssenceMap, SpeciesOverview, SpeciesStat
from tests.viewers.conftest import start_viewer
from tests.viewers.test_stories import StorySession


class SpeciesSession(StorySession):
    holderless = False

    def state(self) -> Any:
        st = super().state()
        if not self.holderless:
            return st
        return replace(st, provinces=[replace(p, holder=None) for p in st.provinces])

    def species_overview(self) -> SpeciesOverview:
        self._touch()
        stats = [
            SpeciesStat(species="human", kind="civilised", alive=40, named_total=90, share=0.8,
                        holds_land=5, wild=0, tribes=0),
            SpeciesStat(species="gnarl", kind="monster", alive=3, named_total=4, share=0.06,
                        holds_land=1, wild=120, tribes=1),
        ]  # fmt: skip
        return SpeciesOverview(
            world_id="w", turn=self.turn, species=stats,
            names={"species:human": "human", "species:gnarl": "gnarl"},
        )  # fmt: skip

    def essence_map(self) -> EssenceMap:
        self._touch()
        cells = [
            EssenceCell(province=0, spirit=0.2, wild={}),
            EssenceCell(province=1, spirit=0.9, wild={"gnarl": 30, "ooze": 5}),
        ]
        return EssenceMap(world_id="w", turn=self.turn, cells=cells)


@pytest.fixture
def spviewer():  # type: ignore[no-untyped-def]
    yield from start_viewer(SpeciesSession())


def test_species_page_data(spviewer: Any) -> None:
    status, d = spviewer.get("/api/species")
    assert status == 200 and [x["species"] for x in d["species"]] == ["human", "gnarl"]
    assert d["names"]["species:gnarl"] == "gnarl"


def test_species_endpoint_needs_the_new_api(viewer: Any) -> None:
    assert viewer.get("/api/species")[0] == 501


def test_spirit_and_wild_modes(spviewer: Any) -> None:
    _, spirit = spviewer.get("/api/overlay?mode=spirit")
    assert spirit["kind"] == "scalar" and spirit["values"] == {"0": 0.2, "1": 0.9}
    assert spirit["legend"]["min"] == 0.0 and spirit["legend"]["label"] == "spirit"
    _, wild = spviewer.get("/api/overlay?mode=wild")
    assert wild["values"]["1"] == 35.0 and wild["legend"]["label"] == "wild monsters"


def test_species_mode_names_the_dominant_people(spviewer: Any) -> None:
    status, d = spviewer.get("/api/overlay?mode=species")
    assert status == 200 and d["kind"] == "category"
    legend = {x["value"]: x["label"] for x in d["legend"]}
    assert set(d["values"].values()) <= set(legend) and "human" in legend.values()
    assert all(len(x["rgb"]) == 3 for x in d["legend"])


def test_species_mode_falls_back_to_the_wild_crowd(spviewer: Any) -> None:
    spviewer.session.holderless = True
    _, d = spviewer.get("/api/overlay?mode=species")
    legend = {x["value"]: x["label"] for x in d["legend"]}
    assert legend[d["values"]["1"]] == "gnarl (monster)"


def test_species_modes_work_without_the_new_api(viewer: Any) -> None:
    status, d = viewer.get("/api/overlay?mode=species")
    assert status == 200 and set(d["values"].values()) <= {x["value"] for x in d["legend"]}


def test_notable_card_carries_the_species(spviewer: Any) -> None:
    _, n = spviewer.get("/api/notable/2")
    assert n["species_name"].lower() == "human" and n["species"] == "human"
    _, d = spviewer.get("/api/stories")
    assert d["notable"]["species_name"]


def test_map_canvas_is_fitted_when_shown_and_stays_crisp() -> None:
    """The map pane is hidden while Stories is the default, so it must be measured when shown,
    on resize, and in whole device pixels (devicePixelRatio)."""
    from pathlib import Path

    from livingworld.viewers.debug import server as srv

    static = Path(srv.__file__).parent / "static"
    app = (static / "app.js").read_text(encoding="utf-8")
    stories = (static / "stories.js").read_text(encoding="utf-8")
    css = (static / "style.css").read_text(encoding="utf-8")
    assert "devicePixelRatio" in app and "ResizeObserver" in app
    assert "clientWidth || !pane.clientHeight" in app  # a hidden pane is never measured as 0
    assert 'if (view === "map") { fitScale(); renderMap(); }' in stories
    map_rule = next(line for line in css.splitlines() if line.startswith("#map {"))
    assert "max-width" not in map_rule  # the fitted size is set, not squeezed by CSS
