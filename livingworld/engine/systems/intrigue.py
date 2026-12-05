"""Intrigue (Step 3e): schemes (murder, fabricated claims, swaying, blackmail) and secrets.

Runs before ``health`` and ``succession`` so a murder's ``character.died`` is in the log before the
turn's succession reads it. Every roll (success, length, discovery turn) is drawn at the start
and recorded in ``scheme.started``; later events only report. A murder's public
``character.died`` carries only the apparent cause and no secret ``caused_by``; the secret
``scheme.succeeded`` points at it (``details.death``). What follows from a secret is secret too.
"""

from __future__ import annotations

from livingworld.contracts import ActorRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.systems.health import emit_death
from livingworld.minds import intrigue as mind

NAME = "intrigue"
MAX_ACTIVE = 12
MAX_PER_SCHEMER = 1
SCHEME_MIN_MONTHS = 6
SCHEME_MAX_MONTHS = 18
START_CHANCE = 0.025  # of those the mind would start, per yearly look
LEAK_MONTH = 6
LEAK_CHANCE = 0.06
BLACKMAIL_SHARE = 0.3
APPARENT = ("illness", "illness", "mishap")
PUBLIC_REASONS = ("exposed", "kin_executed")
KIN_GRUDGE_CAP = 3


def _scheme_actors(ctx: TurnContext, s, roles: tuple[str, str] = ("schemer", "target")):  # type: ignore[no-untyped-def]
    ps = ctx.world.people
    return [
        ActorRef(kind="scheme", id=s.id, role="scheme"),
        *ops.char_actors(ps, s.schemer, roles[0], f"{roles[0]}_house"),
        *ops.char_actors(ps, s.target, roles[1], f"{roles[1]}_house"),
    ]


def _targets(ctx: TurnContext, cid: int) -> list[tuple[int, str, int, int | None]]:
    ps = ctx.world.people
    c = ps.characters[cid]
    out: list[tuple[int, str, int, int | None]] = []
    for tid in c.claims[:3]:
        h = ps.titles[tid].holder
        if h is not None and h != cid and ps.characters[h].living:
            out.append((h, "claim_holder", ps.titles[tid].tier + 1, tid))
    for p in (c.father, c.mother):
        if p is None or not ps.characters[p].living:
            continue
        for sib in ps.characters[p].children:
            s = ps.characters[sib]
            if sib != cid and s.living and s.birth_turn < c.birth_turn and s.titles:
                out.append((sib, "sibling", 2, None))
    k = ctx.knowledge(cid)
    liege = k.liege_of(cid)
    if liege is not None and ps.characters[liege].living:
        out.append((liege, "liege", 1, None))
    seen: set[tuple[int, str]] = set()
    uniq = []
    for t in out:
        if (t[0], t[1]) not in seen:
            seen.add((t[0], t[1]))
            uniq.append(t)
    return uniq[:6]


