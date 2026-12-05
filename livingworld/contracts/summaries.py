"""Plain-English text for events, rendered on read (never stored as truth).

Stdlib only and pure data, so the same templates can be exported as JSON for a Godot or web
frontend (``schemas/summary_templates.json``, written by ``tools/export_schemas.py``).

How a line is rendered (:func:`render_summary`):

1. Pick a template, first match wins: ``summary.key`` and its shorter dotted prefixes down to
   (not including) the event type (``title.passed.inheritance`` for a ``title.passed`` event), then
   ``<type>.<variant>`` where the variant is the value of the detail (or summary param) named in
   ``VARIANT_FIELDS[type]`` (e.g. ``reason``), or ``<type>.<flag>`` when the detail named
   in ``FLAG_VARIANTS[type]`` is true (``alliance.formed.renewal``), then ``type``. Unknown
   keys get a generic line built from the type ("Dragon awaken at Vell"), so new event types
   never break a viewer.
2. Build the placeholder values, later steps overriding earlier ones:
   ``details`` -> ``summary.params`` -> each actor under its ``role`` -> ``place``. An actor's
   ``kind`` also fills a placeholder of that name when nothing else did. Entity references
   (actors, place, ``{"kind", "id"}`` objects in params/details, and plain integer ids listed
   in ``REF_FIELDS[type]``) become names via the ``names`` callback, a ``"name"`` key in the
   ref, or ``"<kind> #<id>"``.
3. Values with an entry in ``VALUE_TEXT`` are replaced by their display text; a table under
   ``"<type>:<placeholder>"`` wins over one under ``"<placeholder>"``. Unknown values stay as
   they are.
4. World vocabulary is available as ``{v_<key>}`` (``{v_crown}`` -> "Crown"), from the world's
   vocabulary when the caller passes it, else ``DEFAULT_VOCABULARY``.
5. Missing placeholders render as ``?``. Rendering never raises.
"""

from __future__ import annotations

import string
from collections.abc import Callable, Mapping
from typing import Any, Final

from livingworld.contracts.events import EventRecord

SUMMARY_TEMPLATES_SCHEMA: Final = "livingworld.summary_templates"
SUMMARY_TEMPLATES_SCHEMA_VERSION: Final = 1

