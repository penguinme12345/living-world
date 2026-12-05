"""Politics reads shared by LiveSession and WorldReader: wars, armies, loans, realm economy and
story beats, as contract objects (Step 3a, 3b)."""

from __future__ import annotations

from livingworld.contracts import (
    MAX_ARMIES_IN_SNAPSHOT,
    AllianceView,
    ArmyView,
    CrisisView,
    EconomyPoint,
    EconomyView,
    FactionView,
    LoanView,
    PoliticsSnapshot,
    SchemeView,
    SecretView,
    StoryBeatPage,
    UprisingView,
    WarView,
)
from livingworld.engine.politics import rules
from livingworld.engine.politics.state import Army, Loan, War
from livingworld.engine.politics.truth import war_info
from livingworld.engine.state import World
from livingworld.eventlog import EventStore
from livingworld.metrics.stories import detect_beats

ENDED_WAR_YEARS = 20  # ended wars stay in the snapshot this long
HISTORY_YEARS = 300


def war_name(world: World, wid: int) -> str | None:
    wars = world.politics.wars
    return wars[wid].name if 0 <= wid < len(wars) else None


def army_name(world: World, aid: int) -> str | None:
    armies = world.politics.armies
    if not 0 <= aid < len(armies):
        return None
    a = armies[aid]
    realm = world.people.titles[a.party].realm
    if realm is None:
        return f"Host {a.id}"
    short = world.realms[realm].name.split(" of ", 1)[-1]
    return f"Host {a.id} of {short}"


def loan_name(world: World, lid: int) -> str | None:
    return f"Loan {lid}" if 0 <= lid < len(world.politics.loans) else None


def _realm_of(world: World, title: int) -> int | None:
    return world.people.titles[title].realm


def army_state(a: Army, turn: int) -> str:
    if a.ended_turn is not None:
        return "disbanded"
    if a.siege_province is not None and (a.siege_ends is None or a.siege_ends > turn):
        return "besieging"
    if a.route and a.route[-1][1] > turn:
        return "marching"
    return "idle"


def _army_view(world: World, a: Army) -> ArmyView:
    turn = world.turn
    pos = a.position(turn)
    remaining = [pid for pid, arrive in a.route if arrive > turn]
    progress = 0.0
    if remaining:
        arrive = next(arr for _, arr in a.route if arr > turn)
        hop = rules.hop_time(world, remaining[0])
        progress = max(0.0, min(1.0, 1.0 - (arrive - turn) / hop))
    return ArmyView(
        id=a.id, war=a.war, party=a.party, realm=_realm_of(world, a.party), owner=a.owner,
        commander=a.commander, strength=a.strength, initial_strength=a.initial,
        morale=round(a.morale, 3), province=pos,
        dest=remaining[-1] if remaining else None, path=remaining, progress=round(progress, 3),
        state=army_state(a, turn), siege_province=a.siege_province, ended_turn=a.ended_turn,
    )  # fmt: skip


def _war_view(world: World, w: War, armies: list[int], joined: list[int] | None = None) -> WarView:
    ps = world.people
    info = war_info(world, w.id)

    def lead(titles: list[int]) -> int | None:
        for t in titles:
            if ps.titles[t].holder is not None:
                return ps.titles[t].holder
        return None

    att_realms = {_realm_of(world, t) for t in w.attackers} - {None}
    def_realms = {_realm_of(world, t) for t in w.defenders} - {None}
    both = att_realms | def_realms
    occupied = [p.id for p in world.provinces if p.occupier in both and p.owner in both]

    return WarView(
        id=w.id, name=w.name, kind=w.kind, pretext=w.pretext,
        attackers=list(w.attackers), defenders=list(w.defenders),
        attacker_realms=sorted(att_realms), defender_realms=sorted(def_realms),
        attacker_leader=lead(w.attackers), defender_leader=lead(w.defenders),
        goal=list(w.goal), started_turn=w.started_turn, ended_turn=w.ended_turn,
        outcome=w.outcome, score=w.score,
        weariness=list(info.weariness) if info is not None else [0.0, 0.0],
        occupied=[] if w.ended_turn is not None else occupied, battles=w.battles,
        armies=armies, joined=list(joined or []), ceded=list(w.ceded), tribute=w.tribute,
    )  # fmt: skip


