"""Debug viewer server: a local HTTP page over a live world (Step 1, D-09, D-10).

Threads:

* **Sim thread** (``Runtime``): creates the session, advances it (play / pause / speed /
  fast-forward / step) and runs *every* session call. The session is single-threaded and owns a
  SQLite connection, so nothing else may touch it.
* **HTTP threads** (``ThreadingHTTPServer``): parse requests and hand work to the sim thread with
  :meth:`Runtime.call`, then serialise the contract objects they get back.

Only ``livingworld.contracts`` (and, in ``__main__``, ``livingworld.api``) are imported from the
project. The engine never learns that a viewer exists; wall-clock time is measured here.
"""

from __future__ import annotations

import collections
import importlib.resources
import json
import math
import queue
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol, TypeVar
from urllib.parse import parse_qs, urlsplit

from livingworld.contracts import (
    EntityRef,
    EventPage,
    EventRecord,
    GameDate,
    MapSnapshot,
    StateSnapshot,
    WorldInfo,
    dumps,
)
from livingworld.contracts.run import RunStatus
from livingworld.contracts.summaries import render_summary

T = TypeVar("T")

DEFAULT_PORT = 8765
DEFAULT_TPS = 4.0
MAX_EVENTS_LIMIT = 500
MAX_FAMILY_DEPTH = 20
MAX_BATCH_IDS = 200
DEFAULT_EVENTS_LIMIT = 200
MAX_STEP_TURNS = 1200
MAX_FAST_FORWARD_TURNS = 12 * 1000
RECENT_EVENTS = 20
CALL_TIMEOUT = 60.0
MAX_BODY_BYTES = 64 * 1024
TPS_WINDOW = 2.0
MAX_ARMIES = 200  # armies sent per call (the map layer needs no more)
MAX_ENDED_WARS = 100  # finished wars sent per call, newest first
WAR_EVENTS = 300
HISTORY_YEARS = 60
OVERLAY_MODES = (
    "war", "treasury", "debt", "food", "devastation", "unrest", "manpower",
    "species", "spirit", "wild",
)  # fmt: skip
STATIC_FILES = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "people.js": "text/javascript; charset=utf-8",
    "politics.js": "text/javascript; charset=utf-8",
    "intrigue.js": "text/javascript; charset=utf-8",
    "stories.js": "text/javascript; charset=utf-8",
    "tree.js": "text/javascript; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
}


class Session(Protocol):
    """What the server needs from ``livingworld.api.LiveSession``."""

    def info(self) -> WorldInfo: ...
    def map(self) -> MapSnapshot: ...
    def state(self) -> StateSnapshot: ...
    def events(
        self,
        after_id: int = 0,
        limit: int = 500,
        *,
        types: Sequence[str] | None = None,
        type_prefix: str | None = None,
        place: EntityRef | None = None,
        actor: EntityRef | None = None,
    ) -> EventPage: ...
    def event(self, id: int) -> EventRecord | None: ...
    def advance(self, turns: int = 1) -> int: ...  # runs turns, returns newest event id
    def close(self) -> None: ...


