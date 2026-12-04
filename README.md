# Living World

*Working title.* A zero-player dynasty simulation: generate a world, press Start, and watch
centuries of houses live, scheme, remember and misremember. Every character has their own
version of history, and you can see both what really happened and what people believe.

Status: **Step 0 (groundwork)**. There is no simulation yet: this repo holds the package layout,
the tooling, the boundary rules, the shared data contracts, the world-quality report format and
an LLM benchmark spike.

## Layout

| Path | What it is |
|---|---|
| `livingworld/engine/` | Headless simulation. No rendering imports; no unseeded randomness or wall-clock time. |
| `livingworld/minds/` | Decision-makers (crowd rules, notables, LLM protagonists later). |
| `livingworld/eventlog/` | The event log: the objective truth (Step 1: SQLite + `emit()`). |
| `livingworld/metrics/` | World-quality metrics and reports (`python -m livingworld.metrics`). |
| `livingworld/contracts/` | Shared, versioned, pure-data types (stdlib only). The only part viewers may import. |
| `livingworld/viewers/` | Debug viewer(s) and later the frontend bridge. |
| `tools/` | Developer tools: boundary checker, throwaway spikes. |
| `docs/` | Notes: quality report, naming and setting, worldgen reuse, benchmark results. |

## The boundary rules (enforced in CI)

Default deny: every module under `livingworld/` except `livingworld/viewers/` is headless.

| Package | May import from livingworld | Must not import |
|---|---|---|
| everything except viewers (including `livingworld/__init__.py` and new modules) | anything but viewers | graphics / GUI / web-server libraries, `livingworld.viewers` |
| engine and minds (extra) | | stdlib `random`/`secrets`; `time.time`, `datetime.now` and other wall-clock or entropy calls; `from time/random/numpy.random import *`; numpy's global RNG (only `default_rng(seed)`, `Generator`, `SeedSequence` and bit generators are allowed) |
| contracts | contracts only | anything outside the standard library |
| viewers | contracts only | engine, eventlog, metrics, minds internals |

`tools/check_boundaries.py` checks these by parsing every file (imports inside functions and
`importlib.import_module("...")` calls count too); it is the single source of truth.
`tests/test_boundaries.py` runs it plus a runtime leak test, and
`tests/test_boundary_checker_catches.py` proves it catches each kind of violation.

## Development

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```
uv sync                                    # creates .venv with numpy, pytest, ruff
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run python -m tools.check_boundaries
uv run python -m livingworld.metrics       # writes out/quality-report.json (all metrics pending)
uv run python -m livingworld.metrics --validate
uv run python -m livingworld.metrics --list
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
