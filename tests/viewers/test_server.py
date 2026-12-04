"""Debug viewer server against a fake session: endpoints, errors, guards, run control."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from livingworld.contracts import EventPage, EventRecord, MapSnapshot, StateSnapshot, WorldInfo
from livingworld.contracts.run import RunStatus


def wait_for(predicate: Any, timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition not reached in time")


# ---- reads ----------------------------------------------------------------------------------


def test_status_is_a_run_status(viewer: Any) -> None:
    status, data = viewer.get("/api/status")
    assert status == 200
    st = RunStatus.from_dict(data)
    assert (st.world_id, st.seed, st.turn, st.state) == ("fake-world", 1, 0, "paused")
    assert st.last_event_id == 4
    assert st.actual_tps is None


def test_info_map_and_state_parse_as_contracts(viewer: Any) -> None:
    for path, cls in (
        ("/api/info", WorldInfo),
        ("/api/map", MapSnapshot),
        ("/api/state", StateSnapshot),
    ):
        status, data = viewer.get(path)
        assert status == 200, path
        cls.from_dict(data)
    _, data = viewer.get("/api/map")
    snap = MapSnapshot.from_dict(data)
    assert snap.province_at(0, 0) is None and snap.province_at(5, 4) == 3


def test_events_have_rendered_text_and_page(viewer: Any) -> None:
    status, data = viewer.get("/api/events?after_id=0&limit=2")
    assert status == 200
    page = EventPage.from_dict(data)
    assert [e.id for e in page.events] == [1, 2]
    assert page.events[1].text == "Crown of Vell was founded, seated at Vell."
    status, data = viewer.get(f"/api/events?after_id={page.next_after_id}")
    assert [e["id"] for e in data["events"]] == [3, 4]


def test_events_filters(viewer: Any) -> None:
    viewer.post("/api/run/step", {"turns": 12})
    _, data = viewer.get("/api/events?types=province.harvest,calendar.year_began")
    assert {e["type"] for e in data["events"]} == {"province.harvest", "calendar.year_began"}
    _, data = viewer.get("/api/events?place=province:1")
    assert data["events"] and all(e["place"]["id"] == 1 for e in data["events"])
    _, data = viewer.get("/api/events?actor=realm:1")
    assert [e["type"] for e in data["events"]] == ["realm.founded"]


def test_event_by_id_with_effects(viewer: Any) -> None:
    status, data = viewer.get("/api/events/1")
    assert status == 200
    record = EventRecord.from_dict(data)
    assert record.text and record.text.startswith("The world took shape")
    assert data["effects"] == [2, 3]


def test_province_detail_composes_map_state_and_events(viewer: Any) -> None:
    viewer.post("/api/run/step", {"turns": 24})
    status, data = viewer.get("/api/provinces/1")
    assert status == 200
    assert data["info"]["name"] == "Orrin"
    assert {k: data["state"][k] for k in ("id", "owner", "development")} == {
        "id": 1,
        "owner": 0,
        "development": 7,
    }
    assert data["owner"]["name"] == "Crown of Vell"
    ids = [e["id"] for e in data["recent_events"]]
    assert ids == sorted(ids, reverse=True) and len(ids) == 4
    assert all(e["text"] for e in data["recent_events"])
    _, unowned = viewer.get("/api/provinces/3")
    assert unowned["owner"] is None and unowned["recent_events"] == []


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("/api/provinces/99", 404),
        ("/api/provinces/abc", 404),
        ("/api/events/999", 404),
        ("/api/events/0", 404),
        ("/api/nope", 404),
        ("/nope", 404),
        ("/api/events?after_id=-1", 400),
        ("/api/events?after_id=x", 400),
        ("/api/events?limit=0", 400),
        ("/api/events?limit=501", 400),
        ("/api/events?place=province", 400),
        ("/api/events?actor=realm:x", 400),
    ],
)
def test_read_errors(viewer: Any, path: str, code: int) -> None:
    status, data = viewer.get(path)
    assert status == code
    assert set(data["error"]) == {"code", "message"}


# ---- static files -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "ctype"),
    [
        ("/", "text/html"),
        ("/static/index.html", "text/html"),
        ("/static/app.js", "text/javascript"),
        ("/static/style.css", "text/css"),
    ],
)
def test_static_files(viewer: Any, path: str, ctype: str) -> None:
    status, body, headers = viewer.request("GET", path)
    assert status == 200
    assert headers["content-type"].startswith(ctype)
    assert len(body) > 100


@pytest.mark.parametrize(
    "path",
    [
        "/static/../server.py",
        "/static/..%2fserver.py",
        "/static/server.py",
        "/static/",
        "/static/sub/app.js",
        "/../pyproject.toml",
    ],
)
def test_no_path_traversal(viewer: Any, path: str) -> None:
    status, _ = viewer.get(path)
    assert status == 404


# ---- guards ---------------------------------------------------------------------------------


@pytest.mark.parametrize("host", ["evil.example:80", "127.0.0.1:1", "attacker.localhost"])
def test_foreign_host_header_is_rejected(viewer: Any, host: str) -> None:
    status, data = viewer.get("/api/status", headers={"Host": host})
    assert status == 403 and data["error"]["code"] == "forbidden"


def test_localhost_host_header_is_accepted(viewer: Any) -> None:
    status, _ = viewer.get("/api/status", headers={"Host": f"localhost:{viewer.port}"})
    assert status == 200


def test_post_requires_json_content_type(viewer: Any) -> None:
    status, _ = viewer.post(
        "/api/run/play", raw_body=b"x=1", headers={"Content-Type": "text/plain"}
    )
    assert status == 415
    assert viewer.get("/api/status")[1]["state"] == "paused"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/run/step", {"turns": 0}),
        ("/api/run/step", {"turns": "3"}),
        ("/api/run/step", {"turns": 10**6}),
        ("/api/run/speed", {}),
        ("/api/run/speed", {"turns_per_second": -1}),
        ("/api/run/speed", {"turns_per_second": "fast"}),
        ("/api/run/fast_forward", {}),
        ("/api/run/fast_forward", {"years": 1, "turns": 12}),
        ("/api/run/fast_forward", {"turns": 0}),
    ],
)
def test_bad_commands(viewer: Any, path: str, body: dict[str, Any]) -> None:
    status, data = viewer.post(path, body)
    assert status == 400, data


def test_malformed_json_body(viewer: Any) -> None:
    status, _ = viewer.post(
        "/api/run/step", raw_body=b"{not json", headers={"Content-Type": "application/json"}
    )
    assert status == 400
    status, _ = viewer.post(
        "/api/run/step", raw_body=b"[1]", headers={"Content-Type": "application/json"}
    )
    assert status == 400


def test_unknown_run_action(viewer: Any) -> None:
    assert viewer.post("/api/run/explode", {})[0] == 404


# ---- run control ------------------------------------------------------------------------------


def test_step_advances_and_reports_events(viewer: Any) -> None:
    status, data = viewer.post("/api/run/step", {"turns": 12})
    assert status == 200
    st = RunStatus.from_dict(data)
    assert st.turn == 12 and st.state == "paused"
    assert st.date.year == 2 and st.date.month == 1
    assert st.last_event_id == viewer.session.events_log[-1].id
    assert viewer.post("/api/run/step", {})[1]["turn"] == 13  # default 1 turn


def test_play_pause_and_step_conflict(make_viewer: Any) -> None:
    v = make_viewer(target_tps=50.0)
    assert v.post("/api/run/play")[1]["state"] == "running"
    wait_for(lambda: v.get("/api/status")[1]["turn"] >= 5)
    status, data = v.post("/api/run/step", {"turns": 1})
    assert status == 409 and data["error"]["code"] == "conflict"
    st = v.get("/api/status")[1]
    assert st["actual_tps"] is None or st["actual_tps"] > 0
    paused = v.post("/api/run/pause")[1]
    assert paused["state"] == "paused" and paused["actual_tps"] is None
    time.sleep(0.2)
    assert v.get("/api/status")[1]["turn"] == paused["turn"]


def test_speed_is_respected_roughly(make_viewer: Any) -> None:
    v = make_viewer(target_tps=20.0)
    v.post("/api/run/play")
    time.sleep(1.0)
    turns = v.post("/api/run/pause")[1]["turn"]
    assert 4 <= turns <= 40, turns


def test_max_speed_and_fast_forward(make_viewer: Any) -> None:
    v = make_viewer()
    st = v.post("/api/run/speed", {"turns_per_second": None})[1]
    assert st["target_tps"] is None
    st = v.post("/api/run/fast_forward", {"years": 5})[1]
    assert st["state"] in ("fast_forward", "paused")
    wait_for(lambda: v.get("/api/status")[1]["state"] == "paused")
    st = v.get("/api/status")[1]
    assert st["turn"] == 60 and st["ff_remaining"] == 0
    v.post("/api/run/fast_forward", {"turns": 7})
    wait_for(lambda: v.get("/api/status")[1]["state"] == "paused")
    assert v.get("/api/status")[1]["turn"] == 67


def test_pause_interrupts_fast_forward(make_viewer: Any) -> None:
    v = make_viewer(step_delay=0.01)
    v.post("/api/run/fast_forward", {"years": 100})
    time.sleep(0.2)
    st = v.post("/api/run/pause")[1]
    assert st["state"] == "paused" and st["ff_remaining"] == 0
    assert st["turn"] < 1200


def test_engine_error_is_reported_and_reads_still_work(make_viewer: Any) -> None:
    v = make_viewer(fail_at_turn=3)
    status, data = v.post("/api/run/step", {"turns": 10})
    assert status == 200
    assert data["state"] == "error" and "simulated engine failure" in data["error"]
    assert v.post("/api/run/play")[0] == 409
    assert v.get("/api/state")[0] == 200
    assert v.get("/api/events?after_id=0")[0] == 200


def test_save(viewer: Any) -> None:
    status, data = viewer.post("/api/run/save")
    assert status == 200
    WorldInfo.from_dict(data)
    assert viewer.session.saved == 1


# ---- threading ------------------------------------------------------------------------------


def test_only_the_sim_thread_touches_the_session(make_viewer: Any) -> None:
    v = make_viewer(target_tps=240.0)
    v.post("/api/run/play")
    errors: list[BaseException] = []

    def hammer() -> None:
        try:
            last_turn = -1
            for i in range(25):
                for path in ("/api/status", "/api/state", f"/api/events?after_id={i}",
                             "/api/provinces/1", "/api/events/2"):  # fmt: skip
                    status, data = v.get(path)
                    assert status == 200, (path, data)
                turn = v.get("/api/status")[1]["turn"]
                assert turn >= last_turn
                last_turn = turn
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=hammer) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    v.post("/api/run/pause")
    assert not errors, errors[0]
    assert v.session.threads == {v.runtime.sim_thread.ident}
    assert v.session.turn > 0


def test_shutdown_closes_the_session_on_the_sim_thread(make_viewer: Any) -> None:
    v = make_viewer()
    sim = v.runtime.sim_thread
    v.runtime.stop()
    assert v.session.closed
    assert not sim.is_alive()
    assert v.session.threads == {sim.ident}
    status, _ = v.get("/api/status")
    assert status == 503


def test_startup_failure_is_reported() -> None:
    from livingworld.viewers.debug.server import serve

    def boom() -> Any:
        raise ValueError("no such world")

    with pytest.raises(RuntimeError, match="no such world"):
        serve(boom, port=0)


# ---- review fixes: call timeouts and Content-Length ---------------------------------------


def test_timed_out_call_is_cancelled_and_never_runs(make_viewer: Any) -> None:
    from livingworld.viewers.debug.server import ApiError

    v = make_viewer()
    release = threading.Event()
    blocker = threading.Thread(target=lambda: v.runtime.call(lambda s: release.wait(5)))
    blocker.start()
    time.sleep(0.1)  # the sim thread is now busy with the blocking call
    ran: list[bool] = []
    with pytest.raises(ApiError) as info:
        v.runtime.call(lambda s: ran.append(True) or s.step(12), timeout=0.05)
    assert info.value.code == "busy" and "cancelled" in info.value.message
    release.set()
    blocker.join(5)
    time.sleep(0.2)
    assert ran == []
    assert v.get("/api/status")[1]["turn"] == 0, "the cancelled step must not run later"


def _raw_post(port: int, headers: str, body: bytes = b"") -> tuple[int, bytes]:
    import socket

    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        request = (
            f"POST /api/run/step HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            f"Content-Type: application/json\r\n{headers}\r\n"
        ).encode() + body
        sock.sendall(request)
        data = b""
        while chunk := sock.recv(65536):
            data += chunk
    status = int(data.split(b" ", 2)[1])
    return status, data


@pytest.mark.parametrize("length", ["-1", "abc", "1.5", "+3", "0x10", "1 2", "١٢"])
def test_invalid_content_length_is_rejected(viewer: Any, length: str) -> None:
    status, data = _raw_post(viewer.port, f"Content-Length: {length}\r\n".encode().decode())
    assert status == 400, data
    assert b"Content-Length" in data
    assert viewer.get("/api/status")[1]["turn"] == 0


def test_oversized_body_is_rejected_and_connection_closed(viewer: Any) -> None:
    status, data = _raw_post(viewer.port, f"Content-Length: {64 * 1024 + 1}\r\n")
    assert status == 413
    assert b"Connection: close" in data


def test_valid_content_length_still_works(viewer: Any) -> None:
    body = b'{"turns": 2}'
    status, data = _raw_post(
        viewer.port, f"Content-Length: {len(body)}\r\nConnection: close\r\n", body
    )
    assert status == 200, data
    assert viewer.get("/api/status")[1]["turn"] == 2