#: Template per summary key (defaults to the event type). Placeholders use str.format syntax.
SUMMARY_TEMPLATES: Final[dict[str, str]] = {
    "world.created": "The world took shape: {provinces} provinces, seed {seed}.",
    "realm.founded": "{realm} was founded, seated at {place}.",
    "calendar.year_began": "Year {year} began.",
    "calendar.season_began": "{season} of year {year} began.",
    "province.harvest": "{place} brought in {quality} harvest.",
    "province.development_changed": (
        "Development in {place} went from {from} to {to} after {reason}."
    ),
    # ---- Step 2: people, houses, titles, crowd (docs/event-types.md) ----
    # Placeholders are the catalogue's actor roles; setting words come from {v_*}.
    "character.appeared": "{character}, aged {age}, {origin}.",
    "character.born": "{child} was born to {mother} and {father}.",
    "character.married": "{character} married {spouse}.",
    "character.fell_ill": "{character} fell ill with {illness}.",
    "character.recovered": "{character} recovered from {illness}.",
    "character.died": "{character} died {cause}, aged {age}.",
    "character.died.execution": "{character} was executed, aged {age}.",
    "character.died.murder": "{character} was murdered, aged {age}.",
    "character.died.battle": "{character} fell in battle, aged {age}.",
    "character.left_court": "{character} left court at {age} to make a life elsewhere.",
    "house.founded": "{founder} founded {house}.",
    "house.founded.offshoot": "{founder} founded {house}, {v_offshoot} of {parent_house}.",
    "house.line_moved": "{character} brought {count} of the line of {previous_house} into {house}.",
    "house.raised": "{founder}, raised from the household, founded {house}.",
    "house.extinct": "{house} ended with the death of {last_member}.",
    "house.extinct.left_court": "{house} ended when {last_member} left court.",
    "house.extinct.line_moved": "{house} ended when its line passed into {into_house}.",
    "title.created": "{title} was formed.",
    "title.passed": "{heir} took {title}.",
    "title.passed.genesis": "{heir} held {title} from the founding.",
    "title.passed.inheritance": "{heir} inherited {title} from {previous}.",
    "title.passed.partition": "{heir} received {title} when the lands of {previous} were divided.",
    "title.passed.escheat": "{title} returned to {heir} when the line of {previous} failed.",
    "title.passed.grant": "{heir} was granted {title} by {granter}.",
    "title.passed.vassal_elevated": "{heir}, the strongest vassal, took {title}.",
    "title.passed.conquest": "{heir} took {title} by conquest from {previous}.",
    "title.liege_changed": "{holder} now holds {title} under {liege}.",
    "regency.began": "{regent} became regent for {ward}, aged {age}.",
    "regency.ended": "The regency of {regent} for {ward} ended {reason}.",
    "claim.gained": "{claimant} gained a claim on {title} {reason}.",
    "opinion.formed": "{character} formed an opinion of {target}: {reason}.",
    "opinion.formed.passed_over": "{character} resents {target}, preferred in the succession.",
    "opinion.formed.granted": "{character} is grateful to {target} for a grant of land.",
    "opinion.formed.dispossessed": "{character} resents {target} for being dispossessed.",
    "opinion.formed.aggression": "{character} fears and resents {target} after an unprovoked war.",
    "opinion.formed.bankrupt": "{character} resents {target}, whose bankruptcy cost them dearly.",
    "opinion.formed.defaulted": "{character} resents {target} over an unpaid debt.",
    "crowd.year_tallied": "Year {year} was tallied: {population} people across the land.",
    "province.unrest_rose": "Unrest in {place} grew past {level}.",
    # ---- Step 3a/3b: economy and war (docs/event-types.md) ----
    "war.declared": "{attacker} declared war on {defender}.",
    "war.declared.claim": "{attacker} declared war on {defender} to press a claim.",
    "war.declared.conquest": "{attacker} declared war on {defender} to conquer land.",
    "war.declared.revanche": "{attacker} declared war on {defender} to win back what was lost.",
    "war.declared.debt": "{attacker} declared war on {defender} over an unpaid debt.",
    "war.declared.opportunism": "{attacker} fell on {defender} with no pretext but greed.",
    "war.declared.succession": "{attacker} went to war with {defender} over a disputed succession.",
    "war.declared.independence": "{attacker} went to war to break free of {defender}.",
    "war.declared.revolt": "{attacker} rose in revolt against {defender}.",
    "war.ended": "{war} came to an end.",
    "war.ended.attacker_victory": "{war} ended in victory for the attackers {years}.",
    "war.ended.defender_victory": "{war} ended in victory for the defenders {years}.",
    "war.ended.white_peace": "{war} ended in a white peace {years}.",
    "war.ended.exhaustion": "{war} ended as both sides ran out of strength, {years}.",
    "army.raised": "{owner} raised {strength} soldiers as {army}.",
    "army.marched": "{army} marched out from {place} {purpose}.",
    "army.arrived": "{army} arrived at {place}.",
    "army.disbanded": "{army} was disbanded.",
    "army.disbanded.peace": "{army} was sent home at the peace.",
    "army.disbanded.destroyed": "{army} was destroyed.",
    "army.disbanded.unpaid": "{army} melted away, unpaid.",
    "army.disbanded.no_war": "{army} was disbanded when the war ended.",
    "army.deserted": "{lost} men of {army} deserted.",
    "army.deserted.unpaid": "{lost} men of {army} deserted, unpaid.",
    "army.commander_named": "{new_commander} took command of {army} from {commander}.",
    "battle.fought": (
        "{attacker_army} fought {defender_army} at {place}; {winner} carried the field."
    ),
    "siege.began": "{army} laid siege to {place}.",
    "siege.fell": "{place} fell to {army}.",
    "siege.lifted": "The siege of {place} was lifted.",
    "prisoner.taken": "{prisoner} was taken prisoner by {captor}.",
    "prisoner.released": "{prisoner} was set free {reason}.",
    "province.liberated": "{realm} won back {place}.",
    "treasury.transferred": "{payer} paid {payee} {amount} gold.",
    "treasury.transferred.tribute": "{payer} paid {amount} gold in tribute to {payee}.",
    "treasury.transferred.ransom": "{payer} paid {amount} gold to ransom captives from {payee}.",
    "treasury.transferred.dowry": "{payer} gave {amount} gold as a dowry to {payee}.",
    "treasury.transferred.gift": "{payer} gave {amount} gold to {payee}.",
    "treasury.bankrupted": "{ruler} went bankrupt, owing {debt} gold.",
    "treasury.inherited": "{heir} inherited the treasury of {dead}.",
    "treasury.inherited.dissolved": "The estate of {dead} was dissolved to pay its debts.",
    "treasury.settled": "The quarter's accounts were settled.",
    "realm.year_tallied": "Year {year} was tallied for the realms.",
    "building.completed": "{holder} finished {building} at {place}.",
    "loan.made": "{lender} lent {principal} gold to {borrower}.",
    "loan.repaid": "{borrower} repaid a loan to {lender}.",
    "loan.defaulted": "{borrower} defaulted on a loan from {lender}.",
    # ---- Step 3c-3e: alliances, instability, intrigue (draft; docs/event-types.md rules) ----
    "marriage.arranged": "A marriage was arranged between {groom} and {bride}.",
    "marriage.arranged.alliance": "{groom} and {bride} were betrothed to seal an alliance.",
    "marriage.arranged.heir": "{groom} and {bride} were betrothed to secure an heir.",
    "marriage.arranged.peace": "{groom} and {bride} were betrothed to make peace.",
    "alliance.formed": "{a} and {b} swore an alliance.",
    "alliance.formed.renewal": "{a} and {b} renewed their alliance.",
    "alliance.ended": "The alliance of {a} and {b} ended.",
    "alliance.ended.death": "The alliance of {a} and {b} lapsed with a death.",
    "alliance.ended.expired": "The alliance of {a} and {b} ran its course.",
    "alliance.ended.conflict": "The alliance of {a} and {b} ended over conflicting loyalties.",
    "alliance.ended.war_between": "The alliance of {a} and {b} ended as they went to war.",
    "alliance.broken": "{breaker} broke faith with {victim}.",
    "alliance.broken.betrayal": "{breaker} betrayed its ally {victim}.",
    "alliance.broken.refused_repeatedly": "{victim} cast off {breaker} after repeated refusals.",
    "war.call": "{caller} called {ally} to war.",
    "war.joined": "{ally} joined the war on the side of {caller}.",
    "war.call_refused": "{ally} refused the call of {caller}.",
    "faction.formed": "{leader} formed a faction against {target}.",
    "faction.joined": "{member} joined the faction against {target}.",
    "faction.left": "{member} left the faction against {target}.",
    "faction.dissolved": "The faction against {target} dissolved.",
    "faction.ultimatum": "{leader}'s faction gave {liege} an ultimatum.",
    "faction.conceded": "{liege} conceded to the faction of {leader}.",
    "crisis.began": "A succession crisis began over {title}.",
    "crisis.settled": "The succession crisis over {title} was settled.",
    "uprising.began": "Peasants rose against {holder} at {place}.",
    "uprising.crushed": "The uprising at {place} was crushed.",
    "uprising.succeeded": "The uprising at {place} drove out {holder}.",
    "tax.policy_changed": "{ruler} changed the tax policy of the realm.",
    "scheme.started": "{schemer} began a secret scheme against {target}.",
    "scheme.discovered": "{discoverer} uncovered a scheme by {schemer}.",
    "scheme.succeeded": "{schemer}'s scheme against {target} succeeded.",
    "scheme.failed": "{schemer}'s scheme against {target} failed.",
    "secret.learned": "{learner} learned a secret.",
    "blackmail.exacted": "{blackmailer} blackmailed {victim}.",
    "province.famine": "Famine struck {place}.",
    "province.famine.war": "Famine struck {place} in the wake of war.",
    "province.famine.harvest": "Famine struck {place} after the harvest failed.",
    "wild.seeded": (
        "The wild lands stirred with beasts and monsters, {total} of them across {provinces} "
        "provinces."
    ),
    "monster.culled": (
        "{holder}'s people drove back {total} monsters in {place}, mostly {species}."
    ),
    "monster.culled.hunters": (
        "Hunters of {holder} thinned the monsters in {place}, and {total} fell."
    ),
    "monster.promoted": (
        "Out of the {species} packs of {place} rose {chief}, who bent the rest to one will."
    ),
    "tribe.settled": "{chief} led the {species} tribe into {place}.",
    "tribe.settled.wild": (
        "{chief} led the {species} tribe out of the wilds and seized {title} from {displaced}. "
        "{house} was born."
    ),
    "tribe.settled.wild.no_displaced": (
        "{chief} led the {species} tribe out of the wilds and settled {place}."
    ),
    "tribe.settled.genesis": (
        "The {species} tribe of {chief} already held {place} when the chronicle began."
    ),
    "title.passed.tribe": "{heir} took {title} for the tribe, driving out {previous}.",
    "claim.gained.tribe_seized": "{claimant} still claims {title}, taken by the tribe.",
}