class ApiError(Exception):
    """An error with an HTTP status, reported to the client as ``{"error": {...}}``."""

    def __init__(self, status: HTTPStatus, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def bad_request(message: str) -> ApiError:
    return ApiError(HTTPStatus.BAD_REQUEST, "bad_request", message)


def not_found(message: str) -> ApiError:
    return ApiError(HTTPStatus.NOT_FOUND, "not_found", message)


def conflict(message: str) -> ApiError:
    return ApiError(HTTPStatus.CONFLICT, "conflict", message)


# --------------------------------------------------------------------------------------------
# Runtime: the sim thread
# --------------------------------------------------------------------------------------------


@dataclass
class _RunState:
    state: str = "paused"
    target_tps: float | None = DEFAULT_TPS
    ff_remaining: int = 0
    error: str | None = None
    anchor_time: float = 0.0
    anchor_turns: int = 0
    samples: collections.deque[tuple[float, int]] = field(
        default_factory=lambda: collections.deque(maxlen=256)
    )


class Runtime:
    """Owns the session and the only thread that touches it."""

    def __init__(
        self,
        factory: Callable[[], Session],
        *,
        target_tps: float | None = DEFAULT_TPS,
        chunk: int = 12,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._factory = factory
        self._chunk = chunk
        self._clock = clock
        self._queue: queue.Queue[tuple[Callable[[Session], Any], Future[Any]]] = queue.Queue()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._main, name="livingworld-sim", daemon=True)
        self._run = _RunState(target_tps=target_tps)
        self._session: Session | None = None
        self._startup_error: BaseException | None = None
        self._info: WorldInfo | None = None
        self._map_json: bytes | None = None
        self._province_names: dict[int, str] = {}
        self._realm_names: dict[int, str] = {}
        self._realm_names_turn = -1
        self._entity_names: dict[tuple[str, int], str] = {}
        self._political: dict[tuple[str, int], str] = {}
        self._political_turn = -1
        # Front-page results by last event id, and the chapter scan kept between polls, so the
        # 12-second refresh costs the sim thread almost nothing while nothing happened.
        self._story_cache: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
        self._scans: dict[tuple[str, ...], tuple[str, int, list[EventRecord]]] = {}

    # ---- lifecycle --------------------------------------------------------------------------

    def start(self, timeout: float = CALL_TIMEOUT) -> None:
        self._thread.start()
        if not self._ready.wait(timeout):
            raise TimeoutError("the world did not start in time")
        if self._startup_error is not None:
            raise RuntimeError(f"could not start the world: {self._startup_error}") from (
                self._startup_error
            )

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        wake: Future[None] = Future()
        self._queue.put((lambda s: None, wake))  # wake the loop if it is waiting
        if self._thread.is_alive():
            self._thread.join(timeout)

    @property
    def sim_thread(self) -> threading.Thread:
        return self._thread

    # ---- calling into the sim thread ----------------------------------------------------------

    def call(self, fn: Callable[[Session], T], timeout: float = CALL_TIMEOUT) -> T:
        """Run ``fn(session)`` on the sim thread and return its result (or raise its error)."""
        if self._stop.is_set():
            raise ApiError(HTTPStatus.SERVICE_UNAVAILABLE, "stopping", "the viewer is stopping")
        if threading.current_thread() is self._thread:
            assert self._session is not None
            return fn(self._session)
        fut: Future[T] = Future()
        self._queue.put((fn, fut))
        try:
            return fut.result(timeout)
        except TimeoutError:
            # Make sure a queued command (step, save, ...) does not run after we gave up on it.
            cancelled = fut.cancel()
            raise ApiError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "busy",
                "the world is busy; the request was cancelled"
                if cancelled
                else "the world is busy; the request is still running",
            ) from None

    # ---- commands (all run on the sim thread) -------------------------------------------------

    def status(self) -> RunStatus:
        return self.call(lambda s: self._status())

    def play(self) -> RunStatus:
        def go(s: Session) -> RunStatus:
            self._require_not_error()
            if self._run.state != "running":
                self._run.state = "running"
                self._run.ff_remaining = 0
                self._reanchor()
            return self._status()

        return self.call(go)

    def pause(self) -> RunStatus:
        def go(s: Session) -> RunStatus:
            if self._run.state in ("running", "fast_forward"):
                self._run.state = "paused"
                self._run.ff_remaining = 0
            return self._status()

        return self.call(go)

    def step(self, turns: int) -> RunStatus:
        if not 1 <= turns <= MAX_STEP_TURNS:
            raise bad_request(f"turns must be in 1..{MAX_STEP_TURNS}")

        def go(s: Session) -> RunStatus:
            self._require_not_error()
            if self._run.state != "paused":
                raise conflict("pause the run before stepping")
            self._advance(s, turns)
            return self._status()

        return self.call(go)

    def set_speed(self, tps: float | None) -> RunStatus:
        if tps is not None and not (math.isfinite(tps) and 0 < tps <= 10_000):
            raise bad_request("turns_per_second must be in (0, 10000] or null")

        def go(s: Session) -> RunStatus:
            self._run.target_tps = tps
            self._reanchor()
            return self._status()

        return self.call(go)

    def fast_forward(self, turns: int) -> RunStatus:
        if not 1 <= turns <= MAX_FAST_FORWARD_TURNS:
            raise bad_request(f"fast-forward must be 1..{MAX_FAST_FORWARD_TURNS} turns")

        def go(s: Session) -> RunStatus:
            self._require_not_error()
            self._run.state = "fast_forward"
            self._run.ff_remaining = turns
            self._reanchor()
            return self._status()

        return self.call(go)

    def save(self) -> WorldInfo:
        def go(s: Session) -> WorldInfo:
            saver = getattr(s, "save", None)
            if saver is None:
                raise conflict("this session cannot save")
            try:
                info = saver()
            except Exception as exc:  # e.g. an in-memory world has nowhere to save
                raise conflict(f"cannot save: {exc}") from exc
            self._info = s.info()
            return info

        return self.call(go)

    # ---- read helpers used by the HTTP layer (run on the sim thread) --------------------------

    def map_json(self) -> bytes:
        """The static map, serialised once."""

        def go(s: Session) -> bytes:
            if self._map_json is None:
                self._map_json = dumps(s.map().to_dict()).encode("utf-8")
            return self._map_json

        return self.call(go)

    def names(self, s: Session) -> Callable[[str, int], str | None]:
        """Name lookup for summaries. Call on the sim thread."""
        if not self._province_names:
            self._province_names = {p.id: p.name for p in s.map().provinces}
        turn = self._info.turn if self._info is not None else -1
        if turn != self._realm_names_turn:
            self._realm_names = {r.id: r.name for r in s.state().realms}
            self._realm_names_turn = turn
            self._entity_names.clear()  # display names can change (house, epithet)

        def lookup(kind: str, id_: int) -> str | None:
            if kind == "province":
                return self._province_names.get(id_)
            if kind == "realm":
                return self._realm_names.get(id_)
            if kind in ("war", "army"):
                return self._political_names(s, lookup).get((kind, id_))
            fn = getattr(s, kind, None) if kind in ("character", "house", "title") else None
            if fn is None:
                return None
            key = (kind, id_)
            if key not in self._entity_names:
                view = fn(id_)
                if view is None:
                    return None
                # The view's own names map has the display name ("Aldric Varreth", "House
                # Varreth"); `name` alone is the given or bare name.
                view_names = getattr(view, "names", None) or {}
                name = view_names.get(f"{kind}:{id_}") or getattr(view, "name", None)
                if name is None:
                    return None
                self._entity_names[key] = name
            return self._entity_names[key]

        return lookup

    def _political_names(
        self, s: Session, lookup: Callable[[str, int], str | None]
    ) -> dict[tuple[str, int], str]:
        """Names of wars and armies, derived once per turn."""
        turn = self._info.turn if self._info is not None else -1
        if turn != self._political_turn:
            self._political_turn = turn
            self._political = {}
            fn = getattr(s, "politics", None)
            pol = _as_dict(fn()) if fn is not None else None
            if isinstance(pol, dict):
                for key, name in _political_names(pol, lookup).items():
                    kind, _, id_ = key.partition(":")
                    self._political[(kind, int(id_))] = name
        return self._political

    def with_text(self, s: Session, events: Iterable[EventRecord]) -> list[EventRecord]:
        names = self.names(s)
        vocab = self._info.vocabulary if self._info is not None else None
        return [
            e if e.text is not None else e.with_text(render_summary(e, names, vocab))
            for e in events
        ]

    # ---- the loop --------------------------------------------------------------------------

    def _main(self) -> None:
        try:
            self._session = self._factory()
            self._info = self._session.info()
            self._run.anchor_time = self._clock()
        except BaseException as exc:
            self._startup_error = exc
            self._ready.set()
            return
        self._ready.set()
        session = self._session
        try:
            while not self._stop.is_set():
                self._serve_calls(self._wait_time())
                if self._stop.is_set():
                    break
                self._tick(session)
        finally:
            self._fail_pending()
            try:
                session.close()
            except Exception:
                traceback.print_exc()

    def _serve_calls(self, timeout: float) -> None:
        try:
            item = self._queue.get(timeout=timeout) if timeout > 0 else self._queue.get_nowait()
        except queue.Empty:
            return
        while True:
            fn, fut = item
            if fut.set_running_or_notify_cancel():
                try:
                    fut.set_result(fn(self._session))  # type: ignore[arg-type]
                except BaseException as exc:
                    fut.set_exception(exc)
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                return

    def _fail_pending(self) -> None:
        while True:
            try:
                _, fut = self._queue.get_nowait()
            except queue.Empty:
                return
            if fut.set_running_or_notify_cancel():
                fut.set_exception(
                    ApiError(HTTPStatus.SERVICE_UNAVAILABLE, "stopping", "the viewer stopped")
                )

    def _wait_time(self) -> float:
        run = self._run
        if run.state == "fast_forward" or (run.state == "running" and run.target_tps is None):
            return 0.0
        if run.state == "running" and run.target_tps is not None:
            next_due = run.anchor_time + (run.anchor_turns + 1) / run.target_tps
            return min(max(next_due - self._clock(), 0.001), 0.25)
        return 0.25

    def _tick(self, s: Session) -> None:
        run = self._run
        if run.state == "fast_forward":
            n = min(run.ff_remaining, self._chunk)
            self._advance(s, n)
            run.ff_remaining -= n
            if run.ff_remaining <= 0 and run.state == "fast_forward":
                run.state = "paused"
                run.ff_remaining = 0
        elif run.state == "running":
            if run.target_tps is None:
                n = self._chunk
            else:
                due = math.floor((self._clock() - run.anchor_time) * run.target_tps)
                if due - run.anchor_turns > 4 * self._chunk:
                    # The engine can't keep up: drop the backlog instead of racing to catch up.
                    run.anchor_time = self._clock() - 1.0 / run.target_tps
                    run.anchor_turns = 0
                    due = 1
                n = min(due - run.anchor_turns, self._chunk)
            if n > 0:
                self._advance(s, n)
                run.anchor_turns += n

    def _advance(self, s: Session, n: int) -> None:
        try:
            s.advance(n)
            self._info = s.info()
        except Exception as exc:
            traceback.print_exc()
            self._run.state = "error"
            self._run.ff_remaining = 0
            self._run.error = f"{type(exc).__name__}: {exc}"
            return
        self._run.samples.append((self._clock(), self._info.turn))

    def _reanchor(self) -> None:
        self._run.anchor_time = self._clock()
        self._run.anchor_turns = 0
        self._run.samples.clear()
        if self._info is not None:
            self._run.samples.append((self._run.anchor_time, self._info.turn))

    def _require_not_error(self) -> None:
        if self._run.state == "error":
            raise conflict(f"the run stopped with an error: {self._run.error}")

    def _actual_tps(self) -> float | None:
        run = self._run
        if run.state not in ("running", "fast_forward"):
            return None
        now = self._clock()
        window = [(t, turn) for t, turn in run.samples if now - t <= TPS_WINDOW]
        if len(window) < 2 or window[-1][0] <= window[0][0]:
            return None
        (t0, turn0), (t1, turn1) = window[0], window[-1]
        return round((turn1 - turn0) / (t1 - t0), 2)

    def _status(self) -> RunStatus:
        info = self._info
        assert info is not None
        return RunStatus(
            world_id=info.world_id,
            seed=info.seed,
            turn=info.turn,
            date=GameDate.from_turn(info.turn, first_year=info.first_year),
            state=self._run.state,
            target_tps=self._run.target_tps,
            actual_tps=self._actual_tps(),
            last_event_id=info.last_event_id or None,
            ff_remaining=self._run.ff_remaining,
            error=self._run.error,
        )


# --------------------------------------------------------------------------------------------
# Request parsing helpers
# --------------------------------------------------------------------------------------------


def parse_int(raw: str | None, name: str, default: int, lo: int, hi: int) -> int:
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise bad_request(f"{name} must be an integer") from None
    if not lo <= value <= hi:
        raise bad_request(f"{name} must be in {lo}..{hi}")
    return value


def is_id(text: str) -> bool:
    """A plain ASCII number of sane length (``'²'.isdigit()`` is true, ``int('²')`` raises)."""
    return text.isascii() and text.isdigit() and len(text) <= 16


def _tk(truth: bool) -> dict[str, Any]:
    """Keyword for the api: ``truth=True`` only on a debug-truth request, else nothing at all
    (the api defaults to the public view and filters every secret itself)."""
    return {"truth": True} if truth else {}


def parse_ref(raw: str | None, name: str) -> EntityRef | None:
    """``"province:12"`` -> ``EntityRef(kind="province", id=12)``."""
    if raw is None or raw == "":
        return None
    kind, sep, id_text = raw.partition(":")
    if not sep or not kind or not is_id(id_text):
        raise bad_request(f"{name} must look like kind:id, e.g. province:12")
    return EntityRef(kind=kind, id=int(id_text))


def parse_types(raw: str | None) -> list[str] | None:
    if raw is None or raw.strip() == "":
        return None
    return [t.strip() for t in raw.split(",") if t.strip()]


# --------------------------------------------------------------------------------------------
# Step 3 helpers: war and army names, name collection (contracts/politics.py shapes)
# --------------------------------------------------------------------------------------------

NameFn = Callable[[str, int], "str | None"]


