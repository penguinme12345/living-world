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
)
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


def detect_beats(
    events: Iterable[EventRecord], name: NameFn, *, after_turn: int = 0
) -> list[StoryBeat]:
    """Beats found in ``events`` (oldest first) that happened after ``after_turn``."""
    out: list[StoryBeat] = []
    wars: dict[int, str] = {}
    for e in events:
        t = e.type
        d = e.details
        if t == "war.declared":
            wars[int(d["war"])] = str(d.get("name", ""))
        if e.turn <= after_turn:
            continue
        beat: tuple[str, list[SubjectRef], str] | None = None
        if t == "war.ended" and d.get("ceded"):
            wid = int(d["war"])
            wname = wars.get(wid) or _name(name, "war", wid)
            n = len(d["ceded"])
            subj = [SubjectRef(kind="war", id=wid)] + [
                SubjectRef(kind="province", id=int(p)) for p in d["ceded"][:3]
            ]
            beat = ("conquest", subj, f"{wname} ended; {n} province(s) changed hands.")
        elif t == "war.ended" and int(d.get("years", 0)) * 12 >= LONG_WAR_MONTHS:
            wid = int(d["war"])
            beat = (
                "long_war",
                [SubjectRef(kind="war", id=wid)],
                f"{wars.get(wid) or _name(name, 'war', wid)} dragged on for {d['years']} years.",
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
        elif t == "house.extinct":
            hid = d.get("house")
            if hid is not None and d.get("how") == "died":
                beat = (
                    "dynasty_extinction",
                    [SubjectRef(kind="house", id=int(hid))],
                    f"{_name(name, 'house', int(hid))} died out.",
                )
        if beat is not None:
            kind, subjects, text = beat
            out.append(
                StoryBeat(beat=kind, turn=e.turn, date=e.date, subjects=subjects,
                          cause_events=[e.id], text=text)
            )  # fmt: skip
    return out
