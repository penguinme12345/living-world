"""Odd ids and parameters are a 400 (or a plain 404), never a 500."""

from __future__ import annotations

from typing import Any

import pytest

from tests.viewers.test_stories import sviewer  # noqa: F401

SUPERSCRIPT = "%C2%B2"  # '²': str.isdigit() is true, int() fails
ARABIC = "%D9%A1%D9%A2"
HUGE = "9" * 5000


@pytest.mark.parametrize(
    "path",
    [
        f"/api/events?actor=character:{SUPERSCRIPT}",
        f"/api/events?place=province:{SUPERSCRIPT}",
        f"/api/events?actor=character:{HUGE}",
        f"/api/events?actor=character:{'1' * 17}",
        f"/api/events/{SUPERSCRIPT}",
        f"/api/events/{HUGE}",
        f"/api/characters/{SUPERSCRIPT}",
        f"/api/characters/{HUGE}",
        f"/api/characters/{SUPERSCRIPT}/family",
        f"/api/houses/{SUPERSCRIPT}/chronicle",
        f"/api/houses/{HUGE}",
        f"/api/titles/{SUPERSCRIPT}",
        f"/api/wars/{SUPERSCRIPT}",
        f"/api/realms/{SUPERSCRIPT}/economy",
        f"/api/notable/{SUPERSCRIPT}",
        f"/api/provinces/{SUPERSCRIPT}",
        f"/api/characters?ids={SUPERSCRIPT}",
        f"/api/characters?ids={HUGE}",
        f"/api/events?after_id={SUPERSCRIPT}",
        f"/api/events?limit={HUGE}",
        f"/api/beats?after_turn={SUPERSCRIPT}",
        f"/api/beats?limit={HUGE}",
        f"/api/houses/0/chronicle?after_id={SUPERSCRIPT}",
        f"/api/characters/0/family?up={SUPERSCRIPT}",
        "/api/events?truth=maybe",
        "/api/overlay?mode=%FF",
        "/api/events/%FF",
    ],
)
def test_odd_input_is_never_a_server_error(sviewer: Any, path: str) -> None:  # noqa: F811
    status, _ = sviewer.get(path)
    assert 400 <= status < 500, (path, status)


RAW_TARGETS = [
    b"/api/events/\xb2",
    b"/api/characters/\xb2",
    b"/api/events?actor=character:\xb2",
]


@pytest.mark.parametrize("target", RAW_TARGETS)
def test_a_raw_non_ascii_digit_byte_is_a_bad_request(sviewer: Any, target: bytes) -> None:  # noqa: F811
    import socket

    host = b"127.0.0.1:%d" % sviewer.port
    head = b"GET " + target + b" HTTP/1.1\r\nHost: " + host + b"\r\nConnection: close\r\n\r\n"
    with socket.create_connection(("127.0.0.1", sviewer.port), timeout=10) as sock:
        sock.sendall(head)
        reply = b""
        while chunk := sock.recv(4096):
            reply += chunk
    assert reply.split(b" ", 2)[1] == b"400", reply
