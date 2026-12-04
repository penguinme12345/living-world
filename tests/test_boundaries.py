"""The architecture gate: nothing outside viewers imports viewers or graphics (D-09), engine and
minds never use unseeded randomness or wall-clock time (D-04), contracts stay stdlib-only."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tools.check_boundaries import (
    GRAPHICS_AND_SERVER,
    PACKAGE,
    check_tree,
    module_name_for,
    python_files,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_no_boundary_violations() -> None:
    violations = check_tree(REPO_ROOT)
    assert not violations, "boundary violations:\n" + "\n".join(str(v) for v in violations)


def test_checker_actually_scans_every_package() -> None:
    modules = {module_name_for(f, REPO_ROOT)[0] for f in python_files(REPO_ROOT)}
    assert PACKAGE in modules, "livingworld/__init__.py not scanned"
    for sub in ("engine", "eventlog", "metrics", "minds", "contracts", "viewers"):
        assert f"{PACKAGE}.{sub}" in modules, f"no files scanned in livingworld/{sub}"


def test_headless_modules_do_not_import_graphics_at_runtime(tmp_path: Path) -> None:
    """Import every non-viewer module with a stub package for each banned name placed first on
    sys.path, so even a guarded or optional import would succeed and show up in sys.modules."""
    for name in GRAPHICS_AND_SERVER:
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("", encoding="utf-8")
    modules = sorted(
        m
        for m in (module_name_for(f, REPO_ROOT)[0] for f in python_files(REPO_ROOT))
        if not (m == f"{PACKAGE}.viewers" or m.startswith(f"{PACKAGE}.viewers."))
        and not m.endswith(".__main__")
    )
    code = (
        "import importlib, sys\n"
        f"sys.path.insert(0, {str(tmp_path)!r})\n"
        f"for m in {modules!r}:\n"
        "    importlib.import_module(m)\n"
        f"banned = {sorted(GRAPHICS_AND_SERVER)!r}\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] in banned))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "[]"


def test_runtime_leak_test_would_notice_a_leak(tmp_path: Path) -> None:
    """Sanity check of the method above: a stubbed banned import does register."""
    (tmp_path / "pygame").mkdir()
    (tmp_path / "pygame" / "__init__.py").write_text("", encoding="utf-8")
    code = (
        f"import sys\nsys.path.insert(0, {str(tmp_path)!r})\n"
        "import pygame\nprint('pygame' in sys.modules)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "True"