def war_name(war: dict[str, Any], lookup: NameFn) -> str:
    """The engine's name if it sends one, else a plain one built from the two sides' realms."""
    given = war.get("name")
    if isinstance(given, str) and given:
        return given

    def lead(key: str) -> str:
        ids = war.get(key) or []
        return (lookup("realm", ids[0]) if ids and type(ids[0]) is int else None) or "?"

    return f"War of {lead('attacker_realms')} and {lead('defender_realms')}"


def army_name(army: dict[str, Any], lookup: NameFn) -> str:
    given = army.get("name")
    if isinstance(given, str) and given:
        return given
    commander = army.get("commander")
    who = lookup("character", commander) if type(commander) is int else None
    return f"Army of {who}" if who else f"Army {army.get('id', '?')}"


def entity_names(lookup: NameFn, refs: Iterable[tuple[str, Any]]) -> dict[str, str]:
    """``{"kind:id": display name}`` for the (kind, id) pairs the lookup knows."""
    out: dict[str, str] = {}
    for kind, id_ in refs:
        if type(id_) is int and f"{kind}:{id_}" not in out:
            found = lookup(kind, id_)
            if found:
                out[f"{kind}:{id_}"] = found
    return out


def _war_refs(w: dict[str, Any]) -> Iterable[tuple[str, Any]]:
    for key in ("attacker_realms", "defender_realms"):
        for rid in w.get(key) or []:
            yield "realm", rid
    yield "character", w.get("attacker_leader")
    yield "character", w.get("defender_leader")
    for pid in [*(w.get("goal") or []), *(w.get("occupied") or []), *(w.get("ceded") or [])]:
        yield "province", pid
    for cid in w.get("prisoners") or []:
        yield "character", cid


def _army_refs(a: dict[str, Any]) -> Iterable[tuple[str, Any]]:
    yield "realm", a.get("realm")
    yield "character", a.get("commander")
    yield "character", a.get("owner")
    yield "province", a.get("province")
    yield "province", a.get("dest")
    yield "province", a.get("siege_province")


def _politics(s: Session, truth: bool = False) -> dict[str, Any]:
    fn = getattr(s, "politics", None)
    if fn is None:
        raise ApiError(
            HTTPStatus.NOT_IMPLEMENTED, "not_available", "this world has no politics() yet"
        )
    pol = _as_dict(fn(**_tk(truth)))
    return pol if isinstance(pol, dict) else {}


def _active_armies(pol: dict[str, Any]) -> list[dict[str, Any]]:
    armies = [
        a for a in pol.get("armies") or []
        if isinstance(a, dict) and a.get("ended_turn") is None and a.get("state") != "disbanded"
    ]  # fmt: skip
    return armies[:MAX_ARMIES]


def _political_names(pol: dict[str, Any], lookup: NameFn) -> dict[str, str]:
    """Names for every war and army in a snapshot (the engine's own, else a plain one)."""
    names: dict[str, str] = {}
    given = pol.get("names") if isinstance(pol.get("names"), dict) else {}
    for w in pol.get("wars") or []:
        names[f"war:{w['id']}"] = given.get(f"war:{w['id']}") or war_name(w, lookup)
    for a in pol.get("armies") or []:
        names[f"army:{a['id']}"] = given.get(f"army:{a['id']}") or army_name(a, lookup)
    return names


# --------------------------------------------------------------------------------------------
# Endpoints (each returns a JSON-safe dict or raw bytes)
# --------------------------------------------------------------------------------------------


def public_only(events: Iterable[EventRecord], truth: bool = False) -> list[EventRecord]:
    """Drop secret-visibility events from public feeds; only the debug-truth views keep them."""
    return [e for e in events if truth or e.visibility != "secret"]


def events_endpoint(rt: Runtime, query: dict[str, list[str]]) -> dict[str, Any]:
    def one(key: str) -> str | None:
        return query.get(key, [None])[-1]

    after_id = parse_int(one("after_id"), "after_id", 0, 0, 2**53 - 1)
    limit = parse_int(one("limit"), "limit", DEFAULT_EVENTS_LIMIT, 1, MAX_EVENTS_LIMIT)
    types = parse_types(one("types"))
    place = parse_ref(one("place"), "place")
    actor = parse_ref(one("actor"), "actor")
    prefix = (one("type_prefix") or "").strip()
    extra: dict[str, Any] = {"type_prefix": prefix} if prefix else {}
    latest = parse_int(one("latest"), "latest", 0, 0, MAX_EVENTS_LIMIT)
    truth = flag(query, "truth") is True  # the debug-truth pages ask for secret events too

    def go(s: Session) -> dict[str, Any]:
        recent = getattr(s, "recent", None)
        if latest and recent is not None and types is None and after_id == 0:
            found = recent(
                latest, place=place, actor=actor, type_prefix=prefix or None, **_tk(truth)
            )
            events = rt.with_text(s, public_only(reversed(found), truth))  # oldest first
            return EventPage(world_id=s.info().world_id, events=events).to_dict()
        if latest:
            # The newest `latest` matching events (still oldest first, like any page).
            window: collections.deque[EventRecord] = collections.deque(maxlen=latest)
            world_id = ""
            after: int | None = after_id
            while after is not None:
                page = s.events(after, MAX_EVENTS_LIMIT, types=types, place=place, actor=actor,
                                **extra, **_tk(truth))  # fmt: skip
                world_id = page.world_id
                window.extend(page.events)
                after = page.events[-1].id if page.events and page.next_after_id else None
            shown = rt.with_text(s, public_only(window, truth))
            return EventPage(world_id=world_id, events=shown).to_dict()
        page = s.events(
            after_id, limit, types=types, place=place, actor=actor, **extra, **_tk(truth)
        )
        events = rt.with_text(s, public_only(page.events, truth))
        data = EventPage(
            world_id=page.world_id, events=events, next_after_id=page.next_after_id
        ).to_dict()
        # Secret events are filtered out, so say how far the page really scanned.
        data["scanned"] = len(page.events)
        data["scanned_to"] = page.events[-1].id if page.events else after_id
        return data

    return rt.call(go)


def event_endpoint(rt: Runtime, event_id: int, truth: bool = False) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        record = s.event(event_id, **_tk(truth))  # a secret record is "not found" in public
        if record is None:
            raise not_found(f"no event {event_id}")
        (record,) = rt.with_text(s, [record])
        data = record.to_dict()
        effects = getattr(s, "effects", None)
        if effects is not None:
            data["effects"] = [e.id for e in effects(event_id, **_tk(truth))]  # derived on read
        return data

    return rt.call(go)


def province_endpoint(rt: Runtime, province_id: int) -> dict[str, Any]:
    """Composed for the inspect panel: static info, live state, owner, recent events."""

    def go(s: Session) -> dict[str, Any]:
        info = next((p for p in s.map().provinces if p.id == province_id), None)
        if info is None:
            raise not_found(f"no province {province_id}")
        snapshot = s.state()
        state = next((p for p in snapshot.provinces if p.id == province_id), None)
        owner = None
        if state is not None and state.owner is not None:
            owner = next((r for r in snapshot.realms if r.id == state.owner), None)
        place = EntityRef(kind="province", id=province_id)
        latest = getattr(s, "recent", None)
        if latest is not None:
            newest_first = rt.with_text(s, public_only(latest(RECENT_EVENTS * 2, place=place)))[
                :RECENT_EVENTS
            ]
        else:  # sessions without recent(): page through the place's events
            recent: collections.deque[EventRecord] = collections.deque(maxlen=RECENT_EVENTS)
            after: int | None = 0
            while after is not None:
                page = s.events(after, MAX_EVENTS_LIMIT, place=place)
                recent.extend(page.events)
                after = page.next_after_id if page.events else None
            newest_first = rt.with_text(s, public_only(reversed(recent)))
        title = getattr(s, "title", None)
        hold = title(province_id) if title is not None else None  # hold title id = province id
        return {
            "world_id": snapshot.world_id,
            "turn": snapshot.turn,
            "info": info.to_dict(),
            "state": None if state is None else state.to_dict(),
            "owner": None if owner is None else owner.to_dict(),
            "hold": None if hold is None else hold.to_dict(),
            "recent_events": [e.to_dict() for e in newest_first],
        }

    return rt.call(go)


def _as_dict(obj: Any) -> Any:
    return obj.to_dict() if hasattr(obj, "to_dict") else obj


def view_endpoint(
    rt: Runtime, method: str, *args: Any, what: str, wrap: str | None = None, **kw: Any
) -> dict[str, Any]:
    """Call an optional api read method on the sim thread and return its contract dict.

    501 if this session has no such method (older api), 404 if it returns None. List results
    are wrapped as ``{wrap: [...]}`` so every response is a JSON object.
    """

    def go(s: Session) -> dict[str, Any]:
        fn = getattr(s, method, None)
        if fn is None:
            raise ApiError(
                HTTPStatus.NOT_IMPLEMENTED, "not_available", f"this world has no {method}() yet"
            )
        result = fn(*args, **kw)
        if result is None:
            raise not_found(f"no {what}")
        if wrap is not None:
            return {wrap: [_as_dict(x) for x in result]}
        data = _as_dict(result)
        if not isinstance(data, dict):
            raise TypeError(f"{method}() returned {type(data).__name__}")
        return data

    return rt.call(go)


