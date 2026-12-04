"""World-quality report contract (schema_version 1).

One :class:`Metric` object carries both the definition (name, target band, step) and the result
(value, verdict). The report is self-describing: a viewer needs nothing but this file.
"""

from __future__ import annotations

import copy
import dataclasses
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from livingworld.contracts._json import (
    ContractError,
    JSONValue,
    as_mapping,
    check_bool,
    check_int,
    check_json_dict,
    check_list,
    check_opt_number,
    check_opt_str,
    check_str,
    dumps,
    ensure_json_safe,
    loads,
)
from livingworld.contracts._json import field as get_field

QUALITY_REPORT_SCHEMA: Final = "livingworld.quality_report"
QUALITY_REPORT_SCHEMA_VERSION: Final = 1

# Enum-like strings are open: these are the values the engine writes today. Readers must show
# unknown values as-is rather than fail.
MetricStatus = Literal["active", "pending"]
Verdict = Literal["in_band", "low", "high", "no_band", "no_value"]
Overall = Literal["pass", "fail", "incomplete"]

STATUS_ACTIVE: Final = "active"
STATUS_PENDING: Final = "pending"
VERDICTS: Final = ("in_band", "low", "high", "no_band", "no_value")


def _set(obj: object, name: str, value: Any) -> None:
    object.__setattr__(obj, name, value)


@dataclass(frozen=True, slots=True, kw_only=True)
class TargetBand:
    """Inclusive band. ``None`` on a side means unbounded on that side."""

    min: float | None = None
    max: float | None = None

    def __post_init__(self) -> None:
        _set(self, "min", check_opt_number(self.min, "target.min"))
        _set(self, "max", check_opt_number(self.max, "target.max"))
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ContractError(f"target: min {self.min} is greater than max {self.max}")

    def to_dict(self) -> dict[str, JSONValue]:
        return {"min": self.min, "max": self.max}

    @classmethod
    def from_dict(cls, data: Any, path: str = "target") -> TargetBand:
        d = as_mapping(data, path)
        return cls(
            min=check_opt_number(get_field(d, "min", path, None), f"{path}.min"),
            max=check_opt_number(get_field(d, "max", path, None), f"{path}.max"),
        )


def compute_verdict(value: float | None, target: TargetBand | None) -> Verdict:
    """Compare a value with a target band.

    ``no_value`` wins over ``no_band`` (a metric with nothing measured has no verdict at all).
    Bounds are inclusive.
    """
    if value is None:
        return "no_value"
    if target is None or (target.min is None and target.max is None):
        return "no_band"
    if target.min is not None and value < target.min:
        return "low"
    if target.max is not None and value > target.max:
        return "high"
    return "in_band"


