"""Debug viewer server over a small real world (livingworld.api.LiveSession)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from livingworld.api import LiveSession
from livingworld.contracts import NO_PROVINCE, EventPage, MapSnapshot, StateSnapshot
from livingworld.contracts.run import RunStatus
from livingworld.viewers.debug.server import serve, shutdown

SMALL = {"width": 96, "height": 64, "province_target": 40, "min_province_cells": 20,
         "realm_count": 4}  # fmt: skip
SEED = 3


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        import http.client
        import json

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {"Host": f"127.0.0.1:{self.port}"}
        data = None
        if method == "POST":
            headers["Content-Type"] = "application/json"
            data = json.dumps(body or {}).encode()
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())
        finally:
            conn.close()

    def get(self, path: str) -> Any:
        status, data = self.call("GET", path)
        assert status == 200, (path, data)
        return data

    def post(self, path: str, body: Any = None) -> Any:
        status, data = self.call("POST", path, body)
        assert status == 200, (path, data)
        return data

    def all_events(self, limit: int = 500) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        after = 0
        while True:
            page = self.get(f"/api/events?after_id={after}&limit={limit}&truth=1")
            if not page["events"]:
                return out
            out.extend(page["events"])
            after = page["events"][-1]["id"]


def start(world_dir: Path | None = None) -> Iterator[Client]:
    server, runtime, thread = serve(
        lambda: LiveSession.create(SEED, world_dir, **SMALL), port=0, target_tps=None
    )
    try:
        yield Client(server.port)
    finally:
        shutdown(server, runtime, thread)


@pytest.fixture(scope="module")
def live() -> Iterator[Client]:
    yield from start()


def test_map_rasters_are_consistent(live: Client) -> None:
    snap = MapSnapshot.from_dict(live.get("/api/map"))
    ids = snap.province_ids.values()
    assert len(ids) == snap.width * snap.height
    known = {p.id for p in snap.provinces}
    used = {i for i in ids if i != NO_PROVINCE}
    assert used == known, "every cell id is a province and every province has cells"
    water = snap.water.values()
    assert all(w == 0 for i, w in zip(ids, water, strict=True) if i != NO_PROVINCE)


def test_state_owners_are_realms(live: Client) -> None:
    state = StateSnapshot.from_dict(live.get("/api/state"))
    realms = {r.id for r in state.realms}
    assert len(realms) == SMALL["realm_count"]
    assert {p.owner for p in state.provinces if p.owner is not None} <= realms


def test_stepping_paging_and_text(live: Client) -> None:
    start_turn = live.get("/api/status")["turn"]
    st = RunStatus.from_dict(live.post("/api/run/step", {"turns": 24}))
    assert st.turn == start_turn + 24 and st.state == "paused"
    big = live.all_events(500)
    small = live.all_events(7)
    assert [e["id"] for e in big] == [e["id"] for e in small]
    assert [e["id"] for e in big] == list(range(1, len(big) + 1)), "ids contiguous from 1"
    assert big[-1]["id"] == st.last_event_id
    EventPage.from_dict({"schema_version": big[0]["schema_version"], "world_id": "w",
                         "events": big})  # fmt: skip
    for e in big:
        assert e["text"] and "{" not in e["text"], e


def test_event_detail_and_province_panel(live: Client) -> None:
    live.post("/api/run/step", {"turns": 24})
    changes = live.get("/api/events?types=province.development_changed&limit=500")["events"]
    caused = [e for e in changes if e["caused_by"]]
    assert caused, "harvests in two years should move some development"
    change = caused[0]
    cause = live.get(f"/api/events/{change['caused_by'][0]}")
    assert cause["type"] == "province.harvest"
    assert change["id"] in cause["effects"]
    pid = change["place"]["id"]
    panel = live.get(f"/api/provinces/{pid}")
    assert panel["info"]["id"] == pid
    ids = [e["id"] for e in panel["recent_events"]]
    assert change["id"] in ids and ids == sorted(ids, reverse=True)
    assert all(e["place"]["id"] == pid for e in panel["recent_events"])
    if panel["state"]["owner"] is not None:
        assert panel["owner"]["id"] == panel["state"]["owner"]


def test_type_prefix_filter(live: Client) -> None:
    events = live.get("/api/events?type_prefix=calendar.&limit=500")["events"]
    assert events and all(e["type"].startswith("calendar.") for e in events)


def test_fast_forward_and_play(live: Client) -> None:
    before = live.get("/api/status")["turn"]
    live.post("/api/run/fast_forward", {"years": 2})
    deadline = time.monotonic() + 30
    while live.get("/api/status")["state"] != "paused":
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert live.get("/api/status")["turn"] == before + 24
    live.post("/api/run/play")
    time.sleep(0.3)
    st = live.post("/api/run/pause")
    assert st["turn"] > before + 24 and st["state"] == "paused"


def test_in_memory_world_cannot_save(live: Client) -> None:
    status, data = live.call("POST", "/api/run/save")
    assert status == 409 and data["error"]["code"] == "conflict"


def test_save_to_a_world_directory(tmp_path: Path) -> None:
    gen = start(tmp_path / "w")
    client = next(gen)
    try:
        client.post("/api/run/step", {"turns": 5})
        info = client.post("/api/run/save")
        assert info["turn"] == 5
    finally:
        next(gen, None)


def test_viewing_does_not_change_the_world() -> None:
    """Stepping through the server in odd chunks, with reads in between, gives the same log
    and state as stepping a session directly."""
    gen = start()
    client = next(gen)
    try:
        for n in (1, 5, 12, 3, 15):
            client.post("/api/run/step", {"turns": n})
            client.get("/api/state")
            client.get("/api/events?after_id=0&limit=3")
        via_viewer = client.all_events()
        state_viewer = client.get("/api/state")
    finally:
        next(gen, None)
    direct = LiveSession.create(SEED, None, **SMALL)
    try:
        direct.step(36)
        page = direct.events(0, 5000, truth=True)
        assert [e.to_dict() for e in page.events] == via_viewer
        assert direct.state().to_dict() == state_viewer
    finally:
        direct.close()
