"""Story arcs: related beats grouped into one running story (Step 3c). A pure function of the
event log: no state of its own, no randomness, and never an event.

An arc has a stable id (``"<kind>-<first event id>"``), a kind, a status, its subjects, its beats
(the first is the beginning, one is the turning point), an interest score and a title and summary
built from names. Arcs read the whole log, so they are the narrator's *truth view*: an arc whose
beats include a secret event (a hidden plot, a disguised murder) has ``secret`` set.

Kinds: ``feud`` (a rivalry, often ending in a death), ``revolt`` (a faction that rises and
revolts), ``betrayal`` (a broken pact and its revenge), ``war`` (a long war), ``rise`` (a climb
from a hold to a Crown), ``fall`` (a house losing everything), ``succession`` (a claimant's
bid for a title) and ``unlikely_heir`` (a claimant who won).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from livingworld.contracts import EventRecord, GameDate, StoryArc, StoryBeat, SubjectRef

NameFn = Callable[[str, int], str | None]

STALE_TURNS = 12 * 12  # an arc with no news for twelve years has ended
FEUD_KINDS_NOUN = {
    "murder": "plot to kill",
    "fabricate_claim": "forged claim",
    "sway": "scheme to win favour",
    "blackmail": "blackmail",
}
TIER_RANK = {"hold": 1, "march": 2, "crown": 3}
SELF_MADE = ("grant", "conquest", "usurpation", "independence", "vassal_elevated")
WEIGHTS = {
    "plot_hatched": 8, "plot_exposed": 24, "plot_failed": 4, "murdered": 55, "executed": 48,
    "forged_claim": 10, "faction_formed": 8, "faction_joined": 3, "ultimatum": 12,
    "revolt_war": 14, "freedom": 28, "bought_off": 8, "crushed": 10, "betrayal": 28,
    "betrayal_war": 14, "revenge": 32, "war_declared": 8, "ally_joined": 6, "battle": 7,
    "siege": 5, "peace": 8, "conquest": 14, "rise_hold": 6, "rise_march": 20, "rise_crown": 40,
    "bankruptcy": 10, "lost_land": 12, "dynasty_end": 35, "crisis_began": 10, "usurped": 38,
    "endured": 6, "uprising": 6,
}  # fmt: skip
KIND_BASE = {"feud": 10, "revolt": 2, "betrayal": 8, "war": 0, "rise": 8, "fall": 6,
             "succession": 0, "unlikely_heir": 14}  # fmt: skip


@dataclass
class _Arc:
    kind: str
    first_event: int
    beats: list[tuple[str, StoryBeat, bool]] = field(default_factory=list)  # (type, beat, secret)
    subjects: dict[tuple[str, int], None] = field(default_factory=dict)
    data: dict[str, object] = field(default_factory=dict)
    ended_turn: int | None = None
    started_date: GameDate | None = None

    @property
    def last_turn(self) -> int:
        return self.beats[-1][1].turn

    def add(self, e: EventRecord, kind: str, text: str, subjects: list[tuple[str, int]]) -> None:
        subj = [SubjectRef(kind=k, id=i) for k, i in subjects]
        self.beats.append((kind, StoryBeat(beat=kind, turn=e.turn, date=e.date, subjects=subj,
                                           cause_events=[e.id], text=text),
                           e.visibility != "public"))  # fmt: skip
        for key in subjects:
            self.subjects.setdefault(key, None)
        if self.started_date is None:
            self.started_date = e.date

    def end(self, turn: int) -> None:
        self.ended_turn = turn


class _Builder:
    def __init__(self, name: NameFn) -> None:
        self._name = name
        self.arcs: list[_Arc] = []
        self.feuds: dict[tuple[int, int], _Arc] = {}
        self.revolts: dict[int, _Arc] = {}
        self.wars: dict[int, _Arc] = {}
        self.betrayals: dict[tuple[int, int], _Arc] = {}
        self.crises: dict[int, _Arc] = {}
        self.rises: dict[int, _Arc] = {}
        self.falls: dict[int, _Arc] = {}
        self.tier: dict[int, str] = {}
        self.best: dict[int, int] = {}  # character -> best tier rank held
        self.exposed: dict[int, tuple[int, int]] = {}  # schemer -> (target, turn)
        self.war_arc_of: dict[int, _Arc] = {}
        self.broken_event: dict[int, _Arc] = {}  # alliance.broken event id -> arc
        self.holder_house: dict[int, int] = {}
        self.last_betrayal: list[tuple[int, int, int, _Arc]] = []  # turn, breaker, victim, arc

    # ---- names ---------------------------------------------------------------------------
    def n(self, kind: str, i: int | None) -> str:
        if i is None:
            return "someone"
        return self._name(kind, i) or f"{kind} {i}"

    def t(self, tid: int | None) -> str:
        """A title's name with its article: "the Crown of Khost"."""
        name = self.n("title", tid)
        return f"the {name}" if " of " in name else name

    def ruler(self, cid: int | None, tid: int | None) -> str:
        """ "Miswyn of Founmar": the ruler by first name and his Crown's place (or the Crown)."""
        if cid is None:
            return self.t(tid)
        place = self.n("title", tid).split(" of ", 1)[-1] if tid is not None else ""
        return f"{self.first(cid)} of {place}" if place else self.first(cid)

    def first(self, cid: int | None) -> str:
        return self.n("character", cid).split(" ")[0]

    def pron(self, cid: int | None, form: str) -> str:
        sex = self._name("sex", cid) if cid is not None else None
        table = {"female": ("she", "her", "her"), "male": ("he", "him", "his")}
        sub, obj, pos = table.get(sex or "", ("they", "them", "their"))
        return {"sub": sub, "obj": obj, "pos": pos}[form]

    def house_word(self, hid: int | None) -> str:
        full = self._name("house", hid) if hid is not None else None
        return (full or "").split(" ")[-1] or "Unknown"

    def new(self, kind: str, e: EventRecord) -> _Arc:
        a = _Arc(kind=kind, first_event=e.id)
        self.arcs.append(a)
        return a


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _actor(e: EventRecord, role: str) -> int | None:
    for a in e.actors:
        if a.role == role:
            return a.id
    return None


