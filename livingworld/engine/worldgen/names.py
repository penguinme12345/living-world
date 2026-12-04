"""Seeded place names from phonotactic templates (docs/naming-and-setting.md)."""

from __future__ import annotations

import json
import re
from collections import deque
from functools import cache
from importlib import resources
from typing import Final

import numpy as np

from livingworld.engine.worldgen.provinces import ProvinceFacts

NAME_PATTERN: Final = re.compile(r"^[A-Z][a-z']{2,11}$")
MAX_TRIES: Final = 200


@cache
def phonology() -> dict[str, dict[str, list[str]]]:
    raw = resources.files("livingworld.engine.data").joinpath("phonology.json").read_text("utf-8")
    data = json.loads(raw)
    data.pop("_doc", None)
    return data


@cache
def blocklist() -> tuple[frozenset[str], tuple[str, ...]]:
    raw = resources.files("livingworld.engine.data").joinpath("name_blocklist.txt")
    whole: set[str] = set()
    subs: list[str] = []
    for line in raw.read_text("utf-8").splitlines():
        line = line.strip().lower()
        if not line or line.startswith("#"):
            continue
        if line.startswith("substr:"):
            subs.append(line.removeprefix("substr:"))
        else:
            whole.add(line)
    return frozenset(whole), tuple(subs)


def is_blocked(name: str) -> bool:
    whole, subs = blocklist()
    low = name.lower()
    return low in whole or any(s in low for s in subs)


class NameStyle:
    """One culture group's phonotactics, with seed-perturbed weights."""

    def __init__(self, template: str, rng: np.random.Generator) -> None:
        table = phonology()[template]
        self.template = template
        self.parts = {k: list(v) for k, v in table.items()}
        self.weights = {}
        for k, v in self.parts.items():
            w = 0.5 + rng.random(len(v))
            self.weights[k] = w / w.sum()

    def _pick(self, rng: np.random.Generator, part: str) -> str:
        options = self.parts[part]
        return options[int(rng.choice(len(options), p=self.weights[part]))]

    def raw_name(self, rng: np.random.Generator) -> str:
        syllables = 2 if rng.random() < 0.7 else 1
        out = ""
        for i in range(syllables):
            out += self._pick(rng, "onsets") + self._pick(rng, "vowels")
            if i == syllables - 1 or rng.random() < 0.3:
                out += self._pick(rng, "codas")
        if rng.random() < 0.45:
            out += self._pick(rng, "endings")
        return out.capitalize()


def unique_name(style: NameStyle, rng: np.random.Generator, used: set[str]) -> str:
    for _ in range(MAX_TRIES):
        name = style.raw_name(rng)
        if NAME_PATTERN.match(name) and not is_blocked(name) and name.lower() not in used:
            used.add(name.lower())
            return name
    raise RuntimeError(f"could not generate a unique {style.template} name")


def culture_regions(rng: np.random.Generator, facts: list[ProvinceFacts], groups: int) -> list[int]:
    """Assign each province a culture group: farthest-point seeds, then BFS on the graph."""
    n = len(facts)
    groups = min(groups, n)
    cx = np.array([f.centroid[0] for f in facts])
    cy = np.array([f.centroid[1] for f in facts])
    seeds = [int(rng.integers(n))]
    dist = np.hypot(cx - cx[seeds[0]], cy - cy[seeds[0]])
    for _ in range(groups - 1):
        k = int(np.argmax(dist))
        seeds.append(k)
        dist = np.minimum(dist, np.hypot(cx - cx[k], cy - cy[k]))
    group = [-1] * n
    queue: deque[int] = deque()
    for g, s in enumerate(seeds):
        group[s] = g
        queue.append(s)
    while queue:
        p = queue.popleft()
        for q in facts[p].neighbours:
            if group[q] == -1:
                group[q] = group[p]
                queue.append(q)
    for p in range(n):  # islands: nearest seed by distance
        if group[p] == -1:
            d = [np.hypot(cx[p] - cx[s], cy[p] - cy[s]) for s in seeds]
            group[p] = int(np.argmin(d))
    return group


def name_world(
    rng: np.random.Generator, facts: list[ProvinceFacts], groups: int
) -> tuple[list[str], list[str], list[str]]:
    """Return (province names, province culture names, culture names)."""
    templates = sorted(phonology())
    offset = int(rng.integers(len(templates)))
    styles = [NameStyle(templates[(offset + g) % len(templates)], rng) for g in range(groups)]
    used: set[str] = set()
    cultures = [unique_name(s, rng, used) for s in styles]
    group = culture_regions(rng, facts, groups)
    names = [unique_name(styles[group[p]], rng, used) for p in range(len(facts))]
    return names, [cultures[group[p]] for p in range(len(facts))], cultures
