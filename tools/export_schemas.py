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
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
import types
import typing
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from livingworld.contracts import (
    ENTITY_KINDS,
    EVENT_SCHEMA_VERSION,
    EVENT_TYPE_PATTERN,
    MAX_SAFE_INT,
    QUALITY_REPORT_SCHEMA,
    QUALITY_REPORT_SCHEMA_VERSION,
    VERDICTS,
    VISIBILITIES,
    ActorRef,
    ContractError,
    EntityRef,
    EventPage,
    EventRecord,
    GameDate,
    Metric,
    QualityReport,
    ReportSummary,
    RunInfo,
    SeedValue,
    Summary,
    TargetBand,
    dumps,
)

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


def example_event_page() -> EventPage:
    """A page of events covering refs, causal chains, secrets and optional fields left empty."""

    def ev(id_: int, turn: int, **kw: Any) -> EventRecord:
        return EventRecord(id=id_, turn=turn, date=GameDate.from_turn(turn, first_year=400), **kw)

    events = [
        ev(
            1,
            0,
            type="world.created",
            system="worldgen",
            actors=[ActorRef(kind="world", id=0, role="subject")],
            details={"seed": 11, "provinces": 212},
            summary=Summary(key="world.created", params={"provinces": 212}),
        ),
        ev(
            40,
            25,
            type="scheme.started",
            system="intrigue",
            actors=[
                ActorRef(kind="character", id=17, role="plotter"),
                ActorRef(kind="character", id=4, role="target"),
            ],
            place=EntityRef(kind="province", id=88),
            details={"scheme": {"kind": "scheme", "id": 3}, "method": "poison"},
            summary=Summary(
                key="scheme.started.murder",
                params={
                    "plotter": {"kind": "character", "id": 17, "name": "Edric Vael"},
                    "target": {"kind": "character", "id": 4, "name": "Queen Isolde"},
                },
            ),
            visibility="secret",
        ),
        ev(
            57,
            31,
            type="character.death",
            system="intrigue",
            actors=[
                ActorRef(kind="character", id=4, role="subject"),
                ActorRef(kind="character", id=17, role="killer"),
            ],
            place=EntityRef(kind="province", id=88),
            details={"cause": "poison", "age": 47},
            caused_by=[40],
            summary=Summary(
                key="character.death.poison",
                params={"character": {"kind": "character", "id": 4, "name": "Queen Isolde"}},
            ),
        ),
        ev(
            58,
            31,
            type="title.succession",
            system="succession",
            actors=[
                ActorRef(kind="title", id=2, role="title"),
                ActorRef(kind="character", id=9, role="heir"),
            ],
            details={"law": "eldest_child", "regency": False},
            caused_by=[57],
            summary=None,
            visibility="public",
        ),
    ]
    return EventPage(world_id="example-world", events=events, next_after_id=58)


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
}

#: Constant values per (type, field).
CONSTS: dict[tuple[type, str], Any] = {
    (QualityReport, "schema"): QUALITY_REPORT_SCHEMA,
    (QualityReport, "schema_version"): QUALITY_REPORT_SCHEMA_VERSION,
    (EventRecord, "schema_version"): EVENT_SCHEMA_VERSION,
    (EventPage, "schema_version"): EVENT_SCHEMA_VERSION,
}

#: Open string sets per (type, field): listed as examples, never enforced.
OPEN_VALUES: dict[tuple[type, str], tuple[str, ...]] = {
    (Metric, "status"): METRIC_STATUSES,
    (Metric, "verdict"): VERDICTS,
    (ReportSummary, "overall"): OVERALLS,
    (EventRecord, "visibility"): VISIBILITIES,
    (EntityRef, "kind"): ENTITY_KINDS,
    (ActorRef, "kind"): ENTITY_KINDS,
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


def build_schemas() -> dict[str, dict[str, Any]]:
    """File name -> JSON Schema document, generated from the contract types."""
    _collect_samples(example_quality_report(), example_event_page())
    rules = (
        "Readers ignore unknown properties; enum-like strings are open; adding an optional "
        "property does not bump schema_version."
    )
    return {
        f"quality_report.v{QUALITY_REPORT_SCHEMA_VERSION}.json": _root_schema(
            QualityReport,
            f"urn:livingworld:schema:quality_report:v{QUALITY_REPORT_SCHEMA_VERSION}",
            "Living World world-quality report",
            "World-quality report written by `python -m livingworld.metrics`. " + rules,
        ),
        f"event_record.v{EVENT_SCHEMA_VERSION}.json": _root_schema(
            EventRecord,
            f"urn:livingworld:schema:event_record:v{EVENT_SCHEMA_VERSION}",
            "Living World event record (DRAFT, frozen at Step 1)",
            "One event of the objective event log (D-03). " + rules,
        ),
        f"event_page.v{EVENT_SCHEMA_VERSION}.json": _root_schema(
            EventPage,
            f"urn:livingworld:schema:event_page:v{EVENT_SCHEMA_VERSION}",
            "Living World event page (DRAFT, frozen at Step 1)",
            "A batch of events handed to a viewer: file dump, API page or stream message. " + rules,
        ),
    }


def build_examples() -> dict[str, dict[str, Any]]:
    """File name (under examples/) -> example document."""
    return {
        "quality_report.example.json": example_quality_report().to_dict(),
        "event_page.example.json": example_event_page().to_dict(),
    }


def render(doc: dict[str, Any]) -> str:
    """Canonical file text: sorted keys, 2-space indent, trailing newline."""
    return dumps(doc, indent=2) + "\n"


def expected_files() -> dict[Path, str]:
    files = {SCHEMA_DIR / name: render(doc) for name, doc in build_schemas().items()}
    files.update({EXAMPLES_DIR / name: render(doc) for name, doc in build_examples().items()})
    return files


def _stale(expected: dict[Path, str]) -> list[Path]:
    stale = []
    for path, text in expected.items():
        # read_text uses universal newlines, so a CRLF checkout (core.autocrlf) still matches.
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            stale.append(path)
    known = set(expected)
    for directory in (SCHEMA_DIR, EXAMPLES_DIR):
        if directory.is_dir():
            stale.extend(p for p in sorted(directory.glob("*.json")) if p not in known)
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
