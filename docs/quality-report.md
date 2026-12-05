# World-quality report

*Step 0 deliverable (D-08). The format is defined in `livingworld/contracts/quality.py`; the
metric list and proposed bands live in `livingworld/metrics/registry.py`. A test keeps this page
and the registry in sync: every metric has a `###` section here.*

Every simulation change is judged by this report, run headless across many seeds. If a change
makes the numbers worse, it doesn't ship.

## Status of the bands

**Every band below is a proposal** (`band_confirmed: false`) until Jay confirms it in
`02-DECISIONS.md`. Numbers come from the plan's gates where the plan gives one, otherwise from
reasoning noted under each metric. Expect to retune after the first real runs.

## Commands

```
uv run python -m livingworld.metrics run --seeds 5 --years 50 --out out/   # measure seeds 1..5
uv run python -m livingworld.metrics run --seed-list 3,9,27 --years 300     # explicit seeds
uv run python -m livingworld.metrics run --set width=320 --set height=200   # config overrides
uv run python -m livingworld.metrics                 # empty report (no values) to out/
uv run python -m livingworld.metrics --out PATH      # write elsewhere
uv run python -m livingworld.metrics --generated-at none   # omit the timestamp
uv run python -m livingworld.metrics --validate [PATH]     # check a report file
uv run python -m livingworld.metrics --list          # print the registry
```

`run` (Step 1, `livingworld/metrics/harness.py`) generates and runs each seed headless in
memory, prints one line per seed and writes the report; `--out DIR/` writes
`DIR/quality-report.json`. It exits 1 if an active gate metric is out of band. Per seed it:

1. times a `--years` run (events committed every 12 turns; worldgen not timed), counts events by
   type and replays the log through the reducers (must reproduce the live state hash);
2. runs the first 120 turns twice more, chaining after every turn the state hash and the
   canonical JSON of that turn's events; both chains and map hashes must be equal;
3. saves a third run at turn 37, reopens it and continues to turn 120; state hash and event-log
   digest must equal the unbroken chain's.

Without `run` the command writes a valid report with no values: Step 1 metrics are `active`
with verdict `no_value`, the rest `pending`.

## File format (schema_version 1)

JSON, UTF-8, sorted keys, no NaN/Infinity. Top level:

| Field | Type | Notes |
|---|---|---|
| `schema` | str | always `"livingworld.quality_report"` |
| `schema_version` | int | `1`. Readers accept only versions they know; adding an optional field does not bump it |
| `engine_version` | str | `livingworld.__version__` |
| `generated_at` | str or null | ISO-8601 UTC. Excluded from comparisons (`comparable_dict()`) |
| `run` | object | `seeds` (list of int), `years`, `turns_per_year` (12), `git_commit`, `config_hash` |
| `metrics` | list | one object per metric (definition and result together), registry order |
| `summary` | object | counts and the overall result |
| `notes` | list of str | free text |

Each metric object: `name`, `label`, `description`, `how_computed`, `unit`, `aggregation`,
`introduced_in_step`, `status` (`active`/`pending`), `target` (`{min, max}` or null; null side =
unbounded; bounds inclusive), `band_confirmed`, `gate`, `value` (number or null), `per_seed`
(list of `{seed, value}`), `verdict`, `detail` (free-form object).

Units, aggregations and statuses are open strings: viewers show unknown values as-is.

### Verdicts (`compute_verdict(value, target)`)

| Verdict | Meaning |
|---|---|
| `no_value` | nothing measured (checked first) |
| `no_band` | measured, but there is no target band |
| `low` / `high` | below `target.min` / above `target.max` |
| `in_band` | within the band (inclusive) |

### Summary (`compute_summary(metrics)`)

- `pending` counts metrics whose status is not `active`. `in_band`, `out_of_band` (low or high),
  `no_band` and `no_value` count **active** metrics only; an active metric with a verdict this
  reader doesn't recognise counts as `no_value`.
- `overall`:
  - `fail` if any active gate metric is `low` or `high`;
  - otherwise `incomplete` if any gate metric is still pending, any active gate metric is
    `no_value` (or has an unrecognised verdict), or there are no active gate metrics at all;
  - otherwise `pass`.