def _house_of(e: EventRecord, *roles: str) -> int | None:
    for r in roles:
        h = _actor(e, r)
        if h is not None:
            return h
    return None


class ArcBuilder:
    """Incremental arc detector: ``feed`` events oldest first, ask ``result(now_turn)`` any time.

    ``detect_arcs`` is this class run once over a whole log, so feeding in pieces gives the same
    arcs as one batch run.
    """

    def __init__(self, name: NameFn) -> None:
        self._b = _Builder(name)

    def feed(self, e: EventRecord) -> None:
        _feed(self._b, e)

    def result(self, now_turn: int) -> list[StoryArc]:
        b = self._b
        out = [x for x in (_finish(b, a, now_turn) for a in b.arcs) if x is not None]
        out.sort(key=lambda a: (-a.interest, -a.last_turn, a.id))
        return out


def detect_arcs(events: Iterable[EventRecord], name: NameFn, *, now_turn: int) -> list[StoryArc]:
    """Story arcs found in ``events`` (oldest first); ``now_turn`` decides running or ended.

    Result order: most interesting first, then newest, then id (a total order).
    """
    b = ArcBuilder(name)
    for e in events:
        b.feed(e)
    return b.result(now_turn)


# ---- event handlers ---------------------------------------------------------------------------


def _feed(b: _Builder, e: EventRecord) -> None:
    t, d = e.type, e.details
    if t == "title.created":
        b.tier[int(d["title"])] = str(d["tier"])
    elif t.startswith("scheme.") or t == "character.died" or t == "claim.gained":
        _feud(b, e)
    if t.startswith(("faction.", "crisis.")) or t in ("uprising.succeeded",):
        _instability(b, e)
    if t == "alliance.broken":
        _betrayal(b, e)
    if t in ("war.declared", "war.ended", "battle.fought", "siege.fell", "war.joined"):
        _war(b, e)
    if t == "title.passed":
        _titles(b, e)
    if t == "treasury.bankrupted" or t == "house.extinct":
        _fall(b, e)


def _feud_key(a: int, c: int) -> tuple[int, int]:
    return (a, c) if a < c else (c, a)


