"""Export JSON Schema files and example documents for the viewer contracts (stdlib only).

``python -m tools.export_schemas``          regenerate every file under
                                           ``livingworld/contracts/schemas/``
``python -m tools.export_schemas --check``  exit 1 if any checked-in file differs from the code

Schemas are derived from the contract dataclasses, so they cannot silently drift:

* property names and types come from the dataclass type hints;
* ``required`` is *probed* from the reader: for each field, the example object's ``to_dict()``
  is re-read with that key removed, and the field is required only if ``from_dict`` reports it
  missing. The schema therefore describes what a reader accepts, not what the writer happens to
  emit (the writer always emits every key);
* constraints that type hints cannot express (id range, month range, event type pattern, const
  schema name/version) are taken from the contract constants;
* enum-like strings stay open (``type: string``); the values used today are listed in the
  description and in ``examples``, never in ``enum``. Every object allows additional properties.

The example documents are built here in code and dumped canonically (sorted keys, 2-space indent,
LF line endings), so they always re-dump byte-identically through the contract types.

Superseded schema versions are kept forever: a ``<stem>.vN.json`` whose stem is a current root
type and whose N is below the current version is never deleted and ``--check`` ignores it, so
old files stay readable by anyone pinned to them.
"""

from __future__ import annotations

import argparse
import dataclasses
import re
import sys
import types
import typing
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from livingworld.contracts import (
    CHARACTER_VIEW_SCHEMA,
    CHRONICLE_PAGE_SCHEMA,
    ENTITY_KINDS,
    ESSENCE_MAP_SCHEMA,
    EVENT_SCHEMA_VERSION,
    EVENT_TYPE_PATTERN,
    FAMILY_TREE_SCHEMA,
    HOUSE_VIEW_SCHEMA,
    MAP_SNAPSHOT_SCHEMA,
    MAX_SAFE_INT,
    NO_PROVINCE,
    NOTABLE_SCHEMA,
    PEOPLE_SCHEMA_VERSION,
    QUALITY_REPORT_SCHEMA,
    QUALITY_REPORT_SCHEMA_VERSION,
    SPECIES_OVERVIEW_SCHEMA,
    STATE_SNAPSHOT_SCHEMA,
    STORY_ARCS_SCHEMA,
    VERDICTS,
    VISIBILITIES,
    WORLD_INFO_SCHEMA,
    WORLD_SCHEMA_VERSION,
    ActorRef,
    Border,
    CharacterBrief,
    CharacterView,
    ChronicleLine,
    ChroniclePage,
    ContractError,
    EntityRef,
    EssenceCell,
    EssenceMap,
    EventPage,
    EventRecord,
    FamilyTree,
    GameDate,
    Goal,
    HouseView,
    MapSnapshot,
    Metric,
    NotableMoment,
    NotableView,
    OpinionView,
    Point,
    ProvinceInfo,
    ProvinceState,
    QualityReport,
    Raster,
    RealmView,
    ReportSummary,
    RunInfo,
    SeedValue,
    SkillView,
    SpeciesOverview,
    SpeciesStat,
    StateSnapshot,
    StoryArc,
    StoryArcPage,
    StoryBeat,
    SubjectRef,
    Summary,
    TargetBand,
    TitleView,
    WorldInfo,
    dumps,
)
from livingworld.contracts.run import RUN_STATES, RUN_STATUS_SCHEMA_VERSION, RunStatus
from livingworld.contracts.summaries import render_summary, templates_document

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = REPO_ROOT / "livingworld" / "contracts" / "schemas"
EXAMPLES_DIR = SCHEMA_DIR / "examples"

DRAFT = "https://json-schema.org/draft/2020-12/schema"

# Open value sets that the engine writes today (documented, never enforced as enum).
METRIC_STATUSES = ("active", "pending")
OVERALLS = ("pass", "fail", "incomplete")

# --------------------------------------------------------------------------------------------
# Example documents (also used by tests/contracts as fixtures).
# --------------------------------------------------------------------------------------------


def _metric(name: str, **kw: Any) -> Metric:
    base: dict[str, Any] = {
        "name": name,
        "label": name.replace("_", " ").capitalize(),
        "description": f"What {name} catches.",
        "how_computed": f"How {name} is computed.",
        "unit": "fraction",
        "aggregation": "mean_over_seeds",
        "introduced_in_step": "1",
        "status": "active",
        "target": TargetBand(min=0.0, max=1.0),
        "band_confirmed": False,
        "gate": True,
    }
    base.update(kw)
    return Metric(**base)