def start_schemes(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    if len(pol.active_schemes) >= MAX_ACTIVE:
        return
    busy = {pol.schemes[i].schemer for i in pol.active_schemes}
    for cid in ps.living:
        if (ctx.turn + cid) % 12 != 0 or cid in busy:
            continue
        c = ps.characters[cid]
        if c.age(ctx.turn) < 16 or c.captor is not None or not c.in_court:
            continue
        k = ctx.knowledge(cid)
        if mind.ambition(k, cid) <= 0:
            continue
        targets = _targets(ctx, cid)
        if not targets:
            continue
        noise = float(ctx.rng.uniform(-1.0, 1.0))
        rolls = ctx.rng.random(4)
        choice = mind.choose_scheme(k, cid, targets, noise)
        if choice is None or rolls[0] > START_CHANCE:
            continue
        target, kind = choice
        t = ps.characters[target]
        shadow, guard = c.aptitudes[3], t.aptitudes[3]
        p_ok = max(0.15, min(0.85, 0.4 + 0.05 * (shadow - guard)))
        p_found = max(0.1, min(0.8, 0.3 + 0.04 * (guard - shadow)))
        months = SCHEME_MIN_MONTHS + int(rolls[1] * (SCHEME_MAX_MONTHS - SCHEME_MIN_MONTHS + 1))
        success = bool(rolls[2] < p_ok)
        disc = ctx.turn + 1 + int(rolls[3] * months) if rolls[3] < p_found else None
        sid = len(pol.schemes)
        ctx.emit(
            "scheme.started",
            actors=[
                ActorRef(kind="scheme", id=sid, role="scheme"),
                *ops.char_actors(ps, cid, "schemer", "schemer_house"),
                *ops.char_actors(ps, target, "target", "target_house"),
            ],
            details={
                "scheme": sid,
                "kind": kind,
                "schemer": cid,
                "target": target,
                "accomplices": [],
                "ends_turn": ctx.turn + months,
                "success": success,
                "discovery_turn": disc,
                "known_by": [cid],
            },
            visibility="secret",
            summary_params={"kind": kind},
        )
        busy.add(cid)
        if len(pol.active_schemes) >= MAX_ACTIVE:
            return


def _learn(
    ctx: TurnContext, secret: int, who: int, how: str, source: int | None, cause: list[int]
) -> int:
    ps = ctx.world.people
    return ctx.emit(
        "secret.learned",
        actors=[
            *ops.char_actors(ps, who, "learner", "learner_house"),
            *([] if source is None else [ActorRef(kind="character", id=source, role="source")]),
        ],
        details={"secret": secret, "character": who, "how": how, "source": source},
        caused_by=cause,
        visibility="secret",
        summary_params={"how": how},
    )


def _opinion(
    ctx: TurnContext, who: int, toward: int, value: int, reason: str, cause: int, half: float = 12.0
) -> None:
    ps = ctx.world.people
    if who == toward or not ps.characters[who].living:
        return
    ctx.emit(
        "opinion.formed",
        actors=[
            *ops.char_actors(ps, who, "character", "house"),
            ActorRef(kind="character", id=toward, role="target"),
        ],
        details={
            "character": who,
            "target": toward,
            "value": value,
            "reason": reason,
            "half_life": half,
        },
        caused_by=[cause],
        visibility="public" if reason in PUBLIC_REASONS else "secret",
        summary_params={"reason": reason, "value": value},
        summary_key=f"opinion.formed.{reason}",
    )


def _kin(ps, cid: int) -> list[int]:  # type: ignore[no-untyped-def]
    """Living close kin of ``cid``: spouse, children, parents, siblings."""
    c = ps.characters[cid]
    sibs = [x for p in (c.father, c.mother) if p is not None for x in ps.characters[p].children]
    out: list[int] = []
    for x in (c.spouse, *c.children, c.father, c.mother, *sibs):
        if x is not None and x != cid and x not in out and ps.characters[x].living:
            out.append(x)
    return out


def _jurisdiction(ctx: TurnContext, ruler: int, subject: int) -> bool:
    """Is ``subject`` the ruler's own (sworn up the liege chain, or the ruler's kin or court)?"""
    ps = ctx.world.people
    if ruler == subject:
        return True
    cur: int | None = subject
    for _ in range(8):
        cur = ctx.knowledge(ruler).liege_of(cur) if cur is not None else None
        if cur is None:
            break
        if cur == ruler:
            return True
    sub = ps.characters[subject]
    return sub.house is not None and sub.house == ps.characters[ruler].house


def _fail(ctx: TurnContext, s, reason: str) -> None:  # type: ignore[no-untyped-def]
    ctx.emit(
        "scheme.failed",
        actors=_scheme_actors(ctx, s),
        details={"scheme": s.id, "kind": s.kind, "reason": reason},
        visibility="secret",
        summary_params={"reason": reason},
    )


def resolve(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    for sid in list(pol.active_schemes):
        s = pol.schemes[sid]
        sch, tgt = ps.characters[s.schemer], ps.characters[s.target]
        if not sch.living:
            _fail(ctx, s, "schemer_died")
            continue
        if not tgt.living:
            _fail(ctx, s, "target_dead")
            continue
        if s.discovery_turn is not None and ctx.turn >= s.discovery_turn:
            discoverer = s.target
            ev = ctx.emit(
                "scheme.discovered",
                actors=[
                    *_scheme_actors(ctx, s),
                    *ops.char_actors(
                        ctx.world.people, discoverer, "discoverer", "discoverer_house"
                    ),
                ],
                details={
                    "scheme": sid,
                    "kind": s.kind,
                    "discoverer": discoverer,
                    "how": "discovery",
                },
                summary_params={"kind": s.kind},
            )
            _learn(ctx, s.secret, discoverer, "discovery", None, [ev])
            _opinion(ctx, discoverer, s.schemer, -50, "exposed", ev)
            if (
                tgt.titles
                and _jurisdiction(ctx, discoverer, s.schemer)
                and mind.would_execute(ctx.knowledge(discoverer), discoverer, s.schemer)
                and ctx.rng.random() < 0.3
            ):
                dev = emit_death(ctx, s.schemer, "execution", [ev])
                for kin in _kin(ps, s.schemer)[:KIN_GRUDGE_CAP]:
                    _opinion(ctx, kin, discoverer, -45, "kin_executed", dev, half=25.0)
            continue
        if ctx.turn < s.ends_turn:
            continue
        if not s.success:
            _fail(ctx, s, "foiled")
            continue
        death: int | None = None
        if s.kind == "murder":
            apparent = APPARENT[(s.target + ctx.turn) % len(APPARENT)]
            if tgt.age(ctx.turn) > 55:
                apparent = "old_age"
            elif tgt.age(ctx.turn) < 15 and apparent == "mishap":
                apparent = "illness"  # children do not die of mishaps
            death = emit_death(ctx, s.target, "murder", None, apparent=apparent)
        ev = ctx.emit(
            "scheme.succeeded",
            actors=_scheme_actors(ctx, s),
            details={"scheme": sid, "kind": s.kind, "death": death},
            caused_by=[] if death is None else [death],
            visibility="secret",
            summary_params={"kind": s.kind},
        )
        if s.kind == "fabricate_claim":
            pt = ps.primary_title(tgt)
            if pt is not None and pt.id not in sch.claims:
                ctx.emit(
                    "claim.gained",
                    actors=[
                        ActorRef(kind="character", id=s.schemer, role="claimant"),
                        ActorRef(kind="title", id=pt.id, role="title"),
                        *ops.house_actor(sch.house, "house"),
                    ],
                    details={"claimant": s.schemer, "title": pt.id, "reason": "fabricated"},
                    caused_by=[ev],
                    visibility="secret",
                    summary_params={"reason": "fabricated"},
                )
        elif s.kind == "sway":
            _opinion(ctx, s.target, s.schemer, 25, "swayed", ev, half=10.0)
        elif s.kind == "blackmail":
            amount = max(0, min(int(tgt.gold * BLACKMAIL_SHARE), 600))
            bm = ctx.emit(
                "blackmail.exacted",
                actors=_scheme_actors(ctx, s, ("blackmailer", "victim")),
                details={
                    "scheme": sid,
                    "blackmailer": s.schemer,
                    "victim": s.target,
                    "demand": "gold",
                    "paid": amount,
                },
                caused_by=[ev],
                visibility="secret",
                summary_params={"paid": amount},
            )
            if amount > 0:
                ctx.emit(
                    "treasury.transferred",
                    actors=[
                        *ops.char_actors(ps, s.target, "payer", "payer_house"),
                        *ops.char_actors(ps, s.schemer, "payee", "payee_house"),
                    ],
                    details={
                        "from": s.target,
                        "to": s.schemer,
                        "amount": amount,
                        "reason": "blackmail",
                    },
                    caused_by=[bm],
                    visibility="secret",
                    summary_params={"amount": amount, "reason": "blackmail"},
                )
            _opinion(ctx, s.target, s.schemer, -40, "blackmailed", bm)


def leaks(ctx: TurnContext) -> None:
    """Yearly: a murder or a plot may leak to the victim's kin (a rumour, a servant's tip)."""
    if ctx.date.month != LEAK_MONTH:
        return
    world = ctx.world
    ps, pol = world.people, world.politics
    for s in pol.schemes:
        if s.outcome != "succeeded" or s.kind != "murder" or ctx.turn - s.ends_turn > 600:
            continue
        sec = pol.secrets[s.secret]
        if sec.exposed_turn is not None or len(sec.known_by) >= 12:
            continue
        roll = float(ctx.rng.random())
        if roll > LEAK_CHANCE:
            continue
        victim = ps.characters[s.target]
        kin_ids = [
            x
            for x in (victim.spouse, *victim.children, victim.father, victim.mother)
            if x is not None and ps.characters[x].living and x not in sec.known_by
        ]
        if not kin_ids:
            continue
        for who in kin_ids[:KIN_GRUDGE_CAP]:
            ev = _learn(ctx, s.secret, who, "rumour", None, [])
            _opinion(ctx, who, s.schemer, -60, "murdered_kin", ev, half=25.0)


def run(ctx: TurnContext) -> None:
    resolve(ctx)
    leaks(ctx)
    start_schemes(ctx)