def politics_endpoint(
    rt: Runtime, query: dict[str, list[str]], truth: bool = False
) -> dict[str, Any]:
    """``/api/politics``: active wars (and the newest ended ones) plus the active armies."""
    only_active = flag(query, "active") is True

    def go(s: Session) -> dict[str, Any]:
        pol = _politics(s, truth)
        wars = [w for w in pol.get("wars") or [] if isinstance(w, dict)]
        live = [w for w in wars if w.get("ended_turn") is None]
        done = [w for w in wars if w.get("ended_turn") is not None]
        done.sort(key=lambda w: (w.get("ended_turn") or 0, w.get("id", 0)), reverse=True)
        out = {k: v for k, v in pol.items() if k not in ("wars", "armies", "names")}
        if not truth:  # an exposed plot is public; the id of its hidden first event is not
            out["secrets"] = [
                {k: v for k, v in x.items() if k != "event_id"} for x in out.get("secrets") or []
            ]
        out["wars"] = live + ([] if only_active else done[:MAX_ENDED_WARS])
        out["armies"] = _active_armies(pol)
        lookup = rt.names(s)
        names = dict(pol.get("names") or {})
        names.update(_political_names({"wars": out["wars"], "armies": out["armies"]}, lookup))
        by_title = {r["title"]: r["id"] for r in s.state().to_dict()["realms"] if r.get("title")}
        for w in out["wars"]:
            w.setdefault("name", names[f"war:{w['id']}"])
            w["joined_realms"] = [by_title[t] for t in w.get("joined") or [] if t in by_title]
            names.update(entity_names(lookup, _war_refs(w)))
        for a in out["armies"]:
            names.update(entity_names(lookup, _army_refs(a)))
        out["names"] = names
        return out

    return rt.call(go)


def war_endpoint(rt: Runtime, war_id: int) -> dict[str, Any]:
    """``/api/wars/<id>``: the war, its newest events (with text) and who is named in them."""

    def go(s: Session) -> dict[str, Any]:
        pol = _politics(s)
        war = next((w for w in pol.get("wars") or [] if w.get("id") == war_id), None)
        if war is None:
            raise not_found(f"no war {war_id}")
        lookup = rt.names(s)
        ref = EntityRef(kind="war", id=war_id)
        recent = getattr(s, "recent", None)
        if recent is not None:
            found = list(reversed(recent(WAR_EVENTS, actor=ref)))
        else:
            found = list(s.events(0, MAX_EVENTS_LIMIT, actor=ref).events)
        events = rt.with_text(s, public_only(found))
        armies = [a for a in pol.get("armies") or [] if a.get("war") == war_id]
        names = dict(pol.get("names") or {})
        names.update(_political_names({"wars": [war], "armies": armies}, lookup))
        names.update(entity_names(lookup, _war_refs(war)))
        for a in armies:
            names.update(entity_names(lookup, _army_refs(a)))
        data = dict(war)
        data.setdefault("name", names[f"war:{war_id}"])
        return {
            "war": data, "events": [e.to_dict() for e in events], "armies": armies, "names": names,
        }  # fmt: skip

    return rt.call(go)


def _num(x: Any, default: float = 0.0) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else default


def economy_endpoint(rt: Runtime, realm_id: int) -> dict[str, Any]:
    """``/api/realms/<id>/economy``: the realm, its land totals and (when the api has it) the
    engine's EconomyView (income breakdown, yearly history, creditors)."""

    def go(s: Session) -> dict[str, Any]:
        state = s.state().to_dict()
        realm = next((r for r in state["realms"] if r["id"] == realm_id), None)
        if realm is None:
            raise not_found(f"no realm {realm_id}")
        owned = [p for p in state["provinces"] if p.get("owner") == realm_id]
        buildings: dict[str, int] = {}
        for p in owned:
            for b in p.get("buildings") or []:
                buildings[b] = buildings.get(b, 0) + 1
        n = len(owned)
        totals = {
            "provinces": n,
            "population": sum(int(_num(p.get("population"))) for p in owned),
            "manpower": sum(int(_num(p.get("manpower"))) for p in owned),
            "devastation_avg": sum(_num(p.get("devastation")) for p in owned) / n if n else 0.0,
            "unrest_avg": sum(_num(p.get("unrest")) for p in owned) / n if n else 0.0,
            "occupied": sum(1 for p in owned if p.get("occupier") is not None),
            "buildings": buildings,
        }
        fn = getattr(s, "economy", None)
        view = _as_dict(fn(realm_id)) if fn is not None else None
        lookup = rt.names(s)
        wars = [
            w for w in _politics_wars(s)
            if w.get("id") in (realm.get("at_war") or []) and w.get("ended_turn") is None
        ]  # fmt: skip
        out: dict[str, Any] = {
            "realm": realm, "totals": totals, "economy": view if isinstance(view, dict) else None,
            "wars": wars, "turn": state["turn"],
        }  # fmt: skip
        names = dict((view or {}).get("names") or {}) if isinstance(view, dict) else {}
        names.update(_political_names({"wars": wars, "armies": []}, lookup))
        refs: list[tuple[str, Any]] = [
            ("character", realm.get("ruler")), ("house", realm.get("house")),
        ]  # fmt: skip
        for loan in (view or {}).get("creditors") or [] if isinstance(view, dict) else []:
            refs += [("character", loan.get("lender")), ("character", loan.get("borrower"))]
        for w in wars:
            w.setdefault("name", names[f"war:{w['id']}"])
            refs += list(_war_refs(w))
        names.update(entity_names(lookup, refs))
        out["names"] = names
        return out

    return rt.call(go)


def _armies_of(s: Session) -> list[dict[str, Any]]:
    return _active_armies(_politics(s)) if getattr(s, "politics", None) is not None else []


def _politics_wars(s: Session) -> list[dict[str, Any]]:
    if getattr(s, "politics", None) is None:
        return []
    return [w for w in _politics(s).get("wars") or [] if isinstance(w, dict)]


#: Colours for the species map: people in blues and greens, beasts in browns, monsters in reds.
_SPECIES_HUES = {"civilised": (60, 120, 190), "beast": (150, 120, 60), "monster": (180, 60, 60)}


def _species_rgb(kind: str, index: int) -> list[int]:
    base = _SPECIES_HUES.get(kind, (110, 110, 110))
    shade = (index * 37) % 70 - 35  # told apart inside one kind
    return [max(0, min(255, c + shade)) for c in base]


def _species_overlay(s: Session, mode: str) -> dict[str, Any]:
    """Map modes of the peoples: who holds each province, and the spirit and wild densities."""
    turn = s.info().turn
    essence = getattr(s, "essence_map", None)
    cells = (_as_dict(essence()) or {}).get("cells", []) if essence is not None else []
    out: dict[str, Any] = {"mode": mode, "turn": turn}
    values: dict[str, Any] = {}
    if mode in ("spirit", "wild"):
        for c in cells:
            v = (
                float(c["spirit"])
                if mode == "spirit"
                else float(sum((c.get("wild") or {}).values()))
            )
            values[str(c["province"])] = v
        nums = list(values.values())
        out["kind"] = "scalar"
        out["legend"] = {
            "min": 0.0 if mode == "spirit" else min(nums, default=0.0),
            "max": max(nums, default=0.0),
            "label": "spirit" if mode == "spirit" else "wild monsters",
        }
        out["values"] = values
        return out
    overview = getattr(s, "species_overview", None)
    stats = (_as_dict(overview()) or {}) if overview is not None else {}
    kinds = {x["species"]: x["kind"] for x in stats.get("species", [])}
    display = stats.get("names") or {}
    order = [x["species"] for x in stats.get("species", [])]
    wild = {c["province"]: c.get("wild") or {} for c in cells}
    state = s.state().to_dict()
    held: dict[str, str] = {}
    for p in state["provinces"]:
        holder = p.get("holder")
        view = _as_dict(s.character(holder)) if holder is not None else None
        if isinstance(view, dict) and view.get("species"):
            held[str(p["id"])] = view["species"]
    used: dict[str, str] = {}
    for p in state["provinces"]:
        pid = str(p["id"])
        sid = held.get(pid)
        if sid is not None:
            used[sid] = "held"
        else:
            crowd = wild.get(p["id"]) or {}
            if crowd:
                sid = max(sorted(crowd), key=lambda k: crowd[k])
                used.setdefault(sid, "wild")
        if sid is not None:
            if sid not in order:
                order.append(sid)  # a species the overview did not list
            values[pid] = order.index(sid)
    legend = []
    for i, sid in enumerate(order):
        if sid in used:
            word = display.get(f"species:{sid}", sid)
            kind = kinds.get(sid, "beast")
            word = word if kind == "civilised" else word + " (" + kind + ")"
            legend.append({
                "value": i, "rgb": _species_rgb(kind, i),
                "label": word,
            })  # fmt: skip
    out.update(kind="category", legend=legend, values=values)
    return out


