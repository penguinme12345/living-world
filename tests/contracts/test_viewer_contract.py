"""What a viewer relies on: stable round trips, tolerant reading, a strict writer guard."""

from __future__ import annotations

import copy
import json
from typing import Any

import numpy as np
import pytest

from livingworld.contracts import (
    EVENT_SCHEMA_VERSION,
    MAX_SAFE_INT,
    VERDICTS,
    ActorRef,
    ContractError,
    EntityRef,
    EventPage,
    EventRecord,
    GameDate,
    Metric,
    QualityReport,
    SeedValue,
    Summary,
    TargetBand,
    compute_verdict,
    dumps,
    ensure_json_safe,
    loads,
)
from tools.export_schemas import (
    EXAMPLES_DIR,
    example_event_page,
    example_quality_report,
    render,
)

FREE_FORM = {"details", "params", "detail"}  # free-form JSON objects, not contract objects


def report_dict() -> dict[str, Any]:
    return example_quality_report().to_dict()


def page_dict() -> dict[str, Any]:
    return example_event_page().to_dict()


# ---- round trips --------------------------------------------------------------------------


def test_report_round_trip_is_byte_identical() -> None:
    report = example_quality_report()
    canonical = dumps(report.to_dict())
    again = QualityReport.from_json(canonical)
    assert again == report
    assert dumps(again.to_dict()) == canonical
    assert QualityReport.from_json(report.to_json()).to_json() == report.to_json()


def test_event_page_and_record_round_trip_is_byte_identical() -> None:
    page = example_event_page()
    canonical = page.to_json()
    again = EventPage.from_json(canonical)
    assert again == page
    assert again.to_json() == canonical
    for event in page.events:
        text = dumps(event.to_dict())
        assert dumps(EventRecord.from_dict(loads(text)).to_dict()) == text


def test_canonical_json_is_compact_sorted_and_utf8() -> None:
    page = EventPage(
        world_id="w",
        events=[
            EventRecord(
                id=1,
                turn=0,
                date=GameDate(year=1, month=1),
                type="character.birth",
                system="lifecycle",
                summary=Summary(key="character.birth", params={"name": "Æthelric Ó Dálaigh"}),
            )
        ],
    )
    text = page.to_json()
    assert "Æthelric Ó Dálaigh" in text  # not \u-escaped
    assert ": " not in text and ", " not in text
    keys = list(json.loads(text))
    assert keys == sorted(keys)


@pytest.mark.parametrize(
    ("name", "cls"),
    [("quality_report.example.json", QualityReport), ("event_page.example.json", EventPage)],
)
def test_example_files_redump_identically(name: str, cls: Any) -> None:
    text = (EXAMPLES_DIR / name).read_text(encoding="utf-8")
    obj = cls.from_json(text)
    assert render(obj.to_dict()) == text


def test_example_report_is_consistent_and_covers_every_verdict() -> None:
    report = QualityReport.from_json((EXAMPLES_DIR / "quality_report.example.json").read_bytes())
    assert report.consistency_errors() == []
    assert {m.verdict for m in report.metrics} >= {"in_band", "high", "no_band", "no_value"}
    assert {m.status for m in report.metrics} == {"active", "pending"}
    assert report.summary.overall == "fail"


# ---- forward compatibility: unknown fields ------------------------------------------------


def _inject_unknown(node: Any, counter: list[int]) -> None:
    """Add an unknown key to every contract object in the tree (not inside free-form dicts)."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key not in FREE_FORM:
                _inject_unknown(value, counter)
        node["x_future_field"] = {"nested": [1, "two", None]}
        counter[0] += 1
    elif isinstance(node, list):
        for item in node:
            _inject_unknown(item, counter)


def test_report_reader_ignores_unknown_fields_at_every_level() -> None:
    data = report_dict()
    counter = [0]
    _inject_unknown(data, counter)
    # top, run, summary, 4 metrics, 3 targets (one metric has none), 6 per_seed entries
    assert counter[0] == 1 + 1 + 1 + 4 + 3 + 6
    assert QualityReport.from_dict(data) == example_quality_report()


def test_event_reader_ignores_unknown_fields_at_every_level() -> None:
    data = page_dict()
    counter = [0]
    _inject_unknown(data, counter)
    # page, 6 events, 6 dates, 4 actors, 4 places, 5 summaries
    assert counter[0] == 1 + 6 + 6 + 4 + 4 + 5
    assert EventPage.from_dict(data) == example_event_page()


def test_future_optional_event_fields_are_tolerated() -> None:
    """The add-later fields (known_by, importance, tags, effects) don't break the frozen v1."""
    data = page_dict()["events"][2]
    data.update(
        known_by=[{"kind": "character", "id": 17}],
        importance=0.93,
        tags=["betrayal"],
        effects=[4],
    )
    assert EventRecord.from_dict(data) == example_event_page().events[2]


