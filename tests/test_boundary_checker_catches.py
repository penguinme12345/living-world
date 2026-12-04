"""Proves the boundary checker fails on each kind of violation (the Step 0 gate says the test
must demonstrably fail when a viewer import is added to engine/)."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tools.check_boundaries import check_tree, main


def make_pkg(root: Path, files: dict[str, str]) -> Path:
    pkg = root / "livingworld"
    for sub in ("", "engine", "eventlog", "metrics", "minds", "contracts"):
        (pkg / sub).mkdir(parents=True, exist_ok=True)
        (pkg / sub / "__init__.py").write_text("", encoding="utf-8")
    for rel, src in files.items():
        path = pkg / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not (path.parent / "__init__.py").exists():
            (path.parent / "__init__.py").write_text("", encoding="utf-8")
        path.write_text(textwrap.dedent(src), encoding="utf-8")
    return root


BAD = [
    # (file, source, rule, line)
    ("engine/a.py", "import pygame\n", "graphics-lib", 1),
    ("engine/a.py", "x = 1\ndef f():\n    import matplotlib.pyplot as plt\n", "graphics-lib", 3),
    ("engine/a.py", "from tkinter import ttk\n", "graphics-lib", 1),
    ("engine/a.py", "import importlib\nm = importlib.import_module('pyglet')\n", "graphics-lib", 2),
    ("engine/a.py", "try:\n    import PySide6.QtWidgets\nexcept ImportError:\n    pass\n",
     "graphics-lib", 2),
    ("engine/a.py", "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import arcade\n",
     "graphics-lib", 3),
    ("engine/sub/a.py", "from ...viewers import debug\n", "viewer-import", 1),
    ("engine/a.py", "from livingworld import viewers\n", "viewer-import", 1),
    ("engine/a.py", "import livingworld.viewers.debug\n", "viewer-import", 1),
    ("eventlog/a.py", "import PySide6.QtWidgets\n", "graphics-lib", 1),
    ("metrics/a.py", "import plotly.express as px\n", "graphics-lib", 1),
    ("minds/a.py", "import fastapi\n", "graphics-lib", 1),
    ("contracts/a.py", "import pygame\n", "graphics-lib", 1),
    # default deny: every module outside viewers/, including the package root and new modules
    ("__init__.py", "import pygame\n", "graphics-lib", 1),
    ("server.py", "import fastapi\n", "graphics-lib", 1),
    ("api/a.py", "from livingworld.viewers import debug\n", "viewer-import", 1),
    ("eventlog/a.py", "from ..viewers import debug\n", "viewer-import", 1),
    # dynamic imports resolved through aliases
    ("engine/a.py", "import importlib as il\nm = il.import_module('tkinter')\n", "graphics-lib", 2),
    ("metrics/a.py", "from importlib import import_module as im\nm = im('matplotlib')\n",
     "graphics-lib", 2),
    ("engine/a.py", "m = __import__('pygame')\n", "graphics-lib", 1),
    # determinism (engine and minds)
    ("engine/a.py", "import random\n", "nondeterminism", 1),
    ("engine/a.py", "from random import Random\n", "nondeterminism", 1),
    ("engine/a.py", "import secrets\n", "nondeterminism", 1),
    ("engine/a.py", "from time import time\n", "nondeterminism", 1),
    ("engine/a.py", "import time\n\nt = time.time()\n", "nondeterminism", 3),
    ("engine/a.py", "import time as tm\nt = tm.time_ns()\n", "nondeterminism", 2),
    ("engine/a.py", "import datetime as dt\nnow = dt.datetime.now()\n", "nondeterminism", 2),
    ("engine/a.py", "from datetime import datetime\nnow = datetime.now()\n", "nondeterminism", 2),
    ("engine/a.py", "from datetime import date\nd = date.today()\n", "nondeterminism", 2),
    ("engine/a.py", "import os\nb = os.urandom(4)\n", "nondeterminism", 2),
    ("engine/a.py", "import uuid\nu = uuid.uuid4()\n", "nondeterminism", 2),
    ("engine/a.py", "from time import *\n", "nondeterminism", 1),
    ("minds/a.py", "from numpy.random import *\n", "nondeterminism", 1),
    ("minds/a.py", "import random\n", "nondeterminism", 1),
    ("minds/a.py", "import time\nt = time.time()\n", "nondeterminism", 2),
    # numpy global RNG
    ("engine/a.py", "import numpy as np\nx = np.random.rand(3)\n", "nondeterminism", 2),
    ("engine/a.py", "import numpy as np\nnp.random.seed(1)\n", "nondeterminism", 2),
    ("engine/a.py", "from numpy import random as npr\nx = npr.randint(5)\n", "nondeterminism", 2),
    ("engine/a.py", "from numpy.random import choice\n", "nondeterminism", 1),
    ("engine/a.py", "import numpy.random\nx = numpy.random.normal()\n", "nondeterminism", 2),
    ("minds/a.py", "import numpy as np\nrng = np.random.default_rng()\n", "nondeterminism", 2),
    ("engine/a.py", "from numpy.random import default_rng\nrng = default_rng(None)\n",
     "nondeterminism", 2),
    # contracts
    ("contracts/a.py", "import numpy\n", "contracts-non-stdlib", 1),
    ("contracts/a.py", "from livingworld.metrics import registry\n",
     "contracts-internal-import", 1),
    ("contracts/a.py", "from livingworld import __version__\n", "contracts-internal-import", 1),
    # viewers (rule applies as soon as the package exists)
    ("viewers/a.py", "from livingworld.engine import world\n", "viewer-internal-import", 1),
    ("viewers/a.py", "from livingworld import engine\n", "viewer-internal-import", 1),
    ("viewers/a.py", "from ..eventlog import store\n", "viewer-internal-import", 1),
    ("viewers/a.py", "from livingworld.engine.loop import Simulation\n",
     "viewer-internal-import", 1),
    # stdlib servers live in viewers only (full dotted prefix)
    ("api/a.py", "import http.server\n", "server-lib", 1),
    ("api/a.py", "from http.server import ThreadingHTTPServer\n", "server-lib", 1),
    ("api/a.py", "from http import server\n", "server-lib", 1),
    ("engine/a.py", "import socketserver\n", "server-lib", 1),
    ("eventlog/a.py", "from wsgiref.simple_server import make_server\n", "server-lib", 1),
    ("__main__.py", "import http.server\n", "server-lib", 1),
    # the api sits above engine / eventlog / metrics / minds / contracts
    ("engine/a.py", "from livingworld.api import LiveSession\n", "api-import", 1),
    ("engine/sub/a.py", "from ...api import live\n", "api-import", 1),
    ("eventlog/a.py", "import livingworld.api\n", "api-import", 1),
    ("metrics/a.py", "from livingworld import api\n", "api-import", 1),
    ("minds/a.py", "from livingworld.api.reader import WorldReader\n", "api-import", 1),
    # the api is deterministic too (no wall clock)
    ("api/a.py", "import time\nt = time.time()\n", "nondeterminism", 2),
    ("api/a.py", "from datetime import datetime\nnow = datetime.now()\n", "nondeterminism", 2),
    # minds read the world only through the Knowledge accessor
    ("minds/a.py", "from livingworld.engine.state import World\n", "minds-internal-import", 1),
    ("minds/a.py", "from livingworld.engine import people\n", "minds-internal-import", 1),
    ("minds/a.py", "import livingworld.engine.people.state\n", "minds-internal-import", 1),
    # broken files are never skipped silently
    ("engine/a.py", "def broken(:\n", "syntax-error", 1),
]  # fmt: skip


@pytest.mark.parametrize(
    ("rel", "src", "rule", "line"), BAD, ids=[f"{r}:{s!r}" for r, s, *_ in BAD]
)
def test_checker_reports_violation(
    tmp_path: Path, rel: str, src: str, rule: str, line: int
) -> None:
    root = make_pkg(tmp_path, {rel: src})
    violations = check_tree(root)
    assert violations, f"expected a {rule} violation for {rel}: {src!r}"
    assert {v.rule for v in violations} == {rule}, violations
    assert violations[0].lineno == line
    assert violations[0].path == f"livingworld/{rel}"


GOOD = [
    ("engine/a.py", "import numpy as np\nrng = np.random.default_rng(42)\n"),
    ("engine/a.py", "import numpy as np\nrng = np.random.default_rng(seed)\n"
                    "g: np.random.Generator = rng\nss = np.random.SeedSequence(1)\n"
                    "bg = np.random.PCG64(ss)\nr2 = np.random.Generator(np.random.Philox(1))\n"),
    ("minds/a.py", "from numpy.random import default_rng, Generator\nrng = default_rng(seed=7)\n"),
    ("engine/a.py", "import time\nt0 = time.perf_counter()\n"),
    ("engine/a.py", "from datetime import timedelta\n"),
    ("engine/a.py", "from math import *\n"),
    ("engine/a.py", "import pygamer_fake_name\n"),  # prefix of a banned name is not the name
    ("engine/a.py", "from livingworld.contracts import EventRecord\nfrom . import b\n"),
    ("metrics/a.py", "import random\nimport datetime\nx = datetime.datetime.now()\n"),
    ("metrics/a.py", "import numpy as np\nx = np.random.rand(3)\n"),
    ("eventlog/a.py", "import time\nstamp = time.time()\nfrom random import *\n"),
    ("contracts/a.py", "from __future__ import annotations\nimport json, re\n"
                       "from .b import x\nfrom livingworld.contracts import y\n"),
    ("viewers/a.py", "import pygame\nfrom livingworld.contracts import QualityReport\n"
                     "from livingworld.viewers import util\n"),
    ("viewers/a.py", "from livingworld.api import LiveSession, WorldReader\n"
                     "import livingworld.api.live\nfrom http.server import ThreadingHTTPServer\n"
                     "import socketserver\nimport threading\n"),
    ("api/a.py", "from livingworld.engine import Simulation\nfrom livingworld.eventlog import x\n"
                 "import http.client\nimport os\nst = os.stat('f')\n"),
    ("__main__.py", "from livingworld.api import WorldReader\nimport time\nt = time.time()\n"),
    ("minds/a.py", "from livingworld.engine.knowledge import Knowledge\n"),
    ("engine/a.py", "import http\nfrom http import HTTPStatus\n"),
]  # fmt: skip


@pytest.mark.parametrize(("rel", "src"), GOOD, ids=[f"{r}:{s!r}" for r, s in GOOD])
def test_checker_allows(tmp_path: Path, rel: str, src: str) -> None:
    root = make_pkg(tmp_path, {rel: src})
    assert check_tree(root) == []


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = make_pkg(tmp_path, {"engine/world.py": "import os\nimport pygame\n"})
    assert main([str(root)]) == 1
    out = capsys.readouterr().out
    assert "livingworld/engine/world.py:2: graphics-lib: pygame" in out

    clean = make_pkg(tmp_path / "clean", {})
    assert main([str(clean)]) == 0
    assert main([str(tmp_path / "nothing-here")]) == 2
