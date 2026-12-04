"""Politics state: loans, wars and armies (Step 3a, 3b). Only reducers change it.

Everything is an append-only list indexed by id; derived indexes (``active_wars``,
``active_armies``, ``loans_by_char``) are rebuilt on load and never hashed. A *party* is a Crown
title id; a side of a war is a list of Crown title ids.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Loan:
    id: int
    lender: int
    borrower: int
    principal: int
    rate_bp: int
    made_turn: int
    closed_turn: int | None = None
    outcome: str | None = None  # repaid | defaulted | forgiven

    def to_list(self) -> list[Any]:
        return [self.id, self.lender, self.borrower, self.principal, self.rate_bp,
                self.made_turn, self.closed_turn, self.outcome]  # fmt: skip

    @classmethod
    def from_list(cls, v: list[Any]) -> Loan:
        return cls(*v)


@dataclass(slots=True)
class War:
    id: int
    name: str
    kind: str
    pretext: str
    attackers: list[int]
    defenders: list[int]
    goal: list[int]
    started_turn: int
    claimant: int | None = None
    ended_turn: int | None = None
    outcome: str | None = None
    score: int = 0  # -100..100, attackers' view
    battles: int = 0
    losses: list[int] = field(default_factory=lambda: [0, 0])  # soldiers lost [att, def]
    raised: list[int] = field(default_factory=lambda: [0, 0])  # soldiers raised [att, def]
    ceded: list[int] = field(default_factory=list)
    tribute: int = 0

    def to_list(self) -> list[Any]:
        return [self.id, self.name, self.kind, self.pretext, self.attackers, self.defenders,
                self.goal, self.started_turn, self.claimant, self.ended_turn, self.outcome,
                self.score, self.battles, self.losses, self.raised, self.ceded,
                self.tribute]  # fmt: skip

    @classmethod
    def from_list(cls, v: list[Any]) -> War:
        return cls(
            id=v[0], name=v[1], kind=v[2], pretext=v[3], attackers=list(v[4]),
            defenders=list(v[5]), goal=list(v[6]), started_turn=v[7], claimant=v[8],
            ended_turn=v[9], outcome=v[10], score=v[11], battles=v[12], losses=list(v[13]),
            raised=list(v[14]), ceded=list(v[15]), tribute=v[16],
        )  # fmt: skip

    def side_of(self, title: int) -> int | None:
        if title in self.attackers:
            return 0
        if title in self.defenders:
            return 1
        return None


@dataclass(slots=True)
class Army:
    id: int
    war: int
    party: int  # Crown title id that raised it
    owner: int  # ruler character
    commander: int | None
    strength: int
    initial: int
    morale: float
    location: int  # last settled province
    raised_turn: int
    home: int = 0  # muster province; survivors go home at disbanding
    route: list[list[int]] = field(default_factory=list)  # [[province, arrive_turn], ...]
    purpose: str = ""
    siege_province: int | None = None
    siege_ends: int | None = None
    ended_turn: int | None = None

    @property
    def active(self) -> bool:
        return self.ended_turn is None

    def position(self, turn: int) -> int:
        """Where the army is at ``turn`` (derived from its route; no per-month events)."""
        at = self.location
        for pid, arrive in self.route:
            if arrive <= turn:
                at = pid
            else:
                break
        return at

    def to_list(self) -> list[Any]:
        return [self.id, self.war, self.party, self.owner, self.commander, self.strength,
                self.initial, self.morale, self.location, self.raised_turn, self.home, self.route,
                self.purpose, self.siege_province, self.siege_ends,
                self.ended_turn]  # fmt: skip

    @classmethod
    def from_list(cls, v: list[Any]) -> Army:
        return cls(
            id=v[0], war=v[1], party=v[2], owner=v[3], commander=v[4], strength=v[5],
            initial=v[6], morale=v[7], location=v[8], raised_turn=v[9], home=v[10],
            route=[list(x) for x in v[11]], purpose=v[12], siege_province=v[13],
            siege_ends=v[14], ended_turn=v[15],
        )  # fmt: skip


@dataclass
class PoliticsState:
    loans: list[Loan] = field(default_factory=list)
    wars: list[War] = field(default_factory=list)
    armies: list[Army] = field(default_factory=list)
    # indexes (rebuilt on load; never hashed)
    active_wars: list[int] = field(default_factory=list)  # ascending
    active_armies: list[int] = field(default_factory=list)  # ascending
    open_loans: list[int] = field(default_factory=list)  # ascending

    def to_dict(self) -> dict[str, Any]:
        return {
            "loans": [x.to_list() for x in self.loans],
            "wars": [x.to_list() for x in self.wars],
            "armies": [x.to_list() for x in self.armies],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PoliticsState:
        ps = cls(
            loans=[Loan.from_list(v) for v in data.get("loans", [])],
            wars=[War.from_list(v) for v in data.get("wars", [])],
            armies=[Army.from_list(v) for v in data.get("armies", [])],
        )
        ps.rebuild_indexes()
        return ps

    def rebuild_indexes(self) -> None:
        self.active_wars = [w.id for w in self.wars if w.ended_turn is None]
        self.active_armies = [a.id for a in self.armies if a.ended_turn is None]
        self.open_loans = [ln.id for ln in self.loans if ln.closed_turn is None]

    def wars_of(self, title: int) -> list[War]:
        return [self.wars[i] for i in self.active_wars if self.wars[i].side_of(title) is not None]
