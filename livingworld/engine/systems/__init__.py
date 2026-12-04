"""Systems and the fixed monthly order (documented in docs/engine-loop.md).

At world creation, once:  genesis      -> world.created, realm.founded x realm_count
Every turn (one month), in this order:
  1. calendar     -> calendar.year_began (month 1), calendar.season_began (months 3, 6, 9, 12)
  2. harvest      -> province.harvest (month 9 only; bountiful / poor / failed outcomes only)
  3. development  -> province.development_changed (harvest reactions, then slow drift)

Each system gets its own RNG stream per turn (``rng_for(seed, NAME, turn)``), so adding or
reordering systems never changes another system's draws.
"""

from __future__ import annotations

from types import ModuleType

from livingworld.engine.systems import calendar, development, genesis, harvest

ORDER: tuple[ModuleType, ...] = (calendar, harvest, development)
GENESIS: ModuleType = genesis

__all__ = ["GENESIS", "ORDER"]