- So every report says `incomplete` (or `fail`) until the last gate metric in the registry
  becomes active; in Step 1 a healthy run is `incomplete` with every active gate `in_band`.

## Aggregations

`mean_over_seeds`, `max_over_seeds` (worst seed for "must stay below" metrics),
`min_over_seeds` (worst seed for "must stay above" metrics), `fraction_of_seeds` (share of seeds
where something happened), `all_seeds` (1 only if every seed passes; for a banded count such
as `province_count`, the seed furthest outside the band, or closest to an edge when all are
inside).

## Step 1: world skeleton
### `determinism_replay_match`

**Same seed replays identically.** Catches hidden nondeterminism (D-04).

- How computed: Per seed: run twice in memory, chaining the state hash and the events of each of the first 120 turns; 1 if both chains and map hashes match, the event log replayed through the reducers reproduces the live state hash, and save at turn 37 / reload / continue to turn 120 matches the unbroken run; else 0. Headline: minimum over seeds. `detail.failures` names what broke per seed; `detail.chain_heads` lists the final chain link per seed.
- Unit: `fraction`; aggregation: `all_seeds`; introduced in step 1; gate metric: yes
- Proposed band: min 1, max 1
- Why: Not negotiable: D-04 says a seed replays exactly. Anything below 1 is a bug.
### `turns_per_second`

**Headless speed.** Catches the engine becoming too slow for long runs and evolution.

- How computed: Simulated monthly turns divided by wall-clock seconds (perf_counter) of the headless loop, events committed every 12 turns, excluding worldgen and report writing. Headline: slowest seed. Step 4 relaxes the floor to 30.
- Unit: `turns_per_second`; aggregation: `min_over_seeds`; introduced in step 1; gate metric: yes (gating since Step 2)
- Proposed band: min 50, no upper bound
- Why: Step 2 gate asks for 50 turns/s headless (300 years = 3,600 turns, about 72 s per seed, so 20 seeds fit in a coffee break). Step 4 relaxes it to about 30 once beliefs exist.
### `event_type_max_share`

**Largest event-type share.** Catches one system dominating the world (the old CivSim was 88% war).

- How computed: Per seed: count events by type over the whole run, excluding bookkeeping types (`calendar.*`, `treasury.settled`, `realm.year_tallied`, listed in `detail.excluded_types`); largest count divided by the rest. `detail.top_type` names the type. Headline: worst seed.
- Unit: `share`; aggregation: `max_over_seeds`; introduced in step 1; gate metric: yes (a gate since the Step 3 gate pass)
- Proposed band: no lower bound, max 0.30
- Why: The old CivSim spent 88% of civ-turns at war. 30% (Step 3 decision) still lets one routine type lead (births and deaths are naturally common) without one system drowning the rest. Step 1 decided: bookkeeping (calendar) types are excluded, and
  the metric does not gate until Step 3, because Step 1 has only harvests and development
  changes (harvests are about 60% of the rest).
### `province_count`

**Provinces on the map.** Catches worldgen producing too coarse or too fragmented a map.

- How computed: Per seed: provinces generated with the default config (target 200; worldgen
  retries until the count is within 0.75x..1.5x of the target). Headline: the seed furthest
  outside the band, or the one closest to an edge when all are inside. `detail` has min and max.
- Unit: `count`; aggregation: `all_seeds`; introduced in step 1; gate metric: yes
- Proposed band: min 150, max 300
- Why: Step 1 decision: about 200 provinces on a 240x160 grid, enough for a dozen realms of 15-25
  provinces without the map turning into noise.
### `events_per_year`

**Events per year.** Informational: how busy the log is; `detail.by_type` splits it by type.

- How computed: All logged events (genesis included) divided by years simulated. Mean over
  seeds.
- Unit: `count_per_year`; aggregation: `mean_over_seeds`; introduced in step 1; gate metric: no
- Proposed band: none (informational)
- Why: Watches log growth and storage cost; later steps may give it a band.

## Step 2: people and houses
### `reign_length_mean`

