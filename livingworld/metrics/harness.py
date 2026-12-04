"""Headless quality harness (Step 1): run seeds, measure, and fill the active registry metrics.

Each seed is generated and run in memory with the default config (plus any overrides):

* a timed run of ``years`` years (events committed every 12 turns, like the CLI) gives event
  counts and turns per second, and its log is replayed through the reducers (state == log);
* two independent in-memory runs of the first ``check_turns`` turns give two hash chains that
  must be equal;
* a third run saved at ``save_turn``, reopened and continued to ``check_turns`` must end on the
  same state hash and event digest as the unbroken chain.

Metrics may import the engine but never ``livingworld.api`` (tools/check_boundaries.py).
"""

from __future__ import annotations

import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from livingworld.contracts import JSONValue, Metric, QualityReport, RunInfo, SeedValue
from livingworld.engine import Simulation, WorldConfig, hash_chain, rebuild_from_log
from livingworld.engine.config import TURNS_PER_YEAR
from livingworld.engine.events import bookkeeping_types
from livingworld.metrics.registry import METRICS
from livingworld.metrics.report import build_report

CHECK_TURNS = 120  # gate (a) needs the first 100; gate (b) saves at 37 and ends at 120
SAVE_TURN = 37


@dataclass(frozen=True)
class SeedRun:
    seed: int
    years: int
    turns: int
    province_count: int
    realm_count: int
    worldgen_seconds: float
    run_seconds: float
    event_counts: dict[str, int]
    replay_match: bool
    chain_match: bool
    map_match: bool
    save_load_match: bool
    chain_head: str
    final_state_hash: str
    notes: list[str] = field(default_factory=list)

    @property
    def turns_per_second(self) -> float:
        return self.turns / self.run_seconds if self.run_seconds > 0 else float("inf")

    @property
    def determinism_ok(self) -> bool:
        return self.replay_match and self.chain_match and self.map_match and self.save_load_match

    @property
    def total_events(self) -> int:
        return sum(self.event_counts.values())


def _save_load_matches(config: WorldConfig, check_turns: int, save_turn: int, expect: Any) -> bool:
    with tempfile.TemporaryDirectory(prefix="lw-metrics-") as tmp:
        world_dir = Path(tmp) / "world"
        with Simulation.create(config, world_dir) as sim:
            sim.step(save_turn)
            sim.save()
        with Simulation.open(world_dir) as sim:
            sim.step(check_turns - save_turn)
            return bool(
                sim.state_hash() == expect.state_hashes[-1]
                and sim.store.digest() == expect.event_digest
            )


def run_seed(
    seed: int,
    years: int,
    *,
    overrides: dict[str, Any] | None = None,
    check_turns: int = CHECK_TURNS,
    save_turn: int = SAVE_TURN,
) -> SeedRun:
    if not 0 < save_turn < check_turns:
        raise ValueError("need 0 < save_turn < check_turns")
    config = WorldConfig(seed=seed, **(overrides or {}))
    turns = years * TURNS_PER_YEAR

    t0 = time.perf_counter()
    sim = Simulation.create(config, commit_every=TURNS_PER_YEAR)
    worldgen_seconds = time.perf_counter() - t0
    try:
        t1 = time.perf_counter()
        sim.step(turns)
        sim.flush()
        run_seconds = time.perf_counter() - t1
        counts = sim.store.counts_by_type()
        final_hash = sim.state_hash()
        replay = rebuild_from_log(config, sim.store, sim.turn).state_hash() == final_hash
        province_count = len(sim.world.provinces)
        realm_count = len(sim.world.realms)
    finally:
        sim.close()

    a = hash_chain(config, check_turns)
    b = hash_chain(config, check_turns)
    save_load = _save_load_matches(config, check_turns, save_turn, a)
    return SeedRun(
        seed=seed,
        years=years,
        turns=turns,
        province_count=province_count,
        realm_count=realm_count,
        worldgen_seconds=worldgen_seconds,
        run_seconds=run_seconds,
        event_counts=dict(sorted(counts.items())),
        replay_match=replay,
        chain_match=a.links == b.links and a.event_digest == b.event_digest,
        map_match=a.map_hash == b.map_hash,
        save_load_match=save_load,
        chain_head=a.head,
        final_state_hash=final_hash,
    )


def _git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def _band_distance(value: float, low: float | None, high: float | None) -> float:
    """Positive outside the band (how far), negative inside (minus the distance to the edge)."""
    if low is not None and value < low:
        return low - value
    if high is not None and value > high:
        return value - high
    edges = [value - low if low is not None else float("inf")]
    edges.append(high - value if high is not None else float("inf"))
    return -min(edges)


