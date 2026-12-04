"""The checked-in JSON Schema files and example documents match the contract code.

Non-Python viewers (Godot, a web frontend) work from these files, so drift must fail CI.
"""

from __future__ import annotations

import importlib.resources
import json
import re
from typing import Any

import pytest

from livingworld.contracts import EVENT_SCHEMA_VERSION, EventRecord, QualityReport
from tools import export_schemas
from tools.export_schemas import (
    EXAMPLES_DIR,
    ROOT_TYPES,
    SCHEMA_DIR,
    SUMMARY_TEMPLATES_FILE,
    build_examples,
    build_schemas,
)

SCHEMA_FOR_EXAMPLE = {r.example_file: r.schema_file for r in ROOT_TYPES if r.example_file}
READER_FOR_SCHEMA = {r.schema_file: r.cls for r in ROOT_TYPES}
EXAMPLE_FOR_CLASS = {r.cls: r.example_file for r in ROOT_TYPES if r.example_file}
EVENT_RECORD_SCHEMA = f"event_record.v{EVENT_SCHEMA_VERSION}.json"


# ---- a tiny stdlib validator for the subset of JSON Schema the exporter emits ---------------


def validate(instance: Any, schema: dict[str, Any], root: dict[str, Any], path: str = "$") -> None:
    if "$ref" in schema:
        name = schema["$ref"].removeprefix("#/$defs/")
        validate(instance, root["$defs"][name], root, path)
        return
    if "anyOf" in schema:
        errors = []
        for option in schema["anyOf"]:
            try:
                validate(instance, option, root, path)
                return
            except AssertionError as exc:
                errors.append(str(exc))
        raise AssertionError(f"{path}: matches no anyOf option ({errors})")
    kind = schema.get("type")
    checks = {
        "null": lambda v: v is None,
        "boolean": lambda v: type(v) is bool,
        "integer": lambda v: type(v) is int,
        "number": lambda v: type(v) in (int, float),
        "string": lambda v: type(v) is str,
        "array": lambda v: type(v) is list,
        "object": lambda v: type(v) is dict,
    }
    if kind is not None:
        assert checks[kind](instance), f"{path}: expected {kind}, got {instance!r}"
    if "const" in schema:
        assert instance == schema["const"], f"{path}: expected const {schema['const']!r}"
    if "pattern" in schema:
        assert re.search(schema["pattern"], instance), f"{path}: {instance!r} fails pattern"
    if "minimum" in schema:
        assert instance >= schema["minimum"], f"{path}: below minimum"
    if "maximum" in schema:
        assert instance <= schema["maximum"], f"{path}: above maximum"
    if kind == "array" and "items" in schema:
        for i, item in enumerate(instance):
            validate(item, schema["items"], root, f"{path}[{i}]")
    if kind == "object":
        for key in schema.get("required", []):
            assert key in instance, f"{path}: missing required {key!r}"
        for key, sub in schema.get("properties", {}).items():
            if key in instance:
                validate(instance[key], sub, root, f"{path}.{key}")


def _load(path: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _object_schemas(schema: dict[str, Any]) -> list[dict[str, Any]]:
    return [schema, *schema.get("$defs", {}).values()]


# ---- drift ----------------------------------------------------------------------------------


def test_checked_in_files_match_the_code() -> None:
    """Fails when a contract changes without `python -m tools.export_schemas` being re-run."""
    messages: list[str] = []
    assert export_schemas.main(["--check"], out=messages.append) == 0, "\n".join(messages)


def test_check_mode_detects_drift(monkeypatch: pytest.MonkeyPatch) -> None:
    real = export_schemas.build_schemas

    def drifted() -> dict[str, Any]:
        schemas = real()
        schemas["quality_report.v1.json"]["properties"]["new_field"] = {"type": "string"}
        return schemas

    monkeypatch.setattr(export_schemas, "build_schemas", drifted)
    messages: list[str] = []
    assert export_schemas.main(["--check"], out=messages.append) == 1
    assert any("quality_report.v1.json" in m for m in messages)


def test_expected_file_set() -> None:
    expected = [*build_schemas(), SUMMARY_TEMPLATES_FILE]
    expected += [p.name for p in export_schemas.superseded_files()]  # kept forever
    assert sorted(p.name for p in SCHEMA_DIR.glob("*.json")) == sorted(expected)
    assert sorted(p.name for p in EXAMPLES_DIR.glob("*.json")) == sorted(build_examples())


# ---- schema shape -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(READER_FOR_SCHEMA))
def test_schema_header_and_open_objects(name: str) -> None:
    schema = _load(SCHEMA_DIR / name)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].startswith("urn:livingworld:schema:")
    text = json.dumps(schema)
    assert '"enum"' not in text, "enum-like strings must stay open (use examples, not enum)"
    for obj in _object_schemas(schema):
        assert obj["additionalProperties"] is True
        assert set(obj["required"]) <= set(obj["properties"])


