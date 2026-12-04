"""``python -m livingworld.metrics``: write, list or validate world-quality reports."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from livingworld.metrics.registry import METRICS
from livingworld.metrics.report import (
    DEFAULT_REPORT_PATH,
    build_empty_report,
    utc_now_iso,
    validate_report_file,
    write_report,
)


def _fmt_band(low: float | None, high: float | None) -> str:
    lo = "-inf" if low is None else f"{low:g}"
    hi = "+inf" if high is None else f"{high:g}"
    return f"[{lo}, {hi}]"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m livingworld.metrics",
        description="World-quality report tools. Step 0: writes an empty (all pending) report.",
    )
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_REPORT_PATH, help="report path to write"
    )
    parser.add_argument(
        "--generated-at",
        help="ISO-8601 UTC timestamp to record (default: now). Use 'none' to omit it.",
    )
    parser.add_argument("--list", action="store_true", help="print the metric registry and exit")
    parser.add_argument(
        "--validate",
        nargs="?",
        const=True,
        metavar="PATH",
        help="validate a report file (default: the --out path) instead of writing one",
    )
    args = parser.parse_args(argv)

    if args.list:
        for m in METRICS:
            band = _fmt_band(m.target.min, m.target.max) if m.target else "none"
            gate = "gate" if m.gate else "    "
            print(
                f"{m.name:<30} step {m.introduced_in_step:<3} {m.status:<8} {gate} "
                f"{band:<14} {m.unit}"
            )
        return 0

    if args.validate is not None:
        path = args.out if args.validate is True else Path(args.validate)
        errors = validate_report_file(path)
        if errors:
            for err in errors:
                print(err, file=sys.stderr)
            return 1
        print(f"{path}: valid quality report")
        return 0

    if args.generated_at is None:
        generated_at: str | None = utc_now_iso()
    elif args.generated_at.lower() == "none":
        generated_at = None
    else:
        generated_at = args.generated_at
    report = build_empty_report(generated_at=generated_at)
    write_report(report, args.out)
    s = report.summary
    print(
        f"wrote {args.out} ({len(report.metrics)} metrics, {s.pending} pending, "
        f"overall {s.overall})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