# ---- forward compatibility: unknown enum-like values --------------------------------------


def test_unknown_report_enum_values_are_kept_as_is() -> None:
    data = report_dict()
    metric = data["metrics"][0]
    metric.update(status="experimental", unit="dragons_per_fortnight", aggregation="median_x")
    data["summary"]["overall"] = "provisional"
    report = QualityReport.from_dict(data)
    assert report.metrics[0].status == "experimental"
    assert report.metrics[0].unit == "dragons_per_fortnight"
    assert report.summary.overall == "provisional"
    assert dumps(report.to_dict()) == dumps(data)


def test_unknown_verdict_value_is_read_and_reported_as_stale_not_rejected() -> None:
    data = report_dict()
    data["metrics"][0]["verdict"] = "suspicious"
    report = QualityReport.from_dict(data)
    assert report.metrics[0].verdict == "suspicious"
    assert any("verdict" in e for e in report.consistency_errors())


def test_unknown_event_enum_values_are_kept_as_is() -> None:
    data = page_dict()["events"][2]
    data.update(type="dragon.awaken", system="mythology", visibility="rumoured")
    data["actors"][0].update(kind="dragon", role="awakener")
    data["place"]["kind"] = "lair"
    event = EventRecord.from_dict(data)
    assert (event.type, event.system, event.visibility) == (
        "dragon.awaken",
        "mythology",
        "rumoured",
    )
    assert event.actors[0] == ActorRef(kind="dragon", id=0, role="awakener")
    assert event.place == EntityRef(kind="lair", id=1)
    assert dumps(event.to_dict()) == dumps(data)


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d.update(schema_version=2), "schema_version"),
        (lambda d: d.update(schema="someone.else"), "schema"),
    ],
)
def test_report_with_other_major_version_or_schema_is_rejected(mutate: Any, match: str) -> None:
    data = report_dict()
    mutate(data)
    with pytest.raises(ContractError, match=match):
        QualityReport.from_dict(data)


def test_event_with_other_major_version_is_rejected() -> None:
    data = page_dict()
    data["events"][0]["schema_version"] = EVENT_SCHEMA_VERSION + 1
    with pytest.raises(ContractError, match="schema_version"):
        EventPage.from_dict(data)


# ---- serialization guard ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bad", "where"),
    [
        (np.int64(3), "$.details.x"),
        (np.float64(0.5), "$.details.x"),
        (np.bool_(True), "$.details.x"),
        ((1, 2), "$.details.x"),
        ({1, 2}, "$.details.x"),
        (b"bytes", "$.details.x"),
        (float("nan"), "$.details.x"),
        (float("inf"), "$.details.x"),
        (2**53, "$.details.x"),
        ([1, np.int32(2)], "$.details.x[1]"),
        ({"deep": {"er": np.float32(1.0)}}, "$.details.x.deep.er"),
    ],
)
def test_guard_rejects_non_json_values_and_names_the_field(bad: Any, where: str) -> None:
    with pytest.raises(ContractError) as info:
        ensure_json_safe({"details": {"x": bad}})
    assert str(info.value).startswith(where)
    with pytest.raises(ContractError):
        dumps({"details": {"x": bad}})


def test_guard_rejects_non_string_keys() -> None:
    with pytest.raises(ContractError, match="not a str"):
        ensure_json_safe({"details": {1: "a"}})


def test_guard_accepts_the_largest_safe_int() -> None:
    ensure_json_safe({"a": MAX_SAFE_INT, "b": -MAX_SAFE_INT, "c": [None, True, 1.5, "s"]})
    assert MAX_SAFE_INT == 2**53 - 1


@pytest.mark.parametrize(
    "make_kw",
    [
        lambda: {"details": {"amount": np.int64(5)}},
        lambda: {"details": {"pair": (1, 2)}},
        lambda: {"summary": Summary(key="k", params={"v": float("nan")})},
        lambda: {"caused_by": [np.int64(1)]},
        lambda: {"actors": [ActorRef(kind="character", id=np.int64(1), role="r")]},
        lambda: {"place": EntityRef(kind="province", id=np.int64(2))},
    ],
)
def test_event_constructors_reject_numpy_and_non_json(make_kw: Any) -> None:
    base: dict[str, Any] = {
        "id": 5,
        "turn": 3,
        "date": GameDate.from_turn(3),
        "type": "war.declared",
        "system": "war",
    }
    with pytest.raises(ContractError):
        EventRecord(**{**base, **make_kw()})


