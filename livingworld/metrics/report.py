"""Build, write and validate world-quality reports.

The report format itself lives in :mod:`livingworld.contracts.quality` so viewers can read it
without importing the engine. Step 0 only produces the empty report: every metric pending.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from livingworld import __version__
from livingworld.contracts import ContractError, Metric, QualityReport, RunInfo
from livingworld.metrics.registry import METRICS

DEFAULT_REPORT_PATH = Path("out") / "quality-report.json"


def utc_now_iso() -> str:
    """Current UTC time as ``YYYY-MM-DDTHH:MM:SSZ`` (metadata only; never compared)."""
    return dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def build_report(
    metrics: list[Metric] | tuple[Metric, ...] = METRICS,
    *,
    run: RunInfo | None = None,
    generated_at: str | None = None,
    notes: list[str] | None = None,
) -> QualityReport:
    return QualityReport.build(
        engine_version=__version__,
        run=run if run is not None else RunInfo(),
        metrics=list(metrics),
        generated_at=generated_at,
        notes=notes,
    )


def build_empty_report(*, generated_at: str | None = None) -> QualityReport:
    """Every registered metric, no values: what Step 0 can honestly report."""
    return build_report(
        generated_at=generated_at,
        notes=["Step 0 stub: no simulation exists yet, so every metric is pending."],
    )


def write_report(report: QualityReport, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    # newline="\n" keeps the bytes identical on Windows and Linux.
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(report.to_json(indent=2))
        fh.write("\n")
    return path


def load_report(path: Path) -> QualityReport:
    return QualityReport.from_json(path.read_text(encoding="utf-8"))


def validate_report_file(path: Path) -> list[str]:
    """Return a list of problems; empty means the file is a valid, consistent report."""
    try:
        report = load_report(path)
    except FileNotFoundError:
        return [f"{path}: file not found"]
    except ContractError as exc:
        return [f"{path}: {exc}"]
    return [f"{path}: {err}" for err in report.consistency_errors()]
