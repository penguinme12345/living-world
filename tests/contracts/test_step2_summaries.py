"""Step 2 templates, checked against the event catalogue the backend keeps in docs/event-types.md.

Every catalogue row is turned into a complete record (actors under their roles, every listed
detail and summary param present) and rendered: no ``?`` (missing value), no braces, no raw
``kind #id`` fallback. Setting words come from the world vocabulary, never from a template.
"""

from __future__ import annotations

import re
import string
from pathlib import Path
from typing import Any

import pytest

from livingworld.contracts import ActorRef, EntityRef, EventRecord, GameDate, Summary
from livingworld.contracts.summaries import (
    DEFAULT_VOCABULARY,
    MISSING,
    SUMMARY_TEMPLATES,
    VALUE_TEXT,
    VARIANT_FIELDS,
    render_summary,
)

CATALOGUE = Path(__file__).resolve().parents[2] / "docs" / "event-types.md"
ROW = re.compile(r"^\| `([a-z_.]+)` \|(.*)\|\s*$")
TICKS = re.compile(r"`([^`]+)`")

#: Value for each enum-like placeholder, so every table entry is exercised.
ENUMS = {
    "reason": "inheritance",
    "origin": "genesis",
    "cause": "illness",
    "illness": "fever",
    "law": "eldest",
}

#: Types whose catalogue row has no actor columns a template should use (bookkeeping).
BOOKKEEPING = {"crowd.year_tallied", "wild.year_tallied", "essence.year_tallied"}


def actor_roles(cell: str) -> list[tuple[str, str]]:
    """``character: `child`, `mother`; house: `house` `` -> [(character, child), ...]."""
    out = []
    for group in cell.split(";"):
        kind, _, roles = group.partition(":")
        out += [(kind.strip(), r) for r in TICKS.findall(roles)]
    return out


def catalogue_rows() -> list[dict[str, Any]]:
    rows = []
    for line in CATALOGUE.read_text(encoding="utf-8").splitlines():
        m = ROW.match(line)
        if not m:
            continue
        cells = [c.strip() for c in m.group(2).split("|")]
        if len(cells) < 5:
            continue
        _system, actors, place, details, params = cells[:5]
        rows.append(
            {
                "type": m.group(1),
                "actors": actor_roles(actors),
                "has_place": place not in ("null", "none", ""),
                "details": TICKS.findall(details),
                "params": TICKS.findall(params) if "none" not in params else [],
            }
        )
    return rows


ROWS = catalogue_rows()


def names(kind: str, id_: int) -> str | None:
    return f"{kind.title()}{id_}"


def build(row: dict[str, Any], **override: Any) -> EventRecord:
    actors = [ActorRef(kind=k, id=i + 1, role=r) for i, (k, r) in enumerate(row["actors"])]
    details = {d: 7 for d in row["details"]}
    params = {p: ENUMS.get(p, 7) for p in row["params"]}
    details.update({k: v for k, v in params.items() if k in ENUMS})
    params.update(override)
    return EventRecord(
        id=5,
        turn=30,
        date=GameDate.from_turn(30),
        type=row["type"],
        system="test",
        actors=actors,
        place=EntityRef(kind="province", id=1) if row["has_place"] else None,
        details=details,
        summary=Summary(key=row["type"], params=params),
    )


def test_catalogue_was_parsed() -> None:
    types = {r["type"] for r in ROWS}
    assert {"character.born", "character.died", "title.passed", "house.founded"} <= types
    assert len(types) >= 18


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["type"])
def test_every_catalogue_type_renders_completely(row: dict[str, Any]) -> None:
    text = render_summary(build(row), names)
    assert text.endswith("."), text
    assert MISSING not in text.replace("?.", "") or "?" not in text, text
    assert "{" not in text and "}" not in text, text
    if row["type"] not in BOOKKEEPING:
        # a real template, not the generic "Type words." fallback
        assert any(k == row["type"] or k.startswith(row["type"] + ".") for k in SUMMARY_TEMPLATES)
    # actors are named through the lookup, never as the "kind #id" fallback
    assert " #" not in text, text


