"""Viewers: read-only front ends for the headless engine (D-09, D-10).

Import rule (enforced by ``tools/check_boundaries.py`` and ``tests/test_boundaries.py``): code in
this package imports from livingworld only ``livingworld.contracts`` (and ``livingworld.viewers``
itself). Never the engine, eventlog, metrics or minds internals. See README.md.

Step 0 has no viewer yet; the debug viewer arrives in Step 1 and the frontend choice is Step 8.
"""
