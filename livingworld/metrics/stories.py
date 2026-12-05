"""Story beats: a pure function over the event log (Step 3; never events themselves).

``detect_beats`` reads records in id order and returns ``StoryBeat`` records with the ids of the
events that caused them. The api (``story_beats``), the viewer and the metrics use this one
function, so what the quality report counts is what a player is shown.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from livingworld.contracts import EventRecord, StoryBeat, SubjectRef

NameFn = Callable[[str, int], str | None]

BEAT_TYPES = (
    "conquest",
    "decisive_battle",
    "fortress_fell",
    "slain_in_battle",
    "bankruptcy",
    "dynasty_extinction",
    "long_war",
    "betrayal",
    "usurpation",
    "independence",
    "plot_exposed",
    "execution",
    "assassination",
    "uprising_won",
    "comeback",
    "great_realm_fall",
)
GREAT_REALM = 12  # provinces at its peak (a realm is about 10 at 20 realms on 200 provinces)
FALL_SHARE = 0.6  # a great realm that falls to this share of its peak
COMEBACK_MONTHS = 480  # a defeated realm that wins again within this time
DECISIVE_LOSS_SHARE = 0.5  # the loser lost at least this share of its men
LONG_WAR_MONTHS = 60


def _name(fn: NameFn, kind: str, id_: int | None) -> str:
    if id_ is None:
        return "someone"
    return fn(kind, id_) or f"{kind} {id_}"


def _actor(e: EventRecord, role: str) -> int | None:
    for a in e.actors:
        if a.role == role:
            return a.id
    return None


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


class BeatDetector:
    """Feed events oldest first; each ``feed`` returns the beat that event completes, if any.

    The detector keeps small running state (war names, realm sizes, last defeats), so a caller
    can feed the log once and later feed only new events: the result equals one batch run.
    """

    def __init__(self, name: NameFn) -> None:
        self.name = name
        self.wars: dict[int, tuple[str, str]] = {}  # war -> (name, kind)
        self.size: dict[int, int] = {}  # polity key (lowest realm id) -> provinces
        self.peak: dict[int, int] = {}
        self.defeated: dict[int, int] = {}  # realm -> turn of its last lost war
        self.tier: dict[int, str] = {}  # title -> tier
        self.held: dict[int, set[int]] = {}  # character -> titles held

    def _ruler(self, cid: int | None) -> bool:
        """Does ``cid`` hold a March or a Crown?"""
        return cid is not None and any(
            self.tier.get(t) in ("march", "crown") for t in self.held.get(cid, ())
        )

    def _track(self, e: EventRecord) -> list[tuple[str, list[SubjectRef], str]]:
        t, d, out = e.type, e.details, []
        if t == "war.declared":
            self.wars[int(d["war"])] = (str(d.get("name", "")), str(d.get("kind", "")))
        elif t == "title.created":
            self.tier[int(d["title"])] = str(d.get("tier", ""))
        elif t == "title.passed":
            ttl = int(d["title"])
            if d.get("from") is not None:
                self.held.get(int(d["from"]), set()).discard(ttl)
            if d.get("to") is not None:
                self.held.setdefault(int(d["to"]), set()).add(ttl)
        elif t == "realm.year_tallied":
            out += self._tally(d)
        elif t == "war.ended":
            atk, dfn = _actor(e, "attacker_realm"), _actor(e, "defender_realm")
            ceded = len(d.get("ceded") or [])
            outcome = d.get("outcome")
            if outcome in ("attacker_victory", "defender_victory") and atk and dfn:
                win, lose = (atk, dfn) if outcome == "attacker_victory" else (dfn, atk)
                prior = self.defeated.get(win)
                if prior is not None and e.turn - prior <= COMEBACK_MONTHS:
                    del self.defeated[win]
                    took = f" and took {_plural(ceded, 'province')}" if ceded else ""
                    out.append(
                        (
                            "comeback",
                            [SubjectRef(kind="realm", id=win), SubjectRef(kind="realm", id=lose)],
                            f"{_name(self.name, 'realm', win)} came back from defeat to beat "
                            f"{_name(self.name, 'realm', lose)}{took}.",
                        )
                    )
                self.defeated[lose] = e.turn
        return out

    def _tally(self, d: dict) -> list[tuple[str, list[SubjectRef], str]]:  # type: ignore[type-arg]
        """Yearly: a polity that was one of the great and has lost 40% of its peak has fallen."""
        out: list[tuple[str, list[SubjectRef], str]] = []
        now: dict[int, int] = {}
        for row in d.get("rulers", []):
            if row[1]:
                now[min(int(r) for r in row[1])] = int(row[2])
        for key in sorted(set(now) | set(self.size)):
            n = now.get(key, 0)
            peak = max(self.peak.get(key, 0), n)
            if peak >= GREAT_REALM and n <= peak * FALL_SHARE:
                out.append(
                    (
                        "great_realm_fall",
                        [SubjectRef(kind="realm", id=key)],
                        f"{_name(self.name, 'realm', key)} fell from {_plural(peak, 'province')} "
                        f"to {n}.",
                    )
                )
                peak = n
            self.peak[key] = peak
            if n:
                self.size[key] = n
            else:
                self.size.pop(key, None)
        return out

    # -- beats ---------------------------------------------------------------------------
    def feed(self, e: EventRecord) -> list[StoryBeat]:
        extra = self._track(e)
        out = [self._make(e, b) for b in extra]
        one = self._one(e)
        if one is not None:
            out.append(self._make(e, one))
        return out

    @staticmethod
    def _make(e: EventRecord, beat: tuple[str, list[SubjectRef], str]) -> StoryBeat:
        kind, subjects, text = beat
        secret = e.visibility == "secret"
        return StoryBeat(
            beat=kind, turn=e.turn, date=e.date, subjects=subjects,
            cause_events=[e.id], text=text, secret=secret,
        )  # fmt: skip

    def _one(self, e: EventRecord) -> tuple[str, list[SubjectRef], str] | None:
        name, t, d = self.name, e.type, e.details
        wars = {k: v[0] for k, v in self.wars.items()}
        beat: tuple[str, list[SubjectRef], str] | None = None
        if t == "war.ended" and d.get("ceded"):
            wid = int(d["war"])
            wname = wars.get(wid) or _name(name, "war", wid)
            n = len(d["ceded"])
            subj = [SubjectRef(kind="war", id=wid)] + [
                SubjectRef(kind="province", id=int(p)) for p in d["ceded"][:3]
            ]
            beat = ("conquest", subj, f"{wname} ended; {_plural(n, 'province')} changed hands.")
        elif t == "war.ended" and int(d.get("years", 0)) * 12 >= LONG_WAR_MONTHS:
            wid = int(d["war"])
            beat = (
                "long_war",
                [SubjectRef(kind="war", id=wid)],
                f"{wars.get(wid) or _name(name, 'war', wid)} dragged on for "
                f"{_plural(int(d['years']), 'year')}.",
            )
        elif t == "battle.fought":
            before = d.get("strengths_before") or [0, 0]
            losses = d.get("losses") or [0, 0]
            winner = d.get("winner")
            loser_i = 1 if winner == d.get("attacker_army") else 0
            if before[loser_i] and losses[loser_i] / before[loser_i] >= DECISIVE_LOSS_SHARE:
                pid = int(d["province"])
                subj = [
                    SubjectRef(kind="war", id=int(d["war"])),
                    SubjectRef(kind="province", id=pid),
                ]
                beat = (
                    "decisive_battle",
                    subj,
                    f"A decisive battle at {_name(name, 'province', pid)}.",
                )
        elif t == "siege.fell":
            pid = int(d["province"])
            beat = (
                "fortress_fell",
                [SubjectRef(kind="province", id=pid), SubjectRef(kind="war", id=int(d["war"]))],
                f"{_name(name, 'province', pid)} fell after a siege.",
            )
        elif t == "character.died" and d.get("cause") == "battle":
            cid = int(d["character"])
            if cid is not None:
                beat = (
                    "slain_in_battle",
                    [SubjectRef(kind="character", id=cid)],
                    f"{_name(name, 'character', cid)} was slain in battle.",
                )
        elif t == "treasury.bankrupted":
            cid = int(d["character"])
            beat = (
                "bankruptcy",
                [SubjectRef(kind="character", id=cid)],
                f"{_name(name, 'character', cid)} could not pay what was owed.",
            )
        elif t == "alliance.broken":
            br, vi = _actor(e, "breaker"), _actor(e, "victim")
            beat = (
                "betrayal",
                [SubjectRef(kind="title", id=x) for x in (br, vi) if x is not None],
                f"{_name(name, 'title', br)} broke faith with {_name(name, 'title', vi)}.",
            )
        elif t == "title.passed" and d.get("reason") in ("usurpation", "independence"):
            heir, ttl = int(d["to"]), int(d["title"])
            usurp = d["reason"] == "usurpation"
            beat = (
                "usurpation" if usurp else "independence",
                [SubjectRef(kind="character", id=heir), SubjectRef(kind="title", id=ttl)],
                f"{_name(name, 'character', heir)} seized {_name(name, 'title', ttl)}."
                if usurp
                else f"{_name(name, 'character', heir)} won freedom as ruler of "
                f"{_name(name, 'title', ttl)}.",
            )
        elif t == "scheme.discovered":
            sch, tgt = _actor(e, "schemer"), _actor(e, "target")
            beat = (
                "plot_exposed",
                [SubjectRef(kind="character", id=x) for x in (sch, tgt) if x is not None],
                f"{_name(name, 'character', tgt)} uncovered a plot by "
                f"{_name(name, 'character', sch)}.",
            )
        elif t == "character.died" and d.get("cause") == "execution":
            cid = int(d["character"])
            beat = (
                "execution",
                [SubjectRef(kind="character", id=cid)],
                f"{_name(name, 'character', cid)} was put to death.",
            )
        elif t == "scheme.succeeded" and d.get("kind") == "murder":
            cid, sch = _actor(e, "target"), _actor(e, "schemer")
            if not self._ruler(cid):
                return None  # only a ruler's murder is an assassination beat
            beat = (
                "assassination",
                [SubjectRef(kind="character", id=x) for x in (cid, sch) if x is not None],
                f"{_name(name, 'character', cid)} was murdered by {_name(name, 'character', sch)}.",
            )
        elif t == "uprising.succeeded":
            pid = int(d["province"])
            beat = (
                "uprising_won",
                [SubjectRef(kind="province", id=pid)],
                f"Peasants drove their lord out of {_name(name, 'province', pid)}.",
            )
        elif t == "house.extinct":
            hid = d.get("house")
            if hid is not None and d.get("how") == "died":
                beat = (
                    "dynasty_extinction",
                    [SubjectRef(kind="house", id=int(hid))],
                    f"{_name(name, 'house', int(hid))} died out.",
                )
        return beat


def detect_beats(
    events: Iterable[EventRecord], name: NameFn, *, after_turn: int = 0
) -> list[StoryBeat]:
    """Beats found in ``events`` (oldest first) that happened after ``after_turn``."""
    det = BeatDetector(name)
    out: list[StoryBeat] = []
    for e in events:
        out.extend(b for b in det.feed(e) if b.turn > after_turn)
    return out
