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
    CharacterBrief,
    CharacterView,
    ChronicleLine,
    ChroniclePage,
    EntityRef,
    EventPage,
    EventRecord,
    FamilyTree,
    GameDate,
    HouseView,
    MapSnapshot,
    OpinionView,
    Point,
    ProvinceInfo,
    ProvinceState,
    Raster,
    RealmView,
    StateSnapshot,
    Summary,
    TitleView,
    WorldInfo,
)
from livingworld.contracts.summaries import render_summary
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


def _person(name: str, sex: str, house: int | None, born: int, *, died: int | None = None,
            father: int | None = None, mother: int | None = None, spouse: int | None = None,
            children: list[int] | None = None, titles: list[int] | None = None,
            liege: int | None = None, regent: int | None = None) -> dict[str, Any]:  # fmt: skip
    return {
        "name": name, "sex": sex, "house": house, "culture": "river", "origin": "genesis",
        "birth_turn": born, "death_turn": died, "death_cause": None if died is None else "old_age",
        "alive": died is None, "age": ((died or 60) - born) // 12, "health": 70,
        "illness": None, "fertility": 1.0,
        "species": "human", "evolution_stage": 0, "supernatural_traits": [], "skills": [],
        "essence": 10.0,
        "aptitudes": {"voice": 9, "steel": 12, "ledger": 7, "shadow": 3, "lore": 11},
        "traits": ["steadfast", "warm", "proud"], "father": father, "mother": mother,
        "spouse": spouse, "former_spouses": [], "children": children or [],
        "titles": titles or [], "primary_title": (titles or [None])[0], "liege": liege,
        "regent": regent, "wards": [], "claims": [],
        "opinions": [OpinionView(toward=3, value=-40, reason="passed_over",
                                 reason_text="passed over", since_turn=2, half_life_years=10.0,
                                 event_id=3)],
    }  # fmt: skip


#: Founder Aldric (dead) and Bera; Corin heads House Vell and holds the Crown and Vell;
#: Dara founded the offshoot House Orrin; Edda is Corin's minor daughter with Fenna.
PEOPLE: dict[int, dict[str, Any]] = {
    0: _person("Aldric", "male", 0, -700, died=-10, spouse=1, children=[2, 3]),
    1: _person("Bera", "female", None, -650, died=-20, spouse=0, children=[2, 3]),
    2: _person("Corin", "male", 0, -400, father=0, mother=1, spouse=5, children=[4],
               titles=[100, 0]),
    3: _person("Dara", "female", 1, -380, father=0, mother=1, titles=[1], liege=2),
    4: _person("Edda", "female", 0, -60, father=2, mother=5, regent=2),
    5: _person("Fenna", "female", 2, -390, spouse=2, children=[4]),
}  # fmt: skip
HOUSES: dict[int, dict[str, Any]] = {
    0: {"name": "Vell", "founder": 0, "parent_house": None, "seat": 0,
        "founded_turn": 0, "origin": "genesis",
        "founding_event": 1, "head": 2, "living_members": 2, "total_members": 3,
        "extinct_turn": None, "offshoots": [1]},
    1: {"name": "Orrin", "founder": 3, "parent_house": 0, "seat": 1,
        "founded_turn": 0, "origin": "genesis",
        "founding_event": 1, "head": 3, "living_members": 1, "total_members": 1,
        "extinct_turn": None, "offshoots": []},
    2: {"name": "Tasse", "founder": 5, "parent_house": None, "seat": 2,
        "founded_turn": 0, "origin": "genesis",
        "founding_event": 1, "head": None, "living_members": 0, "total_members": 1,
        "extinct_turn": 20, "offshoots": []},
}  # fmt: skip
TITLES: dict[int, dict[str, Any]] = {
    100: {"tier": "crown", "name": "Crown of Vell", "province": None, "holder": 2,
          "holder_since_turn": 0, "liege": None, "de_jure_liege": None, "realm": 0,
          "law": "eldest", "regent": None, "claimants": [3]},
    0: {"tier": "hold", "name": "Hold of Vell", "province": 0, "holder": 2,
        "holder_since_turn": 0, "liege": 100, "de_jure_liege": 100, "realm": 0,
        "law": "eldest", "regent": None, "claimants": []},
    1: {"tier": "hold", "name": "Hold of Orrin", "province": 1, "holder": 3,
        "holder_since_turn": 0, "liege": 100, "de_jure_liege": 100, "realm": 0,
        "law": "eldest", "regent": None, "claimants": []},
}  # fmt: skip


