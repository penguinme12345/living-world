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
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from livingworld.contracts import EventRecord, JSONValue, Metric, QualityReport, RunInfo, SeedValue
from livingworld.engine import Simulation, WorldConfig, hash_chain, rebuild_from_log
from livingworld.engine.config import TURNS_PER_YEAR
from livingworld.engine.events import bookkeeping_types
from livingworld.engine.people import invariants
from livingworld.engine.people.species import species_table
from livingworld.engine.state import World
from livingworld.metrics.political import GATE_BEATS, political_stats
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
    reigns: list[float] = field(default_factory=list)  # completed reign lengths, years
    houses_founded: int = 0  # after genesis
    houses_extinct: int = 0
    houses_alive: int = 0
    characters_alive: int = 0
    rulers: int = 0
    titles_without_holder: int = 0  # summed over the yearly sweeps
    orphaned_vassals: int = 0
    other_violations: int = 0
    political: dict[str, Any] = field(default_factory=dict)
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


def completed_reigns(world: World, events: Iterable[EventRecord]) -> list[float]:
    """Lengths (years) of completed March and Crown reigns that began after genesis."""
    started: dict[int, int | None] = {}
    out: list[float] = []
    for e in events:
        if e.type != "title.passed":
            continue
        tid = e.details["title"]
        if world.people.titles[tid].tier < 1:
            continue
        begun = started.get(tid)
        if begun is not None:
            out.append((e.turn - begun) / TURNS_PER_YEAR)
        started[tid] = None if e.details["reason"] == "genesis" else e.turn
    return out


def species_stats(world: World, counts: dict[str, int], years: int) -> dict[str, Any]:
    """Step 4a: who is alive, who holds land and who has risen out of the wild."""
    ps = world.people
    table = species_table()
    alive = dict.fromkeys(table, 0)
    named = dict.fromkeys(table, 0)
    land = dict.fromkeys(table, 0)
    for c in ps.characters:
        named[c.species] += 1
    for cid in ps.living:
        alive[ps.characters[cid].species] += 1
    for t in ps.titles:
        if t.holder is not None:
            land[ps.characters[t.holder].species] += 1
    total_alive = sum(alive.values()) or 1
    total_named = sum(named.values()) or 1
    return {
        "species_relevant": sum(1 for s in table if land[s] > 0),
        "species_max_share": round(max(alive.values()) / total_alive, 4),
        "tribes_settled": counts.get("tribe.settled", 0),
        "monsters_promoted": counts.get("monster.promoted", 0),
        "species": {
            s: {
                "alive": alive[s],
                "named": named[s],
                "named_share": round(named[s] / total_named, 4),
                "holds_land": land[s],
            }
            for s in sorted(table)
        },
    }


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
        run_seconds = 0.0
        bad = {"titles_without_holder": 0, "orphaned_vassals": 0, "other": 0}
        done = 0
        while done < turns:
            chunk = min(TURNS_PER_YEAR, turns - done)
            t1 = time.perf_counter()
            sim.step(chunk)
            run_seconds += time.perf_counter() - t1
            done += chunk
            for key, found in invariants.check(sim.world).items():
                bad[key if key in bad else "other"] += len(found)
        t1 = time.perf_counter()
        sim.flush()
        run_seconds += time.perf_counter() - t1
        counts = sim.store.counts_by_type()
        ps = sim.world.people
        reigns = completed_reigns(sim.world, sim.store.iter_all())
        political = political_stats(sim.store.iter_all(), years)
        political.update(species_stats(sim.world, counts, years))
        rulers = len({t.holder for t in ps.titles if t.tier == 2 and t.holder is not None})
        final_hash = sim.state_hash()
        replay = rebuild_from_log(config, sim.store, sim.turn).state_hash() == final_hash
        province_count = len(sim.world.provinces)
        realm_count = len(sim.world.realms)
        founded = sum(1 for h in ps.houses if h.founded_turn > 0)
        extinct = sum(1 for h in ps.houses if h.extinct_turn is not None)
        alive_houses = sum(1 for h in ps.houses if h.extinct_turn is None)
        alive_chars = len(ps.living)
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
        reigns=reigns,
        houses_founded=founded,
        houses_extinct=extinct,
        houses_alive=alive_houses,
        characters_alive=alive_chars,
        rulers=rulers,
        titles_without_holder=bad["titles_without_holder"],
        orphaned_vassals=bad["orphaned_vassals"],
        other_violations=bad["other"],
        political=political,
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


