"""Story reads shared by LiveSession and WorldReader: arcs and notables (Step 3c)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from livingworld.contracts import (
    EntityRef,
    EventRecord,
    Goal,
    NotableMoment,
    NotableView,
    StoryArc,
    StoryArcPage,
    StoryBeat,
    StoryBeatPage,
    render_summary,
)
from livingworld.engine.knowledge import TruthKnowledge
from livingworld.engine.people.ops import coherent
from livingworld.engine.state import World
from livingworld.eventlog import EventStore
from livingworld.metrics.arcs import ArcBuilder
from livingworld.metrics.stories import BeatDetector
from livingworld.minds import notable as mind

HISTORY_LIMIT = 40
SKIP_HISTORY = frozenset({
    "opinion.formed", "title.liege_changed", "character.fell_ill", "character.recovered",
    "treasury.inherited", "secret.learned", "claim.gained", "battle.fought",
})  # fmt: skip
SKIP_PREFIX = ("army.",)  # army bookkeeping (raised, marched, disbanded) is not a life event
HOLDS_SHOWN = 3
SCHEME_NOUN = {"murder": "murder"}
#: the only event types the arc and beat builders look at: the story pass reads just these
STORY_TYPES = (
    "title.created", "title.passed", "scheme.started", "scheme.discovered", "scheme.failed",
    "scheme.succeeded", "character.died", "claim.gained", "faction.formed", "faction.joined",
    "faction.ultimatum", "faction.conceded", "faction.dissolved", "crisis.began",
    "crisis.settled", "uprising.succeeded", "alliance.broken", "war.declared", "war.ended",
    "war.joined", "battle.fought", "siege.fell", "treasury.bankrupted", "house.extinct",
    "realm.year_tallied",
)  # fmt: skip


def arc_names(world: World):  # type: ignore[no-untyped-def]
    """Name function for the arc detector (also answers ``sex`` and ``house_of``)."""
    from livingworld.api.people import entity_name

    ps = world.people

    def fn(kind: str, i: int) -> str | None:
        if kind == "sex":
            return ps.characters[i].sex if 0 <= i < len(ps.characters) else None
        if kind == "house_of":
            if 0 <= i < len(ps.characters) and ps.characters[i].house is not None:
                return str(ps.characters[i].house)
            return None
        return entity_name(world, kind, i)

    return fn


class StoryReads:
    _store: EventStore

    def _world_for_names(self) -> World:
        raise NotImplementedError

    def _advance(self, key: str, truth: bool, make: Callable[[], Any],
                 feed: Callable[[Any, EventRecord], None]) -> Any:  # fmt: skip
        """One incremental pass: feed only the events logged since this reader last looked.

        Keeps a builder per ``(key, truth)``; ``truth=False`` is fed public events only, so the
        public story never touches a secret."""
        caches: dict[tuple[str, bool], list[Any]] = self.__dict__.setdefault("_inc", {})
        st = caches.get((key, truth))
        if st is None:
            st = caches[(key, truth)] = [make(), 0]
        obj, upto = st
        last = self._store.last_id()
        if last > upto:
            after = upto
            while True:
                page = self._store.page(after, 5000, types=STORY_TYPES, public_only=not truth)
                for e in page.events:
                    feed(obj, e)
                if page.next_after_id is None:
                    break
                after = page.next_after_id
            st[1] = last
        return obj

    def _story(self, truth: bool) -> tuple[ArcBuilder, BeatDetector, list[StoryBeat]]:
        """Arc builder and beat detector fed by one shared, type-filtered pass over the log."""
        names = arc_names(self._world_for_names())

        def make() -> tuple[ArcBuilder, BeatDetector, list[StoryBeat]]:
            return ArcBuilder(names), BeatDetector(names), []

        def feed(st: tuple[ArcBuilder, BeatDetector, list[StoryBeat]], e: EventRecord) -> None:
            st[0].feed(e)
            st[2].extend(st[1].feed(e))

        return self._advance("story", truth, make, feed)  # type: ignore[no-any-return]

    def _arc_builder(self, truth: bool) -> ArcBuilder:
        return self._story(truth)[0]

    def _arcs(self, truth: bool = False) -> list[StoryArc]:
        world = self._world_for_names()
        b = self._arc_builder(truth)
        key = (truth, world.turn, world.next_event_id)
        cache: dict[bool, Any] = self.__dict__.setdefault("_arc_res", {})
        hit = cache.get(truth)
        if hit is not None and hit[0] == key:
            return hit[1]  # type: ignore[no-any-return]
        arcs = b.result(world.turn)
        cache[truth] = (key, arcs)
        return arcs

    def story_beats(self, after_turn: int = 0, limit: int = 200, *,
                    truth: bool = False) -> StoryBeatPage:  # fmt: skip
        """Story beats found in the log (a pure function of it), oldest first, after
        ``after_turn``; at most ``limit`` (the newest ones when more exist). Beats that rest on
        secret events appear only with ``truth=True`` (and carry ``secret=True``)."""
        world = self._world_for_names()
        beats = self._story(truth)[2]
        picked = [b for b in beats if b.turn > after_turn]
        return StoryBeatPage(world_id=world.config.world_id, beats=picked[-max(1, limit) :])

    def beats(self, after_turn: int = 0, limit: int = 200, *, truth: bool = False) -> StoryBeatPage:
        """Alias of :meth:`story_beats`."""
        return self.story_beats(after_turn, limit, truth=truth)

    def story_arcs(
        self,
        after_turn: int = 0,
        limit: int = 50,
        status: str | None = None,
        min_interest: int = 20,
        *,
        truth: bool = False,
    ) -> StoryArcPage:
        """Story arcs, most interesting first: running or ended stories built from the log.

        ``after_turn`` keeps arcs with news after that turn; ``status`` is ``running`` or
        ``ended`` (default both); arcs below ``min_interest`` (0..100) are left out. Without
        ``truth`` the arcs are built from public events only (no plots, no disguised murders).
        """
        from livingworld.api.people import entity_name

        world = self._world_for_names()
        arcs = [
            a
            for a in self._arcs(truth)
            if a.last_turn > after_turn
            and a.interest >= min_interest
            and (status is None or a.status == status)
        ][: max(1, limit)]
        names: dict[str, str] = {}
        for a in arcs:
            for s in a.subjects:
                n = entity_name(world, s.kind, s.id)
                if n is not None:
                    names[f"{s.kind}:{s.id}"] = n
        return StoryArcPage(world_id=world.config.world_id, turn=world.turn, arcs=arcs,
                            names=names)  # fmt: skip

    def _history(self, world: World, character: int, truth: bool) -> list[NotableMoment]:
        """The character's life, public events only (all of them with ``truth``). Army
        bookkeeping is skipped and title grants of one turn are folded into one line."""
        fn = entity_name_fn(world)
        vocab = world.config.vocabulary
        out: list[NotableMoment] = []
        grants: dict[tuple[int, str], list[int]] = {}
        cursor = 0
        while True:
            page = self._store.page(cursor, 500, actor=EntityRef(kind="character", id=character),
                                    public_only=not truth)  # fmt: skip
            for r in page.events:
                if r.type in SKIP_HISTORY or r.type.startswith(SKIP_PREFIX):
                    continue
                if r.type == "title.passed" and r.details.get("to") == character:
                    key = (r.turn, str(r.details.get("reason")))
                    seen = grants.setdefault(key, [])
                    seen.append(r.id)
                    if len(seen) > 1:
                        continue
                out.append(
                    NotableMoment(event_id=r.id, turn=r.turn, date=r.date,
                                  text=render_summary(r, fn, vocab))
                )  # fmt: skip
            if page.next_after_id is None:
                break
            cursor = page.next_after_id
        by_first = {ids[0]: len(ids) - 1 for ids in grants.values() if len(ids) > 1}
        folded: list[NotableMoment] = []
        for m in out:
            more = by_first.get(m.event_id, 0)
            if more:
                m = NotableMoment(event_id=m.event_id, turn=m.turn, date=m.date,
                                  text=f"{m.text.rstrip('.')}, and {more} more "
                                  f"title{'' if more == 1 else 's'}.")  # fmt: skip
            folded.append(m)
        return folded[-HISTORY_LIMIT:]

    def notable(self, character: int, *, truth: bool = False) -> NotableView | None:
        """Who ``character`` is and what they want: goals from the notable utility AI plus their
        own history (public events only). ``None`` for an unknown id."""
        from livingworld.api.people import entity_name

        world = self._world_for_names()
        ps, pol = world.people, world.politics
        if not 0 <= character < len(ps.characters):
            return None
        c = ps.characters[character]
        now = world.turn
        end = c.death_turn if c.death_turn is not None else now
        age = (end - c.birth_turn) // 12

        def nm(kind: str, i: int | None) -> str:
            return (entity_name(world, kind, i) if i is not None else None) or f"{kind} {i}"

        pt = ps.primary_title(c)
        liege_char = ps.titles[pt.liege].holder if pt is not None and pt.liege is not None else None
        ruled = tuple(nm("title", t) for t in sorted(c.titles, key=lambda t: -ps.titles[t].tier)
                      if ps.titles[t].tier >= 1)  # fmt: skip
        claims = []
        hidden = set() if truth else self._hidden_claims(character)  # type: ignore[attr-defined]
        for t in sorted(c.claims):
            if t in hidden:
                continue
            holder = ps.titles[t].holder
            if holder != character:
                claims.append((nm("title", t), None if holder is None else nm("character", holder),
                               holder))  # fmt: skip
        sec = set() if truth else self.secret_ids()  # type: ignore[attr-defined]
        rivals = tuple(
            (nm("character", o[0]), o[0])
            for o in sorted(c.opinions, key=lambda o: (o[1], o[0]))
            if o[1] <= -40 and ps.characters[o[0]].death_turn is None and o[5] not in sec
        )[:3]
        plots = tuple(
            (nm("character", pol.schemes[i].target), pol.schemes[i].kind)
            for i in pol.active_schemes
            if pol.schemes[i].schemer == character and truth
        )
        wars: list[str] = []
        for t in c.titles:
            if ps.titles[t].tier == 2:
                wars.extend(w.name for w in pol.wars_of(t))
        faction = None
        for i in pol.active_factions:
            f = pol.factions[i]
            if character in f.members:
                faction = (f.kind, nm("title", f.target))
                break
        heir = None
        if c.children:
            living = [x for x in c.children if ps.characters[x].death_turn is None]
            heir = nm("character", min(living)) if living else None
        sit = mind.Situation(
            name=nm("character", character),
            liege_name=None if liege_char is None else nm("character", liege_char),
            liege_id=liege_char, ruled=ruled, claims=tuple(claims), rivals=rivals, plots=plots,
            wars=tuple(dict.fromkeys(wars)), faction=faction, heir_name=heir,
            traits=tuple(coherent(c.traits)),
        )  # fmt: skip
        k = TruthKnowledge(world, now, character)
        wants = mind.wants(k, character, sit) if c.death_turn is None else []
        wants = [w for w in wants if truth or not w.secret]
        who = mind.who_they_are(k, character, sit)
        history = self._history(world, character, truth)
        arc_ids = [
            a.id for a in self._arcs()
            if any(s.kind == "character" and s.id == character for s in a.subjects)
        ]  # fmt: skip
        house_name = None if c.house is None else nm("house", c.house)
        names = {f"character:{character}": sit.name}
        if c.house is not None and house_name:
            names[f"house:{c.house}"] = house_name
        return NotableView(
            id=character,
            name=sit.name,
            house=c.house,
            house_name=house_name,
            sex=c.sex,
            age=age,
            living=c.death_turn is None,
            traits=coherent(c.traits),
            titles=_holds(ruled),
            who=who,
            wants=[
                Goal(kind=w.kind, text=w.text, strength=round(w.strength, 3), secret=w.secret)
                for w in wants
            ],
            history=history,
            arcs=arc_ids,
            names=names,
        )


def _holds(ruled: tuple[str, ...]) -> list[str]:
    """ "Holds A, B and C" or "Holds A, B, C and 3 more" (the realm's rank order)."""
    if not ruled:
        return []
    shown = list(ruled[:HOLDS_SHOWN])
    rest = len(ruled) - len(shown)
    if rest > 0:
        return ["Holds " + ", ".join(shown) + f" and {rest} more"]
    if len(shown) == 1:
        return [f"Holds {shown[0]}"]
    return ["Holds " + ", ".join(shown[:-1]) + f" and {shown[-1]}"]


def entity_name_fn(world: World):  # type: ignore[no-untyped-def]
    from livingworld.api.people import entity_name

    return lambda kind, i: entity_name(world, kind, i)