def _feud(b: _Builder, e: EventRecord) -> None:
    t, d = e.type, e.details
    if t == "scheme.started":
        sch, tgt = _actor(e, "schemer"), _actor(e, "target")
        if sch is None or tgt is None or d["kind"] not in ("murder", "fabricate_claim"):
            return
        arc = b.feuds.get(_feud_key(sch, tgt))
        if arc is None or arc.ended_turn is not None:
            arc = b.new("feud", e)
            b.feuds[_feud_key(sch, tgt)] = arc
            arc.data.update(schemer=sch, target=tgt)
        noun = FEUD_KINDS_NOUN[str(d["kind"])]
        arc.add(e, "plot_hatched", f"{b.first(sch)} began a {noun} against {b.first(tgt)}.",
                [("character", sch), ("character", tgt)])  # fmt: skip
        arc.data["kind"] = d["kind"]
    elif t in ("scheme.discovered", "scheme.failed", "scheme.succeeded"):
        sch, tgt = _actor(e, "schemer"), _actor(e, "target")
        if sch is None or tgt is None:
            return
        arc = b.feuds.get(_feud_key(sch, tgt))
        if arc is None or arc.ended_turn is not None:
            if t != "scheme.discovered" or d["kind"] not in ("murder", "fabricate_claim"):
                return
            arc = b.new("feud", e)
            b.feuds[_feud_key(sch, tgt)] = arc
            arc.data.update(schemer=sch, target=tgt, kind=d["kind"])
        subj = [("character", sch), ("character", tgt)]
        if t == "scheme.discovered":
            arc.add(e, "plot_exposed",
                    f"{b.first(tgt)} uncovered {b.first(sch)}'s plot.", subj)  # fmt: skip
            b.exposed[sch] = (tgt, e.turn)
            arc.data["exposed"] = True
        elif t == "scheme.failed":
            arc.add(e, "plot_failed", f"{b.first(sch)}'s plot against {b.first(tgt)} failed.", subj)
            if d.get("reason") in ("schemer_died", "target_dead"):
                arc.end(e.turn)
        elif d["kind"] == "murder":
            arc.add(e, "murdered",
                    f"{b.first(tgt)} died, and it was murder by {b.first(sch)}.", subj)  # fmt: skip
            arc.data["outcome"] = "murdered"
            arc.end(e.turn)
        elif d["kind"] == "fabricate_claim":
            arc.add(e, "forged_claim", f"{b.first(sch)} forged a claim against {b.first(tgt)}.",
                    subj)  # fmt: skip
    elif t == "character.died":
        cid = int(d["character"])
        cause = d.get("cause")
        if cause == "execution":
            for (x, y), arc in list(b.feuds.items()):
                if cid in (x, y) and arc.ended_turn is None and arc.data.get("exposed"):
                    arc.add(e, "executed", f"{b.first(cid)} was put to death.",
                            [("character", cid)])  # fmt: skip
                    arc.data["outcome"] = "executed"
                    arc.data["victim"] = cid
                    arc.end(e.turn)
        else:
            for (x, y), arc in list(b.feuds.items()):
                if (
                    cid in (x, y)
                    and arc.ended_turn is None
                    and not (arc.data.get("kind") == "murder" and arc.data.get("target") == cid)
                ):
                    arc.end(e.turn)
    elif t == "claim.gained" and d.get("reason") == "fabricated":
        pass


