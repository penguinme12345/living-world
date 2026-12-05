"""Registration of the Step 2 event types (catalogue: docs/event-types.md).

One place so each type's owner and allowed emitters (``also``) are easy to audit.
"""

from __future__ import annotations

from livingworld.engine.events import EventType, register
from livingworld.engine.people import reducers as r

register(
    EventType(
        "character.appeared",
        "genesis",
        r.character_appeared,
        also=("court", "succession", "wildlife"),
    )
)
register(EventType("character.born", "family", r.character_born))
register(
    EventType("character.married", "genesis", r.character_married, also=("court", "diplomacy"))
)
register(EventType("character.fell_ill", "health", r.character_fell_ill))
register(EventType("character.recovered", "health", r.character_recovered))
register(
    EventType(
        "character.died",
        "health",
        r.character_died,
        also=("family", "military", "intrigue", "instability"),
    )
)
register(EventType("character.left_court", "court", r.character_left_court))
register(EventType("house.founded", "genesis", r.house_founded, also=("succession", "court")))
register(EventType("house.raised", "court", r.house_raised, also=("succession", "wildlife")))
register(EventType("house.line_moved", "succession", r.house_line_moved))
register(
    EventType(
        "house.extinct",
        "health",
        r.house_extinct,
        also=("family", "court", "succession", "military", "intrigue", "instability"),
    )
)
register(EventType("title.created", "genesis", r.title_created, also=("instability",)))
register(
    EventType(
        "title.passed",
        "genesis",
        r.title_passed,
        also=("succession", "court", "war", "instability", "intrigue", "wildlife"),
    )
)
register(
    EventType(
        "title.liege_changed",
        "succession",
        r.title_liege_changed,
        also=("genesis", "court", "war", "instability"),
    )
)
register(EventType("regency.began", "succession", r.regency_began))
register(EventType("regency.ended", "succession", r.regency_ended))
register(
    EventType(
        "claim.gained",
        "succession",
        r.claim_gained,
        also=("war", "intrigue", "instability", "wildlife"),
    )
)
register(
    EventType(
        "opinion.formed",
        "succession",
        r.opinion_formed,
        also=("court", "war", "economy", "diplomacy", "instability", "intrigue", "wildlife"),
    )
)
register(EventType("crowd.year_tallied", "crowd", r.crowd_year_tallied, bookkeeping=True))
register(EventType("province.unrest_rose", "crowd", r.province_unrest_rose))