#: Detail whose value selects a ``<type>.<variant>`` template when ``summary.key`` has none.
VARIANT_FIELDS: Final[dict[str, str]] = {
    "character.died": "cause",
    "title.passed": "reason",
    "opinion.formed": "reason",
    "house.founded": "origin",
    "war.declared": "kind",
    "war.ended": "outcome",
    "army.disbanded": "reason",
    "army.deserted": "reason",
    "treasury.transferred": "reason",
    "province.famine": "cause",
    "treasury.inherited": "reason",
    "marriage.arranged": "purpose",
    "monster.culled": "by",
    "alliance.ended": "reason",
    "alliance.broken": "reason",
}

#: Detail flags that select a ``<type>.<flag>`` template when true (a renewed alliance).
FLAG_VARIANTS: Final[dict[str, str]] = {"alliance.formed": "renewal"}

#: Detail that, when present and null, selects ``<summary key>.no_<detail>`` (a tribe that
#: displaced no one).
NULL_VARIANTS: Final[dict[str, str]] = {"tribe.settled": "displaced"}

#: Plain integer ids in details/params that name an entity, per event type: field -> kind.
#: (Actors normally supply these names; this covers ids that only appear in details.)
REF_FIELDS: Final[dict[str, dict[str, str]]] = {
    "character.appeared": {"character": "character", "house": "house"},
    "character.born": {
        "character": "character",
        "mother": "character",
        "father": "character",
        "house": "house",
    },
    "character.married": {"character": "character", "spouse": "character"},
    "character.fell_ill": {"character": "character"},
    "character.recovered": {"character": "character"},
    "character.died": {"character": "character"},
    "character.left_court": {"character": "character"},
    "house.founded": {
        "house": "house",
        "founder": "character",
        "parent_house": "house",
        "seat": "province",
    },
    "house.raised": {
        "house": "house",
        "founder": "character",
        "seat": "province",
        "title": "title",
        "granter": "character",
    },
    "house.extinct": {"house": "house", "last_member": "character", "into": "house"},
    "title.created": {"title": "title", "de_jure_liege": "title"},
    "title.passed": {"title": "title", "from": "character", "to": "character"},
    "war.declared": {"claimant": "character"},
    "army.raised": {"commander": "character"},
    "army.commander_named": {"army": "army", "commander": "character"},
    "treasury.bankrupted": {"ruler": "character"},
    "title.liege_changed": {"title": "title", "liege": "title", "previous": "title"},
    "regency.began": {"ward": "character", "regent": "character"},
    "regency.ended": {"ward": "character", "regent": "character"},
    "claim.gained": {"claimant": "character", "title": "title"},
    "opinion.formed": {"character": "character", "target": "character"},
}