def compute_metrics(runs: Sequence[SeedRun]) -> list[Metric]:
    """Fill every active registry metric from ``runs``; pending metrics are returned as-is."""
    if not runs:
        raise ValueError("no seed runs")
    excluded = sorted(bookkeeping_types())

    def per_seed(fn: Callable[[SeedRun], float]) -> list[SeedValue]:
        return [SeedValue(seed=r.seed, value=fn(r)) for r in runs]

    def type_share(r: SeedRun) -> tuple[float, str | None]:
        kept = {t: n for t, n in r.event_counts.items() if t not in excluded}
        total = sum(kept.values())
        if total == 0:
            return 0.0, None
        top = max(sorted(kept), key=lambda t: kept[t])
        return kept[top] / total, top

    out: list[Metric] = []
    for m in METRICS:
        if m.status != "active":
            out.append(m)
            continue
        detail: dict[str, JSONValue] = {}
        if m.name == "determinism_replay_match":
            ps = per_seed(lambda r: 1.0 if r.determinism_ok else 0.0)
            value = min(sv.value or 0.0 for sv in ps)
            detail = {
                "check_turns": CHECK_TURNS,
                "save_turn": SAVE_TURN,
                "failures": {
                    str(r.seed): {
                        "chain": r.chain_match,
                        "map": r.map_match,
                        "replay": r.replay_match,
                        "save_load": r.save_load_match,
                    }
                    for r in runs
                    if not r.determinism_ok
                },
                "chain_heads": {str(r.seed): r.chain_head for r in runs},
            }
        elif m.name == "turns_per_second":
            ps = per_seed(lambda r: round(r.turns_per_second, 1))
            value = min(sv.value or 0.0 for sv in ps)
            detail = {
                "worldgen_seconds": {str(r.seed): round(r.worldgen_seconds, 3) for r in runs},
                "commit_every": TURNS_PER_YEAR,
            }
        elif m.name == "event_type_max_share":
            shares = {r.seed: type_share(r) for r in runs}
            ps = [SeedValue(seed=s, value=round(v, 4)) for s, (v, _) in shares.items()]
            worst = max(runs, key=lambda r: (shares[r.seed][0], -r.seed))
            value = round(shares[worst.seed][0], 4)
            detail = {"top_type": shares[worst.seed][1], "excluded_types": list(excluded)}
        elif m.name == "province_count":
            ps = per_seed(lambda r: float(r.province_count))
            lo = m.target.min if m.target else None
            hi = m.target.max if m.target else None
            value = max((sv.value or 0.0 for sv in ps), key=lambda v: _band_distance(v, lo, hi))
            detail = {
                "min": min(r.province_count for r in runs),
                "max": max(r.province_count for r in runs),
            }
        elif m.name == "events_per_year":
            ps = per_seed(lambda r: round(r.total_events / max(1, r.years), 2))
            value = round(sum(sv.value or 0.0 for sv in ps) / len(ps), 2)
            types = sorted({t for r in runs for t in r.event_counts})
            years = sum(r.years for r in runs) or 1
            detail = {
                "by_type": {
                    t: round(sum(r.event_counts.get(t, 0) for r in runs) / years, 3) for t in types
                }
            }
        else:  # an active metric this harness does not compute yet
            out.append(m)
            continue
        out.append(m.with_result(value, ps, detail))
    return out


def run_seeds(
    seeds: Sequence[int],
    years: int,
    *,
    overrides: dict[str, Any] | None = None,
    generated_at: str | None = None,
    progress: Callable[[SeedRun], None] | None = None,
) -> tuple[QualityReport, list[SeedRun]]:
    runs = []
    for seed in seeds:
        r = run_seed(seed, years, overrides=overrides)
        runs.append(r)
        if progress is not None:
            progress(r)
    notes = [
        "Step 1 harness: determinism, speed, event-type share, province count and events per "
        "year are measured; later-step metrics stay pending, so overall is at best incomplete.",
        "turns_per_second and event_type_max_share are not gates until Steps 2 and 3.",
    ]
    if overrides:
        notes.append(f"config overrides: {sorted(overrides.items())!r}")
    report = build_report(
        compute_metrics(runs),
        run=RunInfo(
            seeds=list(seeds),
            years=years,
            turns_per_year=TURNS_PER_YEAR,
            git_commit=_git_commit(),
            config_hash=None,
        ),
        generated_at=generated_at,
        notes=notes,
    )
    return report, runs