@dataclass(frozen=True, slots=True, kw_only=True)
class SeedValue:
    seed: int
    value: float | None

    def __post_init__(self) -> None:
        check_int(self.seed, "seed")
        _set(self, "value", check_opt_number(self.value, "value"))

    def to_dict(self) -> dict[str, JSONValue]:
        return {"seed": self.seed, "value": self.value}

    @classmethod
    def from_dict(cls, data: Any, path: str = "per_seed[]") -> SeedValue:
        d = as_mapping(data, path)
        return cls(
            seed=check_int(get_field(d, "seed", path), f"{path}.seed"),
            value=check_opt_number(get_field(d, "value", path), f"{path}.value"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Metric:
    """Definition and result of one metric."""

    name: str
    label: str
    description: str
    how_computed: str
    unit: str
    aggregation: str
    introduced_in_step: str
    status: str
    target: TargetBand | None
    band_confirmed: bool
    gate: bool
    value: float | None = None
    per_seed: list[SeedValue] = field(default_factory=list)
    verdict: str = "no_value"
    detail: dict[str, JSONValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        p = f"metrics[{self.name!r}]"
        for name in (
            "name",
            "label",
            "description",
            "how_computed",
            "unit",
            "aggregation",
            "introduced_in_step",
            "status",
            "verdict",
        ):
            check_str(getattr(self, name), f"{p}.{name}")
        if self.target is not None and not isinstance(self.target, TargetBand):
            raise ContractError(f"{p}.target: expected TargetBand or None")
        check_bool(self.band_confirmed, f"{p}.band_confirmed")
        check_bool(self.gate, f"{p}.gate")
        _set(self, "value", check_opt_number(self.value, f"{p}.value"))
        for i, sv in enumerate(check_list(self.per_seed, f"{p}.per_seed")):
            if not isinstance(sv, SeedValue):
                raise ContractError(f"{p}.per_seed[{i}]: expected SeedValue")
        check_json_dict(self.detail, f"{p}.detail")
        # Never share mutable input with the caller.
        _set(self, "per_seed", list(self.per_seed))
        _set(self, "detail", copy.deepcopy(self.detail))

    def with_result(
        self,
        value: float | None,
        per_seed: list[SeedValue] | None = None,
        detail: dict[str, JSONValue] | None = None,
    ) -> Metric:
        """Return a copy holding ``value`` with its verdict computed by :func:`compute_verdict`."""
        v = check_opt_number(value, f"metrics[{self.name!r}].value")
        return dataclasses.replace(
            self,
            value=v,
            per_seed=list(per_seed) if per_seed is not None else [],
            detail=dict(detail) if detail is not None else {},
            verdict=compute_verdict(v, self.target),
        )

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "how_computed": self.how_computed,
            "unit": self.unit,
            "aggregation": self.aggregation,
            "introduced_in_step": self.introduced_in_step,
            "status": self.status,
            "target": None if self.target is None else self.target.to_dict(),
            "band_confirmed": self.band_confirmed,
            "gate": self.gate,
            "value": self.value,
            "per_seed": [sv.to_dict() for sv in self.per_seed],
            "verdict": self.verdict,
            "detail": copy.deepcopy(self.detail),
        }

    @classmethod
    def from_dict(cls, data: Any, path: str = "metrics[]") -> Metric:
        d = as_mapping(data, path)

        def s(key: str) -> str:
            return check_str(get_field(d, key, path), f"{path}.{key}")

        raw_target = get_field(d, "target", path, None)
        return cls(
            name=s("name"),
            label=s("label"),
            description=s("description"),
            how_computed=s("how_computed"),
            unit=s("unit"),
            aggregation=s("aggregation"),
            introduced_in_step=s("introduced_in_step"),
            status=s("status"),
            target=None
            if raw_target is None
            else TargetBand.from_dict(raw_target, f"{path}.target"),
            band_confirmed=check_bool(
                get_field(d, "band_confirmed", path), f"{path}.band_confirmed"
            ),
            gate=check_bool(get_field(d, "gate", path), f"{path}.gate"),
            value=check_opt_number(get_field(d, "value", path, None), f"{path}.value"),
            per_seed=[
                SeedValue.from_dict(x, f"{path}.per_seed[{i}]")
                for i, x in enumerate(
                    check_list(get_field(d, "per_seed", path, []), f"{path}.per_seed")
                )
            ],
            verdict=s("verdict"),
            detail=check_json_dict(get_field(d, "detail", path, {}), f"{path}.detail"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RunInfo:
    seeds: list[int] = field(default_factory=list)
    years: int = 0
    turns_per_year: int = 12
    git_commit: str | None = None
    config_hash: str | None = None

    def __post_init__(self) -> None:
        for i, seed in enumerate(check_list(self.seeds, "run.seeds")):
            check_int(seed, f"run.seeds[{i}]")
        check_int(self.years, "run.years")
        check_int(self.turns_per_year, "run.turns_per_year")
        check_opt_str(self.git_commit, "run.git_commit")
        check_opt_str(self.config_hash, "run.config_hash")
        _set(self, "seeds", list(self.seeds))

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "seeds": list(self.seeds),
            "years": self.years,
            "turns_per_year": self.turns_per_year,
            "git_commit": self.git_commit,
            "config_hash": self.config_hash,
        }

    @classmethod
    def from_dict(cls, data: Any, path: str = "run") -> RunInfo:
        d = as_mapping(data, path)
        return cls(
            seeds=[
                check_int(x, f"{path}.seeds[{i}]")
                for i, x in enumerate(check_list(get_field(d, "seeds", path), f"{path}.seeds"))
            ],
            years=check_int(get_field(d, "years", path), f"{path}.years"),
            turns_per_year=check_int(
                get_field(d, "turns_per_year", path), f"{path}.turns_per_year"
            ),
            git_commit=check_opt_str(get_field(d, "git_commit", path, None), f"{path}.git_commit"),
            config_hash=check_opt_str(
                get_field(d, "config_hash", path, None), f"{path}.config_hash"
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportSummary:
    in_band: int
    out_of_band: int
    no_band: int
    no_value: int
    pending: int
    overall: str

    def __post_init__(self) -> None:
        for name in ("in_band", "out_of_band", "no_band", "no_value", "pending"):
            check_int(getattr(self, name), f"summary.{name}")
        check_str(self.overall, "summary.overall")

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "in_band": self.in_band,
            "out_of_band": self.out_of_band,
            "no_band": self.no_band,
            "no_value": self.no_value,
            "pending": self.pending,
            "overall": self.overall,
        }

    @classmethod
    def from_dict(cls, data: Any, path: str = "summary") -> ReportSummary:
        d = as_mapping(data, path)
        ints = {
            k: check_int(get_field(d, k, path), f"{path}.{k}")
            for k in ("in_band", "out_of_band", "no_band", "no_value", "pending")
        }
        return cls(**ints, overall=check_str(get_field(d, "overall", path), f"{path}.overall"))


def compute_summary(metrics: list[Metric]) -> ReportSummary:
    """Count verdicts and decide the overall result.

    Counts:

    * ``pending`` counts metrics whose status is not ``active``; the other counters cover only
      active metrics. ``out_of_band`` = verdict ``low`` or ``high``. An active metric with an
      unrecognised verdict counts as ``no_value``.

    Overall:

    * ``fail`` if any active gate metric is ``low`` or ``high``;
    * otherwise ``incomplete`` if any gate metric is pending, any active gate metric is
      ``no_value`` (or has an unrecognised verdict), or there are no active gate metrics at all;
    * otherwise ``pass``.
    """
    counts = {"in_band": 0, "out_of_band": 0, "no_band": 0, "no_value": 0, "pending": 0}
    gate_fail = gate_incomplete = False
    active_gates = 0
    for m in metrics:
        if m.status != STATUS_ACTIVE:
            counts["pending"] += 1
            gate_incomplete = gate_incomplete or m.gate
            continue
        active_gates += m.gate
        if m.verdict in ("low", "high"):
            counts["out_of_band"] += 1
            gate_fail = gate_fail or m.gate
        elif m.verdict in ("in_band", "no_band"):
            counts[m.verdict] += 1
        else:  # "no_value" or a verdict this reader does not know
            counts["no_value"] += 1
            gate_incomplete = gate_incomplete or m.gate
    overall: Overall
    if gate_fail:
        overall = "fail"
    elif gate_incomplete or active_gates == 0:
        overall = "incomplete"
    else:
        overall = "pass"
    return ReportSummary(**counts, overall=overall)


@dataclass(frozen=True, slots=True, kw_only=True)
class QualityReport:
    engine_version: str
    run: RunInfo
    metrics: list[Metric]
    summary: ReportSummary
    generated_at: str | None = None
    notes: list[str] = field(default_factory=list)
    schema: str = QUALITY_REPORT_SCHEMA
    schema_version: int = QUALITY_REPORT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema != QUALITY_REPORT_SCHEMA:
            raise ContractError(f"schema: expected {QUALITY_REPORT_SCHEMA!r}, got {self.schema!r}")
        if check_int(self.schema_version, "schema_version") != QUALITY_REPORT_SCHEMA_VERSION:
            raise ContractError(
                f"schema_version: this reader understands {QUALITY_REPORT_SCHEMA_VERSION}, "
                f"got {self.schema_version}"
            )
        check_str(self.engine_version, "engine_version")
        check_opt_str(self.generated_at, "generated_at")
        if not isinstance(self.run, RunInfo):
            raise ContractError("run: expected RunInfo")
        if not isinstance(self.summary, ReportSummary):
            raise ContractError("summary: expected ReportSummary")
        names: set[str] = set()
        for i, m in enumerate(check_list(self.metrics, "metrics")):
            if not isinstance(m, Metric):
                raise ContractError(f"metrics[{i}]: expected Metric")
            if m.name in names:
                raise ContractError(f"metrics[{i}].name: duplicate metric name {m.name!r}")
            names.add(m.name)
        for i, note in enumerate(check_list(self.notes, "notes")):
            check_str(note, f"notes[{i}]")
        _set(self, "metrics", list(self.metrics))
        _set(self, "notes", list(self.notes))

    @classmethod
    def build(
        cls,
        *,
        engine_version: str,
        run: RunInfo,
        metrics: list[Metric],
        generated_at: str | None = None,
        notes: list[str] | None = None,
    ) -> QualityReport:
        """Build a report with the summary computed from ``metrics``."""
        return cls(
            engine_version=engine_version,
            run=run,
            metrics=list(metrics),
            summary=compute_summary(list(metrics)),
            generated_at=generated_at,
            notes=list(notes or []),
        )

    def to_dict(self) -> dict[str, JSONValue]:
        data: dict[str, JSONValue] = {
            "schema": self.schema,
            "schema_version": self.schema_version,
            "engine_version": self.engine_version,
            "generated_at": self.generated_at,
            "run": self.run.to_dict(),
            "metrics": [m.to_dict() for m in self.metrics],
            "summary": self.summary.to_dict(),
            "notes": list(self.notes),
        }
        ensure_json_safe(data)
        return data

    def comparable_dict(self) -> dict[str, JSONValue]:
        """``to_dict()`` without ``generated_at``: use this to compare two runs."""
        data = self.to_dict()
        del data["generated_at"]
        return data

    def to_json(self, *, indent: int | None = 2) -> str:
        return dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, data: Any) -> QualityReport:
        d = as_mapping(data, "$")
        schema = check_str(get_field(d, "schema", "$"), "schema")
        version = check_int(get_field(d, "schema_version", "$"), "schema_version")
        return cls(
            schema=schema,
            schema_version=version,
            engine_version=check_str(get_field(d, "engine_version", "$"), "engine_version"),
            generated_at=check_opt_str(get_field(d, "generated_at", "$", None), "generated_at"),
            run=RunInfo.from_dict(get_field(d, "run", "$")),
            metrics=[
                Metric.from_dict(x, f"metrics[{i}]")
                for i, x in enumerate(check_list(get_field(d, "metrics", "$"), "metrics"))
            ],
            summary=ReportSummary.from_dict(get_field(d, "summary", "$")),
            notes=[
                check_str(x, f"notes[{i}]")
                for i, x in enumerate(check_list(get_field(d, "notes", "$", []), "notes"))
            ],
        )

    @classmethod
    def from_json(cls, text: str | bytes) -> QualityReport:
        return cls.from_dict(loads(text))

    def consistency_errors(self) -> list[str]:
        """Problems a well-formed report can still have: stale verdicts or summary."""
        errors = [
            f"metrics[{m.name!r}].verdict is {m.verdict!r}, expected {expected!r}"
            for m in self.metrics
            if (expected := compute_verdict(m.value, m.target)) != m.verdict
        ]
        expected_summary = compute_summary(self.metrics)
        if expected_summary != self.summary:
            errors.append(
                f"summary is {self.summary.to_dict()}, expected {expected_summary.to_dict()}"
            )
        return errors