#: Setting words, as in the engine's default vocabulary (a world may override them).
DEFAULT_VOCABULARY: Final[dict[str, str]] = {
    "hold": "Hold",
    "march": "March",
    "crown": "Crown",
    "crowned": "the Crowned",
    "house": "House",
    "offshoot": "offshoot",
}

#: Display text for enum-like detail values, per placeholder name.
VALUE_TEXT: Final[dict[str, dict[str, str]]] = {
    "quality": {
        "bountiful": "a bountiful",
        "normal": "an ordinary",
        "poor": "a poor",
        "failed": "a failed",
    },
    "reason": {
        "bountiful_harvest": "a bountiful harvest",
        "poor_harvest": "a poor harvest",
        "failed_harvest": "a failed harvest",
        "drift": "years of slow change",
    },
    "season": {
        "spring": "Spring",
        "summer": "Summer",
        "autumn": "Autumn",
        "winter": "Winter",
    },
    "cause": {
        "infancy": "in infancy",
        "illness": "of illness",
        "old_age": "of old age",
        "childbirth": "in childbirth",
        "mishap": "in a mishap",
        "battle": "in battle",
        "execution": "by execution",
        "murder": "by murder",
    },
    "illness": {
        "fever": "a fever",
        "wasting": "a wasting sickness",
        "flux": "the flux",
        "cough": "a racking cough",
    },
    "species": {
        "human": "human",
        "elder": "elder",
        "hillfolk": "hillfolk",
        "fangfolk": "fangfolk",
        "hornfolk": "hornfolk",
        "ooze": "ooze",
        "gnarl": "gnarl",
        "brute": "brute",
        "scaleling": "scaleling",
        "howler": "howler",
        "wyrm": "wyrm",
    },
    "sex": {"female": "female", "male": "male"},
    "law": {
        "eldest": "eldest-heir succession",
        "partition": "partition among the heirs",
    },
    "how": {"died": "died", "left_court": "left court", "line_moved": "passed into another house"},
    "house.founded:origin": {
        "genesis": "among the founding houses",
        "offshoot": "branching from an older house",
    },
    "character.appeared:origin": {
        "genesis": "was among the founding families",
        "lowborn_spouse": "came to court as a lowborn spouse",
        "raised": "was raised from the household",
        "wild": "rose out of the wild",
    },
    "regency.ended:reason": {
        "came_of_age": "as the ward came of age",
        "ward_died": "with the death of the ward",
        "regent_died": "with the death of the regent",
    },
    "army.marched:purpose": {
        "attack": "to attack",
        "intercept": "to intercept the enemy",
    },
    "building.completed:building": {
        "granary": "a granary",
        "market": "a market",
        "fort": "a fort",
        "barracks": "barracks",
        "shrine": "a shrine",
    },
    "prisoner.released:reason": {"battle": "after the battle", "peace": "at the peace"},
    "claim.gained:reason": {
        "conquered": "by conquest",
        "partition_share": "from a partition",
        "debt": "over an unpaid debt",
        "passed_over": "after being passed over",
        "escheat_kin": "as kin of the last holder",
        "tribe_seized": "after a tribe took it",
    },
    "opinion.formed:reason": {
        "passed_over": "passed over",
        "granted": "granted land",
        "dispossessed": "dispossessed",
        "aggression": "an unprovoked attack",
        "defaulted": "an unpaid debt",
    },
    "treasury.transferred:reason": {
        "tribute": "tribute",
        "ransom": "ransom",
        "dowry": "a dowry",
        "gift": "a gift",
    },
}

