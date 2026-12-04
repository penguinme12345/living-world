# livingworld.viewers

Read-only front ends for the headless engine: the Step 1 debug viewer now, and whatever Step 8
picks (Godot or a web frontend over FastAPI/WebSockets) later.

## Debug viewer (Step 1)

```
python -m livingworld.viewers.debug --seed 1            # new in-memory world, opens the browser
python -m livingworld.viewers.debug --seed 1 --dir worlds/s1 --play
python -m livingworld.viewers.debug --open worlds/s1 --port 8766 --no-browser
```

A local page at http://127.0.0.1:8765/ (stdlib `ThreadingHTTPServer`, vanilla JS + canvas, no
build step). Province map coloured by owner / terrain / development, click to inspect, live event
feed with filters and caused-by links, and run controls (play, pause, step, speed, fast-forward,
save). It is a tool, not the frontend (D-10).

- `debug/server.py`: one **sim thread** owns the `LiveSession` and runs every call to it (the
  session is single-threaded and holds a SQLite connection); HTTP threads hand work to it.
  Wall-clock speed is measured here, never in the engine or api.
- Binds 127.0.0.1 only, rejects foreign `Host` headers, and POSTs must be `application/json`.
- Endpoints (JSON, contract types unless noted): `GET /api/status` (RunStatus), `/api/info`
  (WorldInfo), `/api/map` (MapSnapshot), `/api/state` (StateSnapshot),
  `/api/events?after_id=&limit=&types=a,b&type_prefix=&place=kind:id&actor=kind:id` (EventPage),
  `/api/events/<id>` (EventRecord + derived `effects`), `/api/provinces/<id>` (viewer-only
  composite: info, state, owner, recent events); `POST /api/run/{play,pause,step,speed,
  fast_forward,save}` with bodies `{"turns": n}`, `{"turns_per_second": x|null}`,
  `{"years": n}` / `{"turns": n}`. Errors are `{"error": {"code", "message"}}`.
- Realm colour: hue = (id * 0.6180339887) mod 1, saturation 0.55, lightness 0.55.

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
