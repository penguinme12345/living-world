"""Plain-English text for events, rendered on read (never stored as truth).

Stdlib only and pure data, so the same templates can be exported as JSON for a Godot or web
frontend (``schemas/summary_templates.json``, written by ``tools/export_schemas.py``).

How a line is rendered (:func:`render_summary`):

1. Pick the template for ``summary.key``, else for ``type``. Unknown keys get a generic line
   built from the type ("Dragon awaken at Vell"), so new event types never break a viewer.
2. Build the placeholder values, later steps overriding earlier ones:
   ``details`` -> ``summary.params`` -> each actor under its ``role`` and its ``kind`` ->
   ``place``. Entity references (actors, place, ``{"kind", "id"}`` objects in params/details)
   become names via the ``names`` callback, a ``"name"`` key in the ref, or ``"<kind> #<id>"``.
3. Values with an entry in :data:`VALUE_TEXT` are replaced by their display text
   (``"failed"`` -> ``"a failed"``); unknown values stay as they are.
4. Missing placeholders render as ``?``. Rendering never raises.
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
}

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


def _values(record: EventRecord, names: NameLookup | None) -> _Values:
    values = _Values()

    def put(source: Mapping[str, Any]) -> None:
        for key, value in source.items():
            if _is_ref(value):
                values[key] = _name(value["kind"], value["id"], names, value.get("name"))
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
        if not isinstance(values.get(kind), str) or kind not in {a.role for a in record.actors}:
            values[kind] = name
    if record.place is not None:
        values["place"] = _name(record.place.kind, record.place.id, names)
    for key, table in VALUE_TEXT.items():
        raw = values.get(key)
        if isinstance(raw, str) and raw in table:
            values[key] = table[raw]
    return values


def template_for(record: EventRecord) -> str | None:
    key = record.summary.key if record.summary is not None else record.type
    return SUMMARY_TEMPLATES.get(key) or SUMMARY_TEMPLATES.get(record.type)


def render_summary(record: EventRecord, names: NameLookup | None = None) -> str:
    """One line of plain English for ``record``. Never raises."""
    try:
        values = _values(record, names)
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
        "rules": __doc__.split("How a line is rendered (:func:`render_summary`):", 1)[1].strip()
        if __doc__
        else "",
    }
