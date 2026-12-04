"""Static import-boundary checker for the livingworld package (D-04, D-09).

Parses every ``.py`` file with :mod:`ast` (nothing is imported or executed), so imports inside
functions, ``if TYPE_CHECKING:`` blocks and try/except are all seen. Rules (default deny):

* every module under ``livingworld/`` except ``livingworld/viewers/`` (including
  ``livingworld/__init__.py`` and any new top-level module): no graphics / GUI / web-server
  libraries, no stdlib servers (``http.server``, ``socketserver``, ``wsgiref``) and never
  ``livingworld.viewers``.
* ``engine``, ``eventlog``, ``metrics``, ``minds`` and ``contracts``: never ``livingworld.api``
  (the api sits on top of the engine, never underneath it).
* ``engine``, ``minds`` and ``api`` additionally (determinism from seed): no stdlib
  ``random``/``secrets``, no wall-clock or entropy calls (``time.time``, ``datetime.now``,
  ``os.urandom``, ``uuid.uuid4`` ...), no star-imports from ``time``/``random``/``numpy.random``,
  and no numpy global RNG: only ``default_rng(<seed>)``, ``Generator``, ``SeedSequence`` and the
  bit generators may be used from ``numpy.random``.
* ``minds``: never ``livingworld.engine.state`` or ``livingworld.engine.people`` (the world is
  read only through ``livingworld.engine.knowledge``).
* ``contracts``: stdlib only, and from livingworld only ``livingworld.contracts``.
* ``viewers``: from livingworld only ``livingworld.contracts`` and ``livingworld.api``.

Usage: ``python -m tools.check_boundaries [ROOT]`` (ROOT defaults to the repo root). Exit 1 on
any violation. Limitation: dynamic imports are only seen when the module name is a string literal.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

PACKAGE = "livingworld"

#: Top-level modules that only viewers may import.
GRAPHICS_AND_SERVER: frozenset[str] = frozenset(
    {
        # 2D/3D graphics and game frameworks
        "pygame", "pyglet", "arcade", "OpenGL", "moderngl", "glfw", "sdl2", "vispy", "pyvista",
        "vtk", "panda3d", "ursina", "raylib", "pyray", "godot", "kivy",
        # GUI toolkits
        "tkinter", "_tkinter", "turtle", "turtledemo", "idlelib", "PyQt5", "PyQt6", "PySide2",
        "PySide6", "sip", "wx",
        # plotting
        "matplotlib", "plotly", "dash", "bokeh", "seaborn",
        # web servers / UI servers (viewers reach the engine through an interface, D-09)
        "fastapi", "starlette", "uvicorn", "flask", "websockets", "aiohttp", "tornado",
        "streamlit", "gradio", "nicegui",
    }
)  # fmt: skip

#: Stdlib server modules (full dotted prefixes) that only viewers may import.
STDLIB_SERVERS: tuple[str, ...] = ("http.server", "socketserver", "wsgiref")

#: Subpackages that may not import ``livingworld.api``.
BELOW_API = frozenset({"engine", "eventlog", "metrics", "minds", "contracts"})

#: Engine modules the minds may not import (they read the world through the Knowledge accessor).
MINDS_FORBIDDEN: tuple[str, ...] = (
    f"{PACKAGE}.engine.state",
    f"{PACKAGE}.engine.people",
)

#: What viewers may import from livingworld.
VIEWER_ALLOWED = ("contracts", "api", "viewers")

#: Whole modules the engine may not import (unseeded randomness).
NONDETERMINISTIC_MODULES: frozenset[str] = frozenset({"random", "secrets"})

#: Fully qualified callables the engine may not use (wall clock and OS entropy).
NONDETERMINISTIC_CALLS: frozenset[str] = frozenset(
    {
        "time.time", "time.time_ns", "time.localtime", "time.gmtime", "time.ctime",
        "time.asctime", "time.strftime",
        "datetime.datetime.now", "datetime.datetime.utcnow", "datetime.datetime.today",
        "datetime.date.today",
        "os.urandom", "os.getrandom", "uuid.uuid1", "uuid.uuid4",
    }
)  # fmt: skip

#: Members of ``numpy.random`` that do not touch the global RNG state.
NUMPY_RANDOM_ALLOWED: frozenset[str] = frozenset(
    {"default_rng", "Generator", "SeedSequence", "BitGenerator",
     "PCG64", "PCG64DXSM", "Philox", "SFC64", "MT19937"}
)  # fmt: skip

#: Modules whose ``import *`` would smuggle nondeterministic names in unseen.
NO_STAR_IMPORT: frozenset[str] = frozenset({"time", "random", "numpy.random"})

#: Subpackages held to the determinism rules.
DETERMINISTIC_PACKAGES = ("engine", "minds", "api")
#: The only subpackage allowed graphics / server libraries.
VIEWERS = "viewers"
STDLIB = frozenset(sys.stdlib_module_names)


@dataclass(frozen=True, order=True)
class Violation:
    path: str  # posix path relative to the scanned root
    lineno: int
    rule: str  # graphics-lib | server-lib | viewer-import | api-import | nondeterminism |
    #            contracts-non-stdlib | contracts-internal-import | viewer-internal-import |
    #            minds-internal-import | syntax-error
    module: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.lineno}: {self.rule}: {self.module} ({self.message})"


def module_name_for(path: Path, root: Path) -> tuple[str, bool]:
    """Dotted module name of ``path`` under ``root`` and whether it is a package ``__init__``."""
    parts = list(path.relative_to(root).with_suffix("").parts)
    is_pkg = parts[-1] == "__init__"
    if is_pkg:
        parts = parts[:-1]
    return ".".join(parts), is_pkg


def _resolve_relative(module: str | None, level: int, current: str, is_pkg: bool) -> str:
    if level == 0:
        return module or ""
    pkg_parts = current.split(".") if is_pkg else current.split(".")[:-1]
    keep = len(pkg_parts) - (level - 1)
    base = pkg_parts[: max(keep, 0)]
    if module:
        base = [*base, module]
    return ".".join(base)


def _dotted(node: ast.expr) -> list[str] | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return parts[::-1]
    return None


_DYNAMIC_IMPORTERS = frozenset(
    {
        "importlib.import_module",
        "importlib.__import__",
        "importlib.util.find_spec",
        "builtins.__import__",
        "__import__",
    }
)


def _alias_map(tree: ast.AST, current: str, is_pkg: bool) -> dict[str, str]:
    """Local name -> fully qualified name, from every import in the file."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    names[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    names[top] = top
        elif isinstance(node, ast.ImportFrom):
            base = _resolve_relative(node.module, node.level, current, is_pkg)
            for alias in node.names:
                if alias.name != "*":
                    names[alias.asname or alias.name] = (
                        f"{base}.{alias.name}" if base else alias.name
                    )
    return names


