# livingworld.viewers

Read-only front ends for the headless engine: the Step 1 debug viewer now, and whatever Step 8
picks (Godot or a web frontend over FastAPI/WebSockets) later. Step 0 holds only this skeleton.

## The import rule

- Code in `livingworld/viewers/` imports from `livingworld` **only `livingworld.contracts`**
  (plus `livingworld.viewers` itself). Never `livingworld.engine`, `eventlog`, `metrics` or
  `minds`. If a viewer needs something the contracts don't offer, add it to the contracts; don't
  reach past them. Whether a read-API module (for example `livingworld.api`) joins the allow-list
  is decided in Step 1.
- The rule runs the other way too: headless packages never import `livingworld.viewers` or any
  graphics, GUI or web-server library, and `livingworld.contracts` is stdlib-only.
- Both directions are checked statically by `python -m tools.check_boundaries` and
  `tests/test_boundaries.py`, so a bad import fails CI.

## Reading contract data

- Viewers never change world state. They read `QualityReport`, `EventRecord` / `EventPage` and
  later snapshots, through `from_json` / `from_dict`.
- Readers ignore unknown properties. Enum-like strings (`status`, `verdict`, `kind`, `role`,
  `type`, `visibility`, `overall`) are open: show an unknown value as-is, never crash on it.
- Event summaries are a template `key` plus `params`; the text is rendered when read.
- Ids are integers below 2**53. Godot's `JSON.parse_string` returns every number as a float, so
  cast ids, turns and dates with `int()` there.
- Non-Python viewers can work from the JSON Schema files and example documents in
  `livingworld/contracts/schemas/` (regenerate them with `python -m tools.export_schemas`).

## Dependencies

Viewer-only dependencies go in the `viewer` optional extra in `pyproject.toml`, never in the core
dependencies. The engine must install and run without them.