def _mean(xs: Sequence[float]) -> float:
    return round(sum(xs) / len(xs), 2) if xs else 0.0


def _share(n: int, total: int) -> float:
    return round(n / total, 4) if total else 0.0


def _band_distance(value: float, low: float | None, high: float | None) -> float:
    """Positive outside the band (how far), negative inside (minus the distance to the edge)."""
    if low is not None and value < low:
        return low - value
    if high is not None and value > high:
        return value - high
    edges = [value - low if low is not None else float("inf")]
    edges.append(high - value if high is not None else float("inf"))
    return -min(edges)


#: metric name -> (key in SeedRun.political, multiplier); computed in political_stats
POLITICAL_METRICS: dict[str, tuple[str, float]] = {
    "wars_per_50y": ("wars", -1.0),
    "realm_max_map_share_years": ("max_share_years", 1.0),
    "border_changes_last_century": ("border_changes_last_century", 1.0),
    "treasury_income_ratio_p05": ("ratio_p05", 1.0),
    "treasury_income_ratio_p95": ("ratio_p95", 1.0),
    "war_realm_year_share": ("war_ruler_year_share", 1.0),
    "bankruptcies_per_century": ("bankruptcies", -2.0),
    "event_family_max_share": ("family", 1.0),
    "alliances_formed_per_century": ("alliances_formed", -2.0),
    "betrayals_per_century": ("betrayals", -2.0),
    "political_marriages_per_century": ("political_marriages", -2.0),
    "call_refusal_share": ("refusal_share", 1.0),
    "revolts_per_50y": ("revolts", -1.0),
    "uprisings_per_50y": ("uprisings", -1.0),
    "revolt_success_share": ("revolt_success_share", 1.0),
    "succession_crises_per_50y": ("crises", -1.0),
    "successful_plots_per_50y": ("plots_successful", -1.0),
    "plot_discovery_share": ("plot_discovery_share", 1.0),
    "murders_per_century": ("murders", -2.0),
    "secrets_learned_per_century": ("secrets_learned", -2.0),
    "event_type_variety": ("type_variety", 1.0),
    "species_politically_relevant": ("species_relevant", 1.0),
    "species_max_share": ("species_max_share", 1.0),
    "tribes_settled_per_century": ("tribes_settled", -2.0),
    "monsters_promoted_per_century": ("monsters_promoted", -2.0),
}


def _family_top(r: SeedRun) -> tuple[float, str | None]:
    excluded = set(bookkeeping_types())
    fam: dict[str, int] = {}
    for t, n in r.event_counts.items():
        if t not in excluded:
            fam[t.split(".")[0]] = fam.get(t.split(".")[0], 0) + n
    total = sum(fam.values())
    if not total:
        return 0.0, None
    top = max(sorted(fam), key=lambda f: fam[f])
    return fam[top] / total, top


