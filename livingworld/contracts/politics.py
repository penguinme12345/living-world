"""Politics contracts (Step 3a economy, 3b war): wars, armies, loans, economy history and story
beats. Additive; schema_version stays ``PEOPLE_SCHEMA_VERSION`` (1). Stdlib only.

Conventions: a *party* is a Crown title id; a side of a war is a list of Crown title ids (all the
Crowns one ruler holds). ``score`` is engine-authoritative, -100..100 from the attackers' side.
``names`` maps ``"kind:id"`` (``war:3``, ``army:7``, ``loan:2`` ...) to display names.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Final

from livingworld.contracts.events import GameDate
from livingworld.contracts.people import PEOPLE_SCHEMA_VERSION, _Record

POLITICS_SNAPSHOT_SCHEMA: Final = "livingworld.politics_snapshot"
ECONOMY_VIEW_SCHEMA: Final = "livingworld.economy_view"
STORY_BEATS_SCHEMA: Final = "livingworld.story_beats"
MAX_ARMIES_IN_SNAPSHOT: Final = 200


@dataclass(frozen=True, slots=True, kw_only=True)
class WarView(_Record):
    id: int
    name: str  # engine-generated at declaration
    kind: str  # conquest | claim | debt | opportunism (open; 3d adds revolt ...)
    pretext: str  # claim | debt | none (open)
    attackers: list[int]  # Crown title ids on the attacking side
    defenders: list[int]
    attacker_realms: list[int]  # realm ids of those Crowns
    defender_realms: list[int]
    attacker_leader: int | None  # character ids (None if the title has no holder)
    defender_leader: int | None
    goal: list[int]  # province ids the attackers want
    started_turn: int
    ended_turn: int | None
    outcome: str | None  # attacker_victory | defender_victory | white_peace | exhaustion
    score: int  # -100..100, attackers' view
    weariness: list[float]  # [attackers, defenders], 0..1
    occupied: list[int]  # provinces currently occupied
    battles: int
    armies: list[int]  # ids of this war's armies that still exist
    joined: list[int] = field(default_factory=list)  # Crown titles that joined by call (3c)
    ceded: list[int] = field(default_factory=list)  # provinces that changed hands at peace
    tribute: int = 0  # gold paid at peace (negative = attackers paid)
    prisoners: list[int] = field(default_factory=list)  # characters held prisoner by the war
    names: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True, kw_only=True)
class ArmyView(_Record):
    id: int
    war: int
    party: int  # Crown title id that raised it
    realm: int | None  # realm id of that Crown
    owner: int | None  # ruler character
    commander: int | None
    strength: int
    initial_strength: int
    morale: float  # 0..1
    province: int  # last settled province
    dest: int | None  # destination of the current march
    path: list[int]  # remaining provinces of the march
    progress: float  # 0..1 of the current hop (for interpolation)
    state: str  # idle | marching | besieging | disbanded
    siege_province: int | None = None
    ended_turn: int | None = None
    names: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True, kw_only=True)
class LoanView(_Record):
    id: int
    lender: int  # character ids
    borrower: int
    principal: int
    rate_bp: int  # basis points a year
    made_turn: int
    closed_turn: int | None
    outcome: str | None  # repaid | defaulted | forgiven


@dataclass(frozen=True, slots=True, kw_only=True)
class AllianceView(_Record):
    """A pact between two Crowns (Step 3c), keyed to Crown title ids, with the marriages that
    bind it (``links`` = [[spouse, spouse], ...])."""

    id: int
    a: int  # Crown title ids
    b: int
    realm_a: int | None
    realm_b: int | None
    kind: str  # marriage
    formed_turn: int
    ended_turn: int | None
    end_reason: str | None  # death | conflict | war_between | betrayal | expired
    links: list[list[int]] = field(default_factory=list)


@dataclass(frozen=True, slots=True, kw_only=True)
class FactionView(_Record):
    """Vassals pressing a Crown (Step 3d). Truth view."""

    id: int
    kind: str  # independence | claimant
    target: int  # Crown (or March) title id
    leader: int
    members: list[int]  # character ids, leader included
    claimant: int | None
    strength: float  # members' strength relative to the target's, 0..2
    formed_turn: int
    ended_turn: int | None
    outcome: str | None  # independence | usurped | crushed | conceded | stale | leader_died
    war: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CrisisView(_Record):
    id: int
    title: int
    incumbent: int
    claimant: int
    reason: str  # passed_over | partition | minor_heir
    began_turn: int
    ended_turn: int | None
    outcome: str | None  # usurped | endured | conceded | claimant_died
    faction: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class UprisingView(_Record):
    id: int
    province: int
    strength: int
    began_turn: int
    ends_turn: int
    outcome: str | None  # crushed | succeeded


@dataclass(frozen=True, slots=True, kw_only=True)
class SchemeView(_Record):
    """TRUTH view for debug viewers (Step 3e); belief-filtered views come in Step 5."""

    id: int
    kind: str  # murder | fabricate_claim | sway | blackmail
    schemer: int
    target: int
    accomplices: list[int]
    started_turn: int
    ends_turn: int
    outcome: str | None  # succeeded | failed | discovered
    discovered_turn: int | None = None
    truth: bool = True


@dataclass(frozen=True, slots=True, kw_only=True)
class SecretView(_Record):
    """TRUTH view: who knows what (``known_by`` is the live index; the log has the history)."""

    id: int
    kind: str  # scheme | murder | blackmail
    event_id: int
    subject: int  # character the secret is about
    known_by: list[int]
    created_turn: int
    exposed_turn: int | None
    truth: bool = True


@dataclass(frozen=True, slots=True, kw_only=True)
class PoliticsSnapshot(_Record):
    SCHEMA: ClassVar[str | None] = POLITICS_SNAPSHOT_SCHEMA

    world_id: str
    turn: int
    wars: list[WarView] = field(default_factory=list)  # active, plus ended in the last 20 years
    armies: list[ArmyView] = field(default_factory=list)  # active, at most 200
    loans: list[LoanView] = field(default_factory=list)  # open loans
    alliances: list[AllianceView] = field(default_factory=list)  # active, plus recently ended
    factions: list[FactionView] = field(default_factory=list)  # active, plus recently ended
    crises: list[CrisisView] = field(default_factory=list)
    uprisings: list[UprisingView] = field(default_factory=list)
    schemes: list[SchemeView] = field(default_factory=list)  # truth view, debug only
    secrets: list[SecretView] = field(default_factory=list)  # truth view, debug only
    names: dict[str, str] = field(default_factory=dict)
    schema: str = POLITICS_SNAPSHOT_SCHEMA
    schema_version: int = PEOPLE_SCHEMA_VERSION


@dataclass(frozen=True, slots=True, kw_only=True)
class EconomyPoint(_Record):
    year: int
    treasury: int
    income: int
    debt: int
    provinces: int
    manpower: int


@dataclass(frozen=True, slots=True, kw_only=True)
class EconomyView(_Record):
    """One realm's money. Yearly history comes from the ``realm.year_tallied`` events."""

    SCHEMA: ClassVar[str | None] = ECONOMY_VIEW_SCHEMA

    world_id: str
    realm: int
    ruler: int | None
    treasury: int
    income: int  # yearly estimate
    army_upkeep: int  # yearly
    debt: int
    interest: int  # yearly
    history: list[EconomyPoint] = field(default_factory=list)
    creditors: list[LoanView] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    schema: str = ECONOMY_VIEW_SCHEMA
    schema_version: int = PEOPLE_SCHEMA_VERSION


@dataclass(frozen=True, slots=True, kw_only=True)
class SubjectRef(_Record):
    kind: str
    id: int


@dataclass(frozen=True, slots=True, kw_only=True)
class StoryBeat(_Record):
    """A story beat found by a pure function over the log (``api.story_beats``); never an event."""

    beat: str  # betrayal | usurpation | assassination | dynasty_extinction | comeback | ...
    turn: int
    date: GameDate
    subjects: list[SubjectRef]
    cause_events: list[int]
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class StoryBeatPage(_Record):
    SCHEMA: ClassVar[str | None] = STORY_BEATS_SCHEMA

    world_id: str
    beats: list[StoryBeat] = field(default_factory=list)
    schema: str = STORY_BEATS_SCHEMA
    schema_version: int = PEOPLE_SCHEMA_VERSION
