# Step 3 gate benchmark

20 seeds (1-20) x 300 years, `--jobs 2`, default world config, after the re-review fixes.
Command: `python -m livingworld.metrics run --seeds 20 --years 300 --jobs 2 --out out/gate
--generated-at none`. Min, mean and max are over the per-seed values; Headline is the value the
gate judges (worst seed, or the mean, per the metric's aggregation).

## Verdict

**Step 3 gate: PASS**, against the plan's wording "each run has at least three of each
story-beat type" measured per seed over 300 years. The six types are betrayal, usurpation, a
ruler assassinated, dynasty extinction, comeback and fall of a great realm. The fewest in any
run is 3 (seed 6, usurpation), so `story_beats_min_per_type` is 1.0 per century at its band
floor on the worst seed; every other seed has 4 or more. All 18 gate metrics are in band on
every seed. The overall status stays `incomplete` only because Step 4+ metrics are pending.
`event_type_max_share` worst seed 0.234 (limit 0.30, bookkeeping excluded).

Speed: the headline `turns_per_second` is the slowest seed of the two-job run (109.8). A
single-seed, single-job 300-year run gave **114 turns/s**. Both clear the 100 floor.

## Story-beat minimum per seed (fewest of the six types in the 300-year run; need 3)

| Seed | Fewest | Rarest type |
|---|---|---|
| 1 | 6 | usurpation |
| 2 | 8 | comeback |
| 3 | 9 | usurpation |
| 4 | 7 | usurpation |
| 5 | 8 | usurpation |
| 6 | 3 | usurpation |
| 7 | 7 | usurpation |
| 8 | 11 | comeback |
| 9 | 5 | betrayal |
| 10 | 8 | betrayal |
| 11 | 6 | usurpation |
| 12 | 10 | betrayal |
| 13 | 11 | betrayal |
| 14 | 6 | usurpation |
| 15 | 10 | betrayal |
| 16 | 12 | comeback |
| 17 | 8 | comeback |
| 18 | 11 | comeback |
| 19 | 4 | comeback |
| 20 | 9 | usurpation |

## Gate metrics

| Metric | Min | Mean | Max | Headline | Band | Verdict |
|---|---|---|---|---|---|---|
| `determinism_replay_match` | 1.000 | 1.000 | 1.000 | 1.0 | 1.0..1.0 | in_band |
| `turns_per_second` | 109.800 | 123.305 | 174.300 | 109.8 | 50.0.. | in_band |
| `event_type_max_share` | 0.193 | 0.209 | 0.234 | 0.2336 | ..0.3 | in_band |
| `province_count` | 184.000 | 192.850 | 198.000 | 184.0 | 150.0..300.0 | in_band |
| `reign_length_mean` | 20.920 | 22.669 | 25.110 | 22.67 | 12.0..30.0 | in_band |
| `houses_churn` | 32.000 | 48.950 | 69.000 | 32.0 | 1.0.. | in_band |
| `titles_without_holder` | 0.000 | 0.000 | 0.000 | 0.0 | ..0.0 | in_band |
| `orphaned_vassals` | 0.000 | 0.000 | 0.000 | 0.0 | ..0.0 | in_band |
| `event_type_variety` | 62.330 | 63.748 | 65.330 | 63.748 | 12.0.. | in_band |
| `realm_max_map_share_years` | 0.000 | 0.650 | 11.000 | 11.0 | ..50.0 | in_band |
| `border_changes_last_century` | 36.000 | 53.950 | 75.000 | 36.0 | 10.0.. | in_band |
| `treasury_income_ratio_p05` | 1.629 | 2.146 | 2.321 | 1.629 | -3.0.. | in_band |
| `treasury_income_ratio_p95` | 2.964 | 3.179 | 3.770 | 3.77 | ..5.0 | in_band |
| `wars_per_50y` | 8.000 | 10.750 | 13.667 | 10.75 | 1.0..15.0 | in_band |
| `revolts_per_50y` | 10.167 | 15.508 | 22.667 | 15.508 | 1.0.. | in_band |
| `successful_plots_per_50y` | 4.500 | 7.392 | 11.167 | 7.392 | 1.0.. | in_band |
| `succession_crises_per_50y` | 4.000 | 5.700 | 8.333 | 5.7 | 1.0.. | in_band |
| `story_beats_min_per_type` | 1.000 | 2.650 | 4.000 | 1.0 | 1.0.. | in_band |

## Informational metrics

| Metric | Min | Mean | Max | Headline | Band | Verdict |
|---|---|---|---|---|---|---|
| `events_per_year` | 176.360 | 196.439 | 217.030 | 196.44 | .. | no_band |
| `reign_length_short_share` | 0.046 | 0.080 | 0.121 | 0.08 | ..0.25 | in_band |
| `houses_founded_per_century` | 10.670 | 16.318 | 23.000 | 16.32 | 10.0..40.0 | in_band |
| `houses_extinct_per_century` | 34.330 | 38.816 | 44.670 | 38.82 | 10.0..40.0 | in_band |
| `houses_alive` | 43.000 | 64.250 | 85.000 | 64.25 | .. | no_band |
| `realm_count` | 11.000 | 19.500 | 31.000 | 19.5 | .. | no_band |
| `characters_alive` | 250.000 | 433.300 | 658.000 | 433.3 | .. | no_band |
| `war_realm_year_share` | 0.062 | 0.078 | 0.099 | 0.078 | 0.05..0.6 | in_band |
| `bankruptcies_per_century` | 0.000 | 0.283 | 1.000 | 0.283 | .. | no_band |
| `event_family_max_share` | 0.359 | 0.371 | 0.395 | 0.3952 | ..0.4 | in_band |
| `alliances_formed_per_century` | 18.667 | 25.100 | 35.000 | 25.1 | 3.0..60.0 | in_band |
| `political_marriages_per_century` | 45.000 | 57.667 | 76.333 | 57.667 | .. | no_band |
| `call_refusal_share` | 0.095 | 0.316 | 0.490 | 0.316 | 0.05..0.5 | in_band |
| `uprisings_per_50y` | 8.667 | 12.192 | 16.500 | 12.192 | .. | no_band |
| `revolt_success_share` | 0.255 | 0.356 | 0.437 | 0.356 | 0.2..0.8 | in_band |
| `plot_discovery_share` | 0.236 | 0.300 | 0.402 | 0.3 | 0.2..0.7 | in_band |
| `murders_per_century` | 9.000 | 14.750 | 22.333 | 14.75 | 0.5..15.0 | in_band |
| `secrets_learned_per_century` | 36.667 | 46.017 | 64.667 | 46.017 | .. | no_band |
| `betrayals_per_century` | 1.667 | 3.983 | 7.333 | 3.983 | 1.0.. | in_band |

## Notes

- Betrayals average about 4 per century (informational target about 1, soft ceiling 8); murders
  average 14.8 per century (ceiling 15) after lowering the scheme start chance to 0.025.
- Assassination now counts only a murdered ruler (March or Crown holder).
- The fall of a great realm is read from yearly `realm.year_tallied` sizes (a polity of 12+
  provinces that loses 40% of its peak), so uprisings and unions count.