def example_quality_report() -> QualityReport:
    """A small report exercising every verdict and status a viewer must render."""
    seeds = [11, 12]
    metrics = [
        _metric(
            "realm_turnover", unit="per_century", target=TargetBand(min=2.0, max=8.0)
        ).with_result(
            4.5,
            per_seed=[SeedValue(seed=11, value=4.0), SeedValue(seed=12, value=5.0)],
            detail={"realms_founded": 9, "realms_destroyed": 7},
        ),
        _metric("event_type_max_share", target=TargetBand(min=None, max=0.35)).with_result(
            0.52,
            per_seed=[SeedValue(seed=11, value=0.5), SeedValue(seed=12, value=0.54)],
            detail={"top_type": "war.declared"},
        ),
        _metric("events_per_year", unit="count", target=None, gate=False).with_result(
            118.25,
            per_seed=[SeedValue(seed=11, value=120.5), SeedValue(seed=12, value=None)],
        ),
        _metric(
            "belief_gap",
            introduced_in_step="4",
            status="pending",
            target=TargetBand(min=0.05, max=0.3),
        ),
    ]
    return QualityReport.build(
        engine_version="0.0.1",
        run=RunInfo(seeds=seeds, years=300, turns_per_year=12, git_commit=None, config_hash=None),
        metrics=metrics,
        generated_at="2026-12-04T00:00:00Z",
        notes=["Example document for viewer developers; values are illustrative."],
    )


EXAMPLE_WORLD = "seed-11-0f3a9c2e"
EXAMPLE_FIRST_YEAR = 1
EXAMPLE_PROVINCES = ("Vell", "Orrin", "Tasse")
EXAMPLE_REALMS = ("Crown of Vell", "Crown of Tasse")


def _example_names(kind: str, id_: int) -> str | None:
    if kind == "house":
        return ("House Vell", "House Orrin")[id_] if 0 <= id_ < 2 else None
    if kind == "character":
        return {2: "Corin Vell"}.get(id_)
    table = {"province": EXAMPLE_PROVINCES, "realm": EXAMPLE_REALMS}.get(kind, ())
    return table[id_] if 0 <= id_ < len(table) else None


def example_event_page() -> EventPage:
    """Step 1 catalogue events plus one future secret event; ``text`` filled as the api does."""

    def ev(id_: int, turn: int, **kw: Any) -> EventRecord:
        record = EventRecord(
            id=id_, turn=turn, date=GameDate.from_turn(turn, first_year=EXAMPLE_FIRST_YEAR), **kw
        )
        return record.with_text(render_summary(record, _example_names))

    owner = [ActorRef(kind="realm", id=0, role="owner")]
    orrin = EntityRef(kind="province", id=1)
    events = [
        ev(
            1,
            0,
            type="world.created",
            system="genesis",
            details={"seed": 11, "provinces": 3, "width": 4, "height": 3},
            summary=Summary(key="world.created", params={}),
        ),
        ev(
            2,
            0,
            type="realm.founded",
            system="genesis",
            actors=[ActorRef(kind="realm", id=0, role="subject")],
            place=EntityRef(kind="province", id=0),
            details={"realm": 0, "tier": "crown", "capital": 0, "provinces": [0, 1]},
            caused_by=[1],
            summary=Summary(key="realm.founded", params={"realm": 0}),
        ),
        ev(
            3,
            8,
            type="province.harvest",
            system="harvest",
            actors=owner,
            place=orrin,
            details={"quality": "failed"},
            summary=Summary(key="province.harvest", params={}),
        ),
        ev(
            4,
            8,
            type="province.development_changed",
            system="development",
            actors=owner,
            place=orrin,
            details={"from": 4, "to": 3, "reason": "failed_harvest"},
            caused_by=[3],
            summary=Summary(key="province.development_changed", params={}),
        ),
        ev(
            5,
            12,
            type="calendar.year_began",
            system="calendar",
            details={"year": 2},
            summary=None,
        ),
        ev(
            6,
            14,
            type="scheme.started",
            system="intrigue",
            actors=[ActorRef(kind="character", id=17, role="plotter")],
            place=orrin,
            details={"method": "poison"},
            caused_by=[4],
            summary=Summary(key="scheme.started.murder", params={}),
            visibility="secret",
        ),
        ev(
            7,
            20,
            type="house.line_moved",
            system="succession",
            actors=[
                ActorRef(kind="house", id=0, role="house"),
                ActorRef(kind="house", id=1, role="previous_house"),
                ActorRef(kind="character", id=2, role="character"),
            ],
            place=EntityRef(kind="province", id=0),
            details={"house": 0, "character": 2, "members": [3, 4], "from": 1},
            summary=Summary(key="house.line_moved", params={"count": 2}),
        ),
    ]
    return EventPage(world_id=EXAMPLE_WORLD, events=events, next_after_id=7)


