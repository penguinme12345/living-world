"""Headless simulation core.

Rules (enforced by tests/test_boundaries.py, see tools/check_boundaries.py):
* no rendering, GUI or web-server imports, and never ``livingworld.viewers`` or ``livingworld.api``
  (D-09);
* no stdlib ``random``/``secrets``, no numpy global RNG and no wall-clock time: every system draws
  from its own seeded stream so a seed always replays the same world (D-04).

Entry points: ``Simulation`` (create/open/step/run_until/save) and ``WorldConfig``.
"""

from livingworld.engine.config import WorldConfig
from livingworld.engine.loop import HashChain, Simulation, StepResult, hash_chain, rebuild_from_log

__all__ = [
    "HashChain",
    "Simulation",
    "StepResult",
    "WorldConfig",
    "hash_chain",
    "rebuild_from_log",
]