def test_metric_rejects_numpy_values() -> None:
    m = example_quality_report().metrics[0]
    with pytest.raises(ContractError):
        m.with_result(np.float64(1.0))  # type: ignore[arg-type]
    with pytest.raises(ContractError):
        SeedValue(seed=np.int64(1), value=1.0)  # type: ignore[arg-type]


def test_loads_rejects_nan_literals() -> None:
    with pytest.raises(ContractError):
        loads('{"value": NaN}')


# ---- verdicts -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "band", "expected"),
    [
        (None, None, "no_value"),
        (None, TargetBand(min=0.0, max=1.0), "no_value"),
        (0.5, None, "no_band"),
        (0.5, TargetBand(), "no_band"),
        (0.0, TargetBand(min=0.0, max=1.0), "in_band"),  # inclusive low edge
        (1.0, TargetBand(min=0.0, max=1.0), "in_band"),  # inclusive high edge
        (-0.01, TargetBand(min=0.0, max=1.0), "low"),
        (1.01, TargetBand(min=0.0, max=1.0), "high"),
        (1e9, TargetBand(min=50.0), "in_band"),  # open-ended above
        (49.9, TargetBand(min=50.0), "low"),
        (-1e9, TargetBand(max=0.35), "in_band"),  # open-ended below
        (0.36, TargetBand(max=0.35), "high"),
        (1.0, TargetBand(min=1.0, max=1.0), "in_band"),  # point band
    ],
)
def test_verdict_table(value: float | None, band: TargetBand | None, expected: str) -> None:
    assert compute_verdict(value, band) == expected
    assert expected in VERDICTS


def test_with_result_sets_the_verdict_viewers_display() -> None:
    m: Metric = example_quality_report().metrics[0]
    assert m.with_result(100.0).verdict == "high"
    assert m.with_result(None).verdict == "no_value"


# ---- EventRecord invariants ---------------------------------------------------------------


def _event(**kw: Any) -> EventRecord:
    base: dict[str, Any] = {
        "id": 10,
        "turn": 5,
        "date": GameDate.from_turn(5),
        "type": "war.declared",
        "system": "war",
    }
    return EventRecord(**{**base, **kw})


@pytest.mark.parametrize("caused_by", [[10], [11], [-1], [3, 10]])
def test_caused_by_must_point_to_earlier_events(caused_by: list[int]) -> None:
    with pytest.raises(ContractError, match="caused_by"):
        _event(caused_by=caused_by)


def test_caused_by_may_list_several_earlier_events() -> None:
    assert _event(caused_by=[0, 3, 9]).caused_by == [0, 3, 9]


@pytest.mark.parametrize("id_", [-1, MAX_SAFE_INT + 1])
def test_event_id_range(id_: int) -> None:
    with pytest.raises(ContractError):
        _event(id=id_, caused_by=[])


@pytest.mark.parametrize("type_", ["death", "Character.death", "character.", "character death"])
def test_event_type_must_be_dotted_snake_case(type_: str) -> None:
    with pytest.raises(ContractError, match="type"):
        _event(type=type_)


def test_page_ids_strictly_increase() -> None:
    a, b = _event(id=4), _event(id=4)
    with pytest.raises(ContractError, match="increasing"):
        EventPage(world_id="w", events=[a, b])


def test_example_events_are_self_consistent() -> None:
    page = EventPage.from_json((EXAMPLES_DIR / "event_page.example.json").read_text("utf-8"))
    ids = {e.id for e in page.events}
    for e in page.events:
        assert e.date == GameDate.from_turn(e.turn, first_year=page.events[0].date.year)
        assert all(c in ids for c in e.caused_by), "example causes stay inside the page"
    assert {e.visibility for e in page.events} >= {"public", "secret"}
    assert any(e.place is None for e in page.events)
    assert any(e.summary is None for e in page.events)
    assert all(e.text for e in page.events), "the api fills text on read"


def test_inputs_are_not_mutated_by_reading() -> None:
    data = page_dict()
    before = copy.deepcopy(data)
    EventPage.from_dict(data)
    assert data == before