def example_world_info() -> WorldInfo:
    return WorldInfo(
        world_id=EXAMPLE_WORLD,
        seed=11,
        engine_version="0.1.0",
        generator_version=1,
        config_hash="0f3a9c2e5b7d",
        map_hash="9be1c0aa",
        first_year=EXAMPLE_FIRST_YEAR,
        turns_per_year=12,
        turn=15,
        date=GameDate.from_turn(15, first_year=EXAMPLE_FIRST_YEAR),
        last_event_id=6,
        province_count=3,
        realm_count=2,
        vocabulary={"crown": "Crown", "currency": "marks"},
    )


def example_map_snapshot() -> MapSnapshot:
    """A 4 x 3 map: sea on the left, three provinces, one unclaimed islet cell."""
    n = NO_PROVINCE
    ids = [n, 0, 0, 1,
           n, 0, 1, 1,
           n, 2, 2, n]  # fmt: skip
    water = [1, 0, 0, 0,
             1, 0, 0, 0,
             1, 0, 0, 0]  # fmt: skip
    terrain = [0, 2, 2, 3,
               0, 2, 4, 3,
               0, 2, 2, 5]  # fmt: skip

    def info(i: int, coastal: bool, nbrs: list[int], cells: int) -> ProvinceInfo:
        return ProvinceInfo(
            id=i,
            name=EXAMPLE_PROVINCES[i],
            culture="river",
            terrain="plains",
            fertility=0.625,
            elevation=0.25,
            coastal=coastal,
            river=i == 1,
            lake=False,
            area_cells=cells,
            seat=Point(x=1.5, y=0.5 + i),
            centroid=Point(x=1.75, y=0.75 + i),
            neighbours=nbrs,
        )

    return MapSnapshot(
        world_id=EXAMPLE_WORLD,
        map_hash="9be1c0aa",
        width=4,
        height=3,
        terrain_legend=["sea", "lake", "plains", "forest", "hills", "mountains"],
        terrain=Raster.from_values(4, 3, "u8", terrain),
        province_ids=Raster.from_values(4, 3, "u16", ids),
        water=Raster.from_values(4, 3, "u8", water),
        rivers=Raster.from_values(4, 3, "u8", [0, 0, 1, 1, 0, 0, 1, 0, 0, 0, 0, 0]),
        provinces=[info(0, True, [1, 2], 3), info(1, False, [0, 2], 3), info(2, True, [0, 1], 2)],
        borders=[
            Border(a=0, b=1, length=2, river_crossing=True),
            Border(a=0, b=2, length=2, river_crossing=False),
            Border(a=1, b=2, length=1, river_crossing=False),
        ],
    )


def example_state_snapshot() -> StateSnapshot:
    return StateSnapshot(
        world_id=EXAMPLE_WORLD,
        turn=15,
        date=GameDate.from_turn(15, first_year=EXAMPLE_FIRST_YEAR),
        last_event_id=6,
        provinces=[
            ProvinceState(
                id=0,
                owner=0,
                development=5,
                holder=0,
                march=None,
                crown=2,
                population=1800,
                unrest=0.1,
            ),
            ProvinceState(
                id=1,
                owner=0,
                development=3,
                holder=1,
                march=None,
                crown=2,
                population=900,
                unrest=0.35,
            ),
            ProvinceState(id=2, owner=None, development=2),
        ],
        realms=[
            RealmView(
                id=0,
                name=EXAMPLE_REALMS[0],
                tier="crown",
                capital=0,
                province_count=2,
                founded_turn=0,
                title=2,
                ruler=0,
                house=0,
                law="eldest",
            ),
        ],
        titles=example_titles(),
    )


def example_titles() -> list[TitleView]:
    names = {"character:0": "Aldric Vell", "character:1": "Dara Orrin", "title:2": "Crown of Vell"}
    common = dict(de_jure_liege=2, realm=0, law="eldest", regent=None, claimants=[], names=names)
    return [
        TitleView(id=0, tier="hold", name="Hold of Vell", province=0, holder=0,
                  holder_since_turn=0, liege=2, **common),
        TitleView(id=1, tier="hold", name="Hold of Orrin", province=1, holder=1,
                  holder_since_turn=0, liege=2, **{**common, "claimants": [0]}),
        TitleView(id=2, tier="crown", name="Crown of Vell", province=None, holder=0,
                  holder_since_turn=0, liege=None, **{**common, "de_jure_liege": None}),
    ]  # fmt: skip


