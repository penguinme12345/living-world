"""People reads shared by LiveSession and WorldReader: characters, houses, titles, family trees
and chronicles, as contract objects with every referenced id named in ``names``."""

from __future__ import annotations

from collections.abc import Sequence

from livingworld.contracts import (
    CharacterBrief,
    CharacterView,
    ChronicleLine,
    ChroniclePage,
    EntityRef,
    EssenceCell,
    EssenceMap,
    FamilyTree,
    GameDate,
    HouseView,
    OpinionView,
    SkillView,
    SpeciesOverview,
    SpeciesStat,
    TitleView,
    render_summary,
)
from livingworld.engine.people import kin
from livingworld.engine.people.species import species_table
from livingworld.engine.people.state import TIERS, display_name
from livingworld.engine.state import World
from livingworld.eventlog import EventStore

CHRONICLE_EXCLUDED = (
    "opinion.formed",
    "title.liege_changed",
    "crowd.year_tallied",
    "wild.year_tallied",
    "essence.year_tallied",
    "character.fell_ill",
    "character.recovered",
    "treasury.inherited",
    "army.marched",
    "army.arrived",
    "secret.learned",
)
REASON_TEXT = {
    "passed_over": "was passed over in favour of them",
    "granted": "is grateful for a grant of land",
    "dispossessed": "resents being dispossessed",
    "murdered_kin": "believes them guilty of a kinsman's murder",
    "kin_executed": "cannot forgive a kinsman's execution",
}
MAX_FAMILY = 400


def entity_name(world: World, kind: str, id_: int) -> str | None:
    ps = world.people
    if kind == "province" and 0 <= id_ < len(world.provinces):
        return world.provinces[id_].name
    if kind == "realm" and 0 <= id_ < len(world.realms):
        return world.realms[id_].name
    if kind == "character" and 0 <= id_ < len(ps.characters):
        return display_name(ps, id_)
    if kind == "house" and 0 <= id_ < len(ps.houses):
        return f"{world.config.vocabulary.get('house', 'House')} {ps.houses[id_].name}"
    if kind == "title" and 0 <= id_ < len(ps.titles):
        return ps.titles[id_].name
    if kind == "war":
        from livingworld.api.politics import war_name

        return war_name(world, id_)
    if kind == "army":
        from livingworld.api.politics import army_name

        return army_name(world, id_)
    if kind == "loan":
        from livingworld.api.politics import loan_name

        return loan_name(world, id_)
    pol = world.politics
    if kind == "alliance" and 0 <= id_ < len(pol.alliances):
        return f"Alliance {id_}"
    if kind == "faction" and 0 <= id_ < len(pol.factions):
        return f"Faction {id_}"
    if kind == "crisis" and 0 <= id_ < len(pol.crises):
        return f"Succession crisis {id_}"
    if kind == "uprising" and 0 <= id_ < len(pol.uprisings):
        return f"Uprising {id_}"
    if kind == "scheme" and 0 <= id_ < len(pol.schemes):
        return f"Scheme {id_}"
    if kind == "secret" and 0 <= id_ < len(pol.secrets):
        return f"Secret {id_}"
    if kind == "species":
        sp = species_table().get(str(id_))
        return None if sp is None else sp.name
    return None


