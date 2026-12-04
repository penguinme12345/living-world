"""RunStatus contract and event summary templates (both frontend-owned)."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from livingworld.contracts import (
    ActorRef,
    ContractError,
    EntityRef,
    EventRecord,
    GameDate,
    Summary,
    dumps,
)
from livingworld.contracts.run import RUN_STATES, RUN_STATUS_SCHEMA_VERSION, RunStatus
from livingworld.contracts.summaries import (
    MISSING,
    SUMMARY_TEMPLATES,
    VALUE_TEXT,
    humanize_type,
    render_summary,
    templates_document,
)
from tools.export_schemas import SCHEMA_DIR, SUMMARY_TEMPLATES_FILE, example_run_status

# ---- RunStatus ------------------------------------------------------------------------------


def status_dict() -> dict[str, Any]:
    return example_run_status().to_dict()


def test_run_status_round_trip_is_byte_identical() -> None:
    st = example_run_status()
    text = st.to_json()
    assert RunStatus.from_json(text) == st
    assert RunStatus.from_json(text).to_json() == text


def test_run_status_tolerates_unknown_fields_and_states() -> None:
    data = status_dict()
    data["x_future"] = {"a": 1}
    data["date"]["x_future"] = 1
    data["state"] = "rewinding"
    st = RunStatus.from_dict(data)
    assert st.state == "rewinding"
    assert "rewinding" not in RUN_STATES


def test_run_status_minimal_document() -> None:
    st = RunStatus.from_dict(
        {
            "schema_version": RUN_STATUS_SCHEMA_VERSION,
            "world_id": "w",
            "seed": 1,
            "turn": 0,
            "date": {"year": 1, "month": 1},
            "state": "paused",
        }
    )
    assert st.target_tps is None and st.last_event_id is None and st.ff_remaining == 0


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"schema_version": RUN_STATUS_SCHEMA_VERSION + 1}, "schema_version"),
        ({"turn": -1}, "turn"),
        ({"target_tps": 0}, "target_tps"),
        ({"target_tps": float("nan")}, "target_tps"),
        ({"ff_remaining": -3}, "ff_remaining"),
        ({"seed": 1.5}, "seed"),
        ({"state": None}, "state"),
    ],
)
def test_run_status_rejects_bad_values(change: dict[str, Any], match: str) -> None:
    data = {**status_dict(), **change}
    with pytest.raises(ContractError, match=match):
        RunStatus.from_dict(data)


def test_run_status_rejects_numpy() -> None:
    with pytest.raises(ContractError):
        RunStatus(
            world_id="w",
            seed=1,
            turn=np.int64(3),  # type: ignore[arg-type]
            date=GameDate(year=1, month=1),
            state="paused",
        )


# ---- summaries ------------------------------------------------------------------------------

NAMES = {("province", 1): "Orrin", ("province", 0): "Vell", ("realm", 0): "Crown of Vell"}


def names(kind: str, id_: int) -> str | None:
    return NAMES.get((kind, id_))


def event(type_: str, *, key: str | None = None, params: dict[str, Any] | None = None,
          **kw: Any) -> EventRecord:  # fmt: skip
    summary = Summary(key=key or type_, params=params or {})
    return EventRecord(
        id=9, turn=20, date=GameDate.from_turn(20), type=type_, system="test", summary=summary, **kw
    )


ORRIN = EntityRef(kind="province", id=1)
OWNER = [ActorRef(kind="realm", id=0, role="owner")]


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        (
            event("world.created", details={"seed": 7, "provinces": 212}),
            "The world took shape: 212 provinces, seed 7.",
        ),
        (
            event(
                "realm.founded",
                actors=[ActorRef(kind="realm", id=0, role="subject")],
                place=EntityRef(kind="province", id=0),
                details={"realm": 0, "capital": 0},
            ),
            "Crown of Vell was founded, seated at Vell.",
        ),
        (event("calendar.year_began", details={"year": 12}), "Year 12 began."),
        (
            event("calendar.season_began", details={"season": "autumn", "year": 3}),
            "Autumn of year 3 began.",
        ),
        (
            event("province.harvest", actors=OWNER, place=ORRIN, details={"quality": "poor"}),
            "Orrin brought in a poor harvest.",
        ),
        (
            event(
                "province.development_changed",
                actors=OWNER,
                place=ORRIN,
                details={"from": 4, "to": 5, "reason": "drift"},
            ),
            "Development in Orrin went from 4 to 5 after years of slow change.",
        ),
    ],
)
def test_step1_catalogue_renders(record: EventRecord, expected: str) -> None:
    assert render_summary(record, names) == expected


def test_every_template_is_well_formed() -> None:
    import string

    for key, template in SUMMARY_TEMPLATES.items():
        fields = [f for _, f, _, _ in string.Formatter().parse(template) if f is not None]
        assert all(f.isidentifier() or f in ("from",) for f in fields), key
        assert template.endswith("."), key
        assert "{" not in render_summary(event(key), names), key


def test_unknown_names_fall_back_to_kind_and_id() -> None:
    record = event("province.harvest", place=EntityRef(kind="province", id=42),
                   details={"quality": "bountiful"})  # fmt: skip
    assert render_summary(record) == "province #42 brought in a bountiful harvest."


def test_missing_values_render_as_placeholder_not_error() -> None:
    assert render_summary(event("province.harvest")) == f"{MISSING} brought in {MISSING} harvest."


def test_unknown_value_text_is_shown_raw() -> None:
    record = event("province.harvest", place=ORRIN, details={"quality": "legendary"})
    assert render_summary(record, names) == "Orrin brought in legendary harvest."


def test_unknown_type_gets_a_generic_line() -> None:
    assert render_summary(event("dragon.awaken", place=ORRIN), names) == ("Dragon awaken at Orrin.")
    assert render_summary(event("dragon.awaken")) == "Dragon awaken."
    assert humanize_type("province.development_changed") == "Province development changed"


def test_summary_key_wins_over_type_and_falls_back_to_type() -> None:
    record = event("province.harvest", key="province.harvest.unknown_variant", place=ORRIN,
                   details={"quality": "failed"})  # fmt: skip
    assert render_summary(record, names) == "Orrin brought in a failed harvest."


def test_refs_and_given_names_in_params() -> None:
    record = event(
        "realm.founded",
        params={"realm": {"kind": "realm", "id": 5, "name": "Crown of Asha"}},
        place=ORRIN,
    )
    assert render_summary(record, names) == "Crown of Asha was founded, seated at Orrin."


def test_a_broken_name_lookup_never_breaks_rendering() -> None:
    def broken(kind: str, id_: int) -> str | None:
        raise KeyError(kind)

    record = event("province.harvest", place=ORRIN, details={"quality": "poor"})
    assert render_summary(record, broken) == "province #1 brought in a poor harvest."


def test_format_injection_is_inert() -> None:
    """Values are never re-parsed as templates, and attribute access in values does nothing."""
    record = event("calendar.year_began", details={"year": "{place.__class__} {0} {}"}, place=ORRIN)
    assert render_summary(record, names) == "Year {place.__class__} {0} {} began."


@pytest.mark.parametrize(
    "details",
    [{"year": None}, {"year": [1, 2]}, {"year": True}, {"year": 3.0}, {"year": {"a": 1}}],
)
def test_odd_value_types_render(details: dict[str, Any]) -> None:
    out = render_summary(event("calendar.year_began", details=details))
    assert out.startswith("Year ") and out.endswith(" began.")


def test_templates_document_is_exported_and_json_safe() -> None:
    doc = templates_document()
    dumps(doc)
    assert doc["templates"] == SUMMARY_TEMPLATES
    assert doc["value_text"] == VALUE_TEXT
    assert "render_summary" not in doc["rules"] and "placeholder" in doc["rules"]
    on_disk = json.loads((SCHEMA_DIR / SUMMARY_TEMPLATES_FILE).read_text(encoding="utf-8"))
    assert on_disk == json.loads(dumps(doc))
