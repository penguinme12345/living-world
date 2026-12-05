# Engine loop (Steps 1 to 3b)

How a world is made, how a turn runs, what the event log holds and what "deterministic" means
here. Code: `livingworld/engine/`, `livingworld/eventlog/`, `livingworld/api/`.

## Creating a world

`Simulation.create(WorldConfig(seed=...), world_dir=None | path)`:

1. **Worldgen** (`engine/worldgen/`, `GENERATOR_VERSION = 2`), deterministic from the config.
   Fractal value noise with a continent falloff, sea level by quantile, sea/lake labelling,
   priority-flood depression filling, D8 flow and accumulation, rivers, moisture, temperature,
   terrain (`sea, lake, plains, forest, hills, mountains, marsh, saltflat, steppe`), fertility.
   Provinces: farthest-point seeds (denser on fertile land), Dijkstra growth whose borders follow
   ridges and rivers, small provinces merged, retried until the count is within 0.75x..1.5x of
   `province_target` (150..300 for the default 200). Names come from phonotactic templates
   with a blocklist (`engine/data/`). Version 2 (Step 3 names pass) gives different province names, and so a different `map_hash`, than version 1 for the same seed; worlds saved under version 1 still load (their static files are read from disk) but cannot be rebuilt from the log alone. Takes about 0.3-0.6 s at the default size.
2. **Genesis** (turn 0, before the first step): `world.created`, then `realm_count` (12)
   `realm.founded` events: ruler-less Crowns whose capitals are spread by farthest-point
   sampling over mainland provinces; every province joins the nearest capital by graph distance
   (islands by straight-line distance).
3. With a directory: the static files and a turn-0 checkpoint are written.

`WorldConfig` defaults: `width=240, height=160, land_fraction=0.48, province_target=200,
min_province_cells=40, river_quantile=0.97, realm_count=12, culture_groups=3, first_year=1`,
plus the `vocabulary` (setting words such as `crown`). Seeds are ints in 0..2**53-1. `config_hash()` is the sha256 of its
canonical JSON; `world_id = seed-<seed>-<hash[:8]>`.

## A turn

One turn is one month; 12 turns a year. `world.turn` counts **completed** turns; `step()` runs
turn index `t = world.turn`, whose events carry `turn=t` and `date=GameDate.from_turn(t)`
(turn 0 = year 1, month 1). Systems run in this fixed order (`engine/systems/__init__.py`):

| # | System | Emits | When |
|---|---|---|---|
| 1 | `calendar` | `calendar.year_began`, `calendar.season_began` | month 1; months 3, 6, 9, 12 |
| 2 | `harvest` | `province.harvest` | month 9, notable outcomes only |
| 3 | `development` | `province.development_changed` | reacting to this turn's harvests, then slow drift |
| 4 | `crowd` | `crowd.year_tallied`, `province.unrest_rose`, `province.famine` | month 9, after the harvest: the annual population tally |
| 5 | `economy` | `treasury.settled`, `realm.year_tallied`, `building.completed`, `loan.*`, `treasury.bankrupted` | quarterly accounts (months 3, 6, 9, 12), yearly tally, monthly building and credit decisions |
| 6 | `war` | `war.declared`, `war.ended`, `treasury.transferred`, `title.passed` (conquest), `title.liege_changed`, `claim.gained`, `opinion.formed`, `province.liberated`, `prisoner.released` | declarations every third month; peace (white, victory, forced exhaustion at 120 months) |
| 7 | `military` | `army.*`, `battle.fought`, `siege.*`, `prisoner.taken`, `character.died` (battle) | monthly: raising, routes, battles, sieges, upkeep and desertion; before `health` so battle deaths precede succession |
| 8 | `intrigue` | `scheme.*`, `secret.learned`, `blackmail.exacted`, `character.died` (murder, before `health` and `succession`), `claim.gained` (fabricated), `treasury.transferred`, `opinion.formed` | yearly decision to scheme (a roll recorded in `scheme.started`: success, end turn, discovery turn), monthly resolution, yearly leaks |
| 9 | `health` | `character.fell_ill`, `character.recovered`, `character.died`, `house.extinct` | monthly illness, old age and mishap rolls |
| 10 | `family` | `character.born`, `character.died` (childbirth), `house.extinct` | monthly birth rolls for married women |
| 11 | `succession` | `title.passed`, `regency.*`, `claim.gained`, `opinion.formed`, `house.founded`, `treasury.inherited` | resolves every title whose holder died this turn |
| 12 | `court` | `character.married`, `character.appeared`, `house.raised`, `character.left_court`, `title.passed` | matchmaking, lowborn spouses, grants, and leaving court |
| 13 | `diplomacy` | `marriage.arranged`, `alliance.*`, `war.call`, `war.joined`, `war.call_refused`, `treasury.transferred` (dowry), `character.married` | after `court`: rulers arrange dynastic marriages (months 3 and 9), pacts form from marriages, calls to arms answer the turn's `war.declared`; a joined ally raises its army in `military` next turn |
| 14 | `instability` | `faction.*`, `crisis.*`, `uprising.*`, `war.declared` (independence), `realm.founded`, `title.created`, `title.passed` (usurpation, independence, forfeit), `title.liege_changed`, `treasury.transferred` (gift) | after `diplomacy`: grievances, factions, ultimatums, claimant crises and peasant risings; all rolls are recorded in the event that starts the matter |

