"""Systems and the fixed monthly order (documented in docs/engine-loop.md).

At world creation, once:  genesis      -> world.created, realm.founded x realm_count
Every turn (one month), in this order:
  1. calendar     -> calendar.year_began (month 1), calendar.season_began (months 3, 6, 9, 12)
  2. harvest      -> province.harvest (month 9 only; bountiful / poor / failed outcomes only)
  3. development  -> province.development_changed (harvest reactions, then slow drift)
  4. crowd        -> crowd.year_tallied, province.unrest_rose (month 9, after the harvest)
  5. health       -> character.fell_ill / recovered / died (and house.extinct)
  6. family       -> character.born (childbirth deaths)
  7. succession   -> title.passed, claims, regencies for this turn's deaths
  8. court        -> marriages, left_court, grants of excess land, raised houses

Each system gets its own RNG stream per turn (``rng_for(seed, NAME, turn)``), so adding or
reordering systems never changes another system's draws.
"""

from __future__ import annotations

from types import ModuleType

from livingworld.engine.people import events as _people_events  # noqa: F401  registers types
from livingworld.engine.politics import events as _politics_events  # noqa: F401
from livingworld.engine.systems import (
    calendar,
    court,
    crowd,
    development,
    diplomacy,
    economy,
    essence,
    family,
    genesis,
    harvest,
    health,
    instability,
    intrigue,
    military,
    succession,
    war,
    wildlife,
)

ORDER: tuple[ModuleType, ...] = (
    calendar, harvest, development, crowd, economy, war, military, intrigue, health, family,
    succession, court, diplomacy, instability, wildlife, essence,
)  # fmt: skip
GENESIS: ModuleType = genesis

__all__ = ["GENESIS", "ORDER"]
