"""Backend-side tests of livingworld.contracts.quality (the frontend adds its own under
tests/contracts/)."""

from __future__ import annotations

import dataclasses
import json
import math

import numpy as np
import pytest

from livingworld.contracts import (
    ContractError,
    Metric,
    QualityReport,
    ReportSummary,
    RunInfo,
    SeedValue,
    TargetBand,
    compute_summary,
    compute_verdict,
    dumps,
    ensure_json_safe,
)


def metric(name: str = "m", *, status: str = "active", gate: bool = True,
           low: float | None = 0.0, high: float | None = 1.0) -> Metric:  # fmt: skip
    return Metric(
        name=name,
        label=name.title(),
        description="d",
        how_computed="h",
        unit="share",
        aggregation="mean_over_seeds",
        introduced_in_step="1",
        status=status,
        target=TargetBand(min=low, max=high),
        band_confirmed=False,
        gate=gate,
    )


def report(*metrics: Metric) -> QualityReport:
    return QualityReport.build(
        engine_version="0.0.1",
        run=RunInfo(seeds=[1, 2], years=300),
        metrics=list(metrics),
        generated_at="2026-12-04T00:00:00Z",
    )


@pytest.mark.parametrize(
    ("value", "band", "expected"),
    [
        (None, TargetBand(min=0, max=1), "no_value"),
        (None, None, "no_value"),
        (0.5, None, "no_band"),
        (0.5, TargetBand(), "no_band"),
        (0.0, TargetBand(min=0, max=1), "in_band"),  # inclusive
        (1.0, TargetBand(min=0, max=1), "in_band"),
        (-0.1, TargetBand(min=0, max=1), "low"),
        (1.1, TargetBand(min=0, max=1), "high"),
        (99.0, TargetBand(min=50), "in_band"),
        (99.0, TargetBand(max=50), "high"),
    ],
)
def test_compute_verdict(value: float | None, band: TargetBand | None, expected: str) -> None:
    assert compute_verdict(value, band) == expected


def test_with_result_sets_verdict_and_coerces_ints() -> None:
    m = metric().with_result(2, per_seed=[SeedValue(seed=1, value=2)])
    assert m.value == 2.0 and type(m.value) is float
    assert m.verdict == "high"
    assert m.per_seed[0].value == 2.0


def test_summary_rules() -> None:
    a = metric("a").with_result(0.5)  # active gate, in band
    b = metric("b", gate=False).with_result(5.0)  # out of band but not a gate
    c = metric("c", status="pending", gate=False)
    s = compute_summary([a, b, c])
    assert s == ReportSummary(in_band=1, out_of_band=1, no_band=0, no_value=0, pending=1,
                              overall="pass")  # fmt: skip
    # fail beats everything else
    assert compute_summary([a, metric("g").with_result(9.0)]).overall == "fail"
    assert compute_summary([metric("x").with_result(None), metric("y").with_result(-1),
                            metric("p", status="pending")]).overall == "fail"  # fmt: skip
    # incomplete: active gate without a value
    assert compute_summary([a, metric("n")]).overall == "incomplete"
    # incomplete: a gate metric still pending
    assert compute_summary([a, metric("p", status="pending")]).overall == "incomplete"
    # incomplete: no active gate metric at all
    assert compute_summary([b]).overall == "incomplete"
    assert compute_summary([]).overall == "incomplete"


def test_unknown_verdict_counts_as_no_value() -> None:
    odd = dataclasses.replace(metric("u").with_result(0.5), verdict="brand_new")
    s = compute_summary([metric("a").with_result(0.5), odd])
    assert (s.in_band, s.no_value, s.overall) == (1, 1, "incomplete")
    odd_non_gate = dataclasses.replace(odd, gate=False)
    assert compute_summary([metric("a").with_result(0.5), odd_non_gate]).overall == "pass"


def test_all_pending_report_is_incomplete() -> None:
    assert compute_summary([metric("a", status="pending")]).overall == "incomplete"


def test_metric_does_not_share_mutable_input() -> None:
    detail = {"by_type": {"war.declared": 3}}
    seeds = [SeedValue(seed=1, value=0.5)]
    m = metric().with_result(0.5, per_seed=seeds, detail=detail)
    detail["by_type"]["war.declared"] = 99
    seeds.append(SeedValue(seed=2, value=1.0))
    assert m.detail == {"by_type": {"war.declared": 3}} and len(m.per_seed) == 1
    out = m.to_dict()
    out["detail"]["by_type"]["war.declared"] = 7  # type: ignore[index]
    assert m.detail["by_type"] == {"war.declared": 3}


