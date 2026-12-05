"""The Knowledge accessor: how scripted decisions see the world.

Every decision in ``livingworld.minds`` reads the world through a :class:`Knowledge` object
(``knows`` / ``believes`` and the typed helpers built on them) and never touches world state.
Step 2 supplies :class:`TruthKnowledge`, which returns the truth; Step 5 swaps in a belief-based
implementation without touching the minds. The helpers all go through :meth:`Knowledge.believes`,
so an implementation that lies there lies everywhere (a test fakes one).

Mechanics (mortality, fertility, the succession law) read the truth directly instead: the
simulation decides what happens, minds decide what people want.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from livingworld.engine.people import kin
from livingworld.engine.people.species import can_interbreed, demography, get_species

if TYPE_CHECKING:
    from livingworld.engine.state import World


@dataclass(frozen=True)
class Fact:
    """A question about the world: ``kind`` of ``subject`` (and ``arg``)."""

    kind: str
    subject: int | None = None
    arg: int | str | None = None


@dataclass(frozen=True)
class Belief:
    value: Any
    confidence: float = 1.0
    source: str = "truth"


@dataclass(frozen=True)
class ProvinceInfo:
    """What an observer knows about a province (Step 3a)."""

    development: int
    unrest: float
    devastation: float
    buildings: tuple[str, ...]
    border: bool
    population: int
    manpower: int
    owner: int | None


@dataclass(frozen=True)
class WarInfo:
    """What an observer knows about a war (Step 3b). Sides are lists of Crown title ids."""

    id: int
    attackers: tuple[int, ...]
    defenders: tuple[int, ...]
    goal: tuple[int, ...]
    score: int  # -100..100, attackers' view
    weariness: tuple[float, float]
    months: int
    goal_held: int  # goal provinces currently occupied by the attackers
    ended: bool = False


@dataclass(frozen=True)
class ArmyInfo:
    id: int
    war: int
    side: int
    party: int
    strength: int
    position: int
    moving: bool
    besieging: bool
    commander: int | None


class Knowledge:
    """Base class: typed helpers over ``believes``. Subclasses implement ``believes``."""

    turn: int = 0

    def believes(self, fact: Fact) -> Belief | None:
        raise NotImplementedError

    def knows(self, fact: Fact) -> bool:
        b = self.believes(fact)
        return b is not None and bool(b.value)

    def _value(
        self, kind: str, subject: int | None = None, arg: Any = None, default: Any = None
    ) -> Any:
        b = self.believes(Fact(kind, subject, arg))
        return default if b is None else b.value

    # ---- helpers the minds use ---------------------------------------------------------------

    def alive(self, c: int) -> bool:
        return bool(self._value("alive", c, default=False))

    def age(self, c: int) -> int:
        return int(self._value("age", c, default=0))

    def is_adult(self, c: int) -> bool:
        return self.age(c) >= int(self._value("maturity", c, default=16))

    def sex(self, c: int) -> str:
        return str(self._value("sex", c, default="male"))

    def house(self, c: int) -> int | None:
        return self._value("house", c)

    def spouse(self, c: int) -> int | None:
        return self._value("spouse", c)

    def traits(self, c: int) -> tuple[str, ...]:
        return tuple(self._value("traits", c, default=()))

    def aptitude(self, c: int, name: str) -> int:
        return int(self._value("aptitude", c, name, default=0))

    def rank(self, c: int) -> int:
        """0 landless, 1 hold, 2 march, 3 crown."""
        return int(self._value("rank", c, default=0))

    def species(self, c: int) -> str:
        return str(self._value("species", c, default="human"))

    def culture(self, c: int) -> str:
        return str(self._value("culture", c, default=""))

    def realm(self, c: int) -> int | None:
        return self._value("realm", c)

    def can_wed(self, a: int, b: int) -> bool:
        return bool(self._value("can_wed", a, b, default=False))

    def close_kin(self, a: int, b: int) -> bool:
        return bool(self._value("close_kin", a, b, default=True))

    def max_age_gap(self, c: int) -> float:
        return float(self._value("age_gap", c, default=15.0))

    def opinion(self, a: int, b: int) -> int:
        return int(self._value("opinion", a, b, default=0))

    def children(self, c: int) -> tuple[int, ...]:
        return tuple(self._value("children", c, default=()))

    def siblings(self, c: int) -> tuple[int, ...]:
        return tuple(self._value("siblings", c, default=()))

    def holder(self, title: int) -> int | None:
        return self._value("holder", title)

    def landless(self, c: int) -> bool:
        return self.rank(c) == 0

    # ---- Step 3a: money ----------------------------------------------------------------------

    def gold(self, c: int) -> int:
        return int(self._value("gold", c, default=0))

    def income(self, c: int) -> int:
        return int(self._value("income", c, default=0))

    def debt(self, c: int) -> int:
        return int(self._value("debt", c, default=0))

    def holdings(self, c: int) -> tuple[int, ...]:
        """Provinces whose hold ``c`` holds directly."""
        return tuple(self._value("holdings", c, default=()))

    def province_info(self, pid: int) -> ProvinceInfo | None:
        return self._value("province", pid)

    # ---- Step 3b: war ------------------------------------------------------------------------

    def crowns(self, c: int) -> tuple[int, ...]:
        return tuple(self._value("crowns", c, default=()))

    def neighbour_titles(self, title: int) -> tuple[int, ...]:
        """Crown titles whose realms border the realm of ``title``."""
        return tuple(self._value("neighbour_titles", title, default=()))

    def strength(self, title: int) -> int:
        """Soldiers under arms plus men that could be levied, for a Crown's whole polity."""
        return int(self._value("strength", title, default=0))

    def province_count(self, title: int) -> int:
        return int(self._value("province_count", title, default=0))

    def wars_of(self, title: int) -> tuple[int, ...]:
        return tuple(self._value("wars_of", title, default=()))

    def last_war_end(self, title: int) -> int | None:
        return self._value("last_war_end", title)

    def last_opportunism(self, title: int) -> int | None:
        return self._value("last_opportunism", title)

    def pretexts(self, c: int, target_title: int) -> tuple[tuple[str, tuple[int, ...]], ...]:
        """Reasons ``c`` could give for attacking ``target_title``: ``(pretext, goal holds)``."""
        return tuple(self._value("pretexts", c, target_title, default=()))

    def war_info(self, war: int) -> WarInfo | None:
        return self._value("war", war)

    def army_info(self, army: int) -> ArmyInfo | None:
        return self._value("army", army)

    def enemy_holds(self, war: int, side: int) -> tuple[int, ...]:
        """Provinces held by the other side of ``war`` that ``side`` has not yet occupied."""
        return tuple(self._value("enemy_holds", war, side, default=()))

    def enemy_armies(self, war: int, side: int) -> tuple[tuple[int, int, int], ...]:
        """``(army, province, strength)`` of the other side's armies as ``side`` sees them."""
        return tuple(self._value("enemy_armies", war, side, default=()))

    def travel_time(self, a: int, b: int) -> int | None:
        return self._value("travel_time", a, b)

    def is_own_realm(self, title: int, realm: int) -> bool:
        """Is ``realm`` one of the realms of ``title``'s polity?"""
        return bool(self._value("own_realm", title, realm, default=False))

    def is_captive(self, c: int) -> bool:
        return bool(self._value("captive", c, default=False))

    def capable_commanders(self, title: int) -> tuple[int, ...]:
        """Living adult candidates to lead an army of ``title``'s polity (ruler first)."""
        return tuple(self._value("commanders", title, default=()))

    # ---- Step 3c-3e: alliances, instability, intrigue ----------------------------------------

    def crown_of(self, c: int) -> int | None:
        """The Crown title of ``c``'s realm (None for a landless wanderer)."""
        return self._value("crown_of", c)

    def allies(self, title: int) -> tuple[int, ...]:
        return tuple(self._value("allies", title, default=()))

    def is_allied(self, a: int, b: int) -> bool:
        return b in self.allies(a)

    def liege_of(self, c: int) -> int | None:
        """The character that holds ``c``'s liege title (None for a Crown holder)."""
        return self._value("liege_of", c)

    def holding_unrest(self, c: int) -> float:
        """Mean unrest of the provinces under ``c``'s titles."""
        return float(self._value("holding_unrest", c, default=0.0))

    def vassal_power(self, c: int) -> float:
        """The share of the realm's levies that ``c``'s lands could raise (0..1)."""
        return float(self._value("vassal_power", c, default=0.0))

    def liege_weakness(self, c: int) -> float:
        """0..1: how weak ``c``'s liege looks (a minor or captive ruler, debt, a losing war)."""
        return float(self._value("liege_weakness", c, default=0.0))

    def has_claim_on(self, c: int, title: int) -> bool:
        return bool(self._value("has_claim", c, title, default=False))

    def knows_secret_of(self, c: int, other: int) -> bool:
        """Does ``c`` hold a secret about ``other``?"""
        return bool(self._value("knows_secret", c, other, default=False))