def overlay_endpoint(rt: Runtime, query: dict[str, list[str]]) -> dict[str, Any]:
    """``/api/overlay?mode=``: one number or category per province; the page only colours it."""
    mode = query.get("mode", [""])[-1]
    if mode not in OVERLAY_MODES:
        raise bad_request(f"mode must be one of {', '.join(OVERLAY_MODES)}")
    war_id = parse_int(query.get("war", [None])[-1], "war", -1, -1, 2**53 - 1)

    def go(s: Session) -> dict[str, Any]:
        if mode in ("species", "spirit", "wild"):
            return _cached(rt, f"overlay-{mode}", s, False, lambda: _species_overlay(s, mode))
        state = s.state().to_dict()
        realms = {r["id"]: r for r in state["realms"]}
        provinces = state["provinces"]
        info = {p.id: p for p in s.map().provinces}
        values: dict[str, float] = {}
        out: dict[str, Any] = {"mode": mode, "turn": state["turn"]}

        def realm_of(p: dict[str, Any]) -> dict[str, Any] | None:
            return realms.get(p.get("owner")) if p.get("owner") is not None else None

        if mode == "war":
            wars = [w for w in _politics_wars(s) if w.get("ended_turn") is None]
            at_war = {rid for rid, r in realms.items() if r.get("at_war")}
            side: dict[int, int] = {}
            for w in wars:
                if w.get("id") == war_id:
                    for key, code in (("attacker_realms", 4), ("defender_realms", 5)):
                        for rid in w.get(key) or []:
                            side[rid] = code
            besieged = {
                a.get("siege_province") for a in _armies_of(s)
                if a.get("siege_province") is not None
            }  # fmt: skip
            for p in provinces:
                code = 0
                if p.get("owner") in at_war:
                    code = 1
                if p.get("owner") in side:
                    code = side[p["owner"]]
                if p.get("occupier") is not None:
                    code = 2
                if p["id"] in besieged:
                    code = 3
                if p.get("owner") is not None or code:
                    values[str(p["id"])] = code
            out["kind"] = "category"
            out["legend"] = [
                {"value": 0, "label": "at peace", "rgb": [96, 112, 96]},
                {"value": 1, "label": "realm at war", "rgb": [196, 150, 70]},
                {"value": 2, "label": "occupied", "rgb": [176, 70, 70]},
                {"value": 3, "label": "under siege", "rgb": [230, 60, 60]},
                {"value": 4, "label": "attacker side", "rgb": [200, 110, 60]},
                {"value": 5, "label": "defender side", "rgb": [70, 120, 200]},
            ]
        else:
            for p in provinces:
                r = realm_of(p)
                v: float | None
                if mode == "treasury":
                    v = max(0.0, _num(r.get("treasury"))) if r else None
                elif mode == "debt":
                    v = max(_num(r.get("debt")), -_num(r.get("treasury"))) if r else None
                    v = None if v is None else max(0.0, v)
                elif mode == "food":
                    # The state has no food figure yet: land quality, development and war damage.
                    land = info[p["id"]].fertility if p["id"] in info else 0.5
                    v = land * _num(p.get("development")) * (1 - _num(p.get("devastation")))
                    out["estimated"] = True
                elif mode == "devastation":
                    v = _num(p.get("devastation"))
                elif mode == "unrest":
                    v = _num(p.get("unrest"))
                else:  # manpower
                    v = _num(p.get("manpower"))
                if v is not None:
                    values[str(p["id"])] = v
            nums = list(values.values())
            out["kind"] = "scalar"
            out["legend"] = {
                "min": min(nums, default=0.0), "max": max(nums, default=0.0),
                "label": {
                    "treasury": "ruler's gold", "debt": "ruler's debt",
                    "food": "food", "devastation": "devastation", "unrest": "unrest",
                    "manpower": "manpower",
                }[mode],
            }  # fmt: skip
        out["values"] = values
        return out

    return rt.call(go)


# --------------------------------------------------------------------------------------------
# Step 3c-3e views: alliances, factions and revolts, intrigue (debug truth), story beats
# --------------------------------------------------------------------------------------------

#: Field -> entity kind, for the names a politics list needs (a list value names each id).
_ID_KINDS = {
    "a": "title", "b": "title", "realm_a": "realm", "realm_b": "realm", "target": "title",
    "target_realm": "realm", "breaker": "title", "victim_realm": "realm",
    "leader": "character", "leader_a": "character", "leader_b": "character",
    "claimant": "character", "incumbent": "character", "schemer": "character",
    "victim": "character", "subject": "character", "discoverer": "character",
    "accomplices": "character", "members": "character", "links": "character",
    "known_by": "character", "claimants": "character", "holder": "character",
    "province": "province", "title": "title", "house": "house", "realm": "realm",
}  # fmt: skip


def _list_names(
    lookup: NameFn, items: list[Any], extra: Iterable[tuple[str, Any]] = ()
) -> dict[str, str]:
    refs: list[tuple[str, Any]] = list(extra)
    for item in items:
        if not isinstance(item, dict):
            continue
        for key, kind in _ID_KINDS.items():
            value = item.get(key)
            flat = (
                [x for v in value for x in (v if isinstance(v, list) else [v])]
                if isinstance(value, list)
                else [value]
            )
            refs += [(kind, v) for v in flat if type(v) is int]
    return entity_names(lookup, refs)


def _with_realms(s: Session, items: list[dict[str, Any]], keys: tuple[str, ...]) -> None:
    """Add ``<key>_realm`` for each Crown title id field, so pages can link the realm."""
    by_title = {r["title"]: r["id"] for r in s.state().to_dict()["realms"] if r.get("title")}
    for item in items:
        for key in keys:
            if item.get(key) in by_title:
                item[f"{key}_realm"] = by_title[item[key]]


def _snapshot_list(rt: Runtime, keys: dict[str, tuple[str, ...]], *, truth: bool) -> dict[str, Any]:
    """Pass lists out of ``politics()`` by key (missing key -> empty list) with their names."""

    def go(s: Session) -> dict[str, Any]:
        pol = _politics(s)
        lookup = rt.names(s)
        out: dict[str, Any] = {"turn": pol.get("turn")}
        names: dict[str, str] = dict(pol.get("names") or {})
        for key, realm_keys in keys.items():
            items = [x for x in pol.get(key) or [] if isinstance(x, dict)]
            if realm_keys:
                _with_realms(s, items, realm_keys)
            out[key] = items
            names.update(_list_names(lookup, items))
        if truth:
            out["truth"] = True
        out["names"] = names
        return out

    return rt.call(go)


def alliances_endpoint(rt: Runtime) -> dict[str, Any]:
    """``/api/alliances``: alliances plus the active wars (for the web's war edges)."""
    data = _snapshot_list(rt, {"alliances": ()}, truth=False)
    live = politics_endpoint(rt, {"active": ["1"]})["wars"]
    keys = ("id", "name", "attacker_realms", "defender_realms", "joined_realms")
    data["wars"] = [{k: w.get(k) for k in keys} for w in live]
    return data


def factions_endpoint(rt: Runtime) -> dict[str, Any]:
    return _snapshot_list(rt, {"factions": ("target",), "crises": (), "uprisings": ()}, truth=False)


def intrigue_endpoint(rt: Runtime, truth: bool = False) -> dict[str, Any]:
    """``/api/intrigue``: schemes and secrets as they really are, marked ``truth`` (debug only).

    A scheme has no knower list of its own; the secret created by its ``scheme.started`` event
    has, so each scheme gets ``known_by`` and each secret its ``scheme`` id from that event."""

    if not truth:
        raise ApiError(
            HTTPStatus.FORBIDDEN, "truth_only", "the intrigue view is the debug truth: add ?truth=1"
        )

    def go(s: Session) -> dict[str, Any]:
        pol = _politics(s, True)
        lookup = rt.names(s)
        schemes = [dict(x) for x in pol.get("schemes") or [] if isinstance(x, dict)]
        secrets = [dict(x) for x in pol.get("secrets") or [] if isinstance(x, dict)]
        by_scheme: dict[int, list[int]] = {}
        for sec in secrets:
            record = (
                s.event(sec["event_id"], truth=True) if type(sec.get("event_id")) is int else None
            )
            scheme_id = record.details.get("scheme") if record is not None else None
            if type(scheme_id) is int:
                sec["scheme"] = scheme_id
                by_scheme[scheme_id] = sec.get("known_by") or []
        for sc in schemes:
            sc["known_by"] = by_scheme.get(sc.get("id"), [])
        names = dict(pol.get("names") or {})
        names.update(_list_names(lookup, [*schemes, *secrets]))
        return {"turn": pol.get("turn"), "schemes": schemes, "secrets": secrets, "truth": True,
                "names": names}  # fmt: skip

    return rt.call(go)