**Mean reign length.** Catches rulers dying too fast (succession churn) or living forever.

- How computed: Mean length in years of completed reigns of March and Crown titles, read from the `title.passed` events in the log. A reign runs from a non-genesis `title.passed` to the next one for that title; genesis holders' reigns (start unknown) and reigns still running at the end are excluded. Mean over seeds.
- Unit: `years`; aggregation: `mean_over_seeds`; introduced in step 2; gate metric: yes
- Proposed band: min 12, max 30
- Why: Historical medieval monarchs averaged roughly 15 to 25 years on the throne (D-23). 12 to 30 leaves room for a game world while catching rulers who die every few years or live forever.
### `reign_length_short_share`

**Share of very short reigns.** Catches succession bugs that a healthy mean can hide.

- How computed: Completed reigns shorter than 2 years divided by all completed reigns.
- Unit: `share`; aggregation: `mean_over_seeds`; introduced in step 2; gate metric: no
- Proposed band: no lower bound, max 0.25
- Why: A healthy mean can hide a cluster of reigns that end almost at once (bad succession code). A quarter is generous.
### `houses_founded_per_century`

**Houses founded per century.** Informational: how fast new houses rise.

- How computed: Houses founded after genesis (offshoots and raised houses), times 100 / years simulated. About 130 houses exist at the start.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 2; gate metric: no
- Proposed band: 10 to 40 (informational, not a gate)
- Why: Cadet lines found a house only when a whole line (spouse, children) takes a March or higher title, or when a cadet's land passes to his own line, so churn stays slow enough to write a chronicle of one house. `band_confirmed` stays false.
### `houses_extinct_per_century`

**Houses extinct per century.** Informational: how fast houses die out.

- How computed: Houses with a `house.extinct` event, times 100 / years simulated. A house is extinct when its last living member in court dies or leaves court.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 2; gate metric: no
- Proposed band: 10 to 40 (informational, not a gate)
- Why: Same as houses_founded_per_century. The first century also counts the decline of the 130 genesis houses.
### `houses_churn`

**Houses founded and extinct (both happen).** Catches a frozen world: no house rising, or none ever dying out.

- How computed: Per seed, the smaller of the houses founded after genesis and the houses extinct. Headline: worst seed.
- Unit: `count`; aggregation: `min_over_seeds`; introduced in step 2; gate metric: yes
- Proposed band: min 1, no upper bound
- Why: The Step 2 gate: some houses die out while new ones rise, in every seed.
### `titles_without_holder`

**Titles without a living holder.** Catches succession leaving a title vacant.

- How computed: Yearly invariant sweep (`engine/people/invariants.py`): titles whose holder is missing, dead or out of court, summed over every sweep. Headline: worst seed.
- Unit: `count`; aggregation: `max_over_seeds`; introduced in step 2; gate metric: yes
- Proposed band: no lower bound, max 0
- Why: Step 2 gate: no title without a holder, ever.
### `orphaned_vassals`

**Orphaned vassal titles.** Catches broken liege chains.

- How computed: Yearly invariant sweep: non-Crown titles whose liege is missing, does not outrank them, has no living holder or does not lead to a Crown, summed over every sweep. `detail.other_violations` counts the other invariants (owner mismatch, dead spouse, index mismatch). Headline: worst seed.
- Unit: `count`; aggregation: `max_over_seeds`; introduced in step 2; gate metric: yes
- Proposed band: no lower bound, max 0
- Why: Step 2 gate: no orphaned vassals, ever.
### `houses_alive`

**Houses alive at the end.** Informational: houses with living members in court.

- How computed: Houses without an extinct turn when the run ends. Mean over seeds.
- Unit: `count`; aggregation: `mean_over_seeds`; introduced in step 2; gate metric: no
- Proposed band: none (informational)
- Why: Shows whether the house count stays steady.
### `realm_count`

**Independent realms at the end.** Informational: independent rulers.

