"""Registration of the Step 3a/3b event types (catalogue: docs/event-types.md)."""

from __future__ import annotations

from livingworld.engine.events import EventType, register
from livingworld.engine.politics import reducers as r

register(EventType("treasury.settled", "economy", r.treasury_settled, bookkeeping=True))
register(EventType("realm.year_tallied", "economy", None, bookkeeping=True))
register(EventType("building.completed", "economy", r.building_built))
register(EventType("loan.made", "economy", r.loan_made))
register(EventType("loan.repaid", "economy", r.loan_repaid))
register(EventType("loan.defaulted", "economy", r.loan_defaulted))
register(EventType("treasury.bankrupted", "economy", r.treasury_bankrupted))
register(EventType("treasury.inherited", "succession", r.treasury_inherited))
register(EventType("treasury.transferred", "war", r.treasury_transferred))
register(EventType("province.famine", "crowd", None))
register(EventType("war.declared", "war", r.war_declared))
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