def beats_endpoint(rt: Runtime, query: dict[str, list[str]], truth: bool = False) -> dict[str, Any]:
    after_turn = parse_int(query.get("after_turn", [None])[-1], "after_turn", 0, 0, 2**31)
    limit = parse_int(query.get("limit", [None])[-1], "limit", 200, 1, 1000)

    def go(s: Session) -> dict[str, Any]:
        fn = getattr(s, "story_beats", None)
        if fn is None:
            raise ApiError(
                HTTPStatus.NOT_IMPLEMENTED, "not_available", "this world has no story_beats()"
            )
        data = _as_dict(fn(after_turn=after_turn, limit=limit, **_tk(truth)))
        lookup = rt.names(s)
        refs = [(x["kind"], x["id"]) for b in data.get("beats") or [] for x in b["subjects"]]
        data["names"] = entity_names(lookup, refs)
        return data

    return rt.call(go)


# --------------------------------------------------------------------------------------------
# Stories front page: running arcs, a featured notable, chapters (reigns and wars)
# --------------------------------------------------------------------------------------------

STORY_FEED_TYPES = (
    "war.declared", "war.ended", "siege.fell", "title.passed", "house.extinct", "realm.founded",
    "alliance.formed", "alliance.broken", "faction.formed", "crisis.began", "uprising.began",
    "uprising.succeeded", "scheme.discovered", "treasury.bankrupted", "province.liberated",
)  # fmt: skip
MAX_CHAPTERS = 14
NOTABLE_HISTORY = 8


def _listing(result: Any, key: str) -> list[dict[str, Any]]:
    """Accept a bare list or a page object with ``key`` (the api may return either)."""
    data = _as_dict(result)
    items = data.get(key) if isinstance(data, dict) else data
    return [_as_dict(x) for x in items or [] if _as_dict(x) is not None]


def _notable_fallback(rt: Runtime, s: Session, id_: int) -> dict[str, Any] | None:
    """A readable card from the character view and the character's own events."""
    fn = getattr(s, "character", None)
    view = _as_dict(fn(id_)) if fn is not None else None
    if not isinstance(view, dict):
        return None
    names = view.get("names") or {}
    who = names.get(f"character:{id_}") or view.get("name") or f"Character {id_}"
    house = names.get(f"house:{view.get('house')}")
    claims = [names[f"title:{t}"] for t in view.get("claims") or [] if f"title:{t}" in names]
    grudge = next((o for o in view.get("opinions") or [] if (o.get("value") or 0) <= -30), None)
    wants = None
    if claims:
        wants = f"{who} wants {claims[0]}."
    elif grudge is not None and names.get(f"character:{grudge.get('toward')}"):
        wants = f"{who} resents {names[f'character:{grudge["toward"]}']}: {grudge.get('reason_text') or grudge.get('reason')}."  # noqa: E501
    recent = getattr(s, "recent", None)
    found = recent(NOTABLE_HISTORY * 2, actor=EntityRef(kind="character", id=id_)) if recent else []
    history = [
        {"date": e.date.to_dict(), "text": e.text, "event_id": e.id}
        for e in reversed(rt.with_text(s, public_only(found)))
        if e.type not in ("opinion.formed", "claim.gained")
        and not e.type.startswith(("army.", "siege.", "treasury.", "loan."))
    ][-NOTABLE_HISTORY:]
    return {
        "id": id_, "name": who, "house": house, "house_id": view.get("house"),
        "age": view.get("age"), "alive": view.get("alive"), "epithet": view.get("epithet"),
        "titles": [names[f"title:{t}"] for t in view.get("titles") or [] if f"title:{t}" in names],
        "traits": view.get("traits") or [], "wants": wants, "history": history,
        "composed": True,
    }  # fmt: skip


def _featured_id(s: Session) -> int | None:
    """The ruler of the largest realm: someone with a stake in the story."""
    realms = sorted(s.state().realms, key=lambda r: -r.province_count)
    return next((r.ruler for r in realms if r.ruler is not None), None)


def _with_species(rt: Runtime, s: Session, card: dict[str, Any]) -> dict[str, Any]:
    """The notable card carries the person's species (the contract view has no such field)."""
    fn = getattr(s, "character", None)
    view = _as_dict(fn(card["id"])) if fn is not None and type(card.get("id")) is int else None
    if isinstance(view, dict) and view.get("species"):
        names = view.get("names") or {}
        card = {**card, "species": view["species"]}
        card["species_name"] = names.get(f"species:{view['species']}") or view["species"]
    return card


def _public_card(card: dict[str, Any], truth: bool) -> dict[str, Any]:
    """Hidden plans (``secret`` goals) show only in a debug-truth view."""
    if not truth and isinstance(card.get("wants"), list):
        card = {**card, "wants": [g for g in card["wants"] if not _is_secret(g)]}
    return card


def _is_secret(x: Any) -> bool:
    return isinstance(x, dict) and bool(x.get("secret"))


def notable_endpoint(rt: Runtime, id_: int | None, truth: bool = False) -> dict[str, Any]:
    def go(s: Session) -> dict[str, Any]:
        target = _featured_id(s) if id_ is None else id_
        if target is None:
            raise not_found("no one to feature yet")
        fn = getattr(s, "notable", None)
        data = _as_dict(fn(target, **_tk(truth))) if fn is not None else None
        if not isinstance(data, dict):
            data = _notable_fallback(rt, s, target)
        if data is None:
            raise not_found(f"no character {target}")
        data.setdefault("id", target)
        return _public_card(_with_species(rt, s, data), truth)

    return rt.call(go)


def _cached(
    rt: Runtime, name: str, s: Session, truth: bool, build: Callable[[], dict[str, Any]]
) -> dict[str, Any]:
    """Reuse the last result while the world has not moved (same turn, same last event)."""
    info = s.info()
    key = (info.world_id, info.turn, info.last_event_id, truth)
    hit = rt._story_cache.get(name)
    if hit is not None and hit[0] == key:
        return hit[1]
    value = build()
    rt._story_cache[name] = (key, value)
    return value


def stories_endpoint(rt: Runtime, truth: bool = False) -> dict[str, Any]:
    """``/api/stories``: running arcs (``story_arcs()``), recent turning points and the featured
    notable, everything the front page needs in one call."""

    def go(s: Session) -> dict[str, Any]:
        return _cached(rt, "stories", s, truth, lambda: build(s))

    def build(s: Session) -> dict[str, Any]:
        lookup = rt.names(s)
        info = s.info()
        out: dict[str, Any] = {"turn": info.turn, "date": info.date.to_dict(), "names": {}}
        arcs_fn = getattr(s, "story_arcs", None)
        out["arcs_available"] = arcs_fn is not None
        names: dict[str, str] = {}

        def arcs_of(status: str, limit: int) -> list[dict[str, Any]]:
            if arcs_fn is None:
                return []
            try:
                page = arcs_fn(limit=limit, status=status, **_tk(truth))
            except TypeError:  # an older api without the filters
                page = arcs_fn()
            data = _as_dict(page)
            if isinstance(data, dict):
                names.update(data.get("names") or {})
            return [a for a in _listing(page, "arcs") if truth or not _is_secret(a)]

        out["arcs"] = arcs_of("running", 10)
        out["ended_arcs"] = arcs_of("ended", 6)
        beats_fn = getattr(s, "story_beats", None)
        out["beats"] = (
            _listing(beats_fn(limit=14, **_tk(truth)), "beats")[-14:][::-1]
            if beats_fn is not None
            else []
        )
        refs: list[tuple[str, Any]] = []
        for arc in [*out["arcs"], *out["ended_arcs"]]:
            for x in [*(arc.get("subjects") or []), *(arc.get("people") or [])]:
                if isinstance(x, dict):
                    refs.append((x.get("kind", "character"), x.get("id")))
            for b in arc.get("beats") or []:
                refs += [(x["kind"], x["id"]) for x in b.get("subjects") or []]
        for b in out["beats"]:
            refs += [(x["kind"], x["id"]) for x in b.get("subjects") or []]
        # The featured notable is the first person in the top running story, else the ruler of
        # the largest realm.
        target = next(
            (
                x["id"]
                for arc in out["arcs"][:1]
                for x in arc.get("subjects") or []
                if isinstance(x, dict) and x.get("kind") == "character"
            ),
            None,
        )
        target = _featured_id(s) if target is None else target
        fn = getattr(s, "notable", None)
        card = _as_dict(fn(target, **_tk(truth))) if fn is not None and target is not None else None
        if not isinstance(card, dict) and target is not None:
            card = _notable_fallback(rt, s, target)
        if isinstance(card, dict):
            card = _with_species(rt, s, card)
        out["notable"] = _public_card(card, truth) if isinstance(card, dict) else None
        if truth:
            out["truth"] = True
        if isinstance(card, dict):
            names.update(card.get("names") or {})
        names.update(entity_names(lookup, refs))
        out["names"] = names
        return out

    return rt.call(go)


