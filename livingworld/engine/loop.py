"""The simulation loop: ``step()`` advances one month, running systems in a fixed order.

Pause and speed are viewer concerns; the engine offers ``step(n)`` and ``run_until(...)``.
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from livingworld.contracts import EventRecord, GameDate, dumps
from livingworld.engine import persist
from livingworld.engine.config import TURNS_PER_YEAR, WorldConfig
from livingworld.engine.events import EventSink, TurnContext, apply
from livingworld.engine.state import World
from livingworld.engine.systems import GENESIS, ORDER
from livingworld.engine.worldgen import generate
from livingworld.eventlog import EventStore


@dataclass(frozen=True)
class StepResult:
    first_turn: int  # first turn index run
    last_turn: int  # last turn index run (first_turn - 1 if none ran)
    first_event_id: int  # first new event id (> last_event_id if none)
    last_event_id: int  # id of the newest event in the log

    @property
    def turns(self) -> int:
        return self.last_turn - self.first_turn + 1


class Simulation:
    """One world: its state, its event log and (optionally) its directory on disk."""

    def __init__(
        self, world: World, store: EventStore, world_dir: Path | None, commit_every: int
    ) -> None:
        self.world = world
        self.store = store
        self.world_dir = world_dir
        self.commit_every = max(1, int(commit_every))
        self._sink = EventSink()
        self._uncommitted_turns = 0

    # ---- lifecycle -----------------------------------------------------------------------

    @classmethod
    def create(
        cls, config: WorldConfig, world_dir: Path | str | None = None, *, commit_every: int = 1
    ) -> Simulation:
        """Generate a world, run genesis, and (with a directory) save it at turn 0."""
        path = None if world_dir is None else Path(world_dir)
        if path is not None:
            if path.exists() and any(path.iterdir()):
                raise FileExistsError(f"{path} exists and is not empty")
            path.mkdir(parents=True, exist_ok=True)
        world = generate(config)
        store = EventStore.create(
            None if path is None else path / persist.EVENTS_DB,
            {
                "world_id": config.world_id,
                "seed": str(config.seed),
                "first_year": str(config.first_year),
                "turns_per_year": str(TURNS_PER_YEAR),
                "config_hash": config.config_hash(),
                "map_hash": world.map_hash,
            },
        )
        sim = cls(world, store, path, commit_every)
        GENESIS.run(TurnContext(world, 0, GENESIS.NAME, sim._sink))
        sim.flush()
        if path is not None:
            persist.write_static(path, world)
            sim.save()
        return sim

    @classmethod
    def open(cls, world_dir: Path | str, *, commit_every: int = 1) -> Simulation:
        """Load the last checkpoint. Events logged after it (an unsaved run) are discarded."""
        path = Path(world_dir)
        world = persist.load_world(path)
        store = EventStore.open(path / persist.EVENTS_DB)
        last = store.last_id()
        expected = world.next_event_id - 1
        if last < expected:
            store.close()
            raise persist.SaveError(
                f"{path}: event log ends at {last}, checkpoint needs {expected}"
            )
        if last > expected:
            store.truncate_after(expected)  # rewind to the checkpoint
        return cls(world, store, path, commit_every)

    def save(self) -> None:
        if self.world_dir is None:
            raise persist.SaveError("in-memory simulation: use save_as(path)")
        self.flush()
        self.store.checkpoint()  # events durable on disk before the header names them
        persist.write_checkpoint(self.world_dir, self.world)

    def save_as(self, world_dir: Path | str) -> None:
        """Write a full copy of this world to a new directory (keeps working on the old one)."""
        dest = Path(world_dir)
        if dest.exists() and any(dest.iterdir()):
            raise FileExistsError(f"{dest} exists and is not empty")
        dest.mkdir(parents=True, exist_ok=True)
        self.flush()
        self.store.backup_to(dest / persist.EVENTS_DB)
        persist.write_static(dest, self.world)
        persist.write_checkpoint(dest, self.world)

    def close(self) -> None:
        self.flush()
        self.store.close()

    def __enter__(self) -> Simulation:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- running -------------------------------------------------------------------------

    @property
    def turn(self) -> int:
        return self.world.turn

    @property
    def date(self) -> GameDate:
        return GameDate.from_turn(self.world.turn, first_year=self.world.config.first_year)

    def step(self, n: int = 1) -> StepResult:
        """Run ``n`` monthly turns."""
        first_turn = self.world.turn
        first_event = self.world.next_event_id
        for _ in range(max(0, int(n))):
            self._run_turn()
        return StepResult(
            first_turn, self.world.turn - 1, first_event, self.world.next_event_id - 1
        )

    def run_until(
        self,
        *,
        turn: int | None = None,
        year: int | None = None,
        stop: Callable[[StepResult], bool] | None = None,
        max_turns: int | None = None,
    ) -> StepResult:
        """Run until ``turn`` turns are complete, the start of ``year``, ``stop`` returns True
        after a turn, or ``max_turns`` have run, whichever comes first."""
        targets = []
        if turn is not None:
            targets.append(turn)
        if year is not None:
            targets.append((year - self.world.config.first_year) * TURNS_PER_YEAR)
        if max_turns is not None:
            targets.append(self.world.turn + max_turns)
        if not targets and stop is None:
            raise ValueError("run_until needs turn, year, max_turns or stop")
        end = min(targets) if targets else None
        first_turn = self.world.turn
        first_event = self.world.next_event_id
        while end is None or self.world.turn < end:
            r = self.step(1)
            if stop is not None and stop(r):
                break
        return StepResult(
            first_turn, self.world.turn - 1, first_event, self.world.next_event_id - 1
        )

    def _run_turn(self) -> None:
        t = self.world.turn
        self._sink.start_turn()
        for system in ORDER:
            system.run(TurnContext(self.world, t, system.NAME, self._sink))
        self.world.turn = t + 1
        self._uncommitted_turns += 1
        if self._uncommitted_turns >= self.commit_every:
            self.flush()

    def flush(self) -> None:
        """Write buffered events to the log."""
        self.store.append(self._sink.take())
        self._uncommitted_turns = 0

    # ---- integrity -----------------------------------------------------------------------

    def state_hash(self) -> str:
        return self.world.state_hash()

    @property
    def map_hash(self) -> str:
        return self.world.map_hash


def rebuild_from_log(config: WorldConfig, store: EventStore, turn: int) -> World:
    """Fresh worldgen + every logged event through the reducers (proof that state == log)."""
    world = generate(config)
    for record in store.iter_all():
        apply(world, record)
    world.turn = turn
    return world


def copy_world_dir(src: Path, dest: Path) -> None:
    """Copy a closed world directory (helper for tests and tools)."""
    shutil.copytree(src, dest)


CHAIN_DOMAIN = b"livingworld.hash_chain.v1"


def chain_link(previous: str, state_hash: str, records: Iterable[EventRecord]) -> str:
    """One link of the turn hash chain: the previous link, the state hash after the turn and the
    canonical JSON of every event the turn produced."""
    h = hashlib.sha256(CHAIN_DOMAIN)
    h.update(previous.encode("ascii"))
    h.update(state_hash.encode("ascii"))
    for r in records:
        h.update(dumps(r.to_dict()).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


@dataclass(frozen=True)
class HashChain:
    map_hash: str
    links: tuple[str, ...]  # links[0] = genesis (turn 0), links[t] = after turn index t-1
    state_hashes: tuple[str, ...]  # state hash after genesis and after each turn
    event_digest: str  # sha256 of the whole log at the end

    @property
    def head(self) -> str:
        return self.links[-1]


def hash_chain(config: WorldConfig, turns: int) -> HashChain:
    """Generate ``config``'s world in memory and run ``turns`` turns, hashing after every turn.
    Two calls with the same config must return equal chains (the determinism gate)."""
    with Simulation.create(config, commit_every=1) as sim:
        state = sim.state_hash()
        links = [chain_link(sim.map_hash, state, sim.store.iter_all())]
        states = [state]
        for _ in range(turns):
            r = sim.step(1)
            state = sim.state_hash()
            new = []
            after: int | None = r.first_event_id - 1
            while after is not None:  # page through every event of the turn, no cap
                page = sim.store.page(after, 5000)
                new.extend(page.events)
                after = page.next_after_id
            links.append(chain_link(links[-1], state, new))
            states.append(state)
        return HashChain(sim.map_hash, tuple(links), tuple(states), sim.store.digest())
