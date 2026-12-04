from __future__ import annotations

import re
from pathlib import Path

from livingworld.contracts import Metric
from livingworld.metrics import registry

DOC = Path(__file__).resolve().parents[1] / "docs" / "quality-report.md"


def test_names_unique_and_snake_case() -> None:
    names = registry.names()
    assert len(names) == len(set(names))
    for n in names:
        assert re.fullmatch(r"[a-z][a-z0-9_]*", n), n


def test_entries_are_well_formed_step0_definitions() -> None:
    for m in registry.METRICS:
        assert isinstance(m, Metric)
        assert m.status == "pending", f"{m.name}: nothing is measurable in Step 0"
        assert m.band_confirmed is False, f"{m.name}: bands are proposals until Jay confirms"
        assert m.value is None and m.per_seed == [] and m.verdict == "no_value"
        assert m.target is not None and (m.target.min is not None or m.target.max is not None)
        assert re.fullmatch(r"[0-9]+[a-z]?", m.introduced_in_step), m.name
        assert m.description and m.how_computed and m.label


def test_get() -> None:
    assert registry.get("event_type_max_share").target.max == 0.35


def test_every_metric_is_documented() -> None:
    text = DOC.read_text(encoding="utf-8")
    headings = set(re.findall(r"^### `([a-z0-9_]+)`", text, flags=re.MULTILINE))
    assert headings == set(registry.names())
