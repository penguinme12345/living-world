"""Engine state -> contract objects, and the shared read methods of both api entry points."""

from __future__ import annotations

from collections.abc import Sequence

from livingworld import __version__
from livingworld.api.people import PeopleReads, entity_name
from livingworld.api.politics import PoliticsReads, realm_debt
from livingworld.contracts import (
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
    WorldInfo,
)
from livingworld.contracts.summaries import render_summary
from livingworld.engine.config import TURNS_PER_YEAR
from livingworld.engine.politics.truth import war_info
from livingworld.engine.state import World
from livingworld.engine.worldgen import GENERATOR_VERSION, TERRAIN_LEGEND
from livingworld.eventlog import EventStore


def independent_rulers(world: World) -> int:
    ps = world.people
    rulers = {t.holder for t in ps.titles if t.tier == 2 and t.holder is not None}
    return len(rulers) if rulers else len(world.realms)


def world_info(world: World, last_event_id: int) -> WorldInfo:
    cfg = world.config
    return WorldInfo(
        world_id=cfg.world_id,
        seed=cfg.seed,
        engine_version=__version__,
        generator_version=GENERATOR_VERSION,
        config_hash=cfg.config_hash(),
        map_hash=world.map_hash,
        first_year=cfg.first_year,
        turns_per_year=TURNS_PER_YEAR,
        turn=world.turn,
        date=GameDate.from_turn(world.turn, first_year=cfg.first_year),
        last_event_id=last_event_id,
        province_count=len(world.provinces),
        realm_count=independent_rulers(world),
        character_count=len(world.people.living),
        house_count=sum(1 for h in world.people.houses if h.members),
        vocabulary=dict(cfg.vocabulary),
    )


def map_snapshot(world: World) -> MapSnapshot:
    g = world.grid
    w, h = g.width, g.height
    return MapSnapshot(
        world_id=world.config.world_id,
        map_hash=world.map_hash,
        width=w,
        height=h,
        terrain_legend=list(TERRAIN_LEGEND),
        terrain=Raster.from_bytes(w, h, "u8", g.terrain.astype("u1").tobytes()),
        province_ids=Raster.from_bytes(w, h, "u16", g.province.astype("<u2").tobytes()),
        water=Raster.from_bytes(w, h, "u8", g.water.astype("u1").tobytes()),
        rivers=Raster.from_bytes(w, h, "u8", g.river.astype("u1").tobytes()),
        provinces=[
            ProvinceInfo(
                id=p.id,
                name=p.name,
                culture=p.culture,
                terrain=p.terrain,
                fertility=p.fertility,
                elevation=p.elevation,
                coastal=p.coastal,
                river=p.river,
                lake=p.lake,
                area_cells=p.area_cells,
                seat=Point(x=p.seat[0] + 0.5, y=p.seat[1] + 0.5),
                centroid=Point(x=p.centroid[0], y=p.centroid[1]),
                neighbours=list(p.neighbours),
            )
            for p in world.provinces
        ],
        borders=[
            Border(a=b.a, b=b.b, length=b.length, river_crossing=b.river_crossing)
            for b in world.borders
        ],
    )