def _instability(b: _Builder, e: EventRecord) -> None:
    t, d = e.type, e.details
    if t == "faction.formed" and d["kind"] == "independence":
        arc = b.new("revolt", e)
        fid = int(d["faction"])
        b.revolts[fid] = arc
        ldr, tgt = int(d["leader"]), int(d["target"])
        arc.data.update(leader=ldr, target=tgt, faction=fid)
        arc.add(e, "faction_formed",
                f"{b.first(ldr)} formed a faction against {b.t(tgt)}.",
                [("character", ldr), ("title", tgt)])  # fmt: skip
    elif t in ("faction.joined", "faction.ultimatum", "faction.conceded", "faction.dissolved"):
        arc = b.revolts.get(int(d["faction"]))
        if arc is None or (arc.ended_turn is not None and t != "faction.dissolved"):
            return
        ldr, tgt = int(arc.data["leader"]), int(arc.data["target"])  # type: ignore[call-overload]
        if t == "faction.joined":
            m = int(d["member"])
            arc.add(e, "faction_joined", f"{b.first(m)} joined the faction.", [("character", m)])
        elif t == "faction.ultimatum":
            arc.add(e, "ultimatum", "The faction gave its liege an ultimatum.",
                    [("character", ldr)])  # fmt: skip
        elif t == "faction.conceded":
            arc.add(e, "bought_off", "The liege bought the faction off.", [("character", ldr)])
            arc.data["outcome"] = "bought_off"
        elif arc.ended_turn is None:
            reason = str(d["reason"])
            if reason == "independence":
                arc.data.setdefault("outcome", "fighting")  # the war decides it
                return
            arc.data.setdefault("outcome", reason)
            if reason in ("crushed", "stale", "leader_died"):
                arc.add(e, "crushed", "The faction came to nothing.", [("character", ldr)])
            arc.end(e.turn)
    elif t == "faction.formed" and d["kind"] == "claimant":
        return
    elif t == "crisis.began":
        arc = b.new("succession", e)
        cid = int(d["crisis"])
        b.crises[cid] = arc
        cl, inc, ttl = int(d["claimant"]), int(d["incumbent"]), int(d["title"])
        arc.data.update(claimant=cl, incumbent=inc, title=ttl, reason=d["reason"])
        arc.add(e, "crisis_began",
                f"{b.first(cl)} pressed a claim to {b.t(ttl)} against {b.first(inc)}.",
                [("character", cl), ("character", inc), ("title", ttl)])  # fmt: skip
    elif t == "crisis.settled":
        arc = b.crises.get(int(d["crisis"]))
        if arc is None or arc.ended_turn is not None:
            return
        cl, ttl = int(arc.data["claimant"]), int(arc.data["title"])  # type: ignore[call-overload]
        out = str(d["outcome"])
        arc.data["outcome"] = out
        if out == "usurped":
            arc.kind = "unlikely_heir" if arc.data["reason"] == "passed_over" else "succession"
            arc.add(e, "usurped", f"{b.first(cl)} took {b.t(ttl)}.",
                    [("character", cl), ("title", ttl)])  # fmt: skip
        else:
            arc.add(e, "endured", f"The claim of {b.first(cl)} came to nothing.",
                    [("character", cl)])  # fmt: skip
        arc.end(e.turn)
    elif t == "uprising.succeeded":
        pass


def _betrayal(b: _Builder, e: EventRecord) -> None:
    br, vi = _actor(e, "breaker"), _actor(e, "victim")
    if br is None or vi is None:
        return
    arc = b.new("betrayal", e)
    arc.data.update(breaker=br, victim=vi)
    b.betrayals[(br, vi)] = arc
    b.broken_event[e.id] = arc
    b.last_betrayal.append((e.turn, br, vi, arc))
    arc.add(e, "betrayal", f"{b.t(br)} broke faith with {b.t(vi)}.",
            [("title", br), ("title", vi)])  # fmt: skip


