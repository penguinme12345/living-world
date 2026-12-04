"""LiveSession: drive one world in-process and read it as contract objects."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from livingworld.api._convert import EventReads, map_snapshot, state_snapshot, world_info
from livingworld.contracts import EventPage, MapSnapshot, StateSnapshot, WorldInfo
from livingworld.engine import Simulation, StepResult, WorldConfig
from livingworld.engine.state import World

STEP_PAGE_LIMIT = 5000


class LiveSession(EventReads):
    """One running world. Belongs to the thread that created or opened it: call every method
    from that thread (other threads hand work to it; a lock alone is not enough, the SQLite
    connection refuses other threads). Viewers can only advance time and save; they never
    change state directly."""

    def __init__(self, sim: Simulation) -> None:
        self._sim = sim
        self._store = sim.store
        self._map: MapSnapshot | None = None

    @classmethod
    def create(
        cls, seed: int, world_dir: str | Path | None = None, **config_overrides: Any
    ) -> LiveSession:
        """Generate a new world (``world_dir=None`` keeps it in memory only)."""
        config = WorldConfig(seed=seed, **config_overrides)
        return cls(Simulation.create(config, world_dir))

    @classmethod
    def open(cls, world_dir: str | Path) -> LiveSession:
        """Continue a saved world from its last save."""
        return cls(Simulation.open(world_dir))

    def _world_for_names(self) -> World:
        return self._sim.world

    def _produced(self, result: StepResult) -> EventPage:
        page = self.events(result.first_event_id - 1, STEP_PAGE_LIMIT)
        return page

    def step(self, turns: int = 1) -> EventPage:
        """Run ``turns`` months. Returns the events they produced (first 5000; follow
        ``next_after_id`` with ``events()`` for the rest)."""
        return self._produced(self._sim.step(turns))

    def advance(self, turns: int = 1) -> int:
        """Run ``turns`` months without reading anything back (fast playback). Returns the
        id of the newest event; read new events with ``events(after_id=...)`` when needed."""
        return self._sim.step(turns).last_event_id

    def run_until(self, *, turn: int | None = None, year: int | None = None) -> EventPage:
        """Run until ``turn`` turns are complete or ``year`` begins (whichever is first)."""
        return self._produced(self._sim.run_until(turn=turn, year=year))

    def save(self) -> WorldInfo:
        """Checkpoint to the world directory (raises for an in-memory world)."""
        self._sim.save()
        return self.info()

    def save_as(self, world_dir: str | Path) -> WorldInfo:
        self._sim.save_as(world_dir)
        return self.info()

    @property
    def turn(self) -> int:
        return self._sim.turn

    def info(self) -> WorldInfo:
        return world_info(self._sim.world, self._sim.world.next_event_id - 1)

    def map(self) -> MapSnapshot:
        if self._map is None:
            self._map = map_snapshot(self._sim.world)
        return self._map

    def state(self) -> StateSnapshot:
        """Live state at the current turn."""
        world = self._sim.world
        return state_snapshot(world, world.next_event_id - 1)

    def close(self) -> None:
        self._sim.close()

    def __enter__(self) -> LiveSession:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
