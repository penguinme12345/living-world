"""Setting vocabulary (docs/naming-and-setting.md). Config, not code: override per world."""

from __future__ import annotations

import json
from functools import cache
from importlib import resources


@cache
def _load() -> dict[str, str]:
    text = resources.files("livingworld.engine.data").joinpath("vocabulary.json").read_text("utf-8")
    data = json.loads(text)
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise ValueError("vocabulary.json must map strings to strings")
    return data


def default_vocabulary() -> dict[str, str]:
    return dict(_load())
