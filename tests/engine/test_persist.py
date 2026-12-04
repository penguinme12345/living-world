from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from livingworld.engine import Simulation, hash_chain, persist
from livingworld.engine.persist import SaveError, load_world, read_header
from tests.worlds import small_config


def test_world_dir_layout_and_header(tmp_path: Path) -> None:
    d = tmp_path / "w"
    with Simulation.create(small_config(1), d) as sim:
        sim.step(5)
        sim.save()
    assert sorted(p.name for p in d.iterdir() if not p.name.endswith(("-wal", "-shm"))) == [
        "events.sqlite",
        "map.npz",
        "static.json",
        "world.json",
    ]
    header = read_header(d)
    assert header["schema"] == "livingworld.world_save" and header["turn"] == 5
    assert header["state"]["turn"] == 5, "the dynamic state lives inside world.json"


def test_create_refuses_non_empty_dir(tmp_path: Path) -> None:
    (tmp_path / "x").write_text("x", encoding="utf-8")
    with pytest.raises(FileExistsError):
        Simulation.create(small_config(1), tmp_path)


def test_in_memory_save_needs_save_as(tmp_path: Path) -> None:
    with Simulation.create(small_config(2)) as sim:
        sim.step(13)
        with pytest.raises(SaveError):
            sim.save()
        sim.save_as(tmp_path / "copy")
        expected = sim.state_hash()
    with Simulation.open(tmp_path / "copy") as sim:
        assert sim.turn == 13 and sim.state_hash() == expected


def test_missing_or_corrupt_header(tmp_path: Path) -> None:
    with pytest.raises(SaveError):
        Simulation.open(tmp_path)
    d = tmp_path / "w"
    with Simulation.create(small_config(3), d):
        pass
    (d / "world.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(SaveError):
        Simulation.open(d)
    (d / "world.json").write_text(json.dumps({"schema": "other"}), encoding="utf-8")
    with pytest.raises(SaveError):
        load_world(d)


def test_tampered_state_is_detected(tmp_path: Path) -> None:
    d = tmp_path / "w"
    with Simulation.create(small_config(4), d) as sim:
        sim.step(12)
        sim.save()
    header = json.loads((d / "world.json").read_text(encoding="utf-8"))
    header["state"]["provinces"][0][1] += 1  # development of province 0
    (d / "world.json").write_text(json.dumps(header), encoding="utf-8")
    with pytest.raises(SaveError):
        load_world(d)


class Crash(BaseException):
    """Stands in for the process dying (BaseException: nothing in the engine catches it)."""


@pytest.mark.parametrize("where", ["before_log_checkpoint", "header_written_not_replaced"])
def test_crash_during_save_leaves_previous_save_openable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    cfg = small_config(5)
    d = tmp_path / "w"
    with Simulation.create(cfg, d) as sim:
        sim.step(37)
        sim.save()
        saved = sim.state_hash()
    sim = Simulation.open(d)
    sim.step(30)
    if where == "before_log_checkpoint":

        def crash_checkpoint() -> None:
            raise Crash

        monkeypatch.setattr(sim.store, "checkpoint", crash_checkpoint)
    else:
        real_replace = os.replace

        def crash_replace(src: object, dst: object) -> None:
            if Path(str(dst)).name == "world.json":
                raise Crash  # the new header is fully written to world.json.tmp, never renamed
            real_replace(src, dst)  # type: ignore[arg-type]

        monkeypatch.setattr(persist.os, "replace", crash_replace)
    with pytest.raises(Crash):
        sim.save()
    monkeypatch.undo()
    sim.store.close()  # the process is gone; only its files remain
    if where == "header_written_not_replaced":
        assert (d / "world.json.tmp").exists()
    with Simulation.open(d) as again:
        assert again.turn == 37 and again.state_hash() == saved
        again.step(120 - 37)
        assert again.state_hash() == hash_chain(cfg, 120).state_hashes[-1]


def test_replace_retries_on_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_replace = os.replace
    failures = {"left": 2}

    def flaky(src: object, dst: object) -> None:
        if failures["left"]:
            failures["left"] -= 1
            raise PermissionError("locked by another process")
        real_replace(src, dst)  # type: ignore[arg-type]

    monkeypatch.setattr(persist.os, "replace", flaky)
    src, dst = tmp_path / "a", tmp_path / "b"
    src.write_text("x", encoding="utf-8")
    persist.replace_file(src, dst)
    assert dst.read_text(encoding="utf-8") == "x" and failures["left"] == 0

    def always(src: object, dst: object) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(persist.os, "replace", always)
    monkeypatch.setattr(persist.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        persist.replace_file(dst, src)