#: Placeholders whose value is itself a vocabulary key (``tier`` = "hold" | "march" | "crown").
VOCABULARY_VALUES: Final = frozenset({"tier"})

MISSING: Final = "?"

#: ``names(kind, id)`` returns a display name, or None if unknown.
NameLookup = Callable[[str, int], "str | None"]


class _Values(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return MISSING


class _SafeFormatter(string.Formatter):
    """Only plain ``{name}`` lookups: no attribute or index access, no format specs."""

    def get_field(self, field_name: str, args: Any, kwargs: Any) -> tuple[Any, str]:
        if not field_name.isidentifier() and field_name not in kwargs:
            return MISSING, field_name
        return kwargs[field_name], field_name

    def format_field(self, value: Any, format_spec: str) -> str:
        return _text(value)


_FORMATTER = _SafeFormatter()


def _text(value: Any) -> str:
    if value is None:
        return MISSING
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, list):
        return ", ".join(_text(v) for v in value)
    return str(value)


def _is_ref(value: Any) -> bool:
    return (
        isinstance(value, Mapping)
        and isinstance(value.get("kind"), str)
        and type(value.get("id")) is int
    )


def _name(kind: str, id_: int, names: NameLookup | None, given: Any = None) -> str:
    if isinstance(given, str) and given:
        return given
    if names is not None:
        try:
            found = names(kind, id_)
        except Exception:  # a broken lookup must not break the feed
            found = None
        if found:
            return found
    return f"{kind} #{id_}"


def humanize_type(event_type: str) -> str:
    """``"province.development_changed"`` -> ``"Province development changed"``."""
    words = event_type.replace(".", " ").replace("_", " ").split()
    return " ".join(words).capitalize() if words else MISSING