def test_round_trip_and_canonical_bytes() -> None:
    r = report(metric("a").with_result(0.25, [SeedValue(seed=1, value=0.25)], {"top": "x"}),
               metric("b", status="pending"))  # fmt: skip
    text = r.to_json(indent=None)
    again = QualityReport.from_json(text)
    assert again == r
    assert again.to_json(indent=None) == text
    assert dumps(r.to_dict()) == dumps(again.to_dict())
    assert list(json.loads(text)) == sorted(json.loads(text))  # sorted keys
    assert r.consistency_errors() == []


def test_comparable_dict_ignores_generated_at() -> None:
    a = report(metric())
    b = dataclasses.replace(a, generated_at="2030-01-01T00:00:00Z")
    assert a.to_dict() != b.to_dict()
    assert a.comparable_dict() == b.comparable_dict()


def test_unknown_keys_ignored_and_open_enums_kept() -> None:
    d = report(metric()).to_dict()
    d["future_field"] = {"x": 1}
    d["metrics"][0]["unit"] = "brand_new_unit"
    d["metrics"][0]["status"] = "experimental"
    d["metrics"][0]["extra"] = 1
    r = QualityReport.from_dict(d)
    assert r.metrics[0].unit == "brand_new_unit"


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        (lambda d: d.pop("run"), "$.run"),
        (lambda d: d.__setitem__("schema_version", 2), "schema_version"),
        (lambda d: d.__setitem__("schema_version", "1"), "schema_version"),
        (lambda d: d.__setitem__("schema", "something.else"), "schema"),
        (lambda d: d["metrics"][0].__setitem__("value", "high"), "metrics[0].value"),
        (lambda d: d["metrics"][0].__setitem__("gate", 1), "metrics[0].gate"),
        (lambda d: d["metrics"][0]["target"].__setitem__("min", 5), "target"),
        (lambda d: d["run"]["seeds"].append(1.5), "run.seeds[2]"),
        (lambda d: d["metrics"].append(dict(d["metrics"][0])), "duplicate"),
    ],
)
def test_from_dict_rejects_bad_data(mutate, fragment: str) -> None:  # type: ignore[no-untyped-def]
    d = report(metric()).to_dict()
    mutate(d)
    with pytest.raises(ContractError, match=fragment.replace("[", r"\[").replace("$", r"\$")):
        QualityReport.from_dict(d)


def test_consistency_errors_catch_stale_verdict_and_summary() -> None:
    r = report(metric().with_result(0.5))
    stale = dataclasses.replace(r, metrics=[dataclasses.replace(r.metrics[0], verdict="high")])
    errs = stale.consistency_errors()
    assert any("verdict" in e for e in errs)


# ---- JSON guard ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("build", "fragment"),
    [
        (lambda: metric().with_result(np.float64(0.5)), "value"),
        (lambda: metric().with_result(0.5, detail={"x": np.int64(3)}), "detail.x"),
        (lambda: metric().with_result(0.5, detail={"s": {1, 2}}), "detail.s"),
        (lambda: metric().with_result(0.5, detail={"t": (1, 2)}), "detail.t"),
        (lambda: metric().with_result(math.nan), "value"),
        (lambda: metric().with_result(0.5, detail={"inf": math.inf}), "detail.inf"),
        (lambda: dataclasses.replace(metric(), per_seed=(SeedValue(seed=1, value=1.0),)),
         "per_seed"),
        (lambda: SeedValue(seed=np.int64(1), value=1.0), "seed"),
        (lambda: RunInfo(seeds=[np.int64(3)]), "run.seeds[0]"),
    ],
)  # fmt: skip
def test_guard_rejects_non_json_values(build, fragment: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ContractError, match=fragment.replace("[", r"\[")):
        build()


def test_ensure_json_safe_names_path_and_rejects_big_ints() -> None:
    with pytest.raises(ContractError, match=r"\$\.a\[1\]\.b"):
        ensure_json_safe({"a": [1, {"b": object()}]})
    with pytest.raises(ContractError, match="key"):
        ensure_json_safe({1: "x"})
    with pytest.raises(ContractError, match="range"):
        ensure_json_safe(2**60)
    with pytest.raises(ContractError, match="NaN"):
        QualityReport.from_json('{"schema": NaN}')