def _pol(r: SeedRun, key: str, scale: float) -> float | None:
    if key == "family":
        return round(_family_top(r)[0], 4)
    v = r.political.get(key)
    if v is None:
        return None
    if scale == -1.0:  # per 50 years
        return round(v * 50 / max(1, r.years), 3)
    if scale == -2.0:  # per century
        return round(v * 100 / max(1, r.years), 3)
    return float(v) * scale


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
        elif m.name == "reign_length_mean":
            ps = per_seed(lambda r: _mean(r.reigns))
            vals = [sv.value for sv in ps if sv.value is not None]
            value = round(sum(vals) / len(vals), 2) if vals else 0.0
            detail = {"completed_reigns": {str(r.seed): len(r.reigns) for r in runs}}
        elif m.name == "reign_length_short_share":
            ps = per_seed(lambda r: _share(sum(1 for x in r.reigns if x < 2), len(r.reigns)))
            value = round(sum(sv.value or 0.0 for sv in ps) / len(ps), 4)
        elif m.name == "houses_founded_per_century":
            ps = per_seed(lambda r: round(r.houses_founded * 100 / max(1, r.years), 2))
            value = round(sum(sv.value or 0.0 for sv in ps) / len(ps), 2)
            detail = {"houses_founded": {str(r.seed): r.houses_founded for r in runs}}
        elif m.name == "houses_extinct_per_century":
            ps = per_seed(lambda r: round(r.houses_extinct * 100 / max(1, r.years), 2))
            value = round(sum(sv.value or 0.0 for sv in ps) / len(ps), 2)
            detail = {"houses_extinct": {str(r.seed): r.houses_extinct for r in runs}}
        elif m.name == "houses_churn":
            ps = per_seed(lambda r: float(min(r.houses_founded, r.houses_extinct)))
            value = min(sv.value or 0.0 for sv in ps)
        elif m.name == "titles_without_holder":
            ps = per_seed(lambda r: float(r.titles_without_holder))
            value = max(sv.value or 0.0 for sv in ps)
        elif m.name == "orphaned_vassals":
            ps = per_seed(lambda r: float(r.orphaned_vassals))
            value = max(sv.value or 0.0 for sv in ps)
            detail = {"other_violations": {str(r.seed): r.other_violations for r in runs}}
        elif m.name == "story_beats_min_per_type":
            ps = per_seed(lambda r: float(r.political.get("story_beat_min_per_century", 0.0)))
            value = min(sv.value or 0.0 for sv in ps)
            counts = {str(r.seed): r.political.get("beat_counts", {}) for r in runs}
            detail = {
                "gate_beats": list(GATE_BEATS),
                "rarest_type_by_seed": {
                    str(r.seed): min(
                        GATE_BEATS, key=lambda b, r=r: r.political.get("beat_counts", {}).get(b, 0)
                    )
                    for r in runs
                },
                "min_count_by_seed": {
                    str(r.seed): min(counts[str(r.seed)].get(b, 0) for b in GATE_BEATS)
                    for r in runs
                },
            }
        elif m.name in POLITICAL_METRICS:
            key, scale = POLITICAL_METRICS[m.name]
            ps = [SeedValue(seed=r.seed, value=_pol(r, key, scale)) for r in runs]
            vals = [sv.value for sv in ps if sv.value is not None]
            if m.aggregation == "max_over_seeds":
                value = max(vals) if vals else 0.0
            elif m.aggregation == "min_over_seeds":
                value = min(vals) if vals else 0.0
            else:
                value = round(sum(vals) / len(vals), 3) if vals else 0.0
            detail = {"keys": key}
            if m.name == "event_family_max_share":
                detail = {"top_family": {str(r.seed): _family_top(r)[1] for r in runs}}
        elif m.name == "houses_alive":
            ps = per_seed(lambda r: float(r.houses_alive))
            value = round(sum(sv.value or 0.0 for sv in ps) / len(ps), 2)
        elif m.name == "realm_count":
            ps = per_seed(lambda r: float(r.rulers))
            value = round(sum(sv.value or 0.0 for sv in ps) / len(ps), 2)
            detail = {"min": min(r.rulers for r in runs), "max": max(r.rulers for r in runs)}
        elif m.name == "characters_alive":
            ps = per_seed(lambda r: float(r.characters_alive))
            value = round(sum(sv.value or 0.0 for sv in ps) / len(ps), 2)
            detail = {
                "min": min(r.characters_alive for r in runs),
                "max": max(r.characters_alive for r in runs),
            }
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
    jobs: int = 1,
) -> tuple[QualityReport, list[SeedRun]]:
    runs: list[SeedRun] = []
    if jobs > 1 and len(seeds) > 1:
        from concurrent.futures import ProcessPoolExecutor

        with ProcessPoolExecutor(max_workers=min(jobs, len(seeds))) as pool:
            futures = [pool.submit(run_seed, seed, years, overrides=overrides) for seed in seeds]
            for fut in futures:  # in seed order, so reports are reproducible
                r = fut.result()
                runs.append(r)
                if progress is not None:
                    progress(r)
    else:
        for seed in seeds:
            r = run_seed(seed, years, overrides=overrides)
            runs.append(r)
            if progress is not None:
                progress(r)
    notes = [
        "Steps 1-3b harness: determinism, speed, event-type share, province count, reigns, "
        "houses, invariants, economy (treasury ratios) and war (wars, map share, border "
        "changes) are measured; later-step metrics stay pending, so overall is at best "
        "incomplete.",
        "event_type_max_share is a gate (<= 0.30, bookkeeping excluded). Reign length is read "
        "from the log "
        "(non-genesis reigns of Marches and Crowns).",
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
