# Worldgen reuse check (Step 0)

Source checked: `civsim/worldgen.py` in github.com/penguinme12345/civilization-machine-learning-simulator (172 lines).

## What it does
- `generate_world()` makes 2D fields from `rng.random()` smoothed by a 3×3 box blur (`_smooth_field`, 1 to 3 passes): fertility, mineral, disaster risk.
- Water is a separate smoothed noise field thresholded at 0.62 (scattered lakes, not seas or rivers).
- Biome is a threshold of `0.65 * fertility + 0.35 * not_water` into desert / tundra / hills / forest / plains.
- `spawn_civilizations()` places starting civs; tied to the old civ model, not reusable.

## What it doesn't have
No elevation, no rivers, no coastline or sea level, no provinces or adjacency graph. Biomes don't follow geography (tundra next to desert is possible).

## Verdict (decision D-17)
Reuse only the box-blur idea. Step 1 writes a new generator:
1. Elevation from layered (multi-octave) value noise, smoothed.
2. Sea level gives ocean, coast flags and land.
3. Rivers: flow each land cell downhill to the sea, mark cells whose accumulated flow passes a threshold.
4. Moisture from distance to sea and rivers; fertility from moisture, elevation and rivers.
5. Provinces: seed points on land, grow regions, build the neighbour graph with coast/river flags (150 to 300 provinces).

All of it seeded from the world seed through the worldgen RNG stream, numpy only, no rendering.