@pytest.mark.parametrize(("name", "cls"), sorted(READER_FOR_SCHEMA.items()))
def test_minimal_document_with_only_required_fields_is_accepted(name: str, cls: type) -> None:
    """`required` is not too lax: a document holding only required keys must still be read."""
    schema = _load(SCHEMA_DIR / name)
    if cls is EventRecord:
        example = _load(EXAMPLES_DIR / "event_page.example.json")["events"][1]
    else:
        example = _load(EXAMPLES_DIR / EXAMPLE_FOR_CLASS[cls])

    def strip(doc: Any, sub: dict[str, Any]) -> Any:
        if "$ref" in sub:
            sub = schema["$defs"][sub["$ref"].removeprefix("#/$defs/")]
        if "anyOf" in sub and doc is not None:
            sub = next(o for o in sub["anyOf"] if o.get("type") != "null")
            return strip(doc, sub)
        if sub.get("type") == "array" and isinstance(doc, list):
            return [strip(x, sub["items"]) for x in doc]
        if sub.get("type") == "object" and "properties" in sub and isinstance(doc, dict):
            return {
                k: strip(v, sub["properties"][k]) for k, v in doc.items() if k in sub["required"]
            }
        return doc

    minimal = strip(example, schema)
    cls.from_dict(minimal)  # must not raise


# ---- examples ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("example", "schema_name"), sorted(SCHEMA_FOR_EXAMPLE.items()))
def test_examples_validate_against_their_schema(example: str, schema_name: str) -> None:
    schema = _load(SCHEMA_DIR / schema_name)
    validate(_load(EXAMPLES_DIR / example), schema, schema)


def test_each_event_in_the_example_page_validates_against_event_record_schema() -> None:
    schema = _load(SCHEMA_DIR / EVENT_RECORD_SCHEMA)
    for event in _load(EXAMPLES_DIR / "event_page.example.json")["events"]:
        validate(event, schema, schema)


def test_validator_rejects_bad_documents() -> None:
    """The mini validator is not a no-op."""
    schema = _load(SCHEMA_DIR / EVENT_RECORD_SCHEMA)
    good = _load(EXAMPLES_DIR / "event_page.example.json")["events"][2]
    for mutate in (
        lambda d: d.pop("id"),
        lambda d: d.update(type="NotDotted"),
        lambda d: d.update(id=-1),
        lambda d: d["date"].update(month=13),
        lambda d: d.update(place={"kind": "province"}),
        lambda d: d.update(schema_version=EVENT_SCHEMA_VERSION + 1),
    ):
        bad = json.loads(json.dumps(good))
        mutate(bad)
        with pytest.raises(AssertionError):
            validate(bad, schema, schema)


@pytest.mark.parametrize("name", sorted(SCHEMA_FOR_EXAMPLE))
def test_schema_properties_match_what_the_writer_emits(name: str) -> None:
    schema = _load(SCHEMA_DIR / SCHEMA_FOR_EXAMPLE[name])
    doc = _load(EXAMPLES_DIR / name)
    assert set(schema["properties"]) == set(doc)


# ---- packaging --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rel",
    [
        *sorted(build_schemas()),
        SUMMARY_TEMPLATES_FILE,
        *(f"examples/{n}" for n in sorted(build_examples())),
    ],
)
def test_schema_files_are_package_resources(rel: str) -> None:
    resource = importlib.resources.files("livingworld.contracts").joinpath("schemas", rel)
    assert resource.is_file()
    json.loads(resource.read_text(encoding="utf-8"))


def test_real_step0_report_matches_schema_and_round_trips() -> None:
    """Ties the schema to the actual producer, not only to the synthetic example."""
    from livingworld.metrics.report import build_empty_report

    report = build_empty_report(generated_at="2026-12-04T00:00:00Z")
    schema = _load(SCHEMA_DIR / "quality_report.v1.json")
    validate(report.to_dict(), schema, schema)
    assert QualityReport.from_json(report.to_json()).to_json() == report.to_json()