def chapters_endpoint(rt: Runtime) -> dict[str, Any]:
    """``/api/chapters``: the chronicle as chapters, built from the log: one per war and one per
    reign of a Crown, newest first, each with a one-line headline that is a plain sentence."""

    def go(s: Session) -> dict[str, Any]:
        return _cached(rt, "chapters", s, False, lambda: build(s))

    def build(s: Session) -> dict[str, Any]:
        state = s.state()
        crowns = {t.id for t in state.titles if t.tier == "crown"}
        crown_name = {t.id: t.name for t in state.titles if t.tier == "crown"}

        def scan(types: list[str]) -> list[EventRecord]:
            """Public events of these types; only events after the last scan are read."""
            key = tuple(types)
            world_id = s.info().world_id
            have = rt._scans.get(key)
            if have is None or have[0] != world_id:
                have = (world_id, 0, [])
            _, last, kept = have
            fresh: list[EventRecord] = []
            after: int | None = last
            while after is not None:
                page = s.events(after, MAX_EVENTS_LIMIT, types=types)
                fresh.extend(page.events)
                if page.events:
                    last = max(last, page.events[-1].id)
                after = page.events[-1].id if page.events and page.next_after_id else None
            kept = kept + rt.with_text(s, public_only(fresh))
            rt._scans[key] = (world_id, last, kept)
            return kept

        wars: dict[int, dict[str, Any]] = {}
        for e in scan(["war.declared", "war.ended"]):
            wid = e.details.get("war")
            if type(wid) is not int:
                continue
            w = wars.setdefault(wid, {"kind": "war", "id": wid, "end_turn": None, "ended": False})
            if e.type == "war.declared":
                w.update(title=e.details.get("name"), start_turn=e.turn, date=e.date.to_dict(),
                         headline=e.text, event_id=e.id)  # fmt: skip
            else:
                w.update(end_turn=e.turn, ended=True, headline=e.text, event_id=e.id)
                w.setdefault("start_turn", e.turn)
        chapters = [w for w in wars.values() if "start_turn" in w]
        passes: dict[int, list[EventRecord]] = {}
        for e in scan(["title.passed"]):
            tid = e.details.get("title")
            if tid in crowns:
                passes.setdefault(tid, []).append(e)
        for tid, evs in passes.items():
            for i, e in enumerate(evs):
                end = evs[i + 1].turn if i + 1 < len(evs) else None
                holder = e.details.get("to")
                chapters.append({
                    "kind": "reign", "id": e.id, "title": crown_name.get(tid), "title_id": tid,
                    "start_turn": e.turn, "end_turn": end, "date": e.date.to_dict(),
                    "headline": e.text, "event_id": e.id, "holder": holder,
                })  # fmt: skip
        chapters.sort(key=lambda c: (-c["start_turn"], c["kind"]))
        chapters = chapters[: MAX_CHAPTERS * 2]
        refs = [("character", c.get("holder")) for c in chapters if c["kind"] == "reign"]
        return {"turn": s.info().turn, "chapters": chapters,
                "names": entity_names(rt.names(s), refs)}  # fmt: skip

    return rt.call(go)


def chronicle_endpoint(rt: Runtime, house_id: int, query: dict[str, list[str]]) -> dict[str, Any]:
    truth = flag(query, "truth") is True
    after_id = parse_int(query.get("after_id", [None])[-1], "after_id", 0, 0, 2**53 - 1)
    limit = parse_int(query.get("limit", [None])[-1], "limit", 200, 1, MAX_EVENTS_LIMIT)
    data = view_endpoint(
        rt, "chronicle", house_id, what=f"house {house_id}", after_id=after_id, limit=limit,
        **_tk(truth),
    )  # fmt: skip
    return rt.call(lambda s: _tag_wars(rt, s, data, truth))


def _tag_wars(rt: Runtime, s: Session, data: dict[str, Any], truth: bool = False) -> dict[str, Any]:
    """Mark each chronicle line that belongs to a war, so the page can fold a war into one entry."""
    lookup = rt.names(s)
    wars: dict[str, str] = {}
    kept = []
    for line in data.get("lines") or []:
        record = (
            s.event(line["event_id"], **_tk(truth)) if type(line.get("event_id")) is int else None
        )
        if not truth and (record is None or record.visibility == "secret"):
            continue  # the api already filters; a second guard so a public chronicle never leaks
        kept.append(line)
        war = next((a for a in (record.actors if record else ()) if a.kind == "war"), None)
        if war is not None:
            line["war"] = war.id
            wars[str(war.id)] = lookup("war", war.id) or f"War {war.id}"
        if record is not None:
            line["type"] = record.type
    data["lines"] = kept
    if wars:
        data["wars"] = wars
    return data


def family_endpoint(rt: Runtime, character_id: int, query: dict[str, list[str]]) -> dict[str, Any]:
    up = parse_int(query.get("up", [None])[-1], "up", 2, 0, MAX_FAMILY_DEPTH)
    down = parse_int(query.get("down", [None])[-1], "down", 3, 0, MAX_FAMILY_DEPTH)
    return view_endpoint(
        rt, "family", character_id, what=f"character {character_id}", up=up, down=down
    )


def characters_endpoint(rt: Runtime, query: dict[str, list[str]]) -> dict[str, Any]:
    """``/api/characters?ids=1,2,3``: several character views in one call (for link labels)."""
    raw = query.get("ids", [""])[-1]
    try:
        ids = [int(x) for x in raw.split(",") if x.strip()]
    except ValueError:
        raise bad_request("ids must be a comma-separated list of integers") from None
    if not ids or len(ids) > MAX_BATCH_IDS or any(i < 0 for i in ids):
        raise bad_request(f"ids must list 1 to {MAX_BATCH_IDS} non-negative integers")
    return view_endpoint(
        rt,
        "characters",
        ids,
        what="characters",
        wrap="characters",
        **_tk(flag(query, "truth") is True),
    )


def flag(query: dict[str, list[str]], key: str) -> bool | None:
    raw = query.get(key, [None])[-1]
    if raw is None or raw == "":
        return None
    if raw in ("1", "true", "yes"):
        return True
    if raw in ("0", "false", "no"):
        return False
    raise bad_request(f"{key} must be 1 or 0")