def _war(b: _Builder, e: EventRecord) -> None:
    t, d = e.type, e.details
    wid = int(d["war"]) if "war" in d else -1
    if t == "war.declared":
        att, dfn = [int(x) for x in d["attackers"]], [int(x) for x in d["defenders"]]
        a0, d0 = att[0], dfn[0]
        owner: _Arc | None = None
        kind = str(d["kind"])
        subj = [("title", a0), ("title", d0)]
        ra, rd = _actor(e, "attacker_leader"), _actor(e, "defender_leader")
        ta, td = b.ruler(ra, a0), b.ruler(rd, d0)
        if kind == "independence" and d.get("faction") is not None:
            owner = b.revolts.get(int(d["faction"]))
            if owner is not None and owner.ended_turn is None:
                owner.add(e, "revolt_war", f"{b.t(a0)} went to war to break free.", subj)
            else:
                owner = None
        elif e.caused_by and e.caused_by[0] in b.broken_event:
            owner = b.broken_event[e.caused_by[0]]
            owner.add(e, "betrayal_war", f"{ta} attacked a former ally, {td}.", subj)
        if owner is None:
            for turn, br, vi, barc in reversed(b.last_betrayal):  # revenge for a betrayal
                if a0 == vi and d0 == br and e.turn - turn <= 12 * 30:
                    owner = barc
                    owner.add(e, "revenge", f"{b.t(vi)} struck back at {b.t(br)}.", subj)
                    owner.data["revenge"] = True
                    owner.ended_turn = None
                    break
        if owner is None:
            owner = b.new("war", e)
            owner.data.update(attacker=a0, defender=d0, name=str(d.get("name", "")))
            owner.data.update(att_ruler=ra, def_ruler=rd)
            owner.add(e, "war_declared", f"{ta} declared war on {td}.", subj)
        b.war_arc_of[wid] = owner
        owner.data.setdefault("wars", []).append(wid)  # type: ignore[union-attr]
        return
    arc = b.war_arc_of.get(wid)
    if arc is None:
        return
    if t == "war.joined":
        ally = int(d["ally"])
        arc.add(e, "ally_joined", f"{b.t(ally)} joined the war.", [("title", ally)])
    elif t == "battle.fought":
        before, losses = d.get("strengths_before") or [0, 0], d.get("losses") or [0, 0]
        winner = d.get("winner")
        li = 1 if winner == d.get("attacker_army") else 0
        if before[li] and losses[li] / before[li] >= 0.5:
            pid = int(d["province"])
            arc.add(e, "battle", f"A decisive battle at {b.n('province', pid)}.",
                    [("province", pid)])  # fmt: skip
        arc.data["battles"] = int(arc.data.get("battles", 0)) + 1  # type: ignore[call-overload]
    elif t == "siege.fell":
        pid = int(d["province"])
        arc.add(e, "siege", f"{b.n('province', pid)} fell after a siege.", [("province", pid)])
    elif t == "war.ended":
        out, ceded = str(d["outcome"]), d.get("ceded") or []
        text = f"The war ended in {out.replace('_', ' ')}"
        text += f"; {_count(len(ceded), 'province')} changed hands." if ceded else "."
        arc.add(e, "conquest" if ceded else "peace", text, [])
        arc.data["war_outcome"] = out
        arc.data["years"] = max(int(arc.data.get("years", 0)), int(d.get("years", 0)))  # type: ignore[call-overload]
        arc.data["ceded"] = int(arc.data.get("ceded", 0)) + len(ceded)  # type: ignore[call-overload]
        wars = arc.data.get("wars", [])
        done = int(arc.data.get("done", 0)) + 1  # type: ignore[call-overload]
        arc.data["done"] = done
        if arc.kind in ("war", "betrayal") and done >= len(wars):  # type: ignore[arg-type]
            arc.end(e.turn)
        if arc.kind == "revolt":
            arc.data["outcome"] = "crushed" if out == "defender_victory" else "independence"
            arc.end(e.turn)


def _titles(b: _Builder, e: EventRecord) -> None:
    d = e.details
    reason, to, ttl = str(d["reason"]), d.get("to"), int(d["title"])
    if to is None:
        return
    to = int(to)
    tier = b.tier.get(ttl, "hold")
    rank = TIER_RANK.get(tier, 1)
    prev = d.get("from")
    if reason == "independence":
        arc = next((a for a in b.revolts.values() if a.data.get("leader") == to
                    and a.ended_turn is None), None)  # fmt: skip
        if arc is not None:
            arc.add(e, "freedom", f"{b.first(to)} became ruler of {b.t(ttl)}.",
                    [("character", to), ("title", ttl)])  # fmt: skip
            arc.data["outcome"] = "fighting"
            arc.data["new_title"] = ttl
    if reason in SELF_MADE and rank > b.best.get(to, 0):
        arc2 = b.rises.get(to)
        if arc2 is None or arc2.ended_turn is not None:
            arc2 = b.new("rise", e)
            b.rises[to] = arc2
            arc2.data["character"] = to
        label = {1: "rise_hold", 2: "rise_march", 3: "rise_crown"}[rank]
        verb = "won"
        arc2.add(e, label, f"{b.first(to)} {verb} {b.t(ttl)}.",
                 [("character", to), ("title", ttl)])  # fmt: skip
        arc2.data["top"] = ttl
        arc2.data["rank"] = rank
        if rank == 3:
            arc2.end(e.turn)
    b.best[to] = max(b.best.get(to, 0), rank)
    if reason in ("conquest", "usurpation", "forfeit") and prev is not None and rank >= 2:
        hid = _house_of(e, "previous_house")
        if hid is not None:
            arc3 = b.falls.get(hid)
            if arc3 is None or arc3.ended_turn is not None:
                arc3 = b.new("fall", e)
                b.falls[hid] = arc3
                arc3.data["house"] = hid
            arc3.add(e, "lost_land", f"{b.n('house', hid)} lost {b.t(ttl)}.",
                     [("house", hid), ("title", ttl)])  # fmt: skip


