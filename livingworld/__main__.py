"""``python -m livingworld``: create, run and inspect worlds headless.

    python -m livingworld new --seed 7 --dir worlds/w7 [--config cfg.json]
    python -m livingworld run worlds/w7 --years 100          # continue a saved world
    python -m livingworld run --seed 7 --dir worlds/w7 --years 100   # create, then run
    python -m livingworld info worlds/w7 [--json]
    python -m livingworld events worlds/w7 [--after N] [--limit N] [--type T] [--province P]
    python -m livingworld chronicle worlds/w7 --house H [--from-year Y] [--limit N]

``run`` commits events every 12 turns and saves at the end (and every ``--save-every`` years).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from livingworld.api import WorldReader
from livingworld.contracts import EntityRef, dumps
from livingworld.engine import Simulation, WorldConfig
from livingworld.engine.config import TURNS_PER_YEAR
from livingworld.engine.persist import SaveError


def _config(seed: int, config_path: Path | None) -> WorldConfig:
    data: dict[str, Any] = {}
    if config_path is not None:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{config_path}: expected a JSON object")
    data["seed"] = seed
    return WorldConfig.from_dict(data)


def _describe(sim: Simulation) -> str:
    w = sim.world
    return (
        f"{w.config.world_id}: {len(w.provinces)} provinces, {len(w.realms)} realms, "
        f"turn {w.turn} ({sim.date.year}-{sim.date.month:02d}), "
        f"{w.next_event_id - 1} events"
    )


def cmd_new(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    with Simulation.create(_config(args.seed, args.config), args.dir) as sim:
        print(f"created {args.dir} in {time.perf_counter() - t0:.2f}s: {_describe(sim)}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    if args.target is not None:
        if args.seed is not None or args.dir is not None:
            raise SystemExit("run: give either DIR or --seed/--dir, not both")
        sim = Simulation.open(args.target, commit_every=TURNS_PER_YEAR)
    else:
        if args.seed is None or args.dir is None:
            raise SystemExit("run: give DIR, or --seed and --dir to create a new world")
        sim = Simulation.create(
            _config(args.seed, args.config), args.dir, commit_every=TURNS_PER_YEAR
        )
    with sim:
        start = sim.turn
        if args.turns is not None:
            end = start + args.turns
        elif args.years is not None:
            end = start + args.years * TURNS_PER_YEAR
        else:
            end = (args.until_year - sim.world.config.first_year) * TURNS_PER_YEAR
        save_every = max(1, args.save_every) * TURNS_PER_YEAR
        progress_every = max(1, args.progress_years) * TURNS_PER_YEAR
        t0 = time.perf_counter()
        while sim.turn < end:
            chunk = min(end - sim.turn, progress_every - sim.turn % progress_every)
            sim.step(chunk)
            if sim.turn % save_every == 0:
                sim.save()
            if sim.turn % progress_every == 0 or sim.turn == end:
                rate = (sim.turn - start) / max(1e-9, time.perf_counter() - t0)
                print(f"  {_describe(sim)}  [{rate:,.0f} turns/s]", flush=True)
        elapsed = time.perf_counter() - t0
        sim.save()
        ran = sim.turn - start
        print(f"ran {ran} turns in {elapsed:.2f}s; saved {sim.world_dir}: {_describe(sim)}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    with WorldReader.open(args.dir) as reader:
        info = reader.info()
        state = reader.state()
        if args.json:
            print(dumps({"info": info.to_dict(), "state": state.to_dict()}, indent=2))
            return 0
        print(f"world      {info.world_id}  (seed {info.seed})")
        print(f"date       year {info.date.year}, month {info.date.month}  (turn {info.turn})")
        print(f"map        {info.province_count} provinces, map_hash {info.map_hash[:16]}")
        print(f"events     {info.last_event_id}")
        print(f"realms     {info.realm_count}")
        for r in sorted(state.realms, key=lambda r: (-r.province_count, r.id)):
            print(f"  {r.id:>3} {r.name:<28} {r.tier:<8} {r.province_count:>4} provinces")
    return 0


def cmd_events(args: argparse.Namespace) -> int:
    with WorldReader.open(args.dir) as reader:
        page = reader.events(
            args.after,
            args.limit,
            type_prefix=args.type,
            place=None if args.province is None else EntityRef(kind="province", id=args.province),
        )
        for e in page.events:
            print(f"{e.id:>7}  {e.date.year:>4}-{e.date.month:02d}  {e.type:<32} {e.text}")
        if page.next_after_id is not None:
            print(f"... more: --after {page.next_after_id}")
    return 0


SEASONS = ("spring", "summer", "autumn", "winter")


def cmd_chronicle(args: argparse.Namespace) -> int:
    """One house's history, oldest first: ``[#event_id] year N, season: text``."""
    with WorldReader.open(args.dir) as reader:
        view = reader.house(args.house)
        if view is None:
            raise ValueError(f"no house {args.house} in {args.dir}")
        print(f"Chronicle of House {view.name}")
        after = 0
        shown = 0
        while shown < args.limit:
            page = reader.chronicle(args.house, after, 200)
            if page is None:
                break
            for line in page.lines:
                if line.date.year < args.from_year:
                    continue
                season = SEASONS[(line.date.month - 1) // 3]
                print(f"[#{line.event_id}] year {line.date.year}, {season}: {line.text}")
                shown += 1
                if shown >= args.limit:
                    break
            if page.next_after_id is None:
                break
            after = page.next_after_id
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m livingworld", description=__doc__.split("\n")[0]
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("new", help="generate a world and save it at turn 0")
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--dir", type=Path, required=True)
    p.add_argument("--config", type=Path, help="JSON object of WorldConfig overrides")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("run", help="run a world headless and save")
    p.add_argument("target", nargs="?", type=Path, help="existing world directory")
    p.add_argument("--seed", type=int, help="create a new world with this seed (needs --dir)")
    p.add_argument("--dir", type=Path, help="directory for the new world")
    p.add_argument("--config", type=Path, help="JSON object of WorldConfig overrides")
    span = p.add_mutually_exclusive_group(required=True)
    span.add_argument("--years", type=int)
    span.add_argument("--turns", type=int)
    span.add_argument("--until-year", type=int)
    p.add_argument("--save-every", type=int, default=50, help="years between saves (default 50)")
    p.add_argument("--progress-years", type=int, default=25, help="years between progress lines")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("info", help="summarise a saved world")
    p.add_argument("dir", type=Path)
    p.add_argument("--json", action="store_true", help="print WorldInfo and StateSnapshot JSON")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("events", help="list events with their summary text")
    p.add_argument("dir", type=Path)
    p.add_argument("--after", type=int, default=0, help="show events with id > AFTER")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--type", help="event type or prefix, e.g. province. or realm.founded")
    p.add_argument("--province", type=int, help="only events placed in this province id")
    p.set_defaults(func=cmd_events)

    p = sub.add_parser("chronicle", help="the history of one house, oldest first")
    p.add_argument("dir", type=Path)
    p.add_argument("--house", type=int, required=True, help="house id")
    p.add_argument("--from-year", type=int, default=-(10**9), help="skip lines before this year")
    p.add_argument("--limit", type=int, default=1000, help="most lines to print")
    p.set_defaults(func=cmd_chronicle)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (FileExistsError, FileNotFoundError, ValueError, SaveError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
