"""World directory layout, atomic saves and loading.

<world_dir>/
  world.json     the checkpoint: header plus the dynamic state ("state")
  map.npz        grid arrays (no pickle; written once at creation)
  static.json    static province facts, borders, cultures (written once at creation)
  events.sqlite  the event log (append-only, WAL)

A save commits with exactly one ``os.replace`` (``world.json.tmp`` -> ``world.json``), after the
event log has been flushed and checkpointed to disk. A crash at any earlier point leaves the
previous ``world.json`` in place; events logged after it are discarded when the world is opened
(``Simulation.open`` rewinds the log to the checkpoint's ``next_event_id``).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Final

import numpy as np

from livingworld import __version__
from livingworld.contracts import dumps
from livingworld.engine.config import WorldConfig
from livingworld.engine.people.state import PeopleState
from livingworld.engine.politics.state import PoliticsState
from livingworld.engine.state import (
    GRID_ARRAYS,
    GRID_DTYPES,
    Border,
    Grid,
    Province,
    Realm,
    World,
    compute_map_hash,
)

SAVE_SCHEMA: Final = "livingworld.world_save"
SAVE_SCHEMA_VERSION: Final = 2  # v1 (Step 2) worlds still load
READABLE_SAVE_VERSIONS: Final = (1, 2)
WORLD_JSON, MAP_NPZ, STATIC_JSON, EVENTS_DB = (
    "world.json",
    "map.npz",
    "static.json",
    "events.sqlite",
)
REPLACE_ATTEMPTS = 6


class SaveError(RuntimeError):
    pass


def replace_file(src: Path, dst: Path) -> None:
    """``os.replace`` with retries: on Windows a reader (virus scanner, indexer, another
    process's ``WorldReader``) holding ``dst`` open makes the replace fail briefly."""
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.02 * 2**attempt)  # I/O back-off only; never affects simulation state


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    replace_file(tmp, path)


def write_static(world_dir: Path, world: World) -> None:
    """Map and static facts. Written once, before the first checkpoint; never rewritten."""
    arrays = {name: getattr(world.grid, name) for name in GRID_ARRAYS}
    tmp = world_dir / (MAP_NPZ + ".tmp.npz")
    np.savez_compressed(tmp, **arrays)
    replace_file(tmp, world_dir / MAP_NPZ)
    _atomic_write(world_dir / STATIC_JSON, dumps(world.static_dict(), indent=1))


def write_checkpoint(world_dir: Path, world: World) -> None:
    """Commit a save: one atomic replace of world.json holding header and dynamic state.
    The caller must have flushed and checkpointed the event log first."""
    header = {
        "schema": SAVE_SCHEMA,
        "schema_version": SAVE_SCHEMA_VERSION,
        "engine_version": __version__,
        "numpy_version": np.__version__,
        "config": world.config.to_dict(),
        "config_hash": world.config.config_hash(),
        "map_hash": world.map_hash,
        "turn": world.turn,
        "next_event_id": world.next_event_id,
        "state_hash": world.state_hash(),
        "state": world.dynamic_dict(),
    }
    _atomic_write(world_dir / WORLD_JSON, dumps(header, indent=1))


def read_header(world_dir: Path) -> dict[str, Any]:
    path = world_dir / WORLD_JSON
    if not path.exists():
        raise SaveError(f"{world_dir} is not a world directory (no {WORLD_JSON})")
    try:
        header = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SaveError(f"{path} is corrupt: {exc}") from exc
    if (
        header.get("schema") != SAVE_SCHEMA
        or header.get("schema_version") not in READABLE_SAVE_VERSIONS
    ):
        raise SaveError(f"{path}: unsupported save format")
    return header


def load_world(world_dir: Path) -> World:
    header = read_header(world_dir)
    config = WorldConfig.from_dict(header["config"])
    with np.load(world_dir / MAP_NPZ, allow_pickle=False) as npz:
        arrays = {name: npz[name].astype(GRID_DTYPES[name], copy=False) for name in GRID_ARRAYS}
    static = json.loads((world_dir / STATIC_JSON).read_text(encoding="utf-8"))
    dynamic = header.get("state")
    if not isinstance(dynamic, dict):
        raise SaveError(f"{world_dir}: {WORLD_JSON} has no state")
    grid = Grid(width=config.width, height=config.height, sea_level=static["sea_level"], **arrays)
    provinces = []
    for d in static["provinces"]:
        provinces.append(
            Province(
                id=d["id"],
                name=d["name"],
                culture=d["culture"],
                terrain=d["terrain"],
                fertility=d["fertility"],
                elevation=d["elevation"],
                coastal=d["coastal"],
                river=d["river"],
                lake=d["lake"],
                area_cells=d["area_cells"],
                seat=(d["seat"][0], d["seat"][1]),
                centroid=(d["centroid"][0], d["centroid"][1]),
                neighbours=tuple(d["neighbours"]),
                island=d["island"],
                development=d["initial_development"],
            )
        )
    for row in dynamic["provinces"]:
        pid, dev, owner, pop, unrest, level, pressure, mark = row[:8]
        pr = provinces[pid]
        pr.development, pr.owner, pr.population = dev, owner, pop
        pr.unrest, pr.unrest_level, pr.pressure, pr.dev_mark = unrest, level, pressure, mark
        if len(row) > 8:
            pr.devastation, pr.manpower, pr.occupier = row[8], row[9], row[10]
            pr.buildings = list(row[11])
        if len(row) > 12:
            pr.wild = {str(k): int(v) for k, v in row[12].items()}
    world = World(
        config=config,
        grid=grid,
        provinces=provinces,
        borders=[Border(a, b, n, rc) for a, b, n, rc in static["borders"]],
        cultures=list(static["cultures"]),
        initial_development=[d["initial_development"] for d in static["provinces"]],
        map_hash=header["map_hash"],
        realms=[Realm(**r) for r in dynamic["realms"]],
        people=PeopleState.from_dict(dynamic["people"]),
        politics=PoliticsState.from_dict(dynamic.get("politics") or {}),
        turn=dynamic["turn"],
        next_event_id=dynamic["next_event_id"],
    )
    if compute_map_hash(grid, world.static_dict()) != header["map_hash"]:
        raise SaveError(f"{world_dir}: map files do not match the saved map hash")
    v1 = header.get("schema_version") == 1  # Step 2 saves predate the politics block: no hash
    if (not v1 and world.state_hash() != header["state_hash"]) or world.turn != header["turn"]:
        raise SaveError(f"{world_dir}: saved state does not match its state_hash")
    return world
