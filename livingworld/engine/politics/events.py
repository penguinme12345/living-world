"""Registration of the Step 3a/3b event types (catalogue: docs/event-types.md)."""

from __future__ import annotations

from livingworld.engine.events import EventType, register
from livingworld.engine.politics import reducers as r
from livingworld.engine.politics import reducers_b as b

register(EventType("treasury.settled", "economy", r.treasury_settled, bookkeeping=True))
register(EventType("realm.year_tallied", "economy", None, bookkeeping=True))
register(EventType("building.completed", "economy", r.building_built))
register(EventType("loan.made", "economy", r.loan_made))
register(EventType("loan.repaid", "economy", r.loan_repaid))
register(EventType("loan.defaulted", "economy", r.loan_defaulted))
register(EventType("treasury.bankrupted", "economy", r.treasury_bankrupted))
register(EventType("treasury.inherited", "succession", r.treasury_inherited))
register(
    EventType(
        "treasury.transferred",
        "war",
        r.treasury_transferred,
        also=("diplomacy", "instability", "intrigue"),
    )
)
register(EventType("province.famine", "crowd", None))
register(EventType("war.declared", "war", r.war_declared, also=("instability",)))
register(EventType("war.ended", "war", r.war_ended))
register(EventType("army.raised", "military", r.army_raised))
register(EventType("army.marched", "military", r.army_marched))
register(EventType("army.arrived", "military", r.army_arrived))
register(EventType("army.disbanded", "military", r.army_disbanded, also=("war",)))
register(EventType("army.deserted", "military", r.army_deserted))
register(EventType("army.commander_named", "military", r.army_commander_named))
register(EventType("battle.fought", "military", r.battle_fought))
register(EventType("siege.began", "military", r.siege_began))
register(EventType("siege.fell", "military", r.siege_fell))
register(EventType("siege.lifted", "military", r.siege_lifted))
register(EventType("province.liberated", "war", r.province_liberated))
register(EventType("prisoner.taken", "military", r.prisoner_taken))
register(EventType("prisoner.released", "war", r.prisoner_released))

# Step 3c: alliances and marriage diplomacy
register(EventType("marriage.arranged", "diplomacy", None))
register(EventType("alliance.formed", "diplomacy", b.alliance_formed))
register(EventType("alliance.ended", "diplomacy", b.alliance_ended))
register(EventType("alliance.broken", "diplomacy", b.alliance_ended, also=("war",)))
register(EventType("war.call", "diplomacy", None))
register(EventType("war.joined", "diplomacy", b.war_joined))
register(EventType("war.call_refused", "diplomacy", None))

# Step 3d: instability
register(EventType("faction.formed", "instability", b.faction_formed))
register(EventType("faction.joined", "instability", b.faction_joined))
register(EventType("faction.ultimatum", "instability", None))
register(EventType("faction.conceded", "instability", None))
register(EventType("faction.dissolved", "instability", b.faction_dissolved))
register(EventType("crisis.began", "instability", b.crisis_began))
register(EventType("crisis.settled", "instability", b.crisis_settled))
register(EventType("uprising.began", "instability", b.uprising_began))
register(EventType("uprising.crushed", "instability", b.uprising_crushed))
register(EventType("uprising.succeeded", "instability", b.uprising_succeeded))

# Step 3e: intrigue
register(EventType("scheme.started", "intrigue", b.scheme_started))
register(EventType("scheme.discovered", "intrigue", b.scheme_discovered))
register(EventType("scheme.succeeded", "intrigue", b.scheme_succeeded))
register(EventType("scheme.failed", "intrigue", b.scheme_failed))
register(EventType("secret.learned", "intrigue", b.secret_learned))
register(EventType("blackmail.exacted", "intrigue", None))
