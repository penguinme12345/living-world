"""Step 2 viewer endpoints (people, houses, titles, family, chronicle) and the static pages."""

from __future__ import annotations

import itertools
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from livingworld.viewers.debug import server as srv

STATIC = Path(srv.__file__).parent / "static"
JS_FILES = ("app.js", "people.js", "politics.js", "intrigue.js", "stories.js", "tree.js")


def test_character_view_and_names(viewer: Any) -> None:
    status, data = viewer.get("/api/characters/2")
    assert status == 200
    assert data["name"] == "Corin"
    assert data["species"] == "human"
    assert data["skills"] == [] and set(data["aptitudes"]) == {
        "voice",
        "steel",
        "ledger",
        "shadow",
        "lore",
    }
    assert data["names"]["title:100"] == "Crown of Vell"
    assert data["names"]["character:5"] == "Fenna Tasse"
    assert (
        data["names"]["character:2"] == "Corin Vell" and data["names"]["species:human"] == "Human"
    )


def test_unknown_ids_are_404_and_junk_is_400(viewer: Any) -> None:
    assert viewer.get("/api/characters/999")[0] == 404
    assert viewer.get("/api/houses/999")[0] == 404
    assert viewer.get("/api/titles/999")[0] == 404
    assert viewer.get("/api/houses/999/chronicle")[0] == 404
    assert viewer.get("/api/characters/abc")[0] in (400, 404)
    assert viewer.get("/api/characters/2/family?up=99")[0] == 400
    assert viewer.get("/api/characters/2/bogus")[0] == 404


def test_characters_batch(viewer: Any) -> None:
    status, data = viewer.get("/api/characters?ids=2,3,999")
    assert status == 200
    assert [c["id"] for c in data["characters"]] == [2, 3]
    assert viewer.get("/api/characters")[0] == 400
    assert viewer.get("/api/characters?ids=1,x")[0] == 400
    assert viewer.get("/api/characters?ids=" + ",".join(["1"] * 201))[0] == 400


def test_houses_and_titles(viewer: Any) -> None:
    status, data = viewer.get("/api/houses")
    assert status == 200 and [h["id"] for h in data["houses"]] == [0, 1, 2]
    status, data = viewer.get("/api/houses?alive=1")
    assert [h["id"] for h in data["houses"]] == [0, 1]
    status, data = viewer.get("/api/houses/0/members")
    assert [m["id"] for m in data["members"]] == [4, 2] or sorted(
        m["id"] for m in data["members"]
    ) == [2, 4]
    status, data = viewer.get("/api/titles")
    assert {t["tier"] for t in data["titles"]} == {"crown", "hold"}
    status, data = viewer.get("/api/titles/0")
    assert data["liege"] == 100 and data["holder"] == 2


def test_family_tree_members_are_consistent(viewer: Any) -> None:
    status, tree = viewer.get("/api/characters/2/family?up=2&down=3")
    assert status == 200
    assert viewer.session.family_args == (2, 2, 3)
    ids = {m["id"] for m in tree["members"]}
    for m in tree["members"]:
        for key in ("father", "mother", "spouse"):
            assert m[key] is None or m[key] in ids
        assert f"character:{m['id']}" in tree["names"]


def test_state_carries_titles_and_crowd(viewer: Any) -> None:
    status, st = viewer.get("/api/state")
    assert status == 200
    assert {p["holder"] for p in st["provinces"]} == {2, 3, None}
    assert all("population" in p and "unrest" in p for p in st["provinces"])
    assert {t["id"] for t in st["titles"]} == {0, 1, 100}


def test_chronicle_uses_house_actor_events(viewer: Any) -> None:
    status, page = viewer.get("/api/houses/0/chronicle")
    assert status == 200
    assert [ln["event_id"] for ln in page["lines"]] == [4]
    status, page = viewer.get("/api/houses/0/chronicle?after_id=4&limit=5")
    assert page["lines"] == []
    assert viewer.get("/api/houses/0/chronicle?limit=0")[0] == 400


def test_events_by_house_actor_and_latest(viewer: Any) -> None:
    viewer.post("/api/run/step", {"turns": 30})
    status, page = viewer.get("/api/events?actor=house:0&latest=5")
    assert status == 200
    assert [e["type"] for e in page["events"]] == ["character.born"]
    status, page = viewer.get("/api/events?latest=3")
    assert len(page["events"]) == 3
    ids = [e["id"] for e in page["events"]]
    assert ids == sorted(ids)