def _fall(b: _Builder, e: EventRecord) -> None:
    d = e.details
    hid = _house_of(e, "house")
    if hid is None:
        return
    if e.type == "treasury.bankrupted":
        arc = b.falls.get(hid)
        if arc is None or arc.ended_turn is not None:
            arc = b.new("fall", e)
            b.falls[hid] = arc
            arc.data["house"] = hid
        arc.add(e, "bankruptcy", f"{b.first(int(d['character']))} could not pay what was owed.",
                [("house", hid)])  # fmt: skip
    elif d.get("how") == "died":
        arc = b.falls.get(hid)
        if arc is not None and arc.ended_turn is None:
            arc.add(e, "dynasty_end", f"{b.n('house', hid)} died out.", [("house", hid)])
            arc.data["extinct"] = True
            arc.end(e.turn)


# ---- finishing --------------------------------------------------------------------------------


def _finish(b: _Builder, a: _Arc, now: int) -> StoryArc | None:
    kinds = [k for k, _, _ in a.beats]
    if a.kind == "fall" and len(a.beats) < 2:
        return None
    if a.kind == "rise" and a.data.get("rank", 0) < 2:  # type: ignore[operator]
        return None
    if a.kind == "feud" and not (
        {"murdered", "executed", "plot_exposed", "forged_claim"} & set(kinds)
    ):
        pass
    raw = KIND_BASE.get(a.kind, 0) + sum(WEIGHTS.get(k, 3) for k in kinds)
    if a.kind == "war":
        raw += 3 * int(a.data.get("years", 0))  # type: ignore[call-overload]
    interest = round(100 * raw / (raw + 70))  # diminishing returns: never saturates
    status = "ended" if a.ended_turn is not None or now - a.last_turn > STALE_TURNS else "running"
    ended_turn = (
        a.ended_turn if a.ended_turn is not None else (a.last_turn if status == "ended" else None)
    )
    turn_idx = max(range(len(a.beats)), key=lambda i: (WEIGHTS.get(a.beats[i][0], 3), -i))
    title, summary = _words(b, a, status)
    first = a.beats[0][1]
    last = a.beats[-1][1]
    return StoryArc(
        id=f"{a.kind}-{a.first_event}",
        kind=a.kind,
        status=status,
        title=title,
        summary=summary,
        subjects=[SubjectRef(kind=k, id=i) for k, i in a.subjects],
        beats=[x[1] for x in a.beats],
        turning_point=turn_idx,
        interest=interest,
        started_turn=first.turn,
        last_turn=last.turn,
        ended_turn=ended_turn,
        started=first.date,
        last=last.date,
        secret=any(x[2] for x in a.beats),
    )