def _qualify(node: ast.expr, aliases: dict[str, str]) -> str | None:
    """Fully qualified dotted name of a Name/Attribute chain, resolving the head via imports."""
    parts = _dotted(node)
    if not parts:
        return None
    head = aliases.get(parts[0], parts[0])
    return ".".join([head, *parts[1:]])


def iter_imports(
    tree: ast.AST, current: str, is_pkg: bool, aliases: dict[str, str] | None = None
) -> Iterator[tuple[int, str]]:
    """Yield (lineno, absolute dotted name) for every import anywhere in ``tree``.

    For ``from a import b`` both ``a`` and ``a.b`` are yielded, so importing a submodule by name
    (``from livingworld import viewers``) is caught. ``import_module("x")``-style calls are
    resolved through ``aliases`` (``import importlib as il``; ``from importlib import
    import_module as im``).
    """
    aliases = aliases if aliases is not None else _alias_map(tree, current, is_pkg)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            base = _resolve_relative(node.module, node.level, current, is_pkg)
            if base:
                yield node.lineno, base
            for alias in node.names:
                if alias.name != "*":
                    yield node.lineno, f"{base}.{alias.name}" if base else alias.name
        elif isinstance(node, ast.Call) and node.args:
            func = _qualify(node.func, aliases)
            arg = node.args[0]
            if (
                func in _DYNAMIC_IMPORTERS
                and isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
            ):
                yield node.lineno, arg.value