def test_event_text_uses_session_names(viewer: Any) -> None:
    status, page = viewer.get("/api/events?type_prefix=character.born")
    assert status == 200
    assert page["events"][0]["text"] == "Edda Vell was born to Fenna Tasse and Corin Vell."


def test_step1_session_has_no_people_endpoints(make_viewer: Any) -> None:
    v = make_viewer(people=False)
    status, data = v.get("/api/characters/1")
    assert status == 501 and data["error"]["code"] == "not_available"
    assert v.get("/api/houses")[0] == 501
    assert v.get("/api/state")[0] == 200


def test_static_pages_are_served(viewer: Any) -> None:
    for name in ("index.html", "app.js", "people.js", "tree.js", "style.css"):
        status, body, _headers = viewer.request("GET", "/static/" + name)
        assert status == 200 and body
    status, html, _ = viewer.request("GET", "/")
    text = html.decode() if isinstance(html, bytes) else html
    for name in ("tree.js", "people.js", "app.js"):
        assert f"/static/{name}" in text
    for mode in ("owner", "march", "house", "population", "unrest"):
        assert f'value="{mode}"' in text


def test_pages_hard_code_no_setting_words() -> None:
    """Vocabulary comes from the world: the viewer's code never names Hold/March/Crown/House
    (the only literals are the fallbacks used when the world sends no vocabulary)."""
    word = re.compile(r"(Hold|March|Crown|House|Crowned)")
    for name in JS_FILES:
        for line in (STATIC / name).read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("//") or '|| "' in line:
                continue
            assert not word.search(line), (name, line)


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node not installed")
@pytest.mark.parametrize("name", JS_FILES)
def test_js_syntax(name: str) -> None:
    subprocess.run([NODE, "--check", str(STATIC / name)], check=True)


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_tree_layout_invariants() -> None:
    """Run tree.js layoutTree in node on a 4-generation family with a married-in spouse."""
    script = """
const fs = require('fs'); const vm = require('vm');
vm.runInThisContext(fs.readFileSync(process.argv[1], 'utf8') + '; globalThis.L = layoutTree; globalThis.G = treeGenerations;');
const m = (id, f, mo, sp, b) => ({id, name: 'n' + id, sex: id % 2 ? 'female' : 'male', house: id === 9 ? 5 : 0,
  birth_turn: b, death_turn: null, father: f, mother: mo, spouse: sp, primary_title: null});
const members = [m(0, null, null, 1, 0), m(1, null, null, 0, 0), m(2, 0, 1, 9, 100), m(3, 0, 1, null, 120),
  m(9, null, null, 2, 100), m(4, 2, 9, null, 200), m(5, 2, 9, null, 220), m(6, 4, null, null, 300)];
const lay = L(members);
const g = G(members);
const out = {gens: [...g.entries()], n: lay.nodes.length, ids: lay.nodes.map(n => n.m.id).sort((a, b) => a - b),
  pos: lay.nodes.map(n => [n.m.id, n.x, n.y])};
console.log(JSON.stringify(out));
"""  # noqa: E501
    res = subprocess.run(
        [NODE, "-e", script, str(STATIC / "tree.js")], check=True, capture_output=True, text=True
    )
    out = json.loads(res.stdout)
    gens = dict(out["gens"])
    assert gens == {0: 0, 1: 0, 2: 1, 3: 1, 9: 1, 4: 2, 5: 2, 6: 3}  # married-in 9 sits beside 2
    assert out["ids"] == [0, 1, 2, 3, 4, 5, 6, 9]  # every person drawn exactly once
    pos = {i: (x, y) for i, x, y in out["pos"]}
    assert pos[4][1] > pos[2][1] > pos[0][1]  # deeper generation, lower row
    boxes = sorted((y, x) for x, y in pos.values())
    rows: dict[float, list[float]] = {}
    for y, x in boxes:
        rows.setdefault(y, []).append(x)
    for xs in rows.values():
        assert all(b - a >= 100 for a, b in itertools.pairwise(xs))  # nodes never overlap


def test_latest_uses_the_api_recent_read(viewer: Any) -> None:
    status, page = viewer.get("/api/events?actor=house:0&latest=5")
    assert status == 200 and viewer.session.recent_calls >= 1
    assert [e["type"] for e in page["events"]] == ["character.born"]