def _values(
    record: EventRecord, names: NameLookup | None, vocabulary: Mapping[str, str] | None
) -> _Values:
    values = _Values()
    words = {**DEFAULT_VOCABULARY, **(vocabulary or {})}
    for key, word in words.items():
        values[f"v_{key}"] = word
    ref_fields = REF_FIELDS.get(record.type, {})

    def put(source: Mapping[str, Any]) -> None:
        for key, value in source.items():
            if _is_ref(value):
                values[key] = _name(value["kind"], value["id"], names, value.get("name"))
            elif key in ref_fields and type(value) is int:
                values[key] = _name(ref_fields[key], value, names)
            else:
                values[key] = value

    put(record.details)
    if record.summary is not None:
        put(record.summary.params)
    by_kind: dict[str, str] = {}
    for actor in record.actors:
        name = _name(actor.kind, actor.id, names)
        values[actor.role] = name
        by_kind.setdefault(actor.kind, name)
    for kind, name in by_kind.items():
        if not isinstance(values.get(kind), str):
            values[kind] = name
    if record.place is not None:
        values["place"] = _name(record.place.kind, record.place.id, names)
    years = values.get("years")
    if record.type == "war.ended" and type(years) is int:
        values["years"] = _duration(years)
    for key in list(values):
        raw = values[key]
        if not isinstance(raw, str):
            continue
        if key in VOCABULARY_VALUES and raw in words:
            values[key] = words[raw]  # tier "march" -> the world's word for it
            continue
        table = VALUE_TEXT.get(f"{record.type}:{key}") or VALUE_TEXT.get(key)
        if table is not None and raw in table:
            values[key] = table[raw]
    return values


def _duration(years: int) -> str:
    """A war's length: "within the year", "after 1 year", "after 3 years"."""
    if years < 1:
        return "within the year"
    return f"after {years} year" + ("" if years == 1 else "s")


def template_for(record: EventRecord) -> str | None:
    """The template used for ``record`` (see rule 1 in the module docstring), or None."""
    null_field = NULL_VARIANTS.get(record.type)
    if (
        null_field is not None
        and null_field in record.details
        and record.details[null_field] is None
    ):
        key = record.summary.key if record.summary is not None else record.type
        found = SUMMARY_TEMPLATES.get(f"{key}.no_{null_field}")
        if found is not None:
            return found
    if record.summary is not None:
        parts = record.summary.key.split(".")
        while len(parts) >= 2:
            candidate = ".".join(parts)
            if candidate == record.type:
                break  # the plain type template comes after the variant lookup below
            found = SUMMARY_TEMPLATES.get(candidate)
            if found is not None:
                return found
            parts.pop()
    flag = FLAG_VARIANTS.get(record.type)
    if flag is not None and record.details.get(flag) is True:
        found = SUMMARY_TEMPLATES.get(f"{record.type}.{flag}")
        if found is not None:
            return found
    field = VARIANT_FIELDS.get(record.type)
    if field is not None:
        variant = record.details.get(field)
        if record.summary is not None and variant is None:
            variant = record.summary.params.get(field)
        if isinstance(variant, str):
            found = SUMMARY_TEMPLATES.get(f"{record.type}.{variant}")
            if found is not None:
                return found
    return SUMMARY_TEMPLATES.get(record.type)


def render_summary(
    record: EventRecord,
    names: NameLookup | None = None,
    vocabulary: Mapping[str, str] | None = None,
) -> str:
    """One line of plain English for ``record``. Never raises."""
    try:
        values = _values(record, names, vocabulary)
        template = template_for(record)
        if template is None:
            line = humanize_type(record.type)
            if "place" in values:
                line += f" at {values['place']}"
            return line + "."
        return _FORMATTER.vformat(template, (), values)
    except Exception:
        return humanize_type(getattr(record, "type", "")) + "."


def templates_document() -> dict[str, Any]:
    """The templates as one JSON document, for non-Python viewers."""
    return {
        "schema": SUMMARY_TEMPLATES_SCHEMA,
        "schema_version": SUMMARY_TEMPLATES_SCHEMA_VERSION,
        "missing": MISSING,
        "templates": dict(SUMMARY_TEMPLATES),
        "value_text": {k: dict(v) for k, v in VALUE_TEXT.items()},
        "variant_fields": dict(VARIANT_FIELDS),
        "flag_variants": dict(FLAG_VARIANTS),
        "null_variants": dict(NULL_VARIANTS),
        "ref_fields": {k: dict(v) for k, v in REF_FIELDS.items()},
        "default_vocabulary": dict(DEFAULT_VOCABULARY),
        "rules": __doc__.split("How a line is rendered (:func:`render_summary`):", 1)[1].strip()
        if __doc__
        else "",
    }
