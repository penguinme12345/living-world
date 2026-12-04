"""Shared world configs for backend tests (import as ``from tests.worlds import ...``)."""

from __future__ import annotations

from typing import Any

from livingworld.engine import WorldConfig

#: A small world (about 40 provinces, 4 realms) for tests that do not measure worldgen itself.
SMALL: dict[str, Any] = {
    "width": 96,
    "height": 64,
    "province_target": 40,
    "min_province_cells": 20,
    "realm_count": 4,
}


def small_config(seed: int = 1, **overrides: Any) -> WorldConfig:
    return WorldConfig(seed=seed, **{**SMALL, **overrides})