POLITICS_KINDS = frozenset({
    "crown_of", "allies", "vassal_power", "liege_of", "holding_unrest", "liege_weakness",
    "has_claim", "knows_secret",
    "gold", "income", "debt", "holdings", "province", "crowns", "neighbour_titles", "strength",
    "province_count", "wars_of", "last_war_end", "last_opportunism", "pretexts", "war", "army",
    "enemy_holds", "enemy_armies", "travel_time", "captive", "commanders", "own_realm",
})  # fmt: skip


class TruthKnowledge(Knowledge):
    """Returns the truth about everything (Step 2). ``observer`` is who is asking."""

    def __init__(self, world: World, turn: int, observer: int | None = None) -> None:
        self._w = world
        self.turn = turn
        self.observer = observer

    def believes(self, fact: Fact) -> Belief | None:
        _w, ps = self._w, self._w.people
        k, s, a = fact.kind, fact.subject, fact.arg
        if k in POLITICS_KINDS:
            from livingworld.engine.politics.truth import politics_belief

            return politics_belief(_w, self.turn, k, s, a)
        if k == "holder":
            if s is None or not 0 <= s < len(ps.titles):
                return None
            return Belief(ps.titles[s].holder)
        if s is None or not 0 <= s < len(ps.characters):
            return None
        c = ps.characters[s]
        if k == "alive":
            return Belief(c.living)
        if k == "age":
            return Belief(c.age(self.turn))
        if k == "maturity":
            return Belief(get_species(c.species).maturity_age)
        if k == "sex":
            return Belief(c.sex)
        if k == "house":
            return Belief(c.house)
        if k == "spouse":
            return Belief(c.spouse)
        if k == "traits":
            return Belief(c.traits)
        if k == "aptitude":
            from livingworld.contracts import APTITUDES

            return Belief(c.aptitudes[APTITUDES.index(str(a))])
        if k == "rank":
            return Belief(ps.rank(c))
        if k == "species":
            return Belief(c.species)
        if k == "culture":
            return Belief(c.culture)
        if k == "realm":
            return Belief(self._realm(c))
        if k == "can_wed":
            o = ps.characters[int(a)]  # type: ignore[arg-type]
            return Belief(c.sex != o.sex and can_interbreed(c.species, o.species))
        if k == "close_kin":
            return Belief(kin.close_kin(ps, c.id, int(a)))  # type: ignore[arg-type]
        if k == "age_gap":
            return Belief(demography()["court"]["max_age_gap_years"] * get_species(c.species).scale)
        if k == "opinion":
            return Belief(self._opinion(c, int(a)))  # type: ignore[arg-type]
        if k == "children":
            return Belief(tuple(c.children))
        if k == "siblings":
            return Belief(tuple(kin.siblings(ps, c)))
        return None

    def _realm(self, c: Any) -> int | None:
        ps = self._w.people
        t = ps.primary_title(c)
        if t is not None:
            return ps.realm_of(t.id)
        if c.house is not None:
            seat = ps.houses[c.house].seat
            if seat is not None:
                return self._w.provinces[seat].owner
        return None

    def _opinion(self, c: Any, toward: int) -> int:
        total = 0.0
        for o in c.opinions:
            if o[0] == toward:
                years = (self.turn - o[3]) / 12.0
                total += o[1] * 0.5 ** (years / o[4])
        return round(total)