EXAMPLE_PEOPLE_NAMES = {
    "character:0": "Aldric Vell",
    "character:1": "Bera",
    "character:2": "Corin Vell",
    "house:0": "House Vell",
    "title:2": "Crown of Vell",
}


def example_character_view() -> CharacterView:
    return CharacterView(
        id=2, name="Corin", sex="male", house=0, culture="river", origin="born",
        birth_turn=-400, birth_date=GameDate.from_turn(-400, first_year=EXAMPLE_FIRST_YEAR),
        death_turn=None, death_date=None, death_cause=None, alive=True, in_court=True, age=33,
        health=82, illness=None, fertility=0.8, traits=["steadfast", "warm"], father=0, mother=1,
        spouse=None, former_spouses=[], children=[], titles=[2], primary_title=2, liege=None,
        regent=None, wards=[], claims=[], epithet=None, names=EXAMPLE_PEOPLE_NAMES,
        opinions=[
            OpinionView(
                toward=0, value=-30, reason="passed_over", reason_text="passed over", since_turn=3,
                half_life_years=10.0, event_id=3,
            )
        ],
        aptitudes={"voice": 9, "steel": 12, "ledger": 7, "shadow": 3, "lore": 11},
        species="human", evolution_stage=0, supernatural_traits=[], essence=10.0,
        # Nothing grants skills before Step 4; the sample shows the record shape.
        skills=[
            SkillView(id="example_skill", tier=1, name="Example skill", theme="example",
                      acquired_turn=0, cause_event=None)
        ],
    )  # fmt: skip


def example_house_view() -> HouseView:
    return HouseView(
        id=0, name="Vell", founder=0, parent_house=None, seat=0, origin="genesis",
        founded_turn=0, founding_event=2, head=2, living_members=3, total_members=5,
        extinct_turn=None, offshoots=[1], titles=[2], names=EXAMPLE_PEOPLE_NAMES,
    )  # fmt: skip


def example_family_tree() -> FamilyTree:
    def brief(id_: int, name: str, sex: str, born: int, **kw: Any) -> CharacterBrief:
        fields: dict[str, Any] = dict(
            house=0, death_turn=None, father=None, mother=None, spouse=None, primary_title=None
        )
        fields.update(kw)
        return CharacterBrief(id=id_, name=name, sex=sex, birth_turn=born, **fields)

    return FamilyTree(
        world_id=EXAMPLE_WORLD, focus=2, house=0, truncated=False,
        members=[
            brief(0, "Aldric", "male", -700, spouse=1, death_turn=-10),
            brief(1, "Bera", "female", -650, house=None, spouse=0, death_turn=-20),
            brief(2, "Corin", "male", -400, father=0, mother=1, primary_title=2),
        ],
        names=EXAMPLE_PEOPLE_NAMES,
    )  # fmt: skip


def example_chronicle_page() -> ChroniclePage:
    return ChroniclePage(
        world_id=EXAMPLE_WORLD,
        house=0,
        lines=[
            ChronicleLine(
                event_id=4,
                turn=15,
                date=GameDate.from_turn(15, first_year=EXAMPLE_FIRST_YEAR),
                text="Edda was born to Fenna and Corin.",
            )
        ],
        next_after_id=None,
    )


def example_story_arcs() -> StoryArcPage:
    when = GameDate.from_turn(15, first_year=EXAMPLE_FIRST_YEAR)
    beat = StoryBeat(
        beat="betrayal",
        turn=15,
        date=when,
        subjects=[SubjectRef(kind="character", id=2)],
        cause_events=[4],
        text="Corin broke faith with his brother.",
    )
    arc = StoryArc(
        id="feud-2",
        kind="feud",
        status="running",
        title="The feud of Corin and Aldric",
        summary="Two brothers will not share a hall.",
        subjects=[SubjectRef(kind="character", id=2)],
        beats=[beat],
        turning_point=0,
        interest=64,
        started_turn=15,
        last_turn=15,
        ended_turn=None,
        started=when,
        last=when,
        secret=False,
    )
    return StoryArcPage(world_id=EXAMPLE_WORLD, turn=15, arcs=[arc], names=EXAMPLE_PEOPLE_NAMES)