def read_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    raw_length = handler.headers.get("Content-Length")
    if raw_length is None or raw_length.strip() == "":
        length = 0
    else:
        text = raw_length.strip()
        if not (text.isascii() and text.isdigit()) or len(text) > 12:
            raise bad_request("Content-Length must be a non-negative integer")
        length = int(text)
    if length > MAX_BODY_BYTES:
        raise ApiError(
            HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            "too_large",
            f"body is larger than {MAX_BODY_BYTES} bytes",
        )
    ctype = (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if ctype != "application/json":
        if length:
            handler.rfile.read(length)  # drain, so the client never sees a connection reset
        raise ApiError(
            HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
            "unsupported_media_type",
            "POST bodies must be application/json",
        )
    raw = handler.rfile.read(length) if length else b""
    if not raw.strip():
        return {}
    try:
        body = json.loads(raw)
    except ValueError:
        raise bad_request("body is not valid JSON") from None
    if not isinstance(body, dict):
        raise bad_request("body must be a JSON object")
    return body


def body_int(body: dict[str, Any], key: str) -> int | None:
    value = body.get(key)
    if value is None:
        return None
    if type(value) is not int:
        raise bad_request(f"{key} must be an integer")
    return value


def run_command(rt: Runtime, action: str, body: dict[str, Any]) -> dict[str, Any]:
    if action == "play":
        return rt.play().to_dict()
    if action == "pause":
        return rt.pause().to_dict()
    if action == "step":
        turns = body_int(body, "turns")
        return rt.step(1 if turns is None else turns).to_dict()
    if action == "speed":
        if "turns_per_second" not in body:
            raise bad_request("turns_per_second is required (a number, or null for max)")
        tps = body["turns_per_second"]
        if tps is not None and (type(tps) not in (int, float)):
            raise bad_request("turns_per_second must be a number or null")
        return rt.set_speed(None if tps is None else float(tps)).to_dict()
    if action == "fast_forward":
        turns, years = body_int(body, "turns"), body_int(body, "years")
        if (turns is None) == (years is None):
            raise bad_request("give exactly one of turns or years")
        if years is not None:
            turns_per_year = rt.call(lambda s: s.info().turns_per_year)
            turns = years * turns_per_year
        assert turns is not None
        return rt.fast_forward(turns).to_dict()
    if action == "save":
        return rt.save().to_dict()
    raise not_found(f"unknown run action {action!r}")


# --------------------------------------------------------------------------------------------
# HTTP layer
# --------------------------------------------------------------------------------------------


def static_file(name: str) -> bytes:
    return (
        importlib.resources.files("livingworld.viewers.debug").joinpath("static", name).read_bytes()
    )


class ViewerServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # never share a port with another process (Windows semantics)

    def __init__(self, runtime: Runtime, port: int = DEFAULT_PORT, *, verbose: bool = False):
        self.runtime = runtime
        self.verbose = verbose
        super().__init__(("127.0.0.1", port), Handler)

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def allowed_hosts(self) -> set[str]:
        return {f"{h}:{self.port}" for h in ("127.0.0.1", "localhost", "[::1]")}


class Handler(BaseHTTPRequestHandler):
    server: ViewerServer
    server_version = "LivingWorldDebugViewer/1"
    protocol_version = "HTTP/1.1"

    # ---- plumbing ----------------------------------------------------------------------------

    def log_message(self, format: str, *args: Any) -> None:
        if self.server.verbose:
            super().log_message(format, *args)

    def _send(
        self,
        status: HTTPStatus,
        body: bytes,
        ctype: str,
        *,
        cache: str = "no-store",
        extra: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        extra = {"Connection": "close"} if self.close_connection else None
        self._send(
            status, dumps(data).encode("utf-8"), "application/json; charset=utf-8", extra=extra
        )

    def _error(self, err: ApiError) -> None:
        # A request body may be left unread; never reuse this connection for another request.
        self.close_connection = True
        self._json(
            {"error": {"code": err.code, "message": err.message}},
            err.status,
        )

    def _guarded(self, fn: Callable[[], None]) -> None:
        try:
            host = self.headers.get("Host")
            if host not in self.server.allowed_hosts():
                raise ApiError(HTTPStatus.FORBIDDEN, "forbidden", "unexpected Host header")
            fn()
        except ApiError as err:
            self._error(err)
        except TimeoutError:
            self._error(ApiError(HTTPStatus.SERVICE_UNAVAILABLE, "busy", "the world is busy"))
        except (ConnectionError, BrokenPipeError):
            pass
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            self._error(
                ApiError(
                    HTTPStatus.INTERNAL_SERVER_ERROR, "internal", f"{type(exc).__name__}: {exc}"
                )
            )

    # ---- routing ---------------------------------------------------------------------------

    def do_GET(self) -> None:
        self._guarded(self._get)

    def do_HEAD(self) -> None:
        self._guarded(self._get)

    def do_POST(self) -> None:
        self._guarded(self._post)

    def _get(self) -> None:
        url = urlsplit(self.path)
        parts = [p for p in url.path.split("/") if p]
        rt = self.server.runtime
        if not parts:
            self._send(HTTPStatus.OK, static_file("index.html"), STATIC_FILES["index.html"])
        elif parts[0] == "static" and len(parts) == 2 and parts[1] in STATIC_FILES:
            self._send(HTTPStatus.OK, static_file(parts[1]), STATIC_FILES[parts[1]])
        elif parts[0] != "api":
            raise not_found(f"no such page {url.path!r}")
        elif parts[1:] == ["status"]:
            self._json(rt.status().to_dict())
        elif parts[1:] == ["info"]:
            self._json(rt.call(lambda s: s.info().to_dict()))
        elif parts[1:] == ["map"]:
            body = rt.map_json()
            self._send(HTTPStatus.OK, body, "application/json; charset=utf-8", cache="no-cache")
        elif parts[1:] == ["state"]:
            self._json(rt.call(lambda s: s.state().to_dict()))
        elif parts[1:] == ["events"]:
            self._json(events_endpoint(rt, parse_qs(url.query)))
        elif len(parts) == 3 and parts[1] == "events":
            self._json(event_endpoint(rt, self._id(parts[2], "event"), self._truth(url)))
        elif len(parts) == 3 and parts[1] == "provinces":
            self._json(province_endpoint(rt, self._id(parts[2], "province")))
        elif parts[1:] == ["politics"]:
            self._json(politics_endpoint(rt, parse_qs(url.query), self._truth(url)))
        elif len(parts) == 3 and parts[1] == "wars":
            self._json(war_endpoint(rt, self._id(parts[2], "war")))
        elif len(parts) == 4 and parts[1] == "realms" and parts[3] == "economy":
            self._json(economy_endpoint(rt, self._id(parts[2], "realm")))
        elif parts[1:] == ["alliances"]:
            self._json(alliances_endpoint(rt))
        elif parts[1:] == ["factions"]:
            self._json(factions_endpoint(rt))
        elif parts[1:] == ["intrigue"]:
            self._json(intrigue_endpoint(rt, self._truth(url)))
        elif parts[1:] == ["species"]:
            self._json(view_endpoint(rt, "species_overview", what="species"))
        elif parts[1:] == ["stories"]:
            self._json(stories_endpoint(rt, self._truth(url)))
        elif parts[1:] == ["chapters"]:
            self._json(chapters_endpoint(rt))
        elif parts[1:] == ["notable"]:
            self._json(notable_endpoint(rt, None, self._truth(url)))
        elif len(parts) == 3 and parts[1] == "notable":
            self._json(notable_endpoint(rt, self._id(parts[2], "character"), self._truth(url)))
        elif parts[1:] == ["beats"]:
            self._json(beats_endpoint(rt, parse_qs(url.query), self._truth(url)))
        elif parts[1:] == ["overlay"]:
            self._json(overlay_endpoint(rt, parse_qs(url.query)))
        else:
            self._json(self._people(rt, parts[1:], parse_qs(url.query), url.path))

    def _people(
        self, rt: Runtime, parts: list[str], query: dict[str, list[str]], path: str
    ) -> dict[str, Any]:
        """Step 2 reads: characters, houses, titles, family trees and chronicles."""
        n = len(parts)
        tk = _tk(flag(query, "truth") is True)
        if parts == ["houses"]:
            alive = flag(query, "alive")
            kw = {} if alive is None else {"alive": alive}
            return view_endpoint(rt, "houses", what="houses", wrap="houses", **kw)
        if parts == ["characters"]:
            return characters_endpoint(rt, query)
        if parts == ["titles"]:
            return view_endpoint(rt, "titles", what="titles", wrap="titles")
        if n >= 2 and parts[0] in ("characters", "houses", "titles"):
            kind = parts[0][:-1]
            id_ = self._id(parts[1], kind)
            if n == 2:
                return view_endpoint(
                    rt, kind, id_, what=f"{kind} {id_}", **(tk if kind == "character" else {})
                )
            if n == 3 and kind == "character" and parts[2] == "family":
                return family_endpoint(rt, id_, query)
            if n == 3 and kind == "house" and parts[2] == "members":
                living = flag(query, "living")
                return view_endpoint(
                    rt, "house_members", id_, what=f"house {id_}", wrap="members",
                    living=True if living is None else living,
                )  # fmt: skip
            if n == 3 and kind == "house" and parts[2] == "chronicle":
                return chronicle_endpoint(rt, id_, query)
        raise not_found(f"no such endpoint {path!r}")

    def _post(self) -> None:
        url = urlsplit(self.path)
        parts = [p for p in url.path.split("/") if p]
        body = read_body(self)
        if len(parts) == 3 and parts[:2] == ["api", "run"]:
            self._json(run_command(self.server.runtime, parts[2], body))
        else:
            raise not_found(f"no such endpoint {url.path!r}")

    @staticmethod
    def _truth(url: Any) -> bool:
        return flag(parse_qs(url.query), "truth") is True

    @staticmethod
    def _id(raw: str, what: str) -> int:
        if not raw.isdigit():
            raise not_found(f"no {what} {raw!r}")
        if not is_id(raw):  # '²' and friends pass isdigit() but are not numbers; or too long
            raise bad_request(f"a {what} id is a plain number of at most 16 digits")
        return int(raw)


def serve(
    factory: Callable[[], Session],
    *,
    port: int = DEFAULT_PORT,
    target_tps: float | None = DEFAULT_TPS,
    verbose: bool = False,
) -> tuple[ViewerServer, Runtime, threading.Thread]:
    """Start the sim thread and the HTTP server (in a background thread). Caller stops both."""
    runtime = Runtime(factory, target_tps=target_tps)
    runtime.start()
    try:
        server = ViewerServer(runtime, port, verbose=verbose)
    except BaseException:
        runtime.stop()
        raise
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
    )
    thread.start()
    return server, runtime, thread


def shutdown(server: ViewerServer, runtime: Runtime, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(5)
    runtime.stop()
