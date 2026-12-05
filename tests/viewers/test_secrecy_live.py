"""Secrecy on a real world: no public endpoint carries a secret event, its id or a murder cause."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from livingworld.api import LiveSession
from livingworld.viewers.debug.server import serve, shutdown
from tests.viewers.test_live_world import Client

EVENT_ID_KEYS = ("event_id", "caused_by", "cause_events", "effects")


@pytest.fixture(scope="module")
def world() -> Iterator[tuple[Client, set[int], list[dict[str, Any]]]]:
    server, runtime, thread = serve(lambda: LiveSession.create(4, None), port=0, target_tps=None)
    client = Client(server.server_address[1])
    try:
        client.post("/api/run/step", {"turns": 480})
        secret: set[int] = set()
        events: list[dict[str, Any]] = []
        after = 0
        while True:
            page = client.get(f"/api/events?after_id={after}&limit=500&truth=1")
            events += page["events"]
            secret |= {e["id"] for e in page["events"] if e["visibility"] == "secret"}
            if page.get("next_after_id") is None or not page["events"]:
                break
            after = page["scanned_to"]
        assert secret, "the world must have schemes for this test to mean anything"
        yield client, secret, events
    finally:
        shutdown(server, runtime, thread)


def walk(node: Any, secret: set[int], where: str) -> None:
    if isinstance(node, dict):
        if node.get("truth") is True and "kind" in node:  # a scheme or secret: only once exposed
            exposed = node.get("discovered_turn") or node.get("exposed_turn")
            assert exposed is not None, f"{where}: an unexposed plot {node}"
        if node.get("visibility") == "secret":
            raise AssertionError(f"{where}: a secret record {node.get('id')}")
        if node.get("cause") == "murder":
            raise AssertionError(f"{where}: a murder cause")
        for key, value in node.items():
            if key in ("text", "death_cause"):
                assert "murder" not in str(value).lower(), f"{where}: {value!r}"
            if key in EVENT_ID_KEYS:
                ids = value if isinstance(value, list) else [value]
                bad = secret & {i for i in ids if isinstance(i, int)}
                assert not bad, f"{where}: secret event ids {sorted(bad)} in {key}"
            walk(value, secret, where)
    elif isinstance(node, list):
        for item in node:
            walk(item, secret, where)


def test_public_endpoints_hide_secrets(world: Any) -> None:
    client, secret, events = world
    paths = [
        "/api/politics", "/api/alliances", "/api/factions", "/api/beats?limit=1000",
        "/api/stories", "/api/chapters", "/api/notable", "/api/events?latest=500",
        "/api/events?type_prefix=scheme&limit=500", "/api/events?type_prefix=secret&limit=500",
    ]  # fmt: skip
    victims = {
        a["id"]
        for e in events
        if e["type"] == "character.died"
        for a in e["actors"]
        if a["kind"] == "character"
    }
    houses = {a["id"] for e in events for a in e["actors"] if a["kind"] == "house"}
    paths += [f"/api/characters/{i}" for i in sorted(victims)[:25]]
    paths += [f"/api/houses/{h}/chronicle" for h in sorted(houses)[:12]]
    for path in paths:
        status, data = client.call("GET", path)
        assert status == 200, (path, data)
        walk(data, secret, path)
    for i in sorted(secret)[:15]:
        assert client.call("GET", f"/api/events/{i}")[0] == 404
        assert client.call("GET", f"/api/events/{i}?truth=1")[0] == 200
    public = [e for e in events if e["visibility"] != "secret"]
    for e in public[:300]:  # public events show no secret cause and no secret link
        status, data = client.call("GET", f"/api/events/{e['id']}")
        assert status == 200
        walk(data, secret, f"/api/events/{e['id']}")


def test_intrigue_is_truth_only(world: Any) -> None:
    client, _secret, _ = world
    assert client.call("GET", "/api/intrigue")[0] == 403
    status, data = client.call("GET", "/api/intrigue?truth=1")
    assert status == 200 and data["truth"] is True and data["schemes"]
