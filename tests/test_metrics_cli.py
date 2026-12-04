from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from livingworld.contracts import QualityReport
from livingworld.metrics import registry
from livingworld.metrics.__main__ import main

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_writes_valid_empty_report(tmp_path: Path) -> None:
    out = tmp_path / "r.json"
    assert main(["--out", str(out), "--generated-at", "2026-12-04T00:00:00Z"]) == 0
    report = QualityReport.from_json(out.read_text(encoding="utf-8"))
    assert report.schema_version == 1
    assert report.schema == "livingworld.quality_report"
    assert [m.name for m in report.metrics] == registry.names()
    assert [m.status for m in report.metrics] == [m.status for m in registry.METRICS]
    assert all(m.value is None and m.verdict == "no_value" for m in report.metrics)
    active = sum(m.status == "active" for m in registry.METRICS)
    assert report.summary.pending == len(registry.METRICS) - active
    assert report.summary.no_value == active
    assert report.summary.overall == "incomplete"
    assert report.run.seeds == [] and report.run.years == 0
    assert report.consistency_errors() == []
    assert main(["--validate", str(out)]) == 0


def test_output_is_byte_identical_across_runs(tmp_path: Path) -> None:
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    for p in (a, b):
        main(["--out", str(p), "--generated-at", "2026-12-04T00:00:00Z"])
    assert a.read_bytes() == b.read_bytes()
    assert b"\r\n" not in a.read_bytes()


def test_default_timestamp_and_none(tmp_path: Path) -> None:
    out = tmp_path / "r.json"
    main(["--out", str(out)])
    assert json.loads(out.read_text(encoding="utf-8"))["generated_at"].endswith("Z")
    main(["--out", str(out), "--generated-at", "none"])
    assert json.loads(out.read_text(encoding="utf-8"))["generated_at"] is None


def test_validate_rejects_bad_files(tmp_path: Path) -> None:
    assert main(["--validate", str(tmp_path / "missing.json")]) == 1
    bad = tmp_path / "bad.json"
    bad.write_text('{"schema": "livingworld.quality_report"}', encoding="utf-8")
    assert main(["--validate", str(bad)]) == 1
    good = tmp_path / "good.json"
    main(["--out", str(good)])
    data = json.loads(good.read_text(encoding="utf-8"))
    data["summary"]["pending"] += 1  # stale summary
    good.write_text(json.dumps(data), encoding="utf-8")
    assert main(["--validate", str(good)]) == 1


def test_list(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["--list"]) == 0
    assert "event_type_max_share" in capsys.readouterr().out


def test_module_entry_point(tmp_path: Path) -> None:
    out = tmp_path / "r.json"
    proc = subprocess.run(
        [sys.executable, "-m", "livingworld.metrics", "--out", str(out)],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )  # fmt: skip
    assert proc.returncode == 0, proc.stderr
    assert out.exists()