def example_notable_view() -> NotableView:
    when = GameDate.from_turn(15, first_year=EXAMPLE_FIRST_YEAR)
    return NotableView(
        id=2, name="Corin", house=0, house_name="House Aldric", sex="male", age=28, living=True,
        traits=["proud"], titles=["Ruler of the Crown of Lian"],
        who="Corin is a proud man of twenty-eight.",
        wants=[
            Goal(kind="crown", text="Wants to win the Crown of Lian.", strength=0.8, secret=False)
        ],
        history=[NotableMoment(event_id=4, turn=15, date=when, text="Corin was born.")],
        arcs=["feud-2"], names=EXAMPLE_PEOPLE_NAMES,
    )  # fmt: skip


def example_species_overview() -> SpeciesOverview:
    return SpeciesOverview(
        world_id=EXAMPLE_WORLD, turn=15, names={"species:human": "Human", **EXAMPLE_PEOPLE_NAMES},
        species=[
            SpeciesStat(species="human", kind="civilised", alive=40, named_total=60, share=0.8,
                        holds_land=5, wild=0, tribes=0),
            SpeciesStat(species="gnarl", kind="monster", alive=3, named_total=3, share=0.06,
                        holds_land=1, wild=64, tribes=1),
        ],
    )  # fmt: skip


def example_essence_map() -> EssenceMap:
    return EssenceMap(
        world_id=EXAMPLE_WORLD, turn=15, names=EXAMPLE_PEOPLE_NAMES,
        cells=[
            EssenceCell(province=0, spirit=0.42, wild={}),
            EssenceCell(province=1, spirit=0.71, wild={"gnarl": 64}),
        ],
    )  # fmt: skip


def example_run_status() -> RunStatus:
    return RunStatus(
        world_id=EXAMPLE_WORLD,
        seed=11,
        turn=15,
        date=GameDate.from_turn(15, first_year=EXAMPLE_FIRST_YEAR),
        state="running",
        target_tps=12.0,
        actual_tps=11.8,
        last_event_id=6,
        ff_remaining=0,
        error=None,
    )


# --------------------------------------------------------------------------------------------
# Schema generation
# --------------------------------------------------------------------------------------------

IntRange = tuple[int, int]

#: Integer range per (type, field); every other integer gets the JSON-safe range.
INT_RANGES: dict[tuple[type, str], IntRange] = {
    (EventRecord, "id"): (0, MAX_SAFE_INT),
    (EventRecord, "turn"): (0, MAX_SAFE_INT),
    (EventRecord, "caused_by"): (0, MAX_SAFE_INT),
    (GameDate, "month"): (1, 12),
    (RunStatus, "turn"): (0, MAX_SAFE_INT),
    (RunStatus, "ff_remaining"): (0, MAX_SAFE_INT),
}

#: Constant values per (type, field).
CONSTS: dict[tuple[type, str], Any] = {
    (QualityReport, "schema"): QUALITY_REPORT_SCHEMA,
    (QualityReport, "schema_version"): QUALITY_REPORT_SCHEMA_VERSION,
    (EventRecord, "schema_version"): EVENT_SCHEMA_VERSION,
    (EventPage, "schema_version"): EVENT_SCHEMA_VERSION,
    (WorldInfo, "schema"): WORLD_INFO_SCHEMA,
    (WorldInfo, "schema_version"): WORLD_SCHEMA_VERSION,
    (MapSnapshot, "schema"): MAP_SNAPSHOT_SCHEMA,
    (MapSnapshot, "schema_version"): WORLD_SCHEMA_VERSION,
    (StateSnapshot, "schema"): STATE_SNAPSHOT_SCHEMA,
    (StateSnapshot, "schema_version"): WORLD_SCHEMA_VERSION,
    (Raster, "encoding"): "base64-le",
    (RunStatus, "schema_version"): RUN_STATUS_SCHEMA_VERSION,
    (CharacterView, "schema"): CHARACTER_VIEW_SCHEMA,
    (CharacterView, "schema_version"): PEOPLE_SCHEMA_VERSION,
    (HouseView, "schema"): HOUSE_VIEW_SCHEMA,
    (HouseView, "schema_version"): PEOPLE_SCHEMA_VERSION,
    (FamilyTree, "schema"): FAMILY_TREE_SCHEMA,
    (FamilyTree, "schema_version"): PEOPLE_SCHEMA_VERSION,
    (ChroniclePage, "schema"): CHRONICLE_PAGE_SCHEMA,
    (ChroniclePage, "schema_version"): PEOPLE_SCHEMA_VERSION,
    (StoryArcPage, "schema"): STORY_ARCS_SCHEMA,
    (StoryArcPage, "schema_version"): PEOPLE_SCHEMA_VERSION,
    (SpeciesOverview, "schema"): SPECIES_OVERVIEW_SCHEMA,
    (SpeciesOverview, "schema_version"): PEOPLE_SCHEMA_VERSION,
    (EssenceMap, "schema"): ESSENCE_MAP_SCHEMA,
    (EssenceMap, "schema_version"): PEOPLE_SCHEMA_VERSION,
    (NotableView, "schema"): NOTABLE_SCHEMA,
    (NotableView, "schema_version"): PEOPLE_SCHEMA_VERSION,
}

