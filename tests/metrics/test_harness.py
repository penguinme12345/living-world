from __future__ import annotations

from pathlib import Path

from livingworld.contracts import QualityReport
from livingworld.metrics.__main__ import main
from livingworld.metrics.harness import compute_metrics, run_seed, run_seeds
from tests.worlds import SMALL

# A small world: province_count is then out of the default band (by design of this test).
OVERRIDES = dict(SMALL)


def test_run_seed_measures_and_checks_determinism() -> None:
    r = run_seed(3, 5, overrides=OVERRIDES)
    assert r.turns == 60 and r.years == 5
    assert r.determinism_ok, r
    assert r.province_count > 0
    assert r.event_counts["realm.founded"] >= SMALL["realm_count"]  # plus any secession
    assert r.event_counts["calendar.year_began"] == 5
    assert r.turns_per_second > 0


def test_report_fills_active_metrics() -> None:
    report, runs = run_seeds([1, 2], 3, overrides=OVERRIDES, generated_at=None)
    assert report.consistency_errors() == []
    by = {m.name: m for m in report.metrics}
    det = by["determinism_replay_match"]
    assert det.value == 1.0 and det.verdict == "in_band"
    assert [sv.seed for sv in det.per_seed] == [1, 2]
    share = by["event_type_max_share"]
    assert "calendar.year_began" in share.detail["excluded_types"]  # type: ignore[operator]
    assert not str(share.detail["top_type"]).startswith("calendar.")
    pc = by["province_count"]
    assert pc.value == min(r.province_count for r in runs) and pc.verdict == "low"
    assert report.summary.overall == "fail", "small worlds fail the province_count gate"
    epy = by["events_per_year"]
    assert epy.verdict == "no_band" and epy.value and epy.value > 0
    assert by["reign_length_mean"].status == "active"
    assert by["titles_without_holder"].value == 0 and by["orphaned_vassals"].value == 0
    assert by["characters_alive"].value and by["characters_alive"].value > 0
    assert compute_metrics(runs) == report.metrics


def test_cli_run_writes_valid_report(tmp_path: Path) -> None:
    out = tmp_path / "out"
    args = ["run", "--seeds", "2", "--years", "2", "--out", f"{out}/", "--generated-at", "none"]
    args += [f"--set={k}={v}" for k, v in SMALL.items()]
    assert main(args) == 1  # province_count gate fails on small worlds
    path = out / "quality-report.json"
    report = QualityReport.from_json(path.read_text(encoding="utf-8"))
    assert report.run.seeds == [1, 2] and report.run.years == 2
    assert main(["--validate", str(path)]) == 0
    assert main(["run", "--seed-list", "7", "--years", "1", "--out", str(tmp_path / "r.json"),
                 *[f"--set={k}={v}" for k, v in SMALL.items()]]) == 1  # fmt: skip
    assert (tmp_path / "r.json").exists()
