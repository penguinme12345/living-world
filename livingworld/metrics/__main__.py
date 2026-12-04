"""``python -m livingworld.metrics``: run the harness, or write, list or validate reports.

``python -m livingworld.metrics run --seeds 5 --years 50 --out out/`` runs seeds 1..5 headless for
50 years each and writes ``out/quality-report.json``. Without ``run`` the command keeps its
Step 0 behaviour: write an empty report (no values), ``--list`` or ``--validate``.
"""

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


def _report_path(out: Path) -> Path:
    """``out/`` or an existing directory means ``out/quality-report.json``."""
    if out.suffix.lower() != ".json" or out.is_dir():
        return out / DEFAULT_REPORT_PATH.name
    return out


def _parse_seeds(count: int | None, seed_list: str | None) -> list[int]:
    if seed_list:
        seeds = [int(x) for x in seed_list.replace(" ", "").split(",") if x]
    else:
        seeds = list(range(1, (count or 5) + 1))
    if not seeds or any(s < 0 for s in seeds) or len(set(seeds)) != len(seeds):
        raise ValueError("seeds must be distinct non-negative integers")
    return seeds


def _parse_overrides(items: list[str]) -> dict[str, object]:
    out: dict[str, object] = {}
    for item in items:
        key, sep, raw = item.partition("=")
        if not sep:
            raise ValueError(f"--set expects key=value, got {item!r}")
        value: object
        try:
            value = int(raw)
        except ValueError:
            try:
                value = float(raw)
            except ValueError:
                value = raw
        out[key.strip()] = value
    return out


def run_main(argv: list[str]) -> int:
    from livingworld.metrics.harness import SeedRun, run_seeds

    parser = argparse.ArgumentParser(
        prog="python -m livingworld.metrics run",
        description="Run seeds headless and write a quality report.",
    )
    parser.add_argument("--seeds", type=int, default=5, help="run seeds 1..N (default 5)")
    parser.add_argument("--seed-list", help="explicit comma-separated seeds (overrides --seeds)")
    parser.add_argument("--years", type=int, default=50, help="years per seed (default 50)")
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_REPORT_PATH,
        help="report file, or a directory to write quality-report.json into",
    )  # fmt: skip
    parser.add_argument(
        "--set", action="append", default=[], metavar="KEY=VALUE",
        help="WorldConfig override, e.g. --set width=320 (repeatable)",
    )  # fmt: skip
    parser.add_argument("--generated-at", help="ISO-8601 UTC timestamp, or 'none' (default now)")
    parser.add_argument("--jobs", type=int, default=1, help="worker processes (one seed each)")
    args = parser.parse_args(argv)
    try:
        seeds = _parse_seeds(args.seeds, args.seed_list)
        overrides = _parse_overrides(args.set)
    except ValueError as exc:
        parser.error(str(exc))
    if args.years < 1:
        parser.error("--years must be at least 1")

    def progress(r: SeedRun) -> None:
        ok = "ok" if r.determinism_ok else "MISMATCH"
        print(
            f"seed {r.seed}: {r.province_count} provinces, {r.realm_count} realms, "
            f"{r.turns} turns in {r.run_seconds:.2f}s ({r.turns_per_second:,.0f} turns/s, "
            f"worldgen {r.worldgen_seconds:.2f}s), {r.total_events} events, determinism {ok}",
            flush=True,
        )

    generated_at = args.generated_at
    if generated_at is None:
        generated_at = utc_now_iso()
    elif generated_at.lower() == "none":
        generated_at = None
    report, _runs = run_seeds(
        seeds,
        args.years,
        overrides=overrides,
        generated_at=generated_at,
        progress=progress,
        jobs=args.jobs,
    )
    path = write_report(report, _report_path(args.out))
    s = report.summary
    print(
        f"wrote {path}: overall {s.overall} ({s.in_band} in band, {s.out_of_band} out of band, "
        f"{s.no_band} no band, {s.pending} pending)"
    )
    for m in report.metrics:
        if m.status == "active":
            print(f"  {m.name:<26} {m.value!s:>10}  {m.verdict}{'  [gate]' if m.gate else ''}")
    gate_fail = any(m.gate and m.verdict in ("low", "high") for m in report.metrics)
    return 1 if gate_fail else 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "run":
        return run_main(argv[1:])
    parser = argparse.ArgumentParser(
        prog="python -m livingworld.metrics",
        description="World-quality report tools. 'run' measures seeds (see 'run --help'); "
        "without it, writes an empty report (no values).",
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
