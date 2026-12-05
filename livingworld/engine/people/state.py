"""People state: characters, houses and titles. Only reducers (``people/reducers.py``) change it.

Rules that keep replay and the PYTHONHASHSEED gate honest:

* everything is indexed by id in lists; sets are used only as membership indexes and are always
  iterated through ``sorted()``;
* the *persisted* fields are the only ones hashed (``to_dict``); indexes (``living``, ``ill``,
  ``wards``, ``Character.titles``, ``House.members``) are rebuilt on load (``rebuild_indexes``).

"Living" means alive and in court. A character who left court is no longer simulated.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Any

from livingworld.contracts import APTITUDES

TIERS = ("hold", "march", "crown")
HOLD, MARCH, CROWN = 0, 1, 2
TURNS_PER_YEAR = 12


@dataclass(slots=True)
class Character:
    # static (fixed at creation)
    id: int
    name: str
    sex: str
    birth_turn: int
    culture: str
    father: int | None
    mother: int | None
    species: str
    essence: float
    aptitudes: tuple[int, ...]
    traits: tuple[str, ...]
    base_fertility: float
    origin: str
    # dynamic
    house: int | None = None
    health: int = 80
    illness: list[Any] | None = None  # [name, severity, ends_turn, fatal]
    spouse: int | None = None
    former_spouses: list[int] = field(default_factory=list)
    children: list[int] = field(default_factory=list)
    death_turn: int | None = None
    death_cause: str | None = None
    claims: list[int] = field(default_factory=list)
    opinions: list[list[Any]] = field(default_factory=list)  # [toward,value,reason,turn,half,ev]
    in_court: bool = True
    regent: int | None = None  # the character governing for this (minor) title holder
    evolution_stage: int = 0
    supernatural_traits: list[str] = field(default_factory=list)
    skills: list[dict[str, Any]] = field(default_factory=list)
    # index (rebuilt on load): titles held, unordered; always sort before use
    titles: list[int] = field(default_factory=list)
    appeared_event: int = 0  # event that created this character (saved and hashed)
    gold: int = 0  # treasury; negative = debt (Step 3a)
    income: int = 0  # yearly receipts (tax plus tribute) seen at the last settlement
    captor: int | None = None  # character holding this one prisoner (Step 3b)
    essence_now: float = 0.0  # spiritual energy held now, 0..essence (Step 4)

    @property
    def alive(self) -> bool:
        return self.death_turn is None

    @property
    def living(self) -> bool:
        return self.death_turn is None and self.in_court

    def age(self, turn: int) -> int:
        return (turn - self.birth_turn) // TURNS_PER_YEAR

    def to_list(self) -> list[Any]:
        return [
            self.id, self.name, self.sex, self.birth_turn, self.culture, self.father, self.mother,
            self.species, self.essence, list(self.aptitudes), list(self.traits),
            self.base_fertility, self.origin, self.house, self.health, self.illness, self.spouse,
            self.former_spouses, self.children, self.death_turn, self.death_cause, self.claims,
            self.opinions, self.in_court, self.regent, self.evolution_stage,
            self.supernatural_traits, self.skills, self.appeared_event, self.gold, self.income,
            self.captor, self.essence_now,
        ]  # fmt: skip

    @classmethod
    def from_list(cls, v: list[Any]) -> Character:
        return cls(
            id=v[0], name=v[1], sex=v[2], birth_turn=v[3], culture=v[4], father=v[5], mother=v[6],
            species=v[7], essence=v[8], aptitudes=tuple(v[9]), traits=tuple(v[10]),
            base_fertility=v[11], origin=v[12], house=v[13], health=v[14], illness=v[15],
            spouse=v[16], former_spouses=list(v[17]), children=list(v[18]), death_turn=v[19],
            death_cause=v[20], claims=list(v[21]), opinions=[list(o) for o in v[22]],
            in_court=v[23], regent=v[24], evolution_stage=v[25],
            supernatural_traits=list(v[26]), skills=list(v[27]), appeared_event=v[28],
            gold=v[29] if len(v) > 29 else 0, income=v[30] if len(v) > 30 else 0,
            captor=v[31] if len(v) > 31 else None,
            essence_now=v[32] if len(v) > 32 else 0.0,
        )  # fmt: skip


@dataclass(slots=True)
class House:
    id: int
    name: str
    founder: int
    parent_house: int | None
    seat: int | None
    origin: str  # genesis | offshoot | raised
    founded_turn: int
    founding_event: int
    head: int | None = None
    extinct_turn: int | None = None
    total_members: int = 0
    offshoots: list[int] = field(default_factory=list)
    members: list[int] = field(default_factory=list)  # living in-court ids, ascending (index)

    def to_list(self) -> list[Any]:
        return [
            self.id, self.name, self.founder, self.parent_house, self.seat, self.origin,
            self.founded_turn, self.founding_event, self.head, self.extinct_turn,
            self.total_members, self.offshoots,
        ]  # fmt: skip

    @classmethod
    def from_list(cls, v: list[Any]) -> House:
        return cls(
            id=v[0], name=v[1], founder=v[2], parent_house=v[3], seat=v[4], origin=v[5],
            founded_turn=v[6], founding_event=v[7], head=v[8], extinct_turn=v[9],
            total_members=v[10], offshoots=list(v[11]),
        )  # fmt: skip


@dataclass(slots=True)
class Title:
    id: int
    tier: int  # 0 hold, 1 march, 2 crown
    name: str
    province: int | None
    de_jure_liege: int | None
    law: str  # eldest | partition
    liege: int | None = None  # de facto liege title
    holder: int | None = None
    holder_since: int | None = None
    realm: int | None = None  # crown only: the realm id founded with it
    holds: list[int] = field(default_factory=list)  # march/crown: de jure holds (static)
    claimants: list[int] = field(default_factory=list)

    def to_list(self) -> list[Any]:
        return [
            self.id, self.tier, self.name, self.province, self.de_jure_liege, self.law,
            self.liege, self.holder, self.holder_since, self.realm, self.holds,
            sorted(self.claimants),
        ]  # fmt: skip

    @classmethod
    def from_list(cls, v: list[Any]) -> Title:
        return cls(
            id=v[0], tier=v[1], name=v[2], province=v[3], de_jure_liege=v[4], law=v[5],
            liege=v[6], holder=v[7], holder_since=v[8], realm=v[9], holds=list(v[10]),
            claimants=list(v[11]),
        )  # fmt: skip


@dataclass
class PeopleState:
    characters: list[Character] = field(default_factory=list)
    houses: list[House] = field(default_factory=list)
    titles: list[Title] = field(default_factory=list)
    # indexes (never hashed; rebuilt on load)
    living: list[int] = field(default_factory=list)  # ascending
    ill: set[int] = field(default_factory=set)
    wards: set[int] = field(default_factory=set)
    house_names: set[str] = field(default_factory=set)
    # houses that may have just lost their last member this turn: hid -> (last, how, cause)
    pending_extinct: dict[int, tuple[int, str, int | None, int | None]] = field(
        default_factory=dict
    )
    name_styles: dict[str, Any] = field(default_factory=dict)  # cache, per culture

    # ---- hashing / saving ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "characters": [c.to_list() for c in self.characters],
            "houses": [h.to_list() for h in self.houses],
            "titles": [t.to_list() for t in self.titles],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PeopleState:
        ps = cls(
            characters=[Character.from_list(v) for v in data["characters"]],
            houses=[House.from_list(v) for v in data["houses"]],
            titles=[Title.from_list(v) for v in data["titles"]],
        )
        ps.rebuild_indexes()
        return ps

    def rebuild_indexes(self) -> None:
        self.living = []
        self.ill = set()
        self.wards = set()
        for h in self.houses:
            h.members = []
        for c in self.characters:
            c.titles = []
            if c.death_turn is None and c.in_court:
                self.living.append(c.id)
                if c.house is not None:
                    self.houses[c.house].members.append(c.id)
                if c.illness is not None:
                    self.ill.add(c.id)
            if c.regent is not None and c.death_turn is None:
                self.wards.add(c.id)
        for t in self.titles:
            if t.holder is not None:
                self.characters[t.holder].titles.append(t.id)
        self.house_names = {h.name.lower() for h in self.houses}

    # ---- index helpers used by reducers ---------------------------------------------------

    def add_living(self, cid: int) -> None:
        if not self.living or self.living[-1] < cid:
            self.living.append(cid)
        else:
            bisect.insort(self.living, cid)

    def drop_living(self, cid: int) -> None:
        i = bisect.bisect_left(self.living, cid)
        if i < len(self.living) and self.living[i] == cid:
            del self.living[i]

    # ---- reads -----------------------------------------------------------------------------

    def primary_title(self, c: Character) -> Title | None:
        best: Title | None = None
        for tid in c.titles:
            t = self.titles[tid]
            if best is None or (t.tier, -(t.holder_since or 0), -t.id) > (
                best.tier,
                -(best.holder_since or 0),
                -best.id,
            ):
                best = t
        return best

    def rank(self, c: Character) -> int:
        """0 = no title, 1..3 = hold, march, crown."""
        top = 0
        for tid in c.titles:
            top = max(top, self.titles[tid].tier + 1)
        return top

    def realm_of(self, title_id: int) -> int | None:
        """Realm id at the top of the liege chain of ``title_id`` (None if the chain breaks)."""
        seen = 0
        t = self.titles[title_id]
        while t.liege is not None:
            seen += 1
            if seen > 8:
                return None
            t = self.titles[t.liege]
        return t.realm

    def title_name(self, tid: int) -> str:
        return self.titles[tid].name


def display_name(ps: PeopleState, cid: int) -> str:
    c = ps.characters[cid]
    if c.house is None:
        return c.name
    return f"{c.name} {ps.houses[c.house].name}"


__all__ = [
    "APTITUDES",
    "CROWN",
    "HOLD",
    "MARCH",
    "TIERS",
    "Character",
    "House",
    "PeopleState",
    "Title",
    "display_name",
]