def iter_attribute_uses(tree: ast.AST, aliases: dict[str, str]) -> Iterator[tuple[int, str]]:
    """Yield (lineno, fully qualified name) for every dotted name like ``dt.datetime.now``."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            parts = _dotted(node)
            if parts and parts[0] in aliases:
                yield node.lineno, ".".join([aliases[parts[0]], *parts[1:]])


def _top(name: str) -> str:
    return name.split(".")[0]


def _is_under(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def _subpackage(module: str) -> str | None:
    """``engine`` for ``livingworld.engine.x``; a top-level module counts as its own name;
    ``None`` for ``livingworld/__init__.py`` itself."""
    parts = module.split(".")
    return parts[1] if len(parts) > 1 and parts[0] == PACKAGE else None


def _numpy_global_rng(name: str) -> bool:
    """True for ``numpy.random.<member>`` where member is not on the allow list."""
    prefix = "numpy.random."
    if not name.startswith(prefix):
        return False
    return name[len(prefix) :].split(".")[0] not in NUMPY_RANDOM_ALLOWED


_RNG_MSG = "numpy global RNG is unseeded shared state; use np.random.default_rng(seed) (D-04)"
_CLOCK_MSG = "wall clock / entropy breaks replay (D-04)"
_UNSEEDED_MSG = "default_rng() without a seed is seeded from OS entropy (D-04)"


def check_file(path: Path, root: Path) -> list[Violation]:
    rel = path.relative_to(root).as_posix()
    current, is_pkg = module_name_for(path, root)
    sub = _subpackage(current)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
    except (SyntaxError, UnicodeDecodeError) as exc:
        lineno = getattr(exc, "lineno", None) or 0
        return [Violation(rel, lineno, "syntax-error", current, f"cannot parse: {exc}")]

    out: list[Violation] = []
    seen: set[tuple[int, str, str]] = set()

    def add(lineno: int, rule: str, module: str, message: str) -> None:
        if (lineno, rule, module) not in seen:
            seen.add((lineno, rule, module))
            out.append(Violation(rel, lineno, rule, module, message))

    where = current
    deterministic = sub in DETERMINISTIC_PACKAGES
    aliases = _alias_map(tree, current, is_pkg)

    for lineno, name in iter_imports(tree, current, is_pkg, aliases):
        own = _is_under(name, PACKAGE)
        if sub != VIEWERS:
            if _top(name) in GRAPHICS_AND_SERVER:
                add(lineno, "graphics-lib", name, f"{where} must stay headless")
            if any(_is_under(name, srv) for srv in STDLIB_SERVERS):
                add(lineno, "server-lib", name, f"{where} must stay headless (servers: viewers)")
            if _is_under(name, f"{PACKAGE}.viewers"):
                add(lineno, "viewer-import", name, f"{where} may not import viewers")
        if sub in BELOW_API and _is_under(name, f"{PACKAGE}.api"):
            add(lineno, "api-import", name, f"{where} sits below the api and may not import it")
        if deterministic:
            if _top(name) in NONDETERMINISTIC_MODULES:
                add(lineno, "nondeterminism", name, "use the system's seeded RNG (D-04)")
            if name in NONDETERMINISTIC_CALLS:
                add(lineno, "nondeterminism", name, _CLOCK_MSG)
            if _numpy_global_rng(name):
                add(lineno, "nondeterminism", name, _RNG_MSG)
        if sub == "minds" and any(_is_under(name, m) for m in MINDS_FORBIDDEN):
            add(lineno, "minds-internal-import", name, "minds read the world via engine.knowledge")
        if sub == "contracts":
            if own and not _is_under(name, f"{PACKAGE}.contracts") and name != PACKAGE:
                add(lineno, "contracts-internal-import", name, "contracts import only contracts")
            elif not own and _top(name) not in STDLIB | GRAPHICS_AND_SERVER:
                add(lineno, "contracts-non-stdlib", name, "contracts are stdlib only")
        if (
            sub == VIEWERS
            and own
            and name != PACKAGE
            and not any(_is_under(name, f"{PACKAGE}.{ok}") for ok in VIEWER_ALLOWED)
        ):
            add(lineno, "viewer-internal-import", name, "viewers may import only contracts, api")

    if deterministic:
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
                base = _resolve_relative(node.module, node.level, current, is_pkg)
                if base in NO_STAR_IMPORT:
                    add(
                        node.lineno,
                        "nondeterminism",
                        f"{base}.*",
                        "star-import hides " + _CLOCK_MSG,
                    )
            elif isinstance(node, ast.Call):
                func = _qualify(node.func, aliases)
                unseeded = not node.args or (
                    isinstance(node.args[0], ast.Constant) and node.args[0].value is None
                )
                if func == "numpy.random.default_rng" and unseeded and not node.keywords:
                    add(node.lineno, "nondeterminism", "numpy.random.default_rng()", _UNSEEDED_MSG)
        for lineno, name in iter_attribute_uses(tree, aliases):
            if name in NONDETERMINISTIC_CALLS:
                add(lineno, "nondeterminism", name, _CLOCK_MSG)
            elif _numpy_global_rng(name):
                add(lineno, "nondeterminism", name, _RNG_MSG)
    return out


def python_files(root: Path, package: str = PACKAGE) -> list[Path]:
    pkg = root / package
    return sorted(p for p in pkg.rglob("*.py") if "__pycache__" not in p.parts)


def check_tree(root: Path, package: str = PACKAGE) -> list[Violation]:
    """Check every .py file under ``root/package``. Returns violations sorted by path/line."""
    violations: list[Violation] = []
    for path in python_files(root, package):
        violations.extend(check_file(path, root))
    return sorted(violations)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.check_boundaries")
    parser.add_argument(
        "root", nargs="?", type=Path, default=Path(__file__).resolve().parents[1],
        help="directory containing the livingworld package (default: repo root)",
    )  # fmt: skip
    args = parser.parse_args(argv)
    root: Path = args.root.resolve()
    files = python_files(root)
    if not files:
        print(f"no Python files found under {root / PACKAGE}", file=sys.stderr)
        return 2
    violations = check_tree(root)
    for v in violations:
        print(v)
    if violations:
        print(f"{len(violations)} boundary violation(s) in {len(files)} files", file=sys.stderr)
        return 1
    print(f"boundaries OK ({len(files)} files checked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
