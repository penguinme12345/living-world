"""WorldReader: read-only access to a world directory."""

from __future__ import annotations

from pathlib import Path

from livingworld.api._convert import EventReads, map_snapshot, state_snapshot, world_info
from livingworld.contracts import MapSnapshot, StateSnapshot, WorldInfo
from livingworld.engine import persist
from livingworld.engine.state import World
from livingworld.eventlog import EventStore


class WorldReader(EventReads):
    """Read-only view of a saved world. Never writes. Like ``LiveSession`` it belongs to the
    thread that opened it; open one reader per thread if several threads read.

    ``info()`` and ``state()`` reflect the last save (re-read when ``world.json`` changes);
    ``events()`` and friends read the log live, including events committed after that save.
    """

    def __init__(self, world_dir: Path) -> None:
        self._dir = world_dir
        self._stamp: tuple[int, int] | None = None
        self._world: World = self._load()
        self._store = EventStore.open(world_dir / persist.EVENTS_DB, readonly=True)
        self._map: MapSnapshot | None = None

    @classmethod
    def open(cls, world_dir: str | Path) -> WorldReader:
        return cls(Path(world_dir))

    def _load(self) -> World:
        # A save is one os.replace of world.json, so a read sees the old or the new save.
        # Retry anyway in case a file is briefly locked (Windows) or mid-replace.
        for attempt in range(5):
            st = (self._dir / persist.WORLD_JSON).stat()
            try:
                world = persist.load_world(self._dir)
            except (persist.SaveError, OSError):
                if attempt == 4:
                    raise
                continue
            self._stamp = (st.st_mtime_ns, st.st_size)
            return world
        raise AssertionError("unreachable")

    def _fresh(self) -> World:
        st = (self._dir / persist.WORLD_JSON).stat()
        if (st.st_mtime_ns, st.st_size) != self._stamp:
            self._world = self._load()
        return self._world

    def _world_for_names(self) -> World:
        return self._world

    def info(self) -> WorldInfo:
        """World facts as of the last save; ``last_event_id`` is the live log's."""
        return world_info(self._fresh(), self._store.last_id())

    def map(self) -> MapSnapshot:
        """The static map (cached; it never changes for a world)."""
        if self._map is None:
            self._map = map_snapshot(self._world)
        return self._map

    def state(self) -> StateSnapshot:
        """Owners, development and realms as of the last save."""
        world = self._fresh()
        return state_snapshot(world, world.next_event_id - 1)

    def close(self) -> None:
        self._store.close()

    def __enter__(self) -> WorldReader:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