class PeopleReads:
    _store: EventStore

    def _world_for_names(self) -> World:
        raise NotImplementedError

    def _now(self) -> int:
        return self._world_for_names().turn

    # ---- helpers ---------------------------------------------------------------------------

    def _date(self, turn: int) -> GameDate:
        return GameDate.from_turn(turn, first_year=self._world_for_names().config.first_year)

    def _names(self, chars: Sequence[int] = (), houses: Sequence[int] = (),
               titles: Sequence[int] = (), species: Sequence[str] = (),
               provinces: Sequence[int] = ()) -> dict[str, str]:  # fmt: skip
        w = self._world_for_names()
        out: dict[str, str] = {}
        for k, ids in (("character", chars), ("house", houses), ("title", titles),
                       ("province", provinces)):  # fmt: skip
            for i in ids:
                n = entity_name(w, k, i)
                if n is not None:
                    out[f"{k}:{i}"] = n
        for s in species:
            sp = species_table().get(s)
            out[f"species:{s}"] = sp.name if sp else s
        return out

    def _brief(self, cid: int) -> CharacterBrief:
        w = self._world_for_names()
        c = w.people.characters[cid]
        pt = w.people.primary_title(c)
        return CharacterBrief(
            id=c.id, name=c.name, sex=c.sex, house=c.house, birth_turn=c.birth_turn,
            death_turn=c.death_turn, father=c.father, mother=c.mother, spouse=c.spouse,
            primary_title=None if pt is None else pt.id, species=c.species, in_court=c.in_court,
        )  # fmt: skip

    # ---- characters ------------------------------------------------------------------------

    def character(self, id: int, *, truth: bool = False) -> CharacterView | None:
        w = self._world_for_names()
        ps = w.people
        if not 0 <= id < len(ps.characters):
            return None
        c = ps.characters[id]
        now = self._now()
        end = c.death_turn if c.death_turn is not None else now
        pt = ps.primary_title(c)
        liege = None
        if pt is not None and pt.liege is not None:
            liege = ps.titles[pt.liege].holder
        opinions = []
        sec = set() if truth else self.secret_ids()  # type: ignore[attr-defined]
        for o in sorted(c.opinions, key=lambda o: (o[5], o[0])):
            if o[5] in sec:
                continue
            years = (now - o[3]) / 12.0
            val = round(o[1] * 0.5 ** (years / o[4]))
            opinions.append(
                OpinionView(
                    toward=o[0], value=val, reason=o[2],
                    reason_text=REASON_TEXT.get(o[2], o[2]), since_turn=o[3],
                    half_life_years=float(o[4]), event_id=o[5],
                )
            )  # fmt: skip
        wards = [x for x in sorted(ps.wards) if ps.characters[x].regent == id]
        titles = sorted(c.titles)
        refs = {id, *(x for x in (c.father, c.mother, c.spouse, liege, c.regent) if x is not None),
                *c.former_spouses, *c.children, *wards, *(o.toward for o in opinions)}  # fmt: skip
        houses = {x.house for x in (ps.characters[r] for r in refs) if x.house is not None}
        if c.house is not None:
            houses.add(c.house)
        claims = list(c.claims)
        death_cause = c.death_cause
        if not truth:
            hidden = self._hidden_claims(id)
            claims = [t for t in claims if t not in hidden]
        else:
            for sc in w.politics.schemes:
                if sc.kind == "murder" and sc.target == id and sc.outcome == "succeeded":
                    death_cause = "murder"
        names = self._names(sorted(refs), sorted(houses), sorted({*titles, *claims}), [c.species])
        return CharacterView(
            id=c.id, name=c.name, sex=c.sex, house=c.house, culture=c.culture, origin=c.origin,
            birth_turn=c.birth_turn, birth_date=self._date(c.birth_turn),
            death_turn=c.death_turn,
            death_date=None if c.death_turn is None else self._date(c.death_turn),
            death_cause=death_cause, alive=c.death_turn is None, in_court=c.in_court,
            age=(end - c.birth_turn) // 12, health=c.health,
            illness=None if c.illness is None else c.illness[0], fertility=c.base_fertility,
            aptitudes=dict(zip(("voice", "steel", "ledger", "shadow", "lore"), c.aptitudes,
                               strict=True)),
            traits=list(c.traits), species=c.species, evolution_stage=c.evolution_stage,
            supernatural_traits=list(c.supernatural_traits),
            skills=[SkillView(**s) for s in c.skills], essence=c.essence,
            essence_now=c.essence_now,
            father=c.father, mother=c.mother, spouse=c.spouse,
            former_spouses=list(c.former_spouses), children=list(c.children), titles=titles,
            primary_title=None if pt is None else pt.id, liege=liege, regent=c.regent,
            wards=wards, claims=claims, opinions=opinions, epithet=None, names=names,
            gold=c.gold, captor=c.captor,
        )  # fmt: skip

    def _hidden_claims(self, cid: int) -> set[int]:
        """Titles ``cid`` claims through a still-secret forgery."""
        w = self._world_for_names()
        out = {
            int(r.details["title"])
            for r in self._store.page(
                0, 200, types=["claim.gained"], actor=EntityRef(kind="character", id=cid)
            ).events
            if r.visibility == "secret" and r.details.get("claimant") == cid
        }
        if out:
            for sc in w.politics.schemes:
                sec = w.politics.secrets[sc.secret]
                if (
                    sc.schemer == cid
                    and sc.kind == "fabricate_claim"
                    and sec.exposed_turn is not None
                ):
                    return set()
        return out

    def characters(self, ids: Sequence[int], *, truth: bool = False) -> list[CharacterView]:
        out = []
        for i in ids:
            v = self.character(i, truth=truth)
            if v is not None:
                out.append(v)
        return out

    # ---- species and the wild (Step 4a) -----------------------------------------------------

    def species_overview(self) -> SpeciesOverview:
        w = self._world_for_names()
        ps = w.people
        table = species_table()
        alive = dict.fromkeys(table, 0)
        named = dict.fromkeys(table, 0)
        land = dict.fromkeys(table, 0)
        tribes = dict.fromkeys(table, 0)
        wild = dict.fromkeys(table, 0)
        for c in ps.characters:
            named[c.species] += 1
        for cid in ps.living:
            alive[ps.characters[cid].species] += 1
        for t in ps.titles:
            if t.holder is not None:
                land[ps.characters[t.holder].species] += 1
        for cid in ps.living:
            c = ps.characters[cid]
            if c.titles and table[c.species].kind == "monster":
                tribes[c.species] += 1
        for p in w.provinces:
            for sid, n in p.wild.items():
                wild[sid] += n
        total = sum(alive.values()) or 1
        rows = [
            SpeciesStat(
                species=sid, kind=table[sid].kind, alive=alive[sid], named_total=named[sid],
                share=round(alive[sid] / total, 4), holds_land=land[sid], wild=wild[sid],
                tribes=tribes[sid],
            )
            for sid in sorted(table, key=lambda s: (-alive[s], -named[s], s))
        ]  # fmt: skip
        return SpeciesOverview(
            world_id=w.config.world_id, turn=self._now(), species=rows,
            names=self._names(species=sorted(table)),
        )  # fmt: skip

    def essence_map(self) -> EssenceMap:
        from livingworld.engine.spirit import spirit_field

        w = self._world_for_names()
        spirit = spirit_field(w)
        cells = [
            EssenceCell(province=p.id, spirit=spirit[p.id], wild=dict(sorted(p.wild.items())))
            for p in w.provinces
        ]
        return EssenceMap(
            world_id=w.config.world_id, turn=self._now(), cells=cells,
            names=self._names(species=sorted(species_table())),
        )  # fmt: skip

    # ---- houses ----------------------------------------------------------------------------

    def house(self, id: int) -> HouseView | None:
        w = self._world_for_names()
        ps = w.people
        if not 0 <= id < len(ps.houses):
            return None
        h = ps.houses[id]
        titles = sorted({t for m in h.members for t in ps.characters[m].titles})
        chars = [h.founder] + ([h.head] if h.head is not None else [])
        names = self._names(
            chars, [id, *([h.parent_house] if h.parent_house is not None else []), *h.offshoots],
            titles, [], [h.seat] if h.seat is not None else [],
        )  # fmt: skip
        return HouseView(
            id=h.id, name=h.name, founder=h.founder, parent_house=h.parent_house, seat=h.seat,
            origin=h.origin, founded_turn=h.founded_turn, founding_event=h.founding_event,
            head=h.head, living_members=len(h.members), total_members=h.total_members,
            extinct_turn=h.extinct_turn, offshoots=list(h.offshoots), titles=titles, names=names,
        )  # fmt: skip

    def houses(self, *, alive: bool | None = None) -> list[HouseView]:
        ps = self._world_for_names().people
        out = []
        for h in ps.houses:
            if alive is not None and (h.extinct_turn is None) != alive:
                continue
            v = self.house(h.id)
            if v is not None:
                out.append(v)
        return out

    def house_members(self, id: int, *, living: bool = True) -> list[CharacterBrief]:
        ps = self._world_for_names().people
        if not 0 <= id < len(ps.houses):
            return []
        if living:
            ids = list(ps.houses[id].members)
        else:
            ids = [c.id for c in ps.characters if c.house == id]
        return [self._brief(i) for i in ids]

    # ---- titles ----------------------------------------------------------------------------

    def title(self, id: int) -> TitleView | None:
        w = self._world_for_names()
        ps = w.people
        if not 0 <= id < len(ps.titles):
            return None
        t = ps.titles[id]
        holder = None if t.holder is None else ps.characters[t.holder]
        refs = [x for x in (t.liege, t.de_jure_liege) if x is not None]
        chars = ([holder.id] if holder else []) + list(t.claimants)
        if holder is not None and holder.regent is not None:
            chars.append(holder.regent)
        hh = [holder.house] if holder is not None and holder.house is not None else []
        prov = [t.province] if t.province is not None else []
        names = self._names(chars, hh, [id, *refs], [], prov)
        return TitleView(
            id=t.id, tier=TIERS[t.tier], name=t.name, province=t.province, holder=t.holder,
            holder_since_turn=t.holder_since, liege=t.liege, de_jure_liege=t.de_jure_liege,
            realm=ps.realm_of(t.id), law=t.law,
            regent=None if holder is None else holder.regent, claimants=sorted(t.claimants),
            names=names,
        )  # fmt: skip

    def titles(self) -> list[TitleView]:
        ps = self._world_for_names().people
        return [v for t in ps.titles if (v := self.title(t.id)) is not None]

    # ---- family ----------------------------------------------------------------------------

    def family(self, id: int, up: int = 2, down: int = 3) -> FamilyTree | None:
        w = self._world_for_names()
        ps = w.people
        if not 0 <= id < len(ps.characters):
            return None
        chars = ps.characters
        include: set[int] = {id}
        truncated = False
        frontier = [id]
        for _ in range(up):  # ancestors, and their other children (the focus's kin)
            nxt = []
            for x in frontier:
                for p in kin.parents(ps, chars[x]):
                    if p not in include:
                        include.add(p)
                        nxt.append(p)
            frontier = nxt
        # descendants of the focus and of every included ancestor line
        roots = sorted(include)
        for root in roots:
            levels = down + (_depth_to(ps, id, root) if root != id else 0)
            frontier = [root]
            for _ in range(levels):
                nxt = []
                for x in frontier:
                    for k in chars[x].children:
                        if k not in include:
                            include.add(k)
                            nxt.append(k)
                frontier = nxt
            if any(chars[x].children for x in frontier):
                truncated = True
        if up > 0 and any(kin.parents(ps, chars[x]) for x in include if _is_top(ps, id, x, up)):
            truncated = True
        for x in sorted(include):  # spouses ride along
            s = chars[x].spouse
            if s is not None:
                include.add(s)
        if len(include) > MAX_FAMILY:
            keep = sorted(
                include, key=lambda i: (abs(chars[i].birth_turn - chars[id].birth_turn), i)
            )
            include = set(keep[:MAX_FAMILY]) | {id}
            truncated = True
        members = [self._brief(i) for i in sorted(include)]
        houses = {m.house for m in members if m.house is not None}
        pts = [m.primary_title for m in members if m.primary_title is not None]
        names = self._names(sorted(include), sorted(houses), pts)
        return FamilyTree(
            world_id=w.config.world_id, focus=id, house=chars[id].house, truncated=truncated,
            members=members, names=names,
        )  # fmt: skip

    # ---- chronicle -------------------------------------------------------------------------

    def chronicle(
        self, house: int, after_id: int = 0, limit: int = 200, *, truth: bool = False
    ) -> ChroniclePage | None:
        w = self._world_for_names()
        if not 0 <= house < len(w.people.houses):
            return None
        limit = max(1, min(int(limit), 1000))
        lines: list[ChronicleLine] = []
        vocab = w.config.vocabulary
        nxt: int | None = None
        cursor = after_id
        while True:
            page = self._store.page(
                cursor, limit - len(lines), actor=EntityRef(kind="house", id=house),
                exclude_types=CHRONICLE_EXCLUDED, public_only=not truth,
            )  # fmt: skip
            for r in page.events:
                lines.append(
                    ChronicleLine(event_id=r.id, turn=r.turn, date=r.date,
                                  text=render_summary(r, self._name, vocab))  # type: ignore[attr-defined]
                )  # fmt: skip
            nxt = page.next_after_id
            if nxt is None or len(lines) >= limit:
                break
            cursor = nxt
        return ChroniclePage(
            world_id=w.config.world_id, house=house, lines=lines, next_after_id=nxt
        )


def _depth_to(ps, focus: int, ancestor: int) -> int:  # type: ignore[no-untyped-def]
    d, frontier = 0, {focus}
    while frontier and ancestor not in frontier and d < 12:
        frontier = {p for x in frontier for p in kin.parents(ps, ps.characters[x])}
        d += 1
    return d


def _is_top(ps, focus: int, x: int, up: int) -> bool:  # type: ignore[no-untyped-def]
    return _depth_to(ps, focus, x) >= up