def _joined(store: EventStore, war: int | None = None) -> dict[int, list[int]]:
    """Crowns that joined each war by call, read from ``war.joined`` events."""
    out: dict[int, list[int]] = {}
    after = 0
    while True:
        page = store.page(after, 2000, types=["war.joined"])
        for e in page.events:
            w = int(e.details["war"])
            if war is None or w == war:
                out.setdefault(w, []).extend(int(t) for t in e.details["titles"])
        if page.next_after_id is None:
            return out
        after = page.next_after_id


def _recent(world: World, ended: int | None) -> bool:
    return ended is None or ended >= world.turn - ENDED_WAR_YEARS * 12


def _b_views(world: World) -> dict[str, list]:  # type: ignore[type-arg]
    """The 3c-3e collections: active items plus those ended in the last 20 years. Schemes and
    secrets are the truth view (debug only); the people-facing story is the event log."""
    pol, ps = world.politics, world.people

    def realm(t: int) -> int | None:
        return ps.titles[t].realm

    return {
        "alliances": [
            AllianceView(
                id=a.id, a=a.a, b=a.b, realm_a=realm(a.a), realm_b=realm(a.b), kind=a.kind,
                formed_turn=a.formed_turn, ended_turn=a.ended_turn, end_reason=a.end_reason,
                links=[list(x) for x in a.links],
            )
            for a in pol.alliances if _recent(world, a.ended_turn)
        ],
        "factions": [
            FactionView(
                id=f.id, kind=f.kind, target=f.target, leader=f.leader, members=list(f.members),
                claimant=f.claimant, strength=round(f.strength, 3), formed_turn=f.formed_turn,
                ended_turn=f.ended_turn, outcome=f.outcome, war=f.war,
            )
            for f in pol.factions if _recent(world, f.ended_turn)
        ],
        "crises": [
            CrisisView(
                id=c.id, title=c.title, incumbent=c.incumbent, claimant=c.claimant,
                reason=c.reason, began_turn=c.began_turn, ended_turn=c.ended_turn,
                outcome=c.outcome, faction=c.faction,
            )
            for c in pol.crises if _recent(world, c.ended_turn)
        ],
        "uprisings": [
            UprisingView(
                id=u.id, province=u.province, strength=u.strength, began_turn=u.began_turn,
                ends_turn=u.ends_turn, outcome=u.outcome,
            )
            for u in pol.uprisings if u.outcome is None or u.ends_turn >= world.turn - 240
        ],
        "schemes": [
            SchemeView(
                id=x.id, kind=x.kind, schemer=x.schemer, target=x.target,
                accomplices=list(x.accomplices), started_turn=x.started_turn,
                ends_turn=x.ends_turn, outcome=x.outcome, discovered_turn=x.discovered_turn,
            )
            for x in pol.schemes if x.outcome is None or x.ends_turn >= world.turn - 240
        ],
        "secrets": [
            SecretView(
                id=x.id, kind=x.kind, event_id=x.event_id, subject=x.subject,
                known_by=list(x.known_by), created_turn=x.created_turn,
                exposed_turn=x.exposed_turn,
            )
            for x in pol.secrets if x.created_turn >= world.turn - 240
        ][-200:],
    }  # fmt: skip


def _loan_view(ln: Loan) -> LoanView:
    return LoanView(
        id=ln.id, lender=ln.lender, borrower=ln.borrower, principal=ln.principal,
        rate_bp=ln.rate_bp, made_turn=ln.made_turn, closed_turn=ln.closed_turn,
        outcome=ln.outcome,
    )  # fmt: skip


def realm_debt(world: World, cid: int) -> int:
    pol = world.politics
    return sum(pol.loans[i].principal for i in pol.open_loans if pol.loans[i].borrower == cid)