Genesis (`world.created`, `realm.founded`) is followed by `title.created` for every hold, march
and Crown, then houses and characters (`house.founded`, `character.appeared`,
`character.married`) and a genesis `title.passed` per title. The full Step 2 catalogue (actors,
details, summary params, key variants) is `docs/event-types.md`.

Pause and speed belong to viewers; the engine offers `step(n)` and `run_until(turn=, year=,
stop=, max_turns=)`.

## Events and reducers

Systems never assign state. They call `ctx.emit(type, actors=, place=, details=, caused_by=,
summary_params=)`, which builds a frozen `EventRecord` (schema_version 1), checks the type is
registered to the calling system, applies the type's **reducer** (the only code that changes
dynamic state), takes the next contiguous id and buffers the record. The buffer is written to
SQLite every `commit_every` turns (1 by default, 12 in the CLI and harness) and on save/close.
A failing reducer raises before an id is used.

Dynamic state: province `owner`, `development`, `population`, `unrest`; the realm list; and the
people state (`world.people`): characters, houses and titles, each an append-only list indexed
by id. Derived indexes (`living`, `ill`, `wards`, `House.members`, `Character.titles`) are
rebuilt on load and never hashed; code iterates them through `sorted()`. Static data is
read-only: a province's facts live in a frozen `ProvinceStatic` (`Province` exposes them as
read-only properties) and the grid arrays are non-writeable. Reducers validate the whole record
before mutating anything, so a rejected event leaves no partial state.

### Event catalogue

| Type | System | Reducer | details | Summary params |
|---|---|---|---|---|
| `world.created` | genesis | none | `seed, generator_version, config_hash, map_hash, width, height, provinces` | none |
| `realm.founded` | genesis | appends the realm (ids contiguous from 0), sets `owner` of `provinces` | `realm, name, tier ("crown"), capital, provinces[]` | none (text uses the realm actor and place) |
| `calendar.year_began` | calendar | none (bookkeeping) | `year` | `year` |
| `calendar.season_began` | calendar | none (bookkeeping) | `season, year` | `season, year` |
| `province.harvest` | harvest | none | `quality` (`bountiful`, `poor`, `failed`) | `quality` |
| `province.development_changed` | development | checks `from`, sets `to` | `from, to, reason` (`bountiful_harvest`, `poor_harvest`, `failed_harvest`, `drift`) | `from, to, reason` |

Actors: `realm.founded` has the realm as `subject`; a harvest and a development change have the
owning realm as `owner`. Places are provinces. `realm.founded` cites `world.created`; a harvest
reaction cites its harvest (`caused_by`).

Harvest: per province, `roll + 0.3 * (fertility - 0.5)`; below 0.02 failed, below 0.10 poor,
above 0.90 bountiful, otherwise no event. Development: a bountiful harvest gives +1 with
probability 0.5, poor -1 at 0.5, failed -1 at 0.9; then each province drifts one step toward
`1 + int(6 * fertility + coastal + river + 0.5)` (clamped 1..10) with probability 0.004 a month.

