"""Step 1 gate evidence, on the default config (240x160, about 200 provinces, 12 crowns).

(a) same seed -> same map hash and the same hash chain over the first 100 turns, in this process
    and in subprocesses under PYTHONHASHSEED 0 and 4242;
(b) save at turn 37, reload, continue to 120 == 120 turns straight;
(c) the engine and api run with no viewer or server module importable;
(d) replaying the saved event log reproduces the state hash.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from functools import cache
from pathlib import Path
from types import SimpleNamespace

import pytest

from livingworld.engine import HashChain, Simulation, WorldConfig, hash_chain, rebuild_from_log
from livingworld.engine import loop as loop_module
from livingworld.engine.persist import load_world
from livingworld.eventlog import EventStore

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED = 11
TURNS = 100


@cache
def chain(seed: int = SEED, turns: int = TURNS) -> HashChain:
    return hash_chain(WorldConfig(seed=seed), turns)


# ---- (a) determinism ------------------------------------------------------------------------


def test_same_seed_same_chain_in_process() -> None:
    a = chain()
    b = hash_chain(WorldConfig(seed=SEED), TURNS)
    assert a == b
    assert len(a.links) == TURNS + 1 and len(set(a.links)) == TURNS + 1
    assert len(set(a.state_hashes)) > 10, "state actually changes over 100 turns"


def test_different_seed_different_chain() -> None:
    other = hash_chain(WorldConfig(seed=SEED + 1), 3)
    assert other.map_hash != chain().map_hash
    assert other.links[0] != chain().links[0]


_CHILD = (
    "import json, sys\n"
    "from livingworld.engine import WorldConfig, hash_chain\n"
    "c = hash_chain(WorldConfig(seed=int(sys.argv[1])), int(sys.argv[2]))\n"
    "print(json.dumps({'map_hash': c.map_hash, 'links': list(c.links),"
    " 'digest': c.event_digest}))\n"
)


@pytest.mark.parametrize("hashseed", ["0", "4242"])
def test_same_chain_under_other_pythonhashseed(hashseed: str) -> None:
    env = {**os.environ, "PYTHONHASHSEED": hashseed}  # keep SYSTEMROOT etc. on Windows
    out = subprocess.run(
        [sys.executable, "-c", _CHILD, str(SEED), str(TURNS)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    child = json.loads(out.stdout)
    a = chain()
    assert child["map_hash"] == a.map_hash
    assert child["links"] == list(a.links)
    assert child["digest"] == a.event_digest


def test_inserting_a_system_does_not_change_other_draws(monkeypatch: pytest.MonkeyPatch) -> None:
    """Per-(system, turn) streams: a new system that draws randomness but emits nothing leaves
    every existing system's events (and so the whole chain) unchanged."""

    def run(ctx: object) -> None:
        ctx.rng.random(1000)  # type: ignore[attr-defined]

    noop = SimpleNamespace(NAME="noop", run=run)
    order = loop_module.ORDER
    monkeypatch.setattr(loop_module, "ORDER", (noop, *order[:1], noop, *order[1:]))
    assert hash_chain(WorldConfig(seed=SEED), 40).links == chain().links[:41]


# ---- (b) save / load / continue --------------------------------------------------------------


def test_save_at_37_reload_continue_to_120_matches_straight(tmp_path: Path) -> None:
    cfg = WorldConfig(seed=SEED)
    with Simulation.create(cfg, tmp_path / "straight") as sim:
        sim.step(120)
        sim.save()
        straight_hash, straight_digest = sim.state_hash(), sim.store.digest()
    with Simulation.create(cfg, tmp_path / "split") as sim:
        sim.step(37)
        sim.save()
    with Simulation.open(tmp_path / "split") as sim:
        assert sim.turn == 37
        sim.step(120 - 37)
        sim.save()
        assert sim.state_hash() == straight_hash
        assert sim.store.digest() == straight_digest
    # Also equal to the in-memory hash chain at turn 120.
    assert hash_chain(cfg, 120).state_hashes[-1] == straight_hash
    # And what is on disk agrees.
    assert load_world(tmp_path / "split").state_hash() == straight_hash


def test_unsaved_turns_are_rewound_on_open(tmp_path: Path) -> None:
    cfg = WorldConfig(seed=SEED)
    with Simulation.create(cfg, tmp_path / "w") as sim:
        sim.step(37)
        sim.save()
        saved_hash, saved_last = sim.state_hash(), sim.store.last_id()
        sim.step(30)  # logged (commit_every=1) but never saved
        assert sim.store.last_id() > saved_last
    with Simulation.open(tmp_path / "w") as sim:
        assert sim.turn == 37
        assert sim.state_hash() == saved_hash
        assert sim.store.last_id() == saved_last
        sim.step(83)
        assert sim.state_hash() == hash_chain(cfg, 120).state_hashes[-1]


# ---- (c) no viewer installed ----------------------------------------------------------------

_NO_VIEWER = r"""
import importlib.abc, sys, tempfile, pathlib
BLOCKED = ("livingworld.viewers", "http.server", "socketserver", "wsgiref")

class Absent(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if any(name == b or name.startswith(b + ".") for b in BLOCKED):
            raise ImportError(f"{name} is not installed (gate c)")
        return None

sys.meta_path.insert(0, Absent())
for name in list(sys.modules):
    if any(name == b or name.startswith(b + ".") for b in BLOCKED):
        del sys.modules[name]

from livingworld.api import LiveSession, WorldReader
from livingworld.engine import Simulation, WorldConfig

d = pathlib.Path(tempfile.mkdtemp()) / "w"
with LiveSession.create(5, d) as live:
    page = live.step(14)
    info = live.save()
with WorldReader.open(d) as reader:
    assert reader.info().turn == info.turn == 14
    assert reader.events(0, 3).events[0].text
    assert len(reader.map().provinces) == info.province_count
loaded = [m for m in sys.modules if any(m == b or m.startswith(b + ".") for b in BLOCKED)]
print("OK", info.turn, len(page.events), loaded)
"""


def test_engine_and_api_run_with_no_viewer_installed() -> None:
    out = subprocess.run(
        [sys.executable, "-c", _NO_VIEWER],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.startswith("OK 14 ") and out.stdout.rstrip().endswith("[]"), out.stdout


# ---- (d) replay -------------------------------------------------------------------------------


def test_replaying_the_saved_log_reproduces_state(tmp_path: Path) -> None:
    cfg = WorldConfig(seed=SEED)
    with Simulation.create(cfg, tmp_path / "w", commit_every=12) as sim:
        sim.step(12 * 30)
        sim.save()
        live_hash, turn = sim.state_hash(), sim.turn
    store = EventStore.open(tmp_path / "w" / "events.sqlite", readonly=True)
    try:
        rebuilt = rebuild_from_log(cfg, store, turn)
    finally:
        store.close()
    assert rebuilt.state_hash() == live_hash == load_world(tmp_path / "w").state_hash()
    assert rebuilt.next_event_id == sim.world.next_event_id