class PoliticsReads:
    _store: EventStore

    def _world_for_names(self) -> World:
        raise NotImplementedError

    def _political_names(
        self, wars: list[WarView], armies: list[ArmyView], loans: list[LoanView]
    ) -> dict[str, str]:
        w = self._world_for_names()
        out: dict[str, str] = {}
        for x in wars:
            out[f"war:{x.id}"] = x.name
        for a in armies:
            n = army_name(w, a.id)
            if n:
                out[f"army:{a.id}"] = n
        for ln in loans:
            out[f"loan:{ln.id}"] = f"Loan {ln.id}"
        return out

    def politics(self) -> PoliticsSnapshot:
        """Active wars (plus those ended in the last 20 years), active armies (at most 200,
        biggest first) and open loans."""
        world = self._world_for_names()
        pol = world.politics
        horizon = world.turn - ENDED_WAR_YEARS * 12
        by_war: dict[int, list[int]] = {}
        for aid in pol.active_armies:
            by_war.setdefault(pol.armies[aid].war, []).append(aid)
        joined = _joined(self._store)
        wars = [
            _war_view(world, w, by_war.get(w.id, []), joined.get(w.id))
            for w in pol.wars
            if w.ended_turn is None or w.ended_turn >= horizon
        ]
        active = sorted(
            (pol.armies[i] for i in pol.active_armies), key=lambda a: (-a.strength, a.id)
        )
        armies = [_army_view(world, a) for a in active[:MAX_ARMIES_IN_SNAPSHOT]]
        loans = [_loan_view(pol.loans[i]) for i in pol.open_loans]
        return PoliticsSnapshot(
            world_id=world.config.world_id, turn=world.turn, wars=wars, armies=armies,
            loans=loans, names=self._political_names(wars, armies, loans),
            **_b_views(world),
        )  # fmt: skip

    def war(self, war_id: int) -> WarView | None:
        world = self._world_for_names()
        pol = world.politics
        if not 0 <= war_id < len(pol.wars):
            return None
        armies = [i for i in pol.active_armies if pol.armies[i].war == war_id]
        return _war_view(world, pol.wars[war_id], armies, _joined(self._store, war_id).get(war_id))

    def economy(self, realm: int) -> EconomyView | None:
        """One realm's money: ruler treasury, yearly estimates, loans, and the yearly history
        read from ``realm.year_tallied`` events (the realm's ruler of each year)."""
        world = self._world_for_names()
        ps, pol = world.people, world.politics
        if not 0 <= realm < len(world.realms):
            return None
        title = world.realms[realm].title
        ruler = None if title is None else ps.titles[title].holder
        gold = income = debt = upkeep = 0
        creditors: list[LoanView] = []
        if ruler is not None:
            c = ps.characters[ruler]
            gold, income, debt = c.gold, c.income, realm_debt(world, ruler)
            crowns = rules.crowns_of(world, ruler)
            upkeep = int(
                sum(
                    pol.armies[a].strength
                    for a in pol.active_armies
                    if pol.armies[a].party in crowns
                )
                * rules.tuning()["economy"]["soldier_upkeep"]
            )
            creditors = [_loan_view(pol.loans[i]) for i in pol.open_loans
                         if pol.loans[i].borrower == ruler]  # fmt: skip
        interest = sum(ln.principal * ln.rate_bp // 10000 for ln in creditors)
        history: list[EconomyPoint] = []
        for e in self._store.page(0, 5000, types=["realm.year_tallied"]).events[-HISTORY_YEARS:]:
            for row in e.details["rulers"]:
                if realm in row[1]:
                    history.append(EconomyPoint(
                        year=int(e.details["year"]), treasury=int(row[4]), income=int(row[5]),
                        debt=0, provinces=int(row[2]), manpower=int(row[6]),
                    ))  # fmt: skip
                    break
        names: dict[str, str] = {f"realm:{realm}": world.realms[realm].name}
        for ln in creditors:
            names[f"loan:{ln.id}"] = f"Loan {ln.id}"
        return EconomyView(
            world_id=world.config.world_id, realm=realm, ruler=ruler, treasury=gold,
            income=income, army_upkeep=upkeep, debt=debt, interest=interest,
            history=history, creditors=creditors, names=names,
        )  # fmt: skip

    def story_beats(self, after_turn: int = 0, limit: int = 200) -> StoryBeatPage:
        """Story beats found in the log (a pure function of it), oldest first, after
        ``after_turn``; at most ``limit`` (the newest ones when more exist)."""
        from livingworld.api.people import entity_name

        world = self._world_for_names()

        def names(kind: str, id_: int) -> str | None:
            return entity_name(world, kind, id_)

        def records():  # type: ignore[no-untyped-def]
            after = 0
            while True:
                page = self._store.page(after, 5000)
                yield from page.events
                if page.next_after_id is None:
                    return
                after = page.next_after_id

        beats = detect_beats(records(), names, after_turn=after_turn)
        return StoryBeatPage(world_id=world.config.world_id, beats=beats[-max(1, limit) :])