def state_snapshot(world: World, last_event_id: int) -> StateSnapshot:
    ps = world.people
    counts = [0] * len(world.realms)
    for p in world.provinces:
        if p.owner is not None:
            counts[p.owner] += 1
    reads = _TitleReads(world)
    provinces = []
    for p in world.provinces:
        holder = march = crown = None
        if p.id < len(ps.titles):
            holder = ps.titles[p.id].holder
            cur = ps.titles[p.id]
            for _ in range(8):
                if cur.tier == 1 and march is None:
                    march = cur.id
                if cur.tier == 2:
                    crown = cur.id
                if cur.liege is None:
                    break
                cur = ps.titles[cur.liege]
        provinces.append(
            ProvinceState(
                id=p.id,
                owner=p.owner,
                development=p.development,
                holder=holder,
                march=march,
                crown=crown,
                population=p.population,
                unrest=p.unrest,
                devastation=round(p.devastation, 3),
                manpower=p.manpower,
                occupier=p.occupier,
                buildings=list(p.buildings),
            )
        )
    manpower = [0] * len(world.realms)
    for p in world.provinces:
        if p.owner is not None:
            manpower[p.owner] += p.manpower
    pol = world.politics
    army = {}
    for aid in pol.active_armies:
        a = pol.armies[aid]
        rid = ps.titles[a.party].realm
        if rid is not None:
            army[rid] = army.get(rid, 0) + a.strength
    realms = []
    for r in world.realms:
        t = ps.titles[r.title] if r.title is not None and r.title < len(ps.titles) else None
        ruler = None if t is None else t.holder
        realms.append(
            RealmView(
                id=r.id, name=r.name, tier=r.tier, capital=r.capital,
                province_count=counts[r.id], founded_turn=r.founded_turn, title=r.title,
                ruler=ruler,
                house=None if ruler is None else ps.characters[ruler].house,
                law=None if t is None else t.law,
                treasury=0 if ruler is None else ps.characters[ruler].gold,
                income=0 if ruler is None else ps.characters[ruler].income,
                debt=0 if ruler is None else realm_debt(world, ruler),
                manpower=manpower[r.id], army_strength=army.get(r.id, 0),
                allies=sorted({
                    x for x in (ps.titles[t].realm for t in pol.allies_of(r.title))
                    if x is not None
                }) if r.title is not None else [],
                at_war=[w for w in pol.active_wars
                        if r.title is not None and pol.wars[w].side_of(r.title) is not None],
                war_weariness=max(
                    (max(war_info(world, w).weariness) for w in pol.active_wars  # type: ignore[union-attr]
                     if r.title is not None and pol.wars[w].side_of(r.title) is not None),
                    default=0.0,
                ),
            )
        )  # fmt: skip
    return StateSnapshot(
        world_id=world.config.world_id,
        turn=world.turn,
        date=GameDate.from_turn(world.turn, first_year=world.config.first_year),
        last_event_id=last_event_id,
        provinces=provinces,
        realms=realms,
        titles=[v for t in ps.titles if (v := reads.title(t.id)) is not None],
    )


class _TitleReads(PeopleReads):
    """Title views for a state snapshot (no event store needed)."""

    def __init__(self, world: World) -> None:
        self._w = world

    def _world_for_names(self) -> World:
        return self._w


class EventReads(PoliticsReads, PeopleReads):
    """Event queries shared by WorldReader and LiveSession; every record gets read-time text."""

    _store: EventStore

    def _world_for_names(self) -> World:
        raise NotImplementedError

    def _name(self, kind: str, id_: int) -> str | None:
        return entity_name(self._world_for_names(), kind, id_)

    def _text(self, record: EventRecord) -> EventRecord:
        return record.with_text(
            render_summary(record, self._name, self._world_for_names().config.vocabulary)
        )

    def _page(self, page: EventPage) -> EventPage:
        return EventPage(
            world_id=page.world_id,
            events=[self._text(r) for r in page.events],
            next_after_id=page.next_after_id,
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
        """Events with id > after_id, oldest first, at most ``limit`` (capped at 5000).
        ``next_after_id`` is set while more matching events remain."""
        return self._page(
            self._store.page(
                after_id, limit, types=types, type_prefix=type_prefix, place=place, actor=actor
            )
        )

    def recent(
        self,
        limit: int = 50,
        *,
        place: EntityRef | None = None,
        actor: EntityRef | None = None,
        type_prefix: str | None = None,
        exclude_types: Sequence[str] | None = None,
    ) -> list[EventRecord]:
        """The newest ``limit`` events, newest first (the viewer's follow feed). Optionally only
        those at ``place`` or involving ``actor`` (for example a house), of a type prefix, or
        not of ``exclude_types``."""
        return [
            self._text(r)
            for r in self._store.latest(
                limit, place=place, actor=actor, type_prefix=type_prefix,
                exclude_types=exclude_types,
            )
        ]  # fmt: skip

    def event(self, event_id: int) -> EventRecord | None:
        r = self._store.get(event_id)
        return None if r is None else self._text(r)

    def causes(self, event_id: int) -> list[EventRecord]:
        """The events listed in ``caused_by`` of ``event_id``."""
        return [self._text(r) for r in self._store.causes(event_id)]

    def effects(self, event_id: int) -> list[EventRecord]:
        """Later events whose ``caused_by`` includes ``event_id``."""
        return [self._text(r) for r in self._store.effects(event_id)]

    def last_event_id(self) -> int:
        return self._store.last_id()
