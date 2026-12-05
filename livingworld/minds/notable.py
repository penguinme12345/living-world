"""What a notable wants (Step 3c): a small utility AI that turns a character's situation into
readable goals. A pure function of what the character knows (``Knowledge``) plus the plain facts
the caller hands in as a :class:`Situation`; it reads no world state and draws no randomness.

Each candidate goal has a utility in 0..1; the strongest few are kept, strongest first.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from livingworld.engine.knowledge import Knowledge

MAX_GOALS = 4
MIN_UTILITY = 0.15


@dataclass(frozen=True)
class Want:
    kind: str
    text: str
    strength: float
    secret: bool = False


@dataclass(frozen=True)
class Situation:
    """Plain facts gathered by the api for one character (names already resolved)."""

    name: str
    liege_name: str | None = None
    liege_id: int | None = None
    ruled: tuple[str, ...] = ()  # names of the Crowns and Marches they hold
    claims: tuple[tuple[str, str | None, int | None], ...] = ()  # (title, holder name, holder id)
    rivals: tuple[tuple[str, int], ...] = ()  # (name, id) of those they hold a grudge against
    plots: tuple[tuple[str, str], ...] = ()  # (target name, scheme kind) in flight
    wars: tuple[str, ...] = ()  # names of wars they are fighting
    faction: tuple[str, str] | None = None  # (kind, target name) of a faction they belong to
    heir_name: str | None = None
    traits: tuple[str, ...] = ()  # coherent traits to show (no contradictory poles)
    extra: dict[str, str] = field(default_factory=dict)


def _join(items: list[str]) -> str:
    items = list(dict.fromkeys(items))
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _title_list(titles: list[str]) -> str:
    """ "the Crown of A" or "the crowns of A, B and C" (titles are "<Rank> of <Place>")."""
    titles = list(dict.fromkeys(titles))
    parsed = [t.split(" of ", 1) for t in titles]
    if all(len(p) == 2 for p in parsed) and len({p[0] for p in parsed}) == 1:
        if len(titles) == 1:
            return f"the {titles[0]}"
        return f"the {parsed[0][0].lower()}s of {_join([p[1] for p in parsed])}"
    return _join([f"the {t}" if " of " in t else f"the hold of {t}" for t in titles])


def ambition(k: Knowledge, c: int) -> float:
    t = k.traits(c)
    a = 0.0
    a += 0.25 if "bold" in t else 0.0
    a += 0.25 if "grasping" in t else 0.0
    a += 0.2 if "proud" in t else 0.0
    a += 0.1 if "cold" in t else 0.0
    a -= 0.25 if "warm" in t else 0.0
    a -= 0.2 if "meek" in t or "open-handed" in t else 0.0
    return a


def wants(k: Knowledge, c: int, s: Situation) -> list[Want]:
    """The goals of ``c``, strongest first (at most four; never empty)."""
    amb = ambition(k, c)
    traits = k.traits(c)
    age = k.age(c)
    ruler = bool(s.ruled)
    out: list[Want] = []
    by_holder: dict[tuple[str, int | None], list[str]] = {}
    for title, holder, hid in s.claims:
        by_holder.setdefault((holder or "", hid), []).append(title)
    parts: list[str] = []
    u = 0.0
    for (holder, hid), titles in by_holder.items():
        grudge = 0.0 if hid is None else max(0.0, -k.opinion(c, hid) / 100.0)
        u = max(u, 0.35 + amb + 0.3 * grudge + 0.03 * min(3, len(titles) - 1))
        parts.append(_title_list(titles) + (f" from {holder}" if holder else ""))
    if parts:
        out.append(Want("claim", f"Wants {_join(parts)}.", u))
    live = [(who, rid) for who, rid in s.rivals if k.opinion(c, rid) <= -40]
    if live:
        worst = min(k.opinion(c, rid) for _, rid in live)
        names = _join([who for who, _ in live])
        out.append(Want("revenge", f"Wants to see {names} brought low.", 0.3 + (-worst) / 250.0))
    for target, kind in s.plots:
        what = {
            "murder": "dead",
            "fabricate_claim": "stripped of a title",
            "sway": "turned to their cause",
            "blackmail": "in their power",
        }.get(kind, "undone")
        out.append(Want("scheme", f"Is secretly plotting to see {target} {what}.", 0.75, True))
    if s.faction is not None:
        kind, target = s.faction
        if kind == "independence":
            out.append(Want("rebellion", f"Wants to break free of {target}.", 0.7 + 0.1 * amb))
        else:
            out.append(Want("claim", f"Backs a claim to {target}.", 0.5 + 0.1 * amb))
    for war in s.wars:
        meek = "meek" in traits or "warm" in traits
        out.append(
            Want(
                "war",
                f"Wants to win the {war}." if not meek else f"Wants to see the {war} ended.",
                0.65 if not meek else 0.5,
            )
        )
    if not k.children(c) and 16 <= age <= 45 and (ruler or k.spouse(c) is not None):
        out.append(Want("heir", "Needs an heir.", 0.55 + (0.15 if ruler else 0.0)))
    elif k.children(c) and ruler and age >= 50:
        who = s.heir_name or "an heir"
        out.append(Want("legacy", f"Wants to leave the realm safely to {who}.", 0.4))
    if k.spouse(c) is None and 16 <= age <= 40 and not out:
        out.append(Want("marriage", "Seeks a good marriage.", 0.3))
    debt, gold, income = k.debt(c), k.gold(c), max(1, k.income(c))
    if debt > 0 or gold < 0:
        out.append(
            Want("wealth", "Needs gold to clear their debts.", 0.5 + min(0.3, debt / (4 * income)))
        )
    elif ruler and gold < income // 2:
        out.append(Want("wealth", "Wants a fuller treasury.", 0.3))
    if ruler and amb > 0.3 and not s.wars:
        out.append(Want("war", "Hungers for more land.", 0.25 + amb))
    if (
        s.liege_name is not None
        and s.liege_id is not None
        and k.opinion(c, s.liege_id) > 30
        and ("warm" in traits or "meek" in traits)
    ):
        out.append(Want("loyalty", f"Wants to serve {s.liege_name} well.", 0.35))
    if ruler and "warm" in traits and not s.wars:
        out.append(Want("peace", "Wants a quiet, prosperous reign.", 0.3))
    out = [w for w in out if w.strength >= MIN_UTILITY]
    out.sort(key=lambda w: (-w.strength, w.kind, w.text))
    if not out:
        out = [Want("peace", "Wants to be left in peace.", 0.2)]
    return out[:MAX_GOALS]


def who_they_are(k: Knowledge, c: int, s: Situation) -> str:
    """One plain sentence on who ``c`` is."""
    traits = k.traits(c)
    word = {"male": "man", "female": "woman"}.get(k.sex(c), "person")
    age = k.age(c)
    shown = list(s.traits or traits)[:3]
    tr = ", ".join(shown) if shown else "unremarkable"
    role = (
        f"ruler of {s.ruled[0]}"
        if s.ruled
        else (f"a vassal of {s.liege_name}" if s.liege_name else "without land")
    )
    art = "an" if tr[:1] in "aeiou" else "a"
    return f"{s.name}, {art} {tr} {word} of {age}, {role}."
