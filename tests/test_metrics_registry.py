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


STEP2_ACTIVE = {
    "houses_founded_per_century",
    "houses_extinct_per_century",
    "reign_length_mean",
    "reign_length_short_share",
    "houses_churn",
    "titles_without_holder",
    "orphaned_vassals",
    "houses_alive",
    "realm_count",
    "characters_alive",
}
STEP4A_ACTIVE = {
    "species_politically_relevant",
    "species_max_share",
    "tribes_settled_per_century",
    "monsters_promoted_per_century",
}
STEP3_ACTIVE = {
    "alliances_formed_per_century",
    "political_marriages_per_century",
    "call_refusal_share",
    "uprisings_per_50y",
    "revolt_success_share",
    "plot_discovery_share",
    "murders_per_century",
    "secrets_learned_per_century",
    "revolts_per_50y",
    "successful_plots_per_50y",
    "succession_crises_per_50y",
    "betrayals_per_century",
    "realm_max_map_share_years",
    "border_changes_last_century",
    "treasury_income_ratio_p05",
    "treasury_income_ratio_p95",
    "wars_per_50y",
    "war_realm_year_share",
    "bankruptcies_per_century",
    "event_family_max_share",
    "event_type_variety",
    "story_beats_min_per_type",
}
STEP1_ACTIVE = {
    "determinism_replay_match",
    "turns_per_second",
    "event_type_max_share",
    "province_count",
    "events_per_year",
}
#: Informational metrics: measured, but with no band.
NO_BAND = {
    "political_marriages_per_century",
    "uprisings_per_50y",
    "secrets_learned_per_century",
    "bankruptcies_per_century",
    "events_per_year",
    "houses_alive",
    "realm_count",
    "characters_alive",
}
#: Step 1 decisions: measured but not gating until a later step.
NOT_YET_GATES = {"events_per_year"}


def test_entries_are_well_formed_definitions() -> None:
    for m in registry.METRICS:
        assert isinstance(m, Metric)
        expected = (
            "active"
            if m.name in STEP1_ACTIVE | STEP2_ACTIVE | STEP3_ACTIVE | STEP4A_ACTIVE
            else "pending"
        )
        assert m.status == expected, f"{m.name}: active from its step on, pending before"
        assert m.band_confirmed is False, f"{m.name}: bands are proposals until Jay confirms"
        assert m.value is None and m.per_seed == [] and m.verdict == "no_value"
        if m.name in NO_BAND:
            assert m.target is None and not m.gate
        else:
            assert m.target is not None and (m.target.min is not None or m.target.max is not None)
        assert re.fullmatch(r"[0-9]+[a-z]?", m.introduced_in_step), m.name
        assert m.description and m.how_computed and m.label


def test_step1_gates() -> None:
    for name in STEP1_ACTIVE:
        assert registry.get(name).gate is (name not in NOT_YET_GATES), name
    band = registry.get("province_count").target
    assert band is not None and (band.min, band.max) == (150.0, 300.0)


def test_get() -> None:
    assert registry.get("event_type_max_share").target.max == 0.30


def test_every_metric_is_documented() -> None:
    text = DOC.read_text(encoding="utf-8")
    headings = set(re.findall(r"^### `([a-z0-9_]+)`", text, flags=re.MULTILINE))
    assert headings == set(registry.names())