`text` is never stored: the api renders it at read time from `contracts/summaries.py` with the
current province and realm names. `EventStore.append` rejects a record whose `text` is set.

## People, species and demography (Step 2)

* **Species** (`engine/data/species.json`): lifespan, maturity age, fertility, habitat, magic
  affinity, interbreeding group. Defaults: human (70, 16, group `folk`), elder (200, 30, `folk`),
  hillfolk (90, 18, `stonekin`). `WorldConfig.species_mix` weights genesis people (humans only by
  default). Two characters may marry only inside one group; a child takes one parent's species.
* **Demography** (`engine/data/demography.json`): rates are written for lifespan 70 and scaled
  by `lifespan / 70` per species (Gompertz-style old-age mortality, monthly birth chance, illness
  onset and fatality). Illness outcome (`ends_turn`, `fatal`) is rolled when it starts and carried
  in the event, so replay needs no RNG. The tuning target is a mean reign of 12-30 years (D-23).
* **Succession** follows the culture law (`WorldConfig.culture_laws`): `eldest` or `partition`.
  Heir search: child lines, sibling lines, house members, then blood kin to depth 6. A minor heir
  takes the title under a regent chosen by the mind. With no heir a household man is raised.
* **Living** means alive and in court. Characters leave court at a fixed age and are no longer
  simulated (this bounds the population); their history stays in the log.
* Scripted choices (spouse, grantee, regent) live in `minds/scripted.py` and read the world only
  through `engine/knowledge.py`; `TruthKnowledge` returns the truth in Step 2.

## Randomness (D-04)

`rng_for(seed, name, turn)` = `Generator(PCG64(SeedSequence(entropy=seed,
spawn_key=(blake2b64(name), turn))))`. Every system gets a fresh stream per turn and every
worldgen stage its own stream (`worldgen.elevation`, `.moisture`, `.provinces`, `.names`,
`.development`). Adding, removing or reordering a system therefore never changes another
system's draws, and a save needs no RNG state. The boundary checker bans stdlib `random`,
numpy's global RNG and wall-clock calls in `engine`, `minds` and `api`.

## Save layout

```
<world_dir>/
  world.json     the checkpoint: schema livingworld.world_save v2 (v1 still loads, without the state-hash check), config, map_hash, turn,
                 next_event_id, state_hash and the dynamic state ("state": provinces, realms,
                 "people": characters, houses, titles as positional lists, and "politics": loans, wars, armies)
  map.npz        grid arrays (no pickle; written once at creation)
  static.json    province facts, borders, cultures, initial development (written once)
  events.sqlite  the event log (WAL): tables meta, events, event_actors, event_causes
```

A save is: flush buffered events, `PRAGMA wal_checkpoint(FULL)` (events durable in the database
file), write `world.json.tmp` (fsync), then **one** `os.replace` onto `world.json`. A crash at
any point before that replace leaves the previous save intact and openable (tested by simulated
crashes in `tests/engine/test_persist.py`). `os.replace` is retried with back-off on
`PermissionError` (Windows file locks). Loading verifies the map hash and the state hash. `Simulation.open` **rewinds**: events logged after the last checkpoint (an unsaved run)
are deleted, so the world continues exactly from its save. Dates are not stored in SQLite; they
are derived from `turn` and `meta.first_year`.

## Determinism: what is promised

- **Same seed, same platform, any `PYTHONHASHSEED`**: identical map hash, identical state hash
  after every turn and an identical event log (`hash_chain(config, turns)` chains the state
  hash and canonical event JSON of each turn). Gated in `tests/engine/test_gates.py` and by the
  `determinism_replay_match` metric.
- **Save at any turn, reload, continue** equals the unbroken run (gate: save at 37, continue to
  120).
- **Replay**: a fresh worldgen plus every logged event through the reducers reproduces the live
  state hash (`rebuild_from_log`).
- **Cross-OS / cross-numpy equality is informational only**: worldgen uses floating point, so
  a different libm or numpy may move a border cell. Saves record `numpy_version`.

## Viewer interface

