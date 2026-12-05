# Living World

*Working title.* A zero-player dynasty simulation: generate a world, press Start, and watch
centuries of houses live, scheme, remember and misremember. Every character has their own
version of history, and you can see both what really happened and what people believe.

Status: **Step 3a-3e (economy, war, alliances, instability and intrigue)**. Dynastic marriages bind Crowns into alliances whose members answer calls to arms (`minds/diplomacy.py`); unhappy vassals form factions, claimants press succession crises and peasants rise (`minds/instability.py`); ambitious characters scheme in secret, murder, blackmail and leak (`minds/intrigue.py`). Rulers hold gold, tax, build, borrow and can go
bankrupt; Crowns raise armies, fight battles and sieges, occupy and conquer, and make peace
(`engine/politics/`, `minds/economy.py`, `minds/war.py`). Step 2 (people and houses): On top of the Step 1 world (worldgen, Crowns, a monthly
loop, an event-sourced SQLite log, save/load, the api and the quality harness) every Crown,
march and hold now has a titled ruler, and characters are born, marry, fall ill, die and
inherit under per-culture laws (eldest or partition), with regencies for minors, claims, opinions
and houses that split and go extinct. Characters carry a species (human, elder, hillfolk
placeholders; data in `engine/data/species.json`) that sets lifespan, maturity, fertility and who
may marry. See `docs/engine-loop.md` and `docs/event-types.md`.

## Layout

| Path | What it is |
|---|---|
| `livingworld/engine/` | Headless simulation. No rendering imports; no unseeded randomness or wall-clock time. |
| `livingworld/minds/` | Decision-makers (crowd rules, notables, LLM protagonists later). |
| `livingworld/eventlog/` | The event log: the objective truth (SQLite; events come from `emit()`). |
| `livingworld/api/` | Read/run interface for viewers (`LiveSession`, `WorldReader`); returns contract types only. |
| `livingworld/metrics/` | World-quality metrics and reports (`python -m livingworld.metrics`). |
| `livingworld/contracts/` | Shared, versioned, pure-data types (stdlib only). Viewers import these and the api. |
| `livingworld/viewers/` | Debug viewer(s) and later the frontend bridge. |
| `tools/` | Developer tools: boundary checker, throwaway spikes. |
| `docs/` | Notes: quality report, naming and setting, worldgen reuse, benchmark results. |

## The boundary rules (enforced in CI)

Default deny: every module under `livingworld/` except `livingworld/viewers/` is headless.

| Package | May import from livingworld | Must not import |
|---|---|---|
| everything except viewers (including `livingworld/__init__.py`, `__main__` and new modules) | anything but viewers | graphics / GUI / web-server libraries, stdlib servers (`http.server`, `socketserver`, `wsgiref`), `livingworld.viewers` |
| engine, eventlog, metrics, minds, contracts (extra) | | `livingworld.api` (the api sits on top) |
| minds (extra) | `livingworld.engine.knowledge` | `livingworld.engine.state`, `livingworld.engine.people*` (minds see the world only through the Knowledge accessor) |
| engine, minds and api (extra) | | stdlib `random`/`secrets`; `time.time`, `datetime.now` and other wall-clock or entropy calls; `from time/random/numpy.random import *`; numpy's global RNG (only `default_rng(seed)`, `Generator`, `SeedSequence` and bit generators are allowed) |
| api | engine, eventlog, contracts | (as above: no servers, no threads needed, no clock) |
| contracts | contracts only | anything outside the standard library |
| viewers | contracts and api only | engine, eventlog, metrics, minds internals |

`tools/check_boundaries.py` checks these by parsing every file (imports inside functions and
`importlib.import_module("...")` calls count too); it is the single source of truth.
`tests/test_boundaries.py` runs it plus runtime leak tests (importing and running the engine and
api loads no viewer and no server module), and
`tests/test_boundary_checker_catches.py` proves it catches each kind of violation.

## Development

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```
uv sync                                    # creates .venv with numpy, pytest, ruff
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run python -m tools.check_boundaries
uv run python -m livingworld.metrics run --seeds 5 --years 50 --out out/   # quality report
uv run python -m livingworld.metrics --validate
uv run python -m livingworld.metrics --list
```

Headless worlds:

```
uv run python -m livingworld new --seed 7 --dir worlds/w7
uv run python -m livingworld run worlds/w7 --years 100     # or: run --seed 7 --dir DIR --years N
uv run python -m livingworld info worlds/w7 [--json]
uv run python -m livingworld events worlds/w7 --type realm. --limit 20
uv run python -m livingworld chronicle worlds/w7 --house 3 [--from-year 40]   # one house's history
```

LLM benchmark spike (needs [Ollama](https://ollama.com) running with the models pulled):

```
uv run python -m tools.spikes.llm_benchmark --trials 20
```

Results go to `docs/benchmarks/`.

## Ground rules

- **The simulation decides what happens; AI decides what people want, believe and attempt.**
- **Deterministic from seed.** Same seed, same world.
- **Original.** No names, mechanics or wording borrowed from other games
  (see `docs/naming-and-setting.md`).