#: Open string sets per (type, field): listed as examples, never enforced.
OPEN_VALUES: dict[tuple[type, str], tuple[str, ...]] = {
    (Metric, "status"): METRIC_STATUSES,
    (Metric, "verdict"): VERDICTS,
    (ReportSummary, "overall"): OVERALLS,
    (EventRecord, "visibility"): VISIBILITIES,
    (EntityRef, "kind"): ENTITY_KINDS,
    (ActorRef, "kind"): ENTITY_KINDS,
    (Raster, "dtype"): ("u8", "u16"),
    (RunStatus, "state"): RUN_STATES,
}

#: String patterns per (type, field).
PATTERNS: dict[tuple[type, str], str] = {
    (EventRecord, "type"): EVENT_TYPE_PATTERN.pattern,
}

#: Fields that hold free-form JSON objects (their contents are not described).
FREE_FORM_NOTE = "Free-form JSON object; values are plain JSON (no NaN, ints within 2**53)."


def _is_json_value_alias(tp: Any) -> bool:
    return isinstance(tp, typing.TypeAliasType) and tp.__name__ == "JSONValue"


def _type_schema(tp: Any, defs: dict[str, Any], owner: type, name: str) -> dict[str, Any]:
    key = (owner, name)
    if _is_json_value_alias(tp) or tp is Any:
        return {}
    origin = typing.get_origin(tp)
    if origin in (types.UnionType, typing.Union):
        args = typing.get_args(tp)
        options = [_type_schema(a, defs, owner, name) for a in args if a is not type(None)]
        if type(None) in args:
            options.append({"type": "null"})
        return options[0] if len(options) == 1 else {"anyOf": options}
    if origin is list:
        (item,) = typing.get_args(tp)
        return {"type": "array", "items": _type_schema(item, defs, owner, name)}
    if origin is dict:
        return {"type": "object", "description": FREE_FORM_NOTE}
    if dataclasses.is_dataclass(tp):
        _add_def(tp, defs)
        return {"$ref": f"#/$defs/{tp.__name__}"}
    if tp is bool:
        return {"type": "boolean"}
    if tp is int:
        lo, hi = INT_RANGES.get(key, (-MAX_SAFE_INT, MAX_SAFE_INT))
        out: dict[str, Any] = {"type": "integer", "minimum": lo, "maximum": hi}
    elif tp is float:
        out = {"type": "number"}
    elif tp is str:
        out = {"type": "string"}
    else:
        raise TypeError(f"{owner.__name__}.{name}: unsupported annotation {tp!r}")
    if key in CONSTS:
        out["const"] = CONSTS[key]
    if key in PATTERNS:
        out["pattern"] = PATTERNS[key]
    if key in OPEN_VALUES:
        values = list(OPEN_VALUES[key])
        out["examples"] = values
        out["description"] = (
            "Open set: values written today are " + ", ".join(values) + ". "
            "Readers must show unknown values as-is."
        )
    return out


def _probe_required(cls: type, sample: Any) -> list[str]:
    """Fields whose removal makes ``cls.from_dict`` report a missing required field."""
    full = sample.to_dict()
    required = []
    for key in full:
        partial = {k: v for k, v in full.items() if k != key}
        try:
            cls.from_dict(partial)
        except ContractError as exc:
            if "required field is missing" in str(exc) and f".{key}:" in str(exc):
                required.append(key)
                continue
            raise
    return sorted(required)


#: Filled by :func:`build_schemas` before generation: one sample instance per contract type.
_SAMPLES: dict[type, Any] = {}


def _add_def(cls: type, defs: dict[str, Any]) -> None:
    if cls.__name__ in defs:
        return
    defs[cls.__name__] = {}  # placeholder against recursion
    defs[cls.__name__] = _object_schema(cls, defs)


