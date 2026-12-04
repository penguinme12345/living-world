"""Fixtures for the debug viewer: a fake LiveSession built from real contract types, and a
running server on a free port. The fake records which thread every call runs on, so tests can
prove that only the sim thread touches the session (the real one owns a SQLite connection)."""

from __future__ import annotations

import http.client
import json
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import pytest

from livingworld.contracts import (
    ActorRef,
    Border,
    EntityRef,
    EventPage,
    EventRecord,
    GameDate,
    MapSnapshot,
    Point,
    ProvinceInfo,
    ProvinceState,
    Raster,
    RealmView,
    StateSnapshot,
    Summary,
    WorldInfo,
)
from livingworld.viewers.debug.server import Runtime, ViewerServer, serve, shutdown

W, H = 8, 6
NONE = 65535
FIRST_YEAR = 1


def _grid() -> list[int]:
    """Column 0 is sea; four provinces in quadrants of the rest."""
    cells = []
    for y in range(H):
        for x in range(W):
            if x == 0:
                cells.append(NONE)
            else:
                cells.append((0 if x < 4 else 1) + (0 if y < 3 else 2))
    return cells


class FakeSession:
    """Implements the LiveSession surface the server uses. Single-threaded by contract."""

    def __init__(self, *, step_delay: float = 0.0, fail_at_turn: int | None = None) -> None:
        self.threads: set[int] = set()
        self.closed = False
        self.saved = 0
        self.step_delay = step_delay
        self.fail_at_turn = fail_at_turn
        self.turn = 0
        self.events_log: list[EventRecord] = []
        self.development = [3, 5, 2, 7]
        self.owner: list[int | None] = [0, 0, 1, None]
        cells = _grid()
        self._map = MapSnapshot(
            world_id="fake-world",
            map_hash="m" * 8,
            width=W,
            height=H,
            terrain_legend=["sea", "lake", "plains", "forest", "hills"],
            terrain=Raster.from_values(W, H, "u8", [0 if c == NONE else 2 for c in cells]),
            province_ids=Raster.from_values(W, H, "u16", cells),
            water=Raster.from_values(W, H, "u8", [1 if c == NONE else 0 for c in cells]),
            rivers=Raster.from_values(W, H, "u8", [0] * (W * H)),
            provinces=[
                ProvinceInfo(
                    id=i,
                    name=name,
                    culture="river",
                    terrain="plains",
                    fertility=0.5,
                    elevation=0.25,
                    coastal=i in (0, 2),
                    river=False,
                    lake=False,
                    area_cells=9,
                    seat=Point(x=2.5, y=1.5),
                    centroid=Point(x=2.0, y=1.0),
                    neighbours=nbrs,
                )
                for i, (name, nbrs) in enumerate(
                    [("Vell", [1, 2]), ("Orrin", [0, 3]), ("Tasse", [0, 3]), ("Kemm", [1, 2])]
                )
            ],
            borders=[
                Border(a=0, b=1, length=3, river_crossing=False),
                Border(a=0, b=2, length=3, river_crossing=False),
                Border(a=1, b=3, length=3, river_crossing=False),
                Border(a=2, b=3, length=3, river_crossing=False),
            ],
        )
        self._emit(0, "world.created", "genesis", details={"seed": 1, "provinces": 4})
        for realm, capital in ((0, 0), (1, 2)):
            self._emit(
                0,
                "realm.founded",
                "genesis",
                actors=[ActorRef(kind="realm", id=realm, role="subject")],
                place=EntityRef(kind="province", id=capital),
                details={"realm": realm, "tier": "crown", "capital": capital},
                caused_by=[1],
            )

    # ---- helpers ----------------------------------------------------------------------------

    def _touch(self) -> None:
        self.threads.add(threading.get_ident())

    def _emit(self, turn: int, type_: str, system: str, **kw: Any) -> int:
        id_ = len(self.events_log) + 1
        summary = Summary(key=type_, params={})
        self.events_log.append(
            EventRecord(
                id=id_,
                turn=turn,
                date=GameDate.from_turn(turn, first_year=FIRST_YEAR),
                type=type_,
                system=system,
                summary=summary,
                **kw,
            )
        )
        return id_

    # ---- LiveSession surface ----------------------------------------------------------------

    def info(self) -> WorldInfo:
        self._touch()
        return WorldInfo(
            world_id="fake-world",
            seed=1,
            engine_version="0.0.test",
            generator_version=1,
            config_hash="c" * 8,
            map_hash="m" * 8,
            first_year=FIRST_YEAR,
            turns_per_year=12,
            turn=self.turn,
            date=GameDate.from_turn(self.turn, first_year=FIRST_YEAR),
            last_event_id=len(self.events_log),
            province_count=4,
            realm_count=2,
        )

    def map(self) -> MapSnapshot:
        self._touch()
        return self._map

    def state(self) -> StateSnapshot:
        self._touch()
        return StateSnapshot(
            world_id="fake-world",
            turn=self.turn,
            date=GameDate.from_turn(self.turn, first_year=FIRST_YEAR),
            last_event_id=len(self.events_log),
            provinces=[
                ProvinceState(id=i, owner=self.owner[i], development=self.development[i])
                for i in range(4)
            ],
            realms=[
                RealmView(
                    id=0,
                    name="Crown of Vell",
                    tier="crown",
                    capital=0,
                    province_count=2,
                    founded_turn=0,
                ),
                RealmView(
                    id=1,
                    name="Crown of Tasse",
                    tier="crown",
                    capital=2,
                    province_count=1,
                    founded_turn=0,
                ),
            ],
        )

    def events(
        self,
        after_id: int = 0,
        limit: int = 500,
        *,
        types: Sequence[str] | None = None,
        type_prefix: str | None = None,
        place: EntityRef | None = None,
        actor: EntityRef | None = None,
    ) -> EventPage:
        self._touch()
        out = []
        for e in self.events_log:
            if e.id <= after_id:
                continue
            if types is not None and e.type not in types:
                continue
            if type_prefix is not None and not e.type.startswith(type_prefix):
                continue
            if place is not None and e.place != place:
                continue
            if actor is not None and not any(a.ref == actor for a in e.actors):
                continue
            out.append(e)
            if len(out) == limit:
                break
        nxt = out[-1].id if out else after_id
        return EventPage(world_id="fake-world", events=out, next_after_id=nxt)

    def event(self, id: int) -> EventRecord | None:
        self._touch()
        return self.events_log[id - 1] if 1 <= id <= len(self.events_log) else None

    def effects(self, id: int) -> list[EventRecord]:
        self._touch()
        return [e for e in self.events_log if id in e.caused_by]

    def advance(self, turns: int = 1) -> int:
        self._touch()
        for _ in range(turns):
            if self.fail_at_turn is not None and self.turn >= self.fail_at_turn:
                raise RuntimeError("simulated engine failure")
            if self.step_delay:
                time.sleep(self.step_delay)
            t = self.turn
            month = t % 12 + 1
            if month == 1:
                self._emit(t, "calendar.year_began", "calendar", details={"year": t // 12 + 1})
            if month == 9:
                h = self._emit(
                    t,
                    "province.harvest",
                    "harvest",
                    place=EntityRef(kind="province", id=1),
                    actors=[ActorRef(kind="realm", id=0, role="owner")],
                    details={"quality": "bountiful"},
                )
                old = self.development[1]
                self.development[1] = old + 1
                self._emit(
                    t,
                    "province.development_changed",
                    "development",
                    place=EntityRef(kind="province", id=1),
                    actors=[ActorRef(kind="realm", id=0, role="owner")],
                    details={"from": old, "to": old + 1, "reason": "bountiful_harvest"},
                    caused_by=[h],
                )
            self.turn += 1
        return len(self.events_log)

    def save(self) -> WorldInfo:
        self._touch()
        self.saved += 1
        return self.info()

    def close(self) -> None:
        self._touch()
        self.closed = True


# ---- HTTP client ----------------------------------------------------------------------------


@dataclass
class Viewer:
    server: ViewerServer
    runtime: Runtime
    session: FakeSession

    @property
    def port(self) -> int:
        return self.server.port

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        headers: dict[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> tuple[int, Any, dict[str, str]]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        hdrs = {"Host": f"127.0.0.1:{self.port}"}
        data = raw_body
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        if method == "POST" and data is None:
            data = b""
            hdrs.setdefault("Content-Type", "application/json")
        hdrs.update(headers or {})
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            payload = resp.read()
            ctype = resp.getheader("Content-Type") or ""
            parsed: Any = payload
            if ctype.startswith("application/json"):
                parsed = json.loads(payload)
            return resp.status, parsed, {k.lower(): v for k, v in resp.getheaders()}
        finally:
            conn.close()

    def get(self, path: str, **kw: Any) -> tuple[int, Any]:
        status, data, _ = self.request("GET", path, **kw)
        return status, data

    def post(self, path: str, body: Any = None, **kw: Any) -> tuple[int, Any]:
        status, data, _ = self.request("POST", path, body, **kw)
        return status, data


def start_viewer(session: FakeSession, **kw: Any) -> Iterator[Viewer]:
    server, runtime, thread = serve(lambda: session, port=0, **kw)
    try:
        yield Viewer(server=server, runtime=runtime, session=session)
    finally:
        shutdown(server, runtime, thread)


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def viewer(session: FakeSession) -> Iterator[Viewer]:
    yield from start_viewer(session)


@pytest.fixture
def make_viewer() -> Iterator[Any]:
    """``make_viewer(step_delay=..., fail_at_turn=..., target_tps=...)`` -> Viewer."""
    gens: list[Iterator[Viewer]] = []

    def make(*, target_tps: float | None = 4.0, **session_kw: Any) -> Viewer:
        gen = start_viewer(FakeSession(**session_kw), target_tps=target_tps)
        gens.append(gen)
        return next(gen)

    yield make
    for gen in gens:
        next(gen, None)
