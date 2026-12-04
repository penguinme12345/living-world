from __future__ import annotations

import numpy as np
import pytest

from livingworld.engine import WorldConfig
from livingworld.engine.config import province_window
from livingworld.engine.rng import rng_for, stream_key


def test_stream_key_is_stable_across_processes() -> None:
    # A fixed value: BLAKE2b, never Python's salted hash().
    assert stream_key("development") == stream_key("development")
    assert stream_key("development") != stream_key("harvest")
    # Pinned values: a change here silently changes every world, so it must be deliberate.
    assert stream_key("calendar") == 0xD04F99C4BA04D949
    assert int(rng_for(1, "harvest", 0).integers(0, 10**9)) == 538407537


def test_rng_for_is_deterministic_and_streams_are_independent() -> None:
    a = rng_for(7, "harvest", 37).random(5)
    b = rng_for(7, "harvest", 37).random(5)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, rng_for(7, "harvest", 38).random(5))
    assert not np.array_equal(a, rng_for(7, "development", 37).random(5))
    assert not np.array_equal(a, rng_for(8, "harvest", 37).random(5))


def test_rng_for_rejects_negative() -> None:
    with pytest.raises(ValueError):
        rng_for(-1, "x")
    with pytest.raises(ValueError):
        rng_for(1, "x", -1)


def test_config_defaults_and_hash() -> None:
    c = WorldConfig(seed=3)
    assert (c.width, c.height, c.province_target, c.realm_count, c.culture_groups) == (
        240,
        160,
        200,
        12,
        3,
    )
    assert c.config_hash() == WorldConfig(seed=3).config_hash()
    assert c.config_hash() != WorldConfig(seed=4).config_hash()
    assert c.world_id.startswith("seed-3-")
    assert WorldConfig.from_dict(c.to_dict()) == c
    assert province_window(200) == (150, 300)


@pytest.mark.parametrize(
    "bad",
    [
        {"seed": -1},
        {"seed": 1, "width": 10},
        {"seed": 1, "land_fraction": 0.95},
        {"seed": 1, "realm_count": 0},
        {"seed": 1, "province_target": 3},
        {"seed": 1, "nonsense": 1},
    ],
)
def test_config_rejects(bad: dict[str, object]) -> None:
    with pytest.raises((ValueError, TypeError)):
        WorldConfig.from_dict(bad)