def _object_schema(cls: type, defs: dict[str, Any]) -> dict[str, Any]:
    hints = typing.get_type_hints(cls)
    fields = [f.name for f in dataclasses.fields(cls)]
    sample = _SAMPLES.get(cls)
    if sample is None:
        raise RuntimeError(f"no example instance of {cls.__name__}; extend the examples")
    emitted = set(sample.to_dict())
    if emitted != set(fields):
        raise RuntimeError(
            f"{cls.__name__}: to_dict() keys {sorted(emitted)} differ from fields {sorted(fields)}"
        )
    doc = (cls.__doc__ or "").strip().splitlines()
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": True,
        "properties": {name: _type_schema(hints[name], defs, cls, name) for name in fields},
        "required": _probe_required(cls, sample),
    }
    if doc and not doc[0].startswith(cls.__name__ + "("):
        schema["description"] = doc[0]
    return schema


def _walk(obj: Any) -> Iterator[Any]:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        yield obj
        for f in dataclasses.fields(obj):
            yield from _walk(getattr(obj, f.name))
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk(item)


def _collect_samples(*roots: Any) -> None:
    _SAMPLES.clear()
    for root in roots:
        for obj in _walk(root):
            _SAMPLES.setdefault(type(obj), obj)


def _root_schema(cls: type, schema_id: str, title: str, description: str) -> dict[str, Any]:
    defs: dict[str, Any] = {}
    body = _object_schema(cls, defs)
    return {
        "$schema": DRAFT,
        "$id": schema_id,
        "title": title,
        "description": description,
        **body,
        "$defs": dict(sorted(defs.items())),
    }


RULES = (
    "Readers ignore unknown properties; enum-like strings are open; adding an optional "
    "property does not bump schema_version."
)


@dataclasses.dataclass(frozen=True)
class RootType:
    """A top-level document type: its schema file and (optionally) its example file."""

    cls: type
    stem: str
    version: int
    title: str
    description: str
    example: Callable[[], Any] | None

    @property
    def schema_file(self) -> str:
        return f"{self.stem}.v{self.version}.json"

    @property
    def example_file(self) -> str | None:
        return None if self.example is None else f"{self.stem}.example.json"


ROOT_TYPES: tuple[RootType, ...] = (
    RootType(
        QualityReport, "quality_report", QUALITY_REPORT_SCHEMA_VERSION,
        "Living World world-quality report",
        "World-quality report written by `python -m livingworld.metrics`.",
        example_quality_report,
    ),
    RootType(
        EventRecord, "event_record", EVENT_SCHEMA_VERSION,
        "Living World event record",
        "One event of the objective event log (D-03). `text` is rendered on read, never stored.",
        None,
    ),
    RootType(
        EventPage, "event_page", EVENT_SCHEMA_VERSION,
        "Living World event page",
        "A batch of events handed to a viewer: file dump, API page or stream message.",
        example_event_page,
    ),
    RootType(
        WorldInfo, "world_info", WORLD_SCHEMA_VERSION,
        "Living World world info",
        "Identity and progress of one world.",
        example_world_info,
    ),
    RootType(
        MapSnapshot, "map_snapshot", WORLD_SCHEMA_VERSION,
        "Living World map snapshot",
        "Static map: base64 little-endian rasters (province_ids 65535 = none) and provinces.",
        example_map_snapshot,
    ),
    RootType(
        StateSnapshot, "state_snapshot", WORLD_SCHEMA_VERSION,
        "Living World state snapshot",
        "Live province owners and development, and realms. Realm colours are derived by viewers "
        "from the realm id: hue = (id * 0.6180339887) mod 1.",
        example_state_snapshot,
    ),
    RootType(
        RunStatus, "run_status", RUN_STATUS_SCHEMA_VERSION,
        "Living World run status",
        "Where a live run is and how fast it goes (debug viewer `/api/status`).",
        example_run_status,
    ),
    RootType(
        CharacterView, "character_view", PEOPLE_SCHEMA_VERSION,
        "Living World character view",
        "One character: vitals, species and fantasy slots, aptitudes, kin, titles, opinions. "
        "`names` maps \"kind:id\" to a display name for every id the view mentions.",
        example_character_view,
    ),
    RootType(
        HouseView, "house_view", PEOPLE_SCHEMA_VERSION,
        "Living World house view",
        "One house: founder, parent house, seat, head, offshoots and titles held.",
        example_house_view,
    ),
    RootType(
        FamilyTree, "family_tree", PEOPLE_SCHEMA_VERSION,
        "Living World family tree",
        "Characters around a focus, with their parent and spouse links; the viewer lays it out.",
        example_family_tree,
    ),
    RootType(
        ChroniclePage, "chronicle_page", PEOPLE_SCHEMA_VERSION,
        "Living World chronicle page",
        "One house's chronicle: rendered event lines, oldest first, paged by event id.",
        example_chronicle_page,
    ),
    RootType(
        StoryArcPage, "story_arcs", PEOPLE_SCHEMA_VERSION,
        "Living World story arcs",
        "Running and ended story arcs, most interesting first. Arcs with `secret` true use "
        "hidden events: a public view leaves them out.",
        example_story_arcs,
    ),
    RootType(
        NotableView, "notable_view", PEOPLE_SCHEMA_VERSION,
        "Living World notable view",
        "A notable character: who they are, what they want (goals marked `secret` are hidden "
        "plans) and their own history.",
        example_notable_view,
    ),
    RootType(
        SpeciesOverview, "species_overview", PEOPLE_SCHEMA_VERSION,
        "Living World species overview",
        "Each species at a glance: named characters alive, land held, wild population, tribes.",
        example_species_overview,
    ),
    RootType(
        EssenceMap, "essence_map", PEOPLE_SCHEMA_VERSION,
        "Living World essence map",
        "The ambient spirit field and the wild monster populations, per province.",
        example_essence_map,
    ),
)  # fmt: skip