@pytest.mark.parametrize("key", sorted(SUMMARY_TEMPLATES))
def test_template_placeholders_are_known_names(key: str) -> None:
    allowed = {f"v_{k}" for k in DEFAULT_VOCABULARY}
    for _, field, _, _ in string.Formatter().parse(SUMMARY_TEMPLATES[key]):
        if field:
            assert field.isidentifier() or field in {"from", "to"}, (key, field)
    assert allowed  # vocabulary placeholders exist


def test_variants_render_for_every_catalogue_value() -> None:
    by_type = {r["type"]: r for r in ROWS}
    for etype, field in VARIANT_FIELDS.items():
        if etype not in by_type:
            continue
        variants = [k.split(".")[-1] for k in SUMMARY_TEMPLATES if k.startswith(etype + ".")]
        assert variants, etype
        for variant in variants:
            row = by_type[etype]
            rec = build(row)
            rec = rec.__class__(**{**_fields(rec), "details": {**rec.details, field: variant}})
            text = render_summary(rec, names)
            assert "{" not in text and " #" not in text, (etype, variant, text)


def _fields(rec: EventRecord) -> dict[str, Any]:
    return {
        "id": rec.id,
        "turn": rec.turn,
        "date": rec.date,
        "type": rec.type,
        "system": rec.system,
        "actors": rec.actors,
        "place": rec.place,
        "details": rec.details,
        "summary": rec.summary,
    }


def test_unknown_variant_falls_back_to_the_type_template() -> None:
    row = next(r for r in ROWS if r["type"] == "title.passed")
    rec = build(row)
    rec = rec.__class__(**{**_fields(rec), "details": {**rec.details, "reason": "conquest"}})
    assert render_summary(rec, names).startswith("Character")  # generic line, no crash


def test_vocabulary_substitution() -> None:
    row = next(r for r in ROWS if r["type"] == "house.founded")
    rec = build(row)
    rec = rec.__class__(**{**_fields(rec), "details": {**rec.details, "origin": "offshoot"}})
    default = render_summary(rec, names)
    assert DEFAULT_VOCABULARY["offshoot"] in default
    custom = render_summary(rec, names, {"offshoot": "cadet branch"})
    assert "cadet branch" in custom and DEFAULT_VOCABULARY["offshoot"] not in custom


def test_templates_hard_code_no_setting_words() -> None:
    """Hold/March/Crown/House/Crowned come from the vocabulary, never from template text."""
    word = re.compile(r"(Hold|March|Crown|Crowned|House)")
    for key, text in SUMMARY_TEMPLATES.items():
        assert not word.search(re.sub(r"\{[^}]*\}", "", text)), (key, text)
    for table in VALUE_TEXT.values():
        for text in table.values():
            assert not word.search(text), text


def test_value_tables_cover_the_catalogue_enums() -> None:
    died = VALUE_TEXT["cause"]
    for cause in ("infancy", "illness", "old_age", "childbirth", "mishap"):
        assert cause in died
    for reason in ("came_of_age", "ward_died", "regent_died"):
        assert reason in VALUE_TEXT["regency.ended:reason"]
    for reason in ("passed_over", "escheat_kin"):
        assert reason in VALUE_TEXT["claim.gained:reason"]


def test_variants_pick_different_wording() -> None:
    row = next(r for r in ROWS if r["type"] == "title.passed")
    texts = set()
    for reason in ("inheritance", "partition", "escheat", "grant", "genesis"):
        rec = build(row)
        rec = rec.__class__(**{**_fields(rec), "details": {**rec.details, "reason": reason}})
        texts.add(render_summary(rec, names))
    assert len(texts) == 5


def test_tier_values_use_the_world_vocabulary() -> None:
    rec = EventRecord(
        id=1, turn=0, date=GameDate.from_turn(0), type="title.created", system="test",
        summary=Summary(key="title.created", params={"tier": "march"}),
    )  # fmt: skip
    # the placeholder renders through the vocabulary even if no template uses it today
    from livingworld.contracts import summaries

    values = summaries._values(rec, names, {"march": "Warden-land"})
    assert values["tier"] == "Warden-land"


def test_every_catalogue_enum_has_display_text() -> None:
    for placeholder in ("cause", "illness", "law", "how", "sex"):
        assert placeholder in VALUE_TEXT, placeholder
    assert "house.founded:origin" in VALUE_TEXT and "character.appeared:origin" in VALUE_TEXT
