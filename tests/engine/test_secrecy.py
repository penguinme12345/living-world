"""Step 3 review B1: the api owns secrecy. With ``truth=False`` nothing a player can read
mentions a secret event or discloses a disguised cause; ``truth=True`` shows everything.
Also: the incremental story readers equal one batch run."""

from __future__ import annotations

from functools import cache

from livingworld.api import LiveSession
from livingworld.api.stories import arc_names
from livingworld.contracts import EntityRef
from livingworld.engine import Simulation
from livingworld.metrics.arcs import detect_arcs
from livingworld.metrics.stories import detect_beats
from tests.worlds import small_config

SEEDS = (3, 5, 7, 11, 13)
YEARS = 100


@cache
def _live(seed: int) -> LiveSession:
    live = LiveSession(Simulation.create(small_config(seed), commit_every=12))
    live.advance(12 * YEARS)
    live._sim.flush()
    return live


def test_public_reads_never_mention_a_secret_event() -> None:
    total_secret = 0
    for seed in SEEDS:
        live = _live(seed)
        secret = live.secret_ids()
        total_secret += len(secret)
        page_ids: list[int] = []
        after = 0
        while True:
            page = live.events(after, 5000)
            for e in page.events:
                assert e.id not in secret and e.visibility == "public"
                assert not secret & set(e.caused_by), (seed, e.id, e.type)
                if e.type == "character.died":
                    assert e.details["cause"] != "murder" and "apparent_cause" not in e.details
                    assert "murder" not in e.text.lower(), e.text
                page_ids.append(e.id)
            if page.next_after_id is None:
                break
            after = page.next_after_id
        assert page_ids
        for sid in list(secret)[:50]:
            assert live.event(sid) is None and live.event(sid, truth=True) is not None
            assert live.causes(sid) == [] and live.effects(sid) == []
        for e in live.recent(200):
            assert e.id not in secret and not secret & set(e.caused_by)
        # people
        ps = live._sim.world.people
        for cid in range(0, len(ps.characters), 7):
            v = live.character(cid)
            assert v is not None
            assert not any(o.event_id in secret for o in v.opinions)
            assert v.death_cause != "murder"
        for hid in range(min(8, len(ps.houses))):
            ch = live.chronicle(hid, 0, 500)
            assert ch is not None and not secret & {ln.event_id for ln in ch.lines}
        # stories
        for b in live.story_beats(0, 500).beats:
            assert not b.secret and not secret & set(b.cause_events), b
            assert b.beat != "assassination"
        for a in live.story_arcs(0, 200, min_interest=0).arcs:
            assert not a.secret
            for b in a.beats:
                assert not secret & set(b.cause_events), (a.id, b)
        for cid in range(0, len(ps.characters), 11):
            nv = live.notable(cid)
            if nv is None:
                continue
            assert not any(g.secret for g in nv.wants)
            assert not secret & {m.event_id for m in nv.history}
        # politics
        snap = live.politics()
        assert all(s.discovered_turn is not None for s in snap.schemes)
        assert all(x.exposed_turn is not None for x in snap.secrets)
    assert total_secret > 0


def test_truth_shows_what_the_public_view_hides() -> None:
    saw_murder = saw_beat = False
    for seed in SEEDS:
        live = _live(seed)
        secret = live.secret_ids()
        assert len(live.events(0, 5000, truth=True).events) >= len(live.events(0, 5000).events)
        for sid in secret:
            r = live.event(sid, truth=True)
            if r is not None and r.type == "scheme.succeeded" and r.details["kind"] == "murder":
                saw_murder = True
                victim = r.details["death"]
                assert live.event(victim) is not None  # the death itself is public
                assert live.event(victim).details["cause"] != "murder"  # type: ignore[union-attr]
                cid = live.event(victim).details["character"]  # type: ignore[union-attr]
                assert live.character(cid, truth=True).death_cause == "murder"  # type: ignore[union-attr]
        if any(
            b.beat == "assassination" and b.secret
            for b in live.story_beats(0, 500, truth=True).beats
        ):
            saw_beat = True
    assert saw_murder and saw_beat


def test_actor_filter_hides_secret_events_too() -> None:
    live = _live(SEEDS[0])
    secret = live.secret_ids()
    for cid in range(0, 40):
        page = live.events(0, 500, actor=EntityRef(kind="character", id=cid))
        assert not secret & {e.id for e in page.events}


def test_incremental_readers_equal_one_batch_run() -> None:
    for seed in SEEDS[:2]:
        live = LiveSession(Simulation.create(small_config(seed), commit_every=12))
        for _ in range(10):
            live.advance(120)
            live._sim.flush()
            live.story_arcs(0, 5)  # reads incrementally between steps
            live.story_beats(0, 5)
        world = live._sim.world
        for truth in (True, False):
            evs = live.events(0, 5000, truth=True).events if truth else None
            allev = list(live._store.iter_all())
            evs = allev if truth else [e for e in allev if e.visibility == "public"]
            batch_arcs = detect_arcs(evs, arc_names(world), now_turn=world.turn)
            got_arcs = live._arcs(truth)
            assert [a.id for a in got_arcs] == [a.id for a in batch_arcs]
            assert [a.summary for a in got_arcs] == [a.summary for a in batch_arcs]
            batch_beats = detect_beats(evs, arc_names(world))
            got = live.story_beats(0, 100000, truth=truth).beats
            assert [(b.beat, b.turn, tuple(b.cause_events)) for b in got] == [
                (b.beat, b.turn, tuple(b.cause_events)) for b in batch_beats
            ]
