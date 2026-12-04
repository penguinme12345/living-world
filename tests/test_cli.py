"""Smoke tests of ``python -m livingworld``."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from livingworld.__main__ import main
from tests.worlds import SMALL

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(SMALL), encoding="utf-8")
    return p


def test_new_run_info_events(tmp_path: Path, cfg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    d = tmp_path / "w"
    assert main(["new", "--seed", "4", "--dir", str(d), "--config", str(cfg)]) == 0
    assert main(["run", str(d), "--years", "3"]) == 0
    assert main(["run", str(d), "--turns", "5"]) == 0
    assert main(["info", str(d), "--json"]) == 0
    out = capsys.readouterr().out
    data = json.loads(out[out.index("{") :])
    assert data["info"]["turn"] == 41 and data["state"]["turn"] == 41
    assert main(["events", str(d), "--type", "realm.", "--limit", "2"]) == 0
    out = capsys.readouterr().out
    assert "was founded" in out and "--after 3" in out
    assert main(["events", str(d), "--province", "0"]) == 0
    assert main(["info", str(d)]) == 0
    assert "realms" in capsys.readouterr().out


def test_run_creates_and_until_year(tmp_path: Path, cfg: Path) -> None:
    d = tmp_path / "w"
    args = ["run", "--seed", "5", "--dir", str(d), "--config", str(cfg), "--until-year", "3"]
    assert main(args) == 0
    assert json.loads((d / "world.json").read_text(encoding="utf-8"))["turn"] == 24
    assert main(["new", "--seed", "5", "--dir", str(d), "--config", str(cfg)]) == 2


def test_module_entry_point(tmp_path: Path, cfg: Path) -> None:
    d = tmp_path / "w"
    proc = subprocess.run(
        [sys.executable, "-m", "livingworld", "run", "--seed", "6", "--dir", str(d),
         "--config", str(cfg), "--years", "1"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )  # fmt: skip
    assert proc.returncode == 0, proc.stderr
    assert "ran 12 turns" in proc.stdout