def _words(b: _Builder, a: _Arc, status: str) -> tuple[str, str]:
    d = a.data
    k = a.kind
    if k == "feud":
        sch, tgt = int(d["schemer"]), int(d["target"])  # type: ignore[call-overload]
        hs = b.house_word(_house_of_char(b, sch))
        ht = b.house_word(_house_of_char(b, tgt))
        title = f"The {hs} feud" if hs == ht else f"The feud of {hs} and {ht}"
        s, t = b.first(sch), b.first(tgt)
        out = d.get("outcome")
        kind_ = d.get("kind")
        if out == "murdered":
            body = f"{s} plotted against {t} and had {b.pron(tgt, 'obj')} murdered."
        elif out == "executed":
            victim = int(d.get("victim", sch))  # type: ignore[call-overload]
            if victim == sch:
                body = f"{t} uncovered {s}'s plot and had {b.pron(sch, 'obj')} executed."
            else:
                body = f"{s} was exposed by {t}, and {t} was put to death."
        elif d.get("exposed"):
            body = f"{t} uncovered {s}'s plot against {b.pron(tgt, 'obj')}."
        elif kind_ == "fabricate_claim":
            body = f"{s} schemed to forge a claim against {t}."
        else:
            body = f"{s} is plotting against {t}."
        return title, f"{title}: {body}"
    if k == "revolt":
        ldr, tgt = int(d["leader"]), int(d["target"])  # type: ignore[call-overload]
        crown = b.t(tgt)
        title = f"The revolt against {crown}"
        out = d.get("outcome")
        lead = b.first(ldr)
        body = {
            "independence": f"{lead} rose against {crown} and won freedom.",
            "fighting": f"{lead} rose against {crown} and is fighting for freedom.",
            "bought_off": f"{lead} rose against {crown} but was bought off.",
            "crushed": f"{lead} rose against {crown} and was crushed.",
        }.get(str(out))
        if body is None:
            body = (
                f"{lead} and others are plotting against {crown}."
                if status == "running"
                else f"{lead}'s faction against {crown} came to nothing."
            )
        return title, f"{title}: {body}"
    if k == "betrayal":
        br, vi = int(d["breaker"]), int(d["victim"])  # type: ignore[call-overload]
        title = f"The betrayal of {b.t(vi)}"
        body = f"{b.t(br)} broke its pact with {b.t(vi)} and attacked it."
        if d.get("revenge"):
            body += f" {b.t(vi)} later struck back."
        return title, f"{title}: {body}"
    if k == "war":
        att, dfn = int(d["attacker"]), int(d["defender"])  # type: ignore[call-overload]
        nm = str(d.get("name") or "A war")
        title = nm
        bat = int(d.get("battles", 0))  # type: ignore[call-overload]
        ra, rd = d.get("att_ruler"), d.get("def_ruler")
        wa = b.ruler(ra if isinstance(ra, int) else None, att)  # type: ignore[arg-type]
        wd = b.ruler(rd if isinstance(rd, int) else None, dfn)  # type: ignore[arg-type]
        body = f"{wa} fought {wd}"
        body += f" in {_count(bat, 'battle')}" if bat else ""
        out = d.get("war_outcome")
        if out:
            years = int(d.get("years", 0))  # type: ignore[call-overload]
            after = f" after {_count(years, 'year')}" if years else ""
            tail = {
                "attacker_victory": f"; {wa} won{after}.",
                "defender_victory": f"; {wd} beat off the attack{after}.",
            }.get(str(out), f"; they made peace{after}.")
            body += tail
        else:
            body += "; the war goes on."
        return title, f"{title}: {body}"
    if k == "rise":
        c = int(d["character"])  # type: ignore[call-overload]
        title = f"The rise of {b.first(c)}"
        steps = [x[1].text for x in a.beats]
        body = steps[0] if len(steps) == 1 else f"{steps[0]} {steps[-1]}"
        return title, f"{title}: {body}"
    if k == "fall":
        hid = int(d["house"])  # type: ignore[call-overload]
        title = f"The fall of {b.n('house', hid)}"
        body = a.beats[0][1].text + (" The line has died out." if d.get("extinct") else "")
        return title, f"{title}: {body}"
    # succession, unlikely_heir
    cl, ttl = int(d["claimant"]), int(d["title"])  # type: ignore[call-overload]
    inc = int(d["incumbent"])  # type: ignore[call-overload]
    if k == "unlikely_heir":
        title = f"{b.first(cl)}, the unlikely heir"
        return (
            title,
            f"{title}: Passed over, {b.first(cl)} took {b.t(ttl)} from {b.first(inc)}.",
        )
    title = f"The claim to {b.t(ttl)}"
    if d.get("outcome") == "usurped":
        body = f"{b.first(cl)} took {b.t(ttl)} from {b.first(inc)}."
    elif d.get("outcome"):
        body = f"{b.first(cl)} pressed a claim to {b.t(ttl)} but {b.first(inc)} held on."
    else:
        body = f"{b.first(cl)} is pressing a claim to {b.t(ttl)} against {b.first(inc)}."
    return title, f"{title}: {body}"


def _house_of_char(b: _Builder, cid: int) -> int | None:
    # the house comes from the name function: kind "house_of" maps a character to a house id
    h = b._name("house_of", cid)
    return int(h) if h is not None and h.isdigit() else None