SUMMARY_TEMPLATES_FILE = "summary_templates.json"


def build_schemas() -> dict[str, dict[str, Any]]:
    """File name -> JSON Schema document, generated from the contract types."""
    _collect_samples(*(root.example() for root in ROOT_TYPES if root.example is not None))
    return {
        root.schema_file: _root_schema(
            root.cls,
            f"urn:livingworld:schema:{root.stem}:v{root.version}",
            root.title,
            f"{root.description} {RULES}",
        )
        for root in ROOT_TYPES
    }


def build_examples() -> dict[str, dict[str, Any]]:
    """File name (under examples/) -> example document."""
    return {
        root.example_file: root.example().to_dict()
        for root in ROOT_TYPES
        if root.example is not None and root.example_file is not None
    }


def render(doc: dict[str, Any]) -> str:
    """Canonical file text: sorted keys, 2-space indent, trailing newline."""
    return dumps(doc, indent=2) + "\n"


def expected_files() -> dict[Path, str]:
    files = {SCHEMA_DIR / name: render(doc) for name, doc in build_schemas().items()}
    files[SCHEMA_DIR / SUMMARY_TEMPLATES_FILE] = render(templates_document())
    files.update({EXAMPLES_DIR / name: render(doc) for name, doc in build_examples().items()})
    return files


_VERSIONED = re.compile(r"^(?P<stem>[a-z0-9_]+)\.v(?P<version>[0-9]+)\.json$")


def is_superseded(path: Path) -> bool:
    """True for an older version of a current root schema (kept, never regenerated)."""
    if path.parent != SCHEMA_DIR:
        return False
    m = _VERSIONED.match(path.name)
    if m is None:
        return False
    current = {root.stem: root.version for root in ROOT_TYPES}
    stem, version = m.group("stem"), int(m.group("version"))
    return stem in current and version < current[stem]


def superseded_files() -> list[Path]:
    return sorted(p for p in SCHEMA_DIR.glob("*.json") if is_superseded(p))


def _stale(expected: dict[Path, str]) -> list[Path]:
    stale = []
    for path, text in expected.items():
        # read_text uses universal newlines, so a CRLF checkout (core.autocrlf) still matches.
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            stale.append(path)
    known = set(expected)
    for directory in (SCHEMA_DIR, EXAMPLES_DIR):
        if directory.is_dir():
            stale.extend(
                p
                for p in sorted(directory.glob("*.json"))
                if p not in known and not is_superseded(p)
            )
    return stale


def main(argv: list[str] | None = None, out: Callable[[str], None] = print) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.export_schemas")
    parser.add_argument(
        "--check", action="store_true", help="fail if checked-in files differ from the code"
    )
    args = parser.parse_args(argv)
    expected = expected_files()
    stale = _stale(expected)
    if args.check:
        if stale:
            for path in stale:
                out(f"out of date or unexpected: {path.relative_to(REPO_ROOT).as_posix()}")
            out("run `python -m tools.export_schemas` and commit the result")
            return 1
        out(f"schemas OK ({len(expected)} files)")
        return 0
    EXAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    for path, text in expected.items():
        with path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    for path in stale:
        if path not in expected:
            path.unlink()
    out(f"wrote {len(expected)} files to {SCHEMA_DIR.relative_to(REPO_ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