- How computed: Distinct living holders of Crown titles when the run ends (one ruler of two Crowns is one realm, D-24 answer 3); `detail` has min and max.
- Unit: `count`; aggregation: `mean_over_seeds`; introduced in step 2; gate metric: no
- Proposed band: none (informational)
- Why: Step 3 gives realm turnover a band.
### `characters_alive`

**Characters alive in court at the end.** Informational: the simulated population, which drives speed.

- How computed: Living characters still in court when the run ends; `detail` has min and max.
- Unit: `count`; aggregation: `mean_over_seeds`; introduced in step 2; gate metric: no
- Proposed band: none (informational)
- Why: Court exit at 25 keeps this near 1,000.

## Step 3: the political world
### `event_type_variety`

**Distinct event types per century.** Catches worlds that only do a few things.

- How computed: Number of distinct event types (bookkeeping excluded) seen in each full 100-year window, averaged over windows and seeds.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 3; gate metric: yes
- Proposed band: min 12, no upper bound
- Why: Catches worlds that only do a handful of things. 12 distinct types per century is low once Step 3 adds war, plots, factions and diplomacy.
### `realm_max_map_share_years`

**Longest run above half the map.** Catches runaway empires.

- How computed: Longest consecutive stretch, in years, during which any single realm held more than 50% of provinces. Headline: worst seed.
- Unit: `years`; aggregation: `max_over_seeds`; introduced in step 3; gate metric: yes
- Proposed band: no lower bound, max 50
- Why: Step 3 gate verbatim: no realm holds more than half the map for more than 50 years. Guards against the old runaway blobs.
### `border_changes_last_century`

**Border changes in the final century.** Catches the frozen map (the old CivSim froze after turn 300).

- How computed: Number of province owner changes in the final 100 simulated years. Headline: quietest seed.
- Unit: `count`; aggregation: `min_over_seeds`; introduced in step 3; gate metric: yes
- Proposed band: min 10, no upper bound
- Why: Step 3 gate: borders still change in the final 100 years (the old map froze after turn 300). 10 owner changes is a low floor; tune after the first real runs.
### `treasury_income_ratio_p05`

**Treasury vs income, low tail.** Catches debt spiralling without consequence.

- How computed: Over all ruler-years: treasury divided by annual income; 5th percentile.
- Unit: `years_of_income`; aggregation: `min_over_seeds`; introduced in step 3a; gate metric: yes
- Proposed band: min -3, no upper bound
- Why: Step 3 gate: treasuries stay within a few years of income in both directions. -3 means debt of up to three years of income is allowed before it is a problem.
### `treasury_income_ratio_p95`

**Treasury vs income, high tail.** Catches meaningless hoards (money that never matters).