Viewers import only `livingworld.contracts` and `livingworld.api`. The api is single-threaded,
headless and has no clock. A `LiveSession` or `WorldReader` belongs to the thread that created or
opened it (its SQLite connection refuses other threads, so a lock alone is not enough): a viewer
that serves HTTP runs one sim thread that makes every call, and request threads hand work to it.

- `LiveSession.create(seed, world_dir=None, **config_overrides)`, `LiveSession.open(dir)`:
  `advance(turns=1) -> int` (no read-back; returns the newest event id), `step(turns=1) ->
  EventPage`, `run_until(*, turn=None, year=None) -> EventPage`,
  `save() -> WorldInfo`, `save_as(dir) -> WorldInfo`, `turn`, `info() -> WorldInfo`,
  `map() -> MapSnapshot`, `state() -> StateSnapshot` (live), `close()`.
- `WorldReader.open(dir)`: `info()`, `map()`, `state()` from the last save (re-read when
  `world.json` changes); events live from the log. Safe while another process runs the world.
- Both: `events(after_id=0, limit=500, *, types=None, type_prefix=None, place=None,
  actor=None, truth=False) -> EventPage`, `recent(limit=50, *, place=None, truth=False) ->
  list[EventRecord]` (newest first), `event(id, *, truth=False) -> EventRecord | None`,
  `causes(id)`, `effects(id)`, `last_event_id()`.
- **Secrecy is owned by the api.** Every public read (`events`, `recent`, `event`, `causes`,
  `effects`, `character`, `characters`, `chronicle`, `politics`, `war`, `story_beats`/`beats`,
  `story_arcs`, `notable`) takes `truth: bool = False`. By default secret events are absent
  (a secret id is also dropped from any public event's `caused_by`), character opinions that rest
  on a secret and forged claims are hidden, `PoliticsSnapshot.schemes`/`.secrets` list only
  exposed ones, a murder's death shows only its apparent cause, and arcs, beats and goals are
  built from public events only. `truth=True` is the narrator/debug view. The engine helps:
  a murder's public `character.died` carries only the apparent cause and no secret `caused_by`
  (the secret `scheme.succeeded` points at it via `details.death`), and opinions that follow
  from a secret are secret events.
- `story_arcs` and `story_beats` are incremental: the reader keeps a builder per
  (kind, truth) and feeds only events logged since the last call.
  Every record carries `text`. Pages hold at most 5000 events; follow `next_after_id`.

## Economy and war (Step 3a, 3b)

Gold lives on the character (`Character.gold`, signed; negative is debt) and is changed only
by events (`treasury.settled` deltas, `building.completed`, `loan.*`, `treasury.transferred`,
`treasury.inherited`). Reducers never roll dice: every roll (battle luck, siege length, hold
raised) is recorded in the event. A war side is a *polity*: every Crown one ruler holds. War
score (-100..100, attackers' view) is maintained by the reducers from battle, siege and
occupation events; weariness is derived, not stored. Army positions are derived from the
recorded route and the turn, so marching costs two events per march, not one per month.
Tuning lives in `engine/data/politics.json`. Conquest at peace is `title.passed(reason=conquest)`
plus `title.liege_changed`; a Crown that loses its last province passes to the winner, so no
title is ever without a holder. Minds read the world only through `Knowledge` (typed helpers,
`believes(Fact)`), which later lets a mind see a false picture.

## Step 3 gate fixes

Secession cannot take the liege's capital and a new Crown gets a name no other Crown has.
Execution after a discovered plot needs jurisdiction (the plotter is the discoverer's sworn man or
house kin); otherwise the discoverer only holds a grudge. Kin of an executed plotter gain a public
`kin_executed` grudge; kin of a murder victim gain a secret `murdered_kin` grudge when a rumour
reaches them; children inherit both at 70% (`systems/succession.inherit_grudges`). Ambitious
rulers may drop a pact with a weak ally (`systems/diplomacy.betrayals`, one roll per pact a year).
A man with an open loan does not leave court. A faction whose leader becomes the liege dissolves
(`leader_crowned`); a target with no holder dissolves it (`no_liege`); no ultimatum is given
while the Crown is at war.
