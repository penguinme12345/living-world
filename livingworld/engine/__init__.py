"""Headless simulation core.

Rules (enforced by tests/test_boundaries.py, see tools/check_boundaries.py):
* no rendering, GUI or web-server imports, and never ``livingworld.viewers`` (D-09);
* no stdlib ``random``/``secrets`` and no wall-clock time: every system draws from its own
  seeded RNG so a seed always replays the same world (D-04).
"""