- How computed: Over all ruler-years: treasury divided by annual income; 95th percentile.
- Unit: `years_of_income`; aggregation: `max_over_seeds`; introduced in step 3a; gate metric: yes
- Proposed band: no lower bound, max 5
- Why: Same gate, upper side: hoards above five years of income mean money stopped mattering (the old CivSim's meaningless money).
### `wars_per_50y`

**Wars per 50 years.** Catches peace that never breaks, and war spam.

- How computed: Wars declared, times 50 / years simulated.
- Unit: `count_per_50y`; aggregation: `mean_over_seeds`; introduced in step 3b; gate metric: yes
- Proposed band: min 1, max 15
- Why: Step 3 gate: at least one war per 50 years on average. The upper bound of 15 catches war spam before the event-share metric does.
### `war_realm_year_share`

**Share of ruler-years at war.** Guards against the old CivSim's permanent war.

- How computed: War months times two sides, divided by the number of independent-ruler years (read from `realm.year_tallied`).
- Unit: `share`; aggregation: `mean_over_seeds`; introduced in step 3b; gate metric: no
- Proposed band: min 0.05, max 0.6
- Why: Realms spend time at peace as well as at war; at least some war, never most of the time.
### `bankruptcies_per_century`

**Bankruptcies per century.** Shows that debt has teeth without being the normal state.

- How computed: `treasury.bankrupted` events times 100 / years simulated.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 3a; gate metric: no
- Proposed band: none (informational)
- Why: A bankruptcy is a story; none ever means debt is unreachable, constant means money is broken.
### `event_family_max_share`

**Largest event-family share.** Catches one domain (the part of a type before the dot) dominating.

- How computed: Per seed: event counts grouped by family, excluding bookkeeping types; largest over the total. Headline: worst seed.
- Unit: `share`; aggregation: `max_over_seeds`; introduced in step 3; gate metric: no
- Proposed band: no lower bound, max 0.4
- Why: Step 3 decision (informational target 0.40): complements the per-type share, which cannot see a domain split across many types.
### `alliances_formed_per_century`

**Alliances formed per century.** Catches a world with no diplomacy, or one frozen into a web of pacts.

- How computed: `alliance.formed` events times 100 / years simulated.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 3c; gate metric: no
- Proposed band: min 3.0, max 60.0
- Why: Step 3 (Milestone B).
### `political_marriages_per_century`

**Marriages that change politics per century.** Informational: arranged marriages plus marriages that formed an alliance.

- How computed: (`marriage.arranged` + `alliance.formed`) times 100 / years simulated.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 3c; gate metric: no
- Proposed band: none (informational)
- Why: Step 3 (Milestone B).
### `call_refusal_share`

**Share of calls to arms refused.** Allies are neither automatic nor useless.

- How computed: `war.call_refused` over `war.call`.
- Unit: `share`; aggregation: `mean_over_seeds`; introduced in step 3c; gate metric: no
- Proposed band: min 0.05, max 0.5
- Why: Step 3 (Milestone B).
### `uprisings_per_50y`

**Uprisings per 50 years.** Informational: how often the crowd rises.

- How computed: `uprising.began` times 50 / years simulated.
- Unit: `count_per_50y`; aggregation: `mean_over_seeds`; introduced in step 3d; gate metric: no
- Proposed band: none (informational)
- Why: Step 3 (Milestone B).
### `revolt_success_share`

**Share of revolts that succeed.** Revolts are neither hopeless nor unstoppable.

- How computed: Resolved revolts (independence wars ended, uprisings resolved): those not ending in a defender victory or `uprising.crushed`, over all resolved.
- Unit: `share`; aggregation: `mean_over_seeds`; introduced in step 3d; gate metric: no
- Proposed band: min 0.2, max 0.8
- Why: Step 3 (Milestone B).
### `plot_discovery_share`

**Share of plots discovered.** Plots are neither always caught nor never.

- How computed: `scheme.discovered` over all closed schemes (discovered, succeeded, failed).
- Unit: `share`; aggregation: `mean_over_seeds`; introduced in step 3e; gate metric: no
- Proposed band: min 0.2, max 0.7
- Why: Step 3 (Milestone B).
### `murders_per_century`

**Murders per century.** Murder is a story, not a plague.

- How computed: `scheme.succeeded` with kind murder (the secret record; the public death shows only an apparent cause), times 100 / years simulated.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 3e; gate metric: no
- Proposed band: min 0.5, max 15.0
- Why: Step 3 (Milestone B).
### `secrets_learned_per_century`

**Secrets learned per century.** Informational: `secret.learned` events (discovery, rumour).

- How computed: `secret.learned` events times 100 / years simulated.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 3e; gate metric: no
- Proposed band: none (informational)
- Why: Step 3 (Milestone B).
### `revolts_per_50y`

**Revolts per 50 years.** Catches instability systems that never fire.

- How computed: Faction revolts plus uprisings started, times 50 / years simulated.
- Unit: `count_per_50y`; aggregation: `mean_over_seeds`; introduced in step 3d; gate metric: yes
- Proposed band: min 1, no upper bound
- Why: Step 3 gate: revolts happen at least once per 50 years.
### `successful_plots_per_50y`

**Successful plots per 50 years.** Catches intrigue that never succeeds.

- How computed: Schemes that reached their goal, times 50 / years simulated.
- Unit: `count_per_50y`; aggregation: `mean_over_seeds`; introduced in step 3e; gate metric: yes
- Proposed band: min 1, no upper bound
- Why: Step 3 gate: successful plots happen at least once per 50 years.
### `succession_crises_per_50y`

**Succession crises per 50 years.** Catches successions that are always smooth.

- How computed: Successions followed within 2 years by a claimant war or a partition revolt, times 50 / years simulated.
- Unit: `count_per_50y`; aggregation: `mean_over_seeds`; introduced in step 3d; gate metric: yes
- Proposed band: min 1, no upper bound
- Why: Step 3 gate: succession crises happen at least once per 50 years.
### `story_beats_min_per_type`

**Fewest story beats of any kind.** Catches story beat types that never happen.

- How computed: Per seed, count each of six beat types found by `metrics/stories.py` (betrayal, usurpation, a ruler assassinated, dynasty extinction, comeback, fall of a great realm), take the rarest and scale to a century. Headline: worst seed. The detectors are the ones the api serves.
- Unit: `count_per_century`; aggregation: `min_over_seeds`; introduced in step 3; gate metric: yes
- Proposed band: min 1, no upper bound
- Why: Step 3 gate (plan): each run has at least three of each story-beat type, so at least 1 per century in every seed.
### `betrayals_per_century`

**Betrayals and reversals per century.** Catches worlds that are too polite or predictable.

- How computed: Alliances ended by betrayal plus detected reversal beats, times 100 / years.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 3c; gate metric: no
- Proposed band: min 1, no upper bound
- Why: D-08 asks for betrayals and reversals at a steady rate. One per century is a floor, not a target.

## Step 4a: species and the wild
### `species_politically_relevant`

**Species that hold land at the end.** Catches a world that is humans only, or where every other people died out.

- How computed: per seed, the number of species with at least one living title holder at the end of the run; headline: mean over seeds.
- Unit: `count`; aggregation: `mean_over_seeds`; introduced in step 4a; gate metric: no
- Proposed band: min 4.0
- Why: Step 4 Milestone A: elder, hill and beast peoples and monster tribes must matter, not just exist.
### `species_max_share`

**Largest species share of living named characters.** Catches one people swallowing the world.

- How computed: per seed, the largest species' share of living named characters at the end; headline: worst seed.
- Unit: `share`; aggregation: `max_over_seeds`; introduced in step 4a; gate metric: no
- Proposed band: max 0.7
- Why: Step 4 Milestone A: humans stay the plurality, not the whole map.
### `tribes_settled_per_century`

**Monster tribes settled per century.** Checks monster tribes appear and are not a plague.

- How computed: `tribe.settled` events (genesis tribes included), times 100 / years simulated.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 4a; gate metric: no
- Proposed band: min 2.0, max 40.0
- Why: Step 4 Milestone A: a monster can found a nation, but the map is not overrun.
### `monsters_promoted_per_century`

**Wild monsters promoted per century.** Checks chiefs rise out of the wild, at a pace the world can bear.

- How computed: `monster.promoted` events times 100 / years simulated.
- Unit: `count_per_century`; aggregation: `mean_over_seeds`; introduced in step 4a; gate metric: no
- Proposed band: min 1.0, max 30.0
- Why: Step 4 Milestone A.

## Step 4: truth vs belief
### `false_belief_share`

**Share of false beliefs.** Catches the signature going quiet (no false beliefs) or turning to noise.

- How computed: Sampled yearly: beliefs held by living characters that contradict the event log, divided by all beliefs held; mean over samples.
- Unit: `share`; aggregation: `mean_over_seeds`; introduced in step 4; gate metric: yes
- Proposed band: min 0.05, max 0.3
- Why: Step 4: false beliefs must exist (5%) without the world turning to noise (30%). Both ends are guesses to tune with the first belief runs.
### `false_belief_decision_share`

**Decisions driven by false beliefs.** Checks false beliefs actually change what people do.

- How computed: Notable decisions whose deciding belief was false, divided by all notable decisions.
- Unit: `share`; aggregation: `mean_over_seeds`; introduced in step 4; gate metric: no
- Proposed band: min 0.02, max 0.2
- Why: Checks false beliefs actually change behaviour. 2 to 20% of notable decisions: enough to matter, not so many that nobody acts on the truth.
### `false_belief_war_runs`

**Runs with a war or murder from a false belief.** The core test: a war started by a lie, traceable to its origin.

- How computed: Fraction of seeds with at least one war or murder whose deciding belief was false and traces back to a lie, forgery or rumour distortion.
- Unit: `fraction`; aggregation: `fraction_of_seeds`; introduced in step 4; gate metric: yes
- Proposed band: min 0.5, no upper bound
- Why: Step 4 gate: in most runs a war or murder starts from a false belief that can be traced to its origin. "Most" read as at least half.

## Step 5: drama director
### `story_density`

**Years with live story threads.** Catches long stretches with nothing to watch.

- How computed: Share of simulated years in which at least 3 entities are above the director's interest threshold.
- Unit: `share`; aggregation: `mean_over_seeds`; introduced in step 5; gate metric: yes
- Proposed band: min 0.9, no upper bound
- Why: Step 5 gate: the director almost always has a few high-interest threads. "Almost always" read as 90% of years; "a few" as 3.
### `promoted_house_runs`

**Runs with a house founded by a promoted commoner.** Checks ordinary people can rise.

- How computed: Fraction of 300-year seeds where a promoted commoner's family founded a house.
- Unit: `fraction`; aggregation: `fraction_of_seeds`; introduced in step 5; gate metric: yes
- Proposed band: min 0.2, no upper bound
- Why: Step 5 gate: a house founded by a promoted commoner appears in some 300-year runs. "Some" read as at least 1 seed in 5.
### `lod_metric_drift`

**Metric drift with level of detail on.** Catches level-of-detail shortcuts changing the world's outcomes.

- How computed: Run the same seeds with LOD on and off; largest relative change among the other active metrics' headline values.
- Unit: `share`; aggregation: `max_over_seeds`; introduced in step 5; gate metric: yes
- Proposed band: no lower bound, max 0.1
- Why: Step 5 gate: LOD on vs off keeps quality metrics within an agreed tolerance. Proposed tolerance: 10%.

## Step 6 and later (sketched)
### `llm_valid_reply_rate`

**Valid LLM replies.** Catches illegal or unparseable protagonist choices.

- How computed: Replies that parse and name an action from the menu, divided by all LLM calls (before retry).
- Unit: `share`; aggregation: `min_over_seeds`; introduced in step 6; gate metric: yes
- Proposed band: min 0.95, no upper bound
- Why: Step 6 sketch gate: at least 95% valid replies. The Step 0 benchmark tells us whether this is realistic per model.
### `llm_decisions_per_century`

**LLM decisions per century.** Catches budget overruns (D-06: a few hundred per century).

- How computed: Protagonist LLM calls, times 100 / years simulated. Band set from the Step 0 benchmark.
- Unit: `count_per_century`; aggregation: `max_over_seeds`; introduced in step 6; gate metric: yes
- Proposed band: no lower bound, max 400
- Why: D-06: a few hundred protagonist decisions per simulated century. 400 is the proposed cap; the benchmark will adjust it.
### `doctrine_families_alive`

**Doctrine families alive.** Catches one strategy taking over (D-07).

- How computed: Distinct doctrine families with at least one living house at the end of the run.
- Unit: `count`; aggregation: `min_over_seeds`; introduced in step 7; gate metric: yes
- Proposed band: min 2, no upper bound
- Why: Step 7 sketch gate: at least two doctrine families survive. Guards against strategy monoculture (D-07).

## Open questions

1. Confirm or change every band above (STATUS: "Target bands for quality metrics", decide by
   Step 0).
2. Should bookkeeping event types (e.g. turn markers, births) count toward
   `event_type_max_share`? To decide in Step 1, when the first event types exist.
3. Should counts like houses per century be normalised per 100 provinces once map size varies?

## Step 3 gate verdict

Step 3 gate: **PASS** on 20 seeds x 300 years (see `docs/benchmarks/step3-gate.md`): every gate metric is in band, including `event_type_max_share` (<= 0.30), `event_type_variety` and `story_beats_min_per_type` (per seed, at least three of each of the six beat types in every 300-year run). The overall report status stays `incomplete` while Step 4+ metrics are pending.
