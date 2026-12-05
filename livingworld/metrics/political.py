"""Political statistics read from the event log (Step 3): one pass, no world state needed.

Everything is derived from events (``realm.year_tallied`` carries the yearly picture), so the
same function can later feed viewers and the story detectors.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from livingworld.contracts import EventRecord
from livingworld.engine.events import bookkeeping_types
from livingworld.metrics.stories import BeatDetector

GATE_BEATS = (
    "betrayal",
    "usurpation",
    "assassination",
    "dynasty_extinction",
    "comeback",
    "great_realm_fall",
)

TURNS_PER_YEAR = 12


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    xs = sorted(values)
    i = min(len(xs) - 1, max(0, round(q * (len(xs) - 1))))
    return round(xs[i], 3)


def political_stats(events: Iterable[EventRecord], years: int) -> dict[str, Any]:
    last_century_from = max(0, years - 100) * TURNS_PER_YEAR
    wars: dict[int, list[int | str | None]] = {}  # id -> [started, ended, kind]
    shares: list[float] = []
    ruler_years = 0
    ratios: list[float] = []
    border_last = 0
    border_all = 0
    bankruptcies = 0
    battles = 0
    ceded = 0
    c: dict[str, int] = {}
    indep: dict[int, str] = {}
    resolved_up = [0, 0]  # crushed, succeeded
    plots_ok = 0
    skip = set(bookkeeping_types())
    det = BeatDetector(lambda _k, _i: None)
    beats: dict[str, int] = {}
    windows: dict[int, set[str]] = {}
    for e in events:
        t = e.type
        for bt in det.feed(e):
            beats[bt.beat] = beats.get(bt.beat, 0) + 1
        if t not in skip:
            windows.setdefault(e.turn // (100 * TURNS_PER_YEAR), set()).add(t)
        if t == "alliance.formed" and e.details.get("renewal"):
            t = "alliance.renewed"  # a later marriage binding an existing pact is not a new one
        c[t] = c.get(t, 0) + 1
        if t == "war.declared" and e.details.get("kind") == "independence":
            indep[int(e.details["war"])] = "open"
        if t == "war.ended" and int(e.details["war"]) in indep:
            indep[int(e.details["war"])] = str(e.details["outcome"])
        if t == "uprising.crushed":
            resolved_up[0] += 1
        elif t == "uprising.succeeded":
            resolved_up[1] += 1
        elif t == "scheme.succeeded" and e.details.get("kind") != "sway":
            plots_ok += 1
            if e.details.get("kind") == "murder":
                c["murder"] = c.get("murder", 0) + 1
        if t == "war.declared":
            wars[e.details["war"]] = [e.turn, None, e.details["kind"]]
        elif t == "war.ended":
            w = wars.get(e.details["war"])
            if w is not None:
                w[1] = e.turn
            ceded += len(e.details.get("ceded", []))
        elif t == "battle.fought":
            battles += 1
        elif t == "treasury.bankrupted":
            bankruptcies += 1
        elif t == "title.passed":
            if e.details.get("reason") == "conquest" and e.details.get("province") is not None:
                border_all += 1
                if e.turn >= last_century_from:
                    border_last += 1
        elif t == "realm.year_tallied":
            rulers = e.details["rulers"]
            total = max(1, e.details["provinces"])
            ruler_years += len(rulers)
            shares.append(max((r[2] for r in rulers), default=0) / total)
            for r in rulers:
                if r[2] >= 3 and r[5] > 0:
                    ratios.append(r[4] / r[5])
            for m in e.details.get("marches", []):
                if m[2] > 0:
                    ratios.append(m[1] / m[2])
    # longest run of yearly tallies with one ruler above half the map
    longest = run = 0
    for s in shares:
        run = run + 1 if s > 0.5 else 0
        longest = max(longest, run)
    end = years * TURNS_PER_YEAR
    war_months = sum(((w[1] if w[1] is not None else end) - w[0]) for w in wars.values())
    non_revolt = [w for w in wars.values() if w[2] not in ("revolt", "uprising", "independence")]
    per = max(1, years)
    done = [v for v in indep.values() if v != "open"]
    won = sum(1 for v in done if v != "defender_victory") + resolved_up[1]
    resolved = len(done) + sum(resolved_up)
    closed = (
        c.get("scheme.discovered", 0) + c.get("scheme.succeeded", 0) + c.get("scheme.failed", 0)
    )
    span = max(1, years)
    full = (
        [w for w in windows.values()]
        if years < 100
        else [v for k, v in windows.items() if (k + 1) * 100 <= years] or list(windows.values())
    )
    return {
        "beat_counts": dict(sorted(beats.items())),
        "story_beat_min_per_century": round(
            min(beats.get(b, 0) for b in GATE_BEATS) * 100 / span, 3
        ),
        "type_variety": round(sum(len(v) for v in full) / len(full), 2) if full else 0.0,
        "alliances_formed": c.get("alliance.formed", 0),
        "alliance_pacts": c.get("alliance.formed", 0),
        "betrayals": c.get("alliance.broken", 0),
        "political_marriages": c.get("marriage.arranged", 0)
        + c.get("alliance.formed", 0)
        + c.get("alliance.renewed", 0),
        "calls": c.get("war.call", 0),
        "refusals": c.get("war.call_refused", 0),
        "revolts": len(indep) + c.get("uprising.began", 0),
        "independence_wars": len(indep),
        "uprisings": c.get("uprising.began", 0),
        "revolt_success_share": round(won / resolved, 3) if resolved else None,
        "crises": c.get("crisis.began", 0),
        "plots_started": c.get("scheme.started", 0),
        "plots_successful": plots_ok,
        "plot_discovery_share": round(c.get("scheme.discovered", 0) / closed, 3)
        if closed
        else None,
        "murders": c.get("murder", 0),
        "secrets_learned": c.get("secret.learned", 0),
        "factions": c.get("faction.formed", 0),
        "refusal_share": round(c.get("war.call_refused", 0) / c["war.call"], 3)
        if c.get("war.call")
        else None,
        "per_year": per,
        "wars": len(non_revolt),
        "wars_by_kind": _count([w[2] for w in wars.values()]),
        "battles": battles,
        "holds_ceded": ceded,
        "max_share_years": longest,
        "max_share_peak": round(max(shares, default=0.0), 3),
        "border_changes_last_century": border_last,
        "border_changes": border_all,
        "ratio_p05": _pct(ratios, 0.05),
        "ratio_p95": _pct(ratios, 0.95),
        "ratio_min": round(min(ratios), 3) if ratios else None,
        "ratio_max": round(max(ratios), 3) if ratios else None,
        "bankruptcies": bankruptcies,
        "war_ruler_year_share": round(2 * war_months / 12 / ruler_years, 4) if ruler_years else 0.0,
        "war_months_mean": round(war_months / max(1, len(wars)), 1),
    }


def _count(items: list[Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in items:
        out[str(x)] = out.get(str(x), 0) + 1
    return dict(sorted(out.items()))