HOLDERS: list[int | None] = [2, 3, None, None]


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
        self._emit(
            0,
            "character.born",
            "family",
            actors=[
                ActorRef(kind="character", id=4, role="child"),
                ActorRef(kind="character", id=5, role="mother"),
                ActorRef(kind="character", id=2, role="father"),
                ActorRef(kind="house", id=0, role="house"),
            ],
            details={"character": 4, "mother": 5, "father": 2, "house": 0},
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
                ProvinceState(
                    id=i,
                    owner=self.owner[i],
                    development=self.development[i],
                    holder=HOLDERS[i],
                    march=None,
                    crown=100 if self.owner[i] is not None else None,
                    population=1000 * (i + 1),
                    unrest=0.1 * i,
                )
                for i in range(4)
            ],
            titles=[
                TitleView(
                    id=i,
                    tier=t["tier"],
                    name=t["name"],
                    province=t["province"],
                    holder=t["holder"],
                    holder_since_turn=t["holder_since_turn"],
                    liege=t["liege"],
                    de_jure_liege=t["de_jure_liege"],
                    realm=t["realm"],
                    law=t["law"],
                    regent=t["regent"],
                    claimants=t["claimants"],
                )
                for i, t in sorted(TITLES.items())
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
        truth: bool = False,
    ) -> EventPage:
        self._touch()
        out = []
        for e in self.events_log:
            if e.id <= after_id or (e.visibility == "secret" and not truth):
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

    def recent(self, limit: int = 50, *, place: EntityRef | None = None,
               actor: EntityRef | None = None, type_prefix: str | None = None,
               exclude_types: Sequence[str] | None = None,
               truth: bool = False) -> list[EventRecord]:  # fmt: skip
        self._touch()
        self.recent_calls = getattr(self, "recent_calls", 0) + 1
        page = self.events(0, 10**6, place=place, actor=actor, type_prefix=type_prefix, truth=truth)
        keep = [e for e in page.events if e.type not in (exclude_types or ())]
        return list(reversed(keep))[:limit]

    def event(self, id: int, *, truth: bool = False) -> EventRecord | None:
        self._touch()
        e = self.events_log[id - 1] if 1 <= id <= len(self.events_log) else None
        return None if e is not None and e.visibility == "secret" and not truth else e

    def effects(self, id: int, *, truth: bool = False) -> list[EventRecord]:
        self._touch()
        return [
            e for e in self.events_log
            if id in e.caused_by and (truth or e.visibility != "secret")
        ]  # fmt: skip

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

    # ---- Step 2 people surface: real contract types, like the real api ------------------------

    def _display(self, kind: str, id_: int) -> str | None:
        if kind == "character":
            c = PEOPLE.get(id_)
            if c is None:
                return None
            house = HOUSES.get(c["house"]) if c["house"] is not None else None
            return c["name"] + (" " + house["name"] if house else "")
        if kind == "house":
            return f"House {HOUSES[id_]['name']}" if id_ in HOUSES else None
        if kind == "title":
            return TITLES[id_]["name"] if id_ in TITLES else None
        return None

    def _names(self, refs: list[tuple[str, int | None]]) -> dict[str, str]:
        out: dict[str, str] = {}
        for kind, id_ in refs:
            name = None if id_ is None else self._display(kind, id_)
            if name is not None:
                out[f"{kind}:{id_}"] = name
        return out

    def character(self, id: int, *, truth: bool = False) -> CharacterView | None:
        self._touch()
        c = PEOPLE.get(id)
        if c is None:
            return None
        refs = [("character", c[k]) for k in ("father", "mother", "spouse", "liege", "regent")]
        refs += [("character", x) for x in c["children"] + c["former_spouses"]]
        refs += [("title", t) for t in c["titles"] + c["claims"]] + [("house", c["house"])]
        refs.append(("character", id))
        names = self._names(refs)
        names["species:human"] = "Human"
        born = GameDate.from_turn(c["birth_turn"], first_year=FIRST_YEAR)
        died = c["death_turn"]
        return CharacterView(
            **{k: v for k, v in c.items() if k != "death_turn"},
            id=id,
            death_turn=died,
            birth_date=born,
            death_date=None if died is None else GameDate.from_turn(died, first_year=FIRST_YEAR),
            in_court=True,
            names=names,
        )

    def characters(self, ids: Sequence[int], *, truth: bool = False) -> list[CharacterView]:
        return [v for v in (self.character(i, truth=truth) for i in ids) if v is not None]

    def house(self, id: int) -> HouseView | None:
        self._touch()
        h = HOUSES.get(id)
        if h is None:
            return None
        refs = [("character", h["founder"]), ("character", h["head"]), ("house", id),
                ("house", h["parent_house"])] + [("house", x) for x in h["offshoots"]]  # fmt: skip
        return HouseView(id=id, **h, titles=[], names=self._names(refs))

    def houses(self, *, alive: bool | None = None) -> list[HouseView]:
        out = [self.house(i) for i in sorted(HOUSES)]
        return [h for h in out if h is not None and (alive is None or
                (h.extinct_turn is None) == alive)]  # fmt: skip

    def _brief(self, i: int) -> CharacterBrief:
        c = PEOPLE[i]
        keys = ("name", "sex", "house", "father", "mother", "spouse")
        return CharacterBrief(
            id=i, birth_turn=c["birth_turn"], death_turn=c["death_turn"],
            primary_title=c["primary_title"], **{k: c[k] for k in keys},
        )  # fmt: skip

    def house_members(self, id: int, *, living: bool = True) -> list[CharacterBrief] | None:
        self._touch()
        if id not in HOUSES:
            return None
        return [self._brief(i) for i, c in sorted(PEOPLE.items())
                if c["house"] == id and (not living or c["alive"])]  # fmt: skip

    def title(self, id: int) -> TitleView | None:
        self._touch()
        t = TITLES.get(id)
        if t is None:
            return None
        names = self._names([("character", t["holder"]), ("title", t["liege"]), ("title", id)])
        return TitleView(id=id, **t, names=names)

    def titles(self) -> list[TitleView]:
        return [v for v in (self.title(i) for i in sorted(TITLES)) if v is not None]

    def family(self, id: int, up: int = 2, down: int = 3) -> FamilyTree | None:
        self._touch()
        if id not in PEOPLE:
            return None
        self.family_args = (id, up, down)
        return FamilyTree(
            world_id="fake-world", focus=id, house=PEOPLE[id]["house"], truncated=False,
            members=[self._brief(i) for i in sorted(PEOPLE)],
            names=self._names([("character", i) for i in PEOPLE]),
        )  # fmt: skip

    def chronicle(
        self, house: int, after_id: int = 0, limit: int = 200, *, truth: bool = False
    ) -> ChroniclePage | None:
        self._touch()
        if house not in HOUSES:
            return None
        hits = [e for e in self.events_log if e.id > after_id
                and (truth or e.visibility != "secret")
                and any(a.kind == "house" and a.id == house for a in e.actors)][:limit]  # fmt: skip
        return ChroniclePage(
            world_id="fake-world", house=house,
            lines=[ChronicleLine(event_id=e.id, turn=e.turn, date=e.date,
                                 text=render_summary(e, self._display)) for e in hits],
            next_after_id=None,
        )  # fmt: skip

    def close(self) -> None:
        self._touch()
        self.closed = True


class Step1Session(FakeSession):
    """A session from before Step 2: no people methods."""

    character = characters = house = houses = house_members = None  # type: ignore[assignment]
    title = titles = family = chronicle = None  # type: ignore[assignment]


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

    def make(*, target_tps: float | None = 4.0, people: bool = True, **session_kw: Any) -> Viewer:
        cls = FakeSession if people else Step1Session
        gen = start_viewer(cls(**session_kw), target_tps=target_tps)
        gens.append(gen)
        return next(gen)

    yield make
    for gen in gens:
        next(gen, None)
